"""
Tests for the estimation in rounds over partial sums.
"""

import json
import os
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
import pytest
import yaml
from scipy.stats import norm

from flexdamage import FlexDamagePipeline
from flexdamage.build.standardize import load_standardized, standardize
from flexdamage.config import load_config
from flexdamage.estimation import rounds as rounds_module
from flexdamage.estimation.errors import compute_all_error_terms
from flexdamage.estimation.regional import fit_regional_polynomials
from flexdamage.estimation.rounds import Rounds, TableTask, main

from test_cells import SE_KEYS, reference, sample

GAMMA_KEYS = ["gamma"] + SE_KEYS + ["r_squared", "negative_weight_share"]
COUNT_KEYS = ["n_obs", "n_fe_groups", "n_zero_dropped", "dependent", "cluster", "backend"]
FITTED = ["gamma", "intercept", "alpha", "beta", "sigma11", "sigma12", "sigma22", "rsqr1",
          "rho", "zeta", "eta", "rsqr2"]
CONSTRAINTS = {
    "none": {"preset": "none"},
    "bounds": {"preset": "bounds",
               "bounds": [{"parameter": "beta", "type": "bounds", "min": -0.004, "max": 0.004}]},
    "rules": {"preset": "rules", "rules": [{"id": "shape", "type": "convex"}]},
}


def load(config_dict, temp_dir, name="config"):
    """Write a config with the sums backend, standardize its data, return config and table."""
    config_dict["estimation"]["gamma"]["backend"] = "sums"
    config_path = temp_dir / f"{name}.yaml"
    config_path.write_text(yaml.dump(config_dict))
    config = load_config(config_path)
    table = temp_dir / f"{name}.parquet"
    if not table.exists():
        standardize(config, table)
    return config, table


def split(table, temp_dir, parts, by=None, shuffle=False, tag="part"):
    """Split a standardized table into tasks: by position, by a column, in another order."""
    con = duckdb.connect()
    try:
        con.execute("SET threads = 1")
        con.execute(f"""
            CREATE TABLE numbered AS
            SELECT *, ROW_NUMBER() OVER () AS row_id,
                   DENSE_RANK() OVER (ORDER BY {by or 0}) AS set_id
            FROM read_parquet('{table}')
        """)
        which = "set_id" if by else "row_id"
        tasks = []
        for i in range(parts):
            path = temp_dir / f"{tag}_{i}.parquet"
            con.execute(f"""
                COPY (
                    SELECT * EXCLUDE (row_id, set_id) FROM numbered WHERE {which} % {parts} = {i}
                    {"ORDER BY HASH(row_id)" if shuffle else ""}
                ) TO '{path}' (FORMAT PARQUET)
            """)
            tasks.append(TableTask(f"{tag}{i}", str(path)))
        return tasks
    finally:
        con.close()


def estimate(config, tasks, run_dir, workers=1, quantiles=None, keep=False):
    """Run the four rounds and return the gamma results, the regional tables, the rounds."""
    rounds = Rounds(config, tasks, run_dir, workers=workers, keep=keep)
    results = rounds.gamma()
    frames = rounds.regional(quantiles)
    return results, frames, rounds


def assert_results(results, expected, rel=1e-9):
    """Check the gamma results: the counts equal, the numbers to a relative tolerance."""
    fitted, expected_fitted = (r.get("gamma_fitted", r) for r in (results, expected))
    for key in ["gamma"] + SE_KEYS:
        assert fitted[key] == pytest.approx(expected_fitted[key], rel=rel, abs=0), key
    for key in ["r_squared", "negative_weight_share"]:
        assert results[key] == pytest.approx(expected[key], rel=rel, abs=1e-15), key
    for key in COUNT_KEYS:
        assert results[key] == expected[key], key


def assert_frames(frames, expected, rel=1e-9, columns=FITTED):
    """Check the regional tables of each gamma value against the expected ones."""
    assert len(frames) == len(expected)
    for frame, other in zip(frames, expected):
        frame = frame.sort_values("region", ignore_index=True)
        other = other.sort_values("region", ignore_index=True)
        assert frame["region"].tolist() == other["region"].tolist()
        for column in ["n", "constrained", "no_variation"]:
            assert frame[column].tolist() == other[column].tolist(), column
        for column in columns:
            scale = np.abs(other[column]).max() or 1.0
            assert np.abs(frame[column] - other[column]).max() <= rel * scale, column


