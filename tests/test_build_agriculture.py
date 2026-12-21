"""
Tests for the agriculture sector of the builder, on the made-up projection tree of a crop.
"""

import json

import numpy as np
import pandas as pd
import pytest
import yaml

from flexdamage.build.draws import build_ir_draws, draws_tasks
from flexdamage.build.tables import build_tables
from flexdamage.build.sectors import SECTORS, agriculture
from flexdamage.config import load_config

from conftest import (
    CROP_ENDS_EARLY,
    CROP_FILES,
    CROP_LACKS_FILE,
    STORE_REGIONS,
    STORE_YEARS,
    write_leaf_file,
)
from test_build_draws import YEARS, assert_same_fit, rows_of, run, stored
from test_build_mortality import two_configs
from test_build_tables import CELL, over_models

PLAIN, HIST = CROP_FILES
OUTCOME = "log_yield_impact"


def build(store, out, **more):
    """Write the draws folder of the crop from the made-up tree."""
    return build_ir_draws(
        "agriculture", "physical", store["store"], store["climate"], store["econ"],
        store["weights"], out, years=STORE_YEARS, **more
    )


class TestCropLeaves:
    """Tests for the files and the outcome of one leaf of a crop tree."""

    def test_sector_is_listed(self):
        """Test that the sector is found by its name, with its years, crops and scenarios."""
        scenarios = agriculture.SCENARIOS

        assert SECTORS["agriculture"] is agriculture and agriculture.YEARS == (2010, 2098)
        assert len(agriculture.CROPS) == 8 and "wheat_winter" in agriculture.CROPS
        assert len(scenarios["rcp"]) * len(scenarios["ssp"]) * len(scenarios["iam"]) == 12
        assert agriculture.MODEL_WEIGHTS["rcp85"]["access1-0"] == 0

    def test_files_are_named_after_the_crop(self, crop_store, temp_dir):
        """Test that the two files are found in the tree, and not the aggregated pair."""
        assert list(agriculture.store_files(crop_store["store"], "physical")) == CROP_FILES
        with pytest.raises(ValueError, match="has the layers"):
            agriculture.store_files(crop_store["store"], "valued")
        with pytest.raises(ValueError, match="has a file <crop>-<number>.nc4"):
            agriculture.store_files(temp_dir, "physical")

    def test_leaf_values(self, crop_store):
        """Test that the outcome is the yield with climate change less the historical one."""
        leaf = crop_store["store"].joinpath("batch0", "rcp85", "CanESM2", "low", "SSP3")

        regions, values = agriculture.leaf_values(leaf, "physical", YEARS)
        no_labels, same = agriculture.leaf_values(leaf, "physical", YEARS, [OUTCOME], labels=False)

        assert regions.tolist() == STORE_REGIONS and no_labels.tolist() == []
        assert list(values) == [OUTCOME]
        assert values[OUTCOME].dtype == np.float32 and values[OUTCOME].shape == (12, 6)
        expected = stored(leaf / PLAIN, "rebased", YEARS) - stored(leaf / HIST, "rebased", YEARS)
        assert np.array_equal(values[OUTCOME], expected)
        assert np.array_equal(same[OUTCOME], values[OUTCOME])
        with pytest.raises(ValueError, match="no outcome"):
            agriculture.leaf_values(leaf, "physical", YEARS, ["rebased"])

    def test_leaves_that_cannot_be_used(self, crop_store):
        """Test why a leaf is left out: a file that is not there, or that lacks years."""
        store = crop_store["store"]

        assert agriculture.check_leaf(store.joinpath(*crop_store["leaves"][0]), "physical", YEARS) is None
        assert agriculture.check_leaf(store.joinpath(*CROP_LACKS_FILE), "physical", YEARS) == f"no {HIST}"
        assert agriculture.check_leaf(store.joinpath(*CROP_ENDS_EARLY), "physical", YEARS) == (
            f"{PLAIN} lacks 2 of the years, the first 2020"
        )


class TestCropDraws:
    """Tests for the draws folder of a crop and the fit that reads it."""

    def test_folder_of_the_crop(self, crop_store, temp_dir):
        """Test the entry of the folder: the files, the leaves used and the weights of the sector."""
        entry = build(crop_store, temp_dir / "draws")

        assert (entry["sector"], entry["layer"], entry["files"]) == ("agriculture", "physical", CROP_FILES)
        assert entry["units"] == "log change in yield" and entry["per_person"] is False
        assert list(entry["outcomes"]) == [OUTCOME]
        assert (entry["leaves"], entry["leaves_used"], entry["groups"], entry["regions"]) == (48, 46, 6, 6)
        assert entry["leaves_not_used"] == {
            f"no {HIST}": 1, f"{PLAIN} lacks 2 of the years, the first 2020": 1,
        }
        assert entry["sources"]["weights_of_sector"] == agriculture.MODEL_WEIGHTS

    def test_weights_of_the_sector(self, crop_store, temp_dir):
        """Test that a climate model takes the weight of the sector where it has one."""
        build(crop_store, temp_dir / "draws")
        leaves = pd.read_parquet(temp_dir / "draws" / "leaves.parquet")

        weights = leaves.groupby(["rcp", "gcm"])["weight"].unique().apply(list).to_dict()
        assert weights == {
            ("rcp45", "CCSM4"): [0.5], ("rcp45", "inmcm4"): [0.3],
            ("rcp45", "surrogate_GFDL-CM3_89"): [0.1],
            ("rcp85", "CCSM4"): [0.5], ("rcp85", "inmcm4"): [0.3], ("rcp85", "CanESM2"): [0.036],
        }
        in_scenario = leaves[leaves["usable"]].groupby(["rcp", "ssp", "iam"])["leaf_weight"].sum()
        assert in_scenario.xs("rcp45").to_numpy() == pytest.approx(0.9)
        assert in_scenario.xs("rcp85").to_numpy() == pytest.approx(0.836)

    def test_fit_from_the_leaves_matches_the_table(self, crop_store, test_config, temp_dir):
        """Test that the fit from the leaves is the fit on the table of their rows."""
        folder = temp_dir / "draws"
        build(crop_store, folder)
        table = temp_dir / "rows.parquet"
        rows_of(folder, OUTCOME).to_parquet(table, index=False)
        from_draws, from_table = two_configs(test_config, folder, table, OUTCOME)
        path = temp_dir / "crop.yaml"
        path.write_text(yaml.dump(from_draws))
        files = {name for task in draws_tasks(load_config(path)) for name, _, _ in task.inputs()}

        on_table = run(from_table, temp_dir)
        on_draws = run(from_draws, temp_dir)

        # 46 leaves of 12 years and 5 regions with income, each with its two files
        assert on_draws[2]["n_observations"] == on_table[2]["n_observations"] == 46 * 12 * 5
        assert len(files) == 46 * 2 and all(name.endswith(tuple(CROP_FILES)) for name in files)
        assert json.loads((folder / "draws.json").read_text())["leaves_used"] == 46
        assert_same_fit(on_draws, on_table)


