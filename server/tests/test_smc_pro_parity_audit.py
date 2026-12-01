"""Parity tests for the faithful SMC Pro v2.5 port of ``swing.txt``.

Every case below was previously a strict xfail documenting a deviation. They
now assert the Pine-faithful behaviour implemented in ``smc_pro_strategy.py``.

Note: the Pine source is a visual-only indicator. A setup requires the break
first (phase 2) and a *later* bar with a one-shot zone tap while price is in
discount/premium; the break bar itself need not satisfy the price-zone test.
"""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.core.config import settings
from app.models.paper import PaperTrade
from app.schemas.paper_trading import VirtualAccountCreate
from app.services.indicators import IndicatorService
from app.services.liquidity import LiquidityService
from app.services.paper_trading.account_manager import VirtualAccountManager
from app.services.paper_trading.order_executor import PaperOrderExecutor
from app.services.signals import lifecycle
from app.services.strategies.smc_pro_strategy import SMCProStrategy, _Bar


FIXED_NOW = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)


def _bars(count: int, *, high=100.0, low=90.0, close=95.0, open_=95.0):
    return [
        _Bar(
            index=i,
            timestamp=FIXED_NOW - timedelta(hours=count - i),
            open=open_,
            high=high,
            low=low,
            close=close,
        )
        for i in range(count)
    ]


def _set(bars, index: int, **updates) -> None:
    bar = bars[index]
    bars[index] = _Bar(
        bar.index,
        bar.timestamp,
        updates.get("open", bar.open),
        updates.get("high", bar.high),
        updates.get("low", bar.low),
        updates.get("close", bar.close),
    )


def _candle_objects(count: int, *, close=100.0, forming_last=False):
    out = []
    for i in range(count):
        out.append(
            SimpleNamespace(
                timestamp=FIXED_NOW - timedelta(hours=count - i),
                open=close - 1.0,
                high=close + 1.0,
                low=close - 2.0,
                close=close,
                is_closed=not (forming_last and i == count - 1),
            )
        )
    return out


# ---------------------------------------------------------------------------
# Parameters and no-lookahead
# ---------------------------------------------------------------------------


def test_all_pine_parameters_match():
    assert SMCProStrategy.PIVOT_LEFT == 5
    assert SMCProStrategy.PIVOT_RIGHT == 5
    assert SMCProStrategy.ATR_PERIOD == 14
    assert SMCProStrategy.DISPLACEMENT_ATR_MULT == 1.0
    assert SMCProStrategy.EQUAL_LEVEL_TOLERANCE_ATR == 0.15
    assert SMCProStrategy.SWEEP_EPSILON_ATR == 0.10
    assert SMCProStrategy.SEQUENCE_MAX_BARS == 20
    assert SMCProStrategy.ZONE_LIFE_BARS == 120
    assert SMCProStrategy.MTF_TIMEFRAMES == ("15m", "60m", "240m")


def test_no_session_gate_exists():
    """swing.txt:32,36,217,237 — the 1600-1800 window is visual shading only."""
    assert not hasattr(SMCProStrategy, "SESSION_START_UTC")
    assert not hasattr(SMCProStrategy, "SESSION_END_UTC")


def test_pivots_only_exist_after_five_right_confirmation_bars():
    strategy = SMCProStrategy()
    bars = _bars(30)
    _set(bars, 10, high=110.0)
    assert 10 not in strategy._pivot_map(bars[:15])
    assert "HIGH" in strategy._pivot_map(bars[:16])[10]
    # The pivot value is first consumed at bar 15 (index + 5).
    machine = strategy._run_state_machine(bars)
    assert machine.last_ph == 110.0
    assert machine.events[14]["event"] == "—"
    truncated = strategy._run_state_machine(bars[:15])
    assert truncated.last_ph is None


def test_forming_candle_never_enters_calculation():
    closed = _candle_objects(70)
    with_forming = _candle_objects(70, forming_last=True)
    with_forming[-1].close = 9999.0
    a = SMCProStrategy._closed_bars(closed, "1h", FIXED_NOW)
    b = SMCProStrategy._closed_bars(with_forming, "1h", FIXED_NOW)
    assert len(b) == len(a) - 1
    assert 9999.0 not in [x.close for x in b]


