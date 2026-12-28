"""The Desk's ledger: one append-only file that every other part reads.

The file is JSON Lines, one event per line (`events.py`). Nothing derived is stored:
positions, cash, tax lots and realised gains are worked out by replaying the events, so
they cannot disagree with the history that produced them. A line is never edited or
removed. A mistake is corrected by a new line that names the old one, and the old one
stays readable.

Every change is checked by replaying the whole ledger with it. If the result is not
valid (more shares sold than held, cash below zero at the end of a day, a date before
the account existed), nothing is written.

It records what happened. It never sizes, proposes or places an order.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime
from decimal import ROUND_HALF_EVEN, Decimal
from pathlib import Path
from typing import Any

from quantdesk.desk.events import (
    FORMAT,
    MAX_PLACES,
    SLEEVE_POT,
    ZERO,
    Account,
    Body,
    Book,
    Buy,
    Charge,
    Deposit,
    Draft,
    Entry,
    Follow,
    Income,
    Instrument,
    LedgerError,
    Receive,
    Sell,
    Split,
    Transfer,
    Void,
    Withdrawal,
    describe,
    draft_from_dict,
    entry_to_dict,
)

CENT = Decimal("0.01")
SHARE_PLACES = 6  # decimals brokers show for shares


@dataclass(frozen=True)
class Lot:
    """Shares acquired together. `cost` includes the buy fee; None means not known."""

    shares: Decimal
    cost: Decimal | None
    acquired: date | None


@dataclass(frozen=True)
class Position:
    account: str
    symbol: str
    sleeve: str
    lots: tuple[Lot, ...]  # oldest first, the order German law sells them in

    @property
    def shares(self) -> Decimal:
        return sum((lot.shares for lot in self.lots), ZERO)

    @property
    def cost(self) -> Decimal | None:
        """Total cost, or None if any lot's cost is unknown."""
        return _total(lot.cost for lot in self.lots)


@dataclass(frozen=True)
class Realised:
    """The part of one sale matched to one lot. `proceeds` are after the sell fee and
    before tax."""

    entry: int
    on: date
    account: str
    symbol: str
    shares: Decimal
    proceeds: Decimal
    cost: Decimal | None
    acquired: date | None

    @property
    def gain(self) -> Decimal | None:
        return None if self.cost is None else self.proceeds - self.cost


@dataclass
class State:
    """What the ledger says is true at the end of a day."""

    book: str
    instruments: dict[str, Instrument] = field(default_factory=dict)
    positions: dict[tuple[str, str], Position] = field(default_factory=dict)
    cash: dict[tuple[str, str], Decimal] = field(default_factory=dict)  # (account, pot)
    realised: list[Realised] = field(default_factory=list)
    followed: dict[str, Follow] = field(default_factory=dict)
    last: date | None = None  # date of the latest event counted

    def pot(self, pot: str) -> Decimal:
        """Cash of one pot over all accounts."""
        return sum((v for (_, p), v in self.cash.items() if p == pot), ZERO)

    @property
    def total_cash(self) -> Decimal:
        return sum(self.cash.values(), ZERO)


def _total(values: Iterable[Decimal | None]) -> Decimal | None:
    out = ZERO
    for v in values:
        if v is None:
            return None
        out += v
    return out


@dataclass(frozen=True)
class _Lines:
    """Which lines are in force, and where each one belongs in the order.

    A correction takes the slot of the line it replaces. Otherwise, fixing a purchase
    made earlier on the day of a sale would move it after that sale."""

    live: dict[int, Entry]
    slot: dict[int, int]  # line id -> slot, for every line
    ended_by: dict[int, int]  # line id -> the line that replaced or voided it


