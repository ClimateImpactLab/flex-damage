"""
Tests for the tables on means and by country on every draw, on the made-up labor store.
"""

import json

import numpy as np
import pandas as pd
import pytest

from flexdamage.build.covariates import IAM_NAMES, country_of
from flexdamage.build.draws import main
from flexdamage.build.sectors import labor
from flexdamage.build.tables import (
    COUNTRY_DRAWS_FILE,
    ENTRY_SUFFIX,
    MEANS_FILES,
    build_tables,
    country_mean,
    country_sum,
    per_person,
    table_files,
)

from conftest import STORE_YEARS
from test_build_draws import YEARS, build, run

CELL = ["rcp", "ssp", "iam", "year", "region"]
LEAF = ["batch", "rcp", "gcm", "iam", "ssp"]
T = ["temperature_anomaly", "temperature_anomaly_2001_2010"]


def tables(store, out, target, layer="physical", **more):
    """Write the tables of labor from the made-up store and return them by file name."""
    entries = build_tables(
        target, "labor", layer, store["store"], store["climate"], store["econ"], store["weights"],
        out, years=STORE_YEARS, **more
    )
    return {name: pd.read_parquet(out / name) for name in entries}, entries


def leaf_rows(folder, layer, variable):
    """The value of every leaf a draws folder uses, one row per leaf, year and region."""
    leaves = pd.read_parquet(folder / "leaves.parquet")
    frames = []
    for leaf in leaves[leaves["usable"]].itertuples():
        regions, values = labor.leaf_values(leaf.leaf, layer, YEARS, [variable])
        frames.append(pd.DataFrame({
            "batch": leaf.batch, "rcp": leaf.rcp, "gcm": leaf.gcm, "iam": leaf.iam, "ssp": leaf.ssp,
            "weight": leaf.weight,
            "year": np.repeat(YEARS, len(regions)),
            "region": np.tile(regions, len(YEARS)),
            "value": values[variable].ravel().astype(float),
        }))
    return pd.concat(frames, ignore_index=True)


def income(store):
    """Income and population of the made-up income store as a table."""
    import xarray as xr

    with xr.open_zarr(store["econ"], chunks=None) as ds:
        table = ds[["gdppc", "pop"]].to_dataframe().reset_index()
    table["iam"] = table["model"].map(IAM_NAMES)
    return table[["ssp", "iam", "year", "region", "gdppc", "pop"]]


def over_models(rows, cell):
    """The mean over the climate models of their means over the batches, with n_models."""
    by_model = rows.groupby(cell + ["gcm"], as_index=False).agg(
        value=("value", "mean"), weight=("weight", "first")
    )
    by_model = by_model[by_model["value"].notna() & (by_model["weight"] > 0)]
    by_model["weighted"] = by_model["weight"] * by_model["value"]
    sums = by_model.groupby(cell).agg(
        weighted=("weighted", "sum"), weight=("weight", "sum"), n_models=("gcm", "size")
    )
    sums["value"] = sums["weighted"] / sums["weight"]
    return sums[["value", "n_models"]].reset_index()


def by_country(rows, people, total):
    """The value of each leaf in each country: the sum of its regions, or their mean by population."""
    rows = rows.merge(people, on=["ssp", "iam", "year", "region"], how="left")
    rows["pop"] = rows["pop"].fillna(0.0).astype(float)
    rows["country"] = rows["region"].map(country_of)
    rows["product"] = rows["value"] * (1.0 if total else rows["pop"])
    sums = rows.groupby(LEAF + ["weight", "year", "country"], as_index=False).agg(
        product=("product", "sum"), pop=("pop", "sum")
    )
    sums["value"] = sums["product"] if total else sums["product"] / np.maximum(sums["pop"], 1e-9)
    return sums.rename(columns={"country": "region"}).drop(columns=["product", "pop"])


def country_income_table(people):
    """Income per person and population of the countries of the income store."""
    people = people.assign(country=people["region"].map(country_of))
    people["income"] = people["gdppc"].astype(float) * people["pop"].astype(float)
    sums = people.groupby(["ssp", "iam", "year", "country"], as_index=False)[["income", "pop"]].sum()
    sums["gdppc"] = sums["income"] / sums["pop"]
    return sums.rename(columns={"country": "region"})[["ssp", "iam", "year", "region", "gdppc", "pop"]]


