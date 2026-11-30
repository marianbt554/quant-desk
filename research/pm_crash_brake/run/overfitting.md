# Overfitting check: A period

Monthly returns 1927-07-31 to 2000-12-31 (882 months) of all 5 distinct trials in the trial log for this period, checked against the log. The question is not whether one rule is good, but whether *choosing the best-looking rule* from this set would have held up.

## Probability of backtest overfitting (CSCV)

The 882 months are cut into 16 blocks. For each of the 12,870 ways to pick half of them as in-sample, the variant with the best in-sample Sharpe is found and ranked out of sample.

- **PBO: 0.88** (above the no-skill baseline: the in-sample best usually ranks in the bottom half out of sample. With few, similar variants this also happens often under pure noise, so read it with the bootstrap band and the pick-worst control below).
- No-skill baseline for 5 variants: 0.60. With an odd number of variants the middle rank has a logit of exactly 0 and counts as at or below the median; strictly below the median: 0.70.
- Bootstrap band (200 histories resampled in blocks of about 6 months): 0.16 to 0.94 (5th to 95th percentile), median 0.58.
- Median logit of the pick's out-of-sample rank: -1.61 (0 is the median; negative is the bottom half).
- Out-of-sample Sharpe on in-sample Sharpe of the pick, across combinations: slope -0.92, intercept 0.74. In-sample and out-of-sample are complementary halves of one history, so for any single variant a better half means a worse other half: a slope near -1 is partly built in, and PBO is the number to read.
- Share of combinations where the pick lost money out of sample: 0.00.

| Variant | Full-period Sharpe | Picked as in-sample best |
| --- | --- | --- |
| brake_sma10_50 (primary) | 0.38 | 1% |
| brake_sma10_25 | 0.38 | 20% |
| brake_sma10_100 | 0.37 | 29% |
| brake_tsmom12_50 | 0.40 | 49% |
| brake_sma10_50_late | 0.37 | 0% |

## Combinatorial purged cross-validation

10 groups, 2 tested at a time: 45 splits stitched into 9 complete out-of-sample paths. Purge 0 months, embargo 1 months after each test block (the smallest training set kept 703 months). On each split the variant with the best training Sharpe is kept; each path is what that procedure earned on months it never trained on.

| Statistic | Value |
| --- | --- |
| Path Sharpe, minimum | 0.32 |
| Path Sharpe, median | 0.33 |
| Path Sharpe, maximum | 0.38 |
| Best full-period Sharpe of any variant (chosen with hindsight) | 0.40 |
| Worst full-period Sharpe of any variant | 0.37 |
| Control, keep the *worst* training Sharpe: path median | 0.41 |
| Control, keep the worst training Sharpe: path range | 0.40 to 0.42 |

Paths: 0.32, 0.33, 0.33, 0.33, 0.33, 0.35, 0.35, 0.35, 0.38.

## Reading this

- PBO and CPCV judge the *selection* among these variants, not any single rule. A rule fixed in advance, as the primary was, is judged by its probabilistic and deflated Sharpe ratios in the study report.
- PBO compares variants with each other. Near-copies that share the same real edge and differ only by day-to-day noise give the no-skill baseline *on average*, but a single history scatters widely around it. Both PBO and CPCV split one fixed history into complementary parts, so when the variants' full-period results are close, whatever leads in training must trail in testing. That is why a pick-worst control is shown: if it scores above every variant, the shortfall of the pick-best paths is mostly this mirror image, and the honest reading is that the variants cannot be told apart, not that choosing would cost money in future. Neither says whether the common idea works; that is the deflated Sharpe's question.
- CPCV paths reuse the same months, so they are not independent: their spread understates the true uncertainty.
