"""
Tests for the agriculture valued sector of the builder, on the made-up valuation tree.
"""

import json

import numpy as np
import pandas as pd
import pytest
import yaml

from flexdamage.build.draws import build_ir_draws, draws_tasks
from flexdamage.build.tables import build_tables
from flexdamage.build.sectors import SECTORS, agriculture, agriculture_value
from flexdamage.config import load_config

from conftest import (
    AGVAL_ENDS_EARLY,
    AGVAL_FILE,
    AGVAL_GROUPS,
    AGVAL_LACKS_FILE,
    AGVAL_OTHER_LAYOUT,
    STORE_REGIONS,
    STORE_YEARS,
)
from test_build_draws import YEARS, assert_same_fit, rows_of, run
from test_build_mortality import two_configs
from test_build_tables import CELL, by_country, country_income_table, income, over_models

OUTCOME = "welfare_change"
COLUMN = "damages_per_person"
VARIABLE = "wc_no_reallocation"


def build(store, out, **more):
    """Write the draws folder of agriculture valued from the made-up tree."""
    return build_ir_draws(
        "agriculture_value", "valued", store["store"], store["climate"], store["econ"],
        store["weights"], out, years=STORE_YEARS, **more
    )


def stored(path, years):
    """Read the variable of a file with xarray on the years, by year and region."""
    import xarray as xr

    with xr.open_dataset(path, decode_times=False) as ds:
        values = ds[VARIABLE].squeeze(drop=True).transpose("year", "region")
        return values.sel(year=list(years)).values


class TestValuationLeaves:
    """Tests for the file and the outcome of one leaf of the valuation tree."""

    def test_sector_is_listed(self):
        """Test that the sector is found by its name, with its years, scenarios and weights."""
        scenarios = agriculture_value.SCENARIOS

        assert SECTORS["agriculture_value"] is agriculture_value
        assert agriculture_value.YEARS == (2010, 2098) and agriculture_value.LAYERS == ("valued",)
        assert scenarios["ssp"] == ("SSP2", "SSP3")
        assert len(scenarios["rcp"]) * len(scenarios["ssp"]) * len(scenarios["iam"]) == 8
        assert agriculture_value.MODEL_WEIGHTS is agriculture.MODEL_WEIGHTS

    def test_leaf_values(self, valuation_store):
        """Test that the outcome is the variable of the file by year and region, in 64 bits."""
        leaf = valuation_store["store"].joinpath("batch0", "rcp85", "CanESM2", "low", "SSP3")

        regions, values = agriculture_value.leaf_values(leaf, "valued", YEARS)
        no_labels, same = agriculture_value.leaf_values(leaf, "valued", YEARS, [OUTCOME], labels=False)
        _, wider = agriculture_value.leaf_values(leaf, "valued", [1999, 2001, 2021, 2022])

        assert regions.tolist() == STORE_REGIONS and no_labels.tolist() == []
        assert agriculture_value.leaf_regions(leaf, "valued").tolist() == STORE_REGIONS
        assert list(values) == [OUTCOME]
        assert values[OUTCOME].dtype == np.float64 and values[OUTCOME].shape == (12, 6)
        expected = stored(leaf / AGVAL_FILE, YEARS)
        assert np.array_equal(values[OUTCOME], expected, equal_nan=True)
        assert np.isfinite(values[OUTCOME][:, :5]).all() and np.isnan(values[OUTCOME][:, 5]).all()
        assert np.array_equal(same[OUTCOME], values[OUTCOME], equal_nan=True)
        # A year the file lacks is missing, and the file starts before the years of the fits
        assert np.isnan(wider[OUTCOME][[0, 3]]).all()
        assert np.array_equal(wider[OUTCOME][1:3], stored(leaf / AGVAL_FILE, [2001, 2021]), equal_nan=True)
        assert np.isnan(wider[OUTCOME][1, 0]) and np.isfinite(wider[OUTCOME][1, 1:5]).all()
        with pytest.raises(ValueError, match="no outcome"):
            agriculture_value.leaf_values(leaf, "valued", YEARS, [VARIABLE])

    def test_trading_groups(self, valuation_store):
        """Test that a leaf gives the trading group of each region."""
        leaf = valuation_store["store"].joinpath(*valuation_store["leaves"][0])

        columns = agriculture_value.region_columns(leaf, "valued")

        assert list(columns) == ["trading_group"]
        assert columns["trading_group"].tolist() == AGVAL_GROUPS

    def test_leaves_that_cannot_be_used(self, valuation_store):
        """Test why a leaf is left out: no file, years it lacks, or another layout."""
        store = valuation_store["store"]
        check = agriculture_value.check_leaf

        assert check(store.joinpath(*valuation_store["leaves"][0]), "valued", YEARS) is None
        assert check(store.joinpath(*AGVAL_LACKS_FILE), "valued", YEARS) == f"no {AGVAL_FILE}"
        assert check(store.joinpath(*AGVAL_ENDS_EARLY), "valued", YEARS) == (
            f"{AGVAL_FILE} lacks 2 of the years, the first 2020"
        )
        reason = check(store.joinpath(*AGVAL_OTHER_LAYOUT), "valued", YEARS)
        assert reason.startswith(f"{VARIABLE} of {AGVAL_FILE} is on")
        assert reason.endswith("longer than 1 on ['region', 'variable', 'year'], not on ['region', 'year'] alone")
        with pytest.raises(ValueError, match="longer than 1 on"):
            agriculture_value.leaf_values(store.joinpath(*AGVAL_OTHER_LAYOUT), "valued", YEARS)
        with pytest.raises(ValueError, match="has the layers"):
            check(store.joinpath(*valuation_store["leaves"][0]), "physical", YEARS)


