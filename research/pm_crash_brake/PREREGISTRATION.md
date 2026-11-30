# Pre-registration: a trend "crash brake" on part of the PM core

Written and committed **before any code for this study exists and before any result was
computed**. Anything added later is marked as added later, with its date.

## Why this study

The [ETF trend study](../etf_trend/FINDINGS.md) dropped the 10-month and 12-month trend
rules as the Trader's main signal (decided by Marian on 30 November 2026). What did hold
up there was protection in deep bear markets: the worst fall was about 17% instead of
44%. Lowering long-term risk is the Portfolio Manager's goal, not the Trader's. So this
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
  every month-end. Long or cash, no leverage.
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
| **A. 1927-04 to 2000-12** (885 months) | Kenneth French library, US market total return and one-month T-bills, from 1926-07 (signals warm up on the first 9 months) | **never scored in this lab** | primary test |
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
5. **Worst drawdown at least a third smaller than buy-and-hold's**, so the protection is
   large enough to matter.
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

## Overfitting check settings

PBO by CSCV with 16 blocks; CPCV with 10 groups, 2 tested at a time, purge 0, embargo 1
month; PBO bootstrap band from 200 histories in blocks of about 6 months, seed 0. With
five similar trials, PBO will be noisy; it is reported, not used in the bar.
