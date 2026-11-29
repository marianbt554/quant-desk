"""Engine tests: fills, stops, intrabar ordering, costs, no leverage, no lookahead."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd
import pytest

from conftest import make_hourly, make_path
from quantdesk.backtest.costs import ZERO_COST, CostModel
from quantdesk.backtest.engine import Backtester, EngineConfig
from quantdesk.strategy.base import Decision, PositionState
from quantdesk.strategy.trend import BuyAndHold, TrendFollowing, TrendSpec


@dataclass(frozen=True)
class Fixed:
    """Always wants `weight` of capital in one symbol, with a fixed stop level."""

    weight: float = 1.0
    stop_level: float | None = None
    tp: bool = False
    band: float = 0.0
    sym: str = "X"

    @property
    def name(self) -> str:
        return "fixed"

    @property
    def symbols(self) -> tuple[str, ...]:
        return (self.sym,)

    @property
    def take_profit_half_at_double(self) -> bool:
        return self.tp

    @property
    def rebalance_band(self) -> float:
        return self.band

    def spec(self) -> dict[str, Any]:
        return {}

    def indicators(self, daily: pd.DataFrame) -> pd.DataFrame:
        return pd.DataFrame({"close": daily["close"]})

    def decide(self, symbol: str, row: pd.Series, state: PositionState) -> Decision:
        if state.in_position and state.stop is None and self.stop_level is not None:
            return Decision(self.weight, self.stop_level)
        return Decision(self.weight, self.stop_level)


ZERO = EngineConfig(costs=ZERO_COST)
START = pd.Timestamp("2020-01-02", tz="UTC")


def flat_then(path_after: list[float], days_flat: int = 2, level: float = 100.0) -> pd.DataFrame:
    """Flat at `level` for a few days (so the entry happens), then follow `path_after`."""
    return make_path([level] * (24 * days_flat) + path_after)


def test_entry_fills_at_open_of_first_hour_after_midnight_plus_delay() -> None:
    bars = make_path(list(np.linspace(100, 200, 24 * 4)))
    res = Backtester(Fixed(1.0), ZERO).run({"X": bars}, start=START)
    first = res.fills[0]
    # decision at end of 2020-01-01, executed at 2020-01-02 01:00 open
    assert first.time == pd.Timestamp("2020-01-02 01:00", tz="UTC")
    assert first.price == pytest.approx(bars.at[first.time, "open"])


def test_stop_fills_at_stop_level_when_traded_through_intrabar() -> None:
    path = [100.0] * 24 * 3 + [99, 96, 94, 95, 97]  # trades down through 95 smoothly
    bars = make_path(path)
    res = Backtester(Fixed(1.0, stop_level=95.0), ZERO).run({"X": bars}, start=START)
    stop = next(f for f in res.fills if f.reason == "stop")
    assert stop.price == pytest.approx(95.0)


def test_gap_through_stop_fills_at_the_open_not_the_stop() -> None:
    path = [100.0] * 24 * 3 + [80.0, 81.0]
    bars = make_path(path)
    bars.loc[bars.index[24 * 3], "open"] = 80.0  # the bar opens 20% lower
    bars.loc[bars.index[24 * 3], "high"] = 80.5
    res = Backtester(Fixed(1.0, stop_level=95.0), ZERO).run({"X": bars}, start=START)
    stop = next(f for f in res.fills if f.reason == "stop")
    assert stop.price == pytest.approx(80.0)
    assert res.equity.iloc[-1] < 10_000 * 0.81  # lost the gap, not just 5%


def _both_touch_bars() -> pd.DataFrame:
    # entry near 100, then one bar whose range touches both 95 (stop) and 200 (2x cost)
    path = [100.0] * 24 * 3 + [150.0, 150.0]
    bars = make_path(path)
    t = bars.index[24 * 3]
    bars.loc[t, ["open", "high", "low", "close"]] = [100.0, 205.0, 90.0, 150.0]
    return bars


def test_stop_first_when_a_bar_touches_stop_and_take_profit() -> None:
    res = Backtester(Fixed(1.0, stop_level=95.0, tp=True), ZERO).run(
        {"X": _both_touch_bars()}, start=START
    )
    reasons = [f.reason for f in res.fills]
    assert "stop" in reasons and "take_profit_half" not in reasons
    assert res.reserve == 0.0


def test_optimistic_ordering_differs_so_the_assumption_matters() -> None:
    cfg = EngineConfig(costs=ZERO_COST, stop_first=False)
    res = Backtester(Fixed(1.0, stop_level=95.0, tp=True), cfg).run(
        {"X": _both_touch_bars()}, start=START
    )
    reasons = [f.reason for f in res.fills]
    assert "take_profit_half" in reasons and "stop" in reasons
    assert res.reserve > 0


def test_take_profit_half_moves_proceeds_to_locked_reserve() -> None:
    path = [100.0] * 24 * 3 + list(np.linspace(100, 210, 24))
    res = Backtester(Fixed(1.0, tp=True), ZERO).run({"X": make_path(path)}, start=START)
    tp = [f for f in res.fills if f.reason == "take_profit_half"]
    assert len(tp) == 1
    assert res.reserve == pytest.approx(tp[0].qty * tp[0].price)


def test_buy_and_hold_with_costs_matches_closed_form() -> None:
    bars = make_path(list(np.linspace(100, 300, 24 * 10)))
    c = CostModel(fee_rate=0.004, slippage_bps=10)
    res = Backtester(BuyAndHold({"X": 1.0}), EngineConfig(costs=c)).run({"X": bars}, start=START)
    entry = bars.at[pd.Timestamp("2020-01-02 01:00", tz="UTC"), "open"] * 1.001
    qty = (10_000 / 1.004) / entry
    assert res.equity.iloc[-1] == pytest.approx(qty * bars["close"].iloc[-1], rel=1e-9)
    assert len(res.fills) == 1


def test_no_leverage_and_cash_never_negative_without_tax(
    two_assets: dict[str, pd.DataFrame],
) -> None:
    strat = TrendFollowing(TrendSpec(lookbacks=(10, 20), vol_window=20))
    res = Backtester(strat, EngineConfig()).run(
        two_assets, start=pd.Timestamp("2020-02-15", tz="UTC")
    )
    assert (res.exposure <= 1.0 + 1e-9).all()
    assert res.min_cash >= -1e-6


def test_future_prices_cannot_change_past_equity(two_assets: dict[str, pd.DataFrame]) -> None:
    """The core no-lookahead test: perturb everything after a date and compare."""
    strat = TrendFollowing(TrendSpec(lookbacks=(10, 20), vol_window=20))
    start = pd.Timestamp("2020-02-15", tz="UTC")
    cut = pd.Timestamp("2020-10-01", tz="UTC")
    base = Backtester(strat, EngineConfig()).run(two_assets, start=start)
    shocked = {}
    for s, df in two_assets.items():
        d = df.copy()
        m = d.index >= cut
        d.loc[m, ["open", "high", "low", "close"]] *= 3.0
        shocked[s] = d
    alt = Backtester(strat, EngineConfig()).run(shocked, start=start)
    before = base.equity.index < cut - pd.Timedelta(days=1)
    pd.testing.assert_series_equal(base.equity[before], alt.equity[before])


def test_end_truncation_drops_later_bars(two_assets: dict[str, pd.DataFrame]) -> None:
    strat = TrendFollowing(TrendSpec(lookbacks=(10, 20), vol_window=20))
    end = pd.Timestamp("2020-06-30", tz="UTC")
    res = Backtester(strat, EngineConfig()).run(
        two_assets, start=pd.Timestamp("2020-02-15", tz="UTC"), end=end
    )
    assert res.equity.index[-1] == end


def test_trend_rule_sits_in_cash_in_a_steady_downtrend() -> None:
    down = make_hourly(n_days=300, drift=-0.01, vol_daily=0.01, seed=9)
    up = make_hourly(n_days=300, drift=0.0, vol_daily=0.01, seed=10)
    spec = TrendSpec(symbols=("A", "B"), lookbacks=(10, 20), vol_window=20)
    res = Backtester(TrendFollowing(spec), EngineConfig()).run(
        {"A": down, "B": up}, start=pd.Timestamp("2020-02-01", tz="UTC")
    )
    a_buys = [f for f in res.fills if f.symbol == "A" and f.side == "buy"]
    b_buys = [f for f in res.fills if f.symbol == "B" and f.side == "buy"]
    assert len(a_buys) < len(b_buys)
