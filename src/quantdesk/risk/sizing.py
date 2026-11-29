"""Position-sizing limits that sit on top of any signal."""

from __future__ import annotations

import math


def risk_per_trade_cap(max_loss_fraction: float, stop_distance_fraction: float) -> float:
    """Largest weight such that a stop-out loses at most `max_loss_fraction` of capital.

    loss = weight * stop_distance  =>  weight <= max_loss / stop_distance

    This assumes the stop fills at its level. Gaps through the stop lose more; the lab's
    gap stress test measures by how much.
    """
    if max_loss_fraction < 0:
        raise ValueError("max_loss_fraction must be non-negative")
    if not math.isfinite(stop_distance_fraction) or stop_distance_fraction <= 0:
        return 0.0
    return max_loss_fraction / stop_distance_fraction


def passes_minimum_size(weight: float, capital: float, price: float, min_units: float) -> bool:
    """False when the smallest tradable size would exceed the allowed weight.

    A trade the limits cannot fit is blocked, not squeezed in.
    """
    if capital <= 0 or price <= 0:
        return False
    return min_units * price <= weight * capital
