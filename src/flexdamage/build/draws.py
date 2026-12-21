"""
Builder of the inputs on every draw of a projection.

A projection store is a tree of leaves, batch/rcp/climate model/growth
model/ssp. The fits by impact region on every draw read the leaves themselves,
so their input is not a table of rows but a draws folder that says which
leaves to read and holds what else a row needs:

    leaves.parquet       one row per leaf: batch, rcp, gcm, iam, ssp, its folder,
                         its group (the leaves of one rcp and climate model
                         share their temperature, and are read as one task),
                         whether it is used and why not, the weight of its
                         climate model (missing if no leaf of the model is
                         used), and its own weight: that of its model
                         over the leaves of the model in its scenario (rcp, ssp
                         and iam), so that a model keeps its weight however
                         many batches it has. The build stops if a model
                         with a weight has no leaf to use in a scenario: the
                         weights of a scenario add up to those of its table
    temperature.parquet  rcp, gcm, year, the temperature anomaly as the
                         temperature file has it and on the reference period
    economics.parquet    ssp, iam, year, region, gdppc and pop, on the regions
                         of the leaves
    regions.parquet      the regions in the order of the arrays of a leaf, with
                         their country and what else the leaves say of a region
                         (the trading group of agriculture valued)
    prices.parquet       country, year and the price of each fuel, for a layer
                         valued at prices (energy)
    draws.json           the entry of the folder: sector, layer, outcomes, units,
                         years, counts, and the sources with their sha256

The builder writes the path it is told, with no date in a name.

A config reads a draws folder with data.format draws and the sums backend:
data.source is the folder, columns.y one of its outcomes, columns.temperature a
column of temperature.parquet, and the weight of a row is its population times
the weight of its leaf. draws_tasks gives the tasks of the rounds, one per group,
which stream their leaves: the rows are never stored.

Command:
    flexdamage-build SECTOR --layer LAYER [--target ir-draws] --store DIR
        --climate CSV --econ ZARR --weights DIR --out DIR [--workers N]
        [--absent-as-zero] [--years FIRST LAST] [--prices FILE]

With --target means or country-draws the command writes tables instead: see
build.tables.
"""

import argparse
import hashlib
import json
import logging
import multiprocessing
import os
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple, Union

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from .. import __version__
from .covariates import (
    REFERENCE_PERIOD,
    WEIGHTS_FILE,
    country_of,
    income_labels,
    read_climate,
    read_income,
    read_model_weights,
    read_weights_table,
    temperature_table,
)
from .leaves import read_leaf
from .sectors import SECTORS

logger = logging.getLogger(__name__)

LEAF_KEYS = ["batch", "rcp", "gcm", "iam", "ssp"]
DRAWS_FILES = ["leaves.parquet", "temperature.parquet", "economics.parquet", "regions.parquet",
               "draws.json"]
PRICES_FILE = "prices.parquet"


def _folders(path: Path) -> List[str]:
    """Return the names of the folders of a folder, sorted, hidden ones left out."""
    try:
        return sorted(
            entry.name for entry in os.scandir(path)
            if entry.is_dir() and not entry.name.startswith(".")
        )
    except OSError:
        return []


def list_leaves(store: Union[str, Path], files: Sequence[str]) -> pd.DataFrame:
    """
    List the leaves of a projection store.

    Parameters
    ----------
    store : str or Path
        Root of the tree, which holds the batch folders.
    files : sequence of str
        Files a leaf must have.

    Returns
    -------
    pandas.DataFrame
        One row per leaf: batch, rcp, gcm, iam, ssp, leaf (its folder) and
        complete (whether it has every file).
    """
    rows = []
    store = Path(store)
    for batch in (name for name in _folders(store) if name.startswith("batch")):
        for rcp in _folders(store / batch):
            for gcm in _folders(store / batch / rcp):
                for iam in _folders(store / batch / rcp / gcm):
                    for ssp in _folders(store / batch / rcp / gcm / iam):
                        leaf = store / batch / rcp / gcm / iam / ssp
                        complete = all((leaf / name).exists() for name in files)
                        rows.append([batch, rcp, gcm, iam, ssp, str(leaf), complete])
    return pd.DataFrame(rows, columns=LEAF_KEYS + ["leaf", "complete"])


