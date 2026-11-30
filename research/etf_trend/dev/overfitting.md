# Overfitting check: dev period

Monthly returns 2001-09-30 to 2022-12-31 (256 months) of all 8 distinct trials in the trial log for this period, checked against the log. The question is not whether one rule is good, but whether *choosing the best-looking rule* from this set would have held up.

## Probability of backtest overfitting (CSCV)

The 256 months are cut into 16 blocks. For each of the 12,870 ways to pick half of them as in-sample, the variant with the best in-sample Sharpe is found and ranked out of sample.

- **PBO: 0.71** (above the no-skill baseline: the in-sample best usually ranks in the bottom half out of sample. With few, similar variants this also happens often under pure noise, so read it with the bootstrap band and the pick-worst control below).
- No-skill baseline for 8 variants: 0.50.
- Bootstrap band (200 histories resampled in blocks of about 6 months): 0.07 to 0.85 (5th to 95th percentile), median 0.39.
- Median logit of the pick's out-of-sample rank: -0.69 (0 is the median; negative is the bottom half).
- Out-of-sample Sharpe on in-sample Sharpe of the pick, across combinations: slope -1.09, intercept 1.29. In-sample and out-of-sample are complementary halves of one history, so for any single variant a better half means a worse other half: a slope near -1 is partly built in, and PBO is the number to read.
- Share of combinations where the pick lost money out of sample: 0.02.

| Variant | Full-period Sharpe | Picked as in-sample best |
| --- | --- | --- |
| sma_10m | 0.59 | 0% |
| sma_6m | 0.58 | 1% |
| sma_8m | 0.66 | 35% |
| sma_12m | 0.59 | 25% |
| tsmom_12m | 0.54 | 8% |
| tsmom_3m | 0.52 | 4% |
| tsmom_6m | 0.62 | 25% |
| tsmom_9m | 0.53 | 2% |

## Combinatorial purged cross-validation

10 groups, 2 tested at a time: 45 splits stitched into 9 complete out-of-sample paths. Purge 0 months, embargo 1 months after each test block (the smallest training set kept 202 months). On each split the variant with the best training Sharpe is kept; each path is what that procedure earned on months it never trained on.

| Statistic | Value |
| --- | --- |
| Path Sharpe, minimum | 0.45 |
| Path Sharpe, median | 0.50 |
| Path Sharpe, maximum | 0.57 |
| Best full-period Sharpe of any variant (chosen with hindsight) | 0.66 |
| Worst full-period Sharpe of any variant | 0.52 |
| Control, keep the *worst* training Sharpe: path median | 0.71 |
| Control, keep the worst training Sharpe: path range | 0.58 to 0.79 |
| Paths at or below buy_and_hold (0.50) | 56% |

Paths: 0.45, 0.48, 0.48, 0.48, 0.50, 0.52, 0.53, 0.53, 0.57.

## Reading this

- PBO and CPCV judge the *selection* among these variants, not any single rule. A rule fixed in advance, as the primary was, is judged by its probabilistic and deflated Sharpe ratios in the study report.
- PBO compares variants with each other. Near-copies that share the same real edge and differ only by day-to-day noise give the no-skill baseline *on average*, but a single history scatters widely around it. Both PBO and CPCV split one fixed history into complementary parts, so when the variants' full-period results are close, whatever leads in training must trail in testing. That is why a pick-worst control is shown: if it scores above every variant, the shortfall of the pick-best paths is mostly this mirror image, and the honest reading is that the variants cannot be told apart, not that choosing would cost money in future. Neither says whether the common idea works; that is the deflated Sharpe's question.
- CPCV paths reuse the same months, so they are not independent: their spread understates the true uncertainty.
