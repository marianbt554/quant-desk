"""The crypto Donchian study, on synthetic data only (the real data is used once, by the
locked run in CI)."""

from __future__ import annotations

import json
import math
from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from conftest import make_hourly
from quantdesk import cli
from quantdesk.data import bitstamp
from quantdesk.data.bars import to_daily
from quantdesk.lab import data_uses
from quantdesk.lab import donchian_study as ds
from quantdesk.lab.splits import HoldoutLockError, Period
from quantdesk.lab.trial_log import TrialLog
from quantdesk.strategy.base import FLAT
from quantdesk.strategy.donchian import (
    PAPER_LOOKBACKS,
    DonchianEnsemble,
    DonchianSpec,
    donchian_position,
)

# ----- one channel -----


def _closes(values: list[float]) -> pd.Series:
    return pd.Series(values, index=pd.date_range("2020-01-01", periods=len(values), tz="UTC"))


def test_enters_on_a_new_high_and_exits_below_the_trailing_middle_band() -> None:
    # n = 3. Day 2 (100, 101, 102) is a new 3-day high: enter, stop = mid(100, 102) = 101.
    # Day 3: 104, still in; stop = max(101, mid(101, 104)) = 102.5.
    # Day 4: 103, not below 102.5, in; stop = max(102.5, mid(102, 104)) = 103.
    # Day 5: 102.9 < 103: out. Day 6: 102 not a new high: still out.
    pos = donchian_position(_closes([100, 101, 102, 104, 103, 102.9, 102]), 3)
    assert pos.isna().tolist()[:2] == [True, True]
    assert pos.iloc[2:].tolist() == [1, 1, 1, 0, 0]


def test_the_stop_never_moves_down() -> None:
    # n = 4. Stops held each day after entry on day 3: 11.5, 12.5, 13.5, 14, 14.5, 14.85.
    # Day 9's middle band is 14.8, below the stop of 14.85, so the stop stays at 14.85.
    # Day 10 closes at 14.82: below 14.85, so out. A stop that followed the middle band
    # down (14.8) would have kept the trade.
    closes = [10, 11, 12, 13, 14, 15, 14.9, 14.8, 14.7, 14.86, 14.82]
    pos = donchian_position(_closes(closes), 4)
    assert pos.tolist()[3:] == [1, 1, 1, 1, 1, 1, 1, 0]


def test_exit_and_new_entry_on_the_same_day() -> None:
    # n = 3. Enter on day 2 (a new high of 10), stop 5.5. Day 3: 6, stop -> 6. Day 4: 6.1,
    # stop -> max(6, mid(10, 6)) = 8. Day 5: 6.2 is below the stop of 8, so the old trade
    # exits, but 6.2 is also a new 3-day high (6, 6.1, 6.2), so a new trade opens with
    # stop mid(6, 6.2) = 6.1. Day 6: 6.15 stays above 6.1, so still in. Without the
    # same-day re-entry the model would be out on days 5 and 6; without the exit, the
    # old stop of 8 would have closed it on day 6.
    pos = donchian_position(_closes([1, 2, 10, 6, 6.1, 6.2, 6.15]), 3)
    assert pos.tolist()[2:] == [1, 1, 1, 1, 1]


def brute_force(close: np.ndarray, n: int) -> np.ndarray:
    """The paper's rule written out a second way, with explicit windows."""
    out = np.full(len(close), np.nan)
    state, stop = 0, -np.inf
    for t in range(n - 1, len(close)):
        window = close[t - n + 1 : t + 1]
        hi, lo = window.max(), window.min()
        if state == 1 and close[t] < stop:
            state = 0
        elif state == 1:
            stop = max(stop, (hi + lo) / 2)
        if state == 0 and close[t] == hi:
            state, stop = 1, (hi + lo) / 2
        out[t] = state
    return out


