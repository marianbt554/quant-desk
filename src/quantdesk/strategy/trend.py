"""Long-or-cash trend following with volatility-targeted sizing.

The idea (Moskowitz, Ooi and Pedersen 2012; Hurst, Ooi and Pedersen 2017; for crypto,
Liu and Tsyvinski 2021 and Detzel et al. 2021): hold an asset while its price is above
its own longer-run average, hold cash otherwise. The documented benefit is mostly
*avoiding deep drawdowns*, not beating buy-and-hold in a bull market.

Design choices:
- An *ensemble* of moving-average lookbacks instead of one tuned lookback. The signal is
  the share of lookbacks whose average is below today's close (0, 0.25, ..., 1). Averaging
  over lookbacks avoids picking the single best one in hindsight.
- Volatility targeting sizes each position so it carries a fixed expected risk
  (Moreira and Muir 2017). It mostly cuts tail risk; its return benefit is disputed
  (Cederburg et al. 2020), which is why it is a sizing layer, not a signal.
- A trailing stop (highest close since entry minus k times the average true range),
  plus a cap so that a stop-out loses at most a fixed share of capital.
- Long or cash only. No shorting, no leverage: the weight is capped at the sleeve size.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from typing import Any

import numpy as np
import pandas as pd

from quantdesk.risk.sizing import risk_per_trade_cap
from quantdesk.risk.volatility import (
    CRYPTO_PERIODS_PER_YEAR,
    average_true_range,
    log_returns,
    rolling_vol,
    vol_target_weight,
)
from quantdesk.strategy.base import Decision, PositionState


@dataclass(frozen=True)
class TrendSpec:
    name: str = "trend_ensemble_vt_stop"
    symbols: tuple[str, ...] = ("BTCUSDT", "ETHUSDT")
    lookbacks: tuple[int, ...] = (20, 50, 100, 200)
    signal: str = "sma_ensemble"  # or "tsmom" (sign of the lookback return)
    # Annualised volatility of a *full* sleeve; None = no vol targeting. Each sleeve is
    # 1/N of capital, so with two coins each one adds at most 10% volatility to the
    # portfolio, and the 2% stop-loss cap can shrink it further (realised: about 13%).
    vol_target: float | None = 0.20
    vol_window: int = 60
    stop_atr_mult: float | None = 3.0  # None = no stop
    atr_window: int = 14
    max_loss_per_trade: float = 0.02  # of total trading capital, entry to stop
    rebalance_band: float = 0.05  # skip trades smaller than this weight change
    take_profit_half_at_double: bool = False

    def __post_init__(self) -> None:
        if not self.symbols or not self.lookbacks:
            raise ValueError("need at least one symbol and one lookback")
        if self.signal not in {"sma_ensemble", "tsmom"}:
            raise ValueError("unknown signal")

    @property
    def warmup_days(self) -> int:
        return max(max(self.lookbacks), self.vol_window, self.atr_window) + 1


@dataclass(frozen=True)
class TrendFollowing:
    params: TrendSpec = field(default_factory=TrendSpec)

    @property
    def name(self) -> str:
        return self.params.name

    @property
    def symbols(self) -> tuple[str, ...]:
        return self.params.symbols

    @property
    def take_profit_half_at_double(self) -> bool:
        return self.params.take_profit_half_at_double

    @property
    def rebalance_band(self) -> float:
        return self.params.rebalance_band

    @property
    def sleeve_weight(self) -> float:
        return 1.0 / len(self.params.symbols)

    def spec(self) -> dict[str, Any]:
        d = asdict(self.params)
        d["rule"] = "TrendFollowing"
        return d

    def indicators(self, daily: pd.DataFrame) -> pd.DataFrame:
        p = self.params
        close = daily["close"]
        if p.signal == "sma_ensemble":
            votes = [(close > close.rolling(n, min_periods=n).mean()) for n in p.lookbacks]
            valid = close.rolling(max(p.lookbacks), min_periods=max(p.lookbacks)).count() > 0
            signal = pd.concat(votes, axis=1).mean(axis=1).where(valid)
        else:
            moms = [(close / close.shift(n) - 1.0 > 0) for n in p.lookbacks]
            valid = close.shift(max(p.lookbacks)).notna()
            signal = pd.concat(moms, axis=1).mean(axis=1).where(valid)
        out = pd.DataFrame(
            {
                "close": close,
                "signal": signal,
                "vol": rolling_vol(log_returns(close), p.vol_window, CRYPTO_PERIODS_PER_YEAR),
                "atr": average_true_range(daily["high"], daily["low"], close, p.atr_window),
            }
        )
        return out

    def decide(self, symbol: str, row: pd.Series, state: PositionState) -> Decision:
        p = self.params
        close, signal, vol, atr = (float(row[c]) for c in ("close", "signal", "vol", "atr"))
        if not all(math.isfinite(x) for x in (close, signal, vol, atr)) or signal <= 0:
            return Decision(0.0, None)

        weight = self.sleeve_weight * signal
        if p.vol_target is not None:
            weight *= vol_target_weight(vol, p.vol_target, max_weight=1.0)

        stop: float | None = None
        if p.stop_atr_mult is not None:
            if state.in_position:
                trail = max(state.peak_close, close) - p.stop_atr_mult * atr
                stop = trail if state.stop is None else max(state.stop, trail)
            else:
                stop = close - p.stop_atr_mult * atr
            stop_distance = (close - stop) / close
            if stop_distance <= 0:
                return Decision(0.0, None)
            weight = min(weight, risk_per_trade_cap(p.max_loss_per_trade, stop_distance))

        weight = float(np.clip(weight, 0.0, self.sleeve_weight))
        return Decision(weight, stop if weight > 0 else None)


@dataclass(frozen=True)
class BuyAndHold:
    """Benchmark: buy fixed weights once, never rebalance, never stop out."""

    weights: dict[str, float]
    label: str = "buy_and_hold"

    @property
    def name(self) -> str:
        return self.label

    @property
    def symbols(self) -> tuple[str, ...]:
        return tuple(self.weights)

    @property
    def take_profit_half_at_double(self) -> bool:
        return False

    @property
    def rebalance_band(self) -> float:
        return math.inf

    def spec(self) -> dict[str, Any]:
        return {"rule": "BuyAndHold", "weights": dict(self.weights)}

    def indicators(self, daily: pd.DataFrame) -> pd.DataFrame:
        return pd.DataFrame({"close": daily["close"]})

    def decide(self, symbol: str, row: pd.Series, state: PositionState) -> Decision:
        return Decision(self.weights[symbol], None)
