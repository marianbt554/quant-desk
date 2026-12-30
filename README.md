# quant-desk

This project was built to manage and maintain my own portfolio in a clean, structured way. It is split into two parts: a slow, solid core meant to minimise risk, and a 15% sleeve that has to test and find an edge before it trades real money. The code is written by AI agents under my direction. Agents act as orchestrators only. They cannot place orders, withdraw money, see keys or change rules, and they are not trusted with simulations or arithmetic. That is handled by coded tools verified with tests. Every study and code PR gets an independent deep review of the code and findings, plus my own review. Failures are accepted, and that is the main purpose of the test lab: set the criteria in advance, test, and drop a rule when it fails instead of fine-tuning it until the results look acceptable.

Systematic portfolio research: out-of-sample backtesting, a risk engine and (later)
regime models, for a long-term core portfolio and a small, separately tested trading
sleeve.

This repository is the **testing lab**. Its job is to tell a real edge from a lucky
backtest, and to say so plainly when a rule has no edge. The first study tests a
long-or-cash trend-following rule with volatility-targeted sizing on BTC and ETH,
against simply buying and holding Bitcoin. The second tests two published monthly
trend rules on index and gold ETFs. Both studies fail out of sample, and the write-ups
say why. A third tests a trend "crash brake" for the long-term core, and a fourth a
published Donchian channel ensemble for crypto; both fail too.

> Research code, not investment advice. Nothing here places orders or holds keys.

## What makes the backtests honest

Most backtests look good because of a handful of well-known mistakes. Each one is
handled explicitly, and most are enforced by a test.

| Pitfall | How this repo handles it | Where |
| --- | --- | --- |
| **Lookahead bias** (using data you would not have had) | The rule sees day D only after D closes; orders fill at a later bar's open. A test perturbs all future prices and checks past equity is unchanged. Indicators are checked for causality by recomputing on truncated history. | `backtest/engine.py`, `tests/test_engine.py` |
| **Unrealistic stops** (daily bars hide what happened inside the day) | Stops are checked on hourly highs and lows. A gap through the stop fills at the bar's open, not the stop. If one bar touches both the stop and a profit target, the stop is assumed to have hit first. | `backtest/engine.py` |
| **Ignoring costs** | 0.40% taker fee plus 10 bp slippage per side by default, with a sensitivity table at half and double. | `backtest/costs.py` |
| **Ignoring tax** | FIFO tax lots and a simplified model of § 23 EStG: gains on coins held over a year are tax-free; short-term gains are taxed in full once the year's net gain reaches the exemption limit, tested before carried-forward losses are deducted (BFH IX R 27/04); losses carry forward; tax is paid every 31 December, plus an after-tax liquidation value. | `backtest/tax.py` |
| **Overfitting by trying many variants** | Every variant run is appended to a committed trial log. The deflated Sharpe ratio (Bailey and López de Prado 2014) discounts results by the number and spread of variants tried, and for fat tails. | `lab/trial_log.py`, `lab/stats.py` |
| **Picking the best-looking variant** | PBO by combinatorially symmetric cross-validation (Bailey, Borwein, López de Prado and Zhu 2017) gives the chance that the in-sample best lands in the bottom half out of sample. Combinatorial purged cross-validation (López de Prado 2018), with purging and a 20-day embargo, scores the same choice on 9 complete out-of-sample paths. Every logged trial must be included, checked against the trial log. | `lab/pbo.py`, `lab/cpcv.py`, `lab/overfitting.py` |
| **Peeking at the test set** | Rules are developed on 2017-08 to 2022-12 only; data after that is cut off before anything runs. The rule is then frozen in git and run once on 2023-01 to 2026-10. The code refuses a second holdout run or a rule that differs from the frozen spec. | `lab/splits.py` |
| **Survivorship bias** | The universe is chosen by a rule that could have been applied at the time (the two largest coins in August 2017). A point-in-time universe with delisted coins (LUNA, FTT) is in place for later multi-coin tests. | `data/universe.py` |
| **Luck in a single history** | A stationary block bootstrap (weekly blocks) resamples the strategy and its benchmark together, giving ranges instead of one number. | `lab/bootstrap.py` |
| **Crediting timing for what is really low exposure** | A constant weight in the benchmark, scaled to the rule's volatility, is reported next to every result and every crash window. | `lab/experiment.py` |
| **Crash risk hidden by averages** | Named crash windows are replayed (COVID, LUNA, FTX and others), and a synthetic 30% gap is injected to show what stops cannot protect against. | `lab/stress.py` |
| **Backtest and live code drifting apart** | A rule is two pure functions, `indicators()` and `decide()`. The engine and the live signal command call the same ones. | `strategy/base.py` |
| **Unverifiable data** | Binance public data is checked against each file's SHA-256 checksum, and the hashes are committed, so a re-run can prove it used identical data. | `data/binance.py` |

