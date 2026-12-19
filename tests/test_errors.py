"""
Tests for error term computation (rho, zeta, eta).
"""

import duckdb
import numpy as np
import pandas as pd
import pytest
import yaml

from flexdamage import FlexDamagePipeline
from flexdamage.build.standardize import standardize, load_standardized
from flexdamage.config import load_config
from flexdamage.estimation.regional import fit_regional_polynomials
from flexdamage.estimation.errors import compute_all_error_terms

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
