"""Unit tests for CapitalComProvider (hermetic, mocked httpx.Client)."""

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional
from unittest.mock import MagicMock

import httpx
import pandas as pd
import pytest

from app.services.market_data.capital_com_provider import (
    OHLCV_COLUMNS,
    CapitalComAuthError,
    CapitalComProvider,
    CapitalComProviderError,
)


def _make_response(
    status_code: int = 200,
    json_data: Any = None,
    headers: Optional[Dict[str, str]] = None,
    text: str = "",
) -> MagicMock:
    resp = MagicMock(spec=httpx.Response)
    resp.status_code = status_code
    resp.headers = httpx.Headers(headers or {})
    resp.json.return_value = json_data if json_data is not None else {}
    resp.text = text or ""
    return resp


def _make_price_bar(
    ts: datetime,
    bid_open: float,
    bid_high: float,
    bid_low: float,
    bid_close: float,
    spread: float = 1.0,
    volume: float = 100.0,
) -> Dict[str, Any]:
    return {
        "snapshotTime": ts.strftime("%Y-%m-%dT%H:%M:%S"),
        "snapshotTimeUTC": ts.strftime("%Y-%m-%dT%H:%M:%S"),
        "openPrice": {"bid": bid_open, "ask": bid_open + spread, "lastTraded": None},
        "highPrice": {"bid": bid_high, "ask": bid_high + spread, "lastTraded": None},
        "lowPrice": {"bid": bid_low, "ask": bid_low + spread, "lastTraded": None},
        "closePrice": {"bid": bid_close, "ask": bid_close + spread, "lastTraded": None},
        "lastTradedVolume": volume,
    }


def test_capital_com_provider_initializes_from_settings(monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "CAPITAL_COM_API_KEY", "test_cap_key")
    monkeypatch.setattr(settings, "CAPITAL_COM_EMAIL", "trader@example.com")
    monkeypatch.setattr(settings, "CAPITAL_COM_PASSWORD", "secret_pw")
    monkeypatch.setattr(
        settings, "CAPITAL_COM_BASE_URL", "https://demo-api-capital.backend-capital.com/"
    )

    provider = CapitalComProvider()
    try:
        assert provider.api_key == "test_cap_key"
        assert provider.email == "trader@example.com"
        assert provider.password == "secret_pw"
        assert provider.base_url == "https://demo-api-capital.backend-capital.com"
        assert provider.is_symbol_supported("US100") is True
        assert provider.is_symbol_supported("XAU/USD") is False
    finally:
        provider.close()


def test_capital_com_provider_requires_credentials_without_injected_client(monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "CAPITAL_COM_API_KEY", None)
    monkeypatch.setattr(settings, "CAPITAL_COM_EMAIL", None)
    monkeypatch.setattr(settings, "CAPITAL_COM_PASSWORD", None)

    with pytest.raises(CapitalComProviderError, match="CAPITAL_COM_API_KEY"):
        CapitalComProvider()


def test_authenticate_posts_session_and_stores_tokens():
    mock_client = MagicMock(spec=httpx.Client)
    mock_client.post.return_value = _make_response(
        status_code=200,
        json_data={"currentAccountId": "acc-1"},
        headers={"cst": "cst_token_123", "x-security-token": "sec_token_456"},
    )

    provider = CapitalComProvider(
        api_key="my_api_key",
        email="user@example.com",
        password="my_password",
        base_url="https://api-capital.backend-capital.com",
        client=mock_client,
    )

    tokens = provider.authenticate()

    assert tokens == {"CST": "cst_token_123", "X-SECURITY-TOKEN": "sec_token_456"}
    assert provider.cst == "cst_token_123"
    assert provider.security_token == "sec_token_456"

    mock_client.post.assert_called_once_with(
        "https://api-capital.backend-capital.com/api/v1/session",
        headers={
            "X-CAP-API-KEY": "my_api_key",
            "Content-Type": "application/json",
        },
        json={
            "identifier": "user@example.com",
            "password": "my_password",
            "encryptedPassword": False,
        },
    )

    # Second call within TTL reuses active session without hitting POST /session again
    provider.authenticate()
    assert mock_client.post.call_count == 1


