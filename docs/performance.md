# Performance: where the time goes, and the Rust kernels

The lab's Python code is the specification. Two measured hot paths also have a Rust
implementation (PyO3 and maturin, in `native/`), which is optional, gives
**bit-identical** results, and is used automatically when installed.

## 1. Profile first

A full development study (seven trend variants, two benchmarks, the gap test and the
cost sensitivity reruns, 2,000 bootstrap paths) on data shaped like the development
period: BTC and ETH, about 47,000 hourly bars each. Measured with `cProfile`, pure
Python:

| Where | Share of the study |
| --- | --- |
| `Backtester.run`, the hourly loop (14 runs) | **94%** |
| of which: pandas row lookups, timestamp boxing, `LotBook.qty` sums and other per-hour interpreter overhead | most of it |
| of which: the rule's own `decide()` | about 9% |
| `block_bootstrap` (2,000 paths) | 6% |
| everything else (indicators, metrics, reports) | under 1% |

So the engine's hourly loop was the one hot path that mattered today. The bootstrap is
small at 2,000 paths, but it grows linearly with the number of paths, and the next lab
steps (combinatorial purged cross-validation, the probability of backtest overfitting,
Monte Carlo of the regime model) need tens of thousands. It was ported too, and is
benchmarked at both sizes below.

## 2. What runs in Rust, and what deliberately does not

| Stays in Python | Moves to Rust |
| --- | --- |
| The rule: `indicators()` and `decide()` | Filling yesterday's orders at the next bar's open, sells before buys |
| The tax model and the 31 December settlement | Hourly stop and take-profit checks against each bar's low and high |
| The final liquidation and after-tax value | Cash, fees, the take-profit reserve and FIFO tax lots |
| The random draws of the bootstrap | Building each bootstrap path and its CAGR, Sharpe, drawdown and worst-month statistics, in parallel |
| Every report and statistic over the paths | |

**The rule stays in Python on purpose.** The live signal command calls the same
`decide()` as the backtest. Porting the rule to Rust would make the backtested rule and
the traded rule two implementations that can drift apart, which is exactly what the
strategy interface was designed to prevent. The cost is that the rule's Python code is
now most of the remaining run time.

**The random draws stay in NumPy on purpose.** Both implementations then resample
identical index paths, so the Rust bootstrap can be checked against the reference value
by value. Generating the random numbers in Rust would be faster, but it would be a
different random stream, and "the same up to sampling noise" cannot be tested as
tightly as "identical".

## 3. Equivalence: identical, not "close"

`tests/test_native_equivalence.py` runs both implementations on the same inputs and
requires *exact* equality of every fill, realisation, daily equity and exposure value,
fee, tax amount, liquidation value and bootstrap statistic. It covers five rules
(including one that rebalances, stops out and takes profit constantly, to stress the
lot bookkeeping), missing hours and a whole missing day, three cost and tax settings,
optimistic intrabar ordering, a run that ends on 31 December, and bootstrap path
lengths around NumPy's internal block sizes.

Exact equality is possible because the kernels copy the reference's floating-point
operation order:

- **CPython's `sum()`.** From Python 3.12, `sum()` over floats uses Neumaier's
  compensated summation; 3.11 adds naively. The reference sums lot quantities and
  holdings with `sum()`, so the kernel does whichever the running interpreter does.
  This is not cosmetic: with the wrong one, 6 of the 15 engine equivalence cases fail.
  CI runs the Rust path on 3.11 and 3.13 for this reason.
- **NumPy's pairwise summation** behind `mean()` and `std()`: blocks of up to 128 values
  with eight interleaved accumulators, split in two recursively.
- **`np.quantile`'s linear method**: virtual index `(n - 1) * q`, NaN if any value is
  NaN, and the switch of interpolation formula at a weight of 0.5. An algebraically
  equal index formula, `n * q + (1 - q) - 1`, rounds differently for about a third of
  series lengths, so the tests check every length from 31 to 399 days.
- **Python's `min()` and `max()`** return the first argument on ties, which Rust's
  `f64::min` and `f64::max` do not promise.

**Identical on the same machine, not across machines.** NumPy picks its vectorised
code at run time from the CPU's instruction sets, and functions such as `np.log` give
results that differ in the last digit between, say, an AVX-512 and an AVX2 machine.
Measured here: the *Python reference alone*, run twice on the same data with AVX-512
switched off the second time (`NPY_DISABLE_CPU_FEATURES`), gives fees of
1057.5043459508872 and 1057.5043459508888. So "bit-identical" means: same inputs, same
machine, same library versions. CI's research job runs on whatever CPU GitHub assigns,
which is why rerunning unchanged code there can still change the 15th or 16th digit of
a committed result. (On a different machine, NumPy 2.5 kept AVX-512 on despite that
setting, so the measurement could not be repeated there; the drift itself is real, see
the committed metrics.) The trial log therefore treats Sharpe ratios of the same spec
that agree to 12 significant digits as one result, so such a rerun is not logged as a
new trial.

