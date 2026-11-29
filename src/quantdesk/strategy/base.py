"""The interface every rule implements.

A rule has two steps, both pure functions:

1. `indicators(daily)` turns one symbol's daily bars into a table of causal indicators.
   Row d may only use bars up to and including day d. Tests check this by recomputing
   on truncated history.
2. `decide(row, state)` turns one indicator row plus the current position state into a
   target weight and a stop level.

The backtest engine calls these once per day. The live/paper runner calls exactly the
same two functions on the latest data. There is no second implementation that could
drift from the tested one.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

import pandas as pd


@dataclass(frozen=True)
class PositionState:
    in_position: bool = False
    entry_time: pd.Timestamp | None = None
    peak_close: float = 0.0  # highest daily close since entry
    stop: float | None = None


FLAT = PositionState()


@dataclass(frozen=True)
class Decision:
    target_weight: float  # fraction of trading capital, in [0, 1]
    stop: float | None = None  # protective stop level for the resulting position

    def __post_init__(self) -> None:
        if not 0.0 <= self.target_weight <= 1.0 + 1e-12:
            raise ValueError(f"target_weight must be in [0, 1], got {self.target_weight}")


class Strategy(Protocol):
    @property
    def name(self) -> str: ...

    @property
    def symbols(self) -> tuple[str, ...]: ...

    @property
    def take_profit_half_at_double(self) -> bool: ...

    @property
    def rebalance_band(self) -> float: ...

    def spec(self) -> dict[str, Any]: ...

    def indicators(self, daily: pd.DataFrame) -> pd.DataFrame: ...

    def decide(self, symbol: str, row: pd.Series, state: PositionState) -> Decision: ...
