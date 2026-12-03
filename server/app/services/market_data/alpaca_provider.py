"""Alpaca Market Data Provider for US equities/ETFs (e.g. QQQ).

Uses ``alpaca-py`` (:class:`StockHistoricalDataClient`) initialized from
``settings.ALPACA_API_KEY`` and ``settings.ALPACA_SECRET_KEY``.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Sequence

import pandas as pd
from alpaca.data.enums import Adjustment, DataFeed
from alpaca.data.historical import StockHistoricalDataClient
from alpaca.data.requests import StockBarsRequest
from alpaca.data.timeframe import TimeFrame, TimeFrameUnit

from app.core.config import settings
from app.core.logging import logger
from app.schemas.candle import CandleCreate
from app.services.market_data.base import BaseMarketDataProvider
from app.services.market_data.freshness import ensure_utc_datetime, get_timeframe_delta
from app.services.market_data.symbols import (
    UnknownSymbolError,
    get_provider_symbol,
    normalize_symbol,
)

OHLCV_COLUMNS: List[str] = ["timestamp", "open", "high", "low", "close", "volume"]


class AlpacaProviderError(Exception):
    """Raised when Alpaca market data configuration or API requests fail."""


class AlpacaProvider(BaseMarketDataProvider):
    """Historical and latest bar provider backed by Alpaca Markets (alpaca-py)."""

    TIMEFRAME_MAP: Dict[str, TimeFrame] = {
        "1m": TimeFrame(1, TimeFrameUnit.Minute),
        "1min": TimeFrame(1, TimeFrameUnit.Minute),
        "5m": TimeFrame(5, TimeFrameUnit.Minute),
        "5min": TimeFrame(5, TimeFrameUnit.Minute),
        "15m": TimeFrame(15, TimeFrameUnit.Minute),
        "15min": TimeFrame(15, TimeFrameUnit.Minute),
        "30m": TimeFrame(30, TimeFrameUnit.Minute),
        "30min": TimeFrame(30, TimeFrameUnit.Minute),
        "1h": TimeFrame(1, TimeFrameUnit.Hour),
        "1hour": TimeFrame(1, TimeFrameUnit.Hour),
        "4h": TimeFrame(4, TimeFrameUnit.Hour),
        "4hour": TimeFrame(4, TimeFrameUnit.Hour),
        "1d": TimeFrame(1, TimeFrameUnit.Day),
        "1day": TimeFrame(1, TimeFrameUnit.Day),
    }

    SUPPORTED_SYMBOLS: List[str] = ["QQQ"]

    def __init__(
        self,
        api_key: Optional[str] = None,
        secret_key: Optional[str] = None,
        client: Optional[StockHistoricalDataClient] = None,
        feed: DataFeed = DataFeed.SIP,
        adjustment: Adjustment = Adjustment.SPLIT,
        symbol_whitelist: Optional[Sequence[str]] = None,
    ) -> None:
        self.api_key = api_key if api_key is not None else getattr(settings, "ALPACA_API_KEY", None)
        self.secret_key = (
            secret_key if secret_key is not None else getattr(settings, "ALPACA_SECRET_KEY", None)
        )
        self.feed = feed
        self.adjustment = adjustment
        self.rejected_rows_count: int = 0
        self.symbol_whitelist: List[str] = [
            s.strip().upper() for s in (symbol_whitelist or self.SUPPORTED_SYMBOLS)
        ]

        if client is not None:
            self.client = client
        else:
            if not self.api_key or not self.secret_key:
                raise AlpacaProviderError(
                    "ALPACA_API_KEY and ALPACA_SECRET_KEY must be configured."
                )
            self.client = StockHistoricalDataClient(
                api_key=self.api_key,
                secret_key=self.secret_key,
            )

    @classmethod
    def _map_timeframe(cls, timeframe: str) -> TimeFrame:
        key = (timeframe or "").strip().lower()
        if key not in cls.TIMEFRAME_MAP:
            raise ValueError(
                f"Unsupported Alpaca timeframe '{timeframe}'. "
                f"Supported: {sorted(cls.TIMEFRAME_MAP)}"
            )
        return cls.TIMEFRAME_MAP[key]

    @staticmethod
    def _resolve_ticker(symbol: str) -> str:
        clean = (symbol or "").strip().upper()
        if not clean:
            raise ValueError("Symbol cannot be empty.")
        try:
            canonical = normalize_symbol(clean)
            return get_provider_symbol(canonical, "alpaca")
        except UnknownSymbolError:
            return clean

    def is_symbol_supported(self, symbol: str) -> bool:
        clean = (symbol or "").strip().upper()
        return clean in self.symbol_whitelist

    @staticmethod
    def _empty_frame() -> pd.DataFrame:
        return pd.DataFrame(
            {
                "timestamp": pd.Series(pd.to_datetime([], utc=True)),
                "open": pd.Series(dtype="float64"),
                "high": pd.Series(dtype="float64"),
                "low": pd.Series(dtype="float64"),
                "close": pd.Series(dtype="float64"),
                "volume": pd.Series(dtype="float64"),
            },
            columns=OHLCV_COLUMNS,
        )

    def fetch_historical_bars(
        self,
        symbol: str,
        timeframe: str,
        start: datetime,
        end: datetime,
        drop_unclosed: bool = True,
    ) -> pd.DataFrame:
        """Fetch historical OHLCV bars formatted identically to Twelve Data output.

        Returns a DataFrame with columns ``['timestamp', 'open', 'high', 'low',
        'close', 'volume']``, sorted ascending by UTC ``timestamp``.
        """
        ticker = self._resolve_ticker(symbol)
        alpaca_tf = self._map_timeframe(timeframe)
        start_utc = ensure_utc_datetime(start)
        end_utc = ensure_utc_datetime(end)
        if end_utc <= start_utc:
            raise ValueError("end must be strictly after start.")

        request = StockBarsRequest(
            symbol_or_symbols=ticker,
            timeframe=alpaca_tf,
            start=start_utc,
            end=end_utc,
            adjustment=self.adjustment,
            feed=self.feed,
        )

        try:
            bar_set = self.client.get_stock_bars(request)
        except Exception as exc:
            raise AlpacaProviderError(
                f"Alpaca get_stock_bars failed for {ticker} [{timeframe}]: {exc}"
            ) from exc

        raw_df = getattr(bar_set, "df", None)
        if raw_df is None or raw_df.empty:
            return self._empty_frame()

        df = raw_df.reset_index()
        if "symbol" in df.columns:
            df = df[df["symbol"].astype(str).str.upper() == ticker]
        if df.empty:
            return self._empty_frame()

        missing = [c for c in OHLCV_COLUMNS if c not in df.columns]
        if missing:
            raise AlpacaProviderError(
                f"Alpaca bar response missing required columns: {missing}"
            )

        df = df.loc[:, OHLCV_COLUMNS].copy()
        df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True, errors="coerce")
        for col in ("open", "high", "low", "close", "volume"):
            df[col] = pd.to_numeric(df[col], errors="coerce").astype("float64")

        total_rows = len(df)
        valid_ohlc = (
            df["timestamp"].notna()
            & (df["open"] > 0)
            & (df["high"] > 0)
            & (df["low"] > 0)
            & (df["close"] > 0)
            & (df["volume"] >= 0)
            & (df["high"] >= df["open"])
            & (df["high"] >= df["close"])
            & (df["low"] <= df["open"])
            & (df["low"] <= df["close"])
        )
        rejected = int((~valid_ohlc).sum())
        if rejected > 0:
            self.rejected_rows_count += rejected
            logger.warning(
                f"Alpaca rejected {rejected}/{total_rows} invalid OHLC rows for {ticker}."
            )
            df = df[valid_ohlc]

        if df.empty:
            return self._empty_frame()

        if drop_unclosed:
            now_utc = pd.Timestamp(datetime.now(timezone.utc))
            tf_delta = pd.Timedelta(get_timeframe_delta(timeframe))
            df = df[df["timestamp"] + tf_delta <= now_utc]

        if df.empty:
            return self._empty_frame()

        df = (
            df.sort_values("timestamp", ascending=True)
            .drop_duplicates(subset=["timestamp"], keep="last")
            .reset_index(drop=True)
        )
        return df.loc[:, OHLCV_COLUMNS]

    async def fetch_candles(
        self,
        symbol: str,
        timeframe: str,
        start_time: Optional[datetime] = None,
        end_time: Optional[datetime] = None,
        limit: int = 200,
        drop_unclosed: bool = True,
    ) -> List[CandleCreate]:
        """Async BaseMarketDataProvider-compatible candle fetch returning CandleCreate."""
        end_dt = ensure_utc_datetime(end_time or datetime.now(timezone.utc))
        if start_time is not None:
            start_dt = ensure_utc_datetime(start_time)
        else:
            tf_delta = get_timeframe_delta(timeframe)
            start_dt = end_dt - max(timedelta(days=5), tf_delta * max(limit * 4, 100))

        df = await asyncio.to_thread(
            self.fetch_historical_bars,
            symbol,
            timeframe,
            start_dt,
            end_dt,
            drop_unclosed,
        )
        if df.empty:
            return []
        if limit and len(df) > limit:
            df = df.iloc[-limit:]

        canonical = self._resolve_ticker(symbol)
        return [
            CandleCreate(
                symbol=canonical,
                timeframe=timeframe,
                timestamp=row.timestamp.to_pydatetime(),
                open=float(row.open),
                high=float(row.high),
                low=float(row.low),
                close=float(row.close),
                volume=float(row.volume),
                source="alpaca",
            )
            for row in df.itertuples(index=False)
        ]

    async def fetch_latest(
        self,
        symbol: str,
        timeframe: str,
        count: int = 50,
    ) -> List[CandleCreate]:
        return await self.fetch_candles(
            symbol=symbol,
            timeframe=timeframe,
            limit=count,
            drop_unclosed=True,
        )
