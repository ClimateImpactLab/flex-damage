"""
Tests for the workflow of a release: its datasets, the request of a job, the
variant of a config, the job wrapper and the finalize pass.

None of them needs Snakemake.
"""

import json
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / "workflow" / "scripts"))

import compare  # noqa: E402
import finalize  # noqa: E402
import release  # noqa: E402
import step  # noqa: E402
import variant  # noqa: E402

CONFIGS = ROOT / "configs"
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

        assert len(energy) == 6
        assert {d["sector"] for d in energy} == {"energy"}
        assert release.select(datasets) == datasets

    def test_select_by_sample_and_resolution(self, datasets):
        """Test that a selection can keep the datasets on means, or those of one resolution."""
        on_means = release.select(datasets, samples="means")
        by_country = release.select(datasets, "energy", "total", resolutions=["country"])

        assert {d["sample"] for d in on_means} == {"means"}
        assert len(on_means) == len(datasets) - len(release.select(datasets, samples="draws"))
        assert [d["sample"] for d in by_country] == ["draws", "means", "draws", "means"]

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
        """Test that a variant on draws takes the gamma it is given."""
        made = variant.variant_of(self.config(), "unconstrained", "none", "/in", "/out", gamma=0.25)

        assert made["estimation"]["gamma"]["fixed"] == 0.25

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
                record = {"name": name, "run": run, "gamma": 0.3, "files": files,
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

    def test_gamma_on_draws_must_be_that_on_means(self, tmp_path):
        """Test that a dataset on draws with another gamma than its dataset on means gives a problem."""
        names = ("energy__total_country_means__physical", "energy__total_country_draws__physical")
        records = self.fits(tmp_path, names=names)
        records[1][1]["gamma"] = 0.31
        problems, _ = finalize.problems_of(records, self.RUNS, tmp_path / "place")

        assert any("is not that of energy__total_country_means__physical" in problem for problem in problems)

    def test_twin_name(self):
        """Test the name of the dataset on means of a dataset on draws, by country and by impact region."""
        assert finalize.twin_name("energy__total_country_draws__valued") == "energy__total_country_means__valued"
        assert finalize.twin_name("labor__combined_draws__physical") == "labor__combined__physical"
        assert finalize.twin_name("labor__combined__physical") is None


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
