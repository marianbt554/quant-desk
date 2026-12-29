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

| Sector | 2000: here | 2000: S&P | 2008: here | 2008: S&P |
| --- | --- | --- | --- | --- |
| Information Technology | -83% | -82% | -52% | -53% |
| Financials | -13% | -25% | -76% | -83% |
| Communication Services | -63% | -74% (telecom only) | -61% | -51% (telecom only) |
| Consumer Discretionary | -26% | -41% | -45% | -58% |
| Consumer Staples | +38% | +24% | -33% | -31% |
| Health Care | -15% | -7% | -35% | -40% |
| Industrials | -38% | -38% | -61% | -65% |
| Energy | -5% | -18% | -44% | -47% |
| Materials | -25% | -25% | -61% | -60% |
| Utilities | -15% | -48% | -43% | -46% |

Good for the sectors that weigh most in a broad fund today. Consumer Discretionary is 13
to 15 points too mild (supermarkets count as retail here), Financials 7 to 12 points, and
Utilities in 2000 far too mild. Read the results as "about", not to the decimal.

Real Estate rests on a small group of property companies without the big property trusts,
which the library files under financial trading.

## Which move a position takes

1. The move set for that symbol in the settings, if there is one.
2. Its sector's move. A fund takes the moves of the sectors it holds **today**. The part of
   a fund with no sector, a fund without look-through and a company without a sector take
   the whole market's move, and the notes say so.
3. If there is no figure (a coin in 2000 or 2008, commodities in any of them), the position
   is left out. The report marks the row and says how much of the portfolio is missing.

## The dollar

The main figures leave exchange rates unchanged. For positions listed under `usd`, a
second column adds the dollar's own move. It gained about 12% against the euro in the
financial crisis and 17% in 2022, which softened both for a euro investor. Nothing says it
must do so again, so the harsher figure comes first.

## One name alone

Each company, coin or other single position falls by the amounts in `falls`. What the
funds list of a company falls with it; if a fund does not list it, the report gives the
most it could hold unseen. Nothing else moves.

This table matters most for a portfolio with one large position: the crash table gives a
company its sector's average, and single companies fall much further than that.

## Settings

All keys are optional. Keep the real file outside this repository.

```json
{
  "usd": ["WIDE", "ZORB"],
  "falls": [0.3, 0.5, 0.75],
  "moves": {
    "2008": {"Crypto": -0.77},
    "2022": {"ZORB": -0.63}
  }
}
```

- `usd`: positions whose value depends on the dollar. This is about what a fund holds, not
  the currency it trades in: a US share fund listed in euros belongs here.
- `falls`: the falls in the one-name table (default 30%, 50% and 75%).
- `moves`: your own move for a symbol or a sector in one crash. The report repeats each one
  as "from your settings, not measured here".

## Limits

- The sector figures are for US companies. A European or emerging-market fund gets them too.
- No tax, spread or fee. A loss on paper costs neither; selling at the bottom would.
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
- **Missing is not safe.** A coin with no 2008 figure is named as left out. Counting it as
  unchanged would make a portfolio look better the more of it could not be tested.
- **Past crashes and plain falls, no probabilities.** How likely a crash is comes from the
  risk models. This report shows what it would cost.
