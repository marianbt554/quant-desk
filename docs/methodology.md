# Methodology and design choices

This note explains *why* the lab is built the way it is: the choice made, the
alternatives rejected, and the mistake each part prevents. It is written so that every
line of the code can be defended in an interview.

## 1. The question the lab answers

"Does this rule have an edge after costs and tax, on data it was not designed on, that is
larger than what luck and the number of variants tried would produce?" Anything short of
that (a nice equity curve, a high in-sample Sharpe) is not evidence.

## 2. Data

**Choice**: Binance public hourly spot klines from data.binance.vision, BTCUSDT and ETHUSDT,
from August 2017.

**Why hourly**: a trend rule decides once a day, but stops trigger inside the day. Daily bars
cannot tell whether a stop was hit, or whether the low came before or after the high.

**Why this source**: free, keyless, long history, and every monthly file has a published
SHA-256 checksum. Files are verified on download, and their hashes go into
`research/data_manifest.json`, so a re-run on different bytes fails loudly.

**Rejected**: exchange REST APIs (rate limits, no checksums, region blocks), Yahoo daily
data (no intraday highs and lows), paid vendors (cost, and the repo should be reproducible
by anyone).

**Quality checks**: bars with impossible prices (high below open or close, non-positive
prices) are rejected; missing hours are counted and reported. Binance changed spot
timestamps from milliseconds to microseconds in 2025, which the parser detects.

## 3. Development and holdout periods

**Choice**: develop on 2017-08 to 2022-12, test once on 2023-01 to 2026-10.

**Why**: if you look at results and change the rule, the data you looked at is no longer
"out of sample". So the holdout is cut off *before* any development code runs
(`truncate_to`), and only becomes available after the rule is frozen in git. The freeze
stores a hash of the rule; the holdout command refuses to run if the code's rule differs
or if a holdout result already exists.

**Corrections.** One exception is allowed: if a bug is found in the engine after the
holdout run, the *same frozen rule* may be re-run with the bug fixed. The correction has
to be requested in `research/holdout/corrections.json`, with its reason, in a commit made
before it runs. Each request runs once, the earlier run's outputs are archived next to the
new ones, and `result.json` counts every run. A correction is not a new test: nothing
about the rule changes, and the verdict cannot be upgraded by it (see below).

**What the lock does not do.** It checks the rule's parameters, not the engine's code,
and it can be re-armed by deleting files. The real guarantee is the git history: who
committed what, and in which order. Also, the researcher knew what markets did in
2023 to 2026 (the holdout crash windows were named before the freeze), so the holdout was
untouched by the code but not unseen by the person choosing the rule.

**Why this split**: the development period contains a full boom and bust (2017-18), a
crash (March 2020), a bull market (2020-21) and a long bear market with two collapses
(LUNA, FTX). The holdout has a recovery, a new high and several sharp sell-offs.

**Rejected**: walk-forward optimisation as the main test. It is useful when parameters are
re-fitted regularly, but this rule has no fitted parameters, and walk-forward with many
windows invites quietly choosing the windowing that looks best.

## 4. The engine

**Choice**: an hourly event loop, decisions once a day.

Timeline: day D's bar is complete at 00:00 UTC on D+1. The rule decides then, and orders
fill at the open of the 01:00 bar (the live job would run shortly after the close, not at
it). Fills pay slippage and fees. Stops are checked on every hourly bar after a position
exists.

**Stop fills**: if the low touches the stop, the fill is at the stop, or at the bar's open
if the bar opened below it (a gap). Assuming a fill at the stop price after a gap is one
of the most common ways backtests understate losses.

**Stop first**: when one hourly bar touches both the stop and the take-profit level, the
order inside the bar is unknowable. The engine assumes the stop hit first, the worse
outcome. A test shows the optimistic assumption gives a different answer, so the choice
matters.

**No leverage**: buys are limited to available cash, and weights are capped at the sleeve
size.

**Rebalance band**: trades smaller than 5% of capital are skipped. Without it,
volatility targeting would trade a little every day and pay fees for nothing.

**Rejected**: vectorised "signal times return" backtests. They are fast, but make it easy
to lose track of when a price was known, and they cannot model stops, gaps, lots or tax.

**Two implementations, one specification.** The hourly loop also exists in Rust, as an
optional speed-up. The Python engine stays the reference; the Rust one has to give
bit-identical fills, equity and tax on every test case, and the rule, the tax model and
the liquidation are shared rather than duplicated. Details and benchmark:
[performance.md](performance.md).

## 5. Costs and tax

**Costs**: 0.40% per fill (an entry-level spot taker fee: every order is assumed to cross
the spread) plus 10 bp slippage per side. That is about four times Binance's base spot fee
of 0.10%, on purpose: Binance supplies the prices, but a retail account would trade at a
higher-fee venue. A sensitivity table shows results at a cheaper (0.10% + 5 bp) and a
harsher (0.80% + 20 bp) setting.

**Tax**: FIFO lots and a simplified model of § 23 EStG (private sales), settled each
31 December:

- coins held more than a year are sold tax-free, and losses on them do not count
  (§ 23 (1) Satz 1 Nr. 2);
