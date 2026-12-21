"""
Covariates of the projection outputs.

The outcome of a projection is one value per region and year. What else a row
of an input table holds is read here:

- temperature: the global mean temperature anomaly by scenario, climate model
  and year, as the temperature file has it and less the mean of the model over
  a reference period. A surrogate climate model is found through its pattern
  number.
- income and population by scenario, growth model, region and year, from the
  income store.
- the weight of each climate model, from the SMME weights tables.
- the country of a region, and income and population by country.

Arrays by year and region are float32, as the projection files hold them.
"""

import csv
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple, Union

import numpy as np
import pandas as pd

# Period the outcomes are rebased to, on which the second temperature column is zero on average
REFERENCE_PERIOD = (2001, 2010)

# Names of the growth models in the projection trees, by their label in the income store
IAM_NAMES = {"IIASA GDP": "low", "OECD Env-Growth": "high"}

# The surrogate climate models have a pattern number in the temperature file and in the
# weights tables, and a name in the projection trees. The hot tail is numbered one higher
# under rcp85, and under rcp45 no pattern4 is listed
SURROGATE_PATTERNS = {
    "rcp45": {
        "pattern1": "surrogate_MRI-CGCM3_01",
        "pattern2": "surrogate_GFDL-ESM2G_01",
        "pattern3": "surrogate_MRI-CGCM3_06",
        "pattern5": "surrogate_MRI-CGCM3_11",
        "pattern6": "surrogate_GFDL-ESM2G_11",
        "pattern27": "surrogate_GFDL-CM3_89",
        "pattern28": "surrogate_CanESM2_89",
        "pattern29": "surrogate_GFDL-CM3_94",
        "pattern30": "surrogate_CanESM2_94",
        "pattern31": "surrogate_GFDL-CM3_99",
        "pattern32": "surrogate_CanESM2_99",
    },
    "rcp85": {
        "pattern1": "surrogate_MRI-CGCM3_01",
        "pattern2": "surrogate_GFDL-ESM2G_01",
        "pattern3": "surrogate_MRI-CGCM3_06",
        "pattern4": "surrogate_GFDL-ESM2G_06",
        "pattern5": "surrogate_MRI-CGCM3_11",
        "pattern6": "surrogate_GFDL-ESM2G_11",
        "pattern28": "surrogate_GFDL-CM3_89",
        "pattern29": "surrogate_CanESM2_89",
        "pattern30": "surrogate_GFDL-CM3_94",
        "pattern31": "surrogate_CanESM2_94",
        "pattern32": "surrogate_GFDL-CM3_99",
        "pattern33": "surrogate_CanESM2_99",
    },
}

# Weights table of one scenario, in the folder of the SMME weights
WEIGHTS_FILE = "{rcp}_2090_SMME_edited_for_April_2016.tsv"

Climate = Dict[Tuple[str, str], Dict[int, float]]


def read_climate(path: Union[str, Path]) -> Climate:
    """
    Read the temperature file.

    Parameters
    ----------
    path : str or Path
        CSV with the columns year, anomaly, gcm and scenario.

    Returns
    -------
    dict
        The anomaly of each year, by (scenario, climate model) as the file names them.
    """
    table = pd.read_csv(path)
    need = {"year", "anomaly", "gcm", "scenario"}
    if not need <= set(table.columns):
        raise ValueError(f"{path} has the columns {list(table.columns)}, not {sorted(need)}")
    return {
        (str(scenario), str(gcm)): dict(
            zip(rows["year"].astype(int), rows["anomaly"].astype(float))
        )
        for (scenario, gcm), rows in table.groupby(["scenario", "gcm"])
    }


def temperature_series(
    climate: Climate,
    rcp: str,
    model: str,
    years: Sequence[int],
    reference_period: Tuple[int, int] = REFERENCE_PERIOD,
) -> Optional[Tuple[np.ndarray, np.ndarray]]:
    """
    Return the temperature of one climate model on the years, on both baselines.

    The model is looked up under its own name, and a surrogate under its
    pattern number. The second series is the first less the mean of the model
    over the reference period, and is missing when the model lacks a year of
    that period.

    Returns
    -------
    tuple of numpy.ndarray, or None
        The anomaly as the file has it and the rebased one, missing years as
        NaN. None when the file has no series for the model.
    """
    series = climate.get((rcp, model))
    if series is None:
        number = {name: key for key, name in SURROGATE_PATTERNS.get(rcp, {}).items()}.get(model)
        series = climate.get((rcp, number)) if number else None
    if series is None:
        return None
    first, last = reference_period
    anomaly = np.array([series.get(int(year), np.nan) for year in years], dtype=float)
    base = [series[year] for year in range(first, last + 1) if year in series]
    mean = np.mean(base) if len(base) == last - first + 1 else np.nan
    return anomaly, anomaly - mean


