"""
Gamma (income elasticity) estimation on cell sums.

The gamma regression is weighted least squares of y on log income with two
fixed effects, the group and the year. A cell is one group in one year. Both
fixed effects are constant inside a cell, so the fit depends on the rows only
through seven sums per cell:

    n, sum_w, sum_wx, sum_wy, sum_wxx, sum_wxy, sum_wyy

with x the log income, y the dependent variable and w the weight. The sums add
over any split of the rows, so the cells can come from partial sums.

The fit is the exact least squares solution. Its variances follow pyfixest
with singleton fixed effects dropped and the small sample corrections
ssc(k_adj=True, k_fixef="nonnested", G_adj=True, G_df="min").
"""

from dataclasses import dataclass
from typing import List, Optional

import numpy as np
import pandas as pd
from scipy import sparse

SUM_COLUMNS = ["n", "sum_w", "sum_wx", "sum_wy", "sum_wxx", "sum_wxy", "sum_wyy"]


@dataclass
class CellFit:
    """
    Gamma regression fitted on cell sums.

    Attributes
    ----------
    gamma : float
        Coefficient of log income.
    se_iid : float
        Homoskedastic standard error.
    se_clustered : float
        Standard error clustered by group and year, or by the cluster column.
    r_squared : float
        R-squared of the regression with its fixed effects.
    n_obs : int
        Rows of the cells, before singleton fixed effects are dropped.
    n_fe_groups : int
        Groups of the cells, before singleton fixed effects are dropped.
    n_used : int
        Rows of the regression.
    n_groups : int
        Groups of the regression.
    n_years : int
        Years of the regression.
    sum_wxx : float
        Sum of w times the squared log income, the fixed effects taken out.
    effects : pandas.DataFrame
        One row per cell of the regression with its keys and the sum of its
        group and year effects on log income (effect_x) and on the dependent
        variable (effect_y).
    """

    gamma: float
    se_iid: float
    se_clustered: float
    r_squared: float
    n_obs: int
    n_fe_groups: int
    n_used: int
    n_groups: int
    n_years: int
    sum_wxx: float
    effects: pd.DataFrame

    def se_hc1(self, sum_squared_scores: float) -> float:
        """
        Return the HC1 standard error.

        Parameters
        ----------
        sum_squared_scores : float
            Sum over the rows of the regression of (w * xt * e)^2, where
            xt = x - effect_x and e = (y - effect_y) - gamma * xt. It is not a
            function of the cell sums, so it comes from the rows.
        """
        return hc1_standard_error(
            sum_squared_scores, self.n_used, self.n_groups, self.n_years, self.sum_wxx
        )


def hc1_standard_error(
    sum_squared_scores: float, n_used: int, n_groups: int, n_years: int, sum_wxx: float
) -> float:
    """Return the HC1 standard error from the sum of the squared scores of the rows."""
    scale = n_used / (n_used - n_groups - n_years)
    return float(np.sqrt(scale * sum_squared_scores) / sum_wxx)


