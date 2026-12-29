"""Stress test of the holdings. Holdings, funds and most crash figures are invented."""

from __future__ import annotations

import io
import json
import zipfile
from datetime import date
from pathlib import Path

import pytest

from quantdesk.cli import main
from quantdesk.data import crash_moves as cm
from quantdesk.pm import stress as stress_module
from quantdesk.pm.concentration import SECTORS, Holding, LookThrough, Portfolio
from quantdesk.pm.stress import (
    Scenario,
    Settings,
    format_stress,
    load_scenarios,
    settings_from_dict,
    stress,
)

TECH, HEALTH = "Information Technology", "Health Care"
# The dollar gains a quarter in this one.
S = Scenario("x", "Test", "2001-01-01", "2002-01-01", -0.4, {TECH: -0.5, HEALTH: -0.1}, 1.25)
WIDE = LookThrough(companies={"ZORB": 0.05}, sectors={TECH: 0.6, HEALTH: 0.3}, unlisted_max=0.02)


def one(h: Holding, settings: Settings | None = None, lt: LookThrough | None = None):  # type: ignore[no-untyped-def]
    pf = Portfolio((h,), look_through={h.symbol: lt} if lt else {})
    return stress(pf, settings, [S]).crashes[0]


def test_a_company_takes_its_sectors_move() -> None:
    c = one(Holding("ZORB", 1000, "company", TECH))
    assert c.loss == pytest.approx(500)
    assert c.loss_with_dollar == pytest.approx(500)  # not listed as a dollar asset


def test_a_fund_takes_the_moves_of_what_it_holds_today() -> None:
    c = one(Holding("WIDE", 1000, "fund"), lt=WIDE)
    # 0.6 x 50% + 0.3 x 10% + the 0.1 without a sector x the market's 40%
    assert c.loss == pytest.approx(370)
    assert c.hits[0].move == pytest.approx(-0.37)
    assert c.uncounted == 0


def test_market_move_where_the_sector_is_unknown_and_the_report_says_so() -> None:
    pf = Portfolio((Holding("NOLT", 100, "fund"), Holding("NOSEC", 200, "company")))
    r = stress(pf, None, [S])
    assert r.crashes[0].loss == pytest.approx(120)
    assert any("NOLT: no look-through" in n for n in r.notes)
    assert any("NOSEC: no sector" in n for n in r.notes)
    assert one(Holding("ODD", 100, "other", "Other")).loss == pytest.approx(40)


def test_no_figure_is_left_out_and_shown_not_taken_as_safe() -> None:
    pf = Portfolio((Holding("COIN", 250, "other", "Crypto"), Holding("BAR", 250, "other")), 500)
    r = stress(pf, None, [S])
    c = r.crashes[0]
    assert (c.loss, c.uncounted) == (0, 500)
    assert [h.move for h in c.hits] == [None, None]
    out = format_stress(r, {"COIN": "Some coin"})
    assert "| +0.0% to -50.0% * | +0 to -500 | none |" in out
    assert "x has no figure for 50.0% of the portfolio (Some coin, BAR)" in out
    assert "| Some coin | 25.0% | no figure |" in out


def test_part_of_a_fund_without_a_figure_is_left_out_too() -> None:
    lt = LookThrough(sectors={TECH: 0.8, "Commodities": 0.2})
    c = one(Holding("MIX", 1000, "fund"), lt=lt)
    assert c.loss == pytest.approx(400)
    assert c.uncounted == pytest.approx(200)
    assert c.hits[0].move == pytest.approx(-0.5)


def test_the_dollar_changes_only_listed_positions() -> None:
    held = Holding("ZORB", 1000, "company", TECH)
    c = one(held, Settings(usd=frozenset({"ZORB"})))
    assert c.loss == pytest.approx(500)
    assert c.loss_with_dollar == pytest.approx(1000 - 500 * 1.25)
    r = stress(Portfolio((held,)), Settings(usd=frozenset({"ZORB"})), [S])
    assert "-37.5% (-375)" in format_stress(r)
    assert "a dollar 10% weaker against the euro would mean -10.0% (-100)" in format_stress(r)
    assert "dollar" not in format_stress(stress(Portfolio((held,)), None, [S]))


def test_cash_does_not_move_and_dilutes_the_loss() -> None:
    r = stress(Portfolio((Holding("ZORB", 1000, "company", TECH),), cash=1000), None, [S])
    assert "| -40.0% | -25.0% | -500 | ZORB, 500 |" in format_stress(r)


