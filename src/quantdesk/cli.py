"""Command line: fetch data, run the development study, freeze, run the holdout once."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import date
from pathlib import Path
from typing import Any

import pandas as pd

from quantdesk.data.bars import quality_report
from quantdesk.data.binance import load_symbol, month_range, read_manifest, write_manifest
from quantdesk.desk import commands as ledger_commands
from quantdesk.desk import tax_commands
from quantdesk.lab import report
from quantdesk.lab.experiment import run_study
from quantdesk.lab.metrics import daily_returns
from quantdesk.lab.overfitting import run_overfit_check, trial_returns
from quantdesk.lab.splits import DEV, HOLDOUT, HoldoutLock, HoldoutLockError, Period, truncate_to
from quantdesk.lab.stress import DEV_CRASHES, HOLDOUT_CRASHES
from quantdesk.lab.trial_log import TrialLog, spec_hash, study_key
from quantdesk.lab.variants import PRIMARY, VARIANTS
from quantdesk.privacy import inside_desk_checkout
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


# ----- ETF trend study (monthly, research/etf_trend/) -----

ETF_DIR = ROOT / "research" / "etf_trend"
ETF_MANIFEST = ETF_DIR / "data_manifest.json"


def _etf_data(end: pd.Timestamp, period: str, accept_revision: bool) -> Any:
    from quantdesk.data import monthly

    data = monthly.load(end).truncated(end)  # nothing after the period end
    monthly.verify(data, ETF_MANIFEST, period, accept_revision=accept_revision)
    return data


def cmd_etf_dev(args: argparse.Namespace) -> int:
    from quantdesk.lab import etf_report, etf_study

    data = _etf_data(etf_study.DEV.end, "dev", args.accept_revision)
    rep = etf_study.run_study(
        data,
        etf_study.DEV,
        etf_study.VARIANTS,
        tuple(p.name for p in etf_study.PRIMARIES),
        TrialLog(TRIAL_LOG),
        _git_commit(),
        crashes=etf_study.CRASHES,
    )
    etf_report.write(rep, ETF_DIR / "dev")
    print(etf_report.to_markdown(rep))
    return 0


def cmd_etf_overfit(args: argparse.Namespace) -> int:
    """PBO and CPCV over every development trial of the ETF study, from its outputs."""
    from quantdesk.lab import etf_study, overfitting

    study = ETF_DIR / "dev"
    meta = json.loads((study / "metrics.json").read_text())
    if meta["period"] != etf_study.DEV.name:
        print("the overfitting check runs on development results only", file=sys.stderr)
        return 2
    eq = pd.read_csv(study / "equity.csv", index_col=0, parse_dates=True)
    if eq.index[-1] > etf_study.DEV.end.tz_localize(None):
        print("equity runs past the development end; refusing", file=sys.stderr)
        return 2
    tbill = eq.pop("tbill_return").iloc[1:]
    excess = eq.pct_change().iloc[1:].sub(tbill, axis=0)
    trials = trial_returns(
        TrialLog(TRIAL_LOG),
        excess.drop(columns=["buy_and_hold", "buy_and_hold_never_rebalanced", "cash"]),
        etf_study.DEV.name,
        study=etf_study.STUDY,
        rtol=1e-7,
        periods_per_year=etf_study.MONTHS_PER_YEAR,
    )
    rep = run_overfit_check(
        trials,
        etf_study.DEV.name,
        excess[["buy_and_hold"]],
        primary=None,
        config=etf_study.OVERFIT,
        periods_per_year=etf_study.MONTHS_PER_YEAR,
        uncertainty=etf_study.OVERFIT_UNCERTAINTY,
        obs_unit="months",
    )
    overfitting.write(rep, study)
    print(overfitting.to_markdown(rep))
    return 0


def _etf_frozen_spec() -> dict[str, Any]:
    from dataclasses import asdict

    from quantdesk.backtest.monthly import ETF_COSTS, GermanFundTax
    from quantdesk.lab import etf_study

    return {
        "study": etf_study.STUDY,
        "rules": [{"name": p.name, **p.spec()} for p in etf_study.PRIMARIES],
        "assets": list(etf_study.ASSETS),
        "costs": asdict(ETF_COSTS),
        "tax": asdict(GermanFundTax()),
        "holdout": [f"{etf_study.HOLDOUT.start:%Y-%m}", f"{etf_study.HOLDOUT.end:%Y-%m}"],
    }


def cmd_etf_freeze(args: argparse.Namespace) -> int:
    from quantdesk.lab import etf_study

    lock = HoldoutLock(ETF_DIR / "holdout")
    spec = _etf_frozen_spec()
    lock.freeze("sma_10m+tsmom_12m", spec, _git_commit(), rule_code=etf_study.code_hash())
    print(f"froze both primary rules ({spec_hash(spec)}, code {etf_study.code_hash()})")
    return 0


def cmd_etf_holdout(args: argparse.Namespace) -> int:
    from quantdesk.lab import etf_report, etf_study

    lock = HoldoutLock(ETF_DIR / "holdout")
    correction = lock.check_can_run()
    _, frozen = lock.load_frozen()
    if spec_hash(_etf_frozen_spec()) != spec_hash(frozen):
        print("the primary rules in code differ from the frozen spec; refusing", file=sys.stderr)
        return 2
    try:
        lock.check_rule_code(current=etf_study.code_hash())
    except HoldoutLockError as e:
        print(f"{e}; refusing", file=sys.stderr)
        return 2
    out = ETF_DIR / "holdout"
    if correction is not None:
        archive = out / f"run{len(lock.runs())}"
        archive.mkdir(parents=True, exist_ok=False)
        for name in ("report.md", "metrics.json", "equity.csv"):
            if (out / name).exists():
                (out / name).rename(archive / name)
        print(f"correction run {correction['id']}: {correction['reason']}")
    data = _etf_data(etf_study.HOLDOUT.end, "holdout", args.accept_revision)
    # Was the development part of the history revised since the development run?
    dev_now = data.truncated(etf_study.DEV.end).hashes()
    dev_then = json.loads(ETF_MANIFEST.read_text()).get("dev", {})
    revised = sorted(k for k in dev_now if dev_then.get(k) != dev_now[k])
    rep = etf_study.run_study(
        data,
        etf_study.HOLDOUT,
        etf_study.PRIMARIES,
        tuple(p.name for p in etf_study.PRIMARIES),
        TrialLog(TRIAL_LOG),
        _git_commit(),
    )
    etf_report.write(rep, out)
    print(etf_report.to_markdown(rep))
    if revised:
        print(
            f"note: the development-period history of {', '.join(revised)} was revised "
            "by its source since the development run"
        )
    lock.record(
        {
            "commit": _git_commit(),
            "metrics_file": "metrics.json",
            "dev_history_revised": revised,
        }
    )
    return 0


# ----- PM crash-brake study (monthly, research/pm_crash_brake/) -----

BRAKE_DIR = ROOT / "research" / "pm_crash_brake"
BRAKE_MANIFEST = BRAKE_DIR / "data_manifest.json"


def _brake_frozen_spec() -> dict[str, Any]:
    """Everything the single run depends on, so a change after the freeze is refused."""
    from dataclasses import asdict

    from quantdesk.backtest.monthly import ETF_COSTS, GermanFundTax
    from quantdesk.lab import brake_study as bs

    return {
        "study": bs.STUDY,
        "trials": [{"name": t.name, **t.spec()} for t in bs.TRIALS],
        "primary": bs.PRIMARY.name,
        "periods": {
            p.name: [f"{p.start:%Y-%m}", f"{p.end:%Y-%m}", *bs.PERIOD_DATA[p.name]]
            for p in (bs.PERIOD_A, bs.PERIOD_B)
        },
        "rebalance_band": bs.REBALANCE_BAND,
        "tie": bs.TIE,
        "max_cost_gap": bs.MAX_COST_GAP,
        "cvar_tail": bs.CVAR_TAIL,
        "bootstrap": [bs.BOOTSTRAP_PATHS, bs.BOOTSTRAP_MEAN_BLOCK, bs.BOOTSTRAP_SEED],
        "bootstrap_min_share": bs.BOOTSTRAP_MIN_SHARE,
        "costs": asdict(ETF_COSTS),
        "tax": asdict(GermanFundTax()),
    }


def cmd_brake_freeze(args: argparse.Namespace) -> int:
    from quantdesk.lab import brake_study

    lock = HoldoutLock(BRAKE_DIR / "run")
    spec = _brake_frozen_spec()
    lock.freeze(brake_study.PRIMARY.name, spec, _git_commit(), rule_code=brake_study.code_hash())
    print(f"froze the crash-brake study ({spec_hash(spec)}, code {brake_study.code_hash()})")
    return 0


def cmd_brake_run(args: argparse.Namespace) -> int:
    """The study's single run on real data: periods A and B together, under the lock."""
    from quantdesk.data import monthly
    from quantdesk.lab import brake_report, overfitting
    from quantdesk.lab import brake_study as bs

    lock = HoldoutLock(BRAKE_DIR / "run")
    correction = lock.check_can_run()
    _, frozen = lock.load_frozen()
    if spec_hash(_brake_frozen_spec()) != spec_hash(frozen):
        print("the study in code differs from the frozen spec; refusing", file=sys.stderr)
        return 2
    try:
        lock.check_rule_code(current=bs.code_hash())
    except HoldoutLockError as e:
        print(f"{e}; refusing", file=sys.stderr)
        return 2
    out = BRAKE_DIR / "run"
    if correction is not None:
        archive = out / f"run{len(lock.runs())}"
        archive.mkdir(parents=True, exist_ok=False)
        for f in out.iterdir():
            if f.suffix in (".md", ".csv") or f.name in ("metrics.json", "overfitting.json"):
                f.rename(archive / f.name)
        print(f"correction run {correction['id']}: {correction['reason']}")
    reports = []
    for period in (bs.PERIOD_A, bs.PERIOD_B):
        market, first = bs.PERIOD_DATA[period.name]
        data = monthly.load_equity_market(period.end, market, first).truncated(period.end)
        monthly.verify(data, BRAKE_MANIFEST, period.name, accept_revision=args.accept_revision)
        reports.append(
            bs.run_period(
                data,
                period,
                bs.TRIALS,
                TrialLog(TRIAL_LOG),
                _git_commit(),
                n_boot=bs.BOOTSTRAP_PATHS if period is bs.PERIOD_A else 0,
            )
        )
    a, b = reports
    bar = bs.pass_bar(a, b)
    brake_report.write(a, b, bar, bs.code_hash(), out)
    # PBO and CPCV over the five trials in period A: reported, not in the bar
    eq = a.equity[[t.name for t in bs.TRIALS]]
    excess = eq.pct_change().iloc[1:].sub(a.cash.iloc[1:], axis=0)
    excess.index = pd.DatetimeIndex(excess.index)
    rep = run_overfit_check(
        excess,
        bs.PERIOD_A.name,
        None,
        primary=bs.PRIMARY.name,
        config=bs.OVERFIT,
        periods_per_year=bs.MONTHS_PER_YEAR,
        uncertainty=bs.OVERFIT_UNCERTAINTY,
        obs_unit="months",
    )
    overfitting.write(rep, out)
    print(brake_report.to_markdown(a, b, bar, bs.code_hash()))
    lock.record({"commit": _git_commit(), "metrics_file": "metrics.json", "passed": bar.passed})
    return 0


