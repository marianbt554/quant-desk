# Pre-registration: a published Donchian trend ensemble for the Trader's crypto sleeve

Written and committed **before any code for this study exists and before any result of
it was computed**. Anything added later is marked as added later, with its date.

## Why this study

The lab's first crypto rule (the share of four moving averages, with volatility
targeting and an ATR stop) failed both its development period and its one-time
holdout against buy-and-hold BTC, and was dropped. Its small edge came mostly from
holding little. Marian approved testing one more trend rule for the Trader's 15% crypto
sleeve, on two conditions: its parameters come from a published source and are not
fitted here, and every reuse of data that has already been seen is labelled and
counted.

## Question

Does a published, unchanged Donchian channel ensemble beat buy-and-hold Bitcoin on a
risk-adjusted basis, after costs and German tax, in **every** period this lab can test
it on, with a worst drawdown the Trader can live with?

## The rule (primary, fixed now)

Source: Zarattini, Pagani and Barbon (2025), *Catching Crypto Trends: A Tactical
Approach for Bitcoin and Altcoins*, Swiss Finance Institute Research Paper 25-80 (SSRN
5209907), section 4. Their Bitcoin model, unchanged except where listed below.

For each lookback *n*, on daily closes:

- the channel's upper band is the highest close of the last *n* days, today included;
  the lower band the lowest; the middle band their average;
- **enter** long when today's close is the upper band (a new *n*-day closing high);
- the **trailing stop** for tomorrow is the higher of today's stop and today's middle
  band (on the entry day, the middle band); it never moves down;
- **exit** at the first close below the stop that held that day; then flat until the
  next new *n*-day high.

Each lookback is one model that is either in (1) or out (0). The **signal** is the
average of the nine models with lookbacks **5, 10, 20, 30, 60, 90, 150, 250 and 360
days**, so it moves in steps of 1/9 between 0 and 1.

**Sizing**: target weight of a coin = sleeve × min(1, signal × 25% / σ), where σ is the
coin's realised volatility over the last 90 days (daily log returns, annualised with
365 days), as in the paper's volatility targeting at 25%.

**Universe**: BTC and ETH, each with half of the trading capital as its sleeve, as in
the first crypto study. Long or cash. Exits are the channel stops on daily closes; there
is no intraday stop.

### Deviations from the paper, decided now

1. **No leverage.** The paper caps the position at 200% of capital; this desk does not
   borrow, so the cap is 100% of the sleeve. In calm markets the rule will hold less
   than the paper's.
2. **Two coins at half capital each.** The paper's Bitcoin model is one coin with all
   the capital; its multi-coin portfolio is a ranked top-20 rotation, which this desk
   does not trade. The BTC-only form is a registered trial and is the form tested in
   the clean period (below), where ETH does not exist.
3. **Execution a day later.** Decisions are made on day D's close and filled at the
   open of the 01:00 UTC hourly bar of D+1, as for every crypto rule in this lab. The
   paper's backtest trades at the close it reads.
4. **Rebalancing band.** A trade smaller than 5% of capital is skipped (the lab's
   setting for the first crypto rule). The paper uses a 20% relative threshold. Opening
   and closing a position are always traded.
5. **Costs and tax.** The lab's crypto cost model: 0.40% fee plus 10 bp slippage per
   side (the paper's main results assume 10 bp in total), and the simplified § 23 EStG
   tax model with a 30% rate, settled each 31 December. Cash earns nothing.

The volatility estimator is the lab's existing one (log returns, sample standard
deviation); the paper says "90-day annualized volatility" without more detail.

## Robustness trials (counted, never candidates)

All logged in the trial log under study `crypto_donchian_v1` and counted in the
deflated Sharpe ratio and the overfitting check. None can replace the primary.

