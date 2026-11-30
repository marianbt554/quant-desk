"""Probability of backtest overfitting (PBO), estimated by combinatorially symmetric
cross-validation (CSCV).

The question: if we pick the variant with the best in-sample Sharpe ratio, how often
does it end up in the *bottom half* of the same variants out of sample? A process with
no skill picks a variant whose out-of-sample rank is uniform, so PBO is near its
no-skill baseline: 0.5 for an even number of variants, (N + 1) / 2N for an odd number
(4/7 = 0.571 for seven), because the middle rank has a logit of exactly 0 and counts as
"at or below the median" (`null_pbo`). A real, persistent edge keeps winning out of
sample, so PBO is near 0.

A PBO well above the baseline does *not* by itself show that the selection picks what
will do badly in future. In-sample and out-of-sample are complementary halves of one
fixed history, so when the variants' full-period results are nearly equal, whatever
leads in one half must trail in the other. With a handful of similar variants this
happens often under pure noise: the estimate from one history is very uncertain, so
report it with a bootstrap band (`overfitting.pbo_bootstrap`). Bailey et al. designed
the test for large sets of candidates.

Method (Bailey, Borwein, López de Prado and Zhu 2017, section 2):

1. Put the daily returns of all N variants side by side: a T x N matrix.
2. Cut the rows into S contiguous blocks of (nearly) equal length, S even.
3. For each of the C(S, S/2) ways to choose half the blocks: the chosen half is
   in-sample, the other half out-of-sample. Pick the variant with the best in-sample
   Sharpe and find its relative rank w among all variants out of sample.
4. The logit l = ln(w / (1 - w)) is negative when the pick is below the median out of
   sample. PBO is the share of combinations with l <= 0.

Every block is in-sample in exactly half the combinations and out-of-sample in the
other half, which is the "symmetric" part: no period gets to be only training or only
test, so the result does not depend on a chosen split date.

Reference:
- Bailey, D., Borwein, J., López de Prado, M. and Zhu, Q. (2017). "The Probability of
  Backtest Overfitting." Journal of Computational Finance 20(4).
"""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass, field

import numpy as np
import numpy.typing as npt
from scipy import stats

from quantdesk.risk.volatility import CRYPTO_PERIODS_PER_YEAR

FloatArray = npt.NDArray[np.float64]

# C(24, 12) is 2.7 million combinations: well past the point where more blocks add
# information (each block would be a few weeks of data) and into minutes of runtime.
MAX_SPLITS = 24


@dataclass(frozen=True)
class PBOResult:
    pbo: float  # share of combinations where the in-sample best is at or below the OOS median
    pbo_strict: float  # share where it is strictly below the median (logit < 0)
    n_splits: int  # S, the number of blocks
    n_combinations: int  # C(S, S/2)
    n_strategies: int  # N
    n_obs: int  # T
    logits: FloatArray = field(repr=False)  # one per combination
    oos_rank: FloatArray = field(repr=False)  # relative OOS rank w of the in-sample best
    is_sharpe: FloatArray = field(repr=False)  # in-sample Sharpe of the pick (annualised)
    oos_sharpe: FloatArray = field(repr=False)  # out-of-sample Sharpe of the pick
    chosen: npt.NDArray[np.int64] = field(repr=False)  # column index of each pick
    # Out-of-sample Sharpe regressed on in-sample Sharpe, over combinations: a slope near
    # zero or below means in-sample performance says nothing about out-of-sample.
    degradation_slope: float
    degradation_intercept: float
    prob_oos_loss: float  # share of combinations where the pick's OOS Sharpe is below 0

    @property
    def null_pbo(self) -> float:
        """The PBO expected with no skill at all, for this number of variants."""
        return null_pbo(self.n_strategies)

    @property
    def median_logit(self) -> float:
        return float(np.median(self.logits))

    def chosen_share(self) -> FloatArray:
        """How often each variant was the in-sample best, as a share of combinations."""
        counts = np.bincount(self.chosen, minlength=self.n_strategies)
        return counts.astype(np.float64) / self.n_combinations


