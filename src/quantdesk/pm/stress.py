"""Stress test: what the portfolio would lose in past crashes, or if one name fell hard.

Two questions, both answered from today's holdings:

* **A past crash again.** Every position takes the move its sector made in that crash
  (`crash_moves.json`, measured from public data; see `data/crash_moves.py`). A fund
  takes the moves of the sectors it holds *today*, so a fund that is now a third
  technology is hit as such, not as the index of 2008 was.
* **One name alone.** A company, or a coin or other single position, falls by a set
  amount and nothing else moves. What the funds hold of the company falls with it.

Which move a position takes, in this order:

1. the move set for that symbol in the settings;
2. its sector's move. A fund uses its look-through; the part of a fund with no sector,
   a fund with no look-through and a company with no sector take the whole market's move;
3. none: a coin in 2008, a commodity. The portfolio's loss is then a range, from that
   position unchanged to all of it lost, and the report names it.

The loss is shown in euros with exchange rates unchanged. For positions the settings
list as dollar assets, a second figure adds what the dollar did in that crash. It rose
in 2008 and 2022, which softened both for a euro investor, but nothing says it must.

A sector's move is an average over many companies. A single company can do far worse, so
the crash figures understate the risk of a portfolio with few names; the second table is
there for that. This is arithmetic on past moves, not a forecast, and it reports only.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from importlib import resources
from typing import Any

from quantdesk.pm.concentration import (
    SECTORS,
    Holding,
    LookThrough,
    Portfolio,
    _raw_exposures,
    canonical_sector,
    normalise_key,
    prepare,
)

DEFAULT_FALLS = (0.3, 0.5, 0.75)
FUND_ONLY_MIN = 0.03  # a company held only through funds is listed from this share up
NO_SECTOR_NOTE = 0.01  # a fund's part without a sector is worth a note above this
WEAKER_DOLLAR = 0.1
_EPS = 1e-9


@dataclass(frozen=True)
class Scenario:
    id: str
    name: str
    start: str
    end: str
    market: float
    sectors: Mapping[str, float]
    dollar: float  # value of one dollar in euros at the end, over that at the start


@dataclass(frozen=True)
class Settings:
    """`moves[scenario id]` maps a symbol or a sector name to a move that replaces the
    measured one. `usd` names the positions whose value depends on the dollar."""

    usd: frozenset[str] = frozenset()
    falls: tuple[float, ...] = DEFAULT_FALLS
    moves: Mapping[str, Mapping[str, float]] = field(default_factory=dict)


@dataclass(frozen=True)
class Hit:
    symbol: str
    value: float
    move: float | None  # None: no figure for any of it
    loss: float  # of the counted part, negative for a gain
    loss_with_dollar: float
    uncounted: float  # value with no figure in this crash
    crypto: bool = False


@dataclass(frozen=True)
class CrashResult:
    scenario: Scenario
    hits: tuple[Hit, ...]
    total: float

    @property
    def loss(self) -> float:
        return sum(h.loss for h in self.hits)

    @property
    def loss_with_dollar(self) -> float:
        return sum(h.loss_with_dollar for h in self.hits)

    @property
    def uncounted(self) -> float:
        return sum(h.uncounted for h in self.hits)


@dataclass(frozen=True)
class NameResult:
    """One name falling alone. `unseen` is the most the funds may hold of a company
    beyond `value` without listing it."""

    symbol: str
    value: float
    unseen: float
    direct: bool  # False: held only through funds
    losses: tuple[float, ...]  # one per fall in the settings


@dataclass(frozen=True)
class StressReport:
    total: float
    crashes: tuple[CrashResult, ...]
    names: tuple[NameResult, ...]
    settings: Settings
    notes: tuple[str, ...]
    dollar_value: float  # today's value of the positions listed as dollar assets


def load_scenarios() -> tuple[Scenario, ...]:
    """The measured crashes shipped with the package."""
    text = resources.files("quantdesk.pm").joinpath("crash_moves.json").read_text("utf-8")
    return tuple(
        Scenario(
            id=key,
            name=d["name"],
            start=d["start"],
            end=d["end"],
            market=d["market"],
            sectors=d["sectors"],
            dollar=d["usd_per_eur"][0] / d["usd_per_eur"][1],
        )
        for key, d in json.loads(text).items()
    )


def _sector_move(sector: str | None, s: Scenario, own: Mapping[str, float]) -> float | None:
    if sector is None or sector == "Other":
        return own.get("Other", s.market) if sector else s.market
    return own.get(sector, s.sectors.get(sector))


def _hit(
    h: Holding,
    lt: LookThrough | None,
    s: Scenario,
    own: Mapping[str, float],
    usd: bool,
    company: str,
) -> Hit:
    """One position in one crash. `own` holds the settings' moves for this crash and
    `company` the key both share classes of a company go by."""
    set_move = own.get(h.symbol, own.get(company))
    if set_move is not None:
        parts: list[tuple[float, float | None]] = [(1.0, set_move)]
    elif h.kind == "fund" and lt is not None:
        parts = [(w, _sector_move(name, s, own)) for name, w in lt.sectors.items()]
        parts.append((max(0.0, 1.0 - sum(lt.sectors.values())), s.market))
    elif h.kind == "other" and h.sector is None:
        parts = [(1.0, None)]
    else:
        parts = [(1.0, _sector_move(h.sector, s, own))]
    counted = sum(w for w, m in parts if m is not None)
    after = sum(w * (1.0 + m) for w, m in parts if m is not None)
    return Hit(
        symbol=h.symbol,
        value=h.value,
        move=after / counted - 1.0 if counted > _EPS else None,
        loss=h.value * (counted - after),
        loss_with_dollar=h.value * (counted - after * (s.dollar if usd else 1.0)),
        uncounted=h.value * sum(w for w, m in parts if m is None),
        crypto=h.sector == "Crypto",
    )


def _names(pf: Portfolio, falls: Sequence[float]) -> tuple[NameResult, ...]:
    company, direct, _, _, _ = _raw_exposures(pf)
    out = []
    for name, value in company.items():
        if name not in direct and value < FUND_ONLY_MIN * pf.total:
            continue
        unseen = sum(
            h.value * (lt.unlisted_max or 0.0)
            for h in pf.holdings
            if h.kind == "fund"
            and (lt := pf.look_through.get(h.symbol)) is not None
            and name not in lt.companies
        )
        out.append((name, value, unseen, name in direct))
    out += [(h.symbol, h.value, 0.0, True) for h in pf.holdings if h.kind == "other"]
    out.sort(key=lambda x: (-x[1], x[0]))
    return tuple(
        NameResult(n, v, u, d, tuple(f * v for f in falls)) for n, v, u, d in out if v > _EPS
    )


def stress(
    portfolio: Portfolio,
    settings: Settings | None = None,
    scenarios: Sequence[Scenario] | None = None,
) -> StressReport:
    settings = Settings() if settings is None else settings
    scenarios = load_scenarios() if scenarios is None else scenarios
    pf, notes = prepare(portfolio)

    def company(key: str) -> str:
        return pf.aliases.get(key, key)

    held = {h.symbol for h in pf.holdings} | {company(h.symbol) for h in pf.holdings}
    usd = settings.usd | {company(k) for k in settings.usd}
    held |= {k for k in pf.aliases if company(k) in held}  # the other share class
    # A move set for one share class counts for the company, so for the other class too.
    moves = {
        sid: {**{company(k): m for k, m in own.items()}, **own}
        for sid, own in settings.moves.items()
    }
    unknown = sorted(set(settings.moves) - {s.id for s in scenarios})
    if unknown:
        known = ", ".join(s.id for s in scenarios)
        raise ValueError(f"moves: no crash called {', '.join(unknown)}; there are: {known}")
    for key in sorted(settings.usd - held):
        notes.append(f"{key} is listed as a dollar asset but is not held.")
    for sid, own in settings.moves.items():
        for key, m in own.items():
            if key in held or key in SECTORS:
                notes.append(
                    f"{sid}: {key} {m:+.1%} is from your settings, not measured here."
                    + (" It is a gain, not a fall." if m > 0 else "")
                )
            else:
                notes.append(f"{sid}: a move is set for {key}, which is not held.")
    for h in pf.holdings:
        if h.kind == "fund" and h.symbol not in pf.look_through:
            notes.append(f"{h.symbol}: no look-through data, so it takes the whole market's move.")
        elif h.kind == "fund":
            gap = 1.0 - sum(pf.look_through[h.symbol].sectors.values())
            if gap > NO_SECTOR_NOTE:
                notes.append(
                    f"{h.symbol}: {gap:.0%} of the fund has no sector in its look-through, so "
                    "that part takes the whole market's move."
                )
        elif h.kind == "company" and h.sector is None:
            notes.append(f"{h.symbol}: no sector, so it takes the whole market's move.")
    crashes = tuple(
        CrashResult(
            s,
            tuple(
                _hit(
                    h,
                    pf.look_through.get(h.symbol),
                    s,
                    moves.get(s.id, {}),
                    h.symbol in usd or company(h.symbol) in usd,
                    company(h.symbol),
                )
                for h in pf.holdings
                if h.value > _EPS
            ),
            pf.total,
        )
        for s in scenarios
    )
    dollars = sum(h.value for h in pf.holdings if h.symbol in usd or company(h.symbol) in usd)
    return StressReport(
        pf.total, crashes, _names(pf, settings.falls), settings, tuple(notes), dollars
    )


def _change(loss: float, total: float) -> str:
    """A loss as the portfolio's change: 1,000 lost of 4,000 is -25.0%."""
    return f"{-loss / total + 0.0:+.1%}"


