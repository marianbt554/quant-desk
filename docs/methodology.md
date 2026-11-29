# Methodology and design choices

This note explains *why* the lab is built the way it is: the choice made, the
alternatives rejected, and the mistake each part prevents. It is written so that every
line of the code can be defended in an interview.

## 1. The question the lab answers

"Does this rule have an edge after costs and tax, on data it was not designed on, that is
larger than what luck and the number of variants tried would produce?" Anything short of
that (a nice equity curve, a high in-sample Sharpe) is not evidence.

## 2. Data

**Choice**: Binance public hourly spot klines from data.binance.vision, BTCUSDT and ETHUSDT,
from August 2017.

**Why hourly**: a trend rule decides once a day, but stops trigger inside the day. Daily bars
cannot tell whether a stop was hit, or whether the low came before or after the high.

**Why this source**: free, keyless, long history, and every monthly file has a published
SHA-256 checksum. Files are verified on download, and their hashes go into
`research/data_manifest.json`, so a re-run on different bytes fails loudly.

**Rejected**: exchange REST APIs (rate limits, no checksums, region blocks), Yahoo daily
data (no intraday highs and lows), paid vendors (cost, and the repo should be reproducible
by anyone).

**Quality checks**: bars with impossible prices (high below open or close, non-positive
prices) are rejected; missing hours are counted and reported. Binance changed spot
timestamps from milliseconds to microseconds in 2025, which the parser detects.

## 3. Development and holdout periods

**Choice**: develop on 2017-08 to 2022-12, test once on 2023-01 to 2026-10.

**Why**: if you look at results and change the rule, the data you looked at is no longer
"out of sample". So the holdout is cut off *before* any development code runs
(`truncate_to`), and only becomes available after the rule is frozen in git. The freeze
stores a hash of the rule; the holdout command refuses to run if the code's rule differs
or if a holdout result already exists.

**Why this split**: the development period contains a full boom and bust (2017-18), a
crash (March 2020), a bull market (2020-21) and a long bear market with two collapses
(LUNA, FTX). The holdout has a recovery, a new high and several sharp sell-offs.

**Rejected**: walk-forward optimisation as the main test. It is useful when parameters are
re-fitted regularly, but this rule has no fitted parameters, and walk-forward with many
windows invites quietly choosing the windowing that looks best.

## 4. The engine

**Choice**: an hourly event loop, decisions once a day.

Timeline: day D's bar is complete at 00:00 UTC on D+1. The rule decides then, and orders
fill at the open of the 01:00 bar (the live job would run shortly after the close, not at
it). Fills pay slippage and fees. Stops are checked on every hourly bar after a position
exists.

**Stop fills**: if the low touches the stop, the fill is at the stop, or at the bar's open
if the bar opened below it (a gap). Assuming a fill at the stop price after a gap is one
of the most common ways backtests understate losses.

**Stop first**: when one hourly bar touches both the stop and the take-profit level, the
order inside the bar is unknowable. The engine assumes the stop hit first, the worse
outcome. A test shows the optimistic assumption gives a different answer, so the choice
matters.

**No leverage**: buys are limited to available cash, and weights are capped at the sleeve
size.

**Rebalance band**: trades smaller than 5% of capital are skipped. Without it,
volatility targeting would trade a little every day and pay fees for nothing.

**Rejected**: vectorised "signal times return" backtests. They are fast, but make it easy
to lose track of when a price was known, and they cannot model stops, gaps, lots or tax.

## 5. Costs and tax

**Costs**: 0.40% per fill (an entry-level spot taker fee: every order is assumed to cross
the spread) plus 10 bp slippage per side. A sensitivity table shows results at a cheaper
(0.10% + 5 bp) and a harsher (0.80% + 20 bp) setting.

**Tax**: FIFO lots, a simplified German private-sale model, settled each 31 December:

- coins held more than a year are sold tax-free;
- short-term gains and losses are netted per year;
- below an exemption limit (600 up to 2023, 1,000 from 2024) no tax is due, but at or
  above it the whole net gain is taxed: it is a cliff, not an allowance;
- net losses carry forward.

The flat personal rate is 30% by default, with 0% and 45% in the sensitivity table. Tax
matters a lot for this comparison: buy-and-hold BTC held over a year pays no tax at all,
while a trend rule realises short-term gains constantly. A rule that only beats
buy-and-hold before tax does not beat it.

## 6. The rule

**Signal**: the share of four simple moving averages (20, 50, 100, 200 days) that the close
is above. Long-or-cash trend following has the best published evidence of any simple rule
(Moskowitz, Ooi and Pedersen 2012; Hurst, Ooi and Pedersen 2017), and has been documented
in crypto (Liu and Tsyvinski 2021; Detzel et al. 2021). An ensemble of lookbacks is used
because picking the single best lookback in hindsight is a form of overfitting.

**Sizing**: `weight = 0.5 × signal × min(1, 20% / 60-day realised vol)`. Volatility
targeting cuts exposure in wild markets. It reliably reduces tail risk; its return benefit
is disputed out of sample (Cederburg et al. 2020), so it is treated as risk control, not as
an edge.

**Stop and risk cap**: a trailing stop three average true ranges below the highest close
since entry, and a cap so a stop-out costs at most 2% of capital
(`weight ≤ 2% / stop distance`). The gap test shows the cap is not a guarantee.

**Rejected**: shorting (crypto's upward drift and violent short squeezes make it costly,
and the desk does not short), leverage, and blended indicator scores mixing slow trend
rules with fast oscillators such as RSI or MACD (weak evidence once corrected for data
snooping; Sullivan, Timmermann and White 1999).

## 7. Judging a result

- **Benchmark**: buy-and-hold BTC, with the same fees and tax. Also a 50/50 BTC/ETH mix.
- **Metrics**: CAGR after costs and tax, after-tax liquidation CAGR, volatility, Sharpe and
  Sortino (zero risk-free rate, 365 days), worst drawdown, worst 30-day return, CVaR of
  30-day returns.
- **Deflated Sharpe ratio**: the probability that the true Sharpe is above zero, after
  accounting for the number of variants tried, the spread of their Sharpe ratios, the
  sample length, skew and fat tails. It is computed from every distinct development trial
  in `research/trial_log.jsonl`. Adding variants raises the bar for all of them.
- **Block bootstrap**: 2,000 stationary-bootstrap paths with a mean block of 7 days,
  resampling the strategy and the benchmark on the same days. It answers "how often does
  the rule beat buy-and-hold if history had been shuffled a bit?"
- **Crash replays and a gap test**: named windows, and a 30% overnight gap on the day the
  rule was most invested.

## 8. Variants and the trial log

Seven variants were registered before any development result existed
(`lab/variants.py`): the primary rule; no stop; with take-profit-half at double the cost;
no volatility targeting; a single 200-day average; a single 50-day average; and
time-series momentum over four lookbacks. Only the primary goes to the holdout. The others
show whether the result depends on one particular choice, and they all count as trials.

## 9. What is not here yet

Fractional Kelly and CVaR are implemented and tested as tools, but they are not switched
on in the rule: Kelly with no proven edge says "bet nothing", and position-level CVaR
limits belong in the portfolio risk engine. GARCH volatility forecasts, the hidden Markov
regime model (to scale risk down only, using filtered probabilities only), and risk parity
weighting come next, each through the lab.
