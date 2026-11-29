from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from conftest import make_hourly
from quantdesk.data.bars import quality_report, to_daily, validate_ohlc
from quantdesk.data.binance import _unzip_single, month_range, parse_kline_csv
from quantdesk.data.universe import Universe, listing_from_data
from quantdesk.lab.splits import DEV, HOLDOUT, HoldoutLock, HoldoutLockError, truncate_to
from quantdesk.lab.stress import DEV_CRASHES, inject_gap, replay
from quantdesk.lab.trial_log import TrialLog, spec_hash
from quantdesk.lab.variants import PRIMARY, VARIANTS
from quantdesk.strategy.base import FLAT, PositionState
from quantdesk.strategy.trend import TrendFollowing, TrendSpec

# ---------- strategy ----------


def test_indicators_are_causal() -> None:
    daily = to_daily(make_hourly(n_days=400, seed=3))
    strat = TrendFollowing(TrendSpec(symbols=("X",)))
    full = strat.indicators(daily)
    part = strat.indicators(daily.iloc[:300])
    pd.testing.assert_frame_equal(full.iloc[:300], part)


def test_decision_respects_sleeve_and_risk_cap() -> None:
    strat = TrendFollowing(TrendSpec(symbols=("A", "B"), vol_target=None))
    row = pd.Series({"close": 100.0, "signal": 1.0, "vol": 0.5, "atr": 5.0})
    d = strat.decide("A", row, FLAT)
    # sleeve 0.5; stop 15 below -> 15% distance -> cap 0.02/0.15 = 0.133
    assert d.target_weight == pytest.approx(0.02 / 0.15)
    assert d.stop == pytest.approx(85.0)


def test_trailing_stop_only_ratchets_up() -> None:
    strat = TrendFollowing(TrendSpec(symbols=("A",)))
    row = pd.Series({"close": 100.0, "signal": 1.0, "vol": 0.5, "atr": 5.0})
    st = PositionState(True, None, peak_close=120.0, stop=110.0)
    d = strat.decide("A", row, st)
    assert d.target_weight == 0.0  # close is below the ratcheted stop: exit


def test_zero_signal_means_cash() -> None:
    strat = TrendFollowing()
    row = pd.Series({"close": 100.0, "signal": 0.0, "vol": 0.5, "atr": 5.0})
    assert strat.decide("BTCUSDT", row, FLAT).target_weight == 0.0


def test_missing_indicator_means_cash() -> None:
    strat = TrendFollowing()
    row = pd.Series({"close": 100.0, "signal": float("nan"), "vol": 0.5, "atr": 5.0})
    assert strat.decide("BTCUSDT", row, FLAT).target_weight == 0.0


def test_variants_are_distinct_and_primary_first() -> None:
    hashes = {spec_hash(TrendFollowing(v).spec()) for v in VARIANTS}
    assert len(hashes) == len(VARIANTS)
    assert VARIANTS[0] == PRIMARY


# ---------- data ----------


def _csv(ts_unit: str, header: bool) -> bytes:
    t0 = 1_600_000_000_000 if ts_unit == "ms" else 1_600_000_000_000_000
    step = 3_600_000 if ts_unit == "ms" else 3_600_000_000
    rows = [
        f"{t0 + i * step},10,11,9,10.5,1,{t0 + (i + 1) * step - 1},10,5,0.5,5,0" for i in range(3)
    ]
    head = (
        "open_time,open,high,low,close,volume,close_time,quote_volume,count,"
        "taker_buy_volume,taker_buy_quote_volume,ignore\n"
    )
    return ((head if header else "") + "\n".join(rows) + "\n").encode()


@pytest.mark.parametrize(("unit", "header"), [("ms", False), ("us", False), ("us", True)])
def test_parse_kline_csv_handles_ms_us_and_headers(unit: str, header: bool) -> None:
    df = parse_kline_csv(_csv(unit, header))
    assert df.index[0] == pd.Timestamp(1_600_000_000, unit="s", tz="UTC")
    assert len(df) == 3 and df["close"].iloc[0] == 10.5


def test_unzip_single() -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("a.csv", "x")
    assert _unzip_single(buf.getvalue()) == b"x"


def test_month_range() -> None:
    assert month_range("2022-11", "2023-02") == ["2022-11", "2022-12", "2023-01", "2023-02"]


