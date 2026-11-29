"""The Rust kernels must give the same results as the Python reference, bit for bit.

The Python code is the specification. These tests run both implementations on the same
inputs and require *exact* equality of every fill, realisation, equity value, fee, tax
amount and bootstrap statistic, not closeness: the kernels copy the reference's
operation order (including CPython's compensated `sum()` and NumPy's pairwise sums), so
any difference is a bug, not rounding.

Skipped when the extension is not installed, except in the CI job that builds it, which
sets QUANTDESK_REQUIRE_NATIVE=1 so a broken build cannot pass as "skipped".
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd
import pytest

from conftest import make_hourly
from quantdesk import _native
from quantdesk.backtest.costs import ZERO_COST, CostModel
from quantdesk.backtest.engine import Backtester, BacktestResult, EngineConfig
from quantdesk.backtest.tax import GermanPrivateSaleTax
from quantdesk.lab import bootstrap as bs
from quantdesk.strategy.base import Decision, PositionState, Strategy
from quantdesk.strategy.trend import BuyAndHold, TrendFollowing, TrendSpec

if not _native.available():
    if os.environ.get("QUANTDESK_REQUIRE_NATIVE") == "1":
        raise ImportError("QUANTDESK_REQUIRE_NATIVE=1 but quantdesk_native is not importable")
    pytest.skip("Rust extension not installed (uv sync --group native)", allow_module_level=True)

NATIVE: Any = _native.resolve("native")
START = pd.Timestamp("2020-07-01", tz="UTC")


@dataclass(frozen=True)
class Churn:
    """Changes its target every day from a hash of the date: many rebalances, partial
    sells, multi-lot books and stops. A stress test for the bookkeeping, not a rule."""

    syms: tuple[str, ...] = ("BTCUSDT", "ETHUSDT")
    tp: bool = True
    band: float = 0.02

    @property
    def name(self) -> str:
        return "churn"

    @property
    def symbols(self) -> tuple[str, ...]:
        return self.syms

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
        day = pd.Timestamp(row.name)
        h = (day.day_of_year * 7919 + len(symbol) * 104729 + day.year) % 97
        if h < 15:
            return Decision(0.0, None)
        weight = (h % 10) / 10 / len(self.syms)
        close = float(row["close"])
        stop = None if h % 3 == 0 else close * (0.90 + (h % 7) / 100)
        if state.in_position and state.stop is not None and stop is not None:
            stop = max(stop, state.stop)
        return Decision(weight, stop)


def market(seed: int, n_days: int = 500, gaps: bool = False) -> dict[str, pd.DataFrame]:
    data = {
        "BTCUSDT": make_hourly(n_days, "2020-01-01", 0.002, 0.04, seed, 9000.0),
        "ETHUSDT": make_hourly(n_days, "2020-01-01", 0.001, 0.06, seed + 100, 250.0),
    }
    if gaps:
        # missing hours in one symbol only (fills wait for a bar in both), and a whole
        # missing day (the peak close falls back to the last hourly close)
        rng = np.random.default_rng(seed)
        eth = data["ETHUSDT"]
        keep = rng.random(len(eth)) > 0.03
        day = eth.index.normalize() == eth.index[24 * 250].normalize()
        data["ETHUSDT"] = eth[keep & ~day]
    return data


def assert_identical(a: BacktestResult, b: BacktestResult) -> None:
    assert a.fills == b.fills
    assert a.realisations == b.realisations
    pd.testing.assert_series_equal(a.equity, b.equity, check_exact=True)
    pd.testing.assert_series_equal(a.exposure, b.exposure, check_exact=True)
    assert a.fees_paid == b.fees_paid
    assert a.tax_paid == b.tax_paid
    assert a.reserve == b.reserve
    assert a.min_cash == b.min_cash
    assert a.liquidation_value_after_tax == b.liquidation_value_after_tax or (
        np.isnan(a.liquidation_value_after_tax) and np.isnan(b.liquidation_value_after_tax)
    )


def both(strat: Strategy, cfg: EngineConfig, data: dict[str, pd.DataFrame]) -> BacktestResult:
    ref = Backtester(strat, cfg, implementation="python").run(data, start=START)
    fast = Backtester(strat, cfg, implementation="native").run(data, start=START)
    assert_identical(ref, fast)
    return ref


TAXED = EngineConfig(tax=GermanPrivateSaleTax())
STRATEGIES: dict[str, Strategy] = {
    "trend": TrendFollowing(TrendSpec()),
    "trend_tp_tight": TrendFollowing(
        TrendSpec(stop_atr_mult=1.5, take_profit_half_at_double=True, rebalance_band=0.0)
    ),
    "tsmom_no_stop": TrendFollowing(TrendSpec(signal="tsmom", stop_atr_mult=None)),
    "buy_and_hold": BuyAndHold({"BTCUSDT": 0.5, "ETHUSDT": 0.5}),
    "churn": Churn(),
}


@pytest.mark.parametrize("name", list(STRATEGIES))
@pytest.mark.parametrize("seed", [0, 1, 2])
def test_engine_matches_reference(name: str, seed: int) -> None:
    res = both(STRATEGIES[name], TAXED, market(seed))
    assert len(res.equity) > 100


@pytest.mark.parametrize("seed", [3, 4])
def test_engine_matches_reference_with_missing_bars(seed: int) -> None:
    for strat in (STRATEGIES["trend"], STRATEGIES["churn"]):
        both(strat, TAXED, market(seed, gaps=True))


@pytest.mark.parametrize(
    "cfg",
    [
        EngineConfig(costs=ZERO_COST),
        EngineConfig(costs=CostModel(0.001, 5.0), exec_delay_hours=3),
        EngineConfig(tax=GermanPrivateSaleTax(0.45), stop_first=False),
    ],
    ids=["zero_cost", "low_cost_late_fill", "optimistic_intrabar"],
)
def test_engine_matches_reference_across_configs(cfg: EngineConfig) -> None:
    both(Churn(), cfg, market(5))


def test_engine_matches_reference_on_a_single_symbol_run_ending_31_december() -> None:
    data = {"BTCUSDT": make_hourly(366 + 365, "2020-01-01", 0.01, 0.04, 6, 9000.0)}
    end = pd.Timestamp("2021-12-31", tz="UTC")
    strat = TrendFollowing(
        TrendSpec(symbols=("BTCUSDT",), take_profit_half_at_double=True, rebalance_band=0.0)
    )
    ref = Backtester(strat, TAXED, implementation="python").run(data, START, end)
    fast = Backtester(strat, TAXED, implementation="native").run(data, START, end)
    assert_identical(ref, fast)
    assert ref.tax_paid > 0  # the year-end settlement and liquidation paths both ran


def test_path_statistics_match_bit_for_bit() -> None:
    rng = np.random.default_rng(11)
    for n in (5, 29, 30, 31, 127, 128, 129, 1000, 1913):
        r = rng.normal(0.001, 0.03, n)
        assert bs._path_stats(r, 365) == NATIVE.path_stats(r, 365)

    flat = np.zeros(40)
    assert bs._path_stats(flat, 365) == NATIVE.path_stats(flat, 365)


def test_worst_month_quantile_matches_numpy_for_every_length() -> None:
    # The 5% quantile's virtual index must be NumPy's (n - 1) * q. The earlier formula,
    # n * q + (1 - q) - 1, differs in the last bit for about a third of lengths, none of
    # which the other tests happened to use; 39 and 1,766 days (36 and 1,736 30-day
    # windows) were among them.
    rng = np.random.default_rng(14)
    for n in [*range(31, 400), 1766]:
        r = rng.normal(0.001, 0.03, n)
        assert bs._path_stats(r, 365) == NATIVE.path_stats(r, 365), n


@pytest.mark.filterwarnings("ignore:invalid value encountered:RuntimeWarning")
def test_path_statistics_with_a_total_loss_day_match() -> None:
    # a -100% day makes later 30-day ratios 0/0 = NaN; np.quantile then returns NaN
    r = np.random.default_rng(15).normal(0.001, 0.02, 200)
    r[-31] = -1.0
    ref, fast = bs._path_stats(r, 365), NATIVE.path_stats(r, 365)
    assert np.isnan(ref[3]) and np.isnan(fast[3])
    assert ref[:3] == fast[:3] or all(
        x == y or (np.isnan(x) and np.isnan(y)) for x, y in zip(ref[:3], fast[:3], strict=True)
    )


def test_bootstrap_accepts_a_fractional_periods_per_year() -> None:
    idx = pd.date_range("2019-01-01", periods=300, freq="D", tz="UTC")
    rng = np.random.default_rng(16)
    s = pd.Series(rng.normal(0.001, 0.03, 300), idx)
    b = pd.Series(rng.normal(0.001, 0.04, 300), idx)
    kw: dict[str, Any] = {"n_paths": 100, "periods_per_year": 365.25}
    ref = bs.block_bootstrap(s, b, implementation="python", **kw)
    assert bs.block_bootstrap(s, b, implementation="native", **kw) == ref


def test_engine_matches_reference_with_a_repeated_hour() -> None:
    data = market(7, n_days=300)
    btc = data["BTCUSDT"]
    dup = btc.iloc[[24 * 200]].copy()
    dup[["open", "high", "low", "close"]] *= 1.01  # a different row for the same hour
    data["BTCUSDT"] = pd.concat([btc.iloc[: 24 * 200 + 1], dup, btc.iloc[24 * 200 + 1 :]])
    both(STRATEGIES["churn"], TAXED, data)


def test_native_rejects_fortran_ordered_arrays() -> None:
    px = np.full((2, 48), 100.0)
    px[1] *= 2
    f = np.asfortranarray(px)
    assert not f.flags.c_contiguous
    present = np.ones((2, 48), dtype=np.bool_)
    hours = np.arange(48, dtype=np.int64) * 3_600_000_000_000
    kw: dict[str, Any] = dict(
        initial_capital=1e4,
        fee_rate=0.0,
        slip=0.0,
        stop_first=True,
        take_profit_half_at_double=False,
        rebalance_band=0.0,
        compensated_sum=True,
    )
    with pytest.raises(ValueError, match="C-contiguous"):
        NATIVE.Simulator(f, f, f, f, present, hours, **kw)
    s = np.zeros(10)
    starts = np.asfortranarray(np.zeros((3, 10), dtype=np.bool_))
    jumps = np.asfortranarray(np.zeros((3, 10), dtype=np.int64))
    with pytest.raises(ValueError, match="C-contiguous"):
        NATIVE.bootstrap_path_stats(s, s, np.zeros(3, dtype=np.int64), starts, jumps, 365)


def test_bootstrap_paths_match_bit_for_bit() -> None:
    rng = np.random.default_rng(12)
    s, b = rng.normal(0.0005, 0.02, 900), rng.normal(0.001, 0.04, 900)
    # more paths than one native chunk, so chunking must not shift the random stream
    n_paths = bs._NATIVE_CHUNK + 37
    ref = bs._paths_python(s, b, n_paths, 7.0, np.random.default_rng(1), 365)
    fast = bs._paths_native(NATIVE, s, b, n_paths, 7.0, np.random.default_rng(1), 365)
    assert np.array_equal(ref[0], fast[0])
    assert np.array_equal(ref[1], fast[1])


def test_bootstrap_summary_is_identical() -> None:
    idx = pd.date_range("2019-01-01", periods=400, freq="D", tz="UTC")
    rng = np.random.default_rng(13)
    s = pd.Series(rng.normal(0.001, 0.03, 400), idx)
    b = pd.Series(rng.normal(0.001, 0.04, 400), idx)
    ref = bs.block_bootstrap(s, b, n_paths=300, implementation="python")
    assert bs.block_bootstrap(s, b, n_paths=300, implementation="native") == ref


def test_native_rejects_malformed_draws() -> None:
    native = NATIVE
    s = np.zeros(10)
    good = np.zeros((1, 10), dtype=np.int64)
    with pytest.raises(ValueError, match="indices"):
        native.bootstrap_path_stats(
            s, s, np.array([10]), np.zeros((1, 10), dtype=np.bool_), good, 365
        )
    with pytest.raises(ValueError, match="shape"):
        native.bootstrap_path_stats(
            s, s, np.array([0]), np.zeros((1, 9), dtype=np.bool_), good, 365
        )
