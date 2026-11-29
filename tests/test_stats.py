from __future__ import annotations

import itertools
import math

import numpy as np
import pandas as pd
import pytest

from quantdesk.lab import bootstrap as bs
from quantdesk.lab.bootstrap import block_bootstrap, stationary_bootstrap_indices
from quantdesk.lab.metrics import performance, sharpe_ratio
from quantdesk.lab.stats import (
    deflated_sharpe,
    expected_max_sharpe,
    holm_bonferroni,
    probabilistic_sharpe,
)


def test_sharpe_ratio_annualisation() -> None:
    rng = np.random.default_rng(0)
    r = pd.Series(rng.normal(0.001, 0.01, 100_000))
    assert sharpe_ratio(r, 365) == pytest.approx(0.1 * math.sqrt(365), rel=0.05)


def test_performance_on_steady_growth() -> None:
    idx = pd.date_range("2020-01-01", periods=366, freq="D")
    eq = pd.Series(100 * 1.001 ** np.arange(366), index=idx)
    p = performance(eq)
    assert p.cagr == pytest.approx(1.001**365 - 1, rel=1e-6)
    assert p.max_drawdown == pytest.approx(0.0)


def test_psr_is_half_at_benchmark() -> None:
    assert probabilistic_sharpe(0.1, 0.1, 1000) == pytest.approx(0.5)


def test_psr_grows_with_sample_size() -> None:
    assert probabilistic_sharpe(0.05, 0.0, 2000) > probabilistic_sharpe(0.05, 0.0, 200)


def test_fat_tails_lower_psr() -> None:
    normal = probabilistic_sharpe(0.05, 0.0, 1000, skew=0.0, kurtosis=3.0)
    fat = probabilistic_sharpe(0.05, 0.0, 1000, skew=-1.0, kurtosis=10.0)
    assert fat < normal


def test_expected_max_sharpe_rises_with_trials() -> None:
    v = 0.0025
    assert expected_max_sharpe(1, v) == 0.0
    vals = [expected_max_sharpe(n, v) for n in (2, 10, 100, 1000)]
    assert all(a < b for a, b in itertools.pairwise(vals))


def test_expected_max_sharpe_matches_simulation() -> None:
    rng = np.random.default_rng(1)
    n, sd = 50, 0.05
    sims = rng.normal(0, sd, size=(20_000, n)).max(axis=1).mean()
    assert expected_max_sharpe(n, sd**2) == pytest.approx(sims, rel=0.05)


def test_deflated_sharpe_penalises_many_trials() -> None:
    sr = 0.06
    one = deflated_sharpe(sr, 1500, [sr])
    rng = np.random.default_rng(2)
    many = deflated_sharpe(sr, 1500, [sr, *rng.normal(0, 0.03, 99)])
    assert many < one


def test_holm_bonferroni() -> None:
    # m=3: thresholds 0.0167, 0.025, 0.05 in order of p
    assert holm_bonferroni([0.01, 0.04, 0.02]) == [True, True, True]
    assert holm_bonferroni([0.01, 0.04, 0.03]) == [True, False, False]
    assert holm_bonferroni([0.01, 0.04, 0.2]) == [True, False, False]
    assert holm_bonferroni([0.02, 0.02, 0.02]) == [False, False, False]


def test_bootstrap_indices_shape_and_range() -> None:
    rng = np.random.default_rng(3)
    idx = stationary_bootstrap_indices(500, 7.0, rng)
    assert idx.shape == (500,) and idx.min() >= 0 and idx.max() < 500


def test_bootstrap_mean_block_length() -> None:
    rng = np.random.default_rng(4)
    idx = stationary_bootstrap_indices(200_000, 7.0, rng)
    breaks = np.sum(np.diff(idx) != 1)
    assert 200_000 / (breaks + 1) == pytest.approx(7.0, rel=0.05)


def test_block_bootstrap_identical_series_ties() -> None:
    rng = np.random.default_rng(5)
    idx = pd.date_range("2020-01-01", periods=400, freq="D")
    r = pd.Series(rng.normal(0.001, 0.02, 400), index=idx)
    s = block_bootstrap(r, r, n_paths=200)
    assert s.prob_sharpe_beats_benchmark == 0.0  # strictly greater never happens on ties
    assert s.cagr_p05 <= s.cagr_p50 <= s.cagr_p95


def test_block_bootstrap_detects_clearly_better_strategy() -> None:
    rng = np.random.default_rng(6)
    idx = pd.date_range("2020-01-01", periods=1000, freq="D")
    bench = pd.Series(rng.normal(0.0, 0.03, 1000), index=idx)
    strat = bench * 0.5 + 0.002
    s = block_bootstrap(strat, bench, n_paths=300)
    assert s.prob_sharpe_beats_benchmark > 0.95


def test_vectorised_indices_match_the_plain_loop() -> None:
    def loop(first: int, starts: np.ndarray, jumps: np.ndarray) -> np.ndarray:
        n = len(starts)
        idx = np.empty(n, dtype=np.int64)
        idx[0] = first
        for t in range(1, n):
            idx[t] = jumps[t] if starts[t] else (idx[t - 1] + 1) % n
        return idx

    rng = np.random.default_rng(21)
    for n in (1, 2, 3, 10, 365, 1762):
        for mean_block in (1.0, 1.5, 7.0, 50.0):
            first, starts, jumps = bs._draws(n, mean_block, rng)
            assert np.array_equal(bs._indices(first, starts, jumps), loop(first, starts, jumps))