def test_validate_ohlc_rejects_impossible_bars() -> None:
    df = make_hourly(n_days=2)
    df.iloc[5, df.columns.get_loc("high")] = df.iloc[5]["low"] * 0.5
    with pytest.raises(ValueError):
        validate_ohlc(df)


def test_to_daily_aggregation() -> None:
    h = make_hourly(n_days=3)
    d = to_daily(h)
    first = h.loc["2020-01-01"]
    assert d.iloc[0]["open"] == first["open"].iloc[0]
    assert d.iloc[0]["high"] == first["high"].max()
    assert d.iloc[0]["close"] == first["close"].iloc[-1]
    assert d.iloc[0]["n_hours"] == 24


def test_quality_report_counts_gaps() -> None:
    h = make_hourly(n_days=2).drop(make_hourly(n_days=2).index[10:13])
    q = quality_report(h)
    assert q.missing_hours == 3 and q.longest_gap_hours == 3


def test_universe_blocks_lookahead() -> None:
    u = Universe()
    u.assert_point_in_time(("BTCUSDT", "ETHUSDT"), pd.Timestamp("2018-01-01", tz="UTC"))
    with pytest.raises(ValueError):
        u.assert_point_in_time(("LUNAUSDT",), pd.Timestamp("2019-01-01", tz="UTC"))
    assert "LUNAUSDT" in u.members(pd.Timestamp("2021-06-01", tz="UTC"))
    assert "LUNAUSDT" not in u.members(pd.Timestamp("2022-06-01", tz="UTC"))


def test_listing_from_data_detects_dead_series() -> None:
    h = make_hourly(n_days=10)
    lst = listing_from_data("DEAD", h, now=pd.Timestamp("2021-01-01", tz="UTC"))
    assert lst.delisted is not None


# ---------- lab plumbing ----------


def test_truncate_to_dev_removes_holdout_bars() -> None:
    idx = pd.date_range("2022-12-30", "2023-01-02", freq="1h", tz="UTC")
    df = pd.DataFrame({"close": np.ones(len(idx))}, index=idx)
    out = truncate_to(df, DEV)
    assert out.index[-1] == pd.Timestamp("2022-12-31 23:00", tz="UTC")
    assert DEV.end < HOLDOUT.start


def test_holdout_lock_is_single_use(tmp_path: Path) -> None:
    lock = HoldoutLock(tmp_path)
    with pytest.raises(HoldoutLockError):
        lock.check_can_run()
    lock.freeze("r", {"a": 1}, "abc")
    with pytest.raises(HoldoutLockError):
        lock.freeze("r", {"a": 2}, "abc")
    lock.record({"ok": True})
    with pytest.raises(HoldoutLockError):
        lock.record({"ok": True})


def test_holdout_lock_detects_edited_spec(tmp_path: Path) -> None:
    lock = HoldoutLock(tmp_path)
    lock.freeze("r", {"a": 1}, "abc")
    payload = json.loads(lock.spec_path.read_text())
    payload["spec"]["a"] = 2
    lock.spec_path.write_text(json.dumps(payload))
    with pytest.raises(HoldoutLockError):
        lock.load_frozen()


def test_trial_log_counts_distinct_specs(tmp_path: Path) -> None:
    log = TrialLog(tmp_path / "t.jsonl")
    for spec in ({"a": 1}, {"a": 1}, {"a": 2}):
        log.append("v", spec, "dev", 1.0, 0.05, 100, {}, "x")
    log.append("v", {"a": 3}, "holdout", 1.0, 0.05, 100, {}, "x")
    assert len(log.distinct_trials("dev")) == 2
    assert len(log.records()) == 3  # the identical re-run is not logged twice


def test_spec_hash_ignores_key_order() -> None:
    assert spec_hash({"a": 1, "b": 2}) == spec_hash({"b": 2, "a": 1})


def test_inject_gap_and_replay() -> None:
    h = make_hourly(n_days=5)
    at = h.index[50]
    g = inject_gap(h, at, 0.3)
    assert g.at[at, "open"] == pytest.approx(h.at[at, "open"] * 0.7)
    assert g.iloc[:50].equals(h.iloc[:50])
    idx = pd.date_range("2020-03-01", "2020-03-31", freq="D", tz="UTC")
    eq = pd.Series(np.linspace(100, 50, len(idx)), index=idx)
    rows = replay(eq, eq, DEV_CRASHES)
    assert rows and rows[0].name == "COVID crash"
