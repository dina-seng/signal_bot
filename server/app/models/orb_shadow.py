"""Isolated database models for US100 ORB shadow tracking.

Strictly separate from SMC tables (``signals``, ``paper_trades``,
``virtual_accounts``, ``candles``) so ORB shadow records never mix with SMC
live/paper trading data.
"""

from sqlalchemy import (
    Boolean,
    Column,
    Date,
    DateTime,
    Float,
    Index,
    Integer,
    String,
    UniqueConstraint,
)

from app.core.database import Base
from app.models.base import utc_now


class OrbShadowBar(Base):
    """Completed Capital.com 5-minute bid/ask/mid candle for US100 ORB."""

    __tablename__ = "orb_shadow_bars"

    id = Column(Integer, primary_key=True, autoincrement=True, index=True)
    epic = Column(String(20), nullable=False, default="US100", index=True)
    resolution = Column(String(20), nullable=False, default="MINUTE_5", index=True)
    timestamp = Column(DateTime(timezone=True), nullable=False, index=True)
    open_bid = Column(Float, nullable=False)
    high_bid = Column(Float, nullable=False)
    low_bid = Column(Float, nullable=False)
    close_bid = Column(Float, nullable=False)
    open_ask = Column(Float, nullable=False)
    high_ask = Column(Float, nullable=False)
    low_ask = Column(Float, nullable=False)
    close_ask = Column(Float, nullable=False)
    open = Column(Float, nullable=False)
    high = Column(Float, nullable=False)
    low = Column(Float, nullable=False)
    close = Column(Float, nullable=False)
    volume = Column(Float, nullable=False, default=0.0)
    capital_env = Column(String(16), nullable=False, default="live", index=True)
    data_quality_status = Column(String(32), nullable=False, default="VALID")
    created_at = Column(DateTime(timezone=True), default=utc_now, nullable=False)

    __table_args__ = (
        UniqueConstraint(
            "epic", "resolution", "timestamp", name="uq_orb_shadow_bar_epic_res_ts"
        ),
        Index("ix_orb_shadow_bar_query", "epic", "resolution", "timestamp"),
    )


class OrbShadowTrade(Base):
    """Pre-registered US100 ORB shadow trade record (zero live execution)."""

    __tablename__ = "orb_shadow_trades"

    id = Column(Integer, primary_key=True, autoincrement=True, index=True)
    epic = Column(String(20), nullable=False, default="US100", index=True)
    strategy = Column(String(50), nullable=False, default="US100 5m ORB")
    timeframe = Column(String(10), nullable=False, default="5m")
    mode = Column(String(20), nullable=False, default="SHADOW")
    session_date = Column(Date, nullable=False, index=True)
    trade_num_in_day = Column(Integer, nullable=False, default=1)
    direction = Column(String(10), nullable=False)  # "BUY" | "SELL"
    signal_time = Column(DateTime(timezone=True), nullable=True)
    entry_time = Column(DateTime(timezone=True), nullable=True)
    exit_time = Column(DateTime(timezone=True), nullable=True)
    entry_price = Column(Float, nullable=False)
    exit_price = Column(Float, nullable=False)
    stop_price = Column(Float, nullable=True)
    target_price = Column(Float, nullable=True)
    risk_points = Column(Float, nullable=True)
    pnl_points = Column(Float, nullable=True)
    r_multiple = Column(Float, nullable=False)
    exit_reason = Column(String(30), nullable=False)
    entry_spread = Column(Float, nullable=True)
    or_high = Column(Float, nullable=True)
    or_low = Column(Float, nullable=True)
    capital_env = Column(String(16), nullable=False, default="live")
    preregistered_date = Column(Date, nullable=False)
    telegram_sent = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime(timezone=True), default=utc_now, nullable=False)

    __table_args__ = (
        UniqueConstraint(
            "epic",
            "session_date",
            "trade_num_in_day",
            name="uq_orb_shadow_trade_session_num",
        ),
        Index("ix_orb_shadow_trade_date", "epic", "session_date"),
    )
