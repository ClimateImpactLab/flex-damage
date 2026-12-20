"""
Tests for the configs under configs/.
"""

from pathlib import Path

import pytest
import yaml

from flexdamage import load_config
from flexdamage.build.draws import build_ir_draws, draws_tasks

from conftest import STORE_YEARS

CONFIGS_DIR = Path(__file__).parent.parent / "configs"
# The folders a release config names: the workflow sets them under the place of the release
OUTPUT_FOLDERS = {"results_dir": "results", "parameters_dir": "parameters"}

ALL_CONFIGS = sorted(CONFIGS_DIR.rglob("*.yaml"))
# The configs of the release are those that set a layer
RELEASE_CONFIGS = [
    path for path in ALL_CONFIGS
    if (yaml.safe_load(path.read_text()).get("sector") or {}).get("layer")
]


def config_id(path):
    return str(path.relative_to(CONFIGS_DIR))


def on_draws(config):
    """True for a dataset fitted on every draw, by country or by impact region."""
    return config.sector.subsector.endswith("_draws")


def input_folder(config):
    """The folder of the input of a dataset, under its sector and its layer."""
    subsector = config.sector.subsector
    if subsector.endswith("_country_draws"):
        return "country_draws"
    if subsector.endswith("_draws"):
        return "ir_draws"
    return config.sector.resolution or "ir"


def country_pairs():
    """The configs by country fitted on every draw, each with the config of the same dataset on means."""
    by_name = {load_config(path).output_filename_base: path for path in RELEASE_CONFIGS}
    return [
        (path, by_name.get(name.replace("_country_draws", "_country_means")))
        for name, path in sorted(by_name.items()) if "_country_draws" in name
    ]


def region_pairs():
    """The configs by impact region fitted on every draw, each with the config of the same dataset on means."""
    by_name = {load_config(path).output_filename_base: path for path in RELEASE_CONFIGS}
    return [
        (path, by_name.get(name.replace("_draws__", "__")))
        for name, path in sorted(by_name.items())
        if "_draws__" in name and "_country_draws" not in name
    ]


