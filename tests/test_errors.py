"""
Tests for error term computation (rho, zeta, eta).
"""

import json
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
import pytest
import yaml

from flexdamage import FlexDamagePipeline
from flexdamage.build.standardize import standardize, load_standardized
from flexdamage.config import load_config
from flexdamage.estimation.regional import fit_regional_polynomials
from flexdamage.estimation.errors import (
    compute_all_error_terms,
    error_terms_from_sums,
    global_residuals_from_means,
)

from conftest import TRUE_GAMMA


def error_terms(test_config, temp_dir, gamma=TRUE_GAMMA, sdev="sdev"):
    """Fit the regions and their error terms on the test data, with or without the spread column."""
    test_config["data"]["columns"]["sdev"] = sdev
    config_path = temp_dir / "config.yaml"
    config_path.write_text(yaml.dump(test_config))
    config = load_config(config_path)
    std_path = standardize(config, temp_dir / "std.parquet")
    con = duckdb.connect()
    try:
        load_standardized(con, std_path)
        regional = fit_regional_polynomials(con, gamma, config)
        errors = compute_all_error_terms(con, regional, gamma, config)
    finally:
        con.close()
    return regional.sort_values("region", ignore_index=True), errors.sort_values(
        "region", ignore_index=True
    )


def by_hand(temp_dir, regional, with_spread):
    """Compute zeta, eta and rsqr2 of each region with numpy, from the standardized data."""
    data = pd.read_parquet(temp_dir / "std.parquet")
    rows = []
    for _, fitted in regional.iterrows():
        group = data[data["region"] == fitted["region"]]
        scale = np.exp(-TRUE_GAMMA * group["log_income"])
        T = group["T"]
        curve = fitted["intercept"] + fitted["alpha"] * T + fitted["beta"] * T**2
        residual = group["y"] * scale - curve
        spread = group["sdev"].fillna(0) * scale if with_spread else 0.0
        error = np.sqrt(residual**2 + spread**2)
        zeta = (T * error).sum() / (T**2).sum()
        ssr = ((error - zeta * T) ** 2).sum()
        rows.append({
            "region": fitted["region"],
            "zeta": zeta,
            "eta": np.sqrt(ssr / (len(group) - 1)),
            "rsqr2": 1 - ssr / (error**2).sum(),
        })
    return pd.DataFrame(rows)


def flatten_region(test_config, region="REG_C"):
    """Set the outcome of one region to zero in every row of the test data."""
    source = test_config["data"]["source"]
    data = pd.read_csv(source)
    data.loc[data["region"] == region, test_config["data"]["columns"]["y"]] = 0.0
    data.to_csv(source, index=False)


class TestNoVariation:
    """Tests for a region whose outcome has no variation."""

    def test_region_without_variation_has_rho_zero(self, test_config, temp_dir):
        """Test that a region whose outcome is zero everywhere gets rho 0 and is marked."""
        flatten_region(test_config)
        _, errors = error_terms(test_config, temp_dir, sdev=None)
        errors = errors.set_index("region")

        assert errors["no_variation"].to_dict() == {"REG_A": False, "REG_B": False, "REG_C": True}
        assert errors.loc["REG_C", ["rho", "zeta", "eta"]].tolist() == [0, 0, 0]
        others = errors.loc[["REG_A", "REG_B"], "rho"]
        assert np.isfinite(others).all() and (others != 0).all()

    def test_default_data_has_no_region_without_variation(self, test_config, temp_dir):
        """Test that no region of the test data is marked, and rho is as before."""
        _, errors = error_terms(test_config, temp_dir)

        assert not errors["no_variation"].any()
        assert np.isfinite(errors["rho"]).all() and (errors["rho"] != 0).all()

    @pytest.mark.parametrize("flat, expected", [(True, 1), (False, 0)])
    def test_metadata_counts_regions_without_variation(self, test_config, temp_dir, flat, expected):
        """Test that a run writes rho 0 for such a region and counts it in the metadata."""
        if flat:
            flatten_region(test_config)
        test_config["data"]["columns"]["sdev"] = None
        config_path = temp_dir / "config.yaml"
        config_path.write_text(yaml.dump(test_config))
        summary = FlexDamagePipeline(config_path).run()

        df = pd.read_csv(summary["output_csv"])
        metadata = json.loads(Path(summary["output_metadata_json"]).read_text())

        assert not df.drop(columns="region").isna().any().any()
        assert (df.loc[df["region"] == "REG_C", "rho"] == 0).all() == flat
        assert metadata["output_stats"]["n_no_variation_regions"] == expected