@pytest.mark.parametrize("n", [2, 5, 20, 60])
def test_matches_a_brute_force_version(n: int) -> None:
    rng = np.random.default_rng(n)
    close = 100 * np.exp(np.cumsum(rng.normal(0.001, 0.03, 500)))
    got = donchian_position(_closes(list(close)), n).to_numpy()
    np.testing.assert_array_equal(got, brute_force(close, n))


def test_indicators_are_causal() -> None:
    daily = to_daily(make_hourly(500, seed=3, drift=0.001))
    strat = DonchianEnsemble(DonchianSpec(symbols=("X",)))
    full = strat.indicators(daily)
    for cut in (370, 420, 499):
        part = strat.indicators(daily.iloc[:cut])
        pd.testing.assert_frame_equal(part, full.iloc[:cut])


def test_signal_needs_every_model_and_moves_in_ninths() -> None:
    daily = to_daily(make_hourly(500, seed=4, drift=0.002))
    ind = DonchianEnsemble(DonchianSpec(symbols=("X",))).indicators(daily)
    assert ind["signal"].iloc[:359].isna().all()
    sig = ind["signal"].dropna()
    assert len(sig) == len(ind) - 359
    assert np.allclose(sig * 9, np.round(sig * 9))


def test_late_trial_is_the_primary_one_day_later() -> None:
    daily = to_daily(make_hourly(450, seed=5, drift=0.002))
    a = DonchianEnsemble(DonchianSpec(symbols=("X",))).indicators(daily)
    b = DonchianEnsemble(DonchianSpec(symbols=("X",), lag_days=1)).indicators(daily)
    pd.testing.assert_series_equal(b["signal"], a["signal"].shift(1))
    pd.testing.assert_series_equal(b["vol"], a["vol"].shift(1))


# ----- sizing -----


def test_sizing_follows_the_paper_with_no_leverage() -> None:
    two = DonchianEnsemble(DonchianSpec())
    one = DonchianEnsemble(DonchianSpec(symbols=("BTCUSD",)))
    novt = DonchianEnsemble(DonchianSpec(vol_target=None))
    # half capital per coin; signal 1 at 50% vol -> 25% / 50% = half the sleeve
    assert two.target_weight(1.0, 0.50) == pytest.approx(0.25)
    assert one.target_weight(1.0, 0.50) == pytest.approx(0.50)
    # the paper would lever up to 200% at low vol; here the sleeve is the cap
    assert two.target_weight(1.0, 0.05) == pytest.approx(0.5)
    assert one.target_weight(2 / 3, 0.10) == pytest.approx(1.0)
    assert two.target_weight(4 / 9, 0.80) == pytest.approx(0.5 * 4 / 9 * 0.25 / 0.80)
    assert novt.target_weight(4 / 9, 0.80) == pytest.approx(0.5 * 4 / 9)
    for sig, vol in ((0.0, 0.5), (math.nan, 0.5), (1.0, math.nan), (1.0, 0.0)):
        assert two.target_weight(sig, vol) == 0.0


def test_decide_has_no_intraday_stop() -> None:
    strat = DonchianEnsemble()
    row = pd.Series({"close": 100.0, "signal": 1.0, "vol": 0.5})
    d = strat.decide("BTCUSDT", row, FLAT)
    assert d.stop is None and d.target_weight == pytest.approx(0.25)


def test_the_primary_uses_the_papers_parameters() -> None:
    p = ds.PRIMARY
    assert p.lookbacks == PAPER_LOOKBACKS == (5, 10, 20, 30, 60, 90, 150, 250, 360)
    assert (p.vol_target, p.vol_window, p.lag_days) == (0.25, 90, 0)
    assert p.symbols == ("BTCUSDT", "ETHUSDT")


# ----- trials and periods -----


def test_clean_period_runs_btc_only_forms() -> None:
    trials = ds.trials_for(ds.CLEAN)
    assert [t.name for t in trials] == [
        "donchian_ens",
        "donchian_ens_novt",
        "donchian_20",
        "donchian_ens_late",
    ]
    assert all(t.symbols == ("BTCUSD",) for t in trials)
    assert len(ds.trials_for(ds.DEV)) == len(ds.trials_for(ds.SECOND)) == 5


