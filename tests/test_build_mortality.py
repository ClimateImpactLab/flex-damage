"""
Tests for the mortality sector of the builder, on a made-up mortality projection store.
"""

import copy
import json

import numpy as np
import pandas as pd
import pytest
import yaml

from flexdamage.build.covariates import IAM_NAMES
from flexdamage.build.draws import build_ir_draws, draws_tasks, list_leaves
from flexdamage.build.tables import build_tables
from flexdamage.config import load_config
from flexdamage.build.sectors import SECTORS, mortality

from conftest import (
    COSTS_END_EARLY,
    COSTS_UNLABELLED,
    COSTS_END_EARLY,
    MORTALITY_AGGREGATED_ENDS_EARLY,
    MORTALITY_FILES,
    MORTALITY_NO_AGGREGATED,
    STORE_REGIONS,
    STORE_YEARS,
    write_leaf_file,
)
from test_build_draws import YEARS, assert_same_fit, rows_of, run, stored
from test_build_tables import CELL, over_models

PLAIN, HIST, COSTS = MORTALITY_FILES
NO_COSTS = ("batch15", "rcp85", "inmcm4", "low", "SSP3")
OTHER_SCENARIO = ("batch0", "rcp45", "CCSM4", "high", "SSP5")
OUTCOME = "adjusted_mortality_ub"


def build(store, out, layer="physical"):
    """Write the draws folder of mortality from the made-up store."""
    return build_ir_draws(
        "mortality", layer, store["store"], store["climate"], store["econ"],
        store["weights"], out, years=STORE_YEARS,
    )


def two_configs(test_config, folder, table, column):
    """A config that reads a draws folder, and one that reads the table of its rows."""
    test_config["estimation"]["gamma"].update(dependent="log_abs", trim_percentile=0.05, backend="sums")
    columns = {"temperature": "temperature_anomaly_2001_2010", "income": "gdppc",
               "region": "region", "year": "year", "scenario_columns": ["rcp", "ssp"]}
    from_draws, from_table = copy.deepcopy(test_config), copy.deepcopy(test_config)
    from_draws["data"] = {"source": str(folder), "format": "draws",
                          "columns": {**columns, "y": column, "weight": "pop"}}
    from_table["data"] = {"source": str(table), "format": "parquet",
                          "columns": {**columns, "y": "outcome", "weight": "weight"}}
    return from_draws, from_table


def member(store, number, rcp, gcm, ssp, iam):
    """The address of a member of a made-up valued store."""
    return mortality.member_address(store / f"mortality_damages_batch{number}.zarr", rcp, gcm, ssp, iam)


def expected_damages(store, number, rcp, gcm, ssp, model):
    """The outcome of a member of a valued store, read with xarray."""
    import xarray as xr

    with xr.open_zarr(store / f"mortality_damages_batch{number}.zarr", chunks=None) as ds:
        one = ds.sel(rcp=rcp, gcm=gcm, ssp=ssp, model=model, scaling="epa_scaled", valuation="vly",
                     year=YEARS).isel(batch=0).transpose("year", "region")
        deaths, hist, costs = (np.asarray(one[name].values) for name in (
            "monetized_deaths", "monetized_histclim_deaths", "monetized_costs"))
    return (deaths - hist) + costs


def expected_outcome(leaf):
    """The outcome of a leaf from its three files, in float32 and in the order of the builders of 2.0.0."""
    plain, hist = stored(leaf / PLAIN, "rebased", YEARS), stored(leaf / HIST, "rebased", YEARS)
    return (plain + stored(leaf / COSTS, "costs_ub", YEARS) / np.float32(100000.0)) - hist


