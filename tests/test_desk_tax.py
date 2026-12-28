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
    p = Profile(losses={2025: {COINS: D(1500)}, 2026: {OTHER: D(50)}})
    # Only the pot that is named is overruled; the other two keep what they carried.
    r = tax.year_record(e, p, 2026)
    assert r.losses_in == {SHARES: D(600), OTHER: D(50), COINS: D(1500)}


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
    assert any("no fund_prices for 2025" in n for n in p.before.notes)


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


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ({"taxes": {}}, "unknown key"),
        ({"tax": {"church_rate": 9}}, "fraction below"),
        ({"tax": {"allowance": 5000}}, "at most 2,000"),
        ({"tax": {"classes": {"WLD": "etf"}}}, "use one of"),
        ({"tax": {"losses": {"2026": {"shares": -5}}}}, ">= 0"),
        ({"tax": {"outside": {"26": {}}}}, "not a year"),
        ({"tax": {"losses": {"2023": {}}}}, "checked for 2024"),
        ({"tax": {"outside": {"2026": {"foreign_tax": -5}}}}, ">= 0"),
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
    out = capsys.readouterr().out
    assert "Tax record 2026" in out and "PAPER" not in out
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
    # Capital has two pots: stating one does not settle the other.
    half = config({"losses": {"2026": {"other": 0}}})
    assert plan(e, "ACME", 10, 300, "2026-06-01", half).tax is None
    stated = config({"losses": {"2026": {"shares": 0, "other": 0}}})
    assert plan(e, "ACME", 10, 300, "2026-06-01", stated).tax == D("263.75")


def test_a_coin_held_over_a_year_is_free_even_in_an_unknown_year() -> None:
    e = book(
        ev("receive", "2026-02-03", account="a", symbol="COIN", shares=5, cost=50, sleeve="crypto"),
        sell("2026-03-03", "COIN", 5, 90),
        ev("receive", "2026-03-04", account="a", symbol="COIN", shares=5, cost=50, sleeve="crypto",
           acquired="2024-01-01"),
    )  # fmt: skip
    assert plan(e, "COIN", 5, 1000, "2026-06-01", config()).tax == 0


# --- Each rule on its own -----------------------------------------------------------------


def receive(on: str, symbol: str, shares: Any, **kw: Any) -> Any:
    return ev("receive", on, account="a", symbol=symbol, shares=shares, sleeve=SLEEVE[symbol], **kw)


def dividend(on: str, symbol: str, amount: Any, **kw: Any) -> Any:
    return ev("income", on, account="a", kind="dividend", symbol=symbol, amount=amount, **kw)


def year(entries: list[Entry], y: int = 2026, profile: Any = None) -> tax.YearRecord:
    return tax.year_record(entries, config(profile).profile, y)


@pytest.mark.parametrize(
    ("name", "counted"),
    [("equity_fund", 70), ("mixed_fund", 85), ("property_fund", 40),
     ("foreign_property_fund", 20), ("other_fund", 100)],
)  # fmt: skip
def test_the_exempt_part_covers_gains_losses_and_payouts(name: str, counted: int) -> None:
    s = config({"classes": {"WLD": name}})
    e = book(buy("2026-01-05", "WLD", 10, 1000), dividend("2026-02-02", "WLD", 100))
    assert plan(e, "WLD", 10, 110, "2026-06-01", s).items[0].amount == counted
    assert plan(e, "WLD", 10, 90, "2026-06-01", s).items[0].amount == -counted
    assert tax.year_record(e, s.profile, 2026).net[OTHER] == counted


def test_published_base_rates() -> None:
    # In basis points, 2018 to 2026, from the finance ministry's yearly letters.
    published = [87, 52, 7, -45, -5, 255, 229, 253, 320]
    assert [tax.BASE_RATE[y] * 10000 for y in range(2018, 2027)] == published


def test_a_dividend_on_shares_cannot_be_set_against_share_losses() -> None:
    e = book(
        buy("2026-01-05", "ACME", 10, 5000),
        dividend("2026-02-02", "ACME", 2000),
        sell("2026-03-02", "ACME", 5, 500),
    )
    r = year(e)
    assert (r.net[SHARES], r.net[OTHER]) == (D(-2000), D(2000))
    assert r.tax.income_tax == D(250)


