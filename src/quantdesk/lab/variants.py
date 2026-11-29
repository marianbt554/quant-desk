"""The pre-registered variants for the first crypto test.

This list was written *before* any development-period result was seen, and it is
committed to git so the order is provable. The primary rule is the one that goes to the
holdout; the others exist to show how robust it is and they all count as trials in the
deflated Sharpe ratio. Adding a variant later is allowed, but it is logged, and it makes
the bar for every variant stricter.
"""

from __future__ import annotations

from dataclasses import replace

from quantdesk.strategy.trend import TrendSpec

PRIMARY = TrendSpec(name="trend_ensemble_vt_stop")

VARIANTS: tuple[TrendSpec, ...] = (
    PRIMARY,
    replace(PRIMARY, name="trend_ensemble_vt_nostop", stop_atr_mult=None),
    replace(PRIMARY, name="trend_ensemble_vt_stop_double", take_profit_half_at_double=True),
    replace(PRIMARY, name="trend_ensemble_novt_stop", vol_target=None),
    replace(PRIMARY, name="trend_sma200_vt_stop", lookbacks=(200,)),
    replace(PRIMARY, name="trend_sma50_vt_stop", lookbacks=(50,)),
    replace(PRIMARY, name="tsmom_ensemble_vt_stop", signal="tsmom", lookbacks=(28, 56, 112, 224)),
)
