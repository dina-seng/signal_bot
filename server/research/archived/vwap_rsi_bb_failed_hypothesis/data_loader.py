"""Data ingestion and feature engineering for the VWAP + RSI + BB strategy.

This module provides a self-contained, vectorized pipeline to fetch historical
OHLCV bars and compute technical indicators exclusively via ``pandas-ta`` so
downstream signal generation and backtesting remain free of lookahead bias and
custom rolling-loop discrepancies.
"""

from __future__ import annotations

from typing import Final, Optional

import pandas as pd

try:
    import pandas_ta as ta  # type: ignore[import-untyped]
except ImportError:  # pragma: no cover - Python 3.14+ compatibility fallback
    import pandas_ta_classic as ta  # type: ignore[import-untyped]

REQUIRED_OHLCV_COLUMNS: Final[tuple[str, ...]] = (
    "open",
    "high",
    "low",
    "close",
    "volume",
)

OUTPUT_COLUMNS: Final[list[str]] = [
    "timestamp",
    "open",
    "high",
    "low",
    "close",
    "volume",
    "ema_50",
    "bb_lower",
    "bb_middle",
    "bb_upper",
    "rsi_14",
    "vwap",
]


def _normalize_input_frame(df: pd.DataFrame) -> pd.DataFrame:
    """Normalize column names, timestamp index, and OHLCV dtypes.

    Args:
        df: Raw OHLCV DataFrame containing either a timestamp/date column or a
            ``DatetimeIndex``. Supports single-level and yfinance MultiIndex columns.

    Returns:
        A copy of ``df`` indexed by a sorted, deduplicated UTC ``DatetimeIndex``
        with lowercase numeric ``open``, ``high``, ``low``, ``close``, ``volume``
        columns.

    Raises:
        ValueError: If required OHLCV columns or timestamp data are missing, or
            if ``df`` is empty.
    """
    if df.empty:
        raise ValueError("Input OHLCV DataFrame is empty.")

    work = df.copy()

    # Flatten MultiIndex columns returned by newer yfinance downloads (e.g. ('Close', 'SPY')).
    if isinstance(work.columns, pd.MultiIndex):
        work.columns = [str(col[0]).strip().lower() for col in work.columns]
    else:
        work.columns = [str(col).strip().lower() for col in work.columns]

    # Resolve timestamp source into a UTC DatetimeIndex required by pandas-ta VWAP.
    if "timestamp" in work.columns:
        ts_series = pd.to_datetime(work["timestamp"], utc=True, errors="raise")
        work = work.drop(columns=["timestamp"])
        work.index = pd.DatetimeIndex(ts_series, name="timestamp")
    elif isinstance(work.index, pd.DatetimeIndex):
        idx = work.index
        idx = idx.tz_localize("UTC") if idx.tz is None else idx.tz_convert("UTC")
        work.index = idx.rename("timestamp")
    else:
        ts_col = next(
            (col for col in ("datetime", "date", "time") if col in work.columns),
            None,
        )
        if ts_col is None:
            raise ValueError(
                "Input DataFrame must contain a 'timestamp'/'datetime'/'date' "
                "column or use a DatetimeIndex."
            )
        ts_series = pd.to_datetime(work[ts_col], utc=True, errors="raise")
        work = work.drop(columns=[ts_col])
        work.index = pd.DatetimeIndex(ts_series, name="timestamp")

    missing = [col for col in REQUIRED_OHLCV_COLUMNS if col not in work.columns]
    if missing:
        raise ValueError(f"Missing required OHLCV columns: {missing}")

    work = work.loc[:, list(REQUIRED_OHLCV_COLUMNS)].copy()
    for col in REQUIRED_OHLCV_COLUMNS:
        work[col] = pd.to_numeric(work[col], errors="coerce")

    # Sort ascending chronologically and keep the latest record for duplicate bars.
    work = work.sort_index(ascending=True)
    work = work[~work.index.duplicated(keep="last")]
    work = work.dropna(subset=list(REQUIRED_OHLCV_COLUMNS))

    if (work["volume"] <= 0).all():
        raise ValueError(
            "All volume values are <= 0; VWAP requires positive volume data."
        )

    return work