def test_dict_candles_are_also_filtered_by_as_of():
    candles = [
        {
            "timestamp": FIXED_NOW + timedelta(hours=i),
            "open": 99.0,
            "high": 101.0,
            "low": 98.0,
            "close": 100.0,
        }
        for i in range(5)
    ]
    assert SMCProStrategy._closed_bars(candles, "1h", FIXED_NOW) == []


def test_future_candles_after_as_of_cannot_change_decision():
    prefix = _candle_objects(120)
    future = []
    for candle in _candle_objects(80, close=5000.0):
        candle.timestamp += timedelta(hours=80)
        future.append(candle)
    indicators = IndicatorService().analyze_indicators(prefix, symbol="XAU/USD", timeframe="1h")
    structure = LiquidityService().analyze_liquidity_and_structure(
        prefix, symbol="XAU/USD", timeframe="1h"
    )
    shared = dict(
        symbol="XAU/USD",
        timeframe="1h",
        indicators=indicators,
        structure=structure,
        as_of=FIXED_NOW,
        candles_dict={"15m": prefix, "60m": prefix, "240m": prefix},
    )
    a = SMCProStrategy().analyze(candles=prefix, **shared)
    b = SMCProStrategy().analyze(candles=prefix + future, **shared)
    assert (a.direction, a.score, a.reasons) == (b.direction, b.score, b.reasons)


# ---------------------------------------------------------------------------
# Structure state, sweeps, equilibrium
# ---------------------------------------------------------------------------


def test_break_clears_the_broken_swing_level_and_tracks_struct_trend():
    bars = _bars(40)
    _set(bars, 10, high=110.0)
    _set(bars, 16, open=95.0, close=115.0, high=116.0)
    _set(bars, 17, close=116.0, high=117.0)
    _set(bars, 20, low=80.0)
    _set(bars, 26, open=85.0, close=75.0, low=74.0)
    _set(bars, 27, close=74.0, low=73.0)
    machine = SMCProStrategy()._run_state_machine(bars)

    assert machine.events[15]["event"] == "—"
    assert machine.events[16]["event"] == "BOS+"  # structTrend was 0
    assert machine.events[17]["event"] == "BOS+"  # no second break from same pivot
    assert machine.events[26]["event"] == "CHoCH-"  # structTrend was +1
    assert machine.events[27]["event"] == "CHoCH-"
    assert machine.struct_trend == -1
    assert machine.last_evt == "CHoCH-"


def test_sweep_close_is_strict_and_level_is_consumed_once():
    bars = _bars(40)
    _set(bars, 10, low=80.0)
    _set(bars, 16, low=70.0, close=80.0, high=85.0)  # close exactly at level
    _set(bars, 17, low=70.0, close=82.0, high=85.0)
    _set(bars, 18, low=70.0, close=82.0, high=85.0)
    machine = SMCProStrategy()._run_state_machine(bars)
    assert machine.events[16]["sweep_low"] is False
    assert machine.events[17]["sweep_low"] is True
    assert machine.events[18]["sweep_low"] is False  # sweptLoLvl == lastPL
    assert machine.swept_lo == 80.0


def test_equilibrium_uses_latest_swing_midpoint():
    bars = _bars(40)
    _set(bars, 10, high=110.0)
    _set(bars, 20, low=80.0)
    _set(bars, 25, close=94.0)
    machine = SMCProStrategy()._run_state_machine(bars)
    assert machine.equilibrium == 95.0
    assert machine.events[25]["in_discount"] is True
    bars25 = _bars(40)
    _set(bars25, 10, high=110.0)
    _set(bars25, 20, low=80.0)
    _set(bars25, 25, close=96.0)
    assert SMCProStrategy()._run_state_machine(bars25).events[25]["in_discount"] is False


# ---------------------------------------------------------------------------
# Setup track and zones
# ---------------------------------------------------------------------------


def test_setup_sequence_timeout_is_twenty_bars():
    bars = _bars(60, high=100.0, low=90.0, close=85.0, open_=85.0)
    _set(bars, 10, low=80.0)
    _set(bars, 16, low=70.0, close=82.0, high=85.0)
    machine = SMCProStrategy()._run_state_machine(bars)
    assert machine.events[16]["ph_l"] == 1
    assert machine.events[36]["ph_l"] == 1  # exactly 20 bars
    assert machine.events[37]["ph_l"] == 0  # 21 bars -> reset
    assert machine.ph_l == 0