def test_own_moves_replace_the_sectors_and_are_named_in_the_notes() -> None:
    s = settings_from_dict({"moves": {"x": {"zorb": -0.9, "crypto": -0.8, "GONE": -0.1}}})
    pf = Portfolio(
        (
            Holding("ZORB", 100, "company", TECH),
            Holding("QIVT", 100, "company", TECH),
            Holding("COIN", 100, "other", "Crypto"),
        )
    )
    r = stress(pf, s, [S])
    assert [h.loss for h in r.crashes[0].hits] == pytest.approx([90, 50, 80])
    assert "x: ZORB -90.0% is from your settings, not measured here." in r.notes
    assert "x: Crypto -80.0% is from your settings, not measured here." in r.notes
    assert "x: a move is set for GONE, which is not held." in r.notes


def test_one_name_alone_counts_what_funds_hold_of_it() -> None:
    pf = Portfolio(
        (
            Holding("ZORB", 400, "company", TECH),
            Holding("QIVT", 100, "company", HEALTH),
            Holding("WIDE", 1000, "fund"),
            Holding("COIN", 500, "other", "Crypto"),
        ),
        look_through={"WIDE": WIDE},
    )
    r = stress(pf, Settings(falls=(0.5,)), [S])
    got = {n.symbol: (n.value, n.unseen, *n.losses) for n in r.names}
    assert got == {"COIN": (500, 0, 250), "ZORB": (450, 0, 225), "QIVT": (100, 20, 50)}
    assert [n.symbol for n in r.names] == ["COIN", "ZORB", "QIVT"]  # largest first
    out = format_stress(r)
    assert "| ZORB | 22.5% | -11.2% (-225) |" in out
    assert "up to 1.0% more of QIVT" in out


def test_a_large_company_held_only_through_a_fund_is_listed() -> None:
    lt = LookThrough(companies={"BIG": 0.04, "SMALL": 0.02}, sectors={TECH: 1.0})
    r = stress(Portfolio((Holding("WIDE", 1000, "fund"),), look_through={"WIDE": lt}), None, [S])
    assert [(n.symbol, n.direct) for n in r.names] == [("BIG", False)]
    assert "| BIG (through funds only) | 4.0% | -1.2% (-12) |" in format_stress(r)


def test_a_sectors_own_move_reaches_funds_and_other() -> None:
    s = settings_from_dict({"moves": {"x": {TECH.lower(): -0.8, "other": -0.2}}})
    # 0.6 x 80% + 0.3 x 10% + 0.1 x the market's 40%
    assert one(Holding("WIDE", 1000, "fund"), s, WIDE).loss == pytest.approx(550)
    assert one(Holding("ODD", 100, "other", "Other"), s).loss == pytest.approx(20)


def test_settings_for_one_share_class_count_for_the_other() -> None:
    pf = Portfolio(
        (Holding("PLNKA", 100, "company", TECH), Holding("PLNKC", 100, "company", TECH)),
        aliases={"PLNKC": "PLNKA"},
    )
    for key in ("PLNKA", "PLNKC"):
        s = settings_from_dict({"usd": [key.lower()], "moves": {"x": {key: -0.9}}})
        r = stress(pf, s, [S])
        assert r.crashes[0].loss == pytest.approx(180)
        assert r.dollar_value == 200
        assert not any("not held" in n for n in r.notes)


def test_doubtful_input_is_noted() -> None:
    lt = LookThrough(sectors={TECH: 0.4})
    pf = Portfolio((Holding("PART", 100, "fund"),), look_through={"PART": lt})
    s = settings_from_dict({"usd": ["GONE"], "moves": {"x": {TECH: 0.6}}})
    out = format_stress(stress(pf, s, [S]))
    assert "- PART: 60% of the fund has no sector" in out
    assert "- GONE is listed as a dollar asset but is not held." in out
    assert f"- x: {TECH} +60.0% is from your settings, not measured here. It is a gain" in out
    assert "dollar 10%" not in out