class TestMemberSpread:
    """Tests for the member spread column in the error terms."""

    @pytest.mark.parametrize("sdev", ["sdev", None])
    def test_error_terms_equal_hand_computation(self, test_config, temp_dir, sdev):
        """Test that zeta, eta and rsqr2 are those computed by hand, with the spread and without."""
        regional, errors = error_terms(test_config, temp_dir, sdev=sdev)
        expected = by_hand(temp_dir, regional, with_spread=sdev is not None)

        assert errors["region"].tolist() == expected["region"].tolist()
        for column in ["zeta", "eta", "rsqr2"]:
            assert errors[column].to_numpy() == pytest.approx(expected[column].to_numpy(), rel=1e-9)

    def test_member_spread_changes_zeta_and_eta_alone(self, test_config, temp_dir):
        """Test that the spread column moves zeta and eta and leaves rho as it is."""
        _, with_spread = error_terms(test_config, temp_dir, sdev="sdev")
        _, without = error_terms(test_config, temp_dir, sdev=None)

        for column in ["zeta", "eta"]:
            assert not np.allclose(with_spread[column], without[column], rtol=1e-9, atol=0)
        assert with_spread["rho"].to_numpy() == pytest.approx(without["rho"].to_numpy())


class TestErrorTermsStop:
    """Tests that error terms that cannot be computed stop the run."""

    def test_error_terms_without_a_number_are_refused(self, test_config, temp_dir):
        """Test that a gamma that overflows the normalized outcome stops the computation."""
        with pytest.raises(RuntimeError, match="Error terms cannot be computed at gamma -80"):
            error_terms(test_config, temp_dir, gamma=-80.0)

    def test_region_without_error_terms_is_refused(self, test_config, temp_dir):
        """Test that a region of the regional fit with no error terms stops the computation."""
        test_config["data"]["columns"]["sdev"] = None
        config_path = temp_dir / "config.yaml"
        config_path.write_text(yaml.dump(test_config))
        config = load_config(config_path)
        std_path = standardize(config, temp_dir / "std.parquet")
        con = duckdb.connect()
        try:
            load_standardized(con, std_path)
            regional = fit_regional_polynomials(con, TRUE_GAMMA, config)
            other = regional.iloc[[0]].assign(region="REG_NOT_IN_DATA")
            message = "for 1 regions, the first: \\['REG_NOT_IN_DATA'\\]"
            with pytest.raises(RuntimeError, match=message):
                compute_all_error_terms(con, pd.concat([regional, other]), TRUE_GAMMA, config)
        finally:
            con.close()

    def test_pipeline_stops_without_error_terms(self, test_config, temp_dir):
        """Test that the pipeline stops and writes no file when the error terms have no number."""
        test_config["estimation"]["gamma"]["fixed"] = -80.0
        config_path = temp_dir / "config.yaml"
        config_path.write_text(yaml.dump(test_config))

        with pytest.raises(RuntimeError, match="Error terms cannot be computed"):
            FlexDamagePipeline(config_path).run()

        assert not (temp_dir / "test__synthetic__regional_parameters.csv").exists()