def test_bos_advances_phase_and_setup_resets_after_trigger():
    bars = _bars(50, close=85.0, open_=85.0)
    _set(bars, 10, low=80.0)
    _set(bars, 16, low=70.0, close=82.0, high=85.0)
    _set(bars, 20, high=110.0)
    _set(bars, 27, open=98.0, close=92.0, high=99.0, low=91.0)  # OB candle
    _set(bars, 28, open=92.0, close=125.0, high=126.0, low=91.0)  # displacement
    _set(bars, 29, low=92.0)  # keep the zone alive until the tap
    _set(bars, 30, open=100.0, close=115.0, high=116.0, low=95.0)  # BOS + tap
    machine = SMCProStrategy()._run_state_machine(bars)
    assert machine.events[28]["event"] == "BOS+"  # structTrend was 0
    assert machine.events[28]["ph_l"] == 2  # any break advances, not CHoCH only
    assert machine.events[29]["tap_bull"] is True
    assert machine.events[29]["setup_long"] is True
    assert machine.events[30]["ph_l"] == 0  # setup resets the phase
    assert len(machine.setups) == 1
    assert machine.setups[0].side == "LONG"
    assert machine.setups[0].break_bar == 28
    assert machine.setups[0].tap_bar == 29


def test_zone_lifetime_is_120_bars():
    bars = _bars(200, high=100.0, low=92.0, close=96.0, open_=96.0)
    _set(bars, 4, open=98.0, close=92.0, high=99.0, low=91.0)
    _set(bars, 5, open=92.0, close=115.0, high=116.0, low=91.0)
    machine = SMCProStrategy()._run_state_machine(bars)
    assert machine.events[125]["active_zones"] >= 1  # age 120
    assert machine.events[126]["active_zones"] == 0  # age 121 -> removed
    assert all(z.bar != 5 for z in machine.zones)


def test_zone_invalidation_uses_wick_extremes():
    bars = _bars(20, high=100.0, low=92.0, close=96.0, open_=96.0)
    _set(bars, 4, open=98.0, close=92.0, high=99.0, low=91.0)
    _set(bars, 5, open=92.0, close=115.0, high=116.0, low=91.0)
    _set(bars, 8, low=90.0)  # wick below zBot, close stays above it
    machine = SMCProStrategy()._run_state_machine(bars)
    assert all(z.bar != 5 for z in machine.zones)
    assert machine.events[8]["tap_bull"] is False


def test_zone_tap_is_one_shot():
    bars = _bars(20, high=100.0, low=92.0, close=96.0, open_=96.0)
    _set(bars, 4, open=98.0, close=92.0, high=99.0, low=91.0)
    _set(bars, 5, open=92.0, close=115.0, high=116.0, low=91.0)
    machine = SMCProStrategy()._run_state_machine(bars)
    assert machine.events[6]["tap_bull"] is True
    assert machine.events[7]["tap_bull"] is False
    assert machine.events[9]["tap_bull"] is False
    assert [z for z in machine.zones if z.bar == 5][0].tap is True


def test_order_block_has_no_twelve_bar_lookback_cap():
    bars = _bars(40, high=100.0, low=92.0, close=96.0, open_=96.0)
    _set(bars, 0, open=98.0, close=92.0, high=99.0, low=91.0)
    _set(bars, 25, open=92.0, close=125.0, high=126.0, low=91.0)
    machine = SMCProStrategy()._run_state_machine(bars)
    # zBar is the creation bar (25); the OB prices come from the bar-0 candle.
    assert any(
        z.bar == 25 and z.direction == 1 and z.kind == 0 and z.top == 99.0 and z.bot == 91.0
        for z in machine.zones
    )


# ---------------------------------------------------------------------------
# MTF display-only, isolation, account policy
# ---------------------------------------------------------------------------


def test_mtf_bias_is_display_only_and_includes_15m():
    htf = _candle_objects(70)
    display, details = SMCProStrategy()._mtf_bias(
        symbol="XAU/USD",
        timeframe="1h",
        primary_candles=[],
        kwargs={"candles_dict": {"15m": htf, "60m": htf, "240m": htf}, "as_of": FIXED_NOW},
        mtf=None,
    )
    assert details["timeframes_used"] == ["15m", "60m", "240m"]
    assert all(tf in display for tf in ("15m", "60m", "240m"))
    assert details["is_display_only"] is True
    assert details["closed_candles_only"] is True


