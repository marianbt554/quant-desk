# Findings: a published Donchian trend ensemble for the crypto sleeve

The study was run once, on 30 November 2026, exactly as pre-registered in
[PREREGISTRATION.md](PREREGISTRATION.md). The code was built and tested on synthetic data
only, and frozen with its rule-code hash before any real data was read
([run/frozen_spec.json](run/frozen_spec.json)). [run/result.json](run/result.json) records
one run. Full tables: [run/report.md](run/report.md); overfitting check:
[run/overfitting.md](run/overfitting.md). The data-use ledger
([../data_uses.json](../data_uses.json)) now counts 2023 to 2026 as used by two studies in
three runs.

## Verdict: FAIL

The rule (Zarattini, Pagani and Barbon's nine Donchian channels, volatility-targeted at
25%, no leverage, BTC and ETH at half capital each) failed the bar in all three periods,
each for a different reason.

| Primary, after costs and tax | D. 2018-09 to 2022-12 (seen) | C. BTC 2013 to 2017 (clean) | S. 2023-01 to 2026-10 (second use) |
| --- | --- | --- | --- |
| CAGR (rule / buy-and-hold BTC) | 12.9% / 21.6% | 69.1% / 301% | 5.8% / 49.5% |
| Sharpe (rule / BTC) | **0.89 / 0.64** | **2.14 / 1.97** | 0.49 / 1.10 |
| Worst drawdown (rule / BTC) | 28.6% / 76.6% | 35.2% / 84.9% | 17.6% / 53.0% |
| Deflated Sharpe | 0.945 | 1.00 | 0.79 |
| Average exposure | 12% | 21% | 23% |
| CAGR of risk-matched BTC (same volatility, hindsight weight) | 8.8% | 61.8% | 14.9% |
| Bootstrap: share of histories where the rule's Sharpe beats BTC's | 73% | 66% | 5% |

| Condition | D | C | S |
| --- | --- | --- | --- |
| 1. After-tax CAGR above 0 | pass | pass | pass |
| 2. Deflated Sharpe at least 0.95 | **fail** (0.945) | pass | **fail** (0.79) |
| 3. Worst drawdown at most 25% | **fail** (28.6%) | **fail** (35.2%) | pass |
| 4. Sharpe above buy-and-hold BTC | pass | pass | **fail** |

By the pre-registered rule, this rule is dropped and not re-tuned. It is the second crypto
trend rule to fail here; whether trend rules stay the Trader's main crypto signal is
Marian's decision.

## What it shows

**In two of three periods its timing may have added something, but the evidence is
weak.** In development it beat buy-and-hold BTC on Sharpe (0.89 against 0.64) and the
risk-matched baseline too: 12.9% a year against 8.8% for a constant 21% in BTC with the
same volatility (10.6% for the BTC/ETH mix). In the clean BTC check it did the same
(Sharpe 2.14 against 1.97; 69% a year against 62% for risk-matched BTC). The bootstrap
puts its Sharpe above BTC's in only 73% (D) and 66% (C) of resampled histories, far from
the confidence the bar asks for, and D and most of C are inside the paper's own sample. In the crash windows it lost a fraction of what BTC lost. In development it also lost
less than risk-matched BTC (COVID: 2% against 43% for BTC and 9% risk-matched; the end of
the 2018 bear market: 3% against 55% and 14%), so getting out in time helped there. In the
clean period the Mt. Gox bear market shows a loss of 33% against 85% for BTC and 34% for
risk-matched BTC, but that window contains the 31 December 2013 tax payment, about a
quarter of the account. Without the payment the rule lost about 10% there (estimated
from the equity curve, added in review), so getting out in time helped there too.

**Compared with the first rule, only the clean period separates them.** The first rule,
run again on the same days for reference, earned 9.4% (D), 17.8% (C) and 6.2% (S). On
the D days it also beat BTC's Sharpe (0.75 against 0.64) and risk-matched BTC (9.4%
against 7.9%), and D is where it was developed. In S it did slightly better than this
rule (Sharpe 0.53 against 0.49). Only in C (BTC alone, 2013 to 2017) was this rule
clearly better (Sharpe 2.14 against 1.34). (Comparison added in review.)

**But it failed the period that matters most for the future, and it failed clearly.** In
2023 to 2026 its Sharpe was 0.49 against BTC's 1.10, it earned 5.8% a year against 14.9%
for risk-matched BTC, and its Sharpe beat BTC's in only 5% of bootstrap histories. That
period's second use was registered as able to stop a pass, and it does. No reading of the
drawdown or deflated-Sharpe conditions changes this.

