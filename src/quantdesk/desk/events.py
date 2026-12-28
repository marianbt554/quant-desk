"""The ledger's event types and their one-line JSON form.

Each event type is a small frozen dataclass. A field's `parse` metadata turns JSON (or
command-line text) into the typed value and rejects anything else, so the file format,
the command line and the Python API share one set of checks. Quantities and money are
`Decimal`, written as strings: 0.1 + 0.2 must be 0.3 in a record that has to agree with
a broker to the cent.

All money is in EUR, as it moved on the account. For a trade in another currency that
is the EUR amount the broker booked, not a rate looked up afterwards.
"""

# ruff: noqa: RUF009  (_req and _opt return dataclass fields, not shared defaults)
from __future__ import annotations

import dataclasses
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, ClassVar

from quantdesk.pm.concentration import canonical_sector, normalise_key

FORMAT = 1
ZERO = Decimal(0)
MAX_PLACES = 12
_TOO_LARGE = Decimal(10) ** 12

# Who a position belongs to, and which pot of cash pays for it. The PM's three sleeves
# share one pot, as do the Trader's; the Trader's locked reserve is a pot of its own that
# no sleeve can spend.
SLEEVE_POT: Mapping[str, str] = {
    "index": "pm",
    "etfs": "pm",
    "companies": "pm",
    "crypto": "trader",
    "options": "trader",
    "stocks": "trader",
}
POTS = ("pm", "trader", "reserve")


class LedgerError(ValueError):
    """The record is not valid, or the change asked for would make it so."""


def _text(v: object) -> str:
    if not isinstance(v, str) or not v.strip() or "\n" in v:
        raise ValueError("must be a non-empty line of text")
    return v.strip()


def _decimal(v: object) -> Decimal:
    if isinstance(v, float):
        raise ValueError("must be written as a string or a whole number, not a float")
    if isinstance(v, bool) or not isinstance(v, (int, str, Decimal)):
        raise ValueError("must be a number")
    try:
        d = Decimal(v)
    except InvalidOperation:
        raise ValueError(f"{v!r} is not a number (use a point for decimals)") from None
    if not d.is_finite():
        raise ValueError("must be finite")
    # Within these limits sums are exact in Decimal's 28 digits.
    if abs(d) >= _TOO_LARGE or (d and int(d.normalize().as_tuple().exponent) < -MAX_PLACES):
        raise ValueError(f"must be below {_TOO_LARGE:,f} with at most {MAX_PLACES} decimals")
    return d


def _positive(v: object) -> Decimal:
    d = _decimal(v)
    if d <= 0:
        raise ValueError("must be more than 0")
    return d


def _non_negative(v: object) -> Decimal:
    d = _decimal(v)
    if d < 0:
        raise ValueError("must not be negative")
    return d


def _non_zero(v: object) -> Decimal:
    d = _decimal(v)
    if d == 0:
        raise ValueError("must not be 0")
    return d


def parse_date(v: object) -> date:
    if isinstance(v, date) and not isinstance(v, datetime):
        return v
    try:
        return date.fromisoformat(str(v))
    except ValueError:
        raise ValueError(f"{v!r} is not a date (YYYY-MM-DD)") from None


def _symbol(v: object) -> str:
    return normalise_key(_text(v))


def _sector(v: object) -> str:
    return canonical_sector(_text(v))


def _one_of(*allowed: str) -> Callable[[object], str]:
    def parse(v: object) -> str:
        if v not in allowed:
            raise ValueError(f"must be one of: {', '.join(allowed)}")
        return str(v)

    return parse


_sleeve = _one_of(*SLEEVE_POT)
_pot = _one_of(*POTS)


def _req(parse: Callable[[object], Any]) -> Any:
    return field(metadata={"parse": parse})


def _opt(parse: Callable[[object], Any], default: Any = None) -> Any:
    return field(default=default, metadata={"parse": parse})


@dataclass(frozen=True, kw_only=True)
class Body:
    """Base of every event type. `TYPE` is its name in the file."""

    TYPE: ClassVar[str]


@dataclass(frozen=True, kw_only=True)
class Book(Body):
    """Always the first line. A paper book is a separate file with the same rules, so
    simulated trades can never be added to the real record by a wrong flag."""

    TYPE = "book"
    book: str = _req(_one_of("real", "paper"))
    format: int = field(default=FORMAT, metadata={"parse": lambda v: int(str(v))})


@dataclass(frozen=True, kw_only=True)
class Account(Body):
    """An account at a broker or exchange, and the cash in it on the day it is added.
    Nothing can be dated before that day: the opening balance already includes it.

    `balance` says when on that day the opening was taken. A broker's snapshot is from
    the "end", so that day's trades are in it and are refused as well. An account opened
    by hand is from the "start", and its first deposit can be dated the same day."""

    TYPE = "account"
    account: str = _req(_text)
    cash: Decimal = _opt(_non_negative, ZERO)
    pot: str = _opt(_pot, "pm")
    balance: str = _opt(_one_of("start", "end"), "start")