def _of_sector(module, name: str, *args):
    """
    Return what a sector gives for a store that is not a tree of leaf folders, or None.

    A sector module may define list_leaves(store, layer), leaf_regions(leaf, layer) and
    leaf_files(leaf, layer). Each returns None for a layer whose leaves are folders. It
    may also define store_files(store, layer), for files named after the store,
    region_columns(leaf, layer), for what the leaves say of a region beside its label, and
    price_table(layer, prices, years), for a layer valued at prices.
    """
    function = getattr(module, name, None)
    return function(*args) if function else None


def _check(args) -> Optional[str]:
    """Check one leaf in a worker process."""
    sector, leaf, layer, years = args
    try:
        return SECTORS[sector].check_leaf(leaf, layer, years)
    except Exception as error:
        return f"{type(error).__name__}: {error}"


def sha256_of(path: Union[str, Path]) -> str:
    """Return the sha256 of a file, or of the names and contents of the files of a folder."""
    path = Path(path)
    digest = hashlib.sha256()
    files = [path] if path.is_file() else sorted(p for p in path.rglob("*") if p.is_file())
    for file in files:
        if path.is_dir():
            digest.update(str(file.relative_to(path)).encode())
        with open(file, "rb") as f:
            for block in iter(lambda: f.read(1 << 20), b""):
                digest.update(block)
    return digest.hexdigest()


