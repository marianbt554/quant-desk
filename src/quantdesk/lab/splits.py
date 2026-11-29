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
    """A frozen spec file plus a result file. The result may be written only once."""

    directory: Path

    @property
    def spec_path(self) -> Path:
        return self.directory / "frozen_spec.json"

    @property
    def result_path(self) -> Path:
        return self.directory / "result.json"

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

    def check_can_run(self) -> None:
        self.load_frozen()
        if self.result_path.exists():
            raise HoldoutLockError(
                "the holdout has already been run; its result stands. A new rule needs "
                "new unseen data, not a second look at this period."
            )

    def record(self, result: dict[str, Any]) -> None:
        self.check_can_run()
        self.result_path.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
