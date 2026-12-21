"""
Gamma (income elasticity) estimation using pyfixest.

DuckDB handles data prep (FE group construction, filtering).
pyfixest handles the fixed effects regression with fast iterative
demeaning (Mundlak-type acceleration) and clustered standard errors.

pyfixest is the Python equivalent of R's fixest package and is
10-50x faster than linearmodels for high-dimensional FE problems.

Model:
    y = gamma * log_income + FE(group) + FE(year) + epsilon

Where group = sign(y) × region × temperature_bin

With dependent = log_abs the left side is log|y|, so gamma is an elasticity.

This matches R's fixest/felm and handles 26M rows with 200k FE groups
in ~30 seconds.
"""

import logging
import os
import tempfile
from pathlib import Path
from typing import Dict, List, Optional

import duckdb
import numpy as np
import pandas as pd
from scipy.stats import norm

from ..config import RunConfig
from ..utils import available_cpus
from .cells import fit_cells

logger = logging.getLogger(__name__)

# Expected range of gamma by unit class of the outcome, None for an open end
GAMMA_BANDS = {
    "physical": (None, 0.0),
    "monetary": (0.0, 1.0),
    "open": (None, None),
}

# A gamma further outside its band than this many standard errors is flagged
BAND_FLAG_DISTANCE = 3.0


def estimate_gamma(
    con: duckdb.DuckDBPyConnection,
    config: RunConfig,
) -> Dict:
    """
    Estimate global income elasticity (gamma) via fixed-effects regression.

    Uses pyfixest for fast high-dimensional fixed effects regression
    with two-way clustered standard errors (Cameron, Gelbach & Miller 2011),
    or standard errors clustered by the cluster column of the input.

    The regression model is::

        y = gamma * log_income + FE(region x temp_bin x sign) + FE(year) + epsilon

    Parameters
    ----------
    con : duckdb.DuckDBPyConnection
        Active DuckDB connection with 'standardized' view containing columns:
        region, year, y, T, log_income, w, sdev, scenario, y_sign, cluster, T_comparison.
    config : RunConfig
        Pipeline configuration with gamma estimation settings.

    Returns
    -------
    dict
        Estimation results containing:

        - gamma : float - Point estimate of income elasticity
        - gamma_se : float - Clustered standard error
        - gamma_se_iid : float - IID (homoskedastic) standard error
        - gamma_se_hc1 : float - HC1 standard error, no clustering
        - gamma_se_clustered : float - Two-way clustered standard error, equal to gamma_se
        - gamma_quantiles : list - 19 quantiles from N(gamma, SE)
        - r_squared : float - R-squared of the FE regression
        - n_obs : int - Number of observations
        - n_fe_groups : int - Number of fixed effect groups
        - backend : str - Backend that ran the regression
        - dependent : str - Dependent variable of the regression, levels or log_abs
        - cluster : str - Variables the clustered standard error is clustered by
        - n_zero_dropped : int - Rows left by the trim that are dropped because the outcome
          is zero (log_abs only)
        - negative_weight_share : float - Share of the weight on negative outcomes
        - gamma_fitted : dict - Fitted gamma and its standard errors, only when gamma is fixed.
          The standard errors beside gamma are then the one the config gives, or 0
        - gamma_comparison : dict - Gamma with the bins of the comparison temperature, only when
          the input has that column
        - gamma_band : dict - Band of the unit class, distance of the reported gamma outside it
          in standard errors and flag, only when the config sets a class

    Notes
    -----
    Positive gamma indicates adaptation: richer regions experience smaller
    damages from the same temperature change.
    """
    gamma_config = config.estimation.gamma
    if gamma_config.method != "fixed_effects":
        raise ValueError(f"Gamma method '{gamma_config.method}' is not implemented")

    # The optional columns must be complete where the config maps them
    for mapped, missing in [
        (config.data.columns.cluster, "cluster IS NULL"),
        (
            config.data.columns.comparison_temperature,
            "NOT COALESCE(ISFINITE(T_comparison), FALSE)",
        ),
    ]:
        if mapped:
            n_missing = con.execute(
                f"SELECT COUNT(*) FROM standardized WHERE {missing}"
            ).fetchone()[0]
            if n_missing > 0:
                raise ValueError(f"The column '{mapped}' has {n_missing} missing values")

    result = _fit_gamma(con, config, "T")

    # Second fit with the temperature bins of the comparison column
    if config.data.columns.comparison_temperature:
        comparison = _fit_gamma(con, config, "T_comparison")
        period = config.data.comparison_temperature_reference_period
        result["gamma_comparison"] = {
            "temperature_reference_period": list(period),
            "gamma": comparison["gamma"],
            "gamma_se": comparison["gamma_se"],
        }

    return apply_gamma_settings(result, config)


