"""
Tests for the configs under configs/.
"""

from pathlib import Path

import pytest
import yaml

from flexdamage import load_config

CONFIGS_DIR = Path(__file__).parent.parent / "configs"
INPUTS = "/project/cil/gcp/flex_damage_funcs/v2.0.0/inputs"
PARAMETERS = "/project/cil/gcp/flex_damage_funcs/v2.0.0/parameters/unconstrained"

ALL_CONFIGS = sorted(CONFIGS_DIR.rglob("*.yaml"))
# The configs of the release are those that set a layer
RELEASE_CONFIGS = [
    path for path in ALL_CONFIGS
    if (yaml.safe_load(path.read_text()).get("sector") or {}).get("layer")
]


def config_id(path):
    return str(path.relative_to(CONFIGS_DIR))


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
        """Test that the config reads its input from the folder of its layer and resolution."""
        config = load_config(path)
        sector = config.sector
        resolution = sector.resolution or "ir"

        folder = f"{INPUTS}/{sector.name}/{sector.layer}/{resolution}/"
        assert config.data.source.startswith(folder)
        assert config.output.parameters_dir == PARAMETERS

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
    def test_release_config_fixes_gamma_only_for_labor_by_risk(self, path):
        """Test that gamma is fixed for labor by risk group alone, at 0 or 1 by layer."""
        config = load_config(path)
        sector = config.sector
        by_risk = sector.name == "labor" and sector.subsector.startswith(("high_risk", "low_risk"))

        expected = None
        if by_risk:
            expected = 1.0 if sector.layer == "valued" else 0.0
        assert config.estimation.gamma.fixed == expected

    @pytest.mark.parametrize("path", RELEASE_CONFIGS, ids=config_id)
    def test_release_config_clusters_agriculture_valued(self, path):
        """Test that agriculture valued alone clusters its standard error by a column."""
        config = load_config(path)
        valued_agriculture = config.sector.name == "agriculture_value"

        assert (config.data.columns.cluster is not None) == valued_agriculture

    def test_mortality_is_per_person(self):
        """Test that the physical mortality configs give their unit per person."""
        paths = [p for p in RELEASE_CONFIGS if p.parent.name == "mortality"]
        units = {
            load_config(p).sector.units for p in paths if load_config(p).sector.layer == "physical"
        }

        assert units == {"deaths per person per year"}
