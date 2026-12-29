"""What selling a position would really cost: spread, order fee and German tax.

A what-if. It reads the ledger and the settings, and changes, sizes and orders nothing.

The tax of a sale is the year's bill with the sale minus the year's bill without it
(`tax.py`). That one subtraction covers what a flat rate on the gain would miss: losses
already made this year, what is left of the allowance, and the coin limit that makes a
whole year's gains taxable once it is reached. It can be negative: a loss can bring back
tax on gains made earlier in the year.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal

from quantdesk.desk import tax
from quantdesk.desk.events import ZERO, Entry, Instrument, LedgerError
from quantdesk.desk.ledger import (
    CENT,
    SHARE_PLACES,
    Position,
    SoldPart,
    State,
    replay,
    sell_first_in_first_out,
)
from quantdesk.desk.tax import (
    EXACT,
    HIGH,
    LOW,
    SIGN,
    Bounds,
    Item,
    Profile,
    YearRecord,
    opposite,
    part_sold,
    tax_class,
    year_record,
)
from quantdesk.pm.concentration import normalise_key


@dataclass(frozen=True)
class Costs:
    """One account's trading costs. The fee is `flat` plus `rate` of the amount, at least
    `minimum`. `half_spread` is the distance from the shown price to the price you get, as
    a fraction, by symbol, else tax class, else "default"."""

    half_spread: Mapping[str, Decimal]
    flat: Decimal = ZERO
    rate: Decimal = ZERO
    minimum: Decimal = ZERO

    def fee(self, amount: Decimal) -> Decimal:
        return max(self.minimum, self.flat + amount * self.rate).quantize(CENT, ROUND_HALF_UP)

    def spread(self, symbol: str, kind: str) -> Decimal:
        for key in (symbol, kind, "default"):
            if key in self.half_spread:
                return self.half_spread[key]
        raise LedgerError(f'costs: no half_spread for {symbol}, {kind} or "default"')


@dataclass(frozen=True)
class Settings:
    profile: Profile
    costs: Mapping[str, Costs]

    def costs_of(self, account: str) -> Costs:
        if account not in self.costs:
            raise LedgerError(f'no costs for account {account!r}; add it under "costs"')
        return self.costs[account]


def settings_from_dict(raw: object) -> Settings:
    d = tax.as_object(raw, "settings", ("tax", "costs"))
    costs = {}
    for account, c in tax.as_object(d.get("costs", {}), "costs").items():
        what = f"costs {account}"
        tax.as_object(c, what, ("flat", "rate", "minimum", "half_spread"))
        spreads = {
            k if k == "default" or k in tax.CLASSES else normalise_key(k): tax.as_amount(
                v, f"{what} half_spread {k}"
            )
            for k, v in tax.as_object(c.get("half_spread"), f"{what} half_spread").items()
        }
        flat, rate, minimum = (
            tax.as_amount(c.get(k, 0), f"{what} {k}") for k in ("flat", "rate", "minimum")
        )
        for k, v in (("rate", rate), *spreads.items()):
            if v >= Decimal("0.1"):
                raise LedgerError(f"{what}: {k} is a fraction (0.001 for 0.1%), not {v}")
        costs[account] = Costs(spreads, flat, rate, minimum)
    return Settings(tax.profile_from_dict(d.get("tax", {})), costs)


@dataclass(frozen=True)
class SalePlan:
    account: str
    info: Instrument
    kind: str  # tax class
    on: date
    shares: Decimal
    price: Decimal
    value: Decimal  # shares at the shown price
    spread: Decimal
    fee: Decimal
    parts: tuple[SoldPart, ...]
    items: tuple[Item, ...]
    before: YearRecord
    after: YearRecord
    capital_tax: Decimal | None  # extra tax caused by the sale; None: not known
    coin_tax: Decimal | None

    @property
    def tax(self) -> Decimal | None:
        if self.capital_tax is None or self.coin_tax is None:
            return None
        return self.capital_tax + self.coin_tax

    @property
    def bounds(self) -> Bounds:
        """How the extra tax may be off.

        A gain shown too high makes the tax too high. Income missing from the year before
        the sale works the other way: with it, less of the allowance would be left, so a
        gain is taxed more (and a loss brings back more)."""
        if self.kind == "coin":
            return EXACT
        taxable = sum((i.amount or ZERO for i in self.items), ZERO)
        year = self.before.bounds if taxable >= 0 else opposite(self.before.bounds)
        return year.union(*(i.bounds for i in self.items))

    @property
    def net(self) -> Decimal:
        """Cash after spread and fee, before tax."""
        return self.value - self.spread - self.fee

    @property
    def gain(self) -> Decimal | None:
        if any(p.lot.cost is None for p in self.parts):
            return None
        return self.net - sum((p.lot.cost or ZERO for p in self.parts), ZERO)

    @property
    def cost(self) -> Decimal | None:
        """Everything the sale takes away from the shown value."""
        return None if self.tax is None else self.spread + self.fee + self.tax


def _extra(before: YearRecord, after: YearRecord, items: Sequence[Item]) -> list[Decimal | None]:
    """The extra tax on capital income and on coins. A kind of income the sale does not
    touch adds nothing, even when that part of the year is not known."""
    a, b = before.tax, after.tax
    out: list[Decimal | None] = []
    for name, old, new in (("capital", a.capital, b.capital), ("coins", a.coin_tax, b.coin_tax)):
        if not any(tax.group(i.pot) == name and i.amount != 0 for i in items):
            out.append(ZERO)
        elif name in after.unknown or old is None or new is None:
            out.append(None)
        else:
            out.append(new - old)
    return out


def find_position(state: State, symbol: str, account: str | None) -> Position:
    symbol = normalise_key(symbol)
    held = [
        p for (a, s), p in sorted(state.positions.items()) if s == symbol and account in (None, a)
    ]
    if not held:
        where = "" if account is None else f" in {account!r}"
        raise LedgerError(f"{symbol} is not held{where}")
    if len(held) > 1:
        names = ", ".join(p.account for p in held)
        raise LedgerError(f"{symbol} is held in several accounts ({names}); name one")
    return held[0]


class Planner:
    """Prices sales against one ledger and one date, so the year is worked out once."""

    def __init__(self, entries: Sequence[Entry], settings: Settings, on: date) -> None:
        self.state = replay(entries)
        if self.state.last is not None and on < self.state.last:
            raise LedgerError(
                f"the sale is dated {on}, before the ledger's last event on {self.state.last}"
            )
        self.settings = settings
        self.on = on
        self.year = year_record(entries, settings.profile, on.year)

        # Whether a coin sale is taxed at all does not depend on the rate, so without a
        # known rate any positive one answers that question.
        known = settings.profile.personal_rate is not None
        stand_in = replace(settings.profile, personal_rate=Decimal("0.25"))
        self._probe = self.year if known else replace(self.year, profile=stand_in)

    def plan(
        self, held: Position, shares: Decimal, price: Decimal, year: YearRecord | None = None
    ) -> SalePlan:
        if not 0 < shares <= held.shares:
            raise LedgerError(f"cannot sell {shares:f} of {held.symbol}; {held.shares:f} held")
        if price <= 0:
            raise LedgerError("the price must be more than 0")
        year = self.year if year is None else year
        profile = self.settings.profile
        info = self.state.instruments[held.symbol]
        kind = tax_class(info, profile)
        costs = self.settings.costs_of(held.account)
        value = (shares * price).quantize(CENT, ROUND_HALF_UP)
        spread = (value * costs.spread(held.symbol, kind)).quantize(CENT, ROUND_HALF_UP)
        fee = costs.fee(value - spread)
        parts, _ = sell_first_in_first_out(held.lots, shares, value - spread - fee)
        items = tuple(part_sold(p, info, self.on, profile) for p in parts)
        after = year.plus(items)
        capital, coins = _extra(year, after, items)
        return SalePlan(
            held.account, info, kind, self.on, shares, price, value, spread, fee,
            tuple(parts), items, year, after, capital, coins,
        )  # fmt: skip

    def most_without_tax(self, held: Position, price: Decimal) -> Decimal | None:
        """The most shares that can be sold at once with no extra tax, None if not known."""

        def free(shares: Decimal) -> bool | None:
            t = self.plan(held, shares, price, self._probe).tax
            return None if t is None else t <= 0

        return _last_free([x.shares for x in held.lots], free)


def _last_free(lots: Sequence[Decimal], free: Callable[[Decimal], bool | None]) -> Decimal | None:
    """The largest free sale. Inside one lot the gain, and so the tax, moves in one
    direction, but a later lot with a loss can make a larger sale free again. So the lots
    are searched from the newest back: the first with a free end, or with a free start and
    a taxed end, holds the answer. Ends that are not known are passed over, which can only
    make the answer smaller."""
    unit = Decimal(1).scaleb(-SHARE_PLACES)
    ends = [ZERO]
    for size in lots:
        ends.append(ends[-1] + size)
    verdicts = [True, *(free(x) for x in ends[1:])]
    for n in range(len(lots), 0, -1):
        if verdicts[n]:
            return ends[n]
        if verdicts[n] is False and verdicts[n - 1]:
            low, high = ends[n - 1], ends[n]
            while high - low > unit:
                mid = ((low + high) / 2).quantize(unit, ROUND_DOWN)
                if mid <= low:
                    break
                if free(mid):
                    low = mid
                else:
                    high = mid
            return low
    return None


def shares_for(amount: Decimal, price: Decimal, held: Position) -> Decimal:
    """The shares worth `amount` at `price`, rounded down to what brokers trade."""
    shares = (amount / price).quantize(Decimal(1).scaleb(-SHARE_PLACES), ROUND_DOWN)
    if shares > held.shares:
        raise LedgerError(f"{amount:,.2f} EUR is more than the {held.shares * price:,.2f} EUR held")
    if shares <= 0:
        raise LedgerError(f"{amount:,.2f} EUR buys no share at {price:,.2f}")
    return shares


# --- Text -------------------------------------------------------------------------------


def _count(shares: Decimal) -> str:
    return f"{shares.normalize():,f}"


def _bound(b: Bounds) -> str:
    return f" ({SIGN[b]})" if b else ""


def _eur(v: Decimal | None) -> str:
    return "not known" if v is None else f"{v:,.2f}"


def format_notes(notes: Sequence[str], profile: Profile) -> str:
    out = [f"- Assumed, because the settings do not say: {a}." for a in profile.assumed()]
    out += [f"- {n}" for n in dict.fromkeys(notes)]
    return "\nNotes:\n" + "\n".join(out) + "\n" if out else ""


def format_plan(p: SalePlan, most: Decimal | None) -> str:
    out = [
        f"What selling {_count(p.shares)} {p.info.name} from {p.account!r} on {p.on} would cost",
        "A what-if: nothing is ordered or recorded. Not tax advice.",
        "",
        f"{'Value at ' + format(p.price, ',.2f') + ' EUR a share':<38} {_eur(p.value):>13}",
        f"{'Spread (assumed)':<38} {_eur(-p.spread):>13}",
        f"{'Order fee':<38} {_eur(-p.fee):>13}",
    ]
    if p.tax is None:
        out.append(f"{'Tax':<38} {'not known':>13}")
        out.append(f"{'You receive, before tax':<38} {_eur(p.net):>13}")
    else:
        off, back = p.bounds, opposite(p.bounds)
        # A refund is shown as money received, so its bound turns round.
        label = "Tax" + _bound(off) if p.tax >= 0 else "Tax you get back" + _bound(back)
        out.append(f"{label:<38} {_eur(-p.tax):>13}")
        out.append(f"{'You keep' + _bound(back):<38} {_eur(p.net - p.tax):>13}")
        line = f"{'Total cost of selling' + _bound(off):<38} {_eur(p.cost):>13}"
        if p.value and p.cost is not None:
            line += f"  ({p.cost / p.value:.2%} of the value)"
        out.append(line)
    out += ["", f"{'Bought':<12} {'Shares':>14} {'Cost':>12} {'Sold for':>12} {'Taxable':>12}"]
    for part, item in zip(p.parts, p.items, strict=True):
        out.append(
            f"{part.lot.acquired or 'not known'!s:<12} {_count(part.shares):>14} "
            f"{_eur(part.lot.cost):>12} {_eur(part.proceeds):>12} {_eur(item.amount):>12}"
        )
    out += ["", f"Gain after costs: {_eur(p.gain)} EUR"]
    a, b = p.before, p.after
    if p.kind == "coin":
        limit = tax.PRIVATE_SALE_LIMIT
        out.append(
            f"Coin gains within a year in {p.on.year}: {a.net[tax.COINS]:,.2f} before, "
            f"{b.net[tax.COINS]:,.2f} after. All of it is taxed from {limit:,.2f} EUR."
        )
        if p.tax is None and "coins" not in b.unknown:
            out.append("Set personal_rate in the tax settings to see the tax.")
    elif "capital" not in b.unknown:
        out.append(
            f"Allowance {p.on.year}: {tax.allowance_text(a)} EUR left before, "
            f"{tax.allowance_text(b)} after"
        )
    worst = [i.at_most for i in p.items if i.at_most is not None]
    if worst:
        out.append(f"The unknown part of the taxable gain is at most {sum(worst, ZERO):,.2f} EUR.")
    if most is not None:
        out.append(
            f"Most you could sell at once with no extra tax{_bound(opposite(p.bounds))}: "
            f"{_count(most)} shares "
            f"({most * p.price:,.2f} EUR)"
        )
    notes = [*(n for i in p.items for n in i.notes), *a.notes, *b.law_notes]
    return "\n".join(out) + "\n" + format_notes(notes, a.profile)


_MARK = {EXACT: "", LOW: "+", HIGH: "-", LOW | HIGH: "~"}


def format_holdings(planner: Planner, prices: Mapping[str, Decimal]) -> str:
    """Per position: what selling all of it would cost in tax, and how much is free.
    Sorted by tax per euro sold, the cheapest first."""
    rows: list[tuple[bool, Decimal, str]] = []
    notes = [*planner.year.notes, *planner.year.law_notes]
    for held in planner.state.positions.values():
        price = prices[held.symbol]
        p = planner.plan(held, held.shares, price)
        most = planner.most_without_tax(held, price)
        rate = None if p.tax is None or not p.value else p.tax / p.value
        free = "not known" if most is None else f"{most * price:,.2f}{_MARK[opposite(p.bounds)]}"
        due = _eur(p.tax) + ("" if p.tax is None else _MARK[p.bounds])
        rows.append(
            (
                rate is None,
                rate or ZERO,
                f"{p.info.name[:28]:<28} {held.account[:12]:<12} {p.value:>12,.2f} "
                f"{_eur(p.gain):>12} {due:>12} {free:>14}",
            )
        )
        notes += [n for i in p.items for n in i.notes]
    out = [
        f"If sold on {planner.on} (each line on its own; do not add them up)",
        f"{'Holding':<28} {'Account':<12} {'Value':>12} {'Gain':>12} {'Tax if all':>12} "
        f"{'Free of tax':>14}",
        *(text for _, _, text in sorted(rows)),
        "Free of tax: the most that could be sold at once with no extra tax.",
        "+ the true figure can only be higher, - only lower, ~ either; see the notes.",
    ]
    return "\n".join(out) + "\n" + format_notes(notes, planner.year.profile)
