"""
Tests for the workflow of a release: its datasets, the request of a job, the
variant of a config, the job wrapper, the draws folder and the finalize pass.

None of them needs Snakemake.
"""

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / "workflow" / "scripts"))

import check  # noqa: E402
import compare  # noqa: E402
import finalize  # noqa: E402
import hash_input  # noqa: E402
import jobs  # noqa: E402
import release  # noqa: E402
import step  # noqa: E402
import variant  # noqa: E402

CONFIGS = ROOT / "configs"
SCRIPTS = ROOT / "workflow" / "scripts"
RESOURCES = {
    "partitions": {
        "small": {"cpus": 48, "mem_gb": 168},
        "large": {"cpus": 64, "mem_gb": 250},
        "wide": {"cpus": 128, "mem_gb": 250},
    },
    "retry": {"attempts": 3, "memory_factor": 1.5},
    "rules": {
        "fit": [
            {"cpus": 4, "mem_gb": 64, "hours": 14},
            {"where": {"resolution": "country", "sample": "means"}, "cpus": 2, "mem_gb": 8, "hours": 1},
            {"where": {"sector": ["mortality", "labor"], "sample": "draws"}, "mem_gb": 200},
        ],
        "check": {"cpus": 2, "mem_gb": 8, "hours": 0.5},
    },
}


@pytest.fixture(scope="module")
def datasets():
    """The datasets of the configs of the repository."""
    return release.read_datasets(CONFIGS)


def dataset(sector="energy", subsector="total", layer="physical", resolution="ir", sample="means"):
    """A dataset with the fields a request looks at."""
    return {"name": f"{sector}__{subsector}__{layer}", "sector": sector, "subsector": subsector,
            "layer": layer, "resolution": resolution, "sample": sample}


class TestDatasets:
    """Tests for the datasets read from the configs."""

    def test_every_release_config_is_a_dataset(self, datasets):
        """Test that the datasets are the configs that set a layer, each with its own name."""
        names = [d["name"] for d in datasets]

        assert len(datasets) >= 69
        assert len(set(names)) == len(names)

    def test_wildcards_come_from_the_subsector(self, datasets):
        """Test that the ending of the subsector gives the resolution and the sample."""
        by_name = {d["name"]: d for d in datasets}
        ir = by_name["energy__total__physical"]
        means = by_name["energy__total_country_means__physical"]
        draws = by_name["energy__total_country_draws__valued"]

        assert (ir["subsector"], ir["resolution"], ir["sample"]) == ("total", "ir", "means")
        assert (means["subsector"], means["resolution"], means["sample"]) == ("total", "country", "means")
        assert (draws["subsector"], draws["resolution"], draws["sample"]) == ("total", "country", "draws")
        assert draws["key"] == "energy/valued/country_draws/total"

    def test_split_subsector_by_impact_region_on_draws(self):
        """Test that the ending _draws alone is a dataset by impact region on every draw."""
        assert release.split_subsector("wheat_combined_draws") == ("wheat_combined", "ir", "draws")

    def test_split_subsector_refuses_another_resolution(self):
        """Test that a subsector by country with sector.resolution ir raises ValueError."""
        with pytest.raises(ValueError, match="resolution"):
            release.split_subsector("total_country_means", "ir")

    def test_no_config_names_a_fixed_path(self, datasets):
        """Test that every dataset names its input under the inputs folder."""
        assert all(not Path(d["source"]).is_absolute() for d in datasets)

    def test_every_dataset_on_draws_has_its_dataset_on_means(self, datasets):
        """Test that a dataset on draws finds the same dataset on means."""
        release.check_twins(datasets)
        draws = next(d for d in datasets if d["name"] == "labor__combined_country_draws__valued")

        assert release.twin(draws, datasets)["name"] == "labor__combined_country_means__valued"

    def test_select_by_sector_and_subsector(self, datasets):
        """Test that a selection keeps the sectors and subsectors asked, given as a list or a text."""
        energy = release.select(datasets, "energy", ["total"])

        assert len(release.select(energy, samples="means")) == 4
        assert {(d["sector"], d["subsector"]) for d in energy} == {("energy", "total")}
        assert release.select(datasets) == datasets

    def test_select_by_sample_and_resolution(self, datasets):
        """Test that a selection can keep the datasets on means, or those of one resolution."""
        on_means = release.select(datasets, samples="means")
        by_country = release.select(datasets, "energy", "total", resolutions=["country"])

        assert {d["sample"] for d in on_means} == {"means"}
        assert len(on_means) == len(datasets) - len(release.select(datasets, samples="draws"))
        assert [d["sample"] for d in by_country] == ["draws", "means", "draws", "means"]

    def test_select_by_format(self, tmp_path):
        """Test that a selection can keep the datasets that read a table, or those that read a draws folder."""
        release_config(tmp_path, "combined", source="labor/physical/ir/labor.parquet")
        release_config(tmp_path, "combined_draws", source="labor/physical/ir_draws/labor_ir_draws", format="draws")
        found = release.read_datasets(tmp_path)

        assert [d["format"] for d in found] == ["folder", "table"]
        assert [d["name"] for d in release.select(found, formats="table")] == ["labor__combined__physical"]
        assert [d["name"] for d in release.select(found, formats=["folder"])] == ["labor__combined_draws__physical"]

    def test_small_release_of_the_tests_reads_tables_only(self, datasets):
        """Test that the release of test.yaml, on made-up tables, asks for no draws folder."""
        config = yaml.safe_load((ROOT / "workflow" / "config" / "test.yaml").read_text())
        keys = ("sectors", "subsectors", "samples", "resolutions", "formats")
        found = release.select(datasets, *(config.get(key) for key in keys))

        assert len(found) >= 6 and not any(d["folder"] for d in found)

    @pytest.mark.parametrize("value, expected", [
        (True, True), (False, False), (None, False), ("false", False), ("true", True), ("False", False)])
    def test_flag_given_as_text_on_the_command_line(self, value, expected):
        """Test that a flag reads the same as a boolean and as the text the command line gives."""
        assert release.as_flag(value) is expected

    def test_hidden_files_are_not_datasets(self, tmp_path):
        """Test that a config in a hidden folder or with a hidden name is left out."""
        text = (CONFIGS / "energy" / "total.yaml").read_text()
        (tmp_path / ".ipynb_checkpoints").mkdir()
        (tmp_path / ".ipynb_checkpoints" / "total-checkpoint.yaml").write_text(text)
        (tmp_path / "._total.yaml").write_text(text)
        (tmp_path / "total.yaml").write_text(text)

        assert [d["name"] for d in release.read_datasets(tmp_path)] == ["energy__total__physical"]


def release_config(folder, name, sector="labor", layer="physical", columns=None, **data):
    """Write a config of a release, for labor, physical unless told, and return its path."""
    path = Path(folder) / sector / f"{name}_{layer}.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    config = {
        "sector": {"name": sector, "subsector": name, "layer": layer},
        "data": {"columns": columns or {"y": "labor_combined"}, **data},
    }
    path.write_text(yaml.safe_dump(config))
    return path


def script(name, *args):
    """Run a script of the workflow and return its exit code and what it printed."""
    done = subprocess.run(
        [sys.executable, str(SCRIPTS / name), *map(str, args)], capture_output=True, text=True
    )
    return done.returncode, done.stdout + done.stderr


