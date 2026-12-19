"""
Constrained regional fit: least squares under rules on the shape of the curve.

Each rule becomes rows a . theta >= b on theta = (intercept, alpha, beta) of

    y_norm = intercept + alpha*T + beta*T^2 + residual

For a quadratic every rule here is exact: the curvature is 2*beta, and the
slope alpha + 2*beta*T is linear in T, so it keeps its sign over a range when
it has it at both ends.

The fit of a region minimises the same sum of squares as the unconstrained
fit, under its rows. With three coefficients and a few rows, the solution is
found by trying each set of rows as equalities and keeping the one that
satisfies all rows with multipliers that are not negative.
"""

import itertools
from typing import List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

from ..config import ConstraintRule, RegionGroups

COEFFICIENTS = {"alpha": 1, "beta": 2}


def rule_rows(rule: ConstraintRule) -> List[Tuple[np.ndarray, float]]:
    """Return the rows a . theta >= b of one rule, as (a, b) pairs."""

    def unit(index: int, sign: float) -> np.ndarray:
        row = np.zeros(3)
        row[index] = sign
        return row

    if rule.type == "convex":
        return [(unit(2, 1.0), 0.0)]
    if rule.type == "concave":
        return [(unit(2, -1.0), 0.0)]
    if rule.type == "coef_sign":
        sign = 1.0 if rule.sign == "positive" else -1.0
        return [(unit(COEFFICIENTS[rule.coefficient], sign), 0.0)]
    if rule.type == "coef_bound":
        index = COEFFICIENTS[rule.coefficient]
        rows = []
        if rule.min is not None:
            rows.append((unit(index, 1.0), rule.min))
        if rule.max is not None:
            rows.append((unit(index, -1.0), -rule.max))
        return rows
    # monotone: the slope alpha + 2*beta*T has the sign at both ends of the range
    sign = 1.0 if rule.direction == "increasing" else -1.0
    return [(sign * np.array([0.0, 1.0, 2.0 * T]), 0.0) for T in rule.range]


def load_region_groups(
    source: Optional[RegionGroups], regions: Sequence[str], rules: Sequence[ConstraintRule]
) -> List[Optional[str]]:
    """
    Return the group of each region, None for a region the table does not list.

    Raises ValueError if the table gives a region two groups, or if a rule
    names a group that the table does not have.
    """
    if source is None:
        return [None] * len(regions)

    table = pd.read_csv(source.file, dtype=str)
    table = table[[source.region_column, source.group_column]].drop_duplicates()
    repeated = table[source.region_column][table[source.region_column].duplicated()]
    if len(repeated):
        raise ValueError(f"{source.file} gives two groups to: {sorted(set(repeated))[:5]}")

    known = set(table[source.group_column])
    named = {group for rule in rules for group in (rule.groups or [])}
    if named - known:
        raise ValueError(f"{source.file} has no group named: {sorted(named - known)}")

    group_of = dict(zip(table[source.region_column], table[source.group_column]))
    return [group_of.get(region) for region in regions]


