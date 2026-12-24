"""
Tests for the energy sector of the builder, on the made-up median runs of the two fuels.
"""

import json

import numpy as np
import pandas as pd
import pytest
import yaml

from flexdamage.build.draws import DRAWS_FILES, build_ir_draws, draws_tasks, main
from flexdamage.build.sectors import SECTORS, energy
from flexdamage.config import load_config

from conftest import (
    ENERGY_ENDS_EARLY,
    ENERGY_FILES,
    ENERGY_LACKS_FILE,
    ENERGY_ONE_TREE,
    ENERGY_OTHER_SCENARIO,
    ENERGY_TREES,
    STORE_REGIONS,
    STORE_YEARS,
)
from test_build_draws import YEARS, assert_same_fit, rows_of, run, stored
from test_build_mortality import two_configs

MEMBER = ("rcp85", "inmcm4", "low", "SSP3")


def build(store, out, layer="physical", **more):
    """Write the draws folder of energy from the made-up runs, with the prices if valued."""
    if layer == "valued":
        more.setdefault("prices", store["prices"])
    return build_ir_draws(
        "energy", layer, store["store"], store["climate"], store["econ"], store["weights"], out,
        years=STORE_YEARS, **more
    )


def expected_physical(store, member, fuel):
    """The outcome of one fuel of a member read with xarray: its file less the historical one."""
    folder = store.joinpath(ENERGY_TREES[fuel], "median", *member)
    plain, hist = (stored(folder / name, "rebased", YEARS) for name in ENERGY_FILES[fuel])
    return plain - hist


def expected_price(prices, fuel):
    """The price of a fuel by year and region of the store, missing where the country has none."""
    column = {"electricity": "electricitycompile_price", "non_electricity": "other_energycompile_price"}
    table = pd.read_stata(prices).pivot(index="year", columns="country", values=column[fuel])
    countries = [region.split(".")[0] for region in STORE_REGIONS]
    return table.reindex(index=YEARS, columns=countries).to_numpy(dtype=float)