def test_the_whole_report() -> None:
    pf = Portfolio(
        (Holding("ZORB", 600, "company", TECH), Holding("COIN", 200, "other", "Crypto")), 200
    )
    out = format_stress(stress(pf, Settings(usd=frozenset({"ZORB"}), falls=(0.5,)), [S]))
    assert (
        out
        == """\
Portfolio total: 1,000.00

## If a past crash happened again

| Crash | US market | Your portfolio | In EUR | Largest part of the loss | \
With the dollar's move too |
| --- | --- | --- | --- | --- | --- |
| x: Test, 2001-01-01 to 2002-01-01 | -40.0% | -30.0% to -50.0% * | -300 to -500 | ZORB, 300 | \
-22.5% to -42.5% (-225 to -425) |

\\* x has no figure for 20.0% of the portfolio (COIN). The range runs from that part unchanged to \
all of it lost.

On its own, a dollar 10% weaker against the euro would mean -6.0% (-60). It can come on top of a \
crash.

What each position does in them:

| Position | Weight | x |
| --- | --- | --- |
| ZORB | 60.0% | -50.0% |
| COIN | 20.0% | no figure |

## If one name alone fell

| Name | Weight | falls 50% |
| --- | --- | --- |
| ZORB | 60.0% | -30.0% (-300) |
| COIN | 20.0% | -10.0% (-100) |

Weights count what the funds list of the name. A company held only through funds is shown from \
3% of the portfolio.

How to read it:
- Sector falls are approximate. For 2000 and 2008 most are milder than the published S&P \
figures: consumer discretionary by 13 to 15 points, financials by 7 to 12. Communication \
services are about 13 points too mild for 2022.
- They are averages: a single company can fall much further than its sector.
- Before tax and selling costs, dividends included, nothing bought or sold on the way.
- Bitcoin's move stands in for every coin. Smaller coins usually fall further.
"""
    )


def test_shipped_crashes_are_complete_and_plausible() -> None:
    crashes = {s.id: s for s in load_scenarios()}
    assert list(crashes) == ["2000", "2008", "2020", "2022"]
    equity = set(SECTORS) - {"Commodities", "Crypto", "Other"}
    for s in crashes.values():
        assert set(s.sectors) - {"Crypto"} == equity
        assert min(s.sectors.values()) < s.market < max(s.sectors.values())
    # S&P 500 price index, peak to trough: -49.1%, -56.8%, -33.9%, -25.4%.
    for key, price in {"2000": -0.491, "2008": -0.568, "2020": -0.339, "2022": -0.254}.items():
        assert crashes[key].market == pytest.approx(price, abs=0.03)
    assert "Crypto" not in crashes["2008"].sectors


# Every figure as measured on 29 December 2026 from the library's October 2026 files. A
# change here must be a deliberate re-measurement, never a slip of the hand.
SHIPPED = {
    "2000": ("2000-03-24", "2002-10-09", 0.9715, 0.9814, -0.492,
             (-0.627, -0.259, 0.377, -0.047, -0.13, -0.151, -0.376, -0.83, -0.253, 0.079, -0.149)),
    "2008": ("2007-10-09", "2009-03-09", 1.4037, 1.2565, -0.546,
             (-0.611, -0.452, -0.326, -0.436, -0.759, -0.345, -0.606, -0.524, -0.614, -0.83,
              -0.428)),
    "2020": ("2020-02-19", "2020-03-23", 1.08, 1.0783, -0.342,
             (-0.297, -0.284, -0.285, -0.559, -0.436, -0.266, -0.41, -0.302, -0.355, -0.544, -0.377,
              -0.326)),
    "2022": ("2022-01-03", "2022-10-12", 1.1355, 0.9706, -0.254,
             (-0.342, -0.302, -0.106, 0.49, -0.196, -0.154, -0.232, -0.349, -0.243, -0.426, -0.086,
              -0.588)),
}  # fmt: skip


def test_shipped_figures_are_pinned_and_match_the_code() -> None:
    raw = json.loads(Path(stress_module.__file__).with_name("crash_moves.json").read_text())
    names = [s for s in SECTORS if s not in ("Commodities", "Other")]
    for crash in cm.CRASHES:
        start, end, before, after, market, moves = SHIPPED[crash.id]
        assert (crash.start.isoformat(), crash.end.isoformat()) == (start, end)
        assert crash.usd_per_eur == (before, after)
        assert raw[crash.id] == {
            "name": crash.name,
            "start": start,
            "end": end,
            "market": market,
            "sectors": dict(zip(names, moves, strict=False)),
            "usd_per_eur": [before, after],
        }
    assert set(raw) == set(SHIPPED)