def plan_leaves(
    sector: str,
    layer: str,
    store: Union[str, Path],
    climate: Union[str, Path],
    weights: Union[str, Path],
    years: Sequence[int],
    absent_as_zero: bool = False,
    workers: int = 1,
) -> Tuple[pd.DataFrame, List[str], pd.DataFrame, Dict]:
    """
    List the leaves of a store, say which of them are used, and give each its weight.

    A leaf is used when its scenario is one the sector fits, the sector finds
    its files in order, and its climate model has a temperature series. The
    build stops when a climate model with a weight has no leaf to use in a
    scenario of the store.

    Parameters
    ----------
    sector : str
        Sector, one of SECTORS.
    layer : str
        Layer of the sector.
    store : str or Path
        Projection store of the sector.
    climate : str or Path
        Temperature file.
    weights : str or Path
        Folder of the SMME weights tables.
    years : sequence of int
        Years of the outcomes.
    absent_as_zero : bool
        Give the weight 0 to a climate model the weights tables do not list.
    workers : int
        Processes that check the leaves.

    Returns
    -------
    tuple
        The leaves (batch, rcp, gcm, iam, ssp, leaf, complete, reason, weight,
        group, usable, leaf_weight), the files of a leaf, the temperature of
        the climate models of each scenario, and the weights the sector lays
        over those of the tables.
    """
    module = SECTORS[sector]
    year_list = list(years)
    # The leaves, and which of them hold every year of their files
    files = list(_of_sector(module, "store_files", store, layer) or module.FILES[layer])
    leaves = _of_sector(module, "list_leaves", store, layer)
    if leaves is None:
        leaves = list_leaves(store, files)
    if leaves.empty:
        raise ValueError(f"No leaf under {store}")
    scenarios = getattr(module, "SCENARIOS", {})
    in_scenarios = np.zeros(len(leaves), dtype=bool)
    for allowed in [scenarios] if isinstance(scenarios, dict) else scenarios:
        in_set = np.ones(len(leaves), dtype=bool)
        for key, values in allowed.items():
            in_set &= leaves[key].isin(values).to_numpy()
        in_scenarios |= in_set
    jobs = [(sector, leaf, layer, year_list) for leaf in leaves.loc[in_scenarios, "leaf"]]
    if workers > 1:
        context = multiprocessing.get_context("spawn")
        with ProcessPoolExecutor(max_workers=workers, mp_context=context) as pool:
            reasons = list(pool.map(_check, jobs, chunksize=16))
    else:
        reasons = [_check(job) for job in jobs]
    leaves["reason"] = "scenario not used"
    leaves.loc[in_scenarios, "reason"] = reasons

    # Temperature of the climate models of each scenario, and their weights
    models = {rcp: sorted(rows["gcm"].unique()) for rcp, rows in leaves.groupby("rcp")}
    temperature = temperature_table(read_climate(climate), models, year_list)
    with_series = set(zip(temperature["rcp"], temperature["gcm"]))
    no_series = [(rcp, gcm) not in with_series for rcp, gcm in zip(leaves["rcp"], leaves["gcm"])]
    leaves.loc[np.array(no_series) & leaves["reason"].isna(), "reason"] = "no temperature series"
    # A climate model needs a weight only if one of its leaves can be used
    with_leaves = leaves[leaves["reason"].isna()].groupby("rcp")["gcm"].unique()
    weight_of = {
        (rcp, gcm): weight
        for rcp, names in with_leaves.items()
        for gcm, weight in read_model_weights(weights, rcp, sorted(names), absent_as_zero).items()
    }
    # A sector may lay its own weights over those of the tables
    own_weights = getattr(module, "MODEL_WEIGHTS", {})
    for rcp, gcm in weight_of:
        weight_of[rcp, gcm] = own_weights.get(rcp, {}).get(gcm.lower(), weight_of[rcp, gcm])
    leaves["weight"] = [weight_of.get(key, np.nan) for key in zip(leaves["rcp"], leaves["gcm"])]
    leaves["group"] = leaves["rcp"] + "__" + leaves["gcm"]
    leaves["usable"] = leaves["reason"].isna()
    # A climate model keeps its weight however many leaves it has in a scenario
    in_model = leaves[leaves["usable"]].groupby(["rcp", "ssp", "iam", "gcm"])["leaf"]
    leaves["leaf_weight"] = leaves["weight"] / in_model.transform("size")
    used = leaves[leaves["usable"]]
    if used.empty:
        first_reason = leaves["reason"].iloc[0]
        raise ValueError(f"No leaf under {store} can be used, the first: {first_reason}")

    # A climate model with a weight must have a leaf to use in every scenario of the store.
    # Its weight is not shared among the others
    tables = {}
    for rcp in sorted(leaves.loc[in_scenarios, "rcp"].unique()):
        own = own_weights.get(rcp, {})
        table = read_weights_table(weights, rcp)
        tables[rcp] = {gcm: own.get(gcm, weight) for gcm, weight in table.items()}
    lacking = []
    scenarios_of_store = leaves[in_scenarios].groupby(["rcp", "ssp", "iam"])
    for (rcp, ssp, iam), rows in scenarios_of_store:
        names = rows["gcm"].str.lower()
        with_leaf = set(names[rows["usable"]])
        for gcm, weight in sorted(tables[rcp].items()):
            if weight > 0 and gcm not in with_leaf:
                reasons = rows.loc[names == gcm, "reason"]
                said = "no leaf"
                if len(reasons):
                    said = f"{len(reasons)} leaves, the first: {reasons.iloc[0]}"
                lacking.append((f"{rcp} {ssp} {iam}", f"{gcm} (weight {weight:g}, {said})"))
    if lacking:
        n_scenarios = len({scenario for scenario, _ in lacking})
        lines = [f"  {scenario}: {model}" for scenario, model in lacking[:12]]
        if len(lacking) > len(lines):
            lines.append(f"  and {len(lacking) - len(lines)} more")
        raise ValueError(
            f"In {n_scenarios} of the {scenarios_of_store.ngroups} scenarios of {store} a climate "
            "model with a weight has no leaf that can be used. Its weight is not shared among "
            "the other models, so the build stops:\n" + "\n".join(lines)
        )
    return leaves, files, temperature, own_weights


