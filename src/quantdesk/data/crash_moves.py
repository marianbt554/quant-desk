"""How far each US sector fell in four crashes, worked out from public daily data.

`quantdesk stress-data` runs this and writes `pm/crash_moves.json`, which the stress
test reads. The figures are committed, so a stress test needs no network and a change in
them shows up in a diff.

| Figure | Source |
| --- | --- |
| Sectors | Kenneth French data library, 49 industries, daily, dividends included |
| Whole market | the same library's daily factors, `Mkt-RF + RF` |
| Crypto | Bitcoin, from the Binance series committed with the Donchian study |
| Dollar | the ECB's euro reference rates on the two days |

The dates are the S&P 500's closing high and low of each crash, not each sector's own.

GICS sectors are not free as daily history back to 2000, so the 49 industries are
grouped into them (`SECTOR_INDUSTRIES`). The groups are close, not identical: the
industries follow SIC codes, which put a search engine under software, a supermarket
under retail and a property trust under financial trading. `docs/stress.md` compares the
result with published S&P sector figures.

Each sector is bought at its industries' market values on the first day and held, so its
fall is that of an index fund, not of a mix rebalanced every day.
"""

from __future__ import annotations

import csv
import io
import math
import zipfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from quantdesk.data.monthly import FRENCH, _get

INDUSTRY_DAILY = "49_Industry_Portfolios_daily_CSV.zip"
INDUSTRY_MONTHLY = "49_Industry_Portfolios_CSV.zip"  # firm counts and sizes
FACTORS_DAILY = "F-F_Research_Data_Factors_daily_CSV.zip"
BTC_SERIES = Path("research/crypto_donchian/run/equity_dev.csv")

SECTOR_INDUSTRIES: dict[str, tuple[str, ...]] = {
    "Communication Services": ("Telcm", "Books", "Fun"),
    "Consumer Discretionary": ("Autos", "Rtail", "Meals", "Clths", "Toys", "Txtls", "Cnstr"),
    "Consumer Staples": ("Agric", "Food", "Soda", "Beer", "Smoke", "Hshld"),
    "Energy": ("Oil", "Coal"),
    "Financials": ("Banks", "Insur", "Fin"),
    "Health Care": ("Hlth", "MedEq", "Drugs"),
    "Industrials": (
        *("BldMt", "FabPr", "Mach", "ElcEq", "Aero", "Ships", "Guns", "Trans"),
        *("BusSv", "PerSv", "Whlsl", "Other"),
    ),
    "Information Technology": ("Hardw", "Softw", "Chips", "LabEq"),
    "Materials": ("Chems", "Rubbr", "Steel", "Gold", "Mines", "Paper", "Boxes"),
    "Real Estate": ("RlEst",),
    "Utilities": ("Util",),
}


@dataclass(frozen=True)
class Crash:
    id: str
    name: str
    start: date  # last close before the fall
    end: date  # close at the bottom
    usd_per_eur: tuple[float, float]  # ECB reference rate on those two days


CRASHES: tuple[Crash, ...] = (
    Crash("2000", "Dot-com crash", date(2000, 3, 24), date(2002, 10, 9), (0.9715, 0.9814)),
    Crash("2008", "Financial crisis", date(2007, 10, 9), date(2009, 3, 9), (1.4037, 1.2565)),
    Crash("2020", "Covid crash", date(2020, 2, 19), date(2020, 3, 23), (1.0800, 1.0783)),
    Crash("2022", "Rate shock", date(2022, 1, 3), date(2022, 10, 12), (1.1355, 0.9706)),
)

Table = dict[str, dict[str, float]]  # date as in the file -> column -> value


