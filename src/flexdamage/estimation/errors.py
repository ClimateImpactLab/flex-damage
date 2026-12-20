"""
Error term computation: rho, zeta, eta.

All columns are guaranteed by the standardized parquet.

Following the R reference (alphafit.R):
    - rho: Correlation between regional and global residuals
    - zeta: Slope of |residuals| vs T (no intercept)
    - eta: Std dev of residual noise after removing zeta*T

Design notes:
- COALESCE(sdev, 0) handles NULL sdev without conditional SQL
- scenario = g.scenario OR (NULL = NULL) handles NULL scenario
- Regional params passed via temp parquet, not DataFrame registration
- One SQL query computes all error terms

All SQL uses only the standard columns from 'standardized' view:
region, year, y, T, log_income, w, sdev, scenario, y_sign
"""

import logging
import os
import tempfile
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

from ..config import RunConfig

logger = logging.getLogger(__name__)


def compute_all_error_terms(
    con: duckdb.DuckDBPyConnection,
    regional_params: pd.DataFrame,
    gamma: float,
    config: RunConfig,
) -> pd.DataFrame:
    """
    Compute error structure parameters (rho, zeta, eta) for all regions.

    Computes the error decomposition for Monte Carlo sampling::

        epsilon = rho * u_global + zeta * T * v_scenario + eta * noise

    Parameters
    ----------
    con : duckdb.DuckDBPyConnection
        Active DuckDB connection with 'standardized' view.
    regional_params : pandas.DataFrame
        Regional parameters with columns [region, intercept, alpha, beta].
    gamma : float
        Gamma value used for income normalization.
    config : RunConfig
        Pipeline configuration.

    Returns
    -------
    pandas.DataFrame
        Error parameters with columns:

        - region : str - Region identifier
        - rho : float - Correlation with global residual process
        - zeta : float - Temperature-dependent error scale
        - eta : float - Residual noise standard deviation
        - rsqr2 : float - R-squared of error model fit
        - no_variation : bool - True where the outcome of the region has no
          variation, so its residuals have no correlation and rho is 0
    """
    # Step 1: Write regional params to temp parquet (NEVER register DataFrame!)
    fd, params_path = tempfile.mkstemp(suffix=".parquet", prefix="flexdamage_params_")
    os.close(fd)

    try:
        # Write params to parquet
        regional_params[["region", "intercept", "alpha", "beta"]].to_parquet(
            params_path, index=False
        )

        # Create view from parquet
        con.execute(f"""
            CREATE OR REPLACE VIEW params AS
            SELECT * FROM read_parquet('{params_path}')
        """)

        # Step 2: Compute global polynomial (for rho)
        # Group by scenario + year (scenario is always present, may be NULL)
        con.execute(f"""
            CREATE OR REPLACE VIEW global_agg AS
            SELECT
                year,
                scenario,
                SUM(w * y) / SUM(w) AS y_mean,
                SUM(w * T) / SUM(w) AS T_mean,
                SUM(w * EXP(log_income)) / SUM(w) AS gdp_mean,
                SUM(w) AS total_w
            FROM standardized
            WHERE ISFINITE(y) AND ISFINITE(log_income) AND w > 0
            GROUP BY year, scenario
        """)

        # Normalize global
        con.execute(f"""
            CREATE OR REPLACE VIEW global_normed AS
            SELECT
                year,
                scenario,
                y_mean,
                T_mean,
                gdp_mean,
                total_w,
                y_mean / POWER(gdp_mean, {gamma}) AS y_normed,
                T_mean * T_mean AS T2_mean
            FROM global_agg
            WHERE gdp_mean > 0 AND ISFINITE(y_mean / POWER(gdp_mean, {gamma}))
        """)

        # Fit global polynomial via sufficient statistics
        g_stats = con.execute("""
            SELECT
                SUM(total_w) AS sw,
                SUM(total_w * T_mean) AS swT,
                SUM(total_w * T2_mean) AS swT2,
                SUM(total_w * T_mean * T_mean) AS swTT,
                SUM(total_w * T_mean * T2_mean) AS swTT2,
                SUM(total_w * T2_mean * T2_mean) AS swT2T2,
                SUM(total_w * y_normed) AS swy,
                SUM(total_w * T_mean * y_normed) AS swTy,
                SUM(total_w * T2_mean * y_normed) AS swT2y
            FROM global_normed
        """).fetchone()

        intercept_g, alpha_g, beta_g = _solve_global_polynomial(g_stats, gamma)

        # Create global residuals view
        con.execute(f"""
            CREATE OR REPLACE VIEW global_resids AS
            SELECT
                year,
                scenario,
                y_normed - ({intercept_g} + {alpha_g} * T_mean + {beta_g} * T2_mean)
                    AS global_resid
            FROM global_normed
        """)

        # Step 3: ALL error terms in ONE query
        # Key design choices:
        # - COALESCE(sdev, 0) handles NULL sdev without conditional SQL
        # - (scenario = g.scenario OR (scenario IS NULL AND g.scenario IS NULL))
        #   handles NULL scenario comparison
        result = con.execute(f"""
            WITH obs_resids AS (
                SELECT
                    s.region,
                    s.year,
                    s.scenario,
                    s.T,
                    (s.y * EXP(-({gamma}) * s.log_income))
                        - (p.intercept + p.alpha * s.T + p.beta * s.T * s.T)
                        AS resid,
                    SQRT(
                        POWER(
                            (s.y * EXP(-({gamma}) * s.log_income))
                            - (p.intercept + p.alpha * s.T + p.beta * s.T * s.T)
                        , 2)
                        + POWER(COALESCE(s.sdev, 0) * EXP(-({gamma}) * s.log_income), 2)
                    ) AS total_error
                FROM standardized s
                JOIN params p ON s.region = p.region
                WHERE ISFINITE(s.y) AND ISFINITE(s.log_income) AND ISFINITE(s.T)
            ),
            with_global AS (
                SELECT
                    o.region,
                    o.year,
                    o.T,
                    o.resid,
                    o.total_error,
                    g.global_resid
                FROM obs_resids o
                LEFT JOIN global_resids g
                    ON o.year = g.year
                    AND (o.scenario = g.scenario
                         OR (o.scenario IS NULL AND g.scenario IS NULL))
            ),
            per_region AS (
                SELECT
                    region,
                    CORR(resid, global_resid) AS rho,
                    MAX(resid) - MIN(resid) AS resid_range,
                    COUNT(*) AS n,
                    SUM(T * total_error) AS sum_TE,
                    SUM(T * T) AS sum_TT,
                    SUM(total_error * total_error) AS sum_EE
                FROM with_global
                WHERE total_error IS NOT NULL
                  AND ISFINITE(total_error)
                  AND global_resid IS NOT NULL
                GROUP BY region
                HAVING COUNT(*) >= 3
            )
            -- Residuals that do not vary have no correlation: rho is 0 there
            SELECT
                region,
                CASE WHEN resid_range = 0 THEN 0 ELSE COALESCE(rho, 0) END AS rho,
                resid_range = 0 AS no_variation,
                CASE WHEN sum_TT > 0 THEN sum_TE / sum_TT ELSE 0 END AS zeta,
                n,
                sum_EE,
                sum_TE,
                sum_TT
            FROM per_region
        """).df()

        return _error_terms_table(result, regional_params, gamma)

    finally:
        # Cleanup temp parquet
        Path(params_path).unlink(missing_ok=True)


