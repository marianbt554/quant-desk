"""The crypto Donchian study: a published trend ensemble for the Trader's sleeve.

Everything fixed in advance lives in `research/crypto_donchian/PREREGISTRATION.md`
(committed before this code existed) and is repeated here as constants: the trials,
the three periods and their universes, the benchmarks, the failed first rule as a
reference, and the four-condition pass bar. `run_period` runs one period and returns
everything the report needs; `pass_bar` applies the bar. Nothing here chooses anything
from a result.

One observation is one day; Sharpe ratios use daily returns, a zero risk-free rate and
365 days a year, as in the first crypto study.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, replace
from typing import Any

import numpy as np
import pandas as pd

from quantdesk.backtest.costs import CostModel
from quantdesk.backtest.engine import Backtester, BacktestResult, EngineConfig
from quantdesk.backtest.tax import GermanPrivateSaleTax
from quantdesk.data.bars import to_daily
from quantdesk.lab.bootstrap import BootstrapSummary, block_bootstrap
from quantdesk.lab.experiment import (
    PASS_MAX_DRAWDOWN,
    PASS_MIN_DSR,
    RiskMatchedBaseline,
    VariantResult,
    _summarise,
    risk_matched_baseline,
)
from quantdesk.lab.metrics import daily_returns, performance
from quantdesk.lab.overfitting import OverfitConfig, UncertaintyConfig
from quantdesk.lab.splits import Period, rule_code_hash
from quantdesk.lab.stats import annual_to_period_sharpe, deflated_sharpe, probabilistic_sharpe
from quantdesk.lab.stress import (
    DEV_CRASHES,
    HOLDOUT_CRASHES,
    CrashWindow,
    WindowResult,
    inject_gap,
    replay,
)
from quantdesk.lab.trial_log import TrialLog
from quantdesk.lab.variants import PRIMARY as FIRST_RULE
from quantdesk.risk.drawdown import max_drawdown
from quantdesk.risk.volatility import CRYPTO_PERIODS_PER_YEAR
from quantdesk.strategy.donchian import DonchianEnsemble, DonchianSpec
from quantdesk.strategy.trend import BuyAndHold, TrendFollowing

STUDY = "crypto_donchian_v1"
RULE_MODULES: tuple[str, ...] = (
    "quantdesk.strategy.base",
    "quantdesk.strategy.donchian",
    "quantdesk.risk.volatility",
)

# Period.start is the first scored day; earlier bars only warm up the indicators.
DEV = Period("dev", pd.Timestamp("2018-09-01", tz="UTC"), pd.Timestamp("2022-12-31", tz="UTC"))
CLEAN = Period(
    "clean_btc", pd.Timestamp("2013-01-01", tz="UTC"), pd.Timestamp("2017-12-31", tz="UTC")
)
SECOND = Period(
    "second_use", pd.Timestamp("2023-01-01", tz="UTC"), pd.Timestamp("2026-10-31", tz="UTC")
)
PERIODS: tuple[Period, ...] = (DEV, CLEAN, SECOND)

BINANCE = ("BTCUSDT", "ETHUSDT")
BITSTAMP_BTC = "BTCUSD"
UNIVERSE: dict[str, tuple[str, ...]] = {
    DEV.name: BINANCE,
    CLEAN.name: (BITSTAMP_BTC,),
    SECOND.name: BINANCE,
}
BTC = {DEV.name: "BTCUSDT", CLEAN.name: BITSTAMP_BTC, SECOND.name: "BTCUSDT"}
# where each period's data comes from, and the first day fetched (warm-up included)
DATA: dict[str, tuple[str, str]] = {
    DEV.name: ("Binance hourly klines (data.binance.vision, checksummed)", "2017-08-17"),
    CLEAN.name: ("Bitstamp public API, hourly BTC/USD", "2011-12-01"),
    SECOND.name: ("Binance hourly klines (data.binance.vision, checksummed)", "2017-08-17"),
}
STATUS = {
    DEV.name: "seen (the first crypto rule was developed on it); first use for this rule",
    CLEAN.name: "never scored by this lab; BTC only",
    SECOND.name: "SECOND USE (the first rule's holdout); can only stop a pass",
}

PRIMARY = DonchianSpec("donchian_ens")
TRIALS: tuple[DonchianSpec, ...] = (
    PRIMARY,
    replace(PRIMARY, name="donchian_ens_novt", vol_target=None),
    replace(PRIMARY, name="donchian_20", lookbacks=(20,)),
    replace(PRIMARY, name="donchian_ens_late", lag_days=1),
    replace(PRIMARY, name="donchian_ens_btc", symbols=("BTCUSDT",)),
)

# The paper's sample was 2015-01-01 to 2025-03-19; these windows lie outside it.
OUTSIDE_PAPER: dict[str, tuple[str, str, str]] = {
    CLEAN.name: ("before the paper's sample", "2013-01-01", "2014-12-31"),
    SECOND.name: ("after the paper's sample", "2025-03-20", "2026-10-31"),
}


def _w(name: str, a: str, b: str) -> CrashWindow:
    return CrashWindow(name, pd.Timestamp(a, tz="UTC"), pd.Timestamp(b, tz="UTC"))


CRASHES: dict[str, tuple[CrashWindow, ...]] = {
    DEV.name: DEV_CRASHES,
    CLEAN.name: (
        _w("April 2013 crash", "2013-04-09", "2013-04-17"),
        _w("Mt. Gox bear market", "2013-11-30", "2015-01-14"),
        _w("China exchange ban", "2017-09-01", "2017-09-15"),
    ),
    SECOND.name: HOLDOUT_CRASHES,
}

COSTS = CostModel()  # 0.40% + 10 bp per side
TAX = GermanPrivateSaleTax()  # 30%
GAP = 0.30
BOOTSTRAP_PATHS = 2000
BOOTSTRAP_MEAN_BLOCK = 7.0
BOOTSTRAP_SEED = 7  # the lab's default
SENSITIVITY: tuple[tuple[float, float, float], ...] = (
    (0.001, 5.0, TAX.rate),
    (COSTS.fee_rate * 2, COSTS.slippage_bps * 2, TAX.rate),
    (COSTS.fee_rate, COSTS.slippage_bps, 0.0),
    (COSTS.fee_rate, COSTS.slippage_bps, 0.45),
)
OVERFIT = OverfitConfig()  # the lab's registered settings
OVERFIT_UNCERTAINTY = UncertaintyConfig(bootstrap_paths=200, mean_block_days=20, seed=0)


def code_hash() -> str:
    return rule_code_hash(RULE_MODULES)


def trials_for(period: Period) -> tuple[DonchianSpec, ...]:
    """The trials as run in `period`: in the BTC-only clean period every trial runs on
    BTC alone, and the BTC-only trial is then the primary itself, so it is left out."""
    universe = UNIVERSE[period.name]
    if len(universe) == 1:
        return tuple(replace(t, symbols=universe) for t in TRIALS if t.name != "donchian_ens_btc")
    return TRIALS


def trial_spec(strategy: DonchianEnsemble, period: Period) -> dict[str, Any]:
    return {
        "study": STUDY,
        **strategy.spec(),
        "period": period.name,
        "costs": asdict(COSTS),
        "tax_rate": TAX.rate,
        "rule_code_hash": code_hash(),
    }


def first_rule(period: Period) -> TrendFollowing:
    """The failed first rule, unchanged, on this period's universe (reference only)."""
    return TrendFollowing(replace(FIRST_RULE, symbols=UNIVERSE[period.name]))


