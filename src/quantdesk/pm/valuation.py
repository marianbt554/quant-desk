"""Value a hand-kept holdings file from share counts and the latest prices, in EUR.

The person keeps one file: per position its identifier, kind, sector and **number of
shares**; plus cash. This module looks up the latest price of each position, converts
it to euros and fills in each holding's `value`, so the cap check and the reports work
from today's prices instead of a statement's.

Sources, both free and keyless:

* **Prices**: Yahoo Finance's public chart endpoint (`query1.finance.yahoo.com/v8`).
  It is unofficial and undocumented, so it can change or rate-limit without notice.
  Everything goes through the `PriceSource` protocol; another source (IBKR market
  data once that account exists) replaces it without touching the valuation code.
* **FX**: the European Central Bank's daily euro reference rates, published around
  16:00 CET on working days. Good enough for weights and caps; not a dealing rate.

Rules the code holds to:

* All or nothing. If any position cannot be priced, nothing is valued: a portfolio
  with a missing position has wrong weights for everything else, and a cap check on
  wrong weights is worse than none.
* A holding may give `value` instead of `shares` (a coin, a position with no quote);
  it is used as entered and the report marks it so.
* A position identified only by ISIN is looked up on Yahoo; the first listing found is
  used and named in the report. Pin a `ticker` to choose the listing yourself (for
  example an ETF's Xetra line in EUR rather than its London line in USD).
* A quote older than `max_age_days` is used but flagged, since markets close at
  weekends and on holidays, and a stale price is still better than none for a cap.
* `cost_basis` (total EUR paid for the position, fees included) is optional. It is not
  needed for valuation; the tax model will need it later, so it can be entered now.

Nothing here places, sizes or drafts an order.
"""

from __future__ import annotations

import copy
import json
import math
import re
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any, Protocol

BASE_CURRENCY = "EUR"
DEFAULT_MAX_AGE_DAYS = 5
_TIMEOUT = 20
# Yahoo answers 429 to many non-browser user agents but 200 to a plain "Mozilla/5.0"
# (reported in late 2026); the ECB does not care. No account or cookie is sent.
_USER_AGENT = "Mozilla/5.0"

# Some exchanges quote in a currency's minor unit (London in pence).
_MINOR_UNITS: dict[str, tuple[str, float]] = {
    "GBp": ("GBP", 100.0),
    "GBX": ("GBP", 100.0),
    "ZAc": ("ZAR", 100.0),
    "ILA": ("ILS", 100.0),
}


class PricingError(RuntimeError):
    """A price or rate could not be fetched or understood; nothing was valued."""


@dataclass(frozen=True)
class Quote:
    ticker: str
    price: float
    currency: str
    time: datetime  # time of the price, UTC
    source: str


class PriceSource(Protocol):
    def quote(self, ticker: str) -> Quote: ...

    def find(self, isin: str) -> list[str]:
        """Tickers listed under an ISIN, best match first."""
        ...


class FxSource(Protocol):
    def eur_rates(self) -> tuple[date, dict[str, float]]:
        """Reference date and units of each currency per 1 EUR."""
        ...


Fetch = Callable[[str], bytes]