# ----- crypto Donchian study (research/crypto_donchian/) -----

DONCHIAN_DIR = ROOT / "research" / "crypto_donchian"
DONCHIAN_MANIFEST = DONCHIAN_DIR / "data_manifest.json"
DATA_USES = ROOT / "research" / "data_uses.json"
REFERENCE_NOTE = (
    "The failed first crypto rule (trend_ensemble_vt_stop) was also scored on these days, "
    "as an unlogged reference."
)


def _donchian_frozen_spec() -> dict[str, Any]:
    """Everything the single run depends on, so a change after the freeze is refused."""
    from dataclasses import asdict

    from quantdesk.lab import donchian_study as ds
    from quantdesk.lab.experiment import PASS_MAX_DRAWDOWN, PASS_MIN_DSR

    return {
        "study": ds.STUDY,
        "primary": ds.PRIMARY.name,
        "trials": [{**asdict(t)} for t in ds.TRIALS],
        "periods": {
            p.name: [f"{p.start:%Y-%m-%d}", f"{p.end:%Y-%m-%d}", *ds.DATA[p.name]]
            for p in ds.PERIODS
        },
        "universe": {k: list(v) for k, v in ds.UNIVERSE.items()},
        "first_rule_reference": TrendFollowing(PRIMARY).spec(),
        "costs": asdict(ds.COSTS),
        "tax_rate": ds.TAX.rate,
        "pass_bar": {"max_drawdown": PASS_MAX_DRAWDOWN, "min_dsr": PASS_MIN_DSR},
        "bootstrap": [ds.BOOTSTRAP_PATHS, ds.BOOTSTRAP_MEAN_BLOCK, ds.BOOTSTRAP_SEED],
        "sensitivity": [list(x) for x in ds.SENSITIVITY],
        "gap": ds.GAP,
        "overfit": asdict(ds.OVERFIT),
        "overfit_uncertainty": asdict(ds.OVERFIT_UNCERTAINTY),
        "crashes": {
            k: [[w.name, f"{w.start:%Y-%m-%d}", f"{w.end:%Y-%m-%d}"] for w in v]
            for k, v in ds.CRASHES.items()
        },
        "outside_paper": {k: list(v) for k, v in ds.OUTSIDE_PAPER.items()},
    }


