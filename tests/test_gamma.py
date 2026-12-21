"""
Tests for gamma estimation.
"""

import json
from pathlib import Path
from types import SimpleNamespace

import duckdb
import numpy as np
import pandas as pd
import pyfixest as pf
import pytest
import yaml

from flexdamage.build.standardize import standardize, load_standardized
from flexdamage.config import load_config
from flexdamage.estimation.gamma import _gamma_band, estimate_gamma

from conftest import TRUE_GAMMA

# Elasticity of |y| to income in the data of log_config
TRUE_ELASTICITY = -0.4


@pytest.fixture
def log_config(test_config, temp_dir) -> dict:
    """Config and data where log|y| is linear in log income, with both signs and five zero rows."""
    rng = np.random.default_rng(7)
    rows = []
    for i in range(8):
        for year in range(2020, 2060):
            for rcp in ["rcp45", "rcp85"]:
                sign = rng.choice([1, -1])
                T = rng.uniform(0, 4)
                log_income = rng.uniform(8, 12)
                log_abs_y = 0.5 * T + TRUE_ELASTICITY * log_income + rng.normal(0, 0.05)
                rows.append({
                    "region": f"REG_{i}",
                    "year": year,
                    "outcome": sign * np.exp(log_abs_y),
                    "temperature": T,
                    "temperature_other": T - 0.25,
                    "gdppc": np.exp(log_income),
                    "pop": rng.uniform(1e5, 1e7),
                    "rcp": rcp,
                    "group": f"GROUP_{i // 2}",
                })
    data = pd.DataFrame(rows)
    data.loc[:4, "outcome"] = 0.0
    path = temp_dir / "log_data.csv"
    data.to_csv(path, index=False)

    test_config["data"]["source"] = str(path)
    test_config["data"]["columns"] = {
        "y": "outcome",
        "temperature": "temperature",
        "income": "gdppc",
        "weight": "pop",
        "region": "region",
        "year": "year",
        "scenario_columns": ["rcp"],
    }
    test_config["estimation"]["gamma"]["dependent"] = "log_abs"
    return test_config


def direct_fit(config_dict, cluster="fe_group + year"):
    """The log|y| regression of a config written out with pandas, for comparison."""
    data = pd.read_csv(config_dict["data"]["source"])
    trim = config_dict["estimation"]["gamma"]["trim_percentile"]
    threshold = np.percentile(np.abs(data["outcome"]), 100 * trim)
    data = data[(np.abs(data["outcome"]) >= threshold) & (data["outcome"] != 0)].copy()
    data["y"] = np.log(np.abs(data["outcome"]))
    data["log_income"] = np.log(data["gdppc"])
    bins = np.floor(data["temperature"] / 0.5).astype(int).astype(str)
    sign = np.sign(data["outcome"]).astype(int).astype(str)
    data["fe_group"] = sign + "_" + data["region"] + "_" + bins
    model = pf.feols(
        "y ~ log_income | fe_group + year", data=data, weights="pop", vcov={"CRV1": cluster}
    )
    return float(model.coef().iloc[0]), float(model.se().iloc[0]), len(data)


def fit_gamma(config_dict, temp_dir):
    """Standardize the data of a config and run the gamma step on it."""
    config_path = temp_dir / "gamma_config.yaml"
    config_path.write_text(yaml.dump(config_dict))
    config = load_config(config_path)
    std_path = standardize(config, temp_dir / "std.parquet")

    con = duckdb.connect()
    try:
        load_standardized(con, std_path)
        return estimate_gamma(con, config)
    finally:
        con.close()


