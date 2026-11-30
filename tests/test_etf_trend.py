"""The ETF trend study: data parsers, the two monthly rules, the month-end simulator with
German fund tax, the study, its overfitting check and its holdout lock. No network."""

from __future__ import annotations

import io
import json
import math
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from quantdesk import cli
from quantdesk.backtest.costs import ZERO_COST, CostModel
from quantdesk.backtest.monthly import NO_FUND_TAX, GermanFundTax, simulate
from quantdesk.data import monthly
from quantdesk.lab import etf_report, etf_study
from quantdesk.lab.splits import HoldoutLockError, Period
from quantdesk.lab.trial_log import TrialLog
from quantdesk.strategy.monthly_trend import (
    MonthlyTrendSpec,
    portfolio_weights,
    signal,
    total_return_level,
)

UTC = "UTC"


def month_ends(start: str, end: str) -> pd.DatetimeIndex:
    return pd.date_range(start, end, freq="ME", tz=UTC)


def synthetic(
    end: str = "2022-12", seed: int = 0, gold_start: str = "2000-09"
) -> monthly.MonthlyData:
    """Monthly returns shaped like the real study's: equities from 1990-07, gold later."""
    idx = month_ends("1990-07-01", str(pd.Period(end, "M").end_time.date()))
    rng = np.random.default_rng(seed)
    regime = np.where(np.sin(np.arange(len(idx)) / 9.0) > 0, 0.012, -0.006)
    common = rng.normal(0, 0.035, len(idx))
    rets = pd.DataFrame(
        {
            "us_equity": regime + common + rng.normal(0, 0.01, len(idx)),
            "europe_equity": regime + common + rng.normal(0, 0.02, len(idx)),
            "world_equity": regime + common + rng.normal(0, 0.008, len(idx)),
            "gold": rng.normal(0.006, 0.045, len(idx)),
        },
        index=idx,
    )
    rets.loc[rets.index < pd.Timestamp(f"{gold_start}-01", tz=UTC), "gold"] = np.nan
    cash = pd.Series(0.002, index=idx)
    return monthly.MonthlyData(rets, cash, {c: "synthetic" for c in [*rets.columns, "cash"]})


# ----- data -----

FRENCH_CSV = """This file was created using the 202609 CRSP database.
The 1-month TBill rate data until 202405 are from Ibbotson Associates.

,Mkt-RF,SMB,HML,RF
199912,   7.72,   7.03,  -8.89,   0.44
200001,  -4.74,   4.43,  -1.85,   0.41
200002,   2.45,  18.38,  -9.59,   0.43

 Annual Factors: January-December
,Mkt-RF,SMB,HML,RF
2000,  -17.60,  -3.02,  44.54,   5.89

Copyright 2026 Eugene F. Fama and Kenneth R. French
"""


def french_zip(text: str = FRENCH_CSV) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("F-F_Research_Data_Factors.csv", text)
    return buf.getvalue()


def test_french_parser_reads_only_the_monthly_table() -> None:
    t = monthly.french_market(french_zip())
    assert list(t.index.strftime("%Y-%m-%d")) == ["1999-12-31", "2000-01-31", "2000-02-29"]
    assert t.loc["2000-01-31", "market"] == pytest.approx((-4.74 + 0.41) / 100)
    assert t.loc["2000-02-29", "rf"] == pytest.approx(0.0043)


def test_french_parser_rejects_missing_months() -> None:
    bad = FRENCH_CSV.replace("   2.45,", " -99.99,")
    with pytest.raises(ValueError, match="missing"):
        monthly.french_market(french_zip(bad))


def yahoo_json(dates: list[str], closes: list[float | None]) -> bytes:
    ts = [int(pd.Timestamp(d, tz="America/New_York").timestamp()) for d in dates]
    return json.dumps(
        {
            "chart": {
                "result": [
                    {
                        "meta": {"gmtoffset": -18000},
                        "timestamp": ts,
                        "indicators": {"quote": [{"close": closes}]},
                    }
                ],
                "error": None,
            }
        }
    ).encode()


def test_yahoo_month_end_returns_use_the_last_close_of_each_month() -> None:
    daily = monthly.parse_yahoo_daily_close(
        yahoo_json(
            ["2000-08-30", "2000-08-31", "2000-09-15", "2000-09-29", "2000-10-02", "2000-10-31"],
            [270.0, 275.0, 999.0, 270.0, None, 297.0],
        )
    )
    r = monthly.month_end_returns(daily)
    assert list(r.index.strftime("%Y-%m-%d")) == ["2000-09-30", "2000-10-31"]
    assert r.iloc[0] == pytest.approx(270 / 275 - 1)
    assert r.iloc[1] == pytest.approx(297 / 270 - 1)


