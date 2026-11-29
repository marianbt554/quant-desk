from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest
from hypothesis import given
from hypothesis import strategies as st

from quantdesk.risk.drawdown import drawdown_series, max_drawdown, worst_drawdown
from quantdesk.risk.kelly import (
    fractional_kelly,
    kelly_binary,
    kelly_continuous,
    kelly_from_returns,
)
from quantdesk.risk.sizing import passes_minimum_size, risk_per_trade_cap
from quantdesk.risk.tail import (
    historical_cvar,
    historical_var,
    normal_cvar,
    student_t_cvar,
)
from quantdesk.risk.volatility import (
    average_true_range,
    ewma_vol,
    log_returns,
    rolling_vol,
    vol_target_weight,
)

# ---------- volatility ----------


def test_rolling_vol_recovers_known_sigma() -> None:
    rng = np.random.default_rng(0)
    r = pd.Series(rng.normal(0, 0.02, 20_000))
    v = rolling_vol(r, 20_000, periods_per_year=365).iloc[-1]
    assert v == pytest.approx(0.02 * math.sqrt(365), rel=0.02)


def test_rolling_vol_is_causal() -> None:
    rng = np.random.default_rng(1)
    r = pd.Series(rng.normal(0, 0.02, 500))
    full = rolling_vol(r, 60)
    trunc = rolling_vol(r.iloc[:300], 60)
    pd.testing.assert_series_equal(full.iloc[:300], trunc)


def test_ewma_vol_positive_and_finite() -> None:
    rng = np.random.default_rng(2)
    r = pd.Series(rng.normal(0, 0.01, 300))
    v = ewma_vol(r, halflife=20).dropna()
    assert (v > 0).all() and np.isfinite(v).all()


def test_log_returns_reject_non_positive_prices() -> None:
    with pytest.raises(ValueError):
        log_returns(pd.Series([1.0, 0.0, 2.0]))


@pytest.mark.parametrize(
    ("forecast", "target", "expected"),
    [(0.80, 0.20, 0.25), (0.10, 0.20, 1.0), (float("nan"), 0.2, 0.0), (0.0, 0.2, 0.0)],
)
def test_vol_target_weight(forecast: float, target: float, expected: float) -> None:
    assert vol_target_weight(forecast, target) == pytest.approx(expected)


@given(st.floats(0.01, 5.0), st.floats(0.0, 1.0))
def test_vol_target_weight_never_levers(forecast: float, target: float) -> None:
    w = vol_target_weight(forecast, target, max_weight=1.0)
    assert 0.0 <= w <= 1.0


def test_atr_constant_range() -> None:
    idx = pd.RangeIndex(30)
    close = pd.Series(100.0, index=idx)
    atr = average_true_range(close + 1, close - 1, close, 14)
    assert atr.iloc[-1] == pytest.approx(2.0)
    assert atr.iloc[:13].isna().all()


# ---------- Kelly ----------


def test_kelly_binary_textbook() -> None:
    # 60% win at even money: f* = 0.6 - 0.4 = 0.2
    assert kelly_binary(0.6, 1.0) == pytest.approx(0.2)
    assert kelly_binary(0.5, 1.0) == pytest.approx(0.0)


def test_kelly_continuous() -> None:
    assert kelly_continuous(0.05, 0.04) == pytest.approx(1.25)


def test_fractional_kelly_clamps_negative_and_caps() -> None:
    assert fractional_kelly(-0.5, 0.5) == 0.0
    assert fractional_kelly(10.0, 0.5, max_weight=1.0) == 1.0
    assert fractional_kelly(0.8, 0.25) == pytest.approx(0.2)


def test_fractional_kelly_rejects_bad_fraction() -> None:
    with pytest.raises(ValueError):
        fractional_kelly(1.0, 1.5)


def test_kelly_from_returns_says_bet_nothing_without_clear_edge() -> None:
    rng = np.random.default_rng(3)
    noise = pd.Series(rng.normal(0.0, 0.02, 500))
    assert kelly_from_returns(noise) == 0.0


def test_kelly_from_returns_positive_with_strong_edge() -> None:
    rng = np.random.default_rng(4)
    edge = pd.Series(rng.normal(0.002, 0.01, 2000))
    w = kelly_from_returns(edge, fraction=0.25, max_weight=1.0)
    assert 0.0 < w <= 1.0


# ---------- tail risk ----------


def test_historical_var_and_cvar_on_known_sample() -> None:
    r = pd.Series(np.arange(-50, 50) / 1000.0)  # -0.050 ... 0.049
    assert historical_var(r, 0.05) == pytest.approx(0.04505, rel=1e-3)
    # worst 5 observations: -0.050..-0.046, mean -0.048
    assert historical_cvar(r, 0.05) == pytest.approx(0.048)


@given(st.lists(st.floats(-0.5, 0.5), min_size=40, max_size=300))
def test_cvar_at_least_var(xs: list[float]) -> None:
    assert historical_cvar(xs, 0.05) >= historical_var(xs, 0.05) - 1e-12


def test_student_t_cvar_exceeds_normal_on_fat_tails() -> None:
    rng = np.random.default_rng(5)
    fat = rng.standard_t(3, 20_000) * 0.01
    assert student_t_cvar(fat, 0.01) > normal_cvar(fat, 0.01)


def test_student_t_cvar_close_to_normal_for_normal_data() -> None:
    rng = np.random.default_rng(6)
    x = rng.normal(0, 0.01, 50_000)
    assert student_t_cvar(x, 0.05) == pytest.approx(normal_cvar(x, 0.05), rel=0.05)


def test_alpha_validation() -> None:
    with pytest.raises(ValueError):
        historical_var([0.1, 0.2], 0.0)


# ---------- drawdown and sizing ----------


def test_max_drawdown() -> None:
    eq = pd.Series([100, 120, 90, 130, 65, 140.0])
    assert max_drawdown(eq) == pytest.approx(0.5)
    assert drawdown_series(eq).iloc[0] == 0.0


def test_worst_drawdown_episode_dates() -> None:
    idx = pd.date_range("2020-01-01", periods=6, freq="D")
    eq = pd.Series([100, 120, 60, 80, 121, 110.0], index=idx)
    ep = worst_drawdown(eq)
    assert ep.peak == idx[1] and ep.trough == idx[2] and ep.recovery == idx[4]
    assert ep.depth == pytest.approx(0.5)


def test_risk_per_trade_cap() -> None:
    assert risk_per_trade_cap(0.02, 0.10) == pytest.approx(0.2)
    assert risk_per_trade_cap(0.02, 0.0) == 0.0


def test_minimum_size_blocks_oversized_unit() -> None:
    # one contract worth 5,000 cannot fit a 20% cap on 10,000 capital? 2,000 < 5,000 -> blocked
    assert not passes_minimum_size(0.2, 10_000, 5_000, 1)
    assert passes_minimum_size(0.2, 10_000, 1_000, 1)
