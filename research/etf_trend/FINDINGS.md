# Findings: published monthly trend rules on index and gold ETFs

Two published rules, tested unchanged on four equal sleeves (US, European and world
equities, gold), against a benchmark holding the same four sleeves. Rules, data, periods
and pass bar were committed in [PREREGISTRATION.md](PREREGISTRATION.md) before any result
existed. Full tables: [development](dev/report.md), [overfitting check](dev/overfitting.md),
[holdout](holdout/report.md).

## Corrections after an independent review (30 November 2026)

An independent review of the code and this write-up found one engine bug and several
overstatements. Marian approved fixing all of them. What changed:

- **The benchmark is not true buy-and-hold.** The pre-registered "buy-and-hold" is
  *equal weight, rebalanced every month*. Each top-up sells winners and realises gains,
  so it pays tax every year that a real buy-and-hold investor would put off until the
  final sale (about 1 point a year here). It is now labelled for what it is. A
  **never-rebalanced buy-and-hold** (25% of each sleeve bought once, weights left to
  drift) is now reported beside it. It was added after the results were known, so it is
  context, not part of the pass bar.
- **Engine bug: tax on 31 December sales was charged a year late.** The year's tax was
  settled before that day's trades. Now it is settled after them. The development
  period was rerun, and the holdout was rerun once as a **declared correction**
  (requested in [holdout/corrections.json](holdout/corrections.json) before it ran; the
  first run is archived in [holdout/run1](holdout/run1/), and
  [holdout/result.json](holdout/result.json) counts two runs). A correction cannot
  upgrade the verdict, and it did not change it: every holdout figure below is the same
  as in the first run to the shown precision. In development, `sma_10m`'s worst
  drawdown moved from 17.4% to 19.0% (a 2011 tax bill now falls inside that drawdown)
  and `tsmom_12m`'s Sharpe from 0.55 to 0.54.
- **New sensitivity:** orders filled one month-end after the signal.
- Wording fixes, listed where they apply below.

## Data revision accepted (28 December 2026)

The French data library revised its US market history after this study ran, so the
fingerprint check stopped the development run, as it is meant to. The revised data was
accepted and the development period rerun on it. No rule, parameter or pass bar changed.

- **Size of the revision:** about 40 of the 256 scored months, all from 2014 on, mostly by
  0.01 percentage points and at most by about 0.03 (inferred from the benchmark's monthly
  returns, since only a fingerprint of the old series was kept).
- **Effect:** both rules still pass development, 5 of 5. No Sharpe of a rule or benchmark moved
  by more than 0.0002 (0.0005 for the US sleeve alone) and no CAGR by more than 0.01
  points, so every figure in the tables below is
  the same to the shown precision. In the detailed reports, two bootstrap percentiles
  moved by 0.1 points and three overfitting path Sharpes by 0.01 (rounding).
- **The holdout was not rerun.** Its results and fingerprint are those of the data as it
  stood when it ran, and its US series has since been revised too. The verdict stands.

## Verdict

**Both rules pass the development period and both fail the holdout.** By the
pre-registered protocol neither is accepted as the Trader's main signal, and neither is
re-tuned on this data. **The development pass is fragile:** it depends on the benchmark
paying tax every year. Against a never-rebalanced buy-and-hold, `sma_10m` roughly ties
on Sharpe and `tsmom_12m` falls short.

| | Benchmark (equal weight, rebalanced monthly) | Buy-and-hold, never rebalanced (added later) | `sma_10m` (Faber) | `tsmom_12m` (momentum) |
| --- | --- | --- | --- | --- |
| **Development, 2001-09 to 2022-12 (256 months)** | | | | |
| CAGR after costs and yearly tax | 7.3% | 7.9% | 6.2% | 5.7% |
| CAGR after the final sale and its tax | 6.9% | 7.0% | 6.2% | 5.7% |
| Sharpe (excess over T-bills) | 0.50 | 0.57 | 0.59 | 0.54 |
| Worst drawdown (month-end) | 44.0% | 32.8% | 19.0% | 16.2% |
| Pass bar (against the benchmark) | | | **pass** (5 of 5) | **pass** (5 of 5) |
| **Holdout, 2023-01 to 2026-09 (45 months, correction run)** | | | | |
| CAGR after costs and yearly tax | 20.0% | 20.3% | 13.7% | 15.6% |
| Sharpe | 1.33 | 1.36 | 0.95 | 1.05 |
| Worst drawdown | 7.7% | 7.8% | 8.2% | 7.7% |
| Pass bar | | | **fail** (1 of 5) | **fail** (3 of 5, one a tie) |

