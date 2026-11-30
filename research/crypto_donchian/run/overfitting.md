# Overfitting check: dev period

Daily returns 2018-09-01 to 2022-12-31 (1583 days) of all 5 distinct trials in the trial log for this period, checked against the log. The question is not whether one rule is good, but whether *choosing the best-looking rule* from this set would have held up.

## Probability of backtest overfitting (CSCV)

The 1583 days are cut into 16 blocks. For each of the 12,870 ways to pick half of them as in-sample, the variant with the best in-sample Sharpe is found and ranked out of sample.

- **PBO: 0.96** (above the no-skill baseline: the in-sample best usually ranks in the bottom half out of sample. With few, similar variants this also happens often under pure noise, so read it with the bootstrap band and the pick-worst control below).
- No-skill baseline for 5 variants: 0.60. With an odd number of variants the middle rank has a logit of exactly 0 and counts as at or below the median; strictly below the median: 0.84.
- Bootstrap band (200 histories resampled in blocks of about 20 days): 0.16 to 0.96 (5th to 95th percentile), median 0.65.
- Median logit of the pick's out-of-sample rank: -1.61 (0 is the median; negative is the bottom half).
- Out-of-sample Sharpe on in-sample Sharpe of the pick, across combinations: slope -1.05, intercept 1.66. In-sample and out-of-sample are complementary halves of one history, so for any single variant a better half means a worse other half: a slope near -1 is partly built in, and PBO is the number to read.
- Share of combinations where the pick lost money out of sample: 0.21.

| Variant | Full-period Sharpe | Picked as in-sample best |
| --- | --- | --- |
| donchian_ens (primary) | 0.89 | 23% |
| donchian_ens_novt | 0.92 | 24% |
| donchian_20 | 0.83 | 34% |
| donchian_ens_late | 0.85 | 10% |
| donchian_ens_btc | 0.75 | 9% |

## Combinatorial purged cross-validation

10 groups, 2 tested at a time: 45 splits stitched into 9 complete out-of-sample paths. Purge 0 days, embargo 20 days after each test block (the smallest training set kept 1225 days). On each split the variant with the best training Sharpe is kept; each path is what that procedure earned on days it never trained on.

| Statistic | Value |
| --- | --- |
| Path Sharpe, minimum | 0.51 |
| Path Sharpe, median | 0.57 |
| Path Sharpe, maximum | 0.76 |
| Best full-period Sharpe of any variant (chosen with hindsight) | 0.92 |
| Worst full-period Sharpe of any variant | 0.75 |
| Control, keep the *worst* training Sharpe: path median | 1.15 |
| Control, keep the worst training Sharpe: path range | 0.99 to 1.29 |
| Paths at or below buy_and_hold_btc (0.64) | 78% |
| Paths at or below buy_and_hold_btc_eth (0.75) | 89% |

Paths: 0.51, 0.53, 0.57, 0.57, 0.57, 0.58, 0.61, 0.70, 0.76.

## Reading this

- PBO and CPCV judge the *selection* among these variants, not any single rule. A rule fixed in advance, as the primary was, is judged by its probabilistic and deflated Sharpe ratios in the study report.
- PBO compares variants with each other. Near-copies that share the same real edge and differ only by day-to-day noise give the no-skill baseline *on average*, but a single history scatters widely around it. Both PBO and CPCV split one fixed history into complementary parts, so when the variants' full-period results are close, whatever leads in training must trail in testing. That is why a pick-worst control is shown: if it scores above every variant, the shortfall of the pick-best paths is mostly this mirror image, and the honest reading is that the variants cannot be told apart, not that choosing would cost money in future. Neither says whether the common idea works; that is the deflated Sharpe's question.
- CPCV paths reuse the same days, so they are not independent: their spread understates the true uncertainty.
