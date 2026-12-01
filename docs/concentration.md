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
| Months | New cash needed ÷ monthly contribution, rounded up, prices unchanged | |
| Trim to cap | Sell this much of the direct holding, proceeds kept as cash | E − c·T, at most the direct holding |

If most of the exposure comes through funds, trimming the direct holding cannot reach
the cap on its own; `trim_reaches_cap` is then false and the report says so. New cash
put into a fund that itself holds the name dilutes more slowly than the formula
assumes; the buy check below handles that case exactly.

## Buy check

`check_buy(portfolio, policy, buy, from_cash=False)` blocks a buy when, afterwards,
any exposure is above its cap and its share went up. So buying more of an overweight
company is blocked, and so is a buy that creates a new breach, while new money into a
broad fund that holds less of the overweight than its current share passes, because it
lowers that share.

## File format

Portfolio (values in the base currency, at market value):

```json
{
  "cash": 500,
  "holdings": [
    {"symbol": "WIDE", "kind": "fund", "value": 6000},
    {"symbol": "ZORB", "kind": "company", "sector": "Tech", "value": 3000}
  ],
  "look_through": {
    "WIDE": {
      "companies": {"ZORB": 0.05},
      "sectors": {"Tech": 0.30, "Health": 0.20, "Other": 0.50}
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
- **Look-through by default.** A cap that counted only direct shares would pass a
  portfolio whose funds quietly add to the same company or sector.
- **Two remedies, no choice.** Diluting with new cash avoids tax and costs but can take
  a long time; trimming is quick but realises gains. Which is right is a judgement the
  code shows the numbers for and leaves to a person.
- **Share, not amount, decides the buy check.** "Never buy more of what is above its cap"
  read as an amount would block every broad-fund purchase that holds a sliver of the
  overweight name, which is the very purchase that dilutes it.
