# Study: dev period

Evaluated 2018-03-30 to 2022-12-31 (UTC), daily equity, start capital 10,000. Primary rule: `trend_ensemble_vt_stop`. Distinct development trials logged so far: 7.

CAGR is after fees, slippage and tax paid each year. *After-tax CAGR* also sells everything at the end and pays the tax that would be due. Sharpe uses a zero risk-free rate (cash earns nothing in the simulation) and 365 days a year. PSR is the probabilistic Sharpe ratio: the probability that the true Sharpe is above zero, allowing for fat tails. DSR, the deflated Sharpe ratio, also corrects for every variant tried; it is the stricter of the two and the one the pass bar uses.

| Rule | CAGR | After-tax CAGR | Vol | Sharpe | PSR | DSR | Max DD | Worst 30d | Avg exposure | Fills | Stops |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| buy_and_hold_btc | 20.3% | 20.1% | 71.8% | 0.62 |  |  | 76.6% | -53.0% | 99.9% | 1 | 0 |
| buy_and_hold_btc_eth | 24.1% | 24.0% | 78.9% | 0.68 |  |  | 80.9% | -53.5% | 99.9% | 2 | 0 |
| trend_ensemble_vt_stop | 8.2% | 8.2% | 12.6% | 0.69 | 0.93 | 0.90 | 21.3% | -9.9% | 11.5% | 394 | 73 |
| trend_ensemble_vt_nostop | 9.1% | 9.1% | 14.1% | 0.69 | 0.92 | 0.90 | 25.6% | -13.7% | 13.0% | 305 | 0 |
| trend_ensemble_vt_stop_double | 7.2% | 7.2% | 10.6% | 0.71 | 0.93 | 0.91 | 17.5% | -8.4% | 9.7% | 401 | 73 |
| trend_ensemble_novt_stop | 9.7% | 9.7% | 20.0% | 0.57 | 0.89 | 0.85 | 33.5% | -15.4% | 20.7% | 722 | 73 |
| trend_sma200_vt_stop | 8.3% | 8.3% | 12.6% | 0.70 | 0.93 | 0.90 | 19.0% | -12.2% | 10.3% | 185 | 51 |
| trend_sma50_vt_stop | 8.4% | 8.4% | 13.6% | 0.66 | 0.92 | 0.89 | 24.8% | -8.8% | 11.8% | 277 | 46 |
| tsmom_ensemble_vt_stop | 9.2% | 9.2% | 12.9% | 0.75 | 0.94 | 0.92 | 19.7% | -12.8% | 12.7% | 401 | 99 |

## Pass bar for `trend_ensemble_vt_stop`: FAIL

- Positive after costs and tax: yes
- Deflated Sharpe at least 0.95: no
- Worst drawdown within 25%: yes
- Sharpe above buy-and-hold BTC: yes

Reported next to the bar, not part of it (the bar was registered against BTC): Sharpe above the 50/50 BTC/ETH mix, the benchmark that holds the same two coins: yes.

## Risk-matched baselines

A constant weight in the benchmark with the rest in cash, scaled so its volatility equals the rule's. It shows what simply holding less would have done. The weight uses the whole period's volatility, so it is chosen with hindsight, and it is rebalanced daily at no cost.

| Baseline | Weight | CAGR | Sharpe | Max DD |
| --- | --- | --- | --- | --- |
| `trend_ensemble_vt_stop` (the rule) | | 8.2% | 0.69 | 21.3% |
| buy_and_hold_btc, risk-matched | 17.6% | 7.3% | 0.62 | 19.9% |
| buy_and_hold_btc_eth, risk-matched | 16.0% | 8.1% | 0.68 | 21.5% |

## Block bootstrap (primary vs buy-and-hold BTC, same resampled days)

2000 paths, mean block 7 days.

| Statistic | 5th pct | Median | 95th pct |
| --- | --- | --- | --- |
| CAGR | -2.2% | 8.2% | 19.8% |
| Sharpe | -0.11 | 0.70 | 1.45 |
| Max drawdown | | 18.8% | 32.3% |

- P(primary Sharpe > BTC Sharpe): 0.58
- P(primary CAGR > BTC CAGR): 0.39
- P(losing money over the period): 0.11
- 5th-percentile 30-day return (each path's 5th percentile, median across paths): -4.8%

The bootstrap resamples the rule's own daily returns in blocks, so it measures sampling noise in this history, not how the rule would trade a different price path.

## Crash replays (primary vs buy-and-hold BTC vs risk-matched BTC)

| Window | Dates used | Rule return | BTC return | Risk-matched BTC | Rule max DD | BTC max DD | Risk-matched max DD |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 2018 bear market (clipped) | 2018-03-29 to 2018-12-15 | -6.5% | -53.2% | -10.6% | 9.4% | 67.4% | 16.5% |
| COVID crash | 2020-03-07 to 2020-03-16 | -3.1% | -43.4% | -7.7% | 3.1% | 46.0% | 8.7% |
| May 2021 crash | 2021-05-09 to 2021-05-23 | -6.9% | -40.5% | -8.2% | 7.1% | 40.5% | 8.2% |
| LUNA collapse | 2022-05-04 to 2022-05-18 | -1.1% | -27.7% | -5.3% | 1.1% | 27.7% | 5.3% |
| Celsius / 3AC | 2022-06-08 to 2022-06-18 | -0.1% | -37.2% | -7.5% | 0.1% | 37.2% | 7.5% |
| FTX collapse | 2022-11-05 to 2022-11-21 | -2.6% | -25.9% | -4.8% | 2.6% | 25.9% | 4.8% |

*Clipped*: the evaluated data starts or ends inside the window, so the row covers only the dates shown, not the whole episode.

## Gap test

Both coins gap down 30.0% the day after 2020-07-26, when the rule was 44.0% invested. One-day loss: 10.7%, against a planned maximum of 4.0% if every stop had filled at its level. Stops do not protect against gaps.

## Cost and tax sensitivity (primary)

| Fee | Slippage | Tax rate | CAGR | Sharpe | After-tax CAGR |
| --- | --- | --- | --- | --- | --- |
| 0.1% | 5 bp | 30.0% | 9.5% | 0.78 | 9.5% |
| 0.8% | 20 bp | 30.0% | 6.4% | 0.56 | 6.4% |
| 0.4% | 10 bp | 0.0% | 12.4% | 1.06 | 12.4% |
| 0.4% | 10 bp | 45.0% | 6.1% | 0.50 | 6.1% |

## Data

- BTCUSDT: 46982 bars 2017-08-17 to 2022-12-31; 169 missing hours, longest gap 32h
- ETHUSDT: 46982 bars 2017-08-17 to 2022-12-31; 169 missing hours, longest gap 32h
