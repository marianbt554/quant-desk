"""Render a study as Markdown and JSON."""

from __future__ import annotations

import json
import math
from dataclasses import asdict
from pathlib import Path
from typing import Any

from quantdesk.lab.experiment import StudyReport, VariantResult


def _pct(x: float) -> str:
    return f"{x * 100:.1f}%"


def _yes(flag: bool) -> str:
    return "yes" if flag else "no"


def _row(v: VariantResult) -> str:
    p = v.perf
    dsr = "" if math.isnan(v.deflated_sharpe) else f"{v.deflated_sharpe:.2f}"
    psr = "" if math.isnan(v.probabilistic_sharpe) else f"{v.probabilistic_sharpe:.2f}"
    return (
        f"| {v.name} | {_pct(p.cagr)} | {_pct(v.after_tax_liquidation_cagr)} | {_pct(p.ann_vol)} "
        f"| {p.sharpe:.2f} | {psr} | {dsr} | {_pct(p.max_drawdown)} | {_pct(p.worst_month)} "
        f"| {_pct(v.avg_exposure)} | {v.n_trades} | {v.n_stops} |"
    )


def to_markdown(r: StudyReport) -> str:
    lines = [
        f"# Study: {r.period} period",
        "",
        f"Evaluated {r.eval_start:%Y-%m-%d} to {r.eval_end:%Y-%m-%d} (UTC), daily equity, "
        f"start capital 10,000. Primary rule: `{r.primary}`. Distinct development trials "
        f"logged so far: {r.n_trials}.",
        "",
        "CAGR is after fees, slippage and tax paid each year. *After-tax CAGR* also sells "
        "everything at the end and pays the tax that would be due. Sharpe uses a zero "
        "risk-free rate (cash earns nothing in the simulation) and 365 days a year. PSR "
        "is the probabilistic Sharpe ratio: the probability that the true Sharpe is above "
        "zero, allowing for fat tails. DSR, the deflated Sharpe ratio, also corrects for "
        "every variant tried; it is the stricter of the two and the one the pass bar uses.",
        "",
        "| Rule | CAGR | After-tax CAGR | Vol | Sharpe | PSR | DSR | Max DD | Worst 30d "
        "| Avg exposure | Fills | Stops |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    lines += [_row(v) for v in r.benchmarks]
    lines += [_row(v) for v in r.variants]
    pb = r.pass_bar
    prim = next(v for v in r.variants if v.name == r.primary)
    lines += [
        "",
        f"## Pass bar for `{r.primary}`: {'PASS' if pb.passed else 'FAIL'}",
        "",
        f"- Positive after costs and tax: {'yes' if pb.positive_after_costs_and_tax else 'no'}",
        f"- Deflated Sharpe at least 0.95: {_yes(pb.deflated_sharpe_clearly_positive)}",
        f"- Worst drawdown within 25%: {'yes' if pb.drawdown_within_limit else 'no'}",
        f"- Sharpe above buy-and-hold BTC: {'yes' if pb.beats_benchmark_risk_adjusted else 'no'}",
        "",
        "Reported next to the bar, not part of it (the bar was registered against BTC): "
        "Sharpe above the 50/50 BTC/ETH mix, the benchmark that holds the same two coins: "
        f"{_yes(r.beats_btc_eth_mix_risk_adjusted)}.",
        "",
        "## Risk-matched baselines",
        "",
        "A constant weight in the benchmark with the rest in cash, scaled so its volatility "
        "equals the rule's. It shows what simply holding less would have done. The weight "
        "uses the whole period's volatility, so it is chosen with hindsight, and it is "
        "rebalanced daily at no cost.",
        "",
        "| Baseline | Weight | CAGR | Sharpe | Max DD |",
        "| --- | --- | --- | --- | --- |",
        f"| `{r.primary}` (the rule) | | {_pct(prim.perf.cagr)} | {prim.perf.sharpe:.2f} "
        f"| {_pct(prim.perf.max_drawdown)} |",
    ]
    lines += [
        f"| {x.benchmark}, risk-matched | {_pct(x.weight)} | {_pct(x.cagr)} | {x.sharpe:.2f} "
        f"| {_pct(x.max_drawdown)} |"
        for x in r.baselines
    ]
    lines += [
        "",
        "## Block bootstrap (primary vs buy-and-hold BTC, same resampled days)",
        "",
    ]
    b = r.bootstrap
    lines += [
        f"{b.n_paths} paths, mean block {b.mean_block_days:.0f} days.",
        "",
        "| Statistic | 5th pct | Median | 95th pct |",
        "| --- | --- | --- | --- |",
        f"| CAGR | {_pct(b.cagr_p05)} | {_pct(b.cagr_p50)} | {_pct(b.cagr_p95)} |",
        f"| Sharpe | {b.sharpe_p05:.2f} | {b.sharpe_p50:.2f} | {b.sharpe_p95:.2f} |",
        f"| Max drawdown | | {_pct(b.max_dd_p50)} | {_pct(b.max_dd_p95)} |",
        "",
        f"- P(primary Sharpe > BTC Sharpe): {b.prob_sharpe_beats_benchmark:.2f}",
        f"- P(primary CAGR > BTC CAGR): {b.prob_cagr_beats_benchmark:.2f}",
        f"- P(losing money over the period): {b.prob_loss:.2f}",
        "- 5th-percentile 30-day return (each path's 5th percentile, median across paths): "
        f"{_pct(b.worst_month_p05)}",
        "",
        "The bootstrap resamples the rule's own daily returns in blocks, so it measures "
        "sampling noise in this history, not how the rule would trade a different price path.",
        "",
        "## Crash replays (primary vs buy-and-hold BTC vs risk-matched BTC)",
        "",
        "| Window | Dates used | Rule return | BTC return | Risk-matched BTC | Rule max DD "
        "| BTC max DD | Risk-matched max DD |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    lines += [
        f"| {c.name}{' (clipped)' if c.clipped else ''} | {c.start:%Y-%m-%d} to "
        f"{c.end:%Y-%m-%d} | {_pct(c.strategy_return)} | {_pct(c.benchmark_return)} "
        f"| {_pct(c.baseline_return)} | {_pct(c.strategy_max_dd)} | {_pct(c.benchmark_max_dd)} "
        f"| {_pct(c.baseline_max_dd)} |"
        for c in r.crashes
    ]
    if any(c.clipped for c in r.crashes):
        lines += [
            "",
            "*Clipped*: the evaluated data starts or ends inside the window, so the row "
            "covers only the dates shown, not the whole episode.",
        ]
    g = r.gap_test
    lines += [
        "",
        "## Gap test",
        "",
        f"Both coins gap down {_pct(g['gap'])} the day after {g['gap_day']}, when the rule "
        f"was {_pct(g['exposure_before_gap'])} invested. One-day loss: {_pct(g['one_day_loss'])}, "
        f"against a planned maximum of {_pct(g['planned_max_loss_if_all_stops_fill'])} if every "
        "stop had filled at its level. Stops do not protect against gaps.",
        "",
        "## Cost and tax sensitivity (primary)",
        "",
        "| Fee | Slippage | Tax rate | CAGR | Sharpe | After-tax CAGR |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    lines += [
        f"| {_pct(s['fee_rate'])} | {s['slippage_bps']:.0f} bp | {_pct(s['tax_rate'])} "
        f"| {_pct(s['cagr'])} | {s['sharpe']:.2f} | {_pct(s['after_tax_liquidation_cagr'])} |"
        for s in r.cost_sensitivity
    ]
    if r.data_quality:
        lines += ["", "## Data", ""] + [f"- {k}: {v}" for k, v in r.data_quality.items()]
    return "\n".join(lines) + "\n"


def to_json(r: StudyReport) -> dict[str, Any]:
    def vr(v: VariantResult) -> dict[str, Any]:
        d = asdict(v)
        d["perf"] = v.perf.as_dict()
        return d

    return {
        "period": r.period,
        "eval_start": f"{r.eval_start:%Y-%m-%d}",
        "eval_end": f"{r.eval_end:%Y-%m-%d}",
        "primary": r.primary,
        "n_trials": r.n_trials,
        "pass_bar": asdict(r.pass_bar) | {"passed": r.pass_bar.passed},
        "beats_btc_eth_mix_risk_adjusted": r.beats_btc_eth_mix_risk_adjusted,
        "risk_matched_baselines": [
            {
                "benchmark": x.benchmark,
                "weight": x.weight,
                "cagr": x.cagr,
                "sharpe": x.sharpe,
                "max_drawdown": x.max_drawdown,
            }
            for x in r.baselines
        ],
        "benchmarks": [vr(v) for v in r.benchmarks],
        "variants": [vr(v) for v in r.variants],
        "bootstrap": asdict(r.bootstrap),
        "crashes": [
            asdict(c) | {"start": f"{c.start:%Y-%m-%d}", "end": f"{c.end:%Y-%m-%d}"}
            for c in r.crashes
        ],
        "gap_test": r.gap_test,
        "cost_sensitivity": r.cost_sensitivity,
        "data_quality": r.data_quality,
    }


def write(r: StudyReport, out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "report.md").write_text(to_markdown(r))
    payload = json.dumps(_finite(to_json(r)), indent=2, default=str, allow_nan=False)
    (out_dir / "metrics.json").write_text(payload + "\n")
    r.equity.to_csv(out_dir / "equity.csv", float_format="%.2f")


def _finite(x: Any) -> Any:
    """Replace NaN and infinities with null: bare NaN is not valid JSON."""
    if isinstance(x, float) and not math.isfinite(x):
        return None
    if isinstance(x, dict):
        return {k: _finite(v) for k, v in x.items()}
    if isinstance(x, list | tuple):
        return [_finite(v) for v in x]
    return x
