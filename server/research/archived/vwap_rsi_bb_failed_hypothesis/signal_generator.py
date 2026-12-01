"""Vectorized signal generation for the VWAP + RSI + Bollinger Bands strategy.

Supports both the original strict BB+RSI confluence mode and the CodeTrading
playlist-inspired high-frequency pullback modes on 15m XAU/USD:
  - ``"vwap_scalp"``: ``close > ema_200`` & ``close < vwap`` & ``rsi_14 < 45``
    & ``rsi_14 > rsi_14.shift(1)``; exit on ``close > vwap`` (or 1:1.5 RR).
  - ``"shallow_bb_pullback"``: ``close > ema_200`` & ``close < bb_middle``
    & ``rsi_14 < 40``; exit on ``rsi_14 > 55`` (or 1:1.5 RR).
  - ``"price_action_rsi"``: ``close > ema_200`` & bullish candle in top 50% of
    bar range & ``rsi_14 < 50``; exit on 1:1.5 RR.
  - ``"strict_bb_rsi"``: original ``close < bb_lower & rsi_14 < 30``.
"""

from __future__ import annotations

from typing import Final, Literal

import pandas as pd

# ---------------------------------------------------------------------------
# Adjustable Strategy Thresholds (Optimizable by Quant Research)
# ---------------------------------------------------------------------------
RSI_OVERSOLD: Final[float] = 30.0
RSI_EXIT_THRESHOLD: Final[float] = 50.0

VWAP_SCALP_RSI_MAX: Final[float] = 45.0
VWAP_SCALP_SHORT_RSI_MIN: Final[float] = 55.0
SHALLOW_BB_RSI_MAX: Final[float] = 40.0
SHALLOW_BB_RSI_EXIT: Final[float] = 55.0
SHALLOW_BB_SHORT_RSI_MIN: Final[float] = 60.0
SHALLOW_BB_SHORT_RSI_EXIT: Final[float] = 45.0
PRICE_ACTION_RSI_MAX: Final[float] = 50.0
PRICE_ACTION_SHORT_RSI_MIN: Final[float] = 50.0
BULLISH_CLOSE_RANGE_PCT: Final[float] = 0.50

TrendMode = Literal["ema_200", "legacy_ema50_vwap"]
StrategyMode = Literal[
    "vwap_scalp",
    "shallow_bb_pullback",
    "price_action_rsi",
    "strict_bb_rsi",
]

DEFAULT_TREND_MODE: Final[TrendMode] = "ema_200"
DEFAULT_STRATEGY_MODE: Final[StrategyMode] = "vwap_scalp"


def _required_columns(strategy_mode: StrategyMode, trend_mode: TrendMode) -> tuple[str, ...]:
    """Return required input columns for the requested strategy and trend mode."""
    cols: list[str] = ["close", "rsi_14"]
    if trend_mode == "ema_200":
        cols.append("ema_200")
    elif trend_mode == "legacy_ema50_vwap":
        cols.extend(["ema_50", "vwap"])
    else:
        raise ValueError(f"Unsupported trend_mode: {trend_mode!r}")

    if strategy_mode == "vwap_scalp":
        cols.append("vwap")
    elif strategy_mode == "shallow_bb_pullback":
        cols.append("bb_middle")
    elif strategy_mode == "price_action_rsi":
        cols.extend(["open", "high", "low"])
    elif strategy_mode == "strict_bb_rsi":
        cols.extend(["bb_lower", "bb_middle"])
    else:
        raise ValueError(f"Unsupported strategy_mode: {strategy_mode!r}")

    # Preserve order while deduplicating.
    return tuple(dict.fromkeys(cols))


