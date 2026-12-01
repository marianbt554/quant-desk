"""Concentration caps. All tickers here are invented; none is a real listing."""

from __future__ import annotations

import json
import math
from dataclasses import replace

import pytest
from hypothesis import given
from hypothesis import strategies as st

from quantdesk.cli import main
from quantdesk.pm.concentration import (
    CapPolicy,
    Holding,
    LookThrough,
    Portfolio,
    assess,
    check_buy,
    format_report,
    isin_check_digit_ok,
    policy_from_dict,
    portfolio_from_dict,
    with_buy,
)

TECH = "Information Technology"
HEALTH = "Health Care"
POLICY = CapPolicy(max_company=0.10, max_sector=0.30)

# A broad fund that holds 5% ZORB and 2% QIVT; sectors cover all of it.
WIDE = LookThrough(
    companies={"ZORB": 0.05, "QIVT": 0.02},
    sectors={TECH: 0.30, HEALTH: 0.20, "Energy": 0.10, "Other": 0.40},
)


def book(**kw: object) -> Portfolio:
    base: dict[str, object] = {
        "holdings": (
            Holding("WIDE", 6_000.0, "fund"),
            Holding("ZORB", 3_000.0, "company", TECH),
            Holding("PLNK", 500.0, "company", HEALTH),
        ),
        "cash": 500.0,
        "look_through": {"WIDE": WIDE},
    }
    base.update(kw)
    return Portfolio(**base)  # type: ignore[arg-type]


def exposure(report, kind, name):  # type: ignore[no-untyped-def]
    return next(e for e in report.exposures if e.kind == kind and e.name == name)


def test_company_exposure_adds_what_funds_hold() -> None:
    r = assess(book(), POLICY)
    zorb = exposure(r, "company", "ZORB")
    assert zorb.value == pytest.approx(3_000 + 6_000 * 0.05)
    assert zorb.share == pytest.approx(3_300 / 10_000)
    assert zorb.direct_value == 3_000
    assert zorb.status == "breach"
    # Held only through the fund: 120 of 10,000.
    assert exposure(r, "company", "QIVT").share == pytest.approx(0.012)


def test_sector_exposure_looks_through_funds() -> None:
    r = assess(book(), POLICY)
    tech = exposure(r, "sector", TECH)
    assert tech.value == pytest.approx(3_000 + 6_000 * 0.30)
    assert tech.status == "breach"
    assert exposure(r, "sector", HEALTH).value == pytest.approx(500 + 1_200)


def test_cash_counts_in_the_total() -> None:
    assert assess(book(), POLICY).total == pytest.approx(10_000)
    assert assess(book(cash=10_500.0), POLICY).total == pytest.approx(20_000)


def test_remedy_numbers_bring_share_exactly_to_cap() -> None:
    r = assess(book(), POLICY)
    rem = next(x for x in r.remedies if x.name == "ZORB")
    assert rem.excess == pytest.approx(3_300 - 1_000)
    # 3,300 / (10,000 + c) = 10%  =>  c = 23,000
    assert rem.new_cash_needed == pytest.approx(23_000)
    assert rem.trim_to_cap == pytest.approx(2_300)
    assert rem.trim_reaches_cap
    assert rem.months_at(400) == math.ceil(23_000 / 400)
    assert rem.months_at(0) is None


def test_trim_cannot_reach_cap_when_exposure_is_mostly_through_funds() -> None:
    lt = LookThrough(companies={"KRVX": 0.25}, sectors={TECH: 1.0})
    p = Portfolio(
        holdings=(Holding("NARW", 8_000.0, "fund"), Holding("KRVX", 200.0, "company", TECH)),
        cash=1_800.0,
        look_through={"NARW": lt},
    )
    rem = next(x for x in assess(p, POLICY).remedies if x.name == "KRVX")
    assert rem.excess == pytest.approx(2_200 - 1_000)
    assert rem.trim_to_cap == pytest.approx(200)
    assert not rem.trim_reaches_cap