class TestGammaEstimation:
    """Tests for gamma estimation."""

    def test_gamma_point_estimate(self, test_config_path, temp_dir):
        """Test that gamma estimate is close to true value."""
        config = load_config(test_config_path)

        # Standardize data
        std_path = standardize(config, temp_dir / "std.parquet")

        # Create DuckDB connection and load data
        con = duckdb.connect()
        try:
            load_standardized(con, std_path)

            # Estimate gamma
            result = estimate_gamma(con, config)

            # Check gamma is close to true value (within 3 SE)
            gamma = result["gamma"]
            gamma_se = result["gamma_se"]

            error = abs(gamma - TRUE_GAMMA)
            tolerance = 3 * gamma_se + 0.1  # 3 SE + small buffer

            assert error < tolerance, (
                f"Gamma estimate {gamma:.4f} too far from true {TRUE_GAMMA:.4f} "
                f"(error={error:.4f}, tolerance={tolerance:.4f})"
            )

        finally:
            con.close()

    def test_gamma_quantiles(self, test_config_path, temp_dir):
        """Test that gamma quantiles are generated correctly."""
        config = load_config(test_config_path)
        std_path = standardize(config, temp_dir / "std.parquet")

        con = duckdb.connect()
        try:
            load_standardized(con, std_path)
            result = estimate_gamma(con, config)

            quantiles = result["gamma_quantiles"]

            # Check number of quantiles
            assert len(quantiles) == config.estimation.gamma.n_quantiles

            # Check quantiles are sorted
            assert quantiles == sorted(quantiles)

            # Check quantiles span around gamma
            gamma = result["gamma"]
            assert quantiles[0] < gamma < quantiles[-1]

        finally:
            con.close()

    def test_gamma_r_squared(self, test_config_path, temp_dir):
        """Test that R² is in valid range."""
        config = load_config(test_config_path)
        std_path = standardize(config, temp_dir / "std.parquet")

        con = duckdb.connect()
        try:
            load_standardized(con, std_path)
            result = estimate_gamma(con, config)

            r_squared = result["r_squared"]
            assert 0 <= r_squared <= 1

        finally:
            con.close()

    def test_gamma_standard_errors(self, test_config_path, temp_dir):
        """Test that standard errors are computed."""
        config = load_config(test_config_path)
        std_path = standardize(config, temp_dir / "std.parquet")

        con = duckdb.connect()
        try:
            load_standardized(con, std_path)
            result = estimate_gamma(con, config)

            # HC1 SE should always be present
            assert result["gamma_se_hc1"] > 0

            # Clustered SE should be present when enabled
            if config.estimation.gamma.cluster_se:
                assert result["gamma_se_clustered"] is not None
                assert result["gamma_se_clustered"] > 0

        finally:
            con.close()