def cmd_donchian_freeze(args: argparse.Namespace) -> int:
    from quantdesk.lab import donchian_study

    lock = HoldoutLock(DONCHIAN_DIR / "run")
    spec = _donchian_frozen_spec()
    lock.freeze(
        donchian_study.PRIMARY.name, spec, _git_commit(), rule_code=donchian_study.code_hash()
    )
    print(f"froze the Donchian study ({spec_hash(spec)}, code {donchian_study.code_hash()})")
    return 0


def _verify_hash(key: str, digest: str, accept_revision: bool) -> bool:
    """Check one series fingerprint against the study's manifest, or record it.
    Returns True if the source revised the series and the revision was accepted."""
    manifest: dict[str, str] = (
        json.loads(DONCHIAN_MANIFEST.read_text()) if DONCHIAN_MANIFEST.exists() else {}
    )
    before = manifest.get(key)
    if before is not None and before != digest and not accept_revision:
        raise ValueError(
            f"{key} differs from the recorded fingerprint ({digest} now, {before} then); "
            "re-run with --accept-revision to use it, and report it"
        )
    manifest[key] = digest
    DONCHIAN_MANIFEST.parent.mkdir(parents=True, exist_ok=True)
    DONCHIAN_MANIFEST.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    return before is not None and before != digest


