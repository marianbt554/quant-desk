# Findings: a trend crash brake on part of the PM core

The study was run once, on 30 November 2026, exactly as pre-registered in
[PREREGISTRATION.md](PREREGISTRATION.md) (with Amendment 1). The code was built and tested
on synthetic data only, and frozen with its rule-code hash before any real data was read
([run/frozen_spec.json](run/frozen_spec.json)). [run/result.json](run/result.json) records
one run. Full tables: [run/report.md](run/report.md); overfitting check:
[run/overfitting.md](run/overfitting.md).

*Corrected 30 November 2026, after an independent review of the run (nothing was rerun
and the verdict is unchanged):* several sentences below overstated the result, and a
section [Review diagnostics](#review-diagnostics-added-after-the-run) now gives the
measured size of the flaws. Diagnostics are computed outside the locked run, on returns
rebuilt from the committed equity curves; they are not trials and cannot change the
verdict.

## Verdict: FAIL

The primary brake (the 10-month rule on 50% of the equity holding) met five of the six
conditions in period A (US market, 1927-07 to 2000-12, 882 months) and both period-B
checks. It **failed condition 4, the cost condition**. After tax, it earned 8.76% a year
against 9.53% for its static mix. That is 0.76 points a year, and the bar allowed at most
0.5. (The static mix was meant to hold the same average share of equity but held about 2
points more; matched properly, the gap is 0.62 points, still a fail. See below.)

By the pre-registered rule, the PM keeps fixed targets and the selloff rule as they are.
This idea is dropped, not re-tuned.

| Period A, 1927-07 to 2000-12 | Buy-and-hold | Static mix (target 86%, held 88% equity) | Brake (primary) |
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
| 4. After-tax CAGR at most 0.5 points below the static mix | **fail** (0.76 points below) |
| 5. Drawdown cut against buy-and-hold, scaled to the braked share | pass (64%; the bar was 70%) |
| 6. Bootstrap: drawdown below the static mix in at least 70% of histories | pass (89%) |
| Period B, 2001-09 to 2026-09: conditions 1 and 2 | pass (45% against 48%; -25% against -28%) |

## What it shows

**The protection is real and larger than simply holding less equity would give, in the
slow bear markets.** In the long falls of 1927 to 2000 the brake lost less than the static
mix: 63% against 78% in 1929 to 1932, 38% against 44% in 1937 to 1938, 32% against 41% in
1973 to 1974. It did **not** help in the 1987 crash (27.0% against 26.0%): the signal was
still on at the end of September 1987 and only turned off after the October fall, so the
brake rode the crash fully invested while the static mix kept part in cash. A month-end
trend signal cannot react to a fall that happens inside one month. The brake also halved
the longest time under water in period A (about 8 years against about 15). The bootstrap
backs up the drawdown result: the brake had the shallower worst drawdown in 89% of
resampled histories.

In 2001 to 2026 the picture was mixed. The brake's worst drawdown and 12-month CVaR were
better (45% against 48%; -25% against -28%), which is all period B had to show. But it
was under water **longer** than its static mix (71 against 64 months), and it missed the
scaled drawdown cut against buy-and-hold (condition 5) by 0.06 points.

**But it cost more than the bar allowed, and the cost is tax.** The brake trades about
1.7 times a year (an exit and a re-entry are two trades, plus band top-ups). Each exit
realises gains and pays tax decades earlier than a static holder would. Before tax and
costs the brake actually earned **more** than its matched static mix, about 0.5 points a
year in both periods (see the diagnostics below), so whipsaws did not add to the cost on
net: the whole shortfall comes from paying tax early. After the final sale and its tax the
gap was 0.76 points. (Before the final sale it looks like 1 point, 8.8% against 9.8%, but
that compares a brake that has paid its tax with a static mix that still owes tax on
decades of gains, so it is not a like-for-like cost.) The pre-registration set the price
of the protection in advance at 0.5 points a year, and the brake came in above it.

**One flaw in my implementation favours the static mix on cost and the brake on risk,
and it should be stated.** The static mix was given the brake's average equity share
(86.4%) as its target. With the 5-point rebalancing band, equity rising faster than cash
let it drift up, and it actually held 88.3% on average (period B: 87.4% target, 89.6%
held). With a static mix that really holds 86.4%, the gap is **0.62 points**, not 0.76:
still a fail. The extra equity also made the static mix slightly riskier, which flattered
the brake on conditions 1, 2 and 6 (matched, the static mix's worst drawdown is 77.4%
rather than 78.1%, and its CVaR -31.0% rather than -31.6%); no condition changes. The
verdict stands for two reasons: the run is locked, and a correction run can never upgrade
a result.

**The variants do not rescue it, and they cannot.** In period A, the 100% brake and the
12-month momentum brake each met conditions 1 to 5 against their own static mixes. The
25% brake and the one-month-late brake failed the cost condition. The pre-registration
says variants are robustness checks and cannot replace the primary. Picking the variant
that happened to pass, after seeing results, is exactly the selection the protocol rules
out. That, not the overfitting check, is the reason. PBO is 0.88 against a no-skill
baseline of 0.60, but with five near-identical variants a high PBO is largely built in:
the overfitting report's pick-worst control scores above every variant and the bootstrap
band runs from 0.16 to 0.94, which says the variants cannot be told apart, not that
choosing among them would lose money.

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
  0.2 points a year more, and, more importantly, gives up the protection against long
  slumps: it was under water for 178 months, against 93 for the on-time brake and 177
  for the static mix. Since every action waits for Marian's approval, a brake that is
  ever used must be approved within days, not weeks.
- **The static-mix drift** described above biases the cost comparison against the brake
  (0.14 points) and the risk comparison slightly in its favour.
- **The tax model leaves out the *Vorabpauschale*** (the yearly advance tax on accumulating
  funds, in force since 2018). It was left out by the pre-registered model, but it does
  not cancel out between the two sides: it removes much of the static mix's tax-deferral
  edge, which is exactly where the brake loses. With a rough version of it, the gap falls
  below the bar (see the diagnostics). So the cost for a German investor today is
  probably overstated here.
- **Unpaid December tax is carried as a small loan.** When the brake is fully invested
  and owes tax from an earlier exit, the 5-point band lets the shortfall sit as negative
  cash at the T-bill rate, for up to 44 months, with equity up to 109% of the portfolio.
  That breaks the pre-registered "no leverage". Covering it at once changes the gap by
  0.001 points and no risk measure; the engine is fixed separately.
- **US dollars, no ETF fees** (they would hit both sides about equally).

## What this means for the desk

1. Per the pre-registration, the core keeps fixed equity targets, and the selloff rule
   stays as written. Marian's decision to fund selloff buys from the brake's cash only
   applied if the brake were used, so it lapses.
2. The finding worth keeping is that a trend brake **does** buy protection in slow, deep
   bear markets beyond what holding less equity gives, but not in a one-month crash like
   1987. Before tax it cost nothing; under this study's simplified German tax model it
   cost 0.6 to 0.8 points a year, more than the 0.5 points set in advance. With the
   *Vorabpauschale* included the cost is probably nearer 0.4 points, but that was found
   after the run and cannot change the verdict.
3. If the brake is ever reconsidered, it needs a new pre-registration and new evidence:
   other markets, or forward paper tracking. It must not be a re-tune of these trials
   on this data. Since the whole cost is tax, a new pre-registration would need the
   *Vorabpauschale* in the tax model. Braking inside a tax-free wrapper would remove the
   cost entirely; that is a different question.

## Review diagnostics (added after the run)

*Added 30 November 2026.* Measured outside the locked run with the repo's own simulator,
on market and T-bill returns rebuilt from the committed `run/equity_A.csv` and
`run/equity_B.csv` (rebuilding reproduces all ten published curves to within 1e-14).
Not trials, not logged, and they cannot change the verdict. "Matched" means the static
mix's target is lowered until the equity share it actually holds equals the brake's.

| After-tax CAGR gap, static mix minus primary brake | Period A | Period B |
| --- | --- | --- |
| As run (the verdict) | 0.76 points | 0.41 points |
| Matched static mix | 0.62 | 0.25 |
| Matched, December tax shortfall covered at once (no leverage) | 0.62 | 0.24 |
| Matched, no tax | -0.52 (brake ahead) | -0.47 (brake ahead) |
| Matched, no tax and no trading costs | -0.63 (brake ahead) | -0.55 (brake ahead) |
| Matched, rough *Vorabpauschale*, base rate = that year's T-bill yield | 0.43 | 0.17 |
| The same, base rate 1.5 points higher | 0.36 | 0.10 |

The *Vorabpauschale* model is rough: there is no German base rate for 1927 to 2000, so
the US T-bill yield stands in for it (the real base rate comes from long bond yields,
which are usually higher, so this is conservative), and purchases during a year are
prorated by month-end. It shows the direction and rough size of the omission, not a
corrected result.
