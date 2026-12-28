"""Fund look-through from an issuer's published fact sheet.

The concentration check (`quantdesk.pm.concentration`) looks through funds: what a fund
holds of a company, and its sector split, count towards that company's and sector's
caps. This module turns a fund's fact sheet into that breakdown.

A fact sheet is the issuer's own monthly summary. It gives the largest holdings and the
full sector split, both rounded to 0.1%, with the date they are "as at". That is enough
for the caps: a broad fund's smaller holdings are each far below a single-company cap,
and the sector split covers the whole fund. What it misses is a company that the
portfolio also holds directly but that is not among the fund's top holdings. Its weight
in the fund is unknown but at most the smallest listed weight, which is stored with the
breakdown (`unlisted_max`); the cap report prints the resulting upper bound for every
such company and its status at that bound.

Nothing here is specific to one issuer. Each fund's entry in a funds file says where
its fact sheet is, which text marks the holdings and sector tables (`Layout`), and
which identifier each listed holding name maps to. Supporting a new issuer means adding
a fund entry, not code. Text extraction from PDF needs the optional `pypdf` package
(`uv sync --extra factsheets`).

The parser stops rather than guess: an unknown holding name, an unknown sector, a line
listed twice with two weights, a negative line, weights that do not add up, or a missing
date all raise `FactSheetError` naming what to fix. A line repeated with the same weight
(some extractions print a chart legend and its table) is read once.
"""

from __future__ import annotations

import io
import math
import re
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from quantdesk.pm.concentration import canonical_sector, normalise_key

# One line of a fact-sheet table: a label, then a percentage with or without the sign.
_LINE = re.compile(r"^(?P<name>.*?\S)\s+(?P<w>-?\d{1,3}(?:[.,]\d+)?)\s*%?$")
_DATE_FORMATS = ("%d %B %Y", "%d %b %Y", "%Y-%m-%d", "%d/%m/%Y", "%d.%m.%Y", "%B %d, %Y")
# Fact sheets round each line to 0.1 percentage points.
LINE_ROUNDING = 0.0005
MAX_DOWNLOAD_BYTES = 20_000_000


class FactSheetError(ValueError):
    """The fact sheet does not read the way its layout says it should."""


@dataclass(frozen=True)
class Layout:
    """Where the tables are in a fact sheet's text.

    Each table is the lines after the first line containing its `*_start` marker, up to
    the first line containing its `*_end` marker. `as_of` is a regular expression whose
    first group is the date the holdings are "as at"; it is searched from the holdings
    table onwards, since fact sheets carry several dates (performance, turnover).
    `holdings_total`, if given, finds the issuer's stated total of the listed holdings,
    which is compared with the sum of the lines as a check on the parse. `sector_names`
    maps the issuer's sector labels to the GICS names the caps use, for issuers that do
    not use GICS labels.
    """

    holdings_start: str
    holdings_end: str
    sectors_start: str
    sectors_end: str
    as_of: str
    holdings_total: str | None = None
    sector_names: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Breakdown:
    """A fund's look-through as fractions of the fund: holdings by identifier, sectors
    by GICS name. `source` is where it came from and `as_of` the issuer's date."""

    as_of: date
    source: str
    companies: Mapping[str, float]
    sectors: Mapping[str, float]
    unlisted_max: float

    def to_dict(self) -> dict[str, Any]:
        """The portfolio file's look-through entry for this fund."""
        return {
            "source": self.source,
            "as_of": self.as_of.isoformat(),
            "companies": {k: round(v, 6) for k, v in self.companies.items()},
            "sectors": {k: round(v, 6) for k, v in self.sectors.items()},
            "unlisted_max": round(self.unlisted_max, 6),
        }


def _table(lines: list[str], start: str, end: str, what: str) -> tuple[int, list[str]]:
    i = next((n for n, line in enumerate(lines) if start in line), None)
    if i is None:
        raise FactSheetError(f"{what}: start marker {start!r} not found")
    j = next((n for n in range(i + 1, len(lines)) if end in lines[n]), None)
    if j is None:
        raise FactSheetError(f"{what}: end marker {end!r} not found after the start")
    return i, lines[i + 1 : j]