## What the development period actually shows

The rules did what trend following is known for: they cut the worst drawdown, mostly by
being out of equities for much of 2008 and 2022 (a 15% loss in the financial crisis
against 44% for the benchmark). The cut shows in every crash window. Against the
never-rebalanced buy-and-hold, whose worst fall was 33% because its weights drifted
towards gold, the cut is smaller but still large (16% to 19% against 33%).

How far to trust that cut: it rests on about three bear markets. In 2,000 resampled
histories (block bootstrap), the rule's worst drawdown had a **median of 20% and a 95th
percentile of 34%** (`sma_10m`; 21% and 35% for `tsmom_12m`). So the realised 16% to
19% is a fairly good draw. A drawdown of 30% or more is entirely possible with these
rules, and they should not be planned around as a 17% worst case.

The *return* evidence is much weaker than the PASS suggests:

- Both rules earned **less** than either benchmark (6.2% and 5.7% a year, against 7.3%
  and 7.9%). Their Sharpe ratio was higher than the monthly-rebalanced benchmark's
  because their volatility was lower, by 0.09 and 0.04.
- Against the never-rebalanced buy-and-hold (Sharpe 0.57), `sma_10m` (0.59) is
  roughly a tie and `tsmom_12m` (0.54) falls short. This comparison was added after the
  results were known, so it does not change the protocol result, but it is the fairer
  one for a German investor.
- The deflated Sharpe ratio (0.99 and 0.98) tests whether the Sharpe ratio is above
  **zero**, not above a benchmark. Passing it says the rules made money in excess of
  T-bills, which the benchmarks did too.
- In the block bootstrap, the rule's Sharpe beat the benchmark's in only 65%
  (`sma_10m`) and 56% (`tsmom_12m`) of histories. A coin flip is 50%. The risk-adjusted
  edge is not statistically established.
- Against the risk-matched baseline (the benchmark scaled down to the rule's
  volatility, the rest in T-bills, chosen with hindsight), the rules were ahead by 0.8
  and 0.3 points a year, with about half its drawdown. This is the best evidence that
  the *timing* added something, not just holding less. It is a small margin over 21
  years. The baseline's T-bill part is untaxed and its rebalancing free, a small bias
  against the rule.
- **Tax** (corrected): against the pre-registered benchmark, tax cost the rules and the
  benchmark about the same, 1.4 points a year each (before tax the rule earned 7.6% and
  the benchmark 8.3%; after the final sale and its tax, 6.2% against 6.9%). Against a
  never-rebalanced buy-and-hold, tax hurts the rules more: real buy-and-hold lost
  about 0.9 points a year to tax, and only at the end. The earlier sentence "tax hurts
  the rules more than buy-and-hold" was wrong for the benchmark it was written about.
- Filling orders one month late cost `sma_10m` 0.2 points a year (6.0%) and, by chance,
  helped `tsmom_12m` (6.3%). A slow approval would not change the picture.
- The gold sleeve was better held than timed (9.3% buy-and-hold against 6.6% and 7.6%).
- **"Four sleeves" overstates the diversification.** The world index is about two
  thirds US and a sixth Europe, so three of the four sleeves are highly correlated
  equity markets that tend to switch together. The rule effectively makes about two
  independent decisions: equities and gold.

## The overfitting check