def _resolve(entries: Sequence[Entry]) -> _Lines:
    out = _Lines({}, {}, {})
    for e in entries:
        out.slot[e.id] = e.id
        for target in (e.replaces, e.body.entry if isinstance(e.body, Void) else None):
            if target is None:
                continue
            if target in out.ended_by:
                by = out.ended_by[target]
                kind = "voided" if isinstance(entries[by - 1].body, Void) else "replaced"
                raise LedgerError(f"line {e.id}: line {target} was already {kind} by line {by}")
            if target not in out.live:
                raise LedgerError(f"line {e.id}: line {target} does not exist or is a void")
            if isinstance(out.live.pop(target).body, Book):
                raise LedgerError(f"line {e.id}: the book's first line cannot be changed")
            out.slot[e.id] = out.slot[target]
            out.ended_by[target] = e.id
        if e.replaces is not None and isinstance(e.body, (Book, Void)):
            raise LedgerError(f"line {e.id}: a {e.body.TYPE} line cannot replace another")
        if not isinstance(e.body, Void):
            out.live[e.id] = e
    return out


def in_force(entries: Sequence[Entry]) -> list[Entry]:
    """The lines that count (not replaced or voided), in the order they happened."""
    lines = _resolve(entries)
    return sorted(lines.live.values(), key=lambda e: (e.on, lines.slot[e.id]))


class _Replay:
    def __init__(self, state: State, opened: Mapping[str, tuple[date, str]]) -> None:
        self.s = state
        self.opened = opened

    def account(self, name: str, on: date) -> str:
        if name not in self.opened:
            known = ", ".join(sorted(self.opened)) or "none yet"
            raise LedgerError(f"no account {name!r} (known: {known})")
        if on < self.opened[name][0]:
            raise LedgerError(
                f"dated {on}, before account {name!r} was added on {self.opened[name][0]}; "
                "its opening balance already includes it"
            )
        return name

    def included(self, account: str, on: date) -> bool:
        """True if the account's opening balance is from the end of this very day."""
        return self.opened[account] == (on, "end")

    def check_opening_day(self, b: Body, account: str, on: date) -> None:
        # Describing the opening itself is allowed: its positions, and which pot the cash
        # belongs to. Anything else on that day is in the broker's figures already.
        inside = isinstance(b, Transfer) and b.to_account in (None, b.account)
        if self.included(account, on) and not (inside or isinstance(b, (Account, Receive))):
            raise LedgerError(
                f"dated {on}, the day {account!r} was opened from its balance at the end of "
                "the day, which already includes it"
            )

    def move(self, account: str, pot: str, amount: Decimal) -> None:
        self.s.cash[account, pot] = self.s.cash.get((account, pot), ZERO) + amount

    def acquire(self, account: str, symbol: str, sleeve: str | None, lot: Lot) -> str:
        """Add a lot; returns the position's sleeve."""
        if symbol not in self.s.instruments:
            raise LedgerError(f"{symbol} is not described yet; add an instrument line first")
        held = self.s.positions.get((account, symbol))
        if held is None:
            if sleeve is None:
                raise LedgerError(f"{symbol} is new in {account!r}; say which sleeve it is for")
            held = Position(account, symbol, sleeve, ())
        elif sleeve is not None and sleeve != held.sleeve:
            # First in, first out runs over the whole account. With two owners, one
            # sleeve's sale would use up the other's lots and mix their results.
            raise LedgerError(
                f"{symbol} in {account!r} belongs to {held.sleeve!r}, so it cannot also be "
                f"held for {sleeve!r} there; use another account"
            )
        lots = sorted((*held.lots, lot), key=lambda x: x.acquired or date.min)
        self.s.positions[account, symbol] = replace(held, lots=tuple(lots))
        return held.sleeve

    def sell(self, entry: int, on: date, b: Sell) -> None:
        held = self.s.positions.get((b.account, b.symbol))
        have = ZERO if held is None else held.shares
        if held is None or b.shares > have:
            raise LedgerError(
                f"sells {b.shares:f} of {b.symbol} but {b.account!r} holds {have:f} on {on}"
            )
        net = b.amount - b.fee
        parts, lots = sell_first_in_first_out(held.lots, b.shares, net)
        self.s.realised += [
            Realised(
                entry, on, b.account, b.symbol, p.shares, p.proceeds, p.lot.cost, p.lot.acquired
            )
            for p in parts
        ]
        if lots:
            self.s.positions[b.account, b.symbol] = replace(held, lots=lots)
        else:
            del self.s.positions[b.account, b.symbol]
        self.move(b.account, SLEEVE_POT[held.sleeve], net - b.tax)

    def split(self, on: date, b: Split) -> None:
        hits = [
            k
            for k in self.s.positions
            if k[1] == b.symbol and b.account in (None, k[0]) and not self.included(k[0], on)
        ]
        if not hits:
            raise LedgerError(f"split of {b.symbol}, which is not held")
        for k in hits:
            p = self.s.positions[k]
            self.s.positions[k] = replace(p, lots=_split_lots(p.lots, b.new, b.old))

    def income_pot(self, b: Income) -> str:
        if b.pot is not None:
            return b.pot
        held = self.s.positions.get((b.account, b.symbol)) if b.symbol else None
        if held is None:
            raise LedgerError("say which pot the income belongs to; no held position decides it")
        return SLEEVE_POT[held.sleeve]

    def apply(self, e: Entry) -> None:
        b: Body = e.body
        account = getattr(b, "account", None)
        if account is not None:
            self.account(account, e.on)
            self.check_opening_day(b, account, e.on)
        match b:
            case Account():
                self.move(b.account, b.pot, b.cash)
            case Receive():
                if b.acquired is not None and b.acquired > e.on:
                    raise LedgerError(f"acquired on {b.acquired}, after it was received")
                self.acquire(b.account, b.symbol, b.sleeve, Lot(b.shares, b.cost, b.acquired))
            case Buy():
                lot = Lot(b.shares, b.amount + b.fee, e.on)
                sleeve = self.acquire(b.account, b.symbol, b.sleeve, lot)
                self.move(b.account, SLEEVE_POT[sleeve], -(b.amount + b.fee))
            case Sell():
                self.sell(e.id, e.on, b)
            case Deposit():
                self.move(b.account, b.pot, b.amount)
            case Withdrawal():
                self.move(b.account, b.pot, -b.amount)
            case Transfer():
                to = b.account if b.to_account is None else self.account(b.to_account, e.on)
                if to != b.account:
                    self.check_opening_day(b, to, e.on)
                self.move(b.account, b.pot, -b.amount)
                self.move(to, b.to_pot, b.amount)
            case Income():
                self.move(b.account, self.income_pot(b), b.amount - b.tax - b.foreign_tax)
            case Charge():
                self.move(b.account, b.pot, -b.amount)
            case Split():
                self.split(e.on, b)
            case Follow():
                if b.symbol not in self.s.instruments:
                    raise LedgerError(f"{b.symbol} is not described yet; add an instrument line")
                self.s.followed[b.symbol] = b
            case _:  # Book and Instrument are read before the replay starts
                pass

    def end_of_day(self, on: date) -> None:
        for (account, pot), v in self.s.cash.items():
            if v < 0:
                raise LedgerError(
                    f"cash of {pot!r} in {account!r} would be {v:f} at the end of {on}; "
                    "a deposit or transfer is missing, or an amount is wrong"
                )


