"""Multi-user Telegram fan-out with rate limiting and blocked-user cleanup."""

import asyncio
from typing import Any, Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.logging import logger
from app.models.user import User
from app.schemas.telegram import TelegramMessageResponse


def _is_blocked(error: Optional[str]) -> bool:
    message = (error or "").lower()
    return (
        "403" in message
        or "blocked" in message
        or "chat not found" in message
        or "user is deactivated" in message
    )


async def broadcast_to_subscribers(
    db: Session,
    client,
    *,
    text: str,
    parse_mode: str = "HTML",
    signal_id: Optional[Any] = None,
    reply_markup: Optional[Dict[str, Any]] = None,
) -> List[TelegramMessageResponse]:
    """Send one logical message to every registered Telegram user.

    With no registered subscribers we fall back to the legacy single configured
    chat so existing deployments and tests keep working unchanged.
    """
    telegram_ids: List[int] = []
    try:
        telegram_ids = [
            row[0]
            for row in db.execute(
                select(User.telegram_id).where(User.telegram_id.isnot(None))
            ).all()
        ]
    except Exception as db_exc:
        db.rollback()
        logger.warning("Failed to query Telegram subscribers from users table: %s", db_exc)

    targets: List[tuple[Optional[int], Optional[str]]] = [
        (tid, str(tid)) for tid in telegram_ids
    ]
    if not targets:
        raw_fallback = (settings.TELEGRAM_CHAT_ID or "").strip()
        fallback_chat = (
            raw_fallback
            if raw_fallback and raw_fallback != "your_telegram_chat_id_here"
            else None
        )
        if fallback_chat is None:
            logger.warning(
                "No registered Telegram subscribers in users table and TELEGRAM_CHAT_ID is unset."
            )
        targets = [(None, fallback_chat)]

    results: List[TelegramMessageResponse] = []
    for index, (raw_tid, chat_id) in enumerate(targets):
        if index:
            await asyncio.sleep(settings.TELEGRAM_BROADCAST_DELAY_SECONDS)
        try:
            result = await client.send_message(
                text=text,
                chat_id=chat_id,
                parse_mode=parse_mode,
                signal_id=signal_id,
                reply_markup=reply_markup,
            )
        except Exception as exc:
            logger.warning("Telegram broadcast to %s failed: %s", chat_id, exc)
            continue
        results.append(result)

        if not result.success and _is_blocked(result.error) and raw_tid is not None:
            logger.warning(
                "Telegram user %s blocked the bot or is unreachable; unsubscribing.", chat_id
            )
            try:
                blocked = db.scalars(
                    select(User).where(User.telegram_id == raw_tid)
                ).first()
                if blocked is not None:
                    blocked.telegram_id = None
                    db.commit()
            except Exception as db_exc:
                db.rollback()
                logger.warning("Failed to unsubscribe blocked Telegram user %s: %s", chat_id, db_exc)
    return results
