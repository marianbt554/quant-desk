# Stress tests

`quantdesk stress` answers two questions about today's holdings:

1. What would they lose if a past crash happened again?
2. What would they lose if one name alone fell hard?

It reports only. It is arithmetic on past moves, not a forecast.

```bash
quantdesk stress portfolio.json [stress.json] [--look-through look_through.json]
quantdesk stress desk.jsonl stress.json          # from the ledger, at the latest prices
```

Holdings are read and valued exactly as in `quantdesk caps` (see
[concentration.md](concentration.md)).

## The crashes

| Id | From | To | US market | Hardest hit | Least hit |
| --- | --- | --- | --- | --- | --- |
| `2000` Dot-com crash | 24 Mar 2000 | 9 Oct 2002 | -49% | Technology -83% | Staples +38% |
| `2008` Financial crisis | 9 Oct 2007 | 9 Mar 2009 | -55% | Real estate -83% | Staples -33% |
| `2020` Covid crash | 19 Feb 2020 | 23 Mar 2020 | -34% | Energy -56% | Health care -27% |
| `2022` Rate shock | 3 Jan 2022 | 12 Oct 2022 | -25% | Bitcoin -59%, real estate -43% | Energy +49% |

The dates are the S&P 500's closing high and low. All figures are in
`src/quantdesk/pm/crash_moves.json`, dividends included. `quantdesk stress-data` measures
them again from the sources and rewrites the file; `git diff` then shows any change.

| Figure | Source |
| --- | --- |
| Sectors | [Kenneth French data library](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/data_library.html), 49 industries, daily |
| Whole US market | the same library, `Mkt-RF + RF` |
| Bitcoin, used for every coin | the Binance series committed with the Donchian study |
| Dollar | ECB euro reference rates on the two days, typed into `data/crash_moves.py` |

### How good are the sector figures?