## The first study

**Rule** (`strategy/trend.py`): for each of BTC and ETH, the signal is the share of four
moving averages (20, 50, 100, 200 days) that today's close is above. Each coin gets half
the capital at most, scaled by `signal × min(1, 20% / realised 60-day volatility)`. A
trailing stop sits three average true ranges below the highest close since entry, and
the position is capped so a stop-out loses at most 2% of capital. Long or cash: no
shorting, no leverage.

**Judged on**: CAGR after costs and tax, worst drawdown, and Sharpe ratio, against
buy-and-hold BTC (and a 50/50 BTC/ETH mix).

**Pass bar** (decided before any result was seen): positive after costs and tax on unseen
data, deflated Sharpe at least 0.95, worst drawdown within 25%, and a Sharpe ratio above
buy-and-hold BTC. A rule that fails is dropped, not re-tuned on the same data.

**Result: the rule failed and was dropped.** Both studies were produced by CI from the
committed code; the holdout rule was frozen in git beforehand.

| Period | Rule CAGR | BTC CAGR | BTC/ETH CAGR | Rule Sharpe | BTC Sharpe | BTC/ETH Sharpe | Rule max DD | BTC max DD | Deflated Sharpe |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Development 2018-03 to 2022-12 | 8.2% | 20.3% | 24.1% | 0.69 | 0.62 | 0.68 | 21% | 77% | 0.90 |
| Holdout 2023-01 to 2026-10 | 6.2% | 49.5% | 36.3% | 0.53 | 1.10 | 0.88 | 16% | 53% | 0.81 |

The rule's drawdowns were far smaller than buy-and-hold's, but **mostly because it held
little** (12% of capital on average in development, 21% in the holdout), not because of its
timing. Next to a constant position in the same coins scaled to the same volatility (a
baseline chosen with hindsight), it was about even in development and well behind in the
holdout (6.2% a year against 14.2% for risk-matched BTC). Its small risk-adjusted edge in
development did not survive out of sample.

An independent code review later found five engine bugs, five lab and CI bugs, and a reversed tax rule. They were
fixed, and the same frozen rule was re-run on the holdout as a pre-registered *correction*,
counted as a second run, not a new test. The numbers above are from the fixed code; the
verdict did not change. Write-ups: [development](research/dev/FINDINGS.md),
[holdout](research/holdout/FINDINGS.md).

## The second study: published trend rules on ETFs

**Rules** (`strategy/monthly_trend.py`), taken unchanged from the papers so that no
parameter is fitted to this data: Faber's (2007) 10-month moving average, and the
long-only form of Moskowitz, Ooi and Pedersen's (2012) 12-month time-series momentum.
Each runs on four equal sleeves (US, European and world equities, gold), long or cash,
checked once a month. Data: Kenneth French's data library for the equity markets and
T-bills, COMEX gold. Costs, a simplified German fund tax (*Abgeltungsteuer* with the 30%
partial exemption for equity funds), and a benchmark of the same sleeves (equal weight,
rebalanced monthly; a never-rebalanced buy-and-hold was added after review).
Everything, including the pass bar and the eight robustness trials, was committed in
[a pre-registration](research/etf_trend/PREREGISTRATION.md) before the first run.

**Result: both rules passed development and failed the one-time holdout.**

| Period | Benchmark CAGR | Buy-and-hold CAGR | Faber CAGR | Momentum CAGR | Benchmark Sharpe | Buy-and-hold Sharpe | Faber Sharpe | Momentum Sharpe | Benchmark max DD | Buy-and-hold max DD | Faber max DD | Momentum max DD |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Development 2001-09 to 2022-12 | 7.3% | 7.9% | 6.2% | 5.7% | 0.50 | 0.57 | 0.59 | 0.54 | 44% | 33% | 19% | 16% |
| Holdout 2023-01 to 2026-09 | 20.0% | 20.3% | 13.7% | 15.6% | 1.33 | 1.36 | 0.95 | 1.05 | 8% | 8% | 8% | 8% |

The rules reliably cut the deep drawdowns of 2008 and 2022, but earned less than
either benchmark, and their edge in risk-adjusted terms was small even in development:
their Sharpe ratio beat the benchmark's in only 56% to 65% of bootstrap histories, and
against a never-rebalanced buy-and-hold one roughly ties and the other falls short. In the calm
bull market of 2023 to 2026 there was no crash to protect against, and they lagged.
45 months cannot tell a dead rule from a bad stretch, but the protocol says a failed
holdout is a stop. The overfitting check (PBO, CPCV) shows the lookback barely matters,
so tuning it would not have helped. Write-up:
[research/etf_trend/FINDINGS.md](research/etf_trend/FINDINGS.md).