class TestFunctions:
    """Tests for the pieces of the tables."""

    def test_table_files(self):
        """Test the names of the tables of each build, known before it runs."""
        assert table_files("means") == ["ir_means.parquet", "country_means.parquet"]
        assert table_files("country-draws") == ["country_draws.parquet"]
        with pytest.raises(ValueError, match="means or country-draws"):
            table_files("ir-draws")

    def test_country_mean_and_sum(self):
        """Test the mean by population and the sum of the regions of a country."""
        values = np.array([[1.0, 3.0, 5.0, np.nan, 7.0]], dtype="float32")
        pop = np.array([[1.0, 3.0, 0.0, 2.0, 0.0]], dtype="float32")
        index = np.array([0, 0, 1, 2, 3])

        mean = country_mean(values, pop, index, 4)
        total = country_sum(values, index, 4)

        # 2.5 = (1 * 1 + 3 * 3) / 4. No population: 0. A region without a value: none
        assert mean.dtype == np.float32 and total.dtype == np.float64
        np.testing.assert_allclose(mean[0, [0, 1, 3]], [2.5, 0.0, 0.0])
        assert np.isnan(mean[0, 2])
        np.testing.assert_allclose(total[0, [0, 1, 3]], [4.0, 5.0, 7.0])
        assert np.isnan(total[0, 2])

    def test_per_person(self):
        """Test that a total has no value per person without a population."""
        values = np.array([10.0, 10.0, 10.0, np.nan])
        pop = np.array([4.0, 0.0, np.nan, 2.0], dtype="float32")

        np.testing.assert_array_equal(per_person(values, pop), [2.5, np.nan, np.nan, np.nan])


