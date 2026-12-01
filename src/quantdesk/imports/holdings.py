"""Merge a parsed statement into the holdings file the concentration check reads.

The holdings file (see ``docs/concentration.md``) carries what a statement does not:
whether a line is a company or a fund, its sector, and each fund's look-through. So
the import updates an existing file rather than replacing it:

* a position already in the file gets the statement's value, quantity and price;
  its kind, sector, name and look-through are kept;
* a crypto position (Trade Republic's XF000 pseudo-ISINs) that is new is added as
  ``kind: other`` in the ``Crypto`` sector;
* any other new position stops the import: whether it is a company or a fund, and
  its sector, are for a person to fill in, not for the importer to guess;
* a holding in the file that is not on the statement (another broker, a Trader
  position) is kept as it is and listed, so a sold position does not go unnoticed;
* cash is set only when given; otherwise the file's cash is kept and that is said.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from quantdesk.imports.trade_republic import Position, Statement


class UnknownHoldingsError(ValueError):
    """The statement holds securities the holdings file does not classify yet."""

    def __init__(self, positions: list[Position]) -> None:
        self.positions = positions
        super().__init__(f"{len(positions)} position(s) are not in the holdings file yet")

    def snippet(self) -> str:
        """JSON lines to paste into the file's holdings, with kind and sector to fill in."""
        lines = []
        for p in self.positions:
            name = p.name.replace("\\", "").replace('"', "'")
            lines.append(
                f'    {{"symbol": "{p.isin}", "name": "{name}", '
                '"kind": "FILL IN: company or fund", "sector": "FILL IN", "value": 0},'
            )
        return "\n".join(lines)


@dataclass(frozen=True)
class MergeResult:
    portfolio: dict[str, Any]
    updated: int
    added_crypto: int
    not_on_statement: tuple[str, ...]  # symbols kept unchanged
    cash_kept: bool


def _key(symbol: object) -> str:
    return str(symbol).strip().upper()


def _num(d: Decimal) -> float | int:
    f = float(d)
    return int(f) if f.is_integer() else f


def merge(statement: Statement, base: dict[str, Any], cash: Decimal | None) -> MergeResult:
    """Return a new holdings dict with the statement's values; `base` is not changed."""
    currency = base.get("base_currency", "EUR")
    if currency != "EUR":
        raise ValueError(f"the holdings file is in {currency}; the statement is in EUR")
    out = copy.deepcopy(base)
    holdings: list[dict[str, Any]] = out.setdefault("holdings", [])
    index = {_key(h.get("symbol")): h for h in holdings if isinstance(h, dict)}

    unknown = [p for p in statement.positions if p.isin not in index and not p.is_crypto]
    if unknown:
        raise UnknownHoldingsError(unknown)

    updated = added = 0
    on_statement = set()
    for p in statement.positions:
        on_statement.add(p.isin)
        h = index.get(p.isin)
        if h is None:
            h = {"symbol": p.isin, "name": p.name, "kind": "other", "sector": "Crypto"}
            holdings.append(h)
            index[p.isin] = h
            added += 1
        else:
            updated += 1
            h.setdefault("name", p.name)
        h["value"] = _num(p.value)
        h["quantity"] = _num(p.quantity)
        h["price"] = _num(p.price)
        if p.price_currency != "EUR":
            h["price_currency"] = p.price_currency
        else:
            h.pop("price_currency", None)

    out["as_of"] = statement.as_of.isoformat()
    out["base_currency"] = "EUR"
    if cash is not None:
        if cash < 0:
            raise ValueError("cash must not be negative")
        out["cash"] = _num(cash)
    kept = tuple(sorted(k for k in index if k not in on_statement))
    return MergeResult(out, updated, added, kept, cash is None)
