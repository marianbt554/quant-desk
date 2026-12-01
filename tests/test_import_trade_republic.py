"""Trade Republic statement import. The statement, holder and securities are invented."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest

from fake_statement import (
    COIN,
    DEPOT_NO,
    GLOBEX,
    PAGE_1,
    PAGE_2,
    PAGES,
    PERSONAL,
    TOTAL,
    ZORBEX,
    make_pdf,
)
from quantdesk.cli import main
from quantdesk.imports.holdings import UnknownHoldingsError, merge
from quantdesk.imports.privacy import PrivacyError, check_output
from quantdesk.imports.trade_republic import (
    LayoutError,
    de_number,
    extract_pages,
    parse_statement,
    probe,
)

CAPS = {"max_company": 0.08, "max_sector": 0.35, "warn_at": 0.9}


def base_portfolio() -> dict[str, object]:
    return {
        "as_of": "YYYY-MM-DD",
        "base_currency": "EUR",
        "cash": 250,
        "holdings": [
            {
                "symbol": ZORBEX,
                "name": "Zorbex",
                "kind": "company",
                "sector": "Industrials",
                "value": 0,
            },
            {"symbol": GLOBEX, "name": "Globex World", "kind": "fund", "value": 0},
        ],
        "look_through": {
            GLOBEX: {
                "source": "issuer fact sheet, invented",
                "companies": {ZORBEX: 0.01},
                "sectors": {"Industrials": 0.2, "Information Technology": 0.3, "Other": 0.5},
            }
        },
    }


def assert_nothing_personal(text: str) -> None:
    for word in PERSONAL:
        assert word.casefold() not in text.casefold(), "a personal detail came through"


# --- parsing -----------------------------------------------------------------------


def test_de_number() -> None:
    assert de_number("1.017,26") == Decimal("1017.26")
    assert de_number("-216,97") == Decimal("-216.97")
    assert de_number("6,6") == Decimal("6.6")
    assert de_number("30") == Decimal(30)


def test_parses_every_position_and_the_date() -> None:
    s = parse_statement(PAGES)
    assert s.as_of.isoformat() == "2026-11-28"
    assert [p.isin for p in s.positions] == [ZORBEX, GLOBEX, COIN]
    assert s.total == Decimal(TOTAL)
    z, g, c = s.positions
    assert (z.quantity, z.price, z.value) == (Decimal("12.5"), Decimal("40.10"), Decimal("501.25"))
    assert g.name == "Globex World Index UCITS ETF Registered Shs USD (Acc) o.N."
    assert g.quantity == Decimal("1234.567891")
    assert c.is_crypto and not z.is_crypto
    assert c.name == "Zorbcoin"


def test_personal_details_stay_out_of_the_positions_and_repr() -> None:
    s = parse_statement(PAGES)
    assert_nothing_personal(repr(s))
    # They are known to the parser only as tokens to keep out of the output.
    assert {t.casefold() for t in PERSONAL} <= s.personal_tokens


def test_reads_the_same_from_a_pdf(tmp_path: Path) -> None:
    pdf = tmp_path / "statement.pdf"
    pdf.write_bytes(make_pdf([PAGE_1, PAGE_2]))
    assert parse_statement(extract_pages(pdf)) == parse_statement(PAGES)


def _with(page: list[str], old: str, new: str) -> list[str]:
    assert any(old in line for line in page)
    return [line.replace(old, new) for line in page]


@pytest.mark.parametrize(
    ("page", "old", "new", "msg"),
    [
        (1, "DEPOTAUSZUG", "KONTOAUSZUG", "DEPOTAUSZUG title"),
        (1, "zum 28.11.2026", "per 28.11.2026", "statement date"),
        (1, "KURS PRO STÜCK", "PRICE PER UNIT", "column header"),
        (2, "ANZAHL POSITIONEN", "POSITIONEN GESAMT", "ANZAHL POSITIONEN"),
        (2, "SUMME KURSWERTE: 122.538,60", "SUMME KURSWERTE: 122.538,61", "add up"),
        (2, "ANZAHL POSITIONEN: 3", "ANZAHL POSITIONEN: 4", "4 positions, 3 were read"),
        (1, "12,5 Stk.", "12,5 Pcs.", "unknown format"),
        (1, "40,10 EUR 450,00", "40,90 EUR 450,00", "quantity x price"),
        (1, f"ISIN: {ZORBEX}", "ISIN: DE000ZRBX007", "check digit"),
        (1, "12,5 Stk. Zorbex Widgets AG 40,10 EUR", "12,5 Stk. Zorbex Widgets AG EUR", "first"),
    ],
)
def test_any_layout_change_is_an_error_not_a_guess(page: int, old: str, new: str, msg: str) -> None:
    pages = [PAGE_1, PAGE_2]
    pages[page - 1] = _with(pages[page - 1], old, new)
    with pytest.raises(LayoutError, match=msg):
        parse_statement(["\n".join(p) for p in pages])


def test_a_missing_isin_line_is_an_error() -> None:
    page = [line for line in PAGE_1 if line != f"ISIN: {ZORBEX}"]
    with pytest.raises(LayoutError, match="no ISIN line"):
        parse_statement(["\n".join(page), PAGES[1]])


def test_a_dropped_position_fails_the_totals() -> None:
    page = [line for line in PAGE_2 if "Zorbcoin" not in line and COIN not in line]
    with pytest.raises(LayoutError):
        parse_statement([PAGES[0], "\n".join(page)])


def test_a_price_in_another_currency_skips_only_the_price_check() -> None:
    pages = [PAGE_1, PAGE_2]
    pages[0] = _with(PAGE_1, "40,10 EUR 450,00", "47,00 USD 450,00")
    s = parse_statement(["\n".join(p) for p in pages])
    assert s.positions[0].price_currency == "USD"


def test_probe_shows_shape_only() -> None:
    sketch = probe(PAGES)
    assert_nothing_personal(sketch)
    for secret in ("Zorbex", "Globex", ZORBEX, GLOBEX, "501", "122", DEPOT_NO):
        assert secret not in sketch
    assert "NOMINALE WERTPAPIERBEZEICHNUNG" in sketch
    assert "9,9 Stk. A A A 9,9 EUR 9,9 9,9 EUR 9,9" in sketch


# --- privacy check -------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "Quoxbeispiel Holdings",  # a token from the address block
        "DE89 3704 0044 0532 0130 00",  # IBAN
        "someone@example.org",
        "Hauptstraße 5",
        "Am Ring 12a",
        "10115 Berlin",
        "Depot 1234567",
    ],
)
def test_privacy_check_refuses_personal_looking_text(text: str) -> None:
    obj = {"holdings": [{"symbol": ZORBEX, "name": text}]}
    with pytest.raises(PrivacyError) as e:
        check_output(obj, {"quoxbeispiel"})
    assert text not in str(e.value)  # the error never repeats the text
    assert "holdings[0].name" in str(e.value)


def test_privacy_check_passes_securities_and_isins() -> None:
    obj = {
        "as_of": "2026-11-28",
        "holdings": [
            {"symbol": GLOBEX, "name": "Globex World Index UCITS ETF (Acc) o.N."},
            {"symbol": "US0000000002", "name": "Wirtschaftsring Holding"},
        ],
        "look_through": {GLOBEX: {"source": "fact sheet, 2026-11-30"}},
    }
    check_output(obj, {"quoxbeispiel", "987654321"})


def test_token_match_is_whole_word() -> None:
    check_output({"name": "Erikanova Energy"}, {"erika"})
    with pytest.raises(PrivacyError):
        check_output({"name": "Erika Energy"}, {"erika"})


# --- merge -----------------------------------------------------------------------------


def test_merge_updates_values_and_keeps_classification() -> None:
    base = base_portfolio()
    r = merge(parse_statement(PAGES), base, None)
    p = r.portfolio
    z = next(h for h in p["holdings"] if h["symbol"] == ZORBEX)
    assert z == {
        "symbol": ZORBEX,
        "name": "Zorbex",
        "kind": "company",
        "sector": "Industrials",
        "value": 501.25,
        "quantity": 12.5,
        "price": 40.1,
    }
    coin = next(h for h in p["holdings"] if h["symbol"] == COIN)
    assert (coin["kind"], coin["sector"], coin["name"]) == ("other", "Crypto", "Zorbcoin")
    assert p["as_of"] == "2026-11-28" and p["cash"] == 250
    assert p["look_through"] == base["look_through"]
    assert (r.updated, r.added_crypto, r.cash_kept) == (2, 1, True)
    assert base["holdings"][0]["value"] == 0  # input untouched


def test_merge_sets_cash_and_lists_holdings_missing_from_the_statement() -> None:
    base = base_portfolio()
    base["holdings"].append(  # type: ignore[attr-defined]
        {"symbol": "LU00QWNT0001", "kind": "fund", "value": 900}
    )
    r = merge(parse_statement(PAGES), base, Decimal("1234.5"))
    assert r.portfolio["cash"] == 1234.5
    assert r.not_on_statement == ("LU00QWNT0001",)
    kept = next(h for h in r.portfolio["holdings"] if h["symbol"] == "LU00QWNT0001")
    assert kept["value"] == 900


def test_merge_refuses_to_guess_an_unknown_security() -> None:
    base = base_portfolio()
    base["holdings"] = base["holdings"][:1]  # type: ignore[index]
    with pytest.raises(UnknownHoldingsError) as e:
        merge(parse_statement(PAGES), base, None)
    assert [p.isin for p in e.value.positions] == [GLOBEX]
    assert GLOBEX in e.value.snippet() and "FILL IN" in e.value.snippet()


def test_merge_refuses_another_base_currency() -> None:
    base = base_portfolio() | {"base_currency": "USD"}
    with pytest.raises(ValueError, match="USD"):
        merge(parse_statement(PAGES), base, None)


# --- command line, end to end -----------------------------------------------------------


@pytest.fixture
def desk(tmp_path: Path) -> Path:
    (tmp_path / "inbox").mkdir()
    (tmp_path / "inbox" / "statement.pdf").write_bytes(make_pdf([PAGE_1, PAGE_2]))
    (tmp_path / "holdings").mkdir()
    (tmp_path / "holdings" / "portfolio.template.json").write_text(json.dumps(base_portfolio()))
    (tmp_path / "caps.json").write_text(json.dumps(CAPS))
    return tmp_path


def _run(desk: Path, *extra: str) -> int:
    return main(
        [
            "import-tr",
            str(desk / "inbox"),
            str(desk / "holdings" / "portfolio.json"),
            str(desk / "caps.json"),
            *extra,
        ]
    )


def test_cli_imports_writes_and_reruns_caps(desk: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert _run(desk, "--cash", "1000,50") == 0
    out = capsys.readouterr()
    written = (desk / "holdings" / "portfolio.json").read_text(encoding="utf-8")
    assert_nothing_personal(written)
    assert_nothing_personal(out.out + out.err)
    data = json.loads(written)
    assert data["cash"] == 1000.5 and data["as_of"] == "2026-11-28"
    assert {h["symbol"] for h in data["holdings"]} == {ZORBEX, GLOBEX, COIN}
    assert "3 positions" in out.out and "Portfolio total" in out.out  # the caps report ran
    # Only allowlisted keys reach the file.
    allowed = {"symbol", "name", "kind", "sector", "value", "quantity", "price"}
    assert all(set(h) <= allowed for h in data["holdings"])
    # A second import starts from the file just written, not the template.
    assert _run(desk) == 0
    assert json.loads((desk / "holdings" / "portfolio.json").read_text())["cash"] == 1000.5


def test_cli_dry_run_writes_nothing(desk: Path) -> None:
    assert _run(desk, "--dry-run") == 0
    assert not (desk / "holdings" / "portfolio.json").exists()


def test_cli_layout_error_writes_nothing(desk: Path, capsys: pytest.CaptureFixture[str]) -> None:
    bad = _with(PAGE_2, "SUMME KURSWERTE: 122.538,60", "SUMME KURSWERTE: 1,00")
    (desk / "inbox" / "statement.pdf").write_bytes(make_pdf([PAGE_1, bad]))
    assert _run(desk) == 2
    assert "--probe" in capsys.readouterr().err
    assert not (desk / "holdings" / "portfolio.json").exists()


def test_cli_privacy_failure_writes_nothing(desk: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # A security whose name collides with the holder's surname must stop the import.
    page = _with(PAGE_1, "Zorbex Widgets AG", "Quoxbeispiel Widgets AG")
    (desk / "inbox" / "statement.pdf").write_bytes(make_pdf([page, PAGE_2]))
    base = base_portfolio()
    del base["holdings"][0]["name"]  # type: ignore[index]
    (desk / "holdings" / "portfolio.template.json").write_text(json.dumps(base))
    assert _run(desk) == 4
    err = capsys.readouterr().err
    assert "privacy check failed" in err
    assert_nothing_personal(err)
    assert not (desk / "holdings" / "portfolio.json").exists()


def test_cli_unknown_security_prints_a_snippet(
    desk: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    base = base_portfolio()
    base["holdings"] = base["holdings"][:1]  # type: ignore[index]
    (desk / "holdings" / "portfolio.template.json").write_text(json.dumps(base))
    assert _run(desk) == 3
    assert GLOBEX in capsys.readouterr().err
    assert not (desk / "holdings" / "portfolio.json").exists()


def test_cli_inbox_must_hold_exactly_one_pdf(
    desk: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (desk / "inbox" / "second.PDF").write_bytes(make_pdf([PAGE_1, PAGE_2]))
    assert _run(desk) == 2
    assert "exactly one PDF" in capsys.readouterr().err


def test_cli_probe(desk: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["import-tr", str(desk / "inbox"), "--probe"]) == 0
    out = capsys.readouterr().out
    assert "DEPOTAUSZUG" in out
    assert_nothing_personal(out)