@dataclass(frozen=True, kw_only=True)
class Instrument(Body):
    """What a symbol is. Recording it again replaces the earlier description."""

    TYPE = "instrument"
    symbol: str = _req(_symbol)
    name: str = _req(_text)
    kind: str = _req(_one_of("company", "fund", "other"))
    sector: str | None = _opt(_sector)
    ticker: str | None = _opt(_text)

    def __post_init__(self) -> None:
        if self.kind == "company" and self.sector is None:
            raise ValueError("a company needs a sector; the sector cap counts it")
        if self.kind == "fund" and self.sector is not None:
            raise ValueError("a fund's sectors come from its look-through; leave sector out")


@dataclass(frozen=True, kw_only=True)
class Receive(Body):
    """Shares that arrive without a purchase: an opening position or a transfer in.

    `cost` is the total paid, fees included, and `acquired` the original purchase date.
    Either may be left out when it is not known. An unknown cost stays unknown in every
    figure built on it; it is never taken to be zero. Without a purchase date the shares
    count as the oldest held, and a gain on them is an estimate: a cost that has no date
    is usually an average over several purchases."""

    TYPE = "receive"
    account: str = _req(_text)
    symbol: str = _req(_symbol)
    shares: Decimal = _req(_positive)
    sleeve: str | None = _opt(_sleeve)
    cost: Decimal | None = _opt(_non_negative)
    acquired: date | None = _opt(parse_date)


@dataclass(frozen=True, kw_only=True)
class Buy(Body):
    """`amount` is shares times price, before the fee; cash falls by amount + fee."""

    TYPE = "buy"
    account: str = _req(_text)
    symbol: str = _req(_symbol)
    shares: Decimal = _req(_positive)
    amount: Decimal = _req(_positive)
    fee: Decimal = _opt(_non_negative, ZERO)
    sleeve: str | None = _opt(_sleeve)


@dataclass(frozen=True, kw_only=True)
class Sell(Body):
    """`amount` is before fee and tax; cash rises by amount - fee - tax. A negative
    `tax` is a refund, which a broker books when a loss offsets an earlier gain."""

    TYPE = "sell"
    account: str = _req(_text)
    symbol: str = _req(_symbol)
    shares: Decimal = _req(_positive)
    amount: Decimal = _req(_non_negative)
    fee: Decimal = _opt(_non_negative, ZERO)
    tax: Decimal = _opt(_decimal, ZERO)


@dataclass(frozen=True, kw_only=True)
class Deposit(Body):
    """New money from outside. It goes to the PM unless a pot is named."""

    TYPE = "deposit"
    account: str = _req(_text)
    amount: Decimal = _req(_positive)
    pot: str = _opt(_pot, "pm")


@dataclass(frozen=True, kw_only=True)
class Withdrawal(Body):
    TYPE = "withdrawal"
    account: str = _req(_text)
    pot: str = _req(_pot)
    amount: Decimal = _req(_positive)


@dataclass(frozen=True, kw_only=True)
class Transfer(Body):
    """Cash moved between pots, accounts or both. Not new money and not a withdrawal."""

    TYPE = "transfer"
    account: str = _req(_text)
    pot: str = _req(_pot)
    to_pot: str = _req(_pot)
    amount: Decimal = _req(_positive)
    to_account: str | None = _opt(_text)

    def __post_init__(self) -> None:
        if self.pot == self.to_pot and self.to_account in (None, self.account):
            raise ValueError("a transfer needs a different pot or account to go to")


@dataclass(frozen=True, kw_only=True)
class Income(Body):
    """A dividend or interest; `amount` is before any tax. `tax` is what was withheld for
    Germany and `foreign_tax` what the paying company's country kept: the tax record
    credits it against the German tax. A dividend goes to the pot of the position that
    paid it unless a pot is named."""

    TYPE = "income"
    account: str = _req(_text)
    kind: str = _req(_one_of("dividend", "interest"))
    amount: Decimal = _req(_positive)
    tax: Decimal = _opt(_decimal, ZERO)
    foreign_tax: Decimal = _opt(_non_negative, ZERO)
    symbol: str | None = _opt(_symbol)
    pot: str | None = _opt(_pot)

    def __post_init__(self) -> None:
        if self.kind == "dividend" and self.symbol is None:
            raise ValueError("a dividend needs the symbol that paid it")


@dataclass(frozen=True, kw_only=True)
class Charge(Body):
    """A fee or tax that belongs to no trade, such as the yearly flat-amount tax on
    accumulating funds. A negative amount is a refund."""

    TYPE = "charge"
    account: str = _req(_text)
    pot: str = _req(_pot)
    kind: str = _req(_one_of("fee", "tax"))
    amount: Decimal = _req(_non_zero)


