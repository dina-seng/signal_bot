"""Unit tests for the vectorized VWAP + RSI + BB signal_generator module."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from app.services.strategies.vwap_rsi_bb.data_loader import prepare_data
from app.services.strategies.vwap_rsi_bb.signal_generator import (
    RSI_EXIT_THRESHOLD,
    RSI_OVERSOLD,
    generate_signals,
)


def _make_feature_frame() -> pd.DataFrame:
    """Construct synthetic feature rows covering all entry/exit truth-table cases."""
    return pd.DataFrame(
        {
            "timestamp": pd.date_range("2026-01-01", periods=7, freq="1h", tz="UTC"),
            # Row 0: enter_long via close > ema_50, close < bb_lower, rsi < 30
            # Row 1: enter_long via close > vwap,   close < bb_lower, rsi < 30
            # Row 2: blocked by trend filter (close <= ema_50 and close <= vwap)
            # Row 3: blocked by rsi >= 30
            # Row 4: exit_long via close > bb_middle (rsi <= 50)
            # Row 5: exit_long via rsi > 50 (close <= bb_middle)
            # Row 6: neutral (no entry, no exit)
            "close": [95.0, 95.0, 95.0, 95.0, 102.0, 98.0, 98.0],
            "ema_50": [94.0, 99.0, 96.0, 94.0, 95.0, 95.0, 95.0],
            "vwap": [99.0, 94.0, 96.0, 94.0, 95.0, 95.0, 95.0],
            "bb_lower": [96.0, 96.0, 96.0, 96.0, 96.0, 96.0, 96.0],
            "bb_middle": [100.0, 100.0, 100.0, 100.0, 100.0, 100.0, 100.0],
            "rsi_14": [25.0, 28.0, 20.0, 30.0, 45.0, 55.0, 40.0],
        }
    )


def test_module_constants_defaults() -> None:
    assert RSI_OVERSOLD == 30.0
    assert RSI_EXIT_THRESHOLD == 50.0


def test_generate_signals_truth_table_and_dtypes() -> None:
    df = _make_feature_frame()
    original_cols = list(df.columns)

    out = generate_signals(df)

    # Input DataFrame is not mutated.
    assert list(df.columns) == original_cols
    assert out["enter_long"].dtype == bool
    assert out["exit_long"].dtype == bool

    assert out["enter_long"].tolist() == [True, True, False, False, False, False, False]
    assert out["exit_long"].tolist() == [False, False, False, False, True, True, False]


def test_generate_signals_custom_thresholds_and_conflict_guard() -> None:
    df = _make_feature_frame()
    # Custom override where rsi_oversold=60 & rsi_exit_threshold=50:
    # Row 5 has rsi=55, close=98 (> ema_50, > vwap) and close=98 (> bb_lower so false),
    # construct explicit conflict row where both entry trigger and exit trigger are true.
    conflict_df = pd.DataFrame(
        {
            "close": [95.0],
            "ema_50": [90.0],
            "vwap": [90.0],
            "bb_lower": [96.0],
            "bb_middle": [100.0],
            "rsi_14": [55.0],
        }
    )
    out = generate_signals(conflict_df, rsi_oversold=60.0, rsi_exit_threshold=50.0)
    assert bool(out["exit_long"].iloc[0]) is True
    assert bool(out["enter_long"].iloc[0]) is False


def test_generate_signals_validation_errors() -> None:
    with pytest.raises(ValueError, match="empty"):
        generate_signals(pd.DataFrame())

    missing_df = _make_feature_frame().drop(columns=["vwap"])
    with pytest.raises(ValueError, match="Missing required columns"):
        generate_signals(missing_df)

    nan_df = _make_feature_frame()
    nan_df.loc[0, "rsi_14"] = np.nan
    with pytest.raises(ValueError, match="NaN"):
        generate_signals(nan_df)


def test_pipeline_integration_with_data_loader() -> None:
    rng = np.random.default_rng(123)
    periods = 120
    close = 100.0 + np.cumsum(rng.normal(0.0, 0.8, size=periods))
    raw = pd.DataFrame(
        {
            "timestamp": pd.date_range("2026-01-01", periods=periods, freq="1h", tz="UTC"),
            "open": close,
            "high": close + 0.5,
            "low": close - 0.5,
            "close": close,
            "volume": rng.integers(1000, 5000, size=periods).astype(float),
        }
    )

    prepared = prepare_data(raw)
    signaled = generate_signals(prepared)

    assert "enter_long" in signaled.columns
    assert "exit_long" in signaled.columns
    assert not (signaled["enter_long"] & signaled["exit_long"]).any()