def global_residuals_from_means(means: pd.DataFrame, gamma: float) -> pd.DataFrame:
    """
    Fit the global polynomial from weighted sums and return its residuals.

    The sums add over any split of the rows, so the table can come from
    partial sums.

    Parameters
    ----------
    means : pandas.DataFrame
        One row per year and scenario with the columns year, scenario, sum_w,
        sum_wy, sum_wT and sum_wgdp: the sums of w, w * y, w * T and
        w * exp(log_income). The scenario may be missing.
    gamma : float
        Gamma value used for income normalization.

    Returns
    -------
    pandas.DataFrame
        Columns year, scenario and global_resid, for the years and scenarios
        with a positive mean income and a finite normalized outcome.
    """
    total_w = means["sum_w"].to_numpy(dtype=float)
    y_mean = means["sum_wy"].to_numpy(dtype=float) / total_w
    T_mean = means["sum_wT"].to_numpy(dtype=float) / total_w
    gdp_mean = means["sum_wgdp"].to_numpy(dtype=float) / total_w
    with np.errstate(over="ignore", divide="ignore", invalid="ignore"):
        y_normed = y_mean / np.power(gdp_mean, gamma)
    keep = (gdp_mean > 0) & np.isfinite(y_normed)
    total_w, T_mean, y_normed = total_w[keep], T_mean[keep], y_normed[keep]
    T2_mean = T_mean * T_mean

    if not keep.any():
        g_stats = [None] * 9
    else:
        with np.errstate(over="ignore", invalid="ignore"):
            g_stats = [
                total_w.sum(),
                (total_w * T_mean).sum(),
                (total_w * T2_mean).sum(),
                (total_w * T_mean * T_mean).sum(),
                (total_w * T_mean * T2_mean).sum(),
                (total_w * T2_mean * T2_mean).sum(),
                (total_w * y_normed).sum(),
                (total_w * T_mean * y_normed).sum(),
                (total_w * T2_mean * y_normed).sum(),
            ]
    intercept_g, alpha_g, beta_g = _solve_global_polynomial(g_stats, gamma)

    return pd.DataFrame({
        "year": means["year"].to_numpy()[keep],
        "scenario": means["scenario"].to_numpy()[keep],
        "global_resid": y_normed - (intercept_g + alpha_g * T_mean + beta_g * T2_mean),
    })


