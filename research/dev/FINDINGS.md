# Development study: what the numbers say

Period evaluated: 2018-03-30 to 2022-12-31 (the first 225 days of data warm up the
indicators). The tables are in [report.md](report.md), produced by CI at commit 3b20899.
This note is the human reading of them. No 2023+ data has been used.

## Headline

The primary rule (`trend_ensemble_vt_stop`) **does what trend following is supposed to do
and no more**: it cut the worst drawdown from 77% (buy-and-hold BTC) to 22%, and had a
slightly higher Sharpe ratio (0.70 against 0.62). It earned much less: 8.3% a year against
20.3%, because it was in the market only about 12% of the time on average.

It **fails the pre-registered pass bar on this period**, on one criterion: the deflated
Sharpe ratio is 0.90, below the 0.95 required. In plain words, after allowing for the seven
variants tried and the fat tails of its returns, there is roughly a 1-in-10 chance its true
Sharpe is zero or below. That is not strong enough evidence on 4.75 years of data.

## What held up

- **Crashes.** In every named crash the rule lost a small fraction of what BTC lost: -3%
  against -43% in the COVID crash, -1% against -28% around LUNA, -3% against -26% around
  FTX, -7% against -53% across the 2018 bear market.
- **Robustness across variants.** All seven variants land in a narrow band (Sharpe 0.55 to
  0.76, CAGR 6.6% to 9.5%). Nothing depends on one lucky lookback, which is the point of
  pre-registering them. It also means none is clearly better: the spread is within noise.
- **Bootstrap.** Across 2,000 resampled histories the rule beats BTC on Sharpe in 59% of
  paths, and loses money in 10%. That is a modest edge on risk-adjusted terms, not a
  reliable one.

## What did not

- **Return.** It beat BTC on CAGR in only 39% of bootstrap paths. Anyone judging it on
  return alone would reject it.
- **Tax.** Without tax the same rule makes 12.3% a year at a Sharpe of 1.06. At a 30% rate
  it makes 8.3% and 0.70, and at 45% only 6.0% and 0.49. Buy-and-hold pays almost nothing
  because coins held over a year are tax-free. At a 30% rate, tax costs the rule about 4
  points of CAGR a year.
- **Fees.** Doubling fees and slippage cuts CAGR from 8.3% to 6.3%.
- **Stops.** The stop barely helps: the no-stop variant has the same Sharpe with a deeper
  drawdown (26% against 22%). 76 stop-outs paid fees and short-term tax each time.
- **Gaps.** A 30% overnight gap on the day the rule was most invested (44%) loses 10.7% in
  a day, against the planned 4% if stops had filled at their level. The 2% risk cap per
  trade is not a guarantee.
- **Fat tails.** Daily returns have a skew of -1.4 and a kurtosis of 24 (normal is 3):
  small gains most days, occasional sharp losses, mostly on stop and gap days.

## Data notes

Both series have 169 missing hours, the longest a 32-hour Binance outage. Missing hours are
simply skipped; no prices are invented.

## What this means for the holdout

None of these results was used to change the rule. The primary goes to the 2023-2026
holdout exactly as registered. The variants are not tested on the holdout.
