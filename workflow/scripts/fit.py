#!/usr/bin/env python
"""
Fit one dataset of a release: run the library on one variant of a config and
leave the record of the fit.

The variant must read its input under the inputs folder of the release and
write its parameters to the folder of its record. Only its execution block
is replaced: the workers and the DuckDB threads are the CPUs of the job, and
the memory limit is not above the memory of the job. The standardized table
and the other temporary files go to TMPDIR, which the job sets on its node.

A fit that reads a draws folder is given its workers, the processes that map
the leaves at the same time, and a run folder, which keeps the rounds of the
estimation: a job that is submitted again goes on from its last round. The
run folder is removed when the fit has ended well, unless it is asked kept.

The record, fit.json, is written last. It says how the four result files
were made: the files with their size and sha256, the run and its constraint
preset, the variant, the config it came from and the sha256 of both, the
input with its sha256, the commit and the version of the library, Python
and the packages the fit depends on, the Slurm job with its node, partition,
CPUs, memory and time limit, the attempt, and what the fit gave: gamma, its
standard error, the regions, the rows, the seconds, the seconds of each step
and the peak memory, of this process and of its largest worker. The workflow
follows that file, so a fit that died leaves none.

Usage: fit.py --variant FILE --run RUN --inputs DIR --record FILE
              [--entry FILE] [--cpus N] [--memory-mb M] [--attempt N]
              [--workers N] [--run-dir DIR] [--keep-rounds] [--commit COMMIT]
Exit: 0 done, 1 the fit failed, 2 a variant that reads or writes elsewhere.
"""

import argparse
import hashlib
import json
import os
import platform
import re
import resource
import shutil
import socket
import sys
import time
from importlib import metadata
from pathlib import Path
from unittest import mock

import yaml

# The library of the checkout this script belongs to
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

KINDS = ("regional_parameters.csv", "global_results.json", "metadata.json", "README.md")
# The packages whose version can change a number of the fit
PACKAGES = ("pyfixest", "duckdb", "numpy", "pandas", "scipy", "numba", "pyarrow", "pydantic")
# What a Slurm job says of itself, and the name each takes in the record
SLURM = {
    "SLURM_JOB_ID": "job_id",
    "SLURM_JOB_PARTITION": "partition",
    "SLURMD_NODENAME": "node",
    "SLURM_CPUS_PER_TASK": "cpus",
    "SLURM_MEM_PER_NODE": "memory_mb",
    "SLURM_JOB_QOS": "qos",
    "SLURM_JOB_START_TIME": "start",
    "SLURM_JOB_END_TIME": "time_limit_end",
}


def sha256(path):
    """Return the sha256 of a file."""
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 23), b""):
            digest.update(block)
    return digest.hexdigest()


