"""
Builder of the tables on means and of the tables by country on every draw.

Both are made from the leaves of a projection store, the ones the draws folder
of the fits by impact region lists (plan_leaves): the same leaves are used and
left out, with the same weights of the climate models.

means. Two tables, one row per scenario (rcp, ssp, growth model), year and
region: ir_means.parquet by impact region and country_means.parquet by
country. The outcome of a climate model is its mean over the batches that have
a value, and the outcome of the scenario is the mean of those over the climate
models, each with its weight. Where a model has no value in a year and region
the others share its weight there, and n_models counts the models that went
in. The temperature is the mean of the climate models with the same weights. A
total of the region is put per person after the means.

country-draws. One table, country_draws.parquet, with one row per scenario,
batch, climate model, year and country: the outcome of the leaf in the
country, with the temperature of its own climate model. A total of the country
is put per person in each row.

A row none of whose outcomes has a value is not written, in any of the tables:
a region without a price in a layer valued at prices, a country without
population for an outcome per person. A fit would leave such a row out.

The outcome of a leaf in a country comes from its impact regions: the mean of
their values weighted by population, or their sum when the outcome is a total
of the region. Population is that of the income store on the regions of the
leaf, a missing one counted as 0. A country without population has a mean of
0. A sector whose leaves hold the countries themselves names the layers where
they do in COUNTRY_LAYERS and defines country_values(leaf, layer, years,
outcomes, labels), which returns their labels and values, or None for a leaf
without them: such a leaf is left out of the tables by country.

Income per person and population of a country are those of all its regions in
the income store: population summed, income weighted by population.

What the leaves of a sector say of a region beside its label (region_columns:
the trading group of agriculture valued) is a column of the tables by impact
region. A country takes the value most of its regions have, the first in
order when two are as frequent.

Each table has its entry beside it, <table>.manifest.json: its rows, columns,
units, the leaves used and left out, and the sources with their sha256. The
names of the tables do not depend on the store, so a caller knows them before
the build runs (table_files).

Command:
    flexdamage-build SECTOR --layer LAYER --target means|country-draws --store DIR
        --climate CSV --econ ZARR --weights DIR --out DIR [--workers N]
        [--absent-as-zero] [--years FIRST LAST] [--prices FILE]
"""

import json
import logging
import multiprocessing
import os
import shutil
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple, Union

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from .. import __version__
from .covariates import REFERENCE_PERIOD, WEIGHTS_FILE, country_income, country_of, read_income
from .draws import _of_sector, plan_leaves, sha256_of
from .sectors import SECTORS

logger = logging.getLogger(__name__)

# The tables of each build, under the folder it is told
MEANS_FILES = {"ir": "ir_means.parquet", "country": "country_means.parquet"}
COUNTRY_DRAWS_FILE = "country_draws.parquet"
ENTRY_SUFFIX = ".manifest.json"

SCENARIO_KEYS = ["rcp", "ssp", "iam"]
# The temperature as the temperature file has it, and on the reference period
TEMPERATURES = ["temperature_anomaly", "temperature_anomaly_{}_{}".format(*REFERENCE_PERIOD)]


def table_files(target: str) -> List[str]:
    """
    Return the names of the tables a build writes under its folder.

    Parameters
    ----------
    target : str
        means or country-draws.

    Returns
    -------
    list of str
        The tables. Each has its entry beside it, with ENTRY_SUFFIX after its name.
    """
    if target == "means":
        return list(MEANS_FILES.values())
    if target == "country-draws":
        return [COUNTRY_DRAWS_FILE]
    raise ValueError(f"No tables for '{target}': means or country-draws")


def country_mean(values: np.ndarray, pop: np.ndarray, index: np.ndarray, n: int) -> np.ndarray:
    """
    Return the mean of the regions of each country, weighted by population.

    Parameters
    ----------
    values : numpy.ndarray
        Outcome (year, region).
    pop : numpy.ndarray
        Population (year, region), a missing one already 0.
    index : numpy.ndarray
        Position of the country of each region.
    n : int
        Number of countries.

    Returns
    -------
    numpy.ndarray
        The means (year, country), in the precision of the values. A country
        without population has 0, and one with a region without a value has none.
    """
    out = np.empty((len(values), n), dtype=values.dtype)
    for k in range(len(values)):
        num = np.bincount(index, weights=(values[k] * pop[k]).astype(float), minlength=n)
        den = np.bincount(index, weights=pop[k].astype(float), minlength=n)
        out[k] = num / np.maximum(den, 1e-9)
    return out


