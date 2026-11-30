"""The overfitting check: CPCV and PBO over every variant in the trial log.

This joins the two methods to the lab's records. Its main job is to make the honest
input the only possible input:

- **Every logged trial must be in the matrix.** PBO and CPCV measure the act of choosing
  among variants, so leaving the bad ones out would make the choice look safer than it
  was. `trial_returns` refuses a returns table that is missing any distinct trial the
  log holds for the period, or that holds a column the log has never seen.
- **The returns must be the logged runs.** Each column's Sharpe ratio and length are
  checked against its trial-log record, so returns from different code or data cannot
  be passed off as the logged trial.
- **Only the trials of one study.** Two studies can share a period name ("dev"), so
  trials are also matched on `trial_log.study_key`.
- **The settings are fixed in code before a result is seen** (`REGISTERED`), and git
  shows the order. Trying several settings and reporting the kindest would be the same
  mistake this check exists to catch. Git shows the order of commits, not that nothing
  ran before the first one, so this is a commitment, not a proof.
"""

from __future__ import annotations

import json
import math
from collections import defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from quantdesk.lab.bootstrap import stationary_bootstrap_indices
from quantdesk.lab.cpcv import CPCVResult, select_best
from quantdesk.lab.metrics import sharpe_ratio
from quantdesk.lab.pbo import PBOResult, pbo_cscv
from quantdesk.lab.trial_log import TrialLog
from quantdesk.risk.volatility import CRYPTO_PERIODS_PER_YEAR


class TrialCoverageError(ValueError):
    """The returns table does not match the trial log."""


@dataclass(frozen=True)
class OverfitConfig:
    pbo_splits: int = 16  # S: C(16, 8) = 12,870 in/out combinations
    cpcv_groups: int = 10  # N groups ...
    cpcv_test_groups: int = 2  # ... k of them tested at a time: 45 splits, 9 paths
    purge_days: int = 0  # label horizon: a day's return depends on that day only
    embargo_days: int = 20  # after each test block, about four trading weeks


# Registered before the first PBO or CPCV result on real data. Changing it later is a
# new test and has to be reported as one.
REGISTERED = OverfitConfig()


@dataclass(frozen=True)
class UncertaintyConfig:
    bootstrap_paths: int = 200  # resampled histories for the PBO band
    mean_block_days: int = 20  # stationary bootstrap, about four trading weeks
    seed: int = 0


# Added after the first real run, in review: a band around PBO and the pick-worst CPCV
# control. They do not change PBO or the CPCV paths; they say how far to trust them.
ADDED_AFTER_FIRST_RUN = UncertaintyConfig()


@dataclass(frozen=True)
class PBOBand:
    p05: float
    p50: float
    p95: float
    n_paths: int
    mean_block_days: int


def pbo_bootstrap(
    returns: np.ndarray,
    n_splits: int,
    config: UncertaintyConfig = ADDED_AFTER_FIRST_RUN,
    periods_per_year: int = CRYPTO_PERIODS_PER_YEAR,
) -> PBOBand:
    """How much PBO moves across histories resampled from this one.

    Rows (days) are resampled with a stationary block bootstrap, the same indices for
    every variant, so correlations between variants and volatility clusters are kept.
    PBO from a single history of a few similar variants is very uncertain; this band
    shows how much.
    """
    rng = np.random.default_rng(config.seed)
    t = returns.shape[0]
    vals = np.empty(config.bootstrap_paths, dtype=np.float64)
    for i in range(config.bootstrap_paths):
        idx = stationary_bootstrap_indices(t, config.mean_block_days, rng)
        vals[i] = pbo_cscv(returns[idx], n_splits, periods_per_year).pbo
    p05, p50, p95 = np.percentile(vals, [5, 50, 95])
    return PBOBand(
        float(p05), float(p50), float(p95), config.bootstrap_paths, config.mean_block_days
    )