def solve_rows(
    H: np.ndarray, g: np.ndarray, A: np.ndarray, b: np.ndarray, tol: float = 1e-9
) -> Tuple[np.ndarray, np.ndarray]:
    """
    Minimise 0.5 * theta' H theta - g' theta under A theta >= b, region by region.

    Parameters
    ----------
    H : numpy.ndarray
        X'X of each region, shape (n_regions, 3, 3).
    g : numpy.ndarray
        X'y of each region, shape (n_regions, 3).
    A, b : numpy.ndarray
        Rows shared by these regions, shapes (n_rows, 3) and (n_rows,).

    Returns
    -------
    theta : numpy.ndarray
        Coefficients, shape (n_regions, 3).
    binding : numpy.ndarray
        Rows that hold with equality, shape (n_regions, n_rows), boolean.

    Raises ValueError if the rows cannot all hold in some region. A region
    whose sums are not finite keeps its unconstrained solution, as in the fit
    without rules.
    """
    n_regions, n_rows = g.shape[0], len(b)
    H_inv = np.linalg.inv(H)
    theta_free = np.einsum("rij,rj->ri", H_inv, g)
    scale = 1.0 + np.abs(b).max() + np.abs(theta_free @ A.T).max(axis=1)

    best = theta_free.copy()
    best_objective = np.full(n_regions, np.inf)
    found = np.zeros(n_regions, dtype=bool)

    for size in range(min(n_rows, 3) + 1):
        for chosen in itertools.combinations(range(n_rows), size):
            theta = theta_free
            multipliers_ok = np.ones(n_regions, dtype=bool)
            if size:
                rows = A[list(chosen)]
                M = np.einsum("kp,rpq,lq->rkl", rows, H_inv, rows)
                singular = np.linalg.svd(M, compute_uv=False)
                independent = singular[:, -1] > 1e-12 * np.maximum(singular[:, 0], 1e-300)
                M = np.where(independent[:, None, None], M, np.eye(size))
                gap = b[list(chosen)] - theta_free @ rows.T
                multipliers = np.linalg.solve(M, gap[:, :, None])[:, :, 0]
                theta = theta_free + np.einsum("rpq,kq,rk->rp", H_inv, rows, multipliers)
                allowed = -tol * np.maximum(1.0, np.abs(multipliers).max(axis=1))
                multipliers_ok = independent & (multipliers >= allowed[:, None]).all(axis=1)

            feasible = (theta @ A.T - b >= -tol * scale[:, None]).all(axis=1)
            good = feasible & multipliers_ok
            objective = 0.5 * np.einsum("ri,rij,rj->r", theta, H, theta)
            objective -= np.einsum("ri,ri->r", g, theta)
            update = good & (objective < best_objective)
            best[update] = theta[update]
            best_objective[update] = objective[update]
            found |= good

    finite = np.isfinite(theta_free).all(axis=1)
    if not found[finite].all():
        unsolved = int((~found[finite]).sum())
        raise ValueError(f"The constraints cannot all hold in {unsolved} regions")

    binding = (best @ A.T - b) <= 1e-8 * scale[:, None]
    return best, binding


def fit_under_rules(
    H: np.ndarray,
    g: np.ndarray,
    rules: Sequence[ConstraintRule],
    groups: Sequence[Optional[str]],
) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """
    Fit every region under the rules that apply to its group.

    A rule without groups applies to every region. A region without a group
    gets only those rules.

    Returns
    -------
    theta : numpy.ndarray
        Coefficients (intercept, alpha, beta), shape (n_regions, 3).
    spread : numpy.ndarray
        (X'X)^-1 with the directions of the binding rows removed, shape
        (n_regions, 3, 3). Times the residual variance it is the covariance of
        the coefficients, with no variance along a rule that binds.
    n_free : numpy.ndarray
        Coefficients left free in each region, 3 where no rule binds.
    """
    n_regions = g.shape[0]
    H_inv = np.linalg.inv(H)
    theta = np.einsum("rij,rj->ri", H_inv, g)
    spread = H_inv.copy()
    n_free = np.full(n_regions, 3)
    if not rules or not n_regions:
        return theta, spread, n_free

    applies = np.array(
        [[rule.groups is None or group in rule.groups for rule in rules] for group in groups]
    )
    for pattern in np.unique(applies, axis=0):
        regions = np.where((applies == pattern).all(axis=1))[0]
        rows = [row for rule, on in zip(rules, pattern) if on for row in rule_rows(rule)]
        if not rows:
            continue
        A = np.array([a for a, _ in rows])
        b = np.array([value for _, value in rows])
        theta[regions], binding = solve_rows(H[regions], g[regions], A, b)

        for bound in np.unique(binding, axis=0):
            if not bound.any():
                continue
            subset = regions[(binding == bound).all(axis=1)]
            held = A[bound]
            inner = np.linalg.pinv(np.einsum("kp,rpq,lq->rkl", held, H_inv[subset], held))
            removed = np.einsum(
                "rpq,kq,rkl,lm,rmn->rpn", H_inv[subset], held, inner, held, H_inv[subset]
            )
            left = H_inv[subset] - removed
            # What is left along a binding row is rounding error, written as zero
            noise = 1e-12 * np.abs(H_inv[subset]).max(axis=(1, 2), keepdims=True)
            spread[subset] = np.where(np.abs(left) <= noise, 0.0, left)
            n_free[subset] = 3 - np.linalg.matrix_rank(held)

    return theta, spread, n_free
