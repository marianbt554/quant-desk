"""Command line: fetch data, run the development study, freeze, run the holdout once."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pandas as pd

from quantdesk.data.bars import quality_report
from quantdesk.data.binance import load_symbol, month_range, read_manifest, write_manifest
from quantdesk.lab import report
from quantdesk.lab.experiment import run_study
from quantdesk.lab.metrics import daily_returns
from quantdesk.lab.overfitting import run_overfit_check, trial_returns
from quantdesk.lab.splits import DEV, HOLDOUT, HoldoutLock, HoldoutLockError, Period, truncate_to
from quantdesk.lab.stress import DEV_CRASHES, HOLDOUT_CRASHES
from quantdesk.lab.trial_log import TrialLog, spec_hash, study_key
from quantdesk.lab.variants import PRIMARY, VARIANTS
from quantdesk.strategy.base import FLAT
from quantdesk.strategy.trend import TrendFollowing, TrendSpec

ROOT = Path.cwd()
CACHE = ROOT / "data" / "raw"
MANIFEST = ROOT / "research" / "data_manifest.json"
TRIAL_LOG = ROOT / "research" / "trial_log.jsonl"
SYMBOLS = ("BTCUSDT", "ETHUSDT")
FIRST_MONTH = "2017-08"


def _git_commit() -> str:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, check=True
        )
        return out.stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def _load(last_month: str) -> tuple[dict[str, pd.DataFrame], dict[str, str]]:
    manifest = read_manifest(MANIFEST)
    months = month_range(FIRST_MONTH, last_month)
    data = {s: load_symbol(s, months, CACHE, manifest=manifest) for s in SYMBOLS}
    write_manifest(MANIFEST, manifest)
    return data, {s: quality_report(df).summary() for s, df in data.items()}


def cmd_fetch(args: argparse.Namespace) -> int:
    data, q = _load(args.end)
    for s in data:
        print(f"{s}: {q[s]}")
    return 0


def _study(
    period: Period,
    specs: tuple[TrendSpec, ...],
    crashes: Any,
    out: Path,
    eval_start: pd.Timestamp | None,
) -> int:
    last_month = f"{period.end:%Y-%m}"
    data, q = _load(last_month)
    data = {s: truncate_to(df, period) for s, df in data.items()}  # nothing after period end
    rep = run_study(
        data,
        period,
        specs,
        primary=PRIMARY.name if period.name == "dev" else specs[0].name,
        crashes=crashes,
        trial_log=TrialLog(TRIAL_LOG),
        code_version=_git_commit(),
        eval_start=eval_start,
        data_quality=q,
    )
    report.write(rep, out)
    print(report.to_markdown(rep))
    return 0


def cmd_dev(args: argparse.Namespace) -> int:
    return _study(DEV, VARIANTS, DEV_CRASHES, ROOT / "research" / "dev", None)


def cmd_freeze(args: argparse.Namespace) -> int:
    lock = HoldoutLock(ROOT / "research" / "holdout")
    spec = TrendFollowing(PRIMARY).spec()
    lock.freeze(PRIMARY.name, spec, _git_commit())
    print(f"froze {PRIMARY.name} ({spec_hash(spec)})")
    return 0


def cmd_holdout(args: argparse.Namespace) -> int:
    lock = HoldoutLock(ROOT / "research" / "holdout")
    correction = lock.check_can_run()
    variant, frozen = lock.load_frozen()
    current = TrendFollowing(PRIMARY).spec()
    if spec_hash(current) != spec_hash(frozen) or variant != PRIMARY.name:
        print("the primary rule in code differs from the frozen spec; refusing", file=sys.stderr)
        return 2
    try:
        if not lock.check_rule_code():
            print(
                "note: this spec was frozen before rule-code hashes were recorded, so only "
                "its parameters are checked here; check the rule's code in the git history",
                file=sys.stderr,
            )
    except HoldoutLockError as e:
        print(f"{e}; refusing", file=sys.stderr)
        return 2
    out = ROOT / "research" / "holdout"
    if correction is not None:
        # keep the earlier run's outputs next to the new ones, never overwrite them
        archive = out / f"run{len(lock.runs())}"
        archive.mkdir(parents=True, exist_ok=False)
        for name in ("report.md", "metrics.json", "equity.csv"):
            if (out / name).exists():
                (out / name).rename(archive / name)
        print(f"correction run {correction['id']}: {correction['reason']}")
    rc = _study(HOLDOUT, (PRIMARY,), HOLDOUT_CRASHES, out, HOLDOUT.start)
    lock.record({"commit": _git_commit(), "metrics_file": "metrics.json"})
    return rc


# equity.csv is rounded to cents, which moves a Sharpe ratio by about 1e-6
EQUITY_CSV_RTOL = 1e-5


def cmd_overfit(args: argparse.Namespace) -> int:
    """PBO and CPCV over every development trial, from the committed study outputs.

    Development period only: the holdout has one frozen rule and nothing to choose
    between, and its data must not be used for a choice.
    """
    from quantdesk.lab import overfitting

    study = ROOT / "research" / "dev"
    meta = json.loads((study / "metrics.json").read_text())
    if meta["period"] != DEV.name:
        print("the overfitting check runs on development results only", file=sys.stderr)
        return 2
    equity = pd.read_csv(study / "equity.csv", index_col=0, parse_dates=True)
    if equity.index[-1] > DEV.end:
        print(f"equity runs past the development end {DEV.end:%Y-%m-%d}; refusing", file=sys.stderr)
        return 2
    rets = equity.apply(daily_returns)
    bench_names = [b["name"] for b in meta["benchmarks"]]
    log = TrialLog(TRIAL_LOG)
    # the study is the primary's: every trial of that study must be in the table, and
    # trials of other studies that share the "dev" period name are left out
    primary = [r for r in log.latest_trials(DEV.name).values() if r.variant == meta["primary"]]
    if len(primary) != 1:
        print(f"primary {meta['primary']} not found once in the trial log", file=sys.stderr)
        return 2
    trials = trial_returns(
        log,
        rets.drop(columns=bench_names),
        DEV.name,
        study=study_key(primary[0].spec),
        rtol=EQUITY_CSV_RTOL,
    )
    rep = run_overfit_check(trials, DEV.name, rets[bench_names], primary=meta["primary"])
    overfitting.write(rep, study)
    print(overfitting.to_markdown(rep))
    return 0


def cmd_signal(args: argparse.Namespace) -> int:
    """Latest targets of the primary rule for a flat book (paper use).

    Same `indicators` and `decide` code as the backtest. A live runner would pass the
    real position state from the ledger instead of FLAT.
    """
    from quantdesk.data.bars import to_daily

    data, _ = _load(args.end)
    strat = TrendFollowing(PRIMARY)
    for s in SYMBOLS:
        ind = strat.indicators(to_daily(data[s]))
        row = ind.iloc[-1]
        d = strat.decide(s, row, FLAT)
        print(f"{s} {ind.index[-1]:%Y-%m-%d}: target weight {d.target_weight:.3f}, stop {d.stop}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="quantdesk", description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fetch", help="download and verify hourly bars")
    f.add_argument("--end", default=f"{DEV.end:%Y-%m}", help="last month, YYYY-MM")
    f.set_defaults(func=cmd_fetch)
    sub.add_parser("dev", help="run the development-period study").set_defaults(func=cmd_dev)
    sub.add_parser("freeze", help="freeze the primary rule for the holdout").set_defaults(
        func=cmd_freeze
    )
    sub.add_parser("holdout", help="run the single holdout test").set_defaults(func=cmd_holdout)
    sub.add_parser(
        "overfit", help="PBO and CPCV over every development trial (needs `dev` first)"
    ).set_defaults(func=cmd_overfit)
    sg = sub.add_parser("signal", help="latest targets of the primary rule")
    sg.add_argument("--end", required=True, help="last complete month, YYYY-MM")
    sg.set_defaults(func=cmd_signal)
    args = ap.parse_args(argv)
    rc: int = args.func(args)
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