def trial_returns(
    log: TrialLog,
    returns: pd.DataFrame,
    period: str,
    *,
    study: str,
    rtol: float = 1e-9,
    periods_per_year: int = CRYPTO_PERIODS_PER_YEAR,
) -> pd.DataFrame:
    """The returns of every distinct trial of `study` logged for `period`, checked
    against the log (`study` is a `trial_log.study_key`).

    `returns` holds one column of per-period returns per variant, named as in the log.
    The result has the log's trials in the order they were first tested.

    `periods_per_year` must be the one the logged Sharpe ratios were annualised with.

    `rtol` is the allowed relative difference between a column's Sharpe ratio and the
    logged one. Returns straight from a study match to rounding error; equity read back
    from `equity.csv`, which is rounded to cents, moves a Sharpe ratio by about 1e-6.
    """
    trials = log.latest_trials(period, study=study)
    if not trials:
        raise TrialCoverageError(f"the trial log has no {period} trials for study {study}")
    hashes_by_name: dict[str, list[str]] = defaultdict(list)
    for h, rec in trials.items():
        hashes_by_name[rec.variant].append(h)

    problems: list[str] = []
    unlogged = sorted(set(returns.columns) - set(hashes_by_name))
    if unlogged:
        problems.append(f"columns not in the trial log for study {study}: {', '.join(unlogged)}")
    for name, hashes in hashes_by_name.items():
        if name not in returns.columns:
            problems.append(f"no returns for logged trial {name} ({', '.join(hashes)})")
        elif len(hashes) > 1:
            # one name, several specs: the column can only be the latest of them
            problems.append(
                f"{name} was logged with {len(hashes)} different specs ({', '.join(hashes)}); "
                "returns are needed for each of them"
            )
    if problems:
        raise TrialCoverageError("; ".join(problems))

    cols = []
    for h, rec in trials.items():
        r = returns[rec.variant].dropna()
        sr = sharpe_ratio(r, periods_per_year)
        if len(r) != rec.n_obs or not math.isclose(sr, rec.sharpe_annual, rel_tol=rtol):
            raise TrialCoverageError(
                f"returns for {rec.variant} ({h}) do not match its logged run: "
                f"{len(r)} days and Sharpe {sr:.6f} here, {rec.n_obs} days and Sharpe "
                f"{rec.sharpe_annual:.6f} in the log; re-run the study"
            )
        cols.append(rec.variant)
    out = returns[cols]
    if out.isna().to_numpy().any():
        raise TrialCoverageError("trial returns do not cover the same days")
    return out


@dataclass(frozen=True)
class OverfitReport:
    period: str
    start: pd.Timestamp
    end: pd.Timestamp
    variants: list[str]
    full_sample_sharpe: dict[str, float]
    benchmark_sharpe: dict[str, float]
    primary: str | None
    config: OverfitConfig
    pbo: PBOResult
    cpcv: CPCVResult
    pbo_band: PBOBand
    cpcv_worst: CPCVResult  # control: keep the *worst* training Sharpe on each split
    uncertainty: UncertaintyConfig
    obs_unit: str = "days"  # what one row is: "days" or "months"


def run_overfit_check(
    returns: pd.DataFrame,
    period: str,
    benchmark_returns: pd.DataFrame | None = None,
    primary: str | None = None,
    config: OverfitConfig = REGISTERED,
    periods_per_year: int = CRYPTO_PERIODS_PER_YEAR,
    uncertainty: UncertaintyConfig = ADDED_AFTER_FIRST_RUN,
    obs_unit: str = "days",
) -> OverfitReport:
    """PBO and CPCV of "pick the best Sharpe" over `returns` (already checked by
    `trial_returns`)."""
    m = returns.to_numpy(dtype=np.float64)
    pbo = pbo_cscv(m, n_splits=config.pbo_splits, periods_per_year=periods_per_year)

    def cpcv_of(pick: str) -> CPCVResult:
        return select_best(
            m,
            n_groups=config.cpcv_groups,
            n_test_groups=config.cpcv_test_groups,
            purge=config.purge_days,
            embargo=config.embargo_days,
            periods_per_year=periods_per_year,
            pick=pick,
        )

    cpcv = cpcv_of("best")
    cpcv_worst = cpcv_of("worst")
    band = pbo_bootstrap(m, config.pbo_splits, uncertainty, periods_per_year)
    bench = benchmark_returns if benchmark_returns is not None else pd.DataFrame()
    return OverfitReport(
        period=period,
        start=pd.Timestamp(returns.index[0]),
        end=pd.Timestamp(returns.index[-1]),
        variants=list(returns.columns),
        full_sample_sharpe={str(c): sharpe_ratio(returns[c], periods_per_year) for c in returns},
        benchmark_sharpe={
            str(c): sharpe_ratio(bench[c].loc[returns.index], periods_per_year) for c in bench
        },
        primary=primary,
        config=config,
        pbo=pbo,
        cpcv=cpcv,
        pbo_band=band,
        cpcv_worst=cpcv_worst,
        uncertainty=uncertainty,
        obs_unit=obs_unit,
    )


