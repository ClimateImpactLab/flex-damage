"""
Tests for the gamma fit on cell sums.

The reference is pyfixest on the rows, with the options the fit depends on set here: the
singletons dropped, the small sample corrections and a demeaning tolerance of 1e-14.
"""

import inspect
import json
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
import pyfixest as pf
import pytest
import yaml
from scipy.stats import norm

from flexdamage import FlexDamagePipeline
from flexdamage.build.standardize import load_standardized, standardize
from flexdamage.config import load_config
from flexdamage.estimation.cells import fit_cells
from flexdamage.estimation.gamma import estimate_gamma

SE_KEYS = ["gamma_se", "gamma_se_iid", "gamma_se_hc1", "gamma_se_clustered"]
COUNT_KEYS = ["n_obs", "n_fe_groups", "n_zero_dropped", "dependent", "cluster"]


def draws_data(seed=7, regions=30, years=12, scenarios=3, models=4, batches=4):
    """
    Rows laid out like draws: income by region, year and scenario, temperature by climate
    model and year, an outcome per batch. Both signs, zeros, weights over two orders of
    magnitude, three regions with one row each, and columns to cluster by.
    """
    rng = np.random.default_rng(seed)
    reg, yr, sc, gcm, _ = (a.ravel() for a in np.meshgrid(
        np.arange(regions), np.arange(years), np.arange(scenarios), np.arange(models),
        np.arange(batches), indexing="ij"))
    span = np.arange(years)
    log_income = (9 + rng.normal(0, 0.8, regions)[:, None, None] + 0.02 * span[None, :, None]
                  + 0.05 * np.arange(scenarios)[None, None, :] * span[None, :, None] / years
                  + rng.normal(0, 0.002, (regions, years, scenarios)))
    temperature = (0.2 + 0.08 * span[None, :] * (1 + 0.15 * np.arange(models)[:, None])
                   + rng.normal(0, 0.05, (models, years)))
    pop = np.exp(rng.normal(10, 1, (regions, years, scenarios)))
    x, T = log_income[reg, yr, sc], temperature[gcm, yr]
    outcome = np.exp(-0.6 * x + 0.4 * T + rng.normal(0, 1, len(reg)))
    outcome *= np.where(rng.random(len(reg)) < 0.3, -1, 1)
    outcome[rng.random(len(reg)) < 0.02] = 0.0
    data = pd.DataFrame({
        "region": [f"R{i:02d}" for i in reg],
        "year": 2020 + yr,
        "outcome": outcome,
        "temperature": T,
        "gdppc": np.exp(x),
        "pop": pop[reg, yr, sc],
        "rcp": [f"S{i}" for i in sc],
        "by_region": [f"C{i // 4}" for i in reg],
        "by_year": [f"P{i // 3}" for i in yr],
        "by_cell": [f"M{i % 3}_{j % 2}" for i, j in zip(reg, yr)],
    })
    alone = pd.DataFrame({
        "region": ["R90", "R91", "R92"],
        "year": [2021, 2022, 2023],
        "outcome": [0.3, -0.2, 0.5],
        "temperature": [0.4, 0.6, 0.9],
        "gdppc": np.exp([9.1, 8.7, 9.9]),
        "pop": [1e4, 2e4, 3e4],
        "rcp": ["S0"] * 3,
        "by_region": ["C99"] * 3,
        "by_year": ["P0"] * 3,
        "by_cell": ["M0_0"] * 3,
    })
    return pd.concat([data, alone], ignore_index=True)


@pytest.fixture
def draws_config(test_config, temp_dir) -> dict:
    """Config of the gamma fit on the rows of draws_data, in logs with a trim of 5 percent."""
    path = temp_dir / "draws.csv"
    draws_data().to_csv(path, index=False)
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
    test_config["estimation"]["gamma"].update(dependent="log_abs", trim_percentile=0.05)
    return test_config


def load(config_dict, temp_dir):
    """Write a config, standardize its data and return the config and the standardized path."""
    config_path = temp_dir / "cells_config.yaml"
    config_path.write_text(yaml.dump(config_dict))
    config = load_config(config_path)
    return config, standardize(config, temp_dir / "std.parquet")