class TestDrawsFolder:
    """Tests for the draws folder: the input of the fits by impact region on every draw."""

    SOURCE = "labor/physical/ir_draws/labor_ir_draws"
    BUILD = {"labor": {"store": "s", "climate": "c", "econ": "e", "weights": "w", "years": [2010, 2021]}}

    @pytest.fixture
    def configs(self, tmp_path):
        """A folder of configs: labor combined on means and by impact region on every draw."""
        release_config(tmp_path / "configs", "combined", source="labor/physical/ir/labor.parquet")
        release_config(tmp_path / "configs", "combined_draws", source=self.SOURCE, format="draws")
        return tmp_path / "configs"

    def build(self, store, out, sector="labor", layer="physical", *more):
        """Build the draws folder of a made-up store, the one of labor unless told."""
        return script(
            "build_draws.py", "--sector", sector, "--layer", layer, "--store", store["store"],
            "--climate", store["climate"], "--econ", store["econ"], "--weights", store["weights"],
            "--out", out, "--years", 2010, 2021, *more,
        )

    def entry(self, folder, source, configs, out, *more):
        """Write the entry of a draws folder and return the exit code, the text and the entry."""
        code, text = script(
            "hash_input.py", "--folder", folder, "--path", source, "--configs", configs, "--out", out, *more
        )
        return code, text, json.loads(out.read_text()) if out.exists() else None

    def test_names_are_those_of_the_builder(self):
        """Test that the workflow names the files the builder of the library writes."""
        from flexdamage.build.draws import DRAWS_FILES, LEAF_KEYS, PRICES_FILE

        assert release.DRAWS_FILES == tuple(DRAWS_FILES)
        assert release.PRICES_FILE == PRICES_FILE
        assert hash_input.LEAF_KEYS == tuple(LEAF_KEYS)

    def test_config_with_the_draws_format_reads_a_folder(self, configs):
        """Test that the input of a dataset is a folder when its config has data.format draws."""
        by_name = {d["name"]: d for d in release.read_datasets(configs)}
        draws = by_name["labor__combined_draws__physical"]

        assert draws["folder"] and (draws["resolution"], draws["sample"]) == ("ir", "draws")
        assert not by_name["labor__combined__physical"]["folder"]

    def test_folder_takes_the_paths_of_its_sector(self, configs):
        """Test that a draws folder has its sector, its layer and what the config gives the sector."""
        folders = release.draws_folders(release.read_datasets(configs), self.BUILD)

        assert list(folders) == [self.SOURCE]
        assert folders[self.SOURCE] == {"sector": "labor", "layer": "physical", **self.BUILD["labor"]}

    def test_value_of_a_layer_replaces_that_of_its_sector_and_the_shared_one(self):
        """Test that a build value is read from the layer, then the sector, then the shared ones."""
        build = {
            "climate": "c", "econ": "e", "weights": "w", "store": "s0",
            "energy": {"store": "s", "weights": "w2", "valued": {"store": "s2", "prices": "p"}},
        }

        assert release.build_values(build, "labor", "physical") == {
            "store": "s0", "climate": "c", "econ": "e", "weights": "w"
        }
        assert release.build_values(build, "energy", "physical") == {
            "store": "s", "climate": "c", "econ": "e", "weights": "w2"
        }
        assert release.build_values(build, "energy", "valued") == {
            "store": "s2", "climate": "c", "econ": "e", "weights": "w2", "prices": "p"
        }

    @pytest.mark.parametrize("build, where", [
        ({"energy": {"price": "p"}}, "build.energy has price"),
        ({"energy": {"valued": {"stores": "s"}}}, "build.energy.valued has stores"),
    ])
    def test_key_that_is_not_a_build_value_raises(self, build, where):
        """Test that a key of a sector or a layer that the builder does not take stops the release."""
        with pytest.raises(ValueError, match=where):
            release.build_values(build, "energy", "valued")

    def test_config_of_the_release_gives_every_sector_its_store(self, tmp_path):
        """Test that release.yaml builds the folders of the five sectors, each from its own store."""
        for sector, layer, name in [
            ("labor", "physical", "labor"), ("labor", "valued", "labor"),
            ("mortality", "physical", "mortality"), ("mortality", "valued", "mortality"),
            ("agriculture", "physical", "corn"), ("agriculture", "physical", "wheat_winter"),
            ("agriculture_value", "valued", "agriculture_value"),
            ("energy", "physical", "energy"), ("energy", "valued", "energy"),
        ]:
            source = f"{sector}/{layer}/ir_draws/{name}_ir_draws"
            release_config(tmp_path, f"{name}_draws", sector, layer, source=source, format="draws")
        config = yaml.safe_load((ROOT / "workflow" / "config" / "release.yaml").read_text())
        found = release.read_datasets(tmp_path)
        folders = release.draws_folders(found, config["build"], config["climate"])
        stores = {source.split("/ir_draws/")[0] + "/" + Path(source).name: f["store"] for source, f in folders.items()}

        assert len(folders) == 9 and len(set(stores.values())) == 7
        assert stores["labor/physical/labor_ir_draws"] == stores["labor/valued/labor_ir_draws"]
        assert stores["energy/physical/energy_ir_draws"] == stores["energy/valued/energy_ir_draws"]
        assert stores["mortality/physical/mortality_ir_draws"] != stores["mortality/valued/mortality_ir_draws"]
        assert stores["agriculture/physical/corn_ir_draws"].endswith("/corn-2025_1pct_winsorization/montecarlo")
        assert stores["agriculture/physical/wheat_winter_ir_draws"].endswith(
            "/wheat_winter-2025_1pct_winsorization/montecarlo"
        )
        assert all(Path(str(f[key])).is_absolute() for f in folders.values() for key in release.BUILD_PATHS)
        assert all(len({f[key] for f in folders.values()}) == 1 for key in ("climate", "econ", "weights"))
        assert [source for source, f in folders.items() if "prices" in f] == [
            "energy/valued/ir_draws/energy_ir_draws"
        ]
        # The temperature file is beside the releases, with its sha256, and no path is of a home folder
        assert config["climate"].startswith("/project/cil/gcp/flex_damage_funcs/inputs/")
        assert re.fullmatch("[0-9a-f]{64}", config["climate_sha256"])
        assert "climate" not in config["build"]
        assert "home_dirs" not in json.dumps([config["build"], config["climate"]])
        with pytest.raises(ValueError, match="no climate to build .* given with climate=FILE"):
            release.draws_folders(found, config["build"])

    def test_climate_of_the_build_replaces_the_one_the_user_gives(self, configs):
        """Test that the temperature file given is that of a sector unless the build values hold another."""
        found = release.read_datasets(configs)
        build = {"labor": {"store": "s", "econ": "e", "weights": "w"}}
        given = release.draws_folders(found, build, "given.csv")
        own = release.draws_folders(found, {**build, "climate": "shared.csv"}, "given.csv")

        assert given[self.SOURCE]["climate"] == "given.csv"
        assert own[self.SOURCE]["climate"] == "shared.csv"

    def test_config_of_the_release_builds_every_folder_of_the_configs(self, datasets):
        """Test that release.yaml gives what the draws folders of the configs of the repository need."""
        config = yaml.safe_load((ROOT / "workflow" / "config" / "release.yaml").read_text())
        folders = release.draws_folders(datasets, config["build"], config["climate"])

        assert set(folders) == {d["source"] for d in datasets if d["folder"]}
        assert all("{" not in f["store"] for f in folders.values())

    def test_sector_without_its_paths_raises(self, configs):
        """Test that a draws folder whose sector lacks a path in the config stops the release."""
        build = {"labor": {"store": "s", "climate": "c"}}

        with pytest.raises(ValueError, match="no econ, weights to build .*: build.labor"):
            release.draws_folders(release.read_datasets(configs), build)

    def test_release_without_draws_folders_needs_no_path(self, datasets):
        """Test that datasets that read tables alone ask the config for no path."""
        tables = [d for d in datasets if not d["folder"]]

        assert release.draws_folders(tables, None) == {}

    def test_folder_is_built_and_has_its_entry(self, projection_store, configs, tmp_path):
        """Test that the folder holds its files, and that its entry has their sha256 and the counts."""
        folder = tmp_path / "inputs" / self.SOURCE
        code, text = self.build(projection_store, folder)
        assert code == 0, text
        entry_path = tmp_path / "entry.json"
        code, text = script(
            "hash_input.py", "--folder", folder, "--path", self.SOURCE, "--configs", configs, "--out", entry_path
        )
        assert code == 0, text
        entry = json.loads(entry_path.read_text())

        assert sorted(p.name for p in folder.iterdir()) == sorted(release.DRAWS_FILES)
        assert entry["file"] == f"inputs/{self.SOURCE}" and entry["kept"]
        assert entry["datasets"] == ["labor__combined_draws__physical"]
        assert sorted(entry["files"]) == sorted(release.DRAWS_FILES)
        assert all(len(file["sha256"]) == 64 for file in entry["files"].values())
        assert entry["leaves"] == 49 and 0 < entry["leaves_used"] < 49
        assert set(entry["sources"]) == {"climate", "econ", "weights"}

    def test_temperature_file_must_have_the_sha256_of_the_release(self, projection_store, configs, tmp_path):
        """Test that a folder is not built from a temperature file with another sha256, nor taken when it was."""
        folder = tmp_path / "inputs" / self.SOURCE
        right = hash_input.sha256(projection_store["climate"])
        wrong = "0" * 64
        code, text = self.build(projection_store, folder, "labor", "physical", "--climate-sha256", wrong)
        assert code == 1 and f"has sha256 {right}, not the {wrong} of the release" in text
        assert not folder.exists()
        code, text = self.build(projection_store, folder, "labor", "physical", "--climate-sha256", right)
        assert code == 0, text
        taken, text, _ = self.entry(folder, self.SOURCE, configs, tmp_path / "entry.json", "--climate-sha256", right)
        refused, why, entry = self.entry(
            folder, self.SOURCE, configs, tmp_path / "again.json", "--climate-sha256", wrong
        )

        assert taken == 0, text
        assert refused == 1 and entry is None
        assert f"built from a temperature file with sha256 {right}, not the {wrong} of the release" in why

    def test_temperature_file_that_is_not_there_stops(self, projection_store, tmp_path):
        """Test that the build stops when the temperature file of the release is not a file."""
        store = {**projection_store, "climate": tmp_path / "absent.csv"}
        code, text = self.build(store, tmp_path / "draws", "labor", "physical", "--climate-sha256", "0" * 64)

        assert code == 1 and "is not a file" in text

    def test_layer_valued_at_prices_keeps_them_in_its_folder(self, energy_store, tmp_path):
        """Test that the folder of a layer valued at prices holds them, and that its entry lists them."""
        source = "energy/valued/ir_draws/energy_ir_draws"
        folder = tmp_path / "inputs" / source
        release_config(
            tmp_path / "configs", "total_draws", "energy", "valued", {"y": "valued_total"},
            source=source, format="draws",
        )
        code, text = self.build(energy_store, folder, "energy", "valued", "--prices", energy_store["prices"])
        assert code == 0, text
        code, text, entry = self.entry(folder, source, tmp_path / "configs", tmp_path / "entry.json")
        assert code == 0, text
        names = release.DRAWS_FILES + (release.PRICES_FILE,)

        assert sorted(p.name for p in folder.iterdir()) == sorted(names)
        assert sorted(entry["files"]) == sorted(names)
        assert set(entry["sources"]) == {"climate", "econ", "weights", "prices"}
        (folder / release.PRICES_FILE).unlink()
        code, text, _ = self.entry(folder, source, tmp_path / "configs", tmp_path / "again.json")
        assert code == 1 and f"lacks {release.PRICES_FILE}" in text

    def test_layer_valued_at_prices_stops_without_them(self, energy_store, tmp_path):
        """Test that the build of a layer valued at prices fails when the config gives no prices."""
        code, text = self.build(energy_store, tmp_path / "draws", "energy", "valued")

        assert code == 1
        assert not (tmp_path / "draws" / "draws.json").exists()

    @pytest.mark.parametrize("cluster, code", [("trading_group", 0), ("rcp", 0), ("market", 1)])
    def test_cluster_must_be_in_the_folder(self, valuation_store, tmp_path, cluster, code):
        """Test that a dataset may cluster by what the folder says of a region or of a leaf, and by nothing else."""
        source = "agriculture_value/valued/ir_draws/agriculture_value_ir_draws"
        folder = tmp_path / "inputs" / source
        release_config(
            tmp_path / "configs", "combined_main_spec_draws", "agriculture_value", "valued",
            {"y": "damages_per_person", "temperature": "temperature_anomaly_2001_2010", "cluster": cluster},
            source=source, format="draws",
        )
        built, text = self.build(valuation_store, folder, "agriculture_value", "valued")
        assert built == 0, text
        found, text, entry = self.entry(folder, source, tmp_path / "configs", tmp_path / "entry.json")

        assert found == code, text
        if code:
            assert f"has no {cluster} to cluster by" in text
        else:
            assert "trading_group" in entry["region_columns"]
            assert entry["sources"]["weights_of_sector"]

    def test_temperature_the_folder_lacks_stops(self, projection_store, tmp_path):
        """Test that a dataset whose config names a temperature the folder has not is refused."""
        folder = tmp_path / "inputs" / self.SOURCE
        release_config(
            tmp_path / "configs", "combined_draws", columns={"y": "labor_combined", "temperature": "another"},
            source=self.SOURCE, format="draws",
        )
        assert self.build(projection_store, folder)[0] == 0
        code, text, _ = self.entry(folder, self.SOURCE, tmp_path / "configs", tmp_path / "entry.json")

        assert code == 1 and "has no temperature another" in text

    def test_outcome_the_folder_lacks_stops(self, projection_store, configs, tmp_path):
        """Test that a dataset whose config names an outcome the folder has not is refused."""
        folder = tmp_path / "inputs" / self.SOURCE
        assert self.build(projection_store, folder)[0] == 0
        path = configs / "labor" / "combined_draws_physical.yaml"
        config = yaml.safe_load(path.read_text())
        config["data"]["columns"]["y"] = "another"
        path.write_text(yaml.safe_dump(config))
        code, text = script(
            "hash_input.py", "--folder", folder, "--path", self.SOURCE, "--configs", configs,
            "--out", tmp_path / "entry.json",
        )

        assert code == 1 and "has no outcome another" in text
        assert not (tmp_path / "entry.json").exists()

    def test_tables_by_country_on_draws_are_built_from_the_stores_of_the_folders(self, datasets):
        """Test that release.yaml builds the 15 tables by country on every draw, each from the store of its draws folder."""
        config = yaml.safe_load((ROOT / "workflow" / "config" / "release.yaml").read_text())
        tables = release.draws_tables(datasets, config["build"], config["climate"])
        folders = release.draws_folders(datasets, config["build"], config["climate"])
        by_kind = {(f["sector"], f["layer"], f["store"]): f for f in folders.values()}

        assert len(tables) == 15
        assert all(source.endswith(release.TABLE_ENDING) for source in tables)
        assert {(t["sector"], t["layer"], t["store"]) for t in tables.values()} == set(by_kind)
        assert all(t == by_kind[t["sector"], t["layer"], t["store"]] for t in tables.values())
        assert tables["agriculture/physical/country_draws/wheat_winter_country_draws.parquet"]["store"].endswith(
            "/wheat_winter-2025_1pct_winsorization/montecarlo"
        )

    def test_table_by_country_on_draws_with_another_name_raises(self, tmp_path):
        """Test that a table whose name does not give its store stops the release."""
        release_config(tmp_path, "combined_country_means", source="labor/physical/country/labor.parquet")
        release_config(tmp_path, "combined_country_draws", source="labor/physical/country_draws/draws_2026.parquet")

        with pytest.raises(ValueError, match="draws_2026.parquet is not named <name>_country_draws.parquet"):
            release.draws_tables(release.read_datasets(tmp_path), self.BUILD)

    def test_table_by_country_on_draws_is_built_with_its_record(self, projection_store, tmp_path):
        """Test that the table is written where the config names it, with the record of its builder, and has its entry."""
        source = "labor/physical/country_draws/labor_country_draws.parquet"
        table, record = tmp_path / "inputs" / source, tmp_path / "inputs" / ".entries" / (source + ".built.json")
        release_config(tmp_path / "configs", "combined_country_means", source="labor/physical/country/labor.parquet")
        release_config(
            tmp_path / "configs", "combined_country_draws", source=source,
            columns={"y": "labor_combined", "temperature": "temperature_anomaly_2001_2010", "income": "gdppc",
                     "weight": "pop", "region": "region", "year": "year"},
        )
        right = hash_input.sha256(projection_store["climate"])
        wrong = "0" * 64
        code, text = self.build(
            projection_store, table, "labor", "physical", "--target", "country-draws", "--record", record,
            "--climate-sha256", wrong,
        )
        assert code == 1 and f"not the {wrong} of the release" in text and not table.parent.exists()
        code, text = self.build(
            projection_store, table, "labor", "physical", "--target", "country-draws", "--record", record,
            "--climate-sha256", right,
        )
        assert code == 0, text
        entry = ["hash_input.py", "--table", table, "--path", source, "--configs", tmp_path / "configs",
                 "--not-kept", "--built", record]
        taken, text = script(*entry, "--out", tmp_path / "entry.json", "--climate-sha256", right)
        refused, why = script(*entry, "--out", tmp_path / "again.json", "--climate-sha256", wrong)
        assert taken == 0, text
        found = json.loads((tmp_path / "entry.json").read_text())

        assert sorted(p.name for p in table.parent.iterdir()) == [table.name]
        assert found["rows"] > 0 and found["kept"] is False
        assert {"labor_combined", "temperature_anomaly_2001_2010", "batch", "gcm"} <= set(found["columns"])
        assert found["built"]["target"] == "country-draws" and found["built"]["leaves_used"] > 0
        assert set(found["built"]["sources"]) == {"climate", "econ", "weights"}
        assert refused == 1 and "the table was built from a temperature file" in why

    def test_record_goes_with_the_table_alone(self, projection_store, tmp_path):
        """Test that the build of a draws folder takes no record, and that of a table asks for one."""
        with_record = self.build(projection_store, tmp_path / "draws", "labor", "physical", "--record", "r.json")
        without = self.build(projection_store, tmp_path / "table.parquet", "labor", "physical", "--target", "country-draws")

        assert with_record[0] == 2 and without[0] == 2
        assert not (tmp_path / "draws").exists() and not (tmp_path / "table.parquet").exists()

    def test_table_of_the_jobs_has_the_build_of_the_tables_by_country(self, tmp_path):
        """Test that the table of the jobs has one build per table by country on every draw, unless they are made up."""
        source = "labor/physical/country_draws/labor_country_draws.parquet"
        release_config(tmp_path, "combined_country_means", source="labor/physical/country/labor.parquet")
        release_config(tmp_path, "combined_country_draws", source=source)
        resources = yaml.safe_load((ROOT / "workflow" / "config" / "resources.yaml").read_text())
        found = release.read_datasets(tmp_path)
        rows = jobs.rows_of(found, resources, ["unconstrained"], tmp_path, False)
        made_up = jobs.rows_of(found, resources, ["unconstrained"], tmp_path, False, made_up=True)

        assert [row["rule"] for row in rows if row["dataset"] == source] == ["build_country_draws", "hash_input"]
        assert [row["rule"] for row in made_up if row["dataset"] == source] == ["hash_input"]
        assert release.request(resources, "build_country_draws")["partition"] == "caslake"

    def test_tables_on_means_of_energy_valued_are_built(self, datasets):
        """Test that release.yaml builds the two tables on means of energy valued, as it builds its draws folder."""
        config = yaml.safe_load((ROOT / "workflow" / "config" / "release.yaml").read_text())
        tables = release.means_tables(datasets, config["build"], config["climate"])
        folder = release.draws_folders(datasets, config["build"], config["climate"])[
            "energy/valued/ir_draws/energy_ir_draws"
        ]
        by_ir = "energy/valued/ir/energy_ir_means.parquet"
        by_country = "energy/valued/country/energy_country_means.parquet"

        assert sorted(tables) == sorted([by_ir, by_country]) == release.means_sources(datasets)
        assert tables[by_ir] == {**folder, "resolution": "ir"}
        assert tables[by_country] == {**folder, "resolution": "country"}
        assert tables[by_ir]["prices"].endswith(".dta")
        for source in tables:
            readers = [d["name"] for d in datasets if d["source"] == source]
            assert len(readers) == 3 and all(name.endswith("__valued") for name in readers)

    def test_table_on_means_named_for_another_resolution_raises(self, tmp_path):
        """Test that a table on means whose name says another resolution than its datasets stops the release."""
        release_config(tmp_path, "combined", source="labor/physical/ir/labor_country_means.parquet")

        with pytest.raises(ValueError, match="labor_country_means.parquet is named .* not by country"):
            release.means_tables(release.read_datasets(tmp_path), self.BUILD)

    def test_table_on_means_with_another_name_is_not_built(self, tmp_path):
        """Test that a table on means of the earlier release is linked, and asks the config for no path."""
        release_config(tmp_path, "combined", source="labor/physical/ir/labor_ir_weighted.parquet")
        found = release.read_datasets(tmp_path)

        assert release.means_sources(found) == [] and release.means_tables(found, None) == {}

    @pytest.mark.parametrize("resolution, regions", [("ir", "regions"), ("country", "countries")])
    def test_table_on_means_is_built_with_its_record(self, energy_store, tmp_path, resolution, regions):
        """Test that a table on means is written where the config names it, with its record, and is kept."""
        source = f"energy/valued/{resolution}/energy_{resolution}_means.parquet"
        table, record = tmp_path / "inputs" / source, tmp_path / "inputs" / ".entries" / (source + ".built.json")
        name = "total" if resolution == "ir" else "total_country_means"
        release_config(tmp_path / "configs", name, "energy", "valued", {"y": "valued_total"}, source=source)
        right = hash_input.sha256(energy_store["climate"])
        code, text = self.build(
            energy_store, table, "energy", "valued", "--target", "means", "--resolution", resolution,
            "--record", record, "--prices", energy_store["prices"], "--climate-sha256", right,
        )
        assert code == 0, text
        entry = ["hash_input.py", "--table", table, "--path", source, "--configs", tmp_path / "configs",
                 "--built", record]
        taken, said = script(*entry, "--out", tmp_path / "entry.json", "--climate-sha256", right)
        refused, why = script(*entry, "--out", tmp_path / "again.json", "--climate-sha256", "0" * 64)
        assert taken == 0, said
        found = json.loads((tmp_path / "entry.json").read_text())

        assert f"{regions}. Its record:" in text
        assert sorted(p.name for p in table.parent.iterdir()) == [table.name]
        assert found["rows"] > 0 and found["kept"] is True and "reference_sha256" not in found
        assert {"valued_total", "temperature_anomaly_2001_2010", "gdppc", "pop", "model"} <= set(found["columns"])
        assert not {"batch", "gcm"} & set(found["columns"])
        assert found["built"]["target"] == "means" and found["built"]["leaves_used"] > 0
        assert found["built"]["units"] == "2005 USD per person per year"
        assert set(found["built"]["sources"]) == {"climate", "econ", "weights", "prices"}
        assert refused == 1 and "the table was built from a temperature file" in why

    def test_resolution_goes_with_the_tables_on_means_alone(self, energy_store, tmp_path):
        """Test that the build of a table on means asks which table is kept, and no other build takes it."""
        table = tmp_path / "table.parquet"
        without = self.build(energy_store, table, "energy", "valued", "--target", "means", "--record", "r.json")
        other = self.build(
            energy_store, table, "energy", "valued", "--target", "country-draws", "--record", "r.json",
            "--resolution", "country",
        )

        assert without[0] == 2 and other[0] == 2
        assert not table.exists() and not Path(str(table) + ".build").exists()

    def test_table_of_the_jobs_has_the_build_of_the_tables_on_means(self, tmp_path):
        """Test that the table of the jobs has one build per table on means that is built, unless they are made up."""
        source, linked = "energy/valued/ir/energy_ir_means.parquet", "energy/physical/ir/energy.parquet"
        release_config(tmp_path, "total", "energy", "valued", source=source)
        release_config(tmp_path, "total", "energy", "physical", source=linked)
        resources = yaml.safe_load((ROOT / "workflow" / "config" / "resources.yaml").read_text())
        found = release.read_datasets(tmp_path)
        rows = jobs.rows_of(found, resources, ["unconstrained"], tmp_path, False)
        made_up = jobs.rows_of(found, resources, ["unconstrained"], tmp_path, False, made_up=True)

        assert [row["rule"] for row in rows if row["dataset"] == source] == ["build_means", "hash_input"]
        assert [row["rule"] for row in rows if row["dataset"] == linked] == ["hash_input"]
        assert [row["rule"] for row in made_up if row["dataset"] == source] == ["hash_input"]
        assert release.request(resources, "build_means")["partition"] == "caslake"

    def test_table_of_the_jobs_has_the_build(self, configs, tmp_path):
        """Test that the table of the jobs has one build per draws folder, before its entry."""
        resources = yaml.safe_load((ROOT / "workflow" / "config" / "resources.yaml").read_text())
        rows = jobs.rows_of(release.read_datasets(configs), resources, ["unconstrained"], tmp_path, False)
        of_folder = [row["rule"] for row in rows if row["dataset"] == self.SOURCE]

        assert of_folder == ["build_draws", "hash_input"]

    def fit(self, projection_store, tmp_path, *more):
        """Build the folder, write the variant of labor combined on every draw and fit it."""
        inputs, folder = tmp_path / "inputs", tmp_path / "fit"
        assert self.build(projection_store, inputs / self.SOURCE)[0] == 0
        config = yaml.safe_load((CONFIGS / "labor" / "combined.yaml").read_text())
        config["run"]["name"] = "labor_combined_draws"
        config["sector"]["subsector"] = "combined_draws"
        config["data"].update(source=self.SOURCE, format="draws", collapse_mc=False)
        config["estimation"]["gamma"].update(backend="sums", fixed=-0.2)
        (tmp_path / "config.yaml").write_text(yaml.safe_dump(config, sort_keys=False))
        code, text = script(
            "variant.py", "--config", tmp_path / "config.yaml", "--run", "unconstrained", "--preset", "none",
            "--version", "2.1.0", "--inputs", inputs, "--folder", folder, "--out", tmp_path / "variant.yaml",
        )
        assert code == 0, text
        code, text = script(
            "fit.py", "--variant", tmp_path / "variant.yaml", "--run", "unconstrained", "--inputs", inputs,
            "--record", folder / "fit.json", "--cpus", 2, "--workers", 2, "--run-dir", folder / "rounds", *more,
        )
        assert code == 0, text
        return folder, json.loads((folder / "fit.json").read_text())

    def test_fit_runs_its_workers_in_a_run_folder(self, projection_store, tmp_path):
        """Test that a fit of a draws folder runs with its workers and removes its run folder."""
        folder, record = self.fit(projection_store, tmp_path)

        assert record["workers"] == 2 and record["gamma"] == -0.2
        assert 0 < record["regions"] <= 6 and record["rows"] > 0
        assert set(record["seconds_by_step"]) >= {"gamma", "regional"}
        assert (folder / "labor__combined_draws__physical__regional_parameters.csv").exists()
        assert not (folder / "rounds").exists()

    def test_run_folder_is_kept_when_asked(self, projection_store, tmp_path):
        """Test that the run folder of a fit stays, with its rounds, when it is asked kept."""
        folder, _ = self.fit(projection_store, tmp_path, "--keep-rounds")

        assert {"a", "b", "c", "d"} <= {path.name for path in (folder / "rounds").iterdir()}

    def test_folder_without_a_file_stops(self, tmp_path, configs):
        """Test that a folder that lacks one of its files has no entry."""
        folder = tmp_path / "inputs" / self.SOURCE
        folder.mkdir(parents=True)
        (folder / "draws.json").write_text("{}")
        code, text = script(
            "hash_input.py", "--folder", folder, "--path", self.SOURCE, "--configs", configs,
            "--out", tmp_path / "entry.json",
        )

        assert code == 1 and "lacks leaves.parquet" in text


