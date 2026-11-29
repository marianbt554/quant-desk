# Study: holdout period

Evaluated 2023-01-01 to 2026-10-31 (UTC), daily equity, start capital 10,000. Primary rule: `trend_ensemble_vt_stop`. Distinct development trials logged so far: 7.

CAGR is after fees, slippage and tax paid each year. *After-tax CAGR* also sells everything at the end and pays the tax that would be due. Sharpe uses a zero risk-free rate and 365 days a year. DSR is the deflated Sharpe ratio: the probability that the true Sharpe is above zero after correcting for every variant tried and for fat tails.

| Rule | CAGR | After-tax CAGR | Vol | Sharpe | DSR | Max DD | Worst 30d | Avg exposure | Fills | Stops |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| buy_and_hold_btc | 49.5% | 49.3% | 46.1% | 1.10 |  | 53.0% | -32.9% | 99.9% | 1 | 0 |
| buy_and_hold_btc_eth | 36.3% | 36.1% | 48.8% | 0.88 |  | 57.6% | -36.7% | 99.9% | 2 | 0 |
| trend_ensemble_vt_stop | 6.2% | 6.2% | 12.8% | 0.53 | 0.81 | 15.6% | -10.0% | 21.3% | 447 | 75 |

## Pass bar for `trend_ensemble_vt_stop`: FAIL

- Positive after costs and tax: yes
- Deflated Sharpe at least 0.95: no
- Worst drawdown within 25%: yes
- Sharpe above buy-and-hold BTC: no

## Block bootstrap (primary vs buy-and-hold BTC, same resampled days)

2000 paths, mean block 7 days.

| Statistic | 5th pct | Median | 95th pct |
| --- | --- | --- | --- |
| CAGR | -5.5% | 5.7% | 19.2% |
| Sharpe | -0.41 | 0.50 | 1.39 |
| Max drawdown | | 19.6% | 34.9% |

- P(primary Sharpe > BTC Sharpe): 0.06
- P(primary CAGR > BTC CAGR): 0.03
- P(losing money over the period): 0.20
- 1-in-20 worst 30-day return (median path): -4.9%

## Crash replays (primary vs buy-and-hold BTC)

| Window | Rule return | BTC return | Rule max DD | BTC max DD |
| --- | --- | --- | --- | --- |
| Aug 2024 carry unwind | -2.2% | -17.4% | 2.2% | 19.1% |
| Feb-Apr 2025 sell-off | -6.9% | -25.4% | 7.6% | 28.1% |
| Oct 2025 liquidation cascade | -4.6% | -14.6% | 4.6% | 14.6% |

## Gap test

Both coins gap down 30.0% the day after 2026-08-21, when the rule was 55.3% invested. One-day loss: 13.8%, against a planned maximum of 4.0% if every stop had filled at its level. Stops do not protect against gaps.

## Cost and tax sensitivity (primary)

| Fee | Slippage | Tax rate | CAGR | Sharpe | After-tax CAGR |
| --- | --- | --- | --- | --- | --- |
| 0.1% | 5 bp | 30.0% | 9.7% | 0.78 | 9.7% |
| 0.8% | 20 bp | 30.0% | 1.9% | 0.21 | 1.8% |
| 0.4% | 10 bp | 0.0% | 8.9% | 0.75 | 8.8% |
| 0.4% | 10 bp | 45.0% | 4.9% | 0.43 | 4.9% |

## Data

- BTCUSDT: 80581 bars 2017-08-17 to 2026-10-31; 170 missing hours, longest gap 32h
- ETHUSDT: 80581 bars 2017-08-17 to 2026-10-31; 170 missing hours, longest gap 32h
