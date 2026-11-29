"""Benchmark the Rust kernels against the Python reference.

Synthetic hourly data shaped like the development period (BTC and ETH, 2017-08-17 to
2022-12-31, about 46,000 hourly bars each), so the benchmark needs no network and never
touches the holdout. Every timed pair is also checked for identical results.

    uv sync --extra dev --group native
    uv run python benchmarks/bench_native.py            # writes benchmarks/results.json
"""

from __future__ import annotations

import json
import os
import platform
import statistics
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from quantdesk import _native
from quantdesk.backtest.engine import Backtester, EngineConfig
from quantdesk.backtest.tax import GermanPrivateSaleTax
from quantdesk.lab import bootstrap as bs
from quantdesk.lab.experiment import run_study
from quantdesk.lab.splits import DEV
from quantdesk.lab.stress import DEV_CRASHES
from quantdesk.lab.trial_log import TrialLog
from quantdesk.lab.variants import PRIMARY, VARIANTS
from quantdesk.strategy.trend import BuyAndHold, TrendFollowing

FIRST_DAY = pd.Timestamp("2017-08-17", tz="UTC")
# The same number of timed runs for both implementations, best one kept.
REPEATS = 3


def hourly(n_days: int, vol_daily: float, seed: int, p0: float) -> pd.DataFrame:
    """Random-walk bars with the same construction as the test fixtures."""
    rng = np.random.default_rng(seed)
    n = n_days * 24
    sig = vol_daily / np.sqrt(24)
    close = p0 * np.exp(np.cumsum(rng.normal(0.001 / 24, sig, n)))
    open_ = np.concatenate([[p0], close[:-1]])
    wiggle = np.abs(rng.normal(0, sig / 2, n))
    idx = pd.date_range(FIRST_DAY, periods=n, freq="1h", tz="UTC")
    return pd.DataFrame(
        {
            "open": open_,
            "high": np.maximum(open_, close) * (1 + wiggle),
            "low": np.minimum(open_, close) * (1 - wiggle),
            "close": close,
        },
        index=idx,
    )


def best_of(fn: Callable[[], Any], repeats: int) -> tuple[float, Any]:
    times, out = [], None
    for _ in range(repeats):
        t = time.perf_counter()
        out = fn()
        times.append(time.perf_counter() - t)
    return min(times), out


def main() -> int:
    if not _native.available():
        print("the Rust extension is not installed: uv sync --group native", file=sys.stderr)
        return 1
    n_days = (DEV.end - FIRST_DAY).days + 1
    data = {
        "BTCUSDT": hourly(n_days, 0.04, 1, 4000.0),
        "ETHUSDT": hourly(n_days, 0.05, 2, 300.0),
    }
    start = FIRST_DAY + pd.Timedelta(days=PRIMARY.warmup_days)
    cfg = EngineConfig(tax=GermanPrivateSaleTax())
    rows: list[dict[str, Any]] = []

    def record(task: str, py: float, rs: float, same: bool) -> None:
        rows.append({"task": task, "python_s": py, "rust_s": rs, "speedup": py / rs})
        if not same:
            raise SystemExit(f"{task}: results differ between implementations")
        print(f"{task:<44} {py:8.3f}s {rs:8.3f}s  x{py / rs:5.1f}")

    print(f"{'task':<44} {'python':>9} {'rust':>9}  speedup")
    for strat in (TrendFollowing(PRIMARY), BuyAndHold({"BTCUSDT": 1.0})):

        def run(impl: _native.Implementation, s: Any = strat) -> Any:
            return Backtester(s, cfg, implementation=impl).run(data, start=start)

        py, a = best_of(lambda: run("python"), REPEATS)
        rs, b = best_of(lambda: run("native"), REPEATS)
        same = a.fills == b.fills and a.equity.equals(b.equity)
        record(f"engine, one run: {strat.name}", py, rs, same)

    idx = pd.date_range(start, DEV.end, freq="D", tz="UTC")
    rng = np.random.default_rng(3)
    s = pd.Series(rng.normal(0.0004, 0.02, len(idx)), idx)
    b = pd.Series(rng.normal(0.0008, 0.04, len(idx)), idx)
    for n_paths in (2_000, 20_000):

        def boot(impl: _native.Implementation, n: int = n_paths) -> Any:
            return bs.block_bootstrap(s, b, n_paths=n, implementation=impl)

        reps = 2 if n_paths > 2_000 else REPEATS
        py, x = best_of(lambda: boot("python"), reps)
        rs, y = best_of(lambda: boot("native"), reps)
        record(f"block bootstrap, {n_paths:,} paths x {len(idx):,} days", py, rs, x == y)

    def study(impl: str) -> Any:
        os.environ["QUANTDESK_NATIVE"] = "0" if impl == "python" else "1"
        with tempfile.TemporaryDirectory() as tmp:  # a throwaway trial log
            return run_study(
                data, DEV, VARIANTS, PRIMARY.name, DEV_CRASHES, TrialLog(Path(tmp) / "t"), "bench"
            )

    py, ra = best_of(lambda: study("python"), 2)
    rs, rb = best_of(lambda: study("native"), 2)
    os.environ.pop("QUANTDESK_NATIVE")
    same = ra.equity.equals(rb.equity) and ra.bootstrap == rb.bootstrap
    record(f"full development study ({len(VARIANTS)} variants + checks)", py, rs, same)

    meta = {
        "python": platform.python_version(),
        "machine": platform.machine(),
        "processor": platform.processor() or "unknown",
        "cpus": os.cpu_count(),
        "numpy": np.__version__,
        "pandas": pd.__version__,
        "hourly_bars_per_symbol": len(data["BTCUSDT"]),
        "median_speedup": statistics.median(r["speedup"] for r in rows),
    }
    out = Path(__file__).with_name("results.json")
    out.write_text(json.dumps({"meta": meta, "rows": rows}, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(meta, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
