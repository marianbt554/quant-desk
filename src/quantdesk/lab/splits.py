"""Development and holdout periods, and the lock that keeps the holdout honest.

The rule: everything is designed and compared on the development period only. The
holdout period is touched exactly once, with a spec frozen in git beforehand. If the
rule fails there, it is dropped, not re-tuned on the same data.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pandas as pd

from quantdesk.lab.trial_log import spec_hash


@dataclass(frozen=True)
class Period:
    name: str
    start: pd.Timestamp  # first day that is *evaluated* (inclusive)
    end: pd.Timestamp  # last day evaluated (inclusive)

    def contains(self, ts: pd.Timestamp) -> bool:
        return bool(self.start <= ts <= self.end)


DEV = Period("dev", pd.Timestamp("2017-08-17", tz="UTC"), pd.Timestamp("2022-12-31", tz="UTC"))
HOLDOUT = Period(
    "holdout", pd.Timestamp("2023-01-01", tz="UTC"), pd.Timestamp("2026-10-31", tz="UTC")
)


def truncate_to(df: pd.DataFrame, period: Period) -> pd.DataFrame:
    """Drop every row after the period's last day (end of day, UTC).

    Applied to raw data *before* anything else runs on the development period, so no
    holdout bar can leak into a development result, not even through an indicator.
    """
    cutoff = period.end + pd.Timedelta(days=1)
    return df.loc[df.index < cutoff]


class HoldoutLockError(RuntimeError):
    pass


@dataclass(frozen=True)
class HoldoutLock:
    """A frozen spec file plus a result file that records every run of the holdout.

    The holdout runs once. The only exception is a *correction*: the same frozen rule,
    unchanged, re-run because a bug was found in the engine. A correction must be
    requested in `corrections.json` (committed, with its reason) before it runs, each
    request runs at most once, and `result.json` counts every run, so nobody can quietly
    look again. A correction is not a new test of a new idea: that needs new data.
    """

    directory: Path

    @property
    def spec_path(self) -> Path:
        return self.directory / "frozen_spec.json"

    @property
    def result_path(self) -> Path:
        return self.directory / "result.json"

    @property
    def corrections_path(self) -> Path:
        return self.directory / "corrections.json"

    def freeze(self, variant: str, spec: dict[str, Any], dev_commit: str) -> None:
        if self.spec_path.exists():
            raise HoldoutLockError("a spec is already frozen; the holdout is single-use")
        self.directory.mkdir(parents=True, exist_ok=True)
        payload = {
            "variant": variant,
            "spec": spec,
            "spec_hash": spec_hash(spec),
            "frozen_after_dev_commit": dev_commit,
        }
        self.spec_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")

    def load_frozen(self) -> tuple[str, dict[str, Any]]:
        if not self.spec_path.exists():
            raise HoldoutLockError("no frozen spec: freeze the rule before touching the holdout")
        payload = json.loads(self.spec_path.read_text())
        if spec_hash(payload["spec"]) != payload["spec_hash"]:
            raise HoldoutLockError("frozen spec was edited after freezing")
        return str(payload["variant"]), dict(payload["spec"])

    def runs(self) -> list[dict[str, Any]]:
        """Every holdout run so far, oldest first."""
        if not self.result_path.exists():
            return []
        payload = json.loads(self.result_path.read_text())
        if "runs" in payload:
            return list(payload["runs"])
        # the first format held a single run
        return [{"run": 1, "kind": "original", **payload}]

    def corrections(self) -> list[dict[str, Any]]:
        if not self.corrections_path.exists():
            return []
        return list(json.loads(self.corrections_path.read_text()))

    def pending_correction(self) -> dict[str, Any] | None:
        done = {r.get("correction_id") for r in self.runs()}
        todo = [c for c in self.corrections() if c["id"] not in done]
        if len(todo) > 1:
            raise HoldoutLockError("more than one pending correction; run them one at a time")
        return todo[0] if todo else None

    def check_can_run(self) -> dict[str, Any] | None:
        """Raise unless a run is allowed. Return the correction being run, if any."""
        self.load_frozen()
        if not self.runs():
            return None
        correction = self.pending_correction()
        if correction is None:
            raise HoldoutLockError(
                "the holdout has already been run; its result stands. A new rule needs "
                "new unseen data, not a second look at this period."
            )
        return correction

    def record(self, result: dict[str, Any]) -> None:
        correction = self.check_can_run()
        runs = self.runs()
        entry: dict[str, Any] = {"run": len(runs) + 1, **result}
        if correction is None:
            entry["kind"] = "original"
        else:
            entry |= {
                "kind": "correction",
                "correction_id": correction["id"],
                "reason": correction["reason"],
            }
        payload = {"holdout_runs": len(runs) + 1, "runs": [*runs, entry]}
        self.result_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