def test_every_industry_is_in_one_sector() -> None:
    groups = {k: " ".join(sorted(v)) for k, v in cm.SECTOR_INDUSTRIES.items()}
    assert groups == {
        "Communication Services": "Books Fun Telcm",
        "Consumer Discretionary": "Autos Clths Cnstr Meals Rtail Toys Txtls",
        "Consumer Staples": "Agric Beer Food Hshld Smoke Soda",
        "Energy": "Coal Oil",
        "Financials": "Banks Fin Insur",
        "Health Care": "Drugs Hlth MedEq",
        "Industrials": "Aero BldMt BusSv ElcEq FabPr Guns Mach Other PerSv Ships Trans Whlsl",
        "Information Technology": "Chips Hardw LabEq Softw",
        "Materials": "Boxes Chems Gold Mines Paper Rubbr Steel",
        "Real Estate": "RlEst",
        "Utilities": "Util",
    }
    assert len(set(INDUSTRIES)) == len(INDUSTRIES) == 49


def test_a_dollars_gain_is_the_euros_loss() -> None:
    crashes = {s.id: s for s in load_scenarios()}
    # A euro bought 1.4037 dollars before and 1.2565 after: a dollar gained 11.7%.
    assert crashes["2008"].dollar == pytest.approx(1.1172, abs=1e-4)


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ([], "JSON object"),
        ({"fall": [0.5]}, "unknown key"),
        ({"falls": []}, "falls"),
        ({"falls": [-0.5]}, "between 0 and 1"),
        ({"falls": [50]}, "between 0 and 1"),
        ({"usd": "ZORB"}, "list of symbols"),
        ({"moves": {"x": -0.5}}, "moves must map"),
        ({"moves": {"x": {"ZORB": -40}}}, "-0.4 is a 40% fall"),
        ({"moves": {"x": {"ZORB": 40}}}, "gain above 100%"),
        ({"moves": {"x": {"ZORB": float("nan")}}}, "must be -1"),
        ({"falls": [float("inf")]}, "must be -1"),
        ({"moves": {"x": {"zorb": -0.1, "ZORB": -0.2}}}, "given twice"),
        ({"moves": {"x": {"ZORB": True}}}, "must be a number"),
    ],
)
def test_bad_settings_are_refused(raw: object, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        settings_from_dict(raw)


def test_a_move_for_an_unknown_crash_is_refused() -> None:
    pf = Portfolio((Holding("ZORB", 1, "company", TECH),))
    with pytest.raises(ValueError, match="no crash called 1987"):
        stress(pf, Settings(moves={"1987": {"ZORB": -0.5}}))


def test_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    raw = {
        "cash": 0,
        "holdings": [
            {"symbol": "ZORB", "name": "Zorbex", "kind": "company", "sector": TECH, "value": 500}
        ],
    }
    (tmp_path / "p.json").write_text(json.dumps(raw))
    (tmp_path / "s.json").write_text(json.dumps({"falls": [0.5], "usd": ["zorb"]}))
    assert main(["stress", str(tmp_path / "p.json"), str(tmp_path / "s.json")]) == 0
    out = capsys.readouterr().out
    assert "| Zorbex | 100.0% | -83.0% | -52.4% | -30.2% | -34.9% |" in out
    assert "| Zorbex | 100.0% | -50.0% (-250) |" in out
    assert "| -415 | Zorbex, 415 |" in out
    assert main(["stress", str(tmp_path / "p.json")]) == 0
    assert "falls 75%" in capsys.readouterr().out
    fund = {"symbol": "WIDE", "kind": "fund", "value": 500}
    lt = {"WIDE": {"as_of": "2026-01-01", "sectors": {TECH: 1.0}}}
    (tmp_path / "f.json").write_text(json.dumps({"holdings": [fund], "look_through": lt}))
    assert main(["stress", str(tmp_path / "f.json"), "--today", "2026-12-01"]) == 0
    assert "WARNING: Look-through for WIDE is 334 days old" in capsys.readouterr().out
    (tmp_path / "s.json").write_text("{")
    assert main(["stress", str(tmp_path / "p.json"), str(tmp_path / "s.json")]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "stress: invalid input" in captured.err
    raw["holdings"][0].pop("value")  # type: ignore[index]
    raw["holdings"][0]["shares"] = 3  # type: ignore[index]
    (tmp_path / "p.json").write_text(json.dumps(raw))
    assert main(["stress", str(tmp_path / "p.json")]) == 3  # no pinned ticker, no report


# --- Measuring the crashes -----------------------------------------------------------

INDUSTRIES = [i for g in cm.SECTOR_INDUSTRIES.values() for i in g]
CRASH = cm.Crash("t", "Test", date(2001, 5, 2), date(2001, 5, 4), (1.0, 1.0))


def _table(title: str, rows: dict[str, dict[str, float]], default: float) -> str:
    lines = [f"  {title}", "," + ",".join(INDUSTRIES)]
    for d, r in rows.items():
        lines.append(f"{d}," + ",".join(f"{r.get(i, default):.2f}" for i in INDUSTRIES))
    return "\n".join(lines) + "\n\n"


def _daily(rows: dict[str, dict[str, float]]) -> cm.Table:
    return cm.read_table(_table("Daily", rows, 0.0), "Daily", 8)


DAILY = {
    "20010501": {"Oil": 100.0},  # doubles before the crash starts
    "20010502": {"Coal": 0.0, "Util": -90.0},  # the first day's own move is not part of it
    "20010503": {"Oil": -50.0, "Util": -10.0},
    "20010504": {"Oil": -20.0, "Util": -10.0},
    "20010507": {"Oil": -99.0, "Util": -99.0},  # after the end
}


def test_sector_move_holds_the_industries_at_their_size_on_the_first_day() -> None:
    firms = cm.read_table(_table("Firms", {"200105": {"Oil": 3}}, 2), "Firms", 6)
    size = cm.read_table(_table("Size", {"200105": {"Oil": 10}}, 20), "Size", 6)
    moves = cm.sector_moves(CRASH, _daily(DAILY), firms, size)
    assert moves["Utilities"] == pytest.approx(0.9 * 0.9 - 1)
    # Oil: 3 firms x 10, doubled = 60, falls to 24. Coal: 2 x 20 = 40, flat.
    assert moves["Energy"] == pytest.approx(64 / 100 - 1)


def test_gaps_in_the_source_stop_the_measurement() -> None:
    ones = cm.read_table(_table("Ones", {"200105": {}}, 1), "Ones", 6)
    bad = {**DAILY, "20010503": {"Food": -99.99}}
    with pytest.raises(ValueError, match="missing daily returns"):
        cm.sector_moves(CRASH, _daily(bad), ones, ones)
    short = {d: r for d, r in DAILY.items() if d < "20010504"}
    with pytest.raises(ValueError, match="not a trading day"):
        cm.sector_moves(CRASH, _daily(short), ones, ones)
    with pytest.raises(ValueError, match="found 0"):
        cm.read_table("nothing here", "Daily", 8)


def test_build_reads_every_source(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    def zipped(text: str) -> bytes:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("f.csv", text)
        return buf.getvalue()

    files = {
        cm.INDUSTRY_DAILY: _table("Average Value Weighted Returns -- Daily", DAILY, 0.0),
        cm.INDUSTRY_MONTHLY: _table("Number of Firms in Portfolios", {"200105": {}}, 1)
        + _table("Average Firm Size", {"200105": {}}, 1),
        cm.FACTORS_DAILY: "Intro\n\n,Mkt-RF,SMB,HML,RF\n20010502, -9.0,0,0,0.5\n"
        "20010503,-10.5,0,0,0.5\n20010504,-20.5,0,0,0.5\n\n Copyright\n",
    }
    btc = tmp_path / cm.BTC_SERIES
    btc.parent.mkdir(parents=True)
    btc.write_text(
        ",buy_and_hold_btc\n2001-05-02 00:00:00+00:00,200\n2001-05-04 00:00:00+00:00,50\n"
    )
    monkeypatch.setattr(cm, "CRASHES", (CRASH,))
    out = cm.build(tmp_path, lambda url: zipped(files[url.rsplit("/", 1)[1]]))["t"]
    assert out["market"] == -0.28
    assert out["sectors"]["Crypto"] == -0.75
    assert set(out["sectors"]) == set(cm.SECTOR_INDUSTRIES) | {"Crypto"}
    btc.write_text(",buy_and_hold_btc\n2010-01-01 00:00:00+00:00,200\n")
    assert (
        "Crypto"
        not in cm.build(tmp_path, lambda u: zipped(files[u.rsplit("/", 1)[1]]))["t"]["sectors"]
    )
