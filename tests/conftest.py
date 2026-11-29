"""Shared synthetic market data. Tests never touch the network."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest


def make_hourly(
    n_days: int = 400,
    start: str = "2020-01-01",
    drift: float = 0.0,
    vol_daily: float = 0.03,
    seed: int = 0,
    p0: float = 100.0,
) -> pd.DataFrame:
    """Random-walk hourly OHLC bars, internally consistent (low <= open/close <= high)."""
    rng = np.random.default_rng(seed)
    n = n_days * 24
    sig = vol_daily / np.sqrt(24)
    rets = rng.normal(drift / 24, sig, n)
    close = p0 * np.exp(np.cumsum(rets))
    open_ = np.concatenate([[p0], close[:-1]])
    wiggle = np.abs(rng.normal(0, sig / 2, n))
    high = np.maximum(open_, close) * (1 + wiggle)
    low = np.minimum(open_, close) * (1 - wiggle)
    idx = pd.date_range(start, periods=n, freq="1h", tz="UTC")
    return pd.DataFrame({"open": open_, "high": high, "low": low, "close": close}, index=idx)


def make_path(prices: list[float] | np.ndarray, start: str = "2020-01-01") -> pd.DataFrame:
    """Hourly bars whose open/close follow `prices` exactly, with tiny high/low wicks."""
    p = np.asarray(prices, dtype=float)
    open_ = np.concatenate([[p[0]], p[:-1]])
    idx = pd.date_range(start, periods=len(p), freq="1h", tz="UTC")
    return pd.DataFrame(
        {
            "open": open_,
            "high": np.maximum(open_, p) * 1.0001,
            "low": np.minimum(open_, p) * 0.9999,
            "close": p,
        },
        index=idx,
    )


@pytest.fixture
def two_assets() -> dict[str, pd.DataFrame]:
    return {
        "BTCUSDT": make_hourly(seed=1, drift=0.002),
        "ETHUSDT": make_hourly(seed=2, drift=0.001, p0=50.0),
    }