def generate_signals(
    df: pd.DataFrame,
    *,
    strategy_mode: StrategyMode = DEFAULT_STRATEGY_MODE,
    trend_mode: TrendMode = DEFAULT_TREND_MODE,
    allow_short: bool = True,
    rsi_oversold: float = RSI_OVERSOLD,
    rsi_exit_threshold: float = RSI_EXIT_THRESHOLD,
    vwap_scalp_rsi_max: float = VWAP_SCALP_RSI_MAX,
    vwap_scalp_short_rsi_min: float = VWAP_SCALP_SHORT_RSI_MIN,
    shallow_bb_rsi_max: float = SHALLOW_BB_RSI_MAX,
    shallow_bb_rsi_exit: float = SHALLOW_BB_RSI_EXIT,
    shallow_bb_short_rsi_min: float = SHALLOW_BB_SHORT_RSI_MIN,
    shallow_bb_short_rsi_exit: float = SHALLOW_BB_SHORT_RSI_EXIT,
    price_action_rsi_max: float = PRICE_ACTION_RSI_MAX,
    price_action_short_rsi_min: float = PRICE_ACTION_SHORT_RSI_MIN,
) -> pd.DataFrame:
    """Generate vectorized Long and Short entry and exit signals.

    Args:
        df: Indicator-enriched OHLCV DataFrame (typically from ``enricher.enrich_ohlcv``).
        strategy_mode: Confluence variant to evaluate:
            ``"vwap_scalp"``, ``"shallow_bb_pullback"``, ``"price_action_rsi"``,
            or ``"strict_bb_rsi"``.
        trend_mode: Macro trend gate (``"ema_200"`` or ``"legacy_ema50_vwap"``).
        allow_short: When ``True`` (default), emit symmetric short signals
            (``enter_short``, ``exit_short``).
        rsi_oversold: RSI threshold for ``"strict_bb_rsi"`` (default ``30.0``).
        rsi_exit_threshold: RSI exit threshold for ``"strict_bb_rsi"`` / ``"price_action_rsi"``.
        vwap_scalp_rsi_max: Max RSI for ``"vwap_scalp"`` long entries (default ``45.0``).
        vwap_scalp_short_rsi_min: Min RSI for ``"vwap_scalp"`` short entries (default ``55.0``).
        shallow_bb_rsi_max: Max RSI for ``"shallow_bb_pullback"`` long entries (default ``40.0``).
        shallow_bb_rsi_exit: Exit RSI for ``"shallow_bb_pullback"`` longs (default ``55.0``).
        shallow_bb_short_rsi_min: Min RSI for ``"shallow_bb_pullback"`` short entries (default ``60.0``).
        shallow_bb_short_rsi_exit: Exit RSI for ``"shallow_bb_pullback"`` shorts (default ``45.0``).
        price_action_rsi_max: Max RSI for ``"price_action_rsi"`` longs (default ``50.0``).
        price_action_short_rsi_min: Min RSI for ``"price_action_rsi"`` shorts (default ``50.0``).

    Returns:
        A copy of ``df`` with boolean columns ``enter_long``, ``exit_long``,
        ``enter_short``, and ``exit_short``.

    Raises:
        ValueError: If ``df`` is empty, mode is invalid, required columns are
            missing, or required columns contain ``NaN`` values.
    """
    if df.empty:
        raise ValueError("Input DataFrame is empty; cannot generate signals.")

    required_cols = _required_columns(strategy_mode, trend_mode)
    missing = [col for col in required_cols if col not in df.columns]
    if missing:
        raise ValueError(f"Missing required columns for signal generation: {missing}")

    if df.loc[:, list(required_cols)].isna().any().any():
        raise ValueError(
            "Input DataFrame contains NaN values in required signal columns; "
            "run enricher.enrich_ohlcv() first."
        )

    result = df.copy()

    # 1. Trend Filters (mutually exclusive under ema_200)
    if trend_mode == "ema_200":
        trend_long = result["close"] > result["ema_200"]
        trend_short = result["close"] < result["ema_200"]
    else:
        trend_long = (result["close"] > result["ema_50"]) | (
            result["close"] > result["vwap"]
        )
        trend_short = (result["close"] < result["ema_50"]) & (
            result["close"] < result["vwap"]
        )

    # 2. Entry Trigger & Dynamic Exit Signal by Strategy Mode (strictly vectorized)
    if strategy_mode == "vwap_scalp":
        # Long: Dip below VWAP with RSI < 45 and turning upward (causal shift(1)).
        rsi_rising = (result["rsi_14"] > result["rsi_14"].shift(1)).fillna(False)
        entry_long_trigger = (
            (result["close"] < result["vwap"])
            & (result["rsi_14"] < vwap_scalp_rsi_max)
            & rsi_rising
        )
        exit_long = result["close"] > result["vwap"]

        # Short: Rally above VWAP with RSI > 55 and turning downward (causal shift(1)).
        rsi_falling = (result["rsi_14"] < result["rsi_14"].shift(1)).fillna(False)
        entry_short_trigger = (
            (result["close"] > result["vwap"])
            & (result["rsi_14"] > vwap_scalp_short_rsi_min)
            & rsi_falling
        )
        exit_short = result["close"] < result["vwap"]

    elif strategy_mode == "shallow_bb_pullback":
        # Long: Pullback into lower half of Bollinger Band (< 20 SMA) + RSI < 40.
        entry_long_trigger = (result["close"] < result["bb_middle"]) & (
            result["rsi_14"] < shallow_bb_rsi_max
        )
        exit_long = result["rsi_14"] > shallow_bb_rsi_exit

        # Short: Rally into upper half of Bollinger Band (> 20 SMA) + RSI > 60.
        entry_short_trigger = (result["close"] > result["bb_middle"]) & (
            result["rsi_14"] > shallow_bb_short_rsi_min
        )
        exit_short = result["rsi_14"] < shallow_bb_short_rsi_exit

    elif strategy_mode == "price_action_rsi":
        # Long: Bullish candle closing in top 50% of bar range while RSI < 50.
        bar_range = result["high"] - result["low"]
        close_in_top_half = (bar_range > 0) & (
            (result["close"] - result["low"]) > bar_range * BULLISH_CLOSE_RANGE_PCT
        )
        bullish_candle = (result["close"] > result["open"]) & close_in_top_half
        entry_long_trigger = bullish_candle & (result["rsi_14"] < price_action_rsi_max)
        exit_long = result["rsi_14"] > rsi_exit_threshold

        # Short: Bearish candle closing in bottom 50% of bar range while RSI > 50.
        close_in_bottom_half = (bar_range > 0) & (
            (result["high"] - result["close"]) > bar_range * BULLISH_CLOSE_RANGE_PCT
        )
        bearish_candle = (result["close"] < result["open"]) & close_in_bottom_half
        entry_short_trigger = bearish_candle & (
            result["rsi_14"] > price_action_short_rsi_min
        )
        exit_short = result["rsi_14"] < rsi_exit_threshold

    else:  # "strict_bb_rsi"
        entry_long_trigger = (result["close"] < result["bb_lower"]) & (
            result["rsi_14"] < rsi_oversold
        )
        exit_long = (result["close"] > result["bb_middle"]) | (
            result["rsi_14"] > rsi_exit_threshold
        )

        rsi_overbought = 100.0 - rsi_oversold
        if "bb_upper" in result.columns:
            entry_short_trigger = (result["close"] > result["bb_upper"]) & (
                result["rsi_14"] > rsi_overbought
            )
        else:
            entry_short_trigger = pd.Series(False, index=result.index, dtype=bool)
        exit_short = (result["close"] < result["bb_middle"]) | (
            result["rsi_14"] < rsi_exit_threshold
        )

    # 3. Entries: confluence of trend filter + trigger (never simultaneous with own exit).
    enter_long = trend_long & entry_long_trigger & (~exit_long)
    if allow_short:
        enter_short = trend_short & entry_short_trigger & (~exit_short) & (~enter_long)
    else:
        enter_short = pd.Series(False, index=result.index, dtype=bool)
        exit_short = pd.Series(False, index=result.index, dtype=bool)

    result["enter_long"] = enter_long.astype(bool)
    result["exit_long"] = exit_long.astype(bool)
    result["enter_short"] = enter_short.astype(bool)
    result["exit_short"] = exit_short.astype(bool)

    return result


if __name__ == "__main__":
    import numpy as np

    from .enricher import enrich_ohlcv

    rng = np.random.default_rng(42)
    periods = 350
    timestamps = pd.date_range("2026-01-01", periods=periods, freq="1h", tz="UTC")
    close_prices = 2600.0 + np.cumsum(rng.normal(0.1, 3.0, size=periods))
    mock_df = pd.DataFrame(
        {
            "timestamp": timestamps,
            "open": close_prices + rng.normal(0.0, 0.8, size=periods),
            "high": close_prices + np.abs(rng.normal(2.0, 0.8, size=periods)),
            "low": close_prices - np.abs(rng.normal(2.0, 0.8, size=periods)),
            "close": close_prices,
            "volume": rng.integers(10_000, 100_000, size=periods).astype(float),
        }
    )
    features_df = enrich_ohlcv(mock_df)
    for mode in ("vwap_scalp", "shallow_bb_pullback", "price_action_rsi"):
        sig = generate_signals(features_df, strategy_mode=mode)  # type: ignore[arg-type]
        print(
            f"{mode:<20} | bars={len(sig)} | enter_long={int(sig['enter_long'].sum())} "
            f"| exit_long={int(sig['exit_long'].sum())}"
        )