class TestRequest:
    """Tests for the request of a job and its partition."""

    def test_later_entry_replaces_the_fields_it_sets(self):
        """Test that the request of a rule is the general one with the fields of the entries that match."""
        by_country = release.base_request(RESOURCES, "fit", dataset(resolution="country"))
        on_draws = release.base_request(RESOURCES, "fit", dataset("labor", sample="draws"))

        assert by_country == {"cpus": 2, "mem_gb": 8, "hours": 1}
        assert on_draws == {"cpus": 4, "mem_gb": 200, "hours": 14}

    def test_rule_of_the_whole_release(self):
        """Test that a rule with one request gives it without a dataset."""
        request = release.request(RESOURCES, "check")

        assert (request["cpus"], request["mem_mb"], request["runtime"]) == (2, 8000, 30)

    @pytest.mark.parametrize("cpus, mem_gb, expected", [
        (4, 64, "small"), (48, 168, "small"), (4, 168.5, "large"), (49, 8, "large"),
        (64, 250, "large"), (65, 8, "wide"),
    ])
    def test_partition_is_the_first_that_holds_the_job(self, cpus, mem_gb, expected):
        """Test that a job goes to the first partition with its CPUs and its memory."""
        assert release.partition_of(RESOURCES, cpus, mem_gb) == expected

    @pytest.mark.parametrize("cpus, mem_gb", [(129, 8), (4, 251)])
    def test_job_that_no_partition_holds_raises(self, cpus, mem_gb):
        """Test that a job above every partition raises ValueError."""
        with pytest.raises(ValueError, match="no partition holds"):
            release.partition_of(RESOURCES, cpus, mem_gb)

    def test_memory_grows_with_the_attempt_and_moves_the_partition(self):
        """Test that each attempt has 1.5 times the memory and the partition of that memory."""
        tries = [release.request(RESOURCES, "fit", dataset(), n) for n in (1, 2, 3)]

        assert [t["mem_gb"] for t in tries] == [64, 96, 144]
        assert [t["partition"] for t in tries] == ["small", "small", "small"]
        assert [t["mem_mb"] for t in tries] == [64000, 96000, 144000]

    def test_memory_stops_at_the_largest_node(self):
        """Test that a retry does not ask more than the largest node, and says when it cannot grow."""
        tries = [release.request(RESOURCES, "fit", dataset("labor", sample="draws"), n) for n in (1, 2)]
        row = release.job_row(RESOURCES, "fit", dataset("labor", sample="draws"), "constrained")

        assert [(t["mem_gb"], t["partition"], t["at_limit"]) for t in tries] == [
            (200, "large", False), (250, "large", True)]
        assert row["retries"] == "250 GB on large, 250 GB on large"

    def test_workers_are_one_unless_the_entry_says_more(self):
        """Test that a request has the workers of its entry, and one without them."""
        resources = {**RESOURCES, "rules": {"fit": [
            {"cpus": 4, "mem_gb": 64, "hours": 14},
            {"where": {"resolution": "ir", "sample": "draws"}, "cpus": 64, "workers": 32},
        ]}}

        assert release.request(resources, "fit", dataset())["workers"] == 1
        assert release.request(resources, "fit", dataset(sample="draws"))["workers"] == 32
        assert release.job_row(resources, "fit", dataset())["workers"] == ""
        assert release.job_row(resources, "fit", dataset(sample="draws"))["workers"] == 32

    @pytest.mark.parametrize("sector, subsector, layer", [
        ("labor", "combined", "physical"),
        ("mortality", "allcause", "valued"),
        ("agriculture", "corn", "physical"),
        ("agriculture_value", "combined_main_spec", "valued"),
        ("energy", "total", "valued"),
    ])
    def test_fit_by_impact_region_on_every_draw_asks_one_node(self, sector, subsector, layer):
        """Test that the repository asks 64 CPUs, 240 GB, 8 hours and 33 workers for these fits, on cil."""
        resources = yaml.safe_load((ROOT / "workflow" / "config" / "resources.yaml").read_text())
        asked = release.request(resources, "fit", dataset(sector, subsector, layer, sample="draws"))
        again = release.request(resources, "fit", dataset(sector, subsector, layer, sample="draws"), 2)

        assert (asked["cpus"], asked["mem_gb"], asked["workers"]) == (64, 240, 33)
        assert asked["partition"] == "cil" and asked["runtime"] == 8 * 60
        assert (again["mem_gb"], again["partition"], again["runtime"]) == (250, "cil", 8 * 60)

    def test_resources_of_the_repository_hold_every_job(self, datasets):
        """Test that every fit of the release has a partition on each of its attempts."""
        resources = yaml.safe_load((ROOT / "workflow" / "config" / "resources.yaml").read_text())

        for found in datasets:
            for attempt in range(1, release.attempts(resources) + 1):
                assert release.request(resources, "fit", found, attempt)["partition"]


