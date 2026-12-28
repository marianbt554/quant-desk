# Concentration caps

`quantdesk.pm.concentration` answers one question for the long-term core: how
much of the whole portfolio rides on a single company, fund or sector, and is any of it
above its cap? It reports. It does not size, draft or place orders.

## What it measures

Shares are of the whole portfolio, cash included.

- **Company**: the value held directly plus, for every fund with look-through data,
  the fund's value times the fund's weight in that company. A broad index fund that
  holds a few percent of a company you also own directly adds to the same exposure.
- **Sector**: direct holdings by their sector, plus each fund's sector breakdown.
  Holdings marked `other` (a coin, a commodity certificate) count in a sector if given
  one, for example a `Crypto` sector.
- **Fund**: a fund's own value, only if `max_fund` or a per-symbol override is set.
- **Other positions**: only when a per-symbol override names them.

An exposure is `breach` above its cap, `near` from `warn_at` × cap (default 90%), and
`ok` below that. Exactly at the cap is not a breach.

Data gaps are reported, not hidden: a fund with no look-through is listed (its company
exposures are then understated), and any value whose sector is unknown is shown as a
share of the portfolio.

## Ways back under the cap

For each breach, two numbers, for a person to weigh against tax and costs:

| Number | Meaning | Formula (E exposure, T total, c cap) |
| --- | --- | --- |
| New cash needed | Fresh money into assets with no exposure to the name | E / c − T |
| Into fund F (`--via F`) | Fresh money into fund F, which holds a weight w of the name | (E − c·T) / (c − w); never if w ≥ c |
| Months | Either amount ÷ monthly contribution, rounded up, prices unchanged | |
| Trim to cap | Sell this much of the direct holding, proceeds kept as cash | E − c·T, at most the direct holding |

If most of the exposure comes through funds, trimming the direct holding cannot reach
the cap on its own; `trim_reaches_cap` is then false and the report says so.

Each remedy is worked out for one breach on its own, so they should not be added up:
trimming a company also lowers its sector, and one amount of new cash dilutes every
breach at once.

## Buy check

`check_buy(portfolio, policy, buy, from_cash=False)` looks at every capped exposure
that is above its cap after the buy and whose share went up. It blocks the buy if:

- the exposure was not above its cap before (the buy creates the breach), or
- the buy itself is more concentrated in it than the cap allows: its look-through
  weight in that company or sector (100% for a company or fund bought directly) is
  above the cap.

The second rule makes the verdict the same however the money is booked. Buying a broad
fund that holds 0.5% of an overweight company raises that company's share slightly
when paid from cash already in the portfolio, and lowers it when paid with new money.
Either way it is not "buying more of the overweight", and it passes. Buying the
company itself is blocked either way.

A buy the check cannot see into is blocked: a fund with no look-through data, or a
company with no sector. The check is a library function; the `caps` command only prints
the report.

## Identifiers and sectors

- Company and fund keys are trimmed and upper-cased before they are compared.
- A key shaped like an ISIN must have a valid check digit, or the input is rejected.
- `aliases` maps one company key to another, for two share classes of one company.
- If some company keys are ISINs and others are not, the report says so: the same
  company under two keys would be counted as two smaller ones.
- Sector names must be one of the 11 GICS sectors (Communication Services, Consumer
  Discretionary, Consumer Staples, Energy, Financials, Health Care, Industrials,
  Information Technology, Materials, Real Estate, Utilities) or Commodities, Crypto,
  Other. Case does not matter. Map other taxonomies (ICB on FTSE-based funds) by hand.
- Fact sheets round: a breakdown adding up to at most 100.5% is scaled back to 100%,
  and negative lines (cash or derivatives) are dropped, each with a note in the report.
  More than 100.5% is an error.
- Unknown keys in either file are rejected, so a typo cannot silently drop a cap. Any
  override looser than its default cap is listed at the top of the report.

## File format

Portfolio (values in the base currency, at market value). Allowed keys: `cash`,
`holdings`, `look_through`, `aliases`, `as_of`, `base_currency`; per holding `symbol`,
`kind`, `value`, `sector`, `name`, and for live valuation `shares`, `ticker`,
`cost_basis` (see below); per fund `companies`, `sectors`, `source`, `as_of`.

