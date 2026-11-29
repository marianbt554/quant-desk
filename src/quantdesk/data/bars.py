"""Bar construction and data-quality checks."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

OHLC = ["open", "high", "low", "close"]


def validate_ohlc(df: pd.DataFrame) -> None:
    """Raise on bars that cannot be real: non-positive prices, high < low, etc."""
    missing = [c for c in OHLC if c not in df.columns]
    if missing:
        raise ValueError(f"missing columns {missing}")
    if not isinstance(df.index, pd.DatetimeIndex) or df.index.tz is None:
        raise ValueError("index must be a timezone-aware DatetimeIndex (UTC)")
    if not df.index.is_monotonic_increasing or df.index.has_duplicates:
        raise ValueError("index must be strictly increasing")
    if (df[OHLC] <= 0).any().any():
        raise ValueError("non-positive prices")
    bad = (df["high"] < df[["open", "close"]].max(axis=1)) | (
        df["low"] > df[["open", "close"]].min(axis=1)
    )
    if bad.any():
        raise ValueError(f"{int(bad.sum())} bars with high/low inconsistent with open/close")


def to_daily(hourly: pd.DataFrame) -> pd.DataFrame:
    """Aggregate hourly bars into UTC calendar-day bars, labelled by the day's date.

    The bar for day D covers [D 00:00, D+1 00:00) and is only known after D+1 00:00.
    """
    agg = (
        hourly[OHLC]
        .resample("1D", label="left", closed="left")
        .agg({"open": "first", "high": "max", "low": "min", "close": "last"})
    )
    counts = hourly["close"].resample("1D", label="left", closed="left").count()
    agg["n_hours"] = counts
    return agg.dropna(subset=["close"])


@dataclass(frozen=True)
class QualityReport:
    n_bars: int
    first: pd.Timestamp
    last: pd.Timestamp
    missing_hours: int
    longest_gap_hours: int
    days_with_missing_hours: int

    def summary(self) -> str:
        return (
            f"{self.n_bars} bars {self.first:%Y-%m-%d} to {self.last:%Y-%m-%d}; "
            f"{self.missing_hours} missing hours, longest gap {self.longest_gap_hours}h"
        )


def quality_report(hourly: pd.DataFrame) -> QualityReport:
    idx = pd.DatetimeIndex(hourly.index)
    expected = pd.date_range(idx[0], idx[-1], freq="1h")
    missing = expected.difference(idx)
    gaps = np.diff(idx.to_numpy()).astype("timedelta64[s]").astype(np.int64) / 3600.0
    longest = int(np.max(gaps)) - 1 if len(gaps) else 0
    return QualityReport(
        n_bars=len(idx),
        first=idx[0],
        last=idx[-1],
        missing_hours=len(missing),
        longest_gap_hours=max(longest, 0),
        days_with_missing_hours=int(missing.normalize().nunique()),
    )