def test_near_cap_warning() -> None:
    p = Portfolio(holdings=(Holding("PLNK", 950.0, "company", HEALTH),), cash=9_050.0)
    e = exposure(assess(p, POLICY), "company", "PLNK")
    assert e.status == "near"
    p2 = Portfolio(holdings=(Holding("PLNK", 800.0, "company", HEALTH),), cash=9_200.0)
    assert exposure(assess(p2, POLICY), "company", "PLNK").status == "ok"


def test_exactly_at_cap_is_not_a_breach() -> None:
    p = Portfolio(holdings=(Holding("PLNK", 1_000.0, "company", HEALTH),), cash=9_000.0)
    assert exposure(assess(p, POLICY), "company", "PLNK").status == "near"
    assert assess(p, POLICY).remedies == ()


def test_overrides_and_fund_and_other_caps() -> None:
    policy = CapPolicy(
        max_company=0.10,
        max_sector=0.30,
        max_fund=0.50,
        overrides={"ZORB": 0.40, "COINX": 0.03},
        sector_overrides={TECH: 0.60},
    )
    p = book(holdings=(*book().holdings, Holding("COINX", 500.0, "other", "Crypto")))
    r = assess(p, policy)
    assert exposure(r, "company", "ZORB").status == "ok"
    assert exposure(r, "sector", TECH).status == "ok"
    assert exposure(r, "fund", "WIDE").status == "breach"  # 6,000 / 10,500 > 50%
    assert exposure(r, "position", "COINX").status == "breach"
    assert exposure(r, "sector", "Crypto").status == "ok"


def test_funds_without_look_through_are_reported() -> None:
    r = assess(book(look_through={}), POLICY)
    assert r.funds_without_look_through == ("WIDE",)
    assert r.unattributed_sector_value == pytest.approx(6_000)
    assert "understated" in format_report(r)


def test_partial_sector_coverage_is_unattributed() -> None:
    lt = LookThrough(sectors={TECH: 0.6})
    r = assess(book(look_through={"WIDE": lt}), POLICY)
    assert r.unattributed_sector_value == pytest.approx(6_000 * 0.4)


@pytest.mark.parametrize(
    ("bad", "match"),
    [
        (book(holdings=(Holding("ZORB", 1.0, "company"), Holding("ZORB", 2.0, "company"))), "dup"),
        (book(holdings=(Holding("ZORB", -1.0, "company"),)), "non-negative"),
        (book(cash=-5.0), "cash"),
        (book(look_through={"WIDE": LookThrough(sectors={TECH: 0.7, HEALTH: 0.7})}), "sum"),
        (book(look_through={"WIDE": LookThrough(companies={"A": 1.5})}), r"\[-1, 1\]"),
        (Portfolio(holdings=(), cash=0.0), "positive"),
    ],
)
def test_bad_input_is_rejected(bad: Portfolio, match: str) -> None:
    with pytest.raises(ValueError, match=match):
        assess(bad, POLICY)


@pytest.mark.parametrize("cap", [0.0, -0.1, 1.5, float("nan")])
def test_bad_caps_are_rejected(cap: float) -> None:
    with pytest.raises(ValueError):
        CapPolicy(max_company=cap, max_sector=0.3)


def test_buy_of_an_overweight_is_blocked() -> None:
    res = check_buy(book(), POLICY, Holding("ZORB", 100.0, "company", TECH))
    assert not res.allowed
    assert any("ZORB" in r for r in res.reasons)


def test_buy_that_dilutes_an_overweight_passes() -> None:
    # New money into the broad fund: ZORB's share falls (5% < its 33% share).
    res = check_buy(book(), POLICY, Holding("WIDE", 1_000.0, "fund"))
    assert res.allowed, res.reasons


def test_buy_that_creates_a_new_breach_is_blocked() -> None:
    p = Portfolio(holdings=(Holding("PLNK", 500.0, "company", HEALTH),), cash=9_500.0)
    res = check_buy(p, POLICY, Holding("PLNK", 1_000.0, "company"), from_cash=True)
    assert not res.allowed


def test_buy_from_cash_keeps_the_total() -> None:
    after = with_buy(book(), Holding("PLNK", 200.0, "company", HEALTH), from_cash=True)
    assert after.total == pytest.approx(book().total)
    assert after.cash == pytest.approx(300.0)
    with pytest.raises(ValueError, match="cash"):
        with_buy(book(), Holding("PLNK", 900.0, "company"), from_cash=True)
    with pytest.raises(ValueError, match="kind"):
        with_buy(book(), Holding("PLNK", 10.0, "fund"))


