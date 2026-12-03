"""Auto-execution safety gates, DB creation, and Telegram notification."""

import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from app.core.config import settings
from app.models.candle import Candle
from app.models.paper import PaperTrade
from app.models.signal import Signal
from app.schemas.paper_trading import PaperTradeResponse
from app.schemas.signal import SignalDirection, SignalResponse, SignalStatus
from app.services.market_data.mock_provider import MockMarketDataProvider
from app.services.news.mock_provider import MockNewsProvider
from app.services.paper_trading import PaperTradingService
from app.services.telegram.client import MockTelegramClient
from app.services.telegram.message_formatter import TelegramMessageFormatter
from app.services.telegram.scanner import AutomatedMarketScanner


def _seed_15m_sell_setup(db):
    """Closed 15m candles with a confirmed swing high at 3600."""
    now = datetime.now(timezone.utc)
    bars = [
        (3585, 3590, 3582),
        (3590, 3595, 3585),
        (3598, 3600, 3592),
        (3595, 3598, 3590),
        (3592, 3596, 3588),
        (3590, 3594, 3586),
    ]
    for i, (close, high, low) in enumerate(bars):
        db.add(Candle(
            symbol="XAU/USD", timeframe="15m",
            timestamp=now - timedelta(minutes=15 * (len(bars) - i)),
            open=close, high=high, low=low, close=close, volume=100.0,
        ))
    db.commit()


def _persist_signal(db, fp="auto_fp_1", timeframe="15m"):
    now = datetime.now(timezone.utc)
    sig = Signal(
        symbol="XAU/USD", timeframe=timeframe, direction="SELL", setup_score=80.0,
        entry_price=3590.0, stop_loss=3600.0, take_profit_1=3560.0,
        fingerprint=fp, reasons=[], status="ACTIVE", timestamp=now,
    )
    db.add(sig)
    db.commit()
    db.refresh(sig)
    return sig


def _signal_response(db_signal, timeframe="15m"):
    return SignalResponse(
        id=db_signal.id,
        symbol=db_signal.symbol,
        timeframe=timeframe,
        direction=SignalDirection.SELL,
        setup_score=80.0,
        entry_price=3590.0,
        stop_loss=3600.0,
        take_profit_1=3560.0,
        risk_reward=3.0,
        fingerprint=db_signal.fingerprint,
        reasons=[],
        status=SignalStatus.ACTIVE,
        timestamp=db_signal.timestamp,
    )


def _scanner(db, tg=None):
    return AutomatedMarketScanner(
        paper_service=PaperTradingService(),
        telegram_client=tg or MockTelegramClient(),
        market_provider=MockMarketDataProvider(),
        news_provider=MockNewsProvider(),
    )


def test_auto_execution_creates_trade_and_notifies_telegram(test_db_session):
    _seed_15m_sell_setup(test_db_session)
    db_signal = _persist_signal(test_db_session)
    tg = MockTelegramClient()
    scanner = _scanner(test_db_session, tg)

    trade = asyncio.run(scanner._auto_execute_signal(
        test_db_session, _signal_response(db_signal), True
    ))

    assert trade is not None
    assert test_db_session.query(PaperTrade).count() == 1
    # Ghost-trade regression: auto fills must be OPEN, not PENDING, so the
    # dashboard's ?status=OPEN query can see them.
    assert trade.status == "OPEN"
    assert test_db_session.get(PaperTrade, trade.id).status == "OPEN"
    assert any(
        p.id == trade.id
        for p in PaperTradingService().get_positions(test_db_session, status="OPEN")
    )
    assert trade.initial_position_size == pytest.approx(0.01)
    # Risk Engine applies the 20pt buffer to the structural SL; execution
    # re-derives the exact 1:3 target from the ACTUAL spread-adjusted fill.
    sl_distance = abs(trade.entry_price - trade.stop_loss)
    assert sl_distance >= 20.0
    assert abs(trade.take_profit_1 - trade.entry_price) == pytest.approx(
        sl_distance * 3, abs=1e-5
    )
    assert len(tg.sent_messages) >= 1
    assert "<b>AUTO-EXECUTED:</b> SELL XAU/USD" in tg.sent_messages[-1]["text"]
    assert "Lot: <code>0.01</code>" in tg.sent_messages[-1]["text"]
    assert "R:R <code>1:3</code>" in tg.sent_messages[-1]["text"]


def test_auto_execution_executes_1h_signal_and_skips_unsupported_tf(test_db_session):
    _seed_15m_sell_setup(test_db_session)
    db_signal_1h = _persist_signal(test_db_session, fp="auto_fp_1h", timeframe="1h")
    tg = MockTelegramClient()
    scanner = _scanner(test_db_session, tg)

    trade_1h = asyncio.run(scanner._auto_execute_signal(
        test_db_session, _signal_response(db_signal_1h, timeframe="1h"), True
    ))
    assert trade_1h is not None
    assert trade_1h.status == "OPEN"
    assert test_db_session.query(PaperTrade).count() == 1
    assert len(tg.sent_messages) == 1

    db_signal_1w = _persist_signal(test_db_session, fp="auto_fp_1w", timeframe="1w")
    trade_1w = asyncio.run(scanner._auto_execute_signal(
        test_db_session, _signal_response(db_signal_1w, timeframe="1w"), False
    ))
    assert trade_1w is None
    assert test_db_session.query(PaperTrade).count() == 1