def cmd_donchian_run(args: argparse.Namespace) -> int:
    """The study's single run on real data: all three periods together, under the lock.

    Every series is fetched and checked before anything is computed, so a data problem
    stops the run without a result and without using up the lock.
    """
    from quantdesk.data import bitstamp
    from quantdesk.lab import data_uses, donchian_report, overfitting
    from quantdesk.lab import donchian_study as ds

    lock = HoldoutLock(DONCHIAN_DIR / "run")
    correction = lock.check_can_run()
    _, frozen = lock.load_frozen()
    if spec_hash(_donchian_frozen_spec()) != spec_hash(frozen):
        print("the study in code differs from the frozen spec; refusing", file=sys.stderr)
        return 2
    try:
        lock.check_rule_code(current=ds.code_hash())
    except HoldoutLockError as e:
        print(f"{e}; refusing", file=sys.stderr)
        return 2

    # 1. data, all of it, before any result
    binance, q = _load(f"{ds.SECOND.end:%Y-%m}")
    stamp = bitstamp.fetch_hourly(
        "btcusd",
        pd.Timestamp(ds.DATA[ds.CLEAN.name][1], tz="UTC"),
        ds.CLEAN.end,
    )
    revised = _verify_hash("clean_btc/BTCUSD", bitstamp.series_hash(stamp), args.accept_revision)
    data = {
        ds.DEV.name: {s: truncate_to(df, ds.DEV) for s, df in binance.items()},
        ds.CLEAN.name: {ds.BITSTAMP_BTC: stamp},
        ds.SECOND.name: {s: truncate_to(df, ds.SECOND) for s, df in binance.items()},
    }
    quality = {
        ds.DEV.name: q,
        ds.CLEAN.name: {
            "BTCUSD": bitstamp.quality(stamp).summary()
            + (" (the source revised this series since it was first recorded)" if revised else ""),
            "BTCUSD vs Binance BTCUSDT": bitstamp.compare_daily_closes(stamp, binance["BTCUSDT"]),
        },
        ds.SECOND.name: q,
    }

    out = DONCHIAN_DIR / "run"
    if correction is not None:
        archive = out / f"run{len(lock.runs())}"
        archive.mkdir(parents=True, exist_ok=False)
        for f in out.iterdir():
            if f.suffix in (".md", ".csv") or f.name in ("metrics.json", "overfitting.json"):
                f.rename(archive / f.name)
        print(f"correction run {correction['id']}: {correction['reason']}")

    # 2. the three periods, every trial logged
    log = TrialLog(TRIAL_LOG)
    reports = {
        p.name: ds.run_period(data[p.name], p, log, _git_commit(), data_quality=quality[p.name])
        for p in ds.PERIODS
    }
    bar = ds.pass_bar(reports)
    donchian_report.write(reports, bar, ds.code_hash(), out)

    # 3. PBO and CPCV over every development trial: reported, not in the bar
    dev = reports[ds.DEV.name]
    rets = dev.equity.apply(daily_returns)
    bench = [b.name for b in dev.benchmarks]
    trials = trial_returns(log, rets[[t.name for t in dev.trials]], ds.DEV.name, study=ds.STUDY)
    rep = run_overfit_check(
        trials,
        ds.DEV.name,
        rets[bench],
        primary=ds.PRIMARY.name,
        config=ds.OVERFIT,
        uncertainty=ds.OVERFIT_UNCERTAINTY,
    )
    overfitting.write(rep, out)
    print(donchian_report.to_markdown(reports, bar, ds.code_hash()))
    lock.record({"commit": _git_commit(), "metrics_file": "metrics.json", "passed": bar.passed})

    # 4. count this study's use of each stretch of data: recorded on the original run,
    # and every declared correction adds one run to each entry
    if correction is not None:
        data_uses.add_run(
            DATA_USES, ds.STUDY, f"Correction run {correction['id']} ({_git_commit()})."
        )
    else:
        runs = 1
        data_uses.record(
            DATA_USES,
            [
                data_uses.DataUse(
                    "crypto_2017_2022",
                    "2018-09-01 to 2022-12-31",
                    ds.STUDY,
                    "development (data already seen)",
                    runs,
                    REFERENCE_NOTE,
                ),
                data_uses.DataUse(
                    "btc_2013_2017",
                    "2013-01-01 to 2017-12-31",
                    ds.STUDY,
                    "clean check (first use)",
                    runs,
                    REFERENCE_NOTE,
                ),
                data_uses.DataUse(
                    "crypto_2023_2026",
                    "2023-01-01 to 2026-10-31",
                    ds.STUDY,
                    "second use",
                    runs,
                    REFERENCE_NOTE,
                ),
            ],
        )
    return 0