def apply_gamma_settings(result: Dict, config: RunConfig) -> Dict:
    """Replace a fitted gamma by the one the config fixes and compare it with its band."""
    gamma_config = config.estimation.gamma

    # A gamma fixed by the config replaces the fitted one, which is kept beside it.
    # Its standard error is the one the config gives, 0 when it gives none
    if gamma_config.fixed is not None:
        se_keys = ["gamma_se", "gamma_se_iid", "gamma_se_hc1", "gamma_se_clustered"]
        result["gamma_fitted"] = {key: result[key] for key in ["gamma"] + se_keys}
        fixed_se = gamma_config.fixed_se or 0.0
        result["gamma"] = gamma_config.fixed
        for key in se_keys:
            result[key] = fixed_se
        result["gamma_quantiles"] = _compute_quantiles(
            gamma_config.fixed, fixed_se, gamma_config.n_quantiles
        )

    # Compare the reported gamma, fixed or fitted, with the band of its unit class.
    # Nothing is truncated
    unit_class = gamma_config.bounds.unit_class
    if unit_class is not None:
        band = _gamma_band(result["gamma"], result["gamma_se"], unit_class)
        if band["flag"]:
            if band["distance_se"] is None:
                how_far = "with no finite distance in standard errors"
            else:
                how_far = f"by {band['distance_se']:.1f} standard errors"
            logger.warning(
                f"Gamma {result['gamma']:.6f} is outside the {unit_class} band {how_far}"
            )
        result["gamma_band"] = band

    return result


def _gamma_band(gamma: float, gamma_se: float, unit_class: str) -> Dict:
    """Return the band of a unit class and how far outside it gamma is, in standard errors."""
    lower, upper = GAMMA_BANDS[unit_class]
    band = {"class": unit_class, "lower": lower, "upper": upper, "flag_above": BAND_FLAG_DISTANCE}

    # A gamma or a standard error that is not a number cannot be placed, so it is flagged
    if not (np.isfinite(gamma) and np.isfinite(gamma_se)):
        return {**band, "distance_se": None, "flag": True}

    outside = max(
        0.0,
        lower - gamma if lower is not None else 0.0,
        gamma - upper if upper is not None else 0.0,
    )
    if outside == 0:
        distance_se = 0.0
    elif gamma_se > 0:
        distance_se = float(outside / gamma_se)
    else:
        # Outside the band with no standard error, so no finite distance
        distance_se = None
    flag = outside > 0 and (distance_se is None or distance_se > BAND_FLAG_DISTANCE)
    return {**band, "distance_se": distance_se, "flag": bool(flag)}


