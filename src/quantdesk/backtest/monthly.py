"""Month-end portfolio simulator for the ETF studies, with costs and German fund tax.

Timing: weights decided at the close of month-end t are traded at that close and held
over month t + 1. That is how Faber (2007) and Moskowitz, Ooi and Pedersen (2012) ran
their tests; in practice the order would fill a little later (the next open, or the
next day's close), which the 5 bp slippage per side only partly covers. The data is
monthly, so the simulator cannot model the fill more finely than that; the write-up
says so.

Each asset is held as units of its total-return index (an accumulating ETF), so
dividends are reinvested inside the fund and never paid out. Cash earns the monthly
cash rate. Every trade pays a fee and slippage (`CostModel`). Units are tracked in FIFO
lots (`backtest.tax.LotBook`) so each sale realises a gain or loss.

Tax (`GermanFundTax`) is a simplified model of German *Abgeltungsteuer* for a private
investor, not tax advice:

- 25% flat tax plus 5.5% solidarity surcharge on it: 26.375% (church tax ignored).
- Equity funds get the 30% partial exemption (*Teilfreistellung*, § 20 InvStG): only
  70% of a gain or loss is taxable. Commodity ETCs get none.
- Interest on cash is taxed in full.
- Gains and losses are netted within the year; a net loss is carried forward without
  limit. Tax is paid from cash at the 31 December close, after that day's trades, so
  a sale on 31 December is taxed in its own year. When the bill leaves cash below zero
  (a fully invested portfolio), the shortfall is carried at the T-bill rate until the
  January rebalance sells to cover it, even when the rebalancing band would otherwise
  skip that trade, so the portfolio is never left borrowing; a German broker would
  withhold the tax at the sale instead, which the monthly model cannot show. The saver's allowance
  (*Sparer-Pauschbetrag*) is set to 0 by default so the result does not depend on the
  account size.
- Ignored: the *Vorabpauschale* (an annual advance tax on accumulating funds, which
  falls on buy-and-hold as well as on the rule), the separate loss pot for single
  shares (ETFs do not use it), and the tax-free status after one year that some
  physically backed gold ETCs have (BFH VIII R 4/15). Treating gold as fully taxable
  is pessimistic for both the rule and buy-and-hold.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from quantdesk.backtest.costs import CostModel
from quantdesk.backtest.tax import LotBook, Realisation

# Retail ETF trading on a German exchange through a low-cost broker: about 0.05%
# commission and 5 bp of half-spread per side, for the large index ETFs and gold ETCs.
ETF_COSTS = CostModel(fee_rate=0.0005, slippage_bps=5.0)


@dataclass(frozen=True)
class GermanFundTax:
    rate: float = 0.26375
    equity_partial_exemption: float = 0.30
    allowance: float = 0.0

    def taxable_share(self, asset_class: str) -> float:
        if asset_class == "equity":
            return 1.0 - self.equity_partial_exemption
        if asset_class == "commodity":
            return 1.0
        raise ValueError(f"unknown asset class {asset_class!r}")

    def tax_for_year(self, taxable: float, carry_forward: float) -> tuple[float, float]:
        """(tax due, new loss carry-forward) for one year's net taxable income."""
        if carry_forward < 0:
            raise ValueError("carry_forward is a positive amount of unused losses")
        if taxable <= 0:
            return 0.0, carry_forward - taxable
        used = min(carry_forward, taxable)
        base = max(0.0, taxable - used - self.allowance)
        return base * self.rate, carry_forward - used


NO_FUND_TAX = GermanFundTax(rate=0.0)


@dataclass
class MonthlyResult:
    equity: pd.Series  # value at each month-end after trading costs and tax paid
    weights: pd.DataFrame  # weight of each asset held over the month after each month-end
    fees_paid: float
    tax_paid: float
    n_trades: int
    traded_value: float
    liquidation_value_after_tax: float
    realisations: list[Realisation] = field(repr=False)

    @property
    def returns(self) -> pd.Series:
        return self.equity.pct_change().dropna()

    def turnover_per_year(self) -> float:
        """Traded value per year as a multiple of average equity (one side counted)."""
        years = (len(self.equity) - 1) / 12
        return float(self.traded_value / self.equity.mean() / years) if years > 0 else 0.0

    def avg_exposure(self) -> float:
        return float(self.weights.sum(axis=1).iloc[:-1].mean())


