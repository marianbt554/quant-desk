"""The tax record: what the German tax office is owed for a year, from the ledger.

Not tax advice. It covers one person, taxed in Germany as a private investor, for the
years in `YEARS`; it refuses any other year, because a rule nobody has checked gives a
wrong number that looks right. Everything is computed for the **whole year and all
accounts**, as the tax return does it. A broker withholds per account during the year, so
its running figure can differ until the return is filed.

Capital income (§ 20 EStG, flat tax of § 32d EStG)

- Two pots. Losses on company shares may only be set against gains on company shares
  (§ 20 (6) sentence 4). Everything else (funds, dividends, interest) is the general pot,
  whose losses may be set against any capital income. The Constitutional Court found the
  share rule unconstitutional on 17 November 2026 (2 BvL 3/21), but it stays in force
  until a new law, at the latest for income up to 31 December 2027.
- The allowance (§ 20 (9)) comes last: it can only cover what is left after losses.
- 25% tax, 5.5% solidarity surcharge on it, church tax if any. Church tax lowers the 25%
  itself: with rate k the tax is income / (4 + k).

Funds (InvStG)

- Part of every gain, loss and payout is exempt (§ 20): 30% for an equity fund.
- An accumulating fund is taxed on a yearly advance amount, the Vorabpauschale (§ 18),
  received on the first working day of the next year. The full amount is taken off the
  gain at the sale, before the exempt part (§ 19).

Coins (§ 23 EStG)

- Tax-free after more than one year. Otherwise taxed at the personal rate, in full, once
  the year's net gain reaches 1,000 euros; below that it is free. The limit is tested
  before losses carried in from earlier years (BFH IX R 27/04).

Unknown stays unknown: if a sale's cost or purchase date is missing and the tax depends on
it, the figures it touches are reported as not known, never as zero.
"""

from __future__ import annotations

import calendar
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import ROUND_DOWN, ROUND_HALF_EVEN, ROUND_HALF_UP, Decimal
from typing import Any

from quantdesk.desk.events import (
    ZERO,
    Account,
    Charge,
    Entry,
    Income,
    Instrument,
    LedgerError,
    Sell,
    Split,
)
from quantdesk.desk.ledger import CENT, Lot, SoldPart, in_force, replay
from quantdesk.pm.concentration import normalise_key

YEARS = range(2024, 2028)  # years whose rules were checked
RULES_CHECKED = date(2026, 12, 28)
ALLOWANCE = Decimal(1000)  # § 20 (9), per person, since 2023
PRIVATE_SALE_LIMIT = Decimal(1000)  # § 23 (3) sentence 5, since 2024
SOLI = Decimal("0.055")
# A bill to end the one-year rule for coins bought from this day on is a ministry draft
# (30 September 2026) that the cabinet had not adopted when the rules were checked.
COIN_REFORM_FROM = date(2027, 1, 1)

# Base rate of each year for the Vorabpauschale, published by the finance ministry.
BASE_RATE: Mapping[int, Decimal] = {
    2018: Decimal("0.0087"),
    2019: Decimal("0.0052"),
    2020: Decimal("0.0007"),
    2021: Decimal("-0.0045"),
    2022: Decimal("-0.0005"),
    2023: Decimal("0.0255"),
    2024: Decimal("0.0229"),
    2025: Decimal("0.0253"),
    2026: Decimal("0.0320"),
}

SHARES, OTHER, COINS = "shares", "other", "coins"
POTS = (SHARES, OTHER, COINS)

# What a position is for tax: its pot and the part of a gain that counts.
CLASSES: Mapping[str, tuple[str, Decimal]] = {
    "share": (SHARES, Decimal(1)),
    "equity_fund": (OTHER, Decimal("0.70")),
    "mixed_fund": (OTHER, Decimal("0.85")),
    "property_fund": (OTHER, Decimal("0.40")),
    "foreign_property_fund": (OTHER, Decimal("0.20")),
    "other_fund": (OTHER, Decimal(1)),
    "other": (OTHER, Decimal(1)),
    "coin": (COINS, Decimal(1)),
}
FUNDS = frozenset(c for c in CLASSES if c.endswith("_fund"))


