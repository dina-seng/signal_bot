"""Per-asset pip geometry and multi-asset SMC harness contracts."""

from datetime import datetime, timedelta, timezone

import pytest

from app.schemas.signal import SignalDirection
from app.services.signals.asset_config import (
    ASSET_CONFIG,
    get_asset_config,
)
from app.services.signals.risk_engine import MIN_SL_POINTS, RiskEngine


# --------------------------------------------------------------------------
# ASSET_CONFIG invariants
# --------------------------------------------------------------------------
def test_gold_geometry_is_bit_identical_to_legacy_points():
    config = get_asset_config("XAU/USD")
    assert config.pip_size == 0.10
    assert config.min_sl_distance == pytest.approx(MIN_SL_POINTS)  # 20 price points
    assert config.max_sl_distance == pytest.approx(25.0)
    assert RiskEngine._sl_distance_bounds("XAU/USD") == (20.0, 25.0)


def test_forex_geometry_is_pip_denominated_not_gold_scaled():
    eur = get_asset_config("EUR/USD")
    assert eur.pip_size == pytest.approx(0.0001)
    assert (eur.min_sl_pips, eur.max_sl_pips) == (15.0, 25.0)
    assert eur.min_sl_distance == pytest.approx(0.0015)
    assert eur.max_sl_distance == pytest.approx(0.0025)

    jpy = get_asset_config("USD/JPY")
    assert jpy.pip_size == pytest.approx(0.01)
    assert (jpy.min_sl_pips, jpy.max_sl_pips) == (15.0, 25.0)
    assert jpy.min_sl_distance == pytest.approx(0.15)
    assert jpy.max_sl_distance == pytest.approx(0.25)


def test_aliases_resolve_to_canonical_asset_config():
    assert get_asset_config("EURUSD").symbol == "EUR/USD"
    assert get_asset_config("usd/jpy").symbol == "USD/JPY"


def test_every_asset_pip_size_matches_instrument_spec():
    from app.services.market_data.symbols import get_instrument_spec

    for canonical, config in ASSET_CONFIG.items():
        spec = get_instrument_spec(canonical)
        assert config.pip_size == pytest.approx(spec.pip_size), canonical
        assert config.min_sl_pips < config.max_sl_pips, canonical
        assert config.spread_pips > 0, canonical


# --------------------------------------------------------------------------
# RiskEngine pip behaviour
# --------------------------------------------------------------------------
def _swing(price, swing_type):
    from app.schemas.structure import SwingType

    class _S:
        def __init__(self):
            self.price = price
            self.swing_type = swing_type

    return _S()


def test_fx_stop_floor_is_widened_in_pips_not_price_units():
    from app.schemas.structure import SwingType

    levels = RiskEngine().resolve_levels(
        symbol="EUR/USD",
        direction=SignalDirection.BUY,
        entry_price=1.10000,
        timeframe="15m",
        candles=[],
        swings=[_swing(1.09995, SwingType.SWING_LOW)],
    )
    # Structural stop 0.5 pip away is widened to the 15-pip floor.
    assert levels.sl_distance == pytest.approx(0.0015)
    assert levels.stop_loss == pytest.approx(1.09850)
    assert levels.sl_widened is True


def test_fx_stop_cap_is_clamped_in_pips():
    from app.schemas.structure import SwingType

    levels = RiskEngine().resolve_levels(
        symbol="USD/JPY",
        direction=SignalDirection.BUY,
        entry_price=150.000,
        timeframe="15m",
        candles=[],
        swings=[_swing(140.000, SwingType.SWING_LOW)],
    )
    assert levels.sl_distance == pytest.approx(0.25)  # 25 pips cap
    assert levels.stop_loss == pytest.approx(149.750)
    assert levels.take_profit_1 == pytest.approx(150.750)  # 3R


def test_fx_dynamic_lot_uses_two_thousand_account_at_one_percent():
    levels = RiskEngine().resolve_levels(
        symbol="EUR/USD",
        direction=SignalDirection.BUY,
        entry_price=1.10000,
        timeframe="15m",
        candles=[],
        swings=[],
        balance=2000.0,
        risk_percent=1.0,
    )
    assert levels.risk_amount_usd == pytest.approx(20.0)
    # No structural swing -> the asset's 15-pip floor becomes the implicit gap
    # (0.0015 price), so 20 USD / (0.0015 * 100000) = 0.1333 -> 0.133 lots on
    # the FX micro grid (0.001), risking ~$19.95.
    assert levels.sl_distance == pytest.approx(0.0015)
    assert levels.lot_size == pytest.approx(0.133)
    assert levels.lot_size * 100000 * levels.sl_distance == pytest.approx(19.95, abs=0.1)


