"""End-to-end smoke test of a full lab study on synthetic data."""

from __future__ import annotations

from pathlib import Path

import pandas as pd

from conftest import make_hourly
from quantdesk.lab import report
from quantdesk.lab.experiment import run_study
from quantdesk.lab.splits import Period
from quantdesk.lab.stress import DEV_CRASHES
from quantdesk.lab.trial_log import TrialLog
from quantdesk.strategy.trend import TrendSpec


def test_run_study_end_to_end(tmp_path: Path) -> None:
    hourly = {
        "BTCUSDT": make_hourly(n_days=900, start="2019-06-01", drift=0.002, seed=11),
        "ETHUSDT": make_hourly(n_days=900, start="2019-06-01", drift=0.001, seed=12, p0=20),
    }
    period = Period(
        "dev", pd.Timestamp("2019-06-01", tz="UTC"), pd.Timestamp("2021-11-15", tz="UTC")
    )
    hourly = {s: df.loc[df.index < period.end + pd.Timedelta(days=1)] for s, df in hourly.items()}
    specs = (
        TrendSpec(name="a", lookbacks=(20, 50)),
        TrendSpec(name="b", lookbacks=(50,)),
    )
    log = TrialLog(tmp_path / "trials.jsonl")
    rep = run_study(hourly, period, specs, "a", DEV_CRASHES, log, "test", n_boot=50)
    assert {v.name for v in rep.variants} == {"a", "b"}
    assert rep.n_trials == 2 and len(log.records()) == 2
    assert 0.0 <= rep.variants[0].deflated_sharpe <= 1.0
    assert any(c.name == "COVID crash" for c in rep.crashes)
    report.write(rep, tmp_path / "out")
    md = (tmp_path / "out" / "report.md").read_text()
    assert "Pass bar" in md and "buy_and_hold_btc" in md
