"""
Tests for the covariates of the projection outputs: temperature, income, weights, countries.
"""

import numpy as np
import pandas as pd
import pytest

from flexdamage.build.covariates import (
    SURROGATE_PATTERNS,
    country_income,
    country_of,
    income_labels,
    is_country,
    read_climate,
    read_income,
    read_model_weights,
    read_weights_table,
    temperature_series,
    temperature_table,
    weighted_temperature,
)

YEARS = list(range(2010, 2016))
HOT = {"rcp45": "pattern27", "rcp85": "pattern28"}


@pytest.fixture
def climate_file(temp_dir):
    """Temperature file of two scenarios: two models and the pattern of one surrogate each."""
    rows = []
    for rcp, step in [("rcp45", 0.02), ("rcp85", 0.04)]:
        for gcm, level in [("CCSM4", 0.5), ("inmcm4", 0.2), (HOT[rcp], 1.5)]:
            for year in range(1999, 2016):
                if gcm == "inmcm4" and year in (2005, 2013):
                    continue
                anomaly = level + step * (year - 1999) + 0.001 * year % 7
                rows.append({"year": year, "anomaly": anomaly, "gcm": gcm, "scenario": rcp})
    path = temp_dir / "climate.csv"
    pd.DataFrame(rows).to_csv(path, index=False)
    return path


@pytest.fixture
def weights_folder(temp_dir):
    """Weights tables as the SMME ones: old Mac line ends, stars, patterns, a model listed twice."""
    lines = {
        "rcp45": ["0.1\tpattern27_89.000*\t0.05", "0.4\tccsm4\t0.25", "0.5\tinmcm4*\t0.3",
                  "0.6\tccsm4*\t0.6", "0.9\tmiroc5\t0.05"],
        "rcp85": ["0.1\tpattern28_89.000*\t0.1", "0.4\tccsm4\t0.5", "0.5\tinmcm4*\t0.4"],
    }
    for rcp, rows in lines.items():
        text = "\r".join(["quantile\tmodel\tweight\t1950"] + rows) + "\r"
        (temp_dir / f"{rcp}_2090_SMME_edited_for_April_2016.tsv").write_bytes(text.encode())
    return temp_dir


@pytest.fixture
def income_store(temp_dir):
    """Income store of two scenarios, two growth models, four regions and the years 2010 to 2013."""
    xr = pytest.importorskip("xarray")
    pytest.importorskip("zarr")
    rng = np.random.default_rng(3)
    shape = (2, 4, 2, 4)
    coords = {
        "ssp": ["SSP2", "SSP3"],
        "region": ["AAA.1", "AAA.2", "BBB.1.x", "CCC"],
        "model": ["IIASA GDP", "OECD Env-Growth"],
        "year": [2010, 2011, 2012, 2013],
    }
    dims = ("ssp", "region", "model", "year")
    store = xr.Dataset(
        {"gdppc": (dims, rng.uniform(1e3, 5e4, shape).astype("float32")),
         "pop": (dims, rng.uniform(1e4, 1e7, shape).astype("float32"))},
        coords=coords,
    )
    path = temp_dir / "econ.zarr"
    store.to_zarr(path)
    return path, store


