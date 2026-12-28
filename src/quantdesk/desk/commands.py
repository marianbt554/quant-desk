"""`quantdesk ledger ...`: the ledger's command line. The rules are in `ledger.py`."""

from __future__ import annotations

import argparse
import sys
from datetime import date, datetime
from pathlib import Path

from quantdesk.desk import ledger
from quantdesk.desk.events import (
    BODIES,
    Draft,
    Entry,
    Instrument,
    LedgerError,
    describe,
    draft_from_dict,
    entry_to_dict,
)
from quantdesk.privacy import inside_desk_checkout


def _now() -> datetime:
    """Local time, so a trade made after midnight is not "in the future" in UTC."""
    return datetime.now().astimezone()


def _pairs(items: list[str]) -> dict[str, object]:
    out: dict[str, object] = {}
    for item in items:
        key, sep, value = item.partition("=")
        if not sep or not key or key in out or key in ("type", "id", "recorded_at"):
            raise LedgerError(f"write each field once, as name=value, not {item!r}")
        out[key] = value
    return out


def _guard(path: Path, book: str) -> None:
    if book == "real" and inside_desk_checkout(path):
        raise LedgerError(
            "this is inside the public repository; keep the real ledger in the private one"
        )


def _record(path: Path, drafts: list[Draft]) -> list[Entry]:
    entries = ledger.read(path)
    _guard(path, ledger.replay(entries).book)
    new = ledger.record(path, drafts, _now())
    for e in new[len(entries) :]:
        sys.stdout.write(f"Recorded {describe(e)}\n")
        if isinstance(e.body, Instrument) and e.body.ticker is None:
            sys.stdout.write(
                f"  {e.body.symbol} has no ticker. `value` may not find a price for it and "
                f"`caps` will stop while it is held; add one with `ledger fix FILE {e.id} "
                "ticker=...`.\n"
            )
    return new


def _snapshot(path: str) -> ledger.Snapshot:
    return ledger.snapshot_from_dict(ledger.parse_json(Path(path).read_text(encoding="utf-8")))


def _create(args: argparse.Namespace) -> int:
    path = Path(args.file)
    if path.suffix != ".jsonl":
        raise LedgerError("name the ledger file with .jsonl, so `value` and `caps` know it")
    _guard(path, args.book)
    ledger.create(path, args.book, _now())
    sys.stdout.write(f"Started a {args.book} ledger in {path}\n")
    return 0


def _open(args: argparse.Namespace) -> int:
    path = Path(args.file)
    snap = _snapshot(args.snapshot)
    new = _record(path, ledger.opening(snap, ledger.read(path)))
    unknown = [r.symbol for r in snap.rows if any(lot.get("cost") is None for lot in r.lots)]
    if unknown:
        sys.stdout.write(
            f"Cost unknown for: {', '.join(unknown)}. Gains on these stay unknown until it is "
            "added with `ledger fix`.\n"
        )
    sys.stdout.write("\n" + ledger.format_state(ledger.replay(new)))
    return 0


def _add(args: argparse.Namespace) -> int:
    fields = {"date": _now().date(), **_pairs(args.fields), "type": args.type}
    _record(Path(args.file), [draft_from_dict(fields)])
    return 0


def _fix(args: argparse.Namespace) -> int:
    entries = ledger.read(Path(args.file))
    if not 1 <= args.line <= len(entries):
        raise LedgerError(f"there is no line {args.line}")
    old = entry_to_dict(entries[args.line - 1])
    # An empty value (`fee=`) drops the field, which puts it back to its default.
    changes = {k: v if v != "" else None for k, v in _pairs(args.fields).items()}
    _record(Path(args.file), [draft_from_dict({**old, **changes, "replaces": args.line})])
    return 0


def _show(args: argparse.Namespace) -> int:
    as_of = None if args.as_of is None else date.fromisoformat(args.as_of)
    state = ledger.replay(ledger.read(Path(args.file)), as_of)
    sys.stdout.write(ledger.format_state(state))
    return 0


def _lines(args: argparse.Namespace) -> int:
    sys.stdout.write(ledger.format_lines(ledger.read(Path(args.file))))
    return 0


def _reconcile(args: argparse.Namespace) -> int:
    snap = _snapshot(args.snapshot)
    diffs = ledger.reconcile(ledger.read(Path(args.file)), snap)
    if not diffs:
        sys.stdout.write(f"{snap.account}: ledger and broker agree on {snap.as_of}.\n")
        return 0
    sys.stdout.write(f"{snap.account}: {len(diffs)} difference(s) on {snap.as_of}:\n")
    sys.stdout.write("".join(f"- {d}\n" for d in diffs))
    return 1


def _run(args: argparse.Namespace) -> int:
    try:
        rc: int = args.ledger_func(args)
    except (ValueError, OSError) as e:
        reads_only = args.action in ("show", "lines", "reconcile")
        sys.stderr.write(f"ledger: {e}{'' if reads_only else '. Nothing was written.'}\n")
        return 2
    return rc


def add_parser(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    ld = sub.add_parser("ledger", help="the desk's record of positions, cash and trades")
    ld.set_defaults(func=_run)
    acts = ld.add_subparsers(dest="action", required=True)

    def action(name: str, func: object, text: str) -> argparse.ArgumentParser:
        p = acts.add_parser(name, help=text, description=text)
        p.add_argument("file", help="the ledger file (.jsonl)")
        p.set_defaults(ledger_func=func)
        return p

    p = action("create", _create, "start an empty ledger; never overwrites one")
    p.add_argument("--book", choices=("real", "paper"), default="real")
    p = action("open", _open, "add an account with its opening positions from a snapshot")
    p.add_argument("snapshot", help="JSON: account, as_of, cash, positions")
    p = action("add", _add, "record one event; the date defaults to today")
    p.add_argument("type", choices=[t for t in BODIES if t != "book"])
    p.add_argument("fields", nargs="*", metavar="name=value")
    p = action("fix", _fix, "correct a line by recording a changed copy that replaces it")
    p.add_argument("line", type=int, help="the id of the line to correct")
    p.add_argument("fields", nargs="+", metavar="name=value")
    p = action("show", _show, "print positions, cash and realised gains")
    p.add_argument("--as-of", default=None, help="state at the end of this day, YYYY-MM-DD")
    action("lines", _lines, "list every line with its number, for `fix`")
    p = action("reconcile", _reconcile, "compare one account with a broker snapshot")
    p.add_argument("snapshot", help="JSON: account, as_of, cash, positions")
