"""Fund look-through from a fact sheet. The fund, issuer and companies are invented."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from quantdesk.cli import main
from quantdesk.pm.factsheet import (
    FactSheetError,
    Layout,
    download,
    funds_from_dict,
    parse,
    pdf_text,
)

# The shape of a typical issuer fact sheet's text once extracted from its PDF: other
# dates before the holdings, a chart label glued to the first sector, a stated total.
SHEET = """\
Example Broad Market Fund
Performance figures as of 30 September 2031.
Largest positions
Zorbex Corp. 6.1%
Qivtan Inc. 5.0
Plinko Holdings Inc. 3.4
Plinko Holdings Inc. Class C 1.2
Varta & Sons Co. 2.0
Listed positions total 17.7% of the fund
Positions as of 31 October 2031.
Sector splitTechnology
Technology 40.0%
Financials 20.0
Health Care 15.0
Communication Services 12.0
Energy 13.0
End of sector split
"""

LAYOUT = Layout(
    holdings_start="Largest positions",
    holdings_end="Listed positions total",
    sectors_start="Sector split",
    sectors_end="End of sector split",
    as_of=r"Positions as of (\d{1,2} \w+ \d{4})",
    holdings_total=r"Listed positions total ([\d.]+)%",
    sector_names={"Technology": "Information Technology"},
)

NAMES = {
    "Zorbex Corp.": "ZORB",
    "Qivtan Inc.": "QIVT",
    "Plinko Holdings Inc.": "PLNK",
    "Plinko Holdings Inc. Class C": "PLNK",  # two share classes, one company
    "Varta & Sons Co.": "VRTA",
}
URL = "https://issuer.example/factsheet.pdf"


def test_reads_holdings_sectors_and_the_holdings_date() -> None:
    b = parse(SHEET, LAYOUT, NAMES, URL)
    assert b.as_of == date(2031, 10, 31)  # not the performance date above it
    assert b.companies == pytest.approx({"ZORB": 0.061, "QIVT": 0.05, "PLNK": 0.046, "VRTA": 0.02})
    assert b.sectors["Information Technology"] == pytest.approx(0.40)
    assert sum(b.sectors.values()) == pytest.approx(1.0)
    assert b.source == URL


def test_output_is_a_portfolio_look_through_entry() -> None:
    d = parse(SHEET, LAYOUT, NAMES, URL).to_dict()
    assert set(d) == {"source", "as_of", "companies", "sectors", "unlisted_max"}
    assert d["as_of"] == "2031-10-31"
    assert d["unlisted_max"] == pytest.approx(0.012)  # the smallest listed line


def test_unknown_holding_name_stops_instead_of_dropping_it() -> None:
    names = {k: v for k, v in NAMES.items() if k != "Qivtan Inc."}
    with pytest.raises(FactSheetError, match="Qivtan Inc"):
        parse(SHEET, LAYOUT, names, URL)


def test_missed_holding_line_fails_the_stated_total() -> None:
    text = SHEET.replace("Qivtan Inc. 5.0\n", "")
    with pytest.raises(FactSheetError, match=r"says 17\.7%"):
        parse(text, LAYOUT, NAMES, URL)


def test_rounding_within_a_tenth_per_line_is_accepted() -> None:
    text = SHEET.replace("17.7%", "18.0%")  # off by 0.3pp over 5 lines: rounding
    parse(text, LAYOUT, NAMES, URL)


def test_sectors_that_do_not_add_up_are_rejected() -> None:
    text = SHEET.replace("Energy 13.0\n", "")
    with pytest.raises(FactSheetError, match=r"sectors add up to 87\.0%"):
        parse(text, LAYOUT, NAMES, URL)


def test_unknown_sector_label_is_rejected() -> None:
    layout = Layout(**{**LAYOUT.__dict__, "sector_names": {}})
    with pytest.raises(FactSheetError, match="unknown sector 'Technology'"):
        parse(SHEET, layout, NAMES, URL)


def test_holding_repeated_with_the_same_weight_is_read_once() -> None:
    layout = Layout(**{**LAYOUT.__dict__, "holdings_total": None})
    text = SHEET.replace("Varta & Sons Co. 2.0", "Varta & Sons Co. 2.0\nZorbex Corp. 6.1")
    assert parse(text, layout, NAMES, URL).companies["ZORB"] == pytest.approx(0.061)
    text = SHEET.replace("Varta & Sons Co. 2.0", "Varta & Sons Co. 2.0\nZorbex Corp. 6.0")
    with pytest.raises(FactSheetError, match="twice"):
        parse(text, layout, NAMES, URL)


def test_two_issuer_labels_for_one_sector_add_up() -> None:
    layout = Layout(
        **{
            **LAYOUT.__dict__,
            "sector_names": {
                "Technology": "Information Technology",
                "Software": "Information Technology",
            },
        }
    )
    text = SHEET.replace("Technology 40.0%", "Technology 39.7%\nSoftware 0.3")
    b = parse(text, layout, NAMES, URL)
    assert b.sectors["Information Technology"] == pytest.approx(0.40)


def test_negative_line_is_rejected() -> None:
    text = SHEET.replace("Energy 13.0", "Energy 14.0\nUtilities -1.0")
    with pytest.raises(FactSheetError, match="Utilities"):
        parse(text, LAYOUT, NAMES, URL)


def test_bad_pdf_is_a_fact_sheet_error() -> None:
    with pytest.raises(FactSheetError, match="not a readable PDF"):
        pdf_text(b"%PDF-1.7 this is not really a pdf")


def test_sector_listed_twice_with_two_weights_is_rejected() -> None:
    text = SHEET.replace("Energy 13.0", "Energy 13.0\nFinancials 21.0")
    with pytest.raises(FactSheetError, match="listed twice"):
        parse(text, LAYOUT, NAMES, URL)


def test_sector_table_repeated_with_same_weights_is_fine() -> None:
    # Some extractions print a chart's legend and its table: the same lines twice.
    text = SHEET.replace("Energy 13.0", "Energy 13.0\nFinancials 20.0")
    assert parse(text, LAYOUT, NAMES, URL).sectors["Financials"] == pytest.approx(0.2)


@pytest.mark.parametrize(
    ("old", "new", "match"),
    [
        ("Largest positions", "Biggest positions", "start marker"),
        ("End of sector split", "Sector split ends", "end marker"),
        ("Positions as of 31", "Positions from 31", "as-of date"),
        ("Varta & Sons Co. 2.0", "Varta & Sons Co. two", "cannot read line"),
    ],
)
def test_layout_changes_are_reported_not_guessed(old: str, new: str, match: str) -> None:
    with pytest.raises(FactSheetError, match=match):
        parse(SHEET.replace(old, new), LAYOUT, NAMES, URL)


def test_only_https_is_fetched() -> None:
    with pytest.raises(FactSheetError, match="https"):
        download("http://issuer.example/factsheet.pdf")


FUNDS = {
    "WIDE": {
        "name": "Example Broad Market Fund",
        "url": URL,
        "layout": {
            "holdings_start": "Largest positions",
            "holdings_end": "Listed positions total",
            "sectors_start": "Sector split",
            "sectors_end": "End of sector split",
            "as_of": r"Positions as of (\d{1,2} \w+ \d{4})",
            "holdings_total": r"Listed positions total ([\d.]+)%",
            "sector_names": {"Technology": "Information Technology"},
        },
        "companies": NAMES,
    }
}


def test_funds_file_rejects_unknown_keys_and_patterns_without_a_group() -> None:
    with pytest.raises(ValueError, match="unknown key"):
        funds_from_dict({"WIDE": {**FUNDS["WIDE"], "isin": "x"}})
    bad = {"WIDE": {**FUNDS["WIDE"], "layout": {**FUNDS["WIDE"]["layout"], "as_of": "as at"}}}
    with pytest.raises(ValueError, match="capture group"):
        funds_from_dict(bad)
    with pytest.raises(ValueError, match="missing url"):
        funds_from_dict({"WIDE": {k: v for k, v in FUNDS["WIDE"].items() if k != "url"}})


def test_cli_lookthrough_then_caps_counts_the_fund(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    funds, sheet, out = tmp_path / "funds.json", tmp_path / "sheet.txt", tmp_path / "lt.json"
    funds.write_text(json.dumps(FUNDS))
    sheet.write_text(SHEET)
    assert main(["lookthrough", str(funds), "--out", str(out), "--file", f"WIDE={sheet}"]) == 0
    assert "WIDE: as of 2031-10-31, 4 holdings" in capsys.readouterr().out

    portfolio = {
        "cash": 0,
        "holdings": [
            {"symbol": "WIDE", "kind": "fund", "value": 6000},
            {"symbol": "PLNK", "kind": "company", "value": 4000, "sector": "Health Care"},
        ],
        # A placeholder like the template's: replaced by the file's entry.
        "look_through": {"WIDE": {"companies": {}, "sectors": {}}},
    }
    caps = {"max_company": 0.4, "max_sector": 0.45}
    pf, cf = tmp_path / "p.json", tmp_path / "c.json"
    pf.write_text(json.dumps(portfolio))
    cf.write_text(json.dumps(caps))

    args = ["caps", str(pf), str(cf), "--today", "2031-12-11"]
    assert main(args) == 0
    without = capsys.readouterr().out
    assert "Value with no sector assigned: 60.00%" in without

    assert main([*args, "--look-through", str(out)]) == 0
    with_lt = capsys.readouterr().out
    # Health Care: 4000 direct + 15% of 6000 = 4900 of 10000, over the 45% cap.
    assert "| BREACH | sector | Health Care | 49.00% |" in with_lt
    assert "no sector assigned" not in with_lt
    assert "- WIDE: as of 2031-10-31, 41 days old; https://issuer.example" in with_lt
    assert "WARNING" not in with_lt
    # The fund does not list VRTA... it is not held. PLNK is listed, so no bound for it.
    assert "Upper bounds" not in with_lt


def test_cli_lookthrough_writes_nothing_on_a_bad_sheet(tmp_path: Path) -> None:
    funds, sheet, out = tmp_path / "funds.json", tmp_path / "sheet.txt", tmp_path / "lt.json"
    funds.write_text(json.dumps(FUNDS))
    sheet.write_text(SHEET.replace("Energy 13.0\n", ""))
    assert main(["lookthrough", str(funds), "--out", str(out), "--file", f"WIDE={sheet}"]) == 3
    assert not out.exists()


def _caps(tmp_path: Path, portfolio: dict, *extra: str) -> tuple[int, str, str]:  # type: ignore[type-arg]
    pf, cf = tmp_path / "p.json", tmp_path / "c.json"
    pf.write_text(json.dumps(portfolio))
    cf.write_text(json.dumps({"max_company": 0.08, "max_sector": 1}))
    import contextlib
    import io

    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = main(["caps", str(pf), str(cf), "--today", "2031-12-11", *extra])
    return rc, out.getvalue(), err.getvalue()


def _fund_book(as_of: str, **entry: object) -> dict:  # type: ignore[type-arg]
    return {
        "holdings": [
            {"symbol": "WIDE", "kind": "fund", "value": 9000},
            {"symbol": "ZORB", "kind": "company", "value": 500, "sector": "Energy"},
        ],
        "cash": 500,
        "look_through": {
            "WIDE": {"as_of": as_of, "source": "x", "sectors": {"Energy": 1}, **entry}
        },
    }


def test_upper_bound_for_a_direct_company_the_fund_does_not_list(tmp_path: Path) -> None:
    # ZORB: 5% held directly. WIDE (90% of the book) lists QIVT at 3% only, so it may
    # hold up to 3% ZORB unseen: 5% + 90% x 3% = 7.7%, near the 8% cap (warn at 7.2%).
    book = _fund_book("2031-11-30", companies={"QIVT": 0.03}, unlisted_max=0.03)
    rc, out, _ = _caps(tmp_path, book)
    assert rc == 0
    assert "| company | ZORB |" not in out  # 5% on its own is not flagged
    assert "| ZORB | 5.00% | 7.70% | 8.00% | NEAR |" in out


def test_no_bound_when_the_fund_lists_the_company(tmp_path: Path) -> None:
    book = _fund_book("2031-11-30", companies={"ZORB": 0.01}, unlisted_max=0.01)
    _, out, _ = _caps(tmp_path, book)
    assert "Upper bounds" not in out


def test_old_look_through_warns_on_top_and_future_dates_fail(tmp_path: Path) -> None:
    _, out, _ = _caps(tmp_path, _fund_book("2031-10-01"))
    assert out.startswith("WARNING: Look-through for WIDE is 71 days old: refresh it.")
    _, out, _ = _caps(tmp_path, _fund_book("2031-01-31"))
    assert out.startswith("WARNING: Look-through for WIDE is 314 days old")
    assert "Refresh it before relying on this report" in out
    rc, _, err = _caps(tmp_path, _fund_book("2032-01-01"))
    assert rc == 2 and "after today" in err


def test_footer_lists_only_the_entries_used(tmp_path: Path) -> None:
    book = _fund_book("2031-11-30")
    book["look_through"]["GONE"] = {"as_of": "2031-11-30", "sectors": {"Energy": 1}}
    lt = tmp_path / "lt.json"
    lt.write_text(json.dumps({"wide": {"as_of": "2031-12-01", "source": "new", "sectors": {}}}))
    _, out, _ = _caps(tmp_path, book, "--look-through", str(lt))
    footer = out.split("Look-through used:")[1]
    assert footer.strip() == "- WIDE: as of 2031-12-01, 10 days old; new"


def test_file_option_keys_are_checked(tmp_path: Path) -> None:
    funds, sheet, out = tmp_path / "funds.json", tmp_path / "sheet.txt", tmp_path / "lt.json"
    funds.write_text(json.dumps(FUNDS))
    sheet.write_text(SHEET)
    assert main(["lookthrough", str(funds), "--out", str(out), "--file", f"wide={sheet}"]) == 0
    assert main(["lookthrough", str(funds), "--out", str(out), "--file", f"NARROW={sheet}"]) == 2
