"""The ETF trend study: two published monthly rules on four ETF sleeves.

Everything fixed in advance lives here and in `research/etf_trend/PREREGISTRATION.md`,
committed before the first run: periods, the eight trials, the two primary rules, the
pass bar, costs and tax, and the overfitting-check settings. `run_study` runs one
period and returns everything the report needs; it never decides anything from a result.

Units: one observation is one month, so every annualisation here uses 12 periods a
year, and every Sharpe ratio is computed on returns in excess of the T-bill. The cash
earns interest in this study, unlike the crypto study, so a rule that sits in cash is
not credited with a better Sharpe ratio just for holding it.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from typing import Any

import numpy as np
import pandas as pd
from scipy import stats

from quantdesk.backtest.costs import CostModel
from quantdesk.backtest.monthly import (
    ETF_COSTS,
    NO_FUND_TAX,
    GermanFundTax,
    MonthlyResult,
    simulate,
)
from quantdesk.data.monthly import ASSET_CLASS, MonthlyData
from quantdesk.lab.bootstrap import BootstrapSummary, block_bootstrap
from quantdesk.lab.overfitting import OverfitConfig, UncertaintyConfig
from quantdesk.lab.splits import Period, rule_code_hash
from quantdesk.lab.stats import annual_to_period_sharpe, deflated_sharpe, probabilistic_sharpe
from quantdesk.lab.stress import CrashWindow, WindowResult, replay
from quantdesk.lab.trial_log import TrialLog
from quantdesk.risk.drawdown import max_drawdown, worst_drawdown
from quantdesk.strategy.monthly_trend import MonthlyTrendSpec, portfolio_weights, signals

STUDY = "etf_trend_v1"
MONTHS_PER_YEAR = 12
ASSETS: tuple[str, ...] = ("us_equity", "europe_equity", "world_equity", "gold")
RULE_MODULES: tuple[str, ...] = ("quantdesk.strategy.monthly_trend",)

# Period.start is the first month whose return is scored; the simulation starts at the
# month-end before it.
DEV = Period("dev", pd.Timestamp("2001-09-30", tz="UTC"), pd.Timestamp("2022-12-31", tz="UTC"))
HOLDOUT = Period(
    "holdout", pd.Timestamp("2023-01-31", tz="UTC"), pd.Timestamp("2026-09-30", tz="UTC")
)

PRIMARIES: tuple[MonthlyTrendSpec, ...] = (
    MonthlyTrendSpec("sma_10m", "sma", 10),
    MonthlyTrendSpec("tsmom_12m", "tsmom", 12),
)
VARIANTS: tuple[MonthlyTrendSpec, ...] = (
    PRIMARIES[0],
    MonthlyTrendSpec("sma_6m", "sma", 6),
    MonthlyTrendSpec("sma_8m", "sma", 8),
    MonthlyTrendSpec("sma_12m", "sma", 12),
    PRIMARIES[1],
    MonthlyTrendSpec("tsmom_3m", "tsmom", 3),
    MonthlyTrendSpec("tsmom_6m", "tsmom", 6),
    MonthlyTrendSpec("tsmom_9m", "tsmom", 9),
)

PASS_MIN_DSR = 0.95
SENSITIVITY_COSTS = CostModel(fee_rate=0.0025, slippage_bps=25.0)

OVERFIT = OverfitConfig(
    pbo_splits=16, cpcv_groups=10, cpcv_test_groups=2, purge_days=0, embargo_days=1
)
OVERFIT_UNCERTAINTY = UncertaintyConfig(bootstrap_paths=200, mean_block_days=6, seed=0)
BOOTSTRAP_PATHS = 2000
BOOTSTRAP_MEAN_BLOCK = 6.0

CRASHES: tuple[CrashWindow, ...] = (
    CrashWindow(
        "2001-02 bear market",
        pd.Timestamp("2001-08-31", tz="UTC"),
        pd.Timestamp("2003-03-31", tz="UTC"),
    ),
    CrashWindow(
        "Financial crisis",
        pd.Timestamp("2007-10-31", tz="UTC"),
        pd.Timestamp("2009-02-28", tz="UTC"),
    ),
    CrashWindow(
        "Euro crisis", pd.Timestamp("2011-04-30", tz="UTC"), pd.Timestamp("2011-09-30", tz="UTC")
    ),
    CrashWindow(
        "Late-2018 sell-off",
        pd.Timestamp("2018-09-30", tz="UTC"),
        pd.Timestamp("2018-12-31", tz="UTC"),
    ),
    CrashWindow(
        "COVID crash", pd.Timestamp("2020-01-31", tz="UTC"), pd.Timestamp("2020-03-31", tz="UTC")
    ),
    CrashWindow(
        "2022 rate shock",
        pd.Timestamp("2021-12-31", tz="UTC"),
        pd.Timestamp("2022-09-30", tz="UTC"),
    ),
)


def code_hash() -> str:
    return rule_code_hash(RULE_MODULES)


def trial_spec(
    spec: MonthlyTrendSpec, period: str, costs: CostModel, tax: GermanFundTax
) -> dict[str, Any]:
    """What identifies a trial: the rule, the universe, the frictions and the rule's
    code. The study name keeps it apart from other studies in the shared trial log."""
    return {
        "study": STUDY,
        **spec.spec(),
        "assets": list(ASSETS),
        "period": period,
        "costs": asdict(costs),
        "tax": asdict(tax),
        "rule_code_hash": code_hash(),
    }


@dataclass(frozen=True)
class MonthlyPerformance:
    cagr: float
    excess_cagr: float  # CAGR of the strategy minus CAGR of T-bills
    ann_vol: float
    sharpe: float  # monthly excess returns, annualised
    sortino: float
    max_drawdown: float
    worst_month: float
    worst_12m: float
    skew: float
    kurtosis: float  # Pearson (normal = 3), of excess returns
    n_months: int

    def as_dict(self) -> dict[str, float | int]:
        return asdict(self)


def excess_returns(equity: pd.Series, cash: pd.Series) -> pd.Series:
    r = equity.pct_change().dropna()
    return r - cash.reindex(r.index)


def monthly_performance(equity: pd.Series, cash: pd.Series) -> MonthlyPerformance:
    r = equity.pct_change().dropna()
    if len(r) < 12:
        raise ValueError("need at least 12 monthly returns")
    ex = r - cash.reindex(r.index)
    if ex.isna().any():
        raise ValueError("cash does not cover every month")
    years = len(r) / MONTHS_PER_YEAR
    cagr = float((equity.iloc[-1] / equity.iloc[0]) ** (1 / years) - 1)
    cash_cagr = float(np.prod(1 + cash.reindex(r.index).to_numpy()) ** (1 / years) - 1)
    sd = float(ex.std(ddof=1))
    downside = math.sqrt(float(np.mean(np.minimum(ex.to_numpy(), 0.0) ** 2)))
    root = math.sqrt(MONTHS_PER_YEAR)
    yearly = (equity / equity.shift(12) - 1).dropna()
    return MonthlyPerformance(
        cagr=cagr,
        excess_cagr=cagr - cash_cagr,
        ann_vol=float(r.std(ddof=1)) * root,
        sharpe=float(ex.mean()) / sd * root if sd > 0 else 0.0,
        sortino=float(ex.mean()) / downside * root if downside > 0 else 0.0,
        max_drawdown=max_drawdown(equity),
        worst_month=float(r.min()),
        worst_12m=float(yearly.min()) if len(yearly) else float("nan"),
        skew=float(stats.skew(ex.to_numpy(), bias=False)),
        kurtosis=float(stats.kurtosis(ex.to_numpy(), fisher=False, bias=False)),
        n_months=len(r),
    )


def after_tax_cagr(res: MonthlyResult, initial: float) -> float:
    years = (len(res.equity) - 1) / MONTHS_PER_YEAR
    return float((res.liquidation_value_after_tax / initial) ** (1 / years) - 1)


@dataclass
class VariantResult:
    name: str
    spec: dict[str, Any]
    perf: MonthlyPerformance
    after_tax_liquidation_cagr: float
    deflated_sharpe: float = float("nan")
    probabilistic_sharpe: float = float("nan")
    n_trades: int = 0
    trades_per_year: float = 0.0
    fees_paid: float = 0.0
    tax_paid: float = 0.0
    avg_exposure: float = 0.0
    turnover_per_year: float = 0.0
    switches_per_year: float = 0.0  # sleeve signal changes (in to cash or back) per year


@dataclass
class PassBar:
    beats_cash_after_costs_and_tax: bool
    sharpe_above_buy_and_hold: bool
    drawdown_below_buy_and_hold: bool
    timing_beats_risk_matched: bool
    deflated_sharpe_at_least_095: bool

    @property
    def passed(self) -> bool:
        return all(asdict(self).values())


@dataclass(frozen=True)
class RiskMatched:
    weight: float  # in the benchmark; the rest in T-bills (above 1 means borrowing)
    cagr: float
    sharpe: float
    max_drawdown: float
    equity: pd.Series = field(repr=False)


def risk_matched(rule: pd.Series, bench: pd.Series, cash: pd.Series) -> RiskMatched:
    """The benchmark scaled to the rule's volatility, the rest in T-bills, rebalanced
    monthly at no cost. The weight is set with hindsight from the whole period, which
    flatters this baseline slightly. The two parts are treated differently: the
    benchmark part carries its own costs and tax, the T-bill part and the rebalancing
    between them carry none, a small bias against the rule."""
    rr = rule.pct_change().dropna()
    br = bench.pct_change().dropna().reindex(rr.index)
    w = float(rr.std(ddof=1) / br.std(ddof=1))
    c = cash.reindex(rr.index)
    eq = pd.concat([rule.iloc[:1], float(rule.iloc[0]) * (1 + w * br + (1 - w) * c).cumprod()])
    p = monthly_performance(eq, cash)
    return RiskMatched(w, p.cagr, p.sharpe, p.max_drawdown, eq)


@dataclass
class SleeveRow:
    asset: str
    rule: str
    cagr: float
    bh_cagr: float
    sharpe: float
    bh_sharpe: float
    max_drawdown: float
    bh_max_drawdown: float
    avg_exposure: float


@dataclass
class PrimaryReport:
    name: str
    pass_bar: PassBar
    risk_matched: RiskMatched
    bootstrap: BootstrapSummary | None
    crashes: list[WindowResult]
    worst_episode: dict[str, Any]
    sensitivity: list[dict[str, Any]]


@dataclass
class StudyReport:
    period: str
    start: pd.Timestamp  # first scored month-end
    end: pd.Timestamp
    variants: list[VariantResult]
    benchmark: VariantResult  # equal weight, rebalanced monthly (the pre-registered one)
    held_benchmark: VariantResult  # equal weight at the start, never rebalanced
    cash_after_tax_cagr: float
    cash_cagr: float
    primaries: list[PrimaryReport]
    sleeves: list[SleeveRow]
    n_trials: int
    code_hash: str
    data_hashes: dict[str, str]
    sources: dict[str, str]
    equity: pd.DataFrame = field(repr=False)
    cash: pd.Series = field(repr=False)


def _check_period(data: MonthlyData, period: Period) -> None:
    last = data.returns.index.max()
    if last > period.end:
        raise ValueError(
            f"data runs to {last:%Y-%m}, past the {period.name} end {period.end:%Y-%m}: "
            "truncate before running"
        )
    if last < period.end:
        raise ValueError(f"data ends {last:%Y-%m}, before the {period.name} end")


def _summarise(
    name: str,
    spec: dict[str, Any],
    res: MonthlyResult,
    cash: pd.Series,
    initial: float,
    switches_per_year: float = 0.0,
) -> VariantResult:
    years = (len(res.equity) - 1) / MONTHS_PER_YEAR
    return VariantResult(
        name=name,
        spec=spec,
        perf=monthly_performance(res.equity, cash),
        after_tax_liquidation_cagr=after_tax_cagr(res, initial),
        n_trades=res.n_trades,
        trades_per_year=res.n_trades / years,
        fees_paid=res.fees_paid,
        tax_paid=res.tax_paid,
        avg_exposure=res.avg_exposure(),
        turnover_per_year=res.turnover_per_year(),
        switches_per_year=switches_per_year,
    )


def run_study(
    data: MonthlyData,
    period: Period,
    specs: tuple[MonthlyTrendSpec, ...],
    primaries: tuple[str, ...],
    trial_log: TrialLog,
    code_version: str,
    costs: CostModel = ETF_COSTS,
    tax: GermanFundTax | None = None,
    initial: float = 10_000.0,
    crashes: tuple[CrashWindow, ...] = (),
    n_boot: int = BOOTSTRAP_PATHS,
) -> StudyReport:
    """Run every spec and the benchmark over `period`; log every spec as a trial.

    `data` must already be cut at the period's end (`MonthlyData.truncated`); signals
    may use any earlier history to warm up, but only months from `period.start` are
    scored.
    """
    tax = tax or GermanFundTax()
    _check_period(data, period)
    rets = data.returns[list(ASSETS)]
    cash = data.cash
    sim_start = period.start - pd.offsets.MonthEnd(1)
    dates = rets.index[(rets.index >= sim_start) & (rets.index <= period.end)]
    if len(dates) == 0 or dates[0] != sim_start:
        raise ValueError(f"no data at the simulation start {sim_start:%Y-%m}")
    classes = {a: ASSET_CLASS[a] for a in ASSETS}

    def sim(w: pd.DataFrame, c: CostModel = costs, t: GermanFundTax = tax) -> MonthlyResult:
        return simulate(rets, cash, w, classes, costs=c, tax=t, initial_capital=initial)

    def weights_for(spec: MonthlyTrendSpec) -> tuple[pd.DataFrame, float]:
        sig = signals(rets, cash, spec).reindex(dates)
        if sig.iloc[:-1].isna().to_numpy().any():
            raise ValueError(f"{spec.name} has no signal at {sim_start:%Y-%m}: too little history")
        switches = float(sig.diff().abs().sum().sum()) / ((len(dates) - 1) / MONTHS_PER_YEAR)
        return portfolio_weights(sig.fillna(0.0)), switches

    # The pre-registered benchmark: equal weight, rebalanced to 25% each every month.
    # Each top-up sells winners and realises taxable gains, so it pays tax every year
    # that a real buy-and-hold investor would defer until the final sale.
    bench_w = pd.DataFrame(1.0 / len(ASSETS), index=dates, columns=list(ASSETS))
    bench_res = sim(bench_w)
    benchmark = _summarise(
        "buy_and_hold", {"rule": "buy_and_hold", "assets": list(ASSETS)}, bench_res, cash, initial
    )
    # Added after the first run (review of PR 6), reported beside the pass bar but not
    # part of it: bought at 25% each once and never rebalanced, so the weights drift.
    held_res = simulate(
        rets,
        cash,
        bench_w,
        classes,
        costs=costs,
        tax=tax,
        initial_capital=initial,
        rebalance_band=1.0,
    )
    held_benchmark = _summarise(
        "buy_and_hold_never_rebalanced",
        {"rule": "buy_and_hold", "rebalance": "never", "assets": list(ASSETS)},
        held_res,
        cash,
        initial,
    )

    results: dict[str, MonthlyResult] = {}
    weights: dict[str, pd.DataFrame] = {}
    variants: list[VariantResult] = []
    for spec in specs:
        w, sw = weights_for(spec)
        res = sim(w)
        results[spec.name], weights[spec.name] = res, w
        ts = trial_spec(spec, period.name, costs, tax)
        vr = _summarise(spec.name, ts, res, cash, initial, sw)
        variants.append(vr)
        trial_log.append(
            variant=spec.name,
            spec=ts,
            period=period.name,
            sharpe_annual=vr.perf.sharpe,
            sharpe_per_period=annual_to_period_sharpe(vr.perf.sharpe, MONTHS_PER_YEAR),
            n_obs=vr.perf.n_months,
            metrics=vr.perf.as_dict(),
            code_version=code_version,
        )

    # every distinct development trial of this study counts, including other periods' runs
    trial_srs = [r.sharpe_per_period for r in trial_log.latest_trials("dev", study=STUDY).values()]
    for vr in variants:
        sr = annual_to_period_sharpe(vr.perf.sharpe, MONTHS_PER_YEAR)
        vr.deflated_sharpe = deflated_sharpe(
            sr, vr.perf.n_months, trial_srs or [sr], vr.perf.skew, vr.perf.kurtosis
        )
        vr.probabilistic_sharpe = probabilistic_sharpe(
            sr, 0.0, vr.perf.n_months, vr.perf.skew, vr.perf.kurtosis
        )

    # holding T-bills only, taxed like everything else
    cash_w = pd.DataFrame(0.0, index=dates, columns=list(ASSETS))
    cash_res = sim(cash_w, ETF_COSTS)
    cash_perf = monthly_performance(cash_res.equity, cash)

    prim_reports = []
    for name in primaries:
        vr = next(v for v in variants if v.name == name)
        res = results[name]
        rm = risk_matched(res.equity, bench_res.equity, cash)
        bar = PassBar(
            beats_cash_after_costs_and_tax=vr.after_tax_liquidation_cagr
            > after_tax_cagr(cash_res, initial),
            sharpe_above_buy_and_hold=vr.perf.sharpe > benchmark.perf.sharpe,
            drawdown_below_buy_and_hold=vr.perf.max_drawdown < benchmark.perf.max_drawdown,
            timing_beats_risk_matched=vr.perf.cagr > rm.cagr,
            deflated_sharpe_at_least_095=vr.deflated_sharpe >= PASS_MIN_DSR,
        )
        boot = None
        if len(res.equity) > 61:
            boot = block_bootstrap(
                excess_returns(res.equity, cash),
                excess_returns(bench_res.equity, cash),
                n_paths=n_boot,
                mean_block=BOOTSTRAP_MEAN_BLOCK,
                periods_per_year=MONTHS_PER_YEAR,
            )
        ep = worst_drawdown(res.equity)
        bep = worst_drawdown(bench_res.equity)
        worst = {
            "rule": {
                "peak": f"{ep.peak:%Y-%m}",
                "trough": f"{ep.trough:%Y-%m}",
                "recovered": None if ep.recovery is None else f"{ep.recovery:%Y-%m}",
                "depth": ep.depth,
            },
            "buy_and_hold": {
                "peak": f"{bep.peak:%Y-%m}",
                "trough": f"{bep.trough:%Y-%m}",
                "recovered": None if bep.recovery is None else f"{bep.recovery:%Y-%m}",
                "depth": bep.depth,
            },
        }
        # one month late: each target is traded a month after the signal that set it
        # (added after the first run, review of PR 6)
        late_w = weights[name].shift(1)
        late_w.iloc[0] = 0.0
        sens = []
        for label, w2, c2, t2 in (
            ("costs x5 (0.25% + 25 bp per side)", weights[name], SENSITIVITY_COSTS, tax),
            ("no tax", weights[name], costs, NO_FUND_TAX),
            ("orders one month late (added after the run)", late_w, costs, tax),
        ):
            r2 = sim(w2, c2, t2)
            b2 = sim(bench_w, c2, t2)
            p2, pb2 = monthly_performance(r2.equity, cash), monthly_performance(b2.equity, cash)
            sens.append(
                {
                    "case": label,
                    "cagr": p2.cagr,
                    "sharpe": p2.sharpe,
                    "after_tax_liquidation_cagr": after_tax_cagr(r2, initial),
                    "bh_cagr": pb2.cagr,
                    "bh_sharpe": pb2.sharpe,
                    "bh_after_tax_liquidation_cagr": after_tax_cagr(b2, initial),
                }
            )
        prim_reports.append(
            PrimaryReport(
                name=name,
                pass_bar=bar,
                risk_matched=rm,
                bootstrap=boot,
                crashes=replay(res.equity, bench_res.equity, crashes, rm.equity),
                worst_episode=worst,
                sensitivity=sens,
            )
        )

    # each sleeve on its own, before tax: diagnostics, not trials
    sleeves = []
    for name in primaries:
        spec = next(s for s in specs if s.name == name)
        sig = signals(rets, cash, spec).reindex(dates).fillna(0.0)
        for a in ASSETS:
            w1 = pd.DataFrame({a: sig[a]})
            bh1 = pd.DataFrame({a: 1.0}, index=dates)
            r1 = simulate(rets, cash, w1, classes, costs=costs, tax=NO_FUND_TAX)
            b1 = simulate(rets, cash, bh1, classes, costs=costs, tax=NO_FUND_TAX)
            p1, q1 = monthly_performance(r1.equity, cash), monthly_performance(b1.equity, cash)
            sleeves.append(
                SleeveRow(
                    a,
                    name,
                    p1.cagr,
                    q1.cagr,
                    p1.sharpe,
                    q1.sharpe,
                    p1.max_drawdown,
                    q1.max_drawdown,
                    r1.avg_exposure(),
                )
            )

    equity = pd.DataFrame(
        {
            "buy_and_hold": bench_res.equity,
            "buy_and_hold_never_rebalanced": held_res.equity,
            "cash": cash_res.equity,
        }
        | {k: v.equity for k, v in results.items()}
    )
    return StudyReport(
        period=period.name,
        start=period.start,
        end=period.end,
        variants=variants,
        benchmark=benchmark,
        held_benchmark=held_benchmark,
        cash_after_tax_cagr=after_tax_cagr(cash_res, initial),
        cash_cagr=cash_perf.cagr,
        primaries=prim_reports,
        sleeves=sleeves,
        n_trials=len(trial_srs),
        code_hash=code_hash(),
        data_hashes=data.hashes(),
        sources=data.sources,
        equity=equity,
        cash=cash.reindex(dates),
    )
