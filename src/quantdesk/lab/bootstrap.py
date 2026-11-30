"""Stationary block bootstrap (Politis and Romano, 1994).

Daily returns are not independent: volatility clusters and crashes come in runs.
Resampling single days would scatter a crash across the sample and make risk look
smaller than it is. Resampling *blocks* (mean length about a week) keeps that structure.

The strategy and its benchmark are resampled with the *same* indices, so every
bootstrap path is a fair like-for-like comparison.

With the optional Rust extension, the per-path work (index path, compounding, the four
statistics) runs in Rust, in parallel. The random draws are still made here, by the
same generator calls in the same order, so both implementations resample identical
paths; `tests/test_native_equivalence.py` checks the statistics match bit for bit.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

from quantdesk._native import Implementation, resolve
from quantdesk.risk.volatility import CRYPTO_PERIODS_PER_YEAR

# Paths per call into the Rust kernel: bounds the memory held by the random draws
# (about 17 bytes per path and day) without changing any result.
_NATIVE_CHUNK = 512


def _draws(
    n: int, mean_block: float, rng: np.random.Generator
) -> tuple[int, np.ndarray, np.ndarray]:
    """The random draws for one path, in the generator order both implementations use."""
    if n < 1 or mean_block < 1:
        raise ValueError("n and mean_block must be at least 1")
    p = 1.0 / mean_block
    first = int(rng.integers(n))
    starts = rng.random(n) < p
    jumps = rng.integers(n, size=n)
    return first, starts, jumps


def stationary_bootstrap_indices(n: int, mean_block: float, rng: np.random.Generator) -> np.ndarray:
    """One path of indices of length n; block lengths are geometric with mean `mean_block`."""
    first, starts, jumps = _draws(n, mean_block, rng)
    return _indices(first, starts, jumps)


def _indices(first: int, starts: np.ndarray, jumps: np.ndarray) -> np.ndarray:
    """The index path for given draws, vectorised.

    Same result as the plain loop
        idx[0] = first
        idx[t] = jumps[t] if starts[t] else (idx[t - 1] + 1) % n
    (tested against it): a block begins at t = 0 and wherever `starts` is true, at
    `first` or `jumps[t]`, and runs on one index at a time, wrapping around at n.
    """
    n = len(starts)
    begins = starts.copy()
    begins[0] = True
    pos = np.flatnonzero(begins)
    base = jumps[pos].astype(np.int64)
    base[0] = first
    block = np.cumsum(begins) - 1
    out: np.ndarray = (base[block] + (np.arange(n) - pos[block])) % n
    return out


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
    # (a 30-calendar-day window: 30 periods of daily data, 1 period of monthly data)
    prob_sharpe_beats_benchmark: float
    prob_cagr_beats_benchmark: float
    prob_loss: float


def _month_window(ppy: int) -> int:
    """Periods in about 30 calendar days: 30 for daily data, 1 for monthly."""
    return max(1, round(30 * ppy / 365))


def _path_stats(r: np.ndarray, ppy: int) -> tuple[float, float, float, float]:
    eq = np.cumprod(1.0 + r)
    years = len(r) / ppy
    cagr = eq[-1] ** (1.0 / years) - 1.0
    sd = r.std(ddof=1)
    sr = 0.0 if sd == 0 else r.mean() / sd * math.sqrt(ppy)
    mdd = float(-np.min(eq / np.maximum.accumulate(eq) - 1.0))
    k = _month_window(ppy)
    m = eq[k:] / eq[:-k] - 1.0 if len(eq) > k else np.array([eq[-1] - 1.0])
    worst_month = float(np.quantile(m, 0.05))
    return float(cagr), float(sr), mdd, worst_month


def _paths_python(
    s: np.ndarray,
    b: np.ndarray,
    n_paths: int,
    mean_block: float,
    rng: np.random.Generator,
    ppy: int,
) -> tuple[np.ndarray, np.ndarray]:
    """Reference: one path at a time."""
    out = np.empty((n_paths, 4))
    bench = np.empty((n_paths, 2))
    for i in range(n_paths):
        idx = stationary_bootstrap_indices(len(s), mean_block, rng)
        out[i] = _path_stats(s[idx], ppy)
        bc, bs, _, _ = _path_stats(b[idx], ppy)
        bench[i] = (bc, bs)
    return out, bench


def _paths_native(
    native: Any,
    s: np.ndarray,
    b: np.ndarray,
    n_paths: int,
    mean_block: float,
    rng: np.random.Generator,
    ppy: int,
) -> tuple[np.ndarray, np.ndarray]:
    """Same draws as the reference, path statistics in Rust, a chunk of paths per call."""
    n = len(s)
    outs, benches = [], []
    for lo in range(0, n_paths, _NATIVE_CHUNK):
        k = min(_NATIVE_CHUNK, n_paths - lo)
        first = np.empty(k, dtype=np.int64)
        starts = np.empty((k, n), dtype=np.bool_)
        jumps = np.empty((k, n), dtype=np.int64)
        for i in range(k):
            first[i], starts[i], jumps[i] = _draws(n, mean_block, rng)
        o, bb = native.bootstrap_path_stats(s, b, first, starts, jumps, ppy)
        outs.append(o)
        benches.append(bb)
    if not outs:
        return np.empty((0, 4)), np.empty((0, 2))
    return np.concatenate(outs), np.concatenate(benches)


def block_bootstrap(
    strategy: pd.Series,
    benchmark: pd.Series,
    n_paths: int = 2000,
    mean_block: float = 7.0,
    seed: int = 7,
    periods_per_year: int = CRYPTO_PERIODS_PER_YEAR,
    implementation: Implementation = "auto",
) -> BootstrapSummary:
    """Bootstrap daily returns of a strategy and benchmark together."""
    df = pd.concat([strategy, benchmark], axis=1, join="inner").dropna()
    if len(df) < 60:
        raise ValueError("need at least 60 aligned daily returns")
    s = np.ascontiguousarray(df.iloc[:, 0].to_numpy(np.float64))
    b = np.ascontiguousarray(df.iloc[:, 1].to_numpy(np.float64))
    rng = np.random.default_rng(seed)
    # the native path statistics use a fixed 30-period window, right only for daily data
    native = resolve(implementation) if _month_window(periods_per_year) == 30 else None
    if native is None:
        out, bench = _paths_python(s, b, n_paths, mean_block, rng, periods_per_year)
    else:
        out, bench = _paths_native(native, s, b, n_paths, mean_block, rng, periods_per_year)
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