def test_apply_min_sl_buffer_is_symmetric_for_fx():
    sl, dist, widened = RiskEngine.apply_min_sl_buffer(
        SignalDirection.SELL, 1.10000, 1.10005, symbol="EUR/USD"
    )
    assert widened is True
    assert dist == pytest.approx(0.0015)
    assert sl == pytest.approx(1.10150)


# --------------------------------------------------------------------------
# Contract-size consistency (the USD/JPY 100x sizing bug)
# --------------------------------------------------------------------------
def test_contract_size_matches_broker_profile_for_every_asset():
    """Sizing and flooring must use the SAME contract basis.

    Regression: ``calculate_trade_risk`` derived the FX contract from
    ``pip_value / pip_size`` (10 / 0.01 = 1,000 units for USD/JPY) while
    ``resolve_levels``/flooring used the broker profile (100,000 units),
    understating USD/JPY risk by 100x.
    """
    from app.services.paper_trading.broker_spec import get_broker_spec

    engine = RiskEngine()
    for symbol, expected in (
        ("XAU/USD", 100.0),
        ("EUR/USD", 100_000.0),
        ("USD/JPY", 100_000.0),
    ):
        spec = get_broker_spec(symbol=symbol)
        assert engine._contract_size(symbol) == pytest.approx(expected)
        assert float(spec.contract_size) == pytest.approx(expected)


def test_fx_sizing_stays_within_the_two_thousand_dollar_budget():
    """A $2,000 / 1% ($20) budget must actually be honoured on both FX pairs."""
    engine = RiskEngine()
    for symbol, entry in (("EUR/USD", 1.1000), ("USD/JPY", 150.0)):
        levels = engine.resolve_levels(
            symbol=symbol,
            direction=SignalDirection.BUY,
            entry_price=entry,
            timeframe="15m",
            balance=2000.0,
            risk_percent=1.0,
        )
        risk_usd = levels.lot_size * engine._contract_size(symbol) * levels.sl_distance
        assert risk_usd <= 20.0 + 0.5, (symbol, risk_usd)
        assert risk_usd > 0.0, symbol


def test_gold_min_lot_exactly_matches_the_budget():
    engine = RiskEngine()
    levels = engine.resolve_levels(
        symbol="XAU/USD",
        direction=SignalDirection.BUY,
        entry_price=3600.0,
        timeframe="15m",
        balance=2000.0,
        risk_percent=1.0,
    )
    # 0.01 lot x 100 oz x 20 points = $20.
    assert levels.lot_size == pytest.approx(0.01)
    assert levels.lot_size * 100.0 * levels.sl_distance == pytest.approx(20.0)


# --------------------------------------------------------------------------
# Calendar: FX session vs gold session
# --------------------------------------------------------------------------
def test_fx_calendar_has_no_weekday_maintenance_break_but_opens_sunday_5pm():
    from app.services.market_data.calendar import is_fx_market_open, is_market_open

    summer_wed_17h = datetime(2026, 7, 15, 21, 15, tzinfo=timezone.utc)  # 17:15 NY
    assert is_market_open(summer_wed_17h) is False   # gold maintenance break
    assert is_fx_market_open(summer_wed_17h) is True  # FX keeps trading

    sunday_1745ny = datetime(2026, 7, 19, 21, 45, tzinfo=timezone.utc)  # 17:45 NY
    assert is_fx_market_open(sunday_1745ny) is True
    assert is_market_open(sunday_1745ny) is False

    friday_1715ny = datetime(2026, 7, 17, 21, 15, tzinfo=timezone.utc)
    assert is_fx_market_open(friday_1715ny) is False


def test_filter_symbol_candles_drops_flat_placeholders_only_for_fx():
    from types import SimpleNamespace

    from app.services.market_data.calendar import filter_symbol_candles

    def bar(ts, o, h, l, c):
        return SimpleNamespace(timestamp=ts, open=o, high=h, low=l, close=c)

    wed = datetime(2026, 7, 15, 14, 0, tzinfo=timezone.utc)
    live = bar(wed, 1.10, 1.11, 1.09, 1.105)
    flat = bar(wed + timedelta(minutes=15), 1.105, 1.105, 1.105, 1.105)

    assert filter_symbol_candles([live, flat], "EUR/USD") == [live]
    # Gold's historical filter is unchanged (flat bars on gold are kept here).
    assert filter_symbol_candles([live, flat], "XAU/USD") == [live, flat]