def country_sum(values: np.ndarray, index: np.ndarray, n: int) -> np.ndarray:
    """
    Return the sum of the regions of each country that have a value, in 64 bits.

    A country none of whose regions has a value has none.
    """
    out = np.empty((len(values), n), dtype="float64")
    for k in range(len(values)):
        finite = np.isfinite(values[k])
        total = np.bincount(index[finite], weights=values[k][finite].astype(float), minlength=n)
        with_value = np.bincount(index[finite], minlength=n) > 0
        out[k] = np.where(with_value, total, np.nan)
    return out


def per_person(values: np.ndarray, pop: np.ndarray) -> np.ndarray:
    """Return a total over the population, where both are numbers and the population is not 0."""
    people = pop.astype(float)
    good = np.isfinite(people) & (people > 0) & np.isfinite(values)
    return np.where(good, values / np.where(good, people, 1.0), np.nan)


class _Means:
    """The mean over the climate models of their means over the batches, by outcome."""

    def __init__(self, names: Sequence[str]):
        self.names = list(names)
        self.batch_sum: Dict[str, np.ndarray] = {}
        self.batch_n: Dict[str, np.ndarray] = {}
        self.num: Dict[str, np.ndarray] = {}
        self.den: Dict[str, np.ndarray] = {}
        self.n: Dict[str, np.ndarray] = {}

    def add(self, values: Dict[str, np.ndarray]) -> None:
        """Add the values of one leaf of the climate model that is being read."""
        for name in self.names:
            array = values[name].astype(float)
            finite = np.isfinite(array)
            if name not in self.batch_sum:
                self.batch_sum[name] = np.zeros(array.shape)
                self.batch_n[name] = np.zeros(array.shape, dtype="int32")
            self.batch_sum[name] += np.where(finite, array, 0.0)
            self.batch_n[name] += finite

    def close_model(self, weight: float) -> None:
        """Take the mean of the leaves added since the last call as one climate model."""
        for name in self.names:
            if name not in self.batch_sum:
                continue
            count = self.batch_n.pop(name)
            mean = self.batch_sum.pop(name) / np.maximum(count, 1)
            good = count > 0
            if not weight > 0:
                continue
            if name not in self.num:
                self.num[name] = np.zeros(mean.shape)
                self.den[name] = np.zeros(mean.shape)
                self.n[name] = np.zeros(mean.shape, dtype="int32")
            self.num[name] += np.where(good, weight * mean, 0.0)
            self.den[name] += np.where(good, weight, 0.0)
            self.n[name] += good

    def mean(self, name: str) -> np.ndarray:
        """Return the weighted mean of an outcome, missing where no model has a value."""
        with np.errstate(invalid="ignore", divide="ignore"):
            return np.where(self.den[name] > 0, self.num[name] / self.den[name], np.nan)

    def __bool__(self) -> bool:
        return bool(self.num)


def _on_regions(store_regions: np.ndarray, values: np.ndarray, regions: np.ndarray) -> np.ndarray:
    """Return an array of the income store on the regions of the leaves, missing if not there."""
    where = {region: k for k, region in enumerate(store_regions)}
    at = np.array([where.get(region, -1) for region in regions])
    return np.where(at[None, :] >= 0, values[:, np.maximum(at, 0)], np.nan).astype("float32")


def _most_frequent(values: np.ndarray, index: np.ndarray, n: int) -> np.ndarray:
    """Return the value most regions of each country have, the first in order when two tie."""
    out = np.empty(n, dtype=object)
    for k in range(n):
        found, counts = np.unique(values[index == k], return_counts=True)
        out[k] = found[np.argmax(counts)] if len(found) else None
    return out


