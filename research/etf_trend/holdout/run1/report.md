# ETF trend study: holdout period

Monthly, 2023-01 to 2026-09 (45 months scored), four equal sleeves (US, European and world equities, gold), start capital 10,000, US dollars. Rules and pass bar: [PREREGISTRATION.md](../PREREGISTRATION.md). Distinct development trials of this study: 8. Rule code hash `5274e294e763924b`.

CAGR is after fees, slippage and the German fund tax paid each December. *After-tax* also sells everything at the end and pays the tax due. Sharpe uses monthly returns in excess of T-bills, annualised. PSR is the probability that the true Sharpe is above zero; DSR also corrects for every trial of this study and is the one the pass bar uses. *Switches* counts sleeve signal changes per year; *trades* counts orders, including monthly top-ups that keep sleeves equal.

| Rule | CAGR | After-tax | Vol | Sharpe | PSR | DSR | Max DD | Worst 12m | Avg invested | Switches/yr | Trades/yr |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| buy_and_hold | 20.0% | 16.9% | 10.9% | 1.33 |  |  | 7.7% | 11.5% | 100.0% | 0.0 | 48.0 |
| **sma_10m** (primary) | 13.7% | 11.8% | 9.3% | 0.95 | 0.94 | 0.93 | 8.2% | 4.0% | 89.4% | 5.6 | 45.6 |
| **tsmom_12m** (primary) | 15.6% | 13.1% | 10.1% | 1.05 | 0.97 | 0.96 | 7.7% | 5.4% | 89.4% | 2.7 | 43.7 |
| T-bills (cash) | 3.6% | 3.4% | | | | | | | 0% | | |

## `sma_10m`: FAIL

1. Beats cash after costs and tax: yes (11.8% against 3.4% for T-bills)
2. Sharpe above buy-and-hold: **no** (0.95 against 1.33)
3. Shallower worst drawdown than buy-and-hold: **no** (8.2% against 7.7%)
4. Timing beats the risk-matched baseline: **no** (13.7% against 17.7%: buy-and-hold at 85% with the rest in T-bills, same volatility as the rule, worst drawdown 6.4%)
5. Deflated Sharpe at least 0.95: **no** (0.93)

Worst drawdown: rule 8.2% from 2023-07 to 2023-10 (recovered: 2024-03); buy-and-hold 7.7% from 2023-07 to 2023-10 (recovered: 2023-12).

Too few months for the block bootstrap (it needs at least 60).

| Sensitivity (same rule, not a new trial) | CAGR | Sharpe | After-tax | B&H CAGR | B&H Sharpe | B&H after-tax |
| --- | --- | --- | --- | --- | --- | --- |
| costs x5 (0.25% + 25 bp per side) | 13.0% | 0.88 | 11.1% | 19.9% | 1.33 | 16.6% |
| no tax | 14.8% | 1.06 | 14.7% | 20.6% | 1.38 | 20.5% |

## `tsmom_12m`: FAIL

1. Beats cash after costs and tax: yes (13.1% against 3.4% for T-bills)
2. Sharpe above buy-and-hold: **no** (1.05 against 1.33)
3. Shallower worst drawdown than buy-and-hold: yes (7.7% against 7.7%)
4. Timing beats the risk-matched baseline: **no** (15.6% against 19.0%: buy-and-hold at 93% with the rest in T-bills, same volatility as the rule, worst drawdown 7.1%)
5. Deflated Sharpe at least 0.95: yes (0.96)

Worst drawdown: rule 7.7% from 2023-07 to 2023-10 (recovered: 2023-12); buy-and-hold 7.7% from 2023-07 to 2023-10 (recovered: 2023-12).

Too few months for the block bootstrap (it needs at least 60).

| Sensitivity (same rule, not a new trial) | CAGR | Sharpe | After-tax | B&H CAGR | B&H Sharpe | B&H after-tax |
| --- | --- | --- | --- | --- | --- | --- |
| costs x5 (0.25% + 25 bp per side) | 15.3% | 1.02 | 12.6% | 19.9% | 1.33 | 16.6% |
| no tax | 16.0% | 1.09 | 16.0% | 20.6% | 1.38 | 20.5% |

## Each sleeve on its own (before tax; diagnostics, not trials)

| Sleeve | Rule | CAGR | B&H CAGR | Sharpe | B&H Sharpe | Max DD | B&H max DD | Invested |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| us_equity | sma_10m | 12.3% | 21.6% | 0.72 | 1.24 | 9.2% | 9.1% | 88.9% |
| europe_equity | sma_10m | 13.4% | 15.1% | 0.72 | 0.77 | 9.0% | 12.1% | 88.9% |
| world_equity | sma_10m | 10.0% | 19.3% | 0.56 | 1.15 | 10.0% | 9.9% | 88.9% |
| gold | sma_10m | 22.2% | 24.8% | 1.06 | 1.14 | 22.3% | 22.2% | 91.1% |
| us_equity | tsmom_12m | 17.3% | 21.6% | 1.00 | 1.24 | 9.1% | 9.1% | 86.7% |
| europe_equity | tsmom_12m | 9.8% | 15.1% | 0.44 | 0.77 | 12.1% | 12.1% | 88.9% |
| world_equity | tsmom_12m | 15.2% | 19.3% | 0.91 | 1.15 | 9.9% | 9.9% | 88.9% |
| gold | tsmom_12m | 20.6% | 24.8% | 0.95 | 1.14 | 22.2% | 22.2% | 93.3% |

## Data

- `us_equity`: https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/F-F_Research_Data_Factors_CSV.zip (Mkt-RF + RF) (hash `5368d723d401de06`)
- `europe_equity`: https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/Europe_3_Factors_CSV.zip (Mkt-RF + RF) (hash `b8c66602a5241a37`)
- `world_equity`: https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/Developed_3_Factors_CSV.zip (Mkt-RF + RF) (hash `f68620a18632ec73`)
- `gold`: https://query1.finance.yahoo.com/v8/finance/chart/GC=F (daily close, last of each month; first return 2000-09) (hash `eef8cb25fc5a5f0d`)
- `cash`: https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/F-F_Research_Data_Factors_CSV.zip (RF) (hash `b89d836c2d9f627d`)
