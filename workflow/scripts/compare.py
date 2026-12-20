#!/usr/bin/env python
"""
Set the datasets of a release beside those of an earlier release. Read-only.

For every dataset of every run that both releases hold, it compares gamma
and its standard error (the fitted ones where gamma is fixed), the regions,
and every column of the parameters file, row by row on the region and the
quantile. A difference is relative: for gamma and its standard error to the
value of the earlier release, for a column to the largest absolute value of
that column in the earlier release.

It always writes two tables, whatever the differences are:

  the first    one line per dataset and run, with the largest difference of
               every quantity: gamma, its standard error and each column
  the second   one line per quantity: its largest difference over every
               dataset and run, where it is, its tolerance and whether it
               is within

A dataset is "within" when every quantity is within its tolerance and the
regions and quantiles are the same, "differs" otherwise, and "new" when the
earlier release does not hold it. With --strict the exit code is 1 when a
dataset differs.

Usage: compare.py --place DIR --reference DIR --runs RUN [RUN ...]
                  --out FILE --largest FILE [--gamma TOL] [--gamma-se TOL]
                  [--parameters TOL] [--strict] NAME [NAME ...]
Exit: 0 written, 1 with --strict when a dataset differs.
"""

import argparse
import json
import sys
from pathlib import Path

COLUMNS = ["alpha", "beta", "sigma11", "sigma12", "sigma22", "rho", "zeta", "eta", "rsqr1", "rsqr2"]
QUANTITIES = ["gamma", "gamma_se"] + COLUMNS
HEADER = (
    ["run", "dataset", "state", "gamma", "reference_gamma", "regions", "reference_regions"]
    + [f"{quantity}_diff" for quantity in QUANTITIES]
    + ["problems"]
)


def relative(value, reference):
    """Return the difference of two numbers relative to the reference, absolute when it is 0."""
    return abs(value - reference) / abs(reference) if reference else abs(value - reference)


def tolerance_of(quantity, tolerances):
    """Return the tolerance of a quantity: its own for gamma and its standard error, else that of a column."""
    return tolerances.get(quantity, tolerances["parameters"])


def compare_dataset(folder, reference, name, tolerances):
    """Return the line of one dataset of one run: the largest difference of every quantity."""
    import pandas as pd

    files = [reference / f"{name}__{kind}" for kind in ("global_results.json", "regional_parameters.csv")]
    if not all(path.exists() for path in files):
        return {"dataset": name, "state": "new"}
    results = json.loads((folder / f"{name}__global_results.json").read_text())
    old = json.loads(files[0].read_text())
    fitted, old_fitted = results.get("gamma_fitted") or results, old.get("gamma_fitted") or old
    line = {
        "dataset": name,
        "gamma": fitted["gamma"],
        "reference_gamma": old_fitted["gamma"],
        "gamma_diff": relative(fitted["gamma"], old_fitted["gamma"]),
        "gamma_se_diff": relative(fitted["gamma_se"], old_fitted["gamma_se"]),
    }
    problems = []

    keys = ["region", "quantile"]
    table = pd.read_csv(folder / f"{name}__regional_parameters.csv")
    old_table = pd.read_csv(files[1])
    if "quantile" not in table.columns or "quantile" not in old_table.columns:
        for frame in (table, old_table):
            frame["quantile"] = frame.groupby("region").cumcount()
    for frame in (table, old_table):
        frame["quantile"] = frame["quantile"].round(9)
    line["regions"], line["reference_regions"] = table["region"].nunique(), old_table["region"].nunique()
    both = table.merge(old_table, on=keys, suffixes=("", "_reference"))
    if len(both) != len(table) or len(both) != len(old_table):
        problems.append("the regions or the quantiles differ")
    for column in COLUMNS:
        scale = old_table[column].abs().max()
        diff = (both[column] - both[f"{column}_reference"]).abs().max()
        line[f"{column}_diff"] = float(diff / scale) if scale else float(diff)

    for quantity in QUANTITIES:
        diff = line[f"{quantity}_diff"]
        if diff != diff:
            problems.append(f"{quantity} is not a number")
        elif diff > tolerance_of(quantity, tolerances):
            problems.append(quantity)
    line["state"] = "differs" if problems else "within"
    line["problems"] = ", ".join(problems)
    return line


def largest(lines, tolerances):
    """Return one line per quantity: its largest difference over the datasets, and where it is."""
    found = []
    for quantity in QUANTITIES:
        key = f"{quantity}_diff"
        compared = [line for line in lines if key in line and line[key] == line[key]]
        if not compared:
            continue
        worst = max(compared, key=lambda line: line[key])
        tolerance = tolerance_of(quantity, tolerances)
        found.append({
            "quantity": quantity,
            "largest_diff": worst[key],
            "run": worst["run"],
            "dataset": worst["dataset"],
            "tolerance": tolerance,
            "within": "yes" if worst[key] <= tolerance else "no",
            "datasets": len(compared),
        })
    return found


def write(path, header, lines):
    """Write lines to a tab-separated table and return its text."""

    def cell(value):
        return f"{value:.6g}" if isinstance(value, float) else str(value)

    text = "\t".join(header) + "\n" + "".join(
        "\t".join(cell(line.get(column, "")) for column in header) + "\n" for line in lines
    )
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(text)
    return text


def main():
    parser = argparse.ArgumentParser(description="Set a release beside an earlier one")
    parser.add_argument("--place", required=True, help="Place of the release")
    parser.add_argument("--reference", required=True, help="Parameters folder of the earlier release")
    parser.add_argument("--runs", nargs="+", required=True, help="Runs to compare")
    parser.add_argument("--out", required=True, help="Table by dataset to write")
    parser.add_argument("--largest", required=True, help="Table by quantity to write")
    parser.add_argument("--gamma", type=float, default=1e-8, help="Tolerance on gamma")
    parser.add_argument("--gamma-se", type=float, default=1e-5, help="Tolerance on its standard error")
    parser.add_argument("--parameters", type=float, default=1e-5, help="Tolerance on a column")
    parser.add_argument("--strict", action="store_true", help="Exit 1 when a dataset differs")
    parser.add_argument("names", nargs="+", help="Datasets of the release")
    args = parser.parse_args()

    tolerances = {"gamma": args.gamma, "gamma_se": args.gamma_se, "parameters": args.parameters}
    lines = []
    for run in args.runs:
        folder, reference = Path(args.place) / "parameters" / run, Path(args.reference) / run
        for name in sorted(args.names):
            lines.append({"run": run, **compare_dataset(folder, reference, name, tolerances)})

    write(args.out, HEADER, lines)
    by_quantity = largest(lines, tolerances)
    header = ["quantity", "largest_diff", "run", "dataset", "tolerance", "within", "datasets"]
    print("the largest difference of each quantity, against " + args.reference)
    print(write(args.largest, header, by_quantity), end="")
    counts = {state: sum(1 for line in lines if line["state"] == state)
              for state in ("within", "differs", "new")}
    for line in lines:
        if line["state"] == "differs":
            print(f"differs: {line['run']} {line['dataset']}: {line['problems']}")
    print(
        f"\n{counts['within']} datasets within the tolerances, {counts['differs']} not, "
        f"{counts['new']} new. By dataset in {args.out}"
    )
    return 1 if args.strict and counts["differs"] else 0


if __name__ == "__main__":
    sys.exit(main())
