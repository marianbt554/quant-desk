# Crypto Donchian study: single locked run

Study `crypto_donchian_v1`, rule code hash `cc9ac16d0b0385a9`. Pre-registration: [PREREGISTRATION.md](../PREREGISTRATION.md). Start capital 10,000; costs 0.40% fee plus 10 bp slippage per side; simplified § 23 EStG tax at 30%, paid each 31 December. *After-tax* also sells everything at the end and pays the tax due. Sharpe uses daily returns, a zero risk-free rate (cash earns nothing) and 365 days a year; DSR is the deflated Sharpe ratio over every trial of this study in the period.

## Verdict: FAIL

The primary must pass all four conditions in D and C, and in S (second use, which can only stop a pass).

| Condition | D (dev) | C (clean BTC) | S (second use) |
| --- | --- | --- | --- |
| After-tax CAGR above 0 | yes | yes | yes |
| Deflated Sharpe at least 0.95 | **no** | yes | **no** |
| Worst drawdown at most 25% | **no** | **no** | yes |
| Sharpe above buy-and-hold BTC | yes | yes | **no** |

## D. Development, 2018-09 to 2022-12

Scored 2018-09-01 to 2022-12-31 (1583 days). Status: seen (the first crypto rule was developed on it); first use for this rule. Data: Binance hourly klines (data.binance.vision, checksummed). Trials of this study in this period: 5.

| | CAGR | After-tax | Vol | Sharpe | DSR | Worst DD | Avg exposure | Fills | Fees (of start) | Tax paid (of start) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| buy_and_hold_btc (never rebalanced) | 21.6% | 21.5% | 72.3% | 0.64 |  | 76.6% | 99.9% | 1 | 0.4% | 0.0% |
| buy_and_hold_btc_eth (never rebalanced) | 31.3% | 31.2% | 80.6% | 0.75 |  | 76.8% | 99.9% | 2 | 0.4% | 0.0% |
| **donchian_ens** (primary) | 12.9% | 12.9% | 14.9% | 0.89 | 0.95 | 28.6% | 12.2% | 316 | 6.4% | 37.1% |
| donchian_ens_novt | 33.4% | 33.4% | 40.3% | 0.92 | 0.96 | 53.4% | 35.4% | 736 | 66.3% | 146.8% |
| donchian_20 | 13.5% | 13.5% | 16.9% | 0.83 | 0.94 | 23.8% | 13.3% | 156 | 14.3% | 40.6% |
| donchian_ens_late | 12.1% | 12.1% | 14.7% | 0.85 | 0.94 | 27.0% | 11.9% | 304 | 6.0% | 36.4% |
| donchian_ens_btc | 10.7% | 10.7% | 15.2% | 0.75 | 0.92 | 28.0% | 13.7% | 266 | 10.6% | 33.0% |
| first rule, for reference (not a trial) | 9.4% | 9.4% | 13.2% | 0.75 |  | 21.3% | 12.2% | 360 | 11.4% | 27.3% |

**Primary in this period: FAIL**

- After-tax CAGR above 0: yes
- Deflated Sharpe at least 0.95: **no**
- Worst drawdown at most 25%: **no**
- Sharpe above buy-and-hold BTC: yes