def test_auto_execution_respects_position_cap(test_db_session, monkeypatch, caplog):
    monkeypatch.setattr(settings, "MAX_OPEN_POSITIONS", 1)
    scanner = _scanner(test_db_session)
    # Occupy the single allowed slot.
    test_db_session.add(PaperTrade(
        account_id=scanner.paper_service.account_manager.get_or_create_default_account(
            test_db_session
        ).id,
        symbol="XAU/USD", direction="BUY", order_type="MARKET", status="OPEN",
        entry_price=3590.0, current_price=3590.0, stop_loss=3580.0,
        take_profit_1=3620.0, initial_position_size=0.01,
        remaining_position_size=0.01, margin_used=0.0,
        opened_at=datetime.now(timezone.utc),
    ))
    test_db_session.commit()
    _seed_15m_sell_setup(test_db_session)
    db_signal = _persist_signal(test_db_session, fp="auto_fp_cap")

    with caplog.at_level("WARNING"):
        trade = asyncio.run(scanner._auto_execute_signal(
            test_db_session, _signal_response(db_signal), False
        ))

    assert trade is None
    assert "Auto-execution skipped: Position cap reached." in caplog.text
    assert test_db_session.query(PaperTrade).count() == 1


def test_auto_execution_widens_tight_15m_stop_to_min_buffer(test_db_session, caplog):
    _seed_15m_sell_setup(test_db_session)
    db_signal = _persist_signal(test_db_session, fp="auto_fp_wide")
    scanner = _scanner(test_db_session)

    with caplog.at_level("WARNING"):
        trade = asyncio.run(scanner._auto_execute_signal(
            test_db_session, _signal_response(db_signal), False
        ))
    # The old SL-distance cap used to reject buffered stops; fixed 0.01 lot
    # means they are always executable, and a tight stop is widened to 20 pts.
    assert trade is not None
    assert abs(trade.entry_price - trade.stop_loss) >= 20.0
    assert "SL widened to minimum buffer of 20 points" in caplog.text
    assert test_db_session.query(PaperTrade).count() == 1


def test_auto_execution_is_idempotent(test_db_session):
    _seed_15m_sell_setup(test_db_session)
    db_signal = _persist_signal(test_db_session, fp="auto_fp_dup")
    scanner = _scanner(test_db_session)

    first = asyncio.run(scanner._auto_execute_signal(
        test_db_session, _signal_response(db_signal), False
    ))
    second = asyncio.run(scanner._auto_execute_signal(
        test_db_session, _signal_response(db_signal), False
    ))

    assert first is not None
    assert second is None
    assert test_db_session.query(PaperTrade).count() == 1


def test_formatter_auto_execution_message():
    trade = PaperTradeResponse(
        id=1, account_id=1, symbol="XAU/USD", direction=SignalDirection.SELL,
        order_type="MARKET", status="OPEN", entry_price=3589.95, current_price=3590.0,
        stop_loss=3600.0, take_profit_1=3559.80,
        initial_position_size=0.01, remaining_position_size=0.01,
        margin_used=0.0, tp1_hit=False, realized_pnl=0.0, unrealized_pnl=0.0,
        pnl_pips=0.0, return_r=0.0, opened_at=datetime.now(timezone.utc),
        created_at=datetime.now(timezone.utc),
    )
    msg = TelegramMessageFormatter.format_auto_execution(trade)
    assert msg.startswith("🤖 <b>AUTO-EXECUTED:</b> SELL XAU/USD @")
    assert "SL:" in msg and "TP:" in msg
    assert "Lot: <code>0.01</code>" in msg and "R:R <code>1:3</code>" in msg


