"""
Tests for the builder of the inputs on every draw, on a made-up labor projection store.
"""

import copy
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import yaml

from flexdamage import FlexDamagePipeline
from flexdamage.build.covariates import read_climate, read_income, temperature_series
from flexdamage.build.draws import DRAWS_FILES, build_ir_draws, draws_tasks, list_leaves, main
from flexdamage.build.sectors import SECTORS, labor
from flexdamage.config import load_config
from flexdamage.estimation import rounds as rounds_module

from conftest import LABOR_FILES, LABOR_VARIABLES, STORE_REGIONS, STORE_YEARS
from test_cells import SE_KEYS, reference, sample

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

    def test_leaf_values_without_labels(self, projection_store):
        """Test that a leaf read without its labels gives the same values and no labels."""
        leaf = projection_store["store"].joinpath("batch0", "rcp85", "CCSM4", "low", "SSP3")
        _, expected = labor.leaf_values(leaf, "physical", YEARS)

        regions, values = labor.leaf_values(leaf, "physical", YEARS, labels=False)

        assert regions.tolist() == []
        assert all(np.array_equal(values[name], expected[name]) for name in expected)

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
        assert entry["outcomes"] == {
            "labor_combined": "rebased",
            "labor_high_risk": "highriskimpacts",
            "labor_low_risk": "lowriskimpacts",
        }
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
        weights = leaves.dropna(subset=["weight"]).groupby("gcm")["weight"].unique().apply(list).to_dict()
        assert weights == {"CCSM4": [0.5], "inmcm4": [0.3], "surrogate_GFDL-CM3_89": [0.1]}
        assert leaves.loc[leaves["gcm"] == "MIROC5", "weight"].isna().all()
        assert leaves.loc[leaves["usable"], "group"].nunique() == 6
        # A model with one leaf left in a scenario keeps its weight, with two it is shared
        by_key = dict(zip(keys, leaves["leaf_weight"]))
        assert by_key["batch0", "rcp45", "CCSM4", "high", "SSP2"] == 0.5
        assert by_key["batch0", "rcp45", "CCSM4", "low", "SSP2"] == 0.25
        assert by_key["batch0", "rcp85", "inmcm4", "low", "SSP3"] == 0.3
        assert np.isnan(by_key[ENDS_EARLY]) and np.isnan(by_key[NO_SERIES])
        in_scenario = leaves[leaves["usable"]].groupby(["rcp", "ssp", "iam"])["leaf_weight"].sum()
        assert in_scenario.to_numpy() == pytest.approx(0.9)
        valued = build(projection_store, temp_dir / "valued", layer="valued")
        assert valued["leaves_used"] == 48 and valued["per_person"] is True
        assert sorted(valued["outcomes"]) == [
            "labor_combined_usd_per_person",
            "labor_high_risk_usd_per_person",
            "labor_low_risk_usd_per_person",
        ]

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
        """Test that a climate model with leaves to use and no weight stops the build."""
        table = projection_store["weights"] / "rcp45_2090_SMME_edited_for_April_2016.tsv"

        # MIROC5 has no leaf to use, so it needs no weight
        assert build(projection_store, temp_dir / "draws")["leaves_used"] == 46
        table.write_bytes(table.read_bytes().replace(b"0.6\tinmcm4*\t0.3\r", b""))
        with pytest.raises(ValueError, match="no weight for 1 climate models.*inmcm4"):
            build(projection_store, temp_dir / "draws")
        entry = build(projection_store, temp_dir / "draws", absent_as_zero=True)

        leaves = pd.read_parquet(temp_dir / "draws" / "leaves.parquet")
        without = leaves[(leaves["rcp"] == "rcp45") & (leaves["gcm"] == "inmcm4")]
        assert entry["leaves_used"] == 46 and (without["weight"] == 0).all()

    def test_weighted_model_without_a_leaf(self, projection_store, temp_dir):
        """Test that a climate model with a weight and no leaf to use in a scenario stops the build."""
        table = projection_store["weights"] / "rcp45_2090_SMME_edited_for_April_2016.tsv"
        listed = table.read_bytes()

        # A model of the table whose one leaf has no temperature series: no leaf in any scenario
        table.write_bytes(listed + b"0.9\tmiroc5\t0.1\r")
        said = (
            r"In 4 of the 8 scenarios of .* a climate model with a weight has no leaf that can "
            r"be used.*the build stops:\n"
            r"  rcp45 SSP2 high: miroc5 \(weight 0.1, 1 leaves, the first: no temperature series\)\n"
            r"  rcp45 SSP2 low: miroc5 \(weight 0.1, no leaf\)\n"
        )
        with pytest.raises(ValueError, match=said):
            build(projection_store, temp_dir / "draws")
        # With the weight 0 it takes nothing from the others
        table.write_bytes(listed + b"0.9\tmiroc5\t0\r")
        assert build(projection_store, temp_dir / "draws")["leaves_used"] == 46

        # A model that loses its last leaf in one scenario
        table.write_bytes(listed)
        (projection_store["store"].joinpath("batch0", *LACKS_FILE[1:]) / LABOR_FILES[1]).unlink()
        said = (
            r"In 1 of the 8 scenarios.*\n  rcp85 SSP3 low: inmcm4 "
            rf"\(weight 0.3, 2 leaves, the first: no {LABOR_FILES[1]}\)$"
        )
        with pytest.raises(ValueError, match=said):
            build(projection_store, temp_dir / "draws")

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

    def test_scenarios_of_the_sector(self, projection_store, temp_dir, monkeypatch):
        """Test that the leaves of a scenario the sector does not fit are not used."""
        monkeypatch.setitem(labor.SCENARIOS, "ssp", ("SSP2",))

        entry = build(projection_store, temp_dir / "draws")

        assert entry["leaves_not_used"]["scenario not used"] == 24
        assert entry["leaves_used"] == 49 - 24 - 2