def reduced(run_dir, name, keys):
    """Read a reduced table of a run folder, sorted by its keys."""
    return pd.read_parquet(Path(run_dir) / name).sort_values(keys, ignore_index=True)


def assert_sums(run_dir, other_dir):
    """Check the reduced sums of two run folders: the counts equal, the sums to 1e-12."""
    histogram = reduced(run_dir, "a/histogram.parquet", ["abs_bin"])
    pd.testing.assert_frame_equal(
        histogram, reduced(other_dir, "a/histogram.parquet", ["abs_bin"]), check_exact=True
    )
    tables = [("a/means.parquet", ["year", "scenario"]), ("a/regions.parquet", ["region"])]
    for name, keys in tables:
        table, other = reduced(run_dir, name, keys), reduced(other_dir, name, keys)
        pd.testing.assert_frame_equal(table, other, check_exact=False, rtol=1e-12, atol=0)


def by_query(config, table, quantiles):
    """Fit the regions and their error terms at each gamma value with the query path."""
    con = duckdb.connect()
    try:
        load_standardized(con, table)
        frames = []
        for value in quantiles:
            regional = fit_regional_polynomials(con, value, config)
            errors = compute_all_error_terms(con, regional, value, config)
            frames.append(regional.merge(errors, on="region", how="left"))
        return frames
    finally:
        con.close()


class RecordingTask(TableTask):
    """A table task that writes down the threads and the memory its connection was given."""

    def open(self, con):
        settings = con.execute(
            "SELECT current_setting('threads'), current_setting('memory_limit'), "
            "current_setting('disabled_optimizers')"
        ).fetchone()
        Path(f"{self.path}.settings").write_text(json.dumps([str(value) for value in settings]))
        super().open(con)


@pytest.fixture
def count_maps(monkeypatch):
    """Count the maps that run in this process, by round."""
    calls = []
    run_map = rounds_module.run_map

    def counted(round_name, *args, **kwargs):
        calls.append(round_name)
        return run_map(round_name, *args, **kwargs)

    monkeypatch.setattr(rounds_module, "run_map", counted)
    return calls