def error_terms_from_sums(
    sums: pd.DataFrame,
    regional_params: pd.DataFrame,
    gamma: float,
) -> pd.DataFrame:
    """
    Compute error structure parameters (rho, zeta, eta) from sums by region.

    With r the residual of a row from the curve of its region, g the global
    residual of its year and scenario, and E its total error, the sums run
    over the rows with a finite E and a global residual. They add over any
    split of the rows, the lowest and highest residual taken across the parts.

    Parameters
    ----------
    sums : pandas.DataFrame
        One row per region with the columns region, n, sum_r, sum_g, sum_rr,
        sum_gg, sum_rg, min_r, max_r, sum_TE, sum_TT and sum_EE.
    regional_params : pandas.DataFrame
        Regional parameters the residuals were computed with.
    gamma : float
        Gamma value used for income normalization.

    Returns
    -------
    pandas.DataFrame
        Error parameters, as returned by compute_all_error_terms.
    """
    # A region needs 3 rows
    sums = sums[sums["n"] >= 3].reset_index(drop=True)
    n = sums["n"].to_numpy(dtype=float)
    sum_r = sums["sum_r"].to_numpy(dtype=float)
    sum_g = sums["sum_g"].to_numpy(dtype=float)
    sum_TE = sums["sum_TE"].to_numpy(dtype=float)
    sum_TT = sums["sum_TT"].to_numpy(dtype=float)

    # Correlation of r and g from the centred sums
    with np.errstate(divide="ignore", invalid="ignore"):
        cov = sums["sum_rg"].to_numpy(dtype=float) - sum_r * sum_g / n
        var_r = sums["sum_rr"].to_numpy(dtype=float) - sum_r**2 / n
        var_g = sums["sum_gg"].to_numpy(dtype=float) - sum_g**2 / n
        rho = cov / np.sqrt(var_r * var_g)
        zeta = np.where(sum_TT > 0, sum_TE / sum_TT, 0.0)

    # Residuals that do not vary have no correlation: rho is 0 there
    no_variation = (sums["max_r"].to_numpy(dtype=float) - sums["min_r"].to_numpy(dtype=float)) == 0
    rho = np.where(no_variation, 0.0, rho)

    result = pd.DataFrame({
        "region": sums["region"].to_numpy(),
        "rho": rho,
        "no_variation": no_variation,
        "zeta": zeta,
        "n": sums["n"].to_numpy(),
        "sum_EE": sums["sum_EE"].to_numpy(dtype=float),
        "sum_TE": sum_TE,
        "sum_TT": sum_TT,
    })
    return _error_terms_table(result, regional_params, gamma)


