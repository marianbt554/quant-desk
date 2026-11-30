# Pre-registration: published monthly trend rules on index and gold ETFs

Written and committed **before any result of this study was computed**. The git history
shows this file landing before the study code ran in CI. Anything added later is
marked as added later, with its date.

## Question

Do two published, unchanged trend rules give a better risk-adjusted result than simply
holding the same ETFs, after costs and German tax, on data the rules' authors did not
use, and does the timing add anything beyond holding less?

Both rules are candidates for the Trader's main signal. They are tested as published:
no parameter in them is chosen from this data.

## The two primary rules

Each looks at one asset, once a month, at the month-end close, and either holds it over
the next month or holds cash. Long or cash: no shorting, no leverage, no stops, no
volatility scaling.

| Rule | Hold the asset next month when | Source |
| --- | --- | --- |
| `sma_10m` | its month-end level is above the average of its last 10 month-end levels (current one included) | Faber (2007), *A Quantitative Approach to Tactical Asset Allocation* |
| `tsmom_12m` | its total return over the last 12 months beat the T-bill return over the same 12 months | Moskowitz, Ooi and Pedersen (2012), *Time Series Momentum*, long-only form |

Deviations from the papers, decided now:

- The level is a total-return index (French's data has no price-only series). Faber
  used price indices.
- The momentum paper goes short on a negative signal; this desk does not short, so a
  negative signal means cash.
- Trades happen at the same month-end close the signal is read on, as in both papers.
  A real order fills later; 5 bp slippage per side only partly covers that.

## Universe and data

Four sleeves of equal size (25% each), each running the rule on its own and sitting in
cash when its signal is off. Rebalanced to equal sleeves every month-end.

| Sleeve | Series (all in US dollars, total return) | Stands in for |
| --- | --- | --- |
| US equities | Kenneth French data library, US market (`Mkt-RF + RF`) | S&P 500 UCITS ETF |
| European equities | French library, Europe market | MSCI Europe / STOXX 600 ETF |
| World equities | French library, Developed markets | MSCI World ETF |
| Gold | COMEX front-month gold future, last close of each month (Yahoo `GC=F`) | physical gold ETC |
| Cash | French library, one-month T-bill (`RF`) | money-market fund |

Why not others: the DAX, LBMA gold, FRED and Stooq series do not answer from GitHub's
runners, where the studies run; MSCI's free endpoint starts only in December 2000.
**Oil is left out**: no free series is what an oil ETC actually earns. Spot Brent ignores
the cost of rolling futures, which was several percent a year in many years, so a spot
backtest would flatter both the rule and buy-and-hold.

## Periods

- **Development: 2001-09 to 2022-12** (256 months). It starts in September 2001 because
  the gold series begins on 30 August 2000 and the longest variant needs 12 months of
  history; every variant and the benchmark start on the same month. Equity history from
  1990 is used only to warm up signals, never scored.
- **Holdout: 2023-01 to 2026-09** (45 months), run **once**, through the lab's holdout
  lock, with both primary rules frozen in git beforehand. It ends in September 2026, the
  last month of the French files at the time of writing. Both primary rules go to the
  holdout whatever the development result: they have no parameters to tune, so there is
  no selection to protect against, and the holdout is the only fresh evidence.

Known contamination, stated plainly: the 2023 to 2026 market history is public, and
both the person running this study and the assistant writing the code know roughly how
equities and gold did. That cannot shape the rules' parameters, which are fixed by the
papers, but it is why the holdout is reported as a weak, short check and not as proof.
While checking that the data sources work, the assistant also saw a few 2026 index
levels in raw files (no rule result). Nothing in this file was changed because of them.

## Costs and tax

- Costs per side: 0.05% fee plus 5 bp slippage. Sensitivity: 0.25% plus 25 bp.
- Tax: simplified German *Abgeltungsteuer*, 26.375%, 30% partial exemption on equity
  funds, none on gold, interest taxed in full, losses carried forward, paid each 31
  December, no saver's allowance. Sensitivity: no tax. Details and what is ignored:
  `src/quantdesk/backtest/monthly.py`.
- Start capital 10,000.

## Benchmark

Buy-and-hold of the same four sleeves, 25% each, rebalanced monthly, same costs and tax.
Also reported, not part of the bar: each sleeve on its own, rule against buy-and-hold.

*Added 30 November 2026, after both runs, from an independent review:* "rebalanced
monthly" means this benchmark is not true buy-and-hold. Each top-up realises gains, so it
pays tax every year that a real buy-and-hold investor would defer. The reports now call
it "equal weight, rebalanced monthly" and show a never-rebalanced buy-and-hold beside it.
The pass bar is unchanged and still uses this benchmark.

## Pass bar (each primary rule, judged on its own, both periods)

A rule passes only if **all five** hold:

1. **Beats cash after costs and tax**: after-tax liquidation CAGR above the after-tax
   CAGR of holding T-bills.
2. **Better risk-adjusted than buy-and-hold**: Sharpe ratio of monthly returns in excess
   of T-bills, after costs, higher than the benchmark's.
3. **Shallower worst drawdown than buy-and-hold** (month-end values, after costs).
4. **Timing adds value**: CAGR after costs above a risk-matched baseline (the benchmark
   scaled to the rule's volatility, the rest in T-bills).
5. **Deflated Sharpe ratio at least 0.95**, counting every development trial of this
   study.

A rule that fails is not re-tuned on this data.

## Robustness variants (trials, not candidates)

Eight trials in total, all logged, all counted in the deflated Sharpe ratio and fed to
the PBO and CPCV check. The variants exist only to show whether the result depends on
the published lookback; none of them can replace a primary rule.

| Trial | Rule | Lookback (months) |
| --- | --- | --- |
| `sma_10m` (primary) | moving average | 10 |
| `sma_6m`, `sma_8m`, `sma_12m` | moving average | 6, 8, 12 |
| `tsmom_12m` (primary) | time-series momentum | 12 |
| `tsmom_3m`, `tsmom_6m`, `tsmom_9m` | time-series momentum | 3, 6, 9 |

## Overfitting check settings

PBO by CSCV with 16 blocks; CPCV with 10 groups, 2 tested at a time (45 splits, 9
paths), purge 0, embargo 1 month; PBO bootstrap band from 200 histories resampled in
blocks of about 6 months, seed 0. Strategy block bootstrap: 2,000 paths, mean block 6
months.

## Trial identity

Each trial's spec includes a hash of the rule's code (`strategy/monthly_trend.py`,
ignoring comments and docstrings), so changing what the rule does makes a new trial
instead of silently replacing an old one.