class TestGammaOptions:
    """Tests for the options of the gamma step."""

    def test_gamma_log_recovers_elasticity(self, log_config, temp_dir):
        """Test that the fit on log|y| recovers the elasticity and drops the zero rows."""
        result = fit_gamma(log_config, temp_dir)

        assert abs(result["gamma"] - TRUE_ELASTICITY) < 3 * result["gamma_se"] + 0.02
        assert result["dependent"] == "log_abs"
        assert result["n_zero_dropped"] == 5
        assert result["n_obs"] == 8 * 40 * 2 - 5
        assert 0.4 < result["negative_weight_share"] < 0.6

    def test_gamma_levels_is_default(self, test_config, temp_dir):
        """Test that the default fit is in levels and drops no zero rows."""
        result = fit_gamma(test_config, temp_dir)

        assert result["dependent"] == "levels"
        assert result["cluster"] == "fe_group + year"
        assert result["n_zero_dropped"] == 0

    def test_gamma_fixed_by_config(self, log_config, temp_dir):
        """Test that a fixed gamma replaces the fitted one, which is kept beside it."""
        fitted = fit_gamma(log_config, temp_dir)
        log_config["estimation"]["gamma"]["fixed"] = 1.0
        result = fit_gamma(log_config, temp_dir)

        assert result["gamma"] == 1.0
        assert result["gamma_se"] == 0.0
        assert result["gamma_quantiles"] == [1.0] * log_config["estimation"]["gamma"]["n_quantiles"]
        se_keys = ["gamma_se", "gamma_se_iid", "gamma_se_hc1", "gamma_se_clustered"]
        assert [result[key] for key in se_keys] == [0.0] * 4
        assert result["gamma_fitted"] == {key: fitted[key] for key in ["gamma"] + se_keys}

    def test_gamma_fixed_with_its_standard_error(self, log_config, temp_dir):
        """Test that a fixed gamma given a standard error has the quantiles of a fit with both."""
        fitted = fit_gamma(log_config, temp_dir)
        log_config["estimation"]["gamma"].update(
            fixed=float(fitted["gamma"]), fixed_se=float(fitted["gamma_se"])
        )
        result = fit_gamma(log_config, temp_dir)

        se_keys = ["gamma_se", "gamma_se_iid", "gamma_se_hc1", "gamma_se_clustered"]
        n_quantiles = log_config["estimation"]["gamma"]["n_quantiles"]
        assert result["gamma"] == fitted["gamma"]
        assert result["gamma_quantiles"] == fitted["gamma_quantiles"]
        assert len(set(result["gamma_quantiles"])) == n_quantiles
        assert [result[key] for key in se_keys] == [fitted["gamma_se"]] * 4
        assert result["gamma_fitted"] == {key: fitted[key] for key in ["gamma"] + se_keys}

    def test_gamma_fixed_with_no_standard_error(self, log_config, temp_dir):
        """Test that a standard error of 0 leaves a fixed gamma as without one."""
        log_config["estimation"]["gamma"].update(fixed=1.0, fixed_se=0)
        result = fit_gamma(log_config, temp_dir)

        assert result["gamma_se"] == 0.0
        assert result["gamma_quantiles"] == [1.0] * log_config["estimation"]["gamma"]["n_quantiles"]

    @pytest.mark.parametrize("settings, message", [
        ({"fixed_se": 0.1}, "fixed_se requires fixed"),
        ({"fixed": 1.0, "fixed_se": -0.1}, "greater than or equal to 0"),
        ({"fixed": 1.0, "fixed_se": float("inf")}, "finite number"),
    ])
    def test_config_refuses_a_standard_error_it_cannot_use(
        self, log_config, temp_dir, settings, message
    ):
        """Test that the standard error of a fixed gamma needs the gamma and cannot be negative."""
        log_config["estimation"]["gamma"].update(settings)
        config_path = temp_dir / "config.yaml"
        config_path.write_text(yaml.dump(log_config))

        with pytest.raises(ValueError, match=message):
            load_config(config_path)

    def test_gamma_clustered_by_column(self, log_config, temp_dir):
        """Test that the standard error is clustered by the cluster column of the input."""
        default = fit_gamma(log_config, temp_dir)
        log_config["data"]["columns"]["cluster"] = "group"
        result = fit_gamma(log_config, temp_dir)

        _, direct_se, _ = direct_fit(log_config, cluster="group")

        assert result["cluster"] == "cluster"
        assert result["gamma"] == pytest.approx(default["gamma"])
        assert result["gamma_se"] == pytest.approx(direct_se)
        assert result["gamma_se"] != pytest.approx(default["gamma_se"])

    def test_gamma_stops_on_missing_cluster(self, log_config, temp_dir):
        """Test that a cluster column with missing values stops the gamma step."""
        data = pd.read_csv(log_config["data"]["source"])
        data.loc[10:12, "group"] = None
        data.to_csv(log_config["data"]["source"], index=False)
        log_config["data"]["columns"]["cluster"] = "group"

        with pytest.raises(ValueError, match="'group' has 3 missing values"):
            fit_gamma(log_config, temp_dir)

    @pytest.mark.parametrize("cluster, expected", [(None, "fe_group + year"), ("group", "cluster")])
    def test_gamma_r_backend_gets_cluster(
        self, log_config, temp_dir, monkeypatch, cluster, expected
    ):
        """Test that the R backend is handed the cluster column and the variables to cluster by."""
        seen = {}

        def fake_run(cmd, **kwargs):
            seen["cmd"] = cmd
            seen["columns"] = list(pd.read_csv(cmd[2]).columns)
            results = {"gamma": -0.4, "gamma_se_iid": 0.01, "gamma_se_hc1": 0.01,
                       "gamma_se_clustered": 0.02, "r_squared": 0.9}
            Path(cmd[3]).write_text(json.dumps(results))
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        monkeypatch.setattr("flexdamage.estimation.gamma._r_has_duckdb", lambda rscript: False)
        monkeypatch.setattr("subprocess.run", fake_run)
        log_config["estimation"]["gamma"]["backend"] = "fixest"
        if cluster:
            log_config["data"]["columns"]["cluster"] = cluster
        result = fit_gamma(log_config, temp_dir)

        assert result["backend"] == "fixest"
        assert result["gamma_se"] == 0.02
        assert seen["cmd"][7] == expected
        assert ("cluster" in seen["columns"]) == (cluster is not None)

    def test_gamma_on_comparison_temperature(self, log_config, temp_dir):
        """Test that a comparison temperature column gives a second gamma with its bins."""
        log_config["data"]["columns"]["comparison_temperature"] = "temperature_other"
        log_config["data"]["comparison_temperature_reference_period"] = [1986, 2005]
        result = fit_gamma(log_config, temp_dir)

        del log_config["data"]["columns"]["comparison_temperature"]
        del log_config["data"]["comparison_temperature_reference_period"]
        log_config["data"]["columns"]["temperature"] = "temperature_other"
        other = fit_gamma(log_config, temp_dir)

        assert result["gamma_comparison"] == {
            "temperature_reference_period": [1986, 2005],
            "gamma": other["gamma"],
            "gamma_se": other["gamma_se"],
        }
        assert result["gamma"] != other["gamma"]

    def test_gamma_stops_on_missing_comparison_temperature(self, log_config, temp_dir):
        """Test that a comparison temperature with missing values stops the gamma step."""
        data = pd.read_csv(log_config["data"]["source"])
        data.loc[10:12, "temperature_other"] = None
        data.to_csv(log_config["data"]["source"], index=False)
        log_config["data"]["columns"]["comparison_temperature"] = "temperature_other"
        log_config["data"]["comparison_temperature_reference_period"] = [1986, 2005]

        with pytest.raises(ValueError, match="'temperature_other' has 3 missing values"):
            fit_gamma(log_config, temp_dir)

    @pytest.mark.parametrize("n_zero, n_zero_dropped", [(5, 0), (64, 64)])
    def test_gamma_log_with_trim(self, log_config, temp_dir, n_zero, n_zero_dropped):
        """Test the log fit with the trim, when its threshold is above zero and when it is zero."""
        data = pd.read_csv(log_config["data"]["source"])
        data.loc[: n_zero - 1, "outcome"] = 0.0
        data.to_csv(log_config["data"]["source"], index=False)
        log_config["estimation"]["gamma"]["trim_percentile"] = 0.05
        result = fit_gamma(log_config, temp_dir)
        gamma, gamma_se, n_obs = direct_fit(log_config)

        assert result["gamma"] == pytest.approx(gamma)
        assert result["gamma_se"] == pytest.approx(gamma_se)
        assert result["n_obs"] == n_obs
        assert result["n_zero_dropped"] == n_zero_dropped

    def test_gamma_stops_on_too_few_rows(self, log_config, temp_dir):
        """Test that the gamma step stops when the input has too few rows."""
        data = pd.read_csv(log_config["data"]["source"])
        data.tail(5).to_csv(log_config["data"]["source"], index=False)

        with pytest.raises(RuntimeError, match="Too few observations"):
            fit_gamma(log_config, temp_dir)

    def test_gamma_refuses_method_not_implemented(self, test_config, temp_dir):
        """Test that the gamma step refuses a method it does not implement."""
        test_config["estimation"]["gamma"]["method"] = "ols"

        with pytest.raises(ValueError, match="not implemented"):
            fit_gamma(test_config, temp_dir)

    @pytest.mark.parametrize(
        "unit_class, lower, upper, flag",
        [
            ("physical", None, 0.0, False),
            ("monetary", 0.0, 1.0, True),
            ("open", None, None, False),
        ],
    )
    def test_gamma_band_of_unit_class(self, log_config, temp_dir, unit_class, lower, upper, flag):
        """Test that a unit class gives its band and flag and leaves gamma as fitted."""
        plain = fit_gamma(log_config, temp_dir)
        log_config["estimation"]["gamma"]["bounds"] = {"class": unit_class}
        result = fit_gamma(log_config, temp_dir)
        band = result["gamma_band"]

        assert "gamma_band" not in plain
        assert (band["class"], band["lower"], band["upper"]) == (unit_class, lower, upper)
        assert band["flag"] is flag
        assert (band["distance_se"] > 3) == flag
        assert result["gamma"] == plain["gamma"]
        assert result["gamma_quantiles"] == plain["gamma_quantiles"]

    @pytest.mark.parametrize(
        "gamma, gamma_se, unit_class, distance_se, flag",
        [
            (-0.2, 0.1, "physical", 0.0, False),
            (0.0, 0.1, "physical", 0.0, False),
            (0.2, 0.1, "physical", 2.0, False),
            (0.75, 0.25, "physical", 3.0, False),
            (-0.75, 0.25, "monetary", 3.0, False),
            (0.4, 0.1, "physical", 4.0, True),
            (-0.4, 0.1, "monetary", 4.0, True),
            (1.5, 0.25, "monetary", 2.0, False),
            (5.0, 0.1, "open", 0.0, False),
            (0.0, 0.0, "physical", 0.0, False),
            (1.0, 0.0, "monetary", 0.0, False),
            (0.5, 0.0, "physical", None, True),
            (float("nan"), 0.1, "physical", None, True),
            (-0.2, float("nan"), "physical", None, True),
        ],
    )
    def test_gamma_band_distance(self, gamma, gamma_se, unit_class, distance_se, flag):
        """Test the distance of gamma outside its band and the flag above 3 standard errors."""
        band = _gamma_band(gamma, gamma_se, unit_class)

        assert band["distance_se"] == distance_se
        assert band["flag"] is flag
        assert band["flag_above"] == 3.0

    def test_gamma_band_of_fixed_gamma(self, log_config, temp_dir, caplog):
        """Test that the band is checked on the fixed gamma, with a warning when flagged."""
        log_config["estimation"]["gamma"]["bounds"] = {"class": "physical"}
        log_config["estimation"]["gamma"]["fixed"] = 0.0
        inside = fit_gamma(log_config, temp_dir)
        log_config["estimation"]["gamma"]["fixed"] = 0.5
        with caplog.at_level("WARNING", logger="flexdamage.estimation.gamma"):
            outside = fit_gamma(log_config, temp_dir)

        assert (inside["gamma_band"]["distance_se"], inside["gamma_band"]["flag"]) == (0.0, False)
        assert (outside["gamma_band"]["distance_se"], outside["gamma_band"]["flag"]) == (None, True)
        assert "outside the physical band" in caplog.text

    def test_gamma_band_with_comparison_temperature(self, log_config, temp_dir):
        """Test that the band is checked on the main gamma, not on the comparison one."""
        log_config["estimation"]["gamma"]["bounds"] = {"class": "monetary"}
        log_config["data"]["columns"]["comparison_temperature"] = "temperature_other"
        log_config["data"]["comparison_temperature_reference_period"] = [1986, 2005]
        result = fit_gamma(log_config, temp_dir)

        assert result["gamma_band"] == _gamma_band(result["gamma"], result["gamma_se"], "monetary")
        assert "gamma_band" not in result["gamma_comparison"]