**The two windows the paper's authors could not have seen point in opposite directions.**
In 2013 to 2014, before their sample, the rule's Sharpe was 2.72 against BTC's 1.97. From
20 March 2025 to 31 October 2026, after their sample, it was flat (+0.1%, Sharpe 0.05)
while BTC fell 10.7% (Sharpe 0.04): less loss, no edge. Two windows, one of about 19 months,
are far too short to settle anything.

**Tax decides the drawdown conditions.** The drawdowns are measured on equity after each
31 December tax payment, as registered. A strong year is taxed at the end of the year
(most gains are short-term under § 23), and the payment then shows up as a fall from the
year's peak. In D the worst drawdown ran from May 2021 to December 2022, across the
payment on 2021's gains; in C from December 2013 to June 2015, across the payment on
2013's. With the tax rate set to 0 (sensitivity table, same rule) the worst drawdowns
were 19.5% (D) and 15.9% (C), inside the 25% bar. On the same path, adding each payment
back as idle cash gives about 17.7% (D), 15.9% (C) and 14.1% (S) (estimated in review).
This is not a reason to change the verdict: the tax is a real cash outflow, the bar was
set beforehand, D also fails the deflated Sharpe condition (0.945), and S fails on
Sharpe. It does mean the 25% bar, carried over from the first rule, is harsh on any rule
that realises large short-term gains. A future bar should measure the drawdown of the
account net of the tax owed so far (its value if this year's realised gains were taxed
today), so a gain that is mostly owed to the tax office never shows as a peak and the
payment never shows as a fall.

**Tax is also the largest cost.** Fees and slippage cost 6% of starting capital over D;
tax paid was 37%. Before tax the rule earned 18.5% a year in D (Sharpe 1.34), after tax
12.9%. Buy-and-hold BTC, held over a year, paid none.

**Sizing, not the ensemble, explains most of the difference between the trials.** The
single 20-day channel did about as well as the nine-channel ensemble in D and C and worse
in S. The unscaled version earned more in D and C with far deeper drawdowns (53% and 66%)
and a similar Sharpe; after December tax payments it briefly ran negative cash (down to
-21,747 in C), which this engine did not charge for, so its numbers are slightly
flattered (the engine now sells to repay such debt; this run used the old code). Acting one day late (the cost of a slow approval) changed little:
Sharpe 0.85 against 0.89 in D. The overfitting check agrees that the trials cannot be
told apart: PBO 0.96 with a bootstrap band of 0.16 to 0.96 around a no-skill baseline of
0.60, and the pick-worst control scored above every trial.

## Caveats

- The paper's sample (2015-01 to 2025-03) covers D, most of S and 2015 to 2017 of C, so
  most of this study is in-sample for the people who chose the lookbacks. Only 2013 to
  2014 and 2025-03 to 2026-10 are outside it.
- Period C uses Bitstamp in US dollars, with 7.8% of hours from December 2011 to 2017
  (warm-up included, not split by year in this run) carrying no trades (kept as flat
  bars). The series was not checked for bad ticks or against a second source in this
  run (both added to the loader since). And a 2013 market with far thinner liquidity than the costs assume.
- Most deviations from the paper cost the rule return: no leverage (the paper allows
  200%), next-day execution, 0.4% fees and German tax. Not all make the bar harder: no
  leverage also lowers the drawdown, and the 5% band skips many small signal steps the
  paper always trades, which probably saves costs. Two edge cases of the stop, found in
  review and negligible (12 model-days in 5.2 million on synthetic data), also differ:
  the paper exits at a close at or below the stop, the code only below it; and on a new
  high below an old stop the paper keeps the trade with the old stop, while the code
  exits and re-enters with a new, lower stop. The paper
  reports a Sharpe of 1.58 before costs, with leverage, on 2015 to 2025.
- Cash earns nothing. The rule sat 77% to 88% in cash on average, so at a 2% to 4%
  money-market rate it understates the rule by very roughly 2 to 3 points a year in S
  before tax. The risk-matched baseline holds even more cash, so it would gain as much,
  and the comparison (5.8% against 14.9%) would not change.
- The deflated Sharpe in D (0.945) missed 0.95 by a hair. Without any deflation (the
  probabilistic Sharpe) it is 0.961, so the miss depends on how trials are counted: the
  five trials are similar, but the first rule's variants, developed on the same days, are
  not counted at all. It is not the only failed condition.
