"""
Baseline tests for version 1.3.1.

The tests run the pipeline on a small synthetic dataset and compare the outputs with
the reference results in tests/baseline/v1_3_1. These are the results version 1.3.1
gives. They are a record of that version, not correct results, so a failing test means
that the results changed. There are two cases: the toy configuration with its concave
constraint (beta max 0) and the same configuration with the convex one (beta min 0).
When a change is meant to alter the results, update the reference with
scripts/regenerate_baseline.py.
"""

import json
import sys
from pathlib import Path
from unittest import mock

import numpy as np
import pandas as pd
import pytest
import yaml

from flexdamage import pipeline
from flexdamage.export.parameters import PARAMETER_COLUMNS

BASELINE_DIR = Path(__file__).parent / "baseline" / "v1_3_1"
CASES = ["concave", "convex"]

# Largest absolute difference allowed on any field
TOLERANCE = 1e-10

# Python 3.10 installs an older pyfixest that gives slightly different standard errors
# The gamma quantiles and the regional fields are computed from them and get the same tolerance
SE_TOLERANCE = 1e-6 if sys.version_info < (3, 11) else TOLERANCE
SE_KEYS = ["gamma_se", "gamma_se_hc1", "gamma_se_clustered", "gamma_quantiles"]

# One worker fits the quantiles in turn, two fit them in separate processes
WORKERS = [1, 2]


def run_case(case: str, workdir: Path, workers: int = 1):
    """Run one case and return the regional table, the global results and the summary."""
    config = yaml.safe_load((BASELINE_DIR / case / "config.yaml").read_text())
    config["execution"]["workers"] = workers

    # The dataset is stored as CSV and the toy configuration reads parquet, so convert it here
    # float() reads every stored value back exactly
    columns = config["data"]["columns"]
    exact = {columns[key]: float for key in ("y", "temperature", "income", "weight")}
    data_path = Path(workdir) / config["data"]["source"]
    pd.read_csv(BASELINE_DIR / "synthetic.csv", converters=exact).to_parquet(data_path, index=False)

    config["data"]["source"] = str(data_path)
    config["output"] = {"results_dir": str(workdir), "parameters_dir": str(workdir)}
    config_path = Path(workdir) / "config.yaml"
    config_path.write_text(yaml.dump(config))

    # Keep the regional table at full precision, since the CSV export rounds it
    captured = {}
    export_parameters = pipeline.export_parameters

    def capture(regional, global_results, run_config):
        captured["regional"] = regional.copy()
        return export_parameters(regional, global_results, run_config)

    # The pipeline reads os.cpu_count() to set the DuckDB threads and to cap the workers
    # With one thread per worker the sums are added in the same order on every run
    with (
        mock.patch("os.cpu_count", return_value=workers),
        mock.patch.object(pipeline, "export_parameters", capture),
    ):
        summary = pipeline.FlexDamagePipeline(config_path).run()

    with open(summary["output_global_json"]) as f:
        global_results = json.load(f)
    return captured["regional"], global_results, summary


def sort_regional(regional: pd.DataFrame) -> pd.DataFrame:
    """Return the exported columns sorted by quantile and region."""
    return (
        regional[PARAMETER_COLUMNS]
        .sort_values(["gamma", "region"], kind="mergesort")
        .reset_index(drop=True)
    )


def max_abs_diff(actual, expected) -> float:
    """Return the largest absolute difference, counting NaN in the same place as equal."""
    actual = np.atleast_1d(np.asarray(actual, dtype=float))
    expected = np.atleast_1d(np.asarray(expected, dtype=float))
    if actual.shape != expected.shape:
        return np.inf
    diff = np.abs(actual - expected)
    diff[np.isnan(actual) & np.isnan(expected)] = 0.0
    return np.inf if np.isnan(diff).any() else float(diff.max(initial=0.0))


@pytest.fixture(
    scope="module",
    params=[(case, workers) for case in CASES for workers in WORKERS],
    ids=lambda param: f"{param[0]}-workers{param[1]}",
)
def baseline_case(request, tmp_path_factory):
    """Run one case and load its reference results."""
    case, workers = request.param
    workdir = tmp_path_factory.mktemp(f"{case}-workers{workers}")
    regional, global_results, summary = run_case(case, workdir, workers)
    expected_regional = pd.read_csv(BASELINE_DIR / case / "regional_parameters.csv")
    with open(BASELINE_DIR / case / "global_results.json") as f:
        expected_global = json.load(f)
    return {
        "regional": regional,
        "global": global_results,
        "summary": summary,
        "expected_regional": expected_regional,
        "expected_global": expected_global,
    }


class TestBaseline:
    """Tests that the pipeline reproduces the reference results from 1.3.1."""

    def test_baseline_global_results_match(self, baseline_case):
        """Test that every global result matches the reference value."""
        actual = baseline_case["global"]
        expected = baseline_case["expected_global"]

        assert list(actual) == list(expected)
        for key, value in expected.items():
            if isinstance(value, int):
                assert actual[key] == value, key
            else:
                tolerance = SE_TOLERANCE if key in SE_KEYS else TOLERANCE
                assert max_abs_diff(actual[key], value) <= tolerance, key

    def test_baseline_regional_parameters_match(self, baseline_case):
        """Test that every regional parameter matches the reference value."""
        actual = sort_regional(baseline_case["regional"])
        expected = baseline_case["expected_regional"]

        assert list(expected.columns) == PARAMETER_COLUMNS
        assert actual["region"].tolist() == expected["region"].tolist()
        for column in PARAMETER_COLUMNS[1:]:
            assert max_abs_diff(actual[column], expected[column]) <= SE_TOLERANCE, column

    def test_baseline_csv_is_rounded_regional_table(self, baseline_case):
        """Test that the exported CSV is the regional table at 10 significant digits."""
        written = Path(baseline_case["summary"]["output_csv"]).read_text()
        regional = baseline_case["regional"][PARAMETER_COLUMNS]

        assert written == regional.to_csv(index=False, float_format="%.10g")