def build_ir_draws(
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
) -> Dict:
    """
    Write the draws folder of one sector and layer.

    Parameters
    ----------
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
        Draws folder to write.
    years : tuple of int, optional
        First and last year, those of the sector if not given.
    absent_as_zero : bool
        Give the weight 0 to a climate model the weights tables do not list.
    workers : int
        Processes that check the leaves.
    prices : str or Path, optional
        Prices file, for a layer valued at prices.

    Returns
    -------
    dict
        The entry of the folder, as written to draws.json.
    """
    module = SECTORS[sector]
    if layer not in module.LAYERS:
        raise ValueError(f"The sector {sector} has the layers {module.LAYERS}, not {layer}")
    first, last = years or module.YEARS
    year_list = list(range(first, last + 1))
    # The prices of a layer valued at prices, on the years of the outcomes
    if prices is not None and not hasattr(module, "price_table"):
        raise ValueError(f"The sector {sector} takes no prices")
    price_table = _of_sector(module, "price_table", layer, prices, year_list)
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)

    leaves, files, temperature, own_weights = plan_leaves(
        sector, layer, store, climate, weights, year_list, absent_as_zero, workers
    )
    used = leaves[leaves["usable"]]

    # The regions, in the order of the arrays of a leaf
    regions = _of_sector(module, "leaf_regions", used["leaf"].iloc[0], layer)
    if regions is None:
        regions = read_leaf(Path(used["leaf"].iloc[0]) / files[0], [], [first])[0]
    region_table = pd.DataFrame({
        "position": np.arange(len(regions), dtype="int32"),
        "region": regions,
        "country": [country_of(region) for region in regions],
    })
    more = _of_sector(module, "region_columns", used["leaf"].iloc[0], layer) or {}
    for name, values in more.items():
        region_table[name] = values

    # Income and population of each scenario and growth model of the leaves, on those regions
    schema = pa.schema([("ssp", pa.string()), ("iam", pa.string()), ("year", pa.int32()),
                        ("region", pa.string()), ("gdppc", pa.float32()), ("pop", pa.float32())])
    labels = income_labels(econ)
    part = out / f"economics.parquet.{os.getpid()}.tmp"
    with pq.ParquetWriter(part, schema, compression="zstd") as writer:
        for ssp, iam in sorted(set(zip(used["ssp"], used["iam"]))):
            if ssp not in labels["ssp"] or iam not in labels["iam"]:
                raise ValueError(f"{econ} has no income for {ssp} and {iam}")
            store_regions, gdppc, pop = read_income(econ, ssp, iam, year_list)
            where = {region: k for k, region in enumerate(store_regions)}
            at = np.array([where.get(region, -1) for region in regions])
            columns = []
            for values in (gdppc, pop):
                on_regions = np.where(at[None, :] >= 0, values[:, np.maximum(at, 0)], np.nan)
                columns.append(on_regions.astype("float32").ravel())
            n = len(year_list) * len(regions)
            writer.write_table(pa.table({
                "ssp": pa.array([ssp] * n),
                "iam": pa.array([iam] * n),
                "year": np.repeat(np.asarray(year_list, dtype="int32"), len(regions)),
                "region": pa.array(np.tile(regions, len(year_list))),
                "gdppc": columns[0],
                "pop": columns[1],
            }, schema=schema))
    os.replace(part, out / "economics.parquet")

    leaves.to_parquet(out / "leaves.parquet", index=False)
    temperature.to_parquet(out / "temperature.parquet", index=False)
    region_table.to_parquet(out / "regions.parquet", index=False)
    if price_table is not None:
        price_table.to_parquet(out / PRICES_FILE, index=False)
    elif (out / PRICES_FILE).exists():
        (out / PRICES_FILE).unlink()

    entry = {
        "sector": sector,
        "layer": layer,
        "outcomes": {
            column: module.VARIABLES[name] for column, name in module.COLUMNS[layer].items()
        },
        "units": module.UNITS[layer],
        "per_person": module.PER_PERSON[layer],
        "years": [first, last],
        "temperature_reference_period": list(REFERENCE_PERIOD),
        "store": str(store),
        "files": files,
        "leaves": int(len(leaves)),
        "leaves_used": int(len(used)),
        "leaves_not_used": leaves.loc[~leaves["usable"], "reason"].value_counts().to_dict(),
        "groups": int(used["group"].nunique()),
        "regions": int(len(regions)),
        "sources": {
            "climate": {"path": str(climate), "sha256": sha256_of(climate)},
            "econ": {"path": str(econ), "sha256": sha256_of(econ)},
            "weights": {
                rcp: {"path": str(table), "sha256": sha256_of(table)}
                for rcp, table in (
                    (rcp, Path(weights) / WEIGHTS_FILE.format(rcp=rcp))
                    for rcp in sorted(leaves["rcp"].unique())
                )
            },
        },
        "builder": {"flexdamage": __version__},
    }
    if own_weights:
        entry["sources"]["weights_of_sector"] = own_weights
    if price_table is not None:
        entry["sources"]["prices"] = {"path": str(prices), "sha256": sha256_of(prices)}
    (out / "draws.json").write_text(json.dumps(entry, indent=2))
    logger.info(
        f"Draws folder {out}: {entry['leaves_used']} of {entry['leaves']} leaves in "
        f"{entry['groups']} groups, {entry['regions']} regions"
    )
    return entry