def test_load_cuts_every_series_at_the_end_and_checks_coverage() -> None:
    idx_text = ",Mkt-RF,SMB,HML,RF\n" + "\n".join(
        f"{d:%Y%m},   1.00,   0.00,   0.00,   0.10" for d in month_ends("1999-01", "2023-03-31")
    )
    z = french_zip("header\n\n" + idx_text + "\n\n Annual Factors\n")
    days = pd.bdate_range("2000-08-30", "2023-03-31")
    y = yahoo_json([f"{d:%Y-%m-%d}" for d in days], [300.0 + i for i in range(len(days))])
    requested: list[str] = []

    def fetch(url: str) -> bytes:
        requested.append(url)
        return y if "yahoo" in url else z

    d = monthly.load(pd.Timestamp("2022-12-15", tz=UTC), first="1999-01", fetch=fetch)
    assert d.returns.index.max() == pd.Timestamp("2022-12-31", tz=UTC)
    assert d.cash.index.max() == pd.Timestamp("2022-12-31", tz=UTC)
    assert d.returns["gold"].first_valid_index() == pd.Timestamp("2000-09-30", tz=UTC)
    yahoo_url = next(u for u in requested if "yahoo" in u)
    assert f"period2={int(pd.Timestamp('2023-01-01', tz=UTC).timestamp())}" in yahoo_url
    with pytest.raises(ValueError, match="end before"):
        monthly.load(pd.Timestamp("2023-06-30", tz=UTC), first="1999-01", fetch=fetch)


def test_manifest_catches_a_revised_history(tmp_path: Path) -> None:
    path = tmp_path / "m.json"
    d = synthetic()
    monthly.verify(d, path, "dev")
    monthly.verify(d, path, "dev")  # unchanged: fine
    revised = d.returns.copy()
    revised.iloc[100, 0] += 1e-6
    d2 = monthly.MonthlyData(revised, d.cash, d.sources)
    with pytest.raises(monthly.DataRevisionError, match="us_equity"):
        monthly.verify(d2, path, "dev")
    monthly.verify(d2, path, "dev", accept_revision=True)
    assert json.loads(path.read_text())["dev"]["us_equity"] == d2.hashes()["us_equity"]


# ----- rules -----


def test_sma_rule_by_hand() -> None:
    idx = month_ends("2000-01", "2000-06-30")
    r = pd.Series([0.10, -0.05, 0.02, -0.20, 0.30, 0.01], index=idx)
    spec = MonthlyTrendSpec("t", "sma", 3)
    s = signal(r, pd.Series(0.0, index=idx), spec)
    level = total_return_level(r).iloc[1:]
    lv = total_return_level(r)
    for i, ts in enumerate(idx):
        window = lv.iloc[i - 1 : i + 2] if i >= 1 else None
        if i < spec.warmup_months - 1:
            assert math.isnan(s[ts])
        else:
            assert window is not None
            assert s[ts] == float(level[ts] > window.mean())


def test_tsmom_rule_compares_with_cash() -> None:
    idx = month_ends("2000-01", "2000-12-31")
    r = pd.Series(0.003, index=idx)  # earns 0.3% a month
    low_cash = pd.Series(0.001, index=idx)
    high_cash = pd.Series(0.005, index=idx)
    spec = MonthlyTrendSpec("t", "tsmom", 3)
    on = signal(r, low_cash, spec)
    off = signal(r, high_cash, spec)
    assert on.isna().sum() == spec.warmup_months - 1 == 2
    assert (on.dropna() == 1.0).all() and (off.dropna() == 0.0).all()


@pytest.mark.parametrize("spec", etf_study.VARIANTS)
def test_signals_are_causal(spec: MonthlyTrendSpec) -> None:
    d = synthetic(seed=3)
    r = d.returns["us_equity"]
    full = signal(r, d.cash, spec)
    for cut in (40, 120, 250):
        part = signal(r.iloc[:cut], d.cash, spec)
        pd.testing.assert_series_equal(part, full.iloc[:cut])


