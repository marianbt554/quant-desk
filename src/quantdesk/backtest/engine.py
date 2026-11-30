"""Hourly event-driven backtest engine.

Timeline for each UTC day D:

1. Hour by hour through D:
   a. Orders decided at the end of D-1 fill at the *open* of the bar `exec_delay_hours`
      after midnight, plus slippage and fees. (The live job runs after the daily close,
      so it cannot trade at the close it has just seen.)
   b. Stops are checked against each hourly bar's low. A gap through the stop fills at
      the bar's open, not at the stop level. If one bar touches both the stop and the
      take-profit level, the stop is assumed to have hit first (we cannot know the order
      inside the bar, so we assume the worse one).
2. At the end of D: mark to market, update the position state, settle tax on
   31 December, then ask the rule for tomorrow's targets using only data up to D.

There is no fractional-day lookahead anywhere: the rule sees day D's bar only after D
has closed, and its orders execute on later bars.

This module is the reference implementation. `native_engine.py` runs the hourly loop
in Rust when the optional extension is installed; the daily rule, the tax model and
the liquidation below stay here and are shared by both. `Backtester(...,
implementation="python")` forces this code; the equivalence tests check that both give
identical results.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import pandas as pd

from quantdesk._native import Implementation, resolve
from quantdesk.backtest.costs import CostModel
from quantdesk.backtest.tax import NO_TAX, GermanPrivateSaleTax, LotBook, Realisation
from quantdesk.data.bars import to_daily
from quantdesk.strategy.base import FLAT, Decision, PositionState, Strategy


@dataclass(frozen=True)
class EngineConfig:
    initial_capital: float = 10_000.0
    costs: CostModel = field(default_factory=CostModel)
    tax: GermanPrivateSaleTax = NO_TAX
    exec_delay_hours: int = 1
    stop_first: bool = True  # pessimistic intrabar ordering; False only for comparison


@dataclass(frozen=True)
class Fill:
    time: pd.Timestamp
    symbol: str
    side: str  # "buy" or "sell"
    qty: float
    price: float  # after slippage
    fee: float
    reason: str  # "rebalance", "stop", "take_profit_half"


@dataclass
class BacktestResult:
    equity: pd.Series  # daily, end of day, after tax paid
    exposure: pd.Series  # daily gross invested weight
    fills: list[Fill]
    realisations: list[Realisation]
    fees_paid: float
    tax_paid: float
    reserve: float  # locked take-profit cash, included in equity
    liquidation_value_after_tax: float
    min_cash: float

    @property
    def n_stops(self) -> int:
        return sum(1 for f in self.fills if f.reason == "stop")

    @property
    def n_trades(self) -> int:
        return len(self.fills)

    def turnover(self) -> float:
        """Traded notional divided by average equity, per year."""
        notional = sum(f.qty * f.price for f in self.fills)
        years = max(len(self.equity) / 365.0, 1e-9)
        return notional / float(self.equity.mean()) / years


@dataclass
class _Pos:
    book: LotBook
    state: PositionState = FLAT
    took_profit: bool = False


def select_window(
    hourly: dict[str, pd.DataFrame], syms: tuple[str, ...], end: pd.Timestamp | None
) -> dict[str, pd.DataFrame]:
    """The rule's symbols, cut off after `end` (inclusive, end of day UTC)."""
    missing = [s for s in syms if s not in hourly]
    if missing:
        raise KeyError(f"no data for {missing}")
    if end is not None:
        cutoff = end + pd.Timedelta(days=1)
        return {s: hourly[s].loc[hourly[s].index < cutoff] for s in syms}
    return {s: hourly[s] for s in syms}