def http_get(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
    with urllib.request.urlopen(req, timeout=_TIMEOUT) as resp:
        data: bytes = resp.read()
    return data


class YahooPrices:
    """Latest prices from Yahoo Finance's public chart endpoint. No key needed."""

    CHART = "https://query1.finance.yahoo.com/v8/finance/chart/{}?range=5d&interval=1d"
    SEARCH = "https://query2.finance.yahoo.com/v1/finance/search?q={}&quotesCount=10&newsCount=0"

    def __init__(self, fetch: Fetch = http_get) -> None:
        self._fetch = fetch

    def _json(self, url: str, what: str) -> Any:
        try:
            return json.loads(self._fetch(url))
        except (OSError, ValueError) as e:
            raise PricingError(f"{what}: {e}") from e

    def quote(self, ticker: str) -> Quote:
        url = self.CHART.format(urllib.parse.quote(ticker, safe=""))
        return parse_yahoo_chart(self._json(url, f"price for {ticker}"), ticker)

    def find(self, isin: str) -> list[str]:
        url = self.SEARCH.format(urllib.parse.quote(isin, safe=""))
        data = self._json(url, f"ticker lookup for {isin}")
        quotes = data.get("quotes") if isinstance(data, dict) else None
        if not isinstance(quotes, list):
            return []
        return [str(q["symbol"]) for q in quotes if isinstance(q, dict) and q.get("symbol")]


def parse_yahoo_chart(data: Any, ticker: str) -> Quote:
    """The latest price in a chart response; raises PricingError if there is none."""
    try:
        chart = data["chart"]
        if chart.get("error"):
            raise PricingError(f"{ticker}: Yahoo says {chart['error']}")
        meta = chart["result"][0]["meta"]
        price = float(meta["regularMarketPrice"])
        currency = str(meta["currency"])
        when = datetime.fromtimestamp(int(meta["regularMarketTime"]), tz=UTC)
    except PricingError:
        raise
    except (KeyError, IndexError, TypeError, ValueError) as e:
        raise PricingError(f"{ticker}: no usable price in Yahoo's answer ({e})") from e
    if not (math.isfinite(price) and price > 0):
        raise PricingError(f"{ticker}: price {price} is not a positive number")
    return Quote(ticker, price, currency, when, "Yahoo Finance")


class EcbRates:
    """The ECB's daily euro foreign exchange reference rates. No key needed."""

    URL = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml"

    def __init__(self, fetch: Fetch = http_get) -> None:
        self._fetch = fetch
        self._cache: tuple[date, dict[str, float]] | None = None

    def eur_rates(self) -> tuple[date, dict[str, float]]:
        if self._cache is None:
            try:
                text = self._fetch(self.URL).decode("utf-8")
            except (OSError, UnicodeDecodeError) as e:
                raise PricingError(f"ECB reference rates: {e}") from e
            self._cache = parse_ecb_xml(text)
        return self._cache


_ECB_TIME = re.compile(r"""time=['"](\d{4}-\d{2}-\d{2})['"]""")
_ECB_RATE = re.compile(r"""currency=['"]([A-Z]{3})['"]\s+rate=['"]([0-9.]+)['"]""")


def parse_ecb_xml(text: str) -> tuple[date, dict[str, float]]:
    """Read the ECB daily file with two patterns rather than an XML parser: the layout
    has been stable for decades, and this avoids parsing entities from the network."""
    m = _ECB_TIME.search(text)
    rates = {c: float(r) for c, r in _ECB_RATE.findall(text)}
    if m is None or not rates or any(not (math.isfinite(r) and r > 0) for r in rates.values()):
        raise PricingError("ECB reference rates: unexpected file layout")
    return date.fromisoformat(m.group(1)), rates


@dataclass(frozen=True)
class Row:
    symbol: str
    name: str | None
    shares: float | None
    ticker: str | None
    price: float | None  # in `currency`
    currency: str | None
    eur_per_unit: float | None  # EUR per one unit of `currency`
    value: float  # EUR
    price_time: datetime | None
    cost_basis: float | None
    ticker_found: bool  # looked up from the ISIN rather than given in the file

    @property
    def gain(self) -> float | None:
        return None if self.cost_basis is None else self.value - self.cost_basis


@dataclass(frozen=True)
class Valuation:
    rows: tuple[Row, ...]
    cash: float
    as_of: datetime
    fx_date: date | None
    notes: tuple[str, ...]

    @property
    def total(self) -> float:
        return self.cash + sum(r.value for r in self.rows)


def _number(v: object, what: str) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float, str)):
        raise ValueError(f"{what} must be a number")
    x = float(v)
    if not math.isfinite(x) or x < 0:
        raise ValueError(f"{what} must be a finite, non-negative number")
    return x


def _eur_per_unit(currency: str, price: float, fx: FxSource) -> tuple[str, float, float]:
    """(major currency, price in it, EUR per unit) for a quote currency."""
    major, divisor = _MINOR_UNITS.get(currency, (currency.upper(), 1.0))
    price = price / divisor
    if major == BASE_CURRENCY:
        return major, price, 1.0
    _, rates = fx.eur_rates()
    if major not in rates:
        raise PricingError(f"no ECB reference rate for {major}")
    return major, price, 1.0 / rates[major]


