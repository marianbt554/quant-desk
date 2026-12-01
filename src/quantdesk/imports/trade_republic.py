"""Read a Trade Republic depot statement (*Depotauszug*) into positions.

The parser knows exactly one layout: the German statement with the column header
``NOMINALE WERTPAPIERBEZEICHNUNG KURS PRO STÜCK [KAUFWERT IN EUR GEWINN / VERLUST]
KURSWERT IN EUR``, one block per position, and a closing line
``ANZAHL POSITIONEN: n SUMME KURSWERTE: x EUR``. A position block looks like this
(the numbers and names are invented)::

    12,5 Stk. Zorbex Widgets AG 40,10 EUR 450,00 51,25 EUR 501,25
    Inhaber-Aktien o.N. 28.11.2026 11,39%
    ISIN: DE000ZRBX006

Anything it does not recognise is an error, never a guess. Three checks make a silent
misread unlikely: every block must reach its ``ISIN:`` line within a few lines; for a
price quoted in EUR, quantity times price must equal the value up to the price's own
rounding; and the number of positions and the sum of their values must equal the
statement's own closing line, to the cent. A layout change that drops or splits a
position fails the last check.

What it keeps is an allowlist: per position the ISIN, the security's name, quantity,
price and market value, plus the statement date. The account holder's name, address
and depot number are read only to build a list of tokens the output must *not*
contain (see :mod:`quantdesk.imports.privacy`); they are never stored or printed.

:func:`probe` turns a statement into a shape-only sketch (every word becomes ``A`` or
``a``, every number ``9``, layout keywords stay) for diagnosing a layout change without
sharing the statement.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path

from quantdesk.pm.concentration import isin_check_digit_ok


class LayoutError(ValueError):
    """The statement does not match the one layout this parser knows."""


# Trade Republic lists crypto under pseudo-ISINs in the XF000 range (XF000BTC0017).
CRYPTO_PREFIX = "XF000"

_NUM = r"-?\d{1,3}(?:\.\d{3})+(?:,\d+)?|-?\d+(?:,\d+)?"
_ISIN = r"[A-Z]{2}[A-Z0-9]{9}[0-9]"

_TITLE = re.compile(r"^DEPOTAUSZUG$")
_AS_OF = re.compile(r"^zum (\d\d)\.(\d\d)\.(\d{4})$")
_COLUMNS = re.compile(
    r"^NOMINALE WERTPAPIERBEZEICHNUNG KURS PRO STÜCK"
    r"(?: KAUFWERT IN EUR GEWINN / VERLUST)? KURSWERT IN EUR$"
)
_START = re.compile(rf"^(?P<qty>{_NUM}) Stk\. (?P<rest>.+)$")
_START_REST = re.compile(
    rf"^(?P<name>.+?) (?P<price>{_NUM}) (?P<cur>[A-Z]{{3}})"
    rf"(?: (?P<cost>{_NUM}) (?P<pnl>{_NUM}))? EUR (?P<value>{_NUM})$"
)
_DATE_LINE = re.compile(rf"^(?:(?P<name>.*?) )?\d\d\.\d\d\.\d{{4}}(?: (?:{_NUM}) ?%)?$")
_ISIN_LINE = re.compile(rf"^ISIN: (?P<isin>{_ISIN})$")
_SUMMARY = re.compile(rf"^ANZAHL POSITIONEN: (?P<n>\d+) SUMME KURSWERTE: (?P<sum>{_NUM}) EUR$")
# Name lines a block may have between its first line and its ISIN line.
_MAX_BLOCK_LINES = 8

# Words of the statement's own layout. `probe` keeps them; the privacy check never
# treats them as personal even though they sit in the address block.
LAYOUT_WORDS = frozenset(
    {
        "TRADE",
        "REPUBLIC",
        "BANK",
        "GMBH",
        "KASTANIENALLEE",
        "BERLIN",
        "SEITE",
        "von",
        "DATUM",
        "DEPOT",
        "DEPOTAUSZUG",
        "zum",
        "POSITIONEN",
        "Aufstellung",
        "über",
        "die",
        "Wertpapiere",
        "in",
        "Deinem",
        "NOMINALE",
        "WERTPAPIERBEZEICHNUNG",
        "KURS",
        "PRO",
        "STÜCK",
        "KAUFWERT",
        "IN",
        "EUR",
        "GEWINN",
        "VERLUST",
        "KURSWERT",
        "Stk",
        "ISIN",
        "ANZAHL",
        "SUMME",
        "KURSWERTE",
        "Wertpapierrechnung",
        "Lagerland",
    }
)


# The probe keeps only column and label words, not the bank's address.
_PROBE_KEEP = LAYOUT_WORDS - {"TRADE", "REPUBLIC", "BANK", "GMBH", "KASTANIENALLEE", "BERLIN"}


@dataclass(frozen=True)
class Position:
    isin: str
    name: str
    quantity: Decimal
    price: Decimal
    price_currency: str
    value: Decimal  # market value in EUR

    @property
    def is_crypto(self) -> bool:
        return self.isin.startswith(CRYPTO_PREFIX)


@dataclass(frozen=True)
class Statement:
    as_of: date
    positions: tuple[Position, ...]
    total: Decimal
    # Words and numbers from the address block: what the output must not contain.
    # Kept out of repr so it never lands in a log or traceback by accident.
    personal_tokens: frozenset[str] = field(repr=False)


def de_number(text: str) -> Decimal:
    """Parse a German-formatted number: ``1.017,26`` is 1017.26."""
    return Decimal(text.replace(".", "").replace(",", "."))


def _clean(line: str) -> str:
    return " ".join(line.replace(" ", " ").split())


def _lines(page: str) -> list[str]:
    return [c for c in (_clean(x) for x in page.splitlines()) if c]


_TOKEN = re.compile(r"[^\W_]+", re.UNICODE)


def _personal_tokens(lines: Sequence[str]) -> set[str]:
    """Tokens of the address block that could identify the account holder."""
    out: set[str] = set()
    for line in lines:
        if line.upper().startswith("TRADE REPUBLIC BANK"):
            continue  # the bank's own address line
        for tok in _TOKEN.findall(line):
            if tok in LAYOUT_WORDS or tok.upper() in LAYOUT_WORDS:
                continue
            if tok.isdigit():
                if len(tok) >= 4 and not re.fullmatch(r"(19|20)\d\d", tok):
                    out.add(tok)  # postcode, depot number; not a year
            elif len(tok) >= 3:
                out.add(tok.casefold())
    return out


def parse_statement(pages: Sequence[str]) -> Statement:
    """Parse the text of each page of a depot statement. Raises LayoutError."""
    if not pages:
        raise LayoutError("the statement has no pages")
    first = _lines(pages[0])
    if not any(_TITLE.match(x) for x in first):
        raise LayoutError("page 1 has no DEPOTAUSZUG title line")
    as_of_m = next((m for x in first if (m := _AS_OF.match(x))), None)
    if as_of_m is None:
        raise LayoutError("page 1 has no 'zum DD.MM.YYYY' statement date")
    dd, mm, yyyy = (int(g) for g in as_of_m.groups())
    as_of = date(yyyy, mm, dd)

    positions: list[Position] = []
    personal: set[str] = set()
    summary: re.Match[str] | None = None
    for pno, page in enumerate(pages, start=1):
        lines = _lines(page)
        if summary is not None:
            continue  # notes and legal text after the closing line
        col = next((i for i, x in enumerate(lines) if _COLUMNS.match(x)), None)
        if col is None:
            raise LayoutError(f"page {pno}: no column header line before the summary")
        personal |= _personal_tokens(lines[:col])
        summary = _parse_body(lines[col + 1 :], pno, positions)
    if summary is None:
        raise LayoutError("no 'ANZAHL POSITIONEN ... SUMME KURSWERTE' line")

    n, total = int(summary["n"]), de_number(summary["sum"])
    if n != len(positions):
        raise LayoutError(f"the statement lists {n} positions, {len(positions)} were read")
    got = sum((p.value for p in positions), Decimal(0))
    if got != total:
        raise LayoutError(f"position values add up to {got}, the statement says {total}")
    seen: set[str] = set()
    for p in positions:
        if p.isin in seen:
            raise LayoutError(f"{p.isin} is listed twice")
        seen.add(p.isin)
    return Statement(as_of, tuple(positions), total, frozenset(personal))


def _parse_body(lines: Sequence[str], pno: int, out: list[Position]) -> re.Match[str] | None:
    i = 0
    while i < len(lines):
        line = lines[i]
        if m := _SUMMARY.match(line):
            return m
        start = _START.match(line)
        if start is None:
            if "ISIN" in line or re.search(r"\bStk\b", line):
                raise LayoutError(f"page {pno}: a position line in an unknown format")
            i += 1  # custody notes between positions (Wertpapierrechnung, Lagerland)
            continue
        rest = _START_REST.match(start["rest"])
        if rest is None:
            raise LayoutError(f"page {pno}: position {len(out) + 1}: unknown first line")
        names = [rest["name"]]
        j = i + 1
        isin: str | None = None
        while j < len(lines) and j <= i + _MAX_BLOCK_LINES:
            if im := _ISIN_LINE.match(lines[j]):
                isin = im["isin"]
                break
            if _START.match(lines[j]) or _SUMMARY.match(lines[j]):
                break
            dm = _DATE_LINE.match(lines[j])
            part = (dm["name"] or "") if dm else lines[j]
            if part:
                names.append(part)
            j += 1
        if isin is None:
            raise LayoutError(f"page {pno}: position {len(out) + 1}: no ISIN line")
        if not isin_check_digit_ok(isin):
            raise LayoutError(f"page {pno}: position {len(out) + 1}: ISIN check digit wrong")
        pos = Position(
            isin=isin,
            name=" ".join(names),
            quantity=de_number(start["qty"]),
            price=de_number(rest["price"]),
            price_currency=rest["cur"],
            value=de_number(rest["value"]),
        )
        _check_position(pos, pno, len(out) + 1)
        out.append(pos)
        i = j + 1
    return None


def _check_position(p: Position, pno: int, k: int) -> None:
    where = f"page {pno}: position {k}"
    if p.quantity <= 0:
        raise LayoutError(f"{where}: quantity is not positive")
    if p.value < 0:
        raise LayoutError(f"{where}: negative market value")
    if p.price_currency != "EUR":
        return  # converted at a rate the statement does not show; the sum check still holds
    exponent = p.price.as_tuple().exponent
    decimals = -exponent if isinstance(exponent, int) and exponent < 0 else 0
    # The price is rounded to its shown decimals, the value to the cent.
    tolerance = p.quantity * Decimal(5) / Decimal(10) ** (decimals + 1) + Decimal("0.005")
    if abs(p.quantity * p.price - p.value) > tolerance:
        raise LayoutError(f"{where}: quantity x price does not match the market value")


def extract_pages(pdf: Path) -> list[str]:
    """The text of each page, using pypdf (install with the `pdf` extra)."""
    try:
        from pypdf import PdfReader
    except ImportError as e:  # pragma: no cover - depends on the environment
        raise RuntimeError("reading PDFs needs pypdf: run with `uv run --extra pdf`") from e
    reader = PdfReader(str(pdf))
    return [page.extract_text() or "" for page in reader.pages]


def probe(pages: Sequence[str]) -> str:
    """A shape-only sketch of the statement, safe to share when the layout changes.

    Layout keywords stay; every other word becomes ``A`` or ``a`` (by the case of its
    first letter), every run of digits ``9``. Punctuation stays, so ``1.017,26`` shows
    as ``9.9,9``. Names, addresses, numbers and securities cannot be read back.
    """
    out: list[str] = []
    for pno, page in enumerate(pages, start=1):
        out.append(f"--- page {pno} ---")
        for line in _lines(page):
            out.append(_TOKEN.sub(_mask, line))
    return "\n".join(out) + "\n"


def _mask(m: re.Match[str]) -> str:
    tok = m.group(0)
    if tok in _PROBE_KEEP:
        return tok
    if tok.isdigit():
        return "9"
    return "A" if tok[0].isupper() else "a"
