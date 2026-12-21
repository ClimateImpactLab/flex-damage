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


def describe_dataset(folder, dataset, sector, constraints=None):
    """Set the sector block, and the constraints, in the metadata file of a dataset."""
    path = folder / f"{dataset}__metadata.json"
    metadata = json.loads(path.read_text())
    metadata["sector"] = sector
    if constraints is not None:
        metadata["estimation"] = {"constraints": constraints}
    path.write_text(json.dumps(metadata))


def write_run(folder, preset, names=("mortality__allcause__physical",)):
    """Write a folder of datasets with a layer, all fitted with one constraint preset."""
    folder.mkdir()
    for name in names:
        write_dataset(folder, name)
        sector, subsector, layer = name.split("__")
        describe_dataset(folder, name, {"name": sector, "subsector": subsector, "layer": layer})
        path = folder / f"{name}__metadata.json"
        metadata = json.loads(path.read_text())
        if preset is not None:
            metadata["estimation"] = {"constraint_preset": preset}
        path.write_text(json.dumps(metadata))
    return folder


def add_quantile_column(folder, name, probabilities=(0.25, 0.5, 0.75, 0.25, 0.5, 0.75)):
    """Add the quantile column to the parameters file of a dataset, three rows per region."""
    path = folder / f"{name}__regional_parameters.csv"
    df = pd.read_csv(path)
    df["quantile"] = list(probabilities)
    df.to_csv(path, index=False)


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

    def test_layer_is_a_level_of_the_archive(self, uploader, temp_dir):
        """Test that datasets with a layer go under sector, layer, resolution and subsector."""
        results_dir = temp_dir / "results"
        results_dir.mkdir()
        for subsector, layer in [
            ("allcause", "physical"), ("allcause", "valued"), ("allcause_country", "valued")
        ]:
            name = f"mortality__{subsector}__{layer}"
            write_dataset(results_dir, name)
            sector = {"name": "mortality", "subsector": subsector, "layer": layer}
            describe_dataset(results_dir, name, sector)

        datasets = uploader.collect_datasets(results_dir)
        zip_path, _, manifest_json = uploader.build_zip(results_dir, "0.0.0", temp_dir, datasets)
        entries = json.loads(manifest_json)["datasets"]

        with zipfile.ZipFile(zip_path) as zf:
            names = zf.namelist()
        paths = [
            "mortality/physical/ir/allcause/",
            "mortality/valued/country/allcause/",
            "mortality/valued/ir/allcause/",
        ]
        assert sorted(entry["path"] for entry in entries) == paths
        assert sorted(entry["layer"] for entry in entries) == ["physical", "valued", "valued"]
        for path in paths:
            assert f"flexdamage-parameters-v0.0.0/{path}regional_parameters.csv" in names
        assert not [name for name in names if name.endswith(".gitkeep")]
        assert "|-- <layer>/" in uploader.generate_readme("0.0.0", datasets)
        assert "<layer>/<resolution>/<subsector>/" in uploader.generate_sector_readme(
            "mortality", datasets
        )

    def test_folder_without_layers_keeps_its_paths(self, uploader, temp_dir):
        """Test that datasets written without a layer are laid out as in 1.3.1."""
        results_dir = temp_dir / "results"
        results_dir.mkdir()
        write_dataset(results_dir, "mortality__allcause")
        write_dataset(results_dir, "mortality__allcause_country")
        describe_dataset(
            results_dir, "mortality__allcause_country",
            {"name": "mortality", "subsector": "allcause_country", "resolution": "country"},
        )

        datasets = uploader.collect_datasets(results_dir)
        zip_path, _, manifest_json = uploader.build_zip(results_dir, "0.0.0", temp_dir, datasets)
        entries = json.loads(manifest_json)["datasets"]
        readme = uploader.generate_readme("0.0.0", datasets)
        sector_readme = uploader.generate_sector_readme("mortality", datasets)

        with zipfile.ZipFile(zip_path) as zf:
            names = sorted(zf.namelist())
        base = "flexdamage-parameters-v0.0.0"
        files = ["global_results.json", "metadata.json", "regional_parameters.csv"]
        assert names == [
            f"{base}/README.md",
            f"{base}/agriculture/ir/.gitkeep",
            f"{base}/energy/ir/.gitkeep",
            f"{base}/labor/ir/.gitkeep",
            f"{base}/manifest.json",
            f"{base}/mortality/README.md",
            *[f"{base}/mortality/country/allcause/{name}" for name in files],
            *[f"{base}/mortality/ir/allcause/{name}" for name in files],
        ]
        assert [entry["path"] for entry in entries] == [
            "mortality/ir/allcause/",
            "mortality/country/allcause/",
        ]
        assert [entry["layer"] for entry in entries] == [None, None]
        assert "|-- agriculture/" in readme
        assert "with 12 columns" in readme
        assert "**Units:** deaths per 100,000 person-years" in sector_readme
        assert "- Positive values = excess deaths attributable to climate change" in sector_readme
        assert 'pd.read_csv("country/allcause/regional_parameters.csv")' in sector_readme

    def test_sector_texts_come_from_the_metadata(self, uploader, temp_dir):
        """Test that a sector the script does not list builds with the texts of its metadata."""
        results_dir = temp_dir / "results"
        results_dir.mkdir()
        write_dataset(results_dir, "coastal__total__valued")
        sector = {
            "name": "coastal",
            "subsector": "total",
            "layer": "valued",
            "units": "2019 USD per person",
            "units_description": "Change in coastal damages",
        }
        constraints = [{"parameter": "beta", "type": "min", "value": 0.0}]
        describe_dataset(results_dir, "coastal__total__valued", sector, constraints)

        datasets = uploader.collect_datasets(results_dir)
        sector_readme = uploader.generate_sector_readme("coastal", datasets)
        zip_path, _, _ = uploader.build_zip(results_dir, "0.0.0", temp_dir, datasets)

        assert "Change in coastal damages\n\n**Units:** 2019 USD per person" in sector_readme
        assert "## Constraint\n\nbeta >= 0\n" in sector_readme
        assert 'pd.read_csv("valued/ir/total/regional_parameters.csv")' in sector_readme
        with zipfile.ZipFile(zip_path) as zf:
            assert "flexdamage-parameters-v0.0.0/coastal/README.md" in zf.namelist()

    def test_sector_texts_that_differ_are_listed_by_dataset(self, uploader, temp_dir):
        """Test that the sector README names the unit of each dataset where the units differ."""
        units = {"physical": "deaths per person", "valued": "2019 USD per person"}
        for layer, unit in units.items():
            write_dataset(temp_dir, f"mortality__allcause__{layer}")
            sector = {"name": "mortality", "subsector": "allcause", "layer": layer, "units": unit}
            describe_dataset(temp_dir, f"mortality__allcause__{layer}", sector)

        datasets = uploader.collect_datasets(temp_dir)
        sector_readme = uploader.generate_sector_readme("mortality", datasets)

        assert (
            "**Units:**\n\n"
            "- `physical/ir/allcause/`: deaths per person\n"
            "- `valued/ir/allcause/`: 2019 USD per person\n"
        ) in sector_readme
        assert "Layers: `physical/`, `valued/`. Resolutions: `ir/`." in sector_readme
        assert "- Positive values = excess deaths attributable to climate change" in sector_readme

    def test_agriculture_value_is_in_the_archive(self, uploader, temp_dir):
        """Test that a dataset of agriculture valued is collected like any other."""
        write_dataset(temp_dir, "agriculture_value__combined_main_spec")

        datasets = uploader.collect_datasets(temp_dir)

        assert [d["sector"] for d in datasets] == ["agriculture_value"]

    def test_datasets_with_and_without_layer_are_refused(self, uploader, temp_dir):
        """Test that a dataset with a layer beside one without stops the build."""
        write_dataset(temp_dir, "mortality__allcause")
        write_dataset(temp_dir, "mortality__allcause__valued")
        describe_dataset(
            temp_dir, "mortality__allcause__valued",
            {"name": "mortality", "subsector": "allcause", "layer": "valued"},
        )

        message = "have a layer and others have none: mortality__allcause__regional_parameters.csv"
        with pytest.raises(ValueError, match=message):
            uploader.collect_datasets(temp_dir)

    def test_quantile_column_is_named_in_the_texts(self, uploader, temp_dir):
        """Test that datasets with the quantile column are described with 13 columns."""
        write_dataset(temp_dir, "mortality__allcause")
        add_quantile_column(temp_dir, "mortality__allcause")

        datasets = uploader.collect_datasets(temp_dir)
        readme = uploader.generate_readme("0.0.0", datasets)

        assert datasets[0]["n_quantiles"] == 3
        assert "with 13 columns" in readme
        assert "quantile is the probability of the\ngamma quantile of the row." in readme
        assert "# 13 columns" in uploader.generate_sector_readme("mortality", datasets)

    @pytest.mark.parametrize(
        "probabilities", [(0.25, 0.5, 0.5, 0.25, 0.5, 0.75), (0.1, 0.2, 0.3, 0.6, 0.7, 0.8)]
    )
    def test_quantile_column_with_a_missing_probability_is_refused(
        self, uploader, temp_dir, probabilities
    ):
        """Test that a region without a row for every probability stops the build."""
        write_dataset(temp_dir, "mortality__allcause")
        add_quantile_column(temp_dir, "mortality__allcause", probabilities)

        with pytest.raises(ValueError, match="does not have 3 quantiles for every region"):
            uploader.collect_datasets(temp_dir)

    def test_datasets_with_and_without_quantile_column_are_refused(self, uploader, temp_dir):
        """Test that a dataset with the quantile column beside one without stops the build."""
        write_dataset(temp_dir, "mortality__allcause")
        write_dataset(temp_dir, "mortality__allcause_country")
        add_quantile_column(temp_dir, "mortality__allcause_country")

        message = "others do not: mortality__allcause__regional_parameters.csv"
        with pytest.raises(ValueError, match=message):
            uploader.collect_datasets(temp_dir)

    def test_layer_is_read_from_the_file_name(self, uploader, temp_dir):
        """Test that datasets whose metadata has no sector block keep the layer of their name."""
        write_dataset(temp_dir, "mortality__allcause__physical")
        write_dataset(temp_dir, "mortality__allcause__valued")

        datasets = uploader.collect_datasets(temp_dir)

        assert [d["layer"] for d in datasets] == ["physical", "valued"]
        assert [uploader.dataset_dir(d) for d in datasets] == [
            "mortality/physical/ir/allcause",
            "mortality/valued/ir/allcause",
        ]

    def test_country_variants_are_folders_of_the_archive(self, uploader, temp_dir):
        """Test that the datasets by country on means and on draws go to folders of their own."""
        results_dir = temp_dir / "results"
        results_dir.mkdir()
        for subsector in ["allcause", "allcause_country_means", "allcause_country_draws"]:
            name = f"mortality__{subsector}__physical"
            write_dataset(results_dir, name)
            sector = {"name": "mortality", "subsector": subsector, "layer": "physical"}
            if subsector != "allcause":
                sector["resolution"] = "country"
            describe_dataset(results_dir, name, sector)

        datasets = uploader.collect_datasets(results_dir)
        zip_path, _, manifest_json = uploader.build_zip(results_dir, "0.0.0", temp_dir, datasets)
        entries = json.loads(manifest_json)["datasets"]
        readme = uploader.generate_readme("0.0.0", datasets)
        sector_readme = uploader.generate_sector_readme("mortality", datasets)

        with zipfile.ZipFile(zip_path) as zf:
            names = zf.namelist()
        paths = [
            "mortality/physical/country_draws/allcause/",
            "mortality/physical/country_means/allcause/",
            "mortality/physical/ir/allcause/",
        ]
        assert sorted(entry["path"] for entry in entries) == paths
        assert sorted(entry["resolution"] for entry in entries) == [
            "country_draws", "country_means", "ir"
        ]
        assert {entry["subsector"] for entry in entries} == {"allcause"}
        for path in paths:
            assert f"flexdamage-parameters-v0.0.0/{path}regional_parameters.csv" in names
        for text in (readme, sector_readme):
            assert "country_means/ holds the datasets by country fitted on the means" in " ".join(
                text.split()
            )
            assert "country_draws/ holds the datasets by country fitted on every draw" in " ".join(
                text.split()
            )
        assert 'pd.read_csv("physical/country_means/allcause/regional_parameters.csv")' in sector_readme

    def test_impact_region_datasets_on_draws_have_their_folder(self, uploader, temp_dir):
        """Test that a dataset by impact region on every draw goes to ir_draws, beside the one on means."""
        results_dir = temp_dir / "results"
        results_dir.mkdir()
        for subsector in ["wheat_combined", "wheat_combined_draws"]:
            name = f"agriculture__{subsector}__physical"
            write_dataset(results_dir, name)
            sector = {"name": "agriculture", "subsector": subsector, "layer": "physical"}
            describe_dataset(results_dir, name, sector)

        datasets = uploader.collect_datasets(results_dir)
        zip_path, _, manifest_json = uploader.build_zip(results_dir, "0.0.0", temp_dir, datasets)
        entries = json.loads(manifest_json)["datasets"]
        readme = uploader.generate_readme("0.0.0", datasets)
        sector_readme = uploader.generate_sector_readme("agriculture", datasets)

        with zipfile.ZipFile(zip_path) as zf:
            names = zf.namelist()
        paths = [
            "agriculture/physical/ir/wheat_combined/",
            "agriculture/physical/ir_draws/wheat_combined/",
        ]
        assert sorted(entry["path"] for entry in entries) == paths
        assert sorted(entry["resolution"] for entry in entries) == ["ir", "ir_draws"]
        assert {entry["subsector"] for entry in entries} == {"wheat_combined"}
        for path in paths:
            assert f"flexdamage-parameters-v0.0.0/{path}regional_parameters.csv" in names
        for text in (readme, sector_readme):
            assert "ir_draws/ holds the datasets by impact region fitted on every draw" in " ".join(
                text.split()
            )
            assert "country_means" not in text and "country_draws" not in text

    def test_dataset_on_draws_by_another_resolution_is_refused(self, uploader, temp_dir):
        """Test that a subsector ending in _draws whose metadata says country stops the build."""
        write_dataset(temp_dir, "labor__combined_draws__physical")
        sector = {
            "name": "labor", "subsector": "combined_draws", "layer": "physical", "resolution": "country"
        }
        describe_dataset(temp_dir, "labor__combined_draws__physical", sector)

        message = "labor__combined_draws__physical__regional_parameters.csv: .* differ in resolution"
        with pytest.raises(ValueError, match=message):
            uploader.collect_datasets(temp_dir)

    def test_texts_without_country_variants_do_not_name_them(self, uploader, temp_dir):
        """Test that the texts say nothing of the folders by country that the datasets do not have."""
        for subsector in ["allcause", "allcause_country"]:
            name = f"mortality__{subsector}__physical"
            write_dataset(temp_dir, name)
            sector = {"name": "mortality", "subsector": subsector, "layer": "physical"}
            describe_dataset(temp_dir, name, sector)

        datasets = uploader.collect_datasets(temp_dir)
        texts = uploader.generate_readme("0.0.0", datasets) + uploader.generate_sector_readme(
            "mortality", datasets
        )

        assert "country_means" not in texts and "country_draws" not in texts
        assert 'pd.read_csv("physical/country/allcause/regional_parameters.csv")' in texts

    def test_constrained_run_has_an_archive_of_its_own(self, uploader, temp_dir):
        """Test that the archive of a run names it, and the constrained run has its own file."""
        main_dir = write_run(temp_dir / "unconstrained", "none")
        second_dir = write_run(temp_dir / "constrained", "bounds")
        main = uploader.collect_datasets(main_dir)
        second = uploader.collect_datasets(second_dir)

        main_zip, _, main_manifest = uploader.build_zip(
            main_dir, "0.0.0", temp_dir, main, "unconstrained"
        )
        second_zip, _, second_manifest = uploader.build_zip(
            second_dir, "0.0.0", temp_dir, second, "constrained"
        )

        assert main_zip.name == "flexdamage-parameters-v0.0.0.zip"
        assert second_zip.name == "flexdamage-parameters-v0.0.0-constrained.zip"
        assert json.loads(main_manifest)["run"] == "unconstrained"
        assert json.loads(main_manifest)["constraint_preset"] == "none"
        assert json.loads(second_manifest)["run"] == "constrained"
        assert json.loads(second_manifest)["constraint_preset"] == "bounds"
        with zipfile.ZipFile(second_zip) as zf:
            names = zf.namelist()
            readme = zf.read("flexdamage-parameters-v0.0.0-constrained/README.md").decode()
        assert all(name.startswith("flexdamage-parameters-v0.0.0-constrained/") for name in names)
        assert "This archive holds the constrained run" in readme
        assert "flexdamage-parameters-v0.0.0.zip" in readme
        main_readme = uploader.generate_readme("0.0.0", main, "unconstrained")
        assert "This archive holds the main run" in main_readme
        assert "flexdamage-parameters-v0.0.0-constrained.zip" in main_readme
        description = uploader.build_zenodo_metadata("0.0.0", main_readme, main, two_runs=True)
        assert "two archives" in description["description"]

    def test_release_2_0_0_says_which_code_wrote_its_files(self, uploader):
        """Test that the texts of release 2.0.0 name the code and the environment of its files."""
        readme = " ".join(uploader.generate_readme("2.0.0", []).split())
        metadata = uploader.build_zenodo_metadata("2.0.0", readme, [])
        environment = "Python 3.11.12, pyfixest 0.50.1, duckdb 1.5.2, numpy 2.4.4 and pandas 3.0.2"

        for text in (readme, metadata["notes"]):
            assert "written by the code at commit 1c9eea4" in text
            assert "on every draw by the code at 366f12a" in text
            assert environment in text
            assert "rho is 0 in the regions whose outcome has no variation" in text

    def test_other_versions_have_no_note_on_their_files(self, uploader):
        """Test that a version without a note says nothing of the code that wrote its files."""
        readme = uploader.generate_readme("0.0.0", [])

        assert "written by the code" not in readme
        assert uploader.build_zenodo_metadata("0.0.0", readme, [])["notes"] == ""

    def test_archive_without_a_run_does_not_name_one(self, uploader, temp_dir):
        """Test that the texts and the manifest of a single archive say nothing of runs."""
        results_dir = write_run(temp_dir / "results", "none")
        datasets = uploader.collect_datasets(results_dir)

        zip_path, _, manifest_json = uploader.build_zip(results_dir, "0.0.0", temp_dir, datasets)
        readme = uploader.generate_readme("0.0.0", datasets)
        description = uploader.build_zenodo_metadata("0.0.0", readme, datasets)["description"]

        assert zip_path.name == "flexdamage-parameters-v0.0.0.zip"
        assert "run" not in json.loads(manifest_json)
        assert "This archive holds" not in readme and "two archives" not in description

    @pytest.mark.parametrize("preset", ["none", "rules", None])
    def test_run_takes_the_datasets_of_its_preset_alone(self, uploader, temp_dir, preset):
        """Test that a dataset fitted with another preset, or with none recorded, is refused."""
        results_dir = write_run(temp_dir / "results", preset)
        datasets = uploader.collect_datasets(results_dir)

        refused = "mortality__allcause__physical__regional_parameters.csv"
        with pytest.raises(ValueError, match=refused):
            uploader.check_run(datasets, "constrained")
        if preset == "none":
            uploader.check_run(datasets, "unconstrained")

    def test_two_runs_must_hold_the_same_datasets(self, uploader, temp_dir):
        """Test that a dataset in one run alone is refused, by its folder in the archive."""
        names = ("mortality__allcause__physical", "mortality__allcause__valued")
        main = uploader.collect_datasets(write_run(temp_dir / "unconstrained", "none", names))
        second = uploader.collect_datasets(write_run(temp_dir / "constrained", "bounds", names[:1]))

        with pytest.raises(ValueError, match="mortality/valued/ir/allcause"):
            uploader.check_same_datasets(main, second)
        uploader.check_same_datasets(main, main)

    def test_build_with_a_constrained_folder_writes_two_archives(
        self, uploader, temp_dir, monkeypatch
    ):
        """Test that the build of two folders writes the main archive and the constrained one."""
        main_dir = write_run(temp_dir / "unconstrained", "none")
        second_dir = write_run(temp_dir / "constrained", "bounds")
        output_dir = temp_dir / "release"
        monkeypatch.setattr(uploader, "_load_env", lambda: None)
        monkeypatch.setattr(uploader, "IR_SHAPEFILE", temp_dir / "missing.shp")
        monkeypatch.setattr(sys, "argv", [
            "zenodo_upload.py", "--build", "--version", "0.0.0", "--input-dir", str(main_dir),
            "--constrained-dir", str(second_dir), "--output-dir", str(output_dir),
        ])

        uploader.main()

        assert (output_dir / "flexdamage-parameters-v0.0.0.zip").exists()
        assert (output_dir / "flexdamage-parameters-v0.0.0-constrained.zip").exists()
        assert "This archive holds the main run" in (output_dir / "README.md").read_text()
        assert json.loads((output_dir / "manifest.json").read_text())["run"] == "unconstrained"

    def test_build_refuses_runs_in_the_wrong_folders(self, uploader, temp_dir, monkeypatch):
        """Test that the build stops when the two folders are given the other way round."""
        main_dir = write_run(temp_dir / "unconstrained", "none")
        second_dir = write_run(temp_dir / "constrained", "bounds")
        monkeypatch.setattr(uploader, "_load_env", lambda: None)
        monkeypatch.setattr(sys, "argv", [
            "zenodo_upload.py", "--build", "--version", "0.0.0", "--input-dir", str(second_dir),
            "--constrained-dir", str(main_dir), "--output-dir", str(temp_dir / "release"),
        ])

        with pytest.raises(SystemExit):
            uploader.main()
        assert not list((temp_dir / "release").glob("*.zip"))

    def test_resolution_is_read_from_the_metadata(self, uploader, temp_dir):
        """Test that a subsector without a suffix takes the resolution of its metadata."""
        write_dataset(temp_dir, "labor__combined__physical")
        sector = {
            "name": "labor", "subsector": "combined", "layer": "physical", "resolution": "country"
        }
        describe_dataset(temp_dir, "labor__combined__physical", sector)

        datasets = uploader.collect_datasets(temp_dir)

        assert uploader.dataset_dir(datasets[0]) == "labor/physical/country/combined"

    @pytest.mark.parametrize(
        "sector, differ",
        [
            ({"name": "energy", "subsector": "total"}, "subsector"),
            ({"name": "power", "subsector": "total_country"}, "name"),
            ({"name": "energy", "subsector": "total_country", "layer": "valued"}, "layer"),
            ({"name": "energy", "subsector": "total_country", "resolution": "ir"}, "resolution"),
        ],
    )
    def test_metadata_of_another_dataset_is_refused(self, uploader, temp_dir, sector, differ):
        """Test that a dataset whose name and metadata disagree stops the build."""
        write_dataset(temp_dir, "energy__total_country")
        describe_dataset(temp_dir, "energy__total_country", sector)

        message = f"energy__total_country__regional_parameters.csv: .* differ in {differ}"
        with pytest.raises(ValueError, match=message):
            uploader.collect_datasets(temp_dir)

    def test_two_files_of_one_archive_folder_are_refused(self, uploader, temp_dir):
        """Test that two datasets that would share a folder of the archive stop the build."""
        write_dataset(temp_dir, "labor__combined")
        write_dataset(temp_dir, "labor__combined_country")
        describe_dataset(
            temp_dir, "labor__combined",
            {"name": "labor", "subsector": "combined", "resolution": "country"},
        )

        with pytest.raises(ValueError, match="are the same dataset in the archive"):
            uploader.collect_datasets(temp_dir)

    @pytest.mark.parametrize(
        "constraints, text",
        [
            (None, "See metadata.json"),
            ([], "none"),
            ([{"parameter": "beta", "type": "max", "value": 0.0}], "beta <= 0"),
            ([{"id": "rising", "type": "monotone", "direction": "increasing"}], "rising: monotone"),
            (
                [
                    {"parameter": "alpha", "type": "min", "value": -1.5},
                    {"parameter": "beta", "type": "bounds", "value": None},
                ],
                "alpha >= -1.5, beta: bounds",
            ),
        ],
    )
    def test_constraints_are_written_as_text(self, uploader, constraints, text):
        """Test that the constraints of the metadata are written as text."""
        assert uploader.constraint_text(constraints) == text
