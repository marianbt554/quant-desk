"""Run a full lab study for one period: variants, benchmarks, statistics and stress tests."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, replace
from typing import Any

import numpy as np
import pandas as pd

from quantdesk.backtest.costs import CostModel
from quantdesk.backtest.engine import Backtester, BacktestResult, EngineConfig
from quantdesk.backtest.tax import GermanPrivateSaleTax
from quantdesk.lab.bootstrap import BootstrapSummary, block_bootstrap
from quantdesk.lab.metrics import Performance, daily_returns, performance
from quantdesk.lab.splits import Period
from quantdesk.lab.stats import annual_to_period_sharpe, deflated_sharpe, probabilistic_sharpe
from quantdesk.lab.stress import CrashWindow, WindowResult, inject_gap, replay
from quantdesk.lab.trial_log import TrialLog, study_key
from quantdesk.risk.volatility import CRYPTO_PERIODS_PER_YEAR
from quantdesk.strategy.trend import BuyAndHold, TrendFollowing, TrendSpec

PASS_MAX_DRAWDOWN = 0.25  # a rule whose worst drawdown exceeds this fails the bar
PASS_MIN_DSR = 0.95


@dataclass
class VariantResult:
    name: str
    spec: dict[str, Any]
    perf: Performance
    after_tax_liquidation_cagr: float
    deflated_sharpe: float = float("nan")
    probabilistic_sharpe: float = float("nan")  # P(true Sharpe > 0), no selection correction
    n_trades: int = 0
    n_stops: int = 0
    fees_paid: float = 0.0
    tax_paid: float = 0.0
    avg_exposure: float = 0.0
    turnover: float = 0.0
    min_cash: float = 0.0


@dataclass
class PassBar:
    positive_after_costs_and_tax: bool
    deflated_sharpe_clearly_positive: bool
    drawdown_within_limit: bool
    beats_benchmark_risk_adjusted: bool

    @property
    def passed(self) -> bool:
        return all(asdict(self).values())


@dataclass(frozen=True)
class RiskMatchedBaseline:
    """A constant weight in a benchmark, rest in cash, scaled to the rule's volatility.

    It answers "did the rule's timing add anything beyond simply holding less?". The
    weight uses the whole period's realised volatility of both series, so it is chosen
    with hindsight, and it is rebalanced daily at no cost. Both choices flatter the
    baseline slightly. Its Sharpe equals the benchmark's (scaling does not change it), so
    the comparison is on return and drawdown at equal risk.
    """

    benchmark: str
    weight: float
    cagr: float
    sharpe: float
    max_drawdown: float
    equity: pd.Series = field(repr=False)


def risk_matched_baseline(
    rule_equity: pd.Series, bench_equity: pd.Series, name: str
) -> RiskMatchedBaseline:
    rule_r = daily_returns(rule_equity)
    bench_r = daily_returns(bench_equity).reindex(rule_r.index).fillna(0.0)
    w = float(rule_r.std(ddof=1) / bench_r.std(ddof=1))
    eq = (1.0 + w * bench_r).cumprod() * float(rule_equity.iloc[0])
    eq = pd.concat([rule_equity.iloc[:1], eq])
    p = performance(eq)
    return RiskMatchedBaseline(name, w, p.cagr, p.sharpe, p.max_drawdown, eq)


@dataclass
class StudyReport:
    period: str
    eval_start: pd.Timestamp
    eval_end: pd.Timestamp
    variants: list[VariantResult]
    benchmarks: list[VariantResult]
    primary: str
    n_trials: int
    pass_bar: PassBar
    beats_btc_eth_mix_risk_adjusted: bool  # reported next to the registered bar, not in it
    baselines: list[RiskMatchedBaseline]
    bootstrap: BootstrapSummary
    crashes: list[WindowResult]
    gap_test: dict[str, Any]
    cost_sensitivity: list[dict[str, float]]
    data_quality: dict[str, str]
    equity: pd.DataFrame = field(repr=False)


def _after_tax_cagr(res: BacktestResult, initial: float) -> float:
    years = (len(res.equity) - 1) / CRYPTO_PERIODS_PER_YEAR
    return float((res.liquidation_value_after_tax / initial) ** (1.0 / years) - 1.0)


def _summarise(
    name: str, spec: dict[str, Any], res: BacktestResult, initial: float
) -> VariantResult:
    return VariantResult(
        name=name,
        spec=spec,
        perf=performance(res.equity),
        after_tax_liquidation_cagr=_after_tax_cagr(res, initial),
        n_trades=res.n_trades,
        n_stops=res.n_stops,
        fees_paid=res.fees_paid,
        tax_paid=res.tax_paid,
        avg_exposure=float(res.exposure.mean()),
        turnover=res.turnover(),
        min_cash=res.min_cash,
    )


def run_study(
    hourly: dict[str, pd.DataFrame],
    period: Period,
    specs: tuple[TrendSpec, ...],
    primary: str,
    crashes: tuple[CrashWindow, ...],
    trial_log: TrialLog,
    code_version: str,
    eval_start: pd.Timestamp | None = None,
    costs: CostModel | None = None,
    tax: GermanPrivateSaleTax | None = None,
    n_boot: int = 2000,
    data_quality: dict[str, str] | None = None,
) -> StudyReport:
    """Run every spec and the benchmarks over `period` and return the full report.

    `hourly` must already be truncated to the period's end by the caller.
    """
    costs = costs or CostModel()
    tax = tax or GermanPrivateSaleTax()
    cfg = EngineConfig(costs=costs, tax=tax)
    first_day = min(df.index[0] for df in hourly.values()).normalize()
    warm = max(s.warmup_days for s in specs)
    start = eval_start or max(period.start, first_day + pd.Timedelta(days=warm))
    end = period.end
    for s, df in hourly.items():
        if df.index[-1] >= end + pd.Timedelta(days=1):
            raise ValueError(f"{s} has bars after the period end: truncate before running")
        if df.index[-1] < end:
            raise ValueError(
                f"{s} data ends {df.index[-1]:%Y-%m-%d %H:%M}, before the period end "
                f"{end:%Y-%m-%d}: the study would silently cover a shorter period"
            )

    def run(
        strategy: Any, config: EngineConfig = cfg, data: dict[str, pd.DataFrame] = hourly
    ) -> BacktestResult:
        return Backtester(strategy, config).run(data, start=start, end=end)

    # benchmarks
    bh_btc = run(BuyAndHold({"BTCUSDT": 1.0}, "buy_and_hold_btc"))
    bh_mix = run(BuyAndHold({"BTCUSDT": 0.5, "ETHUSDT": 0.5}, "buy_and_hold_btc_eth"))
    benchmarks = [
        _summarise(
            "buy_and_hold_btc", {"rule": "BuyAndHold", "BTCUSDT": 1.0}, bh_btc, cfg.initial_capital
        ),
        _summarise(
            "buy_and_hold_btc_eth",
            {"rule": "BuyAndHold", "BTCUSDT": 0.5, "ETHUSDT": 0.5},
            bh_mix,
            cfg.initial_capital,
        ),
    ]

    # variants, every one logged
    results: dict[str, BacktestResult] = {}
    variants: list[VariantResult] = []
    for spec in specs:
        strat = TrendFollowing(spec)
        res = run(strat)
        results[spec.name] = res
        vr = _summarise(spec.name, strat.spec(), res, cfg.initial_capital)
        variants.append(vr)
        full_spec = {
            **strat.spec(),
            "period": period.name,
            "costs": asdict(costs),
            "tax_rate": tax.rate,
        }
        trial_log.append(
            variant=spec.name,
            spec=full_spec,
            period=period.name,
            sharpe_annual=vr.perf.sharpe,
            sharpe_per_period=annual_to_period_sharpe(vr.perf.sharpe, CRYPTO_PERIODS_PER_YEAR),
            n_obs=vr.perf.n_days,
            metrics=vr.perf.as_dict(),
            code_version=code_version,
        )

    # deflated Sharpe uses every distinct development trial ever logged for this study
    # (other studies share the log and the "dev" period name, but not the study key)
    this_study = study_key(TrendFollowing(specs[0]).spec())
    trial_srs = [
        r.sharpe_per_period for r in trial_log.latest_trials("dev", study=this_study).values()
    ]
    for vr in variants:
        sr = annual_to_period_sharpe(vr.perf.sharpe, CRYPTO_PERIODS_PER_YEAR)
        vr.deflated_sharpe = deflated_sharpe(
            sr,
            vr.perf.n_days,
            trial_srs if trial_srs else [vr.perf.sharpe],
            skew=vr.perf.skew,
            kurtosis=vr.perf.kurtosis,
        )
        vr.probabilistic_sharpe = probabilistic_sharpe(
            sr, 0.0, vr.perf.n_days, skew=vr.perf.skew, kurtosis=vr.perf.kurtosis
        )

    prim = next(v for v in variants if v.name == primary)
    bench = benchmarks[0]
    pass_bar = PassBar(
        positive_after_costs_and_tax=prim.after_tax_liquidation_cagr > 0,
        deflated_sharpe_clearly_positive=prim.deflated_sharpe >= PASS_MIN_DSR,
        drawdown_within_limit=prim.perf.max_drawdown <= PASS_MAX_DRAWDOWN,
        beats_benchmark_risk_adjusted=prim.perf.sharpe > bench.perf.sharpe,
    )

    prim_res = results[primary]
    baselines = [
        risk_matched_baseline(prim_res.equity, bh_btc.equity, "buy_and_hold_btc"),
        risk_matched_baseline(prim_res.equity, bh_mix.equity, "buy_and_hold_btc_eth"),
    ]
    boot = block_bootstrap(
        daily_returns(prim_res.equity), daily_returns(bh_btc.equity), n_paths=n_boot
    )
    crash_rows = replay(
        prim_res.equity, bh_btc.equity, crashes, baseline_equity=baselines[0].equity
    )

    # gap test: a 30% gap on both coins on the day the rule was most invested
    prim_spec = next(s for s in specs if s.name == primary)
    # the gap lands the day after the peak, so the last day cannot be the peak day
    exposure = prim_res.exposure.iloc[:-1]
    peak_day = pd.Timestamp(exposure.index[int(np.argmax(exposure.to_numpy()))])
    gap_at = peak_day + pd.Timedelta(days=1, hours=6)
    gapped = {s: inject_gap(df, gap_at, 0.30) for s, df in hourly.items()}
    g = run(TrendFollowing(prim_spec), data=gapped)
    day_before = g.equity.loc[:peak_day].iloc[-1]
    day_after = g.equity.loc[peak_day + pd.Timedelta(days=1)]
    gap_test: dict[str, Any] = {
        "gap_day": f"{peak_day:%Y-%m-%d}",
        "gap": 0.30,
        "exposure_before_gap": float(prim_res.exposure.loc[peak_day]),
        "one_day_loss": float(1 - day_after / day_before),
        "planned_max_loss_if_all_stops_fill": float(
            prim_spec.max_loss_per_trade * len(prim_spec.symbols)
        ),
    }

    # cost and tax sensitivity of the primary (same rule, so not new trials)
    sens = []
    for fee, slip, rate in (
        (0.001, 5.0, tax.rate),
        (costs.fee_rate * 2, costs.slippage_bps * 2, tax.rate),
        (costs.fee_rate, costs.slippage_bps, 0.0),
        (costs.fee_rate, costs.slippage_bps, 0.45),
    ):
        c2 = replace(cfg, costs=CostModel(fee, slip), tax=GermanPrivateSaleTax(rate))
        r2 = run(TrendFollowing(prim_spec), config=c2)
        p2 = performance(r2.equity)
        sens.append(
            {
                "fee_rate": fee,
                "slippage_bps": slip,
                "tax_rate": rate,
                "cagr": p2.cagr,
                "sharpe": p2.sharpe,
                "after_tax_liquidation_cagr": _after_tax_cagr(r2, cfg.initial_capital),
            }
        )

    equity = pd.DataFrame(
        {"buy_and_hold_btc": bh_btc.equity, "buy_and_hold_btc_eth": bh_mix.equity}
        | {k: v.equity for k, v in results.items()}
    )
    return StudyReport(
        period=period.name,
        eval_start=start,
        eval_end=end,
        variants=variants,
        benchmarks=benchmarks,
        primary=primary,
        n_trials=len(trial_srs),
        pass_bar=pass_bar,
        beats_btc_eth_mix_risk_adjusted=prim.perf.sharpe > benchmarks[1].perf.sharpe,
        baselines=baselines,
        bootstrap=boot,
        crashes=crash_rows,
        gap_test=gap_test,
        cost_sensitivity=sens,
        data_quality=data_quality or {},
        equity=equity,
    )