class Backtester:
    def __init__(
        self,
        strategy: Strategy,
        config: EngineConfig | None = None,
        implementation: Implementation = "auto",
    ) -> None:
        self.strategy = strategy
        self.cfg = config or EngineConfig()
        self.implementation = implementation

    def run(
        self,
        hourly: dict[str, pd.DataFrame],
        start: pd.Timestamp,
        end: pd.Timestamp | None = None,
    ) -> BacktestResult:
        """Simulate from `start` (first evaluated day, UTC) to `end` (inclusive).

        Bars before `start` are used only to warm up indicators.
        """
        native = resolve(self.implementation)
        if native is not None:
            from quantdesk.backtest.native_engine import run_native

            return run_native(native, self.strategy, self.cfg, hourly, start, end)
        return self._run_python(hourly, start, end)

    def _run_python(
        self,
        hourly: dict[str, pd.DataFrame],
        start: pd.Timestamp,
        end: pd.Timestamp | None,
    ) -> BacktestResult:
        strat, cfg = self.strategy, self.cfg
        syms = strat.symbols
        hourly = select_window(hourly, syms, end)

        daily = {s: to_daily(hourly[s]) for s in syms}
        ind = {s: strat.indicators(daily[s]) for s in syms}
        master = pd.DatetimeIndex(sorted(set().union(*(hourly[s].index for s in syms))))
        master = master[master >= start - pd.Timedelta(days=1)]
        if len(master) == 0:
            raise ValueError("no bars in the requested window")

        cash = cfg.initial_capital
        reserve = 0.0
        fees = 0.0
        tax_paid = 0.0
        carry = 0.0
        min_cash = cash
        pos = {s: _Pos(LotBook(s)) for s in syms}
        last_px: dict[str, float] = {}
        prev_close: dict[str, float] = {}  # each symbol's close at the end of the previous day
        fills: list[Fill] = []
        reals: list[Realisation] = []
        year_reals: list[Realisation] = []
        pending: dict[str, Decision] | None = None
        pending_time: pd.Timestamp | None = None
        # the last 31 December settlement: (day, its realisations, carry-forward going in)
        settled: tuple[pd.Timestamp, list[Realisation], float] | None = None
        settled_due = 0.0
        eq_rows: dict[pd.Timestamp, float] = {}
        exp_rows: dict[pd.Timestamp, float] = {}
        # plain dicts of (open, high, low, close) per hour: far faster than DataFrame lookups
        bars: dict[str, dict[pd.Timestamp, tuple[float, float, float, float]]] = {
            s: dict(
                zip(
                    hourly[s].index,
                    hourly[s][["open", "high", "low", "close"]].itertuples(index=False, name=None),
                    strict=True,
                )
            )
            for s in syms
        }
        costs = cfg.costs

        def sell(sym: str, qty: float, ref: float, t: pd.Timestamp, reason: str) -> float:
            nonlocal cash, fees
            px = costs.sell_price(ref)
            gross = qty * px
            fee = costs.fee(gross)
            net_unit = (gross - fee) / qty
            r = pos[sym].book.sell(qty, net_unit, t)
            reals.extend(r)
            year_reals.extend(r)
            fees += fee
            fills.append(Fill(t, sym, "sell", qty, px, fee, reason))
            return gross - fee

        def buy(sym: str, value: float, ref: float, t: pd.Timestamp) -> None:
            nonlocal cash, fees
            px = costs.buy_price(ref)
            spend = min(value, cash / (1.0 + costs.fee_rate))  # never borrow
            if spend <= 0:
                return
            qty = spend / px
            fee = costs.fee(spend)
            cash -= spend + fee
            fees += fee
            pos[sym].book.buy(qty, (spend + fee) / qty, t)
            fills.append(Fill(t, sym, "buy", qty, px, fee, "rebalance"))

        def holdings_value(prices: dict[str, float]) -> float:
            return sum(pos[s].book.qty * prices.get(s, last_px.get(s, 0.0)) for s in syms)

        day_of = master.normalize()
        days = day_of.unique()
        by_day: dict[pd.Timestamp, list[pd.Timestamp]] = {}
        for t, d in zip(master, day_of, strict=True):
            by_day.setdefault(d, []).append(t)
        for day in days:
            for t in by_day[day]:
                # 1a. execute yesterday's decisions at this bar's open
                if pending is not None and pending_time is not None and t >= pending_time:
                    todo = pending
                    opens = {s: bars[s][t][0] for s in syms if t in bars[s]}
                    if len(opens) == len(syms):
                        # The take-profit reserve is held outside `cash`, so `capital`
                        # already excludes it: it must not be subtracted a second time.
                        capital = cash + holdings_value(opens)
                        cur = {
                            s: pos[s].book.qty * opens[s] / capital if capital > 0 else 0.0
                            for s in syms
                        }
                        # Sells strictly before buys, so a buy can use the cash a sell frees
                        # in the same rebalance. Sorting by target weight did not ensure it.
                        order = sorted(syms, key=lambda s: todo[s].target_weight - cur[s])
                        # A December tax bill can leave cash below zero. Then the band is
                        # not applied, so the rebalance sells back to the targets instead
                        # of leaving a free loan (the desk never borrows).
                        in_debt = cash < 0
                        for s in order:
                            dec = todo[s]
                            px = opens[s]
                            held = pos[s].book.qty
                            cur_w = cur[s]
                            tgt_w = dec.target_weight
                            opening = held == 0 and tgt_w > 0
                            closing = held > 0 and tgt_w == 0
                            if (
                                not (opening or closing or in_debt)
                                and abs(tgt_w - cur_w) < strat.rebalance_band
                            ):
                                pass
                            elif tgt_w < cur_w:
                                qty = held if closing else (cur_w - tgt_w) * capital / px
                                cash += sell(s, min(qty, held), px, t, "rebalance")
                            elif tgt_w > cur_w:
                                buy(s, (tgt_w - cur_w) * capital, px, t)
                            if pos[s].book.qty > 0:
                                st = pos[s].state
                                if not st.in_position:
                                    st = PositionState(
                                        True,
                                        t,
                                        prev_close[s],
                                        dec.stop,
                                    )
                                else:
                                    st = PositionState(True, st.entry_time, st.peak_close, dec.stop)
                                pos[s].state = st
                            else:
                                pos[s].state = FLAT
                                pos[s].took_profit = False
                        pending, pending_time = None, None

                # 1b. intrabar stop and take-profit checks
                for s in syms:
                    p = pos[s]
                    if p.book.qty <= 0 or t not in bars[s]:
                        continue
                    o, h, lo, _ = bars[s][t]
                    stop = p.state.stop
                    stop_hit = stop is not None and lo <= stop
                    tp_level = 2.0 * p.book.average_cost
                    tp_hit = (
                        strat.take_profit_half_at_double and not p.took_profit and h >= tp_level
                    )
                    if tp_hit and not (stop_hit and cfg.stop_first):
                        reserve += sell(
                            s, p.book.qty / 2.0, max(o, tp_level), t, "take_profit_half"
                        )
                        p.took_profit = True
                    if stop_hit and stop is not None:
                        cash += sell(s, p.book.qty, min(o, stop), t, "stop")
                        p.state, p.took_profit = FLAT, False
                        # A stop that fires before yesterday's order has filled cancels
                        # that order: it was decided for a position that no longer
                        # exists. Re-entry waits for the rule's next decision, which
                        # sees the flat position.
                        if pending is not None and s in pending:
                            pending = {**pending, s: Decision(0.0, None)}

                for s in syms:
                    if t in bars[s]:
                        last_px[s] = bars[s][t][3]
                min_cash = min(min_cash, cash)

            # 2. end of day
            for s in syms:
                st = pos[s].state
                if st.in_position:
                    c = float(daily[s]["close"].get(day, last_px.get(s, 0.0)))
                    pos[s].state = PositionState(
                        True, st.entry_time, max(st.peak_close, c), st.stop
                    )
            if day.month == 12 and day.day == 31:
                settled = (day, list(year_reals), carry)
                due, carry = cfg.tax.tax_for_year(day.year, year_reals, carry)
                settled_due = due
                cash -= due
                tax_paid += due
                year_reals = []
            prev_close = dict(last_px)
            hv = holdings_value(last_px)
            equity = cash + reserve + hv
            if day >= start - pd.Timedelta(days=1):
                eq_rows[day] = equity
                exp_rows[day] = hv / equity if equity > 0 else 0.0
            if day >= start - pd.Timedelta(days=1):
                decisions: dict[str, Decision] = {}
                for s in syms:
                    if day in ind[s].index:
                        row = ind[s].loc[pd.Timestamp(day)]
                        assert isinstance(row, pd.Series)
                        decisions[s] = strat.decide(s, row, pos[s].state)
                    else:
                        decisions[s] = Decision(0.0, None)
                pending = decisions
                pending_time = day + pd.Timedelta(days=1, hours=cfg.exec_delay_hours)

        return finish(
            cfg,
            books={s: pos[s].book for s in syms},
            last_px=last_px,
            final_day=days[-1],
            cash=cash,
            reserve=reserve,
            settled=settled,
            settled_due=settled_due,
            year_reals=year_reals,
            carry=carry,
            eq_rows=eq_rows,
            exp_rows=exp_rows,
            fills=fills,
            reals=reals,
            fees=fees,
            tax_paid=tax_paid,
            min_cash=min_cash,
        )


