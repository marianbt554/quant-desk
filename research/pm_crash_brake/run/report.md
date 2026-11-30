# Crash brake study: FAIL

Pre-registration: [PREREGISTRATION.md](../PREREGISTRATION.md) (with Amendment 1). One run, under the lock in `result.json`. Monthly, US dollars, start capital 10,000. Both the brake and the static mix rebalance only when the equity weight is more than 5 points off target; a signal change is always traded. *CAGR* is after costs and each December's tax; *after-tax* also sells everything at the end and pays the tax (condition 4 uses it). Drawdown, CVaR (average of the worst 5% of rolling 12-month returns) and time under water are on month-end values. Sharpe is on returns in excess of T-bills. DSR is the deflated Sharpe over the five trials of the period (above zero, not a test of the brake). Rule code hash `9da7193e144f822c`.

## Pass bar (primary `brake_sma10_50`)

Period A:

1. Worst drawdown below the static mix's: yes
2. 12-month CVaR better than the static mix's: yes
3. Longest time under water no longer: yes
4. After-tax CAGR at most 0.5 points below the static mix's: **no**
5. Worst drawdown shallower than buy-and-hold's by at least a third of the braked share times buy-and-hold's: yes
6. Bootstrap: drawdown below the static mix's in at least 70% of histories: yes

Period B (second use, can only stop a pass):

1. Worst drawdown below the static mix's: yes
2. 12-month CVaR better than the static mix's: yes

## Period A: 1927-07 to 2000-12 (882 months)

| | Avg equity | CAGR | After-tax | Sharpe | Worst DD | CVaR 12m | Months under water | Trades/yr | DSR |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Buy-and-hold (100% equity) | 100.0% | 10.6% | 10.3% | 0.42 | 83.7% | -36.4% | 185 | 0.0 |  |
| **brake_sma10_50** (primary) | 86.4% | 8.8% | 8.8% | 0.38 | 63.7% | -23.9% | 93 | 1.7 | 1.00 |
| static mix for brake_sma10_50 (86.4% equity) | 88.3% | 9.8% | 9.5% | 0.42 | 78.1% | -31.6% | 177 | 0.3 |  |
| brake_sma10_25 | 93.4% | 9.1% | 9.1% | 0.38 | 75.0% | -29.8% | 183 | 1.6 | 1.00 |
| static mix for brake_sma10_25 (93.4% equity) | 96.4% | 10.3% | 10.0% | 0.42 | 81.3% | -34.7% | 184 | 0.1 |  |
| brake_sma10_100 | 72.8% | 8.2% | 8.2% | 0.37 | 47.8% | -21.7% | 96 | 1.6 | 1.00 |
| static mix for brake_sma10_100 (72.8% equity) | 74.3% | 8.7% | 8.5% | 0.39 | 71.5% | -26.8% | 165 | 0.6 |  |
| brake_tsmom12_50 | 84.8% | 9.0% | 9.0% | 0.40 | 65.4% | -24.8% | 94 | 1.2 | 1.00 |
| static mix for brake_tsmom12_50 (84.8% equity) | 86.4% | 9.6% | 9.4% | 0.41 | 77.3% | -31.0% | 177 | 0.3 |  |
| brake_sma10_50_late | 86.7% | 8.6% | 8.6% | 0.37 | 65.4% | -25.6% | 178 | 1.8 | 1.00 |
| static mix for brake_sma10_50_late (86.7% equity) | 88.7% | 9.8% | 9.5% | 0.42 | 78.2% | -31.6% | 177 | 0.3 |  |
| T-bills | 0% | | 2.8% | | | | | | |

Each trial against its own static mix (same average equity, never timed), and the drawdown cut against buy-and-hold scaled to the braked share (condition 5). Only the primary's row counts for the bar; ties within 0.1 points fail.

| Trial | 1. DD below static | 2. CVaR better | 3. Under water not longer | 4. Cost within 0.5 pt | 5. DD cut vs buy-and-hold |
| --- | --- | --- | --- | --- | --- |
| brake_sma10_50 | yes (63.7% vs 78.1%) | yes (-23.9% vs -31.6%) | yes (93 vs 177) | **no** (8.8% vs 9.5%) | yes (needs 69.7% or better) |
| brake_sma10_25 | yes (75.0% vs 81.3%) | yes (-29.8% vs -34.7%) | yes (183 vs 184) | **no** (9.1% vs 10.0%) | yes (needs 76.7% or better) |
| brake_sma10_100 | yes (47.8% vs 71.5%) | yes (-21.7% vs -26.8%) | yes (96 vs 165) | yes (8.2% vs 8.5%) | yes (needs 55.8% or better) |
| brake_tsmom12_50 | yes (65.4% vs 77.3%) | yes (-24.8% vs -31.0%) | yes (94 vs 177) | yes (9.0% vs 9.4%) | yes (needs 69.7% or better) |
| brake_sma10_50_late | yes (65.4% vs 78.2%) | yes (-25.6% vs -31.6%) | **no** (178 vs 177) | **no** (8.6% vs 9.5%) | yes (needs 69.7% or better) |

Block bootstrap of the primary and its static mix (2,000 histories, blocks of about 12 months, same blocks for both): the brake's worst drawdown was below the static mix's in **89%** of histories (condition 6 needs 70%). Median worst drawdown: brake 48.7%, static mix 59.1%.