def rows_of(folder, outcome):
    """The rows of every leaf a draws folder uses, as a table source would hold them."""
    folder = Path(folder)
    entry = json.loads((folder / "draws.json").read_text())
    leaves = pd.read_parquet(folder / "leaves.parquet")
    frames = []
    more = {"prices": folder / "prices.parquet"} if "prices" in entry["sources"] else {}
    for leaf in leaves[leaves["usable"]].itertuples():
        module = SECTORS[entry["sector"]]
        regions, values = module.leaf_values(leaf.leaf, entry["layer"], YEARS, [outcome], **more)
        frames.append(pd.DataFrame({
            "region": np.tile(regions, len(YEARS)),
            "year": np.repeat(YEARS, len(regions)),
            "outcome": values[outcome].ravel().astype(float),
            "rcp": leaf.rcp, "ssp": leaf.ssp, "iam": leaf.iam, "gcm": leaf.gcm,
            "batch": leaf.batch, "leaf_weight": leaf.leaf_weight,
        }))
    rows = pd.concat(frames, ignore_index=True)
    rows = rows.merge(pd.read_parquet(folder / "temperature.parquet"), on=["rcp", "gcm", "year"])
    rows = rows.merge(pd.read_parquet(folder / "economics.parquet"), on=["ssp", "iam", "year", "region"])
    rows["weight"] = rows["pop"].astype(float) * rows["leaf_weight"]
    if entry["per_person"]:
        rows["outcome"] = rows["outcome"] / rows["pop"].astype(float)
    return rows[rows["outcome"].notna()]


@pytest.fixture
def two_sources(projection_store, test_config, temp_dir):
    """A config that reads the draws folder of labor, and one that reads the table of its rows."""
    def make(layer="physical", outcome="labor_combined"):
        folder = temp_dir / f"draws_{layer}"
        build(projection_store, folder, layer=layer)
        table = temp_dir / f"rows_{layer}.parquet"
        rows_of(folder, outcome).to_parquet(table, index=False)
        test_config["estimation"]["gamma"].update(
            dependent="log_abs", trim_percentile=0.05, backend="sums"
        )
        columns = {"temperature": "temperature_anomaly_2001_2010", "income": "gdppc",
                   "region": "region", "year": "year", "scenario_columns": ["rcp", "ssp"]}
        from_draws, from_table = copy.deepcopy(test_config), copy.deepcopy(test_config)
        column = outcome + ("_usd_per_person" if layer == "valued" else "")
        from_draws["data"] = {"source": str(folder), "format": "draws",
                              "columns": {**columns, "y": column, "weight": "pop"}}
        from_table["data"] = {"source": str(table), "format": "parquet",
                              "columns": {**columns, "y": "outcome", "weight": "weight"}}
        return from_draws, from_table
    return make