class TestVariant:
    """Tests for the config of one fit."""

    def config(self, name="total_country_draws.yaml"):
        return yaml.safe_load((CONFIGS / "energy" / name).read_text())

    def test_paths_are_set_under_the_release(self):
        """Test that the input and the output folders of a variant are those given."""
        made = variant.variant_of(self.config("total.yaml"), "unconstrained", "none", "/place/inputs", "/work/fit")

        assert made["data"]["source"].startswith("/place/inputs/energy/physical/ir/")
        assert made["output"]["parameters_dir"] == "/work/fit"
        assert made["output"]["results_dir"] == "/work/fit/results"

    @pytest.mark.parametrize("run, preset, label", [
        ("unconstrained", "none", "unconstrained"), ("constrained", "bounds", "bounds")])
    def test_run_sets_the_preset_and_the_name(self, run, preset, label):
        """Test that a variant has the preset of its run and says the run in its name."""
        made = variant.variant_of(self.config("total.yaml"), run, preset, "/in", "/out")

        assert made["estimation"]["constraints"]["preset"] == preset
        assert made["estimation"]["constraints"]["bounds"] == [{"parameter": "beta", "type": "min", "value": 0}]
        assert made["run"]["name"] == f"energy_total_{label}"

    def test_gamma_of_the_fit_on_means_is_fixed(self):
        """Test that a variant on draws takes the gamma and the standard error it is given."""
        made = variant.variant_of(self.config(), "unconstrained", "none", "/in", "/out", gamma=0.25, gamma_se=0.03)

        assert made["estimation"]["gamma"]["fixed"] == 0.25
        assert made["estimation"]["gamma"]["fixed_se"] == 0.03

    def test_gamma_without_its_standard_error_is_refused(self):
        """Test that a gamma given without its standard error raises ValueError."""
        with pytest.raises(ValueError, match="with its standard error"):
            variant.variant_of(self.config(), "unconstrained", "none", "/in", "/out", gamma=0.25)

    def test_variant_on_draws_has_the_gamma_of_the_record_of_the_means(self, tmp_path):
        """Test that the variant written from the record of a fit on means fixes its gamma and standard error."""
        from flexdamage.config import GammaSettings

        record = {"name": "energy__total_country_means__physical", "run": "unconstrained",
                  "gamma": 0.3307810739935194, "gamma_se": 1.25e-05}
        (tmp_path / "fit.json").write_text(json.dumps(record))
        code, text = script(
            "variant.py", "--config", CONFIGS / "energy" / "total_country_draws.yaml", "--run", "unconstrained",
            "--preset", "none", "--version", "2.1.0", "--inputs", tmp_path / "inputs", "--folder", tmp_path / "fit",
            "--out", tmp_path / "variant.yaml", "--gamma-from", tmp_path / "fit.json",
        )
        assert code == 0, text
        written = (tmp_path / "variant.yaml").read_text()
        settings = GammaSettings(**yaml.safe_load(written)["estimation"]["gamma"])

        assert (settings.fixed, settings.fixed_se) == (record["gamma"], record["gamma_se"])
        assert "those of energy__total_country_means__physical, unconstrained run" in written

    def test_fixed_path_is_refused(self):
        """Test that a config whose input is a fixed path raises ValueError."""
        config = self.config("total.yaml")
        config["data"]["source"] = "/project/somewhere/table.parquet"

        with pytest.raises(ValueError, match="fixed path"):
            variant.variant_of(config, "unconstrained", "none", "/in", "/out")


