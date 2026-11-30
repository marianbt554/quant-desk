# Findings: a trend crash brake on part of the PM core

The study was run once, on 30 November 2026, exactly as pre-registered in
[PREREGISTRATION.md](PREREGISTRATION.md) (with Amendment 1). The code was built and tested
on synthetic data only, and frozen with its rule-code hash before any real data was read
([run/frozen_spec.json](run/frozen_spec.json)). [run/result.json](run/result.json) records
one run. Full tables: [run/report.md](run/report.md); overfitting check:
[run/overfitting.md](run/overfitting.md).

## Verdict: FAIL

The primary brake (the 10-month rule on 50% of the equity holding) met five of the six
conditions in period A (US market, 1927-07 to 2000-12, 882 months) and both period-B
checks. It **failed condition 4, the cost condition**. After tax, it earned 8.8% a year
against 9.5% for a static mix holding the same average share of equity. That is 0.7
points a year, and the bar allowed at most 0.5.

By the pre-registered rule, the PM keeps fixed targets and the selloff rule as they are.
This idea is dropped, not re-tuned.

| Period A, 1927-07 to 2000-12 | Buy-and-hold | Static mix (86% equity) | Brake (primary) |
| --- | --- | --- | --- |
| CAGR after the final sale and its tax | 10.3% | 9.5% | 8.8% |
| Worst drawdown (month-end) | 84% | 78% | 64% |
| Average of the worst 5% of 12-month returns | -36% | -32% | -24% |
| Longest time under water | 185 months | 177 months | 93 months |
| 1929-08 to 1932-06 | -84% | -78% | -63% |

| Condition (period A unless stated) | Result |
| --- | --- |
| 1. Worst drawdown below the static mix's | pass (64% against 78%) |
| 2. 12-month CVaR better | pass (-24% against -32%) |
| 3. Time under water no longer | pass (93 against 177 months) |
| 4. After-tax CAGR at most 0.5 points below the static mix | **fail** (0.7 points below) |
| 5. Drawdown cut against buy-and-hold, scaled to the braked share | pass (64%; the bar was 70%) |
| 6. Bootstrap: drawdown below the static mix in at least 70% of histories | pass (89%) |
| Period B, 2001-09 to 2026-09: conditions 1 and 2 | pass (45% against 48%; -25% against -28%) |

## What it shows

**The protection is real and larger than simply holding less equity would give.** In
every deep fall of 1927 to 2000 the brake lost less than the static mix: 63% against 78%
in 1929 to 1932, 32% against 41% in 1973 to 1974. It also halved the longest time under
water (about 8 years against about 15). The bootstrap backs this up: the brake had the
shallower worst drawdown in 89% of resampled histories. In 2001 to 2026 the same pattern
held, but the margins were smaller (worst drawdown 45% against 48%).

**But it cost more than the bar allowed.** The brake trades in and out about 1.7 times a
year. Each exit realises gains and pays tax years earlier than a static holder would.
Whipsaws in choppy markets add to that. Before the final sale both had paid their tax
along the way, and the gap was about 1 point a year (8.8% against 9.8%). After the final
sale it was 0.7 points. The pre-registration set the price of the protection in advance
at 0.5 points a year, and the brake came in above it.

**One flaw in my implementation favours the static mix, and it should be stated.** The
static mix was set to the brake's average equity share (86.4%). With the 5-point
rebalancing band, equity rising faster than cash let it drift up, and it actually held
88.3% on average. So it carried about 1.9 points more equity than the brake. A rough
estimate, not a rerun: 1.9 points of extra equity times an equity premium of about 7.8
points a year over T-bills is about 0.15 points a year. Removing that would bring the gap
from 0.7 to about 0.55 points, which still fails, but only just. The verdict stands for
two reasons: the run is locked, and a correction run can never upgrade a result.

**The variants do not rescue it, and they cannot.** In period A, the 100% brake and the
12-month momentum brake each met conditions 1 to 5 against their own static mixes. The
25% brake and the one-month-late brake failed the cost condition. The pre-registration
says variants are robustness checks and cannot replace the primary. Picking the variant
that happened to pass, after seeing results, is exactly the selection the protocol rules
out. The overfitting check agrees: PBO is 0.88 against a no-skill baseline of 0.60, and
the trial that looks best in one half of history tends to rank low in the other.

**Cost sensitivity:** with five times the trading costs, the gap widened to 1.0 point a
year (8.5% against 9.5%).

## Caveats

- **US data and US tax rules applied to history.** Period A uses the US market as the
  stand-in for the core's equity ETFs, with today's German fund tax applied to 1927 to
  2000. Nobody paid that tax then; it is "today's investor on that history".
- **Period A is not clean out-of-sample for the signal.** Faber chose the 10-month rule
  on US data that overlaps it. Period B was already seen by the ETF study.
- **Month-end only.** Falls inside a month are not seen, and orders fill at the close the
  signal is read on. The one-month-late variant shows that a slow approval costs about
  0.2 points a year more.
- **The static-mix drift** described above biases the cost comparison slightly against
  the brake.
- **US dollars, no ETF fees** (they would hit both sides about equally).

## What this means for the desk

1. Per the pre-registration, the core keeps fixed equity targets, and the selloff rule
   stays as written. Marian's decision to fund selloff buys from the brake's cash only
   applied if the brake were used, so it lapses.
2. The finding worth keeping is that a trend brake **does** buy deep-crash protection
   beyond what holding less equity gives. For a German taxable investor it costs about
   0.7 to 1 point a year, which was more than the 0.5 points set in advance.
3. If the brake is ever reconsidered, it needs a new pre-registration and new evidence:
   other markets, or forward paper tracking. It must not be a re-tune of these trials
   on this data. One option that would directly attack the tax cost is braking inside a
   tax-free wrapper. That is a different question.
