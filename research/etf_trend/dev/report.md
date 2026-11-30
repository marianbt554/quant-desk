# ETF trend study: dev period

Monthly, 2001-09 to 2022-12 (256 months scored), four equal sleeves (US, European and world equities, gold), start capital 10,000, US dollars. Rules and pass bar: [PREREGISTRATION.md](../PREREGISTRATION.md). Distinct development trials of this study: 8. Rule code hash `5274e294e763924b`.

CAGR is after fees, slippage and the German fund tax paid each December. *After-tax* also sells everything at the end and pays the tax due. Sharpe uses monthly returns in excess of T-bills, annualised. PSR is the probability that the true Sharpe is above zero; DSR also corrects for every trial of this study and is the one the pass bar uses. *Switches* counts sleeve signal changes per year; *trades* counts orders, including monthly top-ups that keep sleeves equal.

The pre-registered benchmark, called buy-and-hold in the pre-registration, is really *equal weight, rebalanced monthly*: every top-up sells winners and realises gains, so it pays tax every year that a real buy-and-hold investor would defer. *Buy-and-hold, never rebalanced* buys 25% of each sleeve once and lets the weights drift; it was added after the first run, after review, and is reported beside the pass bar, not in it.

| Rule | CAGR | After-tax | Vol | Sharpe | PSR | DSR | Max DD | Worst 12m | Avg invested | Switches/yr | Trades/yr |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Equal weight, rebalanced monthly (benchmark) | 7.3% | 6.9% | 13.3% | 0.50 |  |  | 44.0% | -40.5% | 100.1% | 0.0 | 48.0 |
| Buy-and-hold, never rebalanced (added after the run) | 7.9% | 7.0% | 12.8% | 0.57 |  |  | 32.8% | -32.8% | 100.0% | 0.0 | 0.2 |
| **sma_10m** (primary) | 6.2% | 6.2% | 8.8% | 0.59 | 1.00 | 0.99 | 19.0% | -17.5% | 70.7% | 6.1 | 36.8 |
| sma_6m | 5.9% | 5.9% | 8.5% | 0.58 | 1.00 | 0.99 | 14.2% | -12.1% | 67.0% | 9.8 | 36.9 |
| sma_8m | 6.8% | 6.8% | 8.9% | 0.66 | 1.00 | 1.00 | 13.7% | -12.1% | 69.4% | 7.1 | 36.8 |
| sma_12m | 6.1% | 6.1% | 8.6% | 0.59 | 1.00 | 0.99 | 22.6% | -19.7% | 70.1% | 5.2 | 36.2 |
| **tsmom_12m** (primary) | 5.7% | 5.7% | 8.8% | 0.54 | 0.99 | 0.98 | 16.2% | -12.6% | 67.2% | 4.6 | 34.5 |
| tsmom_3m | 5.3% | 5.3% | 8.4% | 0.52 | 0.99 | 0.98 | 16.7% | -13.7% | 63.5% | 11.3 | 36.0 |
| tsmom_6m | 6.3% | 6.3% | 8.5% | 0.62 | 1.00 | 0.99 | 14.4% | -12.8% | 66.5% | 7.0 | 35.3 |
| tsmom_9m | 5.6% | 5.6% | 8.7% | 0.53 | 0.99 | 0.98 | 18.9% | -14.9% | 67.8% | 5.0 | 35.0 |
| T-bills (cash) | 0.9% | 0.9% | | | | | | | 0% | | |

## `sma_10m`: PASS

1. Beats cash after costs and tax: yes (6.2% against 0.9% for T-bills)
2. Sharpe above the benchmark: yes (0.59 against 0.50)
3. Shallower worst drawdown than the benchmark: yes (19.0% against 44.0%)
4. Timing beats the risk-matched baseline: yes (6.2% against 5.4%: the benchmark at 66% with the rest in T-bills, same volatility as the rule, worst drawdown 30.6%)
5. Deflated Sharpe at least 0.95: yes (0.99)

Against buy-and-hold, never rebalanced (not in the pass bar): Sharpe 0.59 against 0.57, CAGR 6.2% against 7.9%, after-tax 6.2% against 7.0%, worst drawdown 19.0% against 32.8%.

Worst drawdown: rule 19.0% from 2011-04 to 2012-05 (recovered: 2013-10); benchmark 44.0% from 2007-10 to 2009-02 (recovered: 2011-04).

