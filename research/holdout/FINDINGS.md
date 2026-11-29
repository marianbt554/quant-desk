# Holdout: the out-of-sample test

Period: 2023-01-01 to 2026-10-31. Rule frozen at commit 493072e (spec hash
`24ed0506dfa4217a`). Only the pre-registered primary rule was tested; the six other
variants were not. Tables are in [report.md](report.md).

## Two runs, one test

| Run | Commit | Why |
| --- | --- | --- |
| 1, original | 76867dd | The single planned run. Outputs archived in [run1/](run1/). |
| 2, correction | 38bace0 | The same frozen rule, unchanged, re-run after an independent review found engine bugs. Requested in [corrections.json](corrections.json) before it ran. |

The correction is not a second test. No rule parameter changed, and before it ran we wrote
down that it could not upgrade the verdict: this period has now been looked at twice, so
even a pass would not have counted as a clean out-of-sample result. Both runs are counted
in [result.json](result.json). The numbers below are from run 2.

The holdout data was never touched by the code before the freeze, but it was not unseen by
the researcher: what markets did in 2023 to 2026 was common knowledge, and the holdout
crash windows were named before the freeze. That is a weakness of any holdout on recent
history, and it is the reason paper trading comes next.

## Verdict: the rule fails and is dropped

| | Trend rule | Buy-and-hold BTC | Buy-and-hold BTC/ETH 50/50 |
| --- | --- | --- | --- |
| CAGR after costs and tax | 6.2% | 49.5% | 36.3% |
| Sharpe | 0.53 | 1.10 | 0.88 |
| Worst drawdown | 15.9% | 53.0% | 57.6% |
| PSR / deflated Sharpe | 0.85 / 0.81 | | |

Two of the four pass-bar criteria fail: the deflated Sharpe ratio (0.81, needs 0.95) and
the comparison with buy-and-hold BTC on risk-adjusted terms (0.53 against 1.10). It also
loses to the 50/50 mix, which holds the same two coins (0.88). It stayed positive after
costs and tax, and within the drawdown limit, but those were never enough on their own.
Following the protocol, the rule is not re-tuned on this period.

## Holding less would have done far better

The rule was invested with 21% of its capital on average. A constant 27.8% in BTC with the
rest in cash, scaled to the same volatility, made **14.2% a year at a Sharpe of 1.10 with a
17.6% worst drawdown**. The same thing with the 50/50 mix made 11.0% at 0.88 with an 18.6%
drawdown. The rule made 6.2% with a 15.9% drawdown.

So in this period the timing cost money. The baseline's weight is chosen with hindsight
and it trades for free, which flatters it, but not by eight points a year.

In the crashes the picture is mixed. Against the risk-matched BTC position the rule lost
less in the August 2024 carry unwind (-2.1% against -5.1%), about the same in the early-2025
sell-off (-6.9% against -7.3%), and a little more in the October 2025 liquidation cascade
(-4.6% against -4.2%). Its small losses next to BTC's (-17%, -25%, -15%) come mainly from
holding little, not from getting out in time.

## What else the holdout shows

- **Costs bite harder than in development.** At double the fees and slippage, CAGR falls
  to 1.9% and the Sharpe to 0.21. The rule traded 436 times in under four years. With cheap
  fees (0.10% plus 5 bp) it makes 9.4% at 0.76, still far below either benchmark.
- **Tax is the smaller cost here.** With no tax at all the rule makes 8.8% at a Sharpe of
  0.74.
- **Cash earned nothing in the simulation.** Euro money-market rates were roughly 2% to 4%
  over this period, and the rule sat about 79% in cash, so interest would have added very
  roughly 2 points a year. That is a real bias against the rule, and it still leaves it far
  behind the risk-matched baseline.
- **Gaps.** A 30% gap on its most invested day (55%) loses 13.8% in a day, against a planned
  4%.
- **Bootstrap.** Across 2,000 resampled paths it beats BTC's Sharpe in only 6%.

## What changed in the correction

| | Run 1 | Run 2 |
| --- | --- | --- |
| CAGR | 6.2% | 6.2% |
| After-tax liquidation CAGR | 6.2% | 6.1% |
| Sharpe | 0.53 | 0.53 |
| Worst drawdown | 15.6% | 15.9% |
| Deflated Sharpe | 0.81 | 0.81 |
| Fills / stop-outs | 447 / 75 | 436 / 71 |

The fixes removed some trades. In particular, a stop that fired just before the next
morning's order no longer lets that order buy the position straight back. The result is
practically unchanged.

## Honest reading

Long-or-cash trend following with volatility targeting cut drawdowns next to buy-and-hold,
but almost all of that came from holding less. Compared at equal risk, it matched a
constant position in development and lost to one by a wide margin here. On this evidence
the rule has no edge worth trading. The probabilistic Sharpe said as much before the
holdout was opened (0.93 in development, short of the 0.95 bar even before correcting for
the variants tried).

The lab did its job twice: the rule was registered before any result and failed in the
open, and a later code review found real bugs, which were fixed and re-run under a rule
written down beforehand rather than quietly.

## What comes next

The rule is dropped rather than tuned. Any replacement must be registered first and judged
against the risk-matched baseline, not only against buy-and-hold, since beating a fully
invested benchmark on drawdown is easy for any rule that holds little. It then needs data
the rule has not seen, which in practice means paper trading from now on.
