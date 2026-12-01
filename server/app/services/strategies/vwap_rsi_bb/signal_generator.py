"""Vectorized signal generation for the VWAP + RSI + Bollinger Bands strategy.

This module consumes the cleaned, indicator-enriched OHLCV DataFrame produced by
``data_loader.py`` and outputs strictly vectorized boolean entry and exit signals
(Long-only for Sprint 1).
"""

from __future__ import annotations

from typing import Final

import pandas as pd

# ---------------------------------------------------------------------------
# Adjustable Strategy Thresholds (Optimizable by Quant Research)
# ---------------------------------------------------------------------------
RSI_OVERSOLD: Final[float] = 30.0
RSI_EXIT_THRESHOLD: Final[float] = 50.0

REQUIRED_SIGNAL_COLUMNS: Final[tuple[str, ...]] = (
    "close",
    "ema_50",
    "vwap",
    "bb_lower",
    "bb_middle",
    "rsi_14",
)


def generate_signals(
    df: pd.DataFrame,
    *,
    rsi_oversold: float = RSI_OVERSOLD,
    rsi_exit_threshold: float = RSI_EXIT_THRESHOLD,
) -> pd.DataFrame:
    """Generate vectorized Long-only entry and exit signals from indicator confluence.

    Signal rules (Sprint 1 Long-only):
        - **Trend Filter**: ``(close > ema_50) | (close > vwap)`` ensures we only
          look for mean-reversion dips in an uptrend or above intraday fair value.
        - **Mean-Reversion Trigger**: ``(close < bb_lower) & (rsi_14 < rsi_oversold)``
          identifies statistically stretched oversold conditions.
        - **Long Entry (``enter_long``)**: Both Trend Filter and Mean-Reversion
          Trigger are true (and exit condition is not simultaneously active).
        - **Long Exit (``exit_long``)**: ``(close > bb_middle) | (rsi_14 > rsi_exit_threshold)``
          captures reversion back to the 20-period mean or RSI momentum recovery.

    Args:
        df: Indicator-enriched OHLCV DataFrame (typically produced by
            ``data_loader.prepare_data``) containing ``close``, ``ema_50``,
            ``vwap``, ``bb_lower``, ``bb_middle``, and ``rsi_14``.
        rsi_oversold: Upper RSI threshold required to trigger a long mean-reversion
            entry (default ``RSI_OVERSOLD = 30.0``).
        rsi_exit_threshold: Lower RSI threshold above which an open long position
            exits (default ``RSI_EXIT_THRESHOLD = 50.0``).

    Returns:
        A copy of ``df`` with two boolean columns appended: ``enter_long`` and
        ``exit_long``.

    Raises:
        ValueError: If ``df`` is empty, missing required columns, or contains
            ``NaN`` values in required signal columns.
    """
    if df.empty:
        raise ValueError("Input DataFrame is empty; cannot generate signals.")

    missing = [col for col in REQUIRED_SIGNAL_COLUMNS if col not in df.columns]
    if missing:
        raise ValueError(f"Missing required columns for signal generation: {missing}")

    if df.loc[:, list(REQUIRED_SIGNAL_COLUMNS)].isna().any().any():
        raise ValueError(
            "Input DataFrame contains NaN values in required signal columns; "
            "run data_loader.prepare_data() first."
        )

    result = df.copy()

    # 1. Trend Filter: price must be supported by either the 50-EMA or VWAP.
    trend_filter = (result["close"] > result["ema_50"]) | (
        result["close"] > result["vwap"]
    )

    # 2. Mean-Reversion Trigger: price stretched below lower Bollinger Band and RSI oversold.
    mean_reversion_trigger = (result["close"] < result["bb_lower"]) & (
        result["rsi_14"] < rsi_oversold
    )

    # 3. Long Exit: price reverts above middle Bollinger Band (20 SMA) or RSI recovers > 50.
    exit_long = (result["close"] > result["bb_middle"]) | (
        result["rsi_14"] > rsi_exit_threshold
    )

    # 4. Long Entry: confluence of trend filter + oversold trigger (suppress if exit is active).
    enter_long = trend_filter & mean_reversion_trigger & (~exit_long)

    result["enter_long"] = enter_long.astype(bool)
    result["exit_long"] = exit_long.astype(bool)

    return result


if __name__ == "__main__":
    import numpy as np

    from app.services.strategies.vwap_rsi_bb.data_loader import (
        load_and_prepare_data,
        prepare_data,
    )

    try:
        features_df = load_and_prepare_data(symbol="SPY", interval="1h", period="60d")
        source_label = "yfinance (SPY 1h, 60d)"
    except Exception as exc:
        print(f"yfinance fetch skipped ({exc}); using synthetic OHLCV demo data.")
        rng = np.random.default_rng(42)
        periods = 250
        timestamps = pd.date_range("2026-01-01", periods=periods, freq="1h", tz="UTC")
        close_prices = 500.0 + np.cumsum(rng.normal(0.0, 1.5, size=periods))
        mock_df = pd.DataFrame(
            {
                "timestamp": timestamps,
                "open": close_prices + rng.normal(0.0, 0.3, size=periods),
                "high": close_prices + np.abs(rng.normal(0.8, 0.3, size=periods)),
                "low": close_prices - np.abs(rng.normal(0.8, 0.3, size=periods)),
                "close": close_prices,
                "volume": rng.integers(10_000, 100_000, size=periods).astype(float),
            }
        )
        features_df = prepare_data(mock_df)
        source_label = "synthetic OHLCV mock"

    signals_df = generate_signals(features_df)
    enter_count = int(signals_df["enter_long"].sum())
    exit_count = int(signals_df["exit_long"].sum())

    print(f"Source: {source_label}")
    print(f"Total Bars Evaluated: {len(signals_df)}")
    print(f"enter_long signals: {enter_count}")
    print(f"exit_long signals:  {exit_count}")

    if enter_count > 0:
        print("\nSample enter_long bars:")
        cols = ["timestamp", "close", "ema_50", "vwap", "bb_lower", "rsi_14", "enter_long"]
        print(signals_df.loc[signals_df["enter_long"], cols].head(5).to_string(index=False))