def _extract_bbands_columns(bbands: pd.DataFrame) -> tuple[pd.Series, pd.Series, pd.Series]:
    """Extract lower, middle, and upper Bollinger Band series by column prefix.

    Args:
        bbands: Output DataFrame returned by ``pandas_ta.bbands``.

    Returns:
        Tuple of ``(bb_lower, bb_middle, bb_upper)`` Series.

    Raises:
        RuntimeError: If expected ``BBL_``, ``BBM_``, or ``BBU_`` columns are absent.
    """
    lower_col = next((c for c in bbands.columns if c.startswith("BBL_")), None)
    middle_col = next((c for c in bbands.columns if c.startswith("BBM_")), None)
    upper_col = next((c for c in bbands.columns if c.startswith("BBU_")), None)

    if lower_col is None or middle_col is None or upper_col is None:
        raise RuntimeError(
            f"Unexpected Bollinger Bands columns from pandas-ta: {list(bbands.columns)}"
        )

    return bbands[lower_col], bbands[middle_col], bbands[upper_col]


def fetch_ohlcv_yfinance(
    symbol: str,
    interval: str = "1h",
    period: str = "730d",
    start: Optional[str] = None,
    end: Optional[str] = None,
) -> pd.DataFrame:
    """Fetch historical OHLCV bars from Yahoo Finance via ``yfinance``.

    Args:
        symbol: Ticker symbol recognized by Yahoo Finance (e.g., ``"SPY"`` or
            ``"EURUSD=X"``).
        interval: Bar interval string supported by ``yfinance`` (e.g., ``"1h"``).
        period: Lookback period when ``start``/``end`` are not provided
            (default ``"730d"``, the maximum lookback for ``1h`` bars).
        start: Optional ISO start date string (e.g., ``"2024-01-01"``).
        end: Optional ISO end date string (e.g., ``"2026-01-01"``).

    Returns:
        Raw OHLCV DataFrame with a ``timestamp`` column in UTC and lowercase
        OHLCV columns.

    Raises:
        ImportError: If ``yfinance`` is not installed in the active environment.
        ValueError: If ``yfinance`` returns no bars for the requested query.
    """
    try:
        import yfinance as yf
    except ImportError as exc:  # pragma: no cover
        raise ImportError(
            "yfinance is required for fetch_ohlcv_yfinance. "
            "Install it with `pip install yfinance`."
        ) from exc

    download_kwargs: dict[str, object] = {
        "tickers": symbol,
        "interval": interval,
        "auto_adjust": False,
        "progress": False,
    }
    if start is not None or end is not None:
        download_kwargs["start"] = start
        download_kwargs["end"] = end
    else:
        download_kwargs["period"] = period

    raw = yf.download(**download_kwargs)
    if raw is None or raw.empty:
        raise ValueError(f"No OHLCV data returned by yfinance for symbol '{symbol}'.")

    normalized = _normalize_input_frame(raw)
    return normalized.reset_index()


