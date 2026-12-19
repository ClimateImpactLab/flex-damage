"""
Tests for the Zenodo archive built by scripts/zenodo_upload.py.
"""

import importlib.util
import json
import os
import sys
import zipfile
from pathlib import Path

import pandas as pd
import pytest

from flexdamage.export.parameters import PARAMETER_COLUMNS

SCRIPT = Path(__file__).parent.parent / "scripts" / "zenodo_upload.py"


@pytest.fixture(scope="module")
def uploader():
    """Import the upload script as a module."""
    spec = importlib.util.spec_from_file_location("zenodo_upload", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    # The script puts src/ on the path, undo it so the other tests are not affected
    path = list(sys.path)
    try:
        spec.loader.exec_module(module)
    finally:
        sys.path[:] = path
    return module


def write_dataset(folder, name):
    """Write the result files of a small dataset: two regions, three quantiles."""
    quantiles = [0.1, 0.2, 0.3]
    rows = [
        {**dict.fromkeys(PARAMETER_COLUMNS, 0.5), "region": region, "gamma": gamma}
        for region in ["REG_A", "REG_B"]
        for gamma in quantiles
    ]
    pd.DataFrame(rows)[PARAMETER_COLUMNS].to_csv(
        folder / f"{name}__regional_parameters.csv", index=False
    )
    global_results = {
        "gamma": 0.2,
        "gamma_se": 0.05,
        "r_squared": 0.9,
        "n_obs": 100,
        "gamma_quantiles": quantiles,
    }
    (folder / f"{name}__global_results.json").write_text(json.dumps(global_results))
    # The region count here is wrong on purpose, the manifest must count the CSV
    metadata = {"flexdamage_version": "0.9.0", "output_stats": {"n_regions": 99}}
    (folder / f"{name}__metadata.json").write_text(json.dumps(metadata))


def set_reference_period(folder, name, period):
    """Set the temperature reference period in the metadata file of a dataset."""
    path = folder / f"{name}__metadata.json"
    metadata = json.loads(path.read_text())
    metadata["data"] = {"temperature_reference_period": period}
    path.write_text(json.dumps(metadata))


def edit_global_results(folder, name, **changes):
    """Change keys of the global results file of a dataset."""
    path = folder / f"{name}__global_results.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), **changes}))


class TestArchive:
    """Tests for the datasets, the manifest and the texts of the archive."""

    def test_manifest_counts_regions_and_quantiles(self, uploader, temp_dir):
        """Test that the manifest has the regions and quantiles of each CSV."""
        write_dataset(temp_dir, "mortality__allcause")
        write_dataset(temp_dir, "mortality__allcause_country")

        datasets = uploader.collect_datasets(temp_dir)
        manifest = uploader.generate_manifest("0.0.0", datasets, [])

        assert [d["resolution"] for d in manifest["datasets"]] == ["ir", "country"]
        for entry in manifest["datasets"]:
            assert entry["n_regions"] == 2
            assert entry["n_quantiles"] == 3

    def test_manifest_has_versions(self, uploader, temp_dir, monkeypatch):
        """Test that the manifest has the version of the package and of each dataset."""
        monkeypatch.setattr(uploader, "__version__", "9.9.9")
        write_dataset(temp_dir, "mortality__allcause")

        datasets = uploader.collect_datasets(temp_dir)
        manifest = uploader.generate_manifest("0.0.0", datasets, [])

        assert manifest["flexdamage_version"] == "9.9.9"
        assert manifest["datasets"][0]["flexdamage_version"] == "0.9.0"

    def test_dataset_without_global_results_is_refused(self, uploader, temp_dir):
        """Test that a dataset with no global results file stops the build."""
        write_dataset(temp_dir, "mortality__allcause")
        (temp_dir / "mortality__allcause__global_results.json").unlink()

        with pytest.raises(ValueError, match="No global results file"):
            uploader.collect_datasets(temp_dir)

    @pytest.mark.parametrize("changes", [{"gamma": None}, {"gamma_quantiles": []}])
    def test_dataset_with_short_global_results_is_refused(self, uploader, temp_dir, changes):
        """Test that global results with no gamma or no quantiles stop the build."""
        write_dataset(temp_dir, "mortality__allcause")
        edit_global_results(temp_dir, "mortality__allcause", **changes)

        with pytest.raises(ValueError, match="mortality__allcause__global_results.json"):
            uploader.collect_datasets(temp_dir)

    def test_dataset_missing_a_quantile_is_refused(self, uploader, temp_dir):
        """Test that a CSV where a region lacks a quantile stops the build."""
        write_dataset(temp_dir, "mortality__allcause")
        csv_path = temp_dir / "mortality__allcause__regional_parameters.csv"
        pd.read_csv(csv_path).iloc[:-1].to_csv(csv_path, index=False)

        with pytest.raises(ValueError, match="3 rows for every region"):
            uploader.collect_datasets(temp_dir)

    def test_dataset_without_gamma_column_is_named(self, uploader, temp_dir):
        """Test that a CSV with no gamma column stops the build with its name."""
        write_dataset(temp_dir, "mortality__allcause")
        csv_path = temp_dir / "mortality__allcause__regional_parameters.csv"
        pd.read_csv(csv_path).drop(columns="gamma").to_csv(csv_path, index=False)

        with pytest.raises(ValueError, match="mortality__allcause__regional_parameters.csv"):
            uploader.collect_datasets(temp_dir)

    def test_datasets_of_different_versions_are_refused(self, uploader, temp_dir):
        """Test that datasets written by different versions stop the build."""
        write_dataset(temp_dir, "mortality__allcause")
        write_dataset(temp_dir, "mortality__allcause_country")
        metadata_path = temp_dir / "mortality__allcause_country__metadata.json"
        metadata_path.write_text(json.dumps({"flexdamage_version": "0.8.0"}))

        with pytest.raises(ValueError, match="different versions: 0.8.0, 0.9.0"):
            uploader.collect_datasets(temp_dir)

    def test_archive_has_the_files_of_each_dataset(self, uploader, temp_dir, monkeypatch):
        """Test that the ZIP has the three files of a dataset and the manifest."""
        monkeypatch.setattr(uploader, "IR_SHAPEFILE", temp_dir / "missing.shp")
        results_dir = temp_dir / "results"
        results_dir.mkdir()
        write_dataset(results_dir, "mortality__allcause")

        datasets = uploader.collect_datasets(results_dir)
        zip_path, _, manifest_json = uploader.build_zip(results_dir, "0.0.0", temp_dir, datasets)

        with zipfile.ZipFile(zip_path) as zf:
            names = zf.namelist()
        base = "flexdamage-parameters-v0.0.0/mortality/ir/allcause"
        for filename in ["regional_parameters.csv", "global_results.json", "metadata.json"]:
            assert f"{base}/{filename}" in names
        assert json.loads(manifest_json)["datasets"][0]["n_regions"] == 2

    @pytest.mark.parametrize(
        "newer", [None, "regional_parameters.csv", "global_results.json", "metadata.json"]
    )
    def test_existing_zip_is_reused_unless_an_input_is_newer(self, uploader, temp_dir, newer):
        """Test that a ZIP is reused only while it is newer than the three files of a dataset."""
        write_dataset(temp_dir, "mortality__allcause")
        datasets = uploader.collect_datasets(temp_dir)
        zip_path = temp_dir / "archive.zip"
        zip_path.write_bytes(b"")
        zip_time = zip_path.stat().st_mtime
        for path in temp_dir.glob("mortality__allcause__*"):
            os.utime(path, (zip_time - 10, zip_time - 10))
        if newer:
            os.utime(temp_dir / f"mortality__allcause__{newer}", (zip_time + 10, zip_time + 10))

        assert uploader.zip_is_fresh(zip_path, datasets) == (newer is None)

    def test_record_text_names_both_resolutions(self, uploader):
        """Test that the README and the record description name both resolutions."""
        readme = uploader.generate_readme("0.0.0", [])
        description = uploader.build_zenodo_metadata("0.0.0", readme, [])["description"]

        assert "impact region and country resolution" in " ".join(readme.split())
        assert "impact region and country resolution" in description

    @pytest.mark.parametrize("period, years", [(None, (1986, 2005)), ([2001, 2010], (2001, 2010))])
    def test_texts_name_temperature_reference_period(self, uploader, temp_dir, period, years):
        """Test that the archive texts name the temperature reference period of the datasets."""
        write_dataset(temp_dir, "mortality__allcause")
        if period:
            set_reference_period(temp_dir, "mortality__allcause", period)

        datasets = uploader.collect_datasets(temp_dir)
        readme = uploader.generate_readme("0.0.0", datasets)
        sector_readme = uploader.generate_sector_readme("mortality", datasets)
        description = uploader.build_zenodo_metadata("0.0.0", readme, datasets)["description"]

        start, end = years
        assert f"relative to the {start} to {end} climatology" in readme
        assert f"degrees Celsius vs {start}-{end} climatology" in sector_readme
        assert f"relative to the {start} to {end} climatology" in description

    def test_dataset_without_reference_period_is_1986_to_2005(self, uploader, temp_dir):
        """Test that a dataset without the period is accepted beside one that says 1986 to 2005."""
        write_dataset(temp_dir, "mortality__allcause")
        write_dataset(temp_dir, "mortality__allcause_country")
        set_reference_period(temp_dir, "mortality__allcause_country", [1986, 2005])

        datasets = uploader.collect_datasets(temp_dir)

        assert uploader.reference_period(datasets) == (1986, 2005)

    def test_datasets_of_different_reference_periods_are_refused(self, uploader, temp_dir):
        """Test that datasets with different temperature reference periods stop the build."""
        write_dataset(temp_dir, "mortality__allcause")
        write_dataset(temp_dir, "mortality__allcause_country")
        set_reference_period(temp_dir, "mortality__allcause_country", [2001, 2010])

        with pytest.raises(ValueError, match="different temperature reference periods"):
            uploader.collect_datasets(temp_dir)