def packages():
    """Return the version of each package the fit depends on, None when it is not installed."""
    found = {}
    for name in PACKAGES:
        try:
            found[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            found[name] = None
    return found


def job():
    """Return what the Slurm job of this fit says of itself, or only the node outside a job."""
    found = {name: os.environ[key] for key, name in SLURM.items() if os.environ.get(key)}
    found.setdefault("node", socket.gethostname())
    return found


def source_config(variant):
    """Return the config of the repository a variant says it was written from, or None."""
    match = re.search(r"^# from (.+)$", Path(variant).read_text(), re.M)
    return match.group(1).strip() if match else None


def peak_mb(who=resource.RUSAGE_SELF):
    """Return the peak memory in MB of this process, or of the largest process it waited for."""
    peak = resource.getrusage(who).ru_maxrss
    return round(peak / 1e6 if sys.platform == "darwin" else peak / 1e3)


def inside(path, folder):
    """True when a path is under a folder, links not followed."""
    path, folder = os.path.abspath(path), os.path.abspath(folder)
    return path.startswith(folder.rstrip(os.sep) + os.sep)


def main():
    parser = argparse.ArgumentParser(description="Fit one dataset of a release")
    parser.add_argument("--variant", required=True, help="Config of the fit")
    parser.add_argument("--run", required=True, help="Run of the fit")
    parser.add_argument("--inputs", required=True, help="Inputs folder of the release")
    parser.add_argument("--record", required=True, help="Record to write, in the folder of the fit")
    parser.add_argument("--entry", help="Manifest entry of the input, for its sha256")
    parser.add_argument("--cpus", type=int, default=1, help="CPUs of the job")
    parser.add_argument("--memory-mb", type=float, help="Memory of the job in MB")
    parser.add_argument("--attempt", type=int, default=1, help="Attempt of the job, from 1")
    parser.add_argument("--workers", type=int, default=1, help="Processes that map the tasks of a draws folder")
    parser.add_argument("--run-dir", help="Run folder of the rounds, kept between attempts")
    parser.add_argument("--keep-rounds", action="store_true", help="Keep the run folder after the fit")
    parser.add_argument("--commit", default="", help="Commit of the checkout")
    args = parser.parse_args()

    variant, record = Path(args.variant), Path(args.record)
    config = yaml.safe_load(variant.read_text())
    source, out = str(config["data"]["source"]), str(config["output"]["parameters_dir"])
    if not inside(source, args.inputs):
        print(f"REFUSED: {variant} reads {source}, which is not under {args.inputs}", file=sys.stderr)
        return 2
    if os.path.abspath(out) != os.path.abspath(record.parent):
        print(f"REFUSED: {variant} writes to {out}, not to {record.parent}", file=sys.stderr)
        return 2
    if not Path(source).exists():
        print(f"REFUSED: the input {source} is not there", file=sys.stderr)
        return 2

    tmp = Path(os.environ.get("TMPDIR") or ".")
    execution = dict(config.get("execution") or {})
    execution["workers"] = args.cpus
    if args.memory_mb:
        limit = execution.get("memory_limit_gb", args.memory_mb / 1024)
        execution["memory_limit_gb"] = min(limit, args.memory_mb / 1024)
    config["execution"] = execution
    config["output"]["results_dir"] = str(tmp / "results")
    effective = tmp / "config.yaml"
    effective.write_text(yaml.safe_dump(config, sort_keys=False))

    import flexdamage
    from flexdamage import FlexDamagePipeline

    sector = config["sector"]
    name = "__".join([sector["name"], sector["subsector"], sector["layer"]])
    constraints = config["estimation"].get("constraints")
    preset = constraints.get("preset") if isinstance(constraints, dict) else None
    print(f"library: {Path(flexdamage.__file__).parent}, version {flexdamage.__version__}")
    print(f"config: {variant}\ninput: {source} -> {os.path.realpath(source)}")
    print(f"CPUs {args.cpus}, memory limit {execution.get('memory_limit_gb')} GB, temporary files in {tmp}")
    # the rounds of a draws folder: their workers and their folder
    rounds = {}
    if args.run_dir:
        rounds = {"run_dir": args.run_dir, "workers": args.workers}
        print(f"{args.workers} workers, rounds in {args.run_dir}")
    sys.stdout.flush()

    started = time.time()
    # the library sets the DuckDB threads and its workers from the CPUs of the node
    with mock.patch("os.cpu_count", return_value=args.cpus):
        summary = FlexDamagePipeline(effective, **rounds).run()
    seconds = time.time() - started

    files = {kind: Path(out) / f"{name}__{kind}" for kind in KINDS}
    missing = [str(path) for path in files.values() if not path.exists()]
    if missing:
        print(f"FAILED: not written: {', '.join(missing)}", file=sys.stderr)
        return 1
    results = json.loads(files["global_results.json"].read_text())
    stat = os.stat(source)
    entry = json.loads(Path(args.entry).read_text()) if args.entry else {}
    config_path = source_config(variant)
    written = {
        "name": name,
        "run": args.run,
        "preset": preset,
        "variant": str(variant),
        "variant_sha256": sha256(variant),
        "config": config_path,
        "config_sha256": sha256(config_path) if config_path and Path(config_path).exists() else None,
        "input": {
            "path": source,
            "resolved": os.path.realpath(source),
            "bytes": stat.st_size,
            "modified": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(stat.st_mtime)),
            "sha256": entry.get("sha256"),
            "manifest": entry.get("file"),
        },
        "library": {
            "version": flexdamage.__version__,
            "commit": args.commit or None,
            "path": str(Path(flexdamage.__file__).parent),
        },
        "python": platform.python_version(),
        "packages": packages(),
        "job": job(),
        "attempt": args.attempt,
        "gamma": results["gamma"],
        "gamma_se": results["gamma_se"],
        "gamma_fitted": results.get("gamma_fitted"),
        "gamma_band": results.get("gamma_band"),
        "regions": summary["n_regions"],
        "rows": summary["n_observations"],
        "seconds": round(seconds, 1),
        "seconds_by_step": {
            step: round(value, 1) for step, value in (summary.get("timings") or {}).items()
        },
        "peak_memory_mb": peak_mb(),
        "peak_memory_worker_mb": peak_mb(resource.RUSAGE_CHILDREN) if rounds else None,
        "cpus": args.cpus,
        "workers": args.workers if rounds else None,
        "memory_limit_gb": execution.get("memory_limit_gb"),
        "files": {
            kind: {"file": path.name, "bytes": path.stat().st_size, "sha256": sha256(path)}
            for kind, path in files.items()
        },
        "written": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    record.write_text(json.dumps(written, indent=1) + "\n")
    if args.run_dir and not args.keep_rounds:
        shutil.rmtree(args.run_dir, ignore_errors=True)
    print(
        f"DONE {args.run} {name}: preset {preset}, gamma {results['gamma']:.6f}, "
        f"SE {results['gamma_se']:.6f}, {summary['n_regions']:,} regions, "
        f"{summary['n_observations']:,} rows, {seconds:.0f} s"
    )
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        import traceback

        traceback.print_exc()
        sys.exit(1)
