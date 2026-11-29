"""Tax lots and a simplified model of German private-sale tax on crypto.

Model (simplified, not tax advice), following § 23 EStG:
- Coins are matched first-in, first-out.
- A sale of coins held for more than one year is tax-free (§ 23 (1) Nr. 2), and so is
  any loss on such coins: it does not enter the netting.
- Gains and losses on coins held one year or less are netted within the calendar year
  (§ 23 (3) Satz 7).
- The exemption limit (Freigrenze, § 23 (3) Satz 5) is tested on that year's net gain
  *before* any loss carried in from other years. If the net gain is below the limit, it
  is tax-free and the carried-forward losses are left untouched. If it is at or above
  the limit, carried-forward losses are deducted first (§ 23 (3) Satz 8 with § 10d) and
  the rest is taxed in full, even if the rest is below the limit. It is a limit, not an
  allowance. The order follows BFH, judgment of 11 January 2005, IX R 27/04, BStBl. II
  2005, 433, which decided it for losses carried back; the same order is the standard
  reading for losses carried forward.
- The limit is "less than 600 euros" up to 2023 and "less than 1,000 euros" from 2024.
- A net loss is carried forward to later years' short-term gains.

Sources: § 23 EStG (https://www.gesetze-im-internet.de/estg/__23.html) and the BFH
judgment above. See docs/methodology.md.

Known simplifications, stated so nobody mistakes this for a tax engine:
- Amounts are in the quote currency (USDT) and FX to EUR is ignored.
- Tax is charged on 31 December rather than when the return is filed.
- The personal rate is one flat number.
- Losses are only carried forward. § 10d also allows carrying a loss back one year,
  which the model ignores. That changes when a loss is used, and can change the total.
- The model is for one person's account.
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
        # A sale of (almost) everything held closes the book exactly. Without this, float
        # rounding leaves dust lots behind and the position looks open when it is not.
        full_close = qty >= self.qty * (1 - 1e-9)
        remaining = qty
        while self.lots and (full_close or remaining > 0):
            lot = self.lots[0]
            take = lot.qty if full_close else min(lot.qty, remaining)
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
            if full_close or lot.qty <= 1e-12 * (lot.qty + take):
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
        """Return (tax due, new loss carry-forward) for one calendar year.

        The exemption limit is tested on the year's own net gain, before carried-in
        losses are deducted (BFH IX R 27/04). Below the limit nothing is due and the
        carry-forward is not used up.
        """
        if carry_forward < 0:
            raise ValueError("carry_forward is a positive amount of unused losses")
        net = self.short_term_net(realisations)
        if net <= 0:
            return 0.0, carry_forward - net
        if net < self.threshold(year):
            return 0.0, carry_forward
        used = min(carry_forward, net)
        return (net - used) * self.rate, carry_forward - used


NO_TAX = GermanPrivateSaleTax(rate=0.0)
