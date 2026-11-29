"""Point-in-time universes, to keep survivorship bias out of backtests.

Survivorship bias: if you backtest on "the coins that exist today", every coin that
went to zero (LUNA, FTT, hundreds of small caps) is silently missing, so the past looks
better than it was. The fix is to define the universe *as it was known on each date*,
including coins that were later delisted, and to choose it by a rule that could have
been applied at the time.

For the first test (BTC and ETH) the universe is fixed ex ante: they were the two
largest cryptocurrencies by market value when the data begins in August 2017, so the
choice uses no hindsight. A multi-coin rotation needs the full membership history below.
"""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd


@dataclass(frozen=True)
class Listing:
    symbol: str
    listed: pd.Timestamp
    delisted: pd.Timestamp | None = None  # None = still trading
    note: str = ""

    def active_on(self, ts: pd.Timestamp) -> bool:
        return bool(self.listed <= ts and (self.delisted is None or ts < self.delisted))


# Pairs used in this repo plus examples of dead coins that a rotation backtest must keep.
# Dates are approximate Binance USDT-pair listing/delisting dates; a rotation study must
# derive them from the data itself (`listing_from_data`) rather than trust this table.
KNOWN_LISTINGS: tuple[Listing, ...] = (
    Listing("BTCUSDT", pd.Timestamp("2017-08-17", tz="UTC")),
    Listing("ETHUSDT", pd.Timestamp("2017-08-17", tz="UTC")),
    Listing(
        "LUNAUSDT",
        pd.Timestamp("2020-08-21", tz="UTC"),
        pd.Timestamp("2022-05-13", tz="UTC"),
        "collapsed May 2022",
    ),
    Listing(
        "FTTUSDT",
        pd.Timestamp("2019-07-31", tz="UTC"),
        pd.Timestamp("2022-11-15", tz="UTC"),
        "FTX exchange token, collapsed Nov 2022",
    ),
)


class Universe:
    def __init__(self, listings: tuple[Listing, ...] = KNOWN_LISTINGS) -> None:
        self._by_symbol = {x.symbol: x for x in listings}

    def members(self, ts: pd.Timestamp) -> list[str]:
        return sorted(s for s, x in self._by_symbol.items() if x.active_on(ts))

    def assert_point_in_time(self, symbols: tuple[str, ...], as_of: pd.Timestamp) -> None:
        """Fail if a backtest starting at `as_of` uses a symbol not yet listed then."""
        for s in symbols:
            if s not in self._by_symbol:
                raise KeyError(f"{s} has no listing record")
            if not self._by_symbol[s].active_on(as_of):
                raise ValueError(f"{s} was not trading on {as_of:%Y-%m-%d}: lookahead in universe")


def listing_from_data(symbol: str, bars: pd.DataFrame, now: pd.Timestamp) -> Listing:
    """Derive listing dates from the bars themselves. A series that stops more than
    30 days before `now` is treated as delisted on the day after its last bar."""
    first, last = bars.index[0], bars.index[-1]
    delisted = last + pd.Timedelta(days=1) if now - last > pd.Timedelta(days=30) else None
    return Listing(symbol, first.normalize(), None if delisted is None else delisted.normalize())