def test_periods_are_as_preregistered() -> None:
    days = {p.name: (f"{p.start:%Y-%m-%d}", f"{p.end:%Y-%m-%d}") for p in ds.PERIODS}
    assert days == {
        "dev": ("2018-09-01", "2022-12-31"),
        "clean_btc": ("2013-01-01", "2017-12-31"),
        "second_use": ("2023-01-01", "2026-10-31"),
    }
    # the longest trial is warm before the first scored day of each period
    first = {k: pd.Timestamp(v[1], tz="UTC") for k, v in ds.DATA.items()}
    warm = max(t.warmup_days for t in ds.TRIALS)
    for p in ds.PERIODS:
        assert first[p.name] + pd.Timedelta(days=warm) <= p.start


# ----- a synthetic run of one period -----

SHORT = Period("dev", pd.Timestamp("2021-02-01", tz="UTC"), pd.Timestamp("2021-08-31", tz="UTC"))


def synthetic(start: str = "2020-01-01", days: int = 609) -> dict[str, pd.DataFrame]:
    return {
        "BTCUSDT": make_hourly(days, start, drift=0.003, seed=11),
        "ETHUSDT": make_hourly(days, start, drift=0.002, seed=12, p0=50.0),
    }


@pytest.fixture
def short_dev_report(tmp_path: Path) -> tuple[ds.PeriodReport, TrialLog]:
    log = TrialLog(tmp_path / "trials.jsonl")
    rep = ds.run_period(synthetic(), SHORT, log, "test", n_boot=50, sensitivity=False)
    return rep, log


def test_run_period_logs_every_trial_under_this_study(
    short_dev_report: tuple[ds.PeriodReport, TrialLog],
) -> None:
    rep, log = short_dev_report
    trials = log.latest_trials("dev", study=ds.STUDY)
    assert sorted(r.variant for r in trials.values()) == sorted(t.name for t in ds.TRIALS)
    assert rep.n_trials == 5
    # the benchmarks and the failed first rule are not trials of this study
    assert {r.variant for r in log.records()} == {t.name for t in ds.TRIALS}
    assert all(not math.isnan(t.deflated_sharpe) for t in rep.trials)
    assert rep.reference.name == "first_rule_reference"
    assert set(rep.equity.columns) >= {"buy_and_hold_btc", "buy_and_hold_btc_eth", "donchian_ens"}


def test_benchmark_is_bought_once_and_never_rebalanced(
    short_dev_report: tuple[ds.PeriodReport, TrialLog],
) -> None:
    rep, _ = short_dev_report
    assert rep.benchmark("buy_and_hold_btc").n_trades == 1
    assert rep.benchmark("buy_and_hold_btc_eth").n_trades == 2


def test_period_bar_applies_the_first_rules_four_conditions(
    short_dev_report: tuple[ds.PeriodReport, TrialLog],
) -> None:
    rep, _ = short_dev_report
    bar = ds.period_bar(rep)
    prim = rep.trial("donchian_ens")
    assert bar.drawdown_within_25pct == (prim.perf.max_drawdown <= 0.25)
    assert bar.sharpe_above_buy_and_hold_btc == (
        prim.perf.sharpe > rep.benchmark("buy_and_hold_btc").perf.sharpe
    )
    assert bar.deflated_sharpe_at_least_095 == (prim.deflated_sharpe >= 0.95)
    assert bar.positive_after_costs_and_tax == (prim.after_tax_liquidation_cagr > 0)


def test_overall_pass_needs_every_period(
    short_dev_report: tuple[ds.PeriodReport, TrialLog],
) -> None:
    rep, _ = short_dev_report
    good = ds.PeriodBar(True, True, True, True)
    bad = ds.PeriodBar(True, True, True, False)
    assert ds.PassBar(good, good, good).passed
    for bars in ((bad, good, good), (good, bad, good), (good, good, bad)):
        assert not ds.PassBar(*bars).passed
    with pytest.raises(ValueError, match="three periods"):
        ds.pass_bar({"dev": rep})


