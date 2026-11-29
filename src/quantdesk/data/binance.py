"""Download and verify Binance public spot klines from data.binance.vision.

Why this source: free, no API key, hourly bars back to August 2017, published as
monthly zip files with a SHA-256 checksum next to each one. Every file is verified
against its checksum, and the checksums are recorded in a manifest committed to the
repo, so anyone re-running the lab can prove they used byte-identical data.

Data from pairs that were later delisted stays on data.binance.vision, which is what a
survivorship-free universe needs (see `universe.py`).
"""

from __future__ import annotations

import hashlib
import http.client
import io
import json
import time
import urllib.error
import urllib.request
import zipfile
from collections.abc import Iterable
from pathlib import Path
from typing import Literal

import pandas as pd

from quantdesk.data.bars import validate_ohlc

BASE = "https://data.binance.vision/data/spot/monthly/klines"
COLUMNS = [
    "open_time",
    "open",
    "high",
    "low",
    "close",
    "volume",
    "close_time",
    "quote_volume",
    "n_trades",
    "taker_buy_volume",
    "taker_buy_quote_volume",
    "ignore",
]
USER_AGENT = "quantdesk-research/0.1"


def month_range(start: str, end: str) -> list[str]:
    """Inclusive list of 'YYYY-MM' strings."""
    return [p.strftime("%Y-%m") for p in pd.period_range(start, end, freq="M")]


def _get(url: str, retries: int = 4) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                data: bytes = resp.read()
                return data
        except urllib.error.HTTPError as e:
            if e.code == 404:
                raise FileNotFoundError(url) from e
            if attempt == retries - 1:
                raise
        except (OSError, http.client.HTTPException):
            # URLError, read timeouts and connection resets are all OSErrors;
            # IncompleteRead (a body cut off mid-transfer) is an HTTPException
            if attempt == retries - 1:
                raise
        time.sleep(2**attempt)
    raise RuntimeError("unreachable")


def _parse_time(col: pd.Series) -> pd.DatetimeIndex:
    """Binance switched spot timestamps from milliseconds to microseconds in 2025."""
    v = col.astype("int64")
    unit: Literal["us", "ms"] = "us" if int(v.iloc[0]) > 10**14 else "ms"
    return pd.DatetimeIndex(pd.to_datetime(v, unit=unit, utc=True))


def parse_kline_csv(raw: bytes) -> pd.DataFrame:
    text = raw.decode()
    has_header = text.split(",", 1)[0].strip().lower() == "open_time"
    df = pd.read_csv(io.StringIO(text), header=0 if has_header else None, names=COLUMNS)
    idx = _parse_time(df["open_time"])
    out = df[["open", "high", "low", "close", "volume", "quote_volume", "n_trades"]].astype(float)
    out.index = idx
    out.index.name = "open_time"
    return out


def _unzip_single(blob: bytes) -> bytes:
    with zipfile.ZipFile(io.BytesIO(blob)) as zf:
        names = zf.namelist()
        if len(names) != 1:
            raise ValueError(f"expected one file in zip, got {names}")
        return zf.read(names[0])


def fetch_month(symbol: str, interval: str, month: str, cache_dir: Path) -> tuple[Path, str]:
    """Download one monthly file (if not cached), verify its checksum, return (path, sha256)."""
    name = f"{symbol}-{interval}-{month}.zip"
    path = cache_dir / symbol / interval / name
    url = f"{BASE}/{symbol}/{interval}/{name}"
    if not path.exists():
        blob = _get(url)
        expected = _get(url + ".CHECKSUM").decode().split()[0]
        actual = hashlib.sha256(blob).hexdigest()
        if actual != expected:
            raise ValueError(f"checksum mismatch for {name}: {actual} != {expected}")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(blob)
    return path, hashlib.sha256(path.read_bytes()).hexdigest()


def load_symbol(
    symbol: str,
    months: Iterable[str],
    cache_dir: Path,
    interval: str = "1h",
    manifest: dict[str, str] | None = None,
) -> pd.DataFrame:
    """Load (and download if needed) a symbol's bars for the given months.

    Months before the pair was listed are skipped; a missing month after that is an
    error. If `manifest` is given, every file's
    hash is checked against it (or added to it when new).
    """
    frames: list[pd.DataFrame] = []
    for m in months:
        try:
            path, digest = fetch_month(symbol, interval, m, cache_dir)
        except FileNotFoundError:
            if frames:
                # a gap after the first month that exists is missing data, not a
                # listing date: fail loudly rather than return a shorter history
                raise FileNotFoundError(f"{symbol} {m} is missing after earlier months") from None
            continue
        key = path.name
        if manifest is not None:
            if key in manifest and manifest[key] != digest:
                raise ValueError(f"{key} differs from the committed manifest")
            manifest[key] = digest
        frames.append(parse_kline_csv(_unzip_single(path.read_bytes())))
    if not frames:
        raise FileNotFoundError(f"no data for {symbol}")
    df = pd.concat(frames).sort_index()
    df = df[~df.index.duplicated(keep="first")]
    validate_ohlc(df)
    return df


def read_manifest(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    data: dict[str, str] = json.loads(path.read_text())
    return data


def write_manifest(path: Path, manifest: dict[str, str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(dict(sorted(manifest.items())), indent=1) + "\n")
