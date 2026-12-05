"""Pydantic schemas for the private trading journal API."""

from datetime import datetime
from enum import Enum
from typing import Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class JournalDirection(str, Enum):
    """Trade bias recorded in the journal."""

    LONG = "LONG"
    SHORT = "SHORT"


class TradeJournalBase(BaseModel):
    """Fields supplied by the trader when logging a trade."""

    symbol: str = Field(..., min_length=1, max_length=20, description="Instrument, e.g. XAU/USD")
    direction: JournalDirection = Field(..., description="LONG or SHORT")
    entry_price: float = Field(..., gt=0, description="Entry price")
    exit_price: Optional[float] = Field(default=None, gt=0, description="Exit price, if closed")
    stop_loss: Optional[float] = Field(default=None, gt=0, description="Planned/actual stop loss")
    take_profit: Optional[float] = Field(default=None, gt=0, description="Planned/actual take profit")
    pnl_percent: Optional[float] = Field(
        default=None, description="Realised result in percent (negative for a loss)"
    )
    strategy: Optional[str] = Field(default=None, max_length=80, description="Strategy tag, e.g. SMC")
    emotion: Optional[str] = Field(default=None, max_length=50, description="Trader state at entry")
    notes: Optional[str] = Field(default=None, description="Free-form trade and psychology notes")

    @field_validator("symbol", "strategy", "emotion", mode="before")
    @classmethod
    def _strip_blank(cls, value):
        """Treat empty strings as absent so optional text fields stay clean."""
        if isinstance(value, str):
            stripped = value.strip()
            return stripped or None
        return value


class TradeJournalCreate(TradeJournalBase):
    """Create payload. ``user_id`` is derived from the session JWT, never the body."""


class TradeJournalUpdate(BaseModel):
    """Partial update payload; only explicitly supplied fields are changed."""

    symbol: Optional[str] = Field(default=None, min_length=1, max_length=20)
    direction: Optional[JournalDirection] = None
    entry_price: Optional[float] = Field(default=None, gt=0)
    exit_price: Optional[float] = Field(default=None, gt=0)
    stop_loss: Optional[float] = Field(default=None, gt=0)
    take_profit: Optional[float] = Field(default=None, gt=0)
    pnl_percent: Optional[float] = None
    strategy: Optional[str] = Field(default=None, max_length=80)
    emotion: Optional[str] = Field(default=None, max_length=50)
    notes: Optional[str] = None

    @field_validator("symbol", "strategy", "emotion", mode="before")
    @classmethod
    def _strip_blank(cls, value):
        if isinstance(value, str):
            stripped = value.strip()
            return stripped or None
        return value


class TradeJournalResponse(TradeJournalBase):
    """A journal row returned to its owner."""

    id: int
    user_id: UUID
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)
