#!/usr/bin/env python
"""
Write a made-up input table for the small release of the tests.

The table has the path and the columns that the configs of the repository
read for it, with a few regions, years and scenarios, so the workflow can
run from the tables to the archive in minutes on a laptop. A table on means
has one row per region, year, rcp, ssp and income model. A table on every
draw has one row per climate model as well, and the same scenarios.

The outcome is (a T + b T^2) Y^0.3 with a little noise, a and b by region.
Nothing here is a projection.

Usage: test_inputs.py --configs DIR --path PATH --out FILE
"""

import argparse
import sys
import zlib
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import release  # noqa: E402

YEARS = range(2020, 2100, 4)
RCPS = {"rcp45": 0.025, "rcp85": 0.05}
SSPS = {"SSP2": 1.0, "SSP3": 0.7}
MODELS = {"low": 0.9, "high": 1.1}
GCMS = {"gcm_a": 0.9, "gcm_b": 1.0, "gcm_c": 1.15}
REGIONS = {"ir": 12, "country": 4}


def table(datasets, seed):
    """Return the made-up table that a group of datasets reading one input need."""
    rng = np.random.default_rng(seed)
    resolution, sample = datasets[0]["resolution"], datasets[0]["sample"]
    names = [f"R{i:02d}" for i in range(REGIONS[resolution])]
    gcms = GCMS if sample == "draws" else {"mean": 1.0}
    index = pd.MultiIndex.from_product(
        [RCPS, SSPS, MODELS, gcms, YEARS, names],
        names=["rcp", "ssp", "model", "gcm", "year", "region"],
    )
    frame = index.to_frame(index=False)
    region = frame["region"].str[1:].astype(int)
    elapsed = frame["year"] - 2005
    warming = elapsed * frame["rcp"].map(RCPS) * frame["gcm"].map(gcms) + 0.02 * region
    frame["gdppc"] = (
        (2000 + 1500 * region) * frame["ssp"].map(SSPS) * frame["model"].map(MODELS)
        * (1 + 0.02 * elapsed)
    )
    frame["pop"] = 1e5 * (1 + region) * (1 + 0.005 * elapsed)
    if sample == "means":
        frame = frame.drop(columns="gcm")

    for dataset in datasets:
        config = yaml.safe_load(Path(dataset["config"]).read_text())
        columns = config["data"]["columns"]
        # the columns of the same subsector in its other configs are made once
        if columns["y"] in frame.columns:
            continue
        a, b = 0.4 + 0.05 * region, 0.03 + 0.004 * region
        noise = rng.normal(0, 0.05, len(frame))
        frame[columns["y"]] = (a * warming + b * warming**2 + noise) * frame["gdppc"] ** 0.3
        for key, value in (("temperature", warming), ("income", frame["gdppc"]),
                           ("weight", frame["pop"])):
            if columns[key] not in frame.columns:
                frame[columns[key]] = value
        if columns.get("cluster") and columns["cluster"] not in frame.columns:
            frame[columns["cluster"]] = "G" + (region % 3).astype(str)
        if columns.get("sdev") and columns["sdev"] not in frame.columns:
            frame[columns["sdev"]] = 0.01
    return frame


def main():
    parser = argparse.ArgumentParser(description="Write a made-up input table for the tests")
    parser.add_argument("--configs", required=True, help="Folder of the configs")
    parser.add_argument("--path", required=True, help="Path of the table under the inputs folder")
    parser.add_argument("--out", required=True, help="Table to write")
    args = parser.parse_args()

    datasets = [d for d in release.read_datasets(args.configs) if d["source"] == args.path]
    if not datasets:
        print(f"no config reads {args.path}", file=sys.stderr)
        return 1
    # the same seed for the tables of a sector and layer, so means and draws tell the same story
    seed = zlib.crc32(f"{datasets[0]['sector']}/{datasets[0]['layer']}".encode())
    frame = table(datasets, seed)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    frame.to_parquet(out, index=False)
    print(f"{out}: {len(frame):,} rows, {len(frame.columns)} columns, made up")
    return 0


if __name__ == "__main__":
    sys.exit(main())
