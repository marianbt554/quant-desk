"""Hourly BTC/USD bars from Bitstamp's public API, for history before Binance (2017-08).

Why this source: Bitstamp is one of the oldest exchanges still trading, its public OHLC
endpoint needs no key, and it serves hourly bars back to 2011. It answers from GitHub's
runners, where the studies run.

What it lacks, and how that is handled:

- **No published checksums.** The SHA-256 of the parsed series (`series_hash`) is
  recorded in the study's manifest the first time it is used, and a later run on
  different data fails unless the revision is accepted and reported.
- **Hours without trades** come back as flat bars (open = high = low = close, zero
  volume) at the last price. They are kept, since that is the price a trader would
  have seen, and counted in `BitstampQuality`.
- Prices are in US dollars, where the Binance data is in USDT.
- **No outside check.** A bad tick would become a fill price, so `fetch_hourly` refuses
  any hour that moves more than `MAX_HOURLY_MOVE` from the previous close, and
  `compare_daily_closes` measures how far the series sits from another source (Binance
  BTCUSDT overlaps it from 2017-08-17). Exchange halts (for example after Bitstamp's
  January 2015 hack) show up only as runs of flat bars, so flat hours are counted per year.
"""

from __future__ import annotations

import hashlib
import json
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field

import pandas as pd

from quantdesk.data.bars import OHLC, validate_ohlc

BASE = "https://www.bitstamp.net/api/v2/ohlc"
STEP_SECONDS = 3600
PAGE = 1000  # the endpoint's maximum number of bars per request
USER_AGENT = "quantdesk-research/0.1"
MAX_HOURLY_MOVE = 0.5  # a 50% move in one hour is treated as a bad tick

Fetch = Callable[[str], bytes]


def _get(url: str, retries: int = 4) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                data: bytes = resp.read()
                return data
        except (urllib.error.URLError, TimeoutError):
            if attempt == retries - 1:
                raise
            time.sleep(2.0 * (attempt + 1))
    raise RuntimeError("unreachable")


def page_url(pair: str, start: int) -> str:
    return f"{BASE}/{pair}/?step={STEP_SECONDS}&limit={PAGE}&start={start}"


def parse_page(raw: bytes) -> pd.DataFrame:
    """One API response as hourly bars indexed by their UTC open time."""
    payload = json.loads(raw)
    rows = payload.get("data", {}).get("ohlc")
    if rows is None:
        raise ValueError(f"unexpected Bitstamp response: {str(payload)[:200]}")
    if not rows:
        return pd.DataFrame(columns=[*OHLC, "volume"], dtype=float)
    df = pd.DataFrame(rows)
    df.index = pd.to_datetime(df["timestamp"].astype("int64"), unit="s", utc=True)
    df.index.name = "open_time"
    out = df[[*OHLC, "volume"]].astype(float)
    return out


def fetch_hourly(
    pair: str, first: pd.Timestamp, last_day: pd.Timestamp, fetch: Fetch = _get
) -> pd.DataFrame:
    """Hourly bars from `first` up to the end of `last_day` (UTC), nothing later.

    Pages through the API 1,000 bars at a time. Fails if a page makes no progress,
    if any bar is inconsistent, or if the series does not reach `last_day`.
    """
    start = int(first.timestamp())
    cutoff = last_day.normalize() + pd.Timedelta(days=1)
    stop = int(cutoff.timestamp())
    frames: list[pd.DataFrame] = []
    while start < stop:
        page = parse_page(fetch(page_url(pair, start)))
        if page.empty:
            break
        last = int(page.index[-1].timestamp())
        if last < start:
            raise ValueError(f"Bitstamp returned bars before the requested start {start}")
        frames.append(page)
        start = last + STEP_SECONDS
    if not frames:
        raise ValueError(f"Bitstamp returned no {pair} bars from {first:%Y-%m-%d}")
    df = pd.concat(frames).sort_index()
    df = df.loc[~df.index.duplicated(keep="first")]
    df = df.loc[(df.index >= first) & (df.index < cutoff)]
    if df.empty or df.index[0] > first + pd.Timedelta(days=1):
        raise ValueError(f"{pair} data starts after {first:%Y-%m-%d}")
    if df.index[-1] < cutoff - pd.Timedelta(hours=1):
        raise ValueError(
            f"{pair} data ends {df.index[-1]:%Y-%m-%d %H:%M}, before {last_day:%Y-%m-%d}"
        )
    if (df[OHLC] <= 0).to_numpy().any():
        raise ValueError(f"{pair} has non-positive prices")
    validate_ohlc(df)
    check_spikes(df)
    return df


def check_spikes(df: pd.DataFrame, limit: float = MAX_HOURLY_MOVE) -> None:
    """Refuse hours whose open, high, low or close is more than `limit` away from the
    previous hour's close."""
    prev = df["close"].shift(1)
    move = (df[OHLC].div(prev, axis=0) - 1.0).abs().max(axis=1).iloc[1:]
    bad = move[move > limit]
    if not bad.empty:
        raise ValueError(
            f"{len(bad)} hours move more than {limit:.0%} from the previous close, "
            f"first at {bad.index[0]:%Y-%m-%d %H:%M}"
        )


def compare_daily_closes(a: pd.DataFrame, b: pd.DataFrame) -> str:
    """How far two hourly series' daily (UTC) closes are apart on the days both cover."""
    ca = a["close"].resample("1D").last()
    cb = b["close"].resample("1D").last()
    both = pd.concat([ca, cb], axis=1, join="inner").dropna()
    if both.empty:
        return "no overlapping days"
    diff = (both.iloc[:, 0] / both.iloc[:, 1] - 1.0).abs()
    return (
        f"{len(diff)} common days: daily closes differ by {diff.median():.2%} at the median, "
        f"{diff.max():.2%} at most, more than 2% on {int((diff > 0.02).sum())} days"
    )


def series_hash(df: pd.DataFrame) -> str:
    """Fingerprint of an hourly OHLC series: times and prices to 8 decimal places."""
    h = hashlib.sha256()
    for t, o, hi, lo, c in df[OHLC].itertuples(name=None):
        h.update(f"{int(t.timestamp())},{o:.8f},{hi:.8f},{lo:.8f},{c:.8f}\n".encode())
    return h.hexdigest()[:16]


@dataclass(frozen=True)
class BitstampQuality:
    n_bars: int
    missing_hours: int
    flat_zero_volume_bars: int
    flat_share_by_year: dict[int, float] = field(default_factory=dict)

    def summary(self) -> str:
        share = self.flat_zero_volume_bars / self.n_bars if self.n_bars else 0.0
        by_year = ", ".join(f"{y} {v:.1%}" for y, v in sorted(self.flat_share_by_year.items()))
        return (
            f"{self.n_bars} bars; {self.missing_hours} missing hours; "
            f"{self.flat_zero_volume_bars} hours without trades ({share:.1%}), kept as flat bars"
            + (f" (by year: {by_year})" if by_year else "")
        )


def quality(df: pd.DataFrame) -> BitstampQuality:
    idx = pd.DatetimeIndex(df.index)
    expected = pd.date_range(idx[0], idx[-1], freq="1h")
    flat = (df["volume"] == 0) & (df["high"] == df["low"])
    by_year = flat.groupby(idx.year).mean()
    return BitstampQuality(
        len(df),
        len(expected.difference(idx)),
        int(flat.sum()),
        dict(zip(by_year.index.astype(int).tolist(), by_year.astype(float).tolist(), strict=True)),
    )
