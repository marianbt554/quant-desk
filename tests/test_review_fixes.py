"""Regression tests for the bugs found in the independent review of the first study.

Each test fails on the code before the fix and passes after it.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

from conftest import make_path
from quantdesk import _native
from quantdesk.backtest.costs import ZERO_COST
from quantdesk.backtest.engine import Backtester, EngineConfig
from quantdesk.backtest.tax import GermanPrivateSaleTax, LotBook, Realisation
from quantdesk.data import binance
from quantdesk.lab.report import _finite
from quantdesk.lab.splits import HoldoutLock, HoldoutLockError
from quantdesk.lab.stress import CrashWindow, replay
from quantdesk.lab.trial_log import TrialLog
from quantdesk.strategy.base import Decision, PositionState

T0 = pd.Timestamp("2020-01-01", tz="UTC")
START = pd.Timestamp("2020-01-02", tz="UTC")


@dataclass(frozen=True)
class Schedule:
    """Target weights that change on given days: {symbol: [(from_day, weight), ...]}."""

    plan: dict[str, list[tuple[str, float]]]
    stop_level: float | None = None
    tp: bool = False
    band: float = 0.0

    @property
    def name(self) -> str:
        return "schedule"

    @property
    def symbols(self) -> tuple[str, ...]:
        return tuple(self.plan)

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
        w = 0.0
        for since, weight in self.plan[symbol]:
            if day >= pd.Timestamp(since, tz="UTC"):
                w = weight
        return Decision(w, self.stop_level)


ZERO = EngineConfig(costs=ZERO_COST)


def _hours(prices: list[float]) -> pd.DataFrame:
    return make_path(prices)


# 1. the take-profit reserve was subtracted from capital twice
def test_take_profit_reserve_is_not_counted_twice() -> None:
    path = [100.0] * 48 + list(np.linspace(100, 210, 72)) + [210.0] * 96
    strat = Schedule({"X": [("2020-01-01", 1.0)]}, tp=True, band=0.05)
    res = Backtester(strat, ZERO).run({"X": _hours(path)}, start=START)
    tp = next(f for f in res.fills if f.reason == "take_profit_half")
    later_sells = [f for f in res.fills if f.time > tp.time and f.side == "sell"]
    # the remaining half is fully invested trading capital: nothing to sell
    assert later_sells == []


# 2. float dust left a closed position looking open
def test_full_sale_closes_the_book_exactly() -> None:
    book = LotBook("X")
    for q in (100.1, 200.2, 300.3):
        book.buy(q, 1.0, T0)
    total = 100.1 + 200.2 + 300.3
    book.sell(total * (1 - 1e-12), 1.0, T0)
    assert len(book.lots) == 0 and book.qty == 0.0


def test_partial_sale_keeps_the_rest() -> None:
    book = LotBook("X")
    book.buy(1.0, 1.0, T0)
    book.buy(1.0, 2.0, T0)
    reals = book.sell(1.5, 3.0, T0)
    assert book.qty == pytest.approx(0.5)
    assert sum(r.qty for r in reals) == pytest.approx(1.5)


# 3. a stop before the 01:00 fill left yesterday's buy order in place
def test_stop_before_the_pending_fill_cancels_that_order() -> None:
    # hour 72 is 2020-01-04 00:00: it falls through the stop before the 01:00 fill
    path = [100.0] * 72 + [90.0] * 48
    strat = Schedule({"X": [("2020-01-01", 1.0)]}, stop_level=95.0)
    res = Backtester(strat, ZERO).run({"X": _hours(path)}, start=START)
    stop = next(f for f in res.fills if f.reason == "stop")
    assert stop.time == pd.Timestamp("2020-01-04 00:00", tz="UTC")
    assert not any(f.time == stop.time + pd.Timedelta(hours=1) for f in res.fills)


# 6. sells must come before buys, whatever the target weights
def test_sells_execute_before_buys_in_one_rebalance() -> None:
    flat = [100.0] * (24 * 8)
    # "B" is listed first and its target ties with "A"'s: the old sort bought B first,
    # before A's sale had freed the cash
    strat = Schedule(
        {
            "B": [("2020-01-01", 0.0), ("2020-01-04", 0.5)],
            "A": [("2020-01-01", 0.9), ("2020-01-04", 0.5)],
        }
    )
    res = Backtester(strat, ZERO).run({"A": _hours(flat), "B": _hours(flat)}, start=START)
    switch = [f for f in res.fills if f.time == pd.Timestamp("2020-01-05 01:00", tz="UTC")]
    assert [f.side for f in switch] == ["sell", "buy"]
    bought = next(f for f in switch if f.side == "buy")
    assert bought.qty * bought.price == pytest.approx(5000.0, rel=1e-3)


# 7. a run ending on 31 December applied that year's exemption limit twice
def test_liquidation_on_31_december_applies_the_limit_once() -> None:
    days = pd.date_range("2020-01-01", "2020-12-31", freq="D")
    n = len(days) * 24
    t = np.arange(n) / 24.0  # days since start
    prices = np.where(t < 150, 100.0 + 3.0 * t / 150, 103.0 + 4.0 * (t - 150) / (n / 24 - 150))
    strat = Schedule({"X": [("2020-01-01", 1.0), ("2020-05-20", 0.0), ("2020-05-22", 1.0)]})
    cfg = EngineConfig(costs=ZERO_COST, tax=GermanPrivateSaleTax(rate=0.30))
    res = Backtester(strat, cfg).run(
        {"X": _hours(list(prices))}, start=START, end=pd.Timestamp("2020-12-31", tz="UTC")
    )
    realised_in_year = sum(r.gain for r in res.realisations)
    assert 0 < realised_in_year < 600  # tax-free on its own
    end_equity = float(res.equity.iloc[-1])
    gain_on_liquidation = end_equity - 10_000.0 - realised_in_year
    assert gain_on_liquidation < 600  # tax-free on its own too
    # together they exceed the 2020 limit of 600, so the whole year's gain is taxed
    expected = end_equity - 0.30 * (realised_in_year + gain_on_liquidation)
    assert res.liquidation_value_after_tax == pytest.approx(expected, rel=1e-9)


# 8. the exemption limit is tested before carried-forward losses (BFH IX R 27/04)
def _gain(amount: float) -> list[Realisation]:
    when = pd.Timestamp("2024-06-01", tz="UTC")
    return [Realisation(when, "X", 1.0, 1000.0 + amount, 1000.0, when - pd.Timedelta(days=30))]


def test_gain_below_the_limit_is_free_and_keeps_the_carry_forward() -> None:
    tax = GermanPrivateSaleTax(rate=0.30)
    due, carry = tax.tax_for_year(2024, _gain(900.0), carry_forward=500.0)
    assert due == 0.0 and carry == 500.0


def test_gain_above_the_limit_uses_the_carry_forward_then_taxes_the_rest() -> None:
    tax = GermanPrivateSaleTax(rate=0.30)
    # 1,500 is above the 1,000 limit; 1,000 of carried losses leave 500, taxed in full
    due, carry = tax.tax_for_year(2024, _gain(1500.0), carry_forward=1000.0)
    assert due == pytest.approx(150.0) and carry == 0.0


def test_limit_is_strictly_less_than() -> None:
    tax = GermanPrivateSaleTax(rate=0.30)
    assert tax.tax_for_year(2024, _gain(999.99), 0.0)[0] == 0.0
    assert tax.tax_for_year(2024, _gain(1000.0), 0.0)[0] == pytest.approx(300.0)
    assert tax.tax_for_year(2023, _gain(600.0), 0.0)[0] == pytest.approx(180.0)


# 5. after a code change and a revert, the trial log must hold the latest result
def test_trial_log_records_a_reverted_result_again(tmp_path: Path) -> None:
    log = TrialLog(tmp_path / "t.jsonl")
    for sr in (1.0, 1.2, 1.0):
        log.append("v", {"a": 1}, "dev", sr, sr / 19.1, 100, {}, "x")
    assert len(log.records()) == 3
    assert log.distinct_trials("dev")[log.records()[0].spec_hash] == pytest.approx(1.0 / 19.1)


# 9. a missing month after the first one is an error, not a shorter history
def test_missing_month_inside_the_range_is_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fake_fetch(symbol: str, interval: str, month: str, cache_dir: Path) -> tuple[Path, str]:
        if month == "2017-08":
            return tmp_path / "x.zip", "h"
        raise FileNotFoundError(month)

    monkeypatch.setattr(binance, "fetch_month", fake_fetch)
    monkeypatch.setattr(binance, "_unzip_single", lambda b: b"")
    monkeypatch.setattr(binance, "parse_kline_csv", lambda raw: pd.DataFrame())
    (tmp_path / "x.zip").write_bytes(b"")
    with pytest.raises(FileNotFoundError, match="2017-09 is missing"):
        binance.load_symbol("X", ["2017-07", "2017-08", "2017-09"], tmp_path)


# 11. clipped crash windows are flagged, with the dates actually used
def test_crash_replay_flags_windows_the_data_only_partly_covers() -> None:
    idx = pd.date_range("2020-03-10", "2020-03-20", freq="D", tz="UTC")
    eq = pd.Series(np.linspace(100, 90, len(idx)), index=idx)
    w = (
        CrashWindow(
            "partly", pd.Timestamp("2020-03-01", tz="UTC"), pd.Timestamp("2020-03-15", tz="UTC")
        ),
        CrashWindow(
            "fully", pd.Timestamp("2020-03-11", tz="UTC"), pd.Timestamp("2020-03-15", tz="UTC")
        ),
    )
    rows = replay(eq, eq, w)
    assert [r.clipped for r in rows] == [True, False]
    assert rows[0].start == pd.Timestamp("2020-03-10", tz="UTC")


# 13. metrics.json must be valid JSON
def test_report_json_has_no_bare_nan() -> None:
    payload = _finite({"a": float("nan"), "b": [1.0, float("inf")], "c": {"d": 2}})
    assert json.loads(json.dumps(payload, allow_nan=False)) == {
        "a": None,
        "b": [1.0, None],
        "c": {"d": 2},
    }


# the holdout: one original run, then only pre-registered corrections, each once
def test_holdout_correction_must_be_requested_and_runs_once(tmp_path: Path) -> None:
    lock = HoldoutLock(tmp_path)
    lock.freeze("r", {"a": 1}, "abc")
    assert lock.check_can_run() is None
    lock.record({"commit": "c1"})
    with pytest.raises(HoldoutLockError):
        lock.check_can_run()
    lock.corrections_path.write_text(json.dumps([{"id": 1, "reason": "engine bug fixes"}]))
    assert lock.check_can_run() == {"id": 1, "reason": "engine bug fixes"}
    lock.record({"commit": "c2"})
    runs = lock.runs()
    assert [r["kind"] for r in runs] == ["original", "correction"]
    assert json.loads(lock.result_path.read_text())["holdout_runs"] == 2
    with pytest.raises(HoldoutLockError):
        lock.record({"commit": "c3"})


def test_holdout_reads_the_first_result_format(tmp_path: Path) -> None:
    lock = HoldoutLock(tmp_path)
    lock.freeze("r", {"a": 1}, "abc")
    lock.result_path.write_text(json.dumps({"commit": "76867dd", "metrics_file": "m"}))
    assert lock.runs() == [{"run": 1, "kind": "original", "commit": "76867dd", "metrics_file": "m"}]


# PR 3 review: CPU-dependent last-digit drift is not a new trial
def test_trial_log_ignores_last_digit_drift(tmp_path: Path) -> None:
    log = TrialLog(tmp_path / "t.jsonl")
    log.append("v", {"a": 1}, "dev", 0.6870981570741544, 0.036, 1738, {}, "x")
    log.append("v", {"a": 1}, "dev", 0.6870981570741516, 0.036, 1738, {}, "y")
    assert len(log.records()) == 1
    log.append("v", {"a": 1}, "dev", 0.6871, 0.036, 1738, {}, "z")  # a real change
    assert len(log.records()) == 2


# PR 1 review, finding 12: the holdout guard checks the rule's code, not only its spec
def test_rule_code_hash_ignores_comments_but_not_code(tmp_path: Path) -> None:
    import sys

    from quantdesk.lab.splits import rule_code_hash

    pkg = tmp_path / "rulepkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    src = '"""Doc."""\n\n\ndef f(x):\n    # a comment\n    return x * 2\n'
    (pkg / "m.py").write_text(src)
    sys.path.insert(0, str(tmp_path))
    try:
        h0 = rule_code_hash(["rulepkg.m"])
        (pkg / "m.py").write_text(
            src.replace("# a comment", "# reworded").replace('"""Doc."""', '"""New doc."""')
        )
        assert rule_code_hash(["rulepkg.m"]) == h0
        (pkg / "m.py").write_text(src.replace("x * 2", "x * 3"))
        assert rule_code_hash(["rulepkg.m"]) != h0
    finally:
        sys.path.remove(str(tmp_path))


def test_holdout_refuses_a_changed_rule_code(tmp_path: Path) -> None:
    lock = HoldoutLock(tmp_path)
    lock.freeze("r", {"a": 1}, "abc", rule_code="aaaa")
    assert lock.check_rule_code("aaaa") is True
    with pytest.raises(HoldoutLockError, match="code changed"):
        lock.check_rule_code("bbbb")


def test_holdout_spec_frozen_before_code_hashes_is_reported_not_refused(tmp_path: Path) -> None:
    lock = HoldoutLock(tmp_path)
    lock.freeze("r", {"a": 1}, "abc")
    payload = json.loads(lock.spec_path.read_text())
    del payload["rule_code_hash"]
    lock.spec_path.write_text(json.dumps(payload))
    assert lock.check_rule_code("anything") is False


@pytest.mark.parametrize("impl", ["python", "native"])
def test_rebalance_repays_cash_a_tax_bill_borrowed_even_inside_the_band(impl: str) -> None:
    # PR 10 review: a 31 December tax bill on a fully invested book took cash below
    # zero, and a wide band then left that debt in place for free. Prices rise 100 ->
    # 130, the gain is realised on 25 December and the book bought back on the 27th, so
    # the bill on the 31st exceeds the cash left. The 1 January rebalance must sell.
    if impl == "native" and not _native.available():
        pytest.skip("Rust extension not installed")
    days = 18
    p = np.full(days * 24, 130.0)
    p[: 3 * 24] = 100.0
    p[3 * 24 : 5 * 24] = np.linspace(100.0, 130.0, 2 * 24)
    data = {"BTCUSDT": make_path(p, start="2020-12-19")}
    strat = Schedule(
        {"BTCUSDT": [("2020-12-19", 1.0), ("2020-12-24", 0.0), ("2020-12-26", 1.0)]},
        band=0.10,
    )
    cfg = EngineConfig(costs=ZERO_COST, tax=GermanPrivateSaleTax(0.30))
    res = Backtester(strat, cfg, implementation=impl).run(
        data, start=pd.Timestamp("2020-12-20", tz="UTC")
    )
    assert res.tax_paid > 0
    assert res.min_cash < 0  # the bill did borrow, overnight
    jan = [f for f in res.fills if f.time >= pd.Timestamp("2021-01-01", tz="UTC")]
    assert jan and jan[0].side == "sell"
    assert res.exposure.loc[pd.Timestamp("2021-01-02", tz="UTC")] <= 1.0 + 1e-9
