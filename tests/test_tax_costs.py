from __future__ import annotations

import pandas as pd
import pytest

from quantdesk.backtest.costs import CostModel
from quantdesk.backtest.tax import GermanPrivateSaleTax, LotBook

T0 = pd.Timestamp("2021-01-10", tz="UTC")


def test_cost_model_prices_and_fee() -> None:
    c = CostModel(fee_rate=0.004, slippage_bps=10)
    assert c.buy_price(100) == pytest.approx(100.1)
    assert c.sell_price(100) == pytest.approx(99.9)
    assert c.fee(1000) == pytest.approx(4.0)


def test_cost_model_rejects_percent_typo() -> None:
    with pytest.raises(ValueError):
        CostModel(fee_rate=0.4)


def test_fifo_matching_and_holding_period() -> None:
    b = LotBook("BTC")
    b.buy(1.0, 100.0, T0)
    b.buy(1.0, 200.0, T0 + pd.Timedelta(days=200))
    r = b.sell(1.5, 300.0, T0 + pd.Timedelta(days=400))
    assert [x.qty for x in r] == [1.0, 0.5]
    assert r[0].gain == pytest.approx(200.0) and r[0].long_term
    assert r[1].gain == pytest.approx(50.0) and not r[1].long_term
    assert b.qty == pytest.approx(0.5) and b.average_cost == pytest.approx(200.0)


def test_cannot_sell_more_than_held() -> None:
    b = LotBook("BTC")
    b.buy(1.0, 100.0, T0)
    with pytest.raises(ValueError):
        b.sell(2.0, 100.0, T0)


def test_long_term_gains_are_tax_free() -> None:
    b = LotBook("BTC")
    b.buy(1.0, 100.0, T0)
    r = b.sell(1.0, 10_100.0, T0 + pd.Timedelta(days=366))
    tax, cf = GermanPrivateSaleTax(0.3).tax_for_year(2022, r, 0.0)
    assert tax == 0.0 and cf == 0.0


def test_exemption_limit_is_a_cliff_not_an_allowance() -> None:
    model = GermanPrivateSaleTax(0.3)
    b = LotBook("BTC")
    b.buy(10.0, 100.0, T0)
    below = b.sell(1.0, 1099.0, T0 + pd.Timedelta(days=10))  # gain 999 in 2024
    assert model.tax_for_year(2024, below, 0.0) == (0.0, 0.0)
    at = b.sell(1.0, 1100.0, T0 + pd.Timedelta(days=11))  # gain 1000: all of it taxed
    assert model.tax_for_year(2024, at, 0.0)[0] == pytest.approx(300.0)
    # threshold was 600 up to 2023
    assert model.tax_for_year(2023, below, 0.0)[0] == pytest.approx(0.3 * 999)


def test_losses_carry_forward() -> None:
    model = GermanPrivateSaleTax(0.3)
    b = LotBook("BTC")
    b.buy(2.0, 1000.0, T0)
    loss = b.sell(1.0, 0.0 + 1.0, T0 + pd.Timedelta(days=5))  # loss of 999
    tax, cf = model.tax_for_year(2021, loss, 0.0)
    assert tax == 0.0 and cf == pytest.approx(999.0)
    gain = b.sell(1.0, 3000.0, T0 + pd.Timedelta(days=30))  # gain 2000
    tax2, cf2 = model.tax_for_year(2022, gain, cf)
    assert cf2 == 0.0 and tax2 == pytest.approx(0.3 * (2000 - 999))
