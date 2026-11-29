"""Stationary block bootstrap (Politis and Romano, 1994).

Daily returns are not independent: volatility clusters and crashes come in runs.
Resampling single days would scatter a crash across the sample and make risk look
smaller than it is. Resampling *blocks* (mean length about a week) keeps that structure.

The strategy and its benchmark are resampled with the *same* indices, so every
bootstrap path is a fair like-for-like comparison.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import pandas as pd

from quantdesk.risk.volatility import CRYPTO_PERIODS_PER_YEAR


def stationary_bootstrap_indices(n: int, mean_block: float, rng: np.random.Generator) -> np.ndarray:
    """One path of indices of length n; block lengths are geometric with mean `mean_block`."""
    if n < 1 or mean_block < 1:
        raise ValueError("n and mean_block must be at least 1")
    p = 1.0 / mean_block
    idx = np.empty(n, dtype=np.int64)
    idx[0] = rng.integers(n)
    starts = rng.random(n) < p
    jumps = rng.integers(n, size=n)
    for t in range(1, n):
        idx[t] = jumps[t] if starts[t] else (idx[t - 1] + 1) % n  # wrap around (circular)
    return idx


@dataclass(frozen=True)
class BootstrapSummary:
    n_paths: int
    mean_block_days: float
    cagr_p05: float
    cagr_p50: float
    cagr_p95: float
    sharpe_p05: float
    sharpe_p50: float
    sharpe_p95: float
    max_dd_p50: float
    max_dd_p95: float
    worst_month_p05: float  # 1-in-20 worst 30-day return across paths (median path)
    prob_sharpe_beats_benchmark: float
    prob_cagr_beats_benchmark: float
    prob_loss: float


def _path_stats(r: np.ndarray, ppy: int) -> tuple[float, float, float, float]:
    eq = np.cumprod(1.0 + r)
    years = len(r) / ppy
    cagr = eq[-1] ** (1.0 / years) - 1.0
    sd = r.std(ddof=1)
    sr = 0.0 if sd == 0 else r.mean() / sd * math.sqrt(ppy)
    mdd = float(-np.min(eq / np.maximum.accumulate(eq) - 1.0))
    m = eq[30:] / eq[:-30] - 1.0 if len(eq) > 30 else np.array([eq[-1] - 1.0])
    worst_month = float(np.quantile(m, 0.05))
    return float(cagr), float(sr), mdd, worst_month


def block_bootstrap(
    strategy: pd.Series,
    benchmark: pd.Series,
    n_paths: int = 2000,
    mean_block: float = 7.0,
    seed: int = 7,
    periods_per_year: int = CRYPTO_PERIODS_PER_YEAR,
) -> BootstrapSummary:
    """Bootstrap daily returns of a strategy and benchmark together."""
    df = pd.concat([strategy, benchmark], axis=1, join="inner").dropna()
    if len(df) < 60:
        raise ValueError("need at least 60 aligned daily returns")
    s, b = df.iloc[:, 0].to_numpy(), df.iloc[:, 1].to_numpy()
    rng = np.random.default_rng(seed)
    out = np.empty((n_paths, 4))
    bench = np.empty((n_paths, 2))
    for i in range(n_paths):
        idx = stationary_bootstrap_indices(len(s), mean_block, rng)
        out[i] = _path_stats(s[idx], periods_per_year)
        bc, bs, _, _ = _path_stats(b[idx], periods_per_year)
        bench[i] = (bc, bs)
    q = np.quantile
    return BootstrapSummary(
        n_paths=n_paths,
        mean_block_days=mean_block,
        cagr_p05=float(q(out[:, 0], 0.05)),
        cagr_p50=float(q(out[:, 0], 0.50)),
        cagr_p95=float(q(out[:, 0], 0.95)),
        sharpe_p05=float(q(out[:, 1], 0.05)),
        sharpe_p50=float(q(out[:, 1], 0.50)),
        sharpe_p95=float(q(out[:, 1], 0.95)),
        max_dd_p50=float(q(out[:, 2], 0.50)),
        max_dd_p95=float(q(out[:, 2], 0.95)),
        worst_month_p05=float(q(out[:, 3], 0.50)),
        prob_sharpe_beats_benchmark=float(np.mean(out[:, 1] > bench[:, 1])),
        prob_cagr_beats_benchmark=float(np.mean(out[:, 0] > bench[:, 0])),
        prob_loss=float(np.mean(out[:, 0] < 0)),
    )