class TestRounds:
    """Tests for the map and reduce of the rounds, the run folder and the pipeline on sums."""

    @pytest.mark.parametrize("parts, by", [(2, None), (7, None), (3, "scenario")])
    def test_partial_sums_additive(self, draws_config, temp_dir, parts, by):
        """Test that the partials of any split of the rows reduce to the results of one task."""
        config, table = load(draws_config, temp_dir)

        whole = estimate(config, [TableTask("table", str(table))], temp_dir / "whole")
        parted = estimate(config, split(table, temp_dir, parts, by), temp_dir / "parts")

        assert_sums(temp_dir / "parts", temp_dir / "whole")
        assert_results(parted[0], whole[0])
        assert_frames(parted[1], whole[1])
        assert parted[2].result("b")["tau"] == whole[2].result("b")["tau"]

    def test_partial_sums_order_free(self, draws_config, temp_dir):
        """Test that the rows in another order give the same sums and results."""
        config, table = load(draws_config, temp_dir)

        ordered = estimate(config, split(table, temp_dir, 3), temp_dir / "ordered")
        shuffled = estimate(
            config, split(table, temp_dir, 3, shuffle=True, tag="other"), temp_dir / "shuffled"
        )

        assert_sums(temp_dir / "shuffled", temp_dir / "ordered")
        assert_results(shuffled[0], ordered[0])
        assert_frames(shuffled[1], ordered[1])

    @pytest.mark.parametrize("cluster", [None, "by_region"])
    def test_sums_backend_on_table(self, draws_config, temp_dir, cluster):
        """Test the pipeline on sums: gamma against pyfixest, the files with gamma fixed."""
        draws_config["data"]["columns"]["cluster"] = cluster
        outputs = {}
        for fixed in [None, -0.25]:
            draws_config["estimation"]["gamma"]["fixed"] = fixed
            for backend in ["pyfixest", "sums"]:
                draws_config["estimation"]["gamma"]["backend"] = backend
                config_path = temp_dir / "pipeline.yaml"
                config_path.write_text(yaml.dump(draws_config))
                summary = FlexDamagePipeline(config_path).run()
                outputs[fixed, backend] = (
                    pd.read_csv(summary["output_csv"]),
                    json.loads(Path(summary["output_global_json"]).read_text()),
                    json.loads(Path(summary["output_metadata_json"]).read_text())["estimation"],
                )
        expected = reference(
            sample(draws_config, temp_dir), "cluster" if cluster else "fe_group + year"
        )

        for fixed in [None, -0.25]:
            results, by_pyfixest = outputs[fixed, "sums"][1], outputs[fixed, "pyfixest"][1]
            fitted = results.get("gamma_fitted", results)
            assert list(results) == list(by_pyfixest)
            for key in ["gamma"] + SE_KEYS:
                assert fitted[key] == pytest.approx(expected[key], rel=1e-8, abs=0), key
            for key in ["n_obs", "n_fe_groups"]:
                assert results[key] == by_pyfixest[key], key
            metadata, other = outputs[fixed, "sums"][2], outputs[fixed, "pyfixest"][2]
            assert (metadata["gamma_backend"], other["gamma_backend"]) == ("sums", "pyfixest")
            for key in ["gamma_dependent", "gamma_n_zero_dropped"]:
                assert metadata[key] == other[key], key
        table, other = outputs[-0.25, "sums"][0], outputs[-0.25, "pyfixest"][0]
        assert len(table) == 30 * 5
        # The file has 10 significant digits, so the last one can differ by one
        pd.testing.assert_frame_equal(table, other, check_exact=False, rtol=1e-9, atol=1e-14)

    @pytest.mark.parametrize("preset", ["none", "bounds", "rules"])
    def test_quantiles_in_one_round(self, test_config, temp_dir, preset):
        """Test that 19 gamma values fitted in one round equal 19 fits of the query path."""
        test_config["estimation"]["constraints"] = CONSTRAINTS[preset]
        config, table = load(test_config, temp_dir)
        quantiles = np.linspace(0.2, 0.4, 19).tolist()

        _, frames, _ = estimate(config, split(table, temp_dir, 3), temp_dir / "run", 1, quantiles)

        expected = by_query(config, table, quantiles)
        assert [frame["gamma"].iloc[0] for frame in frames] == quantiles
        assert_frames(frames, expected, rel=1e-10)
        assert expected[0]["constrained"].any() == (preset != "none")
        # No join of round d multiplies the rows: its partial has one row per region
        partial = pd.read_parquet(next((temp_dir / "run" / "d").glob("*/partials/part0.parquet")))
        assert partial["region"].is_unique and partial["n_all"].sum() == partial["n_18"].sum()

    def test_repeated_gamma_values_are_fitted_once(self, test_config, temp_dir):
        """Test that a gamma fixed by the config is one gamma in the rounds, on every row."""
        test_config["estimation"]["gamma"]["fixed"] = 0.3
        config, table = load(test_config, temp_dir)

        tasks = [TableTask("table", str(table))]
        results, frames, rounds = estimate(config, tasks, temp_dir / "run")

        assert rounds.result("c")["gammas"] == [0.3]
        assert len(frames) == 5 and results["gamma_quantiles"] == [0.3] * 5
        assert results["gamma_se_hc1"] == 0.0
        assert results["gamma_fitted"]["gamma_se_hc1"] == rounds.result("c")["gamma_se_hc1"]
        assert_frames(frames, by_query(config, table, [0.3] * 5), rel=1e-10)

    def test_fixed_gamma_with_a_standard_error_is_fitted_at_its_quantiles(
        self, test_config, temp_dir
    ):
        """Test that a fixed gamma given a standard error is fitted at each of its quantiles."""
        test_config["estimation"]["gamma"].update(fixed=0.3, fixed_se=0.05)
        config, table = load(test_config, temp_dir)

        tasks = [TableTask("table", str(table))]
        results, frames, rounds = estimate(config, tasks, temp_dir / "run")

        quantiles = norm.ppf(np.linspace(0.05, 0.95, 5), loc=0.3, scale=0.05).tolist()
        assert results["gamma_quantiles"] == quantiles and len(set(quantiles)) == 5
        assert rounds.result("c")["gammas"] == quantiles
        assert results["gamma"] == 0.3 and results["gamma_se"] == 0.05
        assert results["gamma_fitted"]["gamma_se_hc1"] == rounds.result("c")["gamma_se_hc1"]
        assert_frames(frames, by_query(config, table, quantiles), rel=1e-10)

    def test_pool_and_tasks_agree(self, draws_config, temp_dir):
        """Test that tasks mapped one by one, as a job array would, give those of the pool."""
        config, table = load(draws_config, temp_dir)
        tasks = split(table, temp_dir, 3)

        pooled = estimate(config, tasks, temp_dir / "pool", workers=2, keep=True)
        one_by_one = Rounds(config, tasks, temp_dir / "array", keep=True)
        for name in "abcd":
            for task in tasks:
                one_by_one.map(name, task.name)
            one_by_one.reduce(name)

        for name in "abcd":
            for task in tasks:
                # The partials of round d are in the folder of the fit
                partial = f"{name}/{'*/' if name == 'd' else ''}partials/{task.name}.parquet"
                in_pool = pd.read_parquet(next((temp_dir / "pool").glob(partial)))
                alone = pd.read_parquet(next((temp_dir / "array").glob(partial)))
                sums = [c for c in in_pool.columns if c.startswith(("sum_", "min_", "max_"))]
                keys = [c for c in in_pool.columns if c not in sums]
                in_pool = in_pool.sort_values(keys, ignore_index=True)
                alone = alone.sort_values(keys, ignore_index=True)
                pd.testing.assert_frame_equal(in_pool[keys], alone[keys], check_exact=True)
                # Rounds c and d read the results of b and c, which differ in their last digits
                for column in sums:
                    scale = np.abs(in_pool[column]).max()
                    difference = np.abs(in_pool[column] - alone[column]).max()
                    assert not difference > (1e-12 if name in "ab" else 1e-9) * scale, column
        assert_results(one_by_one.gamma(), pooled[0])
        assert_frames(one_by_one.regional(), pooled[1])

    def test_resume(self, draws_config, temp_dir, count_maps):
        """Test that a run stopped after round b goes on at round c with the same results."""
        config, table = load(draws_config, temp_dir)
        tasks = split(table, temp_dir, 3)
        straight = estimate(config, tasks, temp_dir / "straight")
        del count_maps[:]

        Rounds(config, tasks, temp_dir / "stopped").gamma()
        after_gamma = list(count_maps)
        resumed = estimate(config, tasks, temp_dir / "stopped")

        assert after_gamma == ["a"] * 3 + ["b"] * 3
        assert count_maps == after_gamma + ["c"] * 3 + ["d"] * 3
        assert_results(resumed[0], straight[0])
        assert_frames(resumed[1], straight[1])
        assert not list((temp_dir / "stopped" / "b" / "partials").glob("*.parquet"))

    def test_other_constraints_reuse_the_partials(self, test_config, temp_dir, count_maps):
        """Test that a run with other constraints maps round d again and nothing before it."""
        config, table = load(test_config, temp_dir)
        tasks = split(table, temp_dir, 3)
        free = estimate(config, tasks, temp_dir / "run")
        del count_maps[:]

        test_config["estimation"]["constraints"] = CONSTRAINTS["bounds"]
        constrained_config, _ = load(test_config, temp_dir, name="constrained")
        constrained = estimate(constrained_config, tasks, temp_dir / "run")

        assert count_maps == ["d"] * 3
        assert_results(constrained[0], free[0], rel=1e-12)
        quantiles = constrained[0]["gamma_quantiles"]
        assert_frames(constrained[1], by_query(constrained_config, table, quantiles), rel=1e-10)
        assert constrained[1][0]["constrained"].any() and not free[1][0]["constrained"].any()

    def test_two_fits_share_the_sums(self, test_config, temp_dir, count_maps):
        """Test that fits with other constraints go on from the sums of one run folder."""
        free_config, table = load(test_config, temp_dir)
        test_config["estimation"]["constraints"] = CONSTRAINTS["bounds"]
        bound_config, _ = load(test_config, temp_dir, name="bounds")
        tasks = split(table, temp_dir, 3)

        Rounds(bound_config, tasks, temp_dir / "run").sums()
        shared = list(count_maps)
        free = estimate(free_config, tasks, temp_dir / "run")
        bound = estimate(bound_config, tasks, temp_dir / "run")
        again = estimate(free_config, tasks, temp_dir / "run")

        assert shared == ["a"] * 3 + ["b"] * 3 + ["c"] * 3
        assert count_maps == shared + ["d"] * 6
        assert (temp_dir / "run" / "a" / "result.json").exists()
        assert not (temp_dir / "run" / "c" / "result.json").exists()
        for name in "cd":
            assert len(list((temp_dir / "run" / name).glob("*/result.json"))) == 2
        quantiles = free[0]["gamma_quantiles"]
        assert_frames(free[1], by_query(free_config, table, quantiles), rel=1e-10)
        assert_frames(bound[1], by_query(bound_config, table, quantiles), rel=1e-10)
        assert_frames(again[1], free[1], rel=0)
        assert bound[1][0]["constrained"].any() and not again[1][0]["constrained"].any()

    @pytest.mark.parametrize(
        "memory, workers, threads, limit",
        [("16384", 4, "2", "2.7 GiB"), ("8192", 2, "4", "2.7 GiB"), ("4096", 1, "8", "2.7 GiB")],
    )
    def test_workers_share_the_cpus_and_the_memory_of_the_job(
        self, draws_config, temp_dir, monkeypatch, memory, workers, threads, limit
    ):
        """Test the threads and the memory of each worker, and fewer workers when memory is short."""
        monkeypatch.setenv("SLURM_CPUS_PER_TASK", "8")
        monkeypatch.setenv("SLURM_MEM_PER_NODE", memory)
        monkeypatch.setattr("os.cpu_count", lambda: 64)
        monkeypatch.delattr("os.sched_getaffinity", raising=False)
        draws_config["execution"]["memory_limit_gb"] = 200.0
        config, table = load(draws_config, temp_dir)
        tasks = [RecordingTask(t.name, t.path) for t in split(table, temp_dir, 4)]
        seen = []
        pool = rounds_module.ProcessPoolExecutor

        def recording_pool(max_workers, **more):
            seen.append(max_workers)
            return pool(max_workers=max_workers, **more)

        monkeypatch.setattr(rounds_module, "ProcessPoolExecutor", recording_pool)

        Rounds(config, tasks, temp_dir / "run", workers=4)._run("a")

        settings = [json.loads(Path(f"{task.path}.settings").read_text()) for task in tasks]
        assert seen == ([workers] if workers > 1 else [])
        # The joins of a map run as written: DuckDB does not choose the side it hashes
        assert settings == [[threads, limit, "join_order,build_side_probe_side"]] * 4

    def test_inputs_changed_between_rounds(self, draws_config, temp_dir):
        """Test that a task whose file changed after round a stops the reduce of a later round."""
        config, table = load(draws_config, temp_dir)
        tasks = split(table, temp_dir, 3)
        rounds = Rounds(config, tasks, temp_dir / "run")
        rounds.gamma()

        stat = os.stat(tasks[1].path)
        os.utime(tasks[1].path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 10**9))

        with pytest.raises(RuntimeError, match="1 tasks changed between round a and round c"):
            rounds.regional()

    def test_missing_partial_stops_the_reduce(self, draws_config, temp_dir):
        """Test that the reduce of a round stops when a task has no partial."""
        config, table = load(draws_config, temp_dir)
        tasks = split(table, temp_dir, 3)
        rounds = Rounds(config, tasks, temp_dir / "run")
        for task in tasks[:2]:
            rounds.map("a", task.name)

        with pytest.raises(RuntimeError, match="Round a has no partial for 1 tasks.*part2"):
            rounds.reduce("a")
        with pytest.raises(RuntimeError, match="Round a has not been reduced"):
            rounds.map("b", tasks[0].name)

    def test_tasks_with_one_name_are_refused(self, draws_config, temp_dir):
        """Test that two tasks cannot share a name, which would share a partial."""
        config, table = load(draws_config, temp_dir)

        with pytest.raises(ValueError, match="same name"):
            Rounds(config, [TableTask("table", str(table))] * 2, temp_dir / "run")

    def test_missing_cluster_stops_the_run(self, draws_config, temp_dir):
        """Test that a cluster column with missing values stops round a, as the gamma step."""
        source = draws_config["data"]["source"]
        data = pd.read_csv(source)
        data.loc[:2, "by_region"] = None
        data.to_csv(source, index=False)
        draws_config["data"]["columns"]["cluster"] = "by_region"
        config, table = load(draws_config, temp_dir)

        with pytest.raises(ValueError, match="The column 'by_region' has 3 missing values"):
            Rounds(config, [TableTask("table", str(table))], temp_dir / "run").gamma()


    def test_config_refuses_comparison_temperature_with_sums(self, test_config, temp_dir):
        """Test that the sums backend takes no comparison temperature."""
        test_config["estimation"]["gamma"]["backend"] = "sums"
        test_config["data"]["columns"]["comparison_temperature"] = "temperature_anomaly"
        test_config["data"]["comparison_temperature_reference_period"] = [1986, 2005]
        config_path = temp_dir / "config.yaml"
        config_path.write_text(yaml.dump(test_config))

        with pytest.raises(ValueError, match="backend 'sums' takes no comparison_temperature"):
            load_config(config_path)


