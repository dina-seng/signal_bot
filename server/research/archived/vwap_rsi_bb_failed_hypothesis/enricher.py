"""Feature enrichment service bridging Twelve Data OHLCV outputs to ``signal_generator``.

This module contains zero data-fetching logic. It accepts OHLCV data already
produced by Quanview's existing Twelve Data ingestion/provider pipeline (either
as a ``pd.DataFrame`` or as a sequence of ``CandleBase``/``CandleCreate``/dict
candle records), computes the required indicators strictly via ``pandas-ta``,
and returns a cleaned DataFrame ready for ``generate_signals()``.
"""

from __future__ import annotations

from typing import Any, Final, Optional, Sequence, Union

import pandas as pd

try:
    import pandas_ta as ta  # type: ignore[import-untyped]
except ImportError:  # pragma: no cover - Python 3.14+ compatibility fallback
    import pandas_ta_classic as ta  # type: ignore[import-untyped]

OHLCV_COLUMNS: Final[tuple[str, ...]] = (
    "open",
    "high",
    "low",
    "close",
    "volume",
)

ENRICHED_COLUMNS: Final[list[str]] = [
    "timestamp",
    "open",
    "high",
    "low",
    "close",
    "volume",
    "ema_50",
    "ema_200",
    "bb_lower",
    "bb_middle",
    "bb_upper",
    "rsi_14",
    "atr_14",
    "vwap",
]


def _candle_field(candle: Any, field: str, default: Any = None) -> Any:
    """Read a field from either a dict-like candle or an attribute-based model."""
    if isinstance(candle, dict):
        return candle.get(field, default)
    return getattr(candle, field, default)


def candles_to_dataframe(
    candles: Sequence[Any],
    *,
    closed_only: bool = True,
) -> pd.DataFrame:
    """Convert Quanview candle records (e.g., Twelve Data ``CandleCreate``) to a DataFrame.

    Args:
        candles: Sequence of Pydantic ``CandleBase``/``CandleCreate`` models, ORM
            ``Candle`` objects, or dictionaries containing ``timestamp``, ``open``,
            ``high``, ``low``, ``close``, and optional ``volume``/``is_closed``.
        closed_only: When ``True`` (default), excludes any candle explicitly
            marked ``is_closed is False`` to prevent forming-bar leakage.

    Returns:
        DataFrame with ``timestamp``, ``open``, ``high``, ``low``, ``close``,
        and ``volume`` columns.

    Raises:
        ValueError: If ``candles`` is empty or contains no closed bars.
    """
    if not candles:
        raise ValueError("Cannot enrich empty candle sequence.")

    rows: list[dict[str, Any]] = []
    for candle in candles:
        if closed_only and _candle_field(candle, "is_closed", None) is False:
            continue
        rows.append(
            {
                "timestamp": _candle_field(candle, "timestamp"),
                "open": _candle_field(candle, "open"),
                "high": _candle_field(candle, "high"),
                "low": _candle_field(candle, "low"),
                "close": _candle_field(candle, "close"),
                "volume": _candle_field(candle, "volume", 0.0) or 0.0,
            }
        )

    if not rows:
        raise ValueError("No closed candles remain after filtering forming bars.")

    return pd.DataFrame(rows)


def _normalize_ohlcv_frame(df: pd.DataFrame) -> pd.DataFrame:
    """Normalize Twelve Data OHLCV DataFrame schema and ascending UTC index."""
    if df.empty:
        raise ValueError("Input OHLCV DataFrame is empty.")

    work = df.copy()
    work.columns = [str(col).strip().lower() for col in work.columns]

    if "timestamp" in work.columns:
        ts = pd.to_datetime(work["timestamp"], utc=True, errors="raise")
        work = work.drop(columns=["timestamp"])
        work.index = pd.DatetimeIndex(ts, name="timestamp")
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
        ts = pd.to_datetime(work[ts_col], utc=True, errors="raise")
        work = work.drop(columns=[ts_col])
        work.index = pd.DatetimeIndex(ts, name="timestamp")

    if "volume" not in work.columns:
        work["volume"] = 0.0

    missing = [col for col in OHLCV_COLUMNS if col not in work.columns]
    if missing:
        raise ValueError(f"Missing required OHLCV columns: {missing}")

    work = work.loc[:, list(OHLCV_COLUMNS)].copy()
    for col in OHLCV_COLUMNS:
        work[col] = pd.to_numeric(work[col], errors="coerce")

    work = work.sort_index(ascending=True)
    work = work[~work.index.duplicated(keep="last")]
    work = work.dropna(subset=["open", "high", "low", "close"])
    work["volume"] = work["volume"].fillna(0.0)
    return work


def _extract_bbands(bbands: pd.DataFrame) -> tuple[pd.Series, pd.Series, pd.Series]:
    """Extract lower, middle, and upper Bollinger Bands by ``pandas-ta`` prefix."""
    lower_col = next((c for c in bbands.columns if c.startswith("BBL_")), None)
    middle_col = next((c for c in bbands.columns if c.startswith("BBM_")), None)
    upper_col = next((c for c in bbands.columns if c.startswith("BBU_")), None)

    if lower_col is None or middle_col is None or upper_col is None:
        raise RuntimeError(
            f"Unexpected Bollinger Bands columns from pandas-ta: {list(bbands.columns)}"
        )
    return bbands[lower_col], bbands[middle_col], bbands[upper_col]