def test_foreign_tax_is_credited() -> None:
    e = book(
        buy("2026-01-05", "ACME", 10, 1000),
        dividend("2026-02-02", "ACME", 5000, foreign_tax=750),
    )
    assert ledger.replay(e).cash["a", "pm"] == 100000 - 1000 + 4250
    r = year(e)
    # (4000 - 4 x 750) / 4 = 250.00, and 13.75 on it.
    assert (r.tax.capital, r.tax.credited) == (D("263.75"), D(750))
    assert (r.withheld, r.withheld_abroad) == (D(0), D(750))
    assert "750.00 can be credited" in tax.format_year(r)
    # With 9% church tax: 1000 / 4.09
    assert year(e, profile={"church_rate": "0.09"}).tax.income_tax == D("244.50")


def test_foreign_tax_credit_has_limits() -> None:
    held = buy("2026-01-05", "ACME", 10, 1000)
    # The allowance covers the dividend: nothing to credit against, and no refund.
    small = book(held, dividend("2026-02-02", "ACME", 800, foreign_tax=120))
    assert (year(small).tax.capital, year(small).tax.credited) == (D(0), D(0))
    # The unused credit then lowers the tax of a sale: (800 + 1200 - 1000 - 4 x 120) / 4.
    assert plan(small, "ACME", 10, 220, "2026-06-01", config()).capital_tax == D(130) + D("7.15")
    # 30% kept abroad: only 15 points count, and the report says so.
    high = year(book(held, dividend("2026-02-02", "ACME", 5000, foreign_tax=1500)))
    assert high.foreign == D(750)
    assert any("750.00 EUR of foreign tax is not credited" in n for n in high.notes)
    fund = year(book(buy("2026-01-05", "WLD", 1, 10),
                     dividend("2026-02-02", "WLD", 100, foreign_tax=15)))  # fmt: skip
    assert fund.foreign == 0
    merged = year(book(held, dividend("2026-02-02", "ACME", 100, tax=15)))
    assert any("Record what was kept abroad" in n for n in merged.notes)


def test_income_outside_the_ledger_counts() -> None:
    r = year(book(), profile={"outside": {"2026": {"other": 3000, "foreign_tax": 100}}})
    assert r.tax.income_tax == D(400)  # (2000 - 400) / 4


def test_tax_taken_adds_up_sales_income_and_charges() -> None:
    e = book(
        buy("2026-01-05", "ACME", 10, 1000),
        sell("2026-02-02", "ACME", 5, 900, tax="30"),
        dividend("2026-02-03", "ACME", 100, tax="4"),
        ev("charge", "2026-02-04", account="a", pot="pm", kind="tax", amount="2"),
        ev("charge", "2026-02-04", account="a", pot="pm", kind="fee", amount="1"),
    )
    assert year(e).withheld == 36


@pytest.mark.parametrize(
    ("symbol", "bought"), [("ACME", "2008-12-31"), ("WLD", "2017-12-31")], ids=["share", "fund"]
)
def test_purchases_under_older_rules_are_not_modelled(symbol: str, bought: str) -> None:
    e = book(
        receive("2025-02-03", symbol, 1, cost=1, acquired=bought),
        buy("2025-02-04", "ACME", 1, 100),
    )
    p = plan(e, symbol, 1, 100, "2026-06-01", config())
    assert p.tax is None and "not modelled" in p.items[0].notes[0]
    # The table still lists everything.
    planner = sale.Planner(e, config(), date(2026, 6, 1))
    assert "Acme" in sale.format_holdings(planner, {"ACME": D(100), "WLD": D(100)})
    after = str(date.fromisoformat(bought).replace(day=1, month=1, year=int(bought[:4]) + 1))
    ok = book(receive("2025-02-03", symbol, 1, cost=1, acquired=after))
    assert plan(ok, symbol, 1, 100, "2026-06-01", config()).tax is not None


def two_accounts() -> list[Entry]:
    return book(
        ev("account", "2025-01-01", account="b", cash=10000),
        buy("2025-01-10", "WLD", 100, 1000),
        buy("2025-01-10", "WLD", 100, 1000, account="b"),
        buy("2025-01-10", "ACME", 10, 1000),
        buy("2025-01-10", "ACME", 10, 1000, account="b"),
        sell("2026-02-02", "ACME", 1, 100),
        ev("sell", "2026-02-02", account="b", symbol="ACME", shares=1, amount=100),
        ev("split", "2026-03-02", symbol="WLD", new=2, account="b"),
    )


def test_a_split_in_one_account_leaves_the_other_alone() -> None:
    # 1.771 a share: 100 shares in one account, 200 of today's in the other, 70% of it.
    advances = [
        i.amount for i in year(two_accounts(), profile=PRICES).items if "advance" in i.label
    ]
    assert advances == [D("123.97"), D("247.94")]