class TestRoundsCommand:
    """Tests for the command that runs the rounds."""

    def test_run_keeps_the_run_folder_and_goes_on_from_it(self, draws_config, temp_dir, count_maps):
        """Test that run writes the result files and that a second run maps nothing."""
        draws_config["estimation"]["gamma"]["backend"] = "sums"
        config_path = temp_dir / "command.yaml"
        config_path.write_text(yaml.dump(draws_config))
        run_dir = temp_dir / "run"

        assert main(["run", str(config_path), "--run-dir", str(run_dir)]) == 0
        first = (temp_dir / "test__synthetic__regional_parameters.csv").read_text()
        mapped = list(count_maps)
        assert main(["run", str(config_path), "--run-dir", str(run_dir)]) == 0

        assert mapped == ["a", "b", "c", "d"] and count_maps == mapped
        assert (run_dir / "standardized.parquet").exists()
        assert all((run_dir / name / "result.json").exists() for name in "ab")
        assert all(len(list((run_dir / name).glob("*/result.json"))) == 1 for name in "cd")
        assert (temp_dir / "test__synthetic__regional_parameters.csv").read_text() == first

    def test_sums_then_run(self, draws_config, temp_dir, count_maps):
        """Test that sums stops before the reduce of round c and that run goes on from there."""
        draws_config["estimation"]["gamma"]["backend"] = "sums"
        config_path = temp_dir / "command.yaml"
        config_path.write_text(yaml.dump(draws_config))
        run_dir = temp_dir / "run"

        assert main(["sums", str(config_path), "--run-dir", str(run_dir)]) == 0
        shared = list(count_maps)
        written = (temp_dir / "test__synthetic__regional_parameters.csv").exists()
        assert main(["run", str(config_path), "--run-dir", str(run_dir)]) == 0

        assert shared == ["a", "b", "c"] and count_maps == shared + ["d"]
        assert not written
        assert len(list((run_dir / "c").glob("*/result.json"))) == 1
        assert (temp_dir / "test__synthetic__regional_parameters.csv").exists()

    def test_map_and_reduce_one_round(self, draws_config, temp_dir):
        """Test that map and reduce run one task and one round of a run folder."""
        draws_config["estimation"]["gamma"]["backend"] = "sums"
        config_path = temp_dir / "command.yaml"
        config_path.write_text(yaml.dump(draws_config))
        run_dir = temp_dir / "run"
        common = [str(config_path), "--run-dir", str(run_dir), "--round", "a"]

        assert main(["map"] + common + ["--task", "table"]) == 0
        assert main(["reduce"] + common) == 0

        record = json.loads((run_dir / "a" / "partials" / "table.json").read_text())
        result = json.loads((run_dir / "a" / "result.json").read_text())
        n_rows = len(pd.read_csv(draws_config["data"]["source"]))
        assert record["rows_read"] == result["n_rows"] == n_rows
        assert result["trim"]["percentile"] == 0.05
