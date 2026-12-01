"""Concentration caps: how much of the portfolio rides on one company, fund or sector.

The check looks *through* funds. An index fund that holds 6% of company X adds 6% of
the fund's value to the exposure to X, and its sector breakdown adds to each sector.
A cap on a company that ignored what the funds hold of it would understate the risk.

The module only reports. It never sizes, places or drafts an order. For each breach it
gives two numbers for a person to weigh:

* **New cash needed**: how much fresh money, put into assets with no exposure to the
  name, brings its share back down to the cap. Dividing by a monthly contribution
  gives a rough number of months, assuming prices stay put.
* **Trim to cap**: how much of the *directly held* position to sell, proceeds kept as
  cash, to get back to the cap. Exposure that comes only through funds cannot be
  trimmed without selling the fund, so the number is capped at the direct holding and
  `trim_reaches_cap` says whether that is enough. Selling has tax and cost
  consequences this module does not model.

A buy check, `check_buy`, answers the rule "never buy more of what is above its cap":
a buy is blocked when, afterwards, some exposure is above its cap *and* its share went
up. A buy that lowers an overweight's share (for example new money into a broad fund
that holds little of it) passes.

Identifiers: a fund's look-through must name companies by the same identifier as the
direct holdings (an ISIN is the safest choice), or the two will not be added together.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Literal

Kind = Literal["company", "fund", "other"]
Status = Literal["ok", "near", "breach"]
ExposureKind = Literal["company", "fund", "position", "sector"]

_EPS = 1e-9
_SUM_TOL = 1e-6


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
    """

    companies: Mapping[str, float] = field(default_factory=dict)
    sectors: Mapping[str, float] = field(default_factory=dict)


@dataclass(frozen=True)
class Portfolio:
    holdings: Sequence[Holding]
    cash: float = 0.0
    look_through: Mapping[str, LookThrough] = field(default_factory=dict)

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
    is the only cap that applies to "other" holdings. `sector_overrides` does the same
    per sector. `warn_at` marks an exposure as "near" once it reaches that fraction of
    its cap.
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
        if not 0 < self.warn_at <= 1:
            raise ValueError("warn_at must be in (0, 1]")

    def company_cap(self, symbol: str) -> float:
        return self.overrides.get(symbol, self.max_company)

    def sector_cap(self, sector: str) -> float:
        return self.sector_overrides.get(sector, self.max_sector)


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
    """Ways back under the cap for one breach. Information only."""

    name: str
    kind: ExposureKind
    excess: float
    new_cash_needed: float
    trim_to_cap: float
    trim_reaches_cap: bool

    def months_at(self, monthly_contribution: float) -> int | None:
        """Months of contributions that dilute the breach away, prices unchanged."""
        if monthly_contribution <= 0:
            return None
        return math.ceil(self.new_cash_needed / monthly_contribution - _EPS)