class TestMeans:
    """Tests for the tables on means of labor."""

    def test_means_by_impact_region(self, projection_store, temp_dir):
        """Test the mean over the climate models of their means over the batches, by region."""
        build(projection_store, temp_dir / "draws")
        rows = leaf_rows(temp_dir / "draws", "physical", "labor_combined")
        expected = over_models(rows, CELL)

        made, entries = tables(projection_store, temp_dir / "tables", "means")
        table = made[MEANS_FILES["ir"]]

        # 8 scenarios, 12 years, 6 regions
        assert len(table) == 8 * 12 * 6 == entries[MEANS_FILES["ir"]]["rows"]
        assert list(table.columns) == [
            "rcp", "ssp", "model", "year", "region", "labor_combined", "labor_high_risk",
            "labor_low_risk", *T, "pop", "gdppc", "n_models",
        ]
        both = table.rename(columns={"model": "iam"}).merge(expected, on=CELL, validate="1:1")
        assert len(both) == len(table)
        np.testing.assert_allclose(both["labor_combined"], both["value"], rtol=1e-12)
        np.testing.assert_array_equal(both["n_models_x"], both["n_models_y"])
        assert set(table["n_models"]) == {3}

    def test_means_take_income_and_temperature(self, projection_store, temp_dir):
        """Test the income of a region, and the temperature of a scenario over its climate models."""
        folder = temp_dir / "draws"
        build(projection_store, folder)
        leaves = pd.read_parquet(folder / "leaves.parquet")
        weights = leaves[leaves["usable"]].drop_duplicates(["rcp", "ssp", "iam", "gcm"])
        temperature = pd.read_parquet(folder / "temperature.parquet").merge(
            weights[["rcp", "ssp", "iam", "gcm", "weight"]], on=["rcp", "gcm"]
        )
        for name in T:
            temperature[name] = temperature[name] * temperature["weight"]
        expected = temperature.groupby(["rcp", "ssp", "iam", "year"])[T + ["weight"]].sum()
        expected[T] = expected[T].div(expected["weight"], axis=0)

        made, _ = tables(projection_store, temp_dir / "tables", "means")
        table = made[MEANS_FILES["ir"]].rename(columns={"model": "iam"})

        both = table.merge(expected.reset_index(), on=["rcp", "ssp", "iam", "year"], suffixes=("", "_e"))
        for name in T:
            np.testing.assert_allclose(both[name], both[f"{name}_e"], rtol=1e-12)
        people = table.merge(income(projection_store), on=["ssp", "iam", "year", "region"],
                             how="left", suffixes=("", "_e"))
        np.testing.assert_array_equal(people["pop"], people["pop_e"])
        np.testing.assert_array_equal(people["gdppc"], people["gdppc_e"])
        # The income store has no region CCC: its rows stay, without income
        assert table.loc[table["region"] == "CCC", "gdppc"].isna().all()
        assert table.loc[table["region"] == "CCC", "labor_combined"].notna().all()

    def test_means_by_country(self, projection_store, temp_dir):
        """Test the mean of a country: the regions of each leaf by population, then the models."""
        build(projection_store, temp_dir / "draws")
        people = income(projection_store)
        rows = by_country(leaf_rows(temp_dir / "draws", "physical", "labor_high_risk"), people, False)
        expected = over_models(rows, CELL)

        made, entries = tables(projection_store, temp_dir / "tables", "means")
        table = made[MEANS_FILES["country"]].rename(columns={"model": "iam"})

        assert sorted(table["region"].unique()) == ["AAA", "BBB", "CCC"]
        assert len(table) == 8 * 12 * 3 and entries[MEANS_FILES["country"]]["regions"] == 3
        both = table.merge(expected, on=CELL, validate="1:1")
        np.testing.assert_allclose(both["labor_high_risk"], both["value"], rtol=1e-5, atol=1e-6)
        # A country without population has a mean of 0 and no income
        assert (table.loc[table["region"] == "CCC", "labor_high_risk"] == 0).all()
        assert table.loc[table["region"] == "CCC", "pop"].isna().all()
        with_income = table.merge(country_income_table(people), on=["ssp", "iam", "year", "region"],
                                  suffixes=("", "_e"))
        assert len(with_income) == 8 * 12 * 2
        np.testing.assert_allclose(with_income["pop"], with_income["pop_e"], rtol=1e-6)
        np.testing.assert_allclose(with_income["gdppc"], with_income["gdppc_e"], rtol=1e-6)

    def test_total_is_put_per_person_after_the_means(self, projection_store, temp_dir):
        """Test the valued layer: the mean of the totals over the population, by region and country."""
        build(projection_store, temp_dir / "draws", layer="valued")
        people = income(projection_store)
        rows = leaf_rows(temp_dir / "draws", "valued", "labor_combined")
        by_region = over_models(rows, CELL).merge(people, on=["ssp", "iam", "year", "region"])
        by_nation = over_models(by_country(rows, people, True), CELL).merge(
            country_income_table(people), on=["ssp", "iam", "year", "region"]
        )

        made, _ = tables(projection_store, temp_dir / "tables", "means", layer="valued")

        column = "labor_combined_usd_per_person"
        for name, expected in ((MEANS_FILES["ir"], by_region), (MEANS_FILES["country"], by_nation)):
            table = made[name].rename(columns={"model": "iam"})
            both = table.merge(expected, on=CELL, suffixes=("", "_e"), validate="1:1")
            np.testing.assert_allclose(
                both[column], both["value"] / both["pop_e"].astype(float), rtol=1e-6
            )
            # CCC has no population in the income store, so no value per person and no rows
            assert "CCC" not in set(table["region"]) and table[column].notna().all()

    def test_model_without_a_value_leaves_its_weight_to_the_others(
        self, projection_store, temp_dir, monkeypatch
    ):
        """Test that where a climate model has no value the others share its weight."""
        read = labor.leaf_values

        def without_a_year(leaf, layer, years, outcomes=None, labels=True):
            regions, values = read(leaf, layer, years, outcomes, labels)
            if "/CCSM4/" in str(leaf):
                for array in values.values():
                    array[0] = np.nan
            return regions, values

        monkeypatch.setattr(labor, "leaf_values", without_a_year)
        build(projection_store, temp_dir / "draws")
        expected = over_models(leaf_rows(temp_dir / "draws", "physical", "labor_combined"), CELL)

        made, _ = tables(projection_store, temp_dir / "tables", "means")
        table = made[MEANS_FILES["ir"]].rename(columns={"model": "iam"})

        both = table.merge(expected, on=CELL, validate="1:1")
        np.testing.assert_allclose(both["labor_combined"], both["value"], rtol=1e-12)
        first = table["year"] == YEARS[0]
        assert set(table.loc[first, "n_models"]) == {2} and set(table.loc[~first, "n_models"]) == {3}

    def test_rows_without_a_value_are_not_written(self, projection_store, temp_dir, monkeypatch):
        """Test that a region without a value has no rows, nor a country one of whose regions has none."""
        read = labor.leaf_values

        def without_a_region(leaf, layer, years, outcomes=None, labels=True):
            regions, values = read(leaf, layer, years, outcomes, labels)
            for array in values.values():
                array[:, 1] = np.nan
            return regions, values

        monkeypatch.setattr(labor, "leaf_values", without_a_region)

        means, entries = tables(projection_store, temp_dir / "means", "means")
        draws, _ = tables(projection_store, temp_dir / "draws", "country-draws")

        by_region = means[MEANS_FILES["ir"]]
        assert sorted(by_region["region"].unique()) == ["AAA.1", "AAA.3", "BBB.1", "BBB.2.x", "CCC"]
        assert len(by_region) == 8 * 12 * 5 == entries[MEANS_FILES["ir"]]["rows"]
        for table in (means[MEANS_FILES["country"]], draws[COUNTRY_DRAWS_FILE]):
            assert sorted(table["region"].unique()) == ["BBB", "CCC"]

    def test_fit_skips_rows_without_a_value(self, projection_store, test_config, temp_dir):
        """Test that rows without a value change nothing in a fit: the same parameters, the same regions."""
        made, _ = tables(projection_store, temp_dir / "tables", "means")
        table = made[MEANS_FILES["ir"]]
        empty = table[table["region"] == "AAA.1"].assign(region="ZZZ.9", labor_combined=np.nan)
        sources = {"as_built": table, "with_empty_rows": pd.concat([table, empty], ignore_index=True)}
        test_config["estimation"]["gamma"].update(dependent="log_abs", trim_percentile=0.05)
        fits = {}
        for name, rows in sources.items():
            path = temp_dir / f"{name}.parquet"
            rows.to_parquet(path, index=False)
            test_config["data"] = {
                "source": str(path), "format": "parquet",
                "columns": {"y": "labor_combined", "temperature": T[1], "income": "gdppc",
                            "weight": "pop", "region": "region", "year": "year",
                            "scenario_columns": ["rcp", "ssp"]},
            }
            fits[name] = run(test_config, temp_dir)

        pd.testing.assert_frame_equal(fits["as_built"][0], fits["with_empty_rows"][0])
        assert fits["as_built"][1]["gamma"] == fits["with_empty_rows"][1]["gamma"]
        assert "ZZZ.9" not in set(fits["with_empty_rows"][0]["region"])

    def test_fit_on_draws_keeps_the_quantiles_of_its_fit_on_means(
        self, projection_store, test_config, temp_dir
    ):
        """Test that a fit on draws given the gamma and SE of its fit on means has its quantiles."""
        made, _ = tables(projection_store, temp_dir / "tables", "means")
        means = temp_dir / "means.parquet"
        made[MEANS_FILES["ir"]].to_parquet(means, index=False)
        build(projection_store, temp_dir / "draws")
        columns = {"y": "labor_combined", "temperature": T[1], "income": "gdppc", "weight": "pop",
                   "region": "region", "year": "year", "scenario_columns": ["rcp", "ssp"]}
        gamma = test_config["estimation"]["gamma"]
        gamma.update(dependent="log_abs", trim_percentile=0.05, n_quantiles=19)

        test_config["data"] = {"source": str(means), "format": "parquet", "columns": columns}
        on_means = run(test_config, temp_dir)
        gamma.update(backend="sums", fixed=on_means[1]["gamma"], fixed_se=on_means[1]["gamma_se"])
        draws = str(temp_dir / "draws")
        test_config["data"] = {"source": draws, "format": "draws", "columns": columns}
        on_draws = run(test_config, temp_dir)

        quantiles = on_means[1]["gamma_quantiles"]
        assert on_means[1]["gamma_se"] > 0 and len(set(quantiles)) == 19
        assert on_draws[1]["gamma_quantiles"] == quantiles
        assert on_draws[1]["gamma"] == on_means[1]["gamma"]
        assert on_draws[1]["gamma_se"] == on_means[1]["gamma_se"]
        assert on_draws[1]["gamma_fitted"]["gamma"] != on_means[1]["gamma"]
        assert "gamma_fitted" not in on_means[1]
        # The parameter files hold the same gamma in every row, written to 10 digits
        assert on_draws[0]["region"].tolist() == on_means[0]["region"].tolist()
        assert on_draws[0]["gamma"].tolist() == on_means[0]["gamma"].tolist()
        assert on_draws[0]["gamma"].tolist() == pytest.approx(quantiles * 5, rel=1e-9)

    def test_entries_and_pool(self, projection_store, temp_dir):
        """Test the entry beside each table, and that a pool of workers writes the same tables."""
        one, entries = tables(projection_store, temp_dir / "one", "means")
        two, _ = tables(projection_store, temp_dir / "two", "means", workers=2)

        for name in table_files("means"):
            pd.testing.assert_frame_equal(one[name], two[name])
            entry = json.loads((temp_dir / "one" / f"{name}{ENTRY_SUFFIX}").read_text())
            assert entry == entries[name]
            assert (entry["sector"], entry["layer"], entry["target"]) == ("labor", "physical", "means")
            assert entry["columns"] == list(one[name].columns) and entry["rows"] == len(one[name])
            assert (entry["leaves"], entry["leaves_used"]) == (49, 46)
            assert len(entry["scenarios"]) == 8 and entry["years"] == list(STORE_YEARS)
            assert set(entry["sources"]) == {"climate", "econ", "weights"}
        assert sorted(p.name for p in (temp_dir / "one").iterdir()) == sorted(
            name + end for name in table_files("means") for end in ("", ENTRY_SUFFIX)
        )


