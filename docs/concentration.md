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
`kind`, `value`, `sector`, `name` (and, written by an import, `quantity`, `price`,
`price_currency`); per fund `companies`, `sectors`, `source`, `as_of`.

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

## Why it is built this way

- **No default caps.** The numbers are a portfolio decision, kept with the private
  settings, not a library default someone inherits without noticing.
- **Quantity and price are carried, not used.** `quantity`, `price` and
  `price_currency` are allowed on a holding so an import can record them; the check
  reads only `value`.
- **Look-through by default.** A cap that counted only direct shares would pass a
  portfolio whose funds quietly add to the same company or sector.
- **Two remedies, no choice.** Diluting with new cash avoids tax and costs but can take
  a long time; trimming is quick but realises gains. Which is right is a judgement the
  code shows the numbers for and leaves to a person.
- **The buy is judged by its own concentration.** "Never buy more of what is above its
  cap" read as an amount would block every broad-fund purchase that holds a sliver of
  the overweight name, which is the very purchase that dilutes it. Read as "the share
  went up", it would depend on whether the deposit had been booked yet.