def test_portfolio_weights_are_equal_sleeves() -> None:
    idx = month_ends("2000-01", "2000-02-29")
    sig = pd.DataFrame({"a": [1.0, 0.0], "b": [1.0, np.nan], "c": [0.0, 1.0], "d": 1.0}, idx)
    w = portfolio_weights(sig)
    assert w.iloc[0].tolist() == [0.25, 0.25, 0.0, 0.25]
    assert w.iloc[1].tolist() == [0.0, 0.0, 0.25, 0.25]


# ----- simulator -----


def _one_asset(rets: list[float], cash: float = 0.0) -> tuple[pd.DataFrame, pd.Series]:
    idx = month_ends("2000-12", f"{2000 + len(rets) // 12 + 1}-12-31")[: len(rets) + 1]
    r = pd.DataFrame({"x": [0.0, *rets]}, index=idx)
    return r, pd.Series(cash, index=idx)


def test_all_cash_earns_the_cash_rate_less_tax_on_interest() -> None:
    r, c = _one_asset([0.05] * 24, cash=0.01)
    w = pd.DataFrame({"x": 0.0}, index=r.index)
    untaxed = simulate(r, c, w, {"x": "equity"}, ZERO_COST, NO_FUND_TAX)
    assert untaxed.equity.iloc[-1] == pytest.approx(10_000 * 1.01**24)
    taxed = simulate(r, c, w, {"x": "equity"}, ZERO_COST, GermanFundTax())
    year1_interest = 10_000 * (1.01**12 - 1)
    assert taxed.tax_paid > 0
    assert taxed.equity.iloc[12] == pytest.approx(10_000 + year1_interest * (1 - 0.26375))


def test_buy_and_hold_tracks_the_index_and_pays_tax_only_at_liquidation() -> None:
    r, c = _one_asset([0.02] * 24)
    w = pd.DataFrame({"x": 1.0}, index=r.index)
    res = simulate(r, c, w, {"x": "equity"}, ZERO_COST, GermanFundTax())
    assert res.equity.iloc[-1] == pytest.approx(10_000 * 1.02**24)
    assert res.tax_paid == 0.0 and res.n_trades == 1
    gain = 10_000 * (1.02**24 - 1)
    expected = 10_000 * 1.02**24 - gain * 0.7 * 0.26375
    assert res.liquidation_value_after_tax == pytest.approx(expected)


def test_round_trip_costs_and_realised_gain_tax() -> None:
    # buy at the start, sell after six months (+10% in total), hold cash to year-end
    r, c = _one_asset([0.0, 0.0, 0.0, 0.0, 0.0, 0.10, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0])
    w = pd.DataFrame({"x": [1.0] * 6 + [0.0] * 7}, index=r.index)
    costs = CostModel(fee_rate=0.001, slippage_bps=10.0)
    res = simulate(r, c, w, {"x": "commodity"}, costs, GermanFundTax())
    spend = 10_000 / 1.001
    units = spend / 1.001
    buy_cost = spend * 1.001
    proceeds = units * 1.1 * 0.999
    sell_net = proceeds * (1 - 0.001)
    gain = sell_net - buy_cost
    assert res.n_trades == 2
    assert res.tax_paid == pytest.approx(gain * 0.26375)
    assert res.equity.iloc[-1] == pytest.approx(10_000 - buy_cost + sell_net - gain * 0.26375)


def test_a_sale_on_31_december_is_taxed_in_that_year() -> None:
    # bought at the end of 2000, up 10% by 31 December 2001 and sold at that close
    rets = [0.0] * 11 + [0.10] + [0.0] * 12
    r, c = _one_asset(rets)
    w = pd.DataFrame({"x": [1.0] * 12 + [0.0] * 13}, index=r.index)
    res = simulate(r, c, w, {"x": "commodity"}, ZERO_COST, GermanFundTax())
    assert r.index[12].month == 12
    tax = 1_000 * 0.26375
    assert res.tax_paid == pytest.approx(tax)
    assert res.equity.iloc[12] == pytest.approx(11_000 - tax)
    assert res.equity.iloc[-1] == pytest.approx(11_000 - tax)
    assert res.liquidation_value_after_tax == pytest.approx(11_000 - tax)