@dataclass(frozen=True)
class DrawsTask:
    """
    A task of the rounds whose rows are the leaves of one group of a draws folder.

    The leaves are read one after the other and handed to DuckDB as they come,
    with their temperature, income and population beside the outcome.
    """

    name: str
    folder: str
    outcome: str
    temperature: str
    scenario_columns: Tuple[str, ...] = ()
    cluster: Optional[str] = None

    def _entry(self) -> Dict:
        return json.loads((Path(self.folder) / "draws.json").read_text())

    def _leaves(self) -> pd.DataFrame:
        leaves = pd.read_parquet(Path(self.folder) / "leaves.parquet")
        leaves = leaves[leaves["usable"] & (leaves["group"] == self.name)]
        return leaves.sort_values(LEAF_KEYS, ignore_index=True)

    def inputs(self) -> List[List]:
        """Return the files of the leaves of the group with their sizes and modification times."""
        entry = self._entry()
        module = SECTORS[entry["sector"]]
        out, seen = [], set()
        for leaf in self._leaves()["leaf"]:
            files = _of_sector(module, "leaf_files", leaf, entry["layer"])
            if files is None:
                files = [Path(leaf) / name for name in entry["files"]]
            for path in files:
                if str(path) not in seen:
                    seen.add(str(path))
                    stat = os.stat(path)
                    out.append([str(path), stat.st_size, stat.st_mtime_ns])
        return out

    def open(self, con) -> None:
        """Make the rows of the leaves of the group the relation 'standardized'."""
        entry = self._entry()
        module = SECTORS[entry["sector"]]
        layer = entry["layer"]
        years = list(range(entry["years"][0], entry["years"][1] + 1))
        folder = Path(self.folder)
        leaves = self._leaves()
        leaves["leaf_id"] = np.arange(len(leaves), dtype="int32")
        regions = pd.read_parquet(folder / "regions.parquet").sort_values("position")
        labels = regions["region"].to_numpy(dtype=str)
        n, n_rows = len(labels), len(labels) * len(years)

        # The leaves of a group share their scenario and climate model, so their temperature
        temperature = pd.read_parquet(folder / "temperature.parquet")
        rcp, gcm = leaves["rcp"].iloc[0], leaves["gcm"].iloc[0]
        own = temperature[(temperature["rcp"] == rcp) & (temperature["gcm"] == gcm)]
        by_year = own.set_index("year")[self.temperature].reindex(years).to_numpy(dtype=float)

        # Income and population of each ssp and growth model of the group, as arrays by
        # year and region in the order of the leaves. The table is read one scenario at a
        # time with its regions as a dictionary, so that no column of labels is held
        position = {label: k for k, label in enumerate(labels)}
        income = {}
        for ssp, iam in sorted(set(zip(leaves["ssp"], leaves["iam"]))):
            rows = pq.read_table(
                folder / "economics.parquet",
                columns=["year", "region", "gdppc", "pop"],
                filters=[("ssp", "=", ssp), ("iam", "=", iam)],
                read_dictionary=["region"],
            )
            region = rows["region"].unify_dictionaries().combine_chunks()
            of_label = np.array(
                [position.get(label, -1) for label in region.dictionary.to_pylist()], dtype="int64"
            )
            where = of_label[region.indices.to_numpy(zero_copy_only=False)]
            year = rows["year"].to_numpy().astype("int64") - years[0]
            keep = (where >= 0) & (year >= 0) & (year < len(years))
            at = year[keep] * n + where[keep]
            arrays = []
            for name in ("gdppc", "pop"):
                values = np.full(n_rows, np.nan, dtype="float32")
                values[at] = rows[name].to_numpy()[keep]
                arrays.append(pa.array(values))
            income[ssp, iam] = arrays

        # The columns that every leaf of the group shares are made once. What is one value
        # for a leaf (its weight, its scenario, its cluster) is a dictionary of that value
        # over an index of zeros, so that the stream needs no join (DuckDB does not know the
        # length of a stream and would hash all of it) and a leaf adds only its outcome to
        # the memory of the task: some versions of DuckDB hold every batch of a stream until
        # the query ends
        tiled = pa.array(np.tile(np.arange(n, dtype="int32"), len(years)))
        zeros = pa.array(np.zeros(n_rows, dtype="int32"))
        text = pa.dictionary(pa.int32(), pa.string())
        number = pa.dictionary(pa.int32(), pa.float64())
        region = pa.DictionaryArray.from_arrays(tiled, pa.array(labels))
        # What the cluster is of a region: its country, or another column of the regions
        of_region = self.cluster if self.cluster in regions.columns else "country"
        area = pa.DictionaryArray.from_arrays(
            tiled, pa.array(regions[of_region].to_numpy(dtype=str))
        )
        year = pa.array(np.repeat(np.asarray(years, dtype="int32"), n))
        temperature_column = pa.array(np.repeat(by_year, n))
        by_leaf = [name for name in ("scenario", "cluster")
                   if (name == "scenario" and self.scenario_columns)
                   or (name == "cluster" and self.cluster in LEAF_KEYS)]
        # The outcome in 32 bits as the files of the leaves hold it, but for a layer whose
        # store holds 64
        outcome_type = pa.float64() if layer in getattr(module, "FLOAT64", ()) else pa.float32()
        schema = pa.schema(
            [("region", text), ("area", text), ("year", pa.int32()), ("T", pa.float64()),
             ("y", outcome_type), ("gdppc", pa.float32()), ("pop", pa.float32()),
             ("leaf_weight", number)] + [(name, text) for name in by_leaf]
        )
        outcome = module.COLUMNS[layer][self.outcome]
        # A layer valued at prices reads those of the folder
        more = {"prices": str(folder / PRICES_FILE)} if "prices" in entry["sources"] else {}

        def batches():
            for leaf in leaves.itertuples():
                # The labels of the regions are read in the first leaf of the group: reading
                # them takes far more reads of a file than its values. The others must hold
                # as many regions
                first = leaf.leaf_id == 0
                leaf_regions, values = module.leaf_values(
                    leaf.leaf, layer, years, [outcome], labels=first, **more
                )
                same = np.array_equal(leaf_regions, labels) if first else True
                if not same or values[outcome].shape[1] != n:
                    raise ValueError(f"{leaf.leaf} does not list the regions of {folder}")
                gdppc, pop = income[leaf.ssp, leaf.iam]
                constants = {
                    "scenario": "_".join(str(getattr(leaf, c)) for c in self.scenario_columns),
                    "cluster": str(getattr(leaf, self.cluster)) if "cluster" in by_leaf else "",
                }
                yield pa.record_batch(
                    [region, area, year, temperature_column,
                     pa.array(values[outcome].ravel()), gdppc, pop,
                     pa.DictionaryArray.from_arrays(
                         zeros, pa.array([leaf.leaf_weight], type=pa.float64()))]
                    + [pa.DictionaryArray.from_arrays(zeros, pa.array([constants[name]]))
                       for name in by_leaf],
                    schema=schema,
                )

        con.register("leaf_rows", pa.RecordBatchReader.from_batches(schema, batches()))

        if entry["per_person"]:
            # A total of the region, put per person with the rule of the inputs on means
            y = ("CASE WHEN r.pop > 0 AND ISFINITE(r.pop) AND ISFINITE(r.y) "
                 "THEN CAST(r.y AS DOUBLE) / CAST(r.pop AS DOUBLE) END")
        else:
            y = "CAST(r.y AS DOUBLE)"
        scenario = "CAST(NULL AS VARCHAR)"
        if self.scenario_columns:
            scenario = "CAST(r.scenario AS VARCHAR)"
        if self.cluster is None:
            cluster = "CAST(NULL AS VARCHAR)"
        else:
            cluster = f"CAST(r.{'cluster' if self.cluster in LEAF_KEYS else 'area'} AS VARCHAR)"
        con.execute(f"""
            CREATE OR REPLACE VIEW standardized AS
            SELECT
                region, year, y, T, log_income, w,
                CAST(NULL AS DOUBLE) AS sdev,
                scenario,
                CASE WHEN y >= 0 THEN 1 ELSE -1 END AS y_sign,
                cluster,
                CAST(NULL AS DOUBLE) AS T_comparison
            FROM (
                SELECT
                    CAST(r.region AS VARCHAR) AS region,
                    r.year AS year,
                    {y} AS y,
                    r.T AS T,
                    CASE WHEN r.gdppc > 0 THEN LN(CAST(r.gdppc AS DOUBLE)) END AS log_income,
                    CAST(r.pop AS DOUBLE) * CAST(r.leaf_weight AS DOUBLE) AS w,
                    {scenario} AS scenario,
                    {cluster} AS cluster
                FROM leaf_rows r
            )
            WHERE ISFINITE(y) AND ISFINITE(T) AND ISFINITE(log_income) AND ISFINITE(w) AND w > 0
        """)


