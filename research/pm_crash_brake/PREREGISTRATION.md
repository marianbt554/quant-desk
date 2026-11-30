# Pre-registration: a trend "crash brake" on part of the PM core

Written and committed **before any code for this study exists and before any result was
computed**. Anything added later is marked as added later, with its date.

## Why this study

The [ETF trend study](../etf_trend/FINDINGS.md) dropped the 10-month and 12-month trend
rules as the Trader's main signal (decided by Marian on 30 November 2026). What did hold
up there was protection in deep bear markets: the worst fall was about 17% instead of
44%. (*Added 30 November 2026, after review:* that 17% is one realised history; across
2,000 resampled histories the rule's worst drawdown had a median of about 20% and a 95th
percentile of about 34%, and the 44% is for a benchmark rebalanced every month. Read
17% as a good draw, not as the brake's expected worst case.) Lowering long-term risk is the Portfolio Manager's goal, not the Trader's. So this
study asks a different question with a different pass bar.

## Question

For the core's equity ETFs, does putting **part** of the holding under a trend brake
lower long-term risk **more cheaply than simply holding less equity**?

"More cheaply" is the whole test. Any rule that holds less equity on average has smaller
drawdowns. The comparison that matters is with a static mix that holds the same average
amount of equity and never times anything.

## The brake (primary, fixed now)

- **Signal:** Faber's 10-month moving average, unchanged (`sma_10m` in
  `strategy/monthly_trend.py`, code hash `5274e294e763924b`): at each month-end, "on"
  when the equity index is above the average of its last 10 month-end levels.
- **Braked share: 50%** of the equity ETF holding. That half is held while the signal
  is on and sits in a money-market fund while it is off. The other half is always held.
- Checked once a month at the close; traded at that close; rebalanced to the target
  every month-end. Long or cash, no leverage. *(Rebalancing amended, see Amendment 1,
  point 6.)*
- Applies only to the equity ETFs of the core. The 5 to 8 conviction companies are not
  braked: they have their own sell rules.

## Robustness variants (trials, not candidates)

All logged and counted in the deflated Sharpe ratio and the PBO/CPCV check. None can
replace the primary.

| Trial | Signal | Braked share | Note |
| --- | --- | --- | --- |
| `brake_sma10_50` (primary) | 10-month average | 50% | |
| `brake_sma10_25` | 10-month average | 25% | |
| `brake_sma10_100` | 10-month average | 100% | the whole ETF holding, as in the ETF study |
| `brake_tsmom12_50` | 12-month momentum vs T-bills | 50% | |
| `brake_sma10_50_late` | 10-month average | 50% | traded one month-end late: what happens if the PM, or Marian's approval, is slow |

## Data and periods

| Period | Data | Status | Role |
| --- | --- | --- | --- |
| **A. 1927-04 to 2000-12** (885 months; *amended to 1927-07, 882 months, see Amendment 1, point 1*) | Kenneth French library, US market total return and one-month T-bills, from 1926-07 (signals warm up on the first 9 months) | **never scored in this lab** | primary test |
| **B. 2001-09 to 2026-09** (301 months) | French library, Developed markets (the MSCI World proxy) | **seen**: used by the ETF study for these same signals | second use, labelled as such, counted |
| **C. forward, from the first month-end after the code is merged** | the same series as they are published | unseen | paper tracking: checks that the live signal matches the backtest code; not judged on returns |

Honest limits of period A: Faber chose the 10-month rule on US data that overlaps it, so
period A can confirm the rule but is not a clean out-of-sample test of it. It is the
longest unscored history this lab has, and it contains the crashes that matter most for
a brake (1929 to 1932, 1937, 1973 to 1974, 1987). The only truly fresh evidence is period
C, and a brake only proves itself in a real crash, which may not come for years.

## Benchmarks

1. **Buy-and-hold:** 100% in the equity index.
2. **Static mix (the main comparison):** a constant share of equity equal to the
   brake's average equity share over the period, the rest in T-bills, rebalanced
   monthly, same costs and tax. The share is set with hindsight from the whole period,
   which flatters this baseline.

## Measures

Risk first, because that is the PM's goal: worst drawdown (month-end), CVaR of 12-month
returns (the average of the worst 5% of rolling 12-month returns), the longest time
under water (months from a peak until it is regained). Then cost: CAGR after costs and
the German fund tax, and the excess-return Sharpe ratio.

Costs: 0.05% fee plus 5 bp slippage per side (sensitivity: five times that). Tax: the
same simplified *Abgeltungsteuer* as the ETF study (26.375%, 30% partial exemption for
equity funds, losses carried forward). Applied to 1927 to 2000 as "today's tax on that
history", not the tax of the time.

## Pass bar (primary rule)

The brake **passes** only if all of these hold in **period A**:

1. **Worst drawdown below the static mix's.**
2. **12-month CVaR better (a smaller loss) than the static mix's.**
3. **Longest time under water no longer than the static mix's.**
4. **CAGR after costs and tax at most 0.5 points a year below the static mix's.** A
   brake may cost a little; it may not cost much more than simply holding less.
