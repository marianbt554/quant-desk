"""Crash stress tests: replay named historical crashes, and inject synthetic gaps.

Historical windows show how a rule behaved in the worst real episodes. The synthetic
gap test asks a different question: what if price jumps straight through the stop? A
stop limits the loss only when the market trades at the stop level; in a gap it fills
at the next available price, which can be far worse.
"""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from quantdesk.risk.drawdown import max_drawdown


@dataclass(frozen=True)
class CrashWindow:
    name: str
    start: pd.Timestamp
    end: pd.Timestamp


def _w(name: str, a: str, b: str) -> CrashWindow:
    return CrashWindow(name, pd.Timestamp(a, tz="UTC"), pd.Timestamp(b, tz="UTC"))


DEV_CRASHES: tuple[CrashWindow, ...] = (
    _w("2018 bear market", "2018-01-06", "2018-12-15"),
    _w("COVID crash", "2020-03-07", "2020-03-16"),
    _w("May 2021 crash", "2021-05-09", "2021-05-23"),
    _w("LUNA collapse", "2022-05-04", "2022-05-18"),
    _w("Celsius / 3AC", "2022-06-08", "2022-06-18"),
    _w("FTX collapse", "2022-11-05", "2022-11-21"),
)

HOLDOUT_CRASHES: tuple[CrashWindow, ...] = (
    _w("Aug 2024 carry unwind", "2024-07-29", "2024-08-07"),
    _w("Feb-Apr 2025 sell-off", "2025-01-20", "2025-04-08"),
    _w("Oct 2025 liquidation cascade", "2025-10-06", "2025-10-17"),
)


@dataclass(frozen=True)
class WindowResult:
    name: str
    strategy_return: float
    benchmark_return: float
    strategy_max_dd: float
    benchmark_max_dd: float
    start: pd.Timestamp  # first day actually in the data (may be after the window start)
    end: pd.Timestamp
    clipped: bool  # True if the data did not cover the whole window
    baseline_return: float = float("nan")  # risk-matched constant-weight baseline
    baseline_max_dd: float = float("nan")


def replay(
    strategy_equity: pd.Series,
    benchmark_equity: pd.Series,
    windows: tuple[CrashWindow, ...],
    baseline_equity: pd.Series | None = None,
) -> list[WindowResult]:
    """Return and drawdown in each window. Windows the data only partly covers are kept
    but flagged `clipped`, with the dates actually used, so a short window is never
    passed off as the whole episode."""
    out = []
    for w in windows:
        s = strategy_equity.loc[w.start : w.end]
        b = benchmark_equity.loc[w.start : w.end]
        if len(s) < 2 or len(b) < 2:
            continue
        a, z = pd.Timestamp(s.index[0]), pd.Timestamp(s.index[-1])
        base_ret, base_dd = float("nan"), float("nan")
        if baseline_equity is not None:
            x = baseline_equity.loc[w.start : w.end]
            if len(x) >= 2:
                base_ret, base_dd = float(x.iloc[-1] / x.iloc[0] - 1), max_drawdown(x)
        out.append(
            WindowResult(
                w.name,
                float(s.iloc[-1] / s.iloc[0] - 1),
                float(b.iloc[-1] / b.iloc[0] - 1),
                max_drawdown(s),
                max_drawdown(b),
                start=a,
                end=z,
                clipped=bool(a.normalize() > w.start or z.normalize() < w.end),
                baseline_return=base_ret,
                baseline_max_dd=base_dd,
            )
        )
    return out


def inject_gap(hourly: pd.DataFrame, at: pd.Timestamp, gap: float) -> pd.DataFrame:
    """Return a copy where every bar from `at` onward is scaled by (1 - gap).

    Bar `at` opens `gap` below the previous close, as after an exchange halt or a
    weekend-style jump, and prices then continue from the new level.
    """
    if not 0 < gap < 1:
        raise ValueError("gap must be in (0, 1)")
    out = hourly.copy()
    mask = out.index >= at
    cols = ["open", "high", "low", "close"]
    out.loc[mask, cols] = out.loc[mask, cols] * (1.0 - gap)
    return out