class TestValuationDraws:
    """Tests for the draws folder of agriculture valued and the fit that reads it."""

    def test_folder_of_the_valuation(self, valuation_store, temp_dir):
        """Test the entry of the folder, the leaves used and the trading groups of the regions."""
        entry = build(valuation_store, temp_dir / "draws")
        leaves = pd.read_parquet(temp_dir / "draws" / "leaves.parquet")
        regions = pd.read_parquet(temp_dir / "draws" / "regions.parquet")

        assert (entry["sector"], entry["layer"], entry["files"]) == ("agriculture_value", "valued", [AGVAL_FILE])
        assert entry["units"] == "2005 USD per person per year" and entry["per_person"] is True
        assert entry["outcomes"] == {COLUMN: VARIABLE}
        assert (entry["leaves"], entry["leaves_used"], entry["groups"], entry["regions"]) == (72, 45, 6, 6)
        not_used = entry["leaves_not_used"]
        assert not_used["scenario not used"] == 24 and not_used[f"no {AGVAL_FILE}"] == 1
        assert not_used[f"{AGVAL_FILE} lacks 2 of the years, the first 2020"] == 1 and len(not_used) == 4
        assert entry["sources"]["weights_of_sector"] == agriculture.MODEL_WEIGHTS
        assert set(leaves.loc[leaves["usable"], "ssp"]) == {"SSP2", "SSP3"}
        in_scenario = leaves[leaves["usable"]].groupby(["rcp", "ssp", "iam"])["leaf_weight"].sum()
        assert in_scenario.xs("rcp45").to_numpy() == pytest.approx(0.9)
        assert in_scenario.xs("rcp85").to_numpy() == pytest.approx(0.836)
        assert regions.columns.tolist() == ["position", "region", "country", "trading_group"]
        assert regions["trading_group"].tolist() == AGVAL_GROUPS

    def test_fit_from_the_leaves_matches_the_table(self, valuation_store, test_config, temp_dir):
        """Test that the fit from the leaves, clustered by trading group, is the fit on their rows."""
        folder = temp_dir / "draws"
        build(valuation_store, folder)
        groups = pd.read_parquet(folder / "regions.parquet")[["region", "trading_group"]]
        table = temp_dir / "rows.parquet"
        rows_of(folder, OUTCOME).merge(groups, on="region").to_parquet(table, index=False)
        from_draws, from_table = two_configs(test_config, folder, table, COLUMN)
        from_draws["data"]["columns"]["cluster"] = "trading_group"
        from_table["data"]["columns"]["cluster"] = "trading_group"
        path = temp_dir / "valuation.yaml"
        path.write_text(yaml.dump(from_draws))
        files = {name for task in draws_tasks(load_config(path)) for name, _, _ in task.inputs()}

        on_table = run(from_table, temp_dir)
        on_draws = run(from_draws, temp_dir)

        # 45 leaves of 12 years and 5 regions with a value and an income
        assert on_draws[2]["n_observations"] == on_table[2]["n_observations"] == 45 * 12 * 5
        assert len(files) == 45 and all(name.endswith(AGVAL_FILE) for name in files)
        assert json.loads((folder / "draws.json").read_text())["leaves_used"] == 45
        assert_same_fit(on_draws, on_table)

    def test_cluster_must_be_of_the_folder(self, valuation_store, test_config, temp_dir):
        """Test that a cluster the folder does not hold stops the fit, with those it holds."""
        folder = temp_dir / "draws"
        build(valuation_store, folder)
        from_draws, _ = two_configs(test_config, folder, temp_dir / "none.parquet", COLUMN)
        from_draws["data"]["columns"]["cluster"] = "market"
        path = temp_dir / "valuation.yaml"
        path.write_text(yaml.dump(from_draws))

        with pytest.raises(ValueError, match=r"columns.cluster must be among \['country', 'trading_group', 'batch'"):
            draws_tasks(load_config(path))