class TestConfigs:
    """Tests that every config loads and that the configs of the release are complete."""

    @pytest.mark.parametrize("path", ALL_CONFIGS, ids=config_id)
    def test_config_loads(self, path):
        """Test that the config is valid."""
        load_config(path)

    def test_release_has_configs(self):
        """Test that the release has configs, each writing its own files."""
        names = [load_config(path).output_filename_base for path in RELEASE_CONFIGS]

        assert len(names) >= 40
        assert len(set(names)) == len(names)

    @pytest.mark.parametrize("path", RELEASE_CONFIGS, ids=config_id)
    def test_release_config_names_its_input(self, path):
        """Test that the config names its input under the inputs folder, by layer and resolution."""
        config = load_config(path)
        sector = config.sector

        folder = f"{sector.name}/{sector.layer}/{input_folder(config)}/"
        assert config.data.source.startswith(folder)
        assert {key: getattr(config.output, key) for key in OUTPUT_FOLDERS} == OUTPUT_FOLDERS

    @pytest.mark.parametrize("path", RELEASE_CONFIGS, ids=config_id)
    def test_release_config_keeps_its_bound_without_applying_it(self, path):
        """Test that the config fits without constraint and lists the bound of 1.3.1 on beta."""
        config = load_config(path)
        kind = "min" if config.sector.name in ("mortality", "energy") else "max"
        kept = [(c.parameter, c.type, c.value) for c in config.estimation.constraints.bounds]

        assert config.estimation.constraint_preset == "none"
        assert config.estimation.constraint_bounds == []
        assert kept == [("beta", kind, 0)]

    @pytest.mark.parametrize("path", RELEASE_CONFIGS, ids=config_id)
    def test_release_config_sets_period_and_collapse(self, path):
        """Test that the config states its temperature reference period and collapse_mc itself."""
        data = yaml.safe_load(path.read_text())["data"]

        assert data["temperature_reference_period"] == [2001, 2010]
        assert isinstance(data["collapse_mc"], bool)

    @pytest.mark.parametrize("path", RELEASE_CONFIGS, ids=config_id)
    def test_release_config_fits_gamma_on_the_log(self, path):
        """Test that gamma is fitted on the log of the outcome with the class of the layer."""
        config = load_config(path)
        sector = config.sector
        expected = "monetary" if sector.layer == "valued" else "physical"
        if sector.name == "energy" and sector.layer == "physical":
            expected = "open"

        assert config.estimation.gamma.dependent == "log_abs"
        assert config.estimation.gamma.bounds.unit_class == expected
        assert config.output.quantile_column is True

    @pytest.mark.parametrize("path", RELEASE_CONFIGS, ids=config_id)
    def test_release_config_fixes_gamma_for_labor_by_risk_and_on_draws(self, path):
        """Test that gamma is fixed for labor by risk group, at 0 or 1 by layer, and for the fits on draws."""
        config = load_config(path)
        sector = config.sector
        by_risk = sector.name == "labor" and sector.subsector.startswith(("high_risk", "low_risk"))
        fixed = config.estimation.gamma.fixed

        if by_risk:
            assert fixed == (1.0 if sector.layer == "valued" else 0.0)
        else:
            assert (fixed is not None) == on_draws(config)

    @pytest.mark.parametrize("path", RELEASE_CONFIGS, ids=config_id)
    def test_release_config_clusters_agriculture_valued(self, path):
        """Test that agriculture valued alone clusters its standard error by a column."""
        config = load_config(path)
        valued_agriculture = config.sector.name == "agriculture_value"

        assert (config.data.columns.cluster is not None) == valued_agriculture

    def test_country_datasets_come_on_means_and_on_draws(self):
        """Test that every dataset by country has a config on means and one on every draw."""
        names = [load_config(path).output_filename_base for path in RELEASE_CONFIGS]
        by_country = [name for name in names if "_country" in name]
        pairs = country_pairs()

        assert len(pairs) == 23 and all(means is not None for _, means in pairs)
        assert len(by_country) == 2 * len(pairs)

    @pytest.mark.parametrize("draws_path, means_path", country_pairs(), ids=lambda p: config_id(p))
    def test_draws_config_differs_from_means_config_in_the_rows_alone(self, draws_path, means_path):
        """Test that a config on draws is its config on means with a row per draw and a fixed gamma."""
        draws, means = load_config(draws_path), load_config(means_path)
        columns, mean_columns = draws.data.columns, means.data.columns

        assert draws.data.collapse_mc is False and means.data.collapse_mc is True
        assert columns.y == mean_columns.y.replace("_model_weighted", "")
        assert columns.temperature == mean_columns.temperature.replace("_model_weighted", "")
        assert columns.scenario_columns == mean_columns.scenario_columns
        assert columns.cluster == mean_columns.cluster
        assert draws.sector.model_dump(exclude={"subsector"}) == means.sector.model_dump(exclude={"subsector"})
        assert draws.estimation.constraints == means.estimation.constraints
        assert draws.estimation.regional == means.estimation.regional
        assert draws.estimation.gamma.model_dump(exclude={"fixed"}) == means.estimation.gamma.model_dump(
            exclude={"fixed"}
        )

    def test_region_datasets_on_draws_have_their_dataset_on_means(self):
        """Test that every dataset by impact region on every draw has its config on means."""
        pairs = region_pairs()

        assert pairs and all(means is not None for _, means in pairs)

    @pytest.mark.parametrize("draws_path, means_path", region_pairs(), ids=lambda p: config_id(p))
    def test_region_draws_config_reads_the_leaves_with_the_settings_of_its_means_config(
        self, draws_path, means_path
    ):
        """Test that a config by impact region on draws is its config on means, read from a draws folder."""
        draws, means = load_config(draws_path), load_config(means_path)
        columns, mean_columns = draws.data.columns, means.data.columns
        gamma, mean_gamma = draws.estimation.gamma, means.estimation.gamma
        apart = {"fixed", "backend"}

        assert draws.data.format == "draws" and draws.data.collapse_mc is False
        assert gamma.backend == "sums" and gamma.fixed is not None
        assert mean_gamma.fixed is None or gamma.fixed == mean_gamma.fixed
        assert columns.y == mean_columns.y
        assert columns.temperature == mean_columns.temperature
        assert columns.scenario_columns == mean_columns.scenario_columns
        assert columns.cluster == mean_columns.cluster
        assert draws.sector.model_dump(exclude={"subsector"}) == means.sector.model_dump(exclude={"subsector"})
        assert draws.estimation.constraints == means.estimation.constraints
        assert draws.estimation.regional == means.estimation.regional
        assert gamma.model_dump(exclude=apart) == mean_gamma.model_dump(exclude=apart)

    @pytest.mark.parametrize("layer", ["physical", "valued"])
    def test_labor_configs_on_draws_fit_the_folder_of_the_builder(self, projection_store, temp_dir, layer):
        """Test that the labor configs by impact region on draws name columns the draws folder has."""
        store = projection_store
        build_ir_draws(
            "labor", layer, store["store"], store["climate"], store["econ"], store["weights"],
            temp_dir / "draws", years=STORE_YEARS,
        )
        found = [yaml.safe_load(path.read_text()) for path, _ in region_pairs()]
        found = [raw for raw in found if raw["sector"]["name"] == "labor" and raw["sector"]["layer"] == layer]

        assert len(found) == 3
        for raw in found:
            raw["data"]["source"] = str(temp_dir / "draws")
            path = temp_dir / "labor.yaml"
            path.write_text(yaml.dump(raw))
            tasks = draws_tasks(load_config(path))
            assert len(tasks) == 6 and tasks[0].outcome == raw["data"]["columns"]["y"]

    def test_mortality_is_per_person(self):
        """Test that the physical mortality configs give their unit per person."""
        paths = [p for p in RELEASE_CONFIGS if p.parent.name == "mortality"]
        units = {
            load_config(p).sector.units for p in paths if load_config(p).sector.layer == "physical"
        }

        assert units == {"deaths per person per year"}