class TestTemperature:
    """Tests for the temperature of a climate model and of a scenario."""

    def test_climate_file_needs_its_columns(self, temp_dir):
        """Test that a temperature file without its four columns is refused."""
        path = temp_dir / "other.csv"
        table = pd.DataFrame({"year": [2010], "anomaly": [1.0], "model": ["CCSM4"]})
        table.to_csv(path, index=False)

        with pytest.raises(ValueError, match="has the columns"):
            read_climate(path)

    def test_series_on_both_baselines(self, climate_file):
        """Test that the second series is the first less the mean of the model on the period."""
        climate = read_climate(climate_file)
        table = pd.read_csv(climate_file)
        own = table[(table["gcm"] == "CCSM4") & (table["scenario"] == "rcp85")].set_index("year")

        anomaly, rebased = temperature_series(climate, "rcp85", "CCSM4", YEARS)

        assert anomaly.tolist() == own.loc[YEARS, "anomaly"].tolist()
        base = own.loc[2001:2010, "anomaly"].mean()
        assert rebased == pytest.approx(anomaly - base, rel=1e-14)
        other = temperature_series(climate, "rcp85", "CCSM4", YEARS, (1999, 2003))[1]
        assert other == pytest.approx(anomaly - own.loc[1999:2003, "anomaly"].mean(), rel=1e-14)

    def test_missing_years(self, climate_file):
        """Test that a missing year is NaN, and that one in the period leaves no rebased series."""
        climate = read_climate(climate_file)

        anomaly, rebased = temperature_series(climate, "rcp45", "inmcm4", YEARS)

        assert np.isnan(anomaly).tolist() == [year == 2013 for year in YEARS]
        assert np.isnan(rebased).all()
        assert temperature_series(climate, "rcp45", "MIROC5", YEARS) is None

    @pytest.mark.parametrize("rcp", ["rcp45", "rcp85"])
    def test_surrogate_is_found_through_its_pattern(self, climate_file, rcp):
        """Test that a surrogate takes the series of its pattern number, set by the scenario."""
        climate = read_climate(climate_file)
        surrogate = SURROGATE_PATTERNS[rcp][HOT[rcp]]

        anomaly, _ = temperature_series(climate, rcp, surrogate, YEARS)

        assert surrogate == "surrogate_GFDL-CM3_89"
        assert anomaly.tolist() == [climate[rcp, HOT[rcp]][year] for year in YEARS]
        assert temperature_series(climate, rcp, "surrogate_CanESM2_99", YEARS) is None

    def test_temperature_table(self, climate_file):
        """Test that the table has a row per scenario, model with a series and year."""
        climate = read_climate(climate_file)
        models = {"rcp45": ["CCSM4", "MIROC5", "surrogate_GFDL-CM3_89"], "rcp85": ["inmcm4"]}

        table = temperature_table(climate, models, YEARS)

        assert table.columns.tolist() == [
            "rcp", "gcm", "year", "temperature_anomaly", "temperature_anomaly_2001_2010"
        ]
        assert table.groupby(["rcp", "gcm"]).size().to_dict() == {
            ("rcp45", "CCSM4"): 6, ("rcp45", "surrogate_GFDL-CM3_89"): 6, ("rcp85", "inmcm4"): 6
        }
        one = table[(table["rcp"] == "rcp45") & (table["gcm"] == "CCSM4")]
        expected = temperature_series(climate, "rcp45", "CCSM4", YEARS)
        assert one["year"].tolist() == YEARS
        assert one["temperature_anomaly_2001_2010"].tolist() == expected[1].tolist()

    def test_weighted_temperature(self, climate_file):
        """Test the weighted temperature: a model enters where it has a value, by its weight."""
        climate = read_climate(climate_file)
        weights = {"CCSM4": 0.6, "inmcm4": 0.3, "surrogate_GFDL-CM3_89": 0.0, "MIROC5": 0.1}
        a, _ = temperature_series(climate, "rcp45", "CCSM4", YEARS)
        b, _ = temperature_series(climate, "rcp45", "inmcm4", YEARS)

        first, second, used = weighted_temperature(climate, "rcp45", weights, YEARS)

        expected = np.where(np.isnan(b), a, (0.6 * a + 0.3 * b) / 0.9)
        assert used == ["CCSM4", "inmcm4"]
        assert first == pytest.approx(expected, rel=1e-14)
        base = np.mean([climate["rcp45", "CCSM4"][year] for year in range(2001, 2011)])
        assert second == pytest.approx(a - base, rel=1e-14)


