# Study: holdout period

Evaluated 2023-01-01 to 2026-10-31 (UTC), daily equity, start capital 10,000. Primary rule: `trend_ensemble_vt_stop`. Distinct development trials logged so far: 7.

CAGR is after fees, slippage and tax paid each year. *After-tax CAGR* also sells everything at the end and pays the tax that would be due. Sharpe uses a zero risk-free rate (cash earns nothing in the simulation) and 365 days a year. PSR is the probabilistic Sharpe ratio: the probability that the true Sharpe is above zero, allowing for fat tails. DSR, the deflated Sharpe ratio, also corrects for every variant tried; it is the stricter of the two and the one the pass bar uses.

| Rule | CAGR | After-tax CAGR | Vol | Sharpe | PSR | DSR | Max DD | Worst 30d | Avg exposure | Fills | Stops |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| buy_and_hold_btc | 49.5% | 49.3% | 46.1% | 1.10 |  |  | 53.0% | -32.9% | 99.9% | 1 | 0 |
| buy_and_hold_btc_eth | 36.3% | 36.1% | 48.8% | 0.88 |  |  | 57.6% | -36.7% | 99.9% | 2 | 0 |
| trend_ensemble_vt_stop | 6.2% | 6.1% | 12.8% | 0.53 | 0.85 | 0.81 | 15.9% | -10.0% | 21.2% | 436 | 71 |

## Pass bar for `trend_ensemble_vt_stop`: FAIL

- Positive after costs and tax: yes
- Deflated Sharpe at least 0.95: no
- Worst drawdown within 25%: yes
- Sharpe above buy-and-hold BTC: no

Reported next to the bar, not part of it (the bar was registered against BTC): Sharpe above the 50/50 BTC/ETH mix, the benchmark that holds the same two coins: no.

## Risk-matched baselines

A constant weight in the benchmark with the rest in cash, scaled so its volatility equals the rule's. It shows what simply holding less would have done. The weight uses the whole period's volatility, so it is chosen with hindsight, and it is rebalanced daily at no cost.

| Baseline | Weight | CAGR | Sharpe | Max DD |
| --- | --- | --- | --- | --- |
| `trend_ensemble_vt_stop` (the rule) | | 6.2% | 0.53 | 15.9% |
| buy_and_hold_btc, risk-matched | 27.8% | 14.2% | 1.10 | 17.6% |
| buy_and_hold_btc_eth, risk-matched | 26.3% | 11.0% | 0.88 | 18.6% |

## Block bootstrap (primary vs buy-and-hold BTC, same resampled days)

2000 paths, mean block 7 days.

| Statistic | 5th pct | Median | 95th pct |
| --- | --- | --- | --- |
| CAGR | -5.5% | 5.6% | 19.1% |
| Sharpe | -0.41 | 0.49 | 1.38 |
| Max drawdown | | 19.7% | 34.9% |

- P(primary Sharpe > BTC Sharpe): 0.06
- P(primary CAGR > BTC CAGR): 0.03
- P(losing money over the period): 0.20
- 5th-percentile 30-day return (each path's 5th percentile, median across paths): -4.9%

The bootstrap resamples the rule's own daily returns in blocks, so it measures sampling noise in this history, not how the rule would trade a different price path.

## Crash replays (primary vs buy-and-hold BTC vs risk-matched BTC)

| Window | Dates used | Rule return | BTC return | Risk-matched BTC | Rule max DD | BTC max DD | Risk-matched max DD |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Aug 2024 carry unwind | 2024-07-29 to 2024-08-07 | -2.1% | -17.4% | -5.1% | 2.1% | 19.1% | 5.6% |
| Feb-Apr 2025 sell-off | 2025-01-20 to 2025-04-08 | -6.9% | -25.4% | -7.3% | 7.6% | 28.1% | 8.2% |
| Oct 2025 liquidation cascade | 2025-10-06 to 2025-10-17 | -4.6% | -14.6% | -4.2% | 4.6% | 14.6% | 4.2% |

## Gap test

Both coins gap down 30.0% the day after 2026-08-21, when the rule was 55.3% invested. One-day loss: 13.8%, against a planned maximum of 4.0% if every stop had filled at its level. Stops do not protect against gaps.

## Cost and tax sensitivity (primary)

| Fee | Slippage | Tax rate | CAGR | Sharpe | After-tax CAGR |
| --- | --- | --- | --- | --- | --- |
| 0.1% | 5 bp | 30.0% | 9.4% | 0.76 | 9.4% |
| 0.8% | 20 bp | 30.0% | 1.9% | 0.21 | 1.8% |
| 0.4% | 10 bp | 0.0% | 8.8% | 0.74 | 8.8% |
| 0.4% | 10 bp | 45.0% | 4.8% | 0.42 | 4.8% |

## Data

- BTCUSDT: 80581 bars 2017-08-17 to 2026-10-31; 170 missing hours, longest gap 32h
- ETHUSDT: 80581 bars 2017-08-17 to 2026-10-31; 170 missing hours, longest gap 32h