A tolerance would have been easier to reach, but it hides the kind of bug this lab
exists to catch: an off-by-one-hour fill or a stop checked against the wrong bar can
move results by less than a loose tolerance. If the two engines ever disagree, the
Python one is right by definition, and the test says which number differs.

## 4. Benchmark

`uv run python benchmarks/bench_native.py` (results in `benchmarks/results.json`).
Synthetic data shaped like the development period, so it needs no network and never
touches the holdout. Both implementations get the same number of timed runs and the
best one is kept; every timed pair is checked for identical results. Machine: 4-core
Intel Xeon at 2.1 GHz (a cloud VM), Python 3.13, NumPy 2.5, pandas 3.1.

| Task | Python | Rust | Speedup |
| --- | --- | --- | --- |
| Engine, one run of the primary trend rule | 0.73 s | 0.17 s | 4.4x |
| Engine, one run of buy-and-hold | 0.72 s | 0.08 s | 9.1x |
| Block bootstrap, 2,000 paths × 1,762 days | 0.44 s | 0.09 s | 5.0x |
| Block bootstrap, 20,000 paths × 1,762 days | 5.3 s | 0.62 s | 8.5x |
| **Full development study** (7 variants and all checks) | **12.4 s** | **2.2 s** | **5.6x** |

How to read it:

- **The Python side is a fair baseline.** The reference builds each bootstrap index
  path with vectorised NumPy (`_indices`), not a per-element Python loop. An earlier
  version of this table timed the loop, which made the Rust bootstrap look 16 to 18
  times faster; against the vectorised reference it is 5 to 8.5 times. The vectorised
  path is tested to equal the plain loop exactly.
- **The engine speedup is capped by the rule, by design.** Buy-and-hold barely calls
  its rule and gains about 9x; the trend rule's `decide()` and the pandas row it reads
  are most of its 0.17 s. The hourly loop itself, about 42,000 simulated hours, takes
  a few milliseconds in Rust.
- **The bootstrap number uses four threads.** Limited to one thread
  (`RAYON_NUM_THREADS=1`), 20,000 paths take about 1.2 s, so about 4.4x. Much of the
  remaining time is the NumPy random draws, kept in Python for the reason above.
- **Small absolute numbers.** A study that takes 12 seconds was never a bottleneck by
  itself. What the speedup buys is the next set of tests: a CPCV/PBO grid over many
  variants and folds runs the engine hundreds of times, and the bootstrap tens of
  thousands of paths.

## 5. Install, fallback and CI

```bash
uv sync --extra dev                    # pure Python, no Rust toolchain needed
uv sync --extra dev --group native     # also builds the Rust kernels (needs Rust)
QUANTDESK_NATIVE=0 uv run pytest       # force the Python reference for one run
pip install ./native                   # the kernels without uv (needs Rust and maturin)
```

The kernels are a uv dependency group, not a package extra. An extra would end up in
the package metadata, and pip would then look for `quantdesk-native` on PyPI, where
it is not published (and where anyone could publish a package of that name).
`native/pyproject.toml` lists the Rust sources as uv cache keys, so editing a `.rs`
file rebuilds the extension on the next `uv sync` instead of reusing the old binary.

`Backtester(..., implementation=...)` and `block_bootstrap(..., implementation=...)`
take `"auto"` (default: Rust if importable, else Python), `"python"` or `"native"`
(Rust, or an error: an explicit request never falls back silently).

The kernels are a separate package (`quantdesk-native`) rather than part of the main
one, so a plain install never needs a compiler. The Rust code is split into a
pure-Rust crate (`native/core`, all the logic, tested with `cargo test`) and a thin
PyO3 binding crate that only converts arguments and results.

CI's `native` job checks formatting and clippy lints, runs the Rust unit tests, builds
the extension into the locked environment, then runs the whole Python suite twice:
once on the Rust path, where the equivalence tests are not allowed to skip, and once
forced onto the reference path. The research workflows install without the extension,
so every published study result is still produced by the Python reference.

## 6. CPCV and PBO stay in Python

The bootstrap was ported partly in anticipation of the overfitting check. Measured once it
existed, on the seven development trials (1,738 days), NumPy only:

| Step | Time |
| --- | --- |
| PBO with 16 blocks (12,870 halvings) | about 17 ms |
| PBO with 20 blocks (184,756 halvings) | about 270 ms |
| CPCV, 10 groups, 2 tested (45 splits, 9 paths) | about 7 ms |
| PBO bootstrap band, 200 resampled histories | about 3 s |

Both work on per-block sums, so the cost is a few matrix products rather than a loop
over days. A Rust port would save milliseconds and add a second implementation to keep
identical, so there is none.