class TestErrorTerms:
    """Tests for error term computation."""

    def test_error_terms_output_columns(self, test_config_path, temp_dir):
        """Test that output has all required columns."""
        config = load_config(test_config_path)
        std_path = standardize(config, temp_dir / "std.parquet")

        con = duckdb.connect()
        try:
            load_standardized(con, std_path)

            # First fit regional
            regional = fit_regional_polynomials(con, TRUE_GAMMA, config)

            # Then compute error terms
            errors = compute_all_error_terms(con, regional, TRUE_GAMMA, config)

            required = ["region", "rho", "zeta", "eta", "rsqr2"]
            for col in required:
                assert col in errors.columns, f"Missing column: {col}"

        finally:
            con.close()

    def test_error_terms_returns_all_regions(self, test_config_path, temp_dir):
        """Test that all regions are returned."""
        config = load_config(test_config_path)
        std_path = standardize(config, temp_dir / "std.parquet")

        con = duckdb.connect()
        try:
            load_standardized(con, std_path)

            regional = fit_regional_polynomials(con, TRUE_GAMMA, config)
            errors = compute_all_error_terms(con, regional, TRUE_GAMMA, config)

            # Should have all regions from regional
            regional_regions = set(regional["region"])
            error_regions = set(errors["region"])

            # Error computation may drop some regions with insufficient data
            assert error_regions.issubset(regional_regions)
            assert len(error_regions) > 0

        finally:
            con.close()

    def test_rho_in_valid_range(self, test_config_path, temp_dir):
        """Test that rho (correlation) is in [-1, 1]."""
        config = load_config(test_config_path)
        std_path = standardize(config, temp_dir / "std.parquet")

        con = duckdb.connect()
        try:
            load_standardized(con, std_path)

            regional = fit_regional_polynomials(con, TRUE_GAMMA, config)
            errors = compute_all_error_terms(con, regional, TRUE_GAMMA, config)

            assert (errors["rho"] >= -1).all()
            assert (errors["rho"] <= 1).all()

        finally:
            con.close()

    def test_eta_non_negative(self, test_config_path, temp_dir):
        """Test that eta (std dev) is non-negative."""
        config = load_config(test_config_path)
        std_path = standardize(config, temp_dir / "std.parquet")

        con = duckdb.connect()
        try:
            load_standardized(con, std_path)

            regional = fit_regional_polynomials(con, TRUE_GAMMA, config)
            errors = compute_all_error_terms(con, regional, TRUE_GAMMA, config)

            assert (errors["eta"] >= 0).all()

        finally:
            con.close()

    def test_rsqr2_in_valid_range(self, test_config_path, temp_dir):
        """Test that rsqr2 is in [0, 1]."""
        config = load_config(test_config_path)
        std_path = standardize(config, temp_dir / "std.parquet")

        con = duckdb.connect()
        try:
            load_standardized(con, std_path)

            regional = fit_regional_polynomials(con, TRUE_GAMMA, config)
            errors = compute_all_error_terms(con, regional, TRUE_GAMMA, config)

            assert (errors["rsqr2"] >= 0).all()
            assert (errors["rsqr2"] <= 1).all()

        finally:
            con.close()

    def test_error_terms_merge_with_regional(self, test_config_path, temp_dir):
        """Test that error terms can be merged with regional results."""
        config = load_config(test_config_path)
        std_path = standardize(config, temp_dir / "std.parquet")

        con = duckdb.connect()
        try:
            load_standardized(con, std_path)

            regional = fit_regional_polynomials(con, TRUE_GAMMA, config)
            errors = compute_all_error_terms(con, regional, TRUE_GAMMA, config)

            # Merge should work
            merged = regional.merge(errors, on="region", how="left")

            # Should have all columns
            assert "alpha" in merged.columns
            assert "beta" in merged.columns
            assert "rho" in merged.columns
            assert "zeta" in merged.columns
            assert "eta" in merged.columns

        finally:
            con.close()


TERMS = ["rho", "zeta", "eta", "rsqr2"]


def add_over_parts(terms, keys, parts, lowest=(), highest=()):
    """Add the terms by key in each part of the rows, then add the parts."""
    how = {c: "sum" for c in terms.columns if c not in keys}
    how.update({c: "min" for c in lowest})
    how.update({c: "max" for c in highest})
    part = np.arange(len(terms)) % parts
    partials = [
        terms[part == p].groupby(keys, as_index=False, dropna=False).agg(how) for p in range(parts)
    ]
    return pd.concat(partials).groupby(keys, as_index=False, dropna=False).agg(how)


def global_means(data, parts):
    """Add the weighted sums of the global fit by year and scenario over parts of the rows."""
    terms = pd.DataFrame({
        "year": data["year"],
        "scenario": data["scenario"],
        "sum_w": data["w"],
        "sum_wy": data["w"] * data["y"],
        "sum_wT": data["w"] * data["T"],
        "sum_wgdp": data["w"] * np.exp(data["log_income"]),
    })
    return add_over_parts(terms, ["year", "scenario"], parts)


def error_sums(data, regional, global_resids, gamma, parts):
    """Add the sums of the error terms by region over parts of the rows."""
    rows = data.merge(regional[["region", "intercept", "alpha", "beta"]], on="region")
    rows = rows.merge(global_resids, on=["year", "scenario"])
    scale = np.exp(-gamma * rows["log_income"])
    T = rows["T"]
    r = rows["y"] * scale - (rows["intercept"] + rows["alpha"] * T + rows["beta"] * T * T)
    g = rows["global_resid"]
    E = np.sqrt(r**2 + (rows["sdev"].fillna(0) * scale) ** 2)
    terms = pd.DataFrame({
        "region": rows["region"],
        "n": 1,
        "sum_r": r,
        "sum_g": g,
        "sum_rr": r * r,
        "sum_gg": g * g,
        "sum_rg": r * g,
        "min_r": r,
        "max_r": r,
        "sum_TE": T * E,
        "sum_TT": T * T,
        "sum_EE": E * E,
    })
    return add_over_parts(terms[np.isfinite(E)], ["region"], parts, ["min_r"], ["max_r"])