Risk-matched baselines (a constant weight in the benchmark, rest in cash, scaled to the primary's volatility with hindsight, rebalanced daily at no cost):

| Baseline | Weight | CAGR | Sharpe | Worst DD |
| --- | --- | --- | --- | --- |
| buy_and_hold_btc, risk-matched | 20.6% | 8.8% | 0.64 | 23.0% |
| buy_and_hold_btc_eth, risk-matched | 18.4% | 10.6% | 0.75 | 21.4% |

Block bootstrap (2000 paths, mean block 7 days, primary and buy-and-hold BTC on the same resampled days): P(primary Sharpe > BTC Sharpe) = 0.73; primary Sharpe 5th to 95th percentile 0.06 to 1.75; median worst drawdown 19.0%, 95th percentile 33.8%.

Crash windows (primary, buy-and-hold BTC, risk-matched BTC):

| Window | Dates used | Primary | BTC | Risk-matched BTC | Primary worst DD | BTC worst DD |
| --- | --- | --- | --- | --- | --- | --- |
| 2018 bear market (clipped) | 2018-08-31 to 2018-12-15 | -3.4% | -54.6% | -14.2% | 3.6% | 56.4% |
| COVID crash | 2020-03-07 to 2020-03-16 | -2.2% | -43.4% | -9.0% | 2.3% | 46.0% |
| May 2021 crash | 2021-05-09 to 2021-05-23 | -9.5% | -40.5% | -9.6% | 10.0% | 40.5% |
| LUNA collapse | 2022-05-04 to 2022-05-18 | -0.5% | -27.7% | -6.2% | 0.5% | 27.7% |
| Celsius / 3AC | 2022-06-08 to 2022-06-18 | -0.0% | -37.2% | -8.8% | 0.0% | 37.2% |
| FTX collapse | 2022-11-05 to 2022-11-21 | -2.7% | -25.9% | -5.6% | 2.7% | 25.9% |

Gap test: every coin gaps down 30.0% the day after 2020-08-17, when the primary was 47.0% invested; one-day loss 14.9%. The rule has no intraday stop, so the whole gap is taken.

Cost and tax sensitivity (primary):

| Fee | Slippage | Tax rate | CAGR | Sharpe | After-tax CAGR | Worst DD |
| --- | --- | --- | --- | --- | --- | --- |
| 0.1% | 5 bp | 30.0% | 13.7% | 0.94 | 13.7% | 27.6% |
| 0.8% | 20 bp | 30.0% | 11.7% | 0.82 | 11.7% | 30.0% |
| 0.4% | 10 bp | 0.0% | 18.5% | 1.34 | 18.5% | 19.5% |
| 0.4% | 10 bp | 45.0% | 9.5% | 0.64 | 9.5% | 32.9% |

Data quality:

- BTCUSDT: 80581 bars 2017-08-17 to 2026-10-31; 170 missing hours, longest gap 32h
- ETHUSDT: 80581 bars 2017-08-17 to 2026-10-31; 170 missing hours, longest gap 32h

## C. Clean check, BTC only, 2013 to 2017

Scored 2013-01-01 to 2017-12-31 (1826 days). Status: never scored by this lab; BTC only. Data: Bitstamp public API, hourly BTC/USD. Trials of this study in this period: 4.

| | CAGR | After-tax | Vol | Sharpe | DSR | Worst DD | Avg exposure | Fills | Fees (of start) | Tax paid (of start) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| buy_and_hold_btc (never rebalanced) | 301.2% | 300.8% | 92.9% | 1.97 |  | 84.9% | 99.9% | 1 | 0.4% | 0.0% |
| **donchian_ens** (primary) | 69.1% | 68.2% | 26.2% | 2.14 | 1.00 | 35.2% | 20.5% | 286 | 51.5% | 497.1% |
| donchian_ens_novt | 194.0% | 189.5% | 62.5% | 2.04 | 1.00 | 65.9% | 45.9% | 435 | 786.9% | 7126.1% |
| donchian_20 | 76.9% | 76.9% | 28.1% | 2.18 | 1.00 | 38.2% | 20.6% | 126 | 73.7% | 701.3% |
| donchian_ens_late | 68.3% | 67.6% | 27.1% | 2.06 | 1.00 | 35.0% | 20.6% | 298 | 54.0% | 496.4% |
| first rule, for reference (not a trial) | 17.8% | 17.8% | 12.9% | 1.34 |  | 27.1% | 14.7% | 397 | 25.6% | 53.2% |

**Primary in this period: FAIL**

- After-tax CAGR above 0: yes
- Deflated Sharpe at least 0.95: yes
- Worst drawdown at most 25%: **no**
- Sharpe above buy-and-hold BTC: yes

Risk-matched baselines (a constant weight in the benchmark, rest in cash, scaled to the primary's volatility with hindsight, rebalanced daily at no cost):

| Baseline | Weight | CAGR | Sharpe | Worst DD |
| --- | --- | --- | --- | --- |
| buy_and_hold_btc, risk-matched | 28.2% | 61.8% | 1.97 | 34.6% |

Block bootstrap (2000 paths, mean block 7 days, primary and buy-and-hold BTC on the same resampled days): P(primary Sharpe > BTC Sharpe) = 0.66; primary Sharpe 5th to 95th percentile 1.14 to 3.23; median worst drawdown 29.3%, 95th percentile 46.8%.

Outside the paper's 2015-01 to 2025-03 sample (before the paper's sample, 2013-01-01 to 2014-12-31): primary 383.9% (Sharpe 2.72, worst drawdown 33.2%), buy-and-hold BTC 2312.4% (Sharpe 1.97, worst drawdown 72.5%).

Crash windows (primary, buy-and-hold BTC, risk-matched BTC):

| Window | Dates used | Primary | BTC | Risk-matched BTC | Primary worst DD | BTC worst DD |
| --- | --- | --- | --- | --- | --- | --- |
| April 2013 crash | 2013-04-09 to 2013-04-17 | -15.5% | -60.7% | -17.1% | 15.5% | 70.3% |
| Mt. Gox bear market | 2013-11-30 to 2015-01-14 | -33.2% | -84.7% | -34.1% | 33.3% | 84.9% |
| China exchange ban | 2017-09-01 to 2017-09-15 | -6.4% | -24.8% | -7.0% | 7.6% | 34.4% |

Gap test: every coin gaps down 30.0% the day after 2016-05-28, when the primary was 99.9% invested; one-day loss 24.3%. The rule has no intraday stop, so the whole gap is taken.

Cost and tax sensitivity (primary):

| Fee | Slippage | Tax rate | CAGR | Sharpe | After-tax CAGR | Worst DD |
| --- | --- | --- | --- | --- | --- | --- |
| 0.1% | 5 bp | 30.0% | 71.3% | 2.19 | 70.4% | 34.3% |
| 0.8% | 20 bp | 30.0% | 66.1% | 2.08 | 65.1% | 36.4% |
| 0.4% | 10 bp | 0.0% | 89.8% | 2.96 | 89.7% | 15.9% |
| 0.4% | 10 bp | 45.0% | 58.0% | 1.68 | 56.5% | 46.2% |

Data quality:

- BTCUSD: 53352 bars; 0 missing hours; 4137 hours without trades (7.8%), kept as flat bars

## S. Second use, 2023-01 to 2026-10

Scored 2023-01-01 to 2026-10-31 (1400 days). Status: SECOND USE (the first rule's holdout); can only stop a pass. Data: Binance hourly klines (data.binance.vision, checksummed). Trials of this study in this period: 5.

| | CAGR | After-tax | Vol | Sharpe | DSR | Worst DD | Avg exposure | Fills | Fees (of start) | Tax paid (of start) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| buy_and_hold_btc (never rebalanced) | 49.5% | 49.3% | 46.1% | 1.10 |  | 53.0% | 99.9% | 1 | 0.4% | 0.0% |
| buy_and_hold_btc_eth (never rebalanced) | 36.3% | 36.1% | 48.8% | 0.88 |  | 57.6% | 99.9% | 2 | 0.4% | 0.0% |
| **donchian_ens** (primary) | 5.8% | 5.8% | 13.5% | 0.49 | 0.79 | 17.6% | 22.5% | 326 | 9.0% | 12.7% |
| donchian_ens_novt | 6.2% | 6.1% | 26.1% | 0.36 | 0.71 | 31.9% | 43.4% | 765 | 30.6% | 21.6% |
| donchian_20 | 4.4% | 4.4% | 15.4% | 0.36 | 0.71 | 21.4% | 20.4% | 159 | 17.6% | 7.7% |
| donchian_ens_late | 5.6% | 5.6% | 13.4% | 0.47 | 0.78 | 20.2% | 22.4% | 335 | 9.6% | 14.1% |
| donchian_ens_btc | 6.5% | 6.5% | 15.9% | 0.48 | 0.78 | 25.6% | 27.9% | 339 | 16.6% | 20.8% |
| first rule, for reference (not a trial) | 6.2% | 6.1% | 12.8% | 0.53 |  | 15.9% | 21.2% | 436 | 18.0% | 11.3% |

**Primary in this period: FAIL**

- After-tax CAGR above 0: yes
- Deflated Sharpe at least 0.95: **no**
- Worst drawdown at most 25%: yes
- Sharpe above buy-and-hold BTC: **no**

Risk-matched baselines (a constant weight in the benchmark, rest in cash, scaled to the primary's volatility with hindsight, rebalanced daily at no cost):

| Baseline | Weight | CAGR | Sharpe | Worst DD |
| --- | --- | --- | --- | --- |
| buy_and_hold_btc, risk-matched | 29.2% | 14.9% | 1.10 | 18.4% |
| buy_and_hold_btc_eth, risk-matched | 27.6% | 11.5% | 0.88 | 19.5% |

Block bootstrap (2000 paths, mean block 7 days, primary and buy-and-hold BTC on the same resampled days): P(primary Sharpe > BTC Sharpe) = 0.05; primary Sharpe 5th to 95th percentile -0.39 to 1.33; median worst drawdown 19.8%, 95th percentile 35.7%.

Outside the paper's 2015-01 to 2025-03 sample (after the paper's sample, 2025-03-20 to 2026-10-31): primary 0.1% (Sharpe 0.05, worst drawdown 15.4%), buy-and-hold BTC -10.7% (Sharpe 0.04, worst drawdown 53.0%).

Crash windows (primary, buy-and-hold BTC, risk-matched BTC):

| Window | Dates used | Primary | BTC | Risk-matched BTC | Primary worst DD | BTC worst DD |
| --- | --- | --- | --- | --- | --- | --- |
| Aug 2024 carry unwind | 2024-07-29 to 2024-08-07 | -2.3% | -17.4% | -5.3% | 2.4% | 19.1% |
| Feb-Apr 2025 sell-off | 2025-01-20 to 2025-04-08 | -5.5% | -25.4% | -7.6% | 6.4% | 28.1% |
| Oct 2025 liquidation cascade | 2025-10-06 to 2025-10-17 | -6.5% | -14.6% | -4.4% | 6.8% | 14.6% |

Gap test: every coin gaps down 30.0% the day after 2023-12-08, when the primary was 64.8% invested; one-day loss 19.8%. The rule has no intraday stop, so the whole gap is taken.

Cost and tax sensitivity (primary):

| Fee | Slippage | Tax rate | CAGR | Sharpe | After-tax CAGR | Worst DD |
| --- | --- | --- | --- | --- | --- | --- |
| 0.1% | 5 bp | 30.0% | 7.4% | 0.60 | 7.4% | 15.7% |
| 0.8% | 20 bp | 30.0% | 3.6% | 0.33 | 3.5% | 20.7% |
| 0.4% | 10 bp | 0.0% | 8.6% | 0.70 | 8.6% | 15.4% |
| 0.4% | 10 bp | 45.0% | 4.5% | 0.38 | 4.4% | 20.1% |

Data quality:

- BTCUSDT: 80581 bars 2017-08-17 to 2026-10-31; 170 missing hours, longest gap 32h
- ETHUSDT: 80581 bars 2017-08-17 to 2026-10-31; 170 missing hours, longest gap 32h
