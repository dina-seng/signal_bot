"""Application configuration management using Pydantic Settings."""

import logging
from typing import Annotated, Dict, List, Optional
from pydantic import AliasChoices, Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict
import json

from app.core.capital_config import validate_capital_startup_config

# Centralized single source of truth for active traded instruments.
# EUR/USD and USD/JPY failed multi-asset Track 1 validation (negative/flat
# expectancy) and are explicitly disabled for live SMC scanning & execution.
# Multi-asset pip/sizing infrastructure remains preserved in asset_config.py.
ACTIVE_SYMBOLS: List[str] = ["XAU/USD"]
ARCHIVED_FOREX_SYMBOLS: List[str] = ["EUR/USD", "USD/JPY"]


class Settings(BaseSettings):
    """Central configuration for the Forex Market Analysis & Signal Bot."""

    # Project metadata
    PROJECT_NAME: str = "QuantView Proprietary Platform"
    API_TITLE: str = "QuantView Proprietary API"
    API_DESCRIPTION: str = (
        "Proprietary algorithmic trading, risk, and signal platform API. "
        "All rights reserved."
    )
    APP_ENV: str = "development"
    LOG_LEVEL: str = "INFO"

    # Database
    DATABASE_URL: str = "sqlite:///./trade.db"

    # Market Instruments and Timeframes (Strict Single-Asset: ACTIVE_SYMBOLS)
    SUPPORTED_SYMBOLS: List[str] = list(ACTIVE_SYMBOLS)
    DISABLED_LIVE_SYMBOLS: List[str] = list(ARCHIVED_FOREX_SYMBOLS)
    SUPPORTED_TIMEFRAMES: List[str] = ["15m", "1h", "4h"]

    # Market Structure & Analysis Strategy Config (Milestones 2-6)
    SWING_LOOKBACK: int = Field(default=2, ge=1, description="Candle lookback for swing high/low")
    SR_TOLERANCE_PERCENT: float = Field(default=0.1, ge=0.01, description="Support/Resistance grouping tolerance %")
    EMA_FAST: int = 20
    EMA_MID: int = 50
    EMA_SLOW: int = 200
    RSI_PERIOD: int = 14
    ATR_PERIOD: int = 14

    # Scoring & Risk Parameters
    MIN_SETUP_SCORE: float = Field(
        # Aligned with the canonical Baseline v2 strategy floor (60.0).
        default=60.0,
        ge=0.0,
        le=100.0,
        validation_alias=AliasChoices("MIN_SETUP_SCORE", "MIN_CONFLUENCE_SCORE"),
    )
    SMC_ALLOW_SHORT: bool = Field(
        default=False,
        description=(
            "Production Lock: Allow SMC SELL signals. Locked to False (Long-Only "
            "Live Dynamic-Buffered alpha: 20pt SL floor, 25pt cap, 3.0R TP, single-slot)."
        ),
    )
    MIN_RR: float = Field(
        default=2.0,
        ge=1.0,
        validation_alias=AliasChoices("MIN_RR", "MIN_RR_TP1"),
    )
    PARTIAL_CLOSE_AT_TP1: bool = Field(
        default=False,
        description="Enable 50% scale-out at TP1 (legacy 2R/3R). Default: full 3R exit.",
    )
    MIN_RR_TP1: float = Field(
        default=3.0,
        ge=1.0,
        validation_alias=AliasChoices("MIN_RR_TP1", "MIN_RR"),
    )
    MIN_RR_TP2: float = Field(default=3.0, ge=1.0)
    BROKER_SPEC: str = Field(
        default="exness_standard_xauusd",
        description="Paper-trading broker lot specification profile",
    )
    MAX_LOT_SIZE: float = Field(
        default=100.0,
        ge=0.01,
        description="Upper lot bound for paper execution (config-driven, never hardcoded at call sites)",
    )
    MAX_OPEN_POSITIONS: int = Field(
        default=1,
        ge=1,
        description="Single-slot cap per strategy account on open paper positions",
    )
    STRATEGY_ACCOUNT_IDS: Dict[str, int] = Field(
        default_factory=lambda: {"SMC": 1, "SMC_PRO": 2},
        description=(
            "Explicit strategy -> virtual account id routing. SMC uses the primary "
            "account, SMC_PRO uses the dedicated smc_pro_paper account. Accounts "
            "must be created explicitly (migration/seed); no auto-funding."
        ),
    )
    AUTO_EXEC_MAX_SL_POINTS: float = Field(
        default=15.0,
        gt=0,
        description="Max 15m structural SL distance (price points) eligible for auto-execution",
    )
    POST_SL_COOLDOWN_MINUTES: int = Field(
        default=30,
        ge=0,
        description="Minutes to block a new trade on a symbol after its last SL_HIT",
    )
    MAX_RISK_PERCENT: float = Field(
        default=5.0,
        ge=0.1,
        le=5.0,
        validation_alias=AliasChoices("MAX_RISK_PERCENT", "RISK_PER_ORDER_PCT"),
    )
    # Historical research/backtests keep their own default so a live paper-risk
    # change never silently mutates research signal populations.
    RESEARCH_RISK_PERCENT: float = Field(
        default=0.5,
        ge=0.1,
        le=5.0,
        description="Risk % used by research/backtest harnesses only",
    )

    # Backtesting & Execution Friction (USD per ounce for XAU/USD)
    XAUUSD_SPREAD: float = Field(
        default=0.30,
        ge=0.0,
        description="Execution spread in USD for XAU/USD",
        validation_alias=AliasChoices("XAUUSD_SPREAD", "BACKTEST_SPREAD_USD"),
    )
    XAUUSD_SLIPPAGE: float = Field(
        default=0.10,
        ge=0.0,
        description="Execution slippage in USD for XAU/USD",
        validation_alias=AliasChoices("XAUUSD_SLIPPAGE", "BACKTEST_SLIPPAGE_USD"),
    )

    # Fundamental & News Blackout (Milestone 5)
    NEWS_BLACKOUT_BEFORE_MINUTES: int = Field(
        default=30,
        validation_alias=AliasChoices("NEWS_BLACKOUT_BEFORE_MINUTES", "NEWS_BUFFER_PRE_MIN"),
    )
    NEWS_BLACKOUT_AFTER_MINUTES: int = Field(
        default=15,
        validation_alias=AliasChoices("NEWS_BLACKOUT_AFTER_MINUTES", "NEWS_BUFFER_POST_MIN"),
    )

    # Providers & External APIs
    MARKET_DATA_PROVIDER: str = "twelvedata"
    NEWS_PROVIDER: str = "forexfactory"
    MODE: str = Field(
        default="paper",
        validation_alias=AliasChoices("MODE", "APP_MODE"),
    )
    QUOTE_POLL_SECONDS: int = 15
    # Deprecated: provider labels are minute-rounded, so this can never trip. Kept for
    # config compatibility only; staleness is now derived from last_price_change_at.
    QUOTE_MAX_AGE_SECONDS: int = 120
    # Short TTL for live quote/candle provider ticks (single-flight cache in
    # front of the upstream provider).
    QUOTE_CACHE_TTL_SECONDS: float = Field(
        default=5.0,
        ge=0,
        description="TTL for cached quote/candle provider ticks (seconds)",
    )
    # API-layer quote *response* cache. Provider granularity is ~1 minute, so a
    # 60s response cache costs zero freshness while cutting provider credits.
    QUOTE_RESPONSE_CACHE_TTL_SECONDS: int = 60
    # With no recent dashboard heartbeat, fall back to a slow lazy refresh cadence.
    QUOTE_IDLE_CACHE_TTL_SECONDS: int = 300
    # A dashboard heartbeat younger than this counts as an active viewer.
    QUOTE_PRESENCE_TTL_SECONDS: int = 60
    # STALE when the price itself has not changed for this long during market hours.
    QUOTE_STALE_AFTER_SECONDS: int = 180
    QUOTE_MAX_DEVIATION_PCT: float = 0.05

    # API transport / dashboard aggregation (all tunables are env-driven)
    # Exact cross-origin frontend origins. Env values may be a single URL, a
    # comma-separated list, or a JSON list. Never empty: a silent empty value
    # makes CORSMiddleware reject every preflight with "no ACAO header".
    FRONTEND_ORIGIN: Annotated[List[str], NoDecode] = Field(
        default_factory=lambda: [
            "https://quanview.dinacreator.space",
            "http://localhost:3000",
        ],
        description="Allowed browser origins for credentialed CORS requests",
    )
    CORS_MAX_AGE_SECONDS: int = Field(
        default=86400,
        ge=0,
        description="Browser preflight cache lifetime for CORS (seconds)",
    )
    DASHBOARD_POLL_SECONDS: int = Field(
        default=15,
        ge=1,
        description="Main dashboard snapshot poll interval (seconds)",
    )
    DASHBOARD_CANDLE_LIMIT: int = Field(default=60, ge=1, le=500)
    DASHBOARD_DERIVED_LIMIT: int = Field(default=200, ge=20, le=2000)
    DASHBOARD_NEWS_LIMIT: int = Field(default=30, ge=1, le=500)
    DASHBOARD_SIGNALS_LIMIT: int = Field(default=25, ge=1, le=500)
    DASHBOARD_TRADE_HISTORY_LIMIT: int = Field(default=50, ge=1, le=500)

    # Fast exit monitor (app-side fallback; no external broker integration exists)
    POSITION_MONITOR_ENABLED: bool = True
    POSITION_MONITOR_INTERVAL_SECONDS: float = Field(default=0.5, gt=0)
    POSITION_MONITOR_SYMBOL: str = "XAU/USD"

    # Provider cache + request coalescing
    PROVIDER_CACHE_ENABLED: bool = True
    DERIVED_CACHE_TTL_SECONDS: float = Field(
        default=30.0,
        ge=0,
        description="TTL for derived indicators/structure/liquidity results (seconds)",
    )
    STALE_ON_THROTTLE: bool = Field(
        default=True,
        description="Serve the last-good cached value when the upstream provider throttles",
    )
    LATENCY_SAMPLE_SIZE: int = Field(
        default=200,
        ge=10,
        description="Number of recent request latency samples kept in memory",
    )
    YAHOO_GOLD_SYMBOL: str = "XAUUSD=X"
    TWELVE_DATA_API_KEY: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices("TWELVE_DATA_API_KEY", "TWELVEDATA_API_KEY"),
    )
    ALPHA_VANTAGE_API_KEY: Optional[str] = None
    NEWS_API_KEY: Optional[str] = None
    ALPACA_API_KEY: Optional[str] = None
    ALPACA_SECRET_KEY: Optional[str] = None
    ALPACA_BASE_URL: Optional[str] = None
    CAPITAL_COM_ENV: Optional[str] = None
    CAP_ENV: Optional[str] = None
    CAPITAL_COM_API_KEY: Optional[str] = None
    CAP_API_KEY: Optional[str] = None
    CAPITAL_COM_EMAIL: Optional[str] = None
    CAP_IDENTIFIER: Optional[str] = None
    CAPITAL_COM_PASSWORD: Optional[str] = None
    CAP_API_PASSWORD: Optional[str] = None
    CAPITAL_COM_BASE_URL: Optional[str] = None

    @property
    def TWELVEDATA_API_KEY(self) -> Optional[str]:
        """Backwards compatibility alias for TWELVE_DATA_API_KEY."""
        return self.TWELVE_DATA_API_KEY

    # Telegram Bot (Milestone 9)
    TELEGRAM_BOT_TOKEN: Optional[str] = None
    TELEGRAM_CHAT_ID: Optional[str] = None
    # Username used by the frontend deep link: https://t.me/<username>?start=login
    TELEGRAM_BOT_USERNAME: str = Field(
        default="signalTheBEST_bot",
        validation_alias=AliasChoices(
            "TELEGRAM_BOT_USERNAME", "NEXT_PUBLIC_TELEGRAM_BOT_USERNAME"
        ),
        description="Telegram bot username for the magic-link deep link",
    )

    # User / Presentation Timezone
    # IANA timezone string for formatting Telegram notifications and display (e.g., "Asia/Bangkok", "America/New_York", "Europe/London", "UTC")
    USER_TIMEZONE: str = "UTC"

    # Automated Background Scanner & Signal Dispatching (Milestone 9)
    SCANNER_ENABLED: bool = True
    SCANNER_INTERVAL_MINUTES: int = 15
    SCANNER_TIMEFRAMES: List[str] = ["1h", "15m"]
    SCANNER_AUTO_TRADE_PAPER: bool = True
    SIGNAL_COOLDOWN_HOURS: int = Field(
        default=2,
        ge=0,
        description="Cooldown window in hours to suppress duplicate signals",
        validation_alias=AliasChoices("SIGNAL_COOLDOWN_HOURS", "DUPLICATE_COOLDOWN_HOURS"),
    )

    # Paper Trading mode
    PAPER_TRADING: bool = True

    # US100 5-Minute ORB Live Paper Strategy (isolated from Gold SMC)
    ORB_ENABLED: bool = True
    ORB_SYMBOL: str = "US100"
    ORB_TIMEFRAME: str = "5m"
    ORB_RISK_PERCENT: float = Field(default=1.0, ge=0.1, le=5.0)
    ORB_ATR_PERIOD: int = Field(default=14, ge=2, le=50)
    ORB_ATR_STOP_FRACTION: float = Field(default=0.10, gt=0.0, le=1.0)
    ORB_EOD_EXIT_HOUR_ET: int = Field(default=15, ge=9, le=16)
    ORB_EOD_EXIT_MINUTE_ET: int = Field(default=55, ge=0, le=59)

    # Milestone 2 — Telegram authentication & multi-user broadcasting
    AUTH_ENABLED: bool = True
    AUTH_DEBUG: bool = False
    JWT_SECRET_KEY: str = Field(
        default="dev-only-session-secret-change-me",
        min_length=8,
        description="HS256 signing secret for dashboard session cookies",
    )
    SESSION_TTL_SECONDS: int = Field(default=7 * 24 * 3600, ge=60)
    SESSION_COOKIE_NAME: str = "quantview_session"
    SESSION_COOKIE_SECURE: bool = False
    SESSION_COOKIE_SAMESITE: str = "lax"
    LOGIN_LINK_TTL_SECONDS: int = Field(default=300, ge=30)
    MAGIC_LINK_BASE_URL: str = "https://quanview.dinacreator.space"
    ADMIN_TELEGRAM_ID: Optional[int] = None
    TELEGRAM_BROADCAST_DELAY_SECONDS: float = Field(default=0.5, ge=0.0)
    # Official Telegram Login Widget verification
    WIDGET_AUTH_MAX_AGE_SECONDS: int = Field(default=3600, ge=30)
    WIDGET_SESSION_TTL_SECONDS: int = Field(default=30 * 24 * 3600, ge=60)
    WIDGET_COOKIE_SECURE: bool = True
    # Lax is correct now that /api is same-origin (Netlify proxy). "none" made
    # the widget cookie third-party and mobile ITP/STP dropped it on redirect.
    WIDGET_COOKIE_SAMESITE: str = "lax"
    DASHBOARD_REDIRECT_URL: str = "https://quanview.dinacreator.space/dashboard"

    model_config = SettingsConfigDict(
        env_file=[".env", "server/.env"],
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=True,
    )

    @field_validator(
        "SUPPORTED_SYMBOLS",
        "SUPPORTED_TIMEFRAMES",
        "SCANNER_TIMEFRAMES",
        "FRONTEND_ORIGIN",
        mode="before",
    )
    @classmethod
    def parse_list_from_str(cls, value):
        if isinstance(value, str):
            value = value.strip()
            if value.startswith("[") and value.endswith("]"):
                try:
                    return json.loads(value)
                except Exception:
                    pass
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

    @field_validator("TELEGRAM_BOT_TOKEN", mode="before")
    @classmethod
    def sanitize_bot_token(cls, value):
        """Strip accidental whitespace; warn about whitespace/quotes in env."""
        if isinstance(value, str):
            stripped = value.strip()
            if stripped != value or '"' in value or "'" in value:
                logging.getLogger(__name__).warning(
                    "TELEGRAM_BOT_TOKEN has leading/trailing whitespace or quotes; "
                    "whitespace was stripped (quotes are left as-is)."
                )
            return stripped
        return value

    @field_validator("FRONTEND_ORIGIN", mode="after")
    @classmethod
    def ensure_frontend_origins(cls, value: List[str]) -> List[str]:
        cleaned = [str(item).strip().rstrip("/") for item in value if str(item).strip()]
        if not cleaned:
            return ["https://quanview.dinacreator.space", "http://localhost:3000"]
        return cleaned

    @field_validator("SUPPORTED_SYMBOLS", mode="after")
    @classmethod
    def quarantine_unsupported_symbols(cls, value: List[str]) -> List[str]:
        # Strict single-asset gold enforcement: explicitly drop archived Forex
        # pairs (EUR/USD, USD/JPY) and any non-active symbol.
        archived_compact = {s.replace("/", "").upper() for s in ARCHIVED_FOREX_SYMBOLS}
        active_compact = {s.replace("/", "").upper(): s for s in ACTIVE_SYMBOLS}
        filtered: List[str] = []
        for s in value:
            compact = str(s).strip().upper().replace("/", "")
            if compact in archived_compact:
                continue
            if compact in active_compact and active_compact[compact] not in filtered:
                filtered.append(active_compact[compact])
        return filtered if filtered else list(ACTIVE_SYMBOLS)

    @model_validator(mode="after")
    def validate_capital_com_configuration(self):
        """Fail fast on conflicting Capital.com env vars or base URLs."""
        validate_capital_startup_config(
            capital_com_env=self.CAPITAL_COM_ENV,
            cap_env=self.CAP_ENV,
            base_url=self.CAPITAL_COM_BASE_URL,
            capital_api_key=self.CAPITAL_COM_API_KEY,
            cap_api_key=self.CAP_API_KEY,
            capital_email=self.CAPITAL_COM_EMAIL,
            cap_identifier=self.CAP_IDENTIFIER,
            capital_password=self.CAPITAL_COM_PASSWORD,
            cap_password=self.CAP_API_PASSWORD,
        )
        return self


settings = Settings()
