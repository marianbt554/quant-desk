"""Monthly total-return series for the ETF trend study, from free public sources.

Why these sources: free, no API key, long history, and they answer from a GitHub
runner, where the studies run. Each stands in for an ETF a German investor can buy:

| Series | Source | Stands in for |
| --- | --- | --- |
| `us_equity` | French data library, US market (CRSP, total return) | S&P 500 ETF |
| `europe_equity` | French library, Europe market (total return, USD) | MSCI Europe ETF |
| `world_equity` | French library, Developed markets (total return, USD) | MSCI World ETF |
| `gold` | COMEX gold front-month future, month-end close (Yahoo) | physical gold ETC |
| `cash` | French library, one-month US Treasury bill | money-market fund |

The French market return is `Mkt-RF + RF`. All series are in US dollars; the currency
risk a euro investor would also carry is left out (see the study write-up).

The gold future is the closest free month-end gold series that answers from GitHub's
runners (the LBMA, FRED and Bundesbank endpoints were checked and did not). A rolled
front-month price tracks spot gold, because the jump at each roll gives back the carry
the contract loses while it is held; a physical ETC tracks spot minus its fee.

Data vendors revise history now and then. `series_hash` fingerprints each series as
used, and `verify` compares it with the committed manifest, so a silent revision
cannot change a result without the check failing.
"""

from __future__ import annotations

import hashlib
import io
import json
import time
import urllib.error
import urllib.request
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

USER_AGENT = "quantdesk-research/0.1"
FRENCH = "https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp"
YAHOO = "https://query1.finance.yahoo.com/v8/finance/chart"

FRENCH_FILES = {
    "us": "F-F_Research_Data_Factors_CSV.zip",
    "europe": "Europe_3_Factors_CSV.zip",
    "developed": "Developed_3_Factors_CSV.zip",
}
ASSET_CLASS = {
    "us_equity": "equity",
    "europe_equity": "equity",
    "world_equity": "equity",
    "gold": "commodity",
}


# No month of these four series has moved this much; a bigger move is a data error.
MAX_ABS_MONTHLY_RETURN = 0.40
# The US market rose about 38% in one month of 1933 and fell about 29% in 1932, so the
# check for the long history is wider.
MAX_EQUITY_MONTHLY_RETURN = 0.60


class DataRevisionError(RuntimeError):
    """A series differs from the one recorded in the manifest."""


def _get(url: str, retries: int = 4) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                data: bytes = resp.read()
                return data
        except (urllib.error.URLError, TimeoutError) as e:
            if isinstance(e, urllib.error.HTTPError) and e.code == 404:
                raise
            if attempt == retries - 1:
                raise
            time.sleep(2 * 2**attempt)
    raise RuntimeError("unreachable")


def month_end(ts: pd.Timestamp | str) -> pd.Timestamp:
    """The calendar month-end of `ts`, at midnight UTC."""
    p = pd.Timestamp(ts).tz_localize(None).to_period("M")
    return pd.Timestamp(p.end_time.date(), tz="UTC")


def parse_french_monthly(text: str) -> pd.DataFrame:
    """The monthly table of a French factor CSV, as fractions, indexed by month-end.

    The files hold a monthly table, then an annual one, each under a header line that
    starts with a comma. Only rows dated YYYYMM in the first table are read.
    """
    lines = text.splitlines()
    try:
        start = next(i for i, ln in enumerate(lines) if ln.strip().startswith(","))
    except StopIteration:
        raise ValueError("no table header found in the French file") from None
    header = [h.strip() for h in lines[start].split(",")[1:]]
    rows: list[tuple[pd.Timestamp, list[float]]] = []
    for ln in lines[start + 1 :]:
        parts = [p.strip() for p in ln.split(",")]
        if not parts[0]:
            if rows:
                break  # blank line after the monthly table
            continue
        if len(parts[0]) != 6 or not parts[0].isdigit():
            break  # the annual table, or the copyright line
        vals = [float(x) for x in parts[1 : 1 + len(header)]]
        rows.append((month_end(f"{parts[0][:4]}-{parts[0][4:]}-01"), vals))
    if not rows:
        raise ValueError("the French file has no monthly rows")
    df = pd.DataFrame(
        [v for _, v in rows], index=pd.DatetimeIndex([d for d, _ in rows]), columns=header
    )
    if (df <= -99.99).to_numpy().any():
        raise ValueError("the French file marks missing months (-99.99)")
    out: pd.DataFrame = df / 100.0
    if not out.index.is_monotonic_increasing or out.index.has_duplicates:
        raise ValueError("French months are not strictly increasing")
    return out


