"""`quantdesk tax` and `quantdesk sale`: the tax record and the cost of a sale."""

from __future__ import annotations

import argparse
import sys
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

from quantdesk.desk import ledger, sale
from quantdesk.desk.events import Entry, LedgerError
from quantdesk.desk.ledger import State
from quantdesk.desk.tax import format_year, year_record
from quantdesk.pm import valuation


def _read(args: argparse.Namespace) -> tuple[list[Entry], State, sale.Settings]:
    entries = ledger.read(Path(args.ledger))
    text = Path(args.settings).read_text(encoding="utf-8")
    settings = sale.settings_from_dict(ledger.parse_json(text))
    return entries, ledger.replay(entries), settings


def _live_prices(state: State, symbols: set[str]) -> tuple[dict[str, Decimal], list[str]]:
    """Latest price per share in EUR, from the pinned tickers, and notes on old ones."""
    raw = ledger.holdings(state)
    raw["holdings"] = [h for h in raw["holdings"] if h["symbol"] in symbols]
    prices, fx = valuation.default_sources()
    v = valuation.value_holdings(raw, prices, fx, datetime.now(UTC), require_ticker=True)
    out = {}
    for r in v.rows:
        assert r.price is not None and r.eur_per_unit is not None  # every row gave shares
        out[r.symbol] = Decimal(f"{r.price * r.eur_per_unit:.8f}")
    return out, [n for n in v.notes if "days" in n]


def _positive(text: str) -> Decimal:
    try:
        d = Decimal(text)
    except ArithmeticError:
        d = Decimal("NaN")
    if not d.is_finite() or d <= 0:
        raise argparse.ArgumentTypeError(f"must be a number above 0, not {text!r}")
    return d


def _header(state: State) -> None:
    if state.book == "paper":
        sys.stdout.write("PAPER BOOK: simulated positions, not real holdings.\n\n")


def _tax(args: argparse.Namespace) -> int:
    entries, state, settings = _read(args)
    today = date.today()
    year = today.year if args.year is None else args.year
    record = year_record(entries, settings.profile, year)
    body = format_year(record)
    if year == today.year and state.positions and not args.no_live:
        planner = sale.Planner(entries, settings, today)
        prices, old = _live_prices(state, {s for _, s in state.positions})
        body += "\n" + "".join(f"WARNING: {n}\n" for n in old)
        body += sale.format_holdings(planner, prices)
    else:
        body += sale.format_notes([*record.notes, *record.law_notes], record.profile)
    _header(state)
    sys.stdout.write(body)
    return 0


def _sale(args: argparse.Namespace) -> int:
    entries, state, settings = _read(args)
    held = sale.find_position(state, args.symbol, args.account)
    old: list[str] = []
    price = args.price
    if price is None:
        prices, old = _live_prices(state, {held.symbol})
        price = prices[held.symbol]
    if args.all:
        shares = held.shares
    elif args.shares is not None:
        shares = args.shares
    else:
        shares = sale.shares_for(args.amount, price, held)
    planner = sale.Planner(entries, settings, args.on or date.today())
    plan = planner.plan(held, shares, price)
    _header(state)
    sys.stdout.write("".join(f"WARNING: {n}\n" for n in old))
    sys.stdout.write(sale.format_plan(plan, planner.most_without_tax(held, price)))
    return 0


def _run(args: argparse.Namespace) -> int:
    try:
        rc: int = args.tax_func(args)
    except valuation.PricingError as e:
        sys.stderr.write(f"{args.name}: no price, so no report: {e}\n")
        return 3
    except (LedgerError, ValueError, OSError) as e:
        sys.stderr.write(f"{args.name}: {e}\n")
        return 2
    return rc


def add_parsers(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    def command(name: str, func: object, text: str) -> argparse.ArgumentParser:
        p = sub.add_parser(name, help=text, description=text)
        p.add_argument("ledger", help="the ledger file (.jsonl)")
        p.add_argument("settings", help="tax and cost settings (JSON)")
        p.set_defaults(func=_run, tax_func=func, name=name)
        return p

    p = command("tax", _tax, "the German tax record of a year, and what each holding would cost")
    p.add_argument("--year", type=int, default=None, help="default: this year")
    p.add_argument("--no-live", action="store_true", help="fetch no prices; leave out holdings")
    p = command("sale", _sale, "what a sale would cost in spread, fee and tax (a what-if)")
    p.add_argument("symbol")
    size = p.add_mutually_exclusive_group(required=True)
    size.add_argument("--shares", type=_positive)
    size.add_argument("--amount", type=_positive, help="EUR to sell, at the shown price")
    size.add_argument("--all", action="store_true")
    p.add_argument("--account", default=None, help="needed if held in several accounts")
    p.add_argument("--price", type=_positive, default=None, help="EUR a share; default: latest")
    p.add_argument(
        "--on", type=date.fromisoformat, default=None, help="date of the sale, YYYY-MM-DD"
    )
