"""Live valuation from share counts. Offline: every price and rate is a fake.

Tickers, ISINs and prices are invented, apart from the public format of the Yahoo and
ECB answers, which the parsers are tested against.
"""

from __future__ import annotations

import json
import subprocess
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from quantdesk import cli
from quantdesk.pm import valuation
from quantdesk.pm.concentration import portfolio_from_dict
from quantdesk.pm.valuation import (
    EcbRates,
    Listing,
    PricingError,
    Quote,
    YahooPrices,
    format_valuation,
    parse_ecb_xml,
    parse_yahoo_chart,
    priced_portfolio,
    value_holdings,
)
from quantdesk.privacy import inside_desk_checkout

NOW = datetime(2026, 12, 11, 15, 0, tzinfo=UTC)
FUND_ISIN = "QQ00000000F8"  # invented, valid check digit
USD_ISIN = "QZ00000000U8"  # invented, valid check digit


class FakePrices:
    def __init__(
        self,
        quotes: dict[str, tuple[float, str]],
        listings: dict[str, list[Listing]],
        age_days: int = 0,
    ) -> None:
        self.quotes = quotes
        self.listings = listings
        self.age = timedelta(days=age_days)
        self.asked: list[str] = []

    def quote(self, ticker: str) -> Quote:
        self.asked.append(ticker)
        if ticker not in self.quotes:
            raise PricingError(f"{ticker}: unknown")
        price, ccy = self.quotes[ticker]
        return Quote(ticker, price, ccy, NOW - self.age, "fake")

    def find(self, isin: str) -> list[Listing]:
        return self.listings.get(isin, [])


class FakeFx:
    def __init__(self, rates: dict[str, float], day: date = date(2026, 12, 11)) -> None:
        self.rates, self.day = rates, day

    def eur_rates(self) -> tuple[date, dict[str, float]]:
        return self.day, self.rates


PRICES = FakePrices(
    {"FUND.DE": (100.0, "EUR"), "ZORB": (220.0, "USD"), "PENS.L": (500.0, "GBp")},
    {
        # One fund listing and one equity listing for the fund's ISIN: the ETF is the one.
        FUND_ISIN: [Listing("FUND.DE", "ETF", "GER"), Listing("FUNDX", "EQUITY", "PNK")],
        # Two equity listings for the company: ambiguous.
        USD_ISIN: [Listing("ZORB", "EQUITY", "NMS"), Listing("ZRB.DE", "EQUITY", "GER")],
    },
)
FX = FakeFx({"USD": 1.10, "GBP": 0.80})


def book(*holdings: dict[str, Any], cash: float = 1000) -> dict[str, Any]:
    return {"base_currency": "EUR", "cash": cash, "holdings": list(holdings)}


def test_values_shares_in_eur_with_fx() -> None:
    raw = book(
        {"symbol": FUND_ISIN, "kind": "fund", "shares": 30, "ticker": "FUND.DE"},
        {
            "symbol": USD_ISIN,
            "kind": "company",
            "sector": "Information Technology",
            "shares": 11,
            "ticker": "ZORB",
        },
    )
    v = value_holdings(raw, PRICES, FX, NOW)
    fund, zorb = v.rows
    assert fund.value == 3000.0 and fund.currency == "EUR" and fund.eur_per_unit == 1.0
    assert zorb.value == pytest.approx(round(11 * 220 / 1.10, 2))  # 2200.00
    assert v.total == pytest.approx(1000 + 3000 + 2200)
    assert v.fx_date == date(2026, 12, 11)


def test_minor_currency_units_are_converted() -> None:
    raw = book(
        {
            "symbol": "PENS",
            "kind": "company",
            "sector": "Financials",
            "shares": 10,
            "ticker": "PENS.L",
        }
    )
    (row,) = value_holdings(raw, PRICES, FX, NOW).rows
    assert row.currency == "GBP" and row.price == 5.0
    assert row.value == pytest.approx(10 * 5.0 / 0.80)


