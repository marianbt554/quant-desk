# The tax record and the cost of a sale

Two commands read the [desk ledger](ledger.md) and answer: what do I owe for this year so
far, and what would this sale really cost me? They change, size and order nothing.

This is not tax advice. It models one private investor taxed in Germany, and the rules were
last checked on 28 December 2026.

```bash
quantdesk tax desk.jsonl settings.json                    # this year, and each holding
quantdesk tax desk.jsonl settings.json --year 2025
quantdesk sale desk.jsonl settings.json ACME --shares 10  # or --amount 1500, or --all
quantdesk sale desk.jsonl settings.json ACME --shares 10 --price 190 --on 2027-01-04
```

`sale` uses the latest price unless `--price` gives one. `--on` moves the sale to another
day, which shows what waiting for a new year's allowance, or for a coin to pass one year,
would change (at the same price; the price will not wait).

On invented data:

```
What selling 26.315789 Acme from 'a' on 2026-12-28 would cost
A what-if: nothing is ordered or recorded. Not tax advice.

Value at 190.00 EUR a share                 5,000.00
Spread (assumed)                               -5.00
Order fee                                      -1.00
Tax                                          -443.35
You keep                                    4,550.65
Total cost of selling                         449.35  (8.99% of the value)

Bought               Shares         Cost     Sold for      Taxable
2025-02-03               25     2,500.00     4,744.30     2,244.30
2025-09-03         1.315789       236.84       249.70        12.86

Gain after costs: 2,257.16 EUR
Allowance 2026: 576.21 EUR left before, 0.00 after
Most you could sell at once with no extra tax: 6.427131 shares (1,221.15 EUR)
```

Read the tax line with care: much of it is not a cost of selling *now*. A gain that is not
taxed today is usually taxed later. What waiting saves is the use of another year's
allowance and the return on the money until then.

## Settings

Keep this file outside the repository. Every key is optional except where noted.

```json
{
  "tax": {
    "allowance": 1000,
    "church_rate": 0,
    "personal_rate": 0.35,
    "classes": {"WIDE": "equity_fund"},
    "fund_prices": {"WIDE": {"2025": {"start": "100.10", "end": "112.40", "paid": 0}}},
    "outside": {"2026": {"shares": 0, "other": 120.50, "coins": 0}},
    "losses": {"2026": {"shares": 300}}
  },
  "costs": {
    "main": {"flat": 1, "rate": 0, "minimum": 0,
             "half_spread": {"default": 0.001, "coin": 0.005, "WIDE": 0.0003}}
  }
}
```

| Key | Meaning |
| --- | --- |
| `allowance` | saver's allowance you can use; 1,000 is assumed, and said, if left out |
| `church_rate` | 0.08 or 0.09, or 0; no church tax is assumed, and said, if left out |
| `personal_rate` | your all-in rate on coins sold within a year; without it that tax is "not known" |
| `classes` | how a symbol is taxed. **Required for every fund.** Companies are `share`, holdings in the Crypto sector are `coin` |
| `fund_prices` | a fund's first and last price of a year in EUR, and what it paid out, per share as it is today (after splits) |
| `outside` | taxable gains and income of a year that are not in the ledger, after any exempt part |
| `losses` | unused losses at the start of a year; overrules what the ledger would carry over |
| `costs` | per account, **required for `sale` and for the table of holdings**: order fee, and the distance from the shown price to the price you get |

Classes: `share`, `equity_fund` (30% exempt), `mixed_fund` (15%), `property_fund` (60%),
`foreign_property_fund` (80%), `other_fund`, `other`, `coin`.

## The rules it applies

| Rule | Source |
| --- | --- |
| Oldest shares are sold first, per account | § 20 (4) sentence 7 EStG |
| 25% tax, 5.5% solidarity surcharge on it; with church tax rate k, income / (4 + k) | § 32d (1) EStG |
| Losses on shares only against gains on shares; other losses against any capital income | § 20 (6) EStG |
| The allowance is used after losses | § 20 (9) EStG |
| Part of a fund's gains, losses and payouts is exempt | §§ 20, 21 InvStG |
| Yearly advance amount on funds (*Vorabpauschale*): 70% of the base rate on the first price, at most the year's rise, less payouts; a twelfth off per full month before the purchase; received the next January | § 18 InvStG |
| Advance amounts already taxed come off the gain in full, before the exempt part | § 19 InvStG |
| Coins are free after more than a year; otherwise fully taxed once the year's net gain reaches 1,000 EUR, tested before losses carried in | § 23 EStG, BFH IX R 27/04 |

Two of these may change:

- **Losses on shares.** The Constitutional Court found the separate pot unconstitutional on
  [17 November 2026 (2 BvL 3/21)](https://www.bundesverfassungsgericht.de/SharedDocs/Entscheidungen/DE/2026/11/ls20261117_2bvl000321.html).
  It stays in force until a new law, at the latest for income up to 31 December 2027. So
  the code covers 2024 to 2027 and refuses 2028.
- **Coins.** A ministry draft of 30 September 2026 would tax coins bought from 2027 on like
  shares, with no tax-free year. The cabinet had not adopted it when this was checked. The
  code applies today's law and prints a warning for coins bought from 2027 on.

## Why it is built this way

- **Tax is a difference between two years, not a rate times a gain.** The sale's tax is the
  year's bill with it, minus the year's bill without it. That one subtraction handles
  earlier losses, the rest of the allowance, a refund when a loss follows a gain, and the
  coin limit, where one more euro of gain can make the whole year's gains taxable.
- **The whole person, not one broker.** The tax return adds up all accounts, so the record
  does too. A broker sees only itself, and one abroad withholds nothing, so the tax taken
  during the year can differ. The record prints what the ledger says was taken.
- **Unknown is not zero.** With a cost missing, the tax is "not known", and the most the
  taxable gain can be is shown. A fund without a class stops the command, since guessing
  "equity fund" would understate a bond fund's tax.
- **Assumptions are printed.** What the settings do not say (allowance, church tax, a
  fund's yearly prices, anything before the ledger was opened) is listed under the result.
- **Years are a closed list.** Extending `YEARS` is a deliberate act after checking the law.
- **One first-in-first-out routine**, shared with the ledger, so a what-if and the sale
  later recorded cannot match different shares.
- **Decimals, separate from the backtest's tax code.** `backtest/tax.py` and
  `backtest/monthly.py` simulate with floats. Property tests check that both give the same
  bill for coins and for the general pot.

## What it leaves out

- Credit for foreign tax on dividends: the ledger keeps one tax figure per dividend.
- Staking rewards (§ 22 EStG), options and futures.
- Funds bought before 2018 and shares bought before 2009: refused.
- Physically backed gold certificates that are taxed like coins: give them the class `coin`
  only after checking the certificate's terms.
- The choice to be taxed at a personal rate below 25% (*Günstigerprüfung*).
- Carrying a coin loss back a year (§ 10d EStG).
- Rounding per booking: a broker's figure can differ by cents.
- The real spread. `half_spread` is an assumption until it is measured on real fills.