# --------------------------------------------------------------------------
# Resampler session predicate plumbing
# --------------------------------------------------------------------------
def test_resampler_accepts_fx_session_predicate():
    from app.schemas.candle import CandleCreate
    from app.services.market_data.calendar import is_fx_market_open
    from app.services.market_data.resample import resample_ohlc

    start = datetime(2026, 7, 15, 12, 0, tzinfo=timezone.utc)
    bars = [
        CandleCreate(
            symbol="EUR/USD",
            timeframe="15m",
            timestamp=start + timedelta(minutes=15 * i),
            open=1.10 + i * 0.0001,
            high=1.10 + i * 0.0001 + 0.0002,
            low=1.10 + i * 0.0001 - 0.0002,
            close=1.10 + i * 0.0001,
            volume=1.0,
        )
        for i in range(4)
    ]
    assert len(resample_ohlc(bars, "1h", calendar_aware=True)) == 1
    assert len(
        resample_ohlc(bars, "1h", calendar_aware=True, market_open=is_fx_market_open)
    ) == 1


# --------------------------------------------------------------------------
# QQQ Equity Configuration & RTH Calendar
# --------------------------------------------------------------------------
def test_qqq_asset_config_and_risk_engine_sizing():
    from app.schemas.structure import SwingType
    from app.services.market_data.symbols import get_instrument_spec
    from app.services.paper_trading.broker_spec import get_broker_spec

    cfg = get_asset_config("QQQ")
    spec = get_instrument_spec("QQQ")
    broker = get_broker_spec(symbol="QQQ")

    assert cfg.pip_size == pytest.approx(0.01)
    assert cfg.min_sl_pips == pytest.approx(150.0)
    assert cfg.max_sl_pips == pytest.approx(300.0)
    assert cfg.min_sl_distance == pytest.approx(1.50)
    assert cfg.max_sl_distance == pytest.approx(3.00)
    assert cfg.contract_size == pytest.approx(1.0)
    assert spec.contract_size == pytest.approx(1.0)
    assert broker.name == "alpaca_equity"
    assert float(broker.contract_size) == pytest.approx(1.0)

    # $2,000 / 1% = $20 risk budget. 1.00 tight structural stop widens to $1.50 -> 13 shares
    levels = RiskEngine().resolve_levels(
        symbol="QQQ",
        direction=SignalDirection.BUY,
        entry_price=500.00,
        timeframe="15m",
        candles=[],
        swings=[_swing(499.50, SwingType.SWING_LOW)],
        balance=2000.0,
        risk_percent=1.0,
    )
    assert levels.sl_widened is True
    assert levels.sl_distance == pytest.approx(1.50)
    assert levels.stop_loss == pytest.approx(498.50)
    assert levels.take_profit_1 == pytest.approx(504.50)  # 3R
    assert levels.lot_size == pytest.approx(13.0)
    assert levels.lot_size * levels.sl_distance <= 20.0 + 1e-9

    # Wide structural stop clamps to $3.00 -> 6 shares
    clamped = RiskEngine().resolve_levels(
        symbol="QQQ",
        direction=SignalDirection.BUY,
        entry_price=500.00,
        timeframe="15m",
        candles=[],
        swings=[_swing(490.00, SwingType.SWING_LOW)],
        balance=2000.0,
        risk_percent=1.0,
    )
    assert clamped.sl_distance == pytest.approx(3.00)
    assert clamped.stop_loss == pytest.approx(497.00)
    assert clamped.lot_size == pytest.approx(6.0)


def test_qqq_rth_calendar_filters_extended_hours():
    from types import SimpleNamespace
    from app.services.market_data.calendar import filter_symbol_candles, is_us_equity_rth_open

    # 2026-07-15 is EDT (UTC-4): 09:30 NY = 13:30 UTC, 16:00 NY = 20:00 UTC
    pre = SimpleNamespace(timestamp=datetime(2026, 7, 15, 13, 15, tzinfo=timezone.utc), open=500, high=501, low=499, close=500)
    open_bar = SimpleNamespace(timestamp=datetime(2026, 7, 15, 13, 30, tzinfo=timezone.utc), open=500, high=501, low=499, close=500)
    last_bar = SimpleNamespace(timestamp=datetime(2026, 7, 15, 19, 45, tzinfo=timezone.utc), open=500, high=501, low=499, close=500)
    after = SimpleNamespace(timestamp=datetime(2026, 7, 15, 20, 0, tzinfo=timezone.utc), open=500, high=501, low=499, close=500)

    assert is_us_equity_rth_open(pre.timestamp) is False
    assert is_us_equity_rth_open(open_bar.timestamp) is True
    assert is_us_equity_rth_open(last_bar.timestamp) is True
    assert is_us_equity_rth_open(after.timestamp) is False
    assert filter_symbol_candles([pre, open_bar, last_bar, after], "QQQ") == [open_bar, last_bar]