def group(pot: str) -> str:
    """Coins are taxed apart from the two capital pots; an unknown in one leaves the
    other known."""
    return "coins" if pot == COINS else "capital"


@dataclass(frozen=True)
class FundYear:
    """One share's price at the start and end of a year in EUR, and what it paid out."""

    start: Decimal
    end: Decimal
    paid: Decimal = ZERO


@dataclass(frozen=True)
class Profile:
    """The person's own tax facts. None means not told: the usual case is assumed and the
    report says so."""

    allowance: Decimal | None = None
    church_rate: Decimal | None = None
    personal_rate: Decimal | None = None  # all-in rate on coins sold within a year
    classes: Mapping[str, str] = field(default_factory=dict)
    fund_prices: Mapping[str, Mapping[int, FundYear]] = field(default_factory=dict)
    # Per year and pot. `outside`: taxable gains and income the ledger does not hold.
    # `losses`: unused losses at the start of the year; a stated year overrules the roll.
    outside: Mapping[int, Mapping[str, Decimal]] = field(default_factory=dict)
    losses: Mapping[int, Mapping[str, Decimal]] = field(default_factory=dict)

    def assumed(self) -> list[str]:
        out = []
        if self.allowance is None:
            out.append(f"the full allowance of {ALLOWANCE:,f} EUR is yours to use")
        if self.church_rate is None:
            out.append("no church tax")
        return out


def tax_class(info: Instrument, profile: Profile) -> str:
    """How a position is taxed. A fund's type is never guessed: a bond fund gets no exempt
    part and an equity fund 30%."""
    named = profile.classes.get(info.symbol)
    if named is not None:
        if (named in FUNDS) != (info.kind == "fund"):
            raise LedgerError(f"{info.symbol} is a {info.kind}; tax class {named!r} does not fit")
        return named
    if info.kind == "company":
        return "share"
    if info.kind == "other" and info.sector == "Crypto":
        return "coin"
    fits = sorted(FUNDS) if info.kind == "fund" else ["coin", "other"]
    raise LedgerError(
        f"{info.symbol} ({info.name}): add its tax class to the tax settings under "
        f'"classes", one of: {", ".join(fits)}'
    )


# --- The yearly advance amount on funds ------------------------------------------------


def advance_per_share(year: int, prices: FundYear) -> Decimal:
    """The Vorabpauschale of one share held for the whole year (§ 18 (1) InvStG): 70% of
    the base rate on the first price, at most the year's rise plus payouts, less payouts."""
    base = prices.start * Decimal("0.7") * max(ZERO, BASE_RATE[year])
    rise = max(ZERO, prices.end - prices.start + prices.paid)
    return max(ZERO, min(base, rise) - prices.paid)


def _advance(lot: Lot, symbol: str, year: int, profile: Profile) -> Decimal | None:
    """One lot's amount for `year`, or None if the fund's prices of that year are missing.
    In the year of purchase each full month before the month of purchase takes off a
    twelfth (§ 18 (2))."""
    if lot.acquired is None or lot.acquired.year > year:
        return ZERO
    if max(ZERO, BASE_RATE[year]) == 0:
        return ZERO
    prices = profile.fund_prices.get(symbol, {}).get(year)
    if prices is None:
        return None
    months = 13 - lot.acquired.month if lot.acquired.year == year else 12
    return lot.shares * advance_per_share(year, prices) * months / 12


# --- One sale ------------------------------------------------------------------------


@dataclass(frozen=True)
class Item:
    """Something that counts towards a year. `amount` is the part that is taxable, None if
    it is not known."""

    on: date
    label: str
    pot: str
    amount: Decimal | None
    notes: tuple[str, ...] = ()
    at_most: Decimal | None = None  # for an unknown amount: it cannot be more than this


def held_over_a_year(acquired: date, sold: date) -> bool:
    """True once more than a year has passed (§ 23 (1) no. 2). A coin bought on 1 March is
    free from 2 March of the next year."""
    last = calendar.monthrange(acquired.year + 1, acquired.month)[1]
    return sold > acquired.replace(year=acquired.year + 1, day=min(acquired.day, last))


