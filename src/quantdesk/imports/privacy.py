"""Last check before an imported holdings file is written: nothing personal in it.

The importers build their output from an allowlist of fields, so a name or address
should never reach it. This module checks that anyway, on the finished file, and
refuses it if any text value

* contains a token from the statement's address block (the holder's name, street,
  postcode, town, depot number), matched as a whole word, case-insensitively;
* looks like an IBAN, an e-mail address, a street address (``…straße 12``,
  ``…weg 3``), a postcode followed by a town, or an account number (six or more digits
  in a row) — except a valid ISIN, which is checked as one.

Numbers in the file are amounts built from parsed numeric fields, so only text values
(keys and strings) are scanned. An error names the place in the file and the rule,
never the matching text, so it can be pasted into a chat or an issue safely.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from typing import Any

from quantdesk.pm.concentration import isin_check_digit_ok


class PrivacyError(ValueError):
    """The output contains something that looks personal; nothing was written."""


_ISIN = re.compile(r"^[A-Z]{2}[A-Z0-9]{9}[0-9]$")
_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("an IBAN", re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]){11,30}\b")),
    ("an e-mail address", re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")),
    (
        "a street address",
        re.compile(
            r"(stra(?:ß|ss)e|str\.|weg|gasse|allee|platz|ring|damm|ufer|chaussee)"
            r"\s*\d+\s*[a-z]?\b",
            re.IGNORECASE,
        ),
    ),
    ("a postcode and town", re.compile(r"\b(?:D[- ]?)?\d{5}\s+[A-ZÄÖÜ][a-zäöüß]+")),
    ("an account or depot number", re.compile(r"\d{6,}")),
)


def _texts(obj: Any, where: str = "$") -> Iterator[tuple[str, str]]:
    if isinstance(obj, str):
        yield where, obj
    elif isinstance(obj, dict):
        for k, v in obj.items():
            yield f"{where} key", str(k)
            yield from _texts(v, f"{where}.{k}")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from _texts(v, f"{where}[{i}]")


def check_output(obj: Any, personal_tokens: Iterable[str]) -> None:
    """Raise PrivacyError if any text in `obj` looks personal (see the module doc)."""
    tokens = [t for t in personal_tokens if t]
    token_res = [re.compile(rf"(?<![^\W_]){re.escape(t)}(?![^\W_])", re.IGNORECASE) for t in tokens]
    for where, text in _texts(obj):
        if _ISIN.match(text) and isin_check_digit_ok(text):
            continue
        if any(r.search(text) for r in token_res):
            raise PrivacyError(
                f"{where}: contains a word or number from the statement's address block "
                "(the holder's name, address or depot number). Nothing was written."
            )
        for label, rule in _RULES:
            if rule.search(text):
                raise PrivacyError(f"{where}: looks like {label}. Nothing was written.")