def _frame(
    scenario: Dict,
    years: Sequence[int],
    regions: np.ndarray,
    outcomes: Dict,
    more: Dict,
    of_region: Optional[Dict] = None,
) -> pa.Table:
    """
    Return the rows of one scenario, or of one leaf of it, by year and region.

    The rows none of whose outcomes has a value are left out. of_region holds
    what is one value for a region whatever the year.
    """
    n = len(years) * len(regions)
    columns = {
        "rcp": pa.array([scenario["rcp"]] * n),
        "ssp": pa.array([scenario["ssp"]] * n),
        "model": pa.array([scenario["iam"]] * n),
    }
    for name in ("batch", "gcm"):
        if name in scenario:
            columns[name] = pa.array([scenario[name]] * n)
    columns["year"] = pa.array(np.repeat(np.asarray(years, dtype="int32"), len(regions)))
    columns["region"] = pa.array(np.tile(regions, len(years)))
    for name, values in (of_region or {}).items():
        columns[name] = pa.array(np.tile(values, len(years)))
    with_value = np.zeros(n, dtype=bool)
    for name, values in outcomes.items():
        columns[name] = pa.array(np.ravel(values))
        with_value |= np.isfinite(np.ravel(values))
    for name, values in more.items():
        columns[name] = pa.array(np.ravel(values))
    table = pa.table(columns)
    return table if with_value.all() else table.filter(pa.array(with_value))


def _scenario(args) -> Dict:
    """Build the parts of one scenario in a worker process: its rows of each table."""
    (sector, layer, target, scenario, members, years, econ, temperature, weighted, prices,
     parts) = args
    module = SECTORS[sector]
    columns = module.COLUMNS[layer]
    variables = list(columns.values())
    total = module.PER_PERSON[layer]
    reader = module.country_values if layer in getattr(module, "COUNTRY_LAYERS", ()) else None
    by_country_only = target == "country-draws" and reader is not None
    more = {"prices": prices} if prices else {}

    store_regions, gdppc, pop = read_income(econ, scenario["ssp"], scenario["iam"], years)
    regions = countries = index = pop_regions = weights = None
    # What the leaves say of a region beside its label, and of a country
    of_region, of_country = {}, {}
    means = {"ir": _Means(variables), "country": _Means(variables)}
    writer = None
    path = {key: str(Path(parts) / f"{key}__{'__'.join(scenario.values())}.parquet")
            for key in ("ir", "country")}
    rows = {"ir": 0, "country": 0}
    without_countries = 0
    last_gcm = None

    def close(gcm):
        weight = members[members["gcm"] == gcm]["weight"].iloc[0]
        for kind in means.values():
            kind.close_model(float(weight))

    for member in members.itertuples():
        if target == "means" and last_gcm is not None and member.gcm != last_gcm:
            close(last_gcm)
        last_gcm = member.gcm
        values = None
        if not by_country_only:
            first = regions is None
            labels, values = module.leaf_values(
                member.leaf, layer, years, variables, labels=first, **more
            )
            if first:
                regions = np.asarray(labels, dtype=str)
                of_region = _of_sector(module, "region_columns", member.leaf, layer) or {}
                pop_regions = _on_regions(store_regions, pop, regions)
                weights = np.where(np.isfinite(pop_regions), pop_regions, 0).astype("float32")
            if any(values[name].shape[1] != len(regions) for name in variables):
                raise ValueError(f"{member.leaf} does not list the regions of the other leaves")

        # The outcome of the leaf by country: what the sector reads, or made of its regions
        by_country = None
        if reader is not None:
            found = reader(member.leaf, layer, years, variables, labels=countries is None)
            if found is None:
                without_countries += 1
            else:
                if countries is None:
                    countries = np.asarray(found[0], dtype=str)
                by_country = found[1]
                if any(by_country[name].shape[1] != len(countries) for name in variables):
                    raise ValueError(
                        f"{member.leaf} does not list the countries of the other leaves"
                    )
        else:
            if countries is None:
                country_of_region = np.array([country_of(region) for region in regions])
                countries, index = np.unique(country_of_region, return_inverse=True)
                of_country = {
                    name: _most_frequent(np.asarray(values, dtype=object), index, len(countries))
                    for name, values in of_region.items()
                }
            by_country = {
                name: country_sum(values[name], index, len(countries)) if total
                else country_mean(values[name], weights, index, len(countries))
                for name in variables
            }

        if target == "means":
            means["ir"].add(values)
            if by_country is not None:
                means["country"].add(by_country)
        elif by_country is not None:
            if writer is None:
                gdppc_c, pop_c, _ = country_income(store_regions, gdppc, pop, countries)
            outcomes = {
                column: per_person(by_country[name], pop_c) if total else by_country[name]
                for column, name in columns.items()
            }
            series = temperature[member.gcm]
            table = _frame(
                {**scenario, "batch": member.batch, "gcm": member.gcm}, years, countries,
                outcomes,
                {**{name: np.repeat(series[k], len(countries))
                    for k, name in enumerate(TEMPERATURES)},
                 "pop": pop_c, "gdppc": gdppc_c},
                of_country,
            )
            if writer is None:
                writer = pq.ParquetWriter(path["country"], table.schema, compression="zstd")
            writer.write_table(table)
            rows["country"] += table.num_rows

    if writer is not None:
        writer.close()
    if target == "means":
        if last_gcm is not None:
            close(last_gcm)
        tables = {
            "ir": (regions, _on_regions(store_regions, gdppc, regions), pop_regions, of_region)
        }
        if countries is not None and means["country"]:
            gdppc_c, pop_c, _ = country_income(store_regions, gdppc, pop, countries)
            tables["country"] = (countries, gdppc_c, pop_c, of_country)
        for key, (labels, income, people, of_label) in tables.items():
            outcomes = {}
            for column, name in columns.items():
                mean = means[key].mean(name)
                outcomes[column] = per_person(mean, people) if total else mean
            table = _frame(
                scenario, years, labels, outcomes,
                {**{name: np.repeat(weighted[k], len(labels))
                    for k, name in enumerate(TEMPERATURES)},
                 "pop": people, "gdppc": income, "n_models": means[key].n[variables[0]]},
                of_label,
            )
            pq.write_table(table, path[key], compression="zstd")
            rows[key] = table.num_rows
    return {
        "scenario": scenario, "rows": rows, "paths": path, "leaves": int(len(members)),
        "leaves_without_countries": without_countries,
        "regions": None if regions is None else int(len(regions)),
        "countries": None if countries is None else int(len(countries)),
    }


