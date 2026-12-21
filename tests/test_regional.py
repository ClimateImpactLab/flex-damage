"""
Tests for regional polynomial estimation.
"""

import duckdb
import numpy as np
import pandas as pd
import pytest
import yaml

from flexdamage.build.standardize import standardize, load_standardized
from flexdamage.config import load_config
from flexdamage.estimation.regional import fit_regional_from_sums, fit_regional_polynomials

from conftest import TRUE_GAMMA, TRUE_PARAMS


class TestRegionalEstimation:
    """Tests for regional polynomial estimation."""

    def test_regional_returns_all_regions(self, test_config_path, temp_dir):
        """Test that all regions with sufficient data are returned."""
        config = load_config(test_config_path)
        std_path = standardize(config, temp_dir / "std.parquet")

        con = duckdb.connect()
        try:
            load_standardized(con, std_path)

            result = fit_regional_polynomials(con, TRUE_GAMMA, config)

            # Should have all 3 test regions
            regions = set(result["region"])
            assert "REG_A" in regions
            assert "REG_B" in regions
            assert "REG_C" in regions

        finally:
            con.close()

    def test_regional_output_columns(self, test_config_path, temp_dir):
        """Test that output has all required columns."""
        config = load_config(test_config_path)
        std_path = standardize(config, temp_dir / "std.parquet")

        con = duckdb.connect()
        try:
            load_standardized(con, std_path)

            result = fit_regional_polynomials(con, TRUE_GAMMA, config)

            required = ["region", "gamma", "intercept", "alpha", "beta",
                       "sigma11", "sigma12", "sigma22", "rsqr1", "n"]
            for col in required:
                assert col in result.columns, f"Missing column: {col}"

        finally:
            con.close()

    def test_regional_parameter_estimates(self, test_config_path, temp_dir):
        """Test that regional parameters are close to true values."""
        config = load_config(test_config_path)
        std_path = standardize(config, temp_dir / "std.parquet")

        con = duckdb.connect()
        try:
            load_standardized(con, std_path)

            result = fit_regional_polynomials(con, TRUE_GAMMA, config)

            for region, true in TRUE_PARAMS.items():
                row = result[result["region"] == region].iloc[0]

                # Check alpha (with tolerance based on magnitude)
                alpha_err = abs(row["alpha"] - true["alpha"])
                alpha_tol = max(50, abs(true["alpha"]) * 0.5)  # 50% or 50 units
                assert alpha_err < alpha_tol, (
                    f"{region}: alpha={row['alpha']:.2f}, true={true['alpha']:.2f}, "
                    f"error={alpha_err:.2f}, tol={alpha_tol:.2f}"
                )

                # Check beta (with tolerance based on magnitude)
                beta_err = abs(row["beta"] - true["beta"])
                beta_tol = max(5, abs(true["beta"]) * 0.5)
                assert beta_err < beta_tol, (
                    f"{region}: beta={row['beta']:.2f}, true={true['beta']:.2f}, "
                    f"error={beta_err:.2f}, tol={beta_tol:.2f}"
                )

        finally:
            con.close()

    def test_regional_r_squared(self, test_config_path, temp_dir):
        """Test that R² is in valid range."""
        config = load_config(test_config_path)
        std_path = standardize(config, temp_dir / "std.parquet")

        con = duckdb.connect()
        try:
            load_standardized(con, std_path)

            result = fit_regional_polynomials(con, TRUE_GAMMA, config)

            # R² should be between 0 and 1
            assert (result["rsqr1"] >= 0).all()
            assert (result["rsqr1"] <= 1).all()

        finally:
            con.close()

    def test_regional_variance_positive(self, test_config_path, temp_dir):
        """Test that variance estimates are non-negative."""
        config = load_config(test_config_path)
        std_path = standardize(config, temp_dir / "std.parquet")

        con = duckdb.connect()
        try:
            load_standardized(con, std_path)

            result = fit_regional_polynomials(con, TRUE_GAMMA, config)

            assert (result["sigma11"] >= 0).all()
            assert (result["sigma22"] >= 0).all()

        finally:
            con.close()


FITTED = ["gamma", "intercept", "alpha", "beta", "sigma11", "sigma12", "sigma22", "rsqr1"]
PRESETS = {
    "none": {"preset": "none"},
    "bounds": {
        "preset": "bounds",
        "bounds": [{"parameter": "beta", "type": "bounds", "min": -0.004, "max": 0.004}],
    },
    "rules": {
        "preset": "rules",
        "region_groups": {"file": "groups.csv"},
        "rules": [
            {"id": "first_convex", "type": "convex", "groups": ["first"]},
            {"id": "rising", "type": "monotone", "direction": "increasing", "range": [0, 2]},
            {"id": "second_alpha", "type": "coef_bound", "coefficient": "alpha", "max": 0.05,
             "groups": ["second"]},
        ],
    },
}