PBO is 0.71 for the eight variants, above the no-skill baseline of 0.50, with a very wide
bootstrap band (0.07 to 0.85). The pick-worst control scores *above* every variant
(median path Sharpe 0.71), which is the signature of variants that cannot be told apart:
whatever leads in one half of history trails in the other. The honest reading is that
**the lookback does not matter much** (full-period Sharpe 0.52 to 0.66 across all eight)
and that picking the best-looking lookback would not have helped. That is good news for
the published parameters (nobody had to pick them) and a warning against tuning them.

## What the holdout shows

2023 to 2026 was a strong, steady bull market in both equities and gold, with no
drawdown deeper than 8% for either benchmark. In that environment a long-or-cash trend
rule can at best roughly match holding: it pays for insurance (whipsaw exits and late
re-entries) and there was no crash to pay out on. Both rules were invested about 89% of
the time and still gave up 4 to 6 points a year.

- `sma_10m` failed four of five criteria, including a slightly deeper drawdown than
  the benchmark (8.2% against 7.7%).
- `tsmom_12m` failed two: Sharpe below the benchmark, and below the risk-matched
  baseline. Its drawdown "pass" is a tie (equal to the sixth decimal: both were fully
  invested through it). The report now flags it; a tie rule, which the crash-brake study
  has, would count it as a fail. Its deflated Sharpe of 0.96 only measures "above zero".
- Against the never-rebalanced buy-and-hold the picture is the same (Sharpe 1.36).

**45 months is too short to tell a dead rule from a rule in a bad stretch.** Trend rules
have had long periods of lagging before (2010 to 2019 for many managed-futures funds).
The holdout cannot show that the rules *don't* work. It shows that their development
result did not repeat, and the protocol says that is enough to stop.

## Caveats

- **The holdout was not blind,** and it has now been run twice (the original and one
  declared correction for an engine bug, with identical headline figures). The 2023 to
  2026 market history is public, and the assistant writing the code saw a few 2026 index
  levels while checking the data sources. The rules' parameters come from 2007 and 2012
  papers, so this could not shape them, but the holdout is a weak check, not proof.
- **Proxies, not the ETFs themselves.** French's market indices stand in for S&P 500,
  MSCI Europe and MSCI World ETFs; a rolled COMEX gold future for a gold ETC. ETF fees
  (0.07% to 0.25% a year) are not deducted, which affects rule and benchmark alike.
- **US dollars.** A euro investor also carries EUR/USD risk. And the euro cash rate was
  below the US T-bill rate from about 2015 to 2022 (corrected: from 2009 to about 2014
  it was the other way round), which would lower the rule's return while in cash in
  those years.
- **Month-end only.** Drawdowns inside a month are not seen, and orders are assumed to
  fill at the month-end close the signal is read on (see the one-month-late
  sensitivity).
- **Simplified tax**: no Vorabpauschale, no saver's allowance, gold taxed as fully
  taxable, tax paid once a year rather than withheld at each sale. Not tax advice.
- **Oil was left out** because no free series reflects what an oil ETC earns.

## What this means for the desk

*Decided by Marian on 30 November 2026, after these results:* both rules are dropped as
the Trader's signal, and the crash-brake question in point 2 is pre-registered as a PM
study: [pm_crash_brake/PREREGISTRATION.md](../pm_crash_brake/PREREGISTRATION.md). The
corrections above do not change that decision; they make the development case weaker.

1. Neither rule becomes the Trader's main signal on this evidence.
2. The robust finding is a cut in drawdowns in big bear markets, bought with lower
   returns and, against a real buy-and-hold, more tax. That is a *risk* tool, which fits
   the Portfolio Manager's goal (minimise long-term risk) better than the Trader's (prove
   an edge). Whether the PM should use a trend filter as a crash brake on part of the
   core is a separate, pre-registered question, not a conclusion from this study, and
   the bootstrap range above (20% to 34% worst drawdown) is the realistic starting
   expectation, not the 17% to 19% realised.
3. The 2023 to 2026 data is now **seen** for this study. Further trend tests on these
   ETFs need other evidence: pre-1990 US data, other markets, or paper trading.