def _part(total: Decimal, take: Decimal, whole: Decimal) -> Decimal:
    part = (total * take / whole).quantize(CENT, rounding=ROUND_HALF_EVEN)
    return min(part, total) if total >= 0 else max(part, total)


@dataclass(frozen=True)
class SoldPart:
    """The shares one lot gives to a sale, with their cost, and what they were sold for."""

    lot: Lot
    proceeds: Decimal

    @property
    def shares(self) -> Decimal:
        return self.lot.shares


def sell_first_in_first_out(
    lots: Sequence[Lot], shares: Decimal, net: Decimal
) -> tuple[list[SoldPart], tuple[Lot, ...]]:
    """Split a sale of `shares` for `net` over the oldest lots: the parts sold and the lots
    left. The ledger and the what-if sale both use it, so they cannot disagree."""
    if not 0 < shares <= sum((x.shares for x in lots), ZERO):
        raise LedgerError(f"cannot sell {shares:f} from these lots")
    left, unpaid, rest = shares, net, list(lots)
    parts: list[SoldPart] = []
    while left > 0:
        lot = rest.pop(0)
        take = min(left, lot.shares)
        # Shares of cost and proceeds are rounded to the cent and the rest carried
        # on, so the parts always add up to the whole.
        proceeds = unpaid if take == left else _part(unpaid, take, left)
        cost = lot.cost
        if take < lot.shares:
            keep = None
            if lot.cost is not None:
                cost = _part(lot.cost, take, lot.shares)
                keep = lot.cost - cost
            rest.insert(0, Lot(lot.shares - take, keep, lot.acquired))
        parts.append(SoldPart(Lot(take, cost, lot.acquired), proceeds))
        left -= take
        unpaid -= proceeds
    return parts, tuple(rest)