def finish(
    cfg: EngineConfig,
    *,
    books: dict[str, LotBook],
    last_px: dict[str, float],
    final_day: pd.Timestamp,
    cash: float,
    reserve: float,
    settled: tuple[pd.Timestamp, list[Realisation], float] | None,
    settled_due: float,
    year_reals: list[Realisation],
    carry: float,
    eq_rows: dict[pd.Timestamp, float],
    exp_rows: dict[pd.Timestamp, float],
    fills: list[Fill],
    reals: list[Realisation],
    fees: float,
    tax_paid: float,
    min_cash: float,
) -> BacktestResult:
    """Hypothetical liquidation at the final close, after fees, slippage and tax.

    Shared by the Python and the Rust engine, so the after-tax value is computed by one
    piece of code whichever loop produced the state.
    """
    costs = cfg.costs
    liq_cash = cash + reserve
    liq_reals: list[Realisation] = []
    for s, b in books.items():
        if b.qty > 0:
            px = costs.sell_price(last_px[s])
            gross = b.qty * px
            fee = costs.fee(gross)
            clone = LotBook(s)
            for lot in b.lots:
                clone.buy(lot.qty, lot.unit_cost, lot.acquired)
            liq_reals.extend(clone.sell(b.qty, (gross - fee) / b.qty, final_day))
            liq_cash += gross - fee
    if settled is not None and settled[0] == final_day:
        # The run ends on 31 December, after that year's tax was settled. Recompute
        # the year with the liquidation included and charge only the difference, so
        # the year's exemption limit is applied once, not twice.
        _, settled_reals, carry_in = settled
        total, _ = cfg.tax.tax_for_year(final_day.year, settled_reals + liq_reals, carry_in)
        due = total - settled_due
    else:
        due, _ = cfg.tax.tax_for_year(final_day.year, year_reals + liq_reals, carry)
    liq_value = liq_cash - due

    equity_s = pd.Series(eq_rows, name="equity").sort_index()
    return BacktestResult(
        equity=equity_s,
        exposure=pd.Series(exp_rows, name="exposure").sort_index(),
        fills=fills,
        realisations=reals,
        fees_paid=fees,
        tax_paid=tax_paid,
        reserve=reserve,
        liquidation_value_after_tax=liq_value if math.isfinite(liq_value) else float("nan"),
        min_cash=min_cash,
    )
