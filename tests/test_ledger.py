"""The desk ledger. Every name, amount and date is invented."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from quantdesk import cli
from quantdesk.desk import commands, ledger
from quantdesk.desk.events import Draft, Entry, LedgerError, draft_from_dict
from quantdesk.pm import valuation
from quantdesk.pm.valuation import Quote

D = Decimal
NOW = datetime(2026, 6, 30, 12, 0, tzinfo=UTC)
DAY = date(2026, 1, 5)


def ev(event: str, day: int = 0, /, **fields: Any) -> Draft:
    return draft_from_dict({"type": event, "date": DAY + timedelta(days=day), **fields})


def book(*drafts: Draft) -> list[Entry]:
    """An account with 1,000 EUR for the PM and two described instruments, plus drafts."""
    base = [
        ev("book", book="real"),
        ev("account", account="a", cash=1000),
        ev("instrument", symbol="ACME", name="Acme", kind="company", sector="Industrials"),
        ev("instrument", symbol="WLD", name="World Fund", kind="fund", ticker="WLD.X"),
    ]
    return ledger.extend([], [*base, *drafts], NOW)


FIRST = 5  # id of the first line after `book`'s own


def buy(day: int, shares: Any, amount: Any, fee: Any = 0, symbol: str = "ACME", **kw: Any) -> Draft:
    kw.setdefault("sleeve", "companies" if symbol == "ACME" else "index")
    return ev("buy", day, account="a", symbol=symbol, shares=shares, amount=amount, fee=fee, **kw)


def sell(day: int, shares: Any, amount: Any, **kw: Any) -> Draft:
    return ev("sell", day, account="a", symbol="ACME", shares=shares, amount=amount, **kw)


# --- Positions, cash and lots ---------------------------------------------------------


def test_buy_and_partial_sale_first_in_first_out() -> None:
    s = ledger.replay(
        book(
            buy(1, 10, 100, fee=1),
            buy(2, 10, 200, fee=1),
            sell(3, 15, 300, fee="2", tax="10"),
        )
    )
    p = s.positions["a", "ACME"]
    assert (p.shares, p.cost, p.sleeve) == (D(5), D("100.50"), "companies")
    assert s.cash["a", "pm"] == 1000 - 101 - 201 + 300 - 2 - 10
    first, second = s.realised
    # 298 net over 15 shares: 198.67 for the ten oldest, the remainder for the next five.
    assert (first.shares, first.proceeds, first.cost) == (D(10), D("198.67"), D(101))
    assert (second.shares, second.proceeds, second.cost) == (D(5), D("99.33"), D("100.50"))
    assert first.acquired == DAY + timedelta(days=1)


def test_unknown_cost_stays_unknown() -> None:
    s = ledger.replay(
        book(
            ev("receive", account="a", symbol="ACME", shares=4, sleeve="companies"),
            buy(1, 1, 50),
            sell(2, 2, 100),
        )
    )
    assert s.positions["a", "ACME"].cost is None
    assert s.realised[0].gain is None
    assert "cost_basis" not in ledger.holdings(s)["holdings"][0]
    assert "shares of unknown cost, in 1 sale(s)" in ledger.format_state(s)


def test_transferred_shares_keep_their_place_in_the_queue() -> None:
    old = DAY - timedelta(days=900)
    s = ledger.replay(
        book(
            buy(1, 1, 90),
            ev("receive", 2, account="a", symbol="ACME", shares=1, cost=10, acquired=old),
            sell(3, 1, 100),
        )
    )
    assert (s.realised[0].cost, s.realised[0].acquired) == (D(10), old)


def test_split_changes_shares_not_cost() -> None:
    s = ledger.replay(book(buy(1, 3, 300), ev("split", 2, symbol="ACME", new=10)))
    assert (s.positions["a", "ACME"].shares, s.positions["a", "ACME"].cost) == (D(30), D(300))


def test_cash_moves_between_pots_and_accounts() -> None:
    s = ledger.replay(
        book(
            ev("account", account="b"),
            ev("deposit", 1, account="a", amount="300.10"),
            ev("transfer", 1, account="a", pot="pm", to_account="b", to_pot="trader", amount=200),
            ev("transfer", 2, account="b", pot="trader", to_pot="reserve", amount=50),
            ev("withdrawal", 2, account="a", pot="pm", amount=100),
            ev("charge", 3, account="a", pot="pm", kind="tax", amount="0.10"),
            ev("income", 3, account="a", kind="interest", pot="pm", amount=4, tax=1),
        )
    )
    assert (s.pot("pm"), s.pot("trader"), s.pot("reserve")) == (D(1003), D(150), D(50))
    assert s.total_cash == D(1203)


def test_dividend_goes_to_the_pot_that_holds_the_position() -> None:
    dividend = ev("income", 2, account="a", kind="dividend", symbol="ACME", amount=10, tax=2)
    assert ledger.replay(book(buy(1, 1, 100), dividend)).cash["a", "pm"] == 908
    with pytest.raises(LedgerError, match="which pot"):
        book(dividend)


def test_loss_sale_can_refund_tax() -> None:
    s = ledger.replay(book(buy(1, 1, 100), sell(2, 1, 60, tax=-5)))
    assert s.cash["a", "pm"] == 965
    assert s.realised[0].gain == -40


def test_as_of_shows_a_past_day() -> None:
    entries = book(buy(1, 1, 100), sell(5, 1, 150))
    assert ledger.replay(entries, DAY + timedelta(days=4)).positions["a", "ACME"].shares == 1
    assert ledger.replay(entries).positions == {}


def test_late_entry_is_put_in_date_order() -> None:
    s = ledger.replay(book(buy(5, 1, 200), sell(6, 1, 300), buy(1, 1, 100)))
    assert s.realised[0].cost == 100


def test_followed_companies_keep_the_latest_stage() -> None:
    s = ledger.replay(
        book(
            ev("follow", 1, symbol="ACME", stage="candidate"),
            ev("follow", 9, symbol="ACME", stage="active", thesis="green"),
        )
    )
    assert (s.followed["ACME"].stage, s.followed["ACME"].thesis) == ("active", "green")


def test_reverse_split_and_split_in_one_account() -> None:
    held = {"symbol": "ACME", "shares": 5, "sleeve": "companies"}
    two = [
        ev("account", account="b"),
        ev("receive", 1, account="a", **held),
        ev("receive", 1, account="b", **held),
    ]
    s = ledger.replay(book(*two, ev("split", 2, symbol="ACME", new=1, old=2)))
    assert [p.shares for p in s.positions.values()] == [D("2.5"), D("2.5")]
    # One broker rounded 5/3 its own way; the other account must not inherit that.
    rounded = ev("split", 2, symbol="ACME", new="1.66", old=5, account="b")
    s = ledger.replay(book(*two, rounded))
    assert (s.positions["a", "ACME"].shares, s.positions["b", "ACME"].shares) == (D(5), D("1.66"))


@settings(max_examples=200, deadline=None)
@given(
    sizes=st.lists(st.decimals("0.000001", "50", places=6), min_size=1, max_size=6),
    after=st.decimals("0.000001", "500", places=6),
)
def test_split_lands_on_the_brokers_count_and_can_be_sold_out(
    sizes: list[Decimal], after: Decimal
) -> None:
    drafts = [buy(1 + i, n, 10) for i, n in enumerate(sizes)]
    drafts.append(ev("split", 20, symbol="ACME", new=after, old=sum(sizes)))
    drafts.append(sell(21, after, 100))
    s = ledger.replay(book(*drafts))
    assert s.positions == {}
    assert sum((r.shares for r in s.realised), D(0)) == after
    assert sum((r.cost or D(0) for r in s.realised), D(0)) == 10 * len(sizes)


def test_lot_rounded_away_by_a_split_keeps_its_cost() -> None:
    s = ledger.replay(
        book(
            buy(1, "1.999999", 10),
            buy(2, "0.000001", 10),
            ev("split", 3, symbol="ACME", new="0.000001", old=2),
        )
    )
    p = s.positions["a", "ACME"]
    assert (p.shares, p.cost, len(p.lots)) == (D("0.000001"), D(20), 1)


def test_split_by_ratio_leaves_no_dust() -> None:
    s = ledger.replay(
        book(buy(1, 10, 100), ev("split", 2, symbol="ACME", new=1, old=3), sell(3, "3.333333", 90))
    )
    assert s.positions == {}
    with pytest.raises(LedgerError, match="leaves no shares"):
        book(buy(1, 1, 100), ev("split", 2, symbol="ACME", new=1, old=10**9))


def test_tiny_sale_never_gives_a_lot_negative_proceeds() -> None:
    s = ledger.replay(book(*[buy(1 + i, 1, 1) for i in range(10)], sell(20, 10, "0.06")))
    parts = [r.proceeds for r in s.realised]
    assert min(parts) >= 0 and sum(parts) == D("0.06")


def test_trader_positions_are_paid_from_the_traders_cash() -> None:
    coin = ev("instrument", symbol="COIN", name="Coin", kind="other", sector="Crypto")
    bought = buy(2, 1, 60, symbol="COIN", sleeve="crypto")
    with pytest.raises(LedgerError, match="cash of 'trader'"):
        book(coin, bought)
    move = ev("transfer", 1, account="a", pot="pm", to_pot="trader", amount=100)
    s = ledger.replay(book(coin, move, bought))
    assert (s.pot("pm"), s.pot("trader")) == (D(900), D(40))
    assert "940.00" in ledger.format_state(s)  # the total counts every pot


def test_latest_description_wins_whatever_its_date() -> None:
    newer = ev("instrument", -100, symbol="WLD", name="Renamed", kind="fund")
    assert ledger.replay(book(newer)).instruments["WLD"].name == "Renamed"


def test_last_event_is_not_the_day_the_file_was_made() -> None:
    late_book = draft_from_dict({"type": "book", "book": "real", "date": "2026-06-30"})
    entries = ledger.extend([], [late_book], NOW)
    assert ledger.replay(entries).last is None
    assert "none yet" in ledger.format_state(ledger.replay(entries))
    entries = ledger.extend(entries, [ev("account", account="a", cash=1)], NOW)
    assert ledger.replay(entries).last == DAY


def test_dropped_companies_are_not_shown() -> None:
    s = ledger.replay(book(ev("follow", 1, symbol="ACME", stage="dropped")))
    assert "Acme" not in ledger.format_state(s)


# --- What it refuses ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("drafts", "message"),
    [
        ([buy(1, 1, 100), sell(2, 2, 100)], "holds 1"),
        ([sell(2, 1, 100)], "holds 0"),
        ([buy(1, 1, 1000, fee=1)], "at the end of"),
        ([buy(-1, 1, 10)], "before account"),
        ([ev("deposit", account="typo", amount=5)], "no account 'typo'"),
        ([ev("account", account="a")], "already added"),
        ([buy(1, 1, 10, symbol="NEW", sleeve="stocks")], "not described"),
        ([buy(1, 1, 10, sleeve=None)], "which sleeve"),
        ([buy(1, 1, 10), buy(2, 1, 10, sleeve="stocks")], "belongs to 'companies'"),
        # The PM's cash cannot pay for the Trader's position.
        ([buy(1, 1, 10, symbol="WLD", sleeve="stocks")], "cash of 'trader'"),
        ([ev("split", 1, symbol="ACME", new=2)], "not held"),
        ([buy(1, 1, 10, ref="T1"), buy(2, 1, 10, ref="T1")], "'T1' was already"),
        ([ev("deposit", 400, account="a", amount=5)], "future"),
        ([ev("book", book="paper")], "second book"),
        ([ev("void", entry=1)], "cannot be changed"),
        ([ev("void", entry=77)], "does not exist"),
        (
            [
                ev(
                    "receive",
                    account="a",
                    symbol="ACME",
                    shares=1,
                    sleeve="companies",
                    acquired="2026-01-06",
                )
            ],
            "after it was received",
        ),
    ],
)
def test_refused(drafts: list[Draft], message: str) -> None:
    with pytest.raises(LedgerError, match=message):
        book(*drafts)


@pytest.mark.parametrize(
    ("fields", "message"),
    [
        ({"type": "gift"}, "unknown event type"),
        ({"type": "deposit", "account": "a"}, "missing amount"),
        ({"type": "deposit", "account": "a", "amount": 5, "date": None}, "missing date"),
        ({"type": "deposit", "account": "a", "amount": 5, "amonut": 5}, "unknown field"),
        ({"type": "deposit", "account": "a", "amount": 0.1}, "not a float"),
        ({"type": "deposit", "account": "a", "amount": "1,5"}, "use a point"),
        ({"type": "deposit", "account": "a", "amount": "NaN"}, "finite"),
        ({"type": "deposit", "account": "a", "amount": "1e30"}, "must be below"),
        ({"type": "deposit", "account": "a", "amount": "1e-30"}, "decimals"),
        ({"type": "deposit", "account": "a", "amount": -5}, "more than 0"),
        ({"type": "deposit", "account": "a", "amount": 5, "date": "5.1.2026"}, "not a date"),
        ({"type": "instrument", "symbol": "X", "name": "X", "kind": "company"}, "sector"),
        ({"type": "transfer", "account": "a", "pot": "pm", "to_pot": "pm", "amount": 1}, "pot"),
    ],
)
def test_bad_fields_are_named(fields: dict[str, Any], message: str) -> None:
    with pytest.raises(LedgerError, match=message):
        draft_from_dict({"date": "2026-01-05", **fields})


def test_same_day_cash_is_checked_once_the_day_is_complete() -> None:
    s = ledger.replay(book(buy(1, 1, 1200), ev("deposit", 1, account="a", amount=300)))
    assert s.cash["a", "pm"] == 100


def test_ref_is_unique_within_an_account_only() -> None:
    other = [ev("account", account="b"), ev("deposit", 1, account="b", amount=5, ref="T1")]
    entries = book(buy(1, 1, 10, ref="T1"), *other)
    # A correction may keep its line's ref; a voided line's ref stays used.
    entries = ledger.extend(entries, [buy(1, 1, 11, ref="T1", replaces=FIRST)], NOW)
    entries = ledger.extend(entries, [ev("void", entry=entries[-1].id)], NOW)
    with pytest.raises(LedgerError, match="'T1' was already"):
        ledger.extend(entries, [buy(1, 1, 10, ref="T1")], NOW)


def test_later_file_format_is_refused() -> None:
    with pytest.raises(LedgerError, match="format 2"):
        ledger.extend([], [ev("book", book="real", format=2)], NOW)


# --- Corrections ----------------------------------------------------------------------


def test_correction_replaces_a_line_in_its_place() -> None:
    entries = book(buy(1, 1, 100), sell(1, 1, 150))
    fixed = ledger.extend(entries, [buy(1, 1, 110, replaces=FIRST)], NOW)
    # Sorted by when it was written, the corrected buy would come after the sale.
    assert ledger.replay(fixed).realised[0].gain == 40
    assert len(fixed) == len(entries) + 1  # the wrong line is still there to read
    with pytest.raises(LedgerError, match="already replaced by line 7"):
        ledger.extend(fixed, [buy(1, 1, 120, replaces=FIRST)], NOW)
    again = ledger.extend(fixed, [buy(1, 1, 120, replaces=fixed[-1].id)], NOW)
    assert ledger.replay(again).realised[0].gain == 30


def test_void_needs_the_rest_to_stay_valid() -> None:
    entries = book(buy(1, 1, 100), sell(2, 1, 150))
    with pytest.raises(LedgerError, match="holds 0"):
        ledger.extend(entries, [ev("void", entry=FIRST)], NOW)
    s = ledger.replay(ledger.extend(entries, [ev("void", entry=FIRST + 1)], NOW))
    assert (s.positions["a", "ACME"].shares, s.realised) == (D(1), [])


# --- Nothing is created or lost ---------------------------------------------------------

amounts = st.decimals(min_value="0.01", max_value="500", places=2)
shares = st.decimals(min_value="0.000001", max_value="50", places=6)


@settings(max_examples=60, deadline=None)
@given(
    buys=st.lists(st.tuples(shares, amounts, amounts), min_size=1, max_size=5),
    fractions=st.lists(st.integers(1, 100), max_size=5),
)
def test_shares_cost_and_proceeds_add_up_exactly(
    buys: list[tuple[Decimal, Decimal, Decimal]], fractions: list[int]
) -> None:
    drafts = [ev("deposit", account="a", amount=10_000)]
    drafts += [buy(1 + i, n, a, fee=f) for i, (n, a, f) in enumerate(buys)]
    left, sold = sum((n for n, _, _ in buys), D(0)), D(0)
    net = D(0)
    for i, pct in enumerate(fractions):
        n = (left * pct / 100).quantize(D("0.000001"))
        if n == 0:
            continue
        drafts.append(sell(10 + i, n, "12.34", fee="0.33"))
        left, sold, net = left - n, sold + n, net + D("12.01")
    s = ledger.replay(book(*drafts))
    paid = sum((a + f for _, a, f in buys), D(0))
    held = s.positions.get(("a", "ACME"))
    assert sum((r.shares for r in s.realised), D(0)) == sold
    assert sum((r.proceeds for r in s.realised), D(0)) == net
    assert (D(0) if held is None else held.shares) == left
    cost_left = D(0) if held is None else held.cost
    assert cost_left is not None and cost_left >= 0
    assert cost_left + sum((r.cost or D(0) for r in s.realised), D(0)) == paid
    assert s.total_cash == 11_000 - paid + net


# --- The file -------------------------------------------------------------------------


@pytest.fixture
def path(tmp_path: Path) -> Path:
    p = tmp_path / "desk.jsonl"
    ledger.create(p, "real", NOW)
    ledger.record(p, [e for e in book()[1:]], NOW)
    return p


def test_file_round_trip_only_appends(path: Path) -> None:
    before = path.read_bytes()
    note = "line\u2028separator, ü"
    new = ledger.record(path, [buy(1, "0.1", "10.10", note=note, ref="T9")], NOW)
    assert path.read_bytes().startswith(before)
    assert ledger.read(path) == new
    assert (new[-1].note, new[-1].ref) == (note, "T9")


def test_invalid_batch_writes_nothing(path: Path) -> None:
    before = path.read_bytes()
    with pytest.raises(LedgerError):
        ledger.record(path, [buy(1, 1, 10), sell(2, 5, 10)], NOW)
    assert path.read_bytes() == before


def test_create_never_overwrites(path: Path) -> None:
    with pytest.raises(FileExistsError):
        ledger.create(path, "real", NOW)


def test_damaged_files_are_refused(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines(keepends=True)
    for bad, message in (
        (text[:-5], "cut off"),
        ("", "empty"),
        ("".join(lines[:1] + lines[2:]), "removed"),
        (text + lines[-1], "merged in"),
        (text + "{oops\n", "line 5"),
        (text + "[]\n", "not a JSON object"),
    ):
        path.write_text(bad, encoding="utf-8")
        with pytest.raises(LedgerError, match=message):
            ledger.read(path)


# --- Snapshots ------------------------------------------------------------------------

SNAPSHOT: dict[str, Any] = {
    "account": "broker",
    "as_of": "2026-01-05",
    "cash": "250.50",
    "positions": [
        {"symbol": "ACME", "name": "Acme", "kind": "company", "sector": "Industrials",
         "ticker": "ACME.X", "sleeve": "companies", "shares": "2.5", "cost": "100",
         "acquired": "2024-02-01"},
        {"symbol": "WLD", "name": "World Fund", "kind": "fund", "ticker": "WLD.X",
         "sleeve": "index", "shares": 7},
    ],
}  # fmt: skip


def test_open_from_snapshot_then_reconcile() -> None:
    snap = ledger.snapshot_from_dict(SNAPSHOT)
    entries = ledger.extend([], [ev("book", book="real")], NOW)
    entries = ledger.extend(entries, ledger.opening(snap, entries), NOW)
    assert ledger.reconcile(entries, snap) == []
    trade = ev("sell", 3, account="broker", symbol="ACME", shares=1, amount=60)
    entries = ledger.extend(entries, [trade], NOW)
    assert ledger.reconcile(entries, snap) == []  # the snapshot's day is before the trade
    later = ledger.snapshot_from_dict(
        {**SNAPSHOT, "as_of": "2026-01-20", "positions": [{"symbol": "ACME", "shares": "2.5"}]}
    )
    assert ledger.reconcile(entries, later) == [
        "ACME: ledger 1.5, broker 2.5 (broker minus ledger: +1.0)",
        "WLD: ledger 7, broker 0 (broker minus ledger: -7)",
        "cash: ledger 310.50, broker 250.50 (-60.00)",
    ]


def opened() -> list[Entry]:
    entries = ledger.extend([], [ev("book", book="real")], NOW)
    return ledger.extend(entries, ledger.opening(ledger.snapshot_from_dict(SNAPSHOT), entries), NOW)


@pytest.mark.parametrize(
    "draft",
    [
        ev("buy", account="broker", symbol="ACME", shares=1, amount=100),
        ev("sell", account="broker", symbol="ACME", shares=1, amount=100),
        ev("deposit", account="broker", amount=100),
        ev("charge", account="broker", pot="pm", kind="fee", amount=1),
    ],
)
def test_the_opening_days_trades_are_already_in_the_snapshot(draft: Draft) -> None:
    with pytest.raises(LedgerError, match="already includes it"):
        ledger.extend(opened(), [draft], NOW)


def test_opening_day_still_allows_dividing_the_cash_and_skips_a_split() -> None:
    share = ev("transfer", account="broker", pot="pm", to_pot="trader", amount=50)
    other = [
        ev("account", account="b", cash=10),
        ev("receive", account="b", symbol="ACME", shares=1, sleeve="companies"),
    ]
    entries = ledger.extend(opened(), [share, *other, ev("split", symbol="ACME", new=2)], NOW)
    s = ledger.replay(entries)
    assert s.pot("trader") == 50
    assert s.positions["broker", "ACME"].shares == D("2.5")  # the snapshot is after it
    assert s.positions["b", "ACME"].shares == 2
    across = ev("transfer", account="b", pot="pm", to_account="broker", to_pot="pm", amount=5)
    with pytest.raises(LedgerError, match="already includes it"):
        ledger.extend(entries, [across], NOW)


def lots_snapshot(*lots: dict[str, Any], **extra: Any) -> dict[str, Any]:
    acme = {**SNAPSHOT["positions"][0], "shares": 20, "lots": list(lots), **extra}
    if not extra:
        acme = {k: v for k, v in acme.items() if k not in ("cost", "acquired")}
    return {**SNAPSHOT, "positions": [acme]}


OLD = {"shares": 10, "cost": 100, "acquired": "2024-01-10"}
NEW = {"shares": 10, "cost": 200, "acquired": "2025-01-10"}


def test_opening_position_with_several_lots() -> None:
    entries = ledger.extend([], [ev("book", book="real")], NOW)
    snap = ledger.snapshot_from_dict(lots_snapshot(NEW, OLD))
    entries = ledger.extend(entries, ledger.opening(snap, entries), NOW)
    sale = ev("sell", 3, account="broker", symbol="ACME", shares=10, amount=250)
    s = ledger.replay(ledger.extend(entries, [sale], NOW))
    assert s.realised[0].gain == 150  # the oldest lot; one averaged lot would give 100
    assert "Estimate" not in ledger.format_state(s)


def test_gain_on_an_averaged_cost_is_called_an_estimate() -> None:
    held = ev("receive", account="a", symbol="ACME", shares=20, sleeve="companies", cost=300)
    s = ledger.replay(book(held, sell(1, 10, 250)))
    assert "Estimate: 1 sale(s)" in ledger.format_state(s)


@pytest.mark.parametrize(
    ("snapshot", "message"),
    [
        (lots_snapshot(OLD), "add up to 10, not 20"),
        (lots_snapshot(OLD, NEW, cost=5), "per lot"),
        (lots_snapshot({"shares": 20, "price": 3}), "lots is a list"),
    ],
)
def test_bad_lots(snapshot: dict[str, Any], message: str) -> None:
    with pytest.raises(LedgerError, match=message):
        ledger.snapshot_from_dict(snapshot)


def test_snapshot_older_than_the_account_is_refused() -> None:
    old = ledger.snapshot_from_dict({**SNAPSHOT, "as_of": "2026-01-04"})
    with pytest.raises(LedgerError, match="use a later one"):
        ledger.reconcile(opened(), old)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"cash": None}, "missing cash"),
        ({"extra": 1}, "unknown field"),
        ({"positions": [{"symbol": "ACME", "shares": 1}] * 2}, "listed twice"),
        ({"positions": [{"symbol": "ACME", "shares": 1, "value": 5}]}, "unknown position"),
    ],
)
def test_bad_snapshot(change: dict[str, Any], message: str) -> None:
    with pytest.raises(LedgerError, match=message):
        ledger.snapshot_from_dict({**SNAPSHOT, **change})


# --- Command line, valuation and caps ---------------------------------------------------


class Prices:
    def quote(self, ticker: str) -> Quote:
        price = {"ACME.X": 100.0, "WLD.X": 50.0}[ticker]
        return Quote(ticker, price, "EUR", datetime.now(UTC), "fake")

    def find(self, isin: str) -> list[Any]:
        raise AssertionError("a pinned ticker is never looked up")


class Fx:
    def eur_rates(self) -> tuple[date, dict[str, float]]:
        raise AssertionError("no currency conversion is needed")


def test_command_line_from_empty_file_to_cap_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(commands, "_now", lambda: NOW)
    monkeypatch.setattr(valuation, "default_sources", lambda: (Prices(), Fx()))
    file, snap = str(tmp_path / "desk.jsonl"), tmp_path / "snapshot.json"
    snap.write_text(json.dumps(SNAPSHOT))

    def run(*args: str) -> tuple[int, str]:
        rc = cli.main([*args])
        out = capsys.readouterr()
        return rc, out.out + out.err

    assert run("ledger", "create", file)[0] == 0
    rc, out = run("ledger", "open", file, str(snap))
    assert rc == 0 and "Cost unknown for: WLD" in out
    # book, account, ACME (described, received), WLD (described, received)
    rc, out = run("ledger", "fix", file, "6", "cost=300.10")
    assert rc == 0 and "line 7: 2026-01-05 receive account=broker symbol=WLD" in out
    trade = ("account=broker", "symbol=ACME", "shares=1", "amount=100", "fee=1")
    assert run("ledger", "add", file, "buy", "date=2026-02-01", *trade)[0] == 0
    rc, out = run("ledger", "add", file, "sell", "account=broker", "symbol=ACME", "shares=9",
                  "amount=1")  # fmt: skip
    assert rc == 2 and "Nothing was written" in out
    assert run("ledger", "add", file, "buy", "shares=1", "shares=2")[0] == 2
    rc, out = run("ledger", "show", file)
    assert rc == 0 and "149.50" in out and "300.10" in out
    assert run("ledger", "show", file, "--as-of", "2026-01-06")[1].count("250.50") == 2
    assert run("ledger", "reconcile", file, str(snap))[0] == 0
    later = tmp_path / "later.json"
    later.write_text(json.dumps({**SNAPSHOT, "as_of": "2026-03-01"}))
    assert run("ledger", "reconcile", file, str(later))[0] == 1  # the buy is not in it
    rc, out = run("ledger", "lines", file)
    assert rc == 0 and "[replaced by line 7]" in out and "amount=100 fee=1" in out

    rc, out = run("value", file)
    assert rc == 0
    assert "849.50" in out  # 3.5 x 100 + 7 x 50 + 149.50 cash
    caps = tmp_path / "limits.json"
    caps.write_text(json.dumps({"max_company": 0.08, "max_sector": 0.35}))
    rc, out = run("caps", file, str(caps))
    assert rc == 0 and "41.2%" in out


def test_missing_ticker_is_warned_about(
    path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(commands, "_now", lambda: NOW)
    coin = ["symbol=COIN", "name=Coin", "kind=other", "sector=Crypto"]
    assert cli.main(["ledger", "add", str(path), "instrument", *coin]) == 0
    assert "COIN has no ticker" in capsys.readouterr().out
    assert cli.main(["ledger", "add", str(path), "instrument", *coin, "ticker=COIN-EUR"]) == 0
    assert "no ticker" not in capsys.readouterr().out


def test_recorded_amounts_are_shown_as_understood(
    path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(commands, "_now", lambda: NOW)
    assert cli.main(["ledger", "add", str(path), "deposit", "account=a", "amount=1.500"]) == 0
    assert "amount=1.5" in capsys.readouterr().out.split()
    assert cli.main(["ledger", "add", str(path), "deposit", "account=a", "amount=1500"]) == 0
    assert "amount=1,500" in capsys.readouterr().out.split()


def test_paper_book_is_named_in_the_reports(
    tmp_path: Path, path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(valuation, "default_sources", lambda: (Prices(), Fx()))
    caps = tmp_path / "limits.json"
    caps.write_text(json.dumps({"max_company": 0.08, "max_sector": 0.35}))
    paper = tmp_path / "paper.jsonl"
    ledger.create(paper, "paper", NOW)
    ledger.record(paper, [ev("account", account="a", cash=10)], NOW)
    for file, named in ((paper, True), (path, False)):
        for command in (["value", str(file)], ["caps", str(file), str(caps)]):
            assert cli.main(command) == 0
            assert capsys.readouterr().out.startswith("PAPER BOOK") is named


def test_out_never_overwrites_a_ledger(
    path: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    before = path.read_bytes()
    assert cli.main(["value", str(tmp_path / "any.json"), "--out", str(path)]) == 2
    assert cli.main(["lookthrough", str(tmp_path / "any.json"), "--out", str(path)]) == 2
    assert path.read_bytes() == before


@pytest.mark.parametrize("action", ["add", "fix", "open"])
def test_every_writing_command_refuses_a_real_ledger_in_the_public_repo(
    action: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # A stand-in for a checkout of this repository, with a real ledger copied into it.
    monkeypatch.setattr(commands, "_now", lambda: NOW)
    (tmp_path / "src" / "quantdesk").mkdir(parents=True)
    (tmp_path / "src" / "quantdesk" / "cli.py").touch()
    snap = tmp_path / "s.json"
    snap.write_text(json.dumps(SNAPSHOT))
    args = {
        "add": ["deposit", "account=a", "amount=5"],
        "fix": ["2", "cash=5"],
        "open": [str(snap)],
    }[action]
    for kind, code in (("real", 2), ("paper", 0)):
        file = tmp_path / f"{kind}.jsonl"
        ledger.create(file, kind, NOW)
        ledger.record(file, [ev("account", account="a")], NOW)
        before = file.read_bytes()
        assert cli.main(["ledger", action, str(file), *args]) == code
        assert (file.read_bytes() == before) is (kind == "real")
    assert "public repository" in capsys.readouterr().err


def test_real_ledger_is_refused_inside_the_public_repo(
    capsys: pytest.CaptureFixture[str],
) -> None:
    inside = Path(cli.__file__).parents[2] / "never-written.jsonl"
    assert cli.main(["ledger", "create", str(inside)]) == 2
    assert "public repository" in capsys.readouterr().err
    assert not inside.exists()