Daily history of the official GICS sectors back to 2000 is not free, so the 49 industries
are grouped into them. A
[published table](https://fortunefinancialadvisors.com/blog/comparing-sector-performance-during-the-last-two-bear-markets/)
gives the S&P sectors' own falls in two of the crashes. It does not say whether dividends
are included; ours are, which makes them a little milder.

For 2022 the last two columns compare the calendar year, because
[published returns](https://novelinvestor.com/sector-performance/) (dividends included)
exist for that and not for the exact dates of the crash.

| Sector | 2000: here | 2000: S&P | 2008: here | 2008: S&P | Year 2022: here | Year 2022: S&P |
| --- | --- | --- | --- | --- | --- | --- |
| Information Technology | -83% | -82% | -52% | -53% | -33% | -28% |
| Financials | -13% | -25% | -76% | -83% | -10% | -11% |
| Communication Services | -63% | -74% (telecom only) | -61% | -51% (telecom only) | -27% | -40% |
| Consumer Discretionary | -26% | -41% | -45% | -58% | -33% | -37% |
| Consumer Staples | +38% | +24% | -33% | -31% | 0% | -1% |
| Health Care | -15% | -7% | -35% | -40% | -6% | -2% |
| Industrials | -38% | -38% | -61% | -65% | -13% | -6% |
| Energy | -5% | -18% | -44% | -47% | +65% | +66% |
| Materials | -25% | -25% | -61% | -60% | -15% | -12% |
| Utilities | -15% | -48% | -43% | -46% | +4% | +2% |
| Real Estate | +8% | none | -83% | none | -40% | -26% |

Gaps above 10 points:

- **Too mild:** Consumer Discretionary in 2000 and 2008 (supermarkets count as retail
  here), Financials, Consumer Staples, Energy and Utilities in 2000, and Communication
  Services in 2022 (the likely cause: Alphabet and Meta are filed under software and
  business services).
- **Too harsh:** Real Estate in 2022, and most likely in 2008. It rests on a small group of
  property companies; the big property trusts are filed under financial trading.

Two things to keep in mind:

- In 2000 and 2008 Communication Services is mostly telephone companies. In 2008 they fell
  55% and entertainment companies 84%, against the 61% used here.
- With a typical S&P 500 mix, using the published falls instead makes a broad fund lose 3 to
  4 points more in 2000 and 2008 (telecom left out). A single consumer company would lose 13 to 15 points more.

Read the results as "about", not to the decimal. The report repeats the main gaps.

## Which move a position takes

1. The move set for that symbol in the settings, if there is one.
2. Its sector's move. A fund takes the moves of the sectors it holds **today**. The part of
   a fund with no sector, a fund without look-through and a company without a sector take
   the whole market's move, and the notes say so (for part of a fund, from 1%).
3. If there is no figure (a coin in 2000 or 2008, commodities in any of them), the position
   has none. The portfolio's loss is then a range, from that position unchanged to all of it
   lost, and the report names it.

## The dollar

The main figures leave exchange rates unchanged. For positions listed under `usd`, a
second column adds the dollar's own move. It gained about 12% against the euro in the
financial crisis and 17% in 2022, which softened both for a euro investor. Nothing says it
must do so again, so the main figure leaves it out. In 2000 to 2002 it lost 1%.

The report also says what a dollar 10% weaker would cost on its own. None of the four
crashes combined a deep fall with a clearly weaker dollar, but one could.

## One name alone

Each company, coin or other single position falls by the amounts in `falls`. What the
funds list of a company falls with it; if a fund does not list it, the report gives the
most it could hold unseen. Nothing else moves. A company held only through funds is listed
once it reaches 3% of the portfolio.

This table matters most for a portfolio with one large position: the crash table gives a
company its sector's average, and single companies fall much further than that.

## Settings

All keys are optional. Keep the real file outside this repository.

```json
{
  "usd": ["WIDE", "ZORB"],
  "falls": [0.3, 0.5, 0.75],
  "moves": {
    "2008": {"Crypto": -0.9},
    "2022": {"ZORB": -0.45}
  }
}
```

- `usd`: positions whose value depends on the dollar. This is about what a fund holds, not
  the currency it trades in: a US share fund listed in euros belongs here.
- `falls`: the falls in the one-name table (default 30%, 50% and 75%).
- `moves`: your own move for a symbol or a sector in one crash. The report repeats each one
  as "from your settings, not measured here". A fall needs its minus sign: a gain is marked
  as one in the notes, and one above 100% is refused. A move or `usd` entry for one share
  class also counts for the other when `aliases` joins them.

## Limits

- The sector figures are for US companies. A European or emerging-market fund gets them too.
- No tax, spread or fee. A loss on paper costs neither; selling at the bottom would.
- Every coin takes Bitcoin's move, and smaller coins usually fall further. The Covid figure
  uses the stock market's dates: from its own high in February 2020 to its own low on 12
  March, Bitcoin [fell 52%](https://www.davemanuel.com/2026/12/04/bitcoin-biggest-crashes-mt-gox-to-quantum-scare/), not 33%.
- It does not say how long the recovery took, and no contributions are added on the way.
- A company's own history is not looked up. A company that rose through 2008 as a young
  business would make a large position look safe for the wrong reason.

## Why it is built this way

- **Today's fund mix with the sector falls of the time.** The index of 2007 held far less
  technology than today's. Replaying the index's own fall would test a fund nobody holds.
- **Measured, not quoted.** Published tables disagree on dates and dividends, and none covers
  all four crashes. One script and one free source give comparable figures anyone can redo.
- **Figures committed, not fetched.** A stress test then works offline and gives the same
  answer tomorrow, and a revision by the source shows up as a diff.
- **Missing is not safe.** A coin with no 2008 figure turns the loss into a range. Counting it as
  unchanged would make a portfolio look better the more of it could not be tested.
- **Past crashes and plain falls, no probabilities.** How likely a crash is comes from the
  risk models. This report shows what it would cost.
