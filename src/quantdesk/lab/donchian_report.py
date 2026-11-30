"""Render the crypto Donchian study as Markdown and JSON."""

from __future__ import annotations

import json
import math
from dataclasses import asdict
from pathlib import Path
from typing import Any

from quantdesk.lab.donchian_study import (
    PRIMARY,
    STUDY,
    PassBar,
    PeriodBar,
    PeriodReport,
)
from quantdesk.lab.experiment import VariantResult
from quantdesk.lab.report import _finite

TITLES = {
    "dev": "D. Development, 2018-09 to 2022-12",
    "clean_btc": "C. Clean check, BTC only, 2013 to 2017",
    "second_use": "S. Second use, 2023-01 to 2026-10",
}


def _pct(x: float) -> str:
    return "n/a" if math.isnan(x) else f"{x * 100 + 0.0:.1f}%"


def _yes(flag: bool) -> str:
    return "yes" if flag else "**no**"


def _row(v: VariantResult, label: str | None = None, dsr: bool = True) -> str:
    p = v.perf
    d = f"{v.deflated_sharpe:.3f}" if dsr and not math.isnan(v.deflated_sharpe) else ""
    return (
        f"| {label or v.name} | {_pct(p.cagr)} | {_pct(v.after_tax_liquidation_cagr)} "
        f"| {_pct(p.ann_vol)} | {p.sharpe:.2f} | {d} | {_pct(p.max_drawdown)} "
        f"| {_pct(v.avg_exposure)} | {v.n_trades} | {_pct(v.fees_paid / 10_000)} "
        f"| {_pct(v.tax_paid / 10_000)} |"
    )


def _bar_lines(b: PeriodBar) -> list[str]:
    return [
        f"- After-tax CAGR above 0: {_yes(b.positive_after_costs_and_tax)}",
        f"- Deflated Sharpe at least 0.95: {_yes(b.deflated_sharpe_at_least_095)}",
        f"- Worst drawdown at most 25%: {_yes(b.drawdown_within_25pct)}",
        f"- Sharpe above buy-and-hold BTC: {_yes(b.sharpe_above_buy_and_hold_btc)}",
    ]


