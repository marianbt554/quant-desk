"""`Backtester.run` with the hourly loop in Rust (the optional `quantdesk-native` package).

What moves to Rust is only the mechanical part that runs every hour: filling yesterday's
orders at the open, checking stops and the take-profit level against each bar, and
keeping cash, fees and FIFO lots. What stays in Python, unchanged and shared with the
reference engine:

- the rule (`indicators()` and `decide()`), so the backtest and the live signal still
  run one implementation of it;
- the tax model and the 31 December settlement;
- the final liquidation (`engine.finish`).

The day loop below follows `Backtester._run_python` step for step; the comments name
the reference step. `tests/test_native_equivalence.py` checks that both engines give
bit-identical fills, equity and tax on many random markets.
"""

from __future__ import annotations

import sys
from collections import deque
from types import ModuleType

import numpy as np
import pandas as pd

from quantdesk.backtest.engine import BacktestResult, EngineConfig, Fill, finish, select_window
from quantdesk.backtest.tax import Lot, LotBook, Realisation
from quantdesk.data.bars import OHLC, to_daily
from quantdesk.strategy.base import FLAT, Decision, PositionState, Strategy

# The reference sums lots and holdings with the built-in sum(), which is compensated
# (Neumaier) from Python 3.12. The kernel copies whichever this interpreter does.
_COMPENSATED_SUM = sys.version_info >= (3, 12)


def run_native(
    native: ModuleType,
    strat: Strategy,
    cfg: EngineConfig,
    hourly: dict[str, pd.DataFrame],
    start: pd.Timestamp,
    end: pd.Timestamp | None,
) -> BacktestResult:
    syms = strat.symbols
    hourly = select_window(hourly, syms, end)
    daily = {s: to_daily(hourly[s]) for s in syms}
    ind = {s: strat.indicators(daily[s]) for s in syms}

    # the master clock: every hour any symbol has a bar, from the day before `start`
    master = pd.DatetimeIndex(hourly[syms[0]].index)
    for s in syms[1:]:
        master = master.union(pd.DatetimeIndex(hourly[s].index))
    master = master.unique().sort_values()
    master = master[master >= start - pd.Timedelta(days=1)]
    if len(master) == 0:
        raise ValueError("no bars in the requested window")

    # bars as (symbol, hour) arrays; `present` marks the hours a symbol has a bar
    # a repeated hour keeps its last row, as the reference's per-hour dict does
    frames = [
        hourly[s][OHLC][~hourly[s].index.duplicated(keep="last")].astype(np.float64).reindex(master)
        for s in syms
    ]
    arrays = {c: np.ascontiguousarray(np.stack([f[c].to_numpy() for f in frames])) for c in OHLC}
    present = np.ascontiguousarray(np.stack([master.isin(hourly[s].index) for s in syms]))
    hour_ns = np.ascontiguousarray(master.as_unit("ns").asi8)

    day_of = master.normalize()
    days = day_of.unique()
    day_ns = day_of.as_unit("ns").asi8
    bounds = np.concatenate([[0], np.flatnonzero(day_ns[1:] != day_ns[:-1]) + 1, [len(master)]])
    # each day's daily close, or "absent" so the kernel falls back to the last hourly close
    close_d = np.stack([daily[s]["close"].reindex(days).to_numpy(np.float64) for s in syms], 1)
    present_d = np.stack([days.isin(daily[s].index) for s in syms], 1)
    close_d = np.where(present_d, close_d, 0.0)
    rows = [ind[s].index.get_indexer(days) for s in syms]  # -1: no indicator row that day

    costs = cfg.costs
    sim = native.Simulator(
        arrays["open"],
        arrays["high"],
        arrays["low"],
        arrays["close"],
        present,
        hour_ns,
        initial_capital=float(cfg.initial_capital),
        fee_rate=float(costs.fee_rate),
        slip=float(costs.slip),
        stop_first=bool(cfg.stop_first),
        take_profit_half_at_double=bool(strat.take_profit_half_at_double),
        rebalance_band=float(strat.rebalance_band),
        compensated_sum=_COMPENSATED_SUM,
    )

    reals: list[Realisation] = []
    year_reals: list[Realisation] = []
    tax_paid = 0.0
    carry = 0.0
    settled: tuple[pd.Timestamp, list[Realisation], float] | None = None
    settled_due = 0.0
    eq_rows: dict[pd.Timestamp, float] = {}
    exp_rows: dict[pd.Timestamp, float] = {}
    eval_from = start - pd.Timedelta(days=1)
    delay = pd.Timedelta(days=1, hours=cfg.exec_delay_hours)

    for di, day in enumerate(days):
        # 1. every hour of the day: fills at the open, then stop and take-profit checks
        sim.run_hours(int(bounds[di]), int(bounds[di + 1]))
        new = sim.take_realisations()
        if new:
            rs = [
                Realisation(master[h], syms[s], q, proceeds, cost, master[acq])
                for h, s, q, proceeds, cost, acq in new
            ]
            reals.extend(rs)
            year_reals.extend(rs)

        # 2. end of day: peak closes, tax on 31 December, mark to market, decide
        sim.end_of_day(close_d[di].tolist(), present_d[di].tolist())
        if day.month == 12 and day.day == 31:
            settled = (day, list(year_reals), carry)
            due, carry = cfg.tax.tax_for_year(day.year, year_reals, carry)
            settled_due = due
            sim.pay_tax(due)
            tax_paid += due
            year_reals = []
        hv = sim.holdings_value()
        equity = sim.cash + sim.reserve + hv
        if day >= eval_from:
            eq_rows[day] = equity
            exp_rows[day] = hv / equity if equity > 0 else 0.0
            states = sim.states()
            orders: list[tuple[float, float | None]] = []
            for k, s in enumerate(syms):
                r = int(rows[k][di])
                if r >= 0:
                    in_pos, entry, peak, stop = states[k]
                    st = PositionState(True, master[entry], peak, stop) if in_pos else FLAT
                    row = ind[s].iloc[r]
                    assert isinstance(row, pd.Series)
                    dec = strat.decide(s, row, st)
                else:
                    dec = Decision(0.0, None)
                stop_level = None if dec.stop is None else float(dec.stop)
                orders.append((float(dec.target_weight), stop_level))
            sim.set_pending(orders, (day + delay).as_unit("ns").value)

    fills = [
        Fill(master[h], syms[s], "buy" if is_buy else "sell", q, px, fee, reason)
        for h, s, is_buy, q, px, fee, reason in sim.take_fills()
    ]
    books = {
        s: LotBook(s, deque(Lot(q, cost, master[acq]) for q, cost, acq in sim.lots(k)))
        for k, s in enumerate(syms)
    }
    last_px = {s: px for s, px in zip(syms, sim.last_px(), strict=True) if px is not None}
    return finish(
        cfg,
        books=books,
        last_px=last_px,
        final_day=days[-1],
        cash=sim.cash,
        reserve=sim.reserve,
        settled=settled,
        settled_due=settled_due,
        year_reals=year_reals,
        carry=carry,
        eq_rows=eq_rows,
        exp_rows=exp_rows,
        fills=fills,
        reals=reals,
        fees=sim.fees,
        tax_paid=tax_paid,
        min_cash=sim.min_cash,
    )
