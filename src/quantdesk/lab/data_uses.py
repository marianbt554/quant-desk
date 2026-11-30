"""A ledger of every time a study scored a stretch of market data.

Why: a period that has been looked at is no longer unseen, and every extra look makes a
good result there a little more likely to be luck. The trial log counts the variants
tried inside one study; this ledger counts the studies (and runs) that used each period,
so a "second use" is visible and cannot be quietly forgotten.

The file is committed and only appended to. A study records its uses once, from its
locked run; recording the same study again is refused.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, replace
from pathlib import Path


class DataUseError(RuntimeError):
    pass


@dataclass(frozen=True)
class DataUse:
    data: str  # a stable key for the stretch of data, e.g. "crypto_2023_2026"
    scored: str  # the scored days, "YYYY-MM-DD to YYYY-MM-DD"
    study: str
    role: str  # "development", "holdout", "clean check", "second use", ...
    runs: int  # runs of this study on these days (corrections included)
    note: str = ""


def read(path: Path) -> list[DataUse]:
    if not path.exists():
        return []
    return [DataUse(**d) for d in json.loads(path.read_text())["uses"]]


def count(path: Path, data: str) -> tuple[int, int]:
    """(studies, runs) that have scored `data` so far."""
    uses = [u for u in read(path) if u.data == data]
    return len({u.study for u in uses}), sum(u.runs for u in uses)


def _write(path: Path, uses: list[DataUse]) -> None:
    payload = {
        "note": (
            "Every time a study scored a stretch of market data. Appended by each "
            "study's locked run; never edited by hand except where an entry's note says so."
        ),
        "uses": [asdict(u) for u in uses],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2) + "\n")


def add_run(path: Path, study: str, note: str) -> None:
    """Count one more run (a declared correction) on every stretch `study` scored, and
    append `note` to each of its entries. Refuses a study with no recorded uses."""
    existing = read(path)
    if not any(u.study == study for u in existing):
        raise DataUseError(f"{study} has no recorded data uses to add a run to")
    _write(
        path,
        [
            replace(u, runs=u.runs + 1, note=f"{u.note} {note}".strip()) if u.study == study else u
            for u in existing
        ],
    )


def record(path: Path, uses: list[DataUse]) -> None:
    """Append one study's uses. Refuses a study that is already in the ledger."""
    existing = read(path)
    studies = {u.study for u in uses}
    if len(studies) != 1:
        raise DataUseError("record the uses of one study at a time")
    (study,) = studies
    if any(u.study == study for u in existing):
        raise DataUseError(f"{study} has already recorded its data uses")
    _write(path, [*existing, *uses])