def _places(d: Decimal) -> int:
    return max(0, -int(d.normalize().as_tuple().exponent))


def _split_lots(lots: tuple[Lot, ...], new: Decimal, old: Decimal) -> tuple[Lot, ...]:
    """The lots after a split. The total is rounded to what a broker shows (6 decimals, or
    more if the counts have more), so selling that count closes the position. Lots are cut
    at running totals, so they add up to it exactly."""
    before = sum((x.shares for x in lots), ZERO)
    places = max(SHARE_PLACES, _places(new), *(_places(x.shares) for x in lots))
    after = (before * new / old).quantize(Decimal(1).scaleb(-places))
    if after == 0:
        raise LedgerError("the split leaves no shares; record a sale of the remainder instead")
    fine = Decimal(1).scaleb(-MAX_PLACES)
    out: list[Lot] = []
    spare: list[Decimal | None] = []
    running = done = ZERO
    for x in lots:
        running += x.shares
        upto = after if running == before else (after * running / before).quantize(fine)
        if upto > done:
            out.append(replace(x, shares=upto - done))
        else:  # rounded away: its cost goes to the newest lot, so none is lost
            spare.append(x.cost)
        done = upto
    out[-1] = replace(out[-1], cost=_total((out[-1].cost, *spare)))
    return tuple(out)


def replay(entries: Sequence[Entry], as_of: date | None = None) -> State:
    """The state at the end of `as_of` (default: after every line).

    Corrections apply whenever they were recorded: a past date shows what is now known
    about that day, not what was believed then."""
    if not entries or not isinstance(entries[0].body, Book):
        raise LedgerError("the first line must be the book line")
    if entries[0].body.format != FORMAT:
        raise LedgerError(f"file format {entries[0].body.format}; this code reads {FORMAT}")
    state = State(entries[0].body.book)
    lines = _resolve(entries)
    opened: dict[str, tuple[date, str]] = {}
    refs: dict[tuple[str | None, str], int] = {}
    for e in entries:
        if e.ref is not None:
            key = (getattr(e.body, "account", None), e.ref)
            if refs.setdefault(key, lines.slot[e.id]) != lines.slot[e.id]:
                raise LedgerError(f"line {e.id}: ref {e.ref!r} was already used in this account")
    # Slot order for descriptions: they are not dated facts, the latest one is right.
    for e in sorted(lines.live.values(), key=lambda x: lines.slot[x.id]):
        b = e.body
        if isinstance(b, Book) and e.id != 1:
            raise LedgerError(f"line {e.id}: a second book line")
        if isinstance(b, Instrument):
            state.instruments[b.symbol] = b
        if isinstance(b, Account):
            if b.account in opened:
                raise LedgerError(f"line {e.id}: account {b.account!r} was already added")
            opened[b.account] = (e.on, b.balance)
    run = _Replay(state, opened)
    due = [e for e in in_force(entries) if as_of is None or e.on <= as_of]
    for i, e in enumerate(due):
        try:
            run.apply(e)
        except LedgerError as err:
            raise LedgerError(f"line {e.id} ({e.body.TYPE}): {err}") from None
        # Within a day the recorded order may differ from the broker's, so cash is only
        # checked once the day is complete.
        if i + 1 == len(due) or due[i + 1].on != e.on:
            run.end_of_day(e.on)
        if not isinstance(e.body, (Book, Instrument)):
            state.last = e.on
    return state


def parse_json(text: str) -> Any:
    """JSON with decimals read exactly (10.10 is 10.10, not the nearest float)."""
    return json.loads(text, parse_float=Decimal)


