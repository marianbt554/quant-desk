"""A Donchian channel trend ensemble with volatility-targeted sizing.

Source: Zarattini, Pagani and Barbon (2025), *Catching Crypto Trends: A Tactical Approach
for Bitcoin and Altcoins*, Swiss Finance Institute Research Paper 25-80, section 4. The
parameters below are theirs, not fitted here; the deviations (no leverage, two coins at
half capital each, next-day execution, the lab's costs) are listed in
`research/crypto_donchian/PREREGISTRATION.md`.

One model per lookback n, on daily closes:

- upper band = highest close of the last n days, today included; lower band = lowest;
  middle band = their average;
- enter long when today's close is the upper band (a new n-day closing high);
- the trailing stop for tomorrow is max(today's stop, today's middle band); on the
  entry day it is the middle band; it never moves down;
- exit at the first close below the stop that held that day, then stay flat until the
  next new n-day high (which can be the same day).

The signal is the average of the models, from 0 to 1. A coin's target weight is
`sleeve × min(1, signal × vol_target / σ)`, σ being its realised 90-day volatility.

Every model's state depends only on closes up to and including the day it is computed
for, so `indicators` is causal: recomputing on truncated history gives the same rows.
A model starts flat on the first day its window is full and enters only at its next
breakout, so the backtest needs a warm-up of at least the longest lookback.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from typing import Any

import numpy as np
import pandas as pd

from quantdesk.risk.volatility import CRYPTO_PERIODS_PER_YEAR, log_returns, rolling_vol
from quantdesk.strategy.base import Decision, PositionState

PAPER_LOOKBACKS: tuple[int, ...] = (5, 10, 20, 30, 60, 90, 150, 250, 360)


def donchian_position(close: pd.Series, n: int) -> pd.Series:
    """One Donchian model: 1.0 while in a trade, 0.0 when flat, NaN before its window
    of `n` closes is full."""
    if n < 2:
        raise ValueError("a channel needs at least 2 days")
    c = close.to_numpy(dtype=np.float64)
    up = close.rolling(n, min_periods=n).max().to_numpy(dtype=np.float64)
    lo = close.rolling(n, min_periods=n).min().to_numpy(dtype=np.float64)
    mid = 0.5 * (up + lo)
    out = np.full(len(c), np.nan)
    in_trade = False
    stop = math.nan
    for t in range(len(c)):
        if math.isnan(up[t]):
            continue
        if in_trade:
            if c[t] < stop:  # the stop that held today, set at yesterday's close
                in_trade = False
            else:
                stop = max(stop, mid[t])
        if not in_trade and c[t] >= up[t]:
            in_trade = True
            stop = mid[t]
        out[t] = 1.0 if in_trade else 0.0
    return pd.Series(out, index=close.index, name=f"donchian_{n}")


@dataclass(frozen=True)
class DonchianSpec:
    name: str = "donchian_ens"
    symbols: tuple[str, ...] = ("BTCUSDT", "ETHUSDT")
    lookbacks: tuple[int, ...] = PAPER_LOOKBACKS
    vol_target: float | None = 0.25  # None = no volatility targeting
    vol_window: int = 90
    rebalance_band: float = 0.05  # skip trades smaller than this weight change
    lag_days: int = 0  # act on the signal this many days late

    def __post_init__(self) -> None:
        if not self.symbols or not self.lookbacks:
            raise ValueError("need at least one symbol and one lookback")
        if self.vol_target is not None and self.vol_target <= 0:
            raise ValueError("vol_target must be positive or None")
        if self.lag_days < 0:
            raise ValueError("lag_days must be non-negative")

    @property
    def warmup_days(self) -> int:
        return max(max(self.lookbacks), self.vol_window + 1) + self.lag_days


@dataclass(frozen=True)
class DonchianEnsemble:
    params: DonchianSpec = field(default_factory=DonchianSpec)

    @property
    def name(self) -> str:
        return self.params.name

    @property
    def symbols(self) -> tuple[str, ...]:
        return self.params.symbols

    @property
    def take_profit_half_at_double(self) -> bool:
        return False

    @property
    def rebalance_band(self) -> float:
        return self.params.rebalance_band

    @property
    def sleeve_weight(self) -> float:
        return 1.0 / len(self.params.symbols)

    def spec(self) -> dict[str, Any]:
        d = asdict(self.params)
        d["rule"] = "DonchianEnsemble"
        return d

    def indicators(self, daily: pd.DataFrame) -> pd.DataFrame:
        p = self.params
        close = daily["close"]
        models = pd.concat([donchian_position(close, n) for n in p.lookbacks], axis=1)
        # NaN until every model's window is full (mean() would skip a missing model)
        signal = models.mean(axis=1).where(models.notna().all(axis=1))
        vol = rolling_vol(log_returns(close), p.vol_window, CRYPTO_PERIODS_PER_YEAR)
        if p.lag_days:
            signal, vol = signal.shift(p.lag_days), vol.shift(p.lag_days)
        return pd.DataFrame({"close": close, "signal": signal, "vol": vol})

    def target_weight(self, signal: float, vol: float) -> float:
        """The sizing rule alone (shared by `decide` and the tests)."""
        if not (math.isfinite(signal) and math.isfinite(vol)) or signal <= 0:
            return 0.0
        exposure = signal
        if self.params.vol_target is not None:
            if vol <= 0:
                return 0.0
            exposure = min(1.0, signal * self.params.vol_target / vol)
        return float(np.clip(self.sleeve_weight * exposure, 0.0, self.sleeve_weight))

    def decide(self, symbol: str, row: pd.Series, state: PositionState) -> Decision:
        return Decision(self.target_weight(float(row["signal"]), float(row["vol"])), None)