| Trial | Change from the primary | Why |
| --- | --- | --- |
| `donchian_ens` (primary) | | |
| `donchian_ens_novt` | no volatility targeting: weight = sleeve × signal | is the sizing or the signal doing the work? |
| `donchian_20` | one channel, 20 days (Donchian's original), volatility-targeted | does the ensemble matter? |
| `donchian_ens_late` | traded one day late | what a slow approval in Telegram costs |
| `donchian_ens_btc` | BTC only, all capital as one sleeve | the paper's universe; two-coin periods only |

In the clean BTC period only BTC exists, so the first four trials run in their BTC-only
form there (and `donchian_ens_btc` would be the same as the primary, so it is not run
twice).

## Data, periods and how often each has been used

| Period | Scored days | Data | Status in this lab | Role |
| --- | --- | --- | --- | --- |
| **D. Development** | 2018-09-01 to 2022-12-31 | Binance hourly BTCUSDT and ETHUSDT (checksummed), from 2017-08-17 for warm-up | **seen**: the first crypto rule was developed on it (scored from 2018-03-30) | first use for this rule; overfitting check |
| **C. Clean check** | 2013-01-01 to 2017-12-31 | Bitstamp hourly BTC/USD from its public API, from 2011-12-01 for warm-up | **never scored** by this lab | BTC-only form of the rule |
| **S. Second use** | 2023-01-01 to 2026-10-31 | Binance hourly BTCUSDT and ETHUSDT | **seen**: the first rule's one-time holdout (run once, then once more as a declared engine-bug correction) | second use, labelled as such; can only stop a pass |
| **P. Paper trading** | from the first day after merge, if the rule passes | live Binance data | unseen | the Desk's simulated paper book; checks the live signal matches this code |

Development starts on 2018-09-01 because the longest channel needs 360 days of history
and Binance data begins on 2017-08-17; every trial starts on the same day.

Honest limits:

- **The paper's own sample was 1 January 2015 to 19 March 2025.** So periods D and most
  of S, and the 2015 to 2017 part of C, are inside the data the authors had when they
  chose these lookbacks. Only **2013 to 2014** (inside C) is before their sample, and
  only **20 March 2025 to 31 October 2026** (inside S) is after it. Both windows are
  reported separately, as diagnostics. The study can confirm the rule; only paper
  trading can test it on data nobody has seen.
- Everyone who looks at this knows what Bitcoin did in 2013 to 2026. "Never scored"
  means no result of this lab used those days, not that the market history is unknown.
- Period C is Bitstamp in US dollars, D and S Binance in USDT. Bitstamp's API fills an
  hour with no trades with a flat bar at the last price; those bars are kept, and the
  data quality report counts them. Unlike Binance's files, the API has no published
  checksums, so the SHA-256 of the series used is recorded instead, and a later run on
  different data fails.

A **data-use ledger** (`research/data_uses.json`) is added with this study. It lists
every time a study scored a crypto period, backfilled from the git history for the
first study, and the locked run of this study appends its own uses. The count for
2023 to 2026 becomes 2 studies (3 runs).

## Benchmarks and references

1. **Buy-and-hold BTC**: bought once on the first day, never rebalanced, same costs and
   tax (held over a year, so it pays no tax). The pass bar compares against it.
2. **Buy-and-hold BTC/ETH**: half in each, bought once, never rebalanced (periods D and
   S). Reported, not in the bar.
3. **Risk-matched baselines**: a constant weight in each benchmark scaled to the rule's
   volatility, as in the first study. They show what simply holding less would have
   done.
4. **The failed first rule** (`trend_ensemble_vt_stop`, unchanged) over the same days,
   for reference: in its BTC/ETH form in D and S, and in a BTC-only form in C. It is not
   a trial of this study and is not logged as one.

## Pass bar (primary rule)

The same four conditions as the first crypto rule, so the two rules face one bar. In a
period, the primary **passes** if:

1. its CAGR after costs, with everything sold at the end and the tax paid, is above 0;
2. its deflated Sharpe ratio is at least **0.95**, counting every trial of this study in
   that period;
3. its worst drawdown (daily, after costs and tax payments) is at most **25%**;
4. its Sharpe ratio is above buy-and-hold BTC's in the same period.

The rule passes the study only if it passes in **D and C, and in S**. Period S is a
second use: it can stop a pass, it cannot make a failing rule pass. A tie counts as not
above. Sharpe ratios use daily returns, a zero risk-free rate and 365 days a year, as in
the first study.

## What a pass or a fail would mean

- **Fail:** the rule is dropped, not re-tuned. This would be the second crypto trend
  rule to fail here; whether trend rules stay the Trader's main crypto signal at all is
  then Marian's decision.
- **Pass:** paper trading (period P) starts in the Desk's simulated paper book. Nothing
  is traded with money, and the rulebook changes only if Marian approves it.

## Also reported (diagnostics, not in the bar)

- A stationary block bootstrap (2,000 paths, mean block 7 days, the lab's default seed),
  resampling the primary and buy-and-hold BTC together: how often the rule's Sharpe
  ratio beats buy-and-hold's.
- Named crash windows: the first study's lists for D and S, and for C the April 2013
  crash (2013-04-09 to 2013-04-17), the Mt. Gox bear market (2013-11-30 to 2015-01-14)
  and the China exchange ban (2017-09-01 to 2017-09-15).
- A synthetic 30% gap on the day the rule was most invested.
- Cost and tax sensitivity: fees of 0.10% plus 5 bp, and double the default; tax at 0%
  and 45%.
- Average exposure, turnover and number of trades.
- The two sub-windows outside the paper's sample (2013 to 2014 and 2025-03-20 to
  2026-10-31): the primary's and buy-and-hold's return, Sharpe ratio and worst drawdown.

## Overfitting check

PBO and CPCV over the development-period trials (all five), with the lab's registered
settings: PBO by CSCV with 16 blocks; CPCV with 10 groups, 2 tested at a time, purge 0,
embargo 20 days; a PBO bootstrap band from 200 histories in blocks of about 20 days,
seed 0. Five similar trials make PBO noisy; it is reported, not used in the bar.

## Run once

Before the first run on real data, the trials, their parameters, the periods, the data
sources, the costs, the tax, the bar and a hash of the rule's code are frozen in a
committed spec file. All three periods are computed together in that one run, in CI,
and the code refuses a second run. The only exception is a correction for an engine
bug, requested in writing before it runs; it re-runs the same frozen rule and cannot
upgrade the verdict. If the data cannot be fetched or fails its checks, the run stops
before computing any result, and nothing is recorded. The code is built and tested on
synthetic data only.