def part_sold(part: SoldPart, info: Instrument, on: date, profile: Profile) -> Item:
    """What selling the shares of one lot adds to the year. `part.lot.shares` must count
    shares as they are today, after any later split."""
    kind = tax_class(info, profile)
    pot, counted = CLASSES[kind]
    lot = part.lot
    notes: list[str] = []

    def item(amount: Decimal | None, at_most: Decimal | None = None) -> Item:
        return Item(on, f"sale of {info.symbol}", pot, amount, tuple(notes), at_most)

    if kind == "coin":
        if lot.acquired is not None and held_over_a_year(lot.acquired, on):
            return item(ZERO)  # free, whatever it cost
        if lot.acquired is not None and lot.acquired >= COIN_REFORM_FROM:
            notes.append(
                f"{info.symbol}: a draft law would tax coins bought from {COIN_REFORM_FROM} on "
                "like shares, with no tax-free year. Check whether it has passed."
            )
        if lot.acquired is None:
            notes.append(f"{info.symbol}: tax-free if held over a year, but no purchase date.")
            worst = part.proceeds - (ZERO if lot.cost is None else lot.cost)
            return item(None, max(ZERO, worst))
    elif lot.acquired is not None and lot.acquired < date(2018 if kind in FUNDS else 2009, 1, 1):
        raise LedgerError(
            f"{info.symbol}: bought on {lot.acquired}; the special rules for purchases before "
            f"{'2018 (funds)' if kind in FUNDS else '2009'} are not modelled"
        )
    if lot.cost is None:
        notes.append(f"{info.symbol}: cost not known, so the gain is not known.")
        return item(None, max(ZERO, part.proceeds * counted).quantize(CENT, ROUND_HALF_EVEN))
    if lot.acquired is None:
        notes.append(f"{info.symbol}: no purchase date; its cost may be an average (estimate).")
    gain = part.proceeds - lot.cost
    if kind in FUNDS:
        if lot.acquired is None:
            notes.append(
                f"{info.symbol}: yearly advance amounts already taxed cannot be taken off "
                "without a purchase date, so the gain may be too high."
            )
        else:
            for year in range(lot.acquired.year, on.year):
                advance = _advance(lot, info.symbol, year, profile)
                if advance is None:
                    notes.append(_no_prices(info.symbol, year, "the gain may be too high"))
                else:
                    gain -= advance
    return item((gain * counted).quantize(CENT, ROUND_HALF_EVEN))


def _no_prices(symbol: str, year: int, effect: str) -> str:
    return f"{symbol}: no fund_prices for {year}, so its advance amount is left out; {effect}."


# --- One year --------------------------------------------------------------------------


@dataclass(frozen=True)
class YearTax:
    """The bill for one year and what it leaves for the next."""

    income_tax: Decimal
    soli: Decimal
    church: Decimal
    coin_tax: Decimal | None  # None: due, but the personal rate is not set
    allowance_used: Decimal
    losses: Mapping[str, Decimal]  # unused at the end of the year, by pot

    @property
    def capital(self) -> Decimal:
        return self.income_tax + self.soli + self.church


def capital_tax(base: Decimal, church_rate: Decimal) -> tuple[Decimal, Decimal, Decimal]:
    """Income tax, solidarity surcharge and church tax on taxable capital income. Parts of
    a cent are dropped on the two that are charged on the tax. Brokers round each booking,
    so theirs can differ by cents."""
    income_tax = (base / (4 + church_rate)).quantize(CENT, ROUND_HALF_UP)
    soli = (income_tax * SOLI).quantize(CENT, ROUND_DOWN)
    church = (income_tax * church_rate).quantize(CENT, ROUND_DOWN)
    return income_tax, soli, church