def _range(loss: float, uncounted: float, total: float) -> tuple[str, str]:
    """The change in percent and in EUR. With a part left out, a range: from that part
    unchanged to all of it lost."""
    pct, eur = _change(loss, total), f"{-loss + 0.0:+,.0f}"
    if uncounted <= _EPS:
        return pct, eur
    worst = loss + uncounted
    return f"{pct} to {_change(worst, total)} *", f"{eur} to {-worst + 0.0:+,.0f}"


def format_stress(r: StressReport, labels: Mapping[str, str] | None = None) -> str:
    """The report as Markdown. `labels` gives a readable name per symbol."""
    names = labels or {}
    lines = [f"Portfolio total: {r.total:,.2f}", "", "## If a past crash happened again", ""]
    with_dollar = r.dollar_value > _EPS
    head = ["Crash", "US market", "Your portfolio", "In EUR", "Largest part of the loss"]
    if with_dollar:
        head.append("With the dollar's move too")
    lines += ["| " + " | ".join(head) + " |", "| " + " | ".join("---" for _ in head) + " |"]
    for c in r.crashes:
        s = c.scenario
        pct, eur = _range(c.loss, c.uncounted, r.total)
        worst = max(c.hits, key=lambda h: h.loss, default=None)
        part = "none"
        if worst is not None and worst.loss > _EPS:
            part = f"{names.get(worst.symbol, worst.symbol)}, {worst.loss:,.0f}"
        row = [
            f"{s.id}: {s.name}, {s.start} to {s.end}",
            f"{s.market:+.1%}",
            pct,
            eur,
            part,
        ]
        if with_dollar:
            pct, eur = _range(c.loss_with_dollar, c.uncounted, r.total)
            row.append(f"{pct.removesuffix(' *')} ({eur})")
        lines.append("| " + " | ".join(row) + " |")
    for c in r.crashes:
        if c.uncounted > _EPS:
            missing = [names.get(h.symbol, h.symbol) for h in c.hits if h.uncounted > _EPS]
            lines += [
                "",
                f"\\* {c.scenario.id} has no figure for {c.uncounted / r.total:.1%} of the "
                f"portfolio ({', '.join(missing)}). The range runs from that part unchanged to "
                "all of it lost.",
            ]
    if with_dollar:
        loss = WEAKER_DOLLAR * r.dollar_value
        lines += [
            "",
            f"On its own, a dollar {WEAKER_DOLLAR:.0%} weaker against the euro would mean "
            f"{_change(loss, r.total)} ({-loss:+,.0f}). It can come on top of a crash.",
        ]
    ids = [c.scenario.id for c in r.crashes]
    lines += ["", "What each position does in them:", ""]
    lines += [f"| Position | Weight | {' | '.join(ids)} |", "| --- " * (len(ids) + 2) + "|"]
    for row_hits in zip(*(c.hits for c in r.crashes), strict=True):
        h = row_hits[0]
        moves = ["no figure" if x.move is None else f"{x.move:+.1%}" for x in row_hits]
        label = names.get(h.symbol, h.symbol)
        lines.append(f"| {label} | {h.value / r.total:.1%} | {' | '.join(moves)} |")
    if r.names:
        falls = [f"falls {f:.0%}" for f in r.settings.falls]
        lines += ["", "## If one name alone fell", ""]
        lines += [f"| Name | Weight | {' | '.join(falls)} |"]
        lines += ["| --- " * (len(falls) + 2) + "|"]
        for n in r.names:
            cells = [f"{_change(x, r.total)} ({-x:+,.0f})" for x in n.losses]
            label = names.get(n.symbol, n.symbol) + ("" if n.direct else " (through funds only)")
            lines.append(f"| {label} | {n.value / r.total:.1%} | {' | '.join(cells)} |")
        lines += [
            "",
            "Weights count what the funds list of the name. A company held only through funds "
            f"is shown from {FUND_ONLY_MIN:.0%} of the portfolio.",
        ]
        for n in r.names:
            if n.unseen > _EPS:
                lines.append(
                    f"The funds may hold up to {n.unseen / r.total:.1%} more of "
                    f"{names.get(n.symbol, n.symbol)} without listing it."
                )
    lines += [
        "",
        "How to read it:",
        "- Sector falls are approximate. For 2000 and 2008 most are milder than the published "
        "S&P figures: consumer discretionary by 13 to 15 points, financials by 7 to 12. "
        "Communication services are about 13 points too mild for 2022.",
        "- They are averages: a single company can fall much further than its sector.",
        "- Before tax and selling costs, dividends included, nothing bought or sold on the way.",
    ]
    if any(h.crypto for c in r.crashes for h in c.hits):
        lines.append(
            "- Bitcoin's move stands in for every coin. Smaller coins usually fall further."
        )
    if r.notes:
        lines += ["", "Notes:"] + [f"- {n}" for n in r.notes]
    return "\n".join(lines) + "\n"


