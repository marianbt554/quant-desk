"""Combinatorial purged cross-validation (CPCV).

A single development/holdout split gives one out-of-sample history, so one number with
no idea of its spread. CPCV cuts the history into N contiguous groups, uses every
choice of k groups as the test set (C(N, k) splits), trains on the rest, and stitches
the test pieces back into C(N-1, k-1) complete out-of-sample histories ("paths"). Each
path covers the whole period, and on each one every day was predicted by a model that
did not train on that day.

Two guards keep training data from leaking into the test set:

- **Purging.** If the outcome attached to day i depends on days i to i + h (a label
  horizon h, such as a 5-day forward return), a training day within h days of a test
  day shares information with it. Those training days are removed.
- **Embargo.** Returns are serially dependent (volatility clusters, positions persist),
  so the days just *after* a test block still carry information about it. A further
  `embargo` days after each test block are removed from training. As in López de
  Prado, the embargo is one-sided; with a purge of 0 the days just *before* a test block
  stay in training, although volatility clustering works in both directions. For a
  choice between fixed rules the effect is small.

Only training rows are removed; every test row is kept, so paths are complete.

"Training" here can be fitting a parameter, or, as in this lab, choosing among
pre-registered variants: `select_best` measures what the honest out-of-sample result of
"run all variants, keep the best in-sample one" would have been.

Reference:
- López de Prado, M. (2018). *Advances in Financial Machine Learning*, Wiley.
  Chapter 7 (purging and embargo) and chapter 12 (CPCV).
"""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass, field

import numpy as np
import numpy.typing as npt

from quantdesk.lab.pbo import block_bounds
from quantdesk.risk.volatility import CRYPTO_PERIODS_PER_YEAR

IntArray = npt.NDArray[np.int64]
FloatArray = npt.NDArray[np.float64]


@dataclass(frozen=True)
class CPCVSplit:
    test_groups: tuple[int, ...]
    train: IntArray = field(repr=False)  # row positions used for training
    test: IntArray = field(repr=False)  # row positions tested
    removed: IntArray = field(repr=False)  # rows purged or embargoed from training


def n_paths(n_groups: int, n_test_groups: int) -> int:
    """Number of complete out-of-sample paths: k/N x C(N, k) = C(N-1, k-1)."""
    return math.comb(n_groups - 1, n_test_groups - 1)


def _check(n_groups: int, n_test_groups: int) -> None:
    if n_groups < 2:
        raise ValueError("n_groups must be at least 2")
    if not 1 <= n_test_groups < n_groups:
        raise ValueError("n_test_groups must be between 1 and n_groups - 1")


def cpcv_splits(
    n_obs: int,
    n_groups: int,
    n_test_groups: int,
    purge: int = 0,
    embargo: int = 0,
) -> list[CPCVSplit]:
    """All C(n_groups, n_test_groups) train/test splits of `n_obs` time-ordered rows.

    `purge` is the label horizon h in rows: row i's outcome depends on rows i to i + h.
    A training row is removed if it lies within h rows of any test row, before or after.
    `embargo` removes a further number of rows after each test block.
    """
    _check(n_groups, n_test_groups)
    if purge < 0 or embargo < 0:
        raise ValueError("purge and embargo must be non-negative")
    bounds = block_bounds(n_obs, n_groups)
    rows = np.arange(n_obs, dtype=np.int64)
    out = []
    for groups in itertools.combinations(range(n_groups), n_test_groups):
        is_test = np.zeros(n_obs, dtype=bool)
        for g in groups:
            a, b = bounds[g]
            is_test[a:b] = True
        # row i is off limits for training if a test row j has j - purge <= i <= j + purge
        # + embargo, i.e. if any test row lies in [i - purge - embargo, i + purge]
        csum = np.concatenate([[0], np.cumsum(is_test, dtype=np.int64)])
        lo = np.clip(rows - purge - embargo, 0, n_obs)
        hi = np.clip(rows + purge + 1, 0, n_obs)
        near_test = (csum[hi] - csum[lo]) > 0
        train = rows[~near_test]
        removed = rows[near_test & ~is_test]
        out.append(CPCVSplit(groups, train, rows[is_test], removed))
    return out