class TestModelWeights:
    """Tests for the weights of the climate models."""

    def test_weights_by_the_names_of_the_trees(self, weights_folder):
        """Test that the table is read by model name, a surrogate by its pattern number."""
        models = ["CCSM4", "inmcm4", "surrogate_GFDL-CM3_89"]

        rcp45 = read_model_weights(weights_folder, "rcp45", models)
        rcp85 = read_model_weights(weights_folder, "rcp85", models)

        assert rcp45 == {"surrogate_GFDL-CM3_89": 0.05, "CCSM4": 0.6, "inmcm4": 0.3}
        assert rcp85 == {"surrogate_GFDL-CM3_89": 0.1, "CCSM4": 0.5, "inmcm4": 0.4}
        # The whole table, by the names of the trees in lower case
        assert read_weights_table(weights_folder, "rcp45") == {
            "surrogate_gfdl-cm3_89": 0.05, "ccsm4": 0.6, "inmcm4": 0.3, "miroc5": 0.05,
        }

    def test_model_without_a_weight(self, weights_folder):
        """Test that a model the table does not list stops the read, or takes the weight 0."""
        models = ["CCSM4", "MIROC5", "surrogate_CanESM2_89"]

        with pytest.raises(ValueError, match="no weight for 2 climate models.*MIROC5"):
            read_model_weights(weights_folder, "rcp85", models)
        weights = read_model_weights(weights_folder, "rcp85", models, absent_as_zero=True)

        assert weights == {"CCSM4": 0.5, "MIROC5": 0.0, "surrogate_CanESM2_89": 0.0}


class TestIncome:
    """Tests for income and population by region and by country."""

    def test_read_income(self, income_store):
        """Test the arrays of one scenario and growth model: the years asked for, in 32 bits."""
        path, store = income_store
        years = [2009, 2010, 2012, 2013]

        regions, gdppc, pop = read_income(path, "SSP3", "high", years)

        stored = store.sel(ssp="SSP3", model="OECD Env-Growth").transpose("year", "region")
        assert regions.tolist() == ["AAA.1", "AAA.2", "BBB.1.x", "CCC"]
        assert gdppc.dtype == pop.dtype == np.float32 and gdppc.shape == (4, 4)
        assert np.isnan(gdppc[0]).all() and np.isnan(pop[0]).all()
        assert (gdppc[1:] == stored["gdppc"].sel(year=years[1:]).values).all()
        assert (pop[1:] == stored["pop"].sel(year=years[1:]).values).all()

    def test_income_labels_and_unknown_scenario(self, income_store):
        """Test the labels of the store, and that a scenario it does not have is refused."""
        path, _ = income_store

        labels = income_labels(path)

        assert labels["ssp"] == ["SSP2", "SSP3"] and labels["iam"] == ["low", "high"]
        assert labels["year"] == [2010, 2011, 2012, 2013] and len(labels["region"]) == 4
        with pytest.raises(ValueError, match="not SSP5 and low"):
            read_income(path, "SSP5", "low", [2010])

    def test_country_of_a_region(self):
        """Test the country of a region and which rows of an aggregated file are countries."""
        assert [country_of(r) for r in ["USA.14.608", "CAN", "CA-.3"]] == ["USA", "CAN", "CA-"]
        codes = ["USA", "USA.14", "FUND-EEU", ""]
        assert [is_country(code) for code in codes] == [True, False, False, False]

    def test_country_income(self):
        """Test that population is summed and income weighted by it, a missing population as 0."""
        regions = ["AAA.1", "AAA.2", "BBB.1.x", "CCC"]
        gdppc = np.array([[10.0, 30.0, 5.0, 7.0], [20.0, np.nan, 6.0, 8.0]], dtype="float32")
        pop = np.array([[1.0, 3.0, 2.0, np.nan], [4.0, 1.0, 2.0, 5.0]], dtype="float32")

        per_person, people, n = country_income(regions, gdppc, pop, ["BBB", "AAA", "ZZZ", "CCC"])

        assert n == 3 and per_person.dtype == people.dtype == np.float32
        assert people.tolist()[0][:2] == [2.0, 4.0] and people.tolist()[1][:2] == [2.0, 5.0]
        assert per_person[0, :2].tolist() == [5.0, 25.0]
        assert per_person[1, :2].tolist() == [6.0, 16.0]
        assert np.isnan(per_person[:, 2]).all() and np.isnan(people[:, 2]).all()
        assert np.isnan(per_person[0, 3]) and people[0, 3] == 0.0 and per_person[1, 3] == 8.0
