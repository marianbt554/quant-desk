"""Drawdown measures on an equity curve."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd


def drawdown_series(equity: pd.Series) -> pd.Series:
    """Fractional drawdown from the running peak (0 at a new high, -0.3 for 30% below)."""
    if (equity <= 0).any():
        raise ValueError("equity must be strictly positive")
    return equity / equity.cummax() - 1.0


def max_drawdown(equity: pd.Series) -> float:
    """Worst peak-to-trough fall, as a positive fraction."""
    return float(-drawdown_series(equity).min())


@dataclass(frozen=True)
class DrawdownEpisode:
    peak: pd.Timestamp
    trough: pd.Timestamp
    recovery: pd.Timestamp | None  # None if not yet recovered
    depth: float


def worst_drawdown(equity: pd.Series) -> DrawdownEpisode:
    """The deepest drawdown episode with its peak, trough and recovery dates."""
    dd = drawdown_series(equity)
    i_trough = int(np.argmin(dd.to_numpy()))
    i_peak = int(np.argmax(equity.to_numpy()[: i_trough + 1]))
    peak_value = float(equity.iloc[i_peak])
    later = np.nonzero(equity.to_numpy()[i_trough:] >= peak_value)[0]
    idx = pd.DatetimeIndex(equity.index)
    return DrawdownEpisode(
        peak=idx[i_peak],
        trough=idx[i_trough],
        recovery=idx[i_trough + int(later[0])] if len(later) else None,
        depth=float(-dd.iloc[i_trough]),
    )
