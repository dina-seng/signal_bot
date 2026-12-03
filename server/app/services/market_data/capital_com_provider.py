"""Capital.com REST Market Data Provider for US100 (Nasdaq 100 CFD).

Uses the Capital.com Open API v1 over REST (no WebSockets, suitable for Render
hosting) with ``CST`` and ``X-SECURITY-TOKEN`` session authentication.
"""

from __future__ import annotations

import asyncio
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Sequence

import httpx
import pandas as pd

from app.core.capital_config import (
    DEMO_BASE_URL,
    LIVE_BASE_URL,
    CapitalConfigError,
    infer_capital_env_from_url,
    resolve_capital_credentials,
    resolve_capital_env,
)
from app.core.config import settings
from app.core.logging import logger
from app.schemas.candle import CandleCreate
from app.schemas.market import QuoteResponse
from app.services.market_data.base import BaseMarketDataProvider
from app.services.market_data.freshness import ensure_utc_datetime, get_timeframe_delta
from app.services.market_data.symbols import (
    UnknownSymbolError,
    get_provider_symbol,
    normalize_symbol,
)

OHLCV_COLUMNS: List[str] = ["timestamp", "open", "high", "low", "close", "volume"]
DEFAULT_CAPITAL_COM_BASE_URL = "https://api-capital.backend-capital.com"
MAX_BARS_PER_REQUEST = 1000
PAGINATION_BAR_STEP = 900
DEFAULT_SESSION_TTL_SECONDS = 540.0  # Refresh proactively before Capital.com's 10m idle timeout


class CapitalComProviderError(Exception):
    """Raised when Capital.com market data configuration or API requests fail."""


class CapitalComAuthError(CapitalComProviderError):
    """Raised when Capital.com session authentication fails."""