def test_isin_lookup_uses_only_the_single_listing_of_the_expected_type() -> None:
    raw = book({"symbol": FUND_ISIN, "kind": "fund", "shares": 2})
    v = value_holdings(raw, PRICES, FX, NOW)
    assert v.rows[0].ticker == "FUND.DE" and v.rows[0].ticker_found
    assert any("only fund listing" in n for n in v.notes)


def test_ambiguous_lookup_stops_and_lists_the_candidates() -> None:
    raw = book({"symbol": USD_ISIN, "kind": "company", "sector": "Financials", "shares": 1})
    with pytest.raises(PricingError, match=r"ZORB \(EQUITY, NMS\), ZRB.DE"):
        value_holdings(raw, PRICES, FX, NOW)


def test_a_symbol_that_is_not_a_valid_isin_is_never_searched() -> None:
    probe = FakePrices({}, {"ZORB": [Listing("ZORB", "EQUITY", "NMS")]})
    for symbol in ("ZORB", "QQ00000000F7"):  # a ticker-like key; a wrong check digit
        raw = book({"symbol": symbol, "kind": "company", "shares": 1})
        with pytest.raises(PricingError, match="not a valid ISIN"):
            value_holdings(raw, probe, FX, NOW)
    assert probe.asked == []


def test_cap_check_mode_needs_pinned_tickers() -> None:
    raw = book({"symbol": FUND_ISIN, "kind": "fund", "shares": 2})
    with pytest.raises(PricingError, match="pinned"):
        value_holdings(raw, PRICES, FX, NOW, require_ticker=True)


def test_duplicate_symbols_are_rejected() -> None:
    raw = book(
        {"symbol": "aaa", "kind": "fund", "shares": 1, "ticker": "FUND.DE"},
        {"symbol": "AAA ", "kind": "fund", "shares": 2, "ticker": "FUND.DE"},
    )
    with pytest.raises(ValueError, match="duplicate"):
        value_holdings(raw, PRICES, FX, NOW)


def test_entered_values_are_dated_by_the_file() -> None:
    coin = {"symbol": "COIN", "kind": "other", "sector": "Crypto", "value": 50}
    old = {**book(coin), "as_of": "2026-11-01"}
    assert any("40 days old). Refresh it." in n for n in value_holdings(old, PRICES, FX, NOW).notes)
    undated = value_holdings(book(coin), PRICES, FX, NOW)
    assert any("date unknown" in n for n in undated.notes)


def test_priced_file_is_dated_by_its_oldest_price() -> None:
    old = FakePrices({"FUND.DE": (100.0, "EUR")}, {}, age_days=2)
    raw = book({"symbol": "F", "kind": "fund", "shares": 1, "ticker": "FUND.DE"})
    priced = priced_portfolio(raw, value_holdings(raw, old, FX, NOW))
    assert priced["as_of"] == "2026-12-09"


def test_unknown_isin_stops_everything() -> None:
    raw = book({"symbol": "DE0005140008", "kind": "company", "shares": 1})
    with pytest.raises(PricingError, match="no listing found"):
        value_holdings(raw, PRICES, FX, NOW)


def test_missing_quote_or_rate_values_nothing() -> None:
    with pytest.raises(PricingError):
        value_holdings(
            book({"symbol": "X", "kind": "company", "shares": 1, "ticker": "NOPE"}), PRICES, FX, NOW
        )
    chf = FakePrices({"SWISS": (10.0, "CHF")}, {})
    with pytest.raises(PricingError, match="CHF"):
        value_holdings(
            book({"symbol": "S", "kind": "company", "shares": 1, "ticker": "SWISS"}), chf, FX, NOW
        )


def test_value_only_holding_is_kept_as_entered() -> None:
    raw = book({"symbol": "COIN", "kind": "other", "sector": "Crypto", "value": 512.5})
    v = value_holdings(raw, PRICES, FX, NOW)
    assert v.rows[0].value == 512.5 and v.rows[0].price is None
    assert any("as entered" in n for n in v.notes)
    with pytest.raises(ValueError, match="either shares or value"):
        value_holdings(book({"symbol": "COIN", "kind": "other"}), PRICES, FX, NOW)