# A fact sheet is monthly: one missed refresh is a note, three are a warning on top.
LOOK_THROUGH_OLD_DAYS = 45
LOOK_THROUGH_STALE_DAYS = 100


def _read_portfolio(path: Path) -> Any:
    """A holdings file as parsed JSON. A ledger (`.jsonl`) gives the holdings it adds up
    to, so there is no second file to keep in step with it."""
    if path.suffix == ".jsonl":
        from quantdesk.desk.ledger import holdings, read, replay

        state = replay(read(path))
        if state.book == "paper":
            sys.stdout.write("PAPER BOOK: simulated positions, not real holdings.\n\n")
        return holdings(state)
    return json.loads(path.read_text(encoding="utf-8"))


def _merge_look_through(raw: Any, extra: Any) -> dict[str, Any]:
    """The portfolio JSON with the look-through file's entries in place of its own.

    Keys are normalised first, so "abc" in one file replaces "ABC" in the other."""
    from quantdesk.pm.concentration import normalise_key

    if not isinstance(raw, dict) or not isinstance(extra, dict):
        raise ValueError("the portfolio and look-through files must be JSON objects")
    own = raw.get("look_through", {})
    if not isinstance(own, dict):
        raise ValueError("look_through must be an object")
    merged = {normalise_key(str(k)): v for k, v in own.items()}
    merged.update({normalise_key(str(k)): v for k, v in extra.items()})
    return {**raw, "look_through": merged}


def _look_through_ages(raw: dict[str, Any], today: Any) -> tuple[list[str], list[str]]:
    """Warnings for the top of the report and a source line per fund, for the
    look-through entries of the funds actually held. A future date is an error."""
    from datetime import date

    from quantdesk.pm.concentration import normalise_key

    held = {
        normalise_key(str(h.get("symbol", "")))
        for h in raw.get("holdings", [])
        if isinstance(h, dict) and h.get("kind") == "fund"
    }
    entries = {normalise_key(str(k)): v for k, v in raw.get("look_through", {}).items()}
    warnings, sources = [], []
    for fund in sorted(held & set(entries)):
        entry = entries[fund] if isinstance(entries[fund], dict) else {}
        source = entry.get("source", "no source given")
        try:
            as_of = date.fromisoformat(str(entry.get("as_of")))
        except ValueError:
            warnings.append(f"Look-through for {fund} has no date: refresh it.")
            sources.append(f"- {fund}: no date; {source}")
            continue
        days = (today - as_of).days
        if days < 0:
            raise ValueError(f"look-through for {fund} is dated {as_of}, after today")
        if days >= LOOK_THROUGH_STALE_DAYS:
            warnings.append(
                f"Look-through for {fund} is {days} days old: its fund exposures may be "
                "out of date. Refresh it before relying on this report."
            )
        elif days >= LOOK_THROUGH_OLD_DAYS:
            warnings.append(f"Look-through for {fund} is {days} days old: refresh it.")
        sources.append(f"- {fund}: as of {as_of}, {days} days old; {source}")
    return warnings, sources


def _price_live(
    raw: Any, max_age_days: int, require_ticker: bool = False
) -> tuple[dict[str, Any], str]:
    """Value the holdings at the latest prices: the priced file and the valuation table."""
    from datetime import UTC, datetime

    from quantdesk.pm import valuation

    if not isinstance(raw, dict):
        raise ValueError("the portfolio file must be a JSON object")
    prices, fx = valuation.default_sources()
    v = valuation.value_holdings(
        raw, prices, fx, datetime.now(UTC), max_age_days, require_ticker=require_ticker
    )
    return valuation.priced_portfolio(raw, v), valuation.format_valuation(v)


