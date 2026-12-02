"""US100 ORB shadow alert formatter & dispatcher reusing the existing Telegram client."""

from __future__ import annotations

import asyncio
from typing import Optional

from app.schemas.telegram import TelegramMessageResponse
from app.services.telegram.client import BaseTelegramClient, get_telegram_client
from app.services.telegram.message_formatter import escape_html
from orb_us100.simulate import TradeRecord

SHADOW_FOOTER = "⚠️ SHADOW MODE - NO LIVE EXECUTION"


def format_orb_shadow_trade(trade: TradeRecord, epic: str = "US100") -> str:
    """Format a completed US100 ORB shadow trade mirroring the SMC HTML style."""
    is_long = trade.direction.upper() == "BUY"
    dir_badge = "🟢 <b>LONG (BUY)</b>" if is_long else "🔴 <b>SHORT (SELL)</b>"
    r_sign = "+" if trade.r_multiple >= 0 else ""
    target_str = f"{trade.target_price:.2f}" if trade.target_price is not None else "Time Exit"

    lines = [
        "🗽 <b>US100 ORB SHADOW ALERT</b> 🗽",
        "━━━━━━━━━━━━━━━━━━━━",
        f"📊 <b>Instrument:</b> <code>{escape_html(epic)}</code>",
        "⏱ <b>Strategy:</b> <code>5m Opening Range Breakout (N=5)</code>",
        f"📅 <b>Date:</b> <code>{escape_html(trade.session_date.isoformat())}</code>",
        f"🎯 <b>Direction:</b> {dir_badge}",
        "━━━━━━━━━━━━━━━━━━━━",
        f"📍 <b>Entry:</b> <code>{trade.entry_price:.2f}</code>",
        f"🛑 <b>Stop:</b> <code>{trade.stop_price:.2f}</code>",
        f"🎯 <b>Target:</b> <code>{escape_html(target_str)}</code>",
        f"🏁 <b>Exit ({escape_html(trade.exit_reason)}):</b> <code>{trade.exit_price:.2f}</code>",
        f"📈 <b>Net R:</b> <code>{r_sign}{trade.r_multiple:.2f} R</code>",
        "━━━━━━━━━━━━━━━━━━━━",
        f"<b>{SHADOW_FOOTER}</b>",
    ]
    return "\n".join(lines)


async def send_orb_shadow_trade_alert(
    trade: TradeRecord,
    epic: str = "US100",
    telegram_client: Optional[BaseTelegramClient] = None,
) -> TelegramMessageResponse:
    """Send a shadow trade alert via the existing Telegram client & auth."""
    client = telegram_client or get_telegram_client()
    text = format_orb_shadow_trade(trade, epic=epic)
    return await client.send_message(
        text=text,
        parse_mode="HTML",
        disable_web_page_preview=True,
    )


def send_orb_shadow_trade_alert_sync(
    trade: TradeRecord,
    epic: str = "US100",
    telegram_client: Optional[BaseTelegramClient] = None,
) -> TelegramMessageResponse:
    """Synchronous helper to dispatch a shadow trade alert from CLI runners."""
    return asyncio.run(
        send_orb_shadow_trade_alert(
            trade=trade,
            epic=epic,
            telegram_client=telegram_client,
        )
    )
