# Holdout: the single out-of-sample run

Period: 2023-01-01 to 2026-10-31, run once by CI at commit 76867dd on the rule frozen at
commit 493072e (spec hash `24ed0506dfa4217a`). Tables are in [report.md](report.md). Only
the pre-registered primary rule was tested; the six other variants were not.

## Verdict: the rule fails and is dropped

| | Trend rule | Buy-and-hold BTC |
| --- | --- | --- |
| CAGR after costs and tax | 6.2% | 49.5% |
| Sharpe | 0.53 | 1.10 |
| Worst drawdown | 15.6% | 53.0% |
| Deflated Sharpe | 0.81 | |

Two of the four pass-bar criteria fail: the deflated Sharpe ratio (0.81, needs 0.95) and
the comparison with buy-and-hold on risk-adjusted terms (0.53 against 1.10). It stayed
positive after costs and tax, and within the drawdown limit, but those were never enough
on their own. Following the protocol, the rule is not re-tuned on this period.

## What the holdout confirms from development

- **It still protects in crashes.** It lost 2% in the August 2024 carry unwind (BTC -17%),
  7% in the early-2025 sell-off (BTC -25%) and 5% in the October 2025 liquidation cascade
  (BTC -15%). Its worst drawdown was under a third of BTC's.
- **The protection is paid for with most of the upside.** Average exposure was 21%. In a
  period when BTC rose about fivefold, being mostly in cash was very expensive.

## What changed from development

- **The risk-adjusted edge disappeared.** In development the rule's Sharpe was slightly
  above BTC's (0.70 against 0.62). Here it is less than half of BTC's. Across 2,000
  bootstrap paths it beats BTC's Sharpe in only 6%.
- **Costs bite harder.** At double the fees and slippage, CAGR falls to 1.9% and the
  Sharpe to 0.21. The rule traded 447 times in under four years.
- **Tax is the smaller cost here.** With no tax at all the rule makes 8.9% at a Sharpe of
  0.75, still far below buy-and-hold.

## Honest reading

Long-or-cash trend following with volatility targeting did what the literature says it
does: it cut drawdowns sharply. On this evidence it does not beat simply holding Bitcoin
on any measure except drawdown, and 2017 to 2026 gives too few cycles to claim the
development-period edge was more than luck. The deflated Sharpe said as much before the
holdout was opened (0.90 in development).

The lab itself worked as intended: the rule was registered before any result, the
holdout was opened once, and a failure is reported at the same length as a success
would have been.

## What comes next

Per the desk's rules, the rule is dropped rather than tuned. Any replacement needs to be
registered, developed on 2017 to 2022, and then tested on genuinely new data (paper trading
from now on), since this holdout has been used. Ideas already on the test list include a
slower regime filter, the Fibonacci retracement test against random levels, and using
these trend rules as a risk-reduction overlay rather than as a return source.