def null_pbo(n_strategies: int) -> float:
    """PBO of a selector with no skill: P(uniform rank r of N has r / (N + 1) <= 1/2).

    That is floor((N + 1) / 2) / N: exactly 0.5 for even N, (N + 1) / 2N for odd N.
    """
    if n_strategies < 2:
        raise ValueError("PBO needs at least two variants")
    return ((n_strategies + 1) // 2) / n_strategies


def block_bounds(n_obs: int, n_blocks: int) -> list[tuple[int, int]]:
    """Contiguous [start, stop) row ranges, as equal as possible (NumPy array_split rule).

    The first `n_obs % n_blocks` blocks are one row longer. Nothing is dropped.
    """
    if n_blocks < 1:
        raise ValueError("n_blocks must be at least 1")
    if n_obs < n_blocks:
        raise ValueError(f"cannot cut {n_obs} rows into {n_blocks} blocks")
    base, extra = divmod(n_obs, n_blocks)
    out = []
    start = 0
    for b in range(n_blocks):
        stop = start + base + (1 if b < extra else 0)
        out.append((start, stop))
        start = stop
    return out


def _block_moments(
    returns: FloatArray, bounds: list[tuple[int, int]]
) -> tuple[FloatArray, FloatArray, FloatArray]:
    """Per block and column: row count, sum and sum of squares of the *centred* returns.

    Centring each column on its full-sample mean first keeps the sum-of-squares formula
    for the variance accurate (it is shift-invariant mathematically, not numerically).
    """
    centred = returns - returns.mean(axis=0, keepdims=True)
    n = np.array([stop - start for start, stop in bounds], dtype=np.float64)
    s1 = np.stack([centred[a:b].sum(axis=0) for a, b in bounds])
    s2 = np.stack([(centred[a:b] ** 2).sum(axis=0) for a, b in bounds])
    return n, s1, s2


def _sharpe_from_moments(
    n: FloatArray, s1: FloatArray, s2: FloatArray, shift: FloatArray, periods_per_year: int
) -> FloatArray:
    """Annualised Sharpe (mean / sample std, zero risk-free rate) from summed moments.

    `n` has shape (C,), `s1` and `s2` (C, N). Same definition as `metrics.sharpe_ratio`;
    a zero-variance column gets a Sharpe of 0, as there.
    """
    nn = n[:, None]
    mean_c = s1 / nn
    var = (s2 - s1 * mean_c) / (nn - 1.0)
    sd = np.sqrt(np.maximum(var, 0.0))
    mean = mean_c + shift[None, :]
    with np.errstate(divide="ignore", invalid="ignore"):
        sr = np.where(sd > 0, mean / sd, 0.0)
    return np.asarray(sr * math.sqrt(periods_per_year), dtype=np.float64)


def pbo_cscv(
    returns: npt.ArrayLike,
    n_splits: int = 16,
    periods_per_year: int = CRYPTO_PERIODS_PER_YEAR,
) -> PBOResult:
    """Probability of backtest overfitting of "pick the best in-sample Sharpe".

    `returns` is a T x N array of per-period returns, one column per variant, every
    variant that was tried (leaving out the bad ones would understate PBO). Ties in
    the in-sample best go to the first column; ties out of sample get their average
    rank.
    """
    m = np.asarray(returns, dtype=np.float64)
    if m.ndim != 2:
        raise ValueError("returns must be a 2-D array: rows are periods, columns variants")
    t, n_strat = m.shape
    if n_strat < 2:
        raise ValueError("PBO needs at least two variants: it measures a choice between them")
    if not np.isfinite(m).all():
        raise ValueError("returns contain NaN or infinite values")
    if n_splits < 2 or n_splits % 2:
        raise ValueError("n_splits must be an even number, at least 2")
    if n_splits > MAX_SPLITS:
        raise ValueError(f"n_splits above {MAX_SPLITS} is not supported")
    bounds = block_bounds(t, n_splits)
    if min(b - a for a, b in bounds) < 2:
        raise ValueError("each block needs at least two rows")

    shift = m.mean(axis=0)
    n_b, s1_b, s2_b = _block_moments(m, bounds)

    combos = np.array(list(itertools.combinations(range(n_splits), n_splits // 2)))
    mask = np.zeros((len(combos), n_splits), dtype=np.float64)
    np.put_along_axis(mask, combos, 1.0, axis=1)
    out_mask = 1.0 - mask

    is_sr = _sharpe_from_moments(mask @ n_b, mask @ s1_b, mask @ s2_b, shift, periods_per_year)
    oos_sr = _sharpe_from_moments(
        out_mask @ n_b, out_mask @ s1_b, out_mask @ s2_b, shift, periods_per_year
    )

    chosen = np.argmax(is_sr, axis=1).astype(np.int64)
    rows = np.arange(len(combos))
    # rank 1 = worst, N = best; ties share their average rank
    ranks = stats.rankdata(oos_sr, method="average", axis=1)
    w = ranks[rows, chosen] / (n_strat + 1.0)
    logits = np.log(w / (1.0 - w))

    is_pick = is_sr[rows, chosen]
    oos_pick = oos_sr[rows, chosen]
    if np.ptp(is_pick) > 0:
        slope, intercept = np.polyfit(is_pick, oos_pick, 1)
    else:  # the same pick with the same in-sample value every time: no slope to fit
        slope, intercept = float("nan"), float(np.mean(oos_pick))

    return PBOResult(
        pbo=float(np.mean(logits <= 0.0)),
        pbo_strict=float(np.mean(logits < 0.0)),
        n_splits=n_splits,
        n_combinations=len(combos),
        n_strategies=n_strat,
        n_obs=t,
        logits=logits,
        oos_rank=w,
        is_sharpe=is_pick,
        oos_sharpe=oos_pick,
        chosen=chosen,
        degradation_slope=float(slope),
        degradation_intercept=float(intercept),
        prob_oos_loss=float(np.mean(oos_pick < 0.0)),
    )
