"""The PM crash brake: part of the equity holding goes to cash while a trend signal is off.

Pre-registered in `research/pm_crash_brake/PREREGISTRATION.md` (with Amendment 1)
before this code existed. The signal is one of the published monthly rules in
`strategy.monthly_trend`, unchanged. The brake only decides how much of the equity
holding to keep:

    equity weight = 1 - braked_share   while the signal is off
    equity weight = 1                  while it is on

and the rest sits in T-bills (a money-market fund). `lag_months` = 1 trades each
target one month-end after the signal that set it (the "slow approval" variant).

Like the signals, the weights are a pure function of the past: row t uses month-ends
up to and including t (minus the lag), and is held over month t + 1.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pandas as pd

from quantdesk.strategy.monthly_trend import MonthlyTrendSpec, signal


@dataclass(frozen=True)
class BrakeSpec:
    name: str
    signal: MonthlyTrendSpec
    braked_share: float
    lag_months: int = 0

    def __post_init__(self) -> None:
        if not 0.0 < self.braked_share <= 1.0:
            raise ValueError("braked_share must be in (0, 1]")
        if self.lag_months not in (0, 1):
            raise ValueError("lag_months must be 0 or 1")

    def spec(self) -> dict[str, Any]:
        return {
            **self.signal.spec(),
            "braked_share": self.braked_share,
            "lag_months": self.lag_months,
        }


def equity_weight(returns: pd.Series, cash: pd.Series, spec: BrakeSpec) -> pd.Series:
    """Target equity weight for the month after each month-end; NaN while warming up.

    `returns` are the equity market's simple monthly total returns, `cash` the T-bill
    returns on the same month-ends.
    """
    sig = signal(returns, cash, spec.signal)
    if spec.lag_months:
        sig = sig.shift(spec.lag_months)
    w = 1.0 - spec.braked_share * (1.0 - sig)
    w.name = spec.name
    return w
