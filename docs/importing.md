# Importing holdings from a broker statement

`quantdesk import-tr` reads a Trade Republic depot statement (*Depotauszug*, PDF) and
updates the holdings file that the concentration check reads
([concentration.md](concentration.md)), then reruns that check. It runs on the owner's
own computer and reads a file the owner downloaded. It sends nothing anywhere.

```bash
uv run --extra pdf quantdesk import-tr INBOX_OR_PDF portfolio.json caps.json \
    [--cash 1234.56] [--monthly 350] [--dry-run]
uv run --extra pdf quantdesk import-tr INBOX_OR_PDF --probe
```

Given a folder, it uses the one PDF in it and refuses if there are none or several.

## What it keeps

An allowlist, nothing else: per position the ISIN, the security's name, quantity, price
and market value; the statement date; cash, when given with `--cash`. The account
holder's name, address and depot number are read only to make a list of words the
output must not contain.

## How it merges

The statement does not say whether a line is a company or a fund, or which sector it is
in, so the import updates an existing holdings file instead of replacing it. If the file
does not exist yet, `portfolio.template.json` next to it is the starting point.

| On the statement | In the file | Result |
| --- | --- | --- |
| yes | yes | value, quantity and price updated; kind, sector, name, look-through kept |
| yes, crypto (`XF000…`) | no | added as `kind: other`, sector `Crypto` |
| yes, anything else | no | **import stops**; it prints lines to paste, with kind and sector to fill in |
| no | yes | kept unchanged and listed (another broker, a Trader position, or sold) |

Cash is on a separate account statement, so it comes from `--cash`; without it the
file's cash is kept, and the output says so.

## When it refuses

Nothing is written in any of these cases.

- **Unknown layout.** The parser knows one layout (the German statement, column header
  `NOMINALE WERTPAPIERBEZEICHNUNG KURS PRO STÜCK … KURSWERT IN EUR`). Every position
  block must reach its `ISIN:` line, every ISIN must have a valid check digit, a price in
  EUR times the quantity must match the value up to the price's rounding, and the
  number of positions and the sum of their values must equal the statement's own
  `ANZAHL POSITIONEN … SUMME KURSWERTE` line to the cent.
- **Something looks personal.** Before writing, every text value in the output is
  checked: no word or number from the statement's address block, nothing shaped like
  an IBAN, an e-mail address, a street address, a postcode and town, or a run of six or
  more digits (except inside a valid ISIN). The error names the place in the file and
  the rule, never the text.
- **Not a valid holdings file.** The result must load as a portfolio for the cap check.

`--probe` prints a sketch of the statement with every word turned into `A` or `a` and
every number into `9`, keeping only the layout's own keywords. It shows the shape of a
changed layout without its content, so it can be shared to update the parser.

## Why it is built this way

- **Local, not a service.** A depot statement carries a name, an address and an account
  number. Reading it where it already is avoids a copy anywhere else.
- **An allowlist, then a check anyway.** Building the output only from named fields
  should be enough; the privacy check exists for the case where it is not (a name line
  wrapped into a security name by a layout change).
- **Fail, never guess.** A misread statement would feed wrong numbers into a risk
  check that people act on. The statement's own totals are the strongest test
  available: a dropped, split or misread position changes them.
- **Classification stays with a person.** Company or fund, and which sector, decide how
  the caps count a holding. Guessing them from a name would put the check's answer on a
  guess.
- **Statements never reach git.** PDFs, `inbox/` and `statements/` are ignored, a
  pre-commit hook refuses them, and CI fails on any such path in the history, printing
  only a count.