def simulate(
    returns: pd.DataFrame,
    cash: pd.Series,
    weights: pd.DataFrame,
    asset_classes: Mapping[str, str],
    costs: CostModel = ETF_COSTS,
    tax: GermanFundTax | None = None,
    initial_capital: float = 10_000.0,
    rebalance_band: float = 0.0,
) -> MonthlyResult:
    """Run target weights through month-end trading.

    `returns` and `cash` hold the simple return over each month, indexed by the
    month-end the month *ends* on. `weights` row t is the target decided at month-end
    t. The simulation starts with all cash at the first month-end of `weights` and ends
    at its last; the last row's target is not traded.

    `rebalance_band`: a held asset whose weight is within this distance of its target
    (and whose target is not 0) is left alone, which saves small top-up trades. 0 means
    rebalance to target every month. The band never applies while cash is below zero
    (an unpaid December tax bill): then every asset is traded back to target.

    `weights` in the result are the weights held after that month-end's trades and,
    in December, after the tax payment, so a tax shortfall shows as a weight above 1.
    """
    tax = tax or GermanFundTax()
    assets = list(weights.columns)
    if set(assets) - set(returns.columns):
        raise ValueError("weights name assets that have no returns")
    for a in assets:
        if a not in asset_classes:
            raise ValueError(f"no asset class for {a}")
    dates = pd.DatetimeIndex(weights.index)
    r = returns[assets].reindex(dates)
    c = cash.reindex(dates)
    if r.iloc[1:].isna().to_numpy().any() or c.iloc[1:].isna().any():
        raise ValueError("returns or cash have gaps inside the simulated period")
    w = weights.to_numpy(dtype=float)
    if np.isnan(w).any() or (w < 0).any() or (w.sum(axis=1) > 1 + 1e-9).any():
        raise ValueError("weights must be finite, long-only and sum to at most 1")

    level = np.ones(len(assets))  # each asset's index level, 1 at the start
    units = np.zeros(len(assets))
    books = {a: LotBook(a) for a in assets}
    cash_bal = float(initial_capital)
    fees = taxes = traded = 0.0
    n_trades = 0
    carry = 0.0
    year_taxable = 0.0
    realised: list[Realisation] = []
    equity = np.empty(len(dates))
    held_w = np.zeros((len(dates), len(assets)))
    shares = {a: tax.taxable_share(asset_classes[a]) for a in assets}

    for i, ts in enumerate(dates):
        if i > 0:
            # the month that ends at ts: assets and cash earn their returns
            level *= 1.0 + r.iloc[i].to_numpy(dtype=float)
            interest = cash_bal * float(c.iloc[i])
            cash_bal += interest
            year_taxable += interest
        value = float(cash_bal + units @ level)
        if i < len(dates) - 1:
            target = w[i] * value
            current = units * level
            gaps = target - current
            skip = (np.abs(gaps) < 1e-9 * value) | (
                (w[i] > 0) & (current > 0) & (np.abs(current / value - w[i]) <= rebalance_band)
            )
            if cash_bal < 0:
                # an unpaid tax bill is a loan: cover it now, whatever the band says
                skip &= np.abs(gaps) < 1e-9 * value
            # sells first, so their proceeds can pay for the buys
            for j in np.argsort(gaps):
                a = assets[j]
                gap = float(gaps[j])
                if skip[j]:
                    continue
                if gap < 0:
                    px = costs.sell_price(level[j])
                    full = target[j] <= 1e-12 * value
                    qty = units[j] if full else min(units[j], -gap / level[j])
                    proceeds = qty * px
                    fee = costs.fee(proceeds)
                    for real in books[a].sell(qty, (proceeds - fee) / qty, ts):
                        realised.append(real)
                        year_taxable += real.gain * shares[a]
                    units[j] = 0.0 if full else units[j] - qty
                    cash_bal += proceeds - fee
                else:
                    # spend at most the cash that is there (costs can leave a little less)
                    spend = min(gap, cash_bal / (1.0 + costs.fee_rate))
                    if spend <= 1e-9 * value:
                        continue
                    px = costs.buy_price(level[j])
                    fee = costs.fee(spend)
                    qty = spend / px
                    books[a].buy(qty, (spend + fee) / qty, ts)
                    units[j] += qty
                    cash_bal -= spend + fee
                    proceeds = spend
                fees += fee
                traded += proceeds
                n_trades += 1
            value = float(cash_bal + units @ level)
            held_w[i] = units * level / value
        if ts.month == 12 and i > 0:
            # the year closes after the 31 December trades, so their gains count in it
            due, carry = tax.tax_for_year(year_taxable, carry)
            cash_bal -= due
            taxes += due
            year_taxable = 0.0
            value = float(cash_bal + units @ level)
            if i < len(dates) - 1:
                held_w[i] = units * level / value
        equity[i] = value

    # after-tax value if everything were sold at the last month-end
    liq_taxable = year_taxable  # 0 when the last month-end closed a tax year
    liq_cash = cash_bal
    for j, a in enumerate(assets):
        if units[j] <= 0:
            continue
        px = costs.sell_price(level[j])
        proceeds = units[j] * px
        fee = costs.fee(proceeds)
        gain = proceeds - fee - books[a].cost_basis
        liq_taxable += gain * shares[a]
        liq_cash += proceeds - fee
    due, _ = tax.tax_for_year(liq_taxable, carry)
    return MonthlyResult(
        equity=pd.Series(equity, index=dates, name="equity"),
        weights=pd.DataFrame(held_w, index=dates, columns=assets),
        fees_paid=fees,
        tax_paid=taxes,
        n_trades=n_trades,
        traded_value=traded,
        liquidation_value_after_tax=liq_cash - due,
        realisations=realised,
    )