def test_a_sale_before_a_split_on_the_same_day() -> None:
    e = book(
        buy("2025-01-10", "WLD", 50, 10000),
        sell("2026-03-02", "WLD", 25, 6000),
        ev("split", "2026-03-02", symbol="WLD", new=2),
    )
    assert year(e, profile=PRICES).items[-1].amount == D("638.02")


def test_costs_by_symbol_then_class_then_default() -> None:
    c = sale.settings_from_dict(
        {"costs": {"a": {"flat": 1, "rate": "0.002", "minimum": 3,
                         "half_spread": {"default": "0.003", "share": "0.002", "ACME": "0.001"}}}}
    ).costs["a"]  # fmt: skip
    assert [c.spread(*x) for x in (("ACME", "share"), ("ZORB", "share"), ("WLD", "coin"))] == [
        D("0.001"), D("0.002"), D("0.003"),
    ]  # fmt: skip
    assert (c.fee(D(100)), c.fee(D(5000))) == (D(3), D(11))
    s = config(half_spread={"default": 0, "share": "0.01"})
    p = plan(book(buy("2025-02-03", "ACME", 1, 50)), "ACME", 1, 100, "2026-06-01", s)
    assert p.spread == D(1)


def test_ceiling_for_a_coin_without_a_date_is_its_gain() -> None:
    e = book(receive("2026-02-03", "COIN", 5, cost=50))
    assert plan(e, "COIN", 5, 100, "2026-06-01", config()).items[0].at_most == D(450)


# --- How much is free ---------------------------------------------------------------------


def most(entries: list[Entry], symbol: str, price: Any, s: sale.Settings) -> Decimal | None:
    planner = sale.Planner(entries, s, date(2026, 6, 1))
    return planner.most_without_tax(planner.state.positions["a", symbol], D(price))


def test_a_later_loss_can_make_a_larger_sale_free_again() -> None:
    e = book(buy("2025-02-03", "ACME", 10, 1000), buy("2025-02-04", "ACME", 10, 4500))
    assert most(e, "ACME", 300, config()) == 20
    # Then a third lot, taxed at its end: 500 + 100 a share reaches 1000 after five more.
    e = book(buy("2025-02-03", "ACME", 10, 1000), buy("2025-02-04", "ACME", 10, 4500),
             buy("2025-02-05", "ACME", 10, 2000))  # fmt: skip
    got = most(e, "ACME", 300, config())
    assert got is not None and abs(got - 25) < D("0.001")


def test_free_coins_do_not_need_the_personal_rate() -> None:
    e = book(fund_money(), buy("2025-02-03", "COIN", 10, 100), buy("2026-02-03", "COIN", 100, 1000))
    # Ten old coins are free, then 40 of gain each: just under 25 more stay below 1000.
    for s in (config(), config({"personal_rate": "0.3"})):
        got = most(e, "COIN", 50, s)
        assert got is not None and D("34.99") < got < 35
    assert plan(e, "COIN", 110, 50, "2026-06-01", config()).tax is None


@settings(max_examples=60, deadline=None)
@given(lots, st.integers(1, 300))
def test_the_free_amount_is_the_largest_free_one(lots: Any, price: int) -> None:
    e = book(*(buy(f"2025-02-0{i + 1}", "ACME", n, c * 5) for i, (n, c) in enumerate(lots)))
    got = most(e, "ACME", price, config())
    free = [n for n in range(1, sum(n for n, _ in lots) + 1)
            if (plan(e, "ACME", n, price, "2026-06-01", config()).tax or 0) <= 0]  # fmt: skip
    assert got is not None and int(got + D("0.001")) == max(free, default=0)


# --- What a figure is worth ----------------------------------------------------------------


def test_a_missing_fund_price_labels_the_figures() -> None:
    e = book(buy("2025-01-10", "WLD", 100, 10000), buy("2025-01-10", "ACME", 10, 1000))
    s = config()
    r = tax.year_record(e, s.profile, 2026)
    assert r.bounds == tax.LOW and "at least" in tax.format_year(r)
    # Other gains: the fund's missing income would use up allowance, so at least this much.
    share = plan(e, "ACME", 10, 300, "2026-06-01", s)
    assert share.bounds == tax.LOW and "Tax (at least)" in sale.format_plan(share, D(1))
    # A loss brings back at least as much, so the "tax" is at most this.
    assert plan(e, "ACME", 10, 50, "2026-06-01", s).bounds == tax.HIGH
    # The fund itself: gain too high, income before it too low.
    assert plan(e, "WLD", 100, 150, "2026-06-01", s).bounds == tax.LOW | tax.HIGH
    # Bought within the ledger's last months and no advance yet: exact.
    assert plan(e, "WLD", 100, 150, "2025-06-01", s).bounds == tax.EXACT
    # Opened this year, held longer: only the gain is off.
    late = book(receive("2026-02-02", "WLD", 100, cost=10000, acquired="2025-01-10"),
                opened="2026-01-01")  # fmt: skip
    p = plan(late, "WLD", 100, 150, "2026-06-01", s)
    text = sale.format_plan(p, D(1))
    assert p.bounds == tax.HIGH
    assert "Tax (at most)" in text and "You keep (at least)" in text