def both_ways(test_config, temp_dir, parts=1, gamma=TRUE_GAMMA, min_observations=10):
    """Compute the error terms with the query and from sums, sorted by region."""
    test_config["estimation"]["regional"]["min_observations"] = min_observations
    config_path = temp_dir / "config.yaml"
    config_path.write_text(yaml.dump(test_config))
    config = load_config(config_path)
    std_path = standardize(config, temp_dir / "std.parquet")
    data = pd.read_parquet(std_path)
    con = duckdb.connect()
    try:
        load_standardized(con, std_path)
        regional = fit_regional_polynomials(con, gamma, config)
        global_resids = global_residuals_from_means(global_means(data, parts), gamma)
        sums = error_sums(data, regional, global_resids, gamma, parts)
        by_query = compute_all_error_terms(con, regional, gamma, config)
        resids_of_query = con.execute("SELECT * FROM global_resids").df()
    finally:
        con.close()
    from_sums = error_terms_from_sums(sums, regional, gamma)
    return (
        by_query.sort_values("region", ignore_index=True),
        from_sums.sort_values("region", ignore_index=True),
        resids_of_query,
        global_resids,
    )


class TestErrorsFromSums:
    """Tests for the error terms from sums by region and from weighted sums by year and scenario."""

    @pytest.mark.parametrize("sdev", ["sdev", None])
    @pytest.mark.parametrize("scenarios", [True, False])
    @pytest.mark.parametrize("flat", [True, False])
    @pytest.mark.parametrize("parts", [1, 7])
    def test_error_terms_match_sql(self, test_config, temp_dir, sdev, scenarios, flat, parts):
        """Test that the error terms from sums added over parts of the rows equal the query's."""
        test_config["data"]["columns"]["sdev"] = sdev
        if not scenarios:
            test_config["data"]["columns"]["scenario_columns"] = []
        if flat:
            flatten_region(test_config)

        by_query, from_sums, _, _ = both_ways(test_config, temp_dir, parts)

        assert from_sums.columns.tolist() == by_query.columns.tolist()
        assert from_sums["region"].tolist() == by_query["region"].tolist()
        assert from_sums["no_variation"].tolist() == by_query["no_variation"].tolist()
        assert by_query["no_variation"].tolist() == [False, False, flat]
        for column in TERMS:
            scale = np.abs(by_query[column]).max() or 1.0
            assert np.abs(from_sums[column] - by_query[column]).max() <= 1e-10 * scale, column

    @pytest.mark.parametrize("scenarios", [True, False])
    def test_global_fit_from_means(self, test_config, temp_dir, scenarios):
        """Test that the global residuals from weighted sums equal those of the query."""
        if not scenarios:
            test_config["data"]["columns"]["scenario_columns"] = []

        _, _, by_query, from_means = both_ways(test_config, temp_dir, parts=7)

        keys = ["year", "scenario"]
        by_query = by_query.sort_values(keys, ignore_index=True)
        from_means = from_means.sort_values(keys, ignore_index=True)
        assert len(from_means) == (160 if scenarios else 40)
        assert from_means["year"].tolist() == by_query["year"].tolist()
        scenarios_of_query = by_query["scenario"].fillna("").tolist()
        assert from_means["scenario"].fillna("").tolist() == scenarios_of_query
        scale = np.abs(by_query["global_resid"]).max()
        difference = np.abs(from_means["global_resid"] - by_query["global_resid"]).max()
        assert difference <= 1e-10 * scale

    def test_missing_region_raises(self, test_config, temp_dir):
        """Test that a region with fewer than 3 rows stops the computation, as in the query."""
        source = test_config["data"]["source"]
        data = pd.read_csv(source)
        few = data[data["region"] == "REG_C"].index[2:]
        data.drop(index=few).to_csv(source, index=False)
        message = "for 1 regions, the first: \\['REG_C'\\]"

        test_config["estimation"]["regional"]["min_observations"] = 1

        with pytest.raises(RuntimeError, match=message):
            error_terms(test_config, temp_dir)
        with pytest.raises(RuntimeError, match=message):
            both_ways(test_config, temp_dir, min_observations=1)

    def test_no_number_raises(self, test_config, temp_dir):
        """Test that a gamma that overflows the normalized outcome stops the global fit."""
        test_config["estimation"]["regional"]["min_observations"] = 10
        config_path = temp_dir / "config.yaml"
        config_path.write_text(yaml.dump(test_config))
        config = load_config(config_path)
        data = pd.read_parquet(standardize(config, temp_dir / "std.parquet"))

        with pytest.raises(RuntimeError, match="Error terms cannot be computed at gamma -80"):
            global_residuals_from_means(global_means(data, 1), -80.0)
