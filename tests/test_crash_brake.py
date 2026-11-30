"""The PM crash-brake study, on synthetic data only (the real data is used once, by
the locked run)."""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from quantdesk import cli
from quantdesk.data import monthly
from quantdesk.lab import brake_study as bs
from quantdesk.lab.overfitting import UncertaintyConfig
from quantdesk.lab.trial_log import TrialLog
from quantdesk.strategy.crash_brake import BrakeSpec, equity_weight
from quantdesk.strategy.monthly_trend import MonthlyTrendSpec

UTC = "UTC"


def market(start: str, end: str, seed: int = 0) -> monthly.MonthlyData:
    """A market with long bull runs and a few deep, slow bear markets."""
    idx = pd.date_range(start, end, freq="ME", tz=UTC)
    rng = np.random.default_rng(seed)
    t = np.arange(len(idx))
    drift = np.where(np.sin(t / 23.0) > -0.6, 0.009, -0.035)
    r = drift + rng.normal(0, 0.04, len(idx))
    return monthly.MonthlyData(
        pd.DataFrame({"equity": r}, index=idx),
        pd.Series(0.003, index=idx),
        {"equity": "synthetic", "cash": "synthetic"},
    )


def full_market(seed: int = 0) -> dict[str, monthly.MonthlyData]:
    return {
        "us": market("1926-07-01", "2000-12-31", seed),
        "developed": market("1990-07-01", "2026-09-30", seed + 1),
    }


# ----- measures -----


def test_cvar_averages_the_worst_twelve_month_returns() -> None:
    eq = pd.Series(np.r_[np.linspace(100, 200, 30), np.linspace(200, 100, 30)])
    r12 = (eq / eq.shift(12) - 1).dropna().to_numpy()
    k = int(np.ceil(0.05 * len(r12)))
    assert bs.cvar_12m(eq) == pytest.approx(np.sort(r12)[:k].mean())


def test_time_under_water_counts_to_the_end_when_not_regained() -> None:
    assert bs.longest_under_water(pd.Series([1.0, 2.0, 1.5, 1.8, 2.1, 1.0])) == 3
    assert bs.longest_under_water(pd.Series([1.0, 2.0, 1.5, 1.8, 2.1, 2.2])) == 3
    assert bs.longest_under_water(pd.Series([1.0, 2.0, 1.0, 1.0, 1.0, 1.0, 1.0])) == 5
    assert bs.longest_under_water(pd.Series([1.0, 1.1, 1.2])) == 0


def test_condition_5_scales_with_the_braked_share() -> None:
    assert bs.required_drawdown(0.84, 0.5) == pytest.approx(0.70)
    assert bs.required_drawdown(0.84, 1.0) == pytest.approx(0.56)


# ----- the brake -----


def test_brake_weight_is_one_minus_share_when_off() -> None:
    d = market("1926-07-01", "1940-12-31")
    sma = MonthlyTrendSpec("sma_10m", "sma", 10)
    w = equity_weight(d.returns["equity"], d.cash, BrakeSpec("x", sma, 0.5)).dropna()
    assert set(np.round(w.unique(), 9)) <= {0.5, 1.0}
    late = equity_weight(d.returns["equity"], d.cash, BrakeSpec("y", sma, 0.5, lag_months=1))
    pd.testing.assert_series_equal(
        late.iloc[1:], w.reindex(late.index).shift(1).iloc[1:], check_names=False
    )


@pytest.mark.parametrize("spec", bs.TRIALS)
def test_brake_weights_are_causal(spec: BrakeSpec) -> None:
    d = market("1926-07-01", "1960-12-31", seed=3)
    full = equity_weight(d.returns["equity"], d.cash, spec)
    cut = pd.Timestamp("1945-06-30", tz=UTC)
    part = equity_weight(d.returns["equity"].loc[:cut], d.cash.loc[:cut], spec)
    pd.testing.assert_series_equal(full.loc[:cut], part)


def test_every_trial_has_a_target_at_the_start_of_period_a() -> None:
    d = full_market()["us"]
    start = bs.PERIOD_A.start - pd.offsets.MonthEnd(1)
    for spec in bs.TRIALS:
        w = equity_weight(d.returns["equity"], d.cash, spec)
        assert not np.isnan(w.loc[start]), spec.name


def test_bootstrap_of_identical_series_never_counts_a_win() -> None:
    eq = (1 + market("1950-01-01", "1990-12-31").returns["equity"]).cumprod()
    share, a, b = bs.bootstrap_drawdown_share(eq, eq, n_paths=50)
    assert share == 0.0 and a == b


# ----- one period, end to end -----


def _run(tmp_path: Path, period: object = bs.PERIOD_A, n_boot: int = 100) -> bs.PeriodReport:
    data = full_market()["us" if period is bs.PERIOD_A else "developed"]
    return bs.run_period(
        data.truncated(period.end),  # type: ignore[attr-defined]
        period,  # type: ignore[arg-type]
        bs.TRIALS,
        TrialLog(tmp_path / "t.jsonl"),
        "test",
        n_boot=n_boot,
    )