class TestStep:
    """Tests for the wrapper that runs the command of a job."""

    def run(self, tmp_path, code, attempt=1):
        log = tmp_path / "job.log"
        status = step.run(log, attempt, 1, [sys.executable, "-c", code])
        return status, log.read_text(), Path(str(log) + ".stop")

    def test_command_that_ends_well(self, tmp_path):
        """Test that the log has the header, the output and the closing line, and no mark."""
        status, text, mark = self.run(tmp_path, "print('fitted')")

        assert status == 0
        assert "== attempt 1," in text and "fitted" in text and "== ended: exit 0," in text
        assert not mark.exists()

    def test_library_paths_of_the_shell_are_not_passed_on(self, tmp_path, monkeypatch):
        """Test that the command does not get the library paths of the shell, and that the log names them."""
        monkeypatch.setenv("LD_LIBRARY_PATH", "/software/zlib/lib")
        monkeypatch.setenv("PYTHONPATH", "/software/other/python")
        monkeypatch.setenv("KEPT", "yes")
        code = "import os; print([os.environ.get(n) for n in ('LD_LIBRARY_PATH', 'PYTHONPATH', 'KEPT')])"
        status, text, _ = self.run(tmp_path, code)

        assert status == 0
        assert "[None, None, 'yes']" in text
        assert "== not passed on to the command: LD_LIBRARY_PATH, PYTHONPATH" in text

    def test_error_that_is_not_about_memory_is_not_run_again(self, tmp_path):
        """Test that a plain error leaves a mark and that the next attempt exits without running."""
        status, _, mark = self.run(tmp_path, "import sys; print('bad config'); sys.exit(3)")
        again, text, _ = self.run(tmp_path, "print('ran again')", attempt=2)

        assert status == 3 and mark.exists()
        assert again == 1 and "ran again" not in text and "not run again" in text

    def test_kill_is_taken_as_out_of_memory(self, tmp_path):
        """Test that a command killed with signal 9 leaves no mark, so the next attempt runs."""
        status, text, mark = self.run(tmp_path, "import os, signal; os.kill(os.getpid(), signal.SIGKILL)")
        again, text, _ = self.run(tmp_path, "print('ran again')", attempt=2)

        assert status == 137 and not mark.exists()
        assert again == 0 and "ran again" in text

    def test_memory_error_in_the_output_runs_again(self, tmp_path):
        """Test that a command that ends with a memory error leaves no mark."""
        status, _, mark = self.run(tmp_path, "raise MemoryError('cannot hold the sample')")

        assert status == 1 and not mark.exists()

    def test_signal_leaves_a_mark(self, tmp_path):
        """Test that a command ended by SIGTERM, as at the time limit, is not run again."""
        status, _, mark = self.run(tmp_path, "import os, signal; os.kill(os.getpid(), signal.SIGTERM)")

        assert status == 143 and "signal 15" in mark.read_text()

    def test_first_attempt_removes_the_mark(self, tmp_path):
        """Test that a job asked again by hand runs after a failure that left a mark."""
        self.run(tmp_path, "import sys; sys.exit(3)")
        status, text, mark = self.run(tmp_path, "print('fixed')", attempt=1)

        assert status == 0 and "fixed" in text and not mark.exists()

    def test_command_gets_its_temporary_folder_and_threads(self, tmp_path):
        """Test that the command has a TMPDIR of its own, removed at the end, and its thread count."""
        code = "import os; print(os.environ['TMPDIR'], os.environ['OMP_NUM_THREADS'])"
        log = tmp_path / "job.log"
        step.run(log, 1, 3, [sys.executable, "-c", code])
        folder, threads = [line for line in log.read_text().splitlines() if "flexdamage." in line][-1].split()

        assert threads == "3"
        assert not Path(folder).exists()


    def test_threads_are_the_cpus_over_the_workers(self, tmp_path):
        """Test that a command with workers gets the CPUs of the job over them as its thread count."""
        code = "import os; print('threads', os.environ['OMP_NUM_THREADS'], os.environ['NUMBA_NUM_THREADS'])"
        log = tmp_path / "job.log"
        step.run(log, 1, 8, [sys.executable, "-c", code], workers=4)
        step.run(log, 1, 2, [sys.executable, "-c", code], workers=4)
        text = log.read_text()

        assert "threads 2 2" in text and "threads 1 1" in text
        assert ", 4 workers" in text


