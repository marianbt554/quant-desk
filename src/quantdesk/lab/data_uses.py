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
from dataclasses import asdict, dataclass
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


def record(path: Path, uses: list[DataUse]) -> None:
    """Append one study's uses. Refuses a study that is already in the ledger."""
    existing = read(path)
    studies = {u.study for u in uses}
    if len(studies) != 1:
        raise DataUseError("record the uses of one study at a time")
    (study,) = studies
    if any(u.study == study for u in existing):
        raise DataUseError(f"{study} has already recorded its data uses")
    payload = {
        "note": (
            "Every time a study scored a stretch of market data. Appended by each "
            "study's locked run; never edited by hand except the backfill marked as such."
        ),
        "uses": [asdict(u) for u in [*existing, *uses]],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2) + "\n")
