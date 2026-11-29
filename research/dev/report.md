# Study: dev period

Evaluated 2018-03-30 to 2022-12-31 (UTC), daily equity, start capital 10,000. Primary rule: `trend_ensemble_vt_stop`. Distinct development trials logged so far: 7.

CAGR is after fees, slippage and tax paid each year. *After-tax CAGR* also sells everything at the end and pays the tax that would be due. Sharpe uses a zero risk-free rate and 365 days a year. DSR is the deflated Sharpe ratio: the probability that the true Sharpe is above zero after correcting for every variant tried and for fat tails.

| Rule | CAGR | After-tax CAGR | Vol | Sharpe | DSR | Max DD | Worst 30d | Avg exposure | Fills | Stops |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| buy_and_hold_btc | 20.3% | 20.1% | 71.8% | 0.62 |  | 76.6% | -53.0% | 99.9% | 1 | 0 |
| buy_and_hold_btc_eth | 24.1% | 24.0% | 78.9% | 0.68 |  | 80.9% | -53.5% | 99.9% | 2 | 0 |
| trend_ensemble_vt_stop | 8.3% | 8.3% | 12.6% | 0.70 | 0.90 | 21.6% | -10.1% | 11.5% | 400 | 76 |
| trend_ensemble_vt_nostop | 9.1% | 9.1% | 14.1% | 0.69 | 0.89 | 25.6% | -13.7% | 13.0% | 305 | 0 |
| trend_ensemble_vt_stop_double | 6.6% | 6.6% | 9.0% | 0.76 | 0.92 | 13.5% | -7.0% | 8.1% | 407 | 76 |
| trend_ensemble_novt_stop | 9.5% | 9.5% | 20.0% | 0.55 | 0.84 | 33.6% | -15.3% | 20.7% | 728 | 76 |
| trend_sma200_vt_stop | 8.3% | 8.3% | 12.6% | 0.69 | 0.90 | 19.0% | -12.2% | 10.3% | 187 | 52 |
| trend_sma50_vt_stop | 8.3% | 8.3% | 13.6% | 0.66 | 0.88 | 24.9% | -8.8% | 11.8% | 281 | 48 |
| tsmom_ensemble_vt_stop | 9.1% | 9.1% | 12.9% | 0.74 | 0.91 | 19.7% | -12.8% | 12.7% | 409 | 103 |

## Pass bar for `trend_ensemble_vt_stop`: FAIL

- Positive after costs and tax: yes
- Deflated Sharpe at least 0.95: no
- Worst drawdown within 25%: yes
- Sharpe above buy-and-hold BTC: yes

## Block bootstrap (primary vs buy-and-hold BTC, same resampled days)

2000 paths, mean block 7 days.

| Statistic | 5th pct | Median | 95th pct |
| --- | --- | --- | --- |
| CAGR | -2.1% | 8.3% | 19.9% |
| Sharpe | -0.12 | 0.70 | 1.47 |
| Max drawdown | | 18.7% | 32.2% |

- P(primary Sharpe > BTC Sharpe): 0.59
- P(primary CAGR > BTC CAGR): 0.39
- P(losing money over the period): 0.10
- 1-in-20 worst 30-day return (median path): -4.8%

## Crash replays (primary vs buy-and-hold BTC)

| Window | Rule return | BTC return | Rule max DD | BTC max DD |
| --- | --- | --- | --- | --- |
| 2018 bear market | -6.5% | -53.2% | 9.4% | 67.4% |
| COVID crash | -3.1% | -43.4% | 3.1% | 46.0% |
| May 2021 crash | -6.9% | -40.5% | 7.1% | 40.5% |
| LUNA collapse | -1.1% | -27.7% | 1.1% | 27.7% |
| Celsius / 3AC | -0.1% | -37.2% | 0.1% | 37.2% |
| FTX collapse | -2.6% | -25.9% | 2.6% | 25.9% |

## Gap test

Both coins gap down 30.0% the day after 2020-07-26, when the rule was 44.0% invested. One-day loss: 10.7%, against a planned maximum of 4.0% if every stop had filled at its level. Stops do not protect against gaps.

## Cost and tax sensitivity (primary)

| Fee | Slippage | Tax rate | CAGR | Sharpe | After-tax CAGR |
| --- | --- | --- | --- | --- | --- |
| 0.1% | 5 bp | 30.0% | 9.5% | 0.78 | 9.5% |
| 0.8% | 20 bp | 30.0% | 6.3% | 0.55 | 6.3% |
| 0.4% | 10 bp | 0.0% | 12.3% | 1.06 | 12.3% |
| 0.4% | 10 bp | 45.0% | 6.0% | 0.49 | 6.0% |

## Data

- BTCUSDT: 46982 bars 2017-08-17 to 2022-12-31; 169 missing hours, longest gap 32h
- ETHUSDT: 46982 bars 2017-08-17 to 2022-12-31; 169 missing hours, longest gap 32h