def test_an_unpaid_tax_bill_is_covered_in_january_whatever_the_band() -> None:
    # bought at the end of 2000; up 50% by June 2001, half sold then (a taxable gain) and
    # bought back in July, so on 31 December the tax bill leaves cash below zero
    rets = [0.0] * 5 + [0.50] + [0.0] * 12
    r, c = _one_asset(rets)
    w = pd.DataFrame({"x": [1.0] * 6 + [0.5] + [1.0] * 12}, index=r.index)
    res = simulate(r, c, w, {"x": "equity"}, ZERO_COST, GermanFundTax(), rebalance_band=0.05)
    dec, jan = r.index[12], r.index[13]
    assert (dec.month, jan.month) == (12, 1)
    tax = 2_500 * 0.7 * 0.26375  # well inside the 5-point band
    assert res.tax_paid == pytest.approx(tax)
    # the held weight after the December payment shows the shortfall ...
    assert res.weights.loc[dec, "x"] == pytest.approx(15_000 / (15_000 - tax))
    # ... and January sells to cover it, so the portfolio never borrows for long
    assert res.weights.loc[jan, "x"] == pytest.approx(1.0)
    assert (res.weights["x"].iloc[13:-1] <= 1.0 + 1e-9).all()


def test_never_rebalanced_benchmark_lets_weights_drift() -> None:
    d = synthetic(seed=3)
    rets, cash = d.returns[list(etf_study.ASSETS)], d.cash
    dates = rets.index[rets.index >= pd.Timestamp("2001-08-31", tz=UTC)]
    w = pd.DataFrame(0.25, index=dates, columns=list(etf_study.ASSETS))
    classes = {a: "equity" if a != "gold" else "commodity" for a in etf_study.ASSETS}
    held = simulate(rets, cash, w, classes, rebalance_band=1.0)
    monthly = simulate(rets, cash, w, classes)
    assert held.n_trades == 4
    assert held.tax_paid < 0.05 * monthly.tax_paid
    assert held.weights.iloc[-2].max() - held.weights.iloc[-2].min() > 0.01


def test_losses_carry_forward_into_next_year() -> None:
    t = GermanFundTax()
    assert t.tax_for_year(-500.0, 0.0) == (0.0, 500.0)
    due, carry = t.tax_for_year(800.0, 500.0)
    assert due == pytest.approx(300 * 0.26375) and carry == 0.0


def test_future_returns_do_not_change_past_equity() -> None:
    d = synthetic(seed=5)
    rets, cash = d.returns[list(etf_study.ASSETS)], d.cash
    spec = etf_study.PRIMARIES[0]
    dates = rets.index[rets.index >= pd.Timestamp("2001-08-31", tz=UTC)]
    from quantdesk.strategy.monthly_trend import signals

    def run(rr: pd.DataFrame) -> pd.Series:
        w = portfolio_weights(signals(rr, cash, spec).reindex(dates).fillna(0.0))
        cls = {a: monthly.ASSET_CLASS[a] for a in etf_study.ASSETS}
        return simulate(rr, cash, w, cls, tax=NO_FUND_TAX).equity

    base = run(rets)
    bumped = rets.copy()
    cut = pd.Timestamp("2015-06-30", tz=UTC)
    bumped.loc[bumped.index > cut] *= -3.0
    pd.testing.assert_series_equal(run(bumped).loc[:cut], base.loc[:cut])


# ----- study -----


def _study(tmp_path: Path, data: monthly.MonthlyData | None = None) -> etf_study.StudyReport:
    d = (data or synthetic()).truncated(etf_study.DEV.end)
    return etf_study.run_study(
        d,
        etf_study.DEV,
        etf_study.VARIANTS,
        tuple(p.name for p in etf_study.PRIMARIES),
        TrialLog(tmp_path / "trials.jsonl"),
        "test",
        crashes=etf_study.CRASHES,
        n_boot=50,
    )


def test_study_end_to_end(tmp_path: Path) -> None:
    rep = _study(tmp_path)
    assert rep.n_trials == 8 and len(rep.variants) == 8
    assert rep.benchmark.perf.n_months == 256  # 2001-09 to 2022-12
    assert rep.start == pd.Timestamp("2001-09-30", tz=UTC)
    log = TrialLog(tmp_path / "trials.jsonl")
    specs = [r.spec for r in log.records()]
    assert all(s["study"] == etf_study.STUDY and s["rule_code_hash"] for s in specs)
    for v in rep.variants:
        assert 0 <= v.deflated_sharpe <= v.probabilistic_sharpe <= 1
        assert 0 < v.avg_exposure < 1
    for p in rep.primaries:
        assert p.bootstrap is not None and len(p.crashes) == len(etf_study.CRASHES)
        assert 0 < p.risk_matched.weight < 2
    etf_report.write(rep, tmp_path / "out")
    md = (tmp_path / "out" / "report.md").read_text()
    assert "`sma_10m`:" in md and "`tsmom_12m`:" in md and "Each sleeve" in md
    json.loads((tmp_path / "out" / "metrics.json").read_text())