class TestMortalityLeaves:
    """Tests for the outcome of one leaf of the mortality store."""

    def test_sector_is_listed(self):
        """Test that the sector is found by its name, with its files and its sixteen scenarios."""
        scenarios = {
            (rcp, ssp, iam)
            for allowed in mortality.SCENARIOS
            for rcp in allowed["rcp"] for ssp in allowed["ssp"] for iam in allowed["iam"]
        }

        assert SECTORS["mortality"] is mortality and mortality.YEARS == (2010, 2099)
        assert list(mortality.FILES["physical"]) == MORTALITY_FILES
        assert len(scenarios) == 16
        assert ("rcp45", "SSP1", "low") in scenarios and ("rcp85", "SSP5", "high") in scenarios
        assert ("rcp45", "SSP5", "low") not in scenarios and ("rcp85", "SSP1", "high") not in scenarios

    def test_leaf_values(self, mortality_store):
        """Test that the outcome is the deaths with the upper costs less the historical deaths."""
        leaf = mortality_store["store"].joinpath("batch0", "rcp85", "inmcm4", "low", "SSP3")

        regions, values = mortality.leaf_values(leaf, "physical", YEARS)
        no_labels, same = mortality.leaf_values(leaf, "physical", YEARS, [OUTCOME], labels=False)

        assert regions.tolist() == STORE_REGIONS and no_labels.tolist() == []
        assert list(values) == [OUTCOME]
        assert values[OUTCOME].dtype == np.float32 and values[OUTCOME].shape == (12, 6)
        assert np.array_equal(values[OUTCOME], expected_outcome(leaf))
        assert np.array_equal(same[OUTCOME], values[OUTCOME])
        with pytest.raises(ValueError, match="no outcome"):
            mortality.leaf_values(leaf, "physical", YEARS, ["rebased_diff"])

    def test_costs_without_labels(self, mortality_store):
        """Test that a costs file without region labels is taken in the order of the other files."""
        leaf = mortality_store["store"].joinpath(*COSTS_UNLABELLED)

        regions, values = mortality.leaf_values(leaf, "physical", YEARS)

        assert regions.tolist() == STORE_REGIONS
        assert np.array_equal(values[OUTCOME], expected_outcome(leaf))

    def test_costs_of_other_regions(self, mortality_store):
        """Test that a costs file that lists other regions stops the read."""
        leaf = mortality_store["store"].joinpath("batch0", "rcp85", "inmcm4", "low", "SSP3")
        (leaf / COSTS).unlink()
        write_leaf_file(leaf / COSTS, ["costs_lb", "costs_ub"], range(2008, 2022),
                        STORE_REGIONS[::-1], np.random.default_rng(1))

        with pytest.raises(ValueError, match="lists other regions"):
            mortality.leaf_values(leaf, "physical", YEARS)

    def test_year_a_file_lacks_is_missing(self, mortality_store):
        """Test that a leaf whose costs file ends early keeps its other years."""
        leaf = mortality_store["store"].joinpath(*COSTS_END_EARLY)

        _, values = mortality.leaf_values(leaf, "physical", YEARS)

        assert mortality.check_leaf(leaf, "physical", YEARS) is None
        assert np.isnan(values[OUTCOME][-1]).all() and np.isfinite(values[OUTCOME][:-1]).all()
        assert mortality.check_leaf(leaf, "physical", [2030]) == f"{PLAIN} has none of the years"

    def test_leaf_without_costs(self, mortality_store):
        """Test that a leaf without its costs file cannot be used."""
        leaves = list_leaves(mortality_store["store"], mortality.FILES["physical"])
        keys = [tuple(row) for row in leaves[["batch", "rcp", "gcm", "iam", "ssp"]].to_numpy()]

        assert [key for key, complete in zip(keys, leaves["complete"]) if not complete] == [NO_COSTS]
        assert mortality.check_leaf(mortality_store["store"].joinpath(*NO_COSTS), "physical", YEARS) == (
            f"no {COSTS}"
        )


class TestMortalityDraws:
    """Tests for the draws folder of mortality and the fit that reads it."""

    def test_folder_of_mortality(self, mortality_store, temp_dir):
        """Test the entry of the folder: the leaves used, the ones left out and the outcome."""
        entry = build(mortality_store, temp_dir / "draws")

        assert (entry["sector"], entry["layer"], entry["files"]) == ("mortality", "physical", MORTALITY_FILES)
        assert entry["units"] == "deaths per person per year" and entry["per_person"] is False
        assert list(entry["outcomes"]) == [OUTCOME]
        assert (entry["leaves"], entry["leaves_used"], entry["groups"], entry["regions"]) == (50, 48, 6, 6)
        assert entry["leaves_not_used"] == {"scenario not used": 1, f"no {COSTS}": 1}

    def test_fit_from_the_leaves_matches_the_table(self, mortality_store, test_config, temp_dir):
        """Test that the fit from the leaves is the fit on the table of their rows."""
        folder = temp_dir / "draws"
        build(mortality_store, folder)
        table = temp_dir / "rows.parquet"
        rows_of(folder, OUTCOME).to_parquet(table, index=False)
        from_draws, from_table = two_configs(test_config, folder, table, OUTCOME)

        on_table = run(from_table, temp_dir)
        on_draws = run(from_draws, temp_dir)

        # 48 leaves of 12 years and 5 regions with income, less the year one costs file lacks
        assert on_draws[2]["n_observations"] == on_table[2]["n_observations"] == 48 * 12 * 5 - 5
        assert json.loads((folder / "draws.json").read_text())["leaves_used"] == 48
        assert_same_fit(on_draws, on_table)