def _join(parts: Sequence[str], path: Path) -> Tuple[int, List[str]]:
    """Write the parts of a table one after the other as one file. Return its rows and columns."""
    partial = Path(f"{path}.{os.getpid()}.tmp")
    writer, rows, names = None, 0, []
    for part in parts:
        source = pq.ParquetFile(part)
        for k in range(source.num_row_groups):
            table = source.read_row_group(k)
            if writer is None:
                writer = pq.ParquetWriter(partial, table.schema, compression="zstd")
                names = table.schema.names
            writer.write_table(table)
            rows += table.num_rows
    if writer is None:
        raise ValueError(f"No rows for {path}")
    writer.close()
    os.replace(partial, path)
    return rows, names


def build_tables(
    target: str,
    sector: str,
    layer: str,
    store: Union[str, Path],
    climate: Union[str, Path],
    econ: Union[str, Path],
    weights: Union[str, Path],
    out: Union[str, Path],
    years: Optional[Tuple[int, int]] = None,
    absent_as_zero: bool = False,
    workers: int = 1,
    prices: Optional[Union[str, Path]] = None,
) -> Dict[str, Dict]:
    """
    Write the tables on means, or the table by country on every draw, of one sector and layer.

    Parameters
    ----------
    target : str
        means or country-draws.
    sector : str
        Sector, one of SECTORS.
    layer : str
        Layer of the sector, physical or valued.
    store : str or Path
        Projection store of the sector.
    climate : str or Path
        Temperature file.
    econ : str or Path
        Income store.
    weights : str or Path
        Folder of the SMME weights tables.
    out : str or Path
        Folder to write the tables in.
    years : tuple of int, optional
        First and last year, those of the sector if not given.
    absent_as_zero : bool
        Give the weight 0 to a climate model the weights tables do not list.
    workers : int
        Processes that check the leaves, and that build scenarios at the same time.
    prices : str or Path, optional
        Prices file, for a layer valued at prices.

    Returns
    -------
    dict
        The entry of each table by its file name, as written beside it.
    """
    names = table_files(target)
    module = SECTORS[sector]
    if layer not in module.LAYERS:
        raise ValueError(f"The sector {sector} has the layers {module.LAYERS}, not {layer}")
    first, last = years or module.YEARS
    year_list = list(range(first, last + 1))
    if prices is not None and not hasattr(module, "price_table"):
        raise ValueError(f"The sector {sector} takes no prices")
    price_table = _of_sector(module, "price_table", layer, prices, year_list)
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)

    leaves, files, temperature, own_weights = plan_leaves(
        sector, layer, store, climate, weights, year_list, absent_as_zero, workers
    )
    used = leaves[leaves["usable"]]
    parts = out / f".parts.{os.getpid()}"
    parts.mkdir()
    try:
        prices_path = None
        if price_table is not None:
            prices_path = str(parts / "prices.parquet")
            price_table.to_parquet(prices_path, index=False)

        jobs = []
        for key, members in used.groupby(SCENARIO_KEYS, sort=True):
            scenario = dict(zip(SCENARIO_KEYS, key))
            members = members.sort_values(["gcm", "batch"], ignore_index=True)
            own = temperature[temperature["rcp"] == scenario["rcp"]]
            series = {
                gcm: [rows.set_index("year")[name].reindex(year_list).to_numpy(dtype=float)
                      for name in TEMPERATURES]
                for gcm, rows in own.groupby("gcm")
            }
            # The temperature of the scenario: its climate models with their weights, each
            # where it has a value
            weight_of = members.drop_duplicates("gcm").set_index("gcm")["weight"]
            num, den = np.zeros((2, len(year_list))), np.zeros((2, len(year_list)))
            for gcm, weight in weight_of.items():
                if not weight > 0:
                    continue
                for k in range(2):
                    finite = np.isfinite(series[gcm][k])
                    num[k] += np.where(finite, weight * series[gcm][k], 0.0)
                    den[k] += np.where(finite, weight, 0.0)
            with np.errstate(invalid="ignore", divide="ignore"):
                weighted = np.where(den > 0, num / np.where(den > 0, den, 1.0), np.nan)
            jobs.append((
                sector, layer, target, scenario,
                members[["batch", "gcm", "leaf", "weight"]], year_list, str(econ), series,
                weighted, prices_path, str(parts),
            ))
        if workers > 1 and len(jobs) > 1:
            context = multiprocessing.get_context("spawn")
            n_workers = min(workers, len(jobs))
            with ProcessPoolExecutor(max_workers=n_workers, mp_context=context) as pool:
                done = list(pool.map(_scenario, jobs))
        else:
            done = [_scenario(job) for job in jobs]

        sources = {
            "climate": {"path": str(climate), "sha256": sha256_of(climate)},
            "econ": {"path": str(econ), "sha256": sha256_of(econ)},
            "weights": {
                rcp: {"path": str(table), "sha256": sha256_of(table)}
                for rcp, table in (
                    (rcp, Path(weights) / WEIGHTS_FILE.format(rcp=rcp))
                    for rcp in sorted(leaves["rcp"].unique())
                )
            },
        }
        if own_weights:
            sources["weights_of_sector"] = own_weights
        if price_table is not None:
            sources["prices"] = {"path": str(prices), "sha256": sha256_of(prices)}
        kinds = {"means": {"ir": MEANS_FILES["ir"], "country": MEANS_FILES["country"]},
                 "country-draws": {"country": COUNTRY_DRAWS_FILE}}[target]
        entries = {}
        for kind, name in kinds.items():
            with_rows = [one for one in done if one["rows"][kind] > 0]
            rows, table_columns = _join([one["paths"][kind] for one in with_rows], out / name)
            entry = {
                "table": name,
                "target": target,
                "resolution": kind,
                "sector": sector,
                "layer": layer,
                "rows": rows,
                "columns": table_columns,
                "outcomes": {
                    column: module.VARIABLES[variable]
                    for column, variable in module.COLUMNS[layer].items()
                },
                "units": module.UNITS[layer],
                "years": [first, last],
                "temperature_reference_period": list(REFERENCE_PERIOD),
                "store": str(store),
                "files": files,
                "leaves": int(len(leaves)),
                "leaves_used": int(len(used)),
                "leaves_not_used": (
                    leaves.loc[~leaves["usable"], "reason"].value_counts().to_dict()
                ),
                "scenarios": [
                    "{rcp} {ssp} {iam}".format(**one["scenario"]) for one in with_rows
                ],
                "regions": next(
                    one["countries" if kind == "country" else "regions"] for one in with_rows
                ),
                "sources": sources,
                "builder": {"flexdamage": __version__},
            }
            if kind == "country":
                entry["leaves_without_countries"] = sum(
                    one["leaves_without_countries"] for one in done
                )
            (out / f"{name}{ENTRY_SUFFIX}").write_text(json.dumps(entry, indent=2))
            entries[name] = entry
            logger.info(
                f"{out / name}: {rows} rows, {len(with_rows)} scenarios, "
                f"{entry['leaves_used']} of {entry['leaves']} leaves"
            )
    finally:
        shutil.rmtree(parts, ignore_errors=True)
    return entries