def french_market(raw_zip: bytes) -> pd.DataFrame:
    """Market total return (`Mkt-RF + RF`) and the T-bill (`RF`) from one zip."""
    with zipfile.ZipFile(io.BytesIO(raw_zip)) as z:
        names = [n for n in z.namelist() if n.lower().endswith(".csv")]
        if len(names) != 1:
            raise ValueError(f"expected one CSV in the French zip, found {names}")
        text = z.read(names[0]).decode("latin-1")
    t = parse_french_monthly(text)
    return pd.DataFrame({"market": t["Mkt-RF"] + t["RF"], "rf": t["RF"]})


def parse_yahoo_daily_close(raw_json: bytes) -> pd.Series:
    """Daily closes from a Yahoo chart response, indexed by exchange-local date."""
    payload = json.loads(raw_json)
    chart = payload["chart"]
    if chart.get("error"):
        raise ValueError(f"Yahoo returned an error: {chart['error']}")
    res = chart["result"][0]
    offset = int(res["meta"].get("gmtoffset", 0))
    ts = pd.to_datetime(np.asarray(res["timestamp"], dtype=np.int64) + offset, unit="s")
    close = pd.Series(res["indicators"]["quote"][0]["close"], index=ts.normalize(), dtype=float)
    close = close.dropna()
    close = close[~close.index.duplicated(keep="last")].sort_index()
    if (close <= 0).any():
        raise ValueError("non-positive closes in the Yahoo series")
    return close


def month_end_returns(daily_close: pd.Series) -> pd.Series:
    """Simple returns between the last closes of consecutive calendar months.

    The first (possibly partial) month only supplies the starting level, and so does a
    last month that is not over yet: callers truncate to a finished month first.
    """
    idx = pd.DatetimeIndex(daily_close.index)
    last = daily_close.groupby(idx.to_period("M")).last()
    r = last.pct_change().dropna()
    r.index = pd.DatetimeIndex([month_end(p.to_timestamp()) for p in r.index])
    return r


def series_hash(s: pd.Series) -> str:
    """Fingerprint of a monthly series: its dates and values to 10 decimal places."""
    blob = "\n".join(f"{d:%Y-%m},{v:.10f}" for d, v in s.items())
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


@dataclass(frozen=True)
class MonthlyData:
    returns: pd.DataFrame  # one column per asset, simple monthly total returns
    cash: pd.Series  # monthly T-bill return
    sources: dict[str, str]  # series -> where it came from

    def truncated(self, end: pd.Timestamp) -> MonthlyData:
        return MonthlyData(
            self.returns.loc[self.returns.index <= end],
            self.cash.loc[self.cash.index <= end],
            self.sources,
        )

    def hashes(self) -> dict[str, str]:
        out = {c: series_hash(self.returns[c].dropna()) for c in self.returns.columns}
        out["cash"] = series_hash(self.cash)
        return out


Fetch = Callable[[str], bytes]