def _verdict(pbo: float, null: float) -> str:
    """Plain-language reading of PBO against its no-skill baseline `null`."""
    if pbo < 0.2:
        return "low: the in-sample best tends to stay above the median out of sample"
    if pbo < null - 0.1:
        return "moderate: some sign that the in-sample best stays ahead out of sample"
    if pbo <= null + 0.15:
        return "about the no-skill baseline: choosing by backtest adds nothing"
    return (
        "above the no-skill baseline: the in-sample best usually ranks in the bottom half "
        "out of sample. With few, similar variants this also happens often under pure "
        "noise, so read it with the bootstrap band and the pick-worst control below"
    )


def to_markdown(r: OverfitReport) -> str:
    p, c, cfg = r.pbo, r.cpcv, r.config
    u = r.obs_unit
    freq = {"days": "Daily", "months": "Monthly"}.get(u, u.capitalize())
    lines = [
        f"# Overfitting check: {r.period} period",
        "",
        f"{freq} returns {r.start:%Y-%m-%d} to {r.end:%Y-%m-%d} ({p.n_obs} {u}) of all "
        f"{p.n_strategies} distinct trials in the trial log for this period, checked "
        "against the log. The question is not whether one rule is good, but whether "
        "*choosing the best-looking rule* from this set would have held up.",
        "",
        "## Probability of backtest overfitting (CSCV)",
        "",
        f"The {p.n_obs} {u} are cut into {p.n_splits} blocks. For each of the "
        f"{p.n_combinations:,} ways to pick half of them as in-sample, the variant with "
        "the best in-sample Sharpe is found and ranked out of sample.",
        "",
        f"- **PBO: {p.pbo:.2f}** ({_verdict(p.pbo, p.null_pbo)}).",
        f"- No-skill baseline for {p.n_strategies} variants: {p.null_pbo:.2f}."
        + (
            " With an odd number of variants the middle rank has a logit of exactly 0 and "
            f"counts as at or below the median; strictly below the median: {p.pbo_strict:.2f}."
            if p.n_strategies % 2
            else ""
        ),
        f"- Bootstrap band ({r.pbo_band.n_paths} histories resampled in blocks of about "
        f"{r.pbo_band.mean_block_days} {u}): {r.pbo_band.p05:.2f} to {r.pbo_band.p95:.2f} "
        f"(5th to 95th percentile), median {r.pbo_band.p50:.2f}.",
        f"- Median logit of the pick's out-of-sample rank: {p.median_logit:.2f} "
        "(0 is the median; negative is the bottom half).",
        f"- Out-of-sample Sharpe on in-sample Sharpe of the pick, across combinations: slope "
        f"{p.degradation_slope:.2f}, intercept {p.degradation_intercept:.2f}. In-sample and "
        "out-of-sample are complementary halves of one history, so for any single variant "
        "a better half means a worse other half: a slope near -1 is partly built in, and "
        "PBO is the number to read.",
        f"- Share of combinations where the pick lost money out of sample: {p.prob_oos_loss:.2f}.",
        "",
        "| Variant | Full-period Sharpe | Picked as in-sample best |",
        "| --- | --- | --- |",
    ]
    share = p.chosen_share()
    for i, v in enumerate(r.variants):
        mark = " (primary)" if v == r.primary else ""
        lines.append(f"| {v}{mark} | {r.full_sample_sharpe[v]:.2f} | {share[i] * 100:.0f}% |")
    lines += [
        "",
        "## Combinatorial purged cross-validation",
        "",
        f"{cfg.cpcv_groups} groups, {cfg.cpcv_test_groups} tested at a time: {c.n_splits} "
        f"splits stitched into {c.n_paths} complete out-of-sample paths. Purge "
        f"{c.purge} {u}, embargo {c.embargo} {u} after each test block (the smallest "
        f"training set kept {c.min_train_rows} {u}). On each split the variant with the "
        "best training Sharpe is kept; each path is what that procedure earned on "
        f"{u} it never trained on.",
        "",
        "| Statistic | Value |",
        "| --- | --- |",
        f"| Path Sharpe, minimum | {float(np.min(c.path_sharpe)):.2f} |",
        f"| Path Sharpe, median | {c.quantile(0.5):.2f} |",
        f"| Path Sharpe, maximum | {float(np.max(c.path_sharpe)):.2f} |",
        f"| Best full-period Sharpe of any variant (chosen with hindsight) | "
        f"{max(r.full_sample_sharpe.values()):.2f} |",
        f"| Worst full-period Sharpe of any variant | {min(r.full_sample_sharpe.values()):.2f} |",
        f"| Control, keep the *worst* training Sharpe: path median | "
        f"{r.cpcv_worst.quantile(0.5):.2f} |",
        f"| Control, keep the worst training Sharpe: path range | "
        f"{float(np.min(r.cpcv_worst.path_sharpe)):.2f} to "
        f"{float(np.max(r.cpcv_worst.path_sharpe)):.2f} |",
    ]
    for b, sr in r.benchmark_sharpe.items():
        lines.append(f"| Paths at or below {b} ({sr:.2f}) | {c.share_at_or_below(sr) * 100:.0f}% |")
    lines += [
        "",
        f"Paths: {', '.join(f'{x:.2f}' for x in sorted(c.path_sharpe))}.",
        "",
        "## Reading this",
        "",
        "- PBO and CPCV judge the *selection* among these variants, not any single rule. A "
        "rule fixed in advance, as the primary was, is judged by its probabilistic and "
        "deflated Sharpe ratios in the study report.",
        "- PBO compares variants with each other. Near-copies that share the same real edge "
        "and differ only by day-to-day noise give the no-skill baseline *on average*, but a "
        "single history scatters widely around it. Both PBO and CPCV split one fixed "
        "history into complementary parts, so when the variants' full-period results are "
        "close, whatever leads in training must trail in testing. That is why a pick-worst "
        "control is shown: if it scores above every variant, the shortfall of the "
        "pick-best paths is mostly this mirror image, and the honest reading is that the "
        "variants cannot be told apart, not that choosing would cost money in future. "
        "Neither says whether the common idea works; that is the deflated Sharpe's "
        "question.",
        f"- CPCV paths reuse the same {u}, so they are not independent: their spread "
        "understates the true uncertainty.",
        "",
    ]
    return "\n".join(lines)