class TestFinalize:
    """Tests for the pass that makes the parameters folders."""

    def fits(self, tmp_path, runs=("unconstrained", "constrained"), names=("energy__total__physical",)):
        records = []
        for run in runs:
            for name in names:
                folder = tmp_path / "fits" / run / name
                folder.mkdir(parents=True)
                files = {}
                for kind in finalize.KINDS:
                    path = folder / f"{name}__{kind}"
                    path.write_text("region,gamma,alpha\nR1,0.3,1.5\n" if kind.endswith(".csv") else "{}")
                    files[kind] = {"file": path.name, "bytes": path.stat().st_size,
                                   "sha256": finalize.sha256(path)}
                record = {"name": name, "run": run, "gamma": 0.3, "gamma_se": 0.02, "files": files,
                          "preset": "none" if run == "unconstrained" else "bounds"}
                (folder / "fit.json").write_text(json.dumps(record))
                records.append((folder / "fit.json", record))
        return records

    RUNS = {"unconstrained": "none", "constrained": "bounds"}

    def test_complete_fits_have_no_problem(self, tmp_path):
        """Test that fits with their files and their presets pass."""
        problems, by_run = finalize.problems_of(self.fits(tmp_path), self.RUNS, tmp_path / "place")

        assert problems == []
        assert list(by_run["constrained"]) == ["energy__total__physical"]

    def test_dataset_missing_in_one_run_stops(self, tmp_path):
        """Test that runs with different datasets give a problem."""
        records = self.fits(tmp_path, names=("energy__total__physical", "energy__total__valued"))[:-1]
        problems, _ = finalize.problems_of(records, self.RUNS, tmp_path / "place")

        assert any("same datasets" in problem for problem in problems)

    def test_changed_file_stops(self, tmp_path):
        """Test that a file that is not the one of its record gives a problem."""
        records = self.fits(tmp_path)
        path = records[0][0].parent / records[0][1]["files"]["metadata.json"]["file"]
        path.write_text('{"changed": true}')
        problems, _ = finalize.problems_of(records, self.RUNS, tmp_path / "place")

        assert any("not the file of its record" in problem for problem in problems)

    def test_cell_that_is_not_a_number_stops(self, tmp_path):
        """Test that an empty cell of a parameters file gives a problem."""
        records = self.fits(tmp_path)
        path = records[0][0].parent / records[0][1]["files"]["regional_parameters.csv"]["file"]
        path.write_text("region,gamma,alpha\nR1,0.3,\n")
        records[0][1]["files"]["regional_parameters.csv"]["sha256"] = finalize.sha256(path)
        problems, _ = finalize.problems_of(records, self.RUNS, tmp_path / "place")

        assert any("1 cells are not a number" in problem for problem in problems)

    def test_wrong_preset_stops(self, tmp_path):
        """Test that a dataset fitted with another preset than its run gives a problem."""
        records = self.fits(tmp_path)
        records[1][1]["preset"] = "none"
        problems, _ = finalize.problems_of(records, self.RUNS, tmp_path / "place")

        assert any("fitted with the preset none" in problem for problem in problems)

    @pytest.mark.parametrize("key, said", [("gamma", "gamma"), ("gamma_se", "the standard error of gamma")])
    def test_gamma_on_draws_must_be_that_on_means(self, tmp_path, key, said):
        """Test that a dataset on draws with another gamma or standard error than its dataset on means gives a problem."""
        names = ("energy__total_country_means__physical", "energy__total_country_draws__physical")
        records = self.fits(tmp_path, names=names)
        assert finalize.problems_of(records, self.RUNS, tmp_path / "place")[0] == []
        records[1][1][key] = 0.31
        problems, _ = finalize.problems_of(records, self.RUNS, tmp_path / "place")

        assert any(
            f"{said} 0.31 is not that of energy__total_country_means__physical" in problem for problem in problems
        )

    def test_twin_name(self):
        """Test the name of the dataset on means of a dataset on draws, by country and by impact region."""
        assert finalize.twin_name("energy__total_country_draws__valued") == "energy__total_country_means__valued"
        assert finalize.twin_name("labor__combined_draws__physical") == "labor__combined__physical"
        assert finalize.twin_name("labor__combined__physical") is None