def read(path: Path) -> list[Entry]:
    """The ledger's lines, checked one by one. `replay` checks them together."""
    text = path.read_text(encoding="utf-8")
    if not text.endswith("\n"):
        raise LedgerError(f"{path}: empty, or the last line was cut off while writing")
    out: list[Entry] = []
    # Not splitlines(): it also breaks at characters that may stand inside a note.
    for n, line in enumerate(text[:-1].split("\n"), start=1):
        try:
            d = parse_json(line)
            if not isinstance(d, dict):
                raise LedgerError("not a JSON object")
            draft = draft_from_dict(d)
        except ValueError as e:  # LedgerError and JSONDecodeError are both ValueErrors
            raise LedgerError(f"{path} line {n}: {e}") from None
        if d.get("id") != n:
            raise LedgerError(
                f"{path} line {n}: its id is {d.get('id')}; a line was removed, moved or "
                "merged in from another copy"
            )
        out.append(_entry(draft, n, str(d.get("recorded_at", ""))))
    return out


def _entry(d: Draft, n: int, recorded_at: str) -> Entry:
    return Entry(
        id=n, recorded_at=recorded_at, body=d.body, on=d.on, replaces=d.replaces,
        ref=d.ref, note=d.note,
    )  # fmt: skip


def extend(entries: Sequence[Entry], drafts: Iterable[Draft], now: datetime) -> list[Entry]:
    """The ledger with the drafts added, or LedgerError if the whole is not valid."""
    stamp = now.astimezone(UTC).isoformat(timespec="seconds")
    out = list(entries)
    for d in drafts:
        if d.on > now.date():
            raise LedgerError(f"{d.body.TYPE}: dated {d.on}, in the future")
        out.append(_entry(d, len(out) + 1, stamp))
    replay(out)
    return out


def _lines(entries: Iterable[Entry]) -> str:
    return "".join(json.dumps(entry_to_dict(e), ensure_ascii=False) + "\n" for e in entries)


def create(path: Path, book: str, now: datetime) -> list[Entry]:
    """Start a new ledger file. Never overwrites one."""
    draft = draft_from_dict({"type": "book", "book": book, "date": now.date()})
    entries = extend([], [draft], now)
    with path.open("x", encoding="utf-8", newline="\n") as f:
        f.write(_lines(entries))
    return entries


def record(path: Path, drafts: Sequence[Draft], now: datetime) -> list[Entry]:
    """Append the drafts together: all of them, or none if any makes the ledger invalid.
    One writer at a time; two copies that both grew are caught by `read` (repeated ids)."""
    old = read(path)
    new = extend(old, drafts, now)
    with path.open("a", encoding="utf-8", newline="\n") as f:
        f.write(_lines(new[len(old) :]))
        f.flush()
        os.fsync(f.fileno())
    return new


# --- What the rest of the desk reads -------------------------------------------------


def _num(d: Decimal) -> int | float:
    return int(d) if d == d.to_integral_value() else float(d)


def holdings(state: State) -> dict[str, Any]:
    """The state as a holdings file for `quantdesk value` and `quantdesk caps`: share
    counts to be priced, one row per symbol over all accounts and sleeves, since the
    caps count the whole portfolio. `cost_basis` is left out where any part is unknown."""
    rows = []
    for symbol in sorted({s for _, s in state.positions}):
        parts = [p for (_, s), p in state.positions.items() if s == symbol]
        info = state.instruments[symbol]
        cost = _total(p.cost for p in parts)
        row: dict[str, Any] = {"symbol": symbol, "name": info.name, "kind": info.kind}
        if info.sector is not None:
            row["sector"] = info.sector
        if info.ticker is not None:
            row["ticker"] = info.ticker
        row["shares"] = _num(sum((p.shares for p in parts), ZERO))
        if cost is not None:
            row["cost_basis"] = _num(cost)
        rows.append(row)
    out: dict[str, Any] = {"base_currency": "EUR", "cash": _num(state.total_cash)}
    if state.last is not None:
        out["as_of"] = state.last.isoformat()
    return {**out, "holdings": rows}


# --- Broker snapshots ----------------------------------------------------------------


@dataclass(frozen=True)
class SnapshotRow:
    symbol: str
    shares: Decimal
    raw: Mapping[str, object]
    lots: tuple[Mapping[str, object], ...]  # shares, cost, acquired of each purchase


