# Findings: published monthly trend rules on index and gold ETFs

Two published rules, tested unchanged on four equal sleeves (US, European and world
equities, gold), against holding the same four sleeves. Rules, data, periods and pass bar
were committed in [PREREGISTRATION.md](PREREGISTRATION.md) before any result existed.
Full tables: [development](dev/report.md), [overfitting check](dev/overfitting.md),
[holdout](holdout/report.md).

## Verdict

**Both rules pass the development period and both fail the holdout.** By the
pre-registered protocol neither is accepted as the Trader's main signal, and neither is
re-tuned on this data.

| | Buy-and-hold | `sma_10m` (Faber) | `tsmom_12m` (momentum) |
| --- | --- | --- | --- |
| **Development, 2001-09 to 2022-12 (256 months)** | | | |
| CAGR after costs and tax | 7.3% | 6.2% | 5.7% |
| Sharpe (excess over T-bills) | 0.50 | 0.59 | 0.55 |
| Worst drawdown (month-end) | 43.9% | 17.4% | 16.2% |
| Pass bar | | **pass** (5 of 5) | **pass** (5 of 5) |
| **Holdout, 2023-01 to 2026-09 (45 months, run once)** | | | |
| CAGR after costs and tax | 20.0% | 13.7% | 15.6% |
| Sharpe | 1.33 | 0.95 | 1.05 |
| Worst drawdown | 7.7% | 8.2% | 7.7% |
| Pass bar | | **fail** (1 of 5) | **fail** (3 of 5) |

## What the development period actually shows

The rules did what trend following is known for: they cut the worst drawdown from 44% to
about 17%, mostly by being out of equities for much of 2008 and 2022 (a 15% loss in the
financial crisis against 44% for buy-and-hold). That part is solid and shows in every
crash window.

The *return* evidence is much weaker than the PASS suggests:

- Both rules earned **less** than buy-and-hold (6.2% and 5.7% against 7.3% a year). Their
  Sharpe ratio was higher because their volatility was lower, by a margin of 0.05 to 0.09.
- The deflated Sharpe ratio (0.99 and 0.98) tests whether the Sharpe ratio is above
  **zero**, not above buy-and-hold. Passing it says the rules made money in excess of
  T-bills, which buy-and-hold did too.
- In the block bootstrap (2,000 resampled histories), the rule's Sharpe beat
  buy-and-hold's in only 66% (`sma_10m`) and 56% (`tsmom_12m`) of histories. A coin flip
  is 50%. The risk-adjusted edge over buy-and-hold is not statistically established.
- Against the risk-matched baseline (buy-and-hold scaled down to the rule's volatility,
  rest in T-bills, chosen with hindsight), the rules were ahead by 0.8 and 0.4 points a
  year, with half its drawdown. This is the best evidence that the *timing* added
  something, not just holding less. It is a small margin over 21 years.
- Tax hurts the rules more than buy-and-hold: every exit realises a gain. Before tax the
  rule earned 7.6% and buy-and-hold 8.3%; after tax 6.2% against 6.9%.
- The gold sleeve was better held than timed (9.3% buy-and-hold against 6.6% and 7.6%).

## The overfitting check

PBO is 0.68 for the eight variants, above the no-skill baseline of 0.50, with a very wide
bootstrap band (0.07 to 0.83). The pick-worst control scores *above* every variant
(median path Sharpe 0.70), which is the signature of variants that cannot be told apart:
whatever leads in one half of history trails in the other. The honest reading is that
**the lookback does not matter much** (full-period Sharpe 0.52 to 0.66 across all eight)
and that picking the best-looking lookback would not have helped. That is good news for
the published parameters (nobody had to pick them) and a warning against tuning them.

## What the holdout shows

2023 to 2026 was a strong, steady bull market in both equities and gold, with no
drawdown deeper than 8% for buy-and-hold. That is the environment in which a trend rule
can only lose: it pays for insurance (whipsaw exits and late re-entries) and there was no
crash to pay out on. Both rules were invested about 89% of the time and still gave up 4
to 6 points a year.

- `sma_10m` failed four of five criteria, including a slightly deeper drawdown than
  buy-and-hold (8.2% against 7.7%).
- `tsmom_12m` failed two: Sharpe below buy-and-hold, and below the risk-matched baseline.
  Its drawdown "pass" is a tie (identical to buy-and-hold to the sixth decimal: both
  were fully invested through it), and its deflated Sharpe of 0.96 only measures
  "above zero".

**45 months is too short to tell a dead rule from a rule in a bad stretch.** Trend rules
have had long periods of lagging before (2010 to 2019 for many managed-futures funds).
The holdout cannot show that the rules *don't* work; it shows that their development
result did not repeat, and the protocol says that is enough to stop.

## Caveats

- **The holdout was not blind.** The 2023 to 2026 market history is public, and the
  assistant writing the code saw a few 2026 index levels while checking the data
  sources. The rules' parameters come from 2007 and 2012 papers, so this could not shape
  them, but the holdout is a weak check, not proof.
- **Proxies, not the ETFs themselves.** French's market indices stand in for S&P 500,
  MSCI Europe and MSCI World ETFs; a rolled COMEX gold future for a gold ETC. ETF fees
  (0.07% to 0.25% a year) are not deducted, which affects rule and benchmark alike.
- **US dollars.** A euro investor also carries EUR/USD risk, and the euro cash rate was
  far below the US T-bill rate for most of 2009 to 2022, which would lower the rule's
  return while in cash.
- **Month-end only.** Drawdowns inside a month are not seen, and orders are assumed to
  fill at the month-end close the signal is read on.
- **Simplified tax**: no Vorabpauschale, no saver's allowance, gold taxed as fully
  taxable. Not tax advice.
- **Oil was left out** because no free series reflects what an oil ETC earns.

## What this means for the desk

*Decided by Marian on 30 November 2026, after these results:* both rules are dropped as
the Trader's signal, and the crash-brake question in point 2 is pre-registered as a PM
study: [pm_crash_brake/PREREGISTRATION.md](../pm_crash_brake/PREREGISTRATION.md).

1. Neither rule becomes the Trader's main signal on this evidence.
2. The robust finding is the drawdown cut in big bear markets, bought with lower
   returns and more tax. That is a *risk* tool, which fits the Portfolio Manager's goal
   (minimise long-term risk) better than the Trader's (prove an edge). Whether the PM
   should use a trend filter as a crash brake on part of the core is a separate,
   pre-registered question, not a conclusion from this study.
3. The 2023 to 2026 data is now **seen** for this study. Further trend tests on these
   ETFs need other evidence: pre-1990 US data, other markets, or paper trading.