def _fit_gamma(con: duckdb.DuckDBPyConnection, config: RunConfig, temperature: str) -> Dict:
    """Run the gamma regression with the temperature bins of one column of the standardized view."""
    gamma_config = config.estimation.gamma
    bin_width = gamma_config.temperature_bins
    n_quantiles = gamma_config.n_quantiles
    trim_pct = gamma_config.trim_percentile

    # Step 1: Build FE groups in DuckDB, pull minimal columns to pandas
    if gamma_config.include_sign_in_fe:
        fe_expr = f"""CONCAT(
            CAST(y_sign AS VARCHAR), '_', region, '_',
            CAST(FLOOR({temperature} / {bin_width}) AS INTEGER))"""
    else:
        fe_expr = f"""CONCAT(
            region, '_', CAST(FLOOR({temperature} / {bin_width}) AS INTEGER))"""

    # Dependent variable: y in levels, or log|y| without the rows where y is zero
    log_abs = gamma_config.dependent == "log_abs"
    y_expr = "LN(ABS(y))" if log_abs else "y"
    zero_clause = "AND y <> 0" if log_abs else ""

    # Clustering: the FE group and the year, or the cluster column of the input
    cluster = "cluster" if config.data.columns.cluster else "fe_group + year"
    cluster_select = ", cluster" if config.data.columns.cluster else ""

    # Optional trimming
    trim_clause = ""
    if trim_pct > 0:
        threshold = con.execute(f"""
            SELECT PERCENTILE_CONT({trim_pct}) WITHIN GROUP (ORDER BY ABS(y))
            FROM standardized
            WHERE ISFINITE(y) AND ISFINITE(log_income)
        """).fetchone()[0]
        trim_clause = f"AND ABS(y) >= {threshold}"
        logger.info(f"Trimming: excluding |y| < {threshold:.6f} (bottom {100*trim_pct:.1f}%)")

    where = f"""ISFINITE(y)
          AND ISFINITE(log_income)
          AND w > 0
          {trim_clause}"""

    rows_sql = f"""
        SELECT
            {y_expr} AS y,
            log_income,
            w,
            {fe_expr} AS fe_group,
            year{cluster_select}
        FROM standardized
        WHERE {where}
          {zero_clause}
    """

    # The sums backend keeps the rows in DuckDB and pulls the sums of their cells
    backend = getattr(gamma_config, "backend", "pyfixest")
    if backend == "sums":
        cells = _cell_sums(con, rows_sql, config.data.columns.cluster)
        n_obs = int(cells["n"].sum())
        n_groups = cells["fe_group"].nunique()
        n_years = cells["year"].nunique()
    else:
        df = con.execute(rows_sql).df()
        n_obs = len(df)
        n_groups = df["fe_group"].nunique()
        n_years = df["year"].nunique()
    logger.info(f"Gamma estimation: {n_obs:,} obs, {n_groups:,} FE groups, {n_years} years")

    if n_obs < 10:
        raise RuntimeError(f"Too few observations for gamma estimation: {n_obs}")

    # Describe the sample: rows dropped at zero and weight on negative outcomes
    n_zero_dropped = 0
    if log_abs:
        n_zero_dropped = con.execute(
            f"SELECT COUNT(*) FROM standardized WHERE {where} AND y = 0"
        ).fetchone()[0]
    negative_weight_share = float(con.execute(f"""
        SELECT SUM(CASE WHEN y < 0 THEN w ELSE 0 END) / SUM(w)
        FROM standardized
        WHERE {where}
          {zero_clause}
    """).fetchone()[0])
    sample = {
        "dependent": gamma_config.dependent,
        "cluster": cluster,
        "n_zero_dropped": n_zero_dropped,
        "negative_weight_share": negative_weight_share,
    }

    # Step 2: dispatch on backend (pyfixest default, sums and R fixest opt-in)
    if backend == "sums":
        result = _estimate_gamma_on_sums(
            con, rows_sql, cells, n_quantiles, config.data.columns.cluster
        )
        return {**result, "n_obs": n_obs, "n_fe_groups": n_groups, **sample}

    if backend == "fixest":
        try:
            result = _estimate_gamma_fixest_r(
                df, gamma_config, n_quantiles, n_obs, n_groups, cluster
            )
            return {**result, **sample}
        except Exception as e:
            logger.error(f"R fixest backend failed: {e}; falling back to pyfixest")
            # fall through to pyfixest path

    try:
        import pyfixest as pf
    except ImportError:
        raise ImportError("pyfixest is required for gamma estimation")

    # pyfixest formula: y ~ x | FE1 + FE2
    # Compute SE with multiple vcov types for diagnostics
    try:
        # First fit with IID (homoskedastic) SE for baseline
        result_iid = pf.feols(
            "y ~ log_income | fe_group + year",
            data=df,
            weights="w",
            vcov="iid",
        )
        gamma = float(result_iid.coef().iloc[0])
        gamma_se_iid = float(result_iid.se().iloc[0])

        # HC1 (heteroskedasticity-robust, no clustering)
        result_hc1 = pf.feols(
            "y ~ log_income | fe_group + year",
            data=df,
            weights="w",
            vcov="HC1",
        )
        gamma_se_hc1 = float(result_hc1.se().iloc[0])

        # Two-way clustered SE (region-temp-bin-sign x year), or by the cluster column
        result_clust = pf.feols(
            "y ~ log_income | fe_group + year",
            data=df,
            weights="w",
            vcov={"CRV1": cluster},
        )
        gamma_se_clustered = float(result_clust.se().iloc[0])

        # Use clustered SE as the primary SE
        gamma_se = gamma_se_clustered

        # Log all SE types for diagnostics
        logger.info(f"Gamma SE comparison: IID={gamma_se_iid:.6f}, HC1={gamma_se_hc1:.6f}, Clustered={gamma_se_clustered:.6f}")
        logger.info(f"Clustering ratio: {gamma_se_clustered / gamma_se_iid:.2f}x IID")

        # R² extraction - pyfixest API varies by version
        try:
            r_squared = float(result_iid._r2)
        except AttributeError:
            try:
                r_squared = float(result_iid.r2_within)
            except AttributeError:
                r_squared = 0.0  # R² is optional, gamma and SE are what matter

    except Exception as e:
        logger.error(f"pyfixest failed completely: {e}")
        # Don't fall back to linearmodels - it will OOM with 25M+ rows
        # If pyfixest fails, we have a real problem
        raise RuntimeError(f"Gamma estimation failed: {e}")

    logger.info(f"Gamma: {gamma:.6f} (SE: {gamma_se:.6f}, R²: {r_squared:.4f})")

    # Step 3: Generate quantiles from normal distribution
    gamma_quantiles = _compute_quantiles(gamma, gamma_se, n_quantiles)

    return {
        "gamma": gamma,
        "gamma_se": gamma_se,
        "gamma_se_iid": gamma_se_iid,
        "gamma_se_hc1": gamma_se_hc1,
        "gamma_se_clustered": gamma_se_clustered,
        "r_squared": r_squared,
        "n_obs": n_obs,
        "n_fe_groups": n_groups,
        "gamma_quantiles": gamma_quantiles,
        "backend": "pyfixest",
        **sample,
    }


