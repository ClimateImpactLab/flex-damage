#!/usr/bin/env python
"""
Check the results of a release. Read-only.

For every dataset of every run, from the files under PLACE/parameters/<run>:

  - its four files are there, written by the version of the release, with
    the constraint preset of its run;
  - its input is listed in MANIFEST.json of the inputs;
  - the parameters file has its 13 columns, 19 rows per region and no cell
    that is not a number;
  - a dataset fitted on every draw has the gamma, its standard error and
    its 19 quantiles of the same dataset on means, and keeps the gamma
    fitted on the draws beside it;
  - the unit class of gamma and whether it is flagged, as a reading.

Then whether the runs of a dataset have the same fitted gamma, and by
sector, layer, resolution and run a summary of alpha and beta at the central
quantile. Gamma does not depend on the constraints, but each run fits it, and
two fits can differ near the eighth digit: the same means within 1e-6 of each
other, relative to gamma.

Usage: check.py --place DIR --version VERSION --runs RUN=PRESET [...]
                --manifest FILE --out FILE NAME [NAME ...]
Exit: 0 nothing to report, 1 a dataset is missing or has a problem.
"""

import argparse
import json
import sys
from pathlib import Path

KINDS = ("regional_parameters.csv", "global_results.json", "metadata.json", "README.md")
COLUMNS = ["region", "gamma", "alpha", "beta", "sigma11", "sigma12", "sigma22", "rho", "zeta",
           "eta", "rsqr1", "rsqr2", "quantile"]
ROWS_PER_REGION = 19
# How far the fitted gamma of the runs of a dataset can be, relative to gamma
SAME_GAMMA = 1e-6


def twin_name(name):
    """Return the name of the same dataset on means, or None for a dataset on means."""
    sector, subsector, layer = name.split("__")
    for ending in ("_country_draws", "_draws"):
        if subsector.endswith(ending):
            means = subsector[: -len(ending)] + ("_country_means" if "country" in ending else "")
            return "__".join([sector, means, layer])
    return None


def twin_problems(results, of_means, means):
    """
    Return the problems of the results of a dataset fitted on every draw
    beside those of the same dataset on means, None when they are not there.
    """
    of_means = of_means or {}
    problems = []
    for key, said in (("gamma", "gamma"), ("gamma_se", "the standard error of gamma")):
        if key not in of_means or results.get(key) != of_means[key]:
            problems.append(f"{said} {results.get(key)} is not that of {means} ({of_means.get(key)})")
    if "gamma_quantiles" not in of_means or results.get("gamma_quantiles") != of_means["gamma_quantiles"]:
        problems.append(f"the quantiles of gamma are not those of {means}")
    if (results.get("gamma_fitted") or {}).get("gamma") is None:
        problems.append("no gamma fitted on the draws")
    return problems