def settle(net: Mapping[str, Decimal], losses: Mapping[str, Decimal], p: Profile) -> YearTax:
    """One year's bill from each pot's net amount and the losses carried in."""
    allowance = ALLOWANCE if p.allowance is None else p.allowance
    left = dict.fromkeys(POTS, ZERO)

    shares = net[SHARES] - losses[SHARES]
    left[SHARES] = max(ZERO, -shares)
    general = net[OTHER] - losses[OTHER] + max(ZERO, shares)
    left[OTHER] = max(ZERO, -general)
    used = min(allowance, max(ZERO, general))
    taxes = capital_tax(max(ZERO, general) - used, p.church_rate or ZERO)

    coins, coin_tax = net[COINS], ZERO
    owed: Decimal | None = coin_tax
    left[COINS] = losses[COINS] + max(ZERO, -coins)
    if coins >= PRIVATE_SALE_LIMIT:
        offset = min(losses[COINS], coins)
        left[COINS] = losses[COINS] - offset
        if coins > offset:
            rate = p.personal_rate
            owed = None if rate is None else ((coins - offset) * rate).quantize(CENT, ROUND_DOWN)
    return YearTax(*taxes, owed, used, left)


@dataclass(frozen=True)
class YearRecord:
    """Everything that counts in one year, and the bill as it stands."""

    year: int
    items: tuple[Item, ...]
    losses_in: Mapping[str, Decimal]
    unknown: frozenset[str]  # groups ("capital", "coins") with something missing
    withheld: Decimal  # tax the ledger says was taken this year
    notes: tuple[str, ...]
    profile: Profile

    @property
    def net(self) -> dict[str, Decimal]:
        """Net taxable amount per pot, unknown amounts left out."""
        return {
            pot: sum((i.amount or ZERO for i in self.items if i.pot == pot), ZERO) for pot in POTS
        }

    @property
    def tax(self) -> YearTax:
        return settle(self.net, self.losses_in, self.profile)

    @property
    def allowance_left(self) -> Decimal:
        full = ALLOWANCE if self.profile.allowance is None else self.profile.allowance
        return full - self.tax.allowance_used

    def plus(self, items: Sequence[Item]) -> YearRecord:
        """The year as it would be with these items as well."""
        missing = {group(i.pot) for i in items if i.amount is None}
        return replace(self, items=(*self.items, *items), unknown=self.unknown | missing)


def _later_splits(live: Sequence[Entry], symbol: str, account: str, after: date) -> Decimal:
    """New shares for each share counted at the end of `after`."""
    out = Decimal(1)
    for e in live:
        b = e.body
        if not isinstance(b, Split) or b.symbol != symbol or e.on <= after:
            continue
        if b.account in (None, account):
            out = out * b.new / b.old
    return out


def _check_year(year: int) -> None:
    if year not in YEARS:
        raise LedgerError(
            f"the tax rules here were checked for {YEARS[0]} to {YEARS[-1]}, not for {year}"
        )


def year_record(entries: Sequence[Entry], profile: Profile, year: int) -> YearRecord:
    """The tax record of `year`, with losses rolled forward from the first year known."""
    _check_year(year)
    live = in_force(entries)
    opened = {e.body.account: e.on for e in live if isinstance(e.body, Account)}
    known = [d.year for d in opened.values()] + [*profile.outside, *profile.losses]
    first = min([y for y in known if y <= year], default=year)
    _check_year(first)
    carried: Mapping[str, Decimal] = dict.fromkeys(POTS, ZERO)
    unknown: frozenset[str] = frozenset()
    for y in range(first, year + 1):
        stated = profile.losses.get(y)
        if stated is not None:
            carried = {pot: stated.get(pot, ZERO) for pot in POTS}
            unknown = frozenset()
        record = _one_year(entries, live, opened, profile, y, carried, unknown)
        carried, unknown = record.tax.losses, record.unknown
    return record


