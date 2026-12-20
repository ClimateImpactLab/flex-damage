"""
Tests for the trim threshold of the rounds: the percentile of abs(y) without a sort of the rows.
"""

import duckdb
import numpy as np
import pandas as pd
import pytest

from flexdamage.estimation.gamma import estimate_gamma
from flexdamage.estimation.rounds import Rounds, TableTask

from test_rounds import load, split


def set_outcomes(config_dict, change):
    """Rewrite the outcome column of the data of a config and return the new data."""
    source = config_dict["data"]["source"]
    data = pd.read_csv(source)
    data["outcome"] = change(data["outcome"].to_numpy().copy(), np.random.default_rng(5))
    data.to_csv(source, index=False, float_format="%.17g")
    return data


def gamma_in_rounds(config_dict, temp_dir, parts=3):
    """Run rounds a and b on a split of the data, and the gamma step on the whole table."""
    config, table = load(config_dict, temp_dir)
    rounds = Rounds(config, split(table, temp_dir, parts), temp_dir / "run")
    results = rounds.gamma()
    con = duckdb.connect()
    try:
        con.execute(f"CREATE VIEW standardized AS SELECT * FROM read_parquet('{table}')")
        percentile = config.estimation.gamma.trim_percentile
        threshold = con.execute(f"""
            SELECT PERCENTILE_CONT({percentile}) WITHIN GROUP (ORDER BY ABS(y)) FROM standardized
        """).fetchone()[0]
        on_table = estimate_gamma(con, config)
    finally:
        con.close()
    return rounds, results, threshold, on_table


def assert_same_sample(results, on_table):
    """Check that the rounds fitted gamma on the rows of the gamma step on the table."""
    for key in ["n_obs", "n_fe_groups", "n_zero_dropped"]:
        assert results[key] == on_table[key], key
    for key in ["gamma", "gamma_se_iid", "gamma_se_clustered", "negative_weight_share"]:
        assert results[key] == pytest.approx(on_table[key], rel=1e-9), key


def spread_with_ties(outcome, rng):
    """Outcomes over twenty orders of magnitude, both signs, drawn from 2,000 values."""
    values = 10 ** rng.uniform(-10, 10, 2000) * rng.choice([-1, 1], 2000)
    return rng.choice(values, len(outcome))


class TestTrim:
    """Tests for the trim threshold found from the histogram of round a."""

    @pytest.mark.parametrize("percentile", [0.05, 0.013, 0.5])
    @pytest.mark.parametrize("dependent", ["log_abs", "levels"])
    def test_threshold_equals_percentile_cont(self, draws_config, temp_dir, percentile, dependent):
        """Test that the threshold is PERCENTILE_CONT of DuckDB to the bit, with ties."""
        set_outcomes(draws_config, spread_with_ties)
        draws_config["estimation"]["gamma"].update(
            trim_percentile=percentile, dependent=dependent
        )

        rounds, results, threshold, on_table = gamma_in_rounds(draws_config, temp_dir)

        assert rounds.result("b")["tau"] == threshold
        assert_same_sample(results, on_table)

    def test_threshold_ranks_in_two_bins(self, draws_config, temp_dir):
        """Test the threshold when the two ranks of the percentile lie in different bins."""
        def gap(outcome, rng):
            # The percentile falls between the 864th and the 865th value of 17,283
            small = np.argsort(np.abs(outcome))[:865]
            outcome = np.where(np.abs(outcome) < 1, np.sign(outcome) + outcome, outcome)
            outcome[small] = 10 ** rng.uniform(-6, -5, 865)
            return outcome

        data = set_outcomes(draws_config, gap)

        rounds, results, threshold, on_table = gamma_in_rounds(draws_config, temp_dir)
        trim = rounds.result("a")["trim"]

        assert (len(data), trim["lo"], trim["hi"]) == (17283, 864, 865)
        assert trim["bin_lo"] < trim["bin_hi"]
        assert 1e-5 < threshold < 1 and rounds.result("b")["tau"] == threshold
        assert_same_sample(results, on_table)

    @pytest.mark.parametrize("dependent", ["log_abs", "levels"])
    def test_threshold_zero(self, draws_config, temp_dir, dependent):
        """Test that more zeros than the trimmed share give a threshold of 0 and trim no row."""
        def zeros(outcome, rng):
            outcome[rng.random(len(outcome)) < 0.1] = 0.0
            return outcome

        data = set_outcomes(draws_config, zeros)
        draws_config["estimation"]["gamma"]["dependent"] = dependent
        n_zero = int((data["outcome"] == 0).sum())

        rounds, results, threshold, on_table = gamma_in_rounds(draws_config, temp_dir)

        assert threshold == 0 and rounds.result("b")["tau"] == 0
        assert rounds.result("a")["n_zero"] == n_zero
        assert results["n_zero_dropped"] == (n_zero if dependent == "log_abs" else 0)
        assert results["n_obs"] == len(data) - (n_zero if dependent == "log_abs" else 0)
        assert_same_sample(results, on_table)

    def test_no_trim(self, draws_config, temp_dir):
        """Test that a percentile of 0 trims nothing and needs no threshold."""
        draws_config["estimation"]["gamma"]["trim_percentile"] = 0.0

        rounds, results, _, on_table = gamma_in_rounds(draws_config, temp_dir)

        assert rounds.result("a")["trim"] is None and rounds.result("b")["tau"] is None
        assert_same_sample(results, on_table)

    def test_histogram_additive(self, draws_config, temp_dir):
        """Test that the histograms of the tasks add to the histogram of the whole table."""
        set_outcomes(draws_config, spread_with_ties)
        config, table = load(draws_config, temp_dir)

        Rounds(config, [TableTask("table", str(table))], temp_dir / "whole").gamma()
        Rounds(config, split(table, temp_dir, 7), temp_dir / "parts").gamma()

        whole = pd.read_parquet(temp_dir / "whole" / "a" / "histogram.parquet")
        parts = pd.read_parquet(temp_dir / "parts" / "a" / "histogram.parquet")
        table = pd.read_parquet(table)
        assert whole["n"].sum() == len(table) and len(whole) > 1000
        assert whole["min_abs_y"].min() == table["y"].abs().min()
        assert (whole["max_abs_y"].to_numpy()[:-1] < whole["min_abs_y"].to_numpy()[1:]).all()
        pd.testing.assert_frame_equal(parts, whole, check_exact=True)