def value_holdings(
    raw: Mapping[str, Any],
    prices: PriceSource,
    fx: FxSource,
    now: datetime,
    max_age_days: int = DEFAULT_MAX_AGE_DAYS,
) -> Valuation:
    """Price every holding that gives `shares`; keep `value` for those that do not.

    Raises PricingError if any price or rate cannot be had, ValueError on a bad file.
    """
    currency = raw.get("base_currency", BASE_CURRENCY)
    if currency != BASE_CURRENCY:
        raise ValueError(f"holdings file is in {currency}; only {BASE_CURRENCY} is supported")
    holdings = raw.get("holdings", [])
    if not isinstance(holdings, list):
        raise ValueError("holdings must be a list")
    cash = _number(raw.get("cash", 0), "cash")
    rows: list[Row] = []
    notes: list[str] = []
    fx_date: date | None = None
    for h in holdings:
        if not isinstance(h, Mapping) or "symbol" not in h:
            raise ValueError("each holding must be an object with a symbol")
        symbol = str(h["symbol"]).strip().upper()
        name = None if h.get("name") is None else str(h["name"])
        cost = (
            None
            if h.get("cost_basis") is None
            else _number(h["cost_basis"], f"{symbol} cost_basis")
        )
        if "shares" not in h:
            if "value" not in h:
                raise ValueError(f"{symbol}: give either shares or value")
            value = _number(h["value"], f"{symbol} value")
            rows.append(Row(symbol, name, None, None, None, None, None, value, None, cost, False))
            notes.append(f"{symbol}: no share count, value used as entered ({value:,.2f} EUR).")
            continue
        shares = _number(h["shares"], f"{symbol} shares")
        ticker = h.get("ticker")
        found = False
        if not ticker:
            listings = prices.find(symbol)
            if not listings:
                raise PricingError(f'{symbol}: no listing found; add a "ticker" to the holding')
            ticker, found = listings[0], True
            notes.append(
                f"{symbol}: priced on {ticker}, the first listing found; "
                f'pin "ticker" in the file to choose the listing.'
            )
        q = prices.quote(str(ticker))
        major, price, eur_per = _eur_per_unit(q.currency, q.price, fx)
        if major != BASE_CURRENCY:
            fx_date = fx.eur_rates()[0]
        age = (now.date() - q.time.date()).days
        if age > max_age_days:
            notes.append(f"{symbol}: last price is {age} days old ({q.time:%Y-%m-%d}).")
        value = round(shares * price * eur_per, 2)
        rows.append(
            Row(
                symbol, name, shares, str(ticker), price, major, eur_per, value, q.time, cost, found
            )
        )
    if fx_date is not None and (now.date() - fx_date).days > max_age_days:
        notes.append(f"ECB reference rates are from {fx_date}, more than {max_age_days} days ago.")
    if not any(r.cost_basis is not None for r in rows):
        notes.append(
            "No cost_basis given. Not needed for values or caps; the tax model will need it."
        )
    return Valuation(tuple(rows), cash, now, fx_date, tuple(notes))


def priced_portfolio(raw: Mapping[str, Any], valuation: Valuation) -> dict[str, Any]:
    """A copy of the holdings file with each holding's `value` and `as_of` filled in."""
    out = copy.deepcopy(dict(raw))
    by_symbol = {r.symbol: r for r in valuation.rows}
    for h in out.get("holdings", []):
        h["value"] = by_symbol[str(h["symbol"]).strip().upper()].value
    out["as_of"] = valuation.as_of.date().isoformat()
    out["base_currency"] = BASE_CURRENCY
    return out


def format_valuation(v: Valuation) -> str:
    total = v.total
    head = f"Valuation at {v.as_of:%Y-%m-%d %H:%M} UTC, in EUR"
    if v.fx_date is not None:
        head += f" (ECB reference rates of {v.fx_date})"
    lines = [head, ""]
    lines.append(
        f"{'Holding':<28} {'Shares':>12} {'Ticker':<9} {'Price':>14} {'Value EUR':>13} "
        f"{'Weight':>7} {'Gain EUR':>11}"
    )
    for r in v.rows:
        label = (r.name or r.symbol)[:28]
        shares = "" if r.shares is None else f"{r.shares:,.6g}"
        price = "as entered" if r.price is None else f"{r.price:,.2f} {r.currency}"
        gain = "" if r.gain is None else f"{r.gain:+,.2f}"
        weight = r.value / total if total > 0 else 0.0
        lines.append(
            f"{label:<28} {shares:>12} {(r.ticker or ''):<9} {price:>14} {r.value:>13,.2f} "
            f"{weight:>7.1%} {gain:>11}"
        )
    cash_w = v.cash / total if total > 0 else 0.0
    lines.append(f"{'Cash':<28} {'':>12} {'':<9} {'':>14} {v.cash:>13,.2f} {cash_w:>7.1%}")
    lines.append(f"{'Total':<28} {'':>12} {'':<9} {'':>14} {total:>13,.2f}")
    if v.notes:
        lines += ["", "Notes:"] + [f"- {n}" for n in v.notes]
    return "\n".join(lines) + "\n"


def default_sources() -> tuple[PriceSource, FxSource]:
    return YahooPrices(), EcbRates()
