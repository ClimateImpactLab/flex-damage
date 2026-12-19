"""
Tests for the constraints of the regional fit.
"""

import json
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
import pytest
import yaml

from flexdamage import FlexDamagePipeline, load_config
from flexdamage.build.standardize import load_standardized, standardize
from flexdamage.config import ConstraintRule, RegionGroups
from flexdamage.estimation.constraints import (
    fit_under_rules,
    load_region_groups,
    rule_rows,
    solve_rows,
)
from flexdamage.estimation.regional import fit_regional_polynomials

from conftest import TRUE_GAMMA

COLUMNS = ["alpha", "beta", "sigma11", "sigma12", "sigma22", "rsqr1"]


def write_config(test_config, temp_dir, constraints, name="config.yaml"):
    """Write the test config with the given constraints and return its path."""
    test_config["estimation"]["constraints"] = constraints
    path = temp_dir / name
    path.write_text(yaml.dump(test_config))
    return path


def fit(test_config, temp_dir, constraints):
    """Fit the regions of the test data under the given constraints, sorted by region."""
    config = load_config(write_config(test_config, temp_dir, constraints))
    std_path = standardize(config, temp_dir / "std.parquet")
    con = duckdb.connect()
    try:
        load_standardized(con, std_path)
        result = fit_regional_polynomials(con, TRUE_GAMMA, config)
    finally:
        con.close()
    return result.sort_values("region", ignore_index=True)


def least_squares(temp_dir):
    """Fit y_norm = intercept + alpha*T + beta*T^2 by region with numpy."""
    data = pd.read_parquet(temp_dir / "std.parquet")
    data = data[np.isfinite(data["y"]) & np.isfinite(data["T"]) & np.isfinite(data["log_income"])]
    rows = []
    for region, group in data.groupby("region"):
        X = np.column_stack([np.ones(len(group)), group["T"], group["T"] ** 2])
        y = group["y"] * np.exp(-TRUE_GAMMA * group["log_income"])
        coef = np.linalg.lstsq(X, y, rcond=None)[0]
        rows.append({"region": region, "alpha": coef[1], "beta": coef[2]})
    return pd.DataFrame(rows).sort_values("region", ignore_index=True)


class TestConstraintConfig:
    """Tests for the forms of estimation.constraints."""

    def test_list_form_is_the_published_preset(self, test_config, temp_dir):
        """Test that a list of bounds loads as before and counts as the published preset."""
        bounds = [{"parameter": "beta", "type": "max", "value": 0}]
        config = load_config(write_config(test_config, temp_dir, bounds))

        assert config.estimation.constraint_preset == "published"
        assert [c.type for c in config.estimation.constraint_bounds] == ["max"]

    @pytest.mark.parametrize(
        "constraints, n_bounds, n_rules",
        [
            ({"preset": "none"}, 0, 0),
            (
                {
                    "preset": "published",
                    "bounds": [{"parameter": "beta", "type": "min", "value": 0}],
                },
                1,
                0,
            ),
            ({"preset": "custom", "rules": [{"id": "shape", "type": "convex"}]}, 0, 1),
        ],
    )
    def test_mapping_form_loads(self, test_config, temp_dir, constraints, n_bounds, n_rules):
        """Test that each preset of the mapping form loads with its bounds or rules."""
        config = load_config(write_config(test_config, temp_dir, constraints))

        assert config.estimation.constraint_preset == constraints["preset"]
        assert len(config.estimation.constraint_bounds) == n_bounds
        assert len(config.estimation.constraints.rules) == n_rules

    @pytest.mark.parametrize(
        "constraints, message",
        [
            ({"preset": "none", "rules": [{"id": "a", "type": "convex"}]}, "takes no 'rules'"),
            ({"preset": "custom", "bounds": [{"parameter": "beta", "type": "min", "value": 0}]},
             "takes no 'bounds'"),
            ({"preset": "custom", "rules": [{"id": "a", "type": "convex"}] * 2}, "must be unique"),
            ({"preset": "custom", "rules": [{"id": "a", "type": "convex", "groups": ["hot"]}]},
             "require 'region_groups'"),
            ({"preset": "custom", "rules": [{"id": "a", "type": "monotone"}]}, "requires"),
            ({"preset": "custom", "rules": [{"id": "a", "type": "convex", "sign": "positive"}]},
             "takes no"),
            ({"preset": "custom", "rules": [
                {"id": "a", "type": "coef_bound", "coefficient": "beta"}
            ]}, "requires 'min' and/or 'max'"),
            ({"preset": "custom", "rules": [
                {"id": "a", "type": "monotone", "direction": "increasing", "range": [6, 0]}
            ]}, "lowest, highest"),
            ({"preset": "custom", "rules": [{"id": "a", "type": "wavy"}]}, "type"),
            ({"preset": "sometimes"}, "preset"),
        ],
    )
    def test_invalid_mapping_form_is_refused(self, test_config, temp_dir, constraints, message):
        """Test that a mapping the presets do not allow is refused."""
        with pytest.raises(ValueError, match=message):
            load_config(write_config(test_config, temp_dir, constraints))