def run(config_dict, temp_dir, **more):
    """Run the pipeline on a config and return its parameters and its gamma results."""
    path = temp_dir / "source.yaml"
    path.write_text(yaml.dump(config_dict))
    summary = FlexDamagePipeline(path, **more).run()
    table = pd.read_csv(summary["output_csv"])
    return table, json.loads(Path(summary["output_global_json"]).read_text()), summary


def assert_same_fit(result, expected, rel=1e-9):
    """Check the parameters and the gamma results of two runs."""
    pd.testing.assert_frame_equal(result[0], expected[0], check_exact=False, rtol=rel, atol=1e-14)
    fitted, expected_fitted = (r[1].get("gamma_fitted", r[1]) for r in (result, expected))
    for key in ["gamma"] + SE_KEYS:
        assert fitted[key] == pytest.approx(expected_fitted[key], rel=rel, abs=0), key
    for key in ["n_obs", "n_fe_groups", "gamma_quantiles"]:
        assert result[1][key] == pytest.approx(expected[1][key], rel=rel), key


class TestDrawsSource:
    """Tests for the fits that read the leaves of a projection through a draws folder."""

    @pytest.mark.parametrize("layer", ["physical", "valued"])
    def test_draws_source_matches_table_source(self, two_sources, temp_dir, layer):
        """Test that the fit from the leaves is the fit on the table of their rows."""
        from_draws, from_table = two_sources(layer)

        on_table = run(from_table, temp_dir)
        on_draws = run(from_draws, temp_dir)

        used = 46 if layer == "physical" else 48
        assert on_draws[2]["n_observations"] == on_table[2]["n_observations"] == used * 12 * 5
        assert on_draws[2]["n_regions"] == 5 and len(on_draws[0]) == 5 * 5
        assert_same_fit(on_draws, on_table)

    def test_draws_end_to_end_matches_pyfixest(self, two_sources, temp_dir):
        """Test the fit from the leaves against pyfixest on the table of their rows."""
        from_draws, from_table = two_sources()
        from_table["estimation"]["gamma"]["backend"] = "pyfixest"
        expected = reference(sample(from_table, temp_dir))

        fitted = run(from_draws, temp_dir)[1]
        for config in (from_draws, from_table):
            config["estimation"]["gamma"]["fixed"] = -0.2
        on_draws, on_table = run(from_draws, temp_dir), run(from_table, temp_dir)

        for key in ["gamma"] + SE_KEYS:
            assert fitted[key] == pytest.approx(expected[key], rel=1e-8, abs=0), key
        pd.testing.assert_frame_equal(on_draws[0], on_table[0], check_exact=False, rtol=1e-9, atol=1e-14)
        assert (on_draws[0]["gamma"] == -0.2).all()

    def test_other_outcome_and_cluster(self, two_sources, temp_dir):
        """Test another outcome of the folder, clustered by country, against its table."""
        from_draws, from_table = two_sources(outcome="labor_low_risk")
        from_draws["data"]["columns"]["cluster"] = "country"
        table = pd.read_parquet(from_table["data"]["source"])
        table.assign(country=table["region"].str.split(".").str[0]).to_parquet(
            from_table["data"]["source"], index=False
        )
        from_table["data"]["columns"]["cluster"] = "country"

        assert_same_fit(run(from_draws, temp_dir), run(from_table, temp_dir))

    def test_pool_and_run_folder(self, two_sources, temp_dir, monkeypatch):
        """Test that a pool of two maps the six groups and gives the fit of one process."""
        from_draws, _ = two_sources()
        alone = run(from_draws, temp_dir)

        pooled = run(from_draws, temp_dir, run_dir=temp_dir / "run", workers=2)

        records = sorted(p.stem for p in (temp_dir / "run" / "a" / "partials").glob("*.json"))
        assert records == ["rcp45__CCSM4", "rcp45__inmcm4", "rcp45__surrogate_GFDL-CM3_89",
                           "rcp85__CCSM4", "rcp85__inmcm4", "rcp85__surrogate_GFDL-CM3_89"]
        assert not (temp_dir / "run" / "standardized.parquet").exists()
        record = json.loads((temp_dir / "run" / "a" / "partials" / "rcp45__CCSM4.json").read_text())
        assert len(record["inputs"]) == 2 * 7 and record["rows_read"] == 7 * 12 * 5
        assert_same_fit(pooled, alone)

    def test_rounds_commands_on_a_draws_folder(self, two_sources, temp_dir, monkeypatch):
        """Test that sums and run take the groups of a draws folder as their tasks."""
        from_draws, _ = two_sources()
        path = temp_dir / "draws.yaml"
        path.write_text(yaml.dump(from_draws))
        calls = []
        run_map = rounds_module.run_map
        monkeypatch.setattr(
            rounds_module, "run_map", lambda name, *a, **k: calls.append(name) or run_map(name, *a, **k)
        )

        assert rounds_module.main(["sums", str(path), "--run-dir", str(temp_dir / "run")]) == 0
        shared = list(calls)
        assert rounds_module.main(["run", str(path), "--run-dir", str(temp_dir / "run")]) == 0

        assert shared == ["a"] * 6 + ["b"] * 6 + ["c"] * 6 and calls == shared + ["d"] * 6
        assert (temp_dir / "test__synthetic__regional_parameters.csv").exists()

    def test_leaf_with_other_regions_stops_the_task(self, two_sources, projection_store, temp_dir):
        """Test that a first leaf with other labels, or a later one with fewer regions, stops a task."""
        import duckdb

        from conftest import write_leaf_file

        from_draws, _ = two_sources()
        path = temp_dir / "draws.yaml"
        path.write_text(yaml.dump(from_draws))
        task = next(t for t in draws_tasks(load_config(path)) if t.name == "rcp85__CCSM4")
        leaves = task._leaves()
        rng = np.random.default_rng(1)

        def rows_of_the_task():
            con = duckdb.connect()
            try:
                task.open(con)
                return con.execute("SELECT COUNT(*) FROM standardized").fetchone()[0]
            finally:
                con.close()

        assert rows_of_the_task() == 8 * 12 * 5
        for name in LABOR_FILES[:2]:
            write_leaf_file(Path(leaves["leaf"].iloc[3]) / name, LABOR_VARIABLES, range(2008, 2022),
                            STORE_REGIONS[:5], rng)
        with pytest.raises(Exception, match="does not list the regions"):
            rows_of_the_task()
        for name in LABOR_FILES[:2]:
            write_leaf_file(Path(leaves["leaf"].iloc[0]) / name, LABOR_VARIABLES, range(2008, 2022),
                            STORE_REGIONS[::-1], rng)
        with pytest.raises(Exception, match="does not list the regions"):
            rows_of_the_task()

    def test_stream_of_a_task_needs_no_join(self, two_sources, temp_dir):
        """Test that the rows of a task come with no join: DuckDB would hash the whole stream."""
        import duckdb

        from_draws, _ = two_sources()
        from_draws["data"]["columns"]["cluster"] = "batch"
        path = temp_dir / "draws.yaml"
        path.write_text(yaml.dump(from_draws))
        task = draws_tasks(load_config(path))[0]
        con = duckdb.connect()
        try:
            task.open(con)
            plan = con.execute("EXPLAIN SELECT * FROM standardized").fetchall()[0][1]
            rows = con.execute(
                "SELECT scenario, cluster, COUNT(*) FROM standardized GROUP BY ALL ORDER BY ALL"
            ).fetchall()
        finally:
            con.close()

        assert "JOIN" not in plan and "ARROW_SCAN" in plan
        assert rows == [("rcp45_SSP2", "batch0", 120), ("rcp45_SSP2", "batch1", 60),
                        ("rcp45_SSP3", "batch0", 120), ("rcp45_SSP3", "batch1", 120)]

    def test_config_must_fit_the_folder(self, two_sources, temp_dir):
        """Test that a draws folder needs the sums backend and columns it has."""
        from_draws, _ = two_sources()
        path = temp_dir / "draws.yaml"

        from_draws["estimation"]["gamma"]["backend"] = "pyfixest"
        path.write_text(yaml.dump(from_draws))
        with pytest.raises(ValueError, match="data.format 'draws' requires .* 'sums'"):
            load_config(path)

        from_draws["estimation"]["gamma"]["backend"] = "sums"
        from_draws["data"]["columns"].update(y="labor_total", weight="weight")
        path.write_text(yaml.dump(from_draws))
        with pytest.raises(ValueError, match="columns.weight must be pop; columns.y must be one of"):
            draws_tasks(load_config(path))