| Fall (diagnostic) | Primary brake | Its static mix | Buy-and-hold |
| --- | --- | --- | --- |
| 1929 to 1932 (1929-08 to 1932-06) | -63.1% | -78.1% | -83.7% |
| 1937 to 1938 (1937-02 to 1938-03) | -38.3% | -44.1% | -49.5% |
| 1973 to 1974 (1972-12 to 1974-09) | -31.8% | -40.5% | -46.5% |
| 1987 crash (1987-08 to 1987-11) | -27.0% | -26.0% | -29.9% |

Sensitivity, costs x5 (0.25% + 25 bp per side): primary after-tax 8.5% against 9.5% for its static mix; worst drawdown 64.0% against 78.1%.

Data: `equity` https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/F-F_Research_Data_Factors_CSV.zip (Mkt-RF + RF) (hash `61569a830b7cdee0`); `cash` https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/F-F_Research_Data_Factors_CSV.zip (RF) (hash `9143bb7cb8dc9792`)

## Period B: 2001-09 to 2026-09 (301 months)

| | Avg equity | CAGR | After-tax | Sharpe | Worst DD | CVaR 12m | Months under water | Trades/yr | DSR |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Buy-and-hold (100% equity) | 100.0% | 9.0% | 8.2% | 0.53 | 53.6% | -32.3% | 66 | 0.0 |  |
| **brake_sma10_50** (primary) | 87.4% | 7.4% | 7.2% | 0.52 | 44.6% | -25.2% | 71 | 1.6 | 0.99 |
| static mix for brake_sma10_50 (87.4% equity) | 89.6% | 8.3% | 7.6% | 0.53 | 48.2% | -28.4% | 64 | 0.2 |  |
| brake_sma10_25 | 93.8% | 7.8% | 7.5% | 0.51 | 49.0% | -28.4% | 71 | 1.5 | 0.99 |
| static mix for brake_sma10_25 (93.8% equity) | 96.4% | 8.7% | 8.0% | 0.53 | 51.7% | -31.1% | 66 | 0.1 |  |
| brake_sma10_100 | 75.1% | 6.7% | 6.6% | 0.51 | 26.2% | -16.3% | 72 | 1.4 | 0.99 |
| static mix for brake_sma10_100 (75.1% equity) | 77.1% | 7.2% | 6.6% | 0.52 | 43.5% | -25.3% | 65 | 0.4 |  |
| brake_tsmom12_50 | 85.6% | 7.5% | 7.1% | 0.52 | 38.7% | -22.6% | 42 | 1.1 | 0.99 |
| static mix for brake_tsmom12_50 (85.6% equity) | 87.4% | 8.1% | 7.4% | 0.53 | 47.6% | -28.0% | 65 | 0.2 |  |
| brake_sma10_50_late | 87.7% | 7.2% | 7.0% | 0.49 | 42.4% | -24.2% | 69 | 1.6 | 0.99 |
| static mix for brake_sma10_50_late (87.7% equity) | 89.8% | 8.3% | 7.6% | 0.53 | 48.3% | -28.5% | 65 | 0.2 |  |
| T-bills | 0% | | 1.3% | | | | | | |

Each trial against its own static mix (same average equity, never timed), and the drawdown cut against buy-and-hold scaled to the braked share (condition 5). Only the primary's row counts for the bar; ties within 0.1 points fail.

| Trial | 1. DD below static | 2. CVaR better | 3. Under water not longer | 4. Cost within 0.5 pt | 5. DD cut vs buy-and-hold |
| --- | --- | --- | --- | --- | --- |
| brake_sma10_50 | yes (44.6% vs 48.2%) | yes (-25.2% vs -28.4%) | **no** (71 vs 64) | yes (7.2% vs 7.6%) | **no** (needs 44.7% or better) |
| brake_sma10_25 | yes (49.0% vs 51.7%) | yes (-28.4% vs -31.1%) | **no** (71 vs 66) | **no** (7.5% vs 8.0%) | yes (needs 49.2% or better) |
| brake_sma10_100 | yes (26.2% vs 43.5%) | yes (-16.3% vs -25.3%) | **no** (72 vs 65) | yes (6.6% vs 6.6%) | yes (needs 35.7% or better) |
| brake_tsmom12_50 | yes (38.7% vs 47.6%) | yes (-22.6% vs -28.0%) | yes (42 vs 65) | yes (7.1% vs 7.4%) | yes (needs 44.7% or better) |
| brake_sma10_50_late | yes (42.4% vs 48.3%) | yes (-24.2% vs -28.5%) | **no** (69 vs 65) | **no** (7.0% vs 7.6%) | yes (needs 44.7% or better) |

| Fall (diagnostic) | Primary brake | Its static mix | Buy-and-hold |
| --- | --- | --- | --- |
| 2001 to 2003 (2001-08 to 2003-03) | -13.6% | -18.8% | -21.8% |
| Financial crisis (2007-10 to 2009-02) | -44.6% | -48.2% | -53.6% |
| COVID crash (2020-01 to 2020-03) | -14.8% | -18.4% | -20.9% |
| 2022 rate shock (2021-12 to 2022-09) | -15.3% | -23.2% | -25.5% |

Sensitivity, costs x5 (0.25% + 25 bp per side): primary after-tax 6.9% against 7.5% for its static mix; worst drawdown 44.9% against 48.3%.

Data: `equity` https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/Developed_3_Factors_CSV.zip (Mkt-RF + RF) (hash `f68620a18632ec73`); `cash` https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/F-F_Research_Data_Factors_CSV.zip (RF) (hash `b89d836c2d9f627d`)