def test_period_a_end_to_end(tmp_path: Path) -> None:
    a = _run(tmp_path)
    assert a.buy_and_hold.n_months == 882
    assert a.trials[0].name == bs.PRIMARY.name
    for t in a.trials:
        # the static mix holds the brake's average equity share
        assert t.static.avg_equity == pytest.approx(t.static_share, abs=0.03)
        assert t.brake.avg_equity < 1.0
        assert 0 <= t.deflated_sharpe <= 1
    assert a.bootstrap is not None and 0 <= a.bootstrap[0] <= 1
    assert len(TrialLog(tmp_path / "t.jsonl").latest_trials("A", study=bs.STUDY)) == 5
    assert [c.name for c in a.crashes] == [c[0] for c in bs.CRASHES["A"]]


def test_the_static_mix_never_times(tmp_path: Path) -> None:
    a = _run(tmp_path, n_boot=0)
    t = a.trials[0]
    assert t.static.trades_per_year < t.brake.trades_per_year


def test_study_refuses_data_past_the_period_end(tmp_path: Path) -> None:
    long = market("1926-07-01", "2010-12-31")
    with pytest.raises(ValueError, match="not at the A end"):
        bs.run_period(long, bs.PERIOD_A, bs.TRIALS, TrialLog(tmp_path / "t"), "x")


def test_pass_bar_ties_fail(tmp_path: Path) -> None:
    a = _run(tmp_path, n_boot=20)
    t = a.trials[0]
    tie = bs.TrialResult(t.name, t.spec, t.brake, t.static_share, t.brake)  # static = brake
    c = bs.compare(tie, a.buy_and_hold, 0.5)
    assert not c["c1"] and not c["c2"] and c["c3"] and c["c4"]


# ----- the locked run, through the command line -----


def _french_zip(d: monthly.MonthlyData) -> bytes:
    lines = ["header", ",Mkt-RF,SMB,HML,RF"]
    for ts, r in d.returns["equity"].items():
        rf = float(d.cash.loc[ts])
        lines.append(f"{ts:%Y%m},{(r - rf) * 100:.6f},0,0,{rf * 100:.6f}")
    lines += ["", " Annual Factors: January-December", ",Mkt-RF,SMB,HML,RF", "1927,1,1,1,1"]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("f.csv", "\n".join(lines))
    return buf.getvalue()


@pytest.fixture
def desk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(cli, "BRAKE_DIR", tmp_path / "brake")
    monkeypatch.setattr(cli, "BRAKE_MANIFEST", tmp_path / "brake" / "data_manifest.json")
    monkeypatch.setattr(cli, "TRIAL_LOG", tmp_path / "trials.jsonl")
    monkeypatch.setattr(cli, "_git_commit", lambda: "abc1234")
    us = market("1926-07-01", "2026-09-30", 0)
    dev = market("1990-07-01", "2026-09-30", 1)
    files = {"F-F_Research": _french_zip(us), "Developed": _french_zip(dev)}

    def fetch(url: str) -> bytes:
        return next(v for k, v in files.items() if k in url)

    real = monthly.load_equity_market
    monkeypatch.setattr(
        monthly,
        "load_equity_market",
        lambda end, mk, first, fetch_=fetch: real(end, mk, first, fetch=fetch_),
    )
    monkeypatch.setattr(bs, "BOOTSTRAP_PATHS", 50)
    monkeypatch.setattr(bs, "OVERFIT_UNCERTAINTY", UncertaintyConfig(10, 6, 0))
    return tmp_path


def test_loader_cuts_at_the_end_and_checks_the_start() -> None:
    us = market("1926-07-01", "2026-09-30", 0)
    z = _french_zip(us)
    d = monthly.load_equity_market(
        pd.Timestamp("2000-12-31", tz=UTC), "us", "1926-07", fetch=lambda _u: z
    )
    assert d.returns.index[0] == pd.Timestamp("1926-07-31", tz=UTC)
    assert d.returns.index[-1] == pd.Timestamp("2000-12-31", tz=UTC)
    np.testing.assert_allclose(
        d.returns["equity"].to_numpy(),
        us.returns["equity"].loc[:"2000-12-31"].to_numpy(),
        atol=1e-7,
    )
    with pytest.raises(ValueError, match="does not start"):
        monthly.load_equity_market(
            pd.Timestamp("2000-12-31", tz=UTC), "us", "1920-01", fetch=lambda _u: z
        )


def test_the_study_runs_once_after_the_freeze(desk: Path) -> None:
    assert cli.main(["brake-freeze"]) == 0
    assert cli.main(["brake-run"]) == 0
    out = desk / "brake" / "run"
    res = json.loads((out / "result.json").read_text())
    assert res["holdout_runs"] == 1
    metrics = json.loads((out / "metrics.json").read_text())
    assert set(metrics["pass_bar"]) >= {"passed", "c5_drawdown_cut_vs_buy_and_hold"}
    assert (out / "overfitting.md").exists() and (out / "equity_A.csv").exists()
    manifest = json.loads((desk / "brake" / "data_manifest.json").read_text())
    assert set(manifest) == {"A", "B"}
    with pytest.raises(Exception, match="already been run"):
        cli.main(["brake-run"])


def test_the_run_refuses_changed_rules(desk: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert cli.main(["brake-freeze"]) == 0
    monkeypatch.setattr(bs, "code_hash", lambda: "edited")
    assert cli.main(["brake-run"]) == 2
    assert not (desk / "brake" / "run" / "result.json").exists()
