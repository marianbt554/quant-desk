"""Kelly sizing, used only at a fraction of full Kelly.

Full Kelly maximises long-run log growth *if the edge is known exactly*. It never is:
an estimated edge is noisy, and overbetting is far more costly than underbetting
(growth falls off quickly past the optimum and drawdowns explode). So the desk only
uses a quarter to a half of the Kelly amount, and only for rules that have passed
out-of-sample and paper testing. With no proven edge, Kelly says bet nothing.
"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd

MIN_FRACTION, MAX_FRACTION = 0.0, 1.0


def kelly_binary(win_prob: float, payoff_ratio: float) -> float:
    """Full Kelly fraction for a bet that wins `payoff_ratio` per unit risked, else loses 1.

    f* = p - (1 - p) / b. Negative values mean the bet has negative edge.
    """
    if not 0.0 <= win_prob <= 1.0:
        raise ValueError("win_prob must be in [0, 1]")
    if payoff_ratio <= 0:
        raise ValueError("payoff_ratio must be positive")
    return win_prob - (1.0 - win_prob) / payoff_ratio


def kelly_continuous(excess_mean: float, variance: float) -> float:
    """Full Kelly leverage for a lognormal-ish asset: f* = mu / sigma^2 (per-period units)."""
    if variance <= 0:
        raise ValueError("variance must be positive")
    return excess_mean / variance


def fractional_kelly(full_kelly: float, fraction: float = 0.25, max_weight: float = 1.0) -> float:
    """Scale a full-Kelly figure down and clamp it to [0, max_weight].

    Negative edges map to 0 (the desk never shorts to "bet" a negative edge).
    """
    if not MIN_FRACTION <= fraction <= MAX_FRACTION:
        raise ValueError("fraction must be in [0, 1]")
    if not math.isfinite(full_kelly):
        return 0.0
    return float(np.clip(full_kelly * fraction, 0.0, max_weight))


def kelly_from_returns(
    returns: pd.Series, fraction: float = 0.25, max_weight: float = 1.0, shrink_t: float = 2.0
) -> float:
    """Fractional Kelly weight estimated from a return history, with a haircut on the mean.

    The mean is shrunk by `shrink_t` standard errors before use, so a mean that is not
    clearly positive gives a weight of zero. This is a deliberate bias towards betting less.
    """
    r = returns.dropna()
    n = len(r)
    if n < 30:
        return 0.0
    mu, sd = float(r.mean()), float(r.std(ddof=1))
    if sd == 0:
        return 0.0
    shrunk_mu = mu - shrink_t * sd / math.sqrt(n)
    return fractional_kelly(kelly_continuous(shrunk_mu, sd**2), fraction, max_weight)
