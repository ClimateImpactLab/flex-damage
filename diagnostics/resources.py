#!/usr/bin/env python
"""The resources of every Slurm job of a release, from sacct: time, core hours, CPU used and peak memory.

Run on a login node of Midway after the release, where sacct answers:

    python resources.py --logs PLACE/logs --jobs PLACE/jobs.tsv --benchmarks PLACE/record/benchmarks.tsv \
        --slurm-logs PLACE/.snakemake/slurm_logs [--earlier EARLIER.tsv] --out DATA/record/resources.tsv

The workflow writes one log per job under PLACE/logs/<rule>/, and the attempt of the job that ran last starts it
with a line that names its Slurm job: == attempt 2, <time>, node <node>, job <id>, partition <p>, <n> CPUs, memory
<m> MB. Each launch of the workflow names all its Slurm jobs alike (the run ID of the launch) and gives each a
comment with its rule and wildcards. This script reads the jobs of the logs, asks sacct for the launches they belong
to (and those of the jobs of the Slurm logs of the workflow, which keep a launch whose logs were all replaced), so
the attempts that a later attempt or a later launch replaced in the log are found too, and gives each Slurm job the
dataset of the log job with the same comment. It writes one row per Slurm job: the rule, the specification (for a
fit: ir_means, ir_draws, country_means or country_draws; build for a draws folder, build_country for a table by
country on every draw, build_means for a table on means; the rule otherwise), the run and the dataset of a fit, the
launch, the attempt, the job, its partition, CPUs and requested memory, the hours asked for it in the table of the
jobs of the release (PLACE/jobs.tsv), its start and end, the elapsed seconds, the core hours (CPUs times elapsed
time, as Slurm charges them), the CPU hours used (user and system time of the job), the peak memory and the state.
The peak memory is the largest proportional set size (PSS) of the processes of the job, summed over them, from the
benchmark record of the workflow (PLACE/record/benchmarks.tsv, which names the Slurm job of each row in its
temporary folder, or a table this script wrote before a later launch replaced rows of that record, --earlier); a job
that record does not have (an attempt replaced by a later one, the record itself) takes the largest MaxRSS of its
steps from sacct. MaxRSS is kept beside it: it counts the memory the processes of a fit share once for each process,
so a fit with many workers can show more than its node has. A job of the table of the jobs with no Slurm job, and a
Slurm job of the launches that no log names, are printed.

Exit: 0 done, 1 a job is not known to sacct or a job of the table has no Slurm job, 2 usage (no log, no sacct).
"""
from __future__ import annotations

import argparse
import csv
import re
import shutil
import subprocess
import sys
from pathlib import Path

FIELDS = "JobID,State,ElapsedRaw,AllocCPUS,CPUTimeRAW,TotalCPU,MaxRSS"
LAUNCH = "JobID,JobName%60,Comment%300,Partition,AllocCPUS,ReqMem,Start,End"
ATTEMPT = re.compile(r"^== attempt (\d+), (\S+), node (\S+), job (\S+), partition (\S+), (\d+) CPUs, "
                     r"memory (\S+)", re.M)
COLUMNS = ["rule", "spec", "run", "name", "slug", "sector", "launch", "attempt", "job_id", "partition", "cpus",
           "mem_gb", "hours_asked", "start", "end", "elapsed_s", "core_hours", "cpu_hours_used", "peak_gb", "peak_from",
           "peak_rss_gb", "state"]
SLURM_JOB = re.compile(r"/jobs/(\d+)")
SUFFIX = {"ir_means": "", "ir_draws": "_draws", "country_means": "_country_means", "country_draws": "_country_draws"}


def seconds(text):
    """Seconds of a sacct time, [DD-][HH:]MM:SS[.sss]."""
    if not text:
        return 0.0
    days, _, rest = text.rpartition("-")
    parts = [float(p) for p in rest.split(":")]
    while len(parts) < 3:
        parts.insert(0, 0.0)
    h, m, s = parts
    return (int(days) if days else 0) * 86400 + h * 3600 + m * 60 + s