class TestEnergyMembers:
    """Tests for the members of the store, their files and their outcomes."""

    def test_sector_is_listed(self):
        """Test that the sector is found by its name, with its years, scenarios and outcomes."""
        scenarios = energy.SCENARIOS

        assert SECTORS["energy"] is energy and energy.YEARS == (2010, 2099)
        assert len(scenarios["rcp"]) * len(scenarios["ssp"]) * len(scenarios["iam"]) == 8
        assert list(energy.COLUMNS["physical"]) == [
            "energy_electricity", "energy_non_electricity", "energy_total",
        ]
        assert list(energy.COLUMNS["valued"]) == [
            "valued_electricity", "valued_non_electricity", "valued_total",
        ]
        assert energy.PER_PERSON == {"physical": False, "valued": False}

    def test_members_of_the_store(self, energy_store):
        """Test that a member is listed once, from either tree, with the run as its batch."""
        store = energy_store["store"]

        leaves = energy.list_leaves(store, "physical")
        keys = [tuple(row) for row in leaves[["rcp", "gcm", "iam", "ssp"]].to_numpy()]

        assert sorted(keys) == sorted(energy_store["members"]) and len(keys) == 28
        assert (leaves["batch"] == "median").all()
        assert {key for key, complete in zip(keys, leaves["complete"]) if not complete} == {
            ENERGY_LACKS_FILE, ENERGY_ONE_TREE,
        }
        address = energy.member_address(store, *MEMBER)
        assert address in set(leaves["leaf"])
        files = energy.leaf_files(address, "physical")
        assert [path.name for path in files] == ENERGY_FILES["electricity"] + ENERGY_FILES["non_electricity"]
        assert all(path.exists() for path in files)
        assert energy.leaf_regions(address, "valued").tolist() == STORE_REGIONS

    def test_leaf_values(self, energy_store):
        """Test that the outcome of a fuel is its file less the historical one, and the total their sum."""
        store = energy_store["store"]
        leaf = energy.member_address(store, *MEMBER)

        regions, values = energy.leaf_values(leaf, "physical", YEARS)
        no_labels, one = energy.leaf_values(leaf, "physical", YEARS, ["energy_non_electricity"], labels=False)

        electricity = expected_physical(store, MEMBER, "electricity")
        other = expected_physical(store, MEMBER, "non_electricity")
        assert regions.tolist() == STORE_REGIONS and no_labels.tolist() == []
        assert list(values) == ["energy_electricity", "energy_non_electricity", "energy_total"]
        assert all(array.dtype == np.float32 and array.shape == (12, 6) for array in values.values())
        assert np.array_equal(values["energy_electricity"], electricity)
        assert np.array_equal(values["energy_non_electricity"], other)
        assert np.array_equal(values["energy_total"], electricity + other)
        assert list(one) == ["energy_non_electricity"] and np.array_equal(one["energy_non_electricity"], other)
        with pytest.raises(ValueError, match="no outcome"):
            energy.leaf_values(leaf, "physical", YEARS, ["valued_total"])

    def test_leaf_values_at_prices(self, energy_store, temp_dir):
        """Test that the valued outcome is the physical one, from GJ to kWh, times the price of its fuel."""
        store = energy_store["store"]
        leaf = energy.member_address(store, *MEMBER)
        build(energy_store, temp_dir / "draws", layer="valued")
        prices = temp_dir / "draws" / "prices.parquet"

        regions, values = energy.leaf_values(leaf, "valued", YEARS, prices=prices)
        _, one = energy.leaf_values(leaf, "valued", YEARS, ["valued_total"], labels=False, prices=prices)

        physical = {fuel: expected_physical(store, MEMBER, fuel).astype(float) for fuel in energy.FUELS}
        price = {fuel: expected_price(energy_store["prices"], fuel) for fuel in energy.FUELS}
        electricity = physical["electricity"] * (1000 / 3.6) * price["electricity"]
        other = physical["non_electricity"] * (1000 / 3.6) * price["non_electricity"]
        priced = np.isfinite(electricity) & (physical["electricity"] != 0)
        assert regions.tolist() == STORE_REGIONS
        assert list(values) == ["valued_electricity", "valued_non_electricity", "valued_total"]
        assert all(array.dtype == np.float64 for array in values.values())
        assert np.array_equal(values["valued_electricity"], electricity, equal_nan=True)
        assert np.array_equal(values["valued_non_electricity"], other, equal_nan=True)
        assert np.array_equal(values["valued_total"], electricity + other, equal_nan=True)
        assert np.array_equal(one["valued_total"], values["valued_total"], equal_nan=True)
        # 1 GJ is 277.78 kWh, and the prices are per kWh
        assert energy.GJ_TO_KWH == pytest.approx(277.7778, rel=1e-6) and priced.any()
        assert values["valued_electricity"][priced] / (physical["electricity"] * price["electricity"])[
            priced
        ] == pytest.approx(277.7778, rel=1e-6)
        # AAA has a price, BBB and CCC have none
        assert np.isfinite(values["valued_total"][:, :3]).all()
        assert np.isnan(values["valued_total"][:, 3:]).all()
        with pytest.raises(ValueError, match="needs the prices"):
            energy.leaf_values(leaf, "valued", YEARS)

    def test_members_that_cannot_be_used(self, energy_store):
        """Test why a member is left out: a file that is not there, or that lacks years."""
        store = energy_store["store"]
        hist = ENERGY_FILES["non_electricity"][1]
        plain = ENERGY_FILES["electricity"][0]

        def check(member):
            return energy.check_leaf(energy.member_address(store, *member), "physical", YEARS)

        assert check(MEMBER) is None
        assert check(ENERGY_LACKS_FILE) == f"no other_energy-global/{hist}"
        assert check(ENERGY_ENDS_EARLY) == (
            f"electricity-global/{plain} lacks 2 of the years, the first 2020"
        )
        assert check(ENERGY_ONE_TREE) == f"no electricity-global/{plain}"

    def test_prices(self, energy_store, temp_dir):
        """Test the prices as the folder keeps them, and what stops their read."""
        prices = energy_store["prices"]

        table = energy.price_table("valued", prices, YEARS)

        assert table.columns.tolist() == ["country", "year", "electricity", "non_electricity"]
        assert sorted(table["country"].unique()) == ["AAA", "ZZZ"] and len(table) == 2 * 12
        assert table["year"].min() == 2010 and table["year"].max() == 2021
        first = table.iloc[0]
        assert (first["electricity"], first["non_electricity"]) == pytest.approx((0.06, 0.03))
        assert energy.price_table("physical", None, YEARS) is None
        with pytest.raises(ValueError, match="takes no prices"):
            energy.price_table("physical", prices, YEARS)
        with pytest.raises(ValueError, match="needs the prices file"):
            energy.price_table("valued", None, YEARS)
        with pytest.raises(ValueError, match="lacks years between 2010 and 2030 for 2 countries"):
            energy.price_table("valued", prices, range(2010, 2031))
        other = temp_dir / "prices.csv"
        pd.read_stata(prices).drop(columns="electricitycompile_price").to_csv(other, index=False)
        with pytest.raises(ValueError, match="has no column .'electricitycompile_price'."):
            energy.price_table("valued", other, YEARS)


