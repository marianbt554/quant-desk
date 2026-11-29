"""Tail risk: value at risk and expected shortfall (CVaR).

Conventions: inputs are simple returns (e.g. -0.05 for a 5% loss); outputs are reported
as positive loss fractions (0.05 means "lose 5%"). `alpha` is the tail probability, so
alpha=0.05 is "the worst 5% of periods".
"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd
from scipy import stats


def _clean(returns: pd.Series | np.ndarray) -> np.ndarray:
    raw = np.asarray(returns, dtype=float)
    arr: np.ndarray = np.asarray(raw[np.isfinite(raw)], dtype=float)
    if arr.size == 0:
        raise ValueError("no finite returns")
    return arr


def _check_alpha(alpha: float) -> None:
    if not 0.0 < alpha < 0.5:
        raise ValueError("alpha must be in (0, 0.5)")


def historical_var(returns: pd.Series | np.ndarray, alpha: float = 0.05) -> float:
    """Historical VaR: the loss at the alpha-quantile of the empirical distribution."""
    _check_alpha(alpha)
    return float(-np.quantile(_clean(returns), alpha))


def historical_cvar(returns: pd.Series | np.ndarray, alpha: float = 0.05) -> float:
    """Historical expected shortfall: the average loss in the worst `alpha` share of periods.

    Uses the worst ceil(alpha * n) observations so that it is never smaller than the VaR.
    """
    _check_alpha(alpha)
    arr = np.sort(_clean(returns))
    k = max(1, math.ceil(alpha * arr.size))
    return float(-arr[:k].mean())


def student_t_cvar(returns: pd.Series | np.ndarray, alpha: float = 0.05) -> float:
    """Parametric expected shortfall under a fitted Student-t distribution.

    Fat tails are the norm in markets (Mandelbrot 1963, Cont 2001), so a normal curve
    understates crashes. The degrees of freedom are fitted by maximum likelihood.
    """
    _check_alpha(alpha)
    arr = _clean(returns)
    if arr.size < 30:
        raise ValueError("need at least 30 returns to fit a Student-t")
    df, loc, scale = stats.t.fit(arr)
    df = max(float(df), 2.05)  # ES is infinite for df <= 1 and unstable near 2
    q = stats.t.ppf(alpha, df)
    es_std = stats.t.pdf(q, df) / alpha * (df + q**2) / (df - 1)
    return float(-(loc - scale * es_std))


def normal_cvar(returns: pd.Series | np.ndarray, alpha: float = 0.05) -> float:
    """Gaussian expected shortfall. Kept as a comparison: it usually understates the tail."""
    _check_alpha(alpha)
    arr = _clean(returns)
    mu, sd = float(arr.mean()), float(arr.std(ddof=1))
    z = stats.norm.ppf(alpha)
    return float(-(mu - sd * stats.norm.pdf(z) / alpha))