5. ~~**Worst drawdown at least a third smaller than buy-and-hold's**, so the protection is
   large enough to matter.~~ *Replaced by Amendment 1, point 2.*
6. **In a block bootstrap** (2,000 resampled histories, blocks of about 12 months,
   seed 0), the brake's worst drawdown is below the static mix's in **at least 70%** of
   histories.

and, in **period B** (second use), conditions 1 and 2 also hold. Period B cannot make a
failing brake pass; it can only stop a passing one.

## What a pass or a fail would mean

- **Fail:** the brake is no better than holding less equity. The PM keeps fixed targets
  and the selloff rule as they are, and this idea is dropped, not re-tuned.
- **Pass:** paper tracking (period C) starts, and nothing in the real core changes until
  Marian approves a rulebook change. Before that, one overlap must be settled: the
  rulebook's selloff buy is **funded by selling** up to 10% of the ETF holdings to buy
  a company that has fallen sharply. When the brake has already moved part of the ETFs
  to cash, the rulebook needs to say whether a selloff buy is paid from that cash or
  from the ETFs still held, and whether the brake's cash counts towards the ETF target.

  *Added 30 November 2026, before any code or run, decided by Marian:* a selloff buy is
  paid from the brake's cash first, and only from selling ETFs when that cash is not
  enough (for example when the brake is on and holds no cash). This saves the tax and
  costs of selling ETFs in a falling market, but it partly undoes the brake during a
  selloff: cash the brake set aside goes back into a single stock. The effect is
  bounded by the selloff rule's own caps (10% of ETF holdings per selloff, at most two a
  year). It does not change this test, which models the ETF holding only.

## Amendment 1 (30 November 2026, before any code or result for this study existed)

An independent review of PR 6 found that condition 5 could hardly be met by the primary
brake for arithmetic reasons, and that several details were not pinned down. Marian
approved fixing them. At the time of this amendment no code for this study had been
written, no data for it had been downloaded and no number from period A or B had been
computed by this lab, so the changes cannot have been shaped by its results. The
original text above stays, marked where it changed.

1. **Start of period A: 1927-07 for every trial** (882 months to 2000-12). The 12-month
   momentum variant needs 12 monthly returns, so its first signal falls at the end of
   1927-06; starting every trial there keeps them on the same months.
2. **Condition 5 is replaced.** With 50% braked, the other half stays invested through
   any fall, so even a perfect brake leaves about a 56% loss in an 84% fall like 1929 to
   1932, which only just meets "a third smaller than buy-and-hold" (56% or better). The
   bar now scales with the braked share: **the brake's worst drawdown must be shallower
   than buy-and-hold's by at least a third of the braked share times buy-and-hold's
   worst drawdown.** For the 50% primary in an 84% fall that is 14 points (70% or
   better); for the 100% variant it is the original "a third smaller". The main test
   stays conditions 1 to 4 against the static mix.
3. **Which after-tax return.** Condition 4 uses the **after-tax CAGR with everything sold
   at the end of the period and the tax paid**. Worst drawdown, CVaR, time under water
   and the Sharpe ratio are computed on the month-end equity curve after costs and after
   each December's tax payment, before the final sale. The Sharpe ratio uses returns in
   excess of the T-bill.
4. **What the bootstrap resamples.** Condition 6 resamples the **realised monthly
   returns** of the brake and the static mix **together** (the same blocks for both, a
   stationary bootstrap with a mean block of 12 months, wrapping around the end), taken
   from the equity curves after costs and December tax. It does not rerun the signal on
   new market paths. So it asks whether the realised drawdown advantage is stable across
   reorderings of this history, not whether the signal would work on another history.
5. **Run once.** Before the first run on real data, the primary and the four variants,
   their parameters and the rule-code hash are frozen in a committed spec file, the same
   way as the ETF holdout. Periods A and B are computed together in that one run, which
   the code records; a second run is refused. The only exception is a correction for an
   engine bug, requested in writing before it runs, which cannot upgrade the verdict.
   The code is built and tested on synthetic data only.
6. **Rebalancing, the same for both sides.** The brake and the static mix are each
   rebalanced to target only when the equity weight is more than 5 points from its
   target; a change of the brake's signal is always traded. Monthly top-ups would sell
   winners and realise taxable gains each month on both sides (about 0.1 to 0.2 points
   a year on a static mix in a synthetic check), which is inside condition 4's
   0.5-point allowance, so they are removed rather than left to decide the result.
7. **Static mix in period B.** Its equity share is recomputed from the brake's average
   equity share in period B, not carried over from period A.
8. **Time under water when not recovered.** A drawdown that has not been regained by
   the end of the period is counted to the end of the period.
9. **Ties.** For conditions 1, 2 and 5, and for the period B check, a difference of less
   than 0.1 percentage points counts as **not** better.

## Overfitting check settings

PBO by CSCV with 16 blocks; CPCV with 10 groups, 2 tested at a time, purge 0, embargo 1
month; PBO bootstrap band from 200 histories in blocks of about 6 months, seed 0. With
five similar trials, PBO will be noisy; it is reported, not used in the bar.
