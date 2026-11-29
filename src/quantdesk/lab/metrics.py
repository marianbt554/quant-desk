"""Performance metrics on a daily equity curve."""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass

import numpy as np
import pandas as pd
from scipy import stats

from quantdesk.risk.drawdown import max_drawdown
from quantdesk.risk.tail import historical_cvar
from quantdesk.risk.volatility import CRYPTO_PERIODS_PER_YEAR


@dataclass(frozen=True)
class Performance:
    total_return: float
    cagr: float
    ann_vol: float
    sharpe: float
    sortino: float
    max_drawdown: float
    calmar: float
    worst_month: float  # worst 30-day simple return
    cvar_month_5pct: float  # average loss in the worst 5% of rolling 30-day windows
    skew: float
    kurtosis: float  # Pearson (normal = 3)
    n_days: int

    def as_dict(self) -> dict[str, float | int]:
        return asdict(self)


def daily_returns(equity: pd.Series) -> pd.Series:
    return equity.pct_change().dropna()


def sharpe_ratio(returns: pd.Series, periods_per_year: int = CRYPTO_PERIODS_PER_YEAR) -> float:
    """Annualised Sharpe ratio with a zero risk-free rate (cash earns nothing in the sim)."""
    sd = float(returns.std(ddof=1))
    if sd == 0 or math.isnan(sd):
        return 0.0
    return float(returns.mean()) / sd * math.sqrt(periods_per_year)


def sortino_ratio(returns: pd.Series, periods_per_year: int = CRYPTO_PERIODS_PER_YEAR) -> float:
    downside = np.minimum(returns.to_numpy(), 0.0)
    dd = math.sqrt(float(np.mean(downside**2)))
    if dd == 0:
        return 0.0
    return float(returns.mean()) / dd * math.sqrt(periods_per_year)


def performance(equity: pd.Series, periods_per_year: int = CRYPTO_PERIODS_PER_YEAR) -> Performance:
    """Summary statistics for a daily equity curve."""
    if len(equity) < 31:
        raise ValueError("need at least 31 daily observations")
    r = daily_returns(equity)
    years = len(r) / periods_per_year
    total = float(equity.iloc[-1] / equity.iloc[0] - 1.0)
    cagr = (1.0 + total) ** (1.0 / years) - 1.0
    mdd = max_drawdown(equity)
    monthly = (equity / equity.shift(30) - 1.0).dropna()
    return Performance(
        total_return=total,
        cagr=cagr,
        ann_vol=float(r.std(ddof=1)) * math.sqrt(periods_per_year),
        sharpe=sharpe_ratio(r, periods_per_year),
        sortino=sortino_ratio(r, periods_per_year),
        max_drawdown=mdd,
        calmar=cagr / mdd if mdd > 0 else float("inf"),
        worst_month=float(monthly.min()),
        cvar_month_5pct=historical_cvar(monthly, 0.05),
        skew=float(stats.skew(r.to_numpy(), bias=False)),
        kurtosis=float(stats.kurtosis(r.to_numpy(), fisher=False, bias=False)),
        n_days=len(r),
    )
