"""Regression tests locking the live SMC scanner and monitor to Gold-Only (XAU/USD)."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.config import ACTIVE_SYMBOLS, ARCHIVED_FOREX_SYMBOLS, Settings
from app.core.database import Base
from app.models.paper import PaperTrade, VirtualAccount
from app.schemas.indicators import ATRSnapshot, EMASnapshot, IndicatorAnalysisResponse, RSISnapshot
from app.schemas.liquidity import AdvancedStructureAnalysisResponse
from app.schemas.structure import StructureAnalysisResponse, TrendDirection
from app.services.strategies.strategy_manager import StrategyManager

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))


def _mock_indicators(symbol: str = "XAU/USD") -> IndicatorAnalysisResponse:
    now = datetime.now(timezone.utc)
    return IndicatorAnalysisResponse(
        symbol=symbol,
        timeframe="1h",
        timestamp=now,
        current_price=2500.0 if "XAU" in symbol else 1.10,
        ema=EMASnapshot(
            ema_20=2505.0,
            ema_50=2500.0,
            ema_200=2490.0,
            ema_trend="BULLISH_STACK",
            price_vs_ema200="ABOVE",
            golden_cross=False,
            death_cross=False,
        ),
        rsi=RSISnapshot(rsi_value=55.0, condition="NEUTRAL"),
        atr=ATRSnapshot(atr_value=5.0, atr_pips=50.0, volatility_state="NORMAL"),
        divergences=[],
        recent_patterns=[],
        active_fvgs=[],
        confluence_bias="BULLISH",
        confluence_score=70.0,
    )


def _mock_structure(symbol: str = "XAU/USD") -> AdvancedStructureAnalysisResponse:
    now = datetime.now(timezone.utc)
    base = StructureAnalysisResponse(
        symbol=symbol,
        timeframe="1h",
        trend=TrendDirection.BULLISH,
        trend_strength=0.7,
        key_support=2480.0,
        key_resistance=2520.0,
        total_candles=100,
        total_swings=10,
        timestamp=now,
    )
    return AdvancedStructureAnalysisResponse(
        symbol=symbol,
        timeframe="1h",
        timestamp=now,
        current_price=2500.0,
        trend=TrendDirection.BULLISH,
        trend_strength=0.7,
        market_state="TRENDING",
        base_structure=base,
        latest_bos=None,
        latest_sweep=None,
    )


def test_config_locks_active_symbols_to_xauusd_and_rejects_forex():
    assert ACTIVE_SYMBOLS == ["XAU/USD"]
    assert ARCHIVED_FOREX_SYMBOLS == ["EUR/USD", "USD/JPY"]

    s1 = Settings(SUPPORTED_SYMBOLS=["EUR/USD", "USD/JPY", "XAU/USD"])
    assert s1.SUPPORTED_SYMBOLS == ["XAU/USD"]

    s2 = Settings(SUPPORTED_SYMBOLS=["EURUSD", "USDJPY"])
    assert s2.SUPPORTED_SYMBOLS == ["XAU/USD"]


def test_strategy_manager_disables_archived_forex_in_live_mode():
    manager = StrategyManager()
    assert manager.is_symbol_enabled("XAU/USD") is True
    assert manager.is_symbol_enabled("XAUUSD") is True
    assert manager.is_symbol_enabled("EUR/USD") is False
    assert manager.is_symbol_enabled("EURUSD") is False
    assert manager.is_symbol_enabled("USD/JPY") is False
    assert manager.is_symbol_enabled("USDJPY") is False

    for fx in ("EUR/USD", "USD/JPY"):
        res = manager.run_all_strategies(
            symbol=fx,
            timeframe="1h",
            candles=[],
            indicators=_mock_indicators(fx),
            structure=_mock_structure(fx),
        )
        assert res == []

    xau_res = manager.run_all_strategies(
        symbol="XAU/USD",
        timeframe="1h",
        candles=[],
        indicators=_mock_indicators("XAU/USD"),
        structure=_mock_structure("XAU/USD"),
    )
    assert len(xau_res) == 1
    assert xau_res[0].strategy_name == "Strategy A (SMC Sniper)"


def test_live_smc_monitor_tracks_only_xauusd_trades(monkeypatch):
    import live_smc_monitor

    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    now = datetime.now(timezone.utc)
    db = TestingSessionLocal()
    try:
        acct = VirtualAccount(
            id=1,
            name="Primary Virtual Account",
            initial_balance=2000.0,
            balance=2040.0,
            equity=2040.0,
            free_margin=2040.0,
            margin_used=0.0,
            is_active=True,
        )
        db.add(acct)
        db.add_all(
            [
                PaperTrade(
                    account_id=1,
                    symbol="XAU/USD",
                    direction="BUY",
                    order_type="MARKET",
                    status="CLOSED",
                    entry_price=3000.0,
                    current_price=3060.0,
                    exit_price=3060.0,
                    stop_loss=2980.0,
                    take_profit_1=3060.0,
                    initial_position_size=0.01,
                    remaining_position_size=0.0,
                    realized_pnl=60.0,
                    return_r=3.0,
                    exit_reason="TP1_FULL_EXIT",
                    opened_at=now - timedelta(days=2),
                    closed_at=now - timedelta(days=1),
                ),
                PaperTrade(
                    account_id=1,
                    symbol="EUR/USD",
                    direction="BUY",
                    order_type="MARKET",
                    status="CLOSED",
                    entry_price=1.1000,
                    current_price=1.0985,
                    exit_price=1.0985,
                    stop_loss=1.0985,
                    take_profit_1=1.1045,
                    initial_position_size=0.10,
                    remaining_position_size=0.0,
                    realized_pnl=-15.0,
                    return_r=-1.0,
                    exit_reason="SL_HIT",
                    opened_at=now - timedelta(days=3),
                    closed_at=now - timedelta(days=2),
                ),
                PaperTrade(
                    account_id=1,
                    symbol="USD/JPY",
                    direction="BUY",
                    order_type="MARKET",
                    status="OPEN",
                    entry_price=150.00,
                    current_price=150.00,
                    stop_loss=149.85,
                    take_profit_1=150.45,
                    initial_position_size=0.01,
                    remaining_position_size=0.01,
                    opened_at=now - timedelta(hours=4),
                ),
            ]
        )
        db.commit()
    finally:
        db.close()

    monkeypatch.setattr(live_smc_monitor, "SessionLocal", TestingSessionLocal)
    report = live_smc_monitor.collect_live_smc_report(account_id=1, as_of=now)

    assert report["production_lock"]["symbol"] == "XAU/USD"
    assert report["production_lock"]["active_symbols"] == ["XAU/USD"]
    assert report["account"]["open_positions_count"] == 0
    assert report["rolling_windows"]["all_time"]["trades"] == 1
    assert report["rolling_windows"]["all_time"]["net_pnl_usd"] == 60.0
    assert report["rolling_windows"]["all_time"]["total_r"] == 3.0
    assert [t["symbol"] for t in report["recent_closed_trades"]] == ["XAU/USD"]
