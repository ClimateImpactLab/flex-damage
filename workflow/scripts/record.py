#!/usr/bin/env python
"""
Write the record of a run of the workflow.

  benchmarks.tsv   every benchmark file under PLACE/benchmarks in one table:
                   the rule, the job, its time, its CPU time and its peak
                   memory as Snakemake measured them, and from the log of
                   the job its attempts and the peak of its largest process
  versions.json    the library and its commit, Python and the packages of
                   the environment of the fits, the versions of Snakemake
                   and its Slurm plugin, the sha256 of the workflow files
                   and the config of the run
  datasets.tsv     the datasets of the release with their wildcards, their
                   config and their input

Usage: record.py --place DIR --repository DIR --configs DIR --config-json TEXT
                 [--tools-json TEXT] --benchmarks FILE --versions FILE
                 --datasets FILE
"""

import argparse
import csv
import hashlib
import json
import platform
import re
import subprocess
import sys
import time
from importlib import metadata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import release  # noqa: E402

ENDED = re.compile(r"^== ended: exit (\d+), (\d+) s, largest process (\d+) MB", re.M)
ATTEMPT = re.compile(r"^== attempt (\d+), .*partition (\S+), (\d+) CPUs, memory (.+) MB", re.M)


def sha256(path):
    """Return the sha256 of a file."""
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read_log(path):
    """Return what the log of a job says of its attempts and of its largest process."""
    if not path.exists():
        return {}
    text = path.read_text(errors="replace")
    found = {"attempts": len(ATTEMPT.findall(text))}
    if ATTEMPT.findall(text):
        _, partition, _, memory = ATTEMPT.findall(text)[-1]
        found.update(partition=partition, job_memory_mb=memory)
    if ENDED.findall(text):
        found["largest_process_mb"] = ENDED.findall(text)[-1][2]
    return found


def benchmarks(place):
    """Return the rows of every benchmark file under the place, and their columns."""
    rows, columns = [], ["rule", "job"]
    root = Path(place) / "benchmarks"
    for path in sorted(root.rglob("*.tsv")):
        if path.name.startswith("."):
            continue
        relative = path.relative_to(root)
        with open(path, newline="") as f:
            for row in csv.DictReader(f, delimiter="\t"):
                parts = relative.with_suffix("").parts
                row = {"rule": parts[0], "job": "/".join(parts[1:]), **row}
                row.update(read_log(Path(place) / "logs" / relative.with_suffix(".log")))
                rows.append(row)
                columns += [key for key in row if key not in columns]
    return rows, columns


def commit_of(repository):
    """Return the commit of a checkout and whether it has changes, or None outside git."""
    try:
        commit = subprocess.run(["git", "-C", str(repository), "rev-parse", "HEAD"],
                                capture_output=True, text=True, check=True).stdout.strip()
        changed = subprocess.run(["git", "-C", str(repository), "status", "--porcelain"],
                                 capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None
    return {"commit": commit, "changes": bool(changed)}


def versions(repository, config, tools=None):
    """Return what wrote the release: code, environment, workflow files, config."""
    sys.path.insert(0, str(Path(repository) / "src"))
    import flexdamage

    workflow = Path(repository) / "workflow"
    files = sorted(p for p in workflow.rglob("*") if p.is_file()
                   and not any(part.startswith(".") or part == "__pycache__" for part in p.parts))
    return {
        "written": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "flexdamage": {"version": flexdamage.__version__, "path": str(Path(flexdamage.__file__).parent)},
        "repository": commit_of(repository),
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "workflow_tools": tools or {},
        "packages": {d.metadata["Name"]: d.version for d in sorted(
            metadata.distributions(), key=lambda d: str(d.metadata["Name"]).lower())},
        "workflow_files": {str(p.relative_to(repository)): sha256(p) for p in files},
        "config": config,
    }


def main():
    parser = argparse.ArgumentParser(description="Write the record of a run of the workflow")
    parser.add_argument("--place", required=True, help="Place of the release")
    parser.add_argument("--repository", required=True, help="Checkout of the library")
    parser.add_argument("--configs", required=True, help="Folder of the configs")
    parser.add_argument("--config-json", required=True, help="Config of the run, as JSON")
    parser.add_argument("--tools-json", default="{}", help="Versions of what runs the workflow, as JSON")
    parser.add_argument("--benchmarks", required=True, help="Table of the benchmarks to write")
    parser.add_argument("--versions", required=True, help="Versions to write")
    parser.add_argument("--datasets", required=True, help="Table of the datasets to write")
    args = parser.parse_args()

    config = json.loads(args.config_json)
    rows, columns = benchmarks(args.place)
    with open(args.benchmarks, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=columns, delimiter="\t", restval="")
        writer.writeheader()
        writer.writerows(rows)
    tools = json.loads(args.tools_json)
    Path(args.versions).write_text(json.dumps(versions(args.repository, config, tools), indent=1) + "\n")

    datasets = release.select(
        release.read_datasets(args.configs),
        *(config.get(key) for key in ("sectors", "subsectors", "samples", "resolutions")),
    )
    fields = ["name", "sector", "subsector", "layer", "resolution", "sample", "config", "source"]
    with open(args.datasets, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields, delimiter="\t", extrasaction="ignore")
        writer.writeheader()
        writer.writerows(datasets)
    print(f"{len(rows)} jobs in {args.benchmarks}, {len(datasets)} datasets in {args.datasets}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