def megabytes(text):
    """MB of a sacct memory, as 1234K, 56.7M or 8G (no unit: bytes); a requested memory ends in n (per node) or c
    (per CPU), which is left out."""
    m = re.fullmatch(r"([\d.]+)([KMGT]?)[nc]?", (text or "").strip())
    if not m:
        return 0.0
    scale = {"": 1 / 2 ** 20, "K": 1 / 1024, "M": 1.0, "G": 1024.0, "T": 1024.0 ** 2}[m.group(2)]
    return float(m.group(1)) * scale


def parse(lines):
    """sacct --parsable2 lines to {job id: {state, elapsed_s, cpus, core_hours, cpu_hours_used, peak_mb}}."""
    jobs = {}
    for line in lines:
        if not line.strip():
            continue
        job_id, state, elapsed, cpus, cputime, total, maxrss = line.split("|")[:7]
        base, _, step = job_id.partition(".")
        j = jobs.setdefault(base, {"peak_mb": 0.0})
        if not step:
            j.update(state=state.split()[0] if state else "", elapsed_s=float(elapsed or 0), cpus=int(cpus or 0),
                     core_hours=float(cputime or 0) / 3600, cpu_hours_used=seconds(total) / 3600)
        j["peak_mb"] = max(j["peak_mb"], megabytes(maxrss))
    return jobs


def parse_launch(lines):
    """sacct -X lines of LAUNCH to {job id: {launch, comment, partition, cpus, mem_gb, start, end}}."""
    out = {}
    for line in lines:
        if not line.strip():
            continue
        fields = line.split("|") + ["", ""]
        job_id, name, comment, partition, cpus, reqmem, start, end = fields[:8]
        out[job_id] = dict(launch=name, comment=comment, partition=partition, cpus=int(cpus or 0),
                           mem_gb=round(megabytes(reqmem) / 1024, 1) if reqmem else "",
                           start=start if start[:1].isdigit() else "", end=end if end[:1].isdigit() else "")
    return out


def describe(rel):
    """(rule, spec, run, dataset name, slug, sector) of a log, from its path under the logs folder."""
    parts = rel.with_suffix("").parts
    rule = parts[0]
    if rule in ("fit", "variant") and len(parts) == 6:
        _, run, sector, layer, spec, sub = parts
        name = f"{sector}__{sub}{SUFFIX.get(spec, '')}__{layer}"
        slug = f"{sector}-{sub}-{layer}".replace("_", "-")
        return rule, spec if rule == "fit" else "variant", run, name, slug, sector
    if rule in ("build_draws", "build_country_draws", "build_means"):
        spec = {"build_draws": "build", "build_country_draws": "build_country"}.get(rule, rule)
        return rule, spec, "", "/".join(parts[1:]), "", parts[1] if len(parts) > 1 else ""
    return rule, rule, "", "/".join(parts[1:]), "", ""


def attempts(logs):
    """One dict per log job that ran in Slurm: the attempt that wrote the log last, with its job."""
    out = []
    for path in sorted(Path(logs).rglob("*.log")):
        rule, spec, run, name, slug, sector = describe(path.relative_to(logs))
        for a, time, node, job, partition, cpus, memory in ATTEMPT.findall(path.read_text(errors="replace")):
            if job == "none":
                continue
            out.append(dict(rule=rule, spec=spec, run=run, name=name, slug=slug, sector=sector, attempt=int(a),
                            time=time, job_id=job, partition=partition, cpus=int(cpus),
                            mem_gb=round(float(memory) / 1024, 1) if memory.replace(".", "").isdigit() else ""))
    return out


def read_jobs(path):
    """{(rule, dataset, run): hours asked} of the table of the jobs of the release, and its rows."""
    if not path or not Path(path).exists():
        return {}, []
    with open(path, newline="") as f:
        table = list(csv.DictReader(f, delimiter="\t"))
    return {(r["rule"], r["dataset"], r["run"]): r["hours"] for r in table}, table


