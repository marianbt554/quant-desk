"""Trading cost model.

Defaults are deliberately pessimistic for a small retail account on a spot exchange:
the taker fee of an entry-level tier (every order is assumed to cross the spread) and a
fixed slippage per side for the half-spread plus market impact on BTC and ETH.
Parameters are explicit so the lab can show how sensitive a result is to them.

0.40% is about four times Binance's base spot fee of 0.10%. That is on purpose: the
prices come from Binance, but the rule would be traded by a retail account at a
higher-fee venue. The sensitivity table also shows 0.10% plus 5 bp.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class CostModel:
    fee_rate: float = 0.0040  # 0.40% of notional per fill (entry-tier spot taker fee)
    slippage_bps: float = 10.0  # per side, applied to the fill price

    def __post_init__(self) -> None:
        if not 0 <= self.fee_rate < 0.05:
            raise ValueError("fee_rate looks wrong (expected a fraction, e.g. 0.004)")
        if self.slippage_bps < 0:
            raise ValueError("slippage_bps must be non-negative")

    @property
    def slip(self) -> float:
        return self.slippage_bps / 10_000.0

    def buy_price(self, reference: float) -> float:
        """You pay more than the reference price when buying."""
        return reference * (1.0 + self.slip)

    def sell_price(self, reference: float) -> float:
        """You receive less than the reference price when selling."""
        return reference * (1.0 - self.slip)

    def fee(self, notional: float) -> float:
        return abs(notional) * self.fee_rate


ZERO_COST = CostModel(fee_rate=0.0, slippage_bps=0.0)