- gains and losses on coins held a year or less are netted within the year
  (§ 23 (3) Satz 7);
- the exemption limit (*Freigrenze*) is tested on that year's net gain: gains are
  tax-free if the year's total is *less than* 600 euros (up to 2023) or 1,000 euros (from
  2024). At or above the limit the whole gain is taxed: it is a cliff, not an allowance
  (§ 23 (3) Satz 5);
- a net loss carries forward to later years' private-sale gains (§ 23 (3) Satz 8 with
  § 10d).

**Order of the limit and carried-forward losses.** The first version deducted carried
losses first and then tested the limit. That is the wrong way round. The Federal Fiscal
Court decided that the limit is tested on the year's own result *before* a loss from
another year is deducted (BFH, judgment of 11 January 2005, IX R 27/04, BStBl. II 2005,
433). The case concerned a loss carried back, and the same order is the standard reading
for a loss carried forward. So:

- a year's net gain below the limit is tax-free, and the carried-forward losses are kept
  for later;
- a year's net gain at or above the limit has the carried-forward losses deducted, and
  the rest is taxed in full, even if the rest is below the limit.

Example (2024, 30% rate): a net gain of 900 with 500 of losses carried in pays nothing and
keeps the 500. A net gain of 1,500 with 1,000 carried in pays 30% of 500 = 150.

Sources: § 23 EStG, <https://www.gesetze-im-internet.de/estg/__23.html>; BFH IX R 27/04
(BStBl. II 2005, 433). This is a research model, not tax advice. It ignores loss carry-back,
FX to euros and the filing date, and it uses one flat rate. The limit is a fixed amount,
so after-tax results depend on account size (the simulation starts at 10,000): on a much
larger account the limit matters less and tax costs the rule more.

The flat personal rate is 30% by default, with 0% and 45% in the sensitivity table. Tax
matters a lot for this comparison: buy-and-hold BTC held over a year pays no tax at all,
while a trend rule realises short-term gains constantly. A rule that only beats
buy-and-hold before tax does not beat it.

## 6. The rule

**Signal**: the share of four simple moving averages (20, 50, 100, 200 days) that the close
is above. Long-or-cash trend following has the best published evidence of any simple rule
(Moskowitz, Ooi and Pedersen 2012; Hurst, Ooi and Pedersen 2017), and has been documented
in crypto (Liu and Tsyvinski 2021; Detzel et al. 2021). An ensemble of lookbacks is used
because picking the single best lookback in hindsight is a form of overfitting.

**Sizing**: `weight = 0.5 × signal × min(1, 20% / 60-day realised vol)`. The 20% is
the volatility of a *full* sleeve; each sleeve is half the capital, so each coin adds at
most about 10% volatility to the portfolio (13% realised in total). Volatility
targeting cuts exposure in wild markets. It reliably reduces tail risk; its return benefit
is disputed out of sample (Cederburg et al. 2020), so it is treated as risk control, not as
an edge.

**Stop and risk cap**: a trailing stop three average true ranges below the highest close
since entry, and a cap so a stop-out costs at most 2% of capital
(`weight ≤ 2% / stop distance`). The gap test shows the cap is not a guarantee.

**Rejected**: shorting (crypto's upward drift and violent short squeezes make it costly,
and the desk does not short), leverage, and blended indicator scores mixing slow trend
rules with fast oscillators such as RSI or MACD (weak evidence once corrected for data
snooping; Sullivan, Timmermann and White 1999).

## 7. Judging a result

- **Benchmark**: buy-and-hold BTC, with the same fees and tax. The registered pass bar
  compares against BTC. The 50/50 BTC/ETH mix holds the same two coins as the rule, so
  it is the fairer comparison, and the report shows it next to the bar.
- **Risk-matched baseline**: a constant weight in BTC (and in the mix) with the rest in
  cash, scaled to the rule's volatility. It asks whether the rule's timing added anything
  beyond simply holding less. Without it, a low-exposure rule always "cuts drawdowns" next
  to a fully invested benchmark. The weight uses the whole period's volatility, so it is
  chosen with hindsight, and it is rebalanced daily at no cost.
- **Metrics**: CAGR after costs and tax, after-tax liquidation CAGR, volatility, Sharpe and
  Sortino (zero risk-free rate, 365 days; cash earns nothing, which understates a rule
  that sits mostly in cash by roughly the money-market rate times its cash share),
  worst drawdown, worst 30-day return, CVaR of 30-day returns.
- **Probabilistic Sharpe ratio (PSR)**: the probability that the true Sharpe is above
  zero, allowing for sample length, skew and fat tails. For a rule fixed before any
  result, as the primary was, this is the relevant test.
- **Deflated Sharpe ratio**: the PSR with the bar raised for the number of variants tried
  and the spread of their Sharpe ratios. It is computed from every distinct development
  trial in `research/trial_log.jsonl`. Adding variants raises the bar for all of them. It
  is stricter than the PSR, and the registered pass bar uses it. The seven variants are
  highly correlated, so the effective number of trials is below seven and the DSR is
  somewhat too harsh.