class TestMortalityValued:
    """Tests for the valued layer of mortality: the members of the stores of the publication."""

    def test_members_of_the_stores(self, mortality_valued_store):
        """Test that every member of every store is a leaf, with the growth models under their names."""
        store = mortality_valued_store["store"]

        leaves = mortality.list_leaves(store, "valued")

        assert mortality.list_leaves(store, "physical") is None
        assert len(leaves) == 2 * 2 * 4 * 2 * 2 and leaves["complete"].all()
        assert sorted(leaves["batch"].unique()) == ["batch0", "batch1"]
        assert sorted(leaves["iam"].unique()) == ["high", "low"]
        assert member(store, 1, "rcp85", "inmcm4", "SSP3", "low") in set(leaves["leaf"])

    @pytest.mark.parametrize("iam, model", [("low", "IIASA GDP"), ("high", "OECD Env-Growth")])
    def test_member_values(self, mortality_valued_store, iam, model):
        """Test that the outcome is the deaths less the historical deaths plus the costs, in 64 bits."""
        store = mortality_valued_store["store"]
        leaf = member(store, 1, "rcp85", "inmcm4", "SSP3", iam)

        regions, values = mortality.leaf_values(leaf, "valued", YEARS)
        no_labels, same = mortality.leaf_values(leaf, "valued", YEARS, ["monetized_damages"], labels=False)

        assert regions.tolist() == STORE_REGIONS and no_labels.tolist() == []
        assert list(values) == ["monetized_damages"]
        assert values["monetized_damages"].dtype == np.float64
        assert np.array_equal(
            values["monetized_damages"], expected_damages(store, 1, "rcp85", "inmcm4", "SSP3", model)
        )
        assert np.array_equal(same["monetized_damages"], values["monetized_damages"])
        with pytest.raises(ValueError, match="no outcome"):
            mortality.leaf_values(leaf, "valued", YEARS, [OUTCOME])

    def test_years_the_store_lacks_are_missing(self, mortality_valued_store):
        """Test that a year outside the store is missing and the others are read."""
        leaf = member(mortality_valued_store["store"], 0, "rcp45", "CCSM4", "SSP2", "high")
        _, all_years = mortality.leaf_values(leaf, "valued", YEARS)

        _, values = mortality.leaf_values(leaf, "valued", [2009, 2012, 2013, 2030])

        assert np.isnan(values["monetized_damages"][[0, 3]]).all()
        assert np.array_equal(values["monetized_damages"][1:3], all_years["monetized_damages"][2:4])

    def test_member_without_values(self, mortality_valued_store):
        """Test why a member cannot be used: no value, or a label the store does not have."""
        store = mortality_valued_store["store"]

        assert mortality.check_leaf(member(store, 0, "rcp85", "CCSM4", "SSP2", "low"), "valued", YEARS) is None
        assert mortality.check_leaf(member(store, 0, "rcp85", "MIROC5", "SSP2", "low"), "valued", YEARS) is None
        assert mortality.check_leaf(member(store, 0, "rcp45", "MIROC5", "SSP2", "low"), "valued", YEARS) == (
            "no value in the store"
        )
        assert mortality.check_leaf(member(store, 0, "rcp45", "CCSM4", "SSP5", "low"), "valued", YEARS).endswith(
            "has no ssp SSP5"
        )
        assert mortality.check_leaf(member(store, 0, "rcp45", "CCSM4", "SSP2", "low"), "valued", [2050]) == (
            "the store has none of the years"
        )

    def test_folder_of_the_valued_layer(self, mortality_valued_store, temp_dir):
        """Test the entry of the folder and the files a task follows."""
        entry = build(mortality_valued_store, temp_dir / "draws", layer="valued")

        assert (entry["sector"], entry["layer"], entry["files"]) == ("mortality", "valued", [])
        assert entry["units"] == "2019 USD per person per year" and entry["per_person"] is True
        assert list(entry["outcomes"]) == ["damages_per_person"]
        assert (entry["leaves"], entry["leaves_used"], entry["groups"], entry["regions"]) == (64, 48, 6, 6)
        assert entry["leaves_not_used"] == {"no value in the store": 8, "no temperature series": 8}

    def test_member_without_values_needs_no_weight(self, mortality_valued_store, temp_dir):
        """Test that a climate model the stores hold no value for needs no weight."""
        entry = build(mortality_valued_store, temp_dir / "draws", layer="valued")

        leaves = pd.read_parquet(temp_dir / "draws" / "leaves.parquet")
        assert entry["leaves_used"] == 48
        assert leaves.loc[leaves["gcm"] == "MIROC5", "weight"].isna().all()
        assert leaves.loc[leaves["usable"], "weight"].notna().all()

    def test_fit_from_the_stores_matches_the_table(self, mortality_valued_store, test_config, temp_dir):
        """Test that the fit from the members, per person, is the fit on the table of their rows."""
        folder = temp_dir / "draws"
        build(mortality_valued_store, folder, layer="valued")
        table = temp_dir / "rows.parquet"
        rows_of(folder, "monetized_damages").to_parquet(table, index=False)
        from_draws, from_table = two_configs(test_config, folder, table, "damages_per_person")
        path = temp_dir / "valued.yaml"
        path.write_text(yaml.dump(from_draws))
        files = [name for task in draws_tasks(load_config(path)) for name, _, _ in task.inputs()]

        on_table = run(from_table, temp_dir)
        on_draws = run(from_draws, temp_dir)

        assert on_draws[2]["n_observations"] == on_table[2]["n_observations"] == 48 * 12 * 5
        assert_same_fit(on_draws, on_table)
        # each of the six tasks follows the three variables of the two stores
        assert len(files) == 6 * 2 * 3 and all(name.endswith(".zarray") for name in files)