def _cell_sums(
    con: duckdb.DuckDBPyConnection, rows_sql: str, cluster: Optional[str]
) -> pd.DataFrame:
    """Return the sums of the rows of the gamma regression by group, year and cluster."""
    keys = "fe_group, year" + (", cluster" if cluster else "")
    return con.execute(f"""
        SELECT
            {keys},
            COUNT(*) AS n,
            FSUM(w) AS sum_w,
            FSUM(w * log_income) AS sum_wx,
            FSUM(w * y) AS sum_wy,
            FSUM(w * log_income * log_income) AS sum_wxx,
            FSUM(w * log_income * y) AS sum_wxy,
            FSUM(w * y * y) AS sum_wyy
        FROM ({rows_sql})
        GROUP BY {keys}
        ORDER BY {keys}
    """).df()


def _estimate_gamma_on_sums(
    con: duckdb.DuckDBPyConnection,
    rows_sql: str,
    cells: pd.DataFrame,
    n_quantiles: int,
    cluster: Optional[str],
) -> Dict:
    """Fit the gamma regression on the sums of its cells, the exact least squares solution."""
    fit = fit_cells(cells, group=["fe_group"], cluster="cluster" if cluster else None)

    # The HC1 standard error needs the rows: their scores from the effects of the cells
    keys = "fe_group, year" + (", cluster" if cluster else "")
    fd, effects_path = tempfile.mkstemp(suffix=".parquet", prefix="flexdamage_effects_")
    os.close(fd)
    try:
        fit.effects.to_parquet(effects_path, index=False)
        sum_squared_scores = con.execute(f"""
            SELECT FSUM(POWER(
                r.w * (r.log_income - e.effect_x)
                * ((r.y - e.effect_y) - ({fit.gamma!r}) * (r.log_income - e.effect_x)), 2))
            FROM ({rows_sql}) r
            JOIN read_parquet('{effects_path}') e USING ({keys})
        """).fetchone()[0]
    finally:
        Path(effects_path).unlink(missing_ok=True)

    gamma = fit.gamma
    gamma_se_iid = fit.se_iid
    gamma_se_hc1 = fit.se_hc1(sum_squared_scores)
    gamma_se_clustered = fit.se_clustered
    gamma_se = gamma_se_clustered  # primary SE

    logger.info(f"Gamma SE comparison: IID={gamma_se_iid:.6f}, HC1={gamma_se_hc1:.6f}, Clustered={gamma_se_clustered:.6f}")
    logger.info(f"Gamma: {gamma:.6f} (SE: {gamma_se:.6f}, R^2: {fit.r_squared:.4f}) on cell sums")

    return {
        "gamma": gamma,
        "gamma_se": gamma_se,
        "gamma_se_iid": gamma_se_iid,
        "gamma_se_hc1": gamma_se_hc1,
        "gamma_se_clustered": gamma_se_clustered,
        "r_squared": fit.r_squared,
        "gamma_quantiles": _compute_quantiles(gamma, gamma_se, n_quantiles),
        "backend": "sums",
    }