Block bootstrap (2000 resampled histories, blocks of about 6 months, excess returns over T-bills, after each December's tax but before the final sale): excess CAGR 1.4% to 8.5% (5th to 95th percentile), Sharpe 0.21 to 0.97; Sharpe above the benchmark's in 65% of histories, higher excess CAGR in 30%. Worst drawdown across histories: median 20.5%, 95th percentile 33.9%.

| Window | Rule | Benchmark | Risk-matched | Rule max DD | Benchmark max DD |
| --- | --- | --- | --- | --- | --- |
| 2001-02 bear market (2001-08 to 2003-03) | 0.1% | -12.0% | -6.9% | 6.1% | 17.8% |
| Financial crisis (2007-10 to 2009-02) | -14.9% | -44.0% | -30.6% | 16.4% | 44.0% |
| Euro crisis (2011-04 to 2011-09) | -9.0% | -15.5% | -10.4% | 9.0% | 15.5% |
| Late-2018 sell-off (2018-09 to 2018-12) | -8.5% | -9.4% | -6.0% | 8.5% | 9.4% |
| COVID crash (2020-01 to 2020-03) | -6.4% | -16.3% | -10.8% | 6.7% | 16.3% |
| 2022 rate shock (2021-12 to 2022-09) | -5.7% | -22.6% | -15.1% | 6.1% | 22.6% |

| Sensitivity (same rule, not a new trial) | CAGR | Sharpe | After-tax | Benchmark CAGR | Benchmark Sharpe | Benchmark after-tax |
| --- | --- | --- | --- | --- | --- | --- |
| costs x5 (0.25% + 25 bp per side) | 5.6% | 0.53 | 5.6% | 7.2% | 0.50 | 6.8% |
| no tax | 7.6% | 0.77 | 7.6% | 8.3% | 0.58 | 8.3% |
| orders one month late (added after the run) | 6.0% | 0.55 | 6.0% | 7.3% | 0.50 | 6.9% |

## `tsmom_12m`: PASS

1. Beats cash after costs and tax: yes (5.7% against 0.9% for T-bills)
2. Sharpe above the benchmark: yes (0.54 against 0.50)
3. Shallower worst drawdown than the benchmark: yes (16.2% against 44.0%)
4. Timing beats the risk-matched baseline: yes (5.7% against 5.4%: the benchmark at 66% with the rest in T-bills, same volatility as the rule, worst drawdown 30.6%)
5. Deflated Sharpe at least 0.95: yes (0.98)

Against buy-and-hold, never rebalanced (not in the pass bar): Sharpe 0.54 against 0.57, CAGR 5.7% against 7.9%, after-tax 5.7% against 7.0%, worst drawdown 16.2% against 32.8%.

Worst drawdown: rule 16.2% from 2007-10 to 2008-12 (recovered: 2010-12); benchmark 44.0% from 2007-10 to 2009-02 (recovered: 2011-04).

Block bootstrap (2000 resampled histories, blocks of about 6 months, excess returns over T-bills, after each December's tax but before the final sale): excess CAGR 1.1% to 7.8% (5th to 95th percentile), Sharpe 0.17 to 0.93; Sharpe above the benchmark's in 56% of histories, higher excess CAGR in 23%. Worst drawdown across histories: median 21.5%, 95th percentile 35.5%.

| Window | Rule | Benchmark | Risk-matched | Rule max DD | Benchmark max DD |
| --- | --- | --- | --- | --- | --- |
| 2001-02 bear market (2001-08 to 2003-03) | 5.0% | -12.0% | -6.9% | 2.1% | 17.8% |
| Financial crisis (2007-10 to 2009-02) | -15.2% | -44.0% | -30.6% | 16.2% | 44.0% |
| Euro crisis (2011-04 to 2011-09) | -15.6% | -15.5% | -10.4% | 15.6% | 15.5% |
| Late-2018 sell-off (2018-09 to 2018-12) | -7.5% | -9.4% | -6.0% | 7.5% | 9.4% |
| COVID crash (2020-01 to 2020-03) | -12.7% | -16.3% | -10.8% | 12.7% | 16.3% |
| 2022 rate shock (2021-12 to 2022-09) | -11.2% | -22.6% | -15.1% | 11.5% | 22.6% |

| Sensitivity (same rule, not a new trial) | CAGR | Sharpe | After-tax | Benchmark CAGR | Benchmark Sharpe | Benchmark after-tax |
| --- | --- | --- | --- | --- | --- | --- |
| costs x5 (0.25% + 25 bp per side) | 5.3% | 0.49 | 5.3% | 7.2% | 0.50 | 6.8% |
| no tax | 7.0% | 0.69 | 7.0% | 8.3% | 0.58 | 8.3% |
| orders one month late (added after the run) | 6.3% | 0.57 | 6.3% | 7.3% | 0.50 | 6.9% |

## Each sleeve on its own (before tax; diagnostics, not trials)

| Sleeve | Rule | CAGR | B&H CAGR | Sharpe | B&H Sharpe | Max DD | B&H max DD | Invested |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| us_equity | sma_10m | 8.8% | 8.4% | 0.77 | 0.52 | 18.1% | 50.3% | 74.2% |
| europe_equity | sma_10m | 6.0% | 6.3% | 0.44 | 0.36 | 32.5% | 59.0% | 65.6% |
| world_equity | sma_10m | 7.6% | 7.3% | 0.66 | 0.45 | 20.3% | 53.6% | 72.7% |
| gold | sma_10m | 6.6% | 9.3% | 0.45 | 0.54 | 37.5% | 41.9% | 69.9% |
| us_equity | tsmom_12m | 7.8% | 8.4% | 0.61 | 0.52 | 23.7% | 50.3% | 75.0% |
| europe_equity | tsmom_12m | 4.9% | 6.3% | 0.39 | 0.36 | 35.4% | 59.0% | 57.4% |
| world_equity | tsmom_12m | 6.3% | 7.3% | 0.52 | 0.45 | 27.3% | 53.6% | 67.2% |
| gold | tsmom_12m | 7.6% | 9.3% | 0.49 | 0.54 | 28.5% | 41.9% | 69.1% |

## Data

- `us_equity`: https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/F-F_Research_Data_Factors_CSV.zip (Mkt-RF + RF) (hash `ff1d0494d736f27f`)
- `europe_equity`: https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/Europe_3_Factors_CSV.zip (Mkt-RF + RF) (hash `28368c709d2482f6`)
- `world_equity`: https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/Developed_3_Factors_CSV.zip (Mkt-RF + RF) (hash `e5d3d6e53c06a939`)
- `gold`: https://query1.finance.yahoo.com/v8/finance/chart/GC=F (daily close, last of each month; first return 2000-09) (hash `9b61889b3f3272c7`)
- `cash`: https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/F-F_Research_Data_Factors_CSV.zip (RF) (hash `40b21f615d34a8ac`)