@dataclass(frozen=True)
class CapReport:
    total: float
    exposures: tuple[Exposure, ...]
    remedies: tuple[Remedy, ...]
    unattributed_sector_value: float
    funds_without_look_through: tuple[str, ...]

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
                if not (math.isfinite(w) and 0 <= w <= 1):
                    raise ValueError(f"{fund} {label} weight for {name} must be in [0, 1]")
            if sum(weights.values()) > 1 + _SUM_TOL:
                raise ValueError(f"{fund} {label} weights sum above 1")
    if portfolio.total <= 0:
        raise ValueError("portfolio total must be positive")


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
    the value whose sector is unknown."""
    company: dict[str, float] = {}
    company_direct: dict[str, float] = {}
    sector: dict[str, float] = {}
    sector_direct: dict[str, float] = {}
    unattributed = 0.0
    for h in portfolio.holdings:
        if h.kind == "company":
            company[h.symbol] = company.get(h.symbol, 0.0) + h.value
            company_direct[h.symbol] = company_direct.get(h.symbol, 0.0) + h.value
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


def _remedy(
    kind: ExposureKind, name: str, value: float, direct: float, cap: float, total: float
) -> Remedy:
    excess = value - cap * total
    # (value) / (total + c) = cap  =>  c = value / cap - total
    new_cash = max(0.0, value / cap - total)
    # Selling x of the direct holding, proceeds kept as cash: (value - x) / total = cap.
    needed = max(0.0, excess)
    trim = min(needed, direct)
    return Remedy(
        name=name,
        kind=kind,
        excess=excess,
        new_cash_needed=new_cash,
        trim_to_cap=trim,
        trim_reaches_cap=direct + _EPS >= needed,
    )


def assess(portfolio: Portfolio, policy: CapPolicy) -> CapReport:
    """Every capped exposure, its status, and a remedy for each breach."""
    validate(portfolio)
    total = portfolio.total
    company, company_direct, sector, sector_direct, unattributed = _raw_exposures(portfolio)

    exposures: list[Exposure] = []
    remedies: list[Remedy] = []

    def add(kind: ExposureKind, name: str, value: float, direct: float, cap: float) -> None:
        share = value / total
        status = _status(share, cap, policy.warn_at)
        exposures.append(Exposure(kind, name, value, share, cap, direct, status))
        if status == "breach":
            remedies.append(_remedy(kind, name, value, direct, cap, total))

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
    return CapReport(
        total=total,
        exposures=tuple(exposures),
        remedies=tuple(remedies),
        unattributed_sector_value=unattributed,
        funds_without_look_through=missing,
    )


def with_buy(portfolio: Portfolio, buy: Holding, from_cash: bool = False) -> Portfolio:
    """The portfolio after buying `buy.value` of `buy.symbol` at today's prices.

    Paid with new money unless `from_cash`, in which case the portfolio's cash pays.
    """
    if buy.value <= 0 or not math.isfinite(buy.value):
        raise ValueError("buy amount must be positive")
    if from_cash and buy.value > portfolio.cash + _EPS:
        raise ValueError("not enough cash for the buy")
    holdings = list(portfolio.holdings)
    for i, h in enumerate(holdings):
        if h.symbol == buy.symbol:
            if h.kind != buy.kind or (buy.sector is not None and buy.sector != h.sector):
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
    """Block a buy that leaves an exposure above its cap with a larger share than before.

    This is "never buy more of what is above its cap", measured through funds: a buy
    is judged by what it does to every capped share, not only to the symbol bought.
    """
    before = {(e.kind, e.name): e.share for e in assess(portfolio, policy).exposures}
    after = assess(with_buy(portfolio, buy, from_cash), policy)
    reasons = []
    for e in after.exposures:
        prior = before.get((e.kind, e.name), 0.0)
        if e.status == "breach" and e.share > prior + _EPS:
            reasons.append(
                f"{e.kind} {e.name}: {prior:.2%} -> {e.share:.2%}, above its {e.cap:.2%} cap"
            )
    return BuyCheck(allowed=not reasons, reasons=tuple(reasons))


def format_report(report: CapReport, monthly_contribution: float | None = None) -> str:
    """Markdown summary: breaches and warnings first, then remedies and data gaps."""
    lines = [f"Portfolio total: {report.total:,.2f}", ""]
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
        lines += ["", "Ways back under the cap (information only, nothing is ordered):", ""]
        for r in report.remedies:
            text = f"- {r.kind} {r.name}: {r.excess:,.2f} over the cap. "
            text += f"New cash elsewhere needed: {r.new_cash_needed:,.2f}"
            if monthly_contribution:
                months = r.months_at(monthly_contribution)
                text += f" (about {months} months at {monthly_contribution:,.2f} a month)"
            text += f". Or trim {r.trim_to_cap:,.2f} of the direct holding"
            if not r.trim_reaches_cap:
                text += ", which is not enough on its own: the rest is held through funds"
            lines.append(text + ".")
    if report.funds_without_look_through:
        names = ", ".join(report.funds_without_look_through)
        lines += ["", f"No look-through data for: {names}. Company exposures are understated."]
    if report.unattributed_sector_value > _SUM_TOL:
        share = report.unattributed_sector_value / report.total
        lines += ["", f"Value with no sector assigned: {share:.2%} of the portfolio."]
    return "\n".join(lines) + "\n"


def _holding(d: Mapping[str, object]) -> Holding:
    sector = d.get("sector")
    kind = str(d["kind"])
    if kind not in ("company", "fund", "other"):
        raise ValueError(f"{d.get('symbol')}: unknown kind {kind!r}")
    return Holding(
        symbol=str(d["symbol"]),
        value=float(str(d["value"])),
        kind=kind,  # type: ignore[arg-type]
        sector=None if sector is None else str(sector),
    )


def _weights(d: object) -> dict[str, float]:
    if not isinstance(d, Mapping):
        return {}
    return {str(k): float(str(v)) for k, v in d.items()}


def portfolio_from_dict(d: Mapping[str, object]) -> Portfolio:
    """Build a Portfolio from parsed JSON (see the docs for the file format)."""
    raw_holdings = d.get("holdings", [])
    raw_lt = d.get("look_through", {})
    if not isinstance(raw_holdings, list) or not isinstance(raw_lt, Mapping):
        raise ValueError("holdings must be a list and look_through an object")
    lt = {
        str(k): LookThrough(_weights(v.get("companies")), _weights(v.get("sectors")))
        for k, v in raw_lt.items()
        if isinstance(v, Mapping)
    }
    portfolio = Portfolio(
        holdings=tuple(_holding(h) for h in raw_holdings),
        cash=float(str(d.get("cash", 0.0))),
        look_through=lt,
    )
    validate(portfolio)
    return portfolio


def policy_from_dict(d: Mapping[str, object]) -> CapPolicy:
    max_fund = d.get("max_fund")
    return CapPolicy(
        max_company=float(str(d["max_company"])),
        max_sector=float(str(d["max_sector"])),
        max_fund=None if max_fund is None else float(str(max_fund)),
        overrides=_weights(d.get("overrides")),
        sector_overrides=_weights(d.get("sector_overrides")),
        warn_at=float(str(d.get("warn_at", 0.9))),
    )