# ----- one period -----


@dataclass
class SubWindow:
    label: str
    start: str
    end: str
    rule_return: float
    rule_sharpe: float
    rule_max_drawdown: float
    btc_return: float
    btc_sharpe: float
    btc_max_drawdown: float


@dataclass
class PeriodReport:
    period: str
    status: str
    start: pd.Timestamp
    end: pd.Timestamp
    trials: list[VariantResult]
    benchmarks: list[VariantResult]
    reference: VariantResult
    n_trials: int
    baselines: list[RiskMatchedBaseline]
    bootstrap: BootstrapSummary | None
    crashes: list[WindowResult]
    gap_test: dict[str, Any]
    cost_sensitivity: list[dict[str, float]]
    outside_paper: SubWindow | None
    data_source: str
    data_quality: dict[str, str]
    equity: pd.DataFrame = field(repr=False)

    def trial(self, name: str) -> VariantResult:
        return next(t for t in self.trials if t.name == name)

    def benchmark(self, name: str) -> VariantResult:
        return next(b for b in self.benchmarks if b.name == name)


def check_window(hourly: dict[str, pd.DataFrame], period: Period, warmup_days: int) -> None:
    """Refuse data that ends anywhere but the period's last day, or that is too short
    to warm up every trial before the first scored day."""
    end = period.end
    for s, df in hourly.items():
        if df.index[-1] >= end + pd.Timedelta(days=1):
            raise ValueError(f"{s} has bars after the period end: truncate before running")
        if df.index[-1] < end:
            raise ValueError(f"{s} data ends {df.index[-1]:%Y-%m-%d}, before {end:%Y-%m-%d}")
        need = period.start - pd.Timedelta(days=warmup_days)
        if df.index[0] > need:
            raise ValueError(
                f"{s} starts {df.index[0]:%Y-%m-%d}; warm-up needs data from {need:%Y-%m-%d}"
            )