_PRIVATE_OUT = "--out is inside the public repository; write it to the private one instead"


def cmd_value(args: argparse.Namespace) -> int:
    """Print the holdings at the latest prices in EUR; optionally write the priced file."""
    from quantdesk.pm.valuation import PricingError

    out = None if args.out is None else Path(args.out)
    if out is not None and out.resolve() == Path(args.portfolio).resolve():
        sys.stderr.write("value: --out must not be the holdings file you keep by hand\n")
        return 2
    if out is not None and out.suffix == ".jsonl":
        sys.stderr.write("value: --out must not be a ledger (.jsonl); it would overwrite it\n")
        return 2
    if out is not None and inside_desk_checkout(out):
        sys.stderr.write(f"value: {_PRIVATE_OUT}\n")
        return 2
    try:
        raw = _read_portfolio(Path(args.portfolio))
        priced, table = _price_live(raw, args.max_age_days)
    except PricingError as e:
        sys.stderr.write(f"value: could not price the portfolio, nothing written: {e}\n")
        return 3
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        sys.stderr.write(f"value: invalid input: {e}\n")
        return 2
    sys.stdout.write(table)
    if out is not None:
        out.write_text(json.dumps(priced, indent=2) + "\n", encoding="utf-8")
        sys.stdout.write(f"Wrote {out}\n")
    return 0


def _non_negative_int(text: str) -> int:
    try:
        v = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a whole number: {text!r}") from None
    if v < 0:
        raise argparse.ArgumentTypeError("must be 0 or more")
    return v


def _entered_values_header(raw: dict[str, Any], today: date) -> str:
    """The warning printed when a file with share counts is not repriced (--no-live)."""
    as_of = raw.get("as_of")
    try:
        days = (today - date.fromisoformat(str(as_of))).days
        when = f"as of {as_of}, {days} days old"
    except ValueError:
        when = "of unknown date (no valid as_of in the file)"
    return f"Values as entered in the file, {when}; not repriced (--no-live)."


def _report_input(args: argparse.Namespace) -> tuple[dict[str, Any], list[str], list[str]]:
    """The portfolio a report runs on, with look-through merged in and values filled in,
    plus look-through warnings and source lines. Prints how it was valued.

    A file with share counts is priced live unless --no-live says otherwise: after an
    import it also holds the statement's values, and using those without saying so would
    report on old prices as if they were today's."""
    raw = _read_portfolio(Path(args.portfolio))
    if args.look_through is not None:
        extra = json.loads(Path(args.look_through).read_text(encoding="utf-8"))
        raw = _merge_look_through(raw, extra)
    today = date.fromisoformat(args.today) if args.today else date.today()
    warnings, sources = _look_through_ages(raw, today)
    has_shares = isinstance(raw, dict) and any(
        isinstance(h, dict) and "shares" in h for h in raw.get("holdings", [])
    )
    if args.live or (has_shares and not args.no_live):
        raw, priced = _price_live(raw, args.max_age_days, require_ticker=True)
        sys.stdout.write(priced + "\n")
    elif has_shares:
        sys.stdout.write(_entered_values_header(raw, today) + "\n")
    return raw, warnings, sources


def _write_report(body: str, warnings: list[str], sources: list[str]) -> None:
    if warnings:
        sys.stdout.write("".join(f"WARNING: {w}\n" for w in warnings) + "\n")
    sys.stdout.write(body)
    if sources:
        sys.stdout.write("\nLook-through used:\n" + "\n".join(sources) + "\n")


def cmd_caps(args: argparse.Namespace) -> int:
    """Print the concentration-cap report. Reads local JSON files, writes nothing."""
    from quantdesk.pm.concentration import (
        assess,
        format_report,
        policy_from_dict,
        portfolio_from_dict,
    )
    from quantdesk.pm.valuation import PricingError

    try:
        raw, warnings, sources = _report_input(args)
        portfolio = portfolio_from_dict(raw)
        policy = policy_from_dict(json.loads(Path(args.caps).read_text(encoding="utf-8")))
        report = assess(portfolio, policy, via=args.via)
    except PricingError as e:
        sys.stderr.write(f"caps: could not price the portfolio, so no report: {e}\n")
        return 3
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        sys.stderr.write(f"caps: invalid input: {e}\n")
        return 2
    _write_report(format_report(report, args.monthly), warnings, sources)
    return 0