def read_table(text: str, title: str | None, digits: int) -> Table:
    """One table of a French file: the header after `title` (or the first line starting
    with a comma), then rows whose date has `digits` digits. Missing values are NaN."""
    lines = text.splitlines()
    begin = 0
    if title is not None:
        found = [i for i, ln in enumerate(lines) if title in ln]
        if len(found) != 1:
            raise ValueError(f"expected one table titled {title!r}, found {len(found)}")
        begin = found[0]
    head = next((i for i in range(begin, len(lines)) if lines[i].strip().startswith(",")), None)
    if head is None:
        raise ValueError("no table header in the French file")
    columns = [c.strip() for c in lines[head].split(",")[1:]]
    out: Table = {}
    for ln in lines[head + 1 :]:
        day, *cells = [c.strip() for c in ln.split(",")]
        if len(day) != digits or not day.isdigit():
            break
        if len(cells) != len(columns):
            raise ValueError(f"row {day} has {len(cells)} values, not {len(columns)}")
        values = [float(c) for c in cells]
        out[day] = {c: math.nan if v <= -99.99 else v for c, v in zip(columns, values, strict=True)}
    if not out:
        raise ValueError("the French table has no rows")
    return out


def _growth(daily: Table, columns: list[str], after: str, to: str) -> dict[str, float]:
    """Growth of 1 in each column over the days after `after`, up to and including `to`."""
    out = dict.fromkeys(columns, 1.0)
    for day, row in daily.items():
        if after < day <= to:
            for c in columns:
                out[c] *= 1.0 + row[c] / 100.0
    if any(not math.isfinite(v) for v in out.values()):
        raise ValueError(f"missing daily returns between {after} and {to}")
    return out


def sector_moves(crash: Crash, daily: Table, firms: Table, size: Table) -> dict[str, float]:
    """Each sector's total return from the crash's first day to its last."""
    start, end = f"{crash.start:%Y%m%d}", f"{crash.end:%Y%m%d}"
    if start not in daily or end not in daily:
        raise ValueError(f"{crash.name}: {start} or {end} is not a trading day in the data")
    industries = [i for group in SECTOR_INDUSTRIES.values() for i in group]
    month = start[:6]
    # Market values are given per month: carry them from its start to the first day.
    drift = _growth(daily, industries, f"{month}00", start)
    cap = {i: firms[month][i] * size[month][i] * drift[i] for i in industries}
    growth = _growth(daily, industries, start, end)
    return {
        sector: sum(cap[i] * growth[i] for i in group) / sum(cap[i] for i in group) - 1.0
        for sector, group in SECTOR_INDUSTRIES.items()
    }


def market_move(crash: Crash, factors: Table) -> float:
    total = {d: {"m": r["Mkt-RF"] + r["RF"]} for d, r in factors.items()}
    return _growth(total, ["m"], f"{crash.start:%Y%m%d}", f"{crash.end:%Y%m%d}")["m"] - 1.0


def btc_move(crash: Crash, path: Path) -> float | None:
    """Bitcoin's move, or None when the committed series does not cover the crash."""
    with path.open(encoding="utf-8") as f:
        level = {r[""][:10]: float(r["buy_and_hold_btc"]) for r in csv.DictReader(f)}
    a, b = level.get(crash.start.isoformat()), level.get(crash.end.isoformat())
    return None if a is None or b is None else b / a - 1.0


def _text(blob: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        return z.read(z.namelist()[0]).decode("latin-1")


def build(root: Path, fetch: Callable[[str], bytes] = _get) -> dict[str, Any]:
    """The content of `crash_moves.json`, computed from the sources."""
    daily = read_table(
        _text(fetch(f"{FRENCH}/{INDUSTRY_DAILY}")), "Average Value Weighted Returns -- Daily", 8
    )
    monthly = _text(fetch(f"{FRENCH}/{INDUSTRY_MONTHLY}"))
    firms = read_table(monthly, "Number of Firms in Portfolios", 6)
    size = read_table(monthly, "Average Firm Size", 6)
    factors = read_table(_text(fetch(f"{FRENCH}/{FACTORS_DAILY}")), None, 8)
    out: dict[str, Any] = {}
    for crash in CRASHES:
        moves: Mapping[str, float] = sector_moves(crash, daily, firms, size)
        sectors = {k: round(v, 3) for k, v in moves.items()}
        btc = btc_move(crash, root / BTC_SERIES)
        if btc is not None:
            sectors["Crypto"] = round(btc, 3)
        out[crash.id] = {
            "name": crash.name,
            "start": crash.start.isoformat(),
            "end": crash.end.isoformat(),
            "market": round(market_move(crash, factors), 3),
            "sectors": sectors,
            "usd_per_eur": list(crash.usd_per_eur),
        }
    return out