def _one_year(
    entries: Sequence[Entry],
    live: Sequence[Entry],
    opened: Mapping[str, date],
    profile: Profile,
    year: int,
    losses: Mapping[str, Decimal],
    unknown: frozenset[str],
) -> YearRecord:
    end = date(year, 12, 31)
    state = replay(entries)
    items: list[Item] = []
    notes: list[str] = []

    before = replay(entries, as_of=date(year - 1, 12, 31))
    for (account, symbol), held in sorted(before.positions.items()):
        kind = tax_class(state.instruments[symbol], profile)
        if kind not in FUNDS:
            continue
        scale = _later_splits(live, symbol, account, date(year - 1, 12, 31))
        lots = [replace(x, shares=x.shares * scale) for x in held.lots]
        parts = [_advance(x, symbol, year - 1, profile) for x in lots]
        if None in parts:
            notes.append(_no_prices(symbol, year - 1, f"the income of {year} may be too low"))
        if any(x.acquired is None for x in lots):
            notes.append(
                f"{symbol}: advance amount of {year - 1} not known without purchase dates."
            )
        total = sum((p for p in parts if p is not None), ZERO)
        amount = (total * CLASSES[kind][1]).quantize(CENT, ROUND_HALF_EVEN)
        if amount:
            label = f"advance amount {year - 1} on {symbol}"
            items.append(Item(date(year, 1, 1), label, OTHER, amount))

    for r in state.realised:
        if r.on.year == year:
            scale = _later_splits(live, r.symbol, r.account, r.on)
            part = SoldPart(Lot(r.shares * scale, r.cost, r.acquired), r.proceeds)
            items.append(part_sold(part, state.instruments[r.symbol], r.on, profile))

    withheld = ZERO
    foreign = False
    for e in live:
        b = e.body
        if e.on.year != year:
            continue
        if isinstance(b, Sell):
            withheld += b.tax
        elif isinstance(b, Charge) and b.kind == "tax":
            withheld += b.amount
        elif isinstance(b, Income):
            withheld += b.tax
            foreign = foreign or (b.kind == "dividend" and b.tax != 0)
            counted, pot = Decimal(1), OTHER
            if b.symbol is not None:
                if b.symbol not in state.instruments:
                    raise LedgerError(f"line {e.id}: {b.symbol} is not described in the ledger")
                kind = tax_class(state.instruments[b.symbol], profile)
                pot, share = CLASSES[kind]
                counted = share if kind in FUNDS else counted
            if pot == COINS:
                notes.append(f"Rewards on {b.symbol} are taxed under § 22 EStG; not counted here.")
                continue
            amount = (b.amount * counted).quantize(CENT, ROUND_HALF_EVEN)
            items.append(Item(e.on, f"{b.kind} {b.symbol or ''}".strip(), OTHER, amount))
    if foreign:
        notes.append(
            "Foreign tax on dividends can be credited against the German tax. The ledger keeps "
            "one tax figure per dividend, so the credit is left out and the bill may be too high."
        )

    outside = profile.outside.get(year)
    for pot, amount in (outside or {}).items():
        items.append(Item(end, "outside the ledger", pot, amount))
    if outside is None:
        for account, on in sorted(opened.items()):
            if on.year == year:
                notes.append(
                    f"{account!r} was added on {on}. Gains, dividends and advance amounts from "
                    f'earlier in {year} are not in the ledger; state them under "outside".'
                )
    if len({r.account for r in state.realised if r.on.year == year}) > 1:
        notes.append(
            "Sales in several accounts are netted here as in the tax return. A German broker's "
            "losses only count there with its loss certificate (request it by 15 December)."
        )
    for i in items:
        notes += i.notes
    missing = {group(i.pot) for i in items if i.amount is None}
    return YearRecord(
        year, tuple(items), dict(losses), unknown | missing, withheld,
        tuple(dict.fromkeys(notes)), profile,
    )  # fmt: skip


# --- Settings file ---------------------------------------------------------------------


def as_amount(v: object, what: str, low: Decimal | None = ZERO) -> Decimal:
    if isinstance(v, bool) or not isinstance(v, (int, str, Decimal)):
        raise LedgerError(f"{what} must be a number")
    try:
        d = Decimal(v)
    except ArithmeticError:
        raise LedgerError(f"{what}: {v!r} is not a number") from None
    if not d.is_finite() or (low is not None and d < low):
        raise LedgerError(f"{what} must be a finite number" + ("" if low is None else f" >= {low}"))
    return d


def as_object(v: object, what: str, allowed: Sequence[str] | None = None) -> Mapping[str, Any]:
    if not isinstance(v, Mapping):
        raise LedgerError(f"{what} must be an object")
    unknown = sorted(set(v) - set(allowed)) if allowed is not None else []
    if unknown:
        raise LedgerError(f"{what}: unknown key(s) {', '.join(unknown)}")
    return v