def aggregated(name):
    """The name of the aggregated file of a file of a leaf."""
    return name.replace(".nc4", "-aggregated.nc4")


def expected_by_country(leaf, costs_years=YEARS):
    """The outcome of the countries of a leaf from its aggregated files, read with xarray."""
    rows = [1, 3, 5]
    plain = stored(leaf / aggregated(PLAIN), "rebased", YEARS)[:, rows]
    hist = stored(leaf / aggregated(HIST), "rebased", YEARS)[:, rows]
    costs = np.zeros_like(plain)
    costs[: len(costs_years)] = stored(leaf / aggregated(COSTS), "costs_ub", list(costs_years))[:, rows]
    return (plain + costs / np.float32(100000.0)) - hist


class TestMortalityCountries:
    """Tests for the countries of the physical layer, read from the aggregated files of a leaf."""

    def test_layer_that_holds_the_countries(self):
        """Test that the physical layer alone holds the countries, in its aggregated files."""
        assert mortality.COUNTRY_LAYERS == ("physical",)
        assert mortality.COUNTRY_FILES["physical"] == tuple(aggregated(name) for name in MORTALITY_FILES)
        with pytest.raises(ValueError, match="valued layer of mortality hold no countries"):
            mortality.country_values("anywhere", "valued", YEARS)

    def test_country_values(self, mortality_store):
        """Test the outcome of the countries: the rows without a dot that are not a group."""
        leaf = mortality_store["store"].joinpath("batch0", "rcp45", "CCSM4", "low", "SSP3")

        countries, values = mortality.country_values(leaf, "physical", YEARS)
        without_labels, again = mortality.country_values(leaf, "physical", YEARS, labels=False)

        assert countries.tolist() == ["AAA", "BBB", "CCC"] and without_labels.size == 0
        assert list(values) == [OUTCOME] and values[OUTCOME].dtype == np.float32
        np.testing.assert_array_equal(values[OUTCOME], expected_by_country(leaf))
        np.testing.assert_array_equal(again[OUTCOME], values[OUTCOME])

    def test_year_the_costs_lack_adds_no_cost(self, mortality_store):
        """Test that the last year of a leaf whose aggregated costs end in 2020 has no cost in it."""
        leaf = mortality_store["store"].joinpath(*COSTS_END_EARLY)

        values = mortality.country_values(leaf, "physical", YEARS)[1][OUTCOME]

        np.testing.assert_array_equal(values, expected_by_country(leaf, costs_years=YEARS[:-1]))
        assert np.isfinite(values).all()

    def test_leaf_without_its_countries(self, mortality_store):
        """Test that a leaf has no countries without its aggregated files, or when one lacks a year."""
        store = mortality_store["store"]

        assert mortality.country_values(store.joinpath(*MORTALITY_NO_AGGREGATED), "physical", YEARS) is None
        ends_early = store.joinpath(*MORTALITY_AGGREGATED_ENDS_EARLY)
        assert mortality.country_values(ends_early, "physical", YEARS) is None
        assert mortality.country_values(ends_early, "physical", YEARS[:-1]) is not None

    def test_tables_by_country(self, mortality_store, temp_dir):
        """Test that the tables by country hold the countries of the files, and leave two leaves out."""
        store = mortality_store
        places = ("mortality", "physical", store["store"], store["climate"], store["econ"],
                  store["weights"])
        build(store, temp_dir / "draws")
        leaves = pd.read_parquet(temp_dir / "draws" / "leaves.parquet")
        frames = []
        for leaf in leaves[leaves["usable"]].itertuples():
            found = mortality.country_values(leaf.leaf, "physical", YEARS)
            if found is None:
                continue
            frames.append(pd.DataFrame({
                "batch": leaf.batch, "rcp": leaf.rcp, "gcm": leaf.gcm, "iam": leaf.iam, "ssp": leaf.ssp,
                "weight": leaf.weight, "year": np.repeat(YEARS, 3), "region": np.tile(found[0], len(YEARS)),
                "value": found[1][OUTCOME].ravel().astype(float),
            }))
        rows = pd.concat(frames, ignore_index=True)

        means = build_tables("means", *places, temp_dir / "means", years=STORE_YEARS)
        draws = build_tables("country-draws", *places, temp_dir / "country", years=STORE_YEARS)

        entry = means["country_means.parquet"]
        assert (entry["leaves_used"], entry["leaves_without_countries"], entry["regions"]) == (48, 2, 3)
        table = pd.read_parquet(temp_dir / "means" / "country_means.parquet").rename(columns={"model": "iam"})
        both = table.merge(over_models(rows, CELL), on=CELL, validate="1:1")
        assert len(both) == len(table) == 8 * 12 * 3
        np.testing.assert_allclose(both[OUTCOME], both["value"], rtol=1e-12)
        np.testing.assert_array_equal(both["n_models_x"], both["n_models_y"])
        # CCC is a country of the files that the income store does not have
        assert table.loc[table["region"] == "CCC", "pop"].isna().all()
        # The table by impact region takes every leaf, and its regions
        by_region = pd.read_parquet(temp_dir / "means" / "ir_means.parquet")
        assert sorted(by_region["region"].unique()) == sorted(STORE_REGIONS)
        assert means["ir_means.parquet"]["regions"] == len(STORE_REGIONS)

        per_draw = pd.read_parquet(temp_dir / "country" / "country_draws.parquet").rename(columns={"model": "iam"})
        keys = ["batch", "rcp", "gcm", "iam", "ssp", "year", "region"]
        one = per_draw.merge(rows, on=keys, validate="1:1")
        assert len(one) == len(per_draw) == 46 * 12 * 3 == draws["country_draws.parquet"]["rows"]
        np.testing.assert_array_equal(one[OUTCOME], one["value"].astype("float32"))

    def test_valued_countries_are_made_of_their_regions(self, mortality_valued_store, temp_dir):
        """Test the valued layer: the dollars of the regions of a country over its population."""
        import xarray as xr

        store = mortality_valued_store
        tables = build_tables(
            "means", "mortality", "valued", store["store"], store["climate"], store["econ"],
            store["weights"], temp_dir / "means", years=STORE_YEARS,
        )

        assert tables["country_means.parquet"]["leaves_without_countries"] == 0
        by_region = pd.read_parquet(temp_dir / "means" / "ir_means.parquet")
        by_country = pd.read_parquet(temp_dir / "means" / "country_means.parquet")
        with xr.open_zarr(store["econ"], chunks=None) as ds:
            people = ds["pop"].to_dataframe().reset_index().replace({"model": IAM_NAMES})
        by_region = by_region.merge(people, on=["ssp", "model", "year", "region"], suffixes=("", "_store"))
        by_region["country"] = by_region["region"].str.split(".").str[0]
        by_region["dollars"] = by_region["damages_per_person"] * by_region["pop_store"].astype(float)
        sums = by_region.groupby(["rcp", "ssp", "model", "year", "country"], as_index=False).agg(
            dollars=("dollars", "sum"), pop=("pop_store", "sum")
        )
        both = by_country.merge(
            sums, left_on=["rcp", "ssp", "model", "year", "region"],
            right_on=["rcp", "ssp", "model", "year", "country"], suffixes=("", "_e"),
        )
        assert len(both) == len(by_country) > 0
        np.testing.assert_allclose(both["damages_per_person"], both["dollars"] / both["pop_e"], rtol=1e-6)
