"""The PM crash-brake study: does braking part of the equity holding with a trend
signal lower risk more cheaply than simply holding less equity?

Everything fixed in advance lives in `research/pm_crash_brake/PREREGISTRATION.md`
(original text plus Amendment 1, both committed before this code existed) and is
repeated here as constants: the five trials, the periods, the static-mix comparison,
the measures and the six-condition pass bar. `run_period` runs one period and
returns everything the report needs; `pass_bar` applies the bar. Nothing here
chooses anything from a result.

One observation is one month; Sharpe ratios use monthly returns in excess of the
T-bill, annualised with 12.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from typing import Any

import numpy as np
import pandas as pd
from scipy import stats

from quantdesk.backtest.costs import CostModel
from quantdesk.backtest.monthly import ETF_COSTS, GermanFundTax, MonthlyResult, simulate
from quantdesk.data.monthly import MonthlyData
from quantdesk.lab.bootstrap import stationary_bootstrap_indices
from quantdesk.lab.overfitting import OverfitConfig, UncertaintyConfig
from quantdesk.lab.splits import Period, rule_code_hash
from quantdesk.lab.stats import annual_to_period_sharpe, deflated_sharpe, probabilistic_sharpe
from quantdesk.lab.trial_log import TrialLog
from quantdesk.risk.drawdown import max_drawdown
from quantdesk.strategy.crash_brake import BrakeSpec, equity_weight
from quantdesk.strategy.monthly_trend import MonthlyTrendSpec

STUDY = "pm_crash_brake_v1"
MONTHS_PER_YEAR = 12
RULE_MODULES: tuple[str, ...] = (
    "quantdesk.strategy.monthly_trend",
    "quantdesk.strategy.crash_brake",
)

# Period.start is the first month whose return is scored; the simulation starts at the
# month-end before it (Amendment 1, point 1: every trial starts at 1927-07).
PERIOD_A = Period("A", pd.Timestamp("1927-07-31", tz="UTC"), pd.Timestamp("2000-12-31", tz="UTC"))
PERIOD_B = Period("B", pd.Timestamp("2001-09-30", tz="UTC"), pd.Timestamp("2026-09-30", tz="UTC"))
# market series and the first month of data each period downloads
PERIOD_DATA = {"A": ("us", "1926-07"), "B": ("developed", "1990-07")}

SMA10 = MonthlyTrendSpec("sma_10m", "sma", 10)
TSMOM12 = MonthlyTrendSpec("tsmom_12m", "tsmom", 12)
PRIMARY = BrakeSpec("brake_sma10_50", SMA10, 0.50)
TRIALS: tuple[BrakeSpec, ...] = (
    PRIMARY,
    BrakeSpec("brake_sma10_25", SMA10, 0.25),
    BrakeSpec("brake_sma10_100", SMA10, 1.00),
    BrakeSpec("brake_tsmom12_50", TSMOM12, 0.50),
    BrakeSpec("brake_sma10_50_late", SMA10, 0.50, lag_months=1),
)

REBALANCE_BAND = 0.05  # Amendment 1, point 6, for the brake and the static mix alike
TIE = 0.001  # Amendment 1, point 9: a difference under 0.1 points is not "better"
MAX_COST_GAP = 0.005  # condition 4
CVAR_TAIL = 0.05
BOOTSTRAP_PATHS = 2000
BOOTSTRAP_MEAN_BLOCK = 12.0
BOOTSTRAP_SEED = 0
BOOTSTRAP_MIN_SHARE = 0.70  # condition 6
SENSITIVITY_COSTS = CostModel(fee_rate=0.0025, slippage_bps=25.0)

OVERFIT = OverfitConfig(
    pbo_splits=16, cpcv_groups=10, cpcv_test_groups=2, purge_days=0, embargo_days=1
)
OVERFIT_UNCERTAINTY = UncertaintyConfig(bootstrap_paths=200, mean_block_days=6, seed=0)

CLASSES = {"equity": "equity"}

# Diagnostics only, not part of the bar: the deep falls inside each period.
CRASHES: dict[str, tuple[tuple[str, str, str], ...]] = {
    "A": (
        ("1929 to 1932", "1929-08", "1932-06"),
        ("1937 to 1938", "1937-02", "1938-03"),
        ("1973 to 1974", "1972-12", "1974-09"),
        ("1987 crash", "1987-08", "1987-11"),
    ),
    "B": (
        ("2001 to 2003", "2001-08", "2003-03"),
        ("Financial crisis", "2007-10", "2009-02"),
        ("COVID crash", "2020-01", "2020-03"),
        ("2022 rate shock", "2021-12", "2022-09"),
    ),
}


def code_hash() -> str:
    return rule_code_hash(RULE_MODULES)


def trial_spec(
    spec: BrakeSpec, period: str, costs: CostModel, tax: GermanFundTax
) -> dict[str, Any]:
    return {
        "study": STUDY,
        **spec.spec(),
        "period": period,
        "rebalance_band": REBALANCE_BAND,
        "costs": asdict(costs),
        "tax": asdict(tax),
        "rule_code_hash": code_hash(),
    }


# ----- measures -----


def cvar_12m(equity: pd.Series, tail: float = CVAR_TAIL) -> float:
    """Average of the worst `tail` share of rolling 12-month returns (month-end steps).
    A loss is negative, so a higher number is better."""
    r12 = (equity / equity.shift(12) - 1.0).dropna().to_numpy()
    if len(r12) == 0:
        raise ValueError("need at least 13 month-ends")
    k = max(1, math.ceil(tail * len(r12)))
    return float(np.sort(r12)[:k].mean())


def longest_under_water(equity: pd.Series) -> int:
    """Longest stretch, in months, from a peak until it is regained; a drawdown not
    regained by the end counts to the end (Amendment 1, point 8)."""
    v = equity.to_numpy(dtype=float)
    peak_i, peak_v, below, longest = 0, v[0], False, 0
    for i in range(1, len(v)):
        if v[i] >= peak_v:
            if below:
                longest = max(longest, i - peak_i)
            peak_i, peak_v, below = i, v[i], False
        else:
            below = True
    if below:
        longest = max(longest, len(v) - 1 - peak_i)
    return longest


@dataclass(frozen=True)
class Measures:
    cagr: float  # after costs and each December's tax
    after_tax_cagr: float  # everything sold at the end and the tax paid (condition 4)
    ann_vol: float
    sharpe: float  # monthly excess over T-bills, annualised
    max_drawdown: float
    cvar_12m: float
    under_water_months: int
    avg_equity: float
    trades_per_year: float
    tax_paid: float
    skew: float
    kurtosis: float
    n_months: int


def measures(res: MonthlyResult, cash: pd.Series, initial: float) -> Measures:
    eq = res.equity
    r = eq.pct_change().dropna()
    ex = r - cash.reindex(r.index)
    if ex.isna().any():
        raise ValueError("cash does not cover every month")
    years = len(r) / MONTHS_PER_YEAR
    sd = float(ex.std(ddof=1))
    return Measures(
        cagr=float((eq.iloc[-1] / eq.iloc[0]) ** (1 / years) - 1),
        after_tax_cagr=float((res.liquidation_value_after_tax / initial) ** (1 / years) - 1),
        ann_vol=float(r.std(ddof=1)) * math.sqrt(MONTHS_PER_YEAR),
        sharpe=float(ex.mean()) / sd * math.sqrt(MONTHS_PER_YEAR) if sd > 0 else 0.0,
        max_drawdown=max_drawdown(eq),
        cvar_12m=cvar_12m(eq),
        under_water_months=longest_under_water(eq),
        avg_equity=res.avg_exposure(),
        trades_per_year=res.n_trades / years,
        tax_paid=res.tax_paid,
        skew=float(stats.skew(ex.to_numpy(), bias=False)),
        kurtosis=float(stats.kurtosis(ex.to_numpy(), fisher=False, bias=False)),
        n_months=len(r),
    )


def bootstrap_drawdown_share(
    brake: pd.Series,
    static: pd.Series,
    n_paths: int = BOOTSTRAP_PATHS,
    mean_block: float = BOOTSTRAP_MEAN_BLOCK,
    seed: int = BOOTSTRAP_SEED,
) -> tuple[float, float, float]:
    """Condition 6 (Amendment 1, point 4): resample the realised monthly returns of
    the brake and the static mix together (same blocks, wrapping around), and return
    the share of histories in which the brake's worst drawdown is below the static
    mix's, plus each one's median worst drawdown."""
    a = brake.pct_change().dropna().to_numpy()
    b = static.pct_change().dropna().to_numpy()
    if len(a) != len(b):
        raise ValueError("the two return series differ in length")
    rng = np.random.default_rng(seed)
    wins = 0
    dd_a, dd_b = np.empty(n_paths), np.empty(n_paths)
    for i in range(n_paths):
        idx = stationary_bootstrap_indices(len(a), mean_block, rng)
        ea, eb = np.cumprod(1 + a[idx]), np.cumprod(1 + b[idx])
        ea, eb = np.concatenate([[1.0], ea]), np.concatenate([[1.0], eb])
        dd_a[i] = -np.min(ea / np.maximum.accumulate(ea) - 1)
        dd_b[i] = -np.min(eb / np.maximum.accumulate(eb) - 1)
        wins += int(dd_a[i] < dd_b[i])
    return wins / n_paths, float(np.median(dd_a)), float(np.median(dd_b))


# ----- one period -----


@dataclass
class TrialResult:
    name: str
    spec: dict[str, Any]
    brake: Measures
    static_share: float
    static: Measures
    deflated_sharpe: float = float("nan")
    probabilistic_sharpe: float = float("nan")


@dataclass
class CrashRow:
    name: str
    start: str
    end: str
    brake: float
    static: float
    buy_and_hold: float


@dataclass
class PeriodReport:
    period: str
    start: pd.Timestamp
    end: pd.Timestamp
    trials: list[TrialResult]
    buy_and_hold: Measures
    cash_cagr: float
    crashes: list[CrashRow]
    sensitivity: dict[str, Any]
    bootstrap: tuple[float, float, float] | None
    data_hashes: dict[str, str]
    sources: dict[str, str]
    equity: pd.DataFrame = field(repr=False)
    cash: pd.Series = field(repr=False)


def _check_period(data: MonthlyData, period: Period) -> None:
    last = data.returns.index.max()
    if last != period.end:
        raise ValueError(f"data ends {last:%Y-%m}, not at the {period.name} end {period.end:%Y-%m}")


def _window_return(eq: pd.Series, start: str, end: str) -> float:
    s = eq.loc[pd.Timestamp(f"{start}-01", tz="UTC") + pd.offsets.MonthEnd(0)]
    e = eq.loc[pd.Timestamp(f"{end}-01", tz="UTC") + pd.offsets.MonthEnd(0)]
    return float(e / s - 1)


def run_period(
    data: MonthlyData,
    period: Period,
    trials: tuple[BrakeSpec, ...],
    trial_log: TrialLog,
    code_version: str,
    costs: CostModel = ETF_COSTS,
    tax: GermanFundTax | None = None,
    initial: float = 10_000.0,
    n_boot: int = BOOTSTRAP_PATHS,
) -> PeriodReport:
    """Every trial, its static mix and buy-and-hold over `period`; each trial is logged.

    `data` must already be cut at the period's end. Signals may use earlier history to
    warm up; only months from `period.start` are scored.
    """
    tax = tax or GermanFundTax()
    _check_period(data, period)
    r = data.returns[["equity"]]
    cash = data.cash
    sim_start = period.start - pd.offsets.MonthEnd(1)
    dates = r.index[(r.index >= sim_start) & (r.index <= period.end)]
    if len(dates) == 0 or dates[0] != sim_start:
        raise ValueError(f"no data at the simulation start {sim_start:%Y-%m}")

    def sim(w: pd.Series, c: CostModel = costs) -> MonthlyResult:
        return simulate(
            r,
            cash,
            pd.DataFrame({"equity": w}),
            CLASSES,
            costs=c,
            tax=tax,
            initial_capital=initial,
            rebalance_band=REBALANCE_BAND,
        )

    def brake_w(spec: BrakeSpec) -> pd.Series:
        w = equity_weight(r["equity"], cash, spec).reindex(dates)
        if w.iloc[:-1].isna().any():
            raise ValueError(f"{spec.name} has no target at {sim_start:%Y-%m}: too little history")
        return w.fillna(1.0)

    bh_res = sim(pd.Series(1.0, index=dates))
    bh = measures(bh_res, cash, initial)
    cash_res = sim(pd.Series(0.0, index=dates))
    cash_cagr = measures(cash_res, cash, initial).after_tax_cagr

    results: list[TrialResult] = []
    curves: dict[str, pd.Series] = {"buy_and_hold": bh_res.equity, "cash": cash_res.equity}
    weights: dict[str, pd.Series] = {}
    statics: dict[str, MonthlyResult] = {}
    for spec in trials:
        w = brake_w(spec)
        res = sim(w)
        m = measures(res, cash, initial)
        share = m.avg_equity  # the brake's realised average equity share, this period
        st_res = sim(pd.Series(share, index=dates))
        st = measures(st_res, cash, initial)
        ts = trial_spec(spec, period.name, costs, tax)
        results.append(TrialResult(spec.name, ts, m, share, st))
        curves[spec.name] = res.equity
        curves[f"{spec.name}__static"] = st_res.equity
        weights[spec.name] = w
        statics[spec.name] = st_res
        trial_log.append(
            variant=spec.name,
            spec=ts,
            period=period.name,
            sharpe_annual=m.sharpe,
            sharpe_per_period=annual_to_period_sharpe(m.sharpe, MONTHS_PER_YEAR),
            n_obs=m.n_months,
            metrics=asdict(m),
            code_version=code_version,
        )

    srs = [t.sharpe_per_period for t in trial_log.latest_trials(period.name, study=STUDY).values()]
    for t in results:
        sr = annual_to_period_sharpe(t.brake.sharpe, MONTHS_PER_YEAR)
        t.deflated_sharpe = deflated_sharpe(
            sr, t.brake.n_months, srs or [sr], t.brake.skew, t.brake.kurtosis
        )
        t.probabilistic_sharpe = probabilistic_sharpe(
            sr, 0.0, t.brake.n_months, t.brake.skew, t.brake.kurtosis
        )

    prim = results[0]
    boot = None
    if n_boot > 0:
        boot = bootstrap_drawdown_share(
            curves[prim.name], curves[f"{prim.name}__static"], n_paths=n_boot
        )

    crashes = []
    for name, a, b in CRASHES.get(period.name, ()):
        try:
            crashes.append(
                CrashRow(
                    name,
                    a,
                    b,
                    _window_return(curves[prim.name], a, b),
                    _window_return(curves[f"{prim.name}__static"], a, b),
                    _window_return(bh_res.equity, a, b),
                )
            )
        except KeyError:
            continue

    # costs five times higher (sensitivity, not a trial): the primary and its static mix
    s_brake = measures(sim(weights[prim.name], SENSITIVITY_COSTS), cash, initial)
    s_static = measures(
        sim(pd.Series(prim.static_share, index=dates), SENSITIVITY_COSTS), cash, initial
    )
    sensitivity = {
        "case": "costs x5 (0.25% + 25 bp per side)",
        "brake_after_tax_cagr": s_brake.after_tax_cagr,
        "static_after_tax_cagr": s_static.after_tax_cagr,
        "brake_max_drawdown": s_brake.max_drawdown,
        "static_max_drawdown": s_static.max_drawdown,
    }
    return PeriodReport(
        period=period.name,
        start=period.start,
        end=period.end,
        trials=results,
        buy_and_hold=bh,
        cash_cagr=cash_cagr,
        crashes=crashes,
        sensitivity=sensitivity,
        bootstrap=boot,
        data_hashes=data.hashes(),
        sources=data.sources,
        equity=pd.DataFrame(curves),
        cash=cash.reindex(dates),
    )


# ----- the bar -----


@dataclass
class PassBar:
    c1_drawdown_below_static: bool
    c2_cvar_better_than_static: bool
    c3_under_water_not_longer: bool
    c4_cost_within_half_point: bool
    c5_drawdown_cut_vs_buy_and_hold: bool
    c6_bootstrap_drawdown_share: bool
    b1_drawdown_below_static: bool
    b2_cvar_better_than_static: bool

    @property
    def period_a(self) -> bool:
        return all(getattr(self, f) for f in asdict(self) if f.startswith("c"))

    @property
    def passed(self) -> bool:
        return all(asdict(self).values())


def required_drawdown(bh_dd: float, share: float) -> float:
    """Condition 5 (Amendment 1, point 2): the deepest worst drawdown that passes."""
    return bh_dd * (1.0 - share / 3.0)


def compare(t: TrialResult, bh: Measures, share: float) -> dict[str, bool]:
    """Conditions 1 to 5 for one trial against its own static mix (ties fail)."""
    b, s = t.brake, t.static
    return {
        "c1": s.max_drawdown - b.max_drawdown >= TIE,
        "c2": b.cvar_12m - s.cvar_12m >= TIE,
        "c3": b.under_water_months <= s.under_water_months,
        "c4": b.after_tax_cagr >= s.after_tax_cagr - MAX_COST_GAP,
        "c5": required_drawdown(bh.max_drawdown, share) - b.max_drawdown >= TIE,
    }


def pass_bar(a: PeriodReport, b: PeriodReport) -> PassBar:
    pa, pb = a.trials[0], b.trials[0]
    if pa.name != PRIMARY.name or pb.name != PRIMARY.name:
        raise ValueError("the primary must be the first trial")
    ca = compare(pa, a.buy_and_hold, PRIMARY.braked_share)
    cb = compare(pb, b.buy_and_hold, PRIMARY.braked_share)
    if a.bootstrap is None:
        raise ValueError("period A needs the bootstrap")
    return PassBar(
        c1_drawdown_below_static=ca["c1"],
        c2_cvar_better_than_static=ca["c2"],
        c3_under_water_not_longer=ca["c3"],
        c4_cost_within_half_point=ca["c4"],
        c5_drawdown_cut_vs_buy_and_hold=ca["c5"],
        c6_bootstrap_drawdown_share=a.bootstrap[0] >= BOOTSTRAP_MIN_SHARE,
        b1_drawdown_below_static=cb["c1"],
        b2_cvar_better_than_static=cb["c2"],
    )
