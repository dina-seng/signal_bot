"""Targeted unit tests for the 5-Minute ORB strategy (Zarattini et al. 2024)."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from app.schemas.candle import CandleCreate
from app.schemas.signal import SignalDirection
from app.services.strategies.orb_strategy import (
    ORBConfig,
    ORBStrategy,
    compute_opening_ranges,
    compute_prior_daily_atr,
    compute_prior_daily_atr_from_daily_bars,
    generate_orb_signals,
    simulate_orb,
)

NY_TZ = ZoneInfo("America/New_York")


def _ny_bar(
    year: int,
    month: int,
    day: int,
    hour: int,
    minute: int,
    o: float,
    h: float,
    l: float,
    c: float,
    v: float = 100000.0,
) -> CandleCreate:
    ny_dt = datetime(year, month, day, hour, minute, tzinfo=NY_TZ)
    return CandleCreate(
        symbol="QQQ",
        timeframe="5m",
        timestamp=ny_dt.astimezone(timezone.utc),
        open=o,
        high=h,
        low=l,
        close=c,
        volume=v,
        source="alpaca",
    )


def _seed_prior_days(start_day: date, num_days: int = 15, daily_range: float = 5.0):
    """Build ``num_days`` of RTH 5m bars with exact daily range == ``daily_range``."""
    bars = []
    cur = start_day
    added = 0
    price = 500.0
    while added < num_days:
        if cur.weekday() < 5:
            bars.append(
                _ny_bar(cur.year, cur.month, cur.day, 9, 30, price, price + daily_range, price, price + 1.0)
            )
            bars.append(
                _ny_bar(cur.year, cur.month, cur.day, 15, 55, price + 1.0, price + 1.5, price, price)
            )
            added += 1
        cur += timedelta(days=1)
    return bars, cur


def _next_weekday(d: date) -> date:
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


def test_5m_opening_range_green_red_and_doji_bias():
    bars = [
        _ny_bar(2025, 6, 2, 9, 30, 500.0, 501.0, 499.5, 500.8),  # Green -> BUY
        _ny_bar(2025, 6, 3, 9, 30, 500.8, 501.2, 499.0, 499.4),  # Red   -> SELL
        _ny_bar(2025, 6, 4, 9, 30, 500.0, 500.5, 499.5, 500.0),  # Doji  -> None
    ]
    ranges = compute_opening_ranges(bars)
    assert ranges[date(2025, 6, 2)].direction == SignalDirection.BUY
    assert ranges[date(2025, 6, 3)].direction == SignalDirection.SELL
    assert ranges[date(2025, 6, 4)].direction is None


def test_prior_daily_atr_uses_only_completed_previous_days():
    bars, next_d = _seed_prior_days(date(2025, 5, 1), num_days=14, daily_range=5.0)
    trade_day = _next_weekday(next_d)
    # Today has an extreme $50 spike; today's prior ATR MUST still be $5.00 (zero lookahead)
    bars.append(
        _ny_bar(trade_day.year, trade_day.month, trade_day.day, 9, 30, 500.0, 550.0, 500.0, 540.0)
    )
    atr_map = compute_prior_daily_atr(bars, period=14)
    assert atr_map[trade_day] == pytest.approx(5.0)


def test_5m_orb_green_only_takes_long_and_uses_10pct_atr_sl_eod_exit():
    bars, next_d = _seed_prior_days(date(2025, 5, 1), num_days=15, daily_range=5.0)
    d = _next_weekday(next_d)
    # 09:30 Green candle: open=500.0, high=501.0, low=499.5, close=500.8
    bars.append(_ny_bar(d.year, d.month, d.day, 9, 30, 500.0, 501.0, 499.5, 500.8))
    # 09:35 breaks LOW (499.0 < 499.5) -> ignored because Green candle allows LONG ONLY
    bars.append(_ny_bar(d.year, d.month, d.day, 9, 35, 500.8, 500.9, 499.0, 500.2))
    # 09:40 breaks HIGH (501.2 >= 501.0) -> LONG entry @ 501.0, SL = 10% of $5.00 = $0.50
    bars.append(_ny_bar(d.year, d.month, d.day, 9, 40, 500.7, 501.2, 500.6, 501.1))
    # Hold until 15:55 EOD bar -> exits at 503.00 (no fixed TP!)
    bars.append(_ny_bar(d.year, d.month, d.day, 15, 55, 502.5, 503.2, 502.4, 503.0))

    signals, counters = generate_orb_signals("QQQ", bars, ORBConfig())
    assert len(signals) == 1
    assert counters["buy_signals"] == 1
    sig = signals[0]
    assert sig.direction == "BUY"
    assert sig.entry_price == pytest.approx(501.0)
    assert sig.sl_distance == pytest.approx(0.50)

    sim = simulate_orb("QQQ", bars, signals, balance=2000.0, risk_percent=1.0)
    assert len(sim.trades) == 1
    t = sim.trades[0]
    assert t.exit_reason == "EOD"
    assert t.stop_loss == pytest.approx(500.51)  # 501.01 (half-spread) - 0.50
    assert t.lot_size == pytest.approx(40.0)     # $20 / $0.50 = 40 shares
    assert t.pnl_usd > 0


def test_5m_orb_red_only_takes_short_and_hits_10pct_atr_sl():
    bars, next_d = _seed_prior_days(date(2025, 5, 1), num_days=15, daily_range=5.0)
    d = _next_weekday(next_d)
    # 09:30 Red candle: open=500.8, high=501.0, low=499.5, close=500.0
    bars.append(_ny_bar(d.year, d.month, d.day, 9, 30, 500.8, 501.0, 499.5, 500.0))
    # 09:35 breaks HIGH -> ignored because Red candle allows SHORT ONLY
    bars.append(_ny_bar(d.year, d.month, d.day, 9, 35, 500.0, 501.5, 499.9, 500.2))
    # 09:40 breaks LOW (499.3 <= 499.5) -> SHORT entry @ 499.5, SL = 499.49 + 0.50 = 499.99
    bars.append(_ny_bar(d.year, d.month, d.day, 9, 40, 500.2, 500.25, 499.3, 499.4))
    # 09:45 hits SL (500.1 >= 499.99)
    bars.append(_ny_bar(d.year, d.month, d.day, 9, 45, 499.4, 500.1, 499.4, 500.0))
    bars.append(_ny_bar(d.year, d.month, d.day, 15, 55, 500.0, 500.2, 499.8, 500.1))

    signals, _ = generate_orb_signals("QQQ", bars, ORBConfig())
    assert len(signals) == 1
    assert signals[0].direction == "SELL"

    sim = simulate_orb("QQQ", bars, signals, balance=2000.0, risk_percent=1.0)
    assert len(sim.trades) == 1
    assert sim.trades[0].exit_reason == "SL"
    assert sim.trades[0].r_multiple < 0


def test_5m_orb_rejects_entries_at_or_after_1130_et():
    bars, next_d = _seed_prior_days(date(2025, 5, 1), num_days=15, daily_range=5.0)
    d = _next_weekday(next_d)
    bars.append(_ny_bar(d.year, d.month, d.day, 9, 30, 500.0, 501.0, 499.5, 500.8))
    bars.append(_ny_bar(d.year, d.month, d.day, 11, 30, 500.8, 502.0, 500.7, 501.9))

    res = ORBStrategy().analyze(symbol="QQQ", timeframe="5m", candles=bars)
    assert res.direction == SignalDirection.WAIT
    assert "OUTSIDE_ORB_WINDOW" in res.reasons[0]


def test_compute_prior_daily_atr_from_alpaca_daily_dataframe():
    import pandas as pd

    dates = pd.date_range("2025-05-01", periods=16, freq="B", tz="America/New_York").tz_convert("UTC")
    df = pd.DataFrame(
        {
            "timestamp": dates,
            "open": [500.0] * 16,
            "high": [506.0] * 15 + [560.0],  # final day spikes, must not affect prior ATR
            "low": [500.0] * 16,
            "close": [502.0] * 16,
            "volume": [1_000_000.0] * 16,
        }
    )
    atr_map = compute_prior_daily_atr_from_daily_bars(df, period=14)
    last_date = dates[-1].tz_convert(NY_TZ).date()
    assert atr_map[last_date] == pytest.approx(6.0)