def test_stale_price_is_flagged_not_refused() -> None:
    old = FakePrices({"FUND.DE": (100.0, "EUR")}, {}, age_days=9)
    v = value_holdings(
        book({"symbol": "F", "kind": "fund", "shares": 1, "ticker": "FUND.DE"}),
        old,
        FX,
        NOW,
        max_age_days=5,
    )
    assert v.rows[0].value == 100.0
    assert any("9 days old" in n for n in v.notes)


@pytest.mark.parametrize("bad", [-1, "abc", True, float("nan")])
def test_bad_share_counts_are_rejected(bad: object) -> None:
    with pytest.raises(ValueError):
        value_holdings(
            book({"symbol": "F", "kind": "fund", "shares": bad, "ticker": "FUND.DE"}),
            PRICES,
            FX,
            NOW,
        )


def test_only_eur_files() -> None:
    raw = {**book(), "base_currency": "USD"}
    with pytest.raises(ValueError, match="EUR"):
        value_holdings(raw, PRICES, FX, NOW)


def test_cost_basis_is_optional_and_gives_gain() -> None:
    raw = book(
        {"symbol": "A", "kind": "fund", "shares": 10, "ticker": "FUND.DE", "cost_basis": 800},
        {"symbol": "B", "kind": "fund", "shares": 1, "ticker": "FUND.DE"},
    )
    v = value_holdings(raw, PRICES, FX, NOW)
    assert v.rows[0].gain == pytest.approx(200.0) and v.rows[1].gain is None
    none_given = value_holdings(
        book({"symbol": "B", "kind": "fund", "shares": 1, "ticker": "FUND.DE"}), PRICES, FX, NOW
    )
    assert any("tax model" in n for n in none_given.notes)
    assert "+200.00" in format_valuation(v)


def test_priced_file_feeds_the_cap_check_and_keeps_the_input() -> None:
    raw = book(
        {"symbol": FUND_ISIN, "kind": "fund", "shares": 30, "ticker": "FUND.DE"},
        {
            "symbol": USD_ISIN,
            "kind": "company",
            "sector": "Information Technology",
            "shares": 11,
            "ticker": "ZORB",
            "cost_basis": 1500,
        },
    )
    before = json.dumps(raw, sort_keys=True)
    priced = priced_portfolio(raw, value_holdings(raw, PRICES, FX, NOW))
    assert json.dumps(raw, sort_keys=True) == before  # input untouched
    assert priced["as_of"] == "2026-12-11"
    p = portfolio_from_dict(priced)
    assert p.total == pytest.approx(6200.0)
    with pytest.raises(ValueError, match="has shares but no value"):
        portfolio_from_dict(raw)


def test_parse_yahoo_chart() -> None:
    data = {
        "chart": {
            "result": [
                {
                    "meta": {
                        "currency": "USD",
                        "symbol": "ZORB",
                        "regularMarketPrice": 412.5,
                        "regularMarketTime": 1797000000,
                    }
                }
            ],
            "error": None,
        }
    }
    q = parse_yahoo_chart(data, "ZORB")
    assert q.price == 412.5 and q.currency == "USD" and q.time.tzinfo is UTC
    with pytest.raises(PricingError):
        parse_yahoo_chart({"chart": {"result": None, "error": {"code": "Not Found"}}}, "X")
    with pytest.raises(PricingError):
        parse_yahoo_chart({"chart": {"result": [{"meta": {}}], "error": None}}, "X")


