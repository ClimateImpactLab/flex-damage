"""
Tests for the mortality sector of the builder, on a made-up mortality projection store.
"""

import copy
import json

import numpy as np
import pytest

from flexdamage.build.draws import build_ir_draws, list_leaves
from flexdamage.build.sectors import SECTORS, mortality

from conftest import (
    COSTS_END_EARLY,
    COSTS_UNLABELLED,
    MORTALITY_FILES,
    STORE_REGIONS,
    STORE_YEARS,
    write_leaf_file,
)
from test_build_draws import YEARS, assert_same_fit, rows_of, run, stored

PLAIN, HIST, COSTS = MORTALITY_FILES
NO_COSTS = ("batch15", "rcp85", "inmcm4", "low", "SSP3")
OTHER_SCENARIO = ("batch0", "rcp45", "CCSM4", "high", "SSP5")
OUTCOME = "adjusted_mortality_ub"


def build(store, out):
    """Write the draws folder of mortality from the made-up store."""
    return build_ir_draws(
        "mortality", "physical", store["store"], store["climate"], store["econ"],
        store["weights"], out, years=STORE_YEARS,
    )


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
        test_config["estimation"]["gamma"].update(dependent="log_abs", trim_percentile=0.05, backend="sums")
        columns = {"temperature": "temperature_anomaly_2001_2010", "income": "gdppc",
                   "region": "region", "year": "year", "scenario_columns": ["rcp", "ssp"]}
        from_draws, from_table = copy.deepcopy(test_config), copy.deepcopy(test_config)
        from_draws["data"] = {"source": str(folder), "format": "draws",
                              "columns": {**columns, "y": OUTCOME, "weight": "pop"}}
        from_table["data"] = {"source": str(table), "format": "parquet",
                              "columns": {**columns, "y": "outcome", "weight": "weight"}}

        on_table = run(from_table, temp_dir)
        on_draws = run(from_draws, temp_dir)

        # 48 leaves of 12 years and 5 regions with income, less the year one costs file lacks
        assert on_draws[2]["n_observations"] == on_table[2]["n_observations"] == 48 * 12 * 5 - 5
        assert json.loads((folder / "draws.json").read_text())["leaves_used"] == 48
        assert_same_fit(on_draws, on_table)