class TestEnergyDraws:
    """Tests for the draws folders of energy and the fits that read them."""

    def test_folder_of_the_physical_layer(self, energy_store, temp_dir):
        """Test the entry of the folder and the leaves used, one per climate model and scenario."""
        entry = build(energy_store, temp_dir / "draws")
        leaves = pd.read_parquet(temp_dir / "draws" / "leaves.parquet")

        assert (entry["sector"], entry["layer"]) == ("energy", "physical")
        assert entry["units"] == "GJ per person per year" and entry["per_person"] is False
        assert list(entry["outcomes"]) == list(energy.COLUMNS["physical"])
        assert (entry["leaves"], entry["leaves_used"], entry["groups"], entry["regions"]) == (28, 24, 6, 6)
        assert entry["leaves_not_used"] == {
            "scenario not used": 1,
            f"no other_energy-global/{ENERGY_FILES['non_electricity'][1]}": 1,
            f"electricity-global/{ENERGY_FILES['electricity'][0]} lacks 2 of the years, the first 2020": 1,
            f"no electricity-global/{ENERGY_FILES['electricity'][0]}": 1,
        }
        assert "prices" not in entry["sources"]
        assert sorted(p.name for p in (temp_dir / "draws").iterdir()) == sorted(DRAWS_FILES)
        # A climate model has one member in a scenario, with its whole weight
        used = leaves[leaves["usable"]]
        assert (used["leaf_weight"] == used["weight"]).all()
        assert used.groupby(["rcp", "ssp", "iam"])["leaf_weight"].sum().to_numpy() == pytest.approx(0.9)
        assert leaves.loc[leaves["gcm"] == "MIROC5", "weight"].isna().all()
        with pytest.raises(ValueError, match="takes no prices"):
            build(energy_store, temp_dir / "draws", prices=energy_store["prices"])

    def test_folder_of_the_valued_layer(self, energy_store, temp_dir):
        """Test that the folder of the valued layer keeps the prices and says where they are from."""
        folder = temp_dir / "draws"
        entry = build(energy_store, folder, layer="valued")
        prices = pd.read_parquet(folder / "prices.parquet")

        assert entry["units"] == "2005 USD per person per year" and entry["per_person"] is False
        assert list(entry["outcomes"]) == list(energy.COLUMNS["valued"])
        assert entry["sources"]["prices"]["path"] == str(energy_store["prices"])
        assert len(entry["sources"]["prices"]["sha256"]) == 64
        assert prices.columns.tolist() == ["country", "year", "electricity", "non_electricity"]
        assert len(prices) == 24 and entry["leaves_used"] == 24
        with pytest.raises(ValueError, match="needs the prices file"):
            build(energy_store, folder, layer="valued", prices=None)
        # The folder written again for the physical layer keeps no prices
        build(energy_store, folder)
        assert not (folder / "prices.parquet").exists()

    def test_member_of_a_weighted_model_must_be_there(self, energy_store, temp_dir):
        """Test that the build stops when the one member of a weighted model cannot be used."""
        store = energy_store["store"]
        folder = store.joinpath(ENERGY_TREES["electricity"], "median", *MEMBER)
        (folder / ENERGY_FILES["electricity"][1]).unlink()

        said = r"In 1 of the 8 scenarios.*\n  rcp85 SSP3 low: inmcm4 \(weight 0.3, 1 leaves, the first: no "
        with pytest.raises(ValueError, match=said):
            build(energy_store, temp_dir / "draws")

    def test_other_sector_takes_no_prices(self, projection_store, energy_store, temp_dir):
        """Test that the prices stop the build of a sector that has no layer valued at prices."""
        with pytest.raises(ValueError, match="The sector labor takes no prices"):
            build_ir_draws(
                "labor", "physical", projection_store["store"], projection_store["climate"],
                projection_store["econ"], projection_store["weights"], temp_dir / "draws",
                years=STORE_YEARS, prices=energy_store["prices"],
            )

    @pytest.mark.parametrize("layer, column, regions", [
        ("physical", "energy_total", 5),
        ("valued", "valued_total", 3),
        ("valued", "valued_electricity", 3),
    ])
    def test_fit_from_the_members_matches_the_table(
        self, energy_store, test_config, temp_dir, layer, column, regions
    ):
        """Test that the fit from the members is the fit on the table of their rows."""
        folder = temp_dir / "draws"
        build(energy_store, folder, layer=layer)
        table = temp_dir / "rows.parquet"
        rows_of(folder, column).to_parquet(table, index=False)
        from_draws, from_table = two_configs(test_config, folder, table, column)
        path = temp_dir / "energy.yaml"
        path.write_text(yaml.dump(from_draws))
        files = {name for task in draws_tasks(load_config(path)) for name, _, _ in task.inputs()}

        on_table = run(from_table, temp_dir)
        on_draws = run(from_draws, temp_dir)

        # 24 members of 12 years, on the regions with an income and, if valued, a price
        assert on_draws[2]["n_observations"] == on_table[2]["n_observations"] == 24 * 12 * regions
        assert len(files) == 24 * 4
        assert json.loads((folder / "draws.json").read_text())["leaves_used"] == 24
        assert_same_fit(on_draws, on_table)

    def test_command_takes_the_prices(self, energy_store, temp_dir):
        """Test the command on the valued layer, with the prices file."""
        out = temp_dir / "inputs" / "energy" / "valued" / "ir_draws"

        code = main([
            "energy", "--layer", "valued", "--target", "ir-draws",
            "--store", str(energy_store["store"]), "--climate", str(energy_store["climate"]),
            "--econ", str(energy_store["econ"]), "--weights", str(energy_store["weights"]),
            "--out", str(out), "--years", "2010", "2021", "--prices", str(energy_store["prices"]),
        ])

        assert code == 0
        assert sorted(p.name for p in out.iterdir()) == sorted(DRAWS_FILES + ["prices.parquet"])
        assert json.loads((out / "draws.json").read_text())["leaves_used"] == 24