def cmd_stress(args: argparse.Namespace) -> int:
    """Print the stress-test report. Reads local JSON files, writes nothing."""
    from quantdesk.pm.concentration import normalise_key, portfolio_from_dict
    from quantdesk.pm.stress import Settings, format_stress, settings_from_dict, stress
    from quantdesk.pm.valuation import PricingError

    try:
        settings = Settings()
        if args.settings is not None:
            text = Path(args.settings).read_text(encoding="utf-8")
            settings = settings_from_dict(json.loads(text))
        raw, warnings, sources = _report_input(args)
        report = stress(portfolio_from_dict(raw), settings)
        labels = {normalise_key(h["symbol"]): h["name"] for h in raw["holdings"] if h.get("name")}
    except PricingError as e:
        sys.stderr.write(f"stress: could not price the portfolio, so no report: {e}\n")
        return 3
    except (ValueError, KeyError, TypeError, AttributeError, OSError) as e:
        sys.stderr.write(f"stress: invalid input: {e}\n")
        return 2
    _write_report(format_stress(report, labels), warnings, sources)
    return 0


def cmd_stress_data(args: argparse.Namespace) -> int:
    """Measure the crash moves again from the public sources and write the data file."""
    from quantdesk.data.crash_moves import build

    out = ROOT / "src" / "quantdesk" / "pm" / "crash_moves.json"
    out.write_text(json.dumps(build(ROOT), indent=2) + "\n", encoding="utf-8")
    sys.stdout.write(f"Wrote {out}; `git diff` shows what changed\n")
    return 0


def cmd_lookthrough(args: argparse.Namespace) -> int:
    """Read each fund's fact sheet and write its look-through to a JSON file."""
    from quantdesk.pm.concentration import normalise_key
    from quantdesk.pm.factsheet import FactSheetError, download, funds_from_dict, parse, pdf_text

    if Path(args.out).suffix == ".jsonl":
        sys.stderr.write("lookthrough: --out must not be a ledger (.jsonl)\n")
        return 2
    if inside_desk_checkout(Path(args.out)):  # it names the funds held
        sys.stderr.write(f"lookthrough: {_PRIVATE_OUT}\n")
        return 2
    try:
        funds = funds_from_dict(json.loads(Path(args.funds).read_text(encoding="utf-8")))
        local = {}
        for item in args.file:
            key, sep, path = item.partition("=")
            if not sep or not path:
                raise ValueError(f"--file wants FUND=PATH, not {item!r}")
            local[normalise_key(key)] = path
        unknown = sorted(set(local) - {f.fund for f in funds})
        if unknown:
            raise ValueError(f"--file names fund(s) not in the funds file: {', '.join(unknown)}")
    except (ValueError, OSError) as e:
        sys.stderr.write(f"lookthrough: {e}\n")
        return 2
    out: dict[str, Any] = {}
    for f in funds:
        try:
            path = local.get(f.fund)
            data = Path(path).read_bytes() if path else download(f.url)
            text = data.decode("utf-8") if data[:5] != b"%PDF-" else pdf_text(data)
            b = parse(text, f.layout, f.names, f.url)
        except (FactSheetError, OSError, UnicodeDecodeError) as e:
            sys.stderr.write(f"lookthrough: {f.fund}: {e}. Nothing was written.\n")
            return 3
        out[f.fund] = b.to_dict()
        sys.stdout.write(
            f"{f.fund}: as of {b.as_of}, {len(b.companies)} holdings "
            f"({sum(b.companies.values()):.1%} of the fund), {len(b.sectors)} sectors "
            f"({sum(b.sectors.values()):.1%})\n"
        )
    Path(args.out).write_text(json.dumps(out, indent=2) + "\n", encoding="utf-8")
    sys.stdout.write(f"Wrote {args.out}\n")
    return 0


def _positive_float(text: str) -> float:
    try:
        v = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a number: {text!r}") from None
    if not (v > 0 and v < float("inf")):
        raise argparse.ArgumentTypeError("must be a positive amount")
    return v


_PORTFOLIO_HELP = "portfolio JSON (holdings, cash, fund look-through) or a ledger (.jsonl)"