class TestCheck:
    """Tests for the check of a dataset on draws beside its dataset on means."""

    MEANS = "energy__total_country_means__physical"

    def results(self, **changed):
        found = {"gamma": 0.3, "gamma_se": 0.02, "gamma_quantiles": [0.27, 0.3, 0.33],
                 "gamma_fitted": {"gamma": 0.28, "gamma_se": 0.05}}
        return {**found, **changed}

    def test_dataset_on_draws_with_the_gamma_of_its_means_passes(self):
        """Test that the gamma, the standard error and the quantiles of the dataset on means give no problem."""
        of_means = {key: value for key, value in self.results().items() if key != "gamma_fitted"}

        assert check.twin_problems(self.results(), of_means, self.MEANS) == []

    @pytest.mark.parametrize("changed, said", [
        ({"gamma": 0.31}, "gamma 0.31 is not that of"),
        ({"gamma_se": 0.0}, "the standard error of gamma 0.0 is not that of"),
        ({"gamma_quantiles": [0.3, 0.3, 0.3]}, "the quantiles of gamma are not those of"),
        ({"gamma_fitted": None}, "no gamma fitted on the draws"),
    ])
    def test_dataset_on_draws_that_differs_from_its_means_has_a_problem(self, changed, said):
        """Test that another gamma, standard error or quantiles than the dataset on means is a problem."""
        problems = check.twin_problems(self.results(**changed), self.results(), self.MEANS)

        assert len(problems) == 1 and said in problems[0]

    def test_dataset_on_draws_without_its_means_has_a_problem(self):
        """Test that a dataset on draws whose dataset on means is not there has three problems."""
        assert len(check.twin_problems(self.results(), None, self.MEANS)) == 3


