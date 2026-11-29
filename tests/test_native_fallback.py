"""Choosing between the Rust kernels and the Python reference; runs with or without Rust."""

from __future__ import annotations

import pandas as pd
import pytest

from quantdesk import _native
from quantdesk.backtest.engine import Backtester, EngineConfig
from quantdesk.strategy.trend import BuyAndHold


def test_python_is_always_available(two_assets: dict[str, pd.DataFrame]) -> None:
    assert _native.resolve("python") is None
    strat = BuyAndHold({"BTCUSDT": 1.0})
    res = Backtester(strat, EngineConfig(), implementation="python").run(
        two_assets, start=pd.Timestamp("2020-02-01", tz="UTC")
    )
    assert len(res.fills) == 1


def test_missing_extension_falls_back_or_fails_loudly(
    monkeypatch: pytest.MonkeyPatch, two_assets: dict[str, pd.DataFrame]
) -> None:
    monkeypatch.setattr(_native, "_module", None)
    assert not _native.available()
    assert _native.resolve("auto") is None  # silent fallback to the reference
    with pytest.raises(ImportError, match="group native"):
        _native.resolve("native")  # asked for Rust explicitly: never a silent fallback
    res = Backtester(BuyAndHold({"BTCUSDT": 1.0})).run(
        two_assets, start=pd.Timestamp("2020-02-01", tz="UTC")
    )
    assert len(res.fills) == 1


def test_environment_variable_turns_auto_into_python(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QUANTDESK_NATIVE", "0")
    assert _native.resolve("auto") is None


def test_unknown_implementation_is_an_error() -> None:
    with pytest.raises(ValueError, match="unknown implementation"):
        _native.resolve("fortran")  # type: ignore[arg-type]