def _add_report_options(cp: argparse.ArgumentParser) -> None:
    """Options of every report on the holdings: look-through file and how to value them."""
    cp.add_argument(
        "--look-through",
        default=None,
        help="JSON file of fund look-through entries (from `lookthrough`); replaces the "
        "portfolio file's entries for the same funds",
    )
    cp.add_argument("--today", default=None, help=argparse.SUPPRESS)
    live = cp.add_mutually_exclusive_group()
    live.add_argument(
        "--live",
        action="store_true",
        help="value holdings at the latest prices (Yahoo, ECB FX) first; the default "
        "when any holding gives shares",
    )
    live.add_argument(
        "--no-live",
        action="store_true",
        help="use the values in the file as they are, and say how old they are",
    )
    cp.add_argument(
        "--max-age-days",
        type=_non_negative_int,
        default=5,
        help="flag prices and FX rates older than this many days (default 5)",
    )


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
    for name, func, helptext in (
        ("etf-dev", cmd_etf_dev, "run the ETF trend study's development period"),
        ("etf-holdout", cmd_etf_holdout, "run the ETF trend study's single holdout test"),
    ):
        e = sub.add_parser(name, help=helptext)
        e.add_argument(
            "--accept-revision",
            action="store_true",
            help="use data whose history the source revised since the hashes were recorded",
        )
        e.set_defaults(func=func)
    sub.add_parser(
        "brake-freeze", help="freeze the crash-brake study before its single run"
    ).set_defaults(func=cmd_brake_freeze)
    br = sub.add_parser("brake-run", help="the crash-brake study's single run (A and B)")
    br.add_argument(
        "--accept-revision",
        action="store_true",
        help="use data whose history the source revised since the hashes were recorded",
    )
    br.set_defaults(func=cmd_brake_run)
    sub.add_parser(
        "etf-overfit", help="PBO and CPCV over the ETF study's development trials"
    ).set_defaults(func=cmd_etf_overfit)
    sub.add_parser(
        "etf-freeze", help="freeze the ETF study's two primary rules for the holdout"
    ).set_defaults(func=cmd_etf_freeze)
    sub.add_parser(
        "donchian-freeze", help="freeze the crypto Donchian study before its single run"
    ).set_defaults(func=cmd_donchian_freeze)
    dr = sub.add_parser("donchian-run", help="the crypto Donchian study's single run")
    dr.add_argument(
        "--accept-revision",
        action="store_true",
        help="use Bitstamp data that differs from the recorded fingerprint, and report it",
    )
    dr.set_defaults(func=cmd_donchian_run)
    cp = sub.add_parser("caps", help="concentration-cap report for a portfolio file (reports only)")
    cp.add_argument("portfolio", help=_PORTFOLIO_HELP)
    cp.add_argument("caps", help="cap settings JSON")
    cp.add_argument(
        "--monthly", type=_positive_float, default=None, help="monthly contribution (> 0)"
    )
    cp.add_argument(
        "--via",
        default=None,
        help="a held fund with look-through that new money goes into; adds the new cash "
        "needed that way, counting what the fund holds of each breach",
    )
    _add_report_options(cp)
    cp.set_defaults(func=cmd_caps)
    st = sub.add_parser(
        "stress", help="what the holdings would lose in past crashes, or if one name fell"
    )
    st.add_argument("portfolio", help=_PORTFOLIO_HELP)
    st.add_argument(
        "settings", nargs="?", default=None, help="stress settings JSON (see docs/stress.md)"
    )
    _add_report_options(st)
    st.set_defaults(func=cmd_stress)
    sub.add_parser(
        "stress-data", help="measure the crash moves again from the public sources"
    ).set_defaults(func=cmd_stress_data)
    va = sub.add_parser(
        "value", help="value a holdings file from share counts at the latest prices, in EUR"
    )
    va.add_argument("portfolio", help="holdings JSON (shares, cash) or a ledger (.jsonl)")
    va.add_argument(
        "--out",
        default=None,
        help="also write the file with values filled in; refused inside this repository",
    )
    va.add_argument(
        "--max-age-days",
        type=_non_negative_int,
        default=5,
        help="flag prices and FX rates older than this many days (default 5)",
    )
    va.set_defaults(func=cmd_value)
    lt = sub.add_parser(
        "lookthrough", help="read funds' fact sheets into a look-through file (reports only)"
    )
    lt.add_argument("funds", help="funds JSON: per fund, fact-sheet URL, layout and names")
    lt.add_argument(
        "--out", required=True, help="look-through JSON to write; not in this repository"
    )
    lt.add_argument(
        "--file",
        action="append",
        default=[],
        metavar="FUND=PATH",
        help="read this fund's fact sheet (PDF or text) from a local file instead",
    )
    lt.set_defaults(func=cmd_lookthrough)
    ledger_commands.add_parser(sub)
    tax_commands.add_parsers(sub)
    sg = sub.add_parser("signal", help="latest targets of the primary rule")
    sg.add_argument("--end", required=True, help="last complete month, YYYY-MM")
    sg.set_defaults(func=cmd_signal)
    args = ap.parse_args(argv)
    rc: int = args.func(args)
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
