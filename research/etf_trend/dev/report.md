# ETF trend study: dev period

Monthly, 2001-09 to 2022-12 (256 months scored), four equal sleeves (US, European and world equities, gold), start capital 10,000, US dollars. Rules and pass bar: [PREREGISTRATION.md](../PREREGISTRATION.md). Distinct development trials of this study: 8. Rule code hash `5274e294e763924b`.

CAGR is after fees, slippage and the German fund tax paid each December. *After-tax* also sells everything at the end and pays the tax due. Sharpe uses monthly returns in excess of T-bills, annualised. PSR is the probability that the true Sharpe is above zero; DSR also corrects for every trial of this study and is the one the pass bar uses. *Switches* counts sleeve signal changes per year; *trades* counts orders, including monthly top-ups that keep sleeves equal.

| Rule | CAGR | After-tax | Vol | Sharpe | PSR | DSR | Max DD | Worst 12m | Avg invested | Switches/yr | Trades/yr |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| buy_and_hold | 7.3% | 6.9% | 13.3% | 0.50 |  |  | 43.9% | -40.5% | 100.0% | 0.0 | 48.0 |
| **sma_10m** (primary) | 6.2% | 6.2% | 8.8% | 0.59 | 1.00 | 0.99 | 17.4% | -15.9% | 70.6% | 6.1 | 36.8 |
| sma_6m | 5.9% | 5.9% | 8.5% | 0.58 | 1.00 | 0.99 | 14.3% | -12.3% | 66.9% | 9.8 | 36.9 |
| sma_8m | 6.8% | 6.8% | 8.8% | 0.66 | 1.00 | 1.00 | 13.2% | -11.8% | 69.3% | 7.1 | 36.8 |
| sma_12m | 6.1% | 6.1% | 8.6% | 0.60 | 1.00 | 0.99 | 22.7% | -19.9% | 70.0% | 5.2 | 36.2 |
| **tsmom_12m** (primary) | 5.7% | 5.7% | 8.7% | 0.55 | 0.99 | 0.98 | 16.2% | -12.6% | 67.2% | 4.6 | 34.5 |
| tsmom_3m | 5.3% | 5.3% | 8.4% | 0.52 | 0.99 | 0.98 | 16.6% | -13.5% | 63.4% | 11.3 | 36.0 |
| tsmom_6m | 6.3% | 6.3% | 8.5% | 0.63 | 1.00 | 1.00 | 14.4% | -12.8% | 66.4% | 7.0 | 35.3 |
| tsmom_9m | 5.5% | 5.5% | 8.7% | 0.53 | 0.99 | 0.98 | 18.9% | -14.9% | 67.8% | 5.0 | 35.0 |
| T-bills (cash) | 0.9% | 0.9% | | | | | | | 0% | | |

## `sma_10m`: PASS

1. Beats cash after costs and tax: yes (6.2% against 0.9% for T-bills)
2. Sharpe above buy-and-hold: yes (0.59 against 0.50)
3. Shallower worst drawdown than buy-and-hold: yes (17.4% against 43.9%)
4. Timing beats the risk-matched baseline: yes (6.2% against 5.4%: buy-and-hold at 66% with the rest in T-bills, same volatility as the rule, worst drawdown 30.6%)
5. Deflated Sharpe at least 0.95: yes (0.99)

Worst drawdown: rule 17.4% from 2011-04 to 2012-05 (recovered: 2013-09); buy-and-hold 43.9% from 2007-10 to 2009-02 (recovered: 2011-03).

Block bootstrap (2000 resampled histories, blocks of about 6 months, excess returns over T-bills, before tax): excess CAGR 1.5% to 8.4% (5th to 95th percentile), Sharpe 0.21 to 0.96; Sharpe above buy-and-hold's in 66% of histories, higher excess CAGR in 30%.

| Window | Rule | Buy-and-hold | Risk-matched | Rule max DD | B&H max DD |
| --- | --- | --- | --- | --- | --- |
| 2001-02 bear market (2001-08 to 2003-03) | 0.1% | -11.9% | -6.8% | 6.1% | 17.8% |
| Financial crisis (2007-10 to 2009-02) | -15.1% | -43.9% | -30.6% | 16.5% | 43.9% |
| Euro crisis (2011-04 to 2011-09) | -9.0% | -15.5% | -10.4% | 9.0% | 15.5% |
| Late-2018 sell-off (2018-09 to 2018-12) | -8.8% | -9.3% | -6.0% | 8.8% | 9.3% |
| COVID crash (2020-01 to 2020-03) | -6.4% | -16.3% | -10.8% | 6.7% | 16.3% |
| 2022 rate shock (2021-12 to 2022-09) | -5.6% | -22.6% | -15.1% | 6.1% | 22.6% |

| Sensitivity (same rule, not a new trial) | CAGR | Sharpe | After-tax | B&H CAGR | B&H Sharpe | B&H after-tax |
| --- | --- | --- | --- | --- | --- | --- |
| costs x5 (0.25% + 25 bp per side) | 5.6% | 0.53 | 5.6% | 7.2% | 0.50 | 6.8% |
| no tax | 7.6% | 0.77 | 7.6% | 8.3% | 0.58 | 8.3% |

## `tsmom_12m`: PASS

1. Beats cash after costs and tax: yes (5.7% against 0.9% for T-bills)
2. Sharpe above buy-and-hold: yes (0.55 against 0.50)
3. Shallower worst drawdown than buy-and-hold: yes (16.2% against 43.9%)
4. Timing beats the risk-matched baseline: yes (5.7% against 5.3%: buy-and-hold at 65% with the rest in T-bills, same volatility as the rule, worst drawdown 30.4%)
5. Deflated Sharpe at least 0.95: yes (0.98)

Worst drawdown: rule 16.2% from 2007-10 to 2008-12 (recovered: 2010-12); buy-and-hold 43.9% from 2007-10 to 2009-02 (recovered: 2011-03).

Block bootstrap (2000 resampled histories, blocks of about 6 months, excess returns over T-bills, before tax): excess CAGR 1.1% to 7.8% (5th to 95th percentile), Sharpe 0.17 to 0.93; Sharpe above buy-and-hold's in 56% of histories, higher excess CAGR in 24%.

| Window | Rule | Buy-and-hold | Risk-matched | Rule max DD | B&H max DD |
| --- | --- | --- | --- | --- | --- |
| 2001-02 bear market (2001-08 to 2003-03) | 5.1% | -11.9% | -6.8% | 2.1% | 17.8% |
| Financial crisis (2007-10 to 2009-02) | -15.2% | -43.9% | -30.4% | 16.2% | 43.9% |
| Euro crisis (2011-04 to 2011-09) | -15.6% | -15.5% | -10.3% | 15.6% | 15.5% |
| Late-2018 sell-off (2018-09 to 2018-12) | -6.8% | -9.3% | -6.0% | 6.8% | 9.3% |
| COVID crash (2020-01 to 2020-03) | -12.7% | -16.3% | -10.7% | 12.7% | 16.3% |
| 2022 rate shock (2021-12 to 2022-09) | -11.2% | -22.6% | -15.1% | 11.5% | 22.6% |

| Sensitivity (same rule, not a new trial) | CAGR | Sharpe | After-tax | B&H CAGR | B&H Sharpe | B&H after-tax |
| --- | --- | --- | --- | --- | --- | --- |
| costs x5 (0.25% + 25 bp per side) | 5.3% | 0.50 | 5.3% | 7.2% | 0.50 | 6.8% |
| no tax | 7.0% | 0.69 | 7.0% | 8.3% | 0.58 | 8.3% |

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