def to_json(r: OverfitReport) -> dict[str, Any]:
    p, c = r.pbo, r.cpcv
    return {
        "period": r.period,
        "start": f"{r.start:%Y-%m-%d}",
        "end": f"{r.end:%Y-%m-%d}",
        "variants": r.variants,
        "primary": r.primary,
        "config": asdict(r.config),
        "added_after_first_run": asdict(r.uncertainty),
        "full_sample_sharpe": r.full_sample_sharpe,
        "benchmark_sharpe": r.benchmark_sharpe,
        "pbo": {
            "pbo": p.pbo,
            "pbo_strict": p.pbo_strict,
            "null_pbo": p.null_pbo,
            "bootstrap": asdict(r.pbo_band),
            "n_splits": p.n_splits,
            "n_combinations": p.n_combinations,
            "n_obs": p.n_obs,
            "median_logit": p.median_logit,
            "degradation_slope": None if math.isnan(p.degradation_slope) else p.degradation_slope,
            "degradation_intercept": p.degradation_intercept,
            "prob_oos_loss": p.prob_oos_loss,
            "chosen_share": dict(zip(r.variants, p.chosen_share().tolist(), strict=True)),
        },
        "cpcv": {
            "n_groups": c.n_groups,
            "n_test_groups": c.n_test_groups,
            "purge": c.purge,
            "embargo": c.embargo,
            "n_splits": c.n_splits,
            "n_paths": c.n_paths,
            "min_train_rows": c.min_train_rows,
            "path_sharpe": c.path_sharpe.tolist(),
            "chosen_per_split": [r.variants[i] for i in c.chosen],
            "control_pick_worst_path_sharpe": r.cpcv_worst.path_sharpe.tolist(),
        },
    }


def write(r: OverfitReport, out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "overfitting.md").write_text(to_markdown(r))
    payload = json.dumps(to_json(r), indent=2, allow_nan=False)
    (out_dir / "overfitting.json").write_text(payload + "\n")