class TestCompare:
    """Tests for the comparison of a release with an earlier one."""

    TOLERANCES = {"gamma": 1e-5, "gamma_se": 1e-3, "parameters": 1e-3}

    def dataset(self, folder, gamma=0.3, alpha=2.0, regions=("R1", "R2")):
        folder.mkdir(parents=True, exist_ok=True)
        name = "energy__total__physical"
        (folder / f"{name}__global_results.json").write_text(json.dumps({"gamma": gamma, "gamma_se": 0.01}))
        rows = ["region," + ",".join(["gamma"] + compare.COLUMNS + ["quantile"])]
        for region in regions:
            for quantile in (0.05, 0.5):
                values = [gamma, alpha] + [1.0] * (len(compare.COLUMNS) - 1) + [quantile]
                rows.append(region + "," + ",".join(str(value) for value in values))
        (folder / f"{name}__regional_parameters.csv").write_text("\n".join(rows) + "\n")
        return name

    def test_same_files_are_within(self, tmp_path):
        """Test that a dataset equal to the earlier one has a difference of 0 for every quantity."""
        name = self.dataset(tmp_path / "new")
        self.dataset(tmp_path / "old")
        line = compare.compare_dataset(tmp_path / "new", tmp_path / "old", name, self.TOLERANCES)

        assert line["state"] == "within"
        assert all(line[f"{quantity}_diff"] == 0 for quantity in compare.QUANTITIES)

    def test_every_quantity_has_its_largest_difference(self, tmp_path):
        """Test that the differences are relative and listed by quantity, with the dataset that has them."""
        name = self.dataset(tmp_path / "new", gamma=0.3003, alpha=2.5)
        self.dataset(tmp_path / "old")
        line = compare.compare_dataset(tmp_path / "new", tmp_path / "old", name, self.TOLERANCES)
        by_quantity = {row["quantity"]: row for row in compare.largest([{"run": "constrained", **line}],
                                                                       self.TOLERANCES)}

        assert line["state"] == "differs" and line["problems"] == "gamma, alpha"
        assert line["gamma_diff"] == pytest.approx(1e-3)
        assert line["alpha_diff"] == pytest.approx(0.25)
        assert by_quantity["alpha"]["within"] == "no" and by_quantity["beta"]["within"] == "yes"
        assert by_quantity["alpha"]["dataset"] == name and by_quantity["alpha"]["run"] == "constrained"

    def test_other_regions_differ(self, tmp_path):
        """Test that a dataset with other regions than the earlier one is listed as different."""
        name = self.dataset(tmp_path / "new", regions=("R1", "R3"))
        self.dataset(tmp_path / "old")
        line = compare.compare_dataset(tmp_path / "new", tmp_path / "old", name, self.TOLERANCES)

        assert "the regions or the quantiles differ" in line["problems"]

    def test_dataset_the_earlier_release_lacks_is_new(self, tmp_path):
        """Test that a dataset without files in the earlier release is new."""
        name = self.dataset(tmp_path / "new")
        (tmp_path / "old").mkdir()

        assert compare.compare_dataset(tmp_path / "new", tmp_path / "old", name, self.TOLERANCES) == {
            "dataset": name, "state": "new"}
