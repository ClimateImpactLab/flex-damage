#!/usr/bin/env python
"""
Make the parameters folders of a release from its fits, after checks that
stop it before anything is written.

Each fit left its four files and its record, fit.json, in a folder of its
own. This pass reads the records of every run and stops, writing nothing,
unless:

  - every file of every record is there with the sha256 of its record;
  - the runs hold the same datasets;
  - every dataset of a run was fitted with the constraint preset of the run;
  - no cell of a parameters file is empty or not a number;
  - a dataset fitted on every draw has the gamma and its standard error of
    the same dataset on means in the same run;
  - the parameters folder of a run holds no dataset that is not of this
    release.

Then PLACE/parameters/<run>/ gets the four files of every dataset, as hard
links where the file system has them and as copies elsewhere, the record of
each fit is copied to the provenance folder as <run>/<dataset>.json, and the
record of the pass lists every file with its sha256.

Usage: finalize.py --place DIR --runs RUN=PRESET [RUN=PRESET ...] --out FILE
                   [--provenance DIR] FIT_JSON [FIT_JSON ...]
Exit: 0 done, 2 stopped with nothing written.
"""

import argparse
import csv
import hashlib
import json
import math
import os
import shutil
import sys
import time
from pathlib import Path

KINDS = ("regional_parameters.csv", "global_results.json", "metadata.json", "README.md")
MEANS, DRAWS = "_country_means__", "_country_draws__"


def sha256(path):
    """Return the sha256 of a file."""
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 23), b""):
            digest.update(block)
    return digest.hexdigest()


def not_numbers(path):
    """Return how many cells of a parameters file, the region aside, are not a finite number."""
    count = 0
    with open(path, newline="") as f:
        reader = csv.reader(f)
        header = next(reader)
        skip = header.index("region")
        for row in reader:
            for i, cell in enumerate(row):
                if i == skip:
                    continue
                try:
                    if not math.isfinite(float(cell)):
                        count += 1
                except ValueError:
                    count += 1
    return count


def twin_name(name):
    """Return the name of the same dataset on means, or None for a dataset on means."""
    if DRAWS in name:
        return name.replace(DRAWS, MEANS)
    parts = name.split("__")
    if parts[1].endswith("_draws"):
        return "__".join([parts[0], parts[1][: -len("_draws")], parts[2]])
    return None


def problems_of(records, runs, place):
    """Return the reasons not to write, an empty list when there is none."""
    problems = []
    by_run = {run: {} for run in runs}
    for path, record in records:
        if record["run"] not in runs:
            problems.append(f"{path}: the run {record['run']} is not of this release")
            continue
        by_run[record["run"]][record["name"]] = (path, record)
    names = [set(found) for found in by_run.values()]
    apart = sorted(set.union(*names) - set.intersection(*names))
    if apart:
        problems.append("the runs do not hold the same datasets: " + ", ".join(apart))
    for run, found in by_run.items():
        for name, (path, record) in sorted(found.items()):
            if record.get("preset") != runs[run]:
                problems.append(f"{run} {name}: fitted with the preset {record.get('preset')}")
            for kind in KINDS:
                file = path.parent / record["files"][kind]["file"]
                if not file.exists():
                    problems.append(f"{run} {name}: {file.name} is not there")
                elif sha256(file) != record["files"][kind]["sha256"]:
                    problems.append(f"{run} {name}: {file.name} is not the file of its record")
                elif kind == "regional_parameters.csv":
                    count = not_numbers(file)
                    if count:
                        problems.append(f"{run} {name}: {count} cells are not a number")
            means = twin_name(name)
            if means and means in found:
                for key, said in (("gamma", "gamma"), ("gamma_se", "the standard error of gamma")):
                    if found[means][1][key] != record[key]:
                        problems.append(
                            f"{run} {name}: {said} {record[key]} is not that of {means} "
                            f"({found[means][1][key]})"
                        )
            elif means and means not in found:
                problems.append(f"{run} {name}: {means} is not in the run")
        folder = Path(place) / "parameters" / run
        if folder.is_dir():
            there = {p.name.split("__regional_parameters.csv")[0]
                     for p in folder.glob("*__regional_parameters.csv")}
            others = sorted(there - set(found))
            if others:
                problems.append(
                    f"{folder} holds datasets that are not of this release: " + ", ".join(others)
                )
    return problems, by_run


def place_file(source, target):
    """Put a file of a fit in the release folder: a hard link, or a copy where there is none."""
    if target.exists() or target.is_symlink():
        target.unlink()
    try:
        os.link(source, target)
        return "link"
    except OSError:
        shutil.copy2(source, target)
        return "copy"


def main():
    parser = argparse.ArgumentParser(description="Make the parameters folders of a release")
    parser.add_argument("--place", required=True, help="Place of the release")
    parser.add_argument("--runs", nargs="+", required=True, help="Each run and its preset, RUN=PRESET")
    parser.add_argument("--out", required=True, help="Record of the pass to write")
    parser.add_argument("--provenance", help="Folder the record of each fit is copied to")
    parser.add_argument("fits", nargs="+", help="Records of the fits")
    args = parser.parse_args()

    runs = dict(pair.split("=", 1) for pair in args.runs)
    records = [(Path(path), json.loads(Path(path).read_text())) for path in args.fits]
    problems, by_run = problems_of(records, runs, args.place)
    if problems:
        print(f"STOPPED, nothing written: {len(problems)} problems")
        print("\n".join(f"  {problem}" for problem in problems))
        return 2

    written = {"place": args.place, "runs": runs, "files": []}
    for run, found in by_run.items():
        folder = Path(args.place) / "parameters" / run
        folder.mkdir(parents=True, exist_ok=True)
        how = set()
        for name, (path, record) in sorted(found.items()):
            if args.provenance:
                target = Path(args.provenance) / run / f"{name}.json"
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, target)
            for kind in KINDS:
                entry = record["files"][kind]
                how.add(place_file(path.parent / entry["file"], folder / entry["file"]))
                written["files"].append({
                    "file": f"parameters/{run}/{entry['file']}",
                    "bytes": entry["bytes"],
                    "sha256": entry["sha256"],
                })
        print(f"{folder}: {len(found)} datasets, {len(found) * len(KINDS)} files ({', '.join(sorted(how))})")
    written["written"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(written, indent=1) + "\n")
    print(f"done: {len(written['files'])} files, listed in {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
