"""Unit tests for AlpacaProvider (hermetic, mocked StockHistoricalDataClient)."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pandas as pd
import pytest

from app.services.market_data.alpaca_provider import (
    OHLCV_COLUMNS,
    AlpacaProvider,
    AlpacaProviderError,
)


def _make_bar_set(rows: list[dict], symbol: str = "QQQ"):
    if not rows:
        return SimpleNamespace(df=pd.DataFrame())
    df = pd.DataFrame(rows)
    df["symbol"] = symbol
    df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True)
    df = df.set_index(["symbol", "timestamp"])
    return SimpleNamespace(df=df)


def test_alpaca_provider_initializes_from_settings(monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "ALPACA_API_KEY", "test_key_id")
    monkeypatch.setattr(settings, "ALPACA_SECRET_KEY", "test_secret")

    mock_client_cls = MagicMock()
    monkeypatch.setattr(
        "app.services.market_data.alpaca_provider.StockHistoricalDataClient",
        mock_client_cls,
    )

    provider = AlpacaProvider()
    mock_client_cls.assert_called_once_with(
        api_key="test_key_id",
        secret_key="test_secret",
    )
    assert provider.is_symbol_supported("QQQ") is True
    assert provider.is_symbol_supported("XAU/USD") is False


def test_alpaca_provider_requires_keys_without_injected_client(monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "ALPACA_API_KEY", None)
    monkeypatch.setattr(settings, "ALPACA_SECRET_KEY", None)

    with pytest.raises(AlpacaProviderError, match="ALPACA_API_KEY"):
        AlpacaProvider()


def test_fetch_historical_bars_formats_like_twelvedata_and_filters_invalid_rows():
    now = datetime.now(timezone.utc)
    t1 = (now - timedelta(hours=2)).replace(minute=0, second=0, microsecond=0)
    t2 = t1 + timedelta(minutes=15)
    t_bad = t1 + timedelta(minutes=30)
    t_forming = now  # ts + 15m > now

    mock_client = MagicMock()
    mock_client.get_stock_bars.return_value = _make_bar_set(
        [
            # Deliberately out of order + extra Alpaca columns (vwap, trade_count)
            {
                "timestamp": t2,
                "open": 502.0,
                "high": 503.5,
                "low": 501.5,
                "close": 503.0,
                "volume": 120000.0,
                "trade_count": 500.0,
                "vwap": 502.4,
            },
            {
                "timestamp": t1,
                "open": 500.0,
                "high": 502.5,
                "low": 499.5,
                "close": 502.0,
                "volume": 100000.0,
                "trade_count": 420.0,
                "vwap": 501.1,
            },
            # Invalid OHLC: high < open
            {
                "timestamp": t_bad,
                "open": 505.0,
                "high": 504.0,
                "low": 500.0,
                "close": 501.0,
                "volume": 1000.0,
                "trade_count": 10.0,
                "vwap": 502.0,
            },
            # Forming bar
            {
                "timestamp": t_forming,
                "open": 503.0,
                "high": 504.0,
                "low": 502.5,
                "close": 503.5,
                "volume": 5000.0,
                "trade_count": 20.0,
                "vwap": 503.2,
            },
        ]
    )

    provider = AlpacaProvider(api_key="k", secret_key="s", client=mock_client)
    df = provider.fetch_historical_bars(
        symbol="QQQ",
        timeframe="15m",
        start=t1 - timedelta(hours=1),
        end=now + timedelta(minutes=15),
    )

    assert list(df.columns) == OHLCV_COLUMNS
    assert len(df) == 2
    assert provider.rejected_rows_count == 1
    assert df["timestamp"].iloc[0] == pd.Timestamp(t1)
    assert df["timestamp"].iloc[1] == pd.Timestamp(t2)
    assert isinstance(df["timestamp"].dtype, pd.DatetimeTZDtype)
    assert str(df["timestamp"].dt.tz) == "UTC"
    for col in ("open", "high", "low", "close", "volume"):
        assert df[col].dtype == "float64"


def test_fetch_historical_bars_empty_response():
    mock_client = MagicMock()
    mock_client.get_stock_bars.return_value = _make_bar_set([])

    provider = AlpacaProvider(api_key="k", secret_key="s", client=mock_client)
    df = provider.fetch_historical_bars(
        symbol="QQQ",
        timeframe="15m",
        start=datetime(2025, 1, 1, tzinfo=timezone.utc),
        end=datetime(2025, 1, 2, tzinfo=timezone.utc),
    )
    assert list(df.columns) == OHLCV_COLUMNS
    assert df.empty
