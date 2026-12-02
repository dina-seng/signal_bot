"""Trade simulation primitives: bid/ask fills, stop-first intrabar exits, and time exits."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Optional


@dataclass(frozen=True)
class BarView:
    """Lightweight immutable view of a single 5-minute bar."""

    index: int
    timestamp: datetime
    ts_et: datetime
    session_date: date
    et_time_hour_min: tuple[int, int]
    open: float
    high: float
    low: float
    close: float
    open_bid: float
    high_bid: float
    low_bid: float
    close_bid: float
    open_ask: float
    high_ask: float
    low_ask: float
    close_ask: float
    volume: float


@dataclass
class OpenPosition:
    session_date: date
    trade_num_in_day: int
    direction: str  # "BUY" | "SELL"
    signal_bar_index: int
    signal_time: datetime
    entry_bar_index: int
    entry_time: datetime
    entry_price: float
    stop_price: float
    target_price: Optional[float]
    risk_points: float
    entry_spread: float


@dataclass(frozen=True)
class TradeRecord:
    session_date: date
    trade_num_in_day: int
    direction: str
    signal_time: datetime
    entry_time: datetime
    exit_time: datetime
    entry_bar_index: int
    exit_bar_index: int
    entry_price: float
    exit_price: float
    stop_price: float
    target_price: Optional[float]
    risk_points: float
    pnl_points: float
    r_multiple: float
    exit_reason: str  # "STOP" | "TARGET" | "TIME_EXIT"
    entry_spread: float
    used_spread_fallback: bool


def compute_entry_price(direction: str, open_bid: float, open_ask: float) -> float:
    """Longs fill at ask, shorts fill at bid."""
    if direction == "BUY":
        return float(open_ask)
    if direction == "SELL":
        return float(open_bid)
    raise ValueError(f"Invalid direction: {direction!r}")


def compute_stop_price(direction: str, or_high: float, or_low: float, stop_type: str) -> float:
    if stop_type == "range_mid":
        return (float(or_high) + float(or_low)) / 2.0
    if stop_type == "range_opposite":
        return float(or_low) if direction == "BUY" else float(or_high)
    raise ValueError(f"Unsupported stop_type: {stop_type!r}")


def compute_target_price(
    direction: str,
    entry_price: float,
    risk_points: float,
    target_R: Optional[float],
) -> Optional[float]:
    if target_R is None:
        return None
    if direction == "BUY":
        return float(entry_price) + float(target_R) * float(risk_points)
    if direction == "SELL":
        return float(entry_price) - float(target_R) * float(risk_points)
    raise ValueError(f"Invalid direction: {direction!r}")


def check_intrabar_exit(
    position: OpenPosition,
    bar: BarView,
) -> Optional[tuple[float, str]]:
    """Evaluate stop and target hits on ``bar`` using adverse bid/ask sides.

    Conservative rule: if BOTH stop and target are touched on the same bar,
    assume STOP was hit first.
    """
    if position.direction == "BUY":
        # Long exits on BID
        stop_hit = bar.low_bid <= position.stop_price or bar.open_bid <= position.stop_price
        target_hit = (
            position.target_price is not None and bar.high_bid >= position.target_price
        )
        if stop_hit:
            fill = min(float(bar.open_bid), float(position.stop_price))
            return fill, "STOP"
        if target_hit and position.target_price is not None:
            fill = max(float(bar.open_bid), float(position.target_price))
            return fill, "TARGET"
        return None

    # Short exits on ASK
    stop_hit = bar.high_ask >= position.stop_price or bar.open_ask >= position.stop_price
    target_hit = (
        position.target_price is not None and bar.low_ask <= position.target_price
    )
    if stop_hit:
        fill = max(float(bar.open_ask), float(position.stop_price))
        return fill, "STOP"
    if target_hit and position.target_price is not None:
        fill = min(float(bar.open_ask), float(position.target_price))
        return fill, "TARGET"
    return None


def compute_time_exit_price(direction: str, open_bid: float, open_ask: float) -> float:
    """Long exits at bid, short exits at ask."""
    if direction == "BUY":
        return float(open_bid)
    if direction == "SELL":
        return float(open_ask)
    raise ValueError(f"Invalid direction: {direction!r}")


def close_position(
    position: OpenPosition,
    exit_bar_index: int,
    exit_time: datetime,
    exit_price: float,
    exit_reason: str,
    used_spread_fallback: bool = False,
) -> TradeRecord:
    if position.direction == "BUY":
        pnl_points = float(exit_price) - float(position.entry_price)
    else:
        pnl_points = float(position.entry_price) - float(exit_price)

    r_mult = pnl_points / float(position.risk_points)
    return TradeRecord(
        session_date=position.session_date,
        trade_num_in_day=position.trade_num_in_day,
        direction=position.direction,
        signal_time=position.signal_time,
        entry_time=position.entry_time,
        exit_time=exit_time,
        entry_bar_index=position.entry_bar_index,
        exit_bar_index=exit_bar_index,
        entry_price=position.entry_price,
        exit_price=float(exit_price),
        stop_price=position.stop_price,
        target_price=position.target_price,
        risk_points=position.risk_points,
        pnl_points=pnl_points,
        r_multiple=r_mult,
        exit_reason=exit_reason,
        entry_spread=position.entry_spread,
        used_spread_fallback=used_spread_fallback,
    )