def test_yahoo_source_builds_urls_and_reads_search() -> None:
    seen: list[str] = []

    def fetch(url: str) -> bytes:
        seen.append(url)
        if "search" in url:
            return json.dumps({"quotes": [{"symbol": "FUND.L"}, {"symbol": "FUND.DE"}]}).encode()
        return json.dumps(
            {
                "chart": {
                    "result": [
                        {
                            "meta": {
                                "currency": "EUR",
                                "regularMarketPrice": 1,
                                "regularMarketTime": 0,
                            }
                        }
                    ]
                }
            }
        ).encode()

    y = YahooPrices(fetch)
    assert [x.symbol for x in y.find(FUND_ISIN)] == ["FUND.L", "FUND.DE"]
    y.quote("A B")
    assert "A%20B" in seen[-1]

    def broken(url: str) -> bytes:
        raise OSError("offline")

    with pytest.raises(PricingError, match="offline"):
        YahooPrices(broken).quote("X")


ECB_SAMPLE = """<?xml version="1.0" encoding="UTF-8"?>
<gesmes:Envelope xmlns:gesmes="http://www.gesmes.org/xml/2002-08-01"
 xmlns="http://www.ecb.int/vocabulary/2002-08-01/eurofxref">
 <gesmes:subject>Reference rates</gesmes:subject>
 <Cube><Cube time='2026-12-10'>
  <Cube currency='USD' rate='1.0512'/><Cube currency='GBP' rate='0.8301'/>
 </Cube></Cube></gesmes:Envelope>"""


def test_parse_ecb_daily_file() -> None:
    day, rates = parse_ecb_xml(ECB_SAMPLE)
    assert day == date(2026, 12, 10) and rates == {"USD": 1.0512, "GBP": 0.8301}
    with pytest.raises(PricingError):
        parse_ecb_xml("<html>maintenance</html>")
    calls: list[str] = []

    def fetch(url: str) -> bytes:
        calls.append(url)
        return ECB_SAMPLE.encode()

    ecb = EcbRates(fetch)
    ecb.eur_rates()
    ecb.eur_rates()
    assert len(calls) == 1  # one download per run


def _write(tmp: Path, name: str, obj: object) -> str:
    p = tmp / name
    p.write_text(json.dumps(obj))
    return str(p)


