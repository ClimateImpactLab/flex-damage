"""
Tests for full pipeline integration.
"""

import json
from pathlib import Path

import duckdb
import pandas as pd
import pytest
import yaml

from flexdamage import FlexDamagePipeline, load_config
from flexdamage.export.parameters import PARAMETER_COLUMNS, export_parameters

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
            },
            "income_is_log": False,
            "collapse_mc": None,
            "temperature_reference_period": [1986, 2005],
        }
        assert metadata["estimation"]["trim_percentile"] == 0.0
        assert metadata["estimation"]["include_sign_in_fe"] is False
        assert metadata["estimation"]["gamma_backend"] == "pyfixest"
        assert metadata["estimation"]["ridge_lambda"] == 1e-6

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