def test_format_report_lists_breaches_and_months() -> None:
    text = format_report(assess(book(), POLICY), monthly_contribution=400)
    assert "BREACH" in text and "ZORB" in text
    assert "58 months" in text  # 23,000 / 400 rounded up
    assert "nothing is ordered" in text


def test_clean_portfolio_report() -> None:
    p = Portfolio(holdings=(Holding("PLNK", 100.0, "company", HEALTH),), cash=9_900.0)
    assert "No exposure" in format_report(assess(p, POLICY))


def test_json_round_trip_and_cli(tmp_path, capsys) -> None:  # type: ignore[no-untyped-def]
    pf = {
        "cash": 500,
        "holdings": [
            {"symbol": "WIDE", "kind": "fund", "value": 6000},
            {"symbol": "ZORB", "kind": "company", "sector": TECH, "value": 3000},
            {"symbol": "PLNK", "kind": "company", "sector": HEALTH, "value": 500},
        ],
        "look_through": {
            "WIDE": {"companies": dict(WIDE.companies), "sectors": dict(WIDE.sectors)}
        },
    }
    caps = {"max_company": 0.10, "max_sector": 0.30}
    assert assess(portfolio_from_dict(pf), policy_from_dict(caps)) == assess(book(), POLICY)
    (tmp_path / "p.json").write_text(json.dumps(pf))
    (tmp_path / "c.json").write_text(json.dumps(caps))
    assert main(["caps", str(tmp_path / "p.json"), str(tmp_path / "c.json")]) == 0
    assert "ZORB" in capsys.readouterr().out
    (tmp_path / "e.json").write_text(json.dumps({"cash": 0, "holdings": []}))
    assert main(["caps", str(tmp_path / "e.json"), str(tmp_path / "c.json")]) == 2
    assert "invalid input" in capsys.readouterr().err
    with pytest.raises(ValueError, match="kind"):
        portfolio_from_dict({"holdings": [{"symbol": "X", "kind": "bond", "value": 1}]})


# --- Properties ---------------------------------------------------------------------

values = st.floats(min_value=1.0, max_value=1e6, allow_nan=False)
fracs = st.floats(min_value=0.0, max_value=1.0, allow_nan=False)


@given(direct=values, fund=values, cash=values, w=fracs, cap=st.floats(0.01, 0.5))
def test_remedies_land_on_the_cap(
    direct: float, fund: float, cash: float, w: float, cap: float
) -> None:
    lt = LookThrough(companies={"ZORB": w}, sectors={TECH: 1.0})
    p = Portfolio(
        holdings=(Holding("FND", fund, "fund"), Holding("ZORB", direct, "company", TECH)),
        cash=cash,
        look_through={"FND": lt},
    )
    policy = CapPolicy(max_company=cap, max_sector=1.0)
    rem = next((r for r in assess(p, policy).remedies if r.name == "ZORB"), None)
    if rem is None:
        return
    # Dilution: add the new cash as cash, the share lands on the cap.
    diluted = Portfolio(p.holdings, cash + rem.new_cash_needed, p.look_through)
    assert exposure(assess(diluted, policy), "company", "ZORB").share == pytest.approx(cap)
    # Trimming: sell the direct holding, proceeds kept as cash.
    trimmed = Portfolio(
        (p.holdings[0], Holding("ZORB", direct - rem.trim_to_cap, "company", TECH)),
        cash + rem.trim_to_cap,
        p.look_through,
    )
    share = exposure(assess(trimmed, policy), "company", "ZORB").share
    if rem.trim_reaches_cap:
        assert share == pytest.approx(cap)
    else:
        assert share > cap


