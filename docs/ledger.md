# The desk ledger

`quantdesk.desk.ledger` is the desk's one record of positions, cash and trades. Both
agents, the reports and the paper book read it. It records what happened; it does not
size, propose or place orders.

## The file

One text file, one event per line (JSON Lines). Lines are only ever added. Positions,
cash, tax lots and realised gains are not stored: they are worked out by replaying the
events, so they cannot disagree with the history behind them.

| Event | What it records |
| --- | --- |
| `book` | first line: `real` or `paper` |
| `account` | an account at a broker or exchange, with its opening cash |
| `instrument` | what a symbol is: name, kind, sector, ticker to price it with |
| `receive` | shares that arrive without a purchase: an opening position, a transfer in |
| `buy`, `sell` | a fill: shares, amount in EUR, fee, tax withheld |
| `deposit`, `withdrawal` | money in from outside, money out |
| `transfer` | cash between pots or accounts |
| `income` | a dividend or interest, with German tax withheld (`tax`) and tax kept abroad (`foreign_tax`) |
| `charge` | a fee or tax that belongs to no trade (negative for a refund) |
| `split` | a share split |
| `follow` | a company's stage (candidate, active, dropped) and thesis status |
| `void` | cancels an earlier line |

Any event can also carry `ref` (the broker's transaction id) and `note`. One account
cannot hold the same `ref` twice, so importing an export again cannot double-count it. A
voided line's `ref` stays used, so the import cannot bring the line back either.

Every position belongs to a sleeve, and every sleeve pays from one pot of cash:

| Pot | Sleeves |
| --- | --- |
| `pm` | `index`, `etfs`, `companies` |
| `trader` | `crypto`, `options`, `stocks` |
| `reserve` | none: locked |

## Use

Keep the real ledger outside this repository; the commands refuse to write one here.

```bash
quantdesk ledger create desk.jsonl                # or --book paper
quantdesk ledger open desk.jsonl snapshot.json    # an account and what is in it
quantdesk ledger add desk.jsonl buy date=2026-02-03 account=main symbol=ACME \
    shares=2 amount=210.40 fee=1 sleeve=companies
quantdesk ledger add desk.jsonl deposit account=main amount=300
quantdesk ledger fix desk.jsonl 12 amount=211.40  # line 12 had the wrong amount
quantdesk ledger lines desk.jsonl                 # every line with its number
quantdesk ledger show desk.jsonl [--as-of 2026-01-31]
quantdesk ledger reconcile desk.jsonl snapshot.json
```

`quantdesk value desk.jsonl` and `quantdesk caps desk.jsonl caps.json --look-through ...`
read the ledger directly in place of a holdings file, at the latest prices. Both say so
at the top when the ledger is a paper book.

**Every position needs a `ticker`** for `caps`. It stops without a report if one is
missing, because one unpriced position makes every other weight wrong. The commands warn
when a symbol is described without one. A coin, for example (Yahoo names coins like
`BTC-EUR`; check with `quantdesk value` that the price is the right one):

```bash
quantdesk ledger add desk.jsonl instrument symbol=COIN name="Example Coin" \
    kind=other sector=Crypto ticker=COIN-EUR
```

Write amounts with a decimal point: `1500` or `1500.25`. `1.500` means one and a half. Each
command prints the amounts back as it understood them.

A snapshot is what a broker says one account held at the end of a day. `reconcile` needs
only `symbol` and `shares` per position. `open` also needs the sleeve, and for a symbol
the ledger does not know yet, what it is. `cost` and `acquired` are optional.

```json
{
  "account": "main", "as_of": "2026-01-31", "cash": "250.50",
  "positions": [
    {"symbol": "ACME", "name": "Acme", "kind": "company", "sector": "Industrials",
     "ticker": "ACME.DE", "sleeve": "companies",
     "shares": "2.5", "cost": "480.00", "acquired": "2024-02-01"}
  ]
}
```

A position bought in several steps should list its purchases, because the oldest shares
are sold first and each has its own cost:

```json
{"symbol": "ACME", "shares": "20", "sleeve": "companies", "lots": [
  {"shares": "10", "cost": "100", "acquired": "2024-01-10"},
  {"shares": "10", "cost": "200", "acquired": "2025-01-10"}]}
```

Selling 10 of these at 25 gains 150. With only the total cost of 300 the ledger would say
100. It cannot know better, so give an average cost without `acquired`: `show` then calls
gains on it an estimate. Shares without a purchase date count as the oldest.

A snapshot is from the **end** of its day, so that day's trades and deposits are already in
it. The ledger refuses to add them again. Transfers between pots are allowed, to give the
Trader its share of the opening cash, which all starts in the PM's pot:

```bash
quantdesk ledger add desk.jsonl transfer date=2026-01-31 account=main pot=pm \
    to_pot=trader amount=50
```

`reconcile` lists every difference and exits with 1 if there is one. It never adjusts
anything: a difference means a line is missing or wrong, and which one is for a person
to find.

## If the file is damaged

Every command refuses a file whose last line was cut off or whose numbering is broken
(two copies that both grew, a deleted line). Nothing is repaired automatically. Keep the
file in git and commit it after each change. To recover, restore the last good version
(`git restore desk.jsonl`, or an older one with `git restore --source=COMMIT desk.jsonl`),
check it with `ledger show`, and add the missing events again.

## Rules it holds to

- **Nothing invalid is written.** Each change is checked by replaying the whole ledger
  with it. More shares sold than held, cash below zero at the end of a day, a date before
  the account was added, an unknown account or symbol: any of these stops the write.
- **All or nothing.** Several events recorded together are all written or none is.
- **First in, first out, per account.** That is how German custody accounts sell. A
  symbol can therefore belong to only one sleeve within an account: with two owners, one
  sleeve's sale would use up the other's oldest lots.
- **Unknown is not zero.** Shares can be added without their cost, since a statement may
  not give it. Gains that depend on it are then shown as unknown until it is filled in.
- **Exact decimals.** Amounts are decimals, not floats. When a sale takes part of a lot,
  its share of the cost is rounded to the cent and the remainder stays with the rest, so
  the parts always add up to what was paid. A property test checks this.
- **Splits land on the broker's count.** The total after a split is rounded to six
  decimals, as brokers show it. If a broker rounded differently, record the split for that
  `account` with its counts after and before as `new` and `old`.
- **Events count on the day they happened**, not the day they were typed in. A trade
  entered late lands in its right place in the lot order.

## Why it is built this way

- **Events, not balances.** A table of balances shows what is held but not why, and a
  wrong number in it cannot be traced. The cost is replaying the file on every read,
  which is nothing for one person's trades.
- **Corrections are new lines.** Editing a line would hide that the record was ever
  different. A correction names the line it replaces and takes its place in the order,
  so fixing a purchase made on the day of a sale does not move it after that sale.
- **A text file, not a database.** It can be read, diffed and backed up with git, and
  git's history is a second check that lines were only added. Numbered lines mean two
  copies that both grew cannot be merged without the reader noticing. The limit is one
  writer at a time.
- **The paper book is another file, not a flag.** Same rules and same code, but a
  simulated trade cannot end up in the real record through one wrong argument.
- **Separate from the backtest's tax lots.** `backtest/tax.py` uses floats, as a
  simulation of thousands of runs should. This record has to match a broker to the cent,
  allow an unknown cost, and keep accounts apart.
- **EUR amounts as booked.** For a trade in another currency, the ledger keeps the euros
  the broker actually took. Converting later at a reference rate would never reconcile.

## What it does not do yet

- **Tax.** It keeps what the tax record needs (lots, dates, gains, tax withheld). Loss
  pots, the allowance and the advance amount on funds are worked out in [tax.md](tax.md).
- **Moving shares between accounts**, or out. Shares can only arrive (`receive`) or be
  sold.
- **The audit log** of proposals and approvals, which belongs to the approval flow.
