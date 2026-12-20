"""
Estimation in rounds over partial sums.

Every step of the estimation depends on the rows only through sums, so the
rows are read in tasks that never hold them: a task maps its rows to a small
table of partial sums with one query, and a reduce adds the partials of all
the tasks and solves. Four rounds, each needing the result of the one before:

    a   histogram of abs(y) for the trim, weighted means by year and scenario
        for the global fit, counts and sums of T by region
    b   sums by cell for gamma, the rows at the trim threshold kept apart
    c   sums by region for each gamma quantile, and the scores of the rows
        for the HC1 standard error
    d   sums of the residuals by region and gamma quantile for rho, zeta, eta

A task is anything with a name, the list of the files it reads (inputs) and a
method that makes its rows the relation 'standardized' of a DuckDB connection
(open). The rows have the columns of the standardized parquet. TableTask is a
standardized parquet. The tasks of a draws folder (build.draws) stream the
leaves of a projection, which is why the map of a round is one query: the rows
pass once.

The run folder holds, per round, partials/<task>.parquet with its record
<task>.json, the reduced tables and result.json. A round whose result is
there with the same settings is not run again, nor is the map of a task whose
partial is there and whose inputs did not change. The reduce stops when a
partial is missing, when the inputs of a task differ from those of round a,
or when the counts of the rounds disagree.

Rounds a and b and the map of round c do not depend on the constraints of the
regional fit, so fits of one dataset that differ in their constraints share
them in one run folder: 'sums' runs them once, and each fit then runs the
reduce of round c and round d in a folder of its own, c/<key> and d/<key>,
named by the key of its reduce of round c. Two such fits can run at the same
time.

The trim threshold is the one of the query path, PERCENTILE_CONT of abs(y),
found without a sort of the rows: round a counts the rows in bins of the bits
of abs(y) (the exponent and the first 12 bits of the mantissa), which gives
the bins of the two ranks the percentile lies between. Round b keeps the rows
of those bins apart by their value, and its reduce reads the two order
statistics off them.

Commands:
    flexdamage-rounds run CONFIG [--run-dir DIR] [--workers N] [--keep]
    flexdamage-rounds sums CONFIG --run-dir DIR [--workers N] [--keep]
    flexdamage-rounds map CONFIG --run-dir DIR --round R --task NAME
    flexdamage-rounds reduce CONFIG --run-dir DIR --round R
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
from typing import Dict, List, Optional, Sequence

import duckdb
import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from .. import __version__
from ..config import RunConfig
from ..utils import DUCKDB_SHARE, available_cpus, memory_limit_gb
from .cells import fit_cells, hc1_standard_error
from .errors import error_terms_from_sums, global_residuals_from_means
from .gamma import _compute_quantiles, apply_gamma_settings
from .regional import fit_regional_from_sums

logger = logging.getLogger(__name__)

ROUNDS = ("a", "b", "c", "d")

# The least memory a worker of the pool is given, in GB, of which DuckDB has its share and
# the rest is for the arrays of the task. With less than this for each, fewer workers run
# at the same time
MIN_WORKER_GB = 4.0

# Values of GROUPING(abs_bin, year, scenario, region) for the three tables of round a
KIND_BIN, KIND_MEANS, KIND_REGION = 7, 9, 14

# The rows of a task with abs(y) and its bin: the bits of the double less the last 40
ROWS = """(
    SELECT *, ABS(y) AS abs_y, (ABS(y)::BIT::BIGINT >> 40) AS abs_bin
    FROM standardized
)"""

CELL_SUMS = ["sum_w", "sum_wx", "sum_wy", "sum_wxx", "sum_wxy", "sum_wyy"]
REGION_SUMS = ["sum_T", "sum_T2", "sum_T3", "sum_T4"]
MEAN_SUMS = ["sum_w", "sum_wy", "sum_wT", "sum_wgdp"]
ERROR_SUMS = ["sum_r", "sum_g", "sum_rr", "sum_gg", "sum_rg", "sum_TE", "sum_TT", "sum_EE"]
ERROR_COLUMNS = ["n"] + ERROR_SUMS + ["min_r", "max_r"]

# Column of each partial whose sum is the number of rows the task read
ROWS_READ = {
    "a": f"SUM(n) FILTER (WHERE kind = {KIND_REGION})",
    "b": "SUM(n_all)",
    "c": "SUM(n)",
    "d": "SUM(n_all)",
}


@dataclass(frozen=True)
class TableTask:
    """A task whose rows are one standardized parquet."""

    name: str
    path: str

    def inputs(self) -> List[List]:
        """Return the file the task reads with its size and modification time."""
        stat = os.stat(self.path)
        return [[str(self.path), stat.st_size, stat.st_mtime_ns]]

    def open(self, con: duckdb.DuckDBPyConnection) -> None:
        """Make the rows of the task the relation 'standardized' of the connection."""
        con.execute(f"""
            CREATE OR REPLACE VIEW standardized AS
            SELECT * FROM read_parquet('{self.path}')
        """)


def _sql_a(settings: Dict) -> str:
    """Round a: one scan, three tables told apart by the column kind."""
    return f"""
        SELECT
            GROUPING(abs_bin, year, scenario, region) AS kind,
            abs_bin, year, scenario, region,
            COUNT(*) AS n,
            MIN(abs_y) AS min_abs_y,
            MAX(abs_y) AS max_abs_y,
            COUNT(*) FILTER (WHERE y = 0) AS n_zero,
            COUNT(*) FILTER (WHERE cluster IS NULL) AS n_no_cluster,
            FSUM(w) AS sum_w,
            FSUM(w * y) AS sum_wy,
            FSUM(w * T) AS sum_wT,
            FSUM(w * EXP(log_income)) AS sum_wgdp,
            FSUM(T) AS sum_T,
            FSUM(T * T) AS sum_T2,
            FSUM(T * T * T) AS sum_T3,
            FSUM(T * T * T * T) AS sum_T4
        FROM {ROWS}
        GROUP BY GROUPING SETS ((abs_bin), (year, scenario), (region))
    """


def _dependent(settings: Dict):
    """Return the expressions of the rows kept by the dependent variable and of its value."""
    if settings["log_abs"]:
        return "y <> 0", "LN(abs_y)"
    return "TRUE", "y"


def _sql_b(settings: Dict) -> str:
    """
    Round b: the sums of the gamma regression by cell.

    The band of a row says where its bin lies: 0 below the bins of the trim ranks (the
    row is trimmed, only counted), 1 in them (kept apart by its value), 2 above (in the
    sample).
    """
    if settings["bin_lo"] is None:
        band = "2"
    else:
        band = (f"CASE WHEN abs_bin < {settings['bin_lo']} THEN 0 "
                f"WHEN abs_bin <= {settings['bin_hi']} THEN 1 ELSE 2 END")
    kept, dependent = _dependent(settings)
    return f"""
        SELECT
            band,
            CASE WHEN band > 0 THEN y_sign END AS y_sign,
            CASE WHEN band > 0 THEN region END AS region,
            CASE WHEN band > 0 THEN T_bin END AS T_bin,
            CASE WHEN band > 0 THEN year END AS year,
            CASE WHEN band > 0 THEN cluster END AS cluster,
            CASE WHEN band = 1 THEN abs_y END AS abs_y,
            COUNT(*) AS n_all,
            COUNT(wk) AS n,
            FSUM(wk) AS sum_w,
            FSUM(wk * log_income) AS sum_wx,
            FSUM(wk * dep) AS sum_wy,
            FSUM(wk * log_income * log_income) AS sum_wxx,
            FSUM(wk * log_income * dep) AS sum_wxy,
            FSUM(wk * dep * dep) AS sum_wyy
        FROM (
            SELECT
                *,
                {band} AS band,
                CAST(FLOOR(T / {settings['temperature_bins']}) AS INTEGER) AS T_bin,
                CASE WHEN {kept} THEN w END AS wk,
                CASE WHEN {kept} THEN {dependent} END AS dep
            FROM {ROWS}
        )
        GROUP BY ALL
    """


def _cell_keys(settings: Dict) -> List[str]:
    """Return the columns of a cell of the gamma regression."""
    keys = (["y_sign"] if settings["include_sign"] else []) + ["region", "T_bin", "year"]
    return keys + (["cluster"] if settings["has_cluster"] else [])


def _sql_c(settings: Dict) -> str:
    """Round c: the sums of the regional fit for each gamma, and the scores of the sample."""
    kept, dependent = _dependent(settings)
    sample = kept if settings["tau"] is None else f"{kept} AND abs_y >= {settings['tau']}"
    on = " AND ".join(f"r.{key} = e.{key}" for key in _cell_keys(settings))
    gamma = settings["gamma"]
    normed, sums = [], []
    for q, value in enumerate(settings["gammas"]):
        normed.append(f"y * EXP(-({value}) * log_income) AS yn_{q}")
        sums.append(f"""
            FSUM(r.yn_{q}) AS sum_y_{q},
            FSUM(r.T * r.yn_{q}) AS sum_Ty_{q},
            FSUM(r.T * r.T * r.yn_{q}) AS sum_T2y_{q},
            FSUM(POWER(r.yn_{q}, 2)) AS sum_y2_{q}""")
    return f"""
        SELECT
            r.region,
            COUNT(*) AS n,{",".join(sums)},
            FSUM(CASE WHEN r.in_sample THEN POWER(
                r.w * (r.log_income - e.effect_x)
                * ((r.dep - e.effect_y) - ({gamma}) * (r.log_income - e.effect_x)), 2) END
            ) AS sum_scores
        FROM (
            SELECT
                *,
                CAST(FLOOR(T / {settings['temperature_bins']}) AS INTEGER) AS T_bin,
                CASE WHEN {kept} THEN {dependent} END AS dep,
                ({sample}) AS in_sample,
                {", ".join(normed)}
            FROM {ROWS}
        ) r
        LEFT JOIN read_parquet('{settings['effects']}') e ON {on}
        GROUP BY r.region
    """


def _sql_d(settings: Dict) -> str:
    """
    Round d: the sums of the error terms by region, for every gamma in one row.

    The parameters of a region and the global residuals of a year and scenario are
    joined once each, with a column per gamma, so that no join multiplies the rows.
    """
    gammas = range(len(settings["gammas"]))
    parameters = ", ".join(
        f"MAX(CASE WHEN q = {q} THEN {name} END) AS {name}_{q}"
        for q in gammas for name in ("intercept", "alpha", "beta")
    )
    resids = ", ".join(f"MAX(CASE WHEN q = {q} THEN global_resid END) AS g_{q}" for q in gammas)
    residuals, errors, valid, sums = [], [], [], []
    for q, value in enumerate(settings["gammas"]):
        residuals.append(f"""
                    (r.y * EXP(-({value}) * r.log_income))
                        - (p.intercept_{q} + p.alpha_{q} * r.T + p.beta_{q} * r.T * r.T)
                        AS resid_{q},
                    COALESCE(r.sdev, 0) * EXP(-({value}) * r.log_income) AS spread_{q},
                    g.g_{q}""")
        errors.append(f"SQRT(POWER(resid_{q}, 2) + POWER(spread_{q}, 2)) AS error_{q}")
        valid.append(
            f"(error_{q} IS NOT NULL AND ISFINITE(error_{q}) AND g_{q} IS NOT NULL) AS valid_{q}"
        )
        sums.append(f"""
            COUNT(CASE WHEN valid_{q} THEN 1 END) AS n_{q},
            FSUM(CASE WHEN valid_{q} THEN resid_{q} END) AS sum_r_{q},
            FSUM(CASE WHEN valid_{q} THEN g_{q} END) AS sum_g_{q},
            FSUM(CASE WHEN valid_{q} THEN resid_{q} * resid_{q} END) AS sum_rr_{q},
            FSUM(CASE WHEN valid_{q} THEN g_{q} * g_{q} END) AS sum_gg_{q},
            FSUM(CASE WHEN valid_{q} THEN resid_{q} * g_{q} END) AS sum_rg_{q},
            MIN(CASE WHEN valid_{q} THEN resid_{q} END) AS min_r_{q},
            MAX(CASE WHEN valid_{q} THEN resid_{q} END) AS max_r_{q},
            FSUM(CASE WHEN valid_{q} THEN T * error_{q} END) AS sum_TE_{q},
            FSUM(CASE WHEN valid_{q} THEN T * T END) AS sum_TT_{q},
            FSUM(CASE WHEN valid_{q} THEN error_{q} * error_{q} END) AS sum_EE_{q}""")
    return f"""
        SELECT
            region,
            COUNT(*) AS n_all,{",".join(sums)}
        FROM (
            SELECT *, {", ".join(valid)}
            FROM (
                SELECT *, {", ".join(errors)}
                FROM (
                    SELECT
                        r.region,
                        r.T,{",".join(residuals)}
                    FROM standardized r
                    LEFT JOIN (
                        SELECT region, {parameters}
                        FROM read_parquet('{settings['parameters']}') GROUP BY region
                    ) p ON r.region = p.region
                    LEFT JOIN (
                        SELECT year, scenario, {resids}
                        FROM read_parquet('{settings['global_resids']}') GROUP BY year, scenario
                    ) g ON r.year = g.year AND r.scenario IS NOT DISTINCT FROM g.scenario
                )
            )
        )
        GROUP BY region
    """


MAP_SQL = {"a": _sql_a, "b": _sql_b, "c": _sql_c, "d": _sql_d}


def _key(*parts) -> str:
    """Return a short digest of the settings a result depends on."""
    text = json.dumps(parts, sort_keys=True, default=str)
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def _write_json(path: Path, content: Dict) -> None:
    """Write a JSON file in one step, so that a file that is there is whole."""
    part = Path(f"{path}.{os.getpid()}.tmp")
    part.write_text(json.dumps(content, indent=2))
    os.replace(part, path)


def run_map(
    round_name: str,
    task,
    folder,
    settings: Dict,
    threads: Optional[int] = None,
    memory_gb: Optional[float] = None,
) -> Dict:
    """
    Map one task of one round: one query over its rows, written as a partial.

    Parameters
    ----------
    round_name : str
        Round, one of a, b, c, d.
    task
        Task with a name, inputs() and open(con).
    folder : str or Path
        Folder of the partials of the round.
    settings : dict
        Settings of the map of the round, with their key.
    threads : int, optional
        Threads of DuckDB, all the cores if not given.
    memory_gb : float, optional
        Memory limit of DuckDB in GB.

    Returns
    -------
    dict
        The record of the partial: task, round, key, inputs, rows read, version.
    """
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    partial = folder / f"{task.name}.parquet"
    part = f"{partial}.{os.getpid()}.tmp"
    inputs = task.inputs()

    con = duckdb.connect()
    try:
        if threads:
            con.execute(f"SET threads = {threads}")
        if memory_gb:
            con.execute(f"SET memory_limit = '{memory_gb:.1f}GB'")
        # The joins of a map run as they are written, the rows of the task on the left and
        # the small table on the right, which is the side DuckDB hashes. Left to choose,
        # it takes a stream of rows, whose length it does not know, for the small side
        con.execute("SET disabled_optimizers TO 'join_order,build_side_probe_side'")
        task.open(con)
        con.execute(f"COPY ({MAP_SQL[round_name](settings)}) TO '{part}' (FORMAT PARQUET)")
        rows_read = con.execute(
            f"SELECT COALESCE({ROWS_READ[round_name]}, 0) FROM read_parquet('{part}')"
        ).fetchone()[0]
    finally:
        con.close()
    os.replace(part, partial)

    record = {
        "task": task.name,
        "round": round_name,
        "key": settings["key"],
        "inputs": inputs,
        "rows_read": int(rows_read),
        "version": __version__,
    }
    _write_json(folder / f"{task.name}.json", record)
    return record


def _map_job(args) -> Dict:
    """Run one map in a worker process."""
    return run_map(*args)


class Rounds:
    """
    The estimation of one config in rounds over the partial sums of its tasks.

    Parameters
    ----------
    config : RunConfig
        Pipeline configuration.
    tasks : sequence
        Tasks that together hold every row once.
    run_dir : str or Path
        Run folder, kept between runs.
    workers : int
        Processes that map tasks at the same time.
    keep : bool
        Keep the partials of round b, which are the large ones, after its reduce.
    """

    def __init__(
        self,
        config: RunConfig,
        tasks: Sequence,
        run_dir,
        workers: int = 1,
        keep: bool = False,
    ):
        gamma = config.estimation.gamma
        if gamma.method != "fixed_effects":
            raise ValueError(f"Gamma method '{gamma.method}' is not implemented")
        names = [task.name for task in tasks]
        if len(set(names)) != len(names):
            raise ValueError("Two tasks have the same name")
        self.config = config
        self.tasks = list(tasks)
        self.run_dir = Path(run_dir)
        self.workers = max(1, int(workers))
        self.keep = keep
        self._quantiles: Optional[List[float]] = None
        self._global: Optional[Dict] = None

    # ------------------------------------------------------------------ the two steps

    def gamma(self) -> Dict:
        """
        Run rounds a and b and return the results of the gamma step.

        The dict has the keys of estimate_gamma. The HC1 standard error needs
        the rows again, so it is None until regional() has run, which fills it
        in this same dict.
        """
        self._run("a")
        self._run("b")
        self._global = self.result("b")["global"]
        self._fill_hc1()
        return self._global

    def sums(self) -> None:
        """
        Run what fits with other constraints share: rounds a and b and the map of round c.

        A later run on the same run folder, with these constraints or others,
        goes on from the reduce of round c.
        """
        self._run("a")
        self._run("b")
        self._map("c")

    def counts(self):
        """Return the rows and the regions of the tasks, counted by round a."""
        regions = pq.read_metadata(self.run_dir / "a" / "regions.parquet").num_rows
        return self._need("a")["n_rows"], regions

    def regional(self, gamma_quantiles: Optional[Sequence[float]] = None) -> List[pd.DataFrame]:
        """
        Run rounds c and d and return the regional parameters with their error terms.

        Parameters
        ----------
        gamma_quantiles : sequence of float, optional
            Gamma values to fit the regions at, those of the gamma step if not given.

        Returns
        -------
        list of pandas.DataFrame
            One table per gamma value, in the order given.
        """
        if gamma_quantiles is not None:
            self._quantiles = [float(value) for value in gamma_quantiles]
        self._run("c")
        self._run("d")

        c = self.result("c")
        self._fill_hc1()
        regional = pd.read_parquet(self._folder("c") / "regional.parquet")
        errors = pd.read_parquet(self._folder("d") / "errors.parquet")
        frames = []
        for q in range(len(c["gammas"])):
            fitted = regional[regional["q"] == q].drop(columns="q").reset_index(drop=True)
            terms = errors[errors["q"] == q].drop(columns="q")
            frames.append(fitted.merge(terms, on="region", how="left"))
        position = {value: q for q, value in enumerate(c["gammas"])}
        return [frames[position[value]].copy() for value in self._requested()]

    def _fill_hc1(self) -> None:
        """Put the HC1 standard error of round c in the gamma results, once it is there."""
        c = self.result("c")
        if self._global is None or c is None:
            return
        if c["key"] == self._reduce_key("c", self._settings("c")):
            self._global.get("gamma_fitted", self._global)["gamma_se_hc1"] = c["gamma_se_hc1"]

    # ------------------------------------------------------------------ map and reduce

    def map(self, round_name: str, task_name: str) -> Dict:
        """Map one task of one round, as an element of a job array would."""
        task = next((t for t in self.tasks if t.name == task_name), None)
        if task is None:
            raise ValueError(f"No task named '{task_name}'")
        threads, memory_gb = self._resources(1)
        return run_map(round_name, task, self._partials_folder(round_name),
                       self._settings(round_name), threads, memory_gb)

    def reduce(self, round_name: str) -> Dict:
        """Add the partials of one round, solve, and write its tables and result.json."""
        settings = self._settings(round_name)
        self._check_partials(round_name, settings)
        con = duckdb.connect()
        try:
            con.execute(f"SET threads = {available_cpus()}")
            con.execute(f"SET memory_limit = '{self._resources(1)[1]:.1f}GB'")
            result = getattr(self, f"_reduce_{round_name}")(con, settings)
        finally:
            con.close()
        result = {"key": self._reduce_key(round_name, settings), "version": __version__,
                  "tasks": len(self.tasks), **result}
        _write_json(self._folder(round_name) / "result.json", result)
        if round_name == "b" and not self.keep:
            for path in self._partials(round_name):
                path.unlink()
        return result

    def result(self, round_name: str) -> Optional[Dict]:
        """Return the result of a round, or None when it has not been reduced."""
        try:
            path = self._folder(round_name) / "result.json"
        except RuntimeError:
            # The folder of rounds c and d is known once round b is reduced
            return None
        return json.loads(path.read_text()) if path.exists() else None

    def _run(self, round_name: str) -> None:
        """Map and reduce one round, unless its result is there with the same settings."""
        settings = self._settings(round_name)
        done = self.result(round_name)
        if done and done.get("key") == self._reduce_key(round_name, settings):
            logger.info(f"Round {round_name}: its result is there, not run again")
            return
        self._map(round_name)
        self.reduce(round_name)

    def _map(self, round_name: str) -> None:
        """Map the tasks of one round whose partial is not there."""
        settings = self._settings(round_name)
        folder = self._partials_folder(round_name)
        todo = [task for task in self.tasks if not self._mapped(round_name, task, settings)]
        logger.info(f"Round {round_name}: {len(todo)} of {len(self.tasks)} tasks to map")
        n_workers = min(self.workers, len(todo))
        # Each worker has its threads and its share of the memory: no more workers than the
        # memory can give that share to
        memory = memory_limit_gb(self.config.execution.memory_limit_gb)
        by_memory = max(1, int(memory // MIN_WORKER_GB))
        if n_workers > by_memory:
            logger.info(
                f"Round {round_name}: {by_memory} workers, not {n_workers}: "
                f"{memory:.0f} GB, {MIN_WORKER_GB:.0f} GB at least for each"
            )
            n_workers = by_memory
        threads, memory_gb = self._resources(max(1, n_workers))
        jobs = [(round_name, task, folder, settings, threads, memory_gb) for task in todo]
        if n_workers > 1:
            context = multiprocessing.get_context("spawn")
            with ProcessPoolExecutor(max_workers=n_workers, mp_context=context) as pool:
                list(pool.map(_map_job, jobs))
        else:
            for job in jobs:
                run_map(*job)

    def _resources(self, n_workers: int):
        """Return the threads and the GB of DuckDB for each of the workers."""
        threads = max(1, available_cpus() // n_workers)
        share = DUCKDB_SHARE * memory_limit_gb(self.config.execution.memory_limit_gb)
        return threads, share / n_workers

    # ------------------------------------------------------------------ settings and keys

    def _need(self, round_name: str) -> Dict:
        """Return the result of a round that a later one needs."""
        result = self.result(round_name)
        if result is None:
            raise RuntimeError(f"Round {round_name} has not been reduced in {self.run_dir}")
        return result

    def _requested(self) -> List[float]:
        """Return the gamma values asked for, with their repeats."""
        if self._quantiles is not None:
            return self._quantiles
        return [float(value) for value in self._need("b")["global"]["gamma_quantiles"]]

    def _settings(self, round_name: str) -> Dict:
        """Return what the map of a round depends on, with the key of those settings."""
        gamma = self.config.estimation.gamma
        common = {
            "log_abs": gamma.dependent == "log_abs",
            "temperature_bins": gamma.temperature_bins,
            "include_sign": gamma.include_sign_in_fe,
            "has_cluster": bool(self.config.data.columns.cluster),
        }
        if round_name == "a":
            settings = {"round": "a", "tasks": [task.name for task in self.tasks]}
        elif round_name == "b":
            a = self._need("a")
            trim = a["trim"] or {}
            settings = {"round": "b", "after": a["key"], "bin_lo": trim.get("bin_lo"),
                        "bin_hi": trim.get("bin_hi"), **common}
        elif round_name == "c":
            b = self._need("b")
            fitted = b["global"].get("gamma_fitted", b["global"])
            settings = {"round": "c", "after": b["key"], "tau": b["tau"],
                        "gamma": fitted["gamma"],
                        "gammas": list(dict.fromkeys(self._requested())),
                        "effects": str(self.run_dir / "b" / "effects.parquet"), **common}
        elif round_name == "d":
            c = self._need("c")
            settings = {"round": "d", "after": c["key"], "gammas": c["gammas"],
                        "parameters": str(self._folder("c") / "parameters.parquet"),
                        "global_resids": str(self._folder("c") / "global_resids.parquet")}
        else:
            raise ValueError(f"No round named '{round_name}'")
        return {**settings, "key": _key(settings)}

    def _reduce_key(self, round_name: str, settings: Dict) -> str:
        """Return the key of what the reduce of a round depends on."""
        estimation = self.config.estimation
        more = {
            "a": [estimation.gamma.trim_percentile, self.config.data.columns.cluster],
            "b": [estimation.gamma.model_dump(), self.config.data.columns.cluster],
            "c": [estimation.regional.model_dump(),
                  estimation.model_dump()["constraints"]],
            "d": [],
        }[round_name]
        return _key(settings["key"], more)

    # ------------------------------------------------------------------ folders and partials

    def _folder(self, round_name: str) -> Path:
        """
        Return the folder of the reduced tables of a round.

        The reduce of round c and all of round d depend on the constraints of the
        regional fit, so each fit has its own folder there, named by the key of its
        reduce of round c.
        """
        if round_name in ("a", "b"):
            return self.run_dir / round_name
        return self.run_dir / round_name / self._reduce_key("c", self._settings("c"))

    def _partials_folder(self, round_name: str) -> Path:
        """Return the folder of the partials of a round: shared, but for round d."""
        if round_name == "d":
            return self._folder("d") / "partials"
        return self.run_dir / round_name / "partials"

    def _partials(self, round_name: str) -> List[Path]:
        folder = self._partials_folder(round_name)
        return [folder / f"{task.name}.parquet" for task in self.tasks]

    def _source(self, round_name: str) -> str:
        """Return the partials of a round as one relation."""
        paths = ", ".join(f"'{path}'" for path in self._partials(round_name))
        return f"read_parquet([{paths}])"

    def _record(self, round_name: str, task) -> Optional[Dict]:
        path = self._partials_folder(round_name) / f"{task.name}.json"
        return json.loads(path.read_text()) if path.exists() else None

    def _mapped(self, round_name: str, task, settings: Dict) -> bool:
        """Return whether the partial of a task is there for these settings and inputs."""
        record = self._record(round_name, task)
        partial = self._partials_folder(round_name) / f"{task.name}.parquet"
        return bool(
            record
            and record["key"] == settings["key"]
            and record["inputs"] == json.loads(json.dumps(task.inputs()))
            and partial.exists()
        )

    def _check_partials(self, round_name: str, settings: Dict) -> None:
        """Stop when a partial is missing or when a task did not read what it read in round a."""
        missing, changed = [], []
        for task, partial in zip(self.tasks, self._partials(round_name)):
            record = self._record(round_name, task)
            if record is None or record["key"] != settings["key"] or not partial.exists():
                missing.append(task.name)
                continue
            first = self._record("a", task)
            if first is None:
                missing.append(task.name)
            elif record["inputs"] != first["inputs"] or record["rows_read"] != first["rows_read"]:
                changed.append(task.name)
        if missing:
            raise RuntimeError(
                f"Round {round_name} has no partial for {len(missing)} tasks, "
                f"the first: {missing[:5]}"
            )
        if changed:
            raise RuntimeError(
                f"The inputs of {len(changed)} tasks changed between round a and round "
                f"{round_name}, the first: {changed[:5]}"
            )

    # ------------------------------------------------------------------ the reduces

    def _reduce_a(self, con: duckdb.DuckDBPyConnection, settings: Dict) -> Dict:
        """The histogram and the ranks of the trim, the weighted means, the region sums."""
        source, folder = self._source("a"), self.run_dir / "a"
        con.execute(f"""
            COPY (
                SELECT abs_bin, CAST(SUM(n) AS BIGINT) AS n, MIN(min_abs_y) AS min_abs_y,
                       MAX(max_abs_y) AS max_abs_y, CAST(SUM(n_zero) AS BIGINT) AS n_zero,
                       CAST(SUM(n_no_cluster) AS BIGINT) AS n_no_cluster
                FROM {source} WHERE kind = {KIND_BIN}
                GROUP BY abs_bin ORDER BY abs_bin
            ) TO '{folder / "histogram.parquet"}' (FORMAT PARQUET)
        """)
        con.execute(f"""
            COPY (
                SELECT year, scenario, {", ".join(f"FSUM({c}) AS {c}" for c in MEAN_SUMS)}
                FROM {source} WHERE kind = {KIND_MEANS}
                GROUP BY year, scenario ORDER BY year, scenario
            ) TO '{folder / "means.parquet"}' (FORMAT PARQUET)
        """)
        con.execute(f"""
            COPY (
                SELECT region, CAST(SUM(n) AS BIGINT) AS n,
                       {", ".join(f"FSUM({c}) AS {c}" for c in REGION_SUMS)}
                FROM {source} WHERE kind = {KIND_REGION}
                GROUP BY region ORDER BY region
            ) TO '{folder / "regions.parquet"}' (FORMAT PARQUET)
        """)
        histogram = pd.read_parquet(folder / "histogram.parquet")
        n_rows = int(histogram["n"].sum())

        # The cluster column must be complete where the config maps it
        mapped = self.config.data.columns.cluster
        n_missing = int(histogram["n_no_cluster"].sum())
        if mapped and n_missing > 0:
            raise ValueError(f"The column '{mapped}' has {n_missing} missing values")

        # The percentile lies between the rows of two ranks, counted from 0 in the order
        # of abs(y). The bins are in that order, so the counts give the bin of each rank
        trim = None
        percentile = self.config.estimation.gamma.trim_percentile
        if percentile > 0 and n_rows > 0:
            position = float(n_rows - 1) * percentile
            lo, hi = int(np.floor(position)), int(np.ceil(position))
            counts = histogram["n"].to_numpy()
            below = np.cumsum(counts)
            i_lo = int(np.searchsorted(below, lo, side="right"))
            i_hi = int(np.searchsorted(below, hi, side="right"))
            trim = {
                "percentile": percentile,
                "position": position,
                "lo": lo,
                "hi": hi,
                "bin_lo": int(histogram["abs_bin"].iloc[i_lo]),
                "bin_hi": int(histogram["abs_bin"].iloc[i_hi]),
                "n_below": int(below[i_lo - 1]) if i_lo > 0 else 0,
                "n_in_bins": int(counts[i_lo:i_hi + 1].sum()),
            }
        return {"n_rows": n_rows, "n_zero": int(histogram["n_zero"].sum()), "trim": trim}

    def _reduce_b(self, con: duckdb.DuckDBPyConnection, settings: Dict) -> Dict:
        """The trim threshold, the cells of the sample, gamma and the effects of the cells."""
        a = self._need("a")
        trim = a["trim"]
        gamma = self.config.estimation.gamma
        source, folder = self._source("b"), self.run_dir / "b"

        # The rows of round b are those of round a, band by band
        rows = dict(con.execute(
            f"SELECT band, CAST(SUM(n_all) AS BIGINT) FROM {source} GROUP BY band"
        ).fetchall())
        expected = {2: a["n_rows"]}
        if trim:
            expected = {0: trim["n_below"], 1: trim["n_in_bins"],
                        2: a["n_rows"] - trim["n_below"] - trim["n_in_bins"]}
        if {band: n for band, n in rows.items() if n} != {b: n for b, n in expected.items() if n}:
            raise RuntimeError(
                f"The rows of round b {rows} are not those of round a {expected}"
            )

        # The two order statistics of the percentile, from the rows of their bins
        tau = None
        kept = "band = 2"
        if trim:
            values = con.execute(f"""
                SELECT abs_y, CAST(SUM(n_all) AS BIGINT) AS n
                FROM {source} WHERE band = 1
                GROUP BY abs_y ORDER BY abs_y
            """).df()
            upto = np.cumsum(values["n"].to_numpy())
            v_lo, v_hi = (
                float(values["abs_y"].iloc[int(np.searchsorted(upto, rank, side="right"))])
                for rank in (trim["lo"] - trim["n_below"], trim["hi"] - trim["n_below"])
            )
            tau = _interpolate(con, v_lo, v_hi, trim["position"] - trim["lo"])
            kept = f"(band = 2 OR (band = 1 AND abs_y >= {tau}))"
            share = 100 * trim["percentile"]
            logger.info(f"Trimming: excluding |y| < {tau:.6f} (bottom {share:.1f}%)")

        # The cells of the sample, and their group and cluster as numbers
        sign = "y_sign, " if gamma.include_sign_in_fe else ""
        cluster = ", cluster" if settings["has_cluster"] else ""
        cluster_id = ", DENSE_RANK() OVER (ORDER BY cluster) - 1 AS cluster_id" if cluster else ""
        con.execute(f"""
            CREATE OR REPLACE TEMP TABLE cells AS
            SELECT
                *,
                DENSE_RANK() OVER (ORDER BY {sign}region, T_bin) - 1 AS group_id{cluster_id}
            FROM (
                SELECT {sign}region, T_bin, year{cluster},
                       CAST(SUM(n) AS BIGINT) AS n,
                       {", ".join(f"FSUM({c}) AS {c}" for c in CELL_SUMS)}
                FROM {source}
                WHERE {kept} AND n > 0
                GROUP BY ALL
            )
        """)
        numbered = "group_id, year" + (", cluster_id" if cluster else "")
        cells = con.execute(f"""
            SELECT {numbered}, n, {", ".join(CELL_SUMS)} FROM cells ORDER BY {numbered}
        """).df()
        n_obs = int(cells["n"].sum())
        if n_obs < 10:
            raise RuntimeError(f"Too few observations for gamma estimation: {n_obs}")
        fit = fit_cells(cells, group=["group_id"], cluster="cluster_id" if cluster else None)
        logger.info(
            f"Gamma estimation: {n_obs:,} obs, {fit.n_fe_groups:,} FE groups, "
            f"{len(cells):,} cells"
        )

        # The effects of the cells with their keys, for the scores of round c
        part = folder / f"effects.{os.getpid()}.tmp"
        fit.effects.to_parquet(part, index=False)
        con.execute(f"""
            COPY (
                SELECT {sign}c.region, c.T_bin, c.year{", c.cluster" if cluster else ""},
                       e.effect_x, e.effect_y
                FROM cells c JOIN read_parquet('{part}') e USING ({numbered})
            ) TO '{folder / "effects.parquet"}' (FORMAT PARQUET)
        """)
        part.unlink()

        negative_weight_share = float(con.execute(f"""
            SELECT COALESCE(FSUM(sum_w) FILTER (WHERE y_sign < 0), 0) / FSUM(sum_w)
            FROM {source} WHERE {kept} AND n > 0
        """).fetchone()[0])
        log_abs = gamma.dependent == "log_abs"
        zeros_in_sample = log_abs and (tau is None or tau <= 0)
        result = {
            "gamma": fit.gamma,
            "gamma_se": fit.se_clustered,
            "gamma_se_iid": fit.se_iid,
            "gamma_se_hc1": None,
            "gamma_se_clustered": fit.se_clustered,
            "r_squared": fit.r_squared,
            "n_obs": n_obs,
            "n_fe_groups": fit.n_fe_groups,
            "gamma_quantiles": _compute_quantiles(fit.gamma, fit.se_clustered, gamma.n_quantiles),
            "backend": "sums",
            "dependent": gamma.dependent,
            "cluster": "cluster" if cluster else "fe_group + year",
            "n_zero_dropped": a["n_zero"] if zeros_in_sample else 0,
            "negative_weight_share": negative_weight_share,
        }
        logger.info(f"Gamma: {fit.gamma:.6f} (SE: {fit.se_clustered:.6f}) on cell sums")
        return {
            "global": apply_gamma_settings(result, self.config),
            "tau": tau,
            "n_cells": int(len(cells)),
            "fit": {"n_used": fit.n_used, "n_groups": fit.n_groups, "n_years": fit.n_years,
                    "sum_wxx": fit.sum_wxx},
        }

    def _reduce_c(self, con: duckdb.DuckDBPyConnection, settings: Dict) -> Dict:
        """The regional fit at each gamma, the HC1 standard error, the global residuals."""
        folder = self._folder("c")
        folder.mkdir(parents=True, exist_ok=True)
        gammas = settings["gammas"]
        names = [f"{name}_{q}" for q in range(len(gammas))
                 for name in ("sum_y", "sum_Ty", "sum_T2y", "sum_y2")]
        sums = con.execute(f"""
            SELECT a.region, a.n, {", ".join(f"a.{c}" for c in REGION_SUMS)},
                   c.n AS n_c, c.sum_scores, {", ".join(f"c.{c}" for c in names)}
            FROM read_parquet('{self.run_dir / "a" / "regions.parquet"}') a
            FULL JOIN (
                SELECT region, CAST(SUM(n) AS BIGINT) AS n, FSUM(sum_scores) AS sum_scores,
                       {", ".join(f"FSUM({c}) AS {c}" for c in names)}
                FROM {self._source("c")} GROUP BY region
            ) c ON a.region = c.region
            ORDER BY a.region
        """).df()
        if not (sums["n"] == sums["n_c"]).all():
            raise RuntimeError("The rows by region of round c are not those of round a")

        means = pd.read_parquet(self.run_dir / "a" / "means.parquet")
        regional, resids = [], []
        for q, value in enumerate(gammas):
            table = sums[["region", "n"] + REGION_SUMS].assign(
                sum_y=sums[f"sum_y_{q}"], sum_Ty=sums[f"sum_Ty_{q}"],
                sum_T2y=sums[f"sum_T2y_{q}"], sum_y2=sums[f"sum_y2_{q}"],
            )
            fitted = fit_regional_from_sums(table, value, self.config)
            if fitted.empty:
                continue
            regional.append(fitted.assign(q=q))
            resids.append(global_residuals_from_means(means, value).assign(q=q))

        parameters = ["region", "q", "gamma", "intercept", "alpha", "beta"]
        table = pd.concat(regional, ignore_index=True) if regional else pd.DataFrame(
            columns=parameters)
        table.to_parquet(folder / "regional.parquet", index=False)
        _write_table(folder / "parameters.parquet", table[parameters], pa.schema(
            [("region", pa.string()), ("q", pa.int64())]
            + [(name, pa.float64()) for name in parameters[2:]]))
        resids = pd.concat(resids, ignore_index=True) if resids else pd.DataFrame(
            columns=["year", "scenario", "global_resid", "q"])
        _write_table(folder / "global_resids.parquet", resids, pa.schema(
            [("year", pa.int64()), ("scenario", pa.string()), ("global_resid", pa.float64()),
             ("q", pa.int64())]))

        fit = self._need("b")["fit"]
        return {
            "gammas": gammas,
            "gamma_se_hc1": hc1_standard_error(float(sums["sum_scores"].sum()), **fit),
        }

    def _reduce_d(self, con: duckdb.DuckDBPyConnection, settings: Dict) -> Dict:
        """The error terms of each region at each gamma."""
        c = self._need("c")
        how = {"n": "CAST(SUM({}) AS BIGINT)", "min_r": "MIN({})", "max_r": "MAX({})"}
        columns = ", ".join(
            how.get(name, "FSUM({})").format(f"{name}_{q}") + f" AS {name}_{q}"
            for q in range(len(c["gammas"])) for name in ERROR_COLUMNS
        )
        sums = con.execute(f"""
            SELECT region, {columns} FROM {self._source("d")} GROUP BY region ORDER BY region
        """).df()
        regional = pd.read_parquet(self._folder("c") / "regional.parquet")
        errors = []
        for q, value in enumerate(c["gammas"]):
            fitted = regional[regional["q"] == q]
            if fitted.empty:
                continue
            table = sums[["region"] + [f"{name}_{q}" for name in ERROR_COLUMNS]].set_axis(
                ["region"] + ERROR_COLUMNS, axis=1
            )
            errors.append(error_terms_from_sums(table, fitted, value).assign(q=q))
        table = pd.concat(errors, ignore_index=True) if errors else pd.DataFrame(
            columns=["region", "rho", "zeta", "eta", "rsqr2", "no_variation", "q"])
        table.to_parquet(self._folder("d") / "errors.parquet", index=False)
        return {"n_rows": int(len(table))}


def _interpolate(con: duckdb.DuckDBPyConnection, lo: float, hi: float, share: float) -> float:
    """Interpolate between two order statistics as PERCENTILE_CONT of DuckDB does."""
    if lo == hi or share == 0:
        return lo
    return float(con.execute(
        "SELECT QUANTILE_CONT(v, ?) FROM (SELECT UNNEST([?::DOUBLE, ?::DOUBLE]) AS v)",
        [share, lo, hi],
    ).fetchone()[0])


def _write_table(path: Path, table: pd.DataFrame, schema: pa.Schema) -> None:
    """Write a table with the types of a schema, so that an empty one keeps them."""
    pq.write_table(pa.Table.from_pandas(table[schema.names], schema=schema,
                                        preserve_index=False), path)


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Run the estimation in rounds, or one map or one reduce of it, from the command line."""
    from ..build.standardize import standardize
    from ..config import load_config
    from ..pipeline import FlexDamagePipeline
    from ..utils import setup_logging

    parser = argparse.ArgumentParser(
        prog="flexdamage-rounds",
        description="Estimate a config in rounds over partial sums.",
    )
    parser.add_argument("command", choices=["run", "sums", "map", "reduce"])
    parser.add_argument("config", help="YAML configuration file")
    parser.add_argument("--run-dir", help="run folder, kept between runs")
    parser.add_argument("--round", choices=ROUNDS, help="round of a map or a reduce")
    parser.add_argument("--task", help="task of a map")
    parser.add_argument("--workers", type=int, default=1, help="processes that map tasks")
    parser.add_argument("--keep", action="store_true", help="keep the partials of round b")
    args = parser.parse_args(argv)
    setup_logging()

    if args.command == "run":
        FlexDamagePipeline(args.config, run_dir=args.run_dir, workers=args.workers,
                           keep=args.keep).run()
        return 0

    needs = {"sums": ["run_dir"], "map": ["run_dir", "round", "task"],
             "reduce": ["run_dir", "round"]}[args.command]
    if not all(getattr(args, name) for name in needs):
        parser.error(f"{args.command} needs " + ", ".join(
            "--" + name.replace("_", "-") for name in needs))
    config = load_config(args.config)
    if config.estimation.gamma.backend != "sums":
        parser.error("the config does not set estimation.gamma.backend to sums")
    if config.data.format == "draws":
        from ..build.draws import draws_tasks

        tasks = draws_tasks(config)
    else:
        table = Path(args.run_dir) / "standardized.parquet"
        if not table.exists():
            table.parent.mkdir(parents=True, exist_ok=True)
            standardize(config, table)
        tasks = [TableTask("table", str(table))]
    rounds = Rounds(config, tasks, args.run_dir, workers=args.workers, keep=args.keep)
    if args.command == "sums":
        rounds.sums()
    elif args.command == "map":
        rounds.map(args.round, args.task)
    else:
        rounds.reduce(args.round)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
