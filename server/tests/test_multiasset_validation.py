"""End-to-end contract for the multi-asset SMC Track 1 harness.

Builds a deterministic synthetic 15m series (no network) and asserts the
harness applies pip-based geometry, dynamic lot sizing, single-slot logic and
Track 1 metric definitions. Also exercises the fetch credit guard.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import List

import pytest

from app.schemas.candle import CandleCreate
from app.services.market_data.resample import resample_ohlc
from app.services.signals.asset_config import get_asset_config

import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from multiasset_validation import (  # noqa: E402
    MAX_HOLD_BARS,
    SignalBar,
    active_weeks,
    generate_signals,
    simulate,
    summarize,
)


def _write_cache(path: Path, bars: List[CandleCreate]) -> None:
    conn = sqlite3.connect(str(path))
    conn.execute(
        """CREATE TABLE candles (
               ts INTEGER PRIMARY KEY, open REAL, high REAL, low REAL,
               close REAL, volume REAL)"""
    )
    conn.executemany(
        "INSERT INTO candles (ts, open, high, low, close, volume) VALUES (?,?,?,?,?,?)",
        [
            (
                int(b.timestamp.timestamp()),
                b.open,
                b.high,
                b.low,
                b.close,
                b.volume,
            )
            for b in bars
        ],
    )
    conn.commit()
    conn.close()


def _series(symbol="EUR/USD", pip=0.0001, n=4000) -> List[CandleCreate]:
    """Weekday 15m series with a slow uptrend and deterministic noise."""
    start = datetime(2025, 1, 6, 0, 0, tzinfo=timezone.utc)  # Monday
    bars: List[CandleCreate] = []
    price = 1.1000
    t = start
    made = 0
    i = 0
    while made < n:
        # Skip weekends exactly like the FX session filter would.
        if t.weekday() >= 5:
            t += timedelta(minutes=15)
            i += 1
            continue
        drift = 0.00002
        noise = ((i * 37) % 11 - 5) * 0.00003
        o = price
        c = price + drift + noise
        h = max(o, c) + pip * 0.8
        l = min(o, c) - pip * 0.8
        bars.append(
            CandleCreate(
                symbol=symbol,
                timeframe="15m",
                timestamp=t,
                open=round(o, 5),
                high=round(h, 5),
                low=round(l, 5),
                close=round(c, 5),
                volume=100.0,
            )
        )
        price = c
        t += timedelta(minutes=15)
        i += 1
        made += 1
    return bars


def test_simulate_uses_pip_scaled_stops_and_dynamic_lots():
    config = get_asset_config("EUR/USD")
    bars = _series()
    signals = [
        SignalBar(
            index=500,
            decision_time=bars[500].timestamp + timedelta(minutes=15),
            direction="BUY",
            score=72.0,
            close=bars[500].close,
            opportunity_key="k1",
        )
    ]
    result = simulate(
        symbol="EUR/USD",
        bars=bars,
        signals=signals,
        config=config,
        balance=2000.0,
        risk_percent=1.0,
        rr_multiple=3.0,
    )
    assert result.trades, "expected the synthetic setup to resolve"
    trade = result.trades[0]
    assert 15.0 <= trade.sl_pips <= 25.0
    assert trade.tp_pips == pytest.approx(trade.sl_pips * 3.0, abs=0.1)
    assert trade.risk_usd <= 20.0 + 0.25
    assert trade.lot_size >= 0.01
    assert trade.exit_reason in ("TP", "SL")


def test_single_slot_skips_overlapping_signals():
    config = get_asset_config("EUR/USD")
    bars = _series()
    first = SignalBar(
        index=500,
        decision_time=bars[500].timestamp + timedelta(minutes=15),
        direction="BUY",
        score=70.0,
        close=bars[500].close,
        opportunity_key="a",
    )
    overlap = SignalBar(
        index=503,
        decision_time=bars[503].timestamp + timedelta(minutes=15),
        direction="BUY",
        score=70.0,
        close=bars[503].close,
        opportunity_key="b",
    )
    result = simulate(
        symbol="EUR/USD",
        bars=bars,
        signals=[first, overlap],
        config=config,
        balance=2000.0,
        risk_percent=1.0,
        rr_multiple=3.0,
    )
    assert result.slot_skips == 1
    assert len(result.trades) == 1


def test_long_only_generator_suppresses_sells(monkeypatch):
    """Sanity: with long_only=True the generator never yields SELL."""
    bars = _series(n=1200)
    c1h = resample_ohlc(list(bars), "1h", calendar_aware=True)
    c4h = resample_ohlc(list(bars), "4h", calendar_aware=True)
    c1h_close = [c.timestamp + timedelta(hours=1) for c in c1h]
    c4h_close = [c.timestamp + timedelta(hours=4) for c in c4h]
    signals, counters = generate_signals(
        "EUR/USD", bars, c1h, c1h_close, c4h, c4h_close, long_only=True
    )
    assert all(s.direction == "BUY" for s in signals)
    assert counters["evaluated"] > 0


def test_active_weeks_counts_distinct_iso_weeks():
    bars = _series(n=5 * 96)  # ~5 weekdays = 1 ISO week
    assert 1.0 <= active_weeks(bars) <= 2.0


def test_summarize_reports_trades_per_week_and_drawdown():
    config = get_asset_config("EUR/USD")
    bars = _series()
    signals = [
        SignalBar(
            index=idx,
            decision_time=bars[idx].timestamp + timedelta(minutes=15),
            direction="BUY",
            score=70.0,
            close=bars[idx].close,
            opportunity_key=f"k{idx}",
        )
        for idx in (500, 1500, 2500)
    ]
    result = simulate(
        symbol="EUR/USD",
        bars=bars,
        signals=signals,
        config=config,
        balance=2000.0,
        risk_percent=1.0,
        rr_multiple=3.0,
    )
    summary = summarize(result.trades, bars, 2000.0)
    assert summary["n"] == len(result.trades)
    assert summary["active_weeks"] >= 1.0
    assert summary["trades_per_week"] == pytest.approx(
        summary["n"] / summary["active_weeks"], abs=1e-3
    )
    assert summary["max_dd_pct"] >= 0.0
    assert "t_stat" in summary


# --------------------------------------------------------------------------
# Fetch guard
# --------------------------------------------------------------------------
def test_credit_budget_hard_stops():
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    from fetch_multiasset_15m import CreditBudget

    budget = CreditBudget(max_credits=2)
    budget.charge()
    budget.charge()
    with pytest.raises(SystemExit):
        budget.charge()