def test_mtf_bias_does_not_veto_a_signal(test_db_session):
    # Engine metadata always marks MTF as display-only; no direction gate exists.
    from app.services.indicators import IndicatorService
    from app.services.liquidity import LiquidityService

    candles = _candle_objects(120)
    indicators = IndicatorService().analyze_indicators(candles, symbol="XAU/USD", timeframe="1h")
    structure = LiquidityService().analyze_liquidity_and_structure(
        candles, symbol="XAU/USD", timeframe="1h"
    )
    base = dict(
        symbol="XAU/USD",
        timeframe="1h",
        candles=candles,
        indicators=indicators,
        structure=structure,
        as_of=FIXED_NOW,
    )
    bull = SMCProStrategy().analyze(
        **base, candles_dict={"15m": _candle_objects(70, close=200), "60m": _candle_objects(70, close=200), "240m": _candle_objects(70, close=200)}
    )
    bear = SMCProStrategy().analyze(
        **base, candles_dict={"15m": _candle_objects(70, close=1), "60m": _candle_objects(70, close=1), "240m": _candle_objects(70, close=1)}
    )
    assert bull.direction == bear.direction
    assert bull.metadata["mtf_is_display_only"] is True


def test_post_sl_cooldown_is_scoped_to_strategy_account(test_db_session, monkeypatch):
    monkeypatch.setattr(settings, "POST_SL_COOLDOWN_MINUTES", 30)
    manager = VirtualAccountManager()
    smc = manager.get_or_create_default_account(test_db_session)
    pro = manager.create_account(
        test_db_session,
        VirtualAccountCreate(name="smc_pro_paper", initial_balance=10000.0),
    )
    test_db_session.add(
        PaperTrade(
            account_id=smc.id,
            symbol="XAU/USD",
            direction="SELL",
            order_type="MARKET",
            status="CLOSED",
            entry_price=1.0,
            current_price=1.0,
            stop_loss=1.1,
            take_profit_1=0.9,
            initial_position_size=0.01,
            remaining_position_size=0.01,
            margin_used=0.0,
            opened_at=datetime.now(timezone.utc) - timedelta(hours=1),
            closed_at=datetime.now(timezone.utc),
            exit_reason="SL_HIT",
        )
    )
    test_db_session.commit()
    assert lifecycle.has_recent_sl_hit(test_db_session, "XAU/USD", account_id=smc.id) is True
    assert lifecycle.has_recent_sl_hit(test_db_session, "XAU/USD", account_id=pro.id) is False


def test_account_routing_is_explicit_and_never_auto_creates(test_db_session):
    manager = VirtualAccountManager()
    assert settings.STRATEGY_ACCOUNT_IDS["SMC"] == 1
    assert settings.STRATEGY_ACCOUNT_IDS["SMC_PRO"] == 2
    primary = manager.get_or_create_default_account(test_db_session)
    assert manager.resolve_account_for_strategy(test_db_session, None).id == primary.id
    try:
        manager.resolve_account_for_strategy(test_db_session, "SMC_PRO")
    except ValueError as exc:
        assert "not configured" in str(exc)
    else:
        raise AssertionError("auto-creation of smc_pro_paper was not disabled")
    pro = manager.create_account(
        test_db_session,
        VirtualAccountCreate(name="smc_pro_paper", initial_balance=5000.0),
    )
    assert manager.resolve_account_for_strategy(test_db_session, "SMC_PRO").id == pro.id
    assert pro.balance == 5000.0  # no balance copied from primary


def test_smc_position_does_not_block_smc_pro_slot(test_db_session):
    manager = VirtualAccountManager()
    smc = manager.resolve_account_for_strategy(test_db_session, None)
    pro = manager.create_account(
        test_db_session,
        VirtualAccountCreate(name="smc_pro_paper", initial_balance=10000.0),
    )
    test_db_session.add(
        PaperTrade(
            account_id=smc.id,
            symbol="XAU/USD",
            direction="BUY",
            order_type="MARKET",
            status="OPEN",
            entry_price=1.0,
            current_price=1.0,
            stop_loss=0.9,
            take_profit_1=1.3,
            initial_position_size=0.01,
            remaining_position_size=0.01,
            margin_used=0.0,
            opened_at=FIXED_NOW,
        )
    )
    test_db_session.commit()
    executor = PaperOrderExecutor()
    with pytest.raises(ValueError, match="Position slot unavailable"):
        executor._assert_execution_slot_available(
            test_db_session, "EUR/USD", account_id=smc.id
        )
    executor._assert_execution_slot_available(
        test_db_session, "EUR/USD", account_id=pro.id
    )