@pytest.mark.asyncio
async def test_run_scan_cycle_executes_63_score_1h_xau_signal_and_broadcasts(test_db_session):
    """Valid 63/100 1h XAU/USD BUY signal creates a paper_trades row and broadcasts."""
    from unittest.mock import MagicMock
    from app.models.user import User
    from app.schemas.signal import MarketScanResponse, MarketScanSymbolResult, ScoreBreakdown
    from app.schemas.telegram import TelegramCommandRequest
    from app.services.telegram.command_handler import TelegramCommandHandler

    settings.PAPER_TRADING = True
    settings.SCANNER_AUTO_TRADE_PAPER = True
    settings.MIN_SETUP_SCORE = 60.0

    PaperTradingService().account_manager.get_or_create_default_account(test_db_session)
    _seed_15m_sell_setup(test_db_session)

    # User sends /start -> must be registered as a subscriber in users table
    tg = MockTelegramClient()
    cmd_handler = TelegramCommandHandler(telegram_client=tg)
    await cmd_handler.handle_command(
        db=test_db_session,
        request=TelegramCommandRequest(
            command="/start", chat_id="555001", user_id=555001, user_name="trader1"
        ),
    )
    assert test_db_session.query(User).filter(User.telegram_id == 555001).count() == 1
    tg.sent_messages.clear()

    now = datetime.now(timezone.utc)
    db_sig = Signal(
        symbol="XAU/USD",
        timeframe="1h",
        direction="BUY",
        setup_score=63.0,
        entry_price=2500.0,
        stop_loss=2480.0,
        take_profit_1=2560.0,
        risk_reward=3.0,
        fingerprint="xau_buy_63_1h_fp",
        reasons=["63/100 confluence"],
        status="ACTIVE",
        timestamp=now,
    )
    test_db_session.add(db_sig)
    test_db_session.commit()
    test_db_session.refresh(db_sig)

    sig_resp = SignalResponse.model_validate(db_sig)
    sig_resp.score_breakdown = ScoreBreakdown(
        structure_score=28.0,
        liquidity_score=20.0,
        indicators_score=0.0,
        price_action_score=15.0,
        total_score=63.0,
        is_qualified=True,
    )
    mock_scan = MarketScanResponse(
        timestamp=now,
        scanned_count=1,
        actionable_count=1,
        results=[
            MarketScanSymbolResult(
                symbol="XAU/USD",
                timeframe="1h",
                direction=SignalDirection.BUY,
                setup_score=63.0,
                is_actionable=True,
                signal=sig_resp,
                blackout_blocked=False,
                reasons=["63/100 confluence"],
            )
        ],
    )

    scanner = AutomatedMarketScanner(
        paper_service=PaperTradingService(),
        telegram_client=tg,
        market_provider=MockMarketDataProvider(base_price=3590.0, volatility=1.0),
        news_provider=MockNewsProvider(),
    )
    scanner.signal_generator.scan_all_symbols = MagicMock(return_value=mock_scan)

    res = await scanner.run_scan_cycle(
        db=test_db_session,
        symbols=["XAU/USD"],
        timeframes=["1h"],
        broadcast_to_telegram=True,
        auto_paper_trade=True,
    )

    assert res.signals_found_count == 1
    assert res.paper_trades_opened_count == 1
    assert res.signals_broadcast_count == 1
    assert test_db_session.query(PaperTrade).count() == 1
    assert len(tg.sent_messages) == 1
    assert tg.sent_messages[0]["chat_id"] == "555001"
    assert "BUY XAU/USD" in tg.sent_messages[0]["text"]


@pytest.mark.asyncio
async def test_broadcast_falls_back_to_telegram_chat_id_when_no_users(test_db_session, monkeypatch):
    """When User table has no subscribers, broadcast_to_subscribers uses TELEGRAM_CHAT_ID."""
    from app.services.telegram.broadcast import broadcast_to_subscribers

    monkeypatch.setattr(settings, "TELEGRAM_CHAT_ID", "-100999888777")
    tg = MockTelegramClient()
    results = await broadcast_to_subscribers(test_db_session, tg, text="fallback alert")
    assert len(results) == 1
    assert results[0].success is True
    assert tg.sent_messages[0]["chat_id"] == "-100999888777"


def test_persist_signal_does_not_supersede_other_timeframe(test_db_session):
    """Scanning 15m after 1h in the same cycle must not mark the 1h signal SUPERSEDED."""
    from app.services.signals import SignalGenerator

    gen = SignalGenerator()
    now = datetime.now(timezone.utc)
    sig_1h = SignalResponse(
        symbol="XAU/USD",
        timeframe="1h",
        direction=SignalDirection.BUY,
        setup_score=63.0,
        entry_price=3590.0,
        stop_loss=3570.0,
        take_profit_1=3650.0,
        risk_reward=3.0,
        fingerprint="fp_1h_keep_active",
        reasons=[],
        status=SignalStatus.ACTIVE,
        timestamp=now,
    )
    sig_15m = SignalResponse(
        symbol="XAU/USD",
        timeframe="15m",
        direction=SignalDirection.BUY,
        setup_score=65.0,
        entry_price=3591.0,
        stop_loss=3571.0,
        take_profit_1=3651.0,
        risk_reward=3.0,
        fingerprint="fp_15m_keep_active",
        reasons=[],
        status=SignalStatus.ACTIVE,
        timestamp=now,
    )
    row_1h = gen.persist_signal_if_qualified(test_db_session, sig_1h)
    row_15m = gen.persist_signal_if_qualified(test_db_session, sig_15m)
    test_db_session.refresh(row_1h)
    test_db_session.refresh(row_15m)
    assert row_1h.status == "ACTIVE"
    assert row_15m.status == "ACTIVE"


def test_get_telegram_client_uses_live_client_with_bot_token_only(monkeypatch):
    from app.services.telegram.client import TelegramClient, get_telegram_client

    monkeypatch.setattr(settings, "TELEGRAM_BOT_TOKEN", "123:test-token")
    monkeypatch.setattr(settings, "TELEGRAM_CHAT_ID", None)
    client = get_telegram_client()
    assert isinstance(client, TelegramClient)
