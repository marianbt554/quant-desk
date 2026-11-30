"""Render the crash-brake study as Markdown and JSON."""

from __future__ import annotations

import json
import math
from dataclasses import asdict
from pathlib import Path
from typing import Any

import pandas as pd

from quantdesk.lab.brake_study import (
    BOOTSTRAP_MIN_SHARE,
    BOOTSTRAP_PATHS,
    MAX_COST_GAP,
    PRIMARY,
    REBALANCE_BAND,
    STUDY,
    Measures,
    PassBar,
    PeriodReport,
    compare,
    required_drawdown,
)


def _pct(x: float) -> str:
    return "n/a" if math.isnan(x) else f"{x * 100 + 0.0:.1f}%"


def _yes(flag: bool) -> str:
    return "yes" if flag else "**no**"


def _row(name: str, m: Measures, extra: str = "") -> str:
    return (
        f"| {name} | {_pct(m.avg_equity)} | {_pct(m.cagr)} | {_pct(m.after_tax_cagr)} "
        f"| {m.sharpe:.2f} | {_pct(m.max_drawdown)} | {_pct(m.cvar_12m)} "
        f"| {m.under_water_months} | {m.trades_per_year:.1f} | {extra} |"
    )


def period_markdown(p: PeriodReport) -> list[str]:
    n = p.buy_and_hold.n_months
    lines = [
        f"## Period {p.period}: {p.start:%Y-%m} to {p.end:%Y-%m} ({n} months)",
        "",
        "| | Avg equity | CAGR | After-tax | Sharpe | Worst DD | CVaR 12m | Months under water "
        "| Trades/yr | DSR |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
        _row("Buy-and-hold (100% equity)", p.buy_and_hold),
    ]
    for t in p.trials:
        label = f"**{t.name}** (primary)" if t.name == PRIMARY.name else t.name
        lines.append(_row(label, t.brake, f"{t.deflated_sharpe:.2f}"))
        lines.append(_row(f"static mix for {t.name} ({_pct(t.static_share)} equity)", t.static))
    lines += [
        f"| T-bills | 0% | | {_pct(p.cash_cagr)} | | | | | | |",
        "",
        "Each trial against its own static mix (same average equity, never timed), and the "
        "drawdown cut against buy-and-hold scaled to the braked share (condition 5). Only "
        "the primary's row counts for the bar; ties within 0.1 points fail.",
        "",
        "| Trial | 1. DD below static | 2. CVaR better | 3. Under water not longer "
        "| 4. Cost within 0.5 pt | 5. DD cut vs buy-and-hold |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for t in p.trials:
        share = float(t.spec["braked_share"])
        c = compare(t, p.buy_and_hold, share)
        need = required_drawdown(p.buy_and_hold.max_drawdown, share)
        lines.append(
            f"| {t.name} | {_yes(c['c1'])} ({_pct(t.brake.max_drawdown)} vs "
            f"{_pct(t.static.max_drawdown)}) | {_yes(c['c2'])} ({_pct(t.brake.cvar_12m)} vs "
            f"{_pct(t.static.cvar_12m)}) | {_yes(c['c3'])} ({t.brake.under_water_months} vs "
            f"{t.static.under_water_months}) | {_yes(c['c4'])} ({_pct(t.brake.after_tax_cagr)} "
            f"vs {_pct(t.static.after_tax_cagr)}) | {_yes(c['c5'])} (needs {_pct(need)} or "
            "better) |"
        )
    lines.append("")
    if p.bootstrap is not None:
        share, mb, ms = p.bootstrap
        lines += [
            "Block bootstrap of the primary and its static mix "
            f"({BOOTSTRAP_PATHS:,} histories, blocks of about 12 months, same blocks for "
            "both): the brake's worst drawdown was below "
            f"the static mix's in **{share * 100:.0f}%** of histories (condition 6 needs "
            f"{BOOTSTRAP_MIN_SHARE * 100:.0f}%). Median worst drawdown: brake {_pct(mb)}, "
            f"static mix {_pct(ms)}.",
            "",
        ]
    if p.crashes:
        lines += [
            "| Fall (diagnostic) | Primary brake | Its static mix | Buy-and-hold |",
            "| --- | --- | --- | --- |",
        ]
        for cr in p.crashes:
            lines.append(
                f"| {cr.name} ({cr.start} to {cr.end}) | {_pct(cr.brake)} | {_pct(cr.static)} "
                f"| {_pct(cr.buy_and_hold)} |"
            )
        lines.append("")
    s = p.sensitivity
    lines += [
        f"Sensitivity, {s['case']}: primary after-tax {_pct(s['brake_after_tax_cagr'])} "
        f"against {_pct(s['static_after_tax_cagr'])} for its static mix; worst drawdown "
        f"{_pct(s['brake_max_drawdown'])} against {_pct(s['static_max_drawdown'])}.",
        "",
        "Data: "
        + "; ".join(
            f"`{k}` {v} (hash `{p.data_hashes.get(k, '?')}`)" for k, v in p.sources.items()
        ),
        "",
    ]
    return lines


def to_markdown(a: PeriodReport, b: PeriodReport, bar: PassBar, code_hash: str) -> str:
    verdict = "PASS" if bar.passed else "FAIL"
    lines = [
        f"# Crash brake study: {verdict}",
        "",
        "Pre-registration: [PREREGISTRATION.md](../PREREGISTRATION.md) (with Amendment 1). "
        "One run, under the lock in `result.json`. Monthly, US dollars, start capital "
        f"10,000. Both the brake and the static mix rebalance only when the equity weight "
        f"is more than {REBALANCE_BAND * 100:.0f} points off target; a signal change is "
        "always traded. *CAGR* is after costs and each December's tax; *after-tax* also "
        "sells everything at the end and pays the tax (condition 4 uses it). Drawdown, "
        "CVaR (average of the worst 5% of rolling 12-month returns) and time under water "
        "are on month-end values. Sharpe is on returns in excess of T-bills. DSR is the "
        "deflated Sharpe over the five trials of the period (above zero, not a test of "
        f"the brake). Rule code hash `{code_hash}`.",
        "",
        f"## Pass bar (primary `{PRIMARY.name}`)",
        "",
        "Period A:",
        "",
        f"1. Worst drawdown below the static mix's: {_yes(bar.c1_drawdown_below_static)}",
        f"2. 12-month CVaR better than the static mix's: {_yes(bar.c2_cvar_better_than_static)}",
        f"3. Longest time under water no longer: {_yes(bar.c3_under_water_not_longer)}",
        f"4. After-tax CAGR at most {MAX_COST_GAP * 100:.1f} points below the static mix's: "
        f"{_yes(bar.c4_cost_within_half_point)}",
        "5. Worst drawdown shallower than buy-and-hold's by at least a third of the braked "
        f"share times buy-and-hold's: {_yes(bar.c5_drawdown_cut_vs_buy_and_hold)}",
        f"6. Bootstrap: drawdown below the static mix's in at least "
        f"{BOOTSTRAP_MIN_SHARE * 100:.0f}% of histories: {_yes(bar.c6_bootstrap_drawdown_share)}",
        "",
        "Period B (second use, can only stop a pass):",
        "",
        f"1. Worst drawdown below the static mix's: {_yes(bar.b1_drawdown_below_static)}",
        f"2. 12-month CVaR better than the static mix's: {_yes(bar.b2_cvar_better_than_static)}",
        "",
        *period_markdown(a),
        *period_markdown(b),
    ]
    return "\n".join(lines)


def _clean(x: Any) -> Any:
    if isinstance(x, float) and not math.isfinite(x):
        return None
    if isinstance(x, dict):
        return {k: _clean(v) for k, v in x.items()}
    if isinstance(x, list | tuple):
        return [_clean(v) for v in x]
    return x


def period_json(p: PeriodReport) -> dict[str, Any]:
    return {
        "period": p.period,
        "start": f"{p.start:%Y-%m}",
        "end": f"{p.end:%Y-%m}",
        "buy_and_hold": asdict(p.buy_and_hold),
        "cash_after_tax_cagr": p.cash_cagr,
        "trials": [asdict(t) for t in p.trials],
        "bootstrap": None
        if p.bootstrap is None
        else dict(
            zip(
                ("share_below_static", "brake_median_dd", "static_median_dd"),
                p.bootstrap,
                strict=True,
            )
        ),
        "crashes": [asdict(c) for c in p.crashes],
        "sensitivity": p.sensitivity,
        "data_hashes": p.data_hashes,
        "sources": p.sources,
    }


def write(a: PeriodReport, b: PeriodReport, bar: PassBar, code_hash: str, out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "report.md").write_text(to_markdown(a, b, bar, code_hash))
    payload = {
        "study": STUDY,
        "rule_code_hash": code_hash,
        "pass_bar": {**asdict(bar), "period_a": bar.period_a, "passed": bar.passed},
        "A": period_json(a),
        "B": period_json(b),
    }
    text = json.dumps(_clean(payload), indent=2, sort_keys=True, allow_nan=False, default=str)
    (out_dir / "metrics.json").write_text(text + "\n")
    for p in (a, b):
        eq = p.equity.copy()
        eq["tbill_return"] = p.cash
        eq.index = pd.DatetimeIndex(eq.index).strftime("%Y-%m-%d")
        eq.to_csv(out_dir / f"equity_{p.period}.csv", float_format="%.10f")