@pytest.fixture
def fake_sources(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(valuation, "default_sources", lambda: (PRICES, FX))


def test_cli_caps_live(tmp_path: Path, fake_sources: None, capsys: Any) -> None:
    raw = book(
        {
            "symbol": USD_ISIN,
            "kind": "company",
            "sector": "Information Technology",
            "shares": 11,
            "ticker": "ZORB",
        },
        cash=800,
    )
    pf = _write(tmp_path, "p.json", raw)
    caps = _write(tmp_path, "c.json", {"max_company": 0.5, "max_sector": 0.9})
    assert cli.main(["caps", pf, caps, "--no-live"]) == 2  # shares, no value: refuse
    assert "price it first" in capsys.readouterr().err
    for argv in (["caps", pf, caps], ["caps", pf, caps, "--live"]):  # live by default
        assert cli.main(argv) == 0
        out = capsys.readouterr().out
        assert "Valuation at" in out and "2,200.00" in out
        assert "breach" in out.lower()  # 2200 / 3000 = 73% of the book in one company


def test_cli_caps_never_uses_old_values_silently(
    tmp_path: Path, fake_sources: None, capsys: Any
) -> None:
    # After an import the file holds both the share count and the statement's value.
    stale = {
        **book(
            {"symbol": "F", "kind": "fund", "shares": 30, "ticker": "FUND.DE", "value": 10},
            cash=1000,
        ),
        "as_of": "2026-11-28",
    }
    pf = _write(tmp_path, "p.json", stale)
    caps = _write(tmp_path, "c.json", {"max_company": 0.5, "max_sector": 0.9})
    assert cli.main(["caps", pf, caps]) == 0
    assert "3,000.00" in capsys.readouterr().out  # repriced, not the old 10
    assert cli.main(["caps", pf, caps, "--no-live", "--today", "2026-12-11"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("Values as entered in the file, as of 2026-11-28, 13 days old")


def test_cli_caps_live_needs_pinned_tickers(
    tmp_path: Path, fake_sources: None, capsys: Any
) -> None:
    pf = _write(tmp_path, "p.json", book({"symbol": FUND_ISIN, "kind": "fund", "shares": 1}))
    caps = _write(tmp_path, "c.json", {"max_company": 0.5, "max_sector": 0.9})
    assert cli.main(["caps", pf, caps]) == 3
    assert "pinned" in capsys.readouterr().err


def test_caps_file_reader_checks_the_new_keys() -> None:
    for bad in ({"cost_basis": -5}, {"shares": "x"}, {"ticker": ""}, {"ticker": 7}):
        with pytest.raises(ValueError):
            portfolio_from_dict(book({"symbol": "F", "kind": "fund", "value": 1, **bad}))


def test_http_get_refuses_an_oversized_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    class Resp:
        def __enter__(self) -> Resp:
            return self

        def __exit__(self, *a: object) -> None:
            return None

        def read(self, n: int) -> bytes:
            return b"x" * n

    monkeypatch.setattr(valuation.urllib.request, "urlopen", lambda *a, **k: Resp())
    with pytest.raises(OSError, match="larger than"):
        valuation.http_get("https://example.invalid/")


def test_cli_caps_live_pricing_failure_gives_no_report(
    tmp_path: Path, fake_sources: None, capsys: Any
) -> None:
    pf = _write(
        tmp_path, "p.json", book({"symbol": "X", "kind": "company", "shares": 1, "ticker": "NOPE"})
    )
    caps = _write(tmp_path, "c.json", {"max_company": 0.5, "max_sector": 0.9})
    assert cli.main(["caps", pf, caps, "--live"]) == 3
    captured = capsys.readouterr()
    assert "no report" in captured.err and captured.out == ""


def test_cli_value_writes_priced_copy_only(tmp_path: Path, fake_sources: None) -> None:
    raw = book({"symbol": FUND_ISIN, "kind": "fund", "shares": 3, "ticker": "FUND.DE"})
    pf = _write(tmp_path, "p.json", raw)
    assert cli.main(["value", pf, "--out", pf]) == 2  # never overwrite the hand-kept file
    out = tmp_path / "valued.json"
    assert cli.main(["value", pf, "--out", str(out)]) == 0
    assert json.loads(out.read_text())["holdings"][0]["value"] == 300.0
    assert "value" not in json.loads(Path(pf).read_text())["holdings"][0]


def test_out_inside_a_copy_of_the_public_repo_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "clone"
    (repo / "src" / "quantdesk").mkdir(parents=True)
    (repo / "src" / "quantdesk" / "cli.py").touch()
    (repo / "sub").mkdir()
    (tmp_path / "link").symlink_to(repo, target_is_directory=True)
    raw = book({"symbol": FUND_ISIN, "kind": "fund", "shares": 3, "ticker": "FUND.DE"})
    pf = _write(tmp_path, "p.json", raw)
    funds = _write(tmp_path, "f.json", {})
    monkeypatch.chdir(repo)
    for out in ("priced.json", "sub/x.json", str(tmp_path / "link" / "x.json")):
        assert cli.main(["value", pf, "--out", out]) == 2
        assert cli.main(["lookthrough", funds, "--out", out]) == 2
        assert capsys.readouterr().err.count("inside the public repository") == 2
        assert not Path(out).exists()
    # A path that only passes through the repo but lands outside it is fine.
    assert not inside_desk_checkout(Path("../private/priced.json"))
    assert inside_desk_checkout(Path(cli.__file__).parents[2] / "priced.json")


@pytest.mark.parametrize(
    "name", ["priced.json", "sub/portfolio.json", "holdings/x.json", "statement.pdf", "my.csv"]
)
def test_portfolio_files_are_git_ignored(name: str) -> None:
    root = Path(__file__).parents[1]
    if not (root / ".git").exists():
        pytest.skip("not a git checkout")
    cmd = ["git", "check-ignore", "-q", "--no-index", name]
    assert subprocess.run(cmd, cwd=root, check=False).returncode == 0
