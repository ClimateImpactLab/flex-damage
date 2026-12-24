#!/usr/bin/env python
"""
List the jobs of a release: one line per job with what it asks.

Each line gives the rule, the dataset and the run of a job, its CPUs, its
workers when it runs more than one, its memory, its time limit and its
partition, the memory and partition of each retry, and whether a fit is
already done. A job whose memory is already that
of the largest node says "no room to grow". Nothing is submitted.

Usage: jobs.py --configs DIR --resources FILE --work DIR --runs RUN [RUN ...]
               --out FILE [--sectors S ...] [--subsectors S ...]
               [--samples S ...] [--resolutions R ...] [--formats F ...]
               [--compare]
Exit: 0 printed, 1 a job that no partition holds.
"""

import argparse
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import release  # noqa: E402

FIELDS = ["rule", "dataset", "run", "cpus", "workers", "mem_gb", "hours", "partition", "retries", "done"]


def rows_of(datasets, resources, runs, work, compare, made_up=False):
    """
    Return the lines of the table, in the order the jobs depend on each other.
    With made_up the tables are those of the tests, and none is built.
    """
    rows = []
    for source in sorted({d["source"] for d in datasets if d["folder"]}):
        rows.append({**release.job_row(resources, "build_draws"), "dataset": source})
    tables = {d["source"] for d in datasets if d["sample"] == "draws" and not d["folder"]}
    for source in sorted(tables if not made_up else ()):
        rows.append({**release.job_row(resources, "build_country_draws"), "dataset": source})
    for source in release.means_sources(datasets) if not made_up else ():
        rows.append({**release.job_row(resources, "build_means"), "dataset": source})
    for source in sorted({d["source"] for d in datasets}):
        rows.append({**release.job_row(resources, "hash_input"), "dataset": source})
    rows.append(release.job_row(resources, "manifest"))
    for run in runs:
        for dataset in datasets:
            row = release.job_row(resources, "fit", dataset, run)
            record = Path(work) / "fits" / run / dataset["key"] / "fit.json"
            row["done"] = "yes" if record.exists() else ""
            rows.append(row)
    for rule in ["finalize", "check"] + (["compare"] if compare else []) + ["archive", "record"]:
        row = release.job_row(resources, "check" if rule == "compare" else rule)
        rows.append({**row, "rule": rule})
    return rows


def main():
    parser = argparse.ArgumentParser(description="List the jobs of a release")
    parser.add_argument("--configs", required=True, help="Folder of the configs")
    parser.add_argument("--resources", required=True, help="Request of every rule")
    parser.add_argument("--work", required=True, help="Work folder of the release")
    parser.add_argument("--runs", nargs="+", required=True, help="Runs of the release")
    parser.add_argument("--out", required=True, help="Table to write")
    parser.add_argument("--sectors", nargs="*", default=[], help="Sectors asked, all when none")
    parser.add_argument("--subsectors", nargs="*", default=[], help="Subsectors asked, all when none")
    parser.add_argument("--samples", nargs="*", default=[], help="Samples asked, means or draws, both when none")
    parser.add_argument("--resolutions", nargs="*", default=[], help="Resolutions asked, ir or country")
    parser.add_argument("--formats", nargs="*", default=[], help="Inputs asked, table or folder")
    parser.add_argument("--compare", action="store_true", help="The release is compared with an earlier one")
    parser.add_argument("--made-up", action="store_true", help="The tables are those of the tests")
    args = parser.parse_args()

    resources = yaml.safe_load(Path(args.resources).read_text())
    datasets = release.select(
        release.read_datasets(args.configs), args.sectors, args.subsectors, args.samples, args.resolutions,
        args.formats,
    )
    try:
        rows = rows_of(datasets, resources, args.runs, args.work, args.compare, args.made_up)
    except ValueError as error:
        print(f"STOPPED: {error}", file=sys.stderr)
        return 1
    widths = {f: max(len(f), *(len(str(row.get(f, ""))) for row in rows)) for f in FIELDS}
    for row in [dict(zip(FIELDS, FIELDS))] + rows:
        print("  ".join(f"{str(row.get(f, '')):<{widths[f]}}" for f in FIELDS).rstrip())
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        "\t".join(FIELDS) + "\n"
        + "".join("\t".join(str(row.get(f, "")) for f in FIELDS) + "\n" for row in rows)
    )
    fits = [row for row in rows if row["rule"] == "fit"]
    print(
        f"\n{len(rows)} jobs: {len(datasets)} datasets in {len(args.runs)} runs, "
        f"{sum(1 for row in fits if row.get('done'))} of {len(fits)} fits done. Written to {out}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