def _check_warm(
    strategy: DonchianEnsemble, hourly: dict[str, pd.DataFrame], start: pd.Timestamp
) -> None:
    """Every trial must have a signal on the day before the first scored day, so no
    trial sits in cash for lack of history while the benchmark is invested."""
    day = start - pd.Timedelta(days=1)
    for s in strategy.symbols:
        ind = strategy.indicators(to_daily(hourly[s]))
        if day not in ind.index or ind.loc[day, ["signal", "vol"]].isna().any():
            raise ValueError(f"{strategy.name} on {s} has no signal on {day:%Y-%m-%d}")


def _sub_window(label: str, a: str, b: str, rule: pd.Series, btc: pd.Series) -> SubWindow:
    lo, hi = pd.Timestamp(a, tz="UTC"), pd.Timestamp(b, tz="UTC")
    # the window's return starts from the close of the day before it
    r = rule.loc[lo - pd.Timedelta(days=1) : hi]
    k = btc.loc[lo - pd.Timedelta(days=1) : hi]
    pr, pk = performance(r), performance(k)
    return SubWindow(
        label,
        a,
        b,
        float(r.iloc[-1] / r.iloc[0] - 1),
        pr.sharpe,
        max_drawdown(r),
        float(k.iloc[-1] / k.iloc[0] - 1),
        pk.sharpe,
        max_drawdown(k),
    )


def run_period(
    hourly: dict[str, pd.DataFrame],
    period: Period,
    trial_log: TrialLog,
    code_version: str,
    n_boot: int = BOOTSTRAP_PATHS,
    data_quality: dict[str, str] | None = None,
    sensitivity: bool = True,
) -> PeriodReport:
    """Every trial, the benchmarks and the reference rule over `period`; each trial is
    logged under this study. `hourly` must already be cut at the period's end."""
    universe = UNIVERSE[period.name]
    hourly = {s: hourly[s] for s in universe}
    specs = trials_for(period)
    warm = max(max(s.warmup_days for s in specs), FIRST_RULE.warmup_days)
    check_window(hourly, period, warm)
    cfg = EngineConfig(costs=COSTS, tax=TAX)
    start, end = period.start, period.end

    def run(
        strategy: Any, config: EngineConfig = cfg, data: dict[str, pd.DataFrame] = hourly
    ) -> BacktestResult:
        return Backtester(strategy, config).run(data, start=start, end=end)

    btc = BTC[period.name]
    bench_res: dict[str, BacktestResult] = {
        "buy_and_hold_btc": run(BuyAndHold({btc: 1.0}, "buy_and_hold_btc"))
    }
    if len(universe) == 2:
        bench_res["buy_and_hold_btc_eth"] = run(
            BuyAndHold({s: 0.5 for s in universe}, "buy_and_hold_btc_eth")
        )
    benchmarks = [
        _summarise(n, {"rule": "BuyAndHold", "never_rebalanced": True}, r, cfg.initial_capital)
        for n, r in bench_res.items()
    ]

    results: dict[str, BacktestResult] = {}
    trials: list[VariantResult] = []
    for spec in specs:
        strat = DonchianEnsemble(spec)
        _check_warm(strat, hourly, start)
        res = run(strat)
        results[spec.name] = res
        ts = trial_spec(strat, period)
        vr = _summarise(spec.name, ts, res, cfg.initial_capital)
        trials.append(vr)
        trial_log.append(
            variant=spec.name,
            spec=ts,
            period=period.name,
            sharpe_annual=vr.perf.sharpe,
            sharpe_per_period=annual_to_period_sharpe(vr.perf.sharpe, CRYPTO_PERIODS_PER_YEAR),
            n_obs=vr.perf.n_days,
            metrics=vr.perf.as_dict(),
            code_version=code_version,
        )

    srs = [r.sharpe_per_period for r in trial_log.latest_trials(period.name, study=STUDY).values()]
    for vr in trials:
        sr = annual_to_period_sharpe(vr.perf.sharpe, CRYPTO_PERIODS_PER_YEAR)
        vr.deflated_sharpe = deflated_sharpe(
            sr, vr.perf.n_days, srs or [sr], skew=vr.perf.skew, kurtosis=vr.perf.kurtosis
        )
        vr.probabilistic_sharpe = probabilistic_sharpe(
            sr, 0.0, vr.perf.n_days, skew=vr.perf.skew, kurtosis=vr.perf.kurtosis
        )

    ref_strat = first_rule(period)
    ref_res = run(ref_strat)
    reference = _summarise("first_rule_reference", ref_strat.spec(), ref_res, cfg.initial_capital)

    prim_res = results[PRIMARY.name]
    bh = bench_res["buy_and_hold_btc"]
    baselines = [risk_matched_baseline(prim_res.equity, r.equity, n) for n, r in bench_res.items()]
    boot = (
        block_bootstrap(
            daily_returns(prim_res.equity),
            daily_returns(bh.equity),
            n_paths=n_boot,
            mean_block=BOOTSTRAP_MEAN_BLOCK,
            seed=BOOTSTRAP_SEED,
        )
        if n_boot > 0
        else None
    )
    crashes = replay(
        prim_res.equity, bh.equity, CRASHES[period.name], baseline_equity=baselines[0].equity
    )

    # a 30% gap on every coin the day after the primary was most invested
    exposure = prim_res.exposure.iloc[:-1]
    peak_day = pd.Timestamp(exposure.index[int(np.argmax(exposure.to_numpy()))])
    gap_at = peak_day + pd.Timedelta(days=1, hours=6)
    g = run(
        DonchianEnsemble(specs[0]),
        data={s: inject_gap(df, gap_at, GAP) for s, df in hourly.items()},
    )
    day_before = g.equity.loc[:peak_day].iloc[-1]
    day_after = g.equity.loc[peak_day + pd.Timedelta(days=1)]
    gap_test: dict[str, Any] = {
        "gap_day": f"{peak_day:%Y-%m-%d}",
        "gap": GAP,
        "exposure_before_gap": float(prim_res.exposure.loc[peak_day]),
        "one_day_loss": float(1 - day_after / day_before),
    }

    sens: list[dict[str, float]] = []
    for fee, slip, rate in SENSITIVITY if sensitivity else ():
        c2 = replace(cfg, costs=CostModel(fee, slip), tax=GermanPrivateSaleTax(rate))
        r2 = run(DonchianEnsemble(specs[0]), config=c2)
        s2 = _summarise(PRIMARY.name, {}, r2, cfg.initial_capital)
        sens.append(
            {
                "fee_rate": fee,
                "slippage_bps": slip,
                "tax_rate": rate,
                "cagr": s2.perf.cagr,
                "sharpe": s2.perf.sharpe,
                "after_tax_liquidation_cagr": s2.after_tax_liquidation_cagr,
                "max_drawdown": s2.perf.max_drawdown,
            }
        )

    outside = None
    if period.name in OUTSIDE_PAPER:
        label, a, b = OUTSIDE_PAPER[period.name]
        outside = _sub_window(label, a, b, prim_res.equity, bh.equity)

    equity = pd.DataFrame(
        {n: r.equity for n, r in bench_res.items()}
        | {k: v.equity for k, v in results.items()}
        | {"first_rule_reference": ref_res.equity}
    )
    return PeriodReport(
        period=period.name,
        status=STATUS[period.name],
        start=start,
        end=end,
        trials=trials,
        benchmarks=benchmarks,
        reference=reference,
        n_trials=len(srs),
        baselines=baselines,
        bootstrap=boot,
        crashes=crashes,
        gap_test=gap_test,
        cost_sensitivity=sens,
        outside_paper=outside,
        data_source=DATA[period.name][0],
        data_quality=data_quality or {},
        equity=equity,
    )


