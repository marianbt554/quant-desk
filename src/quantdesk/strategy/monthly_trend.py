"""Two published monthly trend rules, long or cash, for index and commodity ETFs.

Both rules look at one asset at a time, once a month, at the month-end close, and say
"hold it next month" (1) or "hold cash next month" (0). Nothing else: no stops, no
volatility scaling, no leverage, no shorting. Their parameters come from the papers,
not from this data, so there is nothing here to fit.

- **Faber (2007)**, "A Quantitative Approach to Tactical Asset Allocation": hold the
  asset when its month-end level is above its 10-month simple moving average of
  month-end levels (the current month included), else hold cash.
- **Moskowitz, Ooi and Pedersen (2012)**, "Time Series Momentum": the sign of the
  asset's return over the past 12 months in excess of the cash rate. The paper goes
  long when it is positive and short when it is negative; this desk does not short,
  so a negative sign means cash (the long-only form, also called absolute momentum).

One deviation from Faber, stated so nobody mistakes it for the original: the level
used is a total-return index (dividends reinvested), because that is what the free
sources publish for equity markets. Faber's signal used price indices. For gold and oil
there are no dividends, so the two are the same.

Like the daily rules (`strategy.base`), the signal is a pure function of the past: row
t uses month-ends up to and including t, and the position it implies is held over month
t + 1. `tests/test_etf_trend.py` checks this by recomputing on truncated history.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

import pandas as pd

Rule = Literal["sma", "tsmom"]


@dataclass(frozen=True)
class MonthlyTrendSpec:
    name: str
    rule: Rule
    lookback_months: int

    def __post_init__(self) -> None:
        if self.rule not in ("sma", "tsmom"):
            raise ValueError(f"unknown rule {self.rule!r}")
        if not 2 <= self.lookback_months <= 36:
            raise ValueError("lookback_months must be between 2 and 36")

    @property
    def warmup_months(self) -> int:
        """Monthly returns needed before the first signal, which falls on the month-end
        of the last of them.

        The SMA needs `lookback` levels, which is `lookback - 1` returns after the
        starting level; the momentum needs `lookback` returns.
        """
        return self.lookback_months if self.rule == "tsmom" else self.lookback_months - 1

    def spec(self) -> dict[str, Any]:
        return {"rule": self.rule, "lookback_months": self.lookback_months}


def total_return_level(returns: pd.Series) -> pd.Series:
    """Index level from simple monthly returns, starting at 1 the month before the first
    return. The first row is that starting point."""
    r = returns.astype(float)
    if r.isna().any():
        raise ValueError("returns contain gaps; the signal would silently skip months")
    first = r.index[0] - pd.offsets.MonthEnd(1)
    level = (1.0 + r).cumprod()
    return pd.concat([pd.Series([1.0], index=[first]), level])


def signal(returns: pd.Series, cash: pd.Series, spec: MonthlyTrendSpec) -> pd.Series:
    """Target weight (0 or 1) for the month *after* each month-end, NaN while warming up.

    `returns` are one asset's simple monthly total returns, `cash` the monthly cash
    returns on the same month-ends (only the momentum rule uses them).
    """
    level = total_return_level(returns)
    n = spec.lookback_months
    if spec.rule == "sma":
        sma = level.rolling(n, min_periods=n).mean()
        raw = (level > sma).astype(float).where(sma.notna())
    else:
        cash_aligned = cash.reindex(returns.index)
        if cash_aligned.isna().any():
            raise ValueError("cash returns do not cover every month of the asset")
        cash_level = total_return_level(cash_aligned)
        excess = level / level.shift(n) - cash_level / cash_level.shift(n)
        raw = (excess > 0).astype(float).where(excess.notna())
    # drop the synthetic starting row: signals live on the data's own month-ends
    out = raw.iloc[1:]
    out.name = spec.name
    return out


def signals(returns: pd.DataFrame, cash: pd.Series, spec: MonthlyTrendSpec) -> pd.DataFrame:
    """`signal` for every column of `returns`."""
    return pd.DataFrame(
        {c: signal(returns[c].dropna(), cash, spec) for c in returns.columns}
    ).reindex(returns.index)


def portfolio_weights(sig: pd.DataFrame) -> pd.DataFrame:
    """Equal sleeves: each of the N assets gets 1/N of capital when its signal is on,
    and that sleeve sits in cash when it is off. A sleeve still warming up holds cash.
    """
    n = sig.shape[1]
    w = sig.fillna(0.0) / n
    if not ((w.to_numpy() >= 0).all() and (w.sum(axis=1) <= 1 + 1e-12).all()):
        raise ValueError("weights must be long-only and sum to at most 1")
    return w
