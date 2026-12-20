"""
Tests for the builder of the inputs on every draw, on a made-up labor projection store.
"""

import hashlib
import json

import numpy as np
import pandas as pd
import pytest

from flexdamage.build.covariates import read_climate, read_income, temperature_series
from flexdamage.build.draws import DRAWS_FILES, build_ir_draws, list_leaves, main
from flexdamage.build.sectors import SECTORS, labor

from conftest import LABOR_FILES, LABOR_VARIABLES, STORE_REGIONS, STORE_YEARS

YEARS = list(range(STORE_YEARS[0], STORE_YEARS[1] + 1))
LACKS_FILE = ("batch1", "rcp85", "inmcm4", "low", "SSP3")
ENDS_EARLY = ("batch1", "rcp45", "CCSM4", "high", "SSP2")
NO_SERIES = ("batch0", "rcp45", "MIROC5", "high", "SSP2")


def build(projection_store, out, layer="physical", **more):
    """Write the draws folder of labor from the made-up store."""
    return build_ir_draws(
        "labor", layer, projection_store["store"], projection_store["climate"],
        projection_store["econ"], projection_store["weights"], out, years=STORE_YEARS, **more
    )


def stored(path, name, years):
    """Read a variable of a file with xarray on the years, as the builders of 2.0.0 did."""
    import xarray as xr

    with xr.open_dataset(path, decode_times=False) as ds:
        return np.asarray(ds[name].sel(year=years).values, dtype="float32")


class TestLaborLeaves:
    """Tests for the leaves of the labor store and the outcome of one of them."""

    def test_leaves_like_store(self, projection_store):
        """Test that every leaf of the tree is listed with whether it has its files."""
        leaves = list_leaves(projection_store["store"], labor.FILES["physical"])

        keys = [tuple(row) for row in leaves[["batch", "rcp", "gcm", "iam", "ssp"]].to_numpy()]
        assert sorted(keys) == sorted(projection_store["leaves"]) and len(keys) == 49
        assert [key for key, complete in zip(keys, leaves["complete"]) if not complete] == [LACKS_FILE]
        assert list_leaves(projection_store["store"], labor.FILES["valued"])["complete"].all()

    @pytest.mark.parametrize("layer, files", [("physical", LABOR_FILES[:2]), ("valued", LABOR_FILES[2:])])
    def test_leaf_values(self, projection_store, layer, files):
        """Test that the outcome is the file with climate change less the historical one."""
        leaf = projection_store["store"].joinpath("batch0", "rcp85", "CCSM4", "low", "SSP3")

        regions, values = labor.leaf_values(leaf, layer, YEARS)
        _, one = labor.leaf_values(leaf, layer, YEARS, ["labor_low_risk"])

        assert regions.tolist() == STORE_REGIONS
        assert list(values) == ["labor_combined", "labor_high_risk", "labor_low_risk"]
        for outcome, name in zip(values, LABOR_VARIABLES):
            expected = stored(leaf / files[0], name, YEARS) - stored(leaf / files[1], name, YEARS)
            assert values[outcome].dtype == np.float32 and values[outcome].shape == (12, 6)
            assert np.array_equal(values[outcome], expected)
        assert list(one) == ["labor_low_risk"]
        assert np.array_equal(one["labor_low_risk"], values["labor_low_risk"])

    def test_check_leaf(self, projection_store):
        """Test why a leaf cannot be used: a file that is not there, or one without a year."""
        store = projection_store["store"]

        assert labor.check_leaf(store.joinpath(*LACKS_FILE), "physical", YEARS) == (
            "no uninteracted_main_model-histclim.nc4"
        )
        assert labor.check_leaf(store.joinpath(*ENDS_EARLY), "physical", YEARS) == (
            "uninteracted_main_model.nc4 lacks 2 of the years, the first 2020"
        )
        assert labor.check_leaf(store.joinpath(*ENDS_EARLY), "valued", YEARS) is None
        assert labor.check_leaf(store.joinpath(*ENDS_EARLY), "physical", YEARS[:5]) is None

    def test_sector_is_listed(self):
        """Test that the labor sector is found by its name."""
        assert SECTORS["labor"] is labor and labor.YEARS == (2010, 2099)


