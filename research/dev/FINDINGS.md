# Development study: what the numbers say

Period evaluated: 2018-03-30 to 2022-12-31 (the first 225 days of data warm up the
indicators). The tables are in [report.md](report.md), produced by CI at commit a20ddb8.
This note is the human reading of them. No 2023+ data has been used.

> **Corrected on 29 November 2026.** An independent review found five engine bugs, five lab
> and CI bugs, and a reversed tax rule (see [What changed in the correction](#what-changed-in-the-correction)).
> The numbers here are from the fixed code. The first version is in the git history at
> commit 3b20899. The headline did not change; the explanation of *why* the rule cut
> drawdowns did.

## Headline

The primary rule (`trend_ensemble_vt_stop`) made 8.2% a year at a Sharpe ratio of 0.69 and
a worst drawdown of 21%. Buy-and-hold BTC made 20.3% at 0.62 with a 77% drawdown, and the
50/50 BTC/ETH mix, which holds the same two coins as the rule, made 24.1% at 0.68.

It **fails the pre-registered pass bar** on one criterion: the deflated Sharpe ratio is
0.90, below the 0.95 required. The probabilistic Sharpe ratio, which is the relevant test
for a rule fixed before any result, is 0.93: roughly a 1-in-14 chance that its true Sharpe
is zero or below. That is not strong evidence on 4.75 years of data.

## Most of the drawdown cut came from holding less, not from timing

The rule was in the market with only 11.5% of its capital on average. A rule that holds
that little will always show a much smaller drawdown than a fully invested benchmark. The
fair question is whether the timing added anything beyond holding less.

To answer it, the report now includes a **risk-matched baseline**: a constant weight in
the benchmark with the rest in cash, scaled to the rule's volatility.

| | CAGR | Sharpe | Worst drawdown |
| --- | --- | --- | --- |
| Trend rule | 8.2% | 0.69 | 21.3% |
| 17.6% BTC, rest cash | 7.3% | 0.62 | 19.9% |
| 16.0% BTC/ETH mix, rest cash | 8.1% | 0.68 | 21.5% |

Two caveats work in the baseline's favour: its weight is chosen with hindsight (from the
whole period's volatility), and it is rebalanced daily at no cost. Even so, over the whole
period the rule and the matched mix are practically the same. **In development, the
timing added almost nothing beyond simply holding less.** The earlier version of this note
credited the rule with the drawdown cut, and that was wrong.

Where the timing did help is inside the sharpest crashes. Against the risk-matched BTC
position, the rule lost less in every named window:

| Window | Rule | Risk-matched BTC | BTC |
| --- | --- | --- | --- |
| 2018 bear market (from 29 March only) | -6.5% | -10.6% | -53.2% |
| COVID crash | -3.1% | -7.7% | -43.4% |
| May 2021 crash | -6.9% | -8.2% | -40.5% |
| LUNA collapse | -1.1% | -5.3% | -27.7% |
| Celsius / 3AC | -0.1% | -7.5% | -37.2% |
| FTX collapse | -2.6% | -4.8% | -25.9% |

The rule was often already out before these crashes. It gave that back in the recoveries,
since its overall return matches the matched baseline. The 2018 row covers only
29 March to 15 December, because the evaluated data starts on 29 March; BTC fell much
further across the whole of 2018.

## What held up

- **Robustness across variants.** All seven variants land in a narrow band (Sharpe 0.57
  to 0.75, CAGR 7.2% to 9.7%). Nothing depends on one lucky lookback. It also means none
  is clearly better: the spread is within noise.
- **Bootstrap.** Across 2,000 resampled histories the rule beats BTC on Sharpe in 58% of
  paths, and loses money in 11%. That is a modest edge on risk-adjusted terms, not a
  reliable one. The bootstrap resamples the rule's own returns, so it measures sampling
  noise in this history, not how the rule would trade a different market.

## What did not

- **Return.** It beat BTC on CAGR in only 39% of bootstrap paths, and lost to the 50/50
  mix by 16 points a year.
- **Tax.** Without tax the same rule makes 12.4% a year at a Sharpe of 1.06. At a 30% rate
  it makes 8.2% and 0.69, and at 45% only 6.1% and 0.50. Buy-and-hold pays almost nothing
  because coins held over a year are tax-free.
- **Fees.** Doubling fees and slippage cuts CAGR from 8.2% to 6.4%.
- **Stops.** The stop barely helps: the no-stop variant has the same Sharpe with a deeper
  drawdown (26% against 21%). 73 stop-outs paid fees and short-term tax each time.
- **Gaps.** A 30% overnight gap on the day the rule was most invested (44%) loses 10.7%
  in a day, against the planned 4% if stops had filled at their level. The 2% risk cap
  per trade is not a guarantee.
- **Fat tails.** Daily returns have a skew of -1.5 and a kurtosis of 25 (normal is 3):
  small gains most days and occasional sharp losses.
- **Cash earns nothing in the simulation.** The rule was 88% in cash, so any interest on
  cash would have helped it. For a euro account, rates were zero or below until mid-2022,
  so the effect in this period is small.

## What changed in the correction

| | Before | After |
| --- | --- | --- |
| Primary CAGR | 8.3% | 8.2% |
| Primary Sharpe | 0.70 | 0.69 |
| Primary worst drawdown | 21.6% | 21.3% |
| Primary DSR / PSR | 0.90 / not reported | 0.90 / 0.93 |
| Take-profit variant Sharpe | 0.76 | 0.71 |
| Take-profit variant worst drawdown | 13.5% | 17.5% |
| Variant Sharpe range | 0.55 to 0.76 | 0.57 to 0.75 |

The largest change is the take-profit variant. Its locked reserve was subtracted from
capital twice, so every rebalance after a take-profit sold more than it should have. That
variant had the highest Sharpe and the lowest drawdown before the fix, and both were
artefacts of the bug. The other fixes (float dust in the tax lots, a stop not cancelling
the next morning's order, buys before sells, the tax limit order) moved the primary by a
tenth of a point or less.

## Data notes

Both series have 169 missing hours in this period, the longest a 32-hour Binance outage.
Missing hours are simply skipped; no prices are invented.

## What this meant for the holdout

None of these results was used to change the rule. The primary went to the 2023-2026
holdout exactly as registered. The variants were not tested on the holdout.

## Overfitting check (added after the holdout, development data only)

Run later with `quantdesk overfit` on the committed development outputs, with settings
registered in code before this first run. Full output: [overfitting.md](overfitting.md).

- **PBO 0.93**, against a no-skill baseline of 0.57 for seven variants (with an odd
  number, the middle rank counts as "at or below the median"). Over 12,870 halvings of
  2018 to 2022, the variant with the best in-sample Sharpe ranked at or below the median
  out of sample 93% of the time, strictly below it 88% of the time. A one-off check after
  the registered run, with 8 to 20 blocks instead of 16, gave 0.87 to 0.94.
- **But PBO from one history of seven similar variants is very uncertain.** A block
  bootstrap of the same returns puts it anywhere from 0.12 to 0.93 (5th to 95th
  percentile, median 0.51). In simulations of seven near-copies with identical edges and
  pure noise between them, a single history gives about 0.15 to 0.92. So 0.93 is close
  to what noise alone produces about one time in twenty.
- **CPCV.** Picking the best training Sharpe on each of 45 purged and embargoed splits
  earned a Sharpe of 0.32 to 0.55 on the 9 out-of-sample paths (median 0.40), below every
  variant's full-period Sharpe (0.57 to 0.75) and below buy-and-hold BTC (0.62).
- **The pick-worst control explains most of that gap.** Keeping the *worst* training
  Sharpe instead gives paths of 0.65 to 1.10 (median 0.86), above every variant, which no
  real rule can do. Both PBO and CPCV split one fixed history into complementary parts:
  when the variants' full-period results are this close, whatever leads in training must
  trail in testing.
- **A time-ordered check agrees** (a one-off review check, not part of the command):
  choosing each quarter the variant with the best Sharpe over the previous year earned
  0.91 from 2019-Q2 to 2022, the same as an equal-weight mix of all seven (0.91).

**What it means.** The seven variants are near-copies (daily return correlations 0.83 to
0.99) and their full-period Sharpe ratios are closer to each other than noise alone would
usually leave them. They cannot be told apart, so choosing among them by backtest adds
nothing. The data does *not* show that choosing would have cost money in future, nor that
one variant's gains were reliably given back later: the relative returns of each variant
from one block to the next are uncorrelated (−0.17 to 0.08).

This does not change the verdict on the primary, which was fixed before any result and
failed on its own terms. It supports two rules of the protocol: variants are robustness
checks, not candidates to pick from, and a failed rule is not re-tuned on the same data.

**What changed after the first run.** The numerical settings (16 blocks; 10 groups, 2
tested; purge 0; embargo 20) are unchanged. After the first run the interpretation text
was revised twice: once straight after seeing 0.93 (a "very high" tier was added), and
again in review, which replaced that wording, added the no-skill baseline, the bootstrap
band (200 resamples, 20-day blocks, seed 0, registered as `ADDED_AFTER_FIRST_RUN`) and
the pick-worst control. None of these change PBO or the CPCV paths.