@given(a=values, b=values, wa=fracs, extra=fracs)
def test_looking_through_equals_holding_directly(
    a: float, b: float, wa: float, extra: float
) -> None:
    """A fund looked through gives the same exposures as owning its contents."""
    ws = wa + (1 - wa) * extra  # the company's sector is at least as big as the company
    lt = LookThrough(companies={"ZORB": wa}, sectors={TECH: ws, "Other": 1 - ws})
    via_fund = Portfolio((Holding("FND", a, "fund"),), cash=b, look_through={"FND": lt})
    direct = Portfolio(
        (
            Holding("ZORB", a * wa, "company", TECH),
            Holding("REST", a * (ws - wa), "other", TECH),
            Holding("ELSE", a * (1 - ws), "other", "Other"),
        ),
        cash=b,
    )
    policy = CapPolicy(max_company=0.5, max_sector=0.5)
    r1, r2 = assess(via_fund, policy), assess(direct, policy)
    for kind, name in (("company", "ZORB"), ("sector", TECH), ("sector", "Other")):
        assert exposure(r1, kind, name).value == pytest.approx(exposure(r2, kind, name).value)
    assert r1.total == pytest.approx(r2.total)


# --- Buy check: same verdict however the money is booked ----------------------------

# One stock far above its cap, a broad fund that holds a sliver of it, some cash.
BIG = LookThrough(
    companies={"ZORB": 0.005, "QIVT": 0.07},
    sectors={"Communication Services": 0.09, TECH: 0.33, "Other": 0.58},
)


def overweight_book() -> Portfolio:
    return Portfolio(
        holdings=(
            Holding("ZORB", 41_000.0, "company", "Communication Services"),
            Holding("BROAD", 49_000.0, "fund"),
        ),
        cash=10_000.0,
        look_through={"BROAD": BIG},
    )


@pytest.mark.parametrize("from_cash", [False, True])
def test_broad_fund_buy_passes_however_the_cash_is_booked(from_cash: bool) -> None:
    # From cash, ZORB's share rises from 41.24% to 41.25%; with new money it falls.
    # Either way the fund holds 0.5% ZORB, far below its cap, so it is not "buying more".
    res = check_buy(overweight_book(), POLICY, Holding("BROAD", 350.0, "fund"), from_cash)
    assert res.allowed, res.reasons


@pytest.mark.parametrize("from_cash", [False, True])
def test_buying_the_overweight_itself_is_blocked_either_way(from_cash: bool) -> None:
    res = check_buy(
        overweight_book(), POLICY, Holding("ZORB", 350.0, "company"), from_cash=from_cash
    )
    assert not res.allowed
    assert any("already above its cap" in r and "ZORB" in r for r in res.reasons)


def test_fund_more_concentrated_than_a_breached_sector_cap_is_blocked() -> None:
    # Communication Services is at 45% against a 30% cap; this fund is 60% in it.
    lt = LookThrough(sectors={"Communication Services": 0.6, "Other": 0.4})
    p = replace(overweight_book(), look_through={"BROAD": BIG, "MEDIA": lt})
    res = check_buy(p, POLICY, Holding("MEDIA", 1_000.0, "fund"), from_cash=True)
    assert not res.allowed
    assert any("sector Communication Services" in r for r in res.reasons)


def test_buy_check_blocks_what_it_cannot_see() -> None:
    p = overweight_book()
    no_lt = check_buy(p, POLICY, Holding("NEWF", 500.0, "fund"), from_cash=True)
    assert not no_lt.allowed and "no look-through" in no_lt.reasons[0]
    no_sector = check_buy(p, POLICY, Holding("PLNK", 500.0, "company"), from_cash=True)
    assert not no_sector.allowed and "no sector" in no_sector.reasons[0]


def test_buy_of_a_new_symbol_under_its_cap_passes() -> None:
    res = check_buy(book(), POLICY, Holding("NEWCO", 300.0, "company", "Energy"))
    assert res.allowed, res.reasons
    after = with_buy(book(), Holding("newco ", 300.0, "company", "energy"))
    assert after.holdings[-1].symbol == "newco "  # appended as given; normalised on use
    assert check_buy(book(), POLICY, Holding("newco ", 300.0, "company", "energy")).allowed


def test_with_buy_rejects_bad_amounts() -> None:
    for amount in (0.0, -1.0, float("nan"), float("inf")):
        with pytest.raises(ValueError, match="positive"):
            with_buy(book(), Holding("PLNK", amount, "company"))


# --- Identifiers, sectors and fact-sheet data ----------------------------------------


