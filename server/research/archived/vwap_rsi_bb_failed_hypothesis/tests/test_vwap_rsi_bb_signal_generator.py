"""Unit tests for the vectorized VWAP + RSI + BB signal_generator module."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from app.services.strategies.vwap_rsi_bb.data_loader import prepare_data
from app.services.strategies.vwap_rsi_bb.enricher import enrich_ohlcv
from app.services.strategies.vwap_rsi_bb.signal_generator import (
    DEFAULT_STRATEGY_MODE,
    DEFAULT_TREND_MODE,
    RSI_EXIT_THRESHOLD,
    RSI_OVERSOLD,
    generate_signals,
)


def _make_feature_frame() -> pd.DataFrame:
    """Construct synthetic feature rows covering all strategy_mode truth tables."""
    return pd.DataFrame(
        {
            "timestamp": pd.date_range("2026-01-01", periods=7, freq="1h", tz="UTC"),
            "open": [95.5, 94.0, 95.5, 95.5, 100.0, 97.5, 98.5],
            "high": [96.0, 96.0, 96.0, 96.0, 103.0, 99.0, 99.0],
            "low": [94.5, 93.0, 94.5, 94.5, 99.0, 97.0, 97.5],
            "close": [95.0, 95.0, 95.0, 95.0, 102.0, 98.0, 98.0],
            "ema_50": [94.0, 99.0, 96.0, 94.0, 95.0, 95.0, 95.0],
            "ema_200": [90.0, 90.0, 96.0, 90.0, 90.0, 90.0, 90.0],
            "vwap": [99.0, 96.5, 96.0, 94.0, 95.0, 95.0, 95.0],
            "bb_lower": [96.0, 96.0, 96.0, 96.0, 96.0, 96.0, 96.0],
            "bb_middle": [100.0, 100.0, 100.0, 100.0, 100.0, 100.0, 100.0],
            "rsi_14": [25.0, 28.0, 20.0, 30.0, 45.0, 56.0, 40.0],
        }
    )


def test_module_constants_defaults() -> None:
    assert RSI_OVERSOLD == 30.0
    assert RSI_EXIT_THRESHOLD == 50.0
    assert DEFAULT_TREND_MODE == "ema_200"
    assert DEFAULT_STRATEGY_MODE == "vwap_scalp"


def test_generate_signals_vwap_scalp_momentum_check() -> None:
    df = _make_feature_frame()
    # Row 0: rsi=25 (first row, shift is NaN -> False)
    # Row 1: close(95) > ema_200(90), close(95) < vwap(96.5), rsi=28 > prev 25 and < 45 -> True
    # Row 2: close(95) <= ema_200(96) -> False
    # Row 4: close(102) > vwap(95) -> exit_long True
    out = generate_signals(df, strategy_mode="vwap_scalp")
    assert out["enter_long"].tolist() == [False, True, False, False, False, False, False]
    assert out["exit_long"].tolist() == [False, False, False, True, True, True, True]


def test_generate_signals_shallow_bb_pullback() -> None:
    df = _make_feature_frame()
    # close > ema_200 & close < bb_middle(100) & rsi < 40; exit rsi > 55
    # Rows 0,1: True; Row 2: blocked by ema_200; Row 3: rsi=30 < 40 & close<100 & close>90 -> True
    # Row 5: rsi=56 > 55 -> exit True; Row 6: close<100, rsi=40 (not < 40) -> False
    out = generate_signals(df, strategy_mode="shallow_bb_pullback")
    assert out["enter_long"].tolist() == [True, True, False, True, False, False, False]
    assert out["exit_long"].tolist() == [False, False, False, False, False, True, False]


def test_generate_signals_shallow_bb_pullback_bidirectional_short() -> None:
    df = pd.DataFrame(
        {
            "timestamp": pd.date_range("2026-01-01", periods=5, freq="1h", tz="UTC"),
            "open": [88.0, 96.0, 102.0, 96.0, 96.0],
            "high": [89.0, 97.0, 103.0, 97.0, 97.0],
            "low": [87.0, 95.0, 101.0, 95.0, 95.0],
            "close": [88.0, 96.0, 102.0, 96.0, 96.0],
            "ema_50": [95.0, 95.0, 95.0, 95.0, 95.0],
            "ema_200": [100.0, 100.0, 100.0, 100.0, 100.0],
            "vwap": [95.0, 95.0, 95.0, 95.0, 95.0],
            "bb_lower": [90.0, 90.0, 90.0, 90.0, 90.0],
            "bb_middle": [95.0, 95.0, 95.0, 95.0, 95.0],
            "rsi_14": [65.0, 62.0, 65.0, 44.0, 60.0],
        }
    )
    # Row 0: close(88) < bb_middle(95) -> False
    # Row 1: close(96) < ema_200(100), close > bb_middle(95), rsi(62) > 60 -> enter_short True
    # Row 2: close(102) >= ema_200(100) -> False
    # Row 3: rsi(44) < 45 -> exit_short True
    # Row 4: rsi(60) not > 60 -> False
    out = generate_signals(df, strategy_mode="shallow_bb_pullback")
    assert out["enter_long"].tolist() == [False, False, False, False, False]
    assert out["enter_short"].tolist() == [False, True, False, False, False]
    assert out["exit_short"].tolist() == [False, False, False, True, False]


def test_generate_signals_price_action_rsi() -> None:
    df = _make_feature_frame()
    # Row 1: open=94, high=96, low=93, close=95 (>open, pos=2/3 > 0.5), rsi=28 < 50, close>ema_200 -> True
    # Row 4: open=100, high=103, low=99, close=102 (>open, pos=3/4 > 0.5), rsi=45 < 50, close>ema_200 -> True
    # Row 5: rsi=56 >= 50 -> False
    out = generate_signals(df, strategy_mode="price_action_rsi")
    assert out["enter_long"].tolist() == [False, True, False, False, True, False, False]

    # Exact 50% midpoint boundary must be False under strict > 0.5 rule.
    midpoint_df = _make_feature_frame().iloc[[1]].copy()
    midpoint_df["open"] = 93.0
    midpoint_df["high"] = 96.0
    midpoint_df["low"] = 92.0
    midpoint_df["close"] = 94.0  # (94-92) == 0.5 * (96-92)
    assert bool(generate_signals(midpoint_df, strategy_mode="price_action_rsi")["enter_long"].iloc[0]) is False


def test_generate_signals_strict_bb_rsi_truth_table() -> None:
    df = _make_feature_frame()
    out = generate_signals(df, strategy_mode="strict_bb_rsi")
    assert out["enter_long"].tolist() == [True, True, False, False, False, False, False]
    assert out["exit_long"].tolist() == [False, False, False, False, True, True, False]


def test_generate_signals_validation_errors() -> None:
    with pytest.raises(ValueError, match="empty"):
        generate_signals(pd.DataFrame())

    missing_df = _make_feature_frame().drop(columns=["ema_200"])
    with pytest.raises(ValueError, match="Missing required columns"):
        generate_signals(missing_df, trend_mode="ema_200")

    nan_df = _make_feature_frame()
    nan_df.loc[0, "rsi_14"] = np.nan
    with pytest.raises(ValueError, match="NaN"):
        generate_signals(nan_df)


def test_pipeline_integration_with_data_loader_and_enricher() -> None:
    rng = np.random.default_rng(123)
    periods = 260
    close = 100.0 + np.cumsum(rng.normal(0.0, 0.8, size=periods))
    raw = pd.DataFrame(
        {
            "timestamp": pd.date_range("2026-01-01", periods=periods, freq="1h", tz="UTC"),
            "open": close - 0.1,
            "high": close + 0.5,
            "low": close - 0.5,
            "close": close,
            "volume": rng.integers(1000, 5000, size=periods).astype(float),
        }
    )

    prepared = prepare_data(raw)
    signaled_legacy = generate_signals(
        prepared, strategy_mode="strict_bb_rsi", trend_mode="legacy_ema50_vwap"
    )
    assert "enter_long" in signaled_legacy.columns
    assert not (signaled_legacy["enter_long"] & signaled_legacy["exit_long"]).any()

    enriched = enrich_ohlcv(raw)
    for mode in ("vwap_scalp", "shallow_bb_pullback", "price_action_rsi", "strict_bb_rsi"):
        signaled = generate_signals(enriched, strategy_mode=mode)  # type: ignore[arg-type]
        assert not (signaled["enter_long"] & signaled["exit_long"]).any()