def _solve_global_polynomial(g_stats, gamma: float) -> np.ndarray:
    """Solve the weighted global polynomial from its nine sums."""
    # Check for NULL values (can happen with empty data)
    if any(v is None for v in g_stats):
        raise RuntimeError(
            f"Error terms cannot be computed at gamma {gamma}: no data for the global fit"
        )

    # Solve 3x3 for global polynomial: y_normed = intercept + alpha*T + beta*T^2
    XtWX = np.array([
        [g_stats[0], g_stats[1], g_stats[2]],
        [g_stats[1], g_stats[3], g_stats[4]],
        [g_stats[2], g_stats[4], g_stats[5]]
    ])
    XtWy = np.array([g_stats[6], g_stats[7], g_stats[8]])

    # Add small regularization for numerical stability
    try:
        g_coef = np.linalg.solve(XtWX + 1e-10 * np.eye(3), XtWy)
    except np.linalg.LinAlgError:
        g_coef = np.linalg.lstsq(XtWX, XtWy, rcond=None)[0]

    if not np.isfinite(g_coef).all():
        raise RuntimeError(
            f"Error terms cannot be computed at gamma {gamma}: the global fit has no solution"
        )
    return g_coef


def _error_terms_table(
    result: pd.DataFrame,
    regional_params: pd.DataFrame,
    gamma: float,
) -> pd.DataFrame:
    """Compute eta and rsqr2 by region and check that every region has its error terms."""
    if result.empty:
        raise RuntimeError(
            f"Error terms cannot be computed at gamma {gamma}: no region has enough rows"
        )

    # Compute eta and rsqr2 in numpy
    zeta = result["zeta"].values
    sum_EE = result["sum_EE"].values
    sum_TE = result["sum_TE"].values
    sum_TT = result["sum_TT"].values
    n = result["n"].values.astype(float)

    # SSR for no-intercept model: sum((E - zeta*T)^2) = sum_EE - 2*zeta*sum_TE + zeta^2*sum_TT
    SSR = sum_EE - 2 * zeta * sum_TE + zeta**2 * sum_TT
    SSR = np.maximum(SSR, 0)  # Numerical safety

    # eta = sqrt(SSR / (n-1)) (std dev of residuals)
    eta = np.zeros(len(n))
    valid = n > 1
    eta[valid] = np.sqrt(SSR[valid] / (n[valid] - 1))

    # rsqr2 for no-intercept model: 1 - SSR / sum_EE
    rsqr2 = np.zeros(len(n))
    valid_ee = sum_EE > 0
    rsqr2[valid_ee] = np.clip(1.0 - SSR[valid_ee] / sum_EE[valid_ee], 0, 1)

    errors = pd.DataFrame({
        "region": result["region"].values,
        "rho": result["rho"].values,
        "zeta": zeta,
        "eta": eta,
        "rsqr2": rsqr2,
        "no_variation": result["no_variation"].values.astype(bool),
    })

    # Every region needs its error terms, and each of them a number
    missing = sorted(set(regional_params["region"]) - set(errors["region"]))
    finite = np.isfinite(errors[["rho", "zeta", "eta"]].to_numpy(dtype=float)).all(axis=1)
    if missing or not finite.all():
        without = missing + errors.loc[~finite, "region"].tolist()
        raise RuntimeError(
            f"Error terms cannot be computed at gamma {gamma} for {len(without)} regions, "
            f"the first: {without[:5]}"
        )
    return errors