def test_authenticate_raises_on_http_error_or_missing_headers():
    mock_client = MagicMock(spec=httpx.Client)
    mock_client.post.return_value = _make_response(status_code=401, text="Unauthorized")

    provider = CapitalComProvider(
        api_key="k", email="e@x.com", password="p", client=mock_client
    )
    with pytest.raises(CapitalComAuthError, match="HTTP 401"):
        provider.authenticate()

    mock_client.post.return_value = _make_response(status_code=200, headers={"CST": "only_cst"})
    with pytest.raises(CapitalComAuthError, match="X-SECURITY-TOKEN"):
        provider.authenticate()


def test_fetch_5m_candles_formats_dataframe_and_filters_invalid_rows():
    now = datetime.now(timezone.utc)
    t1 = (now - timedelta(hours=2)).replace(minute=0, second=0, microsecond=0)
    t2 = t1 + timedelta(minutes=5)
    t_bad = t1 + timedelta(minutes=10)
    t_forming = now  # ts + 5m > now

    mock_client = MagicMock(spec=httpx.Client)
    mock_client.post.return_value = _make_response(
        status_code=200,
        headers={"CST": "cst_1", "X-SECURITY-TOKEN": "sec_1"},
    )
    mock_client.get.return_value = _make_response(
        status_code=200,
        json_data={
            "prices": [
                # Deliberately out of order
                _make_price_bar(t2, 20010.0, 20025.0, 20005.0, 20020.0, spread=2.0, volume=150.0),
                _make_price_bar(t1, 20000.0, 20015.0, 19995.0, 20010.0, spread=2.0, volume=120.0),
                # Invalid OHLC: high < open
                _make_price_bar(t_bad, 20050.0, 20040.0, 20000.0, 20010.0, spread=2.0, volume=50.0),
                # Forming candle
                _make_price_bar(t_forming, 20020.0, 20030.0, 20015.0, 20025.0, spread=2.0, volume=10.0),
            ]
        },
    )

    provider = CapitalComProvider(
        api_key="k",
        email="e@x.com",
        password="p",
        base_url="https://api-capital.backend-capital.com",
        client=mock_client,
    )
    df = provider.fetch_5m_candles(
        symbol="US100",
        start=t1 - timedelta(minutes=5),
        end=now + timedelta(minutes=5),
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

    # Mid price = (bid + (bid + 2.0)) / 2 = bid + 1.0
    assert df["open"].iloc[0] == pytest.approx(20001.0)
    assert df["close"].iloc[0] == pytest.approx(20011.0)

    # Verify headers and resolution=MINUTE_5
    mock_client.get.assert_called_once()
    call_kwargs = mock_client.get.call_args.kwargs
    assert mock_client.get.call_args.args[0].endswith("/api/v1/prices/US100")
    assert call_kwargs["params"]["resolution"] == "MINUTE_5"
    assert call_kwargs["headers"]["CST"] == "cst_1"
    assert call_kwargs["headers"]["X-SECURITY-TOKEN"] == "sec_1"
    assert call_kwargs["headers"]["X-CAP-API-KEY"] == "k"


def test_fetch_daily_candles_uses_day_resolution_and_reauthenticates_on_401():
    d1 = datetime(2026, 11, 20, 0, 0, tzinfo=timezone.utc)
    d2 = datetime(2026, 11, 21, 0, 0, tzinfo=timezone.utc)

    mock_client = MagicMock(spec=httpx.Client)
    mock_client.post.side_effect = [
        _make_response(200, headers={"CST": "cst_old", "X-SECURITY-TOKEN": "sec_old"}),
        _make_response(200, headers={"CST": "cst_new", "X-SECURITY-TOKEN": "sec_new"}),
    ]
    mock_client.get.side_effect = [
        _make_response(401, text="error.invalid.session.token"),
        _make_response(
            200,
            json_data={
                "prices": [
                    _make_price_bar(d1, 20100.0, 20200.0, 20050.0, 20150.0, spread=2.0, volume=1000),
                    _make_price_bar(d2, 20150.0, 20300.0, 20120.0, 20280.0, spread=2.0, volume=1100),
                ]
            },
        ),
    ]

    provider = CapitalComProvider(
        api_key="k",
        email="e@x.com",
        password="p",
        price_side="bid",
        client=mock_client,
    )
    df = provider.fetch_daily_candles(symbol="US100", limit=10)

    assert list(df.columns) == OHLCV_COLUMNS
    assert len(df) == 2
    assert df["open"].iloc[0] == pytest.approx(20100.0)
    assert df["close"].iloc[1] == pytest.approx(20280.0)
    assert mock_client.post.call_count == 2
    assert mock_client.get.call_count == 2
    assert mock_client.get.call_args_list[-1].kwargs["params"]["resolution"] == "DAY"
    assert mock_client.get.call_args_list[-1].kwargs["headers"]["CST"] == "cst_new"


def test_fetch_historical_bars_empty_and_not_found():
    mock_client = MagicMock(spec=httpx.Client)
    mock_client.post.return_value = _make_response(
        200, headers={"CST": "cst", "X-SECURITY-TOKEN": "sec"}
    )
    mock_client.get.side_effect = [
        _make_response(200, json_data={"prices": []}),
        _make_response(404, json_data={"errorCode": "error.prices.not-found"}),
    ]

    provider = CapitalComProvider(api_key="k", email="e@x.com", password="p", client=mock_client)
    start = datetime(2026, 11, 1, tzinfo=timezone.utc)
    end = datetime(2026, 11, 2, tzinfo=timezone.utc)

    df_empty = provider.fetch_5m_candles(start=start, end=end)
    assert list(df_empty.columns) == OHLCV_COLUMNS
    assert df_empty.empty

    df_not_found = provider.fetch_daily_candles(start=start, end=end)
    assert list(df_not_found.columns) == OHLCV_COLUMNS
    assert df_not_found.empty


def test_fetch_historical_bars_paginates_large_windows():
    start = datetime(2026, 10, 1, 0, 0, tzinfo=timezone.utc)
    end = start + timedelta(days=6)  # > 900 5m bars (900 * 5m = 3.125 days -> 2 chunks)

    mock_client = MagicMock(spec=httpx.Client)
    mock_client.post.return_value = _make_response(
        200, headers={"CST": "cst", "X-SECURITY-TOKEN": "sec"}
    )
    mock_client.get.side_effect = [
        _make_response(
            200,
            json_data={"prices": [_make_price_bar(start, 20000.0, 20010.0, 19990.0, 20005.0)]},
        ),
        _make_response(
            200,
            json_data={
                "prices": [
                    _make_price_bar(
                        start + timedelta(days=4), 20050.0, 20060.0, 20040.0, 20055.0
                    )
                ]
            },
        ),
    ]

    provider = CapitalComProvider(api_key="k", email="e@x.com", password="p", client=mock_client)
    df = provider.fetch_5m_candles(start=start, end=end)

    assert mock_client.get.call_count == 2
    assert len(df) == 2
    assert list(df.columns) == OHLCV_COLUMNS


@pytest.mark.asyncio
async def test_async_fetch_candles_and_fetch_latest():
    t1 = (datetime.now(timezone.utc) - timedelta(hours=1)).replace(second=0, microsecond=0)
    mock_client = MagicMock(spec=httpx.Client)
    mock_client.post.return_value = _make_response(
        200, headers={"CST": "cst", "X-SECURITY-TOKEN": "sec"}
    )
    mock_client.get.return_value = _make_response(
        200,
        json_data={"prices": [_make_price_bar(t1, 20500.0, 20510.0, 20490.0, 20505.0, spread=0.0)]},
    )

    provider = CapitalComProvider(api_key="k", email="e@x.com", password="p", client=mock_client)
    candles = await provider.fetch_latest(symbol="US100", timeframe="5m", count=1)

    assert len(candles) == 1
    c = candles[0]
    assert c.symbol == "US100"
    assert c.timeframe == "5m"
    assert c.timestamp == t1
    assert c.open == 20500.0
    assert c.close == 20505.0
    assert c.source == "capital_com"