def test_refuses_data_past_the_period_end_or_too_short_to_warm_up(tmp_path: Path) -> None:
    log = TrialLog(tmp_path / "t.jsonl")
    with pytest.raises(ValueError, match="after the period end"):
        ds.run_period(synthetic(days=700), SHORT, log, "x", n_boot=0, sensitivity=False)
    with pytest.raises(ValueError, match="warm-up"):
        ds.run_period(synthetic("2020-06-01", 457), SHORT, log, "x", n_boot=0, sensitivity=False)
    assert log.records() == []


# ----- Bitstamp data -----


def _page(start: int, n: int, price: float = 100.0, flat_every: int = 0) -> bytes:
    rows = []
    for i in range(n):
        ts = start + 3600 * i
        flat = flat_every and i % flat_every == 0
        hi, lo = (price, price) if flat else (price * 1.01, price * 0.99)
        rows.append(
            {
                "timestamp": str(ts),
                "open": str(price),
                "high": str(hi),
                "low": str(lo),
                "close": str(price),
                "volume": "0.0" if flat else "1.5",
            }
        )
    return json.dumps({"data": {"pair": "BTC/USD", "ohlc": rows}}).encode()


def fake_api(first: pd.Timestamp, hours: int, flat_every: int = 0) -> bitstamp.Fetch:
    t0 = int(first.timestamp())

    def fetch(url: str) -> bytes:
        start = int(url.split("start=")[1])
        left = t0 + 3600 * hours - start
        n = max(0, min(bitstamp.PAGE, left // 3600))
        return _page(start, n, flat_every=flat_every)

    return fetch


def test_bitstamp_pages_through_and_cuts_at_the_last_day() -> None:
    first = pd.Timestamp("2012-01-01", tz="UTC")
    df = bitstamp.fetch_hourly(
        "btcusd", first, pd.Timestamp("2012-03-01", tz="UTC"), fake_api(first, 24 * 120)
    )
    assert df.index[0] == first
    assert df.index[-1] == pd.Timestamp("2012-03-01 23:00", tz="UTC")
    assert len(df) == 24 * 61
    assert df.index.is_unique and df.index.is_monotonic_increasing


def test_bitstamp_refuses_a_series_that_ends_early() -> None:
    first = pd.Timestamp("2012-01-01", tz="UTC")
    with pytest.raises(ValueError, match="ends"):
        bitstamp.fetch_hourly(
            "btcusd", first, pd.Timestamp("2012-03-01", tz="UTC"), fake_api(first, 24 * 30)
        )


def test_bitstamp_refuses_an_api_error() -> None:
    with pytest.raises(ValueError, match="unexpected Bitstamp response"):
        bitstamp.parse_page(b'{"status": "error", "reason": "bad"}')


def test_bitstamp_quality_counts_hours_without_trades() -> None:
    first = pd.Timestamp("2012-01-01", tz="UTC")
    df = bitstamp.fetch_hourly(
        "btcusd",
        first,
        pd.Timestamp("2012-01-02", tz="UTC"),
        fake_api(first, 48, flat_every=4),
    )
    q = bitstamp.quality(df)
    assert (q.n_bars, q.missing_hours, q.flat_zero_volume_bars) == (48, 0, 12)


def test_bitstamp_hash_changes_with_any_price() -> None:
    df = make_hourly(5, seed=1)
    h = bitstamp.series_hash(df)
    assert h == bitstamp.series_hash(df.copy())
    df2 = df.copy()
    df2.iloc[50, 3] *= 1.0001
    assert bitstamp.series_hash(df2) != h


# ----- the data-use ledger -----


def test_data_use_ledger_counts_and_refuses_a_second_record(tmp_path: Path) -> None:
    path = tmp_path / "uses.json"
    first = data_uses.DataUse("crypto_2023_2026", "2023 to 2026", "study_a", "holdout", 2)
    data_uses.record(path, [first])
    data_uses.record(
        path, [data_uses.DataUse("crypto_2023_2026", "2023 to 2026", "study_b", "second use", 1)]
    )
    assert data_uses.count(path, "crypto_2023_2026") == (2, 3)
    assert data_uses.count(path, "btc_2013_2017") == (0, 0)
    with pytest.raises(data_uses.DataUseError, match="already"):
        data_uses.record(path, [replace(first, runs=1)])


def test_committed_ledger_holds_the_first_rules_uses() -> None:
    path = Path(__file__).resolve().parents[1] / "research" / "data_uses.json"
    first = [u for u in data_uses.read(path) if u.study == "symbols:BTCUSDT,ETHUSDT"]
    assert {(u.data, u.role, u.runs) for u in first} == {
        ("crypto_2017_2022", "development", 3),
        ("crypto_2023_2026", "holdout", 2),
    }
    # each study appears at most once per stretch of data
    pairs = [(u.data, u.study) for u in data_uses.read(path)]
    assert len(pairs) == len(set(pairs))


# ----- the locked run, end to end, on synthetic data -----


@pytest.fixture
def small_study(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The CLI's study on shortened periods and synthetic data, in a temp directory."""
    dev = Period("dev", pd.Timestamp("2021-02-01", tz="UTC"), pd.Timestamp("2021-05-31", tz="UTC"))
    clean = Period(
        "clean_btc", pd.Timestamp("2013-02-01", tz="UTC"), pd.Timestamp("2013-05-31", tz="UTC")
    )
    second = Period(
        "second_use", pd.Timestamp("2021-07-01", tz="UTC"), pd.Timestamp("2021-10-31", tz="UTC")
    )
    monkeypatch.setattr(ds, "DEV", dev)
    monkeypatch.setattr(ds, "CLEAN", clean)
    monkeypatch.setattr(ds, "SECOND", second)
    monkeypatch.setattr(ds, "PERIODS", (dev, clean, second))
    monkeypatch.setattr(
        ds,
        "DATA",
        {"dev": ("synthetic", "2020-01-01"), "clean_btc": ("synthetic", "2012-01-01"),
         "second_use": ("synthetic", "2020-01-01")},
    )  # fmt: skip
    monkeypatch.setattr(
        ds,
        "OUTSIDE_PAPER",
        {"clean_btc": ("early", "2013-02-01", "2013-03-31"),
         "second_use": ("late", "2021-09-01", "2021-10-31")},
    )  # fmt: skip
    monkeypatch.setattr(ds, "BOOTSTRAP_PATHS", 50)
    monkeypatch.setattr(cli, "DONCHIAN_DIR", tmp_path / "crypto_donchian")
    monkeypatch.setattr(cli, "DONCHIAN_MANIFEST", tmp_path / "crypto_donchian" / "m.json")
    monkeypatch.setattr(cli, "DATA_USES", tmp_path / "data_uses.json")
    monkeypatch.setattr(cli, "TRIAL_LOG", tmp_path / "trial_log.jsonl")
    monkeypatch.setattr(cli, "_git_commit", lambda: "abc1234")
    binance = synthetic(days=670)  # to 2021-10-31
    monkeypatch.setattr(cli, "_load", lambda end: (binance, {s: "synthetic" for s in binance}))
    stamp = make_hourly(517, "2012-01-01", drift=0.004, seed=21)  # to 2013-05-31
    stamp["volume"] = 1.0
    monkeypatch.setattr(bitstamp, "fetch_hourly", lambda pair, first, last: stamp)
    return tmp_path


def test_locked_run_end_to_end(small_study: Path) -> None:
    import argparse

    args = argparse.Namespace(accept_revision=False)
    with pytest.raises(HoldoutLockError, match="freeze"):
        cli.cmd_donchian_run(args)
    assert cli.cmd_donchian_freeze(args) == 0
    assert cli.cmd_donchian_run(args) == 0
    run = small_study / "crypto_donchian" / "run"
    for name in ("report.md", "metrics.json", "overfitting.md", "result.json"):
        assert (run / name).exists()
    for p in ("dev", "clean_btc", "second_use"):
        assert (run / f"equity_{p}.csv").exists()
    metrics = json.loads((run / "metrics.json").read_text())
    assert set(metrics["periods"]) == {"dev", "clean_btc", "second_use"}
    assert metrics["periods"]["clean_btc"]["n_trials"] == 4
    report = (run / "report.md").read_text()
    assert "Verdict" in report and "second use" in report.lower()
    # every period's trials are logged under this study, and the uses are counted
    log = TrialLog(small_study / "trial_log.jsonl")
    assert len(log.latest_trials("clean_btc", study=ds.STUDY)) == 4
    uses = small_study / "data_uses.json"
    assert data_uses.count(uses, "crypto_2023_2026") == (1, 1)
    # a second run is refused, and so is a changed study
    with pytest.raises(HoldoutLockError, match="already been run"):
        cli.cmd_donchian_run(args)
    assert json.loads((run / "result.json").read_text())["holdout_runs"] == 1


def test_changed_study_is_refused_after_freezing(
    small_study: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import argparse

    args = argparse.Namespace(accept_revision=False)
    cli.cmd_donchian_freeze(args)
    monkeypatch.setattr(ds, "TRIALS", (*ds.TRIALS[:-1], replace(ds.TRIALS[-1], vol_window=60)))
    assert cli.cmd_donchian_run(args) == 2
    assert not (small_study / "crypto_donchian" / "run" / "result.json").exists()


def test_revised_bitstamp_data_is_refused(small_study: Path) -> None:
    import argparse

    manifest = small_study / "crypto_donchian" / "m.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_text(json.dumps({"clean_btc/BTCUSD": "0000000000000000"}))
    args = argparse.Namespace(accept_revision=False)
    cli.cmd_donchian_freeze(args)
    with pytest.raises(ValueError, match="differs from the recorded fingerprint"):
        cli.cmd_donchian_run(args)
    assert not (small_study / "crypto_donchian" / "run" / "result.json").exists()
    assert not (small_study / "trial_log.jsonl").exists()


def test_bitstamp_refuses_a_bad_tick() -> None:
    df = make_hourly(5, seed=2)
    bitstamp.check_spikes(df)
    df.iloc[40, :4] = df.iloc[39]["close"] * 3.0
    with pytest.raises(ValueError, match="move more than"):
        bitstamp.check_spikes(df)


def test_bitstamp_flat_hours_by_year_and_cross_check() -> None:
    first = pd.Timestamp("2012-12-31", tz="UTC")
    df = bitstamp.fetch_hourly(
        "btcusd", first, pd.Timestamp("2013-01-01", tz="UTC"), fake_api(first, 48, flat_every=4)
    )
    q = bitstamp.quality(df)
    assert set(q.flat_share_by_year) == {2012, 2013}
    assert "by year" in q.summary()
    other = df.copy()
    other["close"] *= 1.01
    assert "0.99% at the median" in bitstamp.compare_daily_closes(df, other)


def test_data_use_ledger_counts_a_correction_run(tmp_path: Path) -> None:
    path = tmp_path / "uses.json"
    with pytest.raises(data_uses.DataUseError, match="no recorded"):
        data_uses.add_run(path, "study_a", "correction 1")
    data_uses.record(
        path,
        [
            data_uses.DataUse("crypto_2023_2026", "2023 to 2026", "study_a", "second use", 1),
            data_uses.DataUse("btc_2013_2017", "2013 to 2017", "study_a", "clean check", 1),
        ],
    )
    data_uses.add_run(path, "study_a", "Correction run 1.")
    assert data_uses.count(path, "crypto_2023_2026") == (1, 2)
    assert data_uses.count(path, "btc_2013_2017") == (1, 2)
    assert all("Correction run 1." in u.note for u in data_uses.read(path))