## Third study: a trend crash brake for the PM core (failed)

Does putting 50% of the core's equity under Faber's 10-month rule lower risk more
cheaply than simply holding less equity? Pre-registered, built on synthetic data, frozen,
then run once on the US market 1927 to 2000 (primary) and developed markets 2001 to 2026.
The brake cut the worst drawdown from 78% to 64% against a static mix with about the same
average equity share (63% against 78% in 1929 to 1932) and halved the time under water,
though it did not help in the one-month 1987 crash. But after tax it cost 0.76 points a
year (0.62 with the static mix's equity share matched properly), and the bar allowed 0.5,
so it **failed** and is dropped. Before tax it earned slightly *more* than the static mix:
the whole cost is tax paid early, and the simplified tax model leaves out the
*Vorabpauschale*, which would shrink it. Write-up: [research/pm_crash_brake/FINDINGS.md](research/pm_crash_brake/FINDINGS.md).

## Fourth study: a published Donchian trend ensemble for crypto (failed)

The rule from Zarattini, Pagani and Barbon (2025): nine Donchian channels (5 to 360
days) on daily closes, averaged, sized to 25% volatility, with no leverage and BTC and
ETH at half capital each. Pre-registered with every deviation from the paper, built on
synthetic data, frozen, then run once on three periods: development 2018-09 to 2022-12
(already seen), BTC alone 2013 to 2017 from Bitstamp (never scored before), and 2023-01
to 2026-10 (the first rule's holdout, so a **second use**, labelled and counted in a new
data-use ledger).

| Period | Rule CAGR | BTC CAGR | Rule Sharpe | BTC Sharpe | Rule max DD | Deflated Sharpe | Risk-matched BTC CAGR |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Development 2018-09 to 2022-12 | 12.9% | 21.6% | 0.89 | 0.64 | 28.6% | 0.945 | 8.8% |
| BTC only 2013 to 2017 | 69.1% | 301% | 2.14 | 1.97 | 35.2% | 1.00 | 61.8% |
| Second use 2023-01 to 2026-10 | 5.8% | 49.5% | 0.49 | 1.10 | 17.6% | 0.79 | 14.9% |

It beat buy-and-hold BTC on Sharpe and beat a risk-matched BTC position in two periods,
so its timing may have added something there, but the bootstrap support is weak (66% to
73%), and on the development days the first rule did the same; only 2013 to 2017
separates the two. It **failed**: its drawdowns after tax payments were above the 25%
bar in those two periods (inside it without the payments, because the drawdowns span the
31 December tax on a strong year), its deflated Sharpe in development was 0.945, just
under 0.95, and in 2023 to 2026 it clearly lost to BTC, which the second use was
registered to be able to stop. Write-up: [research/crypto_donchian/FINDINGS.md](research/crypto_donchian/FINDINGS.md).

## Quick start

```bash
# Python 3.11+ and uv (https://docs.astral.sh/uv/)
uv sync --extra dev          # exact versions from uv.lock
uv run pytest                # 80+ tests, no network needed
uv run quantdesk fetch       # download and verify hourly BTC/ETH bars (2017-08 to 2022-12)
uv run quantdesk dev         # run the development study, writes research/dev/
uv run quantdesk overfit     # PBO and CPCV over every development trial
uv run quantdesk etf-dev     # ETF trend study, development period (downloads its data)
uv run quantdesk etf-overfit # PBO and CPCV over the ETF study's trials
```

`quantdesk caps portfolio.json caps.json --monthly 400 [--via FUND]` prints the
concentration-cap report for a portfolio file (see [docs/concentration.md](docs/concentration.md)). It only
reports; real holdings and cap settings are kept outside this repository.
`quantdesk lookthrough funds.json --out look_through.json` reads funds' published fact
sheets into look-through data for it (`--look-through look_through.json`).
A holdings file can list share counts instead of values: `quantdesk value holdings.json`
prices them in EUR (Yahoo prices, ECB rates, no key), and `quantdesk caps` then runs the
cap report on today's prices (`--no-live` to use the file's values, dated).

`quantdesk ledger` keeps the desk's record of positions, cash and trades: an append-only
file of events, from which holdings, tax lots and gains are worked out. `value` and `caps`
read it directly (see [docs/ledger.md](docs/ledger.md)). The real one lives outside this
repository.