def _year(v: str, what: str) -> int:
    if not (v.isdecimal() and len(v) == 4):
        raise LedgerError(f"{what}: {v!r} is not a year")
    return int(v)


def _by_year(v: object, what: str, low: Decimal | None) -> dict[int, dict[str, Decimal]]:
    return {
        _year(y, what): {
            pot: as_amount(a, f"{what} {y} {pot}", low)
            for pot, a in as_object(pots, f"{what} {y}", POTS).items()
        }
        for y, pots in as_object(v, what).items()
    }


def _fund_year(v: object, what: str) -> FundYear:
    d = as_object(v, what, ("start", "end", "paid"))
    if "start" not in d or "end" not in d:
        raise LedgerError(f"{what}: give start and end")
    return FundYear(*(as_amount(d.get(k, 0), f"{what} {k}") for k in ("start", "end", "paid")))


PROFILE_KEYS = (
    "allowance", "church_rate", "personal_rate", "classes", "fund_prices", "outside", "losses",
)  # fmt: skip


def profile_from_dict(raw: object) -> Profile:
    d = as_object(raw, "tax settings", PROFILE_KEYS)

    def rate(key: str, below: str) -> Decimal | None:
        if d.get(key) is None:
            return None
        r = as_amount(d[key], key)
        if r >= Decimal(below):
            raise LedgerError(f"{key} is a fraction below {below} (0.09 for 9%), not {r}")
        return r

    classes = {normalise_key(k): v for k, v in as_object(d.get("classes", {}), "classes").items()}
    for k, v in classes.items():
        if v not in CLASSES:
            raise LedgerError(f"classes: {k} is {v!r}; use one of: {', '.join(CLASSES)}")
    prices: dict[str, dict[int, FundYear]] = {}
    for k, years in as_object(d.get("fund_prices", {}), "fund_prices").items():
        what = f"fund_prices {k}"
        prices[normalise_key(k)] = {
            _year(y, what): _fund_year(v, f"{what} {y}") for y, v in as_object(years, what).items()
        }
    allowance = None if d.get("allowance") is None else as_amount(d["allowance"], "allowance")
    if allowance is not None and allowance > 2 * ALLOWANCE:
        raise LedgerError(f"allowance is at most {2 * ALLOWANCE:,f} (a married couple)")
    return Profile(
        allowance=allowance,
        church_rate=rate("church_rate", "0.1"),
        personal_rate=rate("personal_rate", "0.6"),
        classes=classes,
        fund_prices=prices,
        outside=_by_year(d.get("outside", {}), "outside", None),
        losses=_by_year(d.get("losses", {}), "losses", ZERO),
    )


def format_year(r: YearRecord) -> str:
    """The record as text."""
    t, net = r.tax, r.net
    out = [f"Tax record {r.year} (rules checked {RULES_CHECKED}; not tax advice)", ""]
    out.append(f"{'Pot':<34} {'Net this year':>14} {'Losses in':>12} {'Losses left':>12}")
    names = {
        SHARES: "Company shares",
        OTHER: "Funds, dividends, interest",
        COINS: "Coins (< 1 year)",
    }
    for pot in POTS:
        lost, left = r.losses_in[pot], t.losses[pot]
        out.append(f"{names[pot]:<34} {net[pot]:>14,.2f} {lost:>12,.2f} {left:>12,.2f}")
    out.append("")
    if "capital" in r.unknown:
        out.append("Tax on capital income: not known, see the notes")
    else:
        out.append(f"Allowance used {t.allowance_used:,.2f}, left {r.allowance_left:,.2f} EUR")
        out.append(
            f"Tax on capital income: {t.capital:,.2f} EUR (income tax {t.income_tax:,.2f}, "
            f"solidarity {t.soli:,.2f}, church {t.church:,.2f})"
        )
    if "coins" in r.unknown:
        out.append("Tax on coins: not known, see the notes")
    elif t.coin_tax is None:
        out.append("Tax on coins: due, but personal_rate is not set")
    else:
        out.append(f"Tax on coins: {t.coin_tax:,.2f} EUR, paid with the tax return")
    out.append(f"Tax already taken this year, per the ledger: {r.withheld:,.2f} EUR")
    return "\n".join(out) + "\n"