def read_benchmarks(path):
    """{Slurm job id: largest PSS in MB} of the benchmark record of the workflow."""
    if not path or not Path(path).exists():
        return {}
    out = {}
    with open(path, newline="") as f:
        for r in csv.DictReader(f, delimiter="\t"):
            m = SLURM_JOB.search(r.get("resources") or "")
            try:
                pss = float(r.get("max_pss") or "nan")
            except ValueError:
                continue
            if m and pss == pss:
                out[m.group(1)] = max(pss, out.get(m.group(1), 0.0))
    return out


def read_earlier(path):
    """{Slurm job id: PSS in MB} of a table this script wrote before a later launch replaced the benchmark record."""
    if not path or not Path(path).exists():
        return {}
    with open(path, newline="") as f:
        return {r["job_id"]: float(r["peak_gb"]) * 1024 for r in csv.DictReader(f, delimiter="\t")
                if r.get("peak_from") == "pss" and r.get("peak_gb")}


def plan_key(r):
    """The key of a log job in the table of the jobs: a fit by its dataset and run, a job of a file by its path."""
    return ("fit", r["name"], r["run"]) if r["rule"] == "fit" else (r["rule"], r["name"], "")


def planned(plan):
    """{Slurm comment: log job} of the jobs of the table of the jobs that are not fits, for a Slurm job whose log a
    later launch replaced with that of another job (a table it no longer reads)."""
    out = {}
    for r in plan:
        if r.get("rule") in ("fit", "variant", "all") or not r.get("rule"):
            continue
        log = Path(r["rule"]) / f"{r['dataset']}.log" if r["dataset"] else Path(f"{r['rule']}.log")
        rule, spec, run, name, slug, sector = describe(log)
        out[f"rule_{r['rule']}_wildcards_{r['dataset'].replace('/', '_')}"] = dict(
            rule=rule, spec=spec, run=run, name=name, slug=slug, sector=sector, attempt=0, time="", job_id="",
            partition=r.get("partition", ""), cpus=int(r.get("cpus") or 0), mem_gb="")
    return out


def complete(found, launch, more=None):
    """Every Slurm job of the launches, each with the dataset of the log job of its comment, its launch and its
    attempt number (the order of the job IDs of the comment, over the launches: a later launch that ran a job again
    replaced its log). A comment no log has is looked up in more (planned). Returns the jobs and the Slurm jobs
    that no log names."""
    by_comment = dict(more or {})
    for r in found:
        info = launch.get(r["job_id"])
        if info and info["comment"]:
            by_comment[info["comment"]] = r
    out, orphans = [], []
    seen = {}
    for job_id in sorted(launch, key=lambda j: int(re.sub(r"\D", "", j) or 0)):
        info = launch[job_id]
        r = by_comment.get(info["comment"])
        if r is None:
            orphans.append(f"{job_id} {info['comment'] or info['launch']}")
            continue
        n = seen[info["comment"]] = seen.get(info["comment"], 0) + 1
        out.append({**r, "launch": info["launch"], "attempt": n, "job_id": job_id,
                    "partition": info["partition"] or r["partition"], "cpus": info["cpus"] or r["cpus"],
                    "mem_gb": info["mem_gb"] or r["mem_gb"], "start": info.get("start", ""),
                    "end": info.get("end", "")})
    return out, orphans


def rows(found, jobs, hours=None, pss=None):
    hours, pss = hours or {}, pss or {}
    table, unknown = [], []
    for r in found:
        j = jobs.get(r["job_id"])
        if j is None or "elapsed_s" not in j:
            unknown.append(f"{r['rule']} {r['name']} attempt {r['attempt']} (job {r['job_id']})")
            continue
        row = {**r, "cpus": j["cpus"] or r["cpus"], "elapsed_s": round(j["elapsed_s"]),
               "core_hours": round(j["core_hours"], 4), "cpu_hours_used": round(j["cpu_hours_used"], 4),
               "peak_rss_gb": round(j["peak_mb"] / 1024, 2), "state": j["state"],
               "hours_asked": hours.get(plan_key(r), "")}
        p = pss.get(r["job_id"])
        if p is not None:
            row["peak_gb"], row["peak_from"] = round(p / 1024, 2), "pss"
        else:
            row["peak_gb"], row["peak_from"] = row["peak_rss_gb"], "maxrss"
        table.append({k: row.get(k, "") for k in COLUMNS})
    return table, unknown