@dataclass(frozen=True)
class Snapshot:
    """What a broker says one account held at the end of a day."""

    account: str
    as_of: date
    cash: Decimal
    rows: tuple[SnapshotRow, ...]


_ROW_KEYS = {
    "symbol", "shares", "name", "kind", "sector", "ticker", "sleeve", "cost", "acquired", "lots",
}  # fmt: skip


def snapshot_from_dict(d: object) -> Snapshot:
    """Read a snapshot: `account`, `as_of`, `cash` and `positions` (symbol, shares, and
    for opening an account also what each one is and whose it is)."""
    if not isinstance(d, Mapping) or not isinstance(d.get("positions"), list):
        raise LedgerError("a snapshot is an object with account, as_of, cash and positions")
    unknown = sorted(set(d) - {"account", "as_of", "cash", "positions"})
    if unknown:
        raise LedgerError(f"snapshot: unknown field(s) {', '.join(unknown)}")
    if d.get("cash") is None:
        raise LedgerError("snapshot: missing cash (0 if there is none)")
    head = draft_from_dict(
        {"type": "account", "account": d.get("account"), "date": d.get("as_of"),
         "cash": d["cash"]}
    )  # fmt: skip
    assert isinstance(head.body, Account)
    rows, seen = [], set()
    for r in d["positions"]:
        if not isinstance(r, Mapping):
            raise LedgerError("snapshot: each position must be an object")
        extra = sorted(set(r) - _ROW_KEYS)
        if extra:
            raise LedgerError(f"snapshot: unknown position field(s) {', '.join(extra)}")
        got = draft_from_dict(
            {"type": "receive", "account": head.body.account, "date": head.on,
             "symbol": r.get("symbol"), "shares": r.get("shares")}
        ).body  # fmt: skip
        assert isinstance(got, Receive)
        if got.symbol in seen:
            raise LedgerError(f"snapshot: {got.symbol} is listed twice")
        seen.add(got.symbol)
        rows.append(SnapshotRow(got.symbol, got.shares, r, _snapshot_lots(r, got)))
    return Snapshot(head.body.account, head.on, head.body.cash, tuple(rows))


def _snapshot_lots(r: Mapping[str, object], whole: Receive) -> tuple[Mapping[str, object], ...]:
    if r.get("lots") is None:
        return ({k: r.get(k) for k in ("shares", "cost", "acquired")},)
    lots = r["lots"]
    keys = {"shares", "cost", "acquired"}
    if not isinstance(lots, list) or not all(
        isinstance(x, Mapping) and set(x) <= keys and x.get("shares") is not None for x in lots
    ):
        raise LedgerError(f"{whole.symbol}: lots is a list of shares, cost and acquired")
    if r.get("cost") is not None or r.get("acquired") is not None:
        raise LedgerError(f"{whole.symbol}: give cost and acquired per lot, or without lots")
    total = ZERO
    for x in lots:
        lot = draft_from_dict(
            {**x, "type": "receive", "account": whole.account, "symbol": whole.symbol,
             "date": date.max}
        ).body  # fmt: skip
        assert isinstance(lot, Receive)
        total += lot.shares
    if total != whole.shares:
        raise LedgerError(f"{whole.symbol}: lots add up to {total:f}, not {whole.shares:f}")
    return tuple(lots)


def opening(snap: Snapshot, entries: Sequence[Entry]) -> list[Draft]:
    """The lines that add a snapshot's account to the ledger. Symbols the ledger does not
    know yet must say what they are; all positions must say whose they are."""
    known = replay(entries).instruments
    out = [{"type": "account", "account": snap.account, "cash": snap.cash, "balance": "end"}]
    for r in snap.rows:
        if r.symbol not in known:
            keys = ("symbol", "name", "kind", "sector", "ticker")
            out.append({"type": "instrument", **{k: r.raw.get(k) for k in keys}})
        if r.raw.get("sleeve") is None:
            raise LedgerError(f"{r.symbol}: say which sleeve it is for")
        whose = {"account": snap.account, "symbol": r.symbol, "sleeve": r.raw["sleeve"]}
        out += [{"type": "receive", **whose, **lot} for lot in r.lots]
    return [draft_from_dict({**d, "date": snap.as_of, "note": "opening"}) for d in out]