class TestDrawsFolder:
    """Tests for the draws folder of a sector and layer."""

    def test_folder_has_its_files_and_entry(self, projection_store, temp_dir):
        """Test the files of the folder and the counts and sources of its entry."""
        entry = build(projection_store, temp_dir / "draws")

        assert sorted(p.name for p in (temp_dir / "draws").iterdir()) == sorted(DRAWS_FILES)
        assert entry == json.loads((temp_dir / "draws" / "draws.json").read_text())
        assert (entry["sector"], entry["layer"], entry["years"]) == ("labor", "physical", [2010, 2021])
        assert entry["units"] == "minutes per worker per day" and entry["per_person"] is False
        assert (entry["leaves"], entry["leaves_used"], entry["groups"], entry["regions"]) == (49, 46, 6, 6)
        assert entry["leaves_not_used"] == {
            "no uninteracted_main_model-histclim.nc4": 1,
            "uninteracted_main_model.nc4 lacks 2 of the years, the first 2020": 1,
            "no temperature series": 1,
        }
        climate = entry["sources"]["climate"]
        assert climate["sha256"] == hashlib.sha256(projection_store["climate"].read_bytes()).hexdigest()
        assert sorted(entry["sources"]["weights"]) == ["rcp45", "rcp85"]
        assert len(entry["sources"]["econ"]["sha256"]) == 64

    def test_leaves_table(self, projection_store, temp_dir):
        """Test the leaves of the folder: their group, their weight, and which are used."""
        build(projection_store, temp_dir / "draws")
        leaves = pd.read_parquet(temp_dir / "draws" / "leaves.parquet")
        keys = [tuple(row) for row in leaves[["batch", "rcp", "gcm", "iam", "ssp"]].to_numpy()]

        not_used = {key for key, usable in zip(keys, leaves["usable"]) if not usable}
        assert not_used == {LACKS_FILE, ENDS_EARLY, NO_SERIES}
        assert (leaves["group"] == leaves["rcp"] + "__" + leaves["gcm"]).all()
        weights = leaves.groupby("gcm")["weight"].unique().apply(list).to_dict()
        assert weights == {"CCSM4": [0.5], "inmcm4": [0.3], "surrogate_GFDL-CM3_89": [0.1],
                           "MIROC5": [0.1]}
        assert leaves.loc[leaves["usable"], "group"].nunique() == 6
        valued = build(projection_store, temp_dir / "valued", layer="valued")
        assert valued["leaves_used"] == 48 and valued["per_person"] is True

    def test_temperature_and_economics(self, projection_store, temp_dir):
        """Test that temperature and income are those of the readers, on the regions of a leaf."""
        build(projection_store, temp_dir / "draws")
        temperature = pd.read_parquet(temp_dir / "draws" / "temperature.parquet")
        economics = pd.read_parquet(temp_dir / "draws" / "economics.parquet")
        regions = pd.read_parquet(temp_dir / "draws" / "regions.parquet")

        climate = read_climate(projection_store["climate"])
        hot = temperature[(temperature["rcp"] == "rcp85") & (temperature["gcm"] == "surrogate_GFDL-CM3_89")]
        expected = temperature_series(climate, "rcp85", "surrogate_GFDL-CM3_89", YEARS)
        assert len(temperature) == 6 * 12 and hot["year"].tolist() == YEARS
        assert hot["temperature_anomaly_2001_2010"].tolist() == expected[1].tolist()

        store_regions, gdppc, pop = read_income(projection_store["econ"], "SSP3", "low", YEARS)
        one = economics[(economics["ssp"] == "SSP3") & (economics["iam"] == "low")]
        table = one.pivot(index="year", columns="region", values="gdppc")[STORE_REGIONS]
        assert len(economics) == 4 * 12 * 6 and economics["gdppc"].dtype == np.float32
        assert np.array_equal(table.iloc[:, :5].to_numpy(), gdppc[:, :5])
        assert table["CCC"].isna().all() and "ZZZ.1" not in set(economics["region"])
        assert one.pivot(index="year", columns="region", values="pop")["BBB.1"].tolist() == pop[:, 3].tolist()
        assert regions["region"].tolist() == STORE_REGIONS and regions["position"].tolist() == list(range(6))
        assert regions["country"].tolist() == ["AAA", "AAA", "AAA", "BBB", "BBB", "CCC"]

    def test_model_without_a_weight(self, projection_store, temp_dir):
        """Test that a climate model the weights tables do not list stops the build."""
        table = projection_store["weights"] / "rcp45_2090_SMME_edited_for_April_2016.tsv"
        table.write_bytes(table.read_bytes().replace(b"0.9\tmiroc5\t0.1\r", b""))

        with pytest.raises(ValueError, match="no weight for 1 climate models.*MIROC5"):
            build(projection_store, temp_dir / "draws")
        entry = build(projection_store, temp_dir / "draws", absent_as_zero=True)

        assert entry["leaves_used"] == 46

    def test_command_writes_the_path_it_is_told(self, projection_store, temp_dir):
        """Test the command: the folder is the path given, with no date in a name."""
        out = temp_dir / "place" / "inputs" / "labor" / "physical" / "ir_draws"

        code = main([
            "labor", "--layer", "physical", "--what", "ir-draws",
            "--store", str(projection_store["store"]), "--climate", str(projection_store["climate"]),
            "--econ", str(projection_store["econ"]), "--weights", str(projection_store["weights"]),
            "--out", str(out), "--years", "2010", "2021", "--workers", "2",
        ])

        assert code == 0 and sorted(p.name for p in out.iterdir()) == sorted(DRAWS_FILES)
        assert json.loads((out / "draws.json").read_text())["leaves_used"] == 46
