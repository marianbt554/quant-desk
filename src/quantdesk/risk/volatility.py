"""Volatility estimates and volatility-targeted position sizing.

All estimators are causal: the value at time t uses only returns up to and including t.
That is what makes them safe to use inside a backtest without lookahead.
"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd

CRYPTO_PERIODS_PER_YEAR = 365  # crypto trades every calendar day
EQUITY_PERIODS_PER_YEAR = 252


def log_returns(prices: pd.Series) -> pd.Series:
    """Log returns of a price series. The first value is NaN."""
    if (prices <= 0).any():
        raise ValueError("prices must be strictly positive")
    out: pd.Series = np.log(prices).diff()
    return out


def rolling_vol(
    returns: pd.Series, window: int, periods_per_year: int = CRYPTO_PERIODS_PER_YEAR
) -> pd.Series:
    """Annualised rolling standard deviation of returns over `window` periods."""
    if window < 2:
        raise ValueError("window must be at least 2")
    return returns.rolling(window, min_periods=window).std(ddof=1) * math.sqrt(periods_per_year)


def ewma_vol(
    returns: pd.Series, halflife: float, periods_per_year: int = CRYPTO_PERIODS_PER_YEAR
) -> pd.Series:
    """Annualised exponentially weighted volatility (RiskMetrics style, zero-mean)."""
    if halflife <= 0:
        raise ValueError("halflife must be positive")
    var = (returns**2).ewm(halflife=halflife, min_periods=int(2 * halflife)).mean()
    out: pd.Series = np.sqrt(var * periods_per_year)
    return out


def vol_target_weight(forecast_vol: float, target_vol: float, max_weight: float = 1.0) -> float:
    """Weight that scales a position to `target_vol`, capped at `max_weight` (no leverage).

    weight = min(max_weight, target_vol / forecast_vol)

    Returns 0.0 when the forecast is missing or not positive: no estimate, no position.
    """
    if target_vol < 0 or max_weight < 0:
        raise ValueError("target_vol and max_weight must be non-negative")
    if not math.isfinite(forecast_vol) or forecast_vol <= 0:
        return 0.0
    return min(max_weight, target_vol / forecast_vol)


def average_true_range(high: pd.Series, low: pd.Series, close: pd.Series, window: int) -> pd.Series:
    """Simple-average true range (causal)."""
    prev_close = close.shift(1)
    tr = pd.concat([high - low, (high - prev_close).abs(), (low - prev_close).abs()], axis=1).max(
        axis=1
    )
    return tr.rolling(window, min_periods=window).mean()