# The rows of an aggregated file of the made-up tree: three countries among the world, a region and a group
PAIR = [name.replace(".nc4", "-aggregated.nc4") for name in CROP_FILES]
PAIR_ROWS = ["", "AAA", "AAA.1", "BBB", "FUNDX", "CCC"]
NO_PAIR = ("batch0", "rcp85", "inmcm4", "high", "SSP2")
PAIR_ENDS_EARLY = ("batch1", "rcp85", "CCSM4", "low", "SSP2")


@pytest.fixture
def crop_store_with_countries(crop_store):
    """The crop tree with the aggregated pair in every leaf but one, one pair ending in 2020."""
    rng = np.random.default_rng(47)
    for leaf in crop_store["leaves"]:
        if leaf == NO_PAIR:
            continue
        for k, name in enumerate(PAIR):
            years = range(2008, 2021) if leaf == PAIR_ENDS_EARLY and k == 1 else range(2008, 2022)
            write_leaf_file(crop_store["store"].joinpath(*leaf) / name, ["rebased"], years,
                            PAIR_ROWS, rng, scale=0.1)
    return crop_store


class TestCropCountries:
    """Tests for the countries of a crop, read from the aggregated pair of a leaf."""

    def test_files_that_hold_the_countries(self, crop_store):
        """Test that the pair is named after the two files of the tree."""
        assert agriculture.COUNTRY_LAYERS == ("physical",)
        assert list(agriculture.country_files(crop_store["store"], "physical")) == PAIR

    def test_country_values(self, crop_store_with_countries):
        """Test the outcome of the countries: the rows without a dot that are not a group."""
        leaf = crop_store_with_countries["store"].joinpath("batch0", "rcp85", "CanESM2", "low", "SSP3")

        countries, values = agriculture.country_values(leaf, "physical", YEARS)
        without_labels, again = agriculture.country_values(leaf, "physical", YEARS, labels=False)

        expected = stored(leaf / PAIR[0], "rebased", YEARS) - stored(leaf / PAIR[1], "rebased", YEARS)
        assert countries.tolist() == ["AAA", "BBB", "CCC"] and without_labels.size == 0
        assert values[OUTCOME].dtype == np.float32
        np.testing.assert_array_equal(values[OUTCOME], expected[:, [1, 3, 5]])
        np.testing.assert_array_equal(again[OUTCOME], values[OUTCOME])

    def test_leaf_without_its_countries(self, crop_store_with_countries):
        """Test that a leaf has no countries without its pair, or when the pair lacks a year."""
        store = crop_store_with_countries["store"]

        assert agriculture.country_values(store.joinpath(*NO_PAIR), "physical", YEARS) is None
        assert agriculture.country_values(store.joinpath(*PAIR_ENDS_EARLY), "physical", YEARS) is None
        assert agriculture.country_values(store.joinpath(*PAIR_ENDS_EARLY), "physical", YEARS[:-1])

    def test_tables_by_country(self, crop_store_with_countries, temp_dir):
        """Test the tables by country: the countries of the pairs, with the weights of the sector."""
        store = crop_store_with_countries
        places = ("agriculture", "physical", store["store"], store["climate"], store["econ"],
                  store["weights"])
        build(store, temp_dir / "draws")
        leaves = pd.read_parquet(temp_dir / "draws" / "leaves.parquet")
        frames = []
        for leaf in leaves[leaves["usable"]].itertuples():
            found = agriculture.country_values(leaf.leaf, "physical", YEARS)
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
        assert (entry["leaves_used"], entry["leaves_without_countries"], entry["regions"]) == (46, 2, 3)
        table = pd.read_parquet(temp_dir / "means" / "country_means.parquet").rename(columns={"model": "iam"})
        both = table.merge(over_models(rows, CELL), on=CELL, validate="1:1")
        assert len(both) == len(table) == 8 * 12 * 3
        np.testing.assert_allclose(both[OUTCOME], both["value"], rtol=1e-12)
        np.testing.assert_array_equal(both["n_models_x"], both["n_models_y"])
        by_region = pd.read_parquet(temp_dir / "means" / "ir_means.parquet")
        assert sorted(by_region["region"].unique()) == sorted(STORE_REGIONS)
        assert draws["country_draws.parquet"]["rows"] == 44 * 12 * 3