```json
{
  "cash": 500,
  "holdings": [
    {"symbol": "WIDE", "kind": "fund", "value": 6000},
    {"symbol": "ZORB", "name": "Zorb", "kind": "company",
     "sector": "Information Technology", "value": 3000}
  ],
  "aliases": {},
  "look_through": {
    "WIDE": {
      "source": "issuer fact sheet, 2026-11-30",
      "companies": {"ZORB": 0.05},
      "sectors": {"Information Technology": 0.30, "Health Care": 0.20, "Other": 0.50}
    }
  }
}
```

Caps (fractions of the portfolio):

```json
{"max_company": 0.10, "max_sector": 0.30, "warn_at": 0.9,
 "max_fund": null, "overrides": {}, "sector_overrides": {}}
```

The tickers and numbers above are invented. A fund's look-through must name companies
by the same identifier as the direct holdings (ISINs are safest), or they will not be
added together. Fact sheets usually list only the top holdings; the rest of a fund is
assumed to be spread too thinly to matter for a single-company cap, while its sector
breakdown should cover the whole fund.

## Look-through from fact sheets

`quantdesk lookthrough funds.json --out look_through.json` reads each fund's fact sheet
(the issuer's monthly PDF) and writes its look-through: the listed top holdings, keyed by
the identifiers you give, the whole sector split, the fact sheet's own "as at" date and
its URL, plus `unlisted_max`, the smallest listed weight. `quantdesk caps ...
--look-through look_through.json` then uses those entries in place of the portfolio
file's entries for the same funds (fund keys are normalised first). The report ends with
the source and age of each entry it used, and starts with a warning when one is 45 days
old (a missed monthly refresh) and a stronger one from 100 days. A date in the future is
an error. `--file FUND=PATH` reads a
fact sheet you downloaded yourself instead of fetching it. PDFs need `pypdf`:
`uv sync --extra factsheets`.

The funds file holds, per fund, the fact sheet's URL, a layout and a name map:

```json
{
  "WIDE": {
    "name": "Example Broad Market Fund",
    "url": "https://issuer.example/wide-factsheet.pdf",
    "layout": {
      "holdings_start": "Largest positions",
      "holdings_end": "Listed positions total",
      "sectors_start": "Sector split",
      "sectors_end": "End of sector split",
      "as_of": "Positions as of (\\d{1,2} \\w+ \\d{4})",
      "holdings_total": "Listed positions total ([\\d.]+)%",
      "sector_names": {"Technology": "Information Technology"}
    },
    "companies": {"Zorbex Corp.": "ZORB", "Qivtan Inc.": "QIVT"}
  }
}
```

Each table is the lines between the first line containing its start marker and the
next line containing its end marker, read as "label  weight". The as-of pattern is
searched from the holdings table onwards, because fact sheets carry several dates.
`sector_names` maps an issuer's own sector labels to the GICS names used here; two labels
mapped to one sector add up. A line repeated with the same weight (a chart legend printed
beside its table) is read once.

It stops, and writes nothing, when a listed holding has no identifier in the name map,
a sector label is unknown, a line appears twice with two weights, a line is negative, the sectors do not
add up to 100% within rounding, the holdings do not add up to the sheet's stated total
within rounding, or a marker or the date is missing. A wrong look-through would make
the cap report confidently wrong, which is worse than a reported data gap.

What it cannot see: a fact sheet lists only the largest holdings, so a company you also
hold directly but that is not in the fund's top list is not added. Its weight in the
fund is at most the smallest listed weight (`unlisted_max`). For each such company the
report prints an upper bound, its direct value plus each such fund's value times that
fund's `unlisted_max`, and its status at the bound. The share in the main table stays
the counted one; the bound shows how far the unseen part could move it.

## Holdings by share count, valued at the latest prices

Instead of a `value` per holding, the file can give the **number of shares** and let the
desk price it. Each holding then has `shares`, optionally a `ticker` to choose the
listing, and optionally `cost_basis`:

```json
{
  "base_currency": "EUR",
  "cash": 250,
  "holdings": [
    {"symbol": "WIDE", "kind": "fund", "shares": 41.5, "ticker": "WIDE.DE"},
    {"symbol": "ZORB", "name": "Zorb", "kind": "company",
     "sector": "Information Technology", "shares": 3, "cost_basis": 1150}
  ]
}
```

- `quantdesk value holdings.json` prints each position's price, currency, EUR value,
  weight and (where `cost_basis` is given) unrealised gain. `--out FILE` also writes a
  copy with `value` and `as_of` filled in; it refuses to overwrite the file you keep by
  hand. It also refuses a path inside a copy of this public repository, as does
  `lookthrough --out`, so real holdings cannot be committed here by mistake.
- `quantdesk caps holdings.json caps.json` values the holdings the same way whenever any
  holding gives `shares`, then runs the cap report on those values. `--no-live` uses
  the `value`s already in the file instead and says at the top of the report how old
  they are (from the file's `as_of`); a holding with `shares` but no `value` is then an
  error, so a report is never built on a missing number. `--live` forces repricing
  for a file without share counts.

Prices come from Yahoo Finance's public chart endpoint, FX from the ECB's daily euro
reference rates. Neither needs a key. A minor-unit quote (London pence, `GBp`) is
converted to its currency first.

The cap check prices only **pinned** tickers. `quantdesk value` can also look up a
holding without one, but only when its `symbol` is a valid ISIN and Yahoo returns
exactly one listing of the expected type (an equity for a company, an ETF or fund for a
fund); otherwise it stops and lists the candidates, so you pin one. A ticker-like symbol
is never searched: Yahoo's search is fuzzy and could price a different company.

A holding may still give `value` instead of `shares` (a coin, anything without a quote);
it is used as entered, dated by the file's `as_of`, and flagged once that is older than
`--max-age-days`. The `--out` file is dated by its oldest price, not by the day it was
written. `cost_basis` is the total paid for the position in
EUR, fees included. Values and caps do not need it; the tax model will.

If any one position cannot be priced, nothing is valued and no cap report is printed
(exit code 3): with one position missing, every other weight is wrong too. A price or an
ECB rate older than `--max-age-days` (default 5, which covers weekends and most
holidays) is used and flagged.

## Why it is built this way

- **No default caps.** The numbers are a portfolio decision, kept with the private
  settings, not a library default someone inherits without noticing.
- **Look-through by default.** A cap that counted only direct shares would pass a
  portfolio whose funds quietly add to the same company or sector.
- **Two remedies, no choice.** Diluting with new cash avoids tax and costs but can take
  a long time; trimming is quick but realises gains. Which is right is a judgement the
  code shows the numbers for and leaves to a person.
- **The buy is judged by its own concentration.** "Never buy more of what is above its
  cap" read as an amount would block every broad-fund purchase that holds a sliver of
  the overweight name, which is the very purchase that dilutes it. Read as "the share
  went up", it would depend on whether the deposit had been booked yet.
- **Fact sheets, not holdings files or site APIs.** The fact sheet is the issuer's
  published, dated document, and it has the full sector split, which is what the sector
  cap needs. What it leaves out matters only where a fund's unlisted tail adds to a
  company also held directly, and that is bounded by the smallest listed weight, so the
  report shows the bound instead of fetching every line. The issuers' web APIs are
  undocumented and change without notice.
- **Layouts are data, not code.** Each issuer's markers live in the funds file, so a new
  issuer is a new entry, and this repository names no fund that anyone holds.
- **Share counts in the file, prices fetched.** What a person knows for certain is how
  many shares they hold; a value is out of date the day after it is written. Keeping
  shares and fetching prices means the file changes only when a trade happens.
- **Free sources behind an interface.** Yahoo's endpoint is unofficial and can break or
  rate-limit; the ECB's rates are official but daily. Both sit behind small protocols,
  so a broker feed (IBKR, once that account exists) replaces them in one place, and the
  tests run fully offline against fakes.
- **Said plainly: Yahoo is a stopgap.** Yahoo's terms do not cover automated access, and
  the endpoint answers many non-browser user agents with 429, so the code sends a plain
  `Mozilla/5.0`. That is acceptable for one person's handful of requests a day and not
  for anything more; the broker's market data replaces it when that account exists.
- **Live by default, never silently stale.** After an import the file holds both share
  counts and the statement's values. Reading those values without saying so would show
  old prices as today's, so a file with share counts is repriced unless `--no-live` is
  given, and then the report opens with the values' date and age.
- **No guessed listings.** A share count priced on the wrong security is worse than no
  price, so only a pinned ticker or an unambiguous ISIN match is used.
- **All or nothing.** A partial valuation looks plausible and is wrong everywhere, so a
  single missing price stops the run rather than dropping the position.
- **Private output stays out of this repository.** The privacy check in CI runs after a
  push, when a file is already public, and it knows names, not amounts. So the commands
  refuse to write holdings here at all, and `.gitignore` covers the usual file names (a
  portfolio file, statement PDFs) as a second layer for files made by hand.
- **Stop rather than guess.** Every check that could catch a misread (stated totals,
  sector sum, unknown names) fails loudly; the importer for the private holdings
  follows the same rule.