def period_markdown(p: PeriodReport, bar: PeriodBar) -> list[str]:
    n_days = p.trial(PRIMARY.name).perf.n_days
    lines = [
        f"## {TITLES.get(p.period, p.period)}",
        "",
        f"Scored {p.start:%Y-%m-%d} to {p.end:%Y-%m-%d} ({n_days} days). Status: {p.status}. "
        f"Data: {p.data_source}. Trials of this study in this period: {p.n_trials}.",
        "",
        "| | CAGR | After-tax | Vol | Sharpe | DSR | Worst DD | Avg exposure | Fills "
        "| Fees (of start) | Tax paid (of start) |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    lines += [_row(b, f"{b.name} (never rebalanced)", dsr=False) for b in p.benchmarks]
    for t in p.trials:
        lines.append(_row(t, f"**{t.name}** (primary)" if t.name == PRIMARY.name else t.name))
    lines.append(_row(p.reference, "first rule, for reference (not a trial)", dsr=False))
    lines += [
        "",
        f"**Primary in this period: {'PASS' if bar.passed else 'FAIL'}**",
        "",
        *_bar_lines(bar),
        "",
        "Risk-matched baselines (a constant weight in the benchmark, rest in cash, scaled "
        "to the primary's volatility with hindsight, rebalanced daily at no cost):",
        "",
        "| Baseline | Weight | CAGR | Sharpe | Worst DD |",
        "| --- | --- | --- | --- | --- |",
    ]
    lines += [
        f"| {x.benchmark}, risk-matched | {_pct(x.weight)} | {_pct(x.cagr)} | {x.sharpe:.2f} "
        f"| {_pct(x.max_drawdown)} |"
        for x in p.baselines
    ]
    if p.bootstrap is not None:
        b = p.bootstrap
        lines += [
            "",
            f"Block bootstrap ({b.n_paths} paths, mean block {b.mean_block_days:.0f} days, "
            "primary and buy-and-hold BTC on the same resampled days): "
            f"P(primary Sharpe > BTC Sharpe) = {b.prob_sharpe_beats_benchmark:.2f}; "
            f"primary Sharpe 5th to 95th percentile {b.sharpe_p05:.2f} to {b.sharpe_p95:.2f}; "
            f"median worst drawdown {_pct(b.max_dd_p50)}, 95th percentile {_pct(b.max_dd_p95)}. "
            "The resampled days include the 31 December tax payments, so a payment can "
            "appear several times in one history or not at all; read the drawdown figures "
            "with that in mind.",
        ]
    if p.outside_paper is not None:
        s = p.outside_paper
        lines += [
            "",
            f"Outside the paper's 2015-01 to 2025-03 sample ({s.label}, {s.start} to {s.end}): "
            f"primary {_pct(s.rule_return)} (Sharpe {s.rule_sharpe:.2f}, worst drawdown "
            f"{_pct(s.rule_max_drawdown)}), buy-and-hold BTC {_pct(s.btc_return)} (Sharpe "
            f"{s.btc_sharpe:.2f}, worst drawdown {_pct(s.btc_max_drawdown)}).",
        ]
    lines += [
        "",
        "Crash windows (primary, buy-and-hold BTC, risk-matched BTC):",
        "",
        "| Window | Dates used | Primary | BTC | Risk-matched BTC | Primary worst DD "
        "| BTC worst DD |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    lines += [
        f"| {c.name}{' (clipped)' if c.clipped else ''} | {c.start:%Y-%m-%d} to "
        f"{c.end:%Y-%m-%d} | {_pct(c.strategy_return)} | {_pct(c.benchmark_return)} "
        f"| {_pct(c.baseline_return)} | {_pct(c.strategy_max_dd)} | {_pct(c.benchmark_max_dd)} |"
        for c in p.crashes
    ]
    g = p.gap_test
    lines += [
        "",
        f"Gap test: every coin gaps down {_pct(g['gap'])} the day after {g['gap_day']}, when "
        f"the primary was {_pct(g['exposure_before_gap'])} invested; one-day loss "
        f"{_pct(g['one_day_loss'])}. The rule has no intraday stop, so the whole gap is taken.",
    ]
    if p.cost_sensitivity:
        lines += [
            "",
            "Cost and tax sensitivity (primary):",
            "",
            "| Fee | Slippage | Tax rate | CAGR | Sharpe | After-tax CAGR | Worst DD |",
            "| --- | --- | --- | --- | --- | --- | --- |",
        ]
        lines += [
            f"| {_pct(s['fee_rate'])} | {s['slippage_bps']:.0f} bp | {_pct(s['tax_rate'])} "
            f"| {_pct(s['cagr'])} | {s['sharpe']:.2f} | "
            f"{_pct(s['after_tax_liquidation_cagr'])} | {_pct(s['max_drawdown'])} |"
            for s in p.cost_sensitivity
        ]
    if p.data_quality:
        lines += ["", "Data quality:", ""] + [f"- {k}: {v}" for k, v in p.data_quality.items()]
    return [*lines, ""]


def to_markdown(reports: dict[str, PeriodReport], bar: PassBar, code_hash: str) -> str:
    lines = [
        "# Crypto Donchian study: single locked run",
        "",
        f"Study `{STUDY}`, rule code hash `{code_hash}`. Pre-registration: "
        "[PREREGISTRATION.md](../PREREGISTRATION.md). Start capital 10,000; costs 0.40% fee "
        "plus 10 bp slippage per side; simplified § 23 EStG tax at 30%, paid each "
        "31 December. *After-tax* also sells everything at the end and pays the tax due. "
        "Sharpe uses daily returns, a zero risk-free rate (cash earns nothing) and 365 days "
        "a year; DSR is the deflated Sharpe ratio over every trial of this study in the "
        "period.",
        "",
        f"## Verdict: {'PASS' if bar.passed else 'FAIL'}",
        "",
        "The primary must pass all four conditions in D and C, and in S (second use, which "
        "can only stop a pass).",
        "",
        "| Condition | D (dev) | C (clean BTC) | S (second use) |",
        "| --- | --- | --- | --- |",
    ]
    rows = (
        ("After-tax CAGR above 0", "positive_after_costs_and_tax"),
        ("Deflated Sharpe at least 0.95", "deflated_sharpe_at_least_095"),
        ("Worst drawdown at most 25%", "drawdown_within_25pct"),
        ("Sharpe above buy-and-hold BTC", "sharpe_above_buy_and_hold_btc"),
    )
    for label, f in rows:
        cells = [_yes(getattr(b, f)) for b in (bar.dev, bar.clean_btc, bar.second_use)]
        lines.append(f"| {label} | {' | '.join(cells)} |")
    lines.append("")
    for name, b in (("dev", bar.dev), ("clean_btc", bar.clean_btc), ("second_use", bar.second_use)):
        lines += period_markdown(reports[name], b)
    return "\n".join(lines)


def period_json(p: PeriodReport, bar: PeriodBar) -> dict[str, Any]:
    def v(x: VariantResult) -> dict[str, Any]:
        d = asdict(x)
        d["perf"] = x.perf.as_dict()
        return d

    return {
        "period": p.period,
        "status": p.status,
        "start": f"{p.start:%Y-%m-%d}",
        "end": f"{p.end:%Y-%m-%d}",
        "n_trials": p.n_trials,
        "trials": [v(t) for t in p.trials],
        "benchmarks": [v(b) for b in p.benchmarks],
        "reference_first_rule": v(p.reference),
        "pass_bar": asdict(bar) | {"passed": bar.passed},
        "baselines": [
            {
                "benchmark": x.benchmark,
                "weight": x.weight,
                "cagr": x.cagr,
                "sharpe": x.sharpe,
                "max_drawdown": x.max_drawdown,
            }
            for x in p.baselines
        ],
        "bootstrap": asdict(p.bootstrap) if p.bootstrap is not None else None,
        "crashes": [
            asdict(c) | {"start": f"{c.start:%Y-%m-%d}", "end": f"{c.end:%Y-%m-%d}"}
            for c in p.crashes
        ],
        "gap_test": p.gap_test,
        "cost_sensitivity": p.cost_sensitivity,
        "outside_paper": asdict(p.outside_paper) if p.outside_paper is not None else None,
        "data_source": p.data_source,
        "data_quality": p.data_quality,
    }


def write(reports: dict[str, PeriodReport], bar: PassBar, code_hash: str, out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "report.md").write_text(to_markdown(reports, bar, code_hash))
    payload = {
        "study": STUDY,
        "rule_code_hash": code_hash,
        "passed": bar.passed,
        "periods": {name: period_json(reports[name], getattr(bar, name)) for name in reports},
    }
    (out_dir / "metrics.json").write_text(
        json.dumps(_finite(payload), indent=2, default=str, allow_nan=False) + "\n"
    )
    for name, p in reports.items():
        p.equity.to_csv(out_dir / f"equity_{name}.csv", float_format="%.2f")