# Below what brokers display; anything larger is a real difference.
SHARES_TOLERANCE = Decimal("0.000001")


def reconcile(entries: Sequence[Entry], snap: Snapshot) -> list[str]:
    """Differences between the ledger and the broker at the end of the snapshot's day.
    An empty list means they agree. Nothing is adjusted: a difference means a missing or
    wrong line, and which one is for a person to find."""
    state = replay(entries, as_of=snap.as_of)
    live = _resolve(entries).live.values()
    opened = {e.body.account: e.on for e in live if isinstance(e.body, Account)}
    if snap.account not in opened:
        raise LedgerError(f"no account {snap.account!r} in the ledger")
    if snap.as_of < opened[snap.account]:
        raise LedgerError(
            f"the snapshot is from {snap.as_of}, before {snap.account!r} was added to the "
            f"ledger on {opened[snap.account]}; use a later one"
        )
    ours = {s: p.shares for (a, s), p in state.positions.items() if a == snap.account}
    theirs = {r.symbol: r.shares for r in snap.rows}
    out = []
    for s in sorted(ours.keys() | theirs.keys()):
        a, b = ours.get(s, ZERO), theirs.get(s, ZERO)
        if abs(a - b) > SHARES_TOLERANCE:
            out.append(f"{s}: ledger {a:f}, broker {b:f} (broker minus ledger: {b - a:+f})")
    cash = sum((v for (a, _), v in state.cash.items() if a == snap.account), ZERO)
    if abs(cash - snap.cash) >= CENT:
        out.append(f"cash: ledger {cash:.2f}, broker {snap.cash:.2f} ({snap.cash - cash:+.2f})")
    return out


def format_lines(entries: Sequence[Entry]) -> str:
    """Every line with its number, and what became of the ones no longer in force."""
    ended_by = _resolve(entries).ended_by
    out = []
    for e in entries:
        by = ended_by.get(e.id)
        if by is None:
            mark = "" if e.replaces is None else f"  [replaces line {e.replaces}]"
        else:
            voided = isinstance(entries[by - 1].body, Void)
            mark = f"  [{'voided' if voided else 'replaced'} by line {by}]"
        out.append(describe(e) + mark)
    return "\n".join(out) + "\n"


def format_state(state: State) -> str:
    """Positions, cash and realised gains as text. No prices: `quantdesk value` adds them."""
    out = [f"{state.book.capitalize()} book, last event: {state.last or 'none yet'}", ""]
    out.append(f"{'Holding':<28} {'Account':<12} {'Sleeve':<10} {'Shares':>14} {'Cost EUR':>13}")
    for (account, symbol), p in sorted(state.positions.items()):
        cost = "unknown" if p.cost is None else f"{p.cost:,.2f}"
        name = state.instruments[symbol].name
        out.append(f"{name[:28]:<28} {account[:12]:<12} {p.sleeve:<10} {p.shares:>14,f} {cost:>13}")
    out += ["", "Cash EUR"]
    for (account, pot), v in sorted(state.cash.items()):
        if v:
            out.append(f"{account[:28]:<28} {pot:<12} {v:>13,.2f}")
    out.append(f"{'Total':<28} {'':<12} {state.total_cash:>13,.2f}")
    if state.realised:
        known = sum((r.gain for r in state.realised if r.gain is not None), ZERO)
        out += ["", f"Realised gain before tax: {known:+,.2f} EUR"]
        unknown = {r.entry for r in state.realised if r.gain is None}
        if unknown:
            out.append(f"Not counted: shares of unknown cost, in {len(unknown)} sale(s).")
        rough = {r.entry for r in state.realised if r.gain is not None and r.acquired is None}
        if rough:
            out.append(
                f"Estimate: {len(rough)} sale(s) used shares without a purchase date, whose "
                "cost may be an average."
            )
    if state.followed:
        out += ["", "Followed companies"]
        for s, fo in sorted(state.followed.items()):
            if fo.stage != "dropped":
                out.append(f"{state.instruments[s].name[:28]:<28} {fo.stage:<10} {fo.thesis}")
    return "\n".join(out) + "\n"