def _rows(lines: list[str], what: str) -> list[tuple[str, float]]:
    """Label and weight per line. A label repeated with the same weight is one line
    (a chart legend printed beside its table); with another weight it is an error."""
    rows: dict[str, float] = {}
    for line in lines:
        m = _LINE.match(line.strip())
        if m is None:
            if line.strip():
                raise FactSheetError(f"{what}: cannot read line {line.strip()!r}")
            continue
        name, w = m["name"].strip(), float(m["w"].replace(",", ".")) / 100
        if w <= 0:
            raise FactSheetError(f"{what}: {name!r} has weight {w:.2%}")
        if name in rows and not math.isclose(rows[name], w, abs_tol=1e-12):
            raise FactSheetError(f"{what}: {name!r} is listed twice with different weights")
        rows[name] = w
    if not rows:
        raise FactSheetError(f"{what}: the table is empty")
    return list(rows.items())


def _parse_date(text: str) -> date:
    text = " ".join(text.split()).rstrip(".")
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    raise FactSheetError(f"cannot read the date {text!r}")


def _sum_tolerance(n_lines: int) -> float:
    # Each line can be off by half its rounding step, plus the stated total's own.
    return LINE_ROUNDING * (n_lines + 1) + 1e-9


def parse(text: str, layout: Layout, names: Mapping[str, str], source: str) -> Breakdown:
    """Read the holdings, sectors and date from a fact sheet's text.

    `names` maps each holding name as printed to the identifier the portfolio uses for
    that company (an ISIN, so direct and fund holdings add up). Every listed holding
    must be in it: a name that is not is an error, not a skipped line.
    """
    lines = text.splitlines()
    start, holding_lines = _table(lines, layout.holdings_start, layout.holdings_end, "holdings")
    holdings = _rows(holding_lines, "holdings")

    unknown = [name for name, _ in holdings if name not in names]
    if unknown:
        raise FactSheetError("no identifier for holding(s): " + "; ".join(repr(n) for n in unknown))
    companies: dict[str, float] = {}
    for name, w in holdings:
        key = normalise_key(names[name])
        companies[key] = companies.get(key, 0.0) + w

    if layout.holdings_total is not None:
        m = re.search(layout.holdings_total, text)
        if m is None:
            raise FactSheetError("the stated holdings total was not found")
        stated = float(m.group(1).replace(",", ".")) / 100
        parsed = sum(w for _, w in holdings)
        if abs(parsed - stated) > _sum_tolerance(len(holdings)):
            raise FactSheetError(
                f"holdings add up to {parsed:.1%} but the fact sheet says {stated:.1%}; "
                "a line was probably missed or misread"
            )

    _, sector_lines = _table(lines, layout.sectors_start, layout.sectors_end, "sectors")
    sectors: dict[str, float] = {}
    for label, w in _rows(sector_lines, "sectors"):
        try:
            sector = canonical_sector(layout.sector_names.get(label, label))
        except ValueError as e:
            raise FactSheetError(f"sectors: {e}") from None
        # Two issuer labels can map to one GICS sector; they add up. Repeats of one
        # label were already folded into one line above.
        sectors[sector] = sectors.get(sector, 0.0) + w
    total = sum(sectors.values())
    if abs(total - 1) > _sum_tolerance(len(sectors)):
        raise FactSheetError(
            f"sectors add up to {total:.1%}, not 100%; a line was probably missed or misread"
        )

    m = re.compile(layout.as_of).search("\n".join(lines[start:]))
    if m is None:
        raise FactSheetError("the as-of date was not found after the holdings table")
    unlisted_max = min(w for _, w in holdings)
    return Breakdown(_parse_date(m.group(1)), source, companies, sectors, unlisted_max)