_R_GAMMA_SCRIPT = r"""
suppressMessages({
  library(fixest)
  library(jsonlite)
})
args <- commandArgs(trailingOnly = TRUE)
in_file   <- args[1]
out_json  <- args[2]
n_threads <- if (length(args) >= 3) as.integer(args[3]) else parallel::detectCores()
file_kind <- if (length(args) >= 4) args[4] else "csv"
tol       <- if (length(args) >= 5) as.numeric(args[5]) else 1e-10
cluster   <- if (length(args) >= 6) args[6] else "fe_group + year"
setFixest_nthreads(n_threads)
t0 <- Sys.time()
if (file_kind == "parquet") {
  suppressMessages({ library(duckdb); library(DBI) })
  con <- dbConnect(duckdb::duckdb())
  dbExecute(con, sprintf("SET threads = %d", n_threads))
  df <- dbGetQuery(con, sprintf("SELECT * FROM read_parquet('%s')", in_file))
  dbDisconnect(con, shutdown = TRUE)
} else {
  suppressMessages(library(data.table))
  setDTthreads(n_threads)
  df <- fread(in_file)
}
df$year     <- as.integer(df$year)
df$fe_group <- as.factor(df$fe_group)
t_read <- as.numeric(Sys.time() - t0, units = "secs")
cat(sprintf("R read (%s): %.2fs (%d rows)\n", file_kind, t_read, nrow(df)))
t1 <- Sys.time()
m_iid     <- feols(y ~ log_income | fe_group + year, data = df, weights = ~w, vcov = "iid",       fixef.tol = tol)
m_hc1     <- feols(y ~ log_income | fe_group + year, data = df, weights = ~w, vcov = "hetero",    fixef.tol = tol)
m_clust   <- feols(y ~ log_income | fe_group + year, data = df, weights = ~w,
                   cluster = as.formula(paste("~", cluster)), fixef.tol = tol)
elapsed <- as.numeric(Sys.time() - t1, units = "secs")
gamma          <- unname(m_iid$coefficients["log_income"])
se_iid         <- unname(sqrt(diag(m_iid$cov.scaled))["log_income"])
se_hc1         <- unname(sqrt(diag(m_hc1$cov.scaled))["log_income"])
se_clustered   <- unname(sqrt(diag(m_clust$cov.scaled))["log_income"])
r2 <- tryCatch(as.numeric(fitstat(m_iid, "r2", simplify = TRUE)), error = function(e) NA_real_)
out <- list(
  gamma              = gamma,
  gamma_se_iid       = se_iid,
  gamma_se_hc1       = se_hc1,
  gamma_se_clustered = se_clustered,
  r_squared          = r2,
  elapsed_sec        = elapsed,
  n_threads_used     = n_threads
)
write(jsonlite::toJSON(out, auto_unbox = TRUE, na = "null", digits = NA), out_json)
cat(sprintf("R fixest: gamma=%.6f, SE_clust=%.6f, elapsed=%.2fs\n", gamma, se_clustered, elapsed))
"""