def test_study_refuses_data_past_the_period_end(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="truncate"):
        etf_study.run_study(
            synthetic(end="2023-06"),
            etf_study.DEV,
            etf_study.PRIMARIES,
            ("sma_10m",),
            TrialLog(tmp_path / "t.jsonl"),
            "test",
        )


def test_study_needs_gold_history_for_the_longest_lookback(tmp_path: Path) -> None:
    late = synthetic(gold_start="2000-10")  # one month too late for the 12-month rule
    with pytest.raises(ValueError, match="too little history"):
        _study(tmp_path, late)


def test_trial_spec_changes_when_the_rule_code_changes(monkeypatch: pytest.MonkeyPatch) -> None:
    from quantdesk.backtest.monthly import ETF_COSTS
    from quantdesk.lab.trial_log import spec_hash

    s = etf_study.PRIMARIES[0]
    a = spec_hash(etf_study.trial_spec(s, "dev", ETF_COSTS, GermanFundTax()))
    monkeypatch.setattr(etf_study, "code_hash", lambda: "something-else")
    b = spec_hash(etf_study.trial_spec(s, "dev", ETF_COSTS, GermanFundTax()))
    assert a != b


def test_other_studies_do_not_enter_the_deflated_sharpe(tmp_path: Path) -> None:
    log = TrialLog(tmp_path / "trials.jsonl")
    log.append("crypto", {"symbols": ["BTCUSDT"]}, "dev", 3.0, 0.2, 1000, {}, "x")
    rep = _study(tmp_path)
    assert rep.n_trials == 8


# ----- overfitting check and holdout, through the command line -----


@pytest.fixture
def desk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(cli, "ETF_DIR", tmp_path / "etf")
    monkeypatch.setattr(cli, "ETF_MANIFEST", tmp_path / "etf" / "data_manifest.json")
    monkeypatch.setattr(cli, "TRIAL_LOG", tmp_path / "trials.jsonl")
    full = synthetic(end="2026-09", seed=9)
    monkeypatch.setattr(monthly, "load", lambda end, **_: full.truncated(end))
    return tmp_path


def test_overfit_check_covers_every_trial(desk: Path) -> None:
    assert cli.main(["etf-dev"]) == 0
    assert cli.main(["etf-overfit"]) == 0
    out = json.loads((desk / "etf" / "dev" / "overfitting.json").read_text())
    assert len(out["variants"]) == 8
    assert out["cpcv"]["embargo"] == 1 and out["pbo"]["n_splits"] == 16
    assert "months" in (desk / "etf" / "dev" / "overfitting.md").read_text()


def test_holdout_runs_once_with_the_frozen_rules(desk: Path) -> None:
    assert cli.main(["etf-dev"]) == 0
    with pytest.raises(HoldoutLockError):
        cli.main(["etf-holdout"])  # nothing frozen yet
    assert cli.main(["etf-freeze"]) == 0
    assert cli.main(["etf-holdout"]) == 0
    res = json.loads((desk / "etf" / "holdout" / "result.json").read_text())
    assert res["holdout_runs"] == 1 and res["runs"][0]["dev_history_revised"] == []
    metrics = json.loads((desk / "etf" / "holdout" / "metrics.json").read_text())
    assert metrics["start"] == "2023-01" and metrics["end"] == "2026-09"
    assert metrics["benchmark"]["perf"]["n_months"] == 45
    with pytest.raises(HoldoutLockError, match="already been run"):
        cli.main(["etf-holdout"])


def test_holdout_refuses_a_changed_rule(desk: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert cli.main(["etf-dev"]) == 0
    assert cli.main(["etf-freeze"]) == 0
    monkeypatch.setattr(etf_study, "code_hash", lambda: "edited")
    assert cli.main(["etf-holdout"]) == 2
    assert not (desk / "etf" / "holdout" / "result.json").exists()


def test_holdout_period_is_after_development() -> None:
    assert etf_study.HOLDOUT.start > etf_study.DEV.end
    assert isinstance(etf_study.DEV, Period)