# --- JSON settings -------------------------------------------------------------------


def _move(v: object, what: str) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise ValueError(f"{what} must be a number")
    if not (math.isfinite(v) and v >= -1):
        raise ValueError(f"{what} must be -1 (all of it lost) or more; -0.4 is a 40% fall")
    return float(v)


def _key(text: str) -> str:
    try:
        return canonical_sector(text)
    except ValueError:
        return normalise_key(text)


def _moves(own: Mapping[str, object], sid: str) -> dict[str, float]:
    out: dict[str, float] = {}
    for k, v in own.items():
        key = _key(k)
        if key in out:
            raise ValueError(f"moves {sid}: {key} is given twice")
        out[key] = _move(v, f"moves {sid} {k}")
        if out[key] > 1:
            raise ValueError(f"moves {sid} {k} is a gain above 100%; -0.4 is a 40% fall")
    return out


def settings_from_dict(d: Any) -> Settings:
    """Read the settings file: `usd`, `falls` and `moves`, all optional."""
    if not isinstance(d, dict):
        raise ValueError("the stress settings must be a JSON object")
    unknown = sorted(set(d) - {"usd", "falls", "moves"})
    if unknown:
        raise ValueError(f"stress settings: unknown key(s) {', '.join(unknown)}")
    usd, falls, moves = d.get("usd", []), d.get("falls", list(DEFAULT_FALLS)), d.get("moves", {})
    if not isinstance(usd, list) or not all(isinstance(x, str) for x in usd):
        raise ValueError("usd must be a list of symbols")
    if not isinstance(falls, list) or not falls:
        raise ValueError("falls must be a list such as [0.3, 0.5]")
    for f in falls:
        if not 0 < _move(f, "falls") <= 1:
            raise ValueError("falls must be between 0 and 1; 0.5 is a 50% fall")
    if not isinstance(moves, dict) or not all(isinstance(v, dict) for v in moves.values()):
        raise ValueError("moves must map a crash to an object of symbol or sector: move")
    return Settings(
        usd=frozenset(normalise_key(x) for x in usd),
        falls=tuple(float(f) for f in falls),
        moves={str(sid): _moves(own, str(sid)) for sid, own in moves.items()},
    )
