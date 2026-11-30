"""Render the ETF trend study as Markdown and JSON."""

from __future__ import annotations

import json
import math
from dataclasses import asdict
from pathlib import Path
from typing import Any

import pandas as pd

from quantdesk.lab.etf_study import PASS_MIN_DSR, StudyReport, VariantResult


def _pct(x: float) -> str:
    return "n/a" if math.isnan(x) else f"{x * 100 + 0.0:.1f}%"


def _num(x: float) -> str:
    return "" if math.isnan(x) else f"{x:.2f}"


def _yes(flag: bool) -> str:
    return "yes" if flag else "**no**"


BENCH_LABEL = "Equal weight, rebalanced monthly"
HELD_LABEL = "Buy-and-hold, never rebalanced"
LABELS = {
    "buy_and_hold": f"{BENCH_LABEL} (benchmark)",
    "buy_and_hold_never_rebalanced": f"{HELD_LABEL} (added after the run)",
}
# Drawdowns closer than this are a tie, not "shallower" (review of PR 6).
DRAWDOWN_TIE = 0.001


def _row(v: VariantResult, primaries: set[str]) -> str:
    p = v.perf
    name = f"**{v.name}** (primary)" if v.name in primaries else LABELS.get(v.name, v.name)
    return (
        f"| {name} | {_pct(p.cagr)} | {_pct(v.after_tax_liquidation_cagr)} | {_pct(p.ann_vol)} "
        f"| {p.sharpe:.2f} | {_num(v.probabilistic_sharpe)} | {_num(v.deflated_sharpe)} "
        f"| {_pct(p.max_drawdown)} | {_pct(p.worst_12m)} | {_pct(v.avg_exposure)} "
        f"| {v.switches_per_year:.1f} | {v.trades_per_year:.1f} |"
    )