def _r_has_duckdb(rscript: str = "Rscript") -> bool:
    """Probe whether R has duckdb + DBI for parquet handoff."""
    import subprocess
    code = "q(status = if (requireNamespace('duckdb', quietly=TRUE) && requireNamespace('DBI', quietly=TRUE)) 0 else 1)"
    try:
        r = subprocess.run([rscript, "-e", code], capture_output=True, timeout=20)
        return r.returncode == 0
    except Exception:
        return False


def _estimate_gamma_fixest_r(
    df, gamma_config, n_quantiles: int, n_obs: int, n_groups: int, cluster: str = "fe_group + year"
) -> Dict:
    """Run the gamma FE regression via R fixest (50-200x faster than pyfixest at scale)."""
    import json
    import os
    import subprocess
    import tempfile
    from pathlib import Path

    rscript = "Rscript"
    n_threads = int(os.environ.get("OMP_NUM_THREADS", available_cpus()))
    use_parquet = _r_has_duckdb(rscript)
    file_kind = "parquet" if use_parquet else "csv"
    logger.info(f"R fixest backend: handoff via {file_kind}, threads={n_threads}")

    columns = ["y", "log_income", "year", "fe_group", "w"]
    if cluster == "cluster":
        columns.append("cluster")

    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        if use_parquet:
            in_file = tmp / "prepped.parquet"
            df[columns].to_parquet(in_file, index=False, compression="zstd")
        else:
            in_file = tmp / "prepped.csv"
            df[columns].to_csv(in_file, index=False)
        script_file = tmp / "gamma.R"
        out_json = tmp / "result.json"
        script_file.write_text(_R_GAMMA_SCRIPT)

        cmd = [rscript, str(script_file), str(in_file), str(out_json),
               str(n_threads), file_kind, "1e-10", cluster]
        logger.info(f"Running R fixest: {' '.join(cmd[:3])} ...")
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.stdout:
            for line in proc.stdout.strip().splitlines():
                logger.info(f"  [R] {line}")
        if proc.returncode != 0:
            logger.error(proc.stderr)
            raise RuntimeError(f"R fixest exited {proc.returncode}")

        with open(out_json) as f:
            res = json.load(f)

    gamma = float(res["gamma"])
    gamma_se_iid = float(res["gamma_se_iid"])
    gamma_se_hc1 = float(res["gamma_se_hc1"])
    gamma_se_clustered = float(res["gamma_se_clustered"])
    gamma_se = gamma_se_clustered  # primary SE
    r_squared = float(res["r_squared"]) if res.get("r_squared") is not None else 0.0

    logger.info(f"Gamma: {gamma:.6f} (SE: {gamma_se:.6f}, R^2: {r_squared:.4f}) via R fixest")

    gamma_quantiles = _compute_quantiles(gamma, gamma_se, n_quantiles)
    return {
        "gamma": gamma,
        "gamma_se": gamma_se,
        "gamma_se_iid": gamma_se_iid,
        "gamma_se_hc1": gamma_se_hc1,
        "gamma_se_clustered": gamma_se_clustered,
        "r_squared": r_squared,
        "n_obs": n_obs,
        "n_fe_groups": n_groups,
        "gamma_quantiles": gamma_quantiles,
        "backend": "fixest",
    }


def quantile_probabilities(n_quantiles: int) -> List[float]:
    """Return the probabilities of the gamma quantiles, evenly spaced from 0.05 to 0.95."""
    return np.linspace(0.05, 0.95, n_quantiles).tolist()


def _compute_quantiles(gamma: float, gamma_se: float, n_quantiles: int) -> List[float]:
    """
    Generate gamma quantiles using normal distribution.

    Default: 19 quantiles from 5th to 95th percentile (vigintiles).
    """
    if n_quantiles < 1:
        return [gamma]

    if gamma_se <= 0:
        return [gamma] * n_quantiles

    # Quantile probabilities: evenly spaced from 0.05 to 0.95
    probs = quantile_probabilities(n_quantiles)
    quantiles = norm.ppf(probs, loc=gamma, scale=gamma_se)

    return quantiles.tolist()