class CapitalComProvider(BaseMarketDataProvider):
    """Historical and latest bar provider backed by the Capital.com REST API."""

    TIMEFRAME_MAP: Dict[str, str] = {
        "1m": "MINUTE",
        "1min": "MINUTE",
        "5m": "MINUTE_5",
        "5min": "MINUTE_5",
        "15m": "MINUTE_15",
        "15min": "MINUTE_15",
        "30m": "MINUTE_30",
        "30min": "MINUTE_30",
        "1h": "HOUR",
        "1hour": "HOUR",
        "4h": "HOUR_4",
        "4hour": "HOUR_4",
        "1d": "DAY",
        "1day": "DAY",
        "1w": "WEEK",
        "1week": "WEEK",
    }

    SUPPORTED_SYMBOLS: List[str] = ["US100"]

    def __init__(
        self,
        api_key: Optional[str] = None,
        email: Optional[str] = None,
        password: Optional[str] = None,
        base_url: Optional[str] = None,
        env: Optional[str] = None,
        client: Optional[httpx.Client] = None,
        timeout: float = 15.0,
        price_side: str = "mid",
        session_ttl_seconds: float = DEFAULT_SESSION_TTL_SECONDS,
        max_retries: int = 3,
        symbol_whitelist: Optional[Sequence[str]] = None,
    ) -> None:
        if api_key is not None or email is not None or password is not None:
            self.api_key = api_key if api_key is not None else getattr(settings, "CAPITAL_COM_API_KEY", None)
            self.email = email if email is not None else getattr(settings, "CAPITAL_COM_EMAIL", None)
            self.password = password if password is not None else getattr(settings, "CAPITAL_COM_PASSWORD", None)
        else:
            try:
                k, e, p = resolve_capital_credentials(
                    capital_api_key=getattr(settings, "CAPITAL_COM_API_KEY", None),
                    cap_api_key=getattr(settings, "CAP_API_KEY", None),
                    capital_email=getattr(settings, "CAPITAL_COM_EMAIL", None),
                    cap_identifier=getattr(settings, "CAP_IDENTIFIER", None),
                    capital_password=getattr(settings, "CAPITAL_COM_PASSWORD", None),
                    cap_password=getattr(settings, "CAP_API_PASSWORD", None),
                )
                self.api_key, self.email, self.password = k, e, p
            except CapitalConfigError as exc:
                if client is None:
                    raise CapitalComProviderError(str(exc)) from exc
                self.api_key = None
                self.email = None
                self.password = None

        raw_base = (
            base_url
            if base_url is not None
            else getattr(settings, "CAPITAL_COM_BASE_URL", None)
        )
        cfg_cap_com_env = getattr(settings, "CAPITAL_COM_ENV", None)
        cfg_cap_env = getattr(settings, "CAP_ENV", None)

        if base_url is not None:
            url_env = infer_capital_env_from_url(base_url)
            if env is not None:
                resolved_env, resolved_url, _ = resolve_capital_env(
                    requested_env=env,
                    base_url=base_url,
                )
                self.env = resolved_env
                self.base_url = resolved_url
            else:
                self.env = url_env or "custom"
                self.base_url = base_url.rstrip("/")
        elif env is not None or cfg_cap_com_env or cfg_cap_env or raw_base:
            try:
                resolved_env, resolved_url, _ = resolve_capital_env(
                    requested_env=env,
                    capital_com_env=cfg_cap_com_env,
                    cap_env=cfg_cap_env,
                    base_url=raw_base,
                )
                self.env = resolved_env
                self.base_url = resolved_url
            except CapitalConfigError as exc:
                raise CapitalComProviderError(str(exc)) from exc
        elif client is not None:
            # Injected HTTP client in hermetic unit tests
            self.env = "live"
            self.base_url = DEFAULT_CAPITAL_COM_BASE_URL
        else:
            raise CapitalComProviderError(
                "Ambiguous Capital.com environment: explicitly set CAPITAL_COM_ENV ('demo' or 'live') "
                "or CAPITAL_COM_BASE_URL."
            )
        self.timeout = timeout
        self.price_side = (price_side or "mid").strip().lower()
        if self.price_side not in ("mid", "bid", "ask"):
            raise ValueError(
                f"Invalid price_side '{price_side}'. Must be 'mid', 'bid', or 'ask'."
            )
        self.session_ttl_seconds = session_ttl_seconds
        self.max_retries = max(1, max_retries)
        self.rejected_rows_count: int = 0
        self.symbol_whitelist: List[str] = [
            s.strip().upper() for s in (symbol_whitelist or self.SUPPORTED_SYMBOLS)
        ]

        self.cst: Optional[str] = None
        self.security_token: Optional[str] = None
        self._last_activity_monotonic: Optional[float] = None

        self._owns_client = client is None
        if client is not None:
            self.client = client
        else:
            if not self.api_key or not self.email or not self.password:
                raise CapitalComProviderError(
                    "CAPITAL_COM_API_KEY, CAPITAL_COM_EMAIL, and CAPITAL_COM_PASSWORD "
                    "must be configured."
                )
            self.client = httpx.Client(timeout=self.timeout)

    def close(self) -> None:
        """Close the underlying HTTP client if owned by this provider."""
        if self._owns_client and self.client is not None:
            self.client.close()

    def __enter__(self) -> "CapitalComProvider":
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()

    @classmethod
    def _map_timeframe(cls, timeframe: str) -> str:
        key = (timeframe or "").strip().lower()
        if key not in cls.TIMEFRAME_MAP:
            raise ValueError(
                f"Unsupported Capital.com timeframe '{timeframe}'. "
                f"Supported: {sorted(cls.TIMEFRAME_MAP)}"
            )
        return cls.TIMEFRAME_MAP[key]

    @staticmethod
    def _resolve_epic(symbol: str) -> str:
        clean = (symbol or "").strip().upper()
        if not clean:
            raise ValueError("Symbol cannot be empty.")
        try:
            canonical = normalize_symbol(clean)
            return get_provider_symbol(canonical, "capital_com")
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

    @staticmethod
    def _get_header_ci(headers: Any, target: str) -> Optional[str]:
        """Case-insensitive header lookup supporting both httpx.Headers and plain dicts."""
        if headers is None:
            return None
        target_lower = target.lower()
        for k, v in headers.items():
            if str(k).lower() == target_lower:
                return str(v) if v is not None else None
        return None

    def _is_session_active(self) -> bool:
        if not self.cst or not self.security_token or self._last_activity_monotonic is None:
            return False
        return (time.monotonic() - self._last_activity_monotonic) < self.session_ttl_seconds

    def authenticate(self, force: bool = False) -> Dict[str, str]:
        """Authenticate with Capital.com ``POST /api/v1/session`` and store session tokens.

        Returns a dict containing ``CST`` and ``X-SECURITY-TOKEN``.
        """
        if not force and self._is_session_active():
            return {
                "CST": self.cst or "",
                "X-SECURITY-TOKEN": self.security_token or "",
            }

        if not self.api_key or not self.email or not self.password:
            raise CapitalComAuthError(
                "CAPITAL_COM_API_KEY, CAPITAL_COM_EMAIL, and CAPITAL_COM_PASSWORD "
                "are required for authentication."
            )

        url = f"{self.base_url}/api/v1/session"
        headers = {
            "X-CAP-API-KEY": self.api_key,
            "Content-Type": "application/json",
        }
        payload = {
            "identifier": self.email,
            "password": self.password,
            "encryptedPassword": False,
        }

        try:
            response = self.client.post(url, headers=headers, json=payload)
        except Exception as exc:
            raise CapitalComAuthError(f"Capital.com session request failed: {exc}") from exc

        if response.status_code >= 400:
            raise CapitalComAuthError(
                f"Capital.com authentication failed with HTTP {response.status_code}: "
                f"{response.text}"
            )

        cst = self._get_header_ci(response.headers, "CST")
        security_token = self._get_header_ci(response.headers, "X-SECURITY-TOKEN")
        if not cst or not security_token:
            raise CapitalComAuthError(
                "Capital.com session response missing CST or X-SECURITY-TOKEN headers."
            )

        self.cst = cst
        self.security_token = security_token
        self._last_activity_monotonic = time.monotonic()
        logger.info(
            f"Authenticated with Capital.com REST API session (env={self.env}, base_url={self.base_url})."
        )
        return {"CST": self.cst, "X-SECURITY-TOKEN": self.security_token}

    def _auth_headers(self) -> Dict[str, str]:
        if not self._is_session_active():
            self.authenticate()
        return {
            "X-CAP-API-KEY": self.api_key or "",
            "CST": self.cst or "",
            "X-SECURITY-TOKEN": self.security_token or "",
            "Content-Type": "application/json",
        }

    def _request_prices(
        self,
        epic: str,
        resolution: str,
        start_utc: Optional[datetime] = None,
        end_utc: Optional[datetime] = None,
        max_bars: int = MAX_BARS_PER_REQUEST,
    ) -> List[Dict[str, Any]]:
        """Execute a single ``GET /api/v1/prices/{epic}`` request with auth & retry."""
        url = f"{self.base_url}/api/v1/prices/{epic}"
        params: Dict[str, Any] = {
            "resolution": resolution,
            "max": min(max(1, int(max_bars)), MAX_BARS_PER_REQUEST),
        }
        if start_utc is not None:
            params["from"] = start_utc.strftime("%Y-%m-%dT%H:%M:%S")
        if end_utc is not None:
            params["to"] = end_utc.strftime("%Y-%m-%dT%H:%M:%S")

        reauthenticated = False
        for attempt in range(self.max_retries):
            headers = self._auth_headers()
            try:
                response = self.client.get(url, headers=headers, params=params)
            except Exception as exc:
                if attempt == self.max_retries - 1:
                    raise CapitalComProviderError(
                        f"Capital.com price request failed for {epic} [{resolution}]: {exc}"
                    ) from exc
                time.sleep(min(2 ** attempt, 4))
                continue

            if response.status_code == 401 and not reauthenticated:
                reauthenticated = True
                self.authenticate(force=True)
                continue

            if response.status_code == 429 and attempt < self.max_retries - 1:
                time.sleep(min(2 ** attempt, 5))
                continue

            if response.status_code == 404:
                try:
                    err_body = response.json()
                except Exception:
                    err_body = {}
                if err_body.get("errorCode") == "error.prices.not-found":
                    self._last_activity_monotonic = time.monotonic()
                    return []

            if response.status_code >= 400:
                raise CapitalComProviderError(
                    f"Capital.com prices API returned HTTP {response.status_code} "
                    f"for {epic} [{resolution}]: {response.text}"
                )

            self._last_activity_monotonic = time.monotonic()
            try:
                data = response.json()
            except Exception as exc:
                raise CapitalComProviderError(
                    f"Capital.com prices API returned invalid JSON for {epic}: {exc}"
                ) from exc

            prices = data.get("prices")
            if not prices:
                return []
            if not isinstance(prices, list):
                raise CapitalComProviderError(
                    f"Unexpected 'prices' payload type for {epic}: {type(prices).__name__}"
                )
            return prices

        raise CapitalComProviderError(
            f"Capital.com price request exhausted retries for {epic} [{resolution}]."
        )

    def _extract_price(self, price_field: Any) -> Optional[float]:
        """Extract scalar OHLC value from Capital.com's bid/ask/lastTraded object."""
        if price_field is None:
            return None
        if isinstance(price_field, (int, float)):
            return float(price_field)
        if not isinstance(price_field, dict):
            return None

        bid = price_field.get("bid")
        ask = price_field.get("ask")
        last_traded = price_field.get("lastTraded")

        if self.price_side == "bid":
            val = bid if bid is not None else (ask if ask is not None else last_traded)
        elif self.price_side == "ask":
            val = ask if ask is not None else (bid if bid is not None else last_traded)
        else:  # "mid"
            if bid is not None and ask is not None:
                return (float(bid) + float(ask)) / 2.0
            val = bid if bid is not None else (ask if ask is not None else last_traded)

        return float(val) if val is not None else None

    def _parse_prices_to_frame(
        self,
        raw_prices: List[Dict[str, Any]],
        epic: str,
        timeframe: str,
        drop_unclosed: bool,
    ) -> pd.DataFrame:
        if not raw_prices:
            return self._empty_frame()

        rows: List[Dict[str, Any]] = []
        for item in raw_prices:
            ts_raw = item.get("snapshotTimeUTC") or item.get("snapshotTime")
            vol_raw = item.get("lastTradedVolume")
            rows.append(
                {
                    "timestamp": ts_raw,
                    "open": self._extract_price(item.get("openPrice")),
                    "high": self._extract_price(item.get("highPrice")),
                    "low": self._extract_price(item.get("lowPrice")),
                    "close": self._extract_price(item.get("closePrice")),
                    "volume": 0.0 if vol_raw is None else vol_raw,
                }
            )

        df = pd.DataFrame(rows, columns=OHLCV_COLUMNS)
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
                f"Capital.com rejected {rejected}/{total_rows} invalid OHLC rows for {epic}."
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

    def fetch_historical_bars(
        self,
        symbol: str = "US100",
        timeframe: str = "5m",
        start: Optional[datetime] = None,
        end: Optional[datetime] = None,
        limit: Optional[int] = None,
        drop_unclosed: bool = True,
    ) -> pd.DataFrame:
        """Fetch historical OHLCV bars formatted identically to existing providers.

        Returns a DataFrame with columns ``['timestamp', 'open', 'high', 'low',
        'close', 'volume']``, sorted ascending by UTC ``timestamp``.
        """
        epic = self._resolve_epic(symbol)
        resolution = self._map_timeframe(timeframe)
        tf_delta = get_timeframe_delta(timeframe)

        start_utc = ensure_utc_datetime(start)
        end_utc = ensure_utc_datetime(end)
        if start_utc is not None and end_utc is not None and end_utc <= start_utc:
            raise ValueError("end must be strictly after start.")

        all_prices: List[Dict[str, Any]] = []
        if start_utc is not None:
            effective_end = end_utc or datetime.now(timezone.utc)
            window_span = tf_delta * PAGINATION_BAR_STEP
            cursor = start_utc
            while cursor < effective_end:
                chunk_end = min(cursor + window_span, effective_end)
                chunk = self._request_prices(
                    epic=epic,
                    resolution=resolution,
                    start_utc=cursor,
                    end_utc=chunk_end,
                    max_bars=MAX_BARS_PER_REQUEST,
                )
                all_prices.extend(chunk)
                cursor = chunk_end
        else:
            req_limit = limit if limit is not None else 200
            if end_utc is not None and req_limit > MAX_BARS_PER_REQUEST:
                start_derived = end_utc - (tf_delta * req_limit)
                return self.fetch_historical_bars(
                    symbol=symbol,
                    timeframe=timeframe,
                    start=start_derived,
                    end=end_utc,
                    limit=limit,
                    drop_unclosed=drop_unclosed,
                )
            fetch_max = (
                min(req_limit + 1, MAX_BARS_PER_REQUEST)
                if drop_unclosed and req_limit < MAX_BARS_PER_REQUEST
                else req_limit
            )
            all_prices = self._request_prices(
                epic=epic,
                resolution=resolution,
                end_utc=end_utc,
                max_bars=fetch_max,
            )

        df = self._parse_prices_to_frame(
            raw_prices=all_prices,
            epic=epic,
            timeframe=timeframe,
            drop_unclosed=drop_unclosed,
        )
        if df.empty:
            return df

        if start_utc is not None:
            df = df[df["timestamp"] >= pd.Timestamp(start_utc)]
        if end_utc is not None:
            df = df[df["timestamp"] <= pd.Timestamp(end_utc)]
        if limit is not None and limit > 0 and len(df) > limit:
            df = df.iloc[-limit:]

        return df.reset_index(drop=True).loc[:, OHLCV_COLUMNS]

    def fetch_5m_candles(
        self,
        symbol: str = "US100",
        start: Optional[datetime] = None,
        end: Optional[datetime] = None,
        limit: Optional[int] = None,
        drop_unclosed: bool = True,
    ) -> pd.DataFrame:
        """Fetch historical 5-minute candles for ``symbol`` (default ``US100``)."""
        return self.fetch_historical_bars(
            symbol=symbol,
            timeframe="5m",
            start=start,
            end=end,
            limit=limit,
            drop_unclosed=drop_unclosed,
        )

    def fetch_daily_candles(
        self,
        symbol: str = "US100",
        start: Optional[datetime] = None,
        end: Optional[datetime] = None,
        limit: Optional[int] = None,
        drop_unclosed: bool = True,
    ) -> pd.DataFrame:
        """Fetch historical Daily candles for ``symbol`` (default ``US100``)."""
        return self.fetch_historical_bars(
            symbol=symbol,
            timeframe="1d",
            start=start,
            end=end,
            limit=limit,
            drop_unclosed=drop_unclosed,
        )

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
            start_dt: Optional[datetime] = ensure_utc_datetime(start_time)
        else:
            tf_delta = get_timeframe_delta(timeframe)
            start_dt = end_dt - max(timedelta(days=2), tf_delta * max(limit * 2, 100))

        df = await asyncio.to_thread(
            self.fetch_historical_bars,
            symbol,
            timeframe,
            start_dt,
            end_dt,
            limit,
            drop_unclosed,
        )
        if df.empty:
            return []

        canonical = self._resolve_epic(symbol)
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
                source="capital_com",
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

    async def fetch_quote(self, symbol: str) -> Optional[QuoteResponse]:
        """Fetch latest quote for US100 from Capital.com REST prices endpoint."""
        epic = self._resolve_epic(symbol)
        raw_prices = await asyncio.to_thread(
            self._request_prices,
            epic=epic,
            resolution="MINUTE_5",
            max_bars=2,
        )
        if not raw_prices:
            return None

        latest = raw_prices[-1]
        close_field = latest.get("closePrice") or {}
        bid = close_field.get("bid") if isinstance(close_field, dict) else None
        ask = close_field.get("ask") if isinstance(close_field, dict) else None
        mid = self._extract_price(close_field)
        if mid is None or mid <= 0:
            return None

        high_val = self._extract_price(latest.get("highPrice"))
        low_val = self._extract_price(latest.get("lowPrice"))
        vol_raw = latest.get("lastTradedVolume")
        ts_raw = latest.get("snapshotTimeUTC") or latest.get("snapshotTime")
        if ts_raw:
            parsed_ts = pd.to_datetime(ts_raw, utc=True, errors="coerce")
            ts_dt = (
                parsed_ts.to_pydatetime()
                if pd.notna(parsed_ts)
                else datetime.now(timezone.utc)
            )
        else:
            ts_dt = datetime.now(timezone.utc)

        return QuoteResponse(
            symbol=epic,
            price=float(mid),
            bid=float(bid) if bid is not None else None,
            ask=float(ask) if ask is not None else None,
            high=float(high_val) if high_val is not None else None,
            low=float(low_val) if low_val is not None else None,
            volume=float(vol_raw) if vol_raw is not None else 0.0,
            timestamp=ts_dt,
            source="capital_com",
            provider="capital_com",
            provider_symbol=epic,
        )