def compute_global_residuals(
    con: duckdb.DuckDBPyConnection,
    gamma: float,
) -> dict:
    """
    Fit global (population-weighted) polynomial and return coefficients.

    Creates VIEW 'global_resids' in DuckDB containing:
        year, scenario, global_resid

    This is called internally by compute_all_error_terms, but exposed
    for cases where you need the global polynomial separately.

    Args:
        con: DuckDB connection with 'standardized' VIEW
        gamma: Gamma value to use for normalization

    Returns:
        {"alpha_global": float, "beta_global": float, "r_squared": float}
    """
    # Aggregate to global level
    con.execute(f"""
        CREATE OR REPLACE VIEW _global_agg AS
        SELECT
            year,
            scenario,
            SUM(w * y) / SUM(w) AS y_mean,
            SUM(w * T) / SUM(w) AS T_mean,
            SUM(w * EXP(log_income)) / SUM(w) AS gdp_mean,
            SUM(w) AS total_w
        FROM standardized
        WHERE ISFINITE(y) AND ISFINITE(log_income) AND w > 0
        GROUP BY year, scenario
    """)

    # Normalize
    con.execute(f"""
        CREATE OR REPLACE VIEW _global_normed AS
        SELECT *,
            y_mean / POWER(gdp_mean, {gamma}) AS y_normed,
            T_mean * T_mean AS T2_mean
        FROM _global_agg
        WHERE gdp_mean > 0
    """)

    # Sufficient statistics
    stats = con.execute("""
        SELECT
            COUNT(*) AS n,
            SUM(total_w) AS sum_w,
            SUM(total_w * T_mean) AS sum_wT,
            SUM(total_w * T2_mean) AS sum_wT2,
            SUM(total_w * T_mean * T_mean) AS sum_wT2_raw,
            SUM(total_w * T_mean * T2_mean) AS sum_wT3,
            SUM(total_w * T2_mean * T2_mean) AS sum_wT4,
            SUM(total_w * y_normed) AS sum_wy,
            SUM(total_w * T_mean * y_normed) AS sum_wTy,
            SUM(total_w * T2_mean * y_normed) AS sum_wT2y,
            SUM(total_w * y_normed * y_normed) AS sum_wy2
        FROM _global_normed
    """).fetchone()

    n = stats[0]
    if n < 3:
        logger.warning("Not enough global observations for polynomial fit")
        return {"alpha_global": 0.0, "beta_global": 0.0, "r_squared": 0.0}

    sum_w = stats[1]
    sum_wT = stats[2]
    sum_wT2 = stats[3]
    sum_wT2_raw = stats[4]
    sum_wT3 = stats[5]
    sum_wT4 = stats[6]
    sum_wy = stats[7]
    sum_wTy = stats[8]
    sum_wT2y = stats[9]
    sum_wy2 = stats[10]

    # Solve WLS: [intercept, alpha, beta]
    XtWX = np.array([
        [sum_w, sum_wT, sum_wT2],
        [sum_wT, sum_wT2_raw, sum_wT3],
        [sum_wT2, sum_wT3, sum_wT4]
    ])
    XtWy = np.array([sum_wy, sum_wTy, sum_wT2y])

    try:
        coef = np.linalg.solve(XtWX + 1e-10 * np.eye(3), XtWy)
    except np.linalg.LinAlgError:
        coef = np.linalg.lstsq(XtWX, XtWy, rcond=None)[0]

    intercept_g, alpha_g, beta_g = coef

    # Create residuals view
    con.execute(f"""
        CREATE OR REPLACE VIEW global_resids AS
        SELECT
            year,
            scenario,
            y_normed - ({intercept_g} + {alpha_g} * T_mean + {beta_g} * T2_mean)
                AS global_resid
        FROM _global_normed
    """)

    # Compute R^2
    y_mean_global = sum_wy / sum_w
    SST = sum_wy2 - sum_w * y_mean_global**2
    SSR = sum_wy2 - 2 * np.dot(coef, XtWy) + np.dot(coef, XtWX @ coef)

    if SST > 0:
        r_squared = max(0.0, min(1.0, 1 - SSR / SST))
    else:
        r_squared = 0.0

    logger.info(f"Global polynomial: alpha={alpha_g:.6f}, beta={beta_g:.6f}, R^2={r_squared:.4f}")

    return {
        "alpha_global": float(alpha_g),
        "beta_global": float(beta_g),
        "r_squared": float(r_squared),
    }