def check(place, version, runs, manifest, names):
    """Return the lines of the report and whether a dataset has a problem."""
    import pandas as pd

    lines, worst, gammas, shapes = [], 0, {}, []
    listed = {entry["file"] for entry in json.loads(Path(manifest).read_text())["files"]}
    inputs = str(Path(place) / "inputs") + "/"
    for run, preset in runs.items():
        folder = Path(place) / "parameters" / run
        lines.append(f"\nthe {run} run, {folder}")
        lines.append(
            f"{'dataset':<52} {'gamma':>10} {'SE':>9} {'regions':>8} {'rows':>8} "
            f"{'not a number':>12}  {'class':<9} {'flag':<5} {'preset':<7} problems"
        )
        for name in names:
            files = {kind: folder / f"{name}__{kind}" for kind in KINDS}
            there = sum(path.exists() for path in files.values())
            if there < len(KINDS):
                lines.append(f"{name:<52} NOT COMPLETE: {there} of {len(KINDS)} files")
                worst = 1
                continue
            results = json.loads(files["global_results.json"].read_text())
            metadata = json.loads(files["metadata.json"].read_text())
            table = pd.read_csv(files["regional_parameters.csv"])
            problems, notes = [], []

            means = twin_name(name)
            if means:
                twin = folder / f"{means}__global_results.json"
                of_means = json.loads(twin.read_text()) if twin.exists() else None
                problems += twin_problems(results, of_means, means)
            fitted = results.get("gamma_fitted") or results
            gammas.setdefault(name, {})[run] = fitted["gamma"]
            if "gamma_fitted" in results:
                notes.append(f"gamma fixed at {results['gamma']:g}, SE {results['gamma_se']:.2g}")

            per_region = table.groupby("region").size()
            if list(table.columns) != COLUMNS:
                problems.append("columns are not the 13")
            if not (per_region == ROWS_PER_REGION).all():
                problems.append(f"not {ROWS_PER_REGION} rows per region")
            empty = table.drop(columns="region").isna().sum()
            if empty.sum():
                problems.append(
                    "not a number in " + ", ".join(f"{c} ({n})" for c, n in empty.items() if n)
                )
            fitted_with = metadata["estimation"].get("constraint_preset")
            if fitted_with != preset:
                problems.append(f"fitted with the preset {fitted_with}")
            if metadata.get("flexdamage_version") != version:
                problems.append(f"written by version {metadata.get('flexdamage_version')}")
            source = str(metadata["data"]["source"])
            if not source.startswith(inputs) or "inputs/" + source[len(inputs):] not in listed:
                problems.append("its input is not in the manifest")
            band = results.get("gamma_band") or {}
            if band.get("flag"):
                notes.append("flagged")
            worst = max(worst, 1 if problems else 0)
            lines.append(
                f"{name:<52} {fitted['gamma']:>10.5f} {fitted['gamma_se']:>9.2g} "
                f"{len(per_region):>8,} {len(table):>8,} {int(empty.sum()):>12,}  "
                f"{str(band.get('class')):<9} {str(band.get('flag')):<5} {str(fitted_with):<7} "
                + ". ".join(problems + notes)
            )
            if "quantile" in table.columns:
                middle = table[(table["quantile"] - 0.5).abs() < 1e-9]
                sector = metadata["sector"]
                shapes.append((sector["name"], sector.get("layer"),
                               sector.get("resolution") or "ir", run, middle))
        lines.append(f"\n{len(names)} datasets expected in the {run} run")

    first = list(runs)[0]
    both = [name for name, by_run in gammas.items() if len(by_run) == len(runs)]
    spread = {
        name: max(abs(gammas[name][run] - gammas[name][first]) for run in runs)
        / (abs(gammas[name][first]) or 1.0)
        for name in both
    }
    apart = [name for name in both if spread[name] > SAME_GAMMA]
    lines.append(
        f"\nthe runs of a dataset have the same fitted gamma: {len(both) - len(apart)} of {len(both)}, "
        f"the largest relative difference {max(spread.values(), default=0.0):.1e}"
        + (f". Not the same: {', '.join(apart)}" if apart else "")
    )
    worst = max(worst, 1 if apart else 0)

    lines.append("\nalpha and beta at the central quantile, by sector, layer, resolution and run")
    lines.append(
        f"{'sector':<18} {'layer':<9} {'res':<8} {'run':<14} {'datasets':>8} {'regions':>8} "
        f"{'median alpha':>13} {'median beta':>12} {'beta < 0':>9} {'beta = 0':>9} {'beta > 0':>9}"
    )
    groups = {}
    for sector, layer, resolution, run, middle in shapes:
        groups.setdefault((sector, str(layer), resolution, run), []).append(middle)
    order = list(runs)
    for key in sorted(groups, key=lambda k: (k[:3], order.index(k[3]))):
        rows = pd.concat(groups[key])
        beta = rows["beta"]
        lines.append(
            f"{key[0]:<18} {key[1]:<9} {key[2]:<8} {key[3]:<14} {len(groups[key]):>8} "
            f"{len(rows):>8,} {rows['alpha'].median():>13.4g} {beta.median():>12.4g} "
            f"{(beta < 0).mean():>9.2f} {(beta == 0).mean():>9.2f} {(beta > 0).mean():>9.2f}"
        )
    lines.append("\nnothing to report" if not worst else "\nsee the column problems above")
    return lines, worst


def main():
    parser = argparse.ArgumentParser(description="Check the results of a release")
    parser.add_argument("--place", required=True, help="Place of the release")
    parser.add_argument("--version", required=True, help="Version the files must be written by")
    parser.add_argument("--runs", nargs="+", required=True, help="Each run and its preset, RUN=PRESET")
    parser.add_argument("--manifest", required=True, help="MANIFEST.json of the inputs")
    parser.add_argument("--out", required=True, help="Report to write")
    parser.add_argument("names", nargs="+", help="Datasets of the release")
    args = parser.parse_args()

    runs = dict(pair.split("=", 1) for pair in args.runs)
    lines, worst = check(args.place, args.version, runs, args.manifest, sorted(args.names))
    text = "\n".join(lines).lstrip("\n") + "\n"
    print(text, end="")
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(text)
    return worst


if __name__ == "__main__":
    sys.exit(main())
