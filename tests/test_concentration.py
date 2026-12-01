"""Concentration caps. All tickers here are invented; none is a real listing."""

from __future__ import annotations

import json
import math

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
    policy_from_dict,
    portfolio_from_dict,
    with_buy,
)

POLICY = CapPolicy(max_company=0.10, max_sector=0.30)

# A broad fund that holds 5% ZORB and 2% QIVT; sectors cover all of it.
WIDE = LookThrough(
    companies={"ZORB": 0.05, "QIVT": 0.02},
    sectors={"Tech": 0.30, "Health": 0.20, "Energy": 0.10, "Other": 0.40},
)


def book(**kw: object) -> Portfolio:
    base: dict[str, object] = {
        "holdings": (
            Holding("WIDE", 6_000.0, "fund"),
            Holding("ZORB", 3_000.0, "company", "Tech"),
            Holding("PLNK", 500.0, "company", "Health"),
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
    tech = exposure(r, "sector", "Tech")
    assert tech.value == pytest.approx(3_000 + 6_000 * 0.30)
    assert tech.status == "breach"
    assert exposure(r, "sector", "Health").value == pytest.approx(500 + 1_200)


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
    lt = LookThrough(companies={"KRVX": 0.25}, sectors={"Tech": 1.0})
    p = Portfolio(
        holdings=(Holding("NARW", 8_000.0, "fund"), Holding("KRVX", 200.0, "company", "Tech")),
        cash=1_800.0,
        look_through={"NARW": lt},
    )
    rem = next(x for x in assess(p, POLICY).remedies if x.name == "KRVX")
    assert rem.excess == pytest.approx(2_200 - 1_000)
    assert rem.trim_to_cap == pytest.approx(200)
    assert not rem.trim_reaches_cap


def test_near_cap_warning() -> None:
    p = Portfolio(holdings=(Holding("PLNK", 950.0, "company", "Health"),), cash=9_050.0)
    e = exposure(assess(p, POLICY), "company", "PLNK")
    assert e.status == "near"
    p2 = Portfolio(holdings=(Holding("PLNK", 800.0, "company", "Health"),), cash=9_200.0)
    assert exposure(assess(p2, POLICY), "company", "PLNK").status == "ok"


def test_exactly_at_cap_is_not_a_breach() -> None:
    p = Portfolio(holdings=(Holding("PLNK", 1_000.0, "company", "Health"),), cash=9_000.0)
    assert exposure(assess(p, POLICY), "company", "PLNK").status == "near"
    assert assess(p, POLICY).remedies == ()


def test_overrides_and_fund_and_other_caps() -> None:
    policy = CapPolicy(
        max_company=0.10,
        max_sector=0.30,
        max_fund=0.50,
        overrides={"ZORB": 0.40, "COINX": 0.03},
        sector_overrides={"Tech": 0.60},
    )
    p = book(holdings=(*book().holdings, Holding("COINX", 500.0, "other", "Crypto")))
    r = assess(p, policy)
    assert exposure(r, "company", "ZORB").status == "ok"
    assert exposure(r, "sector", "Tech").status == "ok"
    assert exposure(r, "fund", "WIDE").status == "breach"  # 6,000 / 10,500 > 50%
    assert exposure(r, "position", "COINX").status == "breach"
    assert exposure(r, "sector", "Crypto").status == "ok"


def test_funds_without_look_through_are_reported() -> None:
    r = assess(book(look_through={}), POLICY)
    assert r.funds_without_look_through == ("WIDE",)
    assert r.unattributed_sector_value == pytest.approx(6_000)
    assert "understated" in format_report(r)


def test_partial_sector_coverage_is_unattributed() -> None:
    lt = LookThrough(sectors={"Tech": 0.6})
    r = assess(book(look_through={"WIDE": lt}), POLICY)
    assert r.unattributed_sector_value == pytest.approx(6_000 * 0.4)


@pytest.mark.parametrize(
    ("bad", "match"),
    [
        (book(holdings=(Holding("ZORB", 1.0, "company"), Holding("ZORB", 2.0, "company"))), "dup"),
        (book(holdings=(Holding("ZORB", -1.0, "company"),)), "non-negative"),
        (book(cash=-5.0), "cash"),
        (book(look_through={"WIDE": LookThrough(sectors={"A": 0.7, "B": 0.7})}), "sum"),
        (book(look_through={"WIDE": LookThrough(companies={"A": 1.5})}), r"\[0, 1\]"),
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
    res = check_buy(book(), POLICY, Holding("ZORB", 100.0, "company", "Tech"))
    assert not res.allowed
    assert any("ZORB" in r for r in res.reasons)


def test_buy_that_dilutes_an_overweight_passes() -> None:
    # New money into the broad fund: ZORB's share falls (5% < its 33% share).
    res = check_buy(book(), POLICY, Holding("WIDE", 1_000.0, "fund"))
    assert res.allowed, res.reasons


def test_buy_that_creates_a_new_breach_is_blocked() -> None:
    p = Portfolio(holdings=(Holding("PLNK", 500.0, "company", "Health"),), cash=9_500.0)
    res = check_buy(p, POLICY, Holding("PLNK", 1_000.0, "company"), from_cash=True)
    assert not res.allowed


def test_buy_from_cash_keeps_the_total() -> None:
    after = with_buy(book(), Holding("PLNK", 200.0, "company", "Health"), from_cash=True)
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
    p = Portfolio(holdings=(Holding("PLNK", 100.0, "company", "Health"),), cash=9_900.0)
    assert "No exposure" in format_report(assess(p, POLICY))


def test_json_round_trip_and_cli(tmp_path, capsys) -> None:  # type: ignore[no-untyped-def]
    pf = {
        "cash": 500,
        "holdings": [
            {"symbol": "WIDE", "kind": "fund", "value": 6000},
            {"symbol": "ZORB", "kind": "company", "sector": "Tech", "value": 3000},
            {"symbol": "PLNK", "kind": "company", "sector": "Health", "value": 500},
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
    lt = LookThrough(companies={"ZORB": w}, sectors={"Tech": 1.0})
    p = Portfolio(
        holdings=(Holding("FND", fund, "fund"), Holding("ZORB", direct, "company", "Tech")),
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
        (p.holdings[0], Holding("ZORB", direct - rem.trim_to_cap, "company", "Tech")),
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
    lt = LookThrough(companies={"ZORB": wa}, sectors={"Tech": ws, "Other": 1 - ws})
    via_fund = Portfolio((Holding("FND", a, "fund"),), cash=b, look_through={"FND": lt})
    direct = Portfolio(
        (
            Holding("ZORB", a * wa, "company", "Tech"),
            Holding("REST", a * (ws - wa), "other", "Tech"),
            Holding("ELSE", a * (1 - ws), "other", "Other"),
        ),
        cash=b,
    )
    policy = CapPolicy(max_company=0.5, max_sector=0.5)
    r1, r2 = assess(via_fund, policy), assess(direct, policy)
    for kind, name in (("company", "ZORB"), ("sector", "Tech"), ("sector", "Other")):
        assert exposure(r1, kind, name).value == pytest.approx(exposure(r2, kind, name).value)
    assert r1.total == pytest.approx(r2.total)
