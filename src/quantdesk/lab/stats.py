"""Statistics that correct a backtest for luck and for the number of variants tried.

References:
- Bailey, D. and López de Prado, M. (2012). "The Sharpe Ratio Efficient Frontier."
  Journal of Risk. (Probabilistic Sharpe ratio.)
- Bailey, D. and López de Prado, M. (2014). "The Deflated Sharpe Ratio: Correcting for
  Selection Bias, Backtest Overfitting and Non-Normality." Journal of Portfolio Management.
- Harvey, C., Liu, Y. and Zhu, H. (2016). "... and the Cross-Section of Expected Returns."
  Review of Financial Studies. (Why the bar must rise with every extra test.)

All Sharpe ratios here are *per period* (not annualised) unless the name says otherwise,
because the formulas are written in per-observation units.
"""

from __future__ import annotations

import math
from collections.abc import Sequence

import numpy as np
from scipy import stats

EULER_GAMMA = 0.5772156649015329


def _sr_std_error(sr: float, n_obs: int, skew: float, kurtosis: float) -> float:
    """Standard error of an estimated Sharpe ratio under non-normal returns (Mertens 2002)."""
    if n_obs < 2:
        raise ValueError("need at least 2 observations")
    var = (1.0 - skew * sr + (kurtosis - 1.0) / 4.0 * sr**2) / (n_obs - 1)
    return math.sqrt(max(var, 1e-18))


def probabilistic_sharpe(
    sr: float, sr_benchmark: float, n_obs: int, skew: float = 0.0, kurtosis: float = 3.0
) -> float:
    """P(true Sharpe > sr_benchmark) given an observed per-period Sharpe `sr`."""
    se = _sr_std_error(sr, n_obs, skew, kurtosis)
    return float(stats.norm.cdf((sr - sr_benchmark) / se))


def expected_max_sharpe(n_trials: int, sr_variance: float) -> float:
    """Expected maximum Sharpe among `n_trials` independent variants with zero true skill.

    This is the bar a "best" variant has to clear just to beat pure luck.
    """
    if n_trials < 1:
        raise ValueError("n_trials must be at least 1")
    if n_trials == 1:
        return 0.0
    sd = math.sqrt(max(sr_variance, 0.0))
    z1 = stats.norm.ppf(1.0 - 1.0 / n_trials)
    z2 = stats.norm.ppf(1.0 - 1.0 / (n_trials * math.e))
    return float(sd * ((1.0 - EULER_GAMMA) * z1 + EULER_GAMMA * z2))


def deflated_sharpe(
    sr: float,
    n_obs: int,
    trial_srs: Sequence[float],
    skew: float = 0.0,
    kurtosis: float = 3.0,
) -> float:
    """Deflated Sharpe ratio: P(true Sharpe > 0) after accounting for every variant tried.

    `trial_srs` are the per-period Sharpe ratios of *all* variants in the trial log,
    including the one being judged. With a single trial this reduces to the PSR vs 0.
    """
    n_trials = len(trial_srs)
    if n_trials < 1:
        raise ValueError("trial_srs must contain at least the tested variant")
    var = float(np.var(trial_srs, ddof=1)) if n_trials > 1 else 0.0
    sr0 = expected_max_sharpe(n_trials, var)
    return probabilistic_sharpe(sr, sr0, n_obs, skew, kurtosis)


def annual_to_period_sharpe(sr_annual: float, periods_per_year: int) -> float:
    return sr_annual / math.sqrt(periods_per_year)


def holm_bonferroni(p_values: Sequence[float], alpha: float = 0.05) -> list[bool]:
    """Holm's step-down procedure. Returns which hypotheses are rejected at family level alpha.

    A simpler, more conservative companion to the deflated Sharpe: each extra variant
    raises the bar every other variant has to clear.
    """
    m = len(p_values)
    order = sorted(range(m), key=lambda i: p_values[i])
    rejected = [False] * m
    for rank, idx in enumerate(order):
        if p_values[idx] <= alpha / (m - rank):
            rejected[idx] = True
        else:
            break
    return rejected