def load(end: pd.Timestamp, first: str = "1990-07", fetch: Fetch = _get) -> MonthlyData:
    """Download every series and cut it at the month-end `end`, before anything else
    looks at it. Yahoo is also asked for nothing after `end`."""
    end = month_end(end)
    cut = end + pd.Timedelta(days=1)
    us = french_market(fetch(f"{FRENCH}/{FRENCH_FILES['us']}"))
    eu = french_market(fetch(f"{FRENCH}/{FRENCH_FILES['europe']}"))
    dev = french_market(fetch(f"{FRENCH}/{FRENCH_FILES['developed']}"))
    p1 = int(pd.Timestamp(f"{first}-01", tz="UTC").timestamp())
    p2 = int(cut.timestamp())
    gold_daily = parse_yahoo_daily_close(
        fetch(f"{YAHOO}/GC%3DF?period1={p1}&period2={p2}&interval=1d")
    )
    gold_daily = gold_daily.loc[gold_daily.index < cut.tz_localize(None)]
    gold = month_end_returns(gold_daily)
    rets = pd.DataFrame(
        {
            "us_equity": us["market"],
            "europe_equity": eu["market"],
            "world_equity": dev["market"],
            "gold": gold,
        }
    )
    rets = rets.loc[(rets.index >= month_end(f"{first}-01")) & (rets.index <= end)]
    cash = us["rf"].loc[rets.index.min() : end]
    wild = rets.abs() > MAX_ABS_MONTHLY_RETURN
    if wild.to_numpy().any():
        bad = [f"{c} {d:%Y-%m}" for d, row in wild.iterrows() for c, v in row.items() if v]
        raise ValueError(f"implausible monthly returns, check the source: {', '.join(bad)}")
    lasts = {c: pd.Timestamp(rets[c].dropna().index.max()) for c in rets.columns}
    lasts["cash"] = pd.Timestamp(cash.index.max())
    short = {c: t for c, t in lasts.items() if t < end}
    if short:
        raise ValueError(
            f"sources end before {end:%Y-%m}: "
            + ", ".join(f"{c} ends {t:%Y-%m}" for c, t in short.items())
        )
    sources = {
        "us_equity": f"{FRENCH}/{FRENCH_FILES['us']} (Mkt-RF + RF)",
        "europe_equity": f"{FRENCH}/{FRENCH_FILES['europe']} (Mkt-RF + RF)",
        "world_equity": f"{FRENCH}/{FRENCH_FILES['developed']} (Mkt-RF + RF)",
        "gold": f"{YAHOO}/GC=F (daily close, last of each month; first return "
        f"{gold.index[0]:%Y-%m})",
        "cash": f"{FRENCH}/{FRENCH_FILES['us']} (RF)",
    }
    return MonthlyData(rets, cash, sources)


def load_equity_market(
    end: pd.Timestamp, market: str, first: str, fetch: Fetch = _get
) -> MonthlyData:
    """One French market total return (`us` or `developed`) and the US T-bill, from the
    month `first` to the month-end `end`, cut before anything else looks at it. Used by
    the crash-brake study, which needs history back to 1926."""
    end = month_end(end)
    if market not in ("us", "developed"):
        raise ValueError(f"unknown market {market!r}")
    us = french_market(fetch(f"{FRENCH}/{FRENCH_FILES['us']}"))
    mk = us if market == "us" else french_market(fetch(f"{FRENCH}/{FRENCH_FILES[market]}"))
    lo = month_end(f"{first}-01")
    rets = pd.DataFrame({"equity": mk["market"]}).loc[lambda d: (d.index >= lo) & (d.index <= end)]
    if rets.empty or rets.index[0] != lo:
        raise ValueError(f"the {market} market series does not start at {first}")
    cash = us["rf"].loc[lo:end]
    wild = rets["equity"].abs() > MAX_EQUITY_MONTHLY_RETURN
    if wild.any():
        bad = ", ".join(f"{d:%Y-%m}" for d in rets.index[wild.to_numpy()])
        raise ValueError(f"implausible monthly returns, check the source: {bad}")
    for name, last in (("equity", rets.index.max()), ("cash", cash.index.max())):
        if last < end:
            raise ValueError(f"{name} ends {last:%Y-%m}, before {end:%Y-%m}")
    if not rets.index.equals(cash.index):
        raise ValueError("market and T-bill months differ")
    src = f"{FRENCH}/{FRENCH_FILES[market]} (Mkt-RF + RF)"
    return MonthlyData(rets, cash, {"equity": src, "cash": f"{FRENCH}/{FRENCH_FILES['us']} (RF)"})


def verify(
    data: MonthlyData, manifest_path: Path, period: str, accept_revision: bool = False
) -> dict[str, str]:
    """Compare each series' hash with the manifest entry for `period`, or record it.

    A mismatch raises `DataRevisionError` unless `accept_revision`, in which case the
    new hashes replace the old and the caller must say so in its report.
    """
    manifest: dict[str, dict[str, str]] = (
        json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
    )
    now = data.hashes()
    before = manifest.get(period)
    if before is not None and before != now and not accept_revision:
        changed = sorted(k for k in now if before.get(k) != now[k])
        raise DataRevisionError(
            f"{', '.join(changed)} changed since the {period} hashes were recorded: the "
            "source has revised its history. Re-run with --accept-revision to use the new "
            "data, and report it."
        )
    manifest[period] = now
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    return now