def cpcv_paths(n_groups: int, n_test_groups: int) -> list[list[int]]:
    """Which split supplies each group on each path.

    Returns `paths[p][g]`: the index (into `cpcv_splits` order) of the split whose test
    set provides group g on path p. Every group is tested in C(N-1, k-1) splits, and the
    p-th of those goes to path p, so each (split, test group) pair is used exactly once.
    """
    _check(n_groups, n_test_groups)
    combos = list(itertools.combinations(range(n_groups), n_test_groups))
    per_group: list[list[int]] = [[] for _ in range(n_groups)]
    for s, groups in enumerate(combos):
        for g in groups:
            per_group[g].append(s)
    k = n_paths(n_groups, n_test_groups)
    return [[per_group[g][p] for g in range(n_groups)] for p in range(k)]


def _sharpe(r: FloatArray, periods_per_year: int) -> FloatArray:
    """Annualised Sharpe of each column (zero risk-free rate), as `metrics.sharpe_ratio`."""
    sd = r.std(axis=0, ddof=1)
    mean = r.mean(axis=0)
    with np.errstate(divide="ignore", invalid="ignore"):
        sr = np.where(sd > 0, mean / sd, 0.0)
    return np.asarray(sr * math.sqrt(periods_per_year), dtype=np.float64)


@dataclass(frozen=True)
class CPCVResult:
    n_groups: int
    n_test_groups: int
    purge: int
    embargo: int
    n_splits: int
    n_paths: int
    path_sharpe: FloatArray  # annualised Sharpe of each complete out-of-sample path
    path_returns: FloatArray = field(repr=False)  # n_paths x T
    chosen: IntArray = field(repr=False)  # column picked in each split
    train_sharpe: FloatArray = field(repr=False)  # in-sample Sharpe of each split's pick
    min_train_rows: int = 0

    def quantile(self, q: float) -> float:
        return float(np.quantile(self.path_sharpe, q))

    def share_at_or_below(self, x: float) -> float:
        return float(np.mean(self.path_sharpe <= x))


def select_best(
    returns: npt.ArrayLike,
    n_groups: int = 10,
    n_test_groups: int = 2,
    purge: int = 0,
    embargo: int = 0,
    periods_per_year: int = CRYPTO_PERIODS_PER_YEAR,
    pick: str = "best",
) -> CPCVResult:
    """CPCV of the procedure "keep the variant with the best training Sharpe".

    `returns` is a T x N array of per-period returns, one column per variant. On each
    split the variant with the best Sharpe on the (purged, embargoed) training rows is
    chosen, and its returns on the test groups are what that split contributes to the
    paths. Ties go to the first column.

    `pick="worst"` keeps the variant with the *worst* training Sharpe instead. It is a
    control, not a rule: test groups are the fixed history minus the training rows, so
    when the variants' full-period results are close, the training loser is pushed up
    out of sample by construction. If "worst" scores above every variant, the gap
    between "best" and the variants is mostly that mirror image, not a real cost of
    choosing.
    """
    if pick not in ("best", "worst"):
        raise ValueError('pick must be "best" or "worst"')
    m = np.asarray(returns, dtype=np.float64)
    if m.ndim != 2 or m.shape[1] < 1:
        raise ValueError("returns must be a 2-D array with at least one column")
    if not np.isfinite(m).all():
        raise ValueError("returns contain NaN or infinite values")
    t = m.shape[0]
    splits = cpcv_splits(t, n_groups, n_test_groups, purge, embargo)
    min_train = min(len(s.train) for s in splits)
    if min_train < 2:
        raise ValueError("purge and embargo leave fewer than two training rows")
    chosen = np.empty(len(splits), dtype=np.int64)
    train_sr = np.empty(len(splits), dtype=np.float64)
    for i, s in enumerate(splits):
        sr = _sharpe(m[s.train], periods_per_year)
        chosen[i] = int(np.argmax(sr) if pick == "best" else np.argmin(sr))
        train_sr[i] = sr[chosen[i]]

    bounds = block_bounds(t, n_groups)
    paths = cpcv_paths(n_groups, n_test_groups)
    path_returns = np.empty((len(paths), t), dtype=np.float64)
    for p, path in enumerate(paths):
        for g, split_idx in enumerate(path):
            a, b = bounds[g]
            path_returns[p, a:b] = m[a:b, int(chosen[split_idx])]
    path_sr = _sharpe(path_returns.T, periods_per_year)

    return CPCVResult(
        n_groups=n_groups,
        n_test_groups=n_test_groups,
        purge=purge,
        embargo=embargo,
        n_splits=len(splits),
        n_paths=len(paths),
        path_sharpe=path_sr,
        path_returns=path_returns,
        chosen=chosen,
        train_sharpe=train_sr,
        min_train_rows=min_train,
    )