@settings(max_examples=60, deadline=None)
@given(st.integers(20, 400), st.integers(20, 400), st.integers(0, 3000))
def test_labels_hold_against_the_full_figures(fund: int, share: int, other: int) -> None:
    e = book(buy("2025-01-10", "WLD", 100, 10000), buy("2025-01-10", "ACME", 10, 1000))
    base = {"outside": {"2026": {"other": other}}}
    guess, true = config(base), config({**base, **PRICES})
    for symbol, price in (("ACME", share), ("WLD", fund)):
        n = 10 if symbol == "ACME" else 100
        a = plan(e, symbol, n, price, "2026-06-01", guess)
        b = plan(e, symbol, n, price, "2026-06-01", true)
        assert a.tax is not None and b.tax is not None
        assert "low" in a.bounds or b.tax <= a.tax + D("0.02")
        assert "high" in a.bounds or b.tax >= a.tax - D("0.02")


def test_labels_carry_into_the_next_year_until_losses_are_stated() -> None:
    e = book(buy("2025-01-10", "WLD", 100, 10000), sell("2026-02-02", "WLD", 100, 9000))
    assert year(e, 2027).bounds == tax.LOW | tax.HIGH
    stated = {"losses": {"2027": {"shares": 0, "other": 0}}}
    assert year(e, 2027, stated).bounds == tax.EXACT


def test_the_notes_say_what_is_assumed_or_missing() -> None:
    def notes(e: list[Entry], y: int = 2026, profile: Any = None) -> str:
        r = year(e, y, profile)
        return "\n".join([*r.notes, *r.law_notes])

    assert "'a' was added on 2026-01-01" in notes(book(opened="2026-01-01"))
    assert "was added" not in notes(book(opened="2026-01-01"), 2026, {"outside": {"2026": {}}})
    assert "loss certificate" in notes(two_accounts(), 2026, PRICES)
    assert "no unused losses (shares, other, coins)" in notes(book())
    zero = {"losses": {"2025": {"shares": 0, "other": 0, "coins": 0}}}
    assert notes(book(), 2026, zero) == ""
    rich = {**zero, "outside": {"2026": {"other": 5000}}}
    assert "§ 32d (6)" in notes(book(), 2026, rich)
    lost = {"losses": {"2027": {"shares": 100, "other": 0, "coins": 0}}}
    assert "may come during 2027" in notes(book(), 2027, lost)
    assert "may come during 2027" not in notes(book(), 2026, zero)


def test_coin_notes() -> None:
    e = book(fund_money(), buy("2027-01-04", "COIN", 1, 100), buy("2027-01-05", "COIN", 1, 100))
    s = config({"personal_rate": "0.3"})
    text = "\n".join(plan(e, "COIN", 1, 100, "2027-06-01", s).items[0].notes)
    assert "draft law" in text and "assumed to be a coin itself" in text
    named = config({"personal_rate": "0.3", "classes": {**FUND["classes"], "COIN": "coin"}})
    text = "\n".join(plan(e, "COIN", 1, 100, "2027-06-01", named).items[0].notes)
    assert "assumed" not in text


def test_an_account_from_before_the_checked_years_still_reports() -> None:
    e = book(buy("2023-02-03", "ACME", 10, 1000), opened="2023-01-01")
    r = year(e)
    assert r.tax.capital == 0
    assert any("before 2024 are not worked out" in n for n in r.notes)


def test_a_paper_book_says_so_and_a_worthless_sale_has_no_percentage(
    tmp_path: Path, capsys: Any
) -> None:
    base = [ev("book", "2025-01-01", book="paper"), *(x for x in book()[1:])]
    e = ledger.extend([], [*base, buy("2025-02-03", "ACME", 1, 100)], NOW)
    args = files(tmp_path)
    (tmp_path / "d.jsonl").write_text(ledger._lines(e), encoding="utf-8")
    tiny = ["ACME", "--shares", "0.000001", "--price", "1", "--on", "2026-06-01"]
    assert cli.main(["sale", *args, *tiny]) == 0
    out = capsys.readouterr().out
    assert out.startswith("PAPER BOOK") and "of the value" not in out