class TestCountryDraws:
    """Tests for the table by country on every draw of labor."""

    def test_one_row_per_leaf_year_and_country(self, projection_store, temp_dir):
        """Test the outcome of every leaf by country, with the temperature of its climate model."""
        folder = temp_dir / "draws"
        build(projection_store, folder)
        people = income(projection_store)
        expected = by_country(leaf_rows(folder, "physical", "labor_low_risk"), people, False)
        temperature = pd.read_parquet(folder / "temperature.parquet")

        made, entries = tables(projection_store, temp_dir / "tables", "country-draws")
        table = made[COUNTRY_DRAWS_FILE]

        # 46 leaves, 12 years, 3 countries
        assert len(table) == 46 * 12 * 3 == entries[COUNTRY_DRAWS_FILE]["rows"]
        assert list(table.columns) == [
            "rcp", "ssp", "model", "batch", "gcm", "year", "region", "labor_combined",
            "labor_high_risk", "labor_low_risk", *T, "pop", "gdppc",
        ]
        assert table["labor_low_risk"].dtype == np.float32
        both = table.rename(columns={"model": "iam"}).merge(
            expected, on=LEAF + ["year", "region"], validate="1:1"
        )
        assert len(both) == len(table)
        # The products are in 32 bits: a mean near 0 keeps their rounding
        np.testing.assert_allclose(both["labor_low_risk"], both["value"], rtol=1e-5, atol=1e-6)
        own = table.merge(temperature, on=["rcp", "gcm", "year"], suffixes=("", "_e"))
        for name in T:
            np.testing.assert_array_equal(own[name], own[f"{name}_e"])

    def test_total_is_put_per_person_in_each_row(self, projection_store, temp_dir):
        """Test the valued layer: the sum of the regions of a leaf over the population of the country."""
        folder = temp_dir / "draws"
        build(projection_store, folder, layer="valued")
        people = income(projection_store)
        expected = by_country(leaf_rows(folder, "valued", "labor_combined"), people, True).merge(
            country_income_table(people), on=["ssp", "iam", "year", "region"]
        )

        made, _ = tables(projection_store, temp_dir / "tables", "country-draws", layer="valued")
        table = made[COUNTRY_DRAWS_FILE].rename(columns={"model": "iam"})

        column = "labor_combined_usd_per_person"
        both = table.merge(expected, on=LEAF + ["year", "region"], suffixes=("", "_e"), validate="1:1")
        # The 48 leaves with the files of the valued layer, the countries with a population
        assert len(both) == 48 * 12 * 2
        np.testing.assert_allclose(both[column], both["value"] / both["pop_e"], rtol=1e-6)
        assert len(table) == len(both) and "CCC" not in set(table["region"])

    def test_command_writes_the_tables(self, projection_store, temp_dir):
        """Test the command: the tables of each build under the folder given."""
        for target in ("means", "country-draws"):
            out = temp_dir / "place" / target
            code = main([
                "labor", "--layer", "physical", "--target", target,
                "--store", str(projection_store["store"]),
                "--climate", str(projection_store["climate"]),
                "--econ", str(projection_store["econ"]),
                "--weights", str(projection_store["weights"]),
                "--out", str(out), "--years", "2010", "2021", "--workers", "2",
            ])

            assert code == 0
            assert sorted(p.name for p in out.iterdir()) == sorted(
                name + end for name in table_files(target) for end in ("", ENTRY_SUFFIX)
            )
