"""The tax record and the cost of a sale. Every name, amount and date is invented; the
expected figures are worked out by hand in the comments."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pandas as pd
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from quantdesk import cli
from quantdesk.backtest.monthly import GermanFundTax
from quantdesk.backtest.tax import GermanPrivateSaleTax, Realisation
from quantdesk.desk import ledger, sale, tax
from quantdesk.desk.events import Entry, LedgerError, draft_from_dict
from quantdesk.desk.tax import COINS, OTHER, SHARES, FundYear, Profile
from quantdesk.pm import valuation
from quantdesk.pm.valuation import Quote

D = Decimal
NOW = datetime(2027, 12, 31, 12, 0, tzinfo=UTC)
FUND = {"classes": {"WLD": "equity_fund"}}
NO_LOSSES = dict.fromkeys(tax.POTS, D(0))


def ev(event: str, on: str, /, **fields: Any) -> Any:
    return draft_from_dict({"type": event, "date": on, **fields})


def book(*drafts: Any, opened: str = "2025-01-01") -> list[Entry]:
    base = [
        ev("book", opened, book="real"),
        ev("account", opened, account="a", cash=100000),
        ev("instrument", opened, symbol="ACME", name="Acme", kind="company", sector="Energy"),
        ev("instrument", opened, symbol="WLD", name="World Fund", kind="fund", ticker="WLD.X"),
        ev("instrument", opened, symbol="COIN", name="Coin", kind="other", sector="Crypto"),
    ]
    return ledger.extend([], [*base, *drafts], NOW)


SLEEVE = {"ACME": "companies", "WLD": "index", "COIN": "crypto"}


def buy(on: str, symbol: str, shares: Any, amount: Any, account: str = "a") -> Any:
    return ev("buy", on, account=account, symbol=symbol, shares=shares, amount=amount,
              sleeve=SLEEVE[symbol])  # fmt: skip


def sell(on: str, symbol: str, shares: Any, amount: Any, **kw: Any) -> Any:
    return ev("sell", on, account="a", symbol=symbol, shares=shares, amount=amount, **kw)


def fund_money(on: str = "2025-01-01") -> Any:
    return ev("transfer", on, account="a", pot="pm", to_pot="trader", amount=50000)


def config(profile: Any = None, **costs: Any) -> sale.Settings:
    costs.setdefault("half_spread", {"default": 0})
    return sale.settings_from_dict({"tax": {**FUND, **(profile or {})}, "costs": {"a": costs}})


def plan(
    entries: list[Entry], symbol: str, shares: Any, price: Any, on: str, s: sale.Settings
) -> sale.SalePlan:
    p = sale.Planner(entries, s, date.fromisoformat(on))
    return p.plan(sale.find_position(p.state, symbol, None), D(shares), D(price))


# --- The yearly bill --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("church", "expected"),
    [("0", ("250.00", "13.75", "0")), ("0.09", ("244.50", "13.44", "22.00")),
     ("0.08", ("245.10", "13.48", "19.60"))],
)  # fmt: skip
def test_flat_tax_with_and_without_church_tax(church: str, expected: tuple[str, ...]) -> None:
    # 1000 / 4.09 = 244.50; soli 13.4475 and church 22.005 drop the part cent.
    assert tax.capital_tax(D(1000), D(church)) == tuple(D(x) for x in expected)


def test_share_losses_stay_in_their_pot_but_general_losses_do_not() -> None:
    p = Profile(allowance=D(0))
    a = tax.settle({SHARES: D(-500), OTHER: D(400), COINS: D(0)}, NO_LOSSES, p)
    assert (a.income_tax, a.losses[SHARES], a.losses[OTHER]) == (D(100), D(500), D(0))
    b = tax.settle({SHARES: D(500), OTHER: D(-400), COINS: D(0)}, NO_LOSSES, p)
    assert (b.income_tax, b.losses[OTHER]) == (D(25), D(0))


def test_the_allowance_comes_after_losses() -> None:
    # 1500 of gains less 800 carried in leaves 700: 300 of the allowance stays unused.
    t = tax.settle({SHARES: D(1500), OTHER: D(0), COINS: D(0)},
                   {**NO_LOSSES, SHARES: D(800)}, Profile())  # fmt: skip
    assert (t.capital, t.allowance_used, t.losses[SHARES]) == (D(0), D(700), D(0))


money = st.integers(-5000, 5000).map(D)
loss = st.integers(0, 3000).map(D)


@given(money, loss)
def test_coins_agree_with_the_backtest_model(net: Decimal, carried: Decimal) -> None:
    t = pd.Timestamp("2026-06-01")
    ref = GermanPrivateSaleTax(rate=0.4)
    due, left = ref.tax_for_year(2026, [Realisation(t, "C", 1, float(net), 0, t)], float(carried))
    mine = tax.settle({SHARES: D(0), OTHER: D(0), COINS: net}, {**NO_LOSSES, COINS: carried},
                      Profile(personal_rate=D("0.4")))  # fmt: skip
    assert mine.coin_tax is not None
    assert float(mine.coin_tax) == pytest.approx(due, abs=0.011)
    assert float(mine.losses[COINS]) == pytest.approx(left)


@given(money, loss)
def test_general_pot_agrees_with_the_backtest_model(net: Decimal, carried: Decimal) -> None:
    due, left = GermanFundTax(allowance=1000).tax_for_year(float(net), float(carried))
    mine = tax.settle({SHARES: D(0), OTHER: net, COINS: D(0)}, {**NO_LOSSES, OTHER: carried},
                      Profile())  # fmt: skip
    assert float(mine.capital) == pytest.approx(due, abs=0.011)
    assert float(mine.losses[OTHER]) == pytest.approx(left)


def test_losses_roll_into_the_next_year_and_a_stated_figure_overrules() -> None:
    e = book(buy("2025-02-03", "ACME", 10, 2000), sell("2025-03-03", "ACME", 5, 400))
    assert tax.year_record(e, Profile(), 2026).losses_in[SHARES] == D(600)
    p = Profile(losses={2026: {SHARES: D(50)}})
    assert tax.year_record(e, p, 2026).losses_in == {SHARES: D(50), OTHER: D(0), COINS: D(0)}


def test_years_not_checked_are_refused() -> None:
    for year in (2023, 2028):
        with pytest.raises(LedgerError, match="checked for 2024 to 2027"):
            tax.year_record(book(), Profile(), year)


def test_income_and_tax_taken_are_in_the_record() -> None:
    e = book(
        buy("2026-01-05", "WLD", 10, 1000),
        ev("income", "2026-02-02", account="a", kind="interest", amount=100, tax="26.37", pot="pm"),
        ev("income", "2026-03-02", account="a", kind="dividend", amount=100, symbol="WLD"),
        ev("charge", "2026-04-01", account="a", pot="pm", kind="tax", amount="3.63"),
    )
    r = tax.year_record(e, sale.settings_from_dict({"tax": FUND}).profile, 2026)
    assert r.net[OTHER] == D(170)  # interest in full, 70% of the fund's payout
    assert r.withheld == D(30)


# --- Funds: the yearly advance amount ----------------------------------------------------


def test_advance_amount_is_capped_by_the_rise_and_reduced_by_payouts() -> None:
    # 100 x 70% x 2.53% = 1.771
    assert tax.advance_per_share(2025, FundYear(D(100), D(120))) == D("1.7710")
    assert tax.advance_per_share(2025, FundYear(D(100), D(101))) == D(1)
    assert tax.advance_per_share(2025, FundYear(D(100), D(90))) == 0
    assert tax.advance_per_share(2025, FundYear(D(100), D(120), D("0.771"))) == D(1)
    assert tax.advance_per_share(2025, FundYear(D(100), D(98), D(3))) == 0
    assert tax.advance_per_share(2022, FundYear(D(100), D(120))) == 0


PRICES = {"fund_prices": {"WLD": {"2025": {"start": 100, "end": 120}}}}


def test_advance_amount_counts_as_income_then_comes_off_the_gain_in_full() -> None:
    # Bought in July: 6 of 12 months. 100 shares x 1.771 / 2 = 88.55.
    e = book(buy("2025-07-10", "WLD", 100, 10000))
    s = config(PRICES)
    r = tax.year_record(e, s.profile, 2026)
    assert [i.amount for i in r.items] == [D("61.98")]  # 70% of 88.55, half to even
    # Sold for 12000: (2000 - 88.55) x 70% = 1338.015
    p = plan(e, "WLD", 100, 120, "2026-06-01", s)
    assert p.items[0].amount == D("1338.02")
    # The same year it was bought there is nothing to take off.
    assert plan(e, "WLD", 100, 120, "2025-12-01", s).items[0].amount == D(1400)


def test_missing_fund_prices_are_said_not_guessed() -> None:
    e = book(buy("2025-07-10", "WLD", 100, 10000))
    p = plan(e, "WLD", 100, 120, "2026-06-01", config())
    assert p.items[0].amount == D(1400)
    assert "no fund_prices for 2025" in p.items[0].notes[0]
    assert "no fund_prices for 2025" in p.before.notes[0]


def test_advance_amount_follows_a_later_split() -> None:
    # The fund's prices are per share as it is today, after a 1:2 split.
    e = book(
        buy("2025-01-10", "WLD", 50, 10000),
        sell("2026-02-02", "WLD", 25, 6000),
        ev("split", "2026-03-02", symbol="WLD", new=2),
    )
    r = tax.year_record(e, config(PRICES).profile, 2026)
    # 50 old shares are 100 of today's: 177.10 a year; the 25 sold are 50 of today's: 88.55.
    assert [i.amount for i in r.items] == [D("123.97"), D("638.02")]


# --- One sale ----------------------------------------------------------------------------


def test_costs_and_tax_of_a_share_sale() -> None:
    e = book(buy("2025-02-03", "ACME", 100, 10000))
    s = config({"allowance": 1000, "church_rate": 0}, flat=1, half_spread={"default": "0.001"})
    p = plan(e, "ACME", 50, 200, "2026-06-01", s)
    # 10000 - 10 spread - 1 fee - 5000 cost = 4989 gain, 3989 above the allowance.
    assert (p.value, p.spread, p.fee, p.gain) == (D(10000), D(10), D(1), D(4989))
    assert p.tax == D("997.25") + D("54.84")
    assert p.cost == D(11) + D("1052.09")
    assert (p.before.allowance_left, p.after.allowance_left) == (D(1000), D(0))


def test_a_loss_brings_back_tax_paid_earlier_in_the_year() -> None:
    e = book(
        buy("2025-02-03", "ACME", 30, 3000),
        sell("2026-02-02", "ACME", 10, 4000),
    )
    # 3000 gain: 2000 taxed. Selling ten at 50 loses 500, so 125.00 and 6.875 come back.
    p = plan(e, "ACME", 10, 50, "2026-06-01", config())
    assert p.tax == D(-125) + D("-6.88")


def test_one_coin_too_many_taxes_the_whole_gain() -> None:
    e = book(fund_money(), buy("2026-02-02", "COIN", 100, 1000))
    s = config({"personal_rate": "0.35"})
    assert plan(e, "COIN", 99, 20, "2026-06-01", s).tax == 0  # gain 990
    assert plan(e, "COIN", 100, 20, "2026-06-01", s).tax == D(350)  # gain 1000, all of it
    planner = sale.Planner(e, s, date(2026, 6, 1))
    most = planner.most_without_tax(planner.state.positions["a", "COIN"], D(20))
    assert most is not None and D("99.99") < most < 100


def test_coins_are_free_after_more_than_a_year() -> None:
    e = book(fund_money(), buy("2025-06-01", "COIN", 100, 1000))
    s = config()  # no personal rate needed when nothing is taxed
    assert plan(e, "COIN", 100, 50, "2026-06-01", s).tax is None
    assert plan(e, "COIN", 100, 50, "2026-06-02", s).tax == 0
    assert tax.held_over_a_year(date(2024, 2, 29), date(2025, 3, 1))
    assert not tax.held_over_a_year(date(2024, 2, 29), date(2025, 2, 28))


def test_unknown_cost_gives_no_tax_figure_but_a_ceiling() -> None:
    e = book(ev("receive", "2025-02-03", account="a", symbol="ACME", shares=10, sleeve="companies"))
    p = plan(e, "ACME", 10, 100, "2026-06-01", config())
    assert (p.tax, p.cost, p.gain) == (None, None, None)
    assert p.items[0].at_most == D(1000)
    text = sale.format_plan(p, None)
    assert "not known" in text and "at most 1,000.00" in text


def test_an_unknown_sale_blocks_only_its_own_kind_of_tax() -> None:
    e = book(
        fund_money(),
        ev("receive", "2025-02-03", account="a", symbol="ACME", shares=10, sleeve="companies"),
        sell("2026-02-02", "ACME", 5, 500),
        buy("2026-02-03", "COIN", 10, 1000),
    )
    s = config({"personal_rate": "0.3"})
    assert plan(e, "ACME", 1, 100, "2026-06-01", s).tax is None
    assert plan(e, "COIN", 10, 300, "2026-06-01", s).tax == D(600)


def test_two_unknown_coin_sales_are_not_taken_for_free() -> None:
    e = book(
        ev("receive", "2026-02-03", account="a", symbol="COIN", shares=5, cost=50, sleeve="crypto"),
        sell("2026-03-03", "COIN", 2, 40),
    )
    assert plan(e, "COIN", 2, 20, "2026-06-01", config({"personal_rate": "0.3"})).tax is None


def test_most_without_tax_stops_where_the_allowance_does() -> None:
    e = book(buy("2025-02-03", "ACME", 10, 2000), buy("2025-02-04", "ACME", 20, 200))
    planner = sale.Planner(e, config(), date(2026, 6, 1))
    # At 150 the first ten lose 500, then each share gains 140: (1000 + 500) / 140 = 10.71.
    most = planner.most_without_tax(planner.state.positions["a", "ACME"], D(150))
    assert most is not None and abs(most - (10 + D(1500) / 140)) < D("0.001")


lots = st.lists(st.tuples(st.integers(1, 40), st.integers(1, 6000)), min_size=1, max_size=4)


@settings(max_examples=60, deadline=None)
@given(lots, st.integers(1, 300), st.data())
def test_selling_in_two_steps_costs_the_same_tax(lots: Any, price: int, data: Any) -> None:
    e = book(*(buy(f"2025-02-0{i + 1}", "ACME", n, c) for i, (n, c) in enumerate(lots)))
    total = sum(n for n, _ in lots)
    first = data.draw(st.integers(1, total))
    s = config()
    whole = plan(e, "ACME", total, price, "2026-06-01", s)
    one = plan(e, "ACME", first, price, "2026-06-01", s)
    assert whole.tax is not None and one.tax is not None
    steps = one.tax
    if first < total:
        e2 = ledger.extend(e, [sell("2026-05-04", "ACME", first, first * price)], NOW)
        two = plan(e2, "ACME", total - first, price, "2026-06-01", s)
        assert two.tax is not None
        steps += two.tax
    assert abs(steps - whole.tax) <= D("0.02")


def test_rules_that_need_a_person_stop_the_sale() -> None:
    e = book(buy("2025-02-03", "WLD", 1, 100))
    with pytest.raises(LedgerError, match="add its tax class"):
        plan(e, "WLD", 1, 100, "2026-06-01", sale.settings_from_dict({}))
    s = sale.settings_from_dict({"tax": {"classes": {"WLD": "share"}}})
    with pytest.raises(LedgerError, match="does not fit"):
        plan(e, "WLD", 1, 100, "2026-06-01", s)
    with pytest.raises(LedgerError, match="no costs for account"):
        plan(e, "WLD", 1, 100, "2026-06-01", sale.settings_from_dict({"tax": FUND}))
    with pytest.raises(LedgerError, match="before the ledger's last event"):
        plan(e, "WLD", 1, 100, "2025-01-15", config())
    old = book(
        ev("receive", "2025-02-03", account="a", symbol="WLD", shares=1, cost=1,
           acquired="2017-05-05", sleeve="index")
    )  # fmt: skip
    with pytest.raises(LedgerError, match="before 2018"):
        plan(old, "WLD", 1, 100, "2026-06-01", config())


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ({"taxes": {}}, "unknown key"),
        ({"tax": {"church_rate": 9}}, "fraction below"),
        ({"tax": {"allowance": 5000}}, "at most 2,000"),
        ({"tax": {"classes": {"WLD": "etf"}}}, "use one of"),
        ({"tax": {"losses": {"2026": {"shares": -5}}}}, ">= 0"),
        ({"tax": {"outside": {"26": {}}}}, "not a year"),
        ({"tax": {"fund_prices": {"WLD": {"2025": {"start": 1}}}}}, "start and end"),
        ({"costs": {"a": {"flat": 1}}}, "half_spread"),
        ({"costs": {"a": {"half_spread": {"default": "0.5"}}}}, "is a fraction"),
    ],
)
def test_bad_settings_are_refused(raw: Any, message: str) -> None:
    with pytest.raises(LedgerError, match=message):
        sale.settings_from_dict(raw)


# --- Command line -------------------------------------------------------------------------


class FakePrices:
    def quote(self, ticker: str) -> Quote:
        return Quote(ticker, 120.0, "EUR", datetime.now(UTC), "fake")

    def find(self, isin: str) -> list[Any]:
        return []


class NoFx:
    def eur_rates(self) -> Any:
        raise AssertionError("no rate needed")


def files(tmp_path: Path) -> list[str]:
    e = book(buy("2025-07-10", "WLD", 100, 10000))
    (tmp_path / "d.jsonl").write_text(ledger._lines(e), encoding="utf-8")
    raw = {"tax": {**FUND, **PRICES}, "costs": {"a": {"flat": 1.5, "half_spread": {"default": 0}}}}
    (tmp_path / "s.json").write_text(json.dumps(raw), encoding="utf-8")
    return [str(tmp_path / "d.jsonl"), str(tmp_path / "s.json")]


def test_commands(tmp_path: Path, monkeypatch: Any, capsys: Any) -> None:
    monkeypatch.setattr(valuation, "default_sources", lambda: (FakePrices(), NoFx()))
    args = files(tmp_path)
    before = (tmp_path / "d.jsonl").read_bytes()
    assert cli.main(["sale", *args, "WLD", "--amount", "1200", "--on", "2026-06-01"]) == 0
    out = capsys.readouterr().out
    assert "selling 10 World Fund" in out and "Order fee" in out and "-1.50" in out
    assert "no church tax" in out
    assert cli.main(["tax", *args, "--year", "2026", "--no-live"]) == 0
    assert "Tax record 2026" in capsys.readouterr().out
    assert cli.main(["sale", *args, "WLD", "--shares", "101", "--on", "2026-06-01"]) == 2
    assert "cannot sell 101" in capsys.readouterr().err
    assert (tmp_path / "d.jsonl").read_bytes() == before


def test_holdings_are_listed_cheapest_tax_first() -> None:
    e = book(buy("2025-02-03", "ACME", 100, 1000), buy("2025-02-04", "WLD", 100, 9000))
    planner = sale.Planner(e, config(PRICES), date(2026, 6, 1))
    text = sale.format_holdings(planner, {"ACME": D(100), "WLD": D(100)})
    assert text.index("World Fund") < text.index("Acme")


def test_an_unknown_sale_leaves_the_next_years_losses_unknown() -> None:
    e = book(
        ev("receive", "2025-02-03", account="a", symbol="ACME", shares=5, sleeve="companies"),
        sell("2025-03-03", "ACME", 5, 500),
        buy("2026-02-03", "ACME", 10, 1000),
    )
    assert plan(e, "ACME", 10, 300, "2026-06-01", config()).tax is None
    stated = config({"losses": {"2026": {}}})
    assert plan(e, "ACME", 10, 300, "2026-06-01", stated).tax == D("263.75")


def test_a_coin_held_over_a_year_is_free_even_in_an_unknown_year() -> None:
    e = book(
        ev("receive", "2026-02-03", account="a", symbol="COIN", shares=5, cost=50, sleeve="crypto"),
        sell("2026-03-03", "COIN", 5, 90),
        ev("receive", "2026-03-04", account="a", symbol="COIN", shares=5, cost=50, sleeve="crypto",
           acquired="2024-01-01"),
    )  # fmt: skip
    assert plan(e, "COIN", 5, 1000, "2026-06-01", config()).tax == 0
