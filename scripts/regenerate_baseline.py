#!/usr/bin/env python3
"""
Update the reference results in tests/baseline/v1_3_1.

tests/test_baseline.py runs the pipeline on a small synthetic dataset and compares the
outputs with these reference results. Run this script only when a change is meant to
alter the results, and say in that change why they move.

Each case is a config.yaml run on synthetic.csv. The dataset was drawn once with a
fixed seed and is kept as a file, so it does not depend on the numpy version. Pass
--data to draw it again.

The script runs the code in src/ of this checkout. Use Python 3.11 or later, because
Python 3.10 installs an older pyfixest that gives slightly different standard errors.

Usage:
    python scripts/regenerate_baseline.py
    python scripts/regenerate_baseline.py --data
"""

import argparse
import json
import sys
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd

# Add src and tests to path
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).parent.parent / "tests"))

from test_baseline import BASELINE_DIR, CASES, run_case, sort_regional

SEED = 20261127

# (rcp, ssp, warming per year, log income growth per year)
SCENARIOS = [
    ("rcp45", "SSP2", 0.02, 0.015),
    ("rcp85", "SSP3", 0.05, 0.008),
    ("rcp85", "SSP5", 0.05, 0.025),
]


def make_dataset(seed: int = SEED) -> pd.DataFrame:
    """Draw the synthetic dataset: 12 regions, 40 years and 3 scenarios."""
    rng = np.random.default_rng(seed)
    years = np.arange(2020, 2060)
    t = years - years[0]
    frames = []
    for i in range(12):
        # The curvature alternates in sign, so each constraint binds in half of the regions
        curvature = (-1) ** i * rng.uniform(0.15, 0.3)
        intercept = rng.uniform(-0.5, 0.5)
        slope = rng.uniform(-0.3, 0.3)
        base_temperature = rng.uniform(-1.0, 1.0)
        base_income = rng.uniform(8.5, 10.0)
        population = rng.uniform(1e5, 5e6)
        for rcp, ssp, warming, growth in SCENARIOS:
            temperature = base_temperature + warming * t + rng.normal(0, 0.4, len(t))
            log_income = base_income + growth * t + rng.normal(0, 0.05, len(t))
            y = (
                0.3 * log_income
                + intercept
                + slope * temperature
                + curvature * temperature**2
                + rng.normal(0, 0.05, len(t))
            )
            frames.append(
                pd.DataFrame(
                    {
                        "region": f"R{i + 1:02d}",
                        "year": years,
                        "log_yield_impact": y,
                        "temperature_anomaly": temperature,
                        "gdppc": np.exp(log_income),
                        "pop": population * (1 + 0.01 * t),
                        "rcp": rcp,
                        "ssp": ssp,
                    }
                )
            )
    return pd.concat(frames, ignore_index=True)


def main():
    parser = argparse.ArgumentParser(description="Update the reference results")
    parser.add_argument("--data", action="store_true", help="draw the synthetic dataset again")
    args = parser.parse_args()

    data_path = BASELINE_DIR / "synthetic.csv"
    if args.data or not data_path.exists():
        make_dataset().to_csv(data_path, index=False, float_format="%.17g")
        print(f"Wrote {data_path}")

    for case in CASES:
        with tempfile.TemporaryDirectory() as workdir:
            regional, global_results, _ = run_case(case, Path(workdir))

        # Each case needs rows where the constraint applies and rows where it does not
        clipped = int((regional["beta"] == 0).sum())
        if not 0 < clipped < len(regional):
            message = f"{case}: beta is clipped in {clipped} of {len(regional)} rows"
            sys.exit(f"{message}, expected some but not all")

        sort_regional(regional).to_csv(
            BASELINE_DIR / case / "regional_parameters.csv", index=False, float_format="%.17g"
        )
        with open(BASELINE_DIR / case / "global_results.json", "w") as f:
            json.dump(global_results, f, indent=2)
            f.write("\n")
        print(f"{case}: {len(regional)} regional rows, gamma = {global_results['gamma']:.6f}")


if __name__ == "__main__":
    main()