class TestRules:
    """Tests for the rows of a rule and the fit under rows."""

    @pytest.mark.parametrize(
        "rule, rows",
        [
            ({"type": "convex"}, [([0, 0, 1], 0)]),
            ({"type": "concave"}, [([0, 0, -1], 0)]),
            ({"type": "coef_sign", "coefficient": "alpha", "sign": "negative"}, [([0, -1, 0], 0)]),
            ({"type": "coef_bound", "coefficient": "beta", "min": -1, "max": 2},
             [([0, 0, 1], -1), ([0, 0, -1], -2)]),
            ({"type": "monotone", "direction": "increasing", "range": [0, 6]},
             [([0, 1, 0], 0), ([0, 1, 12], 0)]),
            ({"type": "monotone", "direction": "decreasing", "range": [1, 2]},
             [([0, -1, -2], 0), ([0, -1, -4], 0)]),
        ],
    )
    def test_rule_rows(self, rule, rows):
        """Test that each kind of rule gives its rows a . theta >= b."""
        found = rule_rows(ConstraintRule(id="rule", **rule))

        assert [(a.tolist(), b) for a, b in found] == rows

    @pytest.mark.parametrize(
        "g, A, b, theta, binding",
        [
            ([0, 1, -2], [[0, 0, 1]], [0], [0, 1, 0], [True]),
            ([0, 1, 2], [[0, 0, 1]], [0], [0, 1, 2], [False]),
            ([0, -1, -2], [[0, 1, 0], [0, 0, 1]], [0, 0], [0, 0, 0], [True, True]),
            ([0, 1, 3], [[0, 0, 1], [0, 0, -1]], [0, -2], [0, 1, 2], [False, True]),
        ],
    )
    def test_solve_rows_with_identity(self, g, A, b, theta, binding):
        """Test the fit under rows where X'X is the identity, so each answer is a projection."""
        found, bound = solve_rows(np.eye(3)[None], np.array([g], float), np.array(A, float),
                                  np.array(b, float))

        assert found[0] == pytest.approx(theta)
        assert bound[0].tolist() == binding

    def test_solve_rows_with_correlated_coefficients(self):
        """Test that a coefficient held at its bound moves the other as least squares does."""
        H = np.array([[[1.0, 0, 0], [0, 2, 1], [0, 1, 2]]])
        g = np.array([[0.0, 1, -1]])

        free, _ = solve_rows(H, g, np.array([[0.0, 0, 1]]), np.array([-5.0]))
        held, bound = solve_rows(H, g, np.array([[0.0, 0, 1]]), np.array([0.0]))

        assert free[0] == pytest.approx([0, 1, -1])
        assert held[0] == pytest.approx([0, 0.5, 0])
        assert bound[0].tolist() == [True]

    def test_region_without_finite_sums_keeps_its_free_solution(self):
        """Test that a region whose sums are not finite does not stop the fit of the others."""
        g = np.array([[0.0, 1, -2], [0.0, np.nan, 1]])

        theta, bound = solve_rows(np.tile(np.eye(3), (2, 1, 1)), g, np.array([[0.0, 0, 1]]),
                                  np.array([0.0]))

        assert theta[0] == pytest.approx([0, 1, 0])
        assert np.isnan(theta[1, 1])
        assert bound.tolist() == [[True], [False]]

    def test_rows_that_cannot_all_hold_are_refused(self):
        """Test that rows with no common solution stop the fit."""
        A = np.array([[0.0, 0, 1], [0, 0, -1]])

        with pytest.raises(ValueError, match="cannot all hold in 1 regions"):
            solve_rows(np.eye(3)[None], np.zeros((1, 3)), A, np.array([1.0, 0.0]))

    def test_rules_apply_by_region_group(self):
        """Test that a rule with groups binds only the regions of those groups."""
        H = np.tile(np.eye(3), (3, 1, 1))
        g = np.tile([0.0, 1, -2], (3, 1))
        rules = [ConstraintRule(id="hot_convex", type="convex", groups=["hot"])]

        theta, spread, n_free = fit_under_rules(H, g, rules, ["hot", "cold", None])

        assert theta[:, 2] == pytest.approx([0, -2, -2])
        assert n_free.tolist() == [2, 3, 3]
        assert spread[0] == pytest.approx(np.diag([1.0, 1, 0]))
        assert spread[1] == pytest.approx(np.eye(3))

    def test_region_groups_are_read_from_a_table(self, temp_dir):
        """Test that the groups come from the table and that an unknown group is refused."""
        table = temp_dir / "groups.csv"
        table.write_text("region,group\nREG_A,hot\nREG_B,cold\n")
        source = RegionGroups(file=str(table))
        rules = [ConstraintRule(id="a", type="convex", groups=["hot"])]

        unknown = [ConstraintRule(id="b", type="convex", groups=["warm"])]

        groups = load_region_groups(source, ["REG_B", "REG_A", "REG_C"], rules)
        assert groups == ["cold", "hot", None]
        with pytest.raises(ValueError, match="no group named: \\['warm'\\]"):
            load_region_groups(source, ["REG_A"], unknown)