- **Block bootstrap**: 2,000 stationary-bootstrap paths with a mean block of 7 days,
  resampling the strategy and the benchmark on the same days. It answers "how often does
  the rule beat buy-and-hold if history had been shuffled a bit?"
- **Crash replays and a gap test**: named windows, and a 30% overnight gap on the day the
  rule was most invested.

## 8. Variants and the trial log

Seven variants were registered before any development result existed
(`lab/variants.py`): the primary rule; no stop; with take-profit-half at double the cost;
no volatility targeting; a single 200-day average; a single 50-day average; and
time-series momentum over four lookbacks. Only the primary goes to the holdout. The others
show whether the result depends on one particular choice, and they all count as trials.

## 9. The overfitting check: CPCV and PBO

The deflated Sharpe ratio asks whether *one* rule beats what luck and the number of
trials would produce. Two questions are left over, and `lab/pbo.py`, `lab/cpcv.py` and
`lab/overfitting.py` answer them (`quantdesk overfit`).

**PBO, the probability of backtest overfitting** (Bailey, Borwein, López de Prado and Zhu
2017). If we had picked the variant with the best Sharpe, how often would it have been in
the bottom half of the same variants on data it was not picked on? The daily returns of
every trial are cut into 16 blocks; each of the C(16, 8) = 12,870 halvings is used as
in-sample once, the in-sample best is ranked out of sample, and PBO is the share of
halvings where it ranks at or below the median. Every block is in-sample in exactly half
of the halvings, so no split date has to be chosen.

**CPCV, combinatorial purged cross-validation** (López de Prado 2018, chapters 7 and 12).
The same selection, scored as a return stream: 10 contiguous groups, every pair of
groups as the test set (45 splits), stitched into 9 complete out-of-sample histories.
Training days within the label horizon of a test day are purged, and 20 days after each
test block are embargoed, because daily returns of a trend position are serially
dependent (volatility clusters, positions last weeks). The label horizon is 0 for these
rules: a day's return depends only on that day's prices and a position decided the
evening before.

**Choices and why.**

- *The trial log decides what goes in.* `trial_returns` refuses a returns table that
  misses any distinct trial logged for the period or adds one never logged, and checks
  each column's Sharpe and length against its log record. Dropping the bad variants
  before computing PBO would hide exactly what PBO measures.
- *Settings registered before any real result* (`overfitting.REGISTERED`), in a commit
  before the first run. A test pins them, so changing them shows up in review.
- *Development data only.* `quantdesk overfit` reads the committed development outputs and
  refuses data past 2022-12-31. The holdout has one frozen rule and nothing to choose.
- *Vectorised, not ported to Rust.* Per-block sums are computed once; every halving's
  Sharpe ratios come from one matrix product. All 12,870 halvings take about 20 ms, so
  there is nothing to speed up (see [performance.md](performance.md)). A literal,
  slow implementation in the tests must agree to 1e-12.

**How to read it.** PBO compares the variants with each other. With no skill, PBO is
0.5 for an even number of variants and (N + 1) / 2N for an odd number (4/7 for seven),
because the middle rank has a logit of exactly 0 and is counted as at or below the median
(as in the R `pbo` package); the share strictly below the median is reported too.
Near-copies that share the same edge give that baseline on average, but one history
scatters widely around it, so the report adds a block-bootstrap band.

Both PBO and CPCV split one fixed history into complementary parts. When the variants'
full-period results are close, whatever leads in training must trail in testing, so a
PBO above the baseline and CPCV paths below every variant can both appear without any
real cost to choosing. The report therefore also runs CPCV keeping the *worst* training
Sharpe: if that control scores above every variant, the pick-best shortfall is mostly
this mirror image, and the reading is "the variants cannot be told apart", not "choosing
loses money". The slope of out-of-sample on in-sample Sharpe is close to -1 for the same
reason. Neither test says whether the shared idea works; the deflated Sharpe does.
Bailey et al. designed PBO for large sets of candidates; with a handful it is a coarse,
noisy estimate.

*Trials are grouped by study as well as period*, because a later study (ETF trend rules)
will also have a development period. A spec can name its study; specs without one, all
crypto trials so far, are grouped by their symbols, so their spec hashes are unchanged.

*The embargo is one-sided*, as in López de Prado: with a purge of 0, the days just before
a test block stay in training. Volatility clustering works in both directions, but for a
choice between fixed rules the effect is small.

**Rejected**: walk-forward analysis as the main check (one path, and the result depends on
the window chosen), plain k-fold cross-validation (no purge or embargo, so serially
dependent days leak across folds), and White's reality check or Hansen's SPA test (they
test whether the best variant beats a benchmark, which the deflated Sharpe already covers
for this lab's question).

## 10. What is not here yet

Fractional Kelly and CVaR are implemented and tested as tools, but they are not switched
on in the rule: Kelly with no proven edge says "bet nothing", and position-level CVaR
limits belong in the portfolio risk engine. GARCH volatility forecasts, the hidden Markov
regime model (to scale risk down only, using filtered probabilities only), and risk parity
weighting come next, each through the lab.