class TestValuationTables:
    """Tests for the tables on means and by country of agriculture valued."""

    def test_tables_hold_the_trading_group(self, valuation_store, temp_dir):
        """Test the welfare per person of a region and of a country, each with its trading group."""
        store = valuation_store
        places = ("agriculture_value", "valued", store["store"], store["climate"], store["econ"],
                  store["weights"])
        build(store, temp_dir / "draws")
        leaves = pd.read_parquet(temp_dir / "draws" / "leaves.parquet")
        frames = []
        for leaf in leaves[leaves["usable"]].itertuples():
            regions, values = agriculture_value.leaf_values(leaf.leaf, "valued", YEARS)
            frames.append(pd.DataFrame({
                "batch": leaf.batch, "rcp": leaf.rcp, "gcm": leaf.gcm, "iam": leaf.iam, "ssp": leaf.ssp,
                "weight": leaf.weight, "year": np.repeat(YEARS, len(regions)),
                "region": np.tile(regions, len(YEARS)), "value": values["welfare_change"].ravel(),
            }))
        rows = pd.concat(frames, ignore_index=True)
        people = income(store)
        of_region = over_models(rows, CELL).merge(people, on=["ssp", "iam", "year", "region"])
        with_value = rows[rows["value"].notna()]
        of_country = over_models(by_country(with_value, people, True), CELL).merge(
            country_income_table(people), on=["ssp", "iam", "year", "region"]
        )

        means = build_tables("means", *places, temp_dir / "means", years=STORE_YEARS)
        draws = build_tables("country-draws", *places, temp_dir / "country", years=STORE_YEARS)

        by_region = pd.read_parquet(temp_dir / "means" / "ir_means.parquet")
        assert list(by_region.columns)[:7] == [
            "rcp", "ssp", "model", "year", "region", "trading_group", "damages_per_person",
        ]
        assert means["ir_means.parquet"]["columns"] == list(by_region.columns)
        groups = dict(zip(STORE_REGIONS, AGVAL_GROUPS))
        assert (by_region["trading_group"] == by_region["region"].map(groups)).all()
        # The last region of the files has no value, so no rows
        assert sorted(by_region["region"].unique()) == sorted(STORE_REGIONS[:-1])
        both = by_region.rename(columns={"model": "iam"}).merge(of_region, on=CELL, suffixes=("", "_e"))
        assert len(both) == len(by_region) == 8 * 12 * 5
        np.testing.assert_allclose(
            both["damages_per_person"], both["value"] / both["pop_e"].astype(float), rtol=1e-6
        )

        # A country has the group most of its regions have: AAA is G1, G1 and G2
        nations = pd.read_parquet(temp_dir / "means" / "country_means.parquet")
        assert dict(zip(nations["region"], nations["trading_group"])) == {"AAA": "G1", "BBB": "G2"}
        both = nations.rename(columns={"model": "iam"}).merge(of_country, on=CELL, suffixes=("", "_e"))
        assert len(both) == len(nations) == 8 * 12 * 2
        np.testing.assert_allclose(
            both["damages_per_person"], both["value"] / both["pop_e"].astype(float), rtol=1e-6
        )
        per_draw = pd.read_parquet(temp_dir / "country" / "country_draws.parquet")
        assert dict(zip(per_draw["region"], per_draw["trading_group"])) == {"AAA": "G1", "BBB": "G2"}
        # Every leaf used, 12 years, the two countries with a value
        used = int(leaves["usable"].sum())
        assert draws["country_draws.parquet"]["rows"] == len(per_draw) == used * 12 * 2