def prepare_data(
    df: pd.DataFrame,
    *,
    ema_length: int = 50,
    bb_length: int = 20,
    bb_std: float = 2.0,
    rsi_length: int = 14,
    vwap_anchor: str = "D",
) -> pd.DataFrame:
    """Clean OHLCV data and compute technical indicators using ``pandas-ta``.

    All indicators are computed strictly with vectorized ``pandas-ta`` calls
    after ascending chronological sorting, followed by ``dropna()`` to discard
    the warm-up window where indicators are undefined.

    Args:
        df: Raw OHLCV DataFrame containing ``open``, ``high``, ``low``, ``close``,
            ``volume`` and either a ``timestamp``/``datetime``/``date`` column or
            a ``DatetimeIndex``.
        ema_length: Period length for ``ema_50`` trend filter (default ``50``).
        bb_length: Lookback window for Bollinger Bands (default ``20``).
        bb_std: Standard deviation multiplier for Bollinger Bands (default ``2.0``).
        rsi_length: Lookback window for Wilder RSI (default ``14``).
        vwap_anchor: Session anchor frequency passed to ``pandas_ta.vwap``
            (default ``"D"`` for daily session VWAP).

    Returns:
        Clean DataFrame sorted ascending by ``timestamp`` with zero ``NaN``
        values and exact columns:
        ``['timestamp', 'open', 'high', 'low', 'close', 'volume',
        'ema_50', 'bb_lower', 'bb_middle', 'bb_upper', 'rsi_14', 'vwap']``.

    Raises:
        ValueError: If input data is empty, missing required columns, or
            insufficient bars remain after dropping warm-up ``NaN`` rows.
    """
    work = _normalize_input_frame(df)

    # Calculate all indicators strictly via pandas-ta (no custom rolling loops).
    ema_series = ta.ema(work["close"], length=ema_length)
    bbands_df = ta.bbands(work["close"], length=bb_length, std=bb_std)
    rsi_series = ta.rsi(work["close"], length=rsi_length)
    vwap_series = ta.vwap(
        high=work["high"],
        low=work["low"],
        close=work["close"],
        volume=work["volume"],
        anchor=vwap_anchor,
    )

    if ema_series is None or bbands_df is None or rsi_series is None or vwap_series is None:
        raise ValueError(
            "Insufficient data length to compute one or more pandas-ta indicators."
        )

    bb_lower, bb_middle, bb_upper = _extract_bbands_columns(bbands_df)

    work["ema_50"] = ema_series
    work["bb_lower"] = bb_lower
    work["bb_middle"] = bb_middle
    work["bb_upper"] = bb_upper
    work["rsi_14"] = rsi_series
    work["vwap"] = vwap_series

    # Drop indicator warm-up rows so downstream signal/backtest stages get zero NaNs.
    cleaned = work.dropna().reset_index()
    cleaned = cleaned.loc[:, OUTPUT_COLUMNS]

    if cleaned.empty:
        raise ValueError(
            "No rows remain after dropping indicator warm-up NaN values; "
            f"provide more than {max(ema_length, bb_length, rsi_length)} bars."
        )

    return cleaned


def load_and_prepare_data(
    symbol: str,
    interval: str = "1h",
    period: str = "730d",
    start: Optional[str] = None,
    end: Optional[str] = None,
    *,
    ema_length: int = 50,
    bb_length: int = 20,
    bb_std: float = 2.0,
    rsi_length: int = 14,
    vwap_anchor: str = "D",
) -> pd.DataFrame:
    """Convenience wrapper that fetches OHLCV data and prepares strategy features.

    Args:
        symbol: Ticker symbol recognized by ``yfinance`` (e.g., ``"SPY"``).
        interval: Bar interval string (default ``"1h"``).
        period: Lookback window when ``start``/``end`` are omitted (default ``"730d"``).
        start: Optional ISO start date string.
        end: Optional ISO end date string.
        ema_length: Period length for ``ema_50`` (default ``50``).
        bb_length: Lookback window for Bollinger Bands (default ``20``).
        bb_std: Standard deviation multiplier for Bollinger Bands (default ``2.0``).
        rsi_length: Lookback window for RSI (default ``14``).
        vwap_anchor: Session anchor passed to ``pandas_ta.vwap`` (default ``"D"``).

    Returns:
        Cleaned OHLCV + indicator DataFrame ready for signal generation.
    """
    raw_df = fetch_ohlcv_yfinance(
        symbol=symbol,
        interval=interval,
        period=period,
        start=start,
        end=end,
    )
    return prepare_data(
        raw_df,
        ema_length=ema_length,
        bb_length=bb_length,
        bb_std=bb_std,
        rsi_length=rsi_length,
        vwap_anchor=vwap_anchor,
    )


if __name__ == "__main__":
    import numpy as np

    try:
        result_df = load_and_prepare_data(symbol="SPY", interval="1h", period="60d")
        source_label = "yfinance (SPY 1h, 60d)"
    except Exception as exc:
        print(f"yfinance fetch skipped ({exc}); using synthetic OHLCV demo data.")
        rng = np.random.default_rng(42)
        periods = 200
        timestamps = pd.date_range("2026-01-01", periods=periods, freq="1h", tz="UTC")
        close_prices = 500.0 + np.cumsum(rng.normal(0.0, 1.2, size=periods))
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
        result_df = prepare_data(mock_df)
        source_label = "synthetic OHLCV mock"

    print(f"Source: {source_label}")
    print(f"Shape: {result_df.shape}")
    print(f"Columns: {list(result_df.columns)}")
    print(f"Total NaNs: {int(result_df.isna().sum().sum())}")
    print(result_df.tail(5).to_string(index=False))