def draws_tasks(config) -> List[DrawsTask]:
    """
    Return the tasks of the rounds for a config that reads a draws folder: one per group.

    Parameters
    ----------
    config : RunConfig
        Config with data.format draws and data.source a draws folder.
    """
    folder = Path(config.data.source)
    if not (folder / "draws.json").exists():
        raise ValueError(f"{folder} is not a draws folder: it has no draws.json")
    entry = json.loads((folder / "draws.json").read_text())
    columns = config.data.columns
    temperatures = pq.read_schema(folder / "temperature.parquet").names
    fixed = {"income": "gdppc", "weight": "pop", "region": "region", "year": "year"}
    problems = [
        f"columns.{key} must be {value}" for key, value in fixed.items()
        if getattr(columns, key) != value
    ]
    if columns.y not in entry["outcomes"]:
        problems.append(f"columns.y must be one of {sorted(entry['outcomes'])}")
    if columns.temperature not in temperatures or not columns.temperature.startswith("temp"):
        problems.append("columns.temperature must be a temperature column of the folder")
    if not set(columns.scenario_columns) <= set(LEAF_KEYS):
        problems.append(f"columns.scenario_columns must be among {LEAF_KEYS}")
    of_region = [
        name for name in pq.read_schema(folder / "regions.parquet").names
        if name not in ("position", "region")
    ]
    if columns.cluster is not None and columns.cluster not in of_region + LEAF_KEYS:
        problems.append(f"columns.cluster must be among {of_region + LEAF_KEYS}")
    if columns.sdev is not None or config.data.income_is_log:
        problems.append("a draws folder takes no columns.sdev and no income_is_log")
    if problems:
        raise ValueError(
            f"The config does not fit the draws folder {folder}: " + "; ".join(problems)
        )

    leaves = pd.read_parquet(folder / "leaves.parquet")
    groups = sorted(leaves.loc[leaves["usable"], "group"].unique())
    return [
        DrawsTask(
            name=group,
            folder=str(folder),
            outcome=columns.y,
            temperature=columns.temperature,
            scenario_columns=tuple(columns.scenario_columns),
            cluster=columns.cluster,
        )
        for group in groups
    ]


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Build an input of a sector from its projection store, from the command line."""
    from ..utils import setup_logging

    parser = argparse.ArgumentParser(
        prog="flexdamage-build",
        description="Build the inputs of a sector from its projection store.",
    )
    parser.add_argument("sector", choices=sorted(SECTORS))
    parser.add_argument("--layer", required=True, choices=["physical", "valued"])
    parser.add_argument("--target", default="ir-draws",
                        choices=["ir-draws", "means", "country-draws"],
                        help="what to build: the draws folder, the tables on means, or the table "
                             "by country on every draw")
    parser.add_argument("--store", required=True, help="projection store of the sector")
    parser.add_argument("--climate", required=True, help="temperature file")
    parser.add_argument("--econ", required=True, help="income store")
    parser.add_argument("--weights", required=True, help="folder of the SMME weights tables")
    parser.add_argument("--out", required=True, help="folder to write")
    parser.add_argument("--years", type=int, nargs=2, metavar=("FIRST", "LAST"))
    parser.add_argument("--absent-as-zero", action="store_true",
                        help="weight 0 for a climate model the weights tables do not list")
    parser.add_argument("--prices", help="prices file, for a layer valued at prices")
    parser.add_argument("--workers", type=int, default=1,
                        help="processes that check the leaves and build the tables")
    args = parser.parse_args(argv)
    setup_logging()
    places = (args.sector, args.layer, args.store, args.climate, args.econ, args.weights, args.out)
    options = dict(
        years=tuple(args.years) if args.years else None,
        absent_as_zero=args.absent_as_zero, workers=args.workers, prices=args.prices,
    )
    if args.target == "ir-draws":
        build_ir_draws(*places, **options)
    else:
        # The tables on means and by country on every draw
        from .tables import build_tables

        build_tables(args.target, *places, **options)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
