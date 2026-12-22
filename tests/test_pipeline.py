"""
Tests for full pipeline integration.
"""

import json
from pathlib import Path
from unittest import mock

import duckdb
import pandas as pd
import pytest
import yaml

from flexdamage import FlexDamagePipeline, RunConfig, load_config
from flexdamage import pipeline as pipeline_module
from flexdamage.export.parameters import PARAMETER_COLUMNS, export_parameters
from flexdamage.utils import available_cpus, limit_duckdb_memory, memory_limit_gb

from conftest import TRUE_GAMMA


class TestPipeline:
    """Integration tests for full pipeline."""

    def test_pipeline_runs_successfully(self, test_config_path, temp_dir):
        """Test that pipeline completes without error."""
        pipeline = FlexDamagePipeline(test_config_path)
        summary = pipeline.run()

        assert summary["status"] == "success"

    def test_pipeline_creates_output_files(self, test_config_path, temp_dir):
        """Test that pipeline creates expected output files."""
        pipeline = FlexDamagePipeline(test_config_path)
        summary = pipeline.run()

        # Check CSV exists
        csv_path = Path(summary["output_csv"])
        assert csv_path.exists()

        # Check global results JSON exists
        json_path = Path(summary["output_global_json"])
        assert json_path.exists()

    def test_pipeline_output_has_correct_columns(self, test_config_path, temp_dir):
        """Test that output CSV has correct columns."""
        pipeline = FlexDamagePipeline(test_config_path)
        summary = pipeline.run()

        df = pd.read_csv(summary["output_csv"])

        for col in PARAMETER_COLUMNS:
            assert col in df.columns, f"Missing column: {col}"

    def test_pipeline_output_has_all_quantiles(self, test_config_path, temp_dir):
        """Test that output has all gamma quantiles."""
        pipeline = FlexDamagePipeline(test_config_path)
        summary = pipeline.run()

        df = pd.read_csv(summary["output_csv"])

        n_quantiles = summary["n_quantiles"]
        n_regions = summary["n_regions"]

        # Should have rows for all quantiles × all regions
        # (some regions may be dropped for insufficient data)
        assert len(df) >= n_regions  # At least one quantile per region
        assert df["gamma"].nunique() == n_quantiles

    def test_pipeline_gamma_estimate(self, test_config_path, temp_dir):
        """Test that pipeline gamma estimate is reasonable."""
        pipeline = FlexDamagePipeline(test_config_path)
        summary = pipeline.run()

        gamma = summary["gamma"]
        gamma_se = summary["gamma_se"]

        # Should be within 3 SE of true value
        error = abs(gamma - TRUE_GAMMA)
        tolerance = 3 * gamma_se + 0.15

        assert error < tolerance, (
            f"Gamma {gamma:.4f} too far from true {TRUE_GAMMA:.4f}"
        )

    def test_pipeline_timing_recorded(self, test_config_path, temp_dir):
        """Test that timing information is recorded."""
        pipeline = FlexDamagePipeline(test_config_path)
        summary = pipeline.run()

        assert "timings" in summary
        assert "standardize" in summary["timings"]
        assert "gamma" in summary["timings"]
        assert "regional" in summary["timings"]
        assert "total" in summary["timings"]

        # All timings should be positive
        for name, value in summary["timings"].items():
            assert value > 0, f"Timing {name} should be positive"

    def test_pipeline_cleans_up_temp_files(self, test_config_path, temp_dir):
        """Test that pipeline cleans up temporary files."""
        pipeline = FlexDamagePipeline(test_config_path)

        # Run pipeline
        summary = pipeline.run()

        # Temp parquet should be cleaned up
        assert pipeline.std_parquet is None or not Path(pipeline.std_parquet).exists()

    def test_pipeline_sequential_mode(self, test_config_path, temp_dir):
        """Test pipeline in sequential mode (workers=1)."""
        pipeline = FlexDamagePipeline(test_config_path)
        pipeline.config.execution.workers = 1

        summary = pipeline.run()

        assert summary["status"] == "success"

    def test_pipeline_metadata_has_package_version(self, test_config_path, temp_dir, monkeypatch):
        """Test that the metadata records the version of the package."""
        monkeypatch.setattr("flexdamage.export.parameters.__version__", "9.9.9")
        pipeline = FlexDamagePipeline(test_config_path)
        summary = pipeline.run()

        metadata = json.loads(Path(summary["output_metadata_json"]).read_text())

        assert metadata["flexdamage_version"] == "9.9.9"

    def test_pipeline_readme_describes_error_terms(self, test_config_path, temp_dir):
        """Test that the README describes rho, zeta and eta as error terms."""
        pipeline = FlexDamagePipeline(test_config_path)
        pipeline.run()

        readme = (temp_dir / "test__synthetic__README.md").read_text()
        rows = {
            line.split("|")[1].strip(): line
            for line in readme.splitlines()
            if line.startswith("| `")
        }

        assert "residual" in rows["`rho`"]
        assert "residual" in rows["`zeta`"]
        assert "zeta * T" in rows["`eta`"]

    def test_pipeline_stops_when_a_quantile_has_no_results(self, test_config_path, temp_dir):
        """Test that the pipeline stops when a gamma quantile has no regional results."""
        pipeline = FlexDamagePipeline(test_config_path)
        pipeline.config.estimation.regional.min_observations = 10**6

        with pytest.raises(RuntimeError, match="No regional results"):
            pipeline.run()

    def test_pipeline_stops_when_a_quantile_fails(self, test_config_path, temp_dir):
        """Test that a quantile that fails stops the run instead of being left out."""
        pipeline = FlexDamagePipeline(test_config_path)
        # The workers cannot read a parquet that does not exist
        pipeline.std_parquet = str(temp_dir / "missing.parquet")

        with pytest.raises(duckdb.Error):
            pipeline._run_parallel([0.1, 0.2], 2, 1, 1.0)

    def test_export_stops_on_missing_column(self, test_config_path, temp_dir):
        """Test that the export stops when a parameter column is missing."""
        config = load_config(test_config_path)
        regional = pd.DataFrame({"region": ["REG_A"], "gamma": [0.3]})
        global_results = {"gamma": 0.3, "gamma_se": 0.01, "r_squared": 0.9}

        with pytest.raises(ValueError, match="missing columns"):
            export_parameters(regional, global_results, config)

        assert not (temp_dir / "test__synthetic__regional_parameters.csv").exists()

    def test_pipeline_metadata_records_inputs(self, test_config, test_config_path, temp_dir):
        """Test that the metadata records the input file, its columns and the run settings."""
        pipeline = FlexDamagePipeline(test_config_path)
        pipeline.config.estimation.gamma.include_sign_in_fe = False
        pipeline.config.estimation.regional.ridge_lambda = 1e-6
        summary = pipeline.run()

        metadata = json.loads(Path(summary["output_metadata_json"]).read_text())

        assert metadata["data"] == {
            "source": test_config["data"]["source"],
            "columns": {
                "y": "log_yield_impact",
                "temperature": "temperature_anomaly",
                "income": "gdppc",
                "weight": "pop",
                "scenario_columns": ["rcp", "ssp"],
                "cluster": None,
                "comparison_temperature": None,
            },
            "income_is_log": False,
            "collapse_mc": None,
            "temperature_reference_period": [1986, 2005],
            "comparison_temperature_reference_period": None,
        }
        assert metadata["estimation"]["trim_percentile"] == 0.0
        assert metadata["estimation"]["include_sign_in_fe"] is False
        assert metadata["estimation"]["gamma_backend"] == "pyfixest"
        assert metadata["estimation"]["ridge_lambda"] == 1e-6
        assert metadata["estimation"]["gamma_dependent"] == "levels"
        assert metadata["estimation"]["gamma_fixed"] is None
        assert metadata["estimation"]["gamma_fixed_se"] is None
        assert metadata["estimation"]["gamma_bounds_class"] is None
        assert metadata["estimation"]["gamma_cluster"] == "fe_group + year"
        assert metadata["estimation"]["gamma_n_zero_dropped"] == 0
        assert 0 < metadata["estimation"]["gamma_negative_weight_share"] < 1

    @pytest.mark.parametrize("collapse_mc", [True, False])
    def test_pipeline_metadata_records_collapse_mc(self, test_config, temp_dir, collapse_mc):
        """Test that the metadata has collapse_mc as the config sets it."""
        test_config["data"]["collapse_mc"] = collapse_mc
        config_path = temp_dir / "config.yaml"
        config_path.write_text(yaml.dump(test_config))
        summary = FlexDamagePipeline(config_path).run()

        metadata = json.loads(Path(summary["output_metadata_json"]).read_text())

        assert metadata["data"]["collapse_mc"] is collapse_mc

    def test_pipeline_metadata_records_backend_that_ran(self, test_config_path, monkeypatch):
        """Test that the metadata names the backend that ran, not the one the config asks for."""
        def fail(*args):
            raise RuntimeError("R is not available")

        monkeypatch.setattr("flexdamage.estimation.gamma._estimate_gamma_fixest_r", fail)
        pipeline = FlexDamagePipeline(test_config_path)
        pipeline.config.estimation.gamma.backend = "fixest"
        summary = pipeline.run()

        metadata = json.loads(Path(summary["output_metadata_json"]).read_text())

        assert metadata["estimation"]["gamma_backend"] == "pyfixest"

    def test_config_refuses_reference_period_out_of_order(self, test_config, temp_dir):
        """Test that a temperature reference period that ends before it starts is refused."""
        test_config["data"]["temperature_reference_period"] = [2010, 2001]
        config_path = temp_dir / "config.yaml"
        config_path.write_text(yaml.dump(test_config))

        with pytest.raises(ValueError, match="first year, last year"):
            load_config(config_path)

    @pytest.mark.parametrize(
        "period, text", [(None, "1986 to 2005"), ([2001, 2010], "2001 to 2010")]
    )
    def test_pipeline_names_temperature_reference_period(self, test_config, temp_dir, period, text):
        """Test that the README and the metadata name the reference period of the config."""
        if period:
            test_config["data"]["temperature_reference_period"] = period
        config_path = temp_dir / "config.yaml"
        config_path.write_text(yaml.dump(test_config))
        pipeline = FlexDamagePipeline(config_path)
        summary = pipeline.run()

        readme = (temp_dir / "test__synthetic__README.md").read_text()
        metadata = json.loads(Path(summary["output_metadata_json"]).read_text())

        assert f"relative to the {text} climatology" in readme
        assert metadata["data"]["temperature_reference_period"] == (period or [1986, 2005])

    def test_pipeline_with_fixed_gamma(self, test_config, temp_dir):
        """Test that a fixed gamma is the gamma of every row and the fitted one is reported."""
        test_config["estimation"]["gamma"]["fixed"] = 0.5
        config_path = temp_dir / "config.yaml"
        config_path.write_text(yaml.dump(test_config))
        summary = FlexDamagePipeline(config_path).run()

        df = pd.read_csv(summary["output_csv"])
        global_results = json.loads(Path(summary["output_global_json"]).read_text())
        metadata = json.loads(Path(summary["output_metadata_json"]).read_text())
        readme = (temp_dir / "test__synthetic__README.md").read_text()

        assert (df["gamma"] == 0.5).all()
        assert (df.groupby("region").size() == summary["n_quantiles"]).all()
        assert global_results["gamma"] == 0.5
        assert global_results["gamma_se"] == 0.0
        assert global_results["gamma_fitted"]["gamma"] != 0.5
        assert metadata["estimation"]["gamma_fixed"] == 0.5
        assert "fixed by the config" in readme

    def test_pipeline_with_fixed_gamma_and_its_standard_error(self, test_config, temp_dir):
        """Test that a fixed gamma given a standard error has a row per quantile of the two."""
        test_config["estimation"]["gamma"].update(fixed=0.5, fixed_se=0.02)
        config_path = temp_dir / "config.yaml"
        config_path.write_text(yaml.dump(test_config))
        summary = FlexDamagePipeline(config_path).run()

        df = pd.read_csv(summary["output_csv"])
        global_results = json.loads(Path(summary["output_global_json"]).read_text())
        metadata = json.loads(Path(summary["output_metadata_json"]).read_text())
        readme = (temp_dir / "test__synthetic__README.md").read_text()

        quantiles = global_results["gamma_quantiles"]
        assert len(set(quantiles)) == 5 and quantiles[2] == 0.5
        for _, rows in df.groupby("region"):
            assert rows["gamma"].tolist() == pytest.approx(quantiles)
        assert global_results["gamma"] == 0.5
        assert global_results["gamma_se"] == 0.02
        assert global_results["gamma_fitted"]["gamma_se"] != 0.02
        assert metadata["estimation"]["gamma_fixed"] == 0.5
        assert metadata["estimation"]["gamma_fixed_se"] == 0.02
        assert "fixed by the config with SE 0.02 (fitted:" in readme

    def test_pipeline_global_results_keys(self, test_config, synthetic_data, temp_dir):
        """Test that the global results gain keys only when an option of the gamma step is set."""
        default_keys = [
            "gamma", "gamma_se", "gamma_se_iid", "gamma_se_hc1", "gamma_se_clustered",
            "r_squared", "n_obs", "n_fe_groups", "gamma_quantiles",
        ]
        config_path = temp_dir / "config.yaml"
        config_path.write_text(yaml.dump(test_config))
        summary = FlexDamagePipeline(config_path).run()

        assert list(json.loads(Path(summary["output_global_json"]).read_text())) == default_keys

        synthetic_data["temperature_other"] = synthetic_data["temperature_anomaly"] - 0.25
        synthetic_data.to_csv(test_config["data"]["source"], index=False)
        test_config["data"]["columns"]["comparison_temperature"] = "temperature_other"
        test_config["data"]["comparison_temperature_reference_period"] = [1986, 2005]
        config_path.write_text(yaml.dump(test_config))
        summary = FlexDamagePipeline(config_path).run()
        global_results = json.loads(Path(summary["output_global_json"]).read_text())

        assert list(global_results) == default_keys + ["gamma_comparison"]
        assert global_results["gamma_comparison"]["temperature_reference_period"] == [1986, 2005]

    def test_config_refuses_comparison_temperature_without_period(self, test_config, temp_dir):
        """Test that a comparison temperature column needs its reference period."""
        test_config["data"]["columns"]["comparison_temperature"] = "temperature_anomaly"
        config_path = temp_dir / "config.yaml"
        config_path.write_text(yaml.dump(test_config))

        with pytest.raises(ValueError, match="go together"):
            load_config(config_path)

        del test_config["data"]["columns"]["comparison_temperature"]
        test_config["data"]["comparison_temperature_reference_period"] = [1986, 2005]
        config_path.write_text(yaml.dump(test_config))

        with pytest.raises(ValueError, match="go together"):
            load_config(config_path)

    def test_config_refuses_log_without_sign_in_fixed_effect(self, test_config, temp_dir):
        """Test that the log of the outcome needs the sign in the fixed effect."""
        test_config["estimation"]["gamma"]["dependent"] = "log_abs"
        test_config["estimation"]["gamma"]["include_sign_in_fe"] = False
        config_path = temp_dir / "config.yaml"
        config_path.write_text(yaml.dump(test_config))

        with pytest.raises(ValueError, match="requires include_sign_in_fe"):
            load_config(config_path)

    def test_pipeline_with_unit_class(self, test_config, temp_dir):
        """Test that a unit class adds the band to the results and changes no parameter."""
        test_config["estimation"]["gamma"]["dependent"] = "log_abs"
        config_path = temp_dir / "config.yaml"
        config_path.write_text(yaml.dump(test_config))
        plain = pd.read_csv(FlexDamagePipeline(config_path).run()["output_csv"])

        test_config["estimation"]["gamma"]["bounds"] = {"class": "physical"}
        config_path.write_text(yaml.dump(test_config))
        summary = FlexDamagePipeline(config_path).run()
        df = pd.read_csv(summary["output_csv"])
        global_results = json.loads(Path(summary["output_global_json"]).read_text())
        metadata = json.loads(Path(summary["output_metadata_json"]).read_text())
        readme = (temp_dir / "test__synthetic__README.md").read_text()

        assert list(global_results)[-1] == "gamma_band"
        assert global_results["gamma_band"]["class"] == "physical"
        assert metadata["estimation"]["gamma_bounds_class"] == "physical"
        assert "**Unit class:** physical, gamma" in readme
        order = ["gamma", "region"]
        pd.testing.assert_frame_equal(
            df.sort_values(order).reset_index(drop=True),
            plain.sort_values(order).reset_index(drop=True),
        )

    def test_config_unit_class(self, test_config, temp_dir):
        """Test that a unit class needs the log of the outcome and survives a dump of the config."""
        test_config["estimation"]["gamma"]["bounds"] = {"class": "monetary"}
        config_path = temp_dir / "config.yaml"
        config_path.write_text(yaml.dump(test_config))

        with pytest.raises(ValueError, match="bounds.class requires dependent"):
            load_config(config_path)

        test_config["estimation"]["gamma"]["dependent"] = "log_abs"
        config_path.write_text(yaml.dump(test_config))
        config = RunConfig.model_validate(load_config(config_path).model_dump())

        assert config.estimation.gamma.bounds.unit_class == "monetary"

    def test_pipeline_with_unit_class_and_fixed_gamma(self, test_config, temp_dir):
        """Test that a fixed gamma outside its band is flagged in the results and the README."""
        test_config["estimation"]["gamma"].update(
            dependent="log_abs", fixed=0.5, bounds={"class": "physical"}
        )
        config_path = temp_dir / "config.yaml"
        config_path.write_text(yaml.dump(test_config))
        summary = FlexDamagePipeline(config_path).run()

        global_results = json.loads(Path(summary["output_global_json"]).read_text())
        readme = (temp_dir / "test__synthetic__README.md").read_text()

        assert global_results["gamma_band"] == {
            "class": "physical",
            "lower": None,
            "upper": 0.0,
            "flag_above": 3.0,
            "distance_se": None,
            "flag": True,
        }
        assert "**Unit class:** physical, gamma outside its expected range (flagged)" in readme

    def test_pipeline_without_layer_names_files_as_before(self, test_config_path, temp_dir):
        """Test that a config without a layer writes the file names and columns of 1.3.1."""
        summary = FlexDamagePipeline(test_config_path).run()

        df = pd.read_csv(summary["output_csv"])
        metadata = json.loads(Path(summary["output_metadata_json"]).read_text())

        assert Path(summary["output_csv"]).name == "test__synthetic__regional_parameters.csv"
        assert "layer" not in metadata["sector"]
        assert list(df.columns) == PARAMETER_COLUMNS
        assert metadata["output"]["quantile_column"] is False

    def test_pipeline_names_files_by_layer(self, test_config, temp_dir):
        """Test that two configs that differ by the layer alone write different files."""
        for layer in ["physical", "valued"]:
            test_config["sector"]["layer"] = layer
            config_path = temp_dir / f"config_{layer}.yaml"
            config_path.write_text(yaml.dump(test_config))
            summary = FlexDamagePipeline(config_path).run()

            metadata = json.loads(Path(summary["output_metadata_json"]).read_text())
            assert Path(summary["output_csv"]).name == (
                f"test__synthetic__{layer}__regional_parameters.csv"
            )
            assert metadata["sector"]["layer"] == layer

        for layer in ["physical", "valued"]:
            for filetype in ["regional_parameters.csv", "global_results.json", "README.md"]:
                assert (temp_dir / f"test__synthetic__{layer}__{filetype}").exists()

    def test_config_refuses_unknown_layer(self, test_config, temp_dir):
        """Test that a layer other than physical or valued is refused."""
        test_config["sector"]["layer"] = "monetary"
        config_path = temp_dir / "config.yaml"
        config_path.write_text(yaml.dump(test_config))

        with pytest.raises(ValueError, match="sector.layer"):
            load_config(config_path)

    def test_pipeline_writes_quantile_column(self, test_config, temp_dir):
        """Test that the quantile column has the probability of the gamma of every row."""
        test_config["output"]["quantile_column"] = True
        config_path = temp_dir / "config.yaml"
        config_path.write_text(yaml.dump(test_config))
        summary = FlexDamagePipeline(config_path).run()

        df = pd.read_csv(summary["output_csv"])
        global_results = json.loads(Path(summary["output_global_json"]).read_text())
        metadata = json.loads(Path(summary["output_metadata_json"]).read_text())
        readme = (temp_dir / "test__synthetic__README.md").read_text()

        assert list(df.columns) == PARAMETER_COLUMNS + ["quantile"]
        for _, rows in df.groupby("region"):
            assert rows["quantile"].tolist() == pytest.approx([0.05, 0.275, 0.5, 0.725, 0.95])
            assert rows["gamma"].tolist() == pytest.approx(global_results["gamma_quantiles"])
        assert metadata["output"]["quantile_column"] is True
        assert "| `quantile` | Probability of the gamma quantile of this row." in readme

    @pytest.mark.parametrize("quantile_column", [False, True])
    def test_pipeline_fixed_gamma_has_a_row_per_quantile(
        self, test_config, temp_dir, quantile_column
    ):
        """Test that a fixed gamma counts its quantiles and its rows can be told apart."""
        test_config["estimation"]["gamma"]["fixed"] = 0.5
        test_config["output"]["quantile_column"] = quantile_column
        config_path = temp_dir / "config.yaml"
        config_path.write_text(yaml.dump(test_config))
        summary = FlexDamagePipeline(config_path).run()

        df = pd.read_csv(summary["output_csv"])
        metadata = json.loads(Path(summary["output_metadata_json"]).read_text())
        readme = (temp_dir / "test__synthetic__README.md").read_text()

        assert (df["gamma"] == 0.5).all()
        assert (df.groupby("region").size() == 5).all()
        assert metadata["output_stats"]["n_gamma_quantiles"] == 5
        assert "- **Gamma quantiles:** 5" in readme
        if quantile_column:
            assert (df.groupby("region")["quantile"].nunique() == 5).all()

    def test_export_stops_on_missing_quantile_column(self, test_config, temp_dir):
        """Test that the export stops when the quantile column is asked for and missing."""
        test_config["output"]["quantile_column"] = True
        config_path = temp_dir / "config.yaml"
        config_path.write_text(yaml.dump(test_config))
        config = load_config(config_path)
        regional = pd.DataFrame([dict.fromkeys(PARAMETER_COLUMNS, 0.5)])
        global_results = {"gamma": 0.5, "gamma_se": 0.01, "r_squared": 0.9}

        with pytest.raises(ValueError, match="missing columns: \\['quantile'\\]"):
            export_parameters(regional, global_results, config)

    def test_pipeline_rows_are_sorted_by_region_and_quantile(self, test_config_path, temp_dir):
        """Test that the rows come by region and, inside a region, by gamma quantile."""
        summary = FlexDamagePipeline(test_config_path).run()

        df = pd.read_csv(summary["output_csv"])

        assert df["region"].tolist() == sorted(df["region"])
        for _, rows in df.groupby("region"):
            assert rows["gamma"].is_monotonic_increasing

    def test_pipeline_two_runs_write_rows_in_the_same_order(self, test_config_path, temp_dir):
        """Test that two runs of one config write their rows in the same order."""
        rows = []
        for _ in range(2):
            summary = FlexDamagePipeline(test_config_path).run()
            rows.append(pd.read_csv(summary["output_csv"], usecols=["region", "gamma"], dtype=str))

        assert rows[0].equals(rows[1])

    def test_pipeline_two_runs_write_the_same_bytes_on_one_thread(
        self, test_config_path, temp_dir
    ):
        """Test that two runs of one config write the same file with DuckDB on one thread."""
        # The order of the rows is tested above. On several threads the sums are added
        # in another order from run to run, which moves the last digits of the error terms
        files = []
        with mock.patch("os.cpu_count", return_value=1):
            for _ in range(2):
                summary = FlexDamagePipeline(test_config_path).run()
                files.append(Path(summary["output_csv"]).read_bytes())

        assert files[0] == files[1]

    @pytest.mark.parametrize(
        "job, expected",
        [
            ({}, 60.0),
            ({"SLURM_MEM_PER_NODE": "8192"}, 8.0),
            ({"SLURM_MEM_PER_NODE": "102400"}, 60.0),
            ({"SLURM_MEM_PER_CPU": "2048", "SLURM_CPUS_ON_NODE": "4"}, 8.0),
            ({"SLURM_MEM_PER_NODE": "unknown"}, 60.0),
        ],
    )
    def test_memory_limit_is_capped_by_the_slurm_job(self, monkeypatch, job, expected):
        """Test that the memory limit of the config is capped at the memory of the Slurm job."""
        for name in ("SLURM_MEM_PER_NODE", "SLURM_MEM_PER_CPU", "SLURM_CPUS_ON_NODE"):
            monkeypatch.delenv(name, raising=False)
        for name, value in job.items():
            monkeypatch.setenv(name, value)

        assert memory_limit_gb(60.0) == expected

    @pytest.mark.parametrize(
        "machine, allowed, task, expected",
        [
            (64, None, None, 64),
            (64, 16, None, 16),
            (64, 64, "8", 8),
            (64, 16, "32", 16),
            (4, 16, "8", 4),
            (64, None, "unknown", 64),
            (None, None, None, 1),
        ],
    )
    def test_cpus_are_those_given_to_the_process(
        self, monkeypatch, machine, allowed, task, expected
    ):
        """Test that the CPUs are the fewest of the machine, the process and the Slurm task."""
        monkeypatch.setattr("os.cpu_count", lambda: machine)
        if allowed is None:
            monkeypatch.delattr("os.sched_getaffinity", raising=False)
        else:
            monkeypatch.setattr(
                "os.sched_getaffinity", lambda pid: set(range(allowed)), raising=False
            )
        monkeypatch.delenv("SLURM_CPUS_PER_TASK", raising=False)
        if task is not None:
            monkeypatch.setenv("SLURM_CPUS_PER_TASK", task)

        assert available_cpus() == expected

    def test_pipeline_gives_duckdb_the_cpus_of_the_job(self, test_config_path, monkeypatch):
        """Test that the connection of the gamma step has the threads of the job."""
        monkeypatch.setenv("SLURM_CPUS_PER_TASK", "1")
        seen = []
        estimate_gamma = pipeline_module.estimate_gamma

        def record(con, config):
            seen.append(con.execute("SELECT current_setting('threads')").fetchone()[0])
            return estimate_gamma(con, config)

        monkeypatch.setattr(pipeline_module, "estimate_gamma", record)
        FlexDamagePipeline(test_config_path).run()

        assert seen == [1]

    def test_duckdb_gets_its_share_of_the_memory_limit(self, monkeypatch):
        """Test that a connection is given three quarters of the capped limit."""
        monkeypatch.setenv("SLURM_MEM_PER_NODE", "8192")
        con = duckdb.connect()
        try:
            share = limit_duckdb_memory(con, 60.0)
            reported = con.execute("SELECT current_setting('memory_limit')").fetchone()[0]
        finally:
            con.close()

        assert share == 6.0
        assert reported.startswith("5.5 GiB")

    def test_pipeline_limits_the_memory_of_the_gamma_step(self, test_config_path, monkeypatch):
        """Test that the connection of the gamma step has the limit of the job, not of the node."""
        monkeypatch.setenv("SLURM_MEM_PER_NODE", "8192")
        seen = []
        estimate_gamma = pipeline_module.estimate_gamma

        def record(con, config):
            seen.append(con.execute("SELECT current_setting('memory_limit')").fetchone()[0])
            return estimate_gamma(con, config)

        monkeypatch.setattr(pipeline_module, "estimate_gamma", record)
        FlexDamagePipeline(test_config_path).run()

        assert seen == ["5.5 GiB"]