class VwapRsiBbFeatureEnricher:
    """Enriches existing Twelve Data OHLCV bars with VWAP, RSI, BB, ATR, EMA50, and EMA200.

    All indicator calculations use ``pandas-ta`` exclusively so rolling and
    recursive smoothing match the validated research specification.
    """

    def __init__(
        self,
        *,
        ema_length: int = 50,
        ema_200_length: int = 200,
        bb_length: int = 20,
        bb_std: float = 2.0,
        rsi_length: int = 14,
        atr_length: int = 14,
        vwap_anchor: str = "D",
    ) -> None:
        self.ema_length = ema_length
        self.ema_200_length = ema_200_length
        self.bb_length = bb_length
        self.bb_std = bb_std
        self.rsi_length = rsi_length
        self.atr_length = atr_length
        self.vwap_anchor = vwap_anchor

    def enrich(
        self,
        data: Union[pd.DataFrame, Sequence[Any]],
        *,
        closed_only: bool = True,
        dropna: bool = True,
    ) -> pd.DataFrame:
        """Compute ``ema_50``, ``ema_200``, ``bb_*``, ``rsi_14``, ``atr_14``, and ``vwap`` on Twelve Data bars.

        Note on Twelve Data spot feeds (e.g., ``XAU/USD``): when all input
        bars carry ``volume == 0.0``, a uniform unit tick volume (``1.0``) is
        passed to ``pandas_ta.vwap`` so session VWAP remains well-defined
        without producing ``NaN``s, while preserving the original ``volume``
        column and flagging ``result.attrs["vwap_volume_proxy"] = True``.

        Args:
            data: Existing OHLCV ``pd.DataFrame`` or sequence of candle objects.
            closed_only: Filter out unclosed forming candles when ``data`` is a
                candle sequence.
            dropna: Drop initial warm-up rows with ``NaN`` indicator values
                (default ``True``).

        Returns:
            Enriched ``pd.DataFrame`` ready for ``generate_signals()`` with columns:
            ``['timestamp', 'open', 'high', 'low', 'close', 'volume',
            'ema_50', 'ema_200', 'bb_lower', 'bb_middle', 'bb_upper',
            'rsi_14', 'atr_14', 'vwap']``.

        Raises:
            ValueError: If input data is empty, malformed, or insufficient to
                produce valid indicator rows when ``dropna=True``.
        """
        raw_df = (
            data
            if isinstance(data, pd.DataFrame)
            else candles_to_dataframe(data, closed_only=closed_only)
        )
        work = _normalize_ohlcv_frame(raw_df)

        # Twelve Data spot FX/metals often omit volume (0.0). Use uniform tick
        # proxy for pandas-ta VWAP only when every bar has non-positive volume.
        volume_proxy_used = bool((work["volume"] <= 0).all())
        vwap_volume = (
            pd.Series(1.0, index=work.index, dtype=float)
            if volume_proxy_used
            else work["volume"].where(work["volume"] > 0, 1.0)
        )

        ema_series = ta.ema(work["close"], length=self.ema_length)
        ema_200_series = ta.ema(work["close"], length=self.ema_200_length)
        bbands_df = ta.bbands(
            work["close"], length=self.bb_length, std=self.bb_std
        )
        rsi_series = ta.rsi(work["close"], length=self.rsi_length)
        atr_series = ta.atr(
            high=work["high"],
            low=work["low"],
            close=work["close"],
            length=self.atr_length,
        )
        vwap_series = ta.vwap(
            high=work["high"],
            low=work["low"],
            close=work["close"],
            volume=vwap_volume,
            anchor=self.vwap_anchor,
        )

        if (
            ema_series is None
            or ema_200_series is None
            or bbands_df is None
            or rsi_series is None
            or atr_series is None
            or vwap_series is None
        ):
            raise ValueError(
                "Insufficient OHLCV bars to compute pandas-ta indicators "
                f"(received {len(work)} bars; EMA200 requires >= {self.ema_200_length})."
            )

        bb_lower, bb_middle, bb_upper = _extract_bbands(bbands_df)

        work["ema_50"] = ema_series
        work["ema_200"] = ema_200_series
        work["bb_lower"] = bb_lower
        work["bb_middle"] = bb_middle
        work["bb_upper"] = bb_upper
        work["rsi_14"] = rsi_series
        work["atr_14"] = atr_series
        work["vwap"] = vwap_series

        enriched = work.dropna() if dropna else work
        enriched = enriched.reset_index().loc[:, ENRICHED_COLUMNS]

        if dropna and enriched.empty:
            raise ValueError(
                "No bars remain after dropping indicator warm-up NaNs "
                f"(received {len(work)} bars; need > {max(self.ema_length, self.ema_200_length)})."
            )

        enriched.attrs["vwap_volume_proxy"] = volume_proxy_used
        return enriched


def enrich_ohlcv(
    data: Union[pd.DataFrame, Sequence[Any]],
    *,
    ema_length: int = 50,
    ema_200_length: int = 200,
    bb_length: int = 20,
    bb_std: float = 2.0,
    rsi_length: int = 14,
    atr_length: int = 14,
    vwap_anchor: str = "D",
    closed_only: bool = True,
    dropna: bool = True,
) -> pd.DataFrame:
    """Functional wrapper around ``VwapRsiBbFeatureEnricher.enrich``."""
    enricher = VwapRsiBbFeatureEnricher(
        ema_length=ema_length,
        ema_200_length=ema_200_length,
        bb_length=bb_length,
        bb_std=bb_std,
        rsi_length=rsi_length,
        atr_length=atr_length,
        vwap_anchor=vwap_anchor,
    )
    return enricher.enrich(data, closed_only=closed_only, dropna=dropna)
