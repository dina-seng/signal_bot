"""Regression tests for Telegram improvements covering US100 ORB, SMC_PRO, and broadcast integrity."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from app.models.candle import Candle
from app.models.paper import PaperTrade
from app.models.signal import Signal
from app.models.user import User
from app.schemas.paper_trading import PaperTradeResponse, VirtualAccountCreate
from app.schemas.signal import ScoreBreakdown, SignalDirection, SignalResponse, SignalStatus
from app.schemas.telegram import TelegramCommandRequest, TelegramMessageResponse
from app.services.paper_trading import PaperTradingService
from app.services.paper_trading.exit_monitor import _EXIT_EVENT_KEYS
from app.services.telegram.broadcast import broadcast_to_subscribers
from app.services.telegram.client import MockTelegramClient
from app.services.telegram.command_handler import TelegramCommandHandler
from app.services.telegram.message_formatter import TelegramMessageFormatter, format_signal
from app.services.telegram.scanner import AutomatedMarketScanner

NY_TZ = ZoneInfo("America/New_York")


def test_format_signal_html_path_advisory_and_engine_breakdowns():
    ts = datetime(2026, 12, 3, 14, 40, tzinfo=timezone.utc)
    orb_sig = SimpleNamespace(
        id=42,
        symbol="US100",
        timeframe="5m",
        direction=SignalDirection.BUY,
        setup_score=100.0,
        entry_price=21050.0,
        stop_loss=21020.0,
        take_profit_1=None,
        take_profit_2=None,
        fingerprint="orb_fp_1",
        strategy_name="US100 ORB",
        reasons=["5m ORB Bullish Breakout"],
        warnings=["Watch NY open volatility"],
        score_breakdown=ScoreBreakdown(
            structure_score=0.0,
            liquidity_score=0.0,
            indicators_score=0.0,
            price_action_score=0.0,
            total_score=100.0,
            is_qualified=True,
        ),
        timestamp=ts,
        metadata={
            "entry_zone": [21045.0, 21055.0],
            "entry_mode": "Breakout <Stop>",
            "ideal_entry": 21050.0,
        },
    )
    rendered = format_signal(orb_sig)
    assert "<b>Path Advisory:</b>" in rendered
    assert "*Path Advisory:*" not in rendered
    assert "ORB Engine Breakdown" in rendered
    assert "EOD 15:55 ET" in rendered
    assert "Breakout &lt;Stop&gt;" in rendered
    assert "21045.00 - 21055.00" in rendered


def test_format_auto_execution_and_margin_stop_out():
    now = datetime(2026, 12, 3, 14, 0, tzinfo=timezone.utc)
    xau_trade = PaperTradeResponse(
        id=1,
        account_id=2,
        symbol="XAU/USD",
        direction=SignalDirection.BUY,
        order_type="MARKET",
        status="OPEN",
        entry_price=2650.0,
        current_price=2650.0,
        stop_loss=2630.0,
        take_profit_1=2710.0,
        initial_position_size=0.01,
        remaining_position_size=0.01,
        margin_used=26.5,
        tp1_hit=False,
        realized_pnl=0.0,
        unrealized_pnl=0.0,
        pnl_pips=0.0,
        return_r=0.0,
        opened_at=now,
        created_at=now,
    )
    smc_pro_msg = TelegramMessageFormatter.format_auto_execution(
        xau_trade, strategy_name="SMC_PRO"
    )
    assert "[SMC_PRO]" in smc_pro_msg
    assert "1:3" in smc_pro_msg
    assert "<b>" in smc_pro_msg

    us100_trade = PaperTradeResponse(
        id=2,
        account_id=1,
        symbol="US100",
        direction=SignalDirection.BUY,
        order_type="MARKET",
        status="OPEN",
        entry_price=21050.0,
        current_price=21050.0,
        stop_loss=21020.0,
        take_profit_1=0.0,
        initial_position_size=3.33,
        remaining_position_size=3.33,
        margin_used=100.0,
        broker_profile="capital_com_us100",
        tp1_hit=False,
        realized_pnl=0.0,
        unrealized_pnl=0.0,
        pnl_pips=0.0,
        return_r=0.0,
        opened_at=now,
        created_at=now,
    )
    orb_msg = TelegramMessageFormatter.format_auto_execution(
        us100_trade, strategy_name="US100 ORB"
    )
    assert "[US100 ORB]" in orb_msg
    assert "3.33 Contracts" in orb_msg
    assert "EOD 15:55 ET" in orb_msg

    margin_msg = TelegramMessageFormatter.format_sl_hit(
        symbol="XAU/USD",
        price=2610.0,
        loss_pnl=-40.0,
        is_be=False,
        closed_lots=0.01,
        return_r=-2.0,
        timestamp=now,
        strategy_name="SMC_PRO",
        exit_reason="MARGIN_STOP_OUT",
    )
    assert "MARGIN STOP-OUT TRIGGERED" in margin_msg
    assert "[SMC_PRO]" in margin_msg
    assert "MARGIN_STOP_OUT" in _EXIT_EVENT_KEYS


@pytest.mark.asyncio
async def test_broadcast_unsubscribes_blocked_bigint_user(test_db_session):
    user = User(telegram_id=9876543210, username="blocked_trader", is_admin=False)
    test_db_session.add(user)
    test_db_session.commit()

    class BlockingClient:
        async def send_message(self, **kwargs):
            return TelegramMessageResponse(
                success=False,
                message_id=0,
                chat_id=str(kwargs.get("chat_id")),
                text_sent=kwargs.get("text", ""),
                sent_at=datetime.now(timezone.utc),
                error="Telegram API error 403: Forbidden: bot was blocked by the user",
            )

    results = await broadcast_to_subscribers(
        test_db_session, BlockingClient(), text="test"
    )
    assert len(results) == 1
    test_db_session.refresh(user)
    assert user.telegram_id is None


@pytest.mark.asyncio
async def test_command_handler_supports_us100_and_smc_pro_accounts(test_db_session):
    paper = PaperTradingService()
    primary = paper.account_manager.get_or_create_default_account(test_db_session)
    smc_pro = paper.account_manager.create_account(
        test_db_session,
        VirtualAccountCreate(name="smc_pro_paper", initial_balance=10000.0),
    )
    now = datetime.now(timezone.utc)
    test_db_session.add_all(
        [
            PaperTrade(
                account_id=primary.id,
                symbol="US100",
                direction="BUY",
                order_type="MARKET",
                status="OPEN",
                entry_price=21000.0,
                current_price=21020.0,
                stop_loss=20970.0,
                take_profit_1=0.0,
                initial_position_size=2.0,
                remaining_position_size=2.0,
                unrealized_pnl=40.0,
                margin_used=100.0,
                broker_profile="capital_com_us100",
                opened_at=now,
            ),
            PaperTrade(
                account_id=smc_pro.id,
                symbol="XAU/USD",
                direction="BUY",
                order_type="MARKET",
                status="OPEN",
                entry_price=3000.0,
                current_price=3010.0,
                stop_loss=2980.0,
                take_profit_1=3060.0,
                initial_position_size=0.01,
                remaining_position_size=0.01,
                unrealized_pnl=10.0,
                margin_used=30.0,
                opened_at=now,
            ),
        ]
    )
    test_db_session.commit()

    handler = TelegramCommandHandler(telegram_client=MockTelegramClient())

    res_sig = await handler.handle_command(
        test_db_session, TelegramCommandRequest(command="/signal US100")
    )
    assert "Asset Inactive" not in res_sig.reply_text
    assert "[US100 ORB]" in res_sig.reply_text

    res_acc = await handler.handle_command(
        test_db_session, TelegramCommandRequest(command="/account")
    )
    assert "QUANTVIEW MASTER FUND" in res_acc.reply_text
    assert "SMC Pro v2.5 (smc_pro_paper)" in res_acc.reply_text

    res_perf = await handler.handle_command(
        test_db_session, TelegramCommandRequest(command="/performance")
    )
    assert "SMC Pro v2.5 (smc_pro_paper)" in res_perf.reply_text

    res_pos = await handler.handle_command(
        test_db_session, TelegramCommandRequest(command="/positions")
    )
    assert "[US100 ORB] US100" in res_pos.reply_text
    assert "2.00 Contracts" in res_pos.reply_text
    assert "EOD 15:55 ET" in res_pos.reply_text
    assert "[SMC PRO] XAU/USD" in res_pos.reply_text


@pytest.mark.asyncio
async def test_scanner_exit_alert_resolves_smc_pro_strategy(test_db_session):
    paper = PaperTradingService()
    smc_pro = paper.account_manager.create_account(
        test_db_session,
        VirtualAccountCreate(name="smc_pro_paper", initial_balance=10000.0),
    )
    now = datetime.now(timezone.utc)
    sig = Signal(
        symbol="XAU/USD",
        timeframe="15m",
        direction="BUY",
        setup_score=100.0,
        entry_price=3000.0,
        stop_loss=2980.0,
        take_profit_1=3060.0,
        fingerprint="smc_pro_exit_fp",
        reasons=[],
        status="EXECUTED",
        strategy_name="SMC_PRO",
        timestamp=now,
    )
    test_db_session.add(sig)
    test_db_session.commit()
    test_db_session.refresh(sig)

    trade = PaperTrade(
        account_id=smc_pro.id,
        signal_id=sig.id,
        symbol="XAU/USD",
        direction="BUY",
        order_type="MARKET",
        status="CLOSED",
        entry_price=3000.0,
        current_price=2970.0,
        exit_price=2970.0,
        stop_loss=2980.0,
        take_profit_1=3060.0,
        initial_position_size=0.01,
        remaining_position_size=0.0,
        realized_pnl=-30.0,
        return_r=-1.5,
        exit_reason="MARGIN_STOP_OUT",
        opened_at=now,
        closed_at=now,
    )
    test_db_session.add(trade)
    test_db_session.commit()
    test_db_session.refresh(trade)

    tg = MockTelegramClient()
    scanner = AutomatedMarketScanner(telegram_client=tg)
    sent = await scanner._send_trade_exit_alert(
        trade, f"Position #{trade.id} (XAU/USD) MARGIN_STOP_OUT", db=test_db_session
    )
    assert sent is True
    assert "MARGIN STOP-OUT TRIGGERED" in tg.sent_messages[-1]["text"]
    assert "[SMC_PRO]" in tg.sent_messages[-1]["text"]