class TestConstrainedFit:
    """Tests for the regional fit under each preset."""

    def test_none_is_least_squares(self, test_config, temp_dir):
        """Test that the preset none gives the least squares fit of each region."""
        result = fit(test_config, temp_dir, {"preset": "none"})
        expected = least_squares(temp_dir)

        assert result["region"].tolist() == expected["region"].tolist()
        assert result["alpha"].to_numpy() == pytest.approx(expected["alpha"].to_numpy(), rel=1e-6)
        assert result["beta"].to_numpy() == pytest.approx(expected["beta"].to_numpy(), rel=1e-6)
        assert not result["constrained"].any()

    @pytest.mark.parametrize("kind", ["min", "max"])
    def test_published_mapping_equals_list_form(self, test_config, temp_dir, kind):
        """Test that the published preset gives the same fit as the list of bounds."""
        bounds = [{"parameter": "beta", "type": kind, "value": 0}]
        listed = fit(test_config, temp_dir, bounds)
        mapped = fit(test_config, temp_dir, {"preset": "published", "bounds": bounds})

        pd.testing.assert_frame_equal(listed, mapped)
        assert listed["constrained"].any()

    @pytest.mark.parametrize("kind, shape", [("min", "convex"), ("max", "concave")])
    def test_custom_shape_equals_published_bound(self, test_config, temp_dir, kind, shape):
        """Test that a convex or concave rule gives the fit of the published bound on beta."""
        published = fit(test_config, temp_dir, [{"parameter": "beta", "type": kind, "value": 0}])
        custom = fit(test_config, temp_dir,
                     {"preset": "custom", "rules": [{"id": "shape", "type": shape}]})

        assert published["constrained"].any() and not published["constrained"].all()
        assert custom["constrained"].tolist() == published["constrained"].tolist()
        for column in COLUMNS:
            scale = np.abs(published[column]).max() or 1.0
            assert np.abs(custom[column] - published[column]).max() <= 1e-8 * scale, column

    @pytest.mark.parametrize("kind", ["min", "max"])
    def test_bounds_kept_with_none_are_not_applied(self, test_config, temp_dir, kind):
        """Test that bounds listed with the preset none are kept and change nothing."""
        bounds = [{"parameter": "beta", "type": kind, "value": 0}]
        kept_bounds = {"preset": "none", "bounds": bounds}
        config = load_config(write_config(test_config, temp_dir, kept_bounds))
        free = fit(test_config, temp_dir, {"preset": "none"})
        kept = fit(test_config, temp_dir, {"preset": "none", "bounds": bounds})
        applied = fit(test_config, temp_dir, {"preset": "published", "bounds": bounds})

        assert [c.type for c in config.estimation.constraints.bounds] == [kind]
        assert config.estimation.constraint_bounds == []
        pd.testing.assert_frame_equal(kept, free)
        pd.testing.assert_frame_equal(applied, fit(test_config, temp_dir, bounds))
        assert applied["constrained"].any() and not kept["constrained"].any()

    def test_custom_monotone_rule_holds(self, test_config, temp_dir):
        """Test that a monotone rule holds over its range and leaves the other regions alone."""
        free = fit(test_config, temp_dir, {"preset": "none"})
        rule = {"id": "rising", "type": "monotone", "direction": "increasing", "range": [0, 2]}
        custom = fit(test_config, temp_dir, {"preset": "custom", "rules": [rule]})

        slopes = np.column_stack([custom["alpha"], custom["alpha"] + 4 * custom["beta"]])
        scale = np.abs(free[["alpha", "beta"]].to_numpy()).max()
        assert (slopes >= -1e-8 * scale).all()
        assert custom["constrained"].any() and not custom["constrained"].all()
        kept = ~custom["constrained"]
        for column in ["alpha", "beta"]:
            expected = free.loc[kept, column].to_numpy()
            assert custom.loc[kept, column].to_numpy() == pytest.approx(expected)

    def test_custom_rule_by_group(self, test_config, temp_dir):
        """Test that a rule for one group leaves the other regions at least squares."""
        table = temp_dir / "groups.csv"
        table.write_text("region,group\nREG_A,first\nREG_B,second\nREG_C,second\n")
        free = fit(test_config, temp_dir, {"preset": "none"})
        constraints = {
            "preset": "custom",
            "region_groups": {"file": str(table)},
            "rules": [{"id": "first_flat", "type": "coef_bound", "coefficient": "beta",
                       "min": 0, "max": 0, "groups": ["first"]}],
        }
        custom = fit(test_config, temp_dir, constraints)

        assert custom["constrained"].tolist() == [True, False, False]
        assert custom.loc[0, "beta"] == pytest.approx(0, abs=1e-12)
        assert custom.loc[0, "sigma22"] == pytest.approx(0, abs=1e-12)
        assert custom.loc[1:, "beta"].to_numpy() == pytest.approx(free.loc[1:, "beta"].to_numpy())

    def test_metadata_counts_regions_on_a_constraint(self, test_config, temp_dir):
        """Test that the metadata has the preset, the rules and the rows on a constraint."""
        rule = {"id": "shape", "type": "convex"}
        test_config["estimation"]["gamma"]["fixed"] = TRUE_GAMMA
        path = write_config(test_config, temp_dir, {"preset": "custom", "rules": [rule]})
        summary = FlexDamagePipeline(path).run()

        df = pd.read_csv(summary["output_csv"])
        metadata = json.loads(Path(summary["output_metadata_json"]).read_text())
        readme = (temp_dir / "test__synthetic__README.md").read_text()
        stats = metadata["output_stats"]

        on_bound = df[df["sigma22"] == 0]
        assert metadata["estimation"]["constraint_preset"] == "custom"
        assert metadata["estimation"]["constraints"] == [rule]
        assert stats["n_constrained_rows"] == len(on_bound) > 0
        assert stats["n_constrained_regions"] == on_bound["region"].nunique()
        assert "  - shape: convex" in readme

    def test_default_metadata_names_the_published_preset(self, test_config_path, temp_dir):
        """Test that a config with the list form records the published preset and its count."""
        summary = FlexDamagePipeline(test_config_path).run()
        metadata = json.loads(Path(summary["output_metadata_json"]).read_text())

        assert metadata["estimation"]["constraint_preset"] == "published"
        assert metadata["estimation"]["constraints"] == []
        assert metadata["output_stats"]["n_constrained_rows"] == 0
        assert metadata["output_stats"]["n_constrained_regions"] == 0
