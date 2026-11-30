# Overfitting check: dev period

Daily returns 2018-03-30 to 2022-12-31 (1738 days) of all 7 distinct trials in the trial log for this period, checked against the log. The question is not whether one rule is good, but whether *choosing the best-looking rule* from this set would have held up.

## Probability of backtest overfitting (CSCV)

The 1738 days are cut into 16 blocks. For each of the 12,870 ways to pick half of them as in-sample, the variant with the best in-sample Sharpe is found and ranked out of sample.

- **PBO: 0.93** (above the no-skill baseline: the in-sample best usually ranks in the bottom half out of sample. With few, similar variants this also happens often under pure noise, so read it with the bootstrap band and the pick-worst control below).
- No-skill baseline for 7 variants: 0.57. With an odd number of variants the middle rank has a logit of exactly 0 and counts as at or below the median; strictly below the median: 0.88.
- Bootstrap band (200 histories resampled in blocks of about 20 days): 0.12 to 0.93 (5th to 95th percentile), median 0.51.
- Median logit of the pick's out-of-sample rank: -1.95 (0 is the median; negative is the bottom half).
- Out-of-sample Sharpe on in-sample Sharpe of the pick, across combinations: slope -0.96, intercept 1.30. In-sample and out-of-sample are complementary halves of one history, so for any single variant a better half means a worse other half: a slope near -1 is partly built in, and PBO is the number to read.
- Share of combinations where the pick lost money out of sample: 0.19.

| Variant | Full-period Sharpe | Picked as in-sample best |
| --- | --- | --- |
| trend_ensemble_vt_stop (primary) | 0.69 | 1% |
| trend_ensemble_vt_nostop | 0.69 | 22% |
| trend_ensemble_vt_stop_double | 0.71 | 9% |
| trend_ensemble_novt_stop | 0.57 | 6% |
| trend_sma200_vt_stop | 0.70 | 23% |
| trend_sma50_vt_stop | 0.66 | 21% |
| tsmom_ensemble_vt_stop | 0.75 | 18% |

## Combinatorial purged cross-validation

10 groups, 2 tested at a time: 45 splits stitched into 9 complete out-of-sample paths. Purge 0 days, embargo 20 days after each test block (the smallest training set kept 1350 days). On each split the variant with the best training Sharpe is kept; each path is what that procedure earned on days it never trained on.

| Statistic | Value |
| --- | --- |
| Path Sharpe, minimum | 0.32 |
| Path Sharpe, median | 0.40 |
| Path Sharpe, maximum | 0.55 |
| Best full-period Sharpe of any variant (chosen with hindsight) | 0.75 |
| Worst full-period Sharpe of any variant | 0.57 |
| Control, keep the *worst* training Sharpe: path median | 0.86 |
| Control, keep the worst training Sharpe: path range | 0.65 to 1.10 |
| Paths at or below buy_and_hold_btc (0.62) | 100% |
| Paths at or below buy_and_hold_btc_eth (0.68) | 100% |

Paths: 0.32, 0.32, 0.33, 0.33, 0.40, 0.43, 0.43, 0.49, 0.55.

## Reading this

- PBO and CPCV judge the *selection* among these variants, not any single rule. A rule fixed in advance, as the primary was, is judged by its probabilistic and deflated Sharpe ratios in the study report.
- PBO compares variants with each other. Near-copies that share the same real edge and differ only by day-to-day noise give the no-skill baseline *on average*, but a single history scatters widely around it. Both PBO and CPCV split one fixed history into complementary parts, so when the variants' full-period results are close, whatever leads in training must trail in testing. That is why a pick-worst control is shown: if it scores above every variant, the shortfall of the pick-best paths is mostly this mirror image, and the honest reading is that the variants cannot be told apart, not that choosing would cost money in future. Neither says whether the common idea works; that is the deflated Sharpe's question.
- CPCV paths reuse the same days, so they are not independent: their spread understates the true uncertainty.
