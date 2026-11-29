"""Tax lots and a simplified model of German private-sale tax on crypto.

Model (simplified, not tax advice):
- Coins are matched first-in, first-out.
- A sale of coins held for more than one year is tax-free.
- Gains and losses on coins held one year or less are netted per calendar year.
- If the year's net gain (after loss carry-forward) is below an exemption threshold,
  no tax is due; at or above it, the whole net gain is taxed at the personal rate
  (it is an exemption limit, not an allowance). The threshold was 600 up to 2023 and
  1,000 from 2024.
- A net loss is carried forward to later years' short-term gains.

Known simplifications, stated so nobody mistakes this for a tax engine:
- Amounts are in the quote currency (USDT) and FX to EUR is ignored.
- Tax is charged on 31 December rather than when the return is filed.
- The personal rate is one flat number.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

import pandas as pd


@dataclass
class Lot:
    qty: float
    unit_cost: float  # includes the buy fee, per unit
    acquired: pd.Timestamp


@dataclass(frozen=True)
class Realisation:
    when: pd.Timestamp
    symbol: str
    qty: float
    proceeds: float  # net of the sell fee
    cost: float
    acquired: pd.Timestamp

    @property
    def gain(self) -> float:
        return self.proceeds - self.cost

    @property
    def long_term(self) -> bool:
        return bool(self.when > self.acquired + pd.DateOffset(years=1))


@dataclass
class LotBook:
    """FIFO lots for one symbol."""

    symbol: str
    lots: deque[Lot] = field(default_factory=deque)

    @property
    def qty(self) -> float:
        return sum(lot.qty for lot in self.lots)

    @property
    def cost_basis(self) -> float:
        return sum(lot.qty * lot.unit_cost for lot in self.lots)

    @property
    def average_cost(self) -> float:
        q = self.qty
        return self.cost_basis / q if q > 0 else 0.0

    def buy(self, qty: float, unit_cost: float, when: pd.Timestamp) -> None:
        if qty <= 0:
            raise ValueError("buy qty must be positive")
        self.lots.append(Lot(qty, unit_cost, when))

    def sell(self, qty: float, net_unit_proceeds: float, when: pd.Timestamp) -> list[Realisation]:
        if qty <= 0:
            raise ValueError("sell qty must be positive")
        if qty > self.qty * (1 + 1e-9):
            raise ValueError("cannot sell more than held (no shorting)")
        out: list[Realisation] = []
        remaining = qty
        while remaining > 1e-15 and self.lots:
            lot = self.lots[0]
            take = min(lot.qty, remaining)
            out.append(
                Realisation(
                    when=when,
                    symbol=self.symbol,
                    qty=take,
                    proceeds=take * net_unit_proceeds,
                    cost=take * lot.unit_cost,
                    acquired=lot.acquired,
                )
            )
            lot.qty -= take
            remaining -= take
            if lot.qty <= 1e-15:
                self.lots.popleft()
        return out


@dataclass(frozen=True)
class GermanPrivateSaleTax:
    rate: float = 0.30  # assumed flat personal rate; configurable
    holding_exempt: bool = True

    def threshold(self, year: int) -> float:
        return 600.0 if year <= 2023 else 1000.0

    def short_term_net(self, realisations: list[Realisation]) -> float:
        return sum(r.gain for r in realisations if not (self.holding_exempt and r.long_term))

    def tax_for_year(
        self, year: int, realisations: list[Realisation], carry_forward: float
    ) -> tuple[float, float]:
        """Return (tax due, new loss carry-forward) for one calendar year."""
        if carry_forward < 0:
            raise ValueError("carry_forward is a positive amount of unused losses")
        net = self.short_term_net(realisations)
        if net <= 0:
            return 0.0, carry_forward - net
        used = min(carry_forward, net)
        taxable = net - used
        cf = carry_forward - used
        if taxable < self.threshold(year):
            return 0.0, cf
        return taxable * self.rate, cf


NO_TAX = GermanPrivateSaleTax(rate=0.0)