def test_keys_are_trimmed_and_upper_cased() -> None:
    lt = LookThrough(companies={"zz0000000016 ": 0.10}, sectors={TECH: 1.0})
    p = Portfolio(
        holdings=(
            Holding("ZZ0000000016", 500.0, "company", " information technology "),
            Holding("fnd", 5_000.0, "fund"),
        ),
        cash=4_500.0,
        look_through={"FND": lt},
    )
    r = assess(p, POLICY)
    assert exposure(r, "company", "ZZ0000000016").value == pytest.approx(1_000)
    assert exposure(r, "sector", TECH).value == pytest.approx(5_500)
    assert r.funds_without_look_through == ()


def test_isin_with_a_wrong_check_digit_is_rejected() -> None:
    p = Portfolio(holdings=(Holding("ZZ0000000017", 1.0, "company", TECH),), cash=1.0)
    with pytest.raises(ValueError, match="check digit"):
        assess(p, POLICY)


def test_aliases_count_two_share_classes_as_one_company() -> None:
    lt = LookThrough(companies={"ZZ0000000016": 0.03, "ZZ0000000024": 0.03}, sectors={TECH: 1.0})
    p = Portfolio(
        holdings=(Holding("FND", 10_000.0, "fund"),),
        look_through={"FND": lt},
        aliases={"ZZ0000000024": "ZZ0000000016"},
    )
    r = assess(p, POLICY)
    assert exposure(r, "company", "ZZ0000000016").share == pytest.approx(0.06)
    assert not any(e.name == "ZZ0000000024" for e in r.exposures)


def test_mixed_identifiers_are_noted() -> None:
    lt = LookThrough(companies={"ZZ0000000016": 0.05}, sectors={TECH: 1.0})
    p = Portfolio(
        holdings=(Holding("FND", 9_000.0, "fund"), Holding("ZORB", 500.0, "company", TECH)),
        cash=500.0,
        look_through={"FND": lt},
    )
    text = format_report(assess(p, POLICY))
    assert "partly by ISIN" in text and "ZORB" in text


def test_unknown_sector_names_are_rejected() -> None:
    p = Portfolio(holdings=(Holding("ZORB", 1.0, "company", "Telecommunications"),), cash=1.0)
    with pytest.raises(ValueError, match="unknown sector"):
        assess(p, POLICY)
    with pytest.raises(ValueError, match="unknown sector"):
        CapPolicy(max_company=0.1, max_sector=0.3, sector_overrides={"Tech stuff": 0.5})


def test_fact_sheet_rounding_is_scaled_and_noted() -> None:
    lt = LookThrough(sectors={TECH: 0.603, HEALTH: 0.4})  # 100.3%
    r = assess(book(look_through={"WIDE": lt}), POLICY)
    assert exposure(r, "sector", HEALTH).value == pytest.approx(500 + 6_000 * 0.4 / 1.003)
    assert r.unattributed_sector_value == pytest.approx(0.0, abs=1e-6)
    assert any("scaled to 100%" in n for n in r.notes)
    too_much = LookThrough(sectors={TECH: 0.62, HEALTH: 0.4})  # 102%
    with pytest.raises(ValueError, match="rounding"):
        assess(book(look_through={"WIDE": too_much}), POLICY)


def test_negative_fact_sheet_lines_are_dropped_and_noted() -> None:
    lt = LookThrough(sectors={TECH: 0.7, HEALTH: 0.32, "Other": -0.02})
    r = assess(book(look_through={"WIDE": lt}), POLICY)
    assert any("negative" in n for n in r.notes)
    assert "Data notes" in format_report(r)


def test_company_without_sector_is_unattributed() -> None:
    p = Portfolio(holdings=(Holding("ZORB", 400.0, "company"),), cash=600.0)
    r = assess(p, POLICY)
    assert r.unattributed_sector_value == pytest.approx(400)
    assert "no sector assigned: 40.00%" in format_report(r)


# --- Report, policy and JSON ---------------------------------------------------------


def test_breaches_and_warnings_properties() -> None:
    r = assess(book(), POLICY)
    assert {e.name for e in r.breaches} >= {"ZORB", TECH}
    assert all(e.status == "near" for e in r.warnings)