`quantdesk tax` and `quantdesk sale` read the ledger and work out the German tax record of
a year (loss pots, allowance, fund and coin rules) and what a planned sale would cost in
spread, fee and tax, including how much could be sold with no extra tax (see
[docs/tax.md](docs/tax.md)). Not tax advice.

`quantdesk stress portfolio.json [stress.json]` shows what the holdings would lose if the
crashes of 2000, 2008, 2020 or 2022 happened again, or if one company alone fell by 30, 50
or 75%, looking through funds (see [docs/stress.md](docs/stress.md)). It only reports.

`quantdesk brake-run` and `quantdesk donchian-run` are each study's single locked run on
real data; they refuse to run a second time.

Optional Rust kernels for the hourly engine loop and the block bootstrap (about 6x
faster on a full study, results bit-identical to the Python reference, which stays the
default when Rust is not installed): `uv sync --extra dev --group native`, which needs a
Rust toolchain. Why only those two, and how equality is tested:
[docs/performance.md](docs/performance.md).

`quantdesk freeze` and `quantdesk holdout` exist too, but the holdout is single-use by
design: once `research/holdout/result.json` exists it will not run again, except for a
correction of the same frozen rule requested beforehand in
`research/holdout/corrections.json`.

## Layout

```
src/quantdesk/
  data/       Binance download + checksum verification, Bitstamp hourly history,
              bar building, quality checks,
              point-in-time universe; monthly French-library and gold series
  risk/       volatility (rolling, EWMA, ATR), vol targeting, fractional Kelly,
              VaR / CVaR (historical, Student-t), drawdowns, risk-per-trade sizing
  strategy/   the rule interface and the trend-following rule, plus buy-and-hold;
              the two monthly ETF rules; the crash brake; the Donchian ensemble
  backtest/   hourly event-driven engine, cost model, tax lots and tax model;
              month-end simulator with German fund tax for the ETF study
  pm/         concentration caps per company, fund and sector, looking through
              funds; breach report, ways back under the cap, buy check;
              valuation of share counts at the latest prices in EUR;
              stress tests against four past crashes and single-name falls
  desk/       the ledger: positions, cash per pot, FIFO tax lots, corrections,
              reconciliation against a broker snapshot; the German tax record and
              the cost of a planned sale
  lab/        metrics, deflated Sharpe, block bootstrap, crash replays, trial log,
              dev/holdout split and lock, CPCV and PBO, report writer
native/       optional Rust kernels (PyO3 + maturin): core/ is pure Rust with its own
              unit tests, src/lib.rs only binds it to Python
benchmarks/   Rust vs Python benchmark on synthetic development-period data
research/     committed outputs: trial log, data manifest, dev and holdout reports
docs/         methodology, design notes and performance
```

## Known limitations

- Prices are in USDT and FX to EUR is ignored, including in the tax model.
- The tax model is a simplification for research, not tax advice. Its exemption limit is
  a fixed amount, so results depend on account size (the simulation starts at 10,000).
- Cash earns nothing in the simulation. That understates a rule that sits mostly in cash:
  by very roughly 2 points a year in the 2023 to 2026 holdout.
- Binance prices stand in for the exchange the rule would actually trade on.
- The ETF study uses index proxies in US dollars with month-end data; see its
  [findings](research/etf_trend/FINDINGS.md#caveats) for what that leaves out.
- Crypto history is short. 2017 to 2026 contains only two or three full cycles, so even a
  passing result is weak evidence on its own; paper trading comes next.

## Security

No keys, tokens or personal portfolio data live in this repository. See
[SECURITY.md](SECURITY.md).

## References

Bailey and López de Prado (2014), *The Deflated Sharpe Ratio*. Politis and Romano (1994),
*The Stationary Bootstrap*. Moskowitz, Ooi and Pedersen (2012), *Time Series Momentum*.
Faber (2007), *A Quantitative Approach to Tactical Asset Allocation*. Zarattini, Pagani
and Barbon (2025), *Catching Crypto Trends: A Tactical Approach for Bitcoin and Altcoins*. Hurst, Ooi and Pedersen (2017), *A Century of Evidence on Trend-Following Investing*.
Liu and Tsyvinski (2021), *Risks and Returns of Cryptocurrency*. Moreira and Muir (2017),
*Volatility-Managed Portfolios*. Cederburg et al. (2020), *On the Performance of
Volatility-Managed Portfolios*. Harvey, Liu and Zhu (2016), *... and the Cross-Section of
Expected Returns*. MacLean, Thorp and Ziemba (2011), *The Kelly Capital Growth Investment
Criterion*.

## Licence

MIT. Built with help from Claude Code; see the commit history for what changed and why.