@dataclass(frozen=True, kw_only=True)
class Split(Body):
    """A share split, in every account unless one is named: `new` shares for each
    `old`. Cost is unchanged.

    If a broker rounded the result, name the account and give its share counts after and
    before the split as `new` and `old`, so the ledger lands on that broker's number."""

    TYPE = "split"
    symbol: str = _req(_symbol)
    new: Decimal = _req(_positive)
    old: Decimal = _opt(_positive, Decimal(1))
    account: str | None = _opt(_text)


@dataclass(frozen=True, kw_only=True)
class Follow(Body):
    """A company's stage on the PM's list and the state of its thesis."""

    TYPE = "follow"
    symbol: str = _req(_symbol)
    stage: str = _req(_one_of("candidate", "active", "dropped"))
    thesis: str = _opt(_one_of("none", "green", "amber", "red"), "none")


@dataclass(frozen=True, kw_only=True)
class Void(Body):
    """Cancels an earlier line that should never have been recorded. To correct a line
    instead, record the right one with `replaces`."""

    TYPE = "void"
    entry: int = field(metadata={"parse": lambda v: int(str(v))})


BODIES: Mapping[str, type[Body]] = {
    c.TYPE: c
    for c in (
        Book, Account, Instrument, Receive, Buy, Sell, Deposit, Withdrawal,
        Transfer, Income, Charge, Split, Follow, Void,
    )
}  # fmt: skip


@dataclass(frozen=True, kw_only=True)
class Draft:
    """An event before it has a place in the ledger.

    `ref` is the broker's own id for the transaction. One account cannot hold the same
    ref twice, not even after the line was voided, so importing an export a second time
    can neither double-count a transaction nor bring back a voided one."""

    body: Body
    on: date
    replaces: int | None = None
    ref: str | None = None
    note: str | None = None


@dataclass(frozen=True, kw_only=True)
class Entry(Draft):
    """One line of the ledger. `recorded_at` says when it was written, `on` when it
    happened."""

    id: int
    recorded_at: str


_ENVELOPE = {"id", "type", "date", "recorded_at", "replaces", "ref", "note"}


def draft_from_dict(d: Mapping[str, object]) -> Draft:
    """Parse and check one event's fields. Raises LedgerError naming the field."""
    kind = d.get("type")
    cls = BODIES.get(kind) if isinstance(kind, str) else None
    if cls is None:
        raise LedgerError(f"unknown event type {kind!r}; use one of: {', '.join(BODIES)}")
    fields = {f.name: f for f in dataclasses.fields(cls)}
    unknown = sorted(set(d) - set(fields) - _ENVELOPE)
    if unknown:
        raise LedgerError(
            f"{kind}: unknown field(s) {', '.join(unknown)}; it takes: {', '.join(fields)}"
        )

    def read(name: str, parse: Callable[[object], Any]) -> Any:
        try:
            return parse(d[name])
        except ValueError as e:
            raise LedgerError(f"{kind}: {name} {e}") from None

    missing = [
        n for n, f in fields.items() if f.default is dataclasses.MISSING and d.get(n) is None
    ]
    if d.get("date") is None:
        missing.append("date")
    if missing:
        raise LedgerError(f"{kind}: missing {', '.join(missing)}")
    values = {n: read(n, f.metadata["parse"]) for n, f in fields.items() if d.get(n) is not None}
    try:
        body = cls(**values)
    except ValueError as e:
        raise LedgerError(f"{kind}: {e}") from None
    return Draft(
        body=body,
        on=read("date", parse_date),
        replaces=None if d.get("replaces") is None else read("replaces", lambda v: int(str(v))),
        ref=None if d.get("ref") is None else read("ref", _text),
        note=None if d.get("note") is None else read("note", _text),
    )


def _plain(v: object) -> object:
    if isinstance(v, Decimal):
        return format(v, "f")
    if isinstance(v, date):
        return v.isoformat()
    return v


def entry_to_dict(e: Entry) -> dict[str, object]:
    """The JSON form; fields left at None are not written."""
    out: dict[str, object] = {"id": e.id, "type": e.body.TYPE, "date": e.on.isoformat()}
    out |= {f.name: _plain(getattr(e.body, f.name)) for f in dataclasses.fields(e.body)}
    out |= {"replaces": e.replaces, "ref": e.ref, "note": e.note, "recorded_at": e.recorded_at}
    return {k: v for k, v in out.items() if v is not None}


def _shown(v: object) -> object:
    # 1.500 shows as 1.5 and 1500 as 1,500, so a thousands point typed by mistake is seen.
    return f"{v.normalize():,f}" if isinstance(v, Decimal) else _plain(v)


def describe(e: Entry) -> str:
    """One line for people: number, date, type and the fields that are not defaults."""
    parts = [
        f"{f.name}={_shown(getattr(e.body, f.name))}"
        for f in dataclasses.fields(e.body)
        if getattr(e.body, f.name) != f.default
    ]
    parts += [f"{k}={v}" for k, v in (("ref", e.ref), ("note", e.note)) if v is not None]
    return f"line {e.id}: {e.on} {e.body.TYPE} {' '.join(parts)}"