# ----- the bar -----


@dataclass
class PeriodBar:
    positive_after_costs_and_tax: bool
    deflated_sharpe_at_least_095: bool
    drawdown_within_25pct: bool
    sharpe_above_buy_and_hold_btc: bool

    @property
    def passed(self) -> bool:
        return all(asdict(self).values())


def period_bar(p: PeriodReport) -> PeriodBar:
    prim = p.trial(PRIMARY.name)
    bh = p.benchmark("buy_and_hold_btc")
    return PeriodBar(
        positive_after_costs_and_tax=prim.after_tax_liquidation_cagr > 0,
        deflated_sharpe_at_least_095=prim.deflated_sharpe >= PASS_MIN_DSR,
        drawdown_within_25pct=prim.perf.max_drawdown <= PASS_MAX_DRAWDOWN,
        sharpe_above_buy_and_hold_btc=prim.perf.sharpe > bh.perf.sharpe,
    )


@dataclass
class PassBar:
    dev: PeriodBar
    clean_btc: PeriodBar
    second_use: PeriodBar

    @property
    def passed(self) -> bool:
        return self.dev.passed and self.clean_btc.passed and self.second_use.passed


def pass_bar(reports: dict[str, PeriodReport]) -> PassBar:
    if set(reports) != {p.name for p in PERIODS}:
        raise ValueError("the bar needs all three periods")
    return PassBar(
        dev=period_bar(reports[DEV.name]),
        clean_btc=period_bar(reports[CLEAN.name]),
        second_use=period_bar(reports[SECOND.name]),
    )