def temperature_table(
    climate: Climate,
    models: Dict[str, Sequence[str]],
    years: Sequence[int],
    reference_period: Tuple[int, int] = REFERENCE_PERIOD,
) -> pd.DataFrame:
    """
    Return the temperature of the climate models of each scenario as a table.

    Parameters
    ----------
    climate : dict
        Temperature file, as read_climate returns it.
    models : dict
        Climate models of each scenario, by their names in the projection trees.
    years : sequence of int
        Years of the table.
    reference_period : tuple of int
        First and last year of the reference period.

    Returns
    -------
    pandas.DataFrame
        Columns rcp, gcm, year, temperature_anomaly and
        temperature_anomaly_<first>_<last>. A model without a series has no rows.
    """
    rebased = "temperature_anomaly_{}_{}".format(*reference_period)
    tables = []
    for rcp, names in models.items():
        for model in names:
            series = temperature_series(climate, rcp, model, years, reference_period)
            if series is None:
                continue
            tables.append(pd.DataFrame({
                "rcp": rcp,
                "gcm": model,
                "year": np.asarray(years, dtype="int32"),
                "temperature_anomaly": series[0],
                rebased: series[1],
            }))
    if not tables:
        return pd.DataFrame(columns=["rcp", "gcm", "year", "temperature_anomaly", rebased])
    return pd.concat(tables, ignore_index=True)


def weighted_temperature(
    climate: Climate,
    rcp: str,
    weights: Dict[str, float],
    years: Sequence[int],
    reference_period: Tuple[int, int] = REFERENCE_PERIOD,
) -> Tuple[np.ndarray, np.ndarray, List[str]]:
    """
    Return the temperature of a scenario weighted over its climate models, on both baselines.

    A model enters with its weight where it has a value. Models with no series
    or a weight of 0 are left out.

    Returns
    -------
    tuple
        The two weighted series on the years, and the models that went in.
    """
    num, den, used = np.zeros((2, len(years))), np.zeros((2, len(years))), []
    for model in sorted(weights):
        series = temperature_series(climate, rcp, model, years, reference_period)
        if series is None or not weights[model] > 0:
            continue
        used.append(model)
        for k in range(2):
            finite = np.isfinite(series[k])
            num[k] += np.where(finite, weights[model] * series[k], 0.0)
            den[k] += np.where(finite, weights[model], 0.0)
    with np.errstate(invalid="ignore", divide="ignore"):
        weighted = np.where(den > 0, num / np.where(den > 0, den, 1.0), np.nan)
    return weighted[0], weighted[1], used


def read_weights_table(folder: Union[str, Path], rcp: str) -> Dict[str, float]:
    """
    Read the SMME weights table of a scenario: the weight of every climate model it lists.

    The table names a model in lower case, with a star or a suffix after an
    underscore, and a surrogate by its pattern number. A model listed more than
    once takes its last weight.

    Parameters
    ----------
    folder : str or Path
        Folder of the weights tables.
    rcp : str
        Scenario, which names the table.

    Returns
    -------
    dict
        Weight of each climate model of the table, by its name in the projection
        trees in lower case.
    """
    path = Path(folder) / WEIGHTS_FILE.format(rcp=rcp)
    with open(path, newline="") as f:
        rows = [row for row in csv.reader(f, delimiter="\t") if any(cell.strip() for cell in row)]
    head = [cell.strip().lower() for cell in rows[0]]
    if {"model", "weight"} <= set(head):
        i_model, i_weight = head.index("model"), head.index("weight")
    else:
        i_model, i_weight = 1, 2
    table = {}
    for row in rows[1:]:
        key = row[i_model].split("_")[0].strip().strip("*").lower()
        table[SURROGATE_PATTERNS.get(rcp, {}).get(key, key).lower()] = float(row[i_weight])
    return table


def read_model_weights(
    folder: Union[str, Path],
    rcp: str,
    models: Sequence[str],
    absent_as_zero: bool = False,
) -> Dict[str, float]:
    """
    Read the weight of each climate model of a scenario from its SMME weights table.

    Parameters
    ----------
    folder : str or Path
        Folder of the weights tables.
    rcp : str
        Scenario, which names the table.
    models : sequence of str
        Climate models, by their names in the projection trees.
    absent_as_zero : bool
        Give the weight 0 to a model the table does not list, instead of stopping.

    Returns
    -------
    dict
        Weight of each of the models.
    """
    table = read_weights_table(folder, rcp)
    weights = {model: table[model.lower()] for model in models if model.lower() in table}
    missing = sorted(model for model in models if model not in weights)
    if missing and not absent_as_zero:
        path = Path(folder) / WEIGHTS_FILE.format(rcp=rcp)
        raise ValueError(f"{path} has no weight for {len(missing)} climate models: {missing}")
    weights.update({model: 0.0 for model in missing})
    return weights