def to_markdown(r: StudyReport) -> str:
    prim = {p.name for p in r.primaries}
    n_months = r.benchmark.perf.n_months
    lines = [
        f"# ETF trend study: {r.period} period",
        "",
        f"Monthly, {r.start:%Y-%m} to {r.end:%Y-%m} ({n_months} months scored), four equal "
        "sleeves (US, European and world equities, gold), start capital 10,000, US dollars. "
        "Rules and pass bar: [PREREGISTRATION.md](../PREREGISTRATION.md). Distinct "
        f"development trials of this study: {r.n_trials}. Rule code hash `{r.code_hash}`.",
        "",
        "CAGR is after fees, slippage and the German fund tax paid each December. "
        "*After-tax* also sells everything at the end and pays the tax due. Sharpe uses "
        "monthly returns in excess of T-bills, annualised. PSR is the probability that the "
        "true Sharpe is above zero; DSR also corrects for every trial of this study and is "
        "the one the pass bar uses. *Switches* counts sleeve signal changes per year; "
        "*trades* counts orders, including monthly top-ups that keep sleeves equal.",
        "",
        f"The pre-registered benchmark, called buy-and-hold in the pre-registration, is "
        f"really *{BENCH_LABEL.lower()}*: every top-up sells winners and realises gains, so "
        f"it pays tax every year that a real buy-and-hold investor would defer. *{HELD_LABEL}* "
        "buys 25% of each sleeve once and lets the weights drift; it was added after the "
        "first run, after review, and is reported beside the pass bar, not in it.",
        "",
        "| Rule | CAGR | After-tax | Vol | Sharpe | PSR | DSR | Max DD | Worst 12m "
        "| Avg invested | Switches/yr | Trades/yr |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
        _row(r.benchmark, prim),
        _row(r.held_benchmark, prim),
        *[_row(v, prim) for v in r.variants],
        f"| T-bills (cash) | {_pct(r.cash_cagr)} | {_pct(r.cash_after_tax_cagr)} | | | | "
        "| | | 0% | | |",
        "",
    ]
    for pr in r.primaries:
        v = next(x for x in r.variants if x.name == pr.name)
        b = pr.pass_bar
        rm = pr.risk_matched
        lines += [
            f"## `{pr.name}`: {'PASS' if b.passed else 'FAIL'}",
            "",
            f"1. Beats cash after costs and tax: {_yes(b.beats_cash_after_costs_and_tax)} "
            f"({_pct(v.after_tax_liquidation_cagr)} against {_pct(r.cash_after_tax_cagr)} "
            "for T-bills)",
            f"2. Sharpe above the benchmark: {_yes(b.sharpe_above_buy_and_hold)} "
            f"({v.perf.sharpe:.2f} against {r.benchmark.perf.sharpe:.2f})",
            f"3. Shallower worst drawdown than the benchmark: "
            f"{_yes(b.drawdown_below_buy_and_hold)} ({_pct(v.perf.max_drawdown)} against "
            f"{_pct(r.benchmark.perf.max_drawdown)}"
            + (
                "; a tie within 0.1 points, which a tie rule would count as not shallower"
                if abs(v.perf.max_drawdown - r.benchmark.perf.max_drawdown) < DRAWDOWN_TIE
                else ""
            )
            + ")",
            f"4. Timing beats the risk-matched baseline: {_yes(b.timing_beats_risk_matched)} "
            f"({_pct(v.perf.cagr)} against {_pct(rm.cagr)}: the benchmark at "
            f"{rm.weight * 100:.0f}% with the rest in T-bills, same volatility as the rule, "
            f"worst drawdown {_pct(rm.max_drawdown)})",
            f"5. Deflated Sharpe at least {PASS_MIN_DSR}: "
            f"{_yes(b.deflated_sharpe_at_least_095)} ({v.deflated_sharpe:.2f})",
            "",
        ]
        hb = r.held_benchmark
        lines += [
            f"Against {HELD_LABEL.lower()} (not in the pass bar): Sharpe {v.perf.sharpe:.2f} "
            f"against {hb.perf.sharpe:.2f}, CAGR {_pct(v.perf.cagr)} against "
            f"{_pct(hb.perf.cagr)}, after-tax {_pct(v.after_tax_liquidation_cagr)} against "
            f"{_pct(hb.after_tax_liquidation_cagr)}, worst drawdown "
            f"{_pct(v.perf.max_drawdown)} against {_pct(hb.perf.max_drawdown)}.",
            "",
        ]
        we = pr.worst_episode
        lines += [
            f"Worst drawdown: rule {_pct(we['rule']['depth'])} from {we['rule']['peak']} to "
            f"{we['rule']['trough']} (recovered: {we['rule']['recovered'] or 'not yet'}); "
            f"benchmark {_pct(we['buy_and_hold']['depth'])} from "
            f"{we['buy_and_hold']['peak']} to {we['buy_and_hold']['trough']} "
            f"(recovered: {we['buy_and_hold']['recovered'] or 'not yet'}).",
            "",
        ]
        if pr.bootstrap is not None:
            bs = pr.bootstrap
            lines += [
                f"Block bootstrap ({bs.n_paths} resampled histories, blocks of about "
                f"{bs.mean_block_days:.0f} months, excess returns over T-bills, after each "
                "December's tax but before the final sale): "
                f"excess CAGR {_pct(bs.cagr_p05)} to {_pct(bs.cagr_p95)} (5th to 95th "
                f"percentile), Sharpe {bs.sharpe_p05:.2f} to {bs.sharpe_p95:.2f}; Sharpe above "
                f"the benchmark's in {bs.prob_sharpe_beats_benchmark * 100:.0f}% of histories, "
                f"higher excess CAGR in {bs.prob_cagr_beats_benchmark * 100:.0f}%. Worst "
                f"drawdown across histories: median {_pct(bs.max_dd_p50)}, 95th percentile "
                f"{_pct(bs.max_dd_p95)}.",
                "",
            ]
        else:
            lines += ["Too few months for the block bootstrap (it needs at least 60).", ""]
        if pr.crashes:
            lines += [
                "| Window | Rule | Benchmark | Risk-matched | Rule max DD | Benchmark max DD |",
                "| --- | --- | --- | --- | --- | --- |",
            ]
            for c in pr.crashes:
                lines.append(
                    f"| {c.name} ({c.start:%Y-%m} to {c.end:%Y-%m}) | "
                    f"{_pct(c.strategy_return)} | {_pct(c.benchmark_return)} | "
                    f"{_pct(c.baseline_return)} | {_pct(c.strategy_max_dd)} | "
                    f"{_pct(c.benchmark_max_dd)} |"
                )
            lines.append("")
        lines += [
            "| Sensitivity (same rule, not a new trial) | CAGR | Sharpe | After-tax "
            "| Benchmark CAGR | Benchmark Sharpe | Benchmark after-tax |",
            "| --- | --- | --- | --- | --- | --- | --- |",
        ]
        for s in pr.sensitivity:
            lines.append(
                f"| {s['case']} | {_pct(s['cagr'])} | {s['sharpe']:.2f} | "
                f"{_pct(s['after_tax_liquidation_cagr'])} | {_pct(s['bh_cagr'])} | "
                f"{s['bh_sharpe']:.2f} | {_pct(s['bh_after_tax_liquidation_cagr'])} |"
            )
        lines.append("")
    lines += [
        "## Each sleeve on its own (before tax; diagnostics, not trials)",
        "",
        "| Sleeve | Rule | CAGR | B&H CAGR | Sharpe | B&H Sharpe | Max DD | B&H max DD "
        "| Invested |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for sl in r.sleeves:
        lines.append(
            f"| {sl.asset} | {sl.rule} | {_pct(sl.cagr)} | {_pct(sl.bh_cagr)} | "
            f"{sl.sharpe:.2f} | {sl.bh_sharpe:.2f} | {_pct(sl.max_drawdown)} | "
            f"{_pct(sl.bh_max_drawdown)} | {_pct(sl.avg_exposure)} |"
        )
    lines += ["", "## Data", ""]
    for k, src in r.sources.items():
        lines.append(f"- `{k}`: {src} (hash `{r.data_hashes.get(k, '?')}`)")
    lines.append("")
    return "\n".join(lines)


def _variant_json(v: VariantResult) -> dict[str, Any]:
    d = asdict(v)
    d["perf"] = v.perf.as_dict()
    return d


def to_json(r: StudyReport) -> dict[str, Any]:
    return {
        "study": "etf_trend_v1",
        "period": r.period,
        "start": f"{r.start:%Y-%m}",
        "end": f"{r.end:%Y-%m}",
        "n_trials": r.n_trials,
        "rule_code_hash": r.code_hash,
        "primaries": [p.name for p in r.primaries],
        "benchmark": _variant_json(r.benchmark),
        "benchmark_label": BENCH_LABEL,
        "held_benchmark": _variant_json(r.held_benchmark),
        "variants": [_variant_json(v) for v in r.variants],
        "cash_cagr": r.cash_cagr,
        "cash_after_tax_liquidation_cagr": r.cash_after_tax_cagr,
        "pass_bar": {
            p.name: {**asdict(p.pass_bar), "passed": p.pass_bar.passed} for p in r.primaries
        },
        "risk_matched": {
            p.name: {
                "weight": p.risk_matched.weight,
                "cagr": p.risk_matched.cagr,
                "sharpe": p.risk_matched.sharpe,
                "max_drawdown": p.risk_matched.max_drawdown,
            }
            for p in r.primaries
        },
        "bootstrap": {
            p.name: None if p.bootstrap is None else asdict(p.bootstrap) for p in r.primaries
        },
        "crashes": {
            p.name: [
                {
                    "name": c.name,
                    "start": f"{c.start:%Y-%m}",
                    "end": f"{c.end:%Y-%m}",
                    "rule": c.strategy_return,
                    "buy_and_hold": c.benchmark_return,
                    "risk_matched": c.baseline_return,
                }
                for c in p.crashes
            ]
            for p in r.primaries
        },
        "worst_drawdown": {p.name: p.worst_episode for p in r.primaries},
        "sensitivity": {p.name: p.sensitivity for p in r.primaries},
        "sleeves": [asdict(s) for s in r.sleeves],
        "data_hashes": r.data_hashes,
        "sources": r.sources,
    }


def _clean(x: Any) -> Any:
    """NaN and infinity become null, so the JSON stays valid."""
    if isinstance(x, float) and not math.isfinite(x):
        return None
    if isinstance(x, dict):
        return {k: _clean(v) for k, v in x.items()}
    if isinstance(x, list | tuple):
        return [_clean(v) for v in x]
    return x


def write(r: StudyReport, out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "report.md").write_text(to_markdown(r))
    payload = json.dumps(_clean(to_json(r)), indent=2, sort_keys=True, allow_nan=False, default=str)
    (out_dir / "metrics.json").write_text(payload + "\n")
    eq = r.equity.copy()
    eq["tbill_return"] = r.cash
    eq.index = pd.DatetimeIndex(eq.index).strftime("%Y-%m-%d")
    eq.to_csv(out_dir / "equity.csv", float_format="%.10f")
