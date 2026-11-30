"""Append-only log of every variant ever tested.

Why: if you try 50 variants and report the best, its Sharpe ratio is inflated by luck.
The deflated Sharpe ratio corrects for that, but only if it knows how many variants were
really tried. So every run of every variant is written here, including the bad ones,
and the file is committed to git. Deleting lines from it would be cheating, and the git
history would show it.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

# Relative difference below which two Sharpe ratios of the same spec count as one result.
SAME_RESULT_RTOL = 1e-12


def spec_hash(spec: Mapping[str, Any]) -> str:
    """Stable short hash of a variant spec (key order does not matter)."""
    blob = json.dumps(spec, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


def study_key(spec: Mapping[str, Any]) -> str:
    """Which study a trial belongs to, so checks that need "every trial of this study"
    do not mix studies that share a period name (two studies can both have a "dev").

    A spec can name its study with a "study" field. Specs without one (all crypto trend
    trials so far) are keyed by their sorted symbol list, so their spec hashes, and
    the trial counts built on them, stay unchanged.
    """
    if "study" in spec:
        return str(spec["study"])
    symbols = spec.get("symbols")
    if isinstance(symbols, list | tuple) and symbols:
        return "symbols:" + ",".join(sorted(str(x) for x in symbols))
    return "unkeyed"


@dataclass(frozen=True)
class TrialRecord:
    variant: str
    spec_hash: str
    period: str  # "dev" or "holdout"
    sharpe_annual: float
    sharpe_per_period: float
    n_obs: int
    metrics: dict[str, Any]
    spec: dict[str, Any]
    code_version: str
    timestamp: str


class TrialLog:
    def __init__(self, path: Path) -> None:
        self.path = path

    def append(
        self,
        variant: str,
        spec: Mapping[str, Any],
        period: str,
        sharpe_annual: float,
        sharpe_per_period: float,
        n_obs: int,
        metrics: Mapping[str, Any],
        code_version: str,
    ) -> TrialRecord:
        h = spec_hash(spec)
        # An identical spec re-run with identical results is not a new trial. Compare
        # with the *latest* record for this spec only: `distinct_trials` reads the latest,
        # so after a code change and a revert, the reverted result must be appended again.
        latest = next(
            (r for r in reversed(self.records()) if (r.spec_hash, r.period) == (h, period)),
            None,
        )
        # "Identical" allows for the last digits: NumPy picks vectorised code by CPU at run
        # time, so the same code on another CI machine can move a Sharpe ratio by about
        # 1e-15. That is not a new trial; any real code or data change moves it far more.
        if (
            latest is not None
            and latest.n_obs == n_obs
            and math.isclose(latest.sharpe_annual, sharpe_annual, rel_tol=SAME_RESULT_RTOL)
        ):
            return latest
        rec = TrialRecord(
            variant=variant,
            spec_hash=h,
            period=period,
            sharpe_annual=sharpe_annual,
            sharpe_per_period=sharpe_per_period,
            n_obs=n_obs,
            metrics=dict(metrics),
            spec=dict(spec),
            code_version=code_version,
            timestamp=datetime.now(UTC).isoformat(timespec="seconds"),
        )
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec.__dict__, sort_keys=True, default=str) + "\n")
        return rec

    def records(self) -> list[TrialRecord]:
        if not self.path.exists():
            return []
        out = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                out.append(TrialRecord(**json.loads(line)))
        return out

    def latest_trials(
        self, period: str = "dev", study: str | None = None
    ) -> dict[str, TrialRecord]:
        """The latest record of each distinct spec tested in `period`, by spec hash.

        With `study`, only trials whose `study_key` matches. Ordered by when each spec
        was *first* tested, so the order is stable as re-runs are appended.
        """
        out: dict[str, TrialRecord] = {}
        for r in self.records():
            if r.period == period and (study is None or study_key(r.spec) == study):
                out[r.spec_hash] = r
        return out

    def distinct_trials(self, period: str = "dev") -> dict[str, float]:
        """Per-period Sharpe of each distinct spec tested in `period` (latest run wins).

        Re-running an identical spec on identical data is not a new trial; a changed
        spec is, even if the variant name is reused.
        """
        return {h: r.sharpe_per_period for h, r in self.latest_trials(period).items()}