def test_report_says_remedies_are_not_additive_and_flags_short_trims() -> None:
    lt = LookThrough(companies={"KRVX": 0.25}, sectors={TECH: 1.0})
    p = Portfolio(
        holdings=(Holding("NARW", 8_000.0, "fund"), Holding("KRVX", 200.0, "company", TECH)),
        cash=1_800.0,
        look_through={"NARW": lt},
    )
    text = format_report(assess(p, POLICY))
    assert "do not add them up" in text
    assert "not enough on its own" in text


def test_looser_overrides_are_shown_first() -> None:
    policy = CapPolicy(max_company=0.10, max_sector=0.30, overrides={"zorb": 0.45})
    r = assess(book(), policy)
    assert exposure(r, "company", "ZORB").cap == 0.45
    text = format_report(r)
    assert text.splitlines()[2].startswith("Note: Overrides looser than the default cap")
    assert "ZORB 45.00%" in text


def test_tighter_overrides_are_not_flagged() -> None:
    policy = CapPolicy(max_company=0.10, max_sector=0.30, overrides={"ZORB": 0.05})
    assert not any("looser" in n for n in assess(book(), policy).notes)


@pytest.mark.parametrize("warn_at", [0.0, 1.5, float("nan")])
def test_bad_warn_level_is_rejected(warn_at: float) -> None:
    with pytest.raises(ValueError, match="warn_at"):
        CapPolicy(max_company=0.1, max_sector=0.3, warn_at=warn_at)


def test_unknown_kind_is_rejected() -> None:
    bad = book(holdings=(Holding("ZORB", 1.0, "bond"),))  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="kind"):
        assess(bad, POLICY)


@pytest.mark.parametrize(
    ("pf", "match"),
    [
        ({"holdings": [], "cash": 1, "holding": []}, "unknown key"),
        ({"holdings": [{"symbol": "X", "kind": "company", "value": 1, "secter": "A"}]}, "unknown"),
        ({"holdings": ["X"]}, "JSON object"),
        ({"holdings": {"X": 1}}, "list"),
        ({"holdings": [{"symbol": "X", "kind": "company"}]}, "missing 'value'"),
        ({"holdings": [{"symbol": "X", "kind": "company", "value": True}]}, "number"),
        ({"look_through": {"F": {"companies": ["A"]}}}, "companies must be"),
        ({"look_through": {"F": {"company": {}}}}, "unknown key"),
        ({"look_through": []}, "object"),
    ],
)
def test_bad_portfolio_json_is_rejected(pf: dict[str, object], match: str) -> None:
    with pytest.raises(ValueError, match=match):
        portfolio_from_dict(pf)


@pytest.mark.parametrize(
    ("caps", "match"),
    [
        ({"max_company": 0.1, "max_sector": 0.3, "sector_override": {}}, "unknown key"),
        ({"max_companies": 0.1, "max_sector": 0.3}, "unknown key"),
        ({"max_sector": 0.3}, "missing 'max_company'"),
        ({"max_company": 0.1, "max_sector": 0.3, "overrides": [0.2]}, "overrides must be"),
    ],
)
def test_bad_caps_json_is_rejected(caps: dict[str, object], match: str) -> None:
    with pytest.raises(ValueError, match=match):
        policy_from_dict(caps)


def test_template_style_extra_fields_are_accepted() -> None:
    pf = {
        "as_of": "2026-12-01",
        "base_currency": "EUR",
        "cash": 100,
        "aliases": {},
        "holdings": [
            {
                "symbol": "ZZ0000000016",
                "name": "Zorb",
                "kind": "company",
                "sector": TECH,
                "value": 10,
            },
        ],
        "look_through": {},
    }
    assert portfolio_from_dict(pf).total == 110


# --- New cash into a named fund ------------------------------------------------------