def fit_cells(
    cells: pd.DataFrame,
    group: List[str],
    year: str = "year",
    cluster: Optional[str] = None,
) -> CellFit:
    """
    Fit the gamma regression on a table of cell sums.

    Parameters
    ----------
    cells : pandas.DataFrame
        One row per cell with the columns of the group, the year, the cluster
        column if any, and the seven sums of SUM_COLUMNS.
    group : list of str
        Columns that make the group fixed effect.
    year : str
        Column of the year fixed effect.
    cluster : str, optional
        Column to cluster the standard error by. It must be part of the cell.
        Without it the standard error is clustered by group and by year.

    Returns
    -------
    CellFit
        The fit and the effects of its cells.
    """
    keys = list(group) + [year] + ([cluster] if cluster else [])
    group_id = cells.groupby(list(group), sort=False).ngroup().to_numpy()
    year_id = pd.factorize(cells[year])[0]
    count = cells["n"].to_numpy(dtype=np.int64)
    n_obs = int(count.sum())
    n_fe_groups = int(group_id.max()) + 1 if len(cells) else 0

    # Singleton fixed effects are dropped until none is left
    kept = np.ones(len(cells), dtype=bool)
    while True:
        in_group = np.bincount(group_id[kept], count[kept], minlength=n_fe_groups)
        in_year = np.bincount(year_id[kept], count[kept], minlength=year_id.max() + 1)
        alone = kept & ((in_group[group_id] == 1) | (in_year[year_id] == 1))
        if not alone.any():
            break
        kept &= ~alone
    cells = cells[kept]
    g = pd.factorize(group_id[kept])[0]
    t = pd.factorize(year_id[kept])[0]
    n_groups, n_years = int(g.max()) + 1, int(t.max()) + 1
    n_used = int(count[kept].sum())

    W = cells["sum_w"].to_numpy(dtype=float)
    Sx = cells["sum_wx"].to_numpy(dtype=float)
    Sy = cells["sum_wy"].to_numpy(dtype=float)
    Syy = cells["sum_wyy"].to_numpy(dtype=float)
    x_mean, y_mean = Sx / W, Sy / W

    # Moments inside the cells, centred on the cell means
    Cxx = cells["sum_wxx"].to_numpy(dtype=float) - Sx * x_mean
    Cxy = cells["sum_wxy"].to_numpy(dtype=float) - Sx * y_mean
    Cyy = Syy - Sy * y_mean

    # Weighted projection of the cell means on group and year effects. Eliminating the
    # group effects leaves a system of the size of the years, solved without iterating
    weights = sparse.csr_matrix((W, (g, t)), shape=(n_groups, n_years))
    W_group = np.bincount(g, W, n_groups)
    W_year = np.bincount(t, W, n_years)
    schur = np.diag(W_year) - (weights.T @ sparse.diags(1 / W_group) @ weights).toarray()

    def effects_of(mean):
        by_group = np.bincount(g, W * mean, n_groups)
        by_year = np.bincount(t, W * mean, n_years)
        # Groups that are not connected make the system singular: any solution gives the
        # same fitted values
        b = np.linalg.lstsq(schur, by_year - weights.T @ (by_group / W_group), rcond=None)[0]
        a = (by_group - weights @ b) / W_group
        return a[g] + b[t]

    effect_x, effect_y = effects_of(x_mean), effects_of(y_mean)
    dx, dy = x_mean - effect_x, y_mean - effect_y
    XX = float((Cxx + W * dx**2).sum())
    XY = float((Cxy + W * dx * dy).sum())
    YY = float((Cyy + W * dy**2).sum())
    gamma = XY / XX
    ssr = YY - gamma * XY

    # The score of a cell is the sum of w * xt * e over its rows
    score = (Cxy + W * dx * dy) - gamma * (Cxx + W * dx**2)
    if cluster is None:
        # Two-way: by group, by year, less their intersection, the cell
        meat = (
            (np.bincount(g, score) ** 2).sum()
            + (np.bincount(t, score) ** 2).sum()
            - (score**2).sum()
        )
        n_clusters = min(n_groups, n_years, len(cells))
        # Both fixed effects carry the name of a cluster, so each counts once
        k = 2
    else:
        c = pd.factorize(cells[cluster])[0]
        meat = (np.bincount(c, score) ** 2).sum()
        n_clusters = int(c.max()) + 1
        # A fixed effect whose levels each lie in one cluster counts once
        k = 1 + (n_groups + n_years - 1)
        nested = [_nested(g, c, n_groups), _nested(t, c, n_years)]
        if any(nested):
            k += sum(nested) - (n_groups if nested[0] else 0) - (n_years if nested[1] else 0)
    small_sample = (n_used - 1) / (n_used - k) * n_clusters / (n_clusters - 1)
    se_clustered = np.sqrt(small_sample * meat) / XX

    sst = Syy.sum() - Sy.sum() ** 2 / W.sum()
    effects = cells[keys].reset_index(drop=True)
    effects["effect_x"] = effect_x
    effects["effect_y"] = effect_y

    return CellFit(
        gamma=float(gamma),
        se_iid=float(np.sqrt(ssr / (n_used - n_groups - n_years) / XX)),
        se_clustered=float(se_clustered),
        r_squared=float(1 - ssr / sst),
        n_obs=n_obs,
        n_fe_groups=n_fe_groups,
        n_used=n_used,
        n_groups=n_groups,
        n_years=n_years,
        sum_wxx=XX,
        effects=effects,
    )


def _nested(level: np.ndarray, cluster: np.ndarray, n_levels: int) -> bool:
    """Return whether every level of a fixed effect lies in one cluster."""
    first = np.full(n_levels, -1)
    first[level] = cluster
    return bool((first[level] == cluster).all())
