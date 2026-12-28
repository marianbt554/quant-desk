"""Concentration caps: how much of the portfolio rides on one company, fund or sector.

The check looks *through* funds. An index fund that holds 6% of company X adds 6% of
the fund's value to the exposure to X, and its sector breakdown adds to each sector.
A cap on a company that ignored what the funds hold of it would understate the risk.

The module only reports. It never sizes, places or drafts an order. For each breach it
gives numbers for a person to weigh:

* **New cash needed**: how much fresh money, put into assets with no exposure to the
  name, brings its share back down to the cap. Dividing by a monthly contribution
  gives a rough number of months, assuming prices stay put. If the money goes into a
  named fund instead (`assess(..., via="FUND")`), a second figure accounts for what
  that fund itself holds of the name.
* **Trim to cap**: how much of the *directly held* position to sell, proceeds kept as
  cash, to get back to the cap. Exposure that comes only through funds cannot be
  trimmed without selling the fund, so the number is capped at the direct holding and
  `trim_reaches_cap` says whether that is enough. Selling has tax and cost
  consequences this module does not model.

The remedies are computed one breach at a time and should not be added up: trimming a
company also lowers its sector, and one amount of new cash dilutes every breach.

A buy check, `check_buy`, answers the rule "never buy more of what is above its cap".
See its docstring for the exact test; in short, a buy is blocked when it creates a new
breach, or when it raises the share of an exposure already above its cap *and* the buy
itself is more concentrated in that exposure than the cap allows. A buy the check
cannot see into (a fund without look-through, a company without a sector) is blocked.

Identifiers: company keys are compared after trimming and upper-casing, and after the
portfolio's `aliases` (for example a second share class mapped to the first). A key
shaped like an ISIN must have a valid check digit. A fund's look-through must name
companies by the same kind of identifier as the direct holdings (ISINs are safest);
the report notes it when the two are mixed. Sector names must come from `SECTORS`.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Literal

Kind = Literal["company", "fund", "other"]
Status = Literal["ok", "near", "breach"]
ExposureKind = Literal["company", "fund", "position", "sector"]

_EPS = 1e-9
_SUM_TOL = 1e-6
# Fact sheets round each line to 0.1% or so; a sum up to this far above 100% is scaled
# back to 100% with a note. Anything further above is an error in the data.
ROUNDING_TOLERANCE = 0.005

# The 11 GICS sectors, plus three for holdings outside any equity classification.
SECTORS: tuple[str, ...] = (
    "Communication Services",
    "Consumer Discretionary",
    "Consumer Staples",
    "Energy",
    "Financials",
    "Health Care",
    "Industrials",
    "Information Technology",
    "Materials",
    "Real Estate",
    "Utilities",
    "Commodities",
    "Crypto",
    "Other",
)
_SECTOR_BY_FOLD = {s.casefold(): s for s in SECTORS}

_ISIN_SHAPE = re.compile(r"^[A-Z]{2}[A-Z0-9]{9}[0-9]$")


def isin_check_digit_ok(isin: str) -> bool:
    """True if the last digit of an ISIN-shaped string is its correct check digit."""
    digits = "".join(str(int(ch, 36)) for ch in isin[:-1])
    total = 0
    # Luhn, starting from the rightmost digit of the expanded payload (doubled).
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2 == 0:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return (10 - total % 10) % 10 == int(isin[-1])


def is_valid_isin(key: str) -> bool:
    """True for a string shaped like an ISIN whose check digit is right."""
    return bool(_ISIN_SHAPE.match(key)) and isin_check_digit_ok(key)


def normalise_key(key: str) -> str:
    """Trim and upper-case an identifier; reject an ISIN with a wrong check digit."""
    k = key.strip().upper()
    if not k:
        raise ValueError("empty identifier")
    if _ISIN_SHAPE.match(k) and not isin_check_digit_ok(k):
        raise ValueError(f"{k} looks like an ISIN but its check digit is wrong")
    return k


def canonical_sector(name: str) -> str:
    """The `SECTORS` spelling of a sector name, ignoring case and outer spaces."""
    s = _SECTOR_BY_FOLD.get(name.strip().casefold())
    if s is None:
        raise ValueError(
            f"unknown sector {name!r}; use one of: {', '.join(SECTORS)} "
            "(map other taxonomies, such as ICB, to these names)"
        )
    return s


@dataclass(frozen=True)
class Holding:
    """One position at market value, in the portfolio's base currency.

    `kind` is "company" for a single stock, "fund" for an ETF or other pooled fund
    (looked through if look-through data is given), and "other" for anything else that
    is not cash: a coin, a commodity certificate. `sector` is used for companies and
    "other"; a fund's sectors come from its look-through.
    """

    symbol: str
    value: float
    kind: Kind
    sector: str | None = None


@dataclass(frozen=True)
class LookThrough:
    """What a fund holds, as fractions of the fund's value.

    `companies` may list only the largest holdings (as fact sheets do); the rest is
    assumed to be spread thinly enough not to matter for a single-company cap.
    `sectors` should cover the whole fund; any shortfall is reported as unattributed.
    Negative lines (cash or derivatives on some fact sheets) are dropped with a note.

    `unlisted_max`, when `companies` is only the top of the list, is the most any
    unlisted company can weigh in the fund: the smallest listed weight. The report uses
    it to give an upper bound for a company held directly that the fund does not list.
    """

    companies: Mapping[str, float] = field(default_factory=dict)
    sectors: Mapping[str, float] = field(default_factory=dict)
    unlisted_max: float | None = None


@dataclass(frozen=True)
class Portfolio:
    """Holdings, cash and fund look-through. `aliases` maps one company key to another
    (for example a second share class to the first) so both count as one company."""

    holdings: Sequence[Holding]
    cash: float = 0.0
    look_through: Mapping[str, LookThrough] = field(default_factory=dict)
    aliases: Mapping[str, str] = field(default_factory=dict)

    @property
    def total(self) -> float:
        return self.cash + sum(h.value for h in self.holdings)


@dataclass(frozen=True)
class CapPolicy:
    """Caps as fractions of the whole portfolio, cash included.

    There are no defaults on purpose: the numbers are a decision, kept with the rest of
    the portfolio's settings, not something a library should choose.

    `max_fund` caps a single fund's own value (no look-through); None means no cap.
    `overrides` sets a different cap for a named company, fund or "other" holding, and
    is the only cap that applies to "other" holdings. Companies and funds share this
    map; with ISINs as keys they cannot collide. `sector_overrides` does the same per
    sector. `warn_at` marks an exposure as "near" once it reaches that fraction of its
    cap. Keys are normalised like portfolio keys.
    """

    max_company: float
    max_sector: float
    max_fund: float | None = None
    overrides: Mapping[str, float] = field(default_factory=dict)
    sector_overrides: Mapping[str, float] = field(default_factory=dict)
    warn_at: float = 0.9

    def __post_init__(self) -> None:
        caps = [self.max_company, self.max_sector, *self.overrides.values()]
        caps += list(self.sector_overrides.values())
        if self.max_fund is not None:
            caps.append(self.max_fund)
        for c in caps:
            if not (math.isfinite(c) and 0 < c <= 1):
                raise ValueError(f"caps must be in (0, 1], got {c}")
        if not (math.isfinite(self.warn_at) and 0 < self.warn_at <= 1):
            raise ValueError("warn_at must be in (0, 1]")
        object.__setattr__(
            self, "overrides", {normalise_key(k): v for k, v in self.overrides.items()}
        )
        object.__setattr__(
            self,
            "sector_overrides",
            {canonical_sector(k): v for k, v in self.sector_overrides.items()},
        )

    def company_cap(self, symbol: str) -> float:
        return self.overrides.get(symbol, self.max_company)

    def sector_cap(self, sector: str) -> float:
        return self.sector_overrides.get(sector, self.max_sector)

    def looser_overrides(self) -> list[str]:
        """Overrides above the default cap of their kind, for the report to show."""
        out = [
            f"{k} {v:.2%} (company default {self.max_company:.2%})"
            for k, v in sorted(self.overrides.items())
            if v > self.max_company + _EPS
        ]
        out += [
            f"sector {k} {v:.2%} (default {self.max_sector:.2%})"
            for k, v in sorted(self.sector_overrides.items())
            if v > self.max_sector + _EPS
        ]
        return out


@dataclass(frozen=True)
class Exposure:
    kind: ExposureKind
    name: str
    value: float
    share: float
    cap: float
    direct_value: float
    status: Status


@dataclass(frozen=True)
class Remedy:
    """Ways back under the cap for one breach. Information only.

    `new_cash_via` is the new cash needed if it all goes into the fund named `via`,
    counting what that fund holds of this exposure; `math.inf` if that fund is itself
    at or above the cap in it, so buying it can never dilute the breach.
    """

    name: str
    kind: ExposureKind
    excess: float
    new_cash_needed: float
    trim_to_cap: float
    trim_reaches_cap: bool
    via: str | None = None
    new_cash_via: float | None = None

    def months_at(self, monthly_contribution: float, amount: float | None = None) -> int | None:
        """Months of contributions that dilute the breach away, prices unchanged.

        `amount` defaults to `new_cash_needed`; None means it can never be done.
        """
        need = self.new_cash_needed if amount is None else amount
        if monthly_contribution <= 0 or not math.isfinite(need):
            return None
        return math.ceil(need / monthly_contribution - _EPS)


@dataclass(frozen=True)
class CapReport:
    total: float
    exposures: tuple[Exposure, ...]
    remedies: tuple[Remedy, ...]
    unattributed_sector_value: float
    funds_without_look_through: tuple[str, ...]
    notes: tuple[str, ...] = ()
    # Directly held companies that some fund may hold without listing them: the
    # exposure if each such fund held the most an unlisted company can (`unlisted_max`).
    upper_bounds: tuple[Exposure, ...] = ()

    @property
    def breaches(self) -> tuple[Exposure, ...]:
        return tuple(e for e in self.exposures if e.status == "breach")

    @property
    def warnings(self) -> tuple[Exposure, ...]:
        return tuple(e for e in self.exposures if e.status == "near")


@dataclass(frozen=True)
class BuyCheck:
    allowed: bool
    reasons: tuple[str, ...]


def validate(portfolio: Portfolio) -> None:
    """Raise ValueError on input the caps cannot be computed from honestly."""
    seen: set[str] = set()
    for h in portfolio.holdings:
        if h.symbol in seen:
            raise ValueError(f"duplicate holding {h.symbol!r}; merge lots first")
        seen.add(h.symbol)
        if not math.isfinite(h.value) or h.value < 0:
            raise ValueError(f"{h.symbol}: value must be finite and non-negative")
        if h.kind not in ("company", "fund", "other"):
            raise ValueError(f"{h.symbol}: unknown kind {h.kind!r}")
    if not math.isfinite(portfolio.cash) or portfolio.cash < 0:
        raise ValueError("cash must be finite and non-negative")
    for fund, lt in portfolio.look_through.items():
        for label, weights in (("companies", lt.companies), ("sectors", lt.sectors)):
            for name, w in weights.items():
                if not (math.isfinite(w) and -1 <= w <= 1):
                    raise ValueError(f"{fund} {label} weight for {name} must be in [-1, 1]")
            if sum(weights.values()) > 1 + ROUNDING_TOLERANCE:
                raise ValueError(
                    f"{fund} {label} weights sum above 1 by more than fact-sheet rounding"
                )
        if lt.unlisted_max is not None and not (
            math.isfinite(lt.unlisted_max) and 0 <= lt.unlisted_max <= 1
        ):
            raise ValueError(f"{fund} unlisted_max must be in [0, 1]")
    if portfolio.total <= 0:
        raise ValueError("portfolio total must be positive")


def _clean_weights(
    fund: str,
    label: str,
    weights: Mapping[str, float],
    key: Callable[[str], str],
    notes: list[str],
) -> dict[str, float]:
    out: dict[str, float] = {}
    for name, w in weights.items():
        k = key(name)
        if w < 0:
            notes.append(f"{fund}: negative {label} line {k} ({w:.2%}) ignored.")
            continue
        out[k] = out.get(k, 0.0) + w
    s = sum(out.values())
    if s > 1 + _SUM_TOL:
        notes.append(f"{fund}: {label} weights add up to {s:.2%}; scaled to 100%.")
        out = {k: w / s for k, w in out.items()}
    return out


def prepare(portfolio: Portfolio) -> tuple[Portfolio, list[str]]:
    """Validate, then normalise keys, sectors and fact-sheet weights.

    Returns the cleaned portfolio and notes for the report about what was changed.
    """
    validate(portfolio)
    notes: list[str] = []
    aliases = {normalise_key(k): normalise_key(v) for k, v in portfolio.aliases.items()}

    def company_key(k: str) -> str:
        n = normalise_key(k)
        return aliases.get(n, n)

    holdings = []
    seen: set[str] = set()
    for h in portfolio.holdings:
        sym = normalise_key(h.symbol)
        if sym in seen:
            raise ValueError(f"duplicate holding {sym!r} after normalising; merge lots first")
        seen.add(sym)
        sector = None if h.sector is None else canonical_sector(h.sector)
        holdings.append(replace(h, symbol=sym, sector=sector))
    look_through = {
        normalise_key(fund): LookThrough(
            companies=_clean_weights(fund, "company", lt.companies, company_key, notes),
            sectors=_clean_weights(fund, "sector", lt.sectors, canonical_sector, notes),
            unlisted_max=lt.unlisted_max,
        )
        for fund, lt in portfolio.look_through.items()
    }
    company_keys = {company_key(h.symbol) for h in holdings if h.kind == "company"}
    for lt in look_through.values():
        company_keys |= set(lt.companies)
    isins = {k for k in company_keys if _ISIN_SHAPE.match(k)}
    if isins and isins != company_keys:
        others = ", ".join(sorted(company_keys - isins))
        notes.append(
            "Companies are keyed partly by ISIN and partly by other identifiers "
            f"({others}); the same company under two keys is counted twice as small."
        )
    clean = Portfolio(tuple(holdings), portfolio.cash, look_through, aliases)
    return clean, notes


def _status(share: float, cap: float, warn_at: float) -> Status:
    if share > cap + _EPS:
        return "breach"
    if share >= warn_at * cap - _EPS:
        return "near"
    return "ok"


def _raw_exposures(
    portfolio: Portfolio,
) -> tuple[dict[str, float], dict[str, float], dict[str, float], dict[str, float], float]:
    """Company exposure, direct company value, sector exposure, direct sector value, and
    the value whose sector is unknown. Expects a `prepare`d portfolio."""
    company: dict[str, float] = {}
    company_direct: dict[str, float] = {}
    sector: dict[str, float] = {}
    sector_direct: dict[str, float] = {}
    unattributed = 0.0
    for h in portfolio.holdings:
        if h.kind == "company":
            key = portfolio.aliases.get(h.symbol, h.symbol)
            company[key] = company.get(key, 0.0) + h.value
            company_direct[key] = company_direct.get(key, 0.0) + h.value
        if h.kind in ("company", "other"):
            if h.sector is None:
                unattributed += h.value
            else:
                sector[h.sector] = sector.get(h.sector, 0.0) + h.value
                sector_direct[h.sector] = sector_direct.get(h.sector, 0.0) + h.value
            continue
        lt = portfolio.look_through.get(h.symbol)
        if lt is None:
            unattributed += h.value
            continue
        for name, w in lt.companies.items():
            company[name] = company.get(name, 0.0) + h.value * w
        covered = 0.0
        for s, w in lt.sectors.items():
            sector[s] = sector.get(s, 0.0) + h.value * w
            covered += w
        unattributed += h.value * max(0.0, 1.0 - covered)
    return company, company_direct, sector, sector_direct, unattributed


def _fund_weight(lt: LookThrough | None, fund: str, kind: ExposureKind, name: str) -> float:
    """How much of fund `fund` (with look-through `lt`) is in one exposure."""
    if kind == "fund":
        return 1.0 if name == fund else 0.0
    if lt is None:
        return 0.0
    if kind == "company":
        return lt.companies.get(name, 0.0)
    if kind == "sector":
        return lt.sectors.get(name, 0.0)
    return 0.0


def _remedy(
    kind: ExposureKind,
    name: str,
    value: float,
    direct: float,
    cap: float,
    total: float,
    via: tuple[str, float] | None,
) -> Remedy:
    excess = value - cap * total
    # (value) / (total + c) = cap  =>  c = value / cap - total
    new_cash = max(0.0, value / cap - total)
    # Selling x of the direct holding, proceeds kept as cash: (value - x) / total = cap.
    needed = max(0.0, excess)
    trim = min(needed, direct)
    via_name, via_cash = None, None
    if via is not None:
        via_name, w = via
        # (value + w c) / (total + c) = cap  =>  c = (value - cap total) / (cap - w)
        via_cash = needed / (cap - w) if w < cap - _EPS else math.inf
    return Remedy(
        name=name,
        kind=kind,
        excess=excess,
        new_cash_needed=new_cash,
        trim_to_cap=trim,
        trim_reaches_cap=direct + _EPS >= needed,
        via=via_name,
        new_cash_via=via_cash,
    )


def assess(portfolio: Portfolio, policy: CapPolicy, via: str | None = None) -> CapReport:
    """Every capped exposure, its status, and a remedy for each breach.

    `via` names a held fund with look-through that new money would go into; each
    remedy then also gives the new cash needed that way.
    """
    portfolio, notes = prepare(portfolio)
    total = portfolio.total
    company, company_direct, sector, sector_direct, unattributed = _raw_exposures(portfolio)

    via_fund: tuple[str, LookThrough] | None = None
    if via is not None:
        v = normalise_key(via)
        if v not in portfolio.look_through:
            raise ValueError(f"--via {v}: no look-through data for that fund")
        via_fund = (v, portfolio.look_through[v])

    exposures: list[Exposure] = []
    remedies: list[Remedy] = []

    def add(kind: ExposureKind, name: str, value: float, direct: float, cap: float) -> None:
        share = value / total
        status = _status(share, cap, policy.warn_at)
        exposures.append(Exposure(kind, name, value, share, cap, direct, status))
        if status == "breach":
            via_w = None
            if via_fund is not None:
                via_w = (via_fund[0], _fund_weight(via_fund[1], via_fund[0], kind, name))
            remedies.append(_remedy(kind, name, value, direct, cap, total, via_w))

    for name, value in company.items():
        add("company", name, value, company_direct.get(name, 0.0), policy.company_cap(name))
    for h in portfolio.holdings:
        if h.kind == "fund":
            cap = policy.overrides.get(h.symbol, policy.max_fund)
            if cap is not None:
                add("fund", h.symbol, h.value, h.value, cap)
        elif h.kind == "other" and h.symbol in policy.overrides:
            add("position", h.symbol, h.value, h.value, policy.overrides[h.symbol])
    for name, value in sector.items():
        add("sector", name, value, sector_direct.get(name, 0.0), policy.sector_cap(name))

    exposures.sort(key=lambda e: (-(e.share / e.cap), e.kind, e.name))
    remedies.sort(key=lambda r: (-r.excess, r.kind, r.name))
    missing = tuple(
        sorted(
            h.symbol
            for h in portfolio.holdings
            if h.kind == "fund" and h.symbol not in portfolio.look_through
        )
    )
    bounds = []
    for name, direct in company_direct.items():
        extra = sum(
            h.value * lt.unlisted_max
            for h in portfolio.holdings
            if h.kind == "fund"
            and (lt := portfolio.look_through.get(h.symbol)) is not None
            and lt.unlisted_max is not None
            and name not in lt.companies
        )
        if extra > _EPS:
            value = company[name] + extra
            cap = policy.company_cap(name)
            share = value / total
            bounds.append(
                Exposure(
                    "company", name, value, share, cap, direct, _status(share, cap, policy.warn_at)
                )
            )
    bounds.sort(key=lambda e: (-e.share / e.cap, e.name))
    loose = policy.looser_overrides()
    if loose:
        notes.insert(0, "Overrides looser than the default cap: " + "; ".join(loose) + ".")
    return CapReport(
        total=total,
        exposures=tuple(exposures),
        remedies=tuple(remedies),
        unattributed_sector_value=unattributed,
        funds_without_look_through=missing,
        notes=tuple(notes),
        upper_bounds=tuple(bounds),
    )


def with_buy(portfolio: Portfolio, buy: Holding, from_cash: bool = False) -> Portfolio:
    """The portfolio after buying `buy.value` of `buy.symbol` at today's prices.

    Paid with new money unless `from_cash`, in which case the portfolio's cash pays.
    Symbols are matched after normalising (trim, upper case).
    """
    if not math.isfinite(buy.value) or buy.value <= 0:
        raise ValueError("buy amount must be positive")
    if from_cash and buy.value > portfolio.cash + _EPS:
        raise ValueError("not enough cash for the buy")
    target = normalise_key(buy.symbol)
    holdings = list(portfolio.holdings)
    for i, h in enumerate(holdings):
        if normalise_key(h.symbol) == target:
            same_sector = buy.sector is None or (
                h.sector is not None and canonical_sector(buy.sector) == canonical_sector(h.sector)
            )
            if h.kind != buy.kind or not same_sector:
                raise ValueError(f"{buy.symbol}: buy does not match the held kind or sector")
            holdings[i] = replace(h, value=h.value + buy.value)
            break
    else:
        holdings.append(buy)
    cash = portfolio.cash - buy.value if from_cash else portfolio.cash
    return replace(portfolio, holdings=tuple(holdings), cash=max(0.0, cash))


def check_buy(
    portfolio: Portfolio, policy: CapPolicy, buy: Holding, from_cash: bool = False
) -> BuyCheck:
    """Apply "never buy more of what is above its cap", measured through funds.

    A buy is blocked when, for some capped exposure that is above its cap afterwards
    and whose share went up:

    * it was not above its cap before (the buy creates the breach), or
    * the buy itself is more concentrated in it than the cap: its look-through weight
      in that company or sector (1 for the company or fund bought directly) is above
      the cap.

    The second test makes the verdict independent of how the money is booked. Buying a
    broad fund that holds a sliver of an overweight raises that share slightly when
    paid from cash already in the portfolio, and lowers it when paid with new money;
    either way the purchase is not "buying more of the overweight", and it passes.

    A buy the check cannot see into is blocked too: a fund with no look-through data,
    or a company with no sector.
    """
    before = {(e.kind, e.name): e for e in assess(portfolio, policy).exposures}
    after_pf = with_buy(portfolio, buy, from_cash)
    clean, _ = prepare(after_pf)
    target = normalise_key(buy.symbol)
    bought = next(h for h in clean.holdings if h.symbol == target)

    reasons: list[str] = []
    if bought.kind == "fund" and target not in clean.look_through:
        reasons.append(
            f"{target}: no look-through data, so its company and sector exposure cannot be checked"
        )
    if bought.kind == "company" and bought.sector is None:
        reasons.append(f"{target}: no sector, so the sector cap cannot be checked")

    # The buy on its own: its weight in every exposure.
    alone = Portfolio((replace(bought, value=1.0),), 0.0, clean.look_through, clean.aliases)
    company_w, _, sector_w, _, _ = _raw_exposures(alone)

    def buy_weight(kind: ExposureKind, name: str) -> float:
        if kind == "company":
            return company_w.get(name, 0.0)
        if kind == "sector":
            return sector_w.get(name, 0.0)
        return 1.0 if name == target else 0.0

    for e in assess(after_pf, policy).exposures:
        prior = before.get((e.kind, e.name))
        prior_share = 0.0 if prior is None else prior.share
        if e.status != "breach" or e.share <= prior_share + _EPS:
            continue
        move = f"{prior_share:.2%} -> {e.share:.2%}, cap {e.cap:.2%}"
        if prior is None or prior.status != "breach":
            reasons.append(f"{e.kind} {e.name}: the buy creates a breach ({move})")
            continue
        w = buy_weight(e.kind, e.name)
        if w > e.cap + _EPS:
            reasons.append(
                f"{e.kind} {e.name}: already above its cap, and this buy is {w:.2%} "
                f"{e.name}, more than the cap ({move})"
            )
    return BuyCheck(allowed=not reasons, reasons=tuple(reasons))


def format_report(report: CapReport, monthly_contribution: float | None = None) -> str:
    """Markdown summary: breaches and warnings first, then remedies and data gaps."""
    lines = [f"Portfolio total: {report.total:,.2f}", ""]
    for note in report.notes:
        if note.startswith("Overrides looser"):
            lines += [f"Note: {note}", ""]
    flagged = [e for e in report.exposures if e.status != "ok"]
    if not flagged:
        lines.append("No exposure is at or above its warning level.")
    else:
        lines += [
            "| Status | Kind | Name | Share | Cap | Value | Held directly |",
            "| --- | --- | --- | --- | --- | --- | --- |",
        ]
        for e in flagged:
            lines.append(
                f"| {e.status.upper()} | {e.kind} | {e.name} | {e.share:.2%} | {e.cap:.2%} "
                f"| {e.value:,.2f} | {e.direct_value:,.2f} |"
            )
    if report.remedies:
        lines += [
            "",
            "Ways back under the cap (information only, nothing is ordered). Each line is "
            "worked out on its own: do not add them up, since one trim or one amount of "
            "new cash can fix several breaches.",
            "",
        ]
        for r in report.remedies:
            text = f"- {r.kind} {r.name}: {r.excess:,.2f} over the cap. "
            text += f"New cash into something with none of it: {r.new_cash_needed:,.2f}"
            if monthly_contribution:
                months = r.months_at(monthly_contribution)
                text += f" (about {months} months at {monthly_contribution:,.2f} a month)"
            if r.via is not None and r.new_cash_via is not None:
                if math.isinf(r.new_cash_via):
                    text += f". Into {r.via}: never, it holds at least the cap itself"
                else:
                    text += f". Into {r.via}: {r.new_cash_via:,.2f}"
                    if monthly_contribution:
                        m = r.months_at(monthly_contribution, r.new_cash_via)
                        text += f" (about {m} months)"
            text += f". Or trim {r.trim_to_cap:,.2f} of the direct holding"
            if not r.trim_reaches_cap:
                text += ", which is not enough on its own: the rest is held through funds"
            lines.append(text + ".")
    if report.upper_bounds:
        lines += [
            "",
            "Upper bounds: these companies are held directly, and a fund lists only its "
            "largest holdings without them, so it may hold some unseen. At most:",
            "",
            "| Name | Share | Up to | Cap | Status at the bound |",
            "| --- | --- | --- | --- | --- |",
        ]
        seen = {(e.kind, e.name): e for e in report.exposures}
        for b in report.upper_bounds:
            e = seen[("company", b.name)]
            lines.append(
                f"| {b.name} | {e.share:.2%} | {b.share:.2%} | {b.cap:.2%} | {b.status.upper()} |"
            )
    if report.funds_without_look_through:
        names = ", ".join(report.funds_without_look_through)
        lines += ["", f"No look-through data for: {names}. Company exposures are understated."]
    if report.unattributed_sector_value > _SUM_TOL:
        share = report.unattributed_sector_value / report.total
        lines += ["", f"Value with no sector assigned: {share:.2%} of the portfolio."]
    data_notes = [n for n in report.notes if not n.startswith("Overrides looser")]
    if data_notes:
        lines += ["", "Data notes:"] + [f"- {n}" for n in data_notes]
    return "\n".join(lines) + "\n"


# --- JSON input ----------------------------------------------------------------------

_PORTFOLIO_KEYS = {"cash", "holdings", "look_through", "aliases", "as_of", "base_currency"}
# `shares`, `ticker` and `cost_basis` belong to the live valuation (`pm.valuation`); the
# cap check reads only `value`, which that valuation fills in from today's prices.
_HOLDING_KEYS = {"symbol", "kind", "value", "sector", "name", "shares", "ticker", "cost_basis"}
_LOOK_THROUGH_KEYS = {"companies", "sectors", "source", "as_of", "unlisted_max"}
_POLICY_KEYS = {
    "max_company",
    "max_sector",
    "max_fund",
    "overrides",
    "sector_overrides",
    "warn_at",
}


def _object(d: object, what: str, allowed: set[str]) -> Mapping[str, object]:
    if not isinstance(d, Mapping):
        raise ValueError(f"{what} must be a JSON object")
    unknown = sorted(set(map(str, d)) - allowed)
    if unknown:
        raise ValueError(
            f"{what}: unknown key(s) {', '.join(unknown)}; allowed: {', '.join(sorted(allowed))}"
        )
    return d


def _number(v: object, what: str) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float, str)):
        raise ValueError(f"{what} must be a number")
    return float(v)


def _holding(d: object) -> Holding:
    obj = _object(d, "holding", _HOLDING_KEYS)
    if "value" not in obj and "shares" in obj:
        raise ValueError(
            f"{obj.get('symbol')}: has shares but no value; price it first "
            "(`quantdesk caps --live` or `quantdesk value`)"
        )
    for k in ("symbol", "kind", "value"):
        if k not in obj:
            raise ValueError(f"holding is missing {k!r}")
    symbol = obj["symbol"]
    for k in ("shares", "cost_basis"):
        if k in obj:
            x = _number(obj[k], f"{symbol} {k}")
            if not (math.isfinite(x) and x >= 0):
                raise ValueError(f"{symbol}: {k} must be finite and non-negative")
    if "ticker" in obj and (not isinstance(obj["ticker"], str) or not obj["ticker"].strip()):
        raise ValueError(f"{symbol}: ticker must be a non-empty string")
    sector = obj.get("sector")
    kind = str(obj["kind"])
    if kind not in ("company", "fund", "other"):
        raise ValueError(f"{obj.get('symbol')}: unknown kind {kind!r}")
    return Holding(
        symbol=str(obj["symbol"]),
        value=_number(obj["value"], f"{obj['symbol']} value"),
        kind=kind,  # type: ignore[arg-type]
        sector=None if sector is None else str(sector),
    )


def _weights(d: object, what: str) -> dict[str, float]:
    if d is None:
        return {}
    if not isinstance(d, Mapping):
        raise ValueError(f"{what} must be a JSON object of name: weight")
    return {str(k): _number(v, f"{what} {k}") for k, v in d.items()}


def _strings(d: object, what: str) -> dict[str, str]:
    if d is None:
        return {}
    if not isinstance(d, Mapping):
        raise ValueError(f"{what} must be a JSON object")
    return {str(k): str(v) for k, v in d.items()}


def portfolio_from_dict(d: object) -> Portfolio:
    """Build a Portfolio from parsed JSON (see the docs for the file format)."""
    top = _object(d, "portfolio", _PORTFOLIO_KEYS)
    raw_holdings = top.get("holdings", [])
    raw_lt = top.get("look_through", {})
    if not isinstance(raw_holdings, list):
        raise ValueError("holdings must be a list")
    if not isinstance(raw_lt, Mapping):
        raise ValueError("look_through must be an object")
    lt = {}
    for k, v in raw_lt.items():
        obj = _object(v, f"look_through {k}", _LOOK_THROUGH_KEYS)
        unlisted = obj.get("unlisted_max")
        lt[str(k)] = LookThrough(
            _weights(obj.get("companies"), f"{k} companies"),
            _weights(obj.get("sectors"), f"{k} sectors"),
            None if unlisted is None else _number(unlisted, f"{k} unlisted_max"),
        )
    portfolio = Portfolio(
        holdings=tuple(_holding(h) for h in raw_holdings),
        cash=_number(top.get("cash", 0.0), "cash"),
        look_through=lt,
        aliases=_strings(top.get("aliases"), "aliases"),
    )
    prepare(portfolio)
    return portfolio


def policy_from_dict(d: object) -> CapPolicy:
    obj = _object(d, "caps", _POLICY_KEYS)
    for k in ("max_company", "max_sector"):
        if k not in obj:
            raise ValueError(f"caps is missing {k!r}")
    max_fund = obj.get("max_fund")
    return CapPolicy(
        max_company=_number(obj["max_company"], "max_company"),
        max_sector=_number(obj["max_sector"], "max_sector"),
        max_fund=None if max_fund is None else _number(max_fund, "max_fund"),
        overrides=_weights(obj.get("overrides"), "overrides"),
        sector_overrides=_weights(obj.get("sector_overrides"), "sector_overrides"),
        warn_at=_number(obj.get("warn_at", 0.9), "warn_at"),
    )