def income_labels(path: Union[str, Path]) -> Dict[str, List]:
    """Return the scenarios, growth models, regions and years of the income store."""
    import xarray as xr

    with xr.open_zarr(path, chunks=None) as store:
        labels = {
            name: np.asarray(store[name].values).astype(int if name == "year" else str).tolist()
            for name in ("ssp", "model", "region", "year")
        }
    labels["iam"] = [IAM_NAMES.get(model, model) for model in labels.pop("model")]
    return labels


def read_income(
    path: Union[str, Path], ssp: str, iam: str, years: Sequence[int]
) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """
    Read income per person and population of one scenario and growth model.

    Parameters
    ----------
    path : str or Path
        Income store, a zarr with gdppc and pop by ssp, region, model and year.
    ssp : str
        Socioeconomic scenario.
    iam : str
        Growth model, by its name in the projection trees (low or high).
    years : sequence of int
        Years of the arrays. A year the store does not have is missing.

    Returns
    -------
    tuple of numpy.ndarray
        The regions of the store, and gdppc and pop as float32 arrays (year, region).
    """
    import xarray as xr

    with xr.open_zarr(path, chunks=None) as store:
        labels = {
            name: np.asarray(store[name].values).astype(int if name == "year" else str)
            for name in ("ssp", "model", "region", "year")
        }
        iams = [IAM_NAMES.get(model, model) for model in labels["model"]]
        if ssp not in labels["ssp"] or iam not in iams:
            raise ValueError(
                f"{path} has the scenarios {labels['ssp'].tolist()} and the growth models "
                f"{iams}, not {ssp} and {iam}"
            )
        i, j = int(np.where(labels["ssp"] == ssp)[0][0]), iams.index(iam)
        position = {int(year): k for k, year in enumerate(labels["year"])}
        arrays = []
        for name in ("gdppc", "pop"):
            values = store[name].transpose("ssp", "region", "model", "year")
            stored = np.asarray(values[i, :, j, :], dtype="float32")
            on_years = np.full((len(years), stored.shape[0]), np.nan, dtype="float32")
            for k, year in enumerate(years):
                if int(year) in position:
                    on_years[k] = stored[:, position[int(year)]]
            arrays.append(on_years)
    return labels["region"], arrays[0], arrays[1]


def country_of(region: str) -> str:
    """Return the country of an impact region, the code before its first dot."""
    return str(region).split(".")[0]


def is_country(code: str) -> bool:
    """Return whether a row of an aggregated file is a country: no dot, and not a FUND group."""
    return bool(code) and "." not in code and not code.startswith("FUND")


def country_income(
    regions: Sequence[str],
    gdppc: np.ndarray,
    pop: np.ndarray,
    countries: Sequence[str],
) -> Tuple[np.ndarray, np.ndarray, int]:
    """
    Return income per person and population of the countries from those of their regions.

    Population is summed, a missing one counted as 0, and income per person is
    weighted by population. A country with no region is missing in both.

    Parameters
    ----------
    regions : sequence of str
        Impact regions of the arrays.
    gdppc, pop : numpy.ndarray
        Arrays (year, region).
    countries : sequence of str
        Countries of the result, in its order.

    Returns
    -------
    tuple
        gdppc and pop as float32 arrays (year, country), and the number of the
        countries that have a region.
    """
    where = {country: k for k, country in enumerate(countries)}
    index = np.array([where.get(country_of(region), -1) for region in regions])
    keep = index >= 0
    n = len(countries)
    present = np.bincount(index[keep], minlength=n) > 0
    num, den = np.zeros((len(gdppc), n)), np.zeros((len(gdppc), n))
    for k in range(len(gdppc)):
        people = np.where(np.isfinite(pop[k]), pop[k], 0.0).astype(float)
        income = gdppc[k].astype(float) * people
        num[k] = np.bincount(
            index[keep], weights=np.where(np.isfinite(income), income, 0.0)[keep], minlength=n
        )
        den[k] = np.bincount(index[keep], weights=people[keep], minlength=n)
    with np.errstate(invalid="ignore", divide="ignore"):
        per_person = np.where(den > 0, num / den, np.nan)
    per_person = np.where(present[None, :], per_person, np.nan)
    people = np.where(present[None, :], den, np.nan)
    return per_person.astype("float32"), people.astype("float32"), int(present.sum())
