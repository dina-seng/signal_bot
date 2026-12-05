"""Private per-user trading journal (trade log + psychology notes).

Every row is owned by exactly one authenticated dashboard user. Ownership is
enforced at the API layer with ``TradeJournal.user_id == current_user.id``; the
client never supplies a ``user_id``.
"""

from sqlalchemy import (
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    Uuid,
)

from app.core.database import Base
from app.models.base import utc_now


class TradeJournal(Base):
    """A single manually logged trade with execution and psychology context."""

    __tablename__ = "trade_journal"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    symbol = Column(String(20), nullable=False)
    # Strategy vocabulary: "LONG" / "SHORT" (see schemas.journal.JournalDirection).
    direction = Column(String(10), nullable=False)
    entry_price = Column(Float, nullable=False)
    exit_price = Column(Float, nullable=True)
    stop_loss = Column(Float, nullable=True)
    take_profit = Column(Float, nullable=True)
    # Realised result as a percentage of the position (may be negative).
    pnl_percent = Column(Float, nullable=True)
    strategy = Column(String(80), nullable=True)
    emotion = Column(String(50), nullable=True)
    notes = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at = Column(
        DateTime(timezone=True),
        default=utc_now,
        onupdate=utc_now,
        nullable=False,
    )

    __table_args__ = (
        Index("ix_trade_journal_user_created", "user_id", "created_at"),
    )