def regional_sums(std_path, gamma, parts):
    """Add the sums of the regional fit by region over parts of the rows."""
    data = pd.read_parquet(std_path)
    data = data[np.isfinite(data["y"]) & np.isfinite(data["log_income"]) & np.isfinite(data["T"])]
    T = data["T"]
    y_norm = data["y"] * np.exp(-gamma * data["log_income"])
    terms = pd.DataFrame({
        "region": data["region"],
        "n": 1,
        "sum_T": T,
        "sum_T2": T * T,
        "sum_T3": T * T * T,
        "sum_T4": T * T * T * T,
        "sum_y": y_norm,
        "sum_Ty": T * y_norm,
        "sum_T2y": T * T * y_norm,
        "sum_y2": y_norm**2,
    })
    part = np.arange(len(terms)) % parts
    partials = [terms[part == p].groupby("region", as_index=False).sum() for p in range(parts)]
    return pd.concat(partials).groupby("region", as_index=False).sum()


def fit_both_ways(test_config, temp_dir, constraints, parts=1, min_observations=10):
    """Fit the regions of the test data with the query and from the sums, sorted by region."""
    if "region_groups" in constraints:
        table = temp_dir / constraints["region_groups"]["file"]
        table.write_text("region,group\nREG_A,first\nREG_B,second\nREG_C,second\n")
        constraints = {**constraints, "region_groups": {"file": str(table)}}
    test_config["estimation"]["constraints"] = constraints
    test_config["estimation"]["regional"]["min_observations"] = min_observations
    config_path = temp_dir / "config.yaml"
    config_path.write_text(yaml.dump(test_config))
    config = load_config(config_path)
    std_path = standardize(config, temp_dir / "std.parquet")
    con = duckdb.connect()
    try:
        load_standardized(con, std_path)
        by_query = fit_regional_polynomials(con, TRUE_GAMMA, config)
    finally:
        con.close()
    sums = regional_sums(std_path, TRUE_GAMMA, parts)
    from_sums = fit_regional_from_sums(sums, TRUE_GAMMA, config)
    return (
        by_query.sort_values("region", ignore_index=True),
        from_sums.sort_values("region", ignore_index=True),
        sums,
    )


class TestRegionalFromSums:
    """Tests for the regional fit from a table of sums by region."""

    @pytest.mark.parametrize("preset", ["none", "bounds", "rules"])
    @pytest.mark.parametrize("parts", [1, 7])
    def test_fit_from_sums_matches_sql(self, test_config, temp_dir, preset, parts):
        """Test that the fit from sums added over parts of the rows equals the fit of the query."""
        by_query, from_sums, _ = fit_both_ways(test_config, temp_dir, PRESETS[preset], parts)

        assert from_sums.columns.tolist() == by_query.columns.tolist()
        assert from_sums["region"].tolist() == by_query["region"].tolist()
        assert from_sums["n"].tolist() == by_query["n"].tolist()
        assert from_sums["constrained"].tolist() == by_query["constrained"].tolist()
        assert by_query["constrained"].any() == (preset != "none")
        for column in FITTED:
            scale = np.abs(by_query[column]).max() or 1.0
            assert np.abs(from_sums[column] - by_query[column]).max() <= 1e-10 * scale, column

    def test_min_observations(self, test_config, temp_dir):
        """Test that a region with too few rows is left out of the fit from sums as of the query."""
        source = test_config["data"]["source"]
        data = pd.read_csv(source)
        few = data[data["region"] == "REG_C"].index[5:]
        data.drop(index=few).to_csv(source, index=False)

        by_query, from_sums, sums = fit_both_ways(test_config, temp_dir, PRESETS["none"])

        assert sums.set_index("region").loc["REG_C", "n"] == 5
        assert by_query["region"].tolist() == ["REG_A", "REG_B"]
        assert from_sums["region"].tolist() == ["REG_A", "REG_B"]

    def test_no_region_with_enough_rows(self, test_config, temp_dir):
        """Test that the fit from sums is empty when no region has enough rows."""
        by_query, from_sums, _ = fit_both_ways(
            test_config, temp_dir, PRESETS["none"], min_observations=1000
        )

        assert from_sums.empty and by_query.empty
        assert from_sums.columns.tolist() == by_query.columns.tolist()