def pdf_text(data: bytes) -> str:
    """The text of every page of a PDF, in order. Needs the optional `pypdf` package."""
    try:
        from pypdf import PdfReader
    except ImportError:  # pragma: no cover - depends on the environment
        raise FactSheetError(
            "reading a PDF needs pypdf: run `uv sync --extra factsheets`"
        ) from None
    from pypdf.errors import PyPdfError

    try:
        reader = PdfReader(io.BytesIO(data))
        return "\n".join(page.extract_text() or "" for page in reader.pages)
    except PyPdfError as e:
        raise FactSheetError(f"not a readable PDF ({type(e).__name__})") from None


def download(url: str, timeout: float = 30.0) -> bytes:
    """Fetch a published document over HTTPS. No cookies, no credentials."""
    if not url.startswith("https://"):
        raise FactSheetError(f"only https:// sources are fetched, not {url!r}")
    req = urllib.request.Request(url, headers={"User-Agent": "quantdesk-factsheet/1"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        if not resp.geturl().startswith("https://"):
            raise FactSheetError(f"{url} redirected away from https")
        data: bytes = resp.read(MAX_DOWNLOAD_BYTES + 1)
    if len(data) > MAX_DOWNLOAD_BYTES:
        raise FactSheetError(f"{url} is larger than {MAX_DOWNLOAD_BYTES:,} bytes")
    return data


# --- funds file ----------------------------------------------------------------------

_FUND_KEYS = {"name", "url", "layout", "companies"}
_LAYOUT_KEYS = {
    "holdings_start",
    "holdings_end",
    "sectors_start",
    "sectors_end",
    "as_of",
    "holdings_total",
    "sector_names",
}


@dataclass(frozen=True)
class FundSource:
    """One fund's entry in the funds file: where its fact sheet is and how to read it."""

    fund: str
    url: str
    layout: Layout
    names: Mapping[str, str]
    label: str = ""


def _strings(d: object, what: str) -> dict[str, str]:
    if not isinstance(d, Mapping) or not all(isinstance(v, str) for v in d.values()):
        raise ValueError(f"{what} must be a JSON object of strings")
    return {str(k): v for k, v in d.items()}


def _keys(d: object, what: str, allowed: set[str]) -> Mapping[str, Any]:
    if not isinstance(d, Mapping):
        raise ValueError(f"{what} must be a JSON object")
    unknown = sorted(set(map(str, d)) - allowed)
    if unknown:
        raise ValueError(f"{what}: unknown key(s) {', '.join(unknown)}")
    return d


def funds_from_dict(d: object) -> list[FundSource]:
    """Parse a funds file: {fund identifier: {name, url, layout, companies}}."""
    if not isinstance(d, Mapping) or not d:
        raise ValueError("the funds file must be a non-empty JSON object keyed by fund")
    out = []
    for fund, raw in d.items():
        obj = _keys(raw, f"fund {fund}", _FUND_KEYS)
        missing = sorted({"url", "layout", "companies"} - set(obj))
        if missing:
            raise ValueError(f"fund {fund} is missing {', '.join(missing)}")
        lay = _keys(obj["layout"], f"fund {fund} layout", _LAYOUT_KEYS)
        required = ("holdings_start", "holdings_end", "sectors_start", "sectors_end", "as_of")
        absent = [k for k in required if not isinstance(lay.get(k), str) or not lay[k]]
        if absent:
            raise ValueError(f"fund {fund} layout is missing {', '.join(absent)}")
        total = lay.get("holdings_total")
        layout = Layout(
            **{k: str(lay[k]) for k in required},
            holdings_total=None if total is None else str(total),
            sector_names=_strings(lay.get("sector_names", {}), f"fund {fund} sector_names"),
        )
        for pattern in (layout.as_of, layout.holdings_total):
            if pattern is not None and re.compile(pattern).groups < 1:
                raise ValueError(f"fund {fund}: pattern {pattern!r} needs a capture group")
        out.append(
            FundSource(
                fund=normalise_key(str(fund)),
                url=str(obj["url"]),
                layout=layout,
                names=_strings(obj["companies"], f"fund {fund} companies"),
                label=str(obj.get("name", "")),
            )
        )
    return out