def test_new_cash_via_a_fund_counts_what_the_fund_holds() -> None:
    r = assess(overweight_book(), POLICY, via="broad")
    rem = next(x for x in r.remedies if x.name == "ZORB")
    total = 100_000.0
    value = 41_000 + 49_000 * 0.005
    assert rem.via == "BROAD"
    assert rem.new_cash_via == pytest.approx((value - 0.10 * total) / (0.10 - 0.005))
    assert rem.new_cash_via > rem.new_cash_needed
    # Putting that cash into the fund lands the share on the cap.
    p = with_buy(overweight_book(), Holding("BROAD", rem.new_cash_via, "fund"))
    assert exposure(assess(p, POLICY), "company", "ZORB").share == pytest.approx(0.10)
    text = format_report(r, monthly_contribution=350)
    assert "Into BROAD:" in text


def test_new_cash_via_a_fund_that_holds_the_cap_itself_is_never() -> None:
    lt = LookThrough(sectors={"Communication Services": 0.5, "Other": 0.5})
    p = replace(overweight_book(), look_through={"BROAD": lt})
    r = assess(p, POLICY, via="BROAD")
    rem = next(x for x in r.remedies if x.name == "Communication Services")
    assert rem.new_cash_via == math.inf
    assert rem.months_at(350, rem.new_cash_via) is None
    assert "never" in format_report(r, 350)


def test_via_needs_look_through() -> None:
    with pytest.raises(ValueError, match="no look-through"):
        assess(overweight_book(), POLICY, via="NOPE")


def test_cli_rejects_bad_monthly_and_bad_files(tmp_path, capsys) -> None:  # type: ignore[no-untyped-def]
    caps = tmp_path / "c.json"
    caps.write_text(json.dumps({"max_company": 0.10, "max_sector": 0.30}))
    pf = tmp_path / "p.json"
    pf.write_text(json.dumps({"cash": 10, "holdings": [["not", "an", "object"]]}))
    assert main(["caps", str(pf), str(caps)]) == 2
    assert "invalid input" in capsys.readouterr().err
    for monthly in ("-5", "0", "abc"):
        with pytest.raises(SystemExit):
            main(["caps", str(pf), str(caps), "--monthly", monthly])
    good = {
        "cash": 10_000,
        "holdings": [
            {
                "symbol": "ZORB",
                "kind": "company",
                "sector": "Communication Services",
                "value": 41_000,
            },
            {"symbol": "BROAD", "kind": "fund", "value": 49_000},
        ],
        "look_through": {"BROAD": {"companies": dict(BIG.companies), "sectors": dict(BIG.sectors)}},
    }
    pf.write_text(json.dumps(good))
    assert main(["caps", str(pf), str(caps), "--monthly", "350", "--via", "BROAD"]) == 0
    assert "Into BROAD" in capsys.readouterr().out


@given(payload=st.text(alphabet="ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789", min_size=9, max_size=9))
def test_exactly_one_check_digit_fits_any_isin_payload(payload: str) -> None:
    fits = [d for d in "0123456789" if isin_check_digit_ok("ZZ" + payload + d)]
    assert len(fits) == 1


def test_empty_and_colliding_symbols_are_rejected() -> None:
    with pytest.raises(ValueError, match="empty"):
        assess(Portfolio(holdings=(Holding("  ", 1.0, "company", TECH),), cash=1.0), POLICY)
    twins = (Holding("zorb", 1.0, "company", TECH), Holding("ZORB ", 1.0, "company", TECH))
    with pytest.raises(ValueError, match="after normalising"):
        assess(Portfolio(holdings=twins, cash=1.0), POLICY)
    with pytest.raises(ValueError, match="aliases must be"):
        portfolio_from_dict({"holdings": [], "cash": 1, "aliases": ["A"]})


def test_fund_and_position_caps_with_via_and_buy_check() -> None:
    policy = CapPolicy(max_company=0.10, max_sector=0.30, max_fund=0.50, overrides={"COINX": 0.03})
    p = book(holdings=(*book().holdings, Holding("COINX", 500.0, "other", "Crypto")))
    r = assess(p, policy, via="WIDE")
    fund = next(x for x in r.remedies if x.kind == "fund")
    assert fund.new_cash_via == math.inf  # buying the fund cannot dilute the fund
    coin = next(x for x in r.remedies if x.kind == "position")
    assert coin.new_cash_via == pytest.approx(coin.excess / 0.03)
    res = check_buy(p, policy, Holding("WIDE", 100.0, "fund"), from_cash=True)
    assert not res.allowed and any("fund WIDE" in x for x in res.reasons)
