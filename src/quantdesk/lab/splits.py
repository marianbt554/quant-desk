"""Development and holdout periods, and the lock that keeps the holdout honest.

The rule: everything is designed and compared on the development period only. The
holdout period is touched exactly once, with a spec frozen in git beforehand. If the
rule fails there, it is dropped, not re-tuned on the same data.
"""

from __future__ import annotations

import ast
import hashlib
import importlib.util
import json
from collections.abc import Sequence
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


# The modules that make up the rule itself: its signal, sizing and stop. The engine is
# deliberately not here, so a declared correction can re-run the same rule on a fixed
# engine; a change to any of these is a different rule, whatever its parameters say.
RULE_MODULES: tuple[str, ...] = (
    "quantdesk.strategy.base",
    "quantdesk.strategy.trend",
    "quantdesk.risk.sizing",
    "quantdesk.risk.volatility",
)


def _strip_docstrings(tree: ast.AST) -> ast.AST:
    for node in ast.walk(tree):
        if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            body = node.body
            if (
                body
                and isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Constant)
                and isinstance(body[0].value.value, str)
            ):
                node.body = body[1:] or [ast.Pass()]
    return tree


def rule_code_hash(modules: Sequence[str] = RULE_MODULES) -> str:
    """Hash of the rule's code, ignoring comments, docstrings and formatting.

    The source is parsed and printed back (`ast.unparse`), so editing a comment or
    reflowing a line does not change the hash, while any change to what the code does
    does.
    """
    h = hashlib.sha256()
    for name in modules:
        spec = importlib.util.find_spec(name)
        if spec is None or spec.origin is None:
            raise HoldoutLockError(f"cannot find the source of {name}")
        tree = _strip_docstrings(ast.parse(Path(spec.origin).read_text(encoding="utf-8")))
        h.update(name.encode() + b"\0" + ast.unparse(tree).encode() + b"\0")
    return h.hexdigest()[:16]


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

    def freeze(
        self,
        variant: str,
        spec: dict[str, Any],
        dev_commit: str,
        rule_code: str | None = None,
    ) -> None:
        if self.spec_path.exists():
            raise HoldoutLockError("a spec is already frozen; the holdout is single-use")
        self.directory.mkdir(parents=True, exist_ok=True)
        payload = {
            "variant": variant,
            "spec": spec,
            "spec_hash": spec_hash(spec),
            "frozen_after_dev_commit": dev_commit,
            "rule_code_hash": rule_code if rule_code is not None else rule_code_hash(),
        }
        self.spec_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")

    def load_frozen(self) -> tuple[str, dict[str, Any]]:
        if not self.spec_path.exists():
            raise HoldoutLockError("no frozen spec: freeze the rule before touching the holdout")
        payload = json.loads(self.spec_path.read_text())
        if spec_hash(payload["spec"]) != payload["spec_hash"]:
            raise HoldoutLockError("frozen spec was edited after freezing")
        return str(payload["variant"]), dict(payload["spec"])

    def check_rule_code(self, current: str | None = None) -> bool:
        """Raise if the rule's code changed since freezing.

        Returns False, without raising, for a spec frozen before code hashes were
        recorded: that rule's code cannot be checked here, only in the git history.
        """
        self.load_frozen()
        frozen = json.loads(self.spec_path.read_text()).get("rule_code_hash")
        if frozen is None:
            return False
        now = current if current is not None else rule_code_hash()
        if now != frozen:
            raise HoldoutLockError(
                f"the rule's code changed since freezing (code hash {now}, frozen {frozen}); "
                "a changed rule is a new rule and needs new unseen data"
            )
        return True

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