def _sacct(args):
    run = subprocess.run(["sacct", *args, "--parsable2", "--noheader"], capture_output=True, text=True, check=True)
    return run.stdout.splitlines()


def sacct(ids):
    out = []
    for i in range(0, len(ids), 200):
        out += _sacct(["-j", ",".join(ids[i:i + 200]), f"--format={FIELDS}", "--units=M"])
    return parse(out)


def slurm_ids(folder):
    """The Slurm jobs of the Slurm logs of the workflow (PLACE/.snakemake/slurm_logs/<rule>/.../<job>.log), which
    keep the jobs of a launch whose logs a later launch replaced."""
    if not folder or not Path(folder).is_dir():
        return set()
    return {p.stem for p in Path(folder).rglob("*.log") if p.stem.isdigit()}


def launches(found, more=()):
    """The Slurm jobs of the launches that ran the jobs of the logs, or the jobs given, from sacct."""
    ids = sorted({r["job_id"] for r in found} | set(more))
    known = {}
    for i in range(0, len(ids), 200):
        known.update(parse_launch(_sacct(["-X", "-j", ",".join(ids[i:i + 200]), f"--format={LAUNCH}",
                                          "--units=M"])))
    names = sorted({v["launch"] for v in known.values() if v["launch"]})
    start = min(r["time"] for r in found)[:10]
    every = parse_launch(_sacct(["-X", f"--name={','.join(names)}", "-S", start, "-E", "now",
                                 f"--format={LAUNCH}", "--units=M"])) if names else {}
    return {**known, **every}, names


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--logs", required=True, help="the logs folder of the release")
    ap.add_argument("--jobs", help="the table of the jobs of the release (jobs.tsv)")
    ap.add_argument("--benchmarks", help="the benchmark record of the workflow (record/benchmarks.tsv)")
    ap.add_argument("--slurm-logs", help="the Slurm logs of the workflow (.snakemake/slurm_logs)")
    ap.add_argument("--earlier", help="a table this script wrote before a later launch, for the PSS of the jobs "
                    "whose rows of the benchmark record that launch replaced")
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    found = attempts(a.logs)
    if not found:
        print(f"no attempt of a Slurm job in the logs of {a.logs}", file=sys.stderr)
        return 2
    if not shutil.which("sacct"):
        print("sacct is not here: run on a login node of Midway", file=sys.stderr)
        return 2
    launch, names = launches(found, slurm_ids(a.slurm_logs))
    hours, plan = read_jobs(a.jobs)
    every, orphans = complete(found, launch, planned(plan))
    pss = {**read_earlier(a.earlier), **read_benchmarks(a.benchmarks)}
    table, unknown = rows(every, sacct(sorted({r["job_id"] for r in every})), hours, pss)
    for u in unknown:
        print("NOT KNOWN TO SACCT", u, file=sys.stderr)
    for o in orphans:
        print("NO LOG NAMES THIS SLURM JOB", o, file=sys.stderr)
    ran = {plan_key(r) for r in every}
    missing = [k for k in hours if k not in ran and k[0] not in ("all",)]
    for k in missing:
        print("A JOB OF THE TABLE WITH NO SLURM JOB", " ".join(x for x in k if x), file=sys.stderr)
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", newline="") as f:
        w = csv.DictWriter(f, COLUMNS, delimiter="\t")
        w.writeheader()
        w.writerows(table)
    n_pss = sum(r["peak_from"] == "pss" for r in table)
    print(f"{len(table)} Slurm jobs of {len(names)} launches ({', '.join(names)}) for {len(ran)} jobs"
          f"{f' of the {len(plan)} of the table of the jobs' if plan else ''}; peak memory from the record for "
          f"{n_pss}, from sacct for {len(table) - n_pss}; in {out}")
    return 1 if unknown or missing else 0


if __name__ == "__main__":
    sys.exit(main())
