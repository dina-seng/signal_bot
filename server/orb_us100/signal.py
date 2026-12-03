"""Pure single-day ORB signal generation and trade lifecycle evaluation (no I/O)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import List, Optional, Sequence

import pandas as pd

from orb_us100.calendar import CashSessionSchedule, get_session_schedule
from orb_us100.params import ORBParams
from orb_us100.simulate import (
    BarView,
    OpenPosition,
    TradeRecord,
    check_intrabar_exit,
    close_position,
    compute_entry_price,
    compute_stop_price,
    compute_target_price,
    compute_time_exit_price,
)


@dataclass(frozen=True)
class OpeningRangeInfo:
    session_date: date
    or_open: float
    or_high: float
    or_low: float
    or_close: float
    range_points: float
    bias: int  # +1, -1, or 0 (skip)
    prior_atr14: Optional[float]
    range_ratio: Optional[float]
    or_bar_count: int
    last_or_index: int


@dataclass(frozen=True)
class DayEvaluationResult:
    session_date: date
    skipped_reason: Optional[str]
    opening_range: Optional[OpeningRangeInfo]
    effective_exit_time: Optional[time]
    trades: List[TradeRecord] = field(default_factory=list)
    skipped_min_risk_signals: int = 0

    @property
    def daily_R(self) -> float:
        return sum(t.r_multiple for t in self.trades)


def dataframe_to_bar_views(day_df: pd.DataFrame) -> List[BarView]:
    """Convert a single-session DataFrame (already sorted ascending) into BarViews."""
    if day_df is None or day_df.empty:
        return []
    bars: List[BarView] = []
    for idx, row in enumerate(day_df.itertuples(index=False)):
        ts_et = row.ts_et
        bars.append(
            BarView(
                index=idx,
                timestamp=row.timestamp.to_pydatetime() if hasattr(row.timestamp, "to_pydatetime") else row.timestamp,
                ts_et=ts_et.to_pydatetime() if hasattr(ts_et, "to_pydatetime") else ts_et,
                session_date=row.session_date,
                et_time_hour_min=(row.et_time.hour, row.et_time.minute),
                open=float(row.open),
                high=float(row.high),
                low=float(row.low),
                close=float(row.close),
                open_bid=float(row.open_bid),
                high_bid=float(row.high_bid),
                low_bid=float(row.low_bid),
                close_bid=float(row.close_bid),
                open_ask=float(row.open_ask),
                high_ask=float(row.high_ask),
                low_ask=float(row.low_ask),
                close_ask=float(row.close_ask),
                volume=float(getattr(row, "volume", 0.0)),
            )
        )
    return bars


def _to_time(hm: tuple[int, int]) -> time:
    return time(hm[0], hm[1])


def _compute_effective_exit_time(
    bars: Sequence[BarView],
    params: ORBParams,
    schedule: Optional[CashSessionSchedule] = None,
) -> time:
    """Return 15:55 ET on normal days, or early-close exit / (last_bar - 5 min) on half-days."""
    last_bar_t = _to_time(bars[-1].et_time_hour_min)
    if schedule is not None and schedule.is_early_close and schedule.close_et is not None:
        early_cap = (
            datetime.combine(bars[-1].session_date, schedule.close_et) - timedelta(minutes=10)
        ).time()
        last_minus_5 = (
            datetime.combine(bars[-1].session_date, last_bar_t) - timedelta(minutes=5)
        ).time()
        return min(params.exit_time_et, early_cap, last_minus_5)
    if last_bar_t >= params.exit_time_et:
        return params.exit_time_et
    dt = datetime.combine(bars[-1].session_date, last_bar_t) - timedelta(minutes=5)
    return dt.time()


def evaluate_day(
    day_bars: Sequence[BarView],
    prior_atr14: Optional[float],
    params: ORBParams,
    used_spread_fallback: bool = False,
    respect_us_calendar: bool = True,
) -> DayEvaluationResult:
    """Evaluate a single cash session day purely from closed bars (zero lookahead)."""
    if not day_bars:
        raise ValueError("day_bars cannot be empty.")

    session_date = day_bars[0].session_date
    schedule: Optional[CashSessionSchedule] = (
        get_session_schedule(session_date) if respect_us_calendar else None
    )
    if schedule is not None and not schedule.is_trading_day:
        reason = "us_market_holiday" if schedule.is_holiday else "weekend"
        return DayEvaluationResult(
            session_date=session_date,
            skipped_reason=reason,
            opening_range=None,
            effective_exit_time=None,
        )

    if schedule is not None and schedule.is_early_close and schedule.close_et is not None:
        day_bars = [
            b for b in day_bars if _to_time(b.et_time_hour_min) < schedule.close_et
        ]
        if not day_bars:
            return DayEvaluationResult(
                session_date=session_date,
                skipped_reason="incomplete_opening_range",
                opening_range=None,
                effective_exit_time=None,
            )
    or_start = params.session_start_et
    or_end_dt = datetime.combine(session_date, or_start) + timedelta(minutes=params.or_minutes)
    or_end = or_end_dt.time()
    expected_or_bars = params.or_minutes // 5

    or_bars = [
        b
        for b in day_bars
        if or_start <= _to_time(b.et_time_hour_min) < or_end
    ]
    if len(or_bars) < expected_or_bars:
        return DayEvaluationResult(
            session_date=session_date,
            skipped_reason="incomplete_opening_range",
            opening_range=None,
            effective_exit_time=None,
        )

    or_open = or_bars[0].open
    or_close = or_bars[-1].close
    or_high = max(b.high for b in or_bars)
    or_low = min(b.low for b in or_bars)
    range_points = or_high - or_low
    last_or_index = or_bars[-1].index

    if range_points <= 0:
        return DayEvaluationResult(
            session_date=session_date,
            skipped_reason="zero_range",
            opening_range=None,
            effective_exit_time=None,
        )

    # Bias s = sign(C - O); skip if |C - O| < delta * ATR14(prior days only)
    body = or_close - or_open
    if body > 0:
        bias = 1
    elif body < 0:
        bias = -1
    else:
        bias = 0

    if params.delta > 0:
        if prior_atr14 is None or prior_atr14 <= 0:
            return DayEvaluationResult(
                session_date=session_date,
                skipped_reason="missing_prior_atr14",
                opening_range=None,
                effective_exit_time=None,
            )
        if abs(body) < params.delta * prior_atr14:
            bias = 0

    range_ratio: Optional[float] = (
        range_points / prior_atr14 if (prior_atr14 is not None and prior_atr14 > 0) else None
    )

    or_info = OpeningRangeInfo(
        session_date=session_date,
        or_open=or_open,
        or_high=or_high,
        or_low=or_low,
        or_close=or_close,
        range_points=range_points,
        bias=bias,
        prior_atr14=prior_atr14,
        range_ratio=range_ratio,
        or_bar_count=len(or_bars),
        last_or_index=last_or_index,
    )

    if bias == 0:
        return DayEvaluationResult(
            session_date=session_date,
            skipped_reason="zero_bias",
            opening_range=or_info,
            effective_exit_time=None,
        )

    # Optional range-ratio skip filters (off by default)
    if params.rho_min is not None:
        if range_ratio is None or range_ratio < params.rho_min:
            return DayEvaluationResult(
                session_date=session_date,
                skipped_reason="range_ratio_below_min",
                opening_range=or_info,
                effective_exit_time=None,
            )
    if params.rho_max is not None:
        if range_ratio is None or range_ratio > params.rho_max:
            return DayEvaluationResult(
                session_date=session_date,
                skipped_reason="range_ratio_above_max",
                opening_range=or_info,
                effective_exit_time=None,
            )

    effective_exit_time = _compute_effective_exit_time(day_bars, params, schedule=schedule)

    trades: List[TradeRecord] = []
    position: Optional[OpenPosition] = None
    pending_direction: Optional[str] = None
    pending_signal_bar: Optional[BarView] = None

    armed: bool = True
    cooldown_remaining: int = 0
    trades_taken: int = 0
    daily_realized_R: float = 0.0
    halted_for_day: bool = False
    skipped_min_risk = 0

    n_bars = len(day_bars)
    for i in range(last_or_index + 1, n_bars):
        bar = day_bars[i]
        bar_t = _to_time(bar.et_time_hour_min)
        exited_this_bar = False

        # 1. Open of bar i: Time exit check first if position is open
        if position is not None and bar_t >= effective_exit_time:
            exit_px = compute_time_exit_price(position.direction, bar.open_bid, bar.open_ask)
            trade = close_position(
                position=position,
                exit_bar_index=i,
                exit_time=bar.timestamp,
                exit_price=exit_px,
                exit_reason="TIME_EXIT",
                used_spread_fallback=used_spread_fallback,
            )
            trades.append(trade)
            daily_realized_R += trade.r_multiple
            position = None
            halted_for_day = True
            pending_direction = None
            pending_signal_bar = None
            continue

        # 2. Open of bar i: Fill pending signal from previous bar's close
        if position is None and pending_direction is not None and pending_signal_bar is not None:
            if bar_t < effective_exit_time and not halted_for_day:
                entry_px = compute_entry_price(pending_direction, bar.open_bid, bar.open_ask)
                spread_at_entry = max(0.0, bar.open_ask - bar.open_bid)
                if spread_at_entry == 0.0 and used_spread_fallback:
                    spread_at_entry = params.spread_points

                stop_px = compute_stop_price(pending_direction, or_high, or_low, params.stop_type)
                risk_pts = (
                    entry_px - stop_px if pending_direction == "BUY" else stop_px - entry_px
                )

                if risk_pts <= 0 or risk_pts < params.k_spread * spread_at_entry:
                    skipped_min_risk += 1
                else:
                    target_px = compute_target_price(
                        pending_direction, entry_px, risk_pts, params.target_R
                    )
                    trades_taken += 1
                    position = OpenPosition(
                        session_date=session_date,
                        trade_num_in_day=trades_taken,
                        direction=pending_direction,
                        signal_bar_index=pending_signal_bar.index,
                        signal_time=pending_signal_bar.timestamp,
                        entry_bar_index=i,
                        entry_time=bar.timestamp,
                        entry_price=entry_px,
                        stop_price=stop_px,
                        target_price=target_px,
                        risk_points=risk_pts,
                        entry_spread=spread_at_entry,
                    )
                    armed = False
            pending_direction = None
            pending_signal_bar = None

        # 3. Intrabar check on open position (stop-first if both stop and target hit)
        if position is not None:
            exit_hit = check_intrabar_exit(position, bar)
            if exit_hit is not None:
                exit_px, reason = exit_hit
                trade = close_position(
                    position=position,
                    exit_bar_index=i,
                    exit_time=bar.timestamp,
                    exit_price=exit_px,
                    exit_reason=reason,
                    used_spread_fallback=used_spread_fallback,
                )
                trades.append(trade)
                daily_realized_R += trade.r_multiple
                position = None
                exited_this_bar = True

                if (
                    params.daily_loss_limit_R is not None
                    and daily_realized_R <= -params.daily_loss_limit_R
                ):
                    halted_for_day = True

                if reason == "STOP" and params.cooldown_bars_after_stop > 0:
                    cooldown_remaining = params.cooldown_bars_after_stop

                if not params.rearm_required:
                    armed = True

            elif i == n_bars - 1:
                # Defensive EOD close if session ends unexpectedly before effective_exit_time
                exit_px = compute_time_exit_price(
                    position.direction, bar.close_bid, bar.close_ask
                )
                trade = close_position(
                    position=position,
                    exit_bar_index=i,
                    exit_time=bar.timestamp,
                    exit_price=exit_px,
                    exit_reason="TIME_EXIT",
                    used_spread_fallback=used_spread_fallback,
                )
                trades.append(trade)
                daily_realized_R += trade.r_multiple
                position = None
                exited_this_bar = True
                halted_for_day = True

        # Never re-enter on the same bar as an exit
        if exited_this_bar or position is not None or halted_for_day:
            continue

        # 4. Close of bar i: cooldown, re-arm, and breakout trigger for bar i + 1
        if cooldown_remaining > 0:
            cooldown_remaining -= 1
            if cooldown_remaining > 0:
                continue

        if not armed and params.rearm_required:
            if or_low <= bar.close <= or_high:
                armed = True
            continue

        if i + 1 >= n_bars:
            continue
        if bar_t >= params.cutoff_time_et:
            continue
        if params.max_trades_per_day is not None and trades_taken >= params.max_trades_per_day:
            continue

        long_allowed = params.allow_reversal or (bias == 1)
        short_allowed = params.allow_reversal or (bias == -1)

        long_break = long_allowed and (bar.close > or_high + params.buffer_points)
        short_break = short_allowed and (bar.close < or_low - params.buffer_points)

        if long_break and not short_break:
            pending_direction = "BUY"
            pending_signal_bar = bar
        elif short_break and not long_break:
            pending_direction = "SELL"
            pending_signal_bar = bar

    return DayEvaluationResult(
        session_date=session_date,
        skipped_reason=None,
        opening_range=or_info,
        effective_exit_time=effective_exit_time,
        trades=trades,
        skipped_min_risk_signals=skipped_min_risk,
    )