def gamma_step(config_dict, temp_dir, backend):
    """Run the gamma step of a config with one backend."""
    config_dict["estimation"]["gamma"]["backend"] = backend
    config, std_path = load(config_dict, temp_dir)
    con = duckdb.connect()
    try:
        load_standardized(con, std_path)
        return estimate_gamma(con, config)
    finally:
        con.close()


def sample(config_dict, temp_dir):
    """The rows of the gamma regression of a config, built as the gamma step builds them."""
    config, std_path = load(config_dict, temp_dir)
    settings = config.estimation.gamma
    sign = "CAST(y_sign AS VARCHAR), '_', " if settings.include_sign_in_fe else ""
    log_abs = settings.dependent == "log_abs"
    con = duckdb.connect()
    try:
        load_standardized(con, std_path)
        threshold = con.execute(f"""
            SELECT PERCENTILE_CONT({settings.trim_percentile}) WITHIN GROUP (ORDER BY ABS(y))
            FROM standardized
        """).fetchone()[0]
        return con.execute(f"""
            SELECT {"LN(ABS(y))" if log_abs else "y"} AS y, log_income, w, year, cluster,
                   CONCAT({sign}region, '_',
                          CAST(FLOOR(T / {settings.temperature_bins}) AS INTEGER)) AS fe_group
            FROM standardized
            WHERE ABS(y) >= {threshold} {"AND y <> 0" if log_abs else ""}
        """).df()
    finally:
        con.close()


def tight():
    """Options of pyfixest for a demeaning tolerance of 1e-14, by the version installed."""
    if "fixef_tol" in inspect.signature(pf.feols).parameters:
        return {"fixef_tol": 1e-14, "fixef_maxiter": 1_000_000}
    return {"demeaner": pf.MapDemeaner(fixef_tol=1e-14, fixef_maxiter=1_000_000)}


def reference(rows, cluster="fe_group + year"):
    """Fit the gamma regression on the rows with pyfixest, the options it depends on set."""
    fits = {}
    for name, vcov in [("iid", "iid"), ("hc1", "HC1"), ("clustered", {"CRV1": cluster})]:
        fits[name] = pf.feols(
            "y ~ log_income | fe_group + year",
            data=rows,
            weights="w",
            vcov=vcov,
            fixef_rm="singleton",
            ssc=pf.ssc(k_adj=True, k_fixef="nonnested", G_adj=True, G_df="min"),
            **tight(),
        )
    out = {
        "gamma": float(fits["iid"].coef().iloc[0]),
        "gamma_se_iid": float(fits["iid"].se().iloc[0]),
        "gamma_se_hc1": float(fits["hc1"].se().iloc[0]),
        "gamma_se_clustered": float(fits["clustered"].se().iloc[0]),
        "n_used": int(fits["iid"]._N),
    }
    out["gamma_se"] = out["gamma_se_clustered"]
    return out


def r_squared(rows, gamma):
    """R-squared of the regression at a gamma, from least squares on dummies of the effects."""
    kept = rows
    while True:
        alone = (kept.groupby("fe_group")["y"].transform("size") == 1) | (
            kept.groupby("year")["y"].transform("size") == 1)
        if not alone.any():
            break
        kept = kept[~alone]
    root = np.sqrt(kept["w"].to_numpy())
    dummies = pd.concat(
        [pd.get_dummies(kept["fe_group"]), pd.get_dummies(kept["year"].astype(str))], axis=1
    ).to_numpy(dtype=float)
    left = (kept["y"] - gamma * kept["log_income"]).to_numpy()
    fitted = dummies @ np.linalg.lstsq(dummies * root[:, None], left * root, rcond=None)[0]
    ssr = (kept["w"] * (left - fitted) ** 2).sum()
    centred = kept["y"] - np.average(kept["y"], weights=kept["w"])
    return 1 - ssr / (kept["w"] * centred**2).sum()


def cell_sums(rows, keys=("fe_group", "year")):
    """The sums of the rows by cell."""
    x, y, w = rows["log_income"], rows["y"], rows["w"]
    terms = rows[list(keys)].assign(
        n=1, sum_w=w, sum_wx=w * x, sum_wy=w * y, sum_wxx=w * x * x, sum_wxy=w * x * y,
        sum_wyy=w * y * y,
    )
    return terms.groupby(list(keys), as_index=False).sum()


def assert_close(result, expected, keys, rel=1e-8):
    """Check that the named values agree to a relative tolerance."""
    for key in keys:
        assert result[key] == pytest.approx(expected[key], rel=rel, abs=0), key


class TestCellSums:
    """Tests for the gamma fit on cell sums against pyfixest on the rows."""

    @pytest.mark.parametrize(
        "dependent, sign_in_groups",
        [("log_abs", True), ("levels", True), ("levels", False)],
    )
    def test_gamma_matches_pyfixest(self, draws_config, temp_dir, dependent, sign_in_groups):
        """Test that gamma, its standard errors and R-squared are those of pyfixest."""
        settings = draws_config["estimation"]["gamma"]
        settings.update(dependent=dependent, include_sign_in_fe=sign_in_groups)

        result = gamma_step(draws_config, temp_dir, "sums")
        rows = sample(draws_config, temp_dir)
        expected = reference(rows)
        by_pyfixest = gamma_step(draws_config, temp_dir, "pyfixest")

        assert result["backend"] == "sums"
        assert_close(result, expected, ["gamma"] + SE_KEYS)
        assert result["r_squared"] == pytest.approx(r_squared(rows, expected["gamma"]), rel=1e-8)
        assert result["n_obs"] == len(rows)
        assert result["n_obs"] > expected["n_used"]
        for key in COUNT_KEYS:
            assert result[key] == by_pyfixest[key], key
        assert result["negative_weight_share"] == pytest.approx(
            by_pyfixest["negative_weight_share"], rel=1e-12
        )
        quantiles = norm.ppf(np.linspace(0.05, 0.95, 5), result["gamma"], result["gamma_se"])
        assert result["gamma_quantiles"] == pytest.approx(quantiles.tolist(), rel=1e-12)

    @pytest.mark.parametrize("column", ["by_region", "by_year", "by_cell"])
    def test_gamma_cluster_column_matches_pyfixest(self, draws_config, temp_dir, column):
        """Test the clusters of a column that holds whole regions, whole years, or neither."""
        draws_config["data"]["columns"]["cluster"] = column

        result = gamma_step(draws_config, temp_dir, "sums")
        expected = reference(sample(draws_config, temp_dir), cluster="cluster")

        assert result["cluster"] == "cluster"
        assert_close(result, expected, ["gamma"] + SE_KEYS)

    def test_gamma_singletons_dropped(self, draws_config, temp_dir):
        """Test that rows alone in a group or a year leave the fit as they leave pyfixest."""
        source = draws_config["data"]["source"]
        data = pd.read_csv(source)
        large = data["outcome"] > data["outcome"].abs().median()
        first = data[(data["region"] == "R00") & large].iloc[0]
        # A year with two rows: one alone in its group, one that is alone in the year once
        # the first is gone
        late = pd.DataFrame([
            {**first, "year": 2090, "region": "R93", "outcome": 0.4},
            {**first, "year": 2090},
        ])
        pd.concat([data, late], ignore_index=True).to_csv(source, index=False)

        result = gamma_step(draws_config, temp_dir, "sums")
        rows = sample(draws_config, temp_dir)
        expected = reference(rows)
        fit = fit_cells(cell_sums(rows), group=["fe_group"])

        assert len(rows) - expected["n_used"] == 5
        assert fit.n_obs == len(rows)
        assert fit.n_used == expected["n_used"]
        assert fit.n_fe_groups == rows["fe_group"].nunique()
        assert fit.n_fe_groups - fit.n_groups == 4
        assert_close(result, expected, ["gamma"] + SE_KEYS)

    @pytest.mark.parametrize("connected", [True, False])
    def test_effects_exact(self, connected):
        """Test that the effects of the cells are those of least squares on dummies."""
        rng = np.random.default_rng(11)
        n = 600
        rows = pd.DataFrame({
            "fe_group": rng.integers(0, 12, n),
            "year": 2020 + rng.integers(0, 8, n),
            "log_income": rng.normal(9, 1, n),
            "y": rng.normal(0, 1, n),
            "w": np.exp(rng.normal(0, 1, n)),
        })
        if not connected:
            # Two sets of groups that share no year
            rows.loc[rows["fe_group"] >= 6, "year"] += 100
        dummies = pd.concat(
            [pd.get_dummies(rows["fe_group"]), pd.get_dummies(rows["year"])], axis=1
        ).to_numpy(dtype=float)
        root = np.sqrt(rows["w"].to_numpy())
        expected = {}
        for name, column in [("effect_x", "log_income"), ("effect_y", "y")]:
            coef = np.linalg.lstsq(dummies * root[:, None], rows[column] * root, rcond=None)[0]
            expected[name] = dummies @ coef

        fit = fit_cells(cell_sums(rows), group=["fe_group"])
        effects = rows.merge(fit.effects, on=["fe_group", "year"], how="left")

        assert len(fit.effects) == len(rows.drop_duplicates(["fe_group", "year"]))
        for name in expected:
            assert effects[name].to_numpy() == pytest.approx(expected[name], rel=1e-9, abs=1e-9)

    def test_gamma_large_offsets(self, test_config, temp_dir):
        """Test the fit when income is near 10 in logs and varies by 0.001 inside the cells."""
        rng = np.random.default_rng(23)
        n = 200_000
        region, year = rng.integers(0, 40, n), 2020 + rng.integers(0, 20, n)
        between = rng.normal(0, 0.3, (40, 20))
        log_income = 10 + between[region, year - 2020] + rng.normal(0, 0.001, n)
        data = pd.DataFrame({
            "region": [f"R{i:02d}" for i in region],
            "year": year,
            "outcome": np.exp(0.5 * log_income + rng.normal(0, 0.3, n)),
            "temperature": rng.uniform(0, 2, n),
            "gdppc": np.exp(log_income),
            "pop": np.exp(rng.normal(10, 1, n)),
        })
        path = temp_dir / "offsets.csv"
        data.to_csv(path, index=False, float_format="%.17g")
        test_config["data"]["source"] = str(path)
        test_config["data"]["columns"] = {
            "y": "outcome", "temperature": "temperature", "income": "gdppc", "weight": "pop",
            "region": "region", "year": "year",
        }
        test_config["estimation"]["gamma"].update(dependent="log_abs", trim_percentile=0.0)

        result = gamma_step(test_config, temp_dir, "sums")
        expected = reference(sample(test_config, temp_dir))

        assert_close(result, expected, ["gamma"] + SE_KEYS)

    def test_pyfixest_default_close(self, draws_config, temp_dir):
        """Test that the pyfixest backend with its defaults is within 1e-5 of the fit on sums."""
        by_sums = gamma_step(draws_config, temp_dir, "sums")
        by_pyfixest = gamma_step(draws_config, temp_dir, "pyfixest")

        assert by_pyfixest["backend"] == "pyfixest"
        assert_close(by_pyfixest, by_sums, ["gamma"] + SE_KEYS, rel=1e-5)

    def test_gamma_fixed_keeps_the_fit_on_sums(self, draws_config, temp_dir):
        """Test that a gamma fixed by the config leaves the fit on sums beside it."""
        fitted = gamma_step(draws_config, temp_dir, "sums")
        draws_config["estimation"]["gamma"]["fixed"] = -0.25

        result = gamma_step(draws_config, temp_dir, "sums")

        assert result["gamma"] == -0.25
        assert sorted(result["gamma_fitted"]) == sorted(["gamma"] + SE_KEYS)
        assert_close(result["gamma_fitted"], fitted, ["gamma"] + SE_KEYS, rel=1e-10)
        assert [result[key] for key in SE_KEYS] == [0.0] * 4

    def test_pipeline_with_the_sums_backend(self, draws_config, temp_dir):
        """Test that a run names the sums backend and, gamma fixed, writes the same parameters."""
        draws_config["estimation"]["gamma"]["fixed"] = -0.25
        tables = {}
        for backend in ["pyfixest", "sums"]:
            draws_config["estimation"]["gamma"]["backend"] = backend
            config_path = temp_dir / f"{backend}.yaml"
            config_path.write_text(yaml.dump(draws_config))
            summary = FlexDamagePipeline(config_path).run()
            metadata = json.loads(Path(summary["output_metadata_json"]).read_text())
            tables[backend] = pd.read_csv(summary["output_csv"])

            assert metadata["estimation"]["gamma_backend"] == backend

        assert len(tables["sums"]) == 30 * 5
        pd.testing.assert_frame_equal(tables["sums"], tables["pyfixest"])
