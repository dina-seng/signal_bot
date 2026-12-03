"""Lifecycle locks and output guards for consumed candle setups.

A setup is consumed when its paper trade opens: the signal becomes EXECUTED and
its identity is written to ``executed_signal_setups``. When the trade closes the
signal becomes CLOSED. This module only manages that lifecycle and filters what
the output layer may show; it never generates signals or touches scoring, veto
or risk logic.
"""

from datetime import datetime, timedelta, timezone
from typing import Optional, Sequence, Set, Tuple

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.logging import logger
from app.models.executed_setup import ExecutedSetup
from app.models.paper import PaperTrade
from app.models.signal import Signal
from app.schemas.signal import MarketScanResponse, SignalStatus
from app.services.market_data.freshness import ensure_utc_datetime

DEFAULT_STRATEGY_NAME = "SMC"
SMC_PRO_STRATEGY_NAME = "SMC_PRO"
US100_ORB_STRATEGY_NAME = "US100_ORB"

# Legacy labels used by the single-strategy engine. Folding them into "SMC"
# keeps pre-multi-strategy history live instead of orphaning it.
LEGACY_SMC_LABELS = {
    "SMC",
    "SMC CONFLUENCE",
    "STRATEGY A (SMC SNIPER)",
}

ORB_STRATEGY_LABELS = {
    "US100_ORB",
    "US100 ORB",
    "US100 5M ORB",
    "STRATEGY B (5M ORB PAPER)",
    "ORB",
}

# (symbol, timeframe, candle timestamp in whole UTC seconds, direction, strategy)
SetupKey = Tuple[str, str, int, str, str]


def normalize_strategy_name(value: object) -> str:
    """Canonical strategy namespace for lifecycle keys.

    Missing/empty values default to ``SMC`` so legacy signals and registry
    rows (which predate the column entirely) share one namespace. Unknown
    names are upper-cased, making the key stable across casing differences.
    """
    raw = getattr(value, "value", value)
    name = str(raw or "").strip().upper()
    if not name or name in LEGACY_SMC_LABELS:
        return DEFAULT_STRATEGY_NAME
    if name in ORB_STRATEGY_LABELS:
        return US100_ORB_STRATEGY_NAME
    return name

# Statuses that must never be emitted as a fresh active signal.
CONSUMED_STATUSES = {
    "EXECUTED",
    "CLOSED",
    "EXPIRED",
    "INVALIDATED",
    "SUPERSEDED",
    "TP1_HIT",
    "TP2_HIT",
    "SL_HIT",
}


def setup_key(
    symbol: object,
    timeframe: object,
    timestamp: object,
    direction: object,
    strategy_name: object = None,
) -> Optional[SetupKey]:
    candle_time = ensure_utc_datetime(timestamp)
    if candle_time is None:
        return None
    raw_direction = getattr(direction, "value", direction)
    return (
        str(symbol or "").strip().upper(),
        str(timeframe or "").strip().lower(),
        int(candle_time.timestamp()),
        str(raw_direction or "").strip().upper(),
        normalize_strategy_name(strategy_name),
    )


def setup_key_of(obj: object) -> Optional[SetupKey]:
    return setup_key(
        getattr(obj, "symbol", None),
        getattr(obj, "timeframe", None),
        getattr(obj, "timestamp", None),
        getattr(obj, "direction", None),
        getattr(obj, "strategy_name", None),
    )


def registry_key_of(row: ExecutedSetup) -> Optional[SetupKey]:
    return setup_key(
        row.symbol,
        row.timeframe,
        row.candle_timestamp,
        row.direction,
        getattr(row, "strategy_name", None),
    )


def find_executed_setup(db: Session, key: Optional[SetupKey]) -> Optional[ExecutedSetup]:
    if key is None:
        return None
    rows = db.scalars(
        select(ExecutedSetup).where(
            ExecutedSetup.symbol == key[0],
            ExecutedSetup.timeframe == key[1],
            ExecutedSetup.direction == key[3],
            ExecutedSetup.strategy_name == key[4],
        )
    ).all()
    for row in rows:
        if registry_key_of(row) == key:
            return row
    return None


def is_setup_executed(db: Session, obj: object) -> bool:
    """True when this exact candle setup already opened a paper trade."""
    return find_executed_setup(db, setup_key_of(obj)) is not None


def register_executed_setup(
    db: Session,
    signal: object,
    trade_id: Optional[int] = None,
    now: Optional[datetime] = None,
) -> Optional[ExecutedSetup]:
    """Persist a consumed setup. Flushes only; caller owns the commit."""
    key = setup_key_of(signal)
    if key is None:
        return None
    existing = find_executed_setup(db, key)
    if existing is not None:
        if trade_id is not None and existing.trade_id is None:
            existing.trade_id = trade_id
        return existing

    row = ExecutedSetup(
        symbol=key[0],
        timeframe=key[1],
        candle_timestamp=ensure_utc_datetime(getattr(signal, "timestamp", None)),
        direction=key[3],
        strategy_name=key[4],
        signal_id=getattr(signal, "id", None),
        trade_id=trade_id,
        status=SignalStatus.EXECUTED.value,
        executed_at=now or datetime.now(timezone.utc),
    )
    db.add(row)
    db.flush()
    return row


def mark_signal_executed(
    db: Session,
    signal: Signal,
    trade_id: Optional[int] = None,
    now: Optional[datetime] = None,
) -> Optional[ExecutedSetup]:
    """Lock the signal as EXECUTED and register its setup at fill time."""
    if signal is None:
        return None
    signal.status = SignalStatus.EXECUTED.value
    entry = register_executed_setup(db, signal, trade_id, now)
    logger.info(
        "SIGNAL_LIFECYCLE_EXECUTED signal=%s trade=%s setup=%s",
        signal.id,
        trade_id,
        setup_key_of(signal),
    )
    return entry


def mark_signal_closed(
    db: Session,
    signal: Signal,
    exit_reason: str,
    now: Optional[datetime] = None,
) -> None:
    """Move an executed signal to CLOSED and close its registry entry."""
    if signal is None:
        return
    stamp = now or datetime.now(timezone.utc)
    signal.status = SignalStatus.CLOSED.value
    row = find_executed_setup(db, setup_key_of(signal))
    if row is None and signal.id is not None:
        row = db.scalars(
            select(ExecutedSetup).where(ExecutedSetup.signal_id == signal.id)
        ).first()
    if row is not None and row.status != SignalStatus.CLOSED.value:
        row.status = SignalStatus.CLOSED.value
        row.closed_at = stamp
    logger.info("SIGNAL_LIFECYCLE_CLOSED signal=%s reason=%s", signal.id, exit_reason)


def skip_signal(db: Session, signal: Signal, reason: str) -> None:
    """Retire an unexecuted signal so it cannot linger as a pending fill.

    Used when auto-execution is blocked (single-slot cap, consumed candle,
    non-executable timeframe, etc.). There is only one dispatch mode: a signal
    that cannot be executed is not an active signal.
    """
    if signal is None or signal.status != SignalStatus.ACTIVE.value:
        return
    signal.status = SignalStatus.EXPIRED.value
    try:
        db.commit()
    except Exception:
        db.rollback()
    logger.info("SIGNAL_LIFECYCLE_SKIPPED signal=%s reason=%s", signal.id, reason)


def skip_signal_from_response(db: Session, sig: object, reason: str) -> None:
    """Resolve a scanner SignalResponse to its persisted row and skip it."""
    signal_id = getattr(sig, "id", None)
    signal = db.get(Signal, signal_id) if signal_id else None
    if signal is None and getattr(sig, "fingerprint", None):
        signal = db.scalars(
            select(Signal).where(Signal.fingerprint == sig.fingerprint).limit(1)
        ).first()
    skip_signal(db, signal, reason)


def has_recent_sl_hit(
    db: Session,
    symbol: str,
    now: Optional[datetime] = None,
    account_id: Optional[int] = None,
) -> bool:
    """True when this symbol had an SL_HIT inside the cooldown window.

    Scoped by ``account_id`` when supplied. Each strategy trades on its own
    account (SMC primary, SMC_PRO ``smc_pro_paper``), so an SMC stop-out must
    not block a fresh SMC_PRO setup on the same symbol. Omitting ``account_id``
    preserves the legacy desk-wide query.
    """
    minutes = int(getattr(settings, "POST_SL_COOLDOWN_MINUTES", 0))
    if minutes <= 0:
        return False
    reference = now or datetime.now(timezone.utc)
    cutoff = reference - timedelta(minutes=minutes)
    stmt = select(PaperTrade).where(
        PaperTrade.symbol == symbol,
        PaperTrade.exit_reason == "SL_HIT",
        PaperTrade.closed_at.is_not(None),
    )
    if account_id is not None:
        stmt = stmt.where(PaperTrade.account_id == account_id)
    trade = db.scalars(
        stmt.order_by(desc(PaperTrade.closed_at)).limit(1)
    ).first()
    if trade is None:
        return False
    closed_at = ensure_utc_datetime(trade.closed_at)
    return closed_at is not None and closed_at >= cutoff


def executed_setup_keys(db: Session) -> Set[SetupKey]:
    keys: Set[SetupKey] = set()
    for row in db.scalars(select(ExecutedSetup)).all():
        key = registry_key_of(row)
        if key is not None:
            keys.add(key)
    return keys


def consumed_signal_ids(db: Session) -> Set[int]:
    ids: Set[int] = set()
    for value in db.scalars(select(ExecutedSetup.signal_id)).all():
        if value is not None:
            ids.add(int(value))
    stmt = select(PaperTrade.signal_id).where(
        PaperTrade.status == "CLOSED",
        PaperTrade.signal_id.is_not(None),
    )
    for value in db.scalars(stmt).all():
        if value is not None:
            ids.add(int(value))
    return ids


def consumed_setup_keys(
    db: Session,
    signal_ids: Optional[Set[int]] = None,
) -> Set[SetupKey]:
    """All consumed setup keys, including legacy closed-trade links."""
    keys = executed_setup_keys(db)
    if signal_ids is None:
        signal_ids = consumed_signal_ids(db)
    if signal_ids:
        for row in db.scalars(select(Signal).where(Signal.id.in_(signal_ids))).all():
            key = setup_key_of(row)
            if key is not None:
                keys.add(key)
    return keys


def is_consumed_signal(
    obj: object,
    keys: Set[SetupKey],
    signal_ids: Optional[Set[int]] = None,
) -> bool:
    status = getattr(obj, "status", None)
    status_value = getattr(status, "value", status)
    if status_value in CONSUMED_STATUSES:
        return True
    obj_id = getattr(obj, "id", None)
    if signal_ids and obj_id is not None:
        try:
            if int(obj_id) in signal_ids:
                return True
        except (TypeError, ValueError):
            pass
    key = setup_key_of(obj)
    return key is not None and key in keys


def filter_consumed_signals(db: Session, signals: Sequence[object]) -> list:
    keys = consumed_setup_keys(db)
    ids = consumed_signal_ids(db)
    return [sig for sig in signals if not is_consumed_signal(sig, keys, ids)]


def is_consumed_scan_result(db: Session, result: object) -> bool:
    """True when a single scan result points at an already traded candle."""
    sig = getattr(result, "signal", None)
    if sig is None:
        return False
    keys = consumed_setup_keys(db)
    ids = consumed_signal_ids(db)
    return is_consumed_signal(sig, keys, ids)


def filter_consumed_scan_results(
    db: Session, response: MarketScanResponse
) -> MarketScanResponse:
    """Strip consumed setups from scanner output before it reaches a client."""
    if response is None:
        return response
    keys = consumed_setup_keys(db)
    ids = consumed_signal_ids(db)
    results = [
        result
        for result in response.results
        if result.signal is None
        or not is_consumed_signal(result.signal, keys, ids)
    ]
    return MarketScanResponse(
        timestamp=response.timestamp,
        scanned_count=response.scanned_count,
        actionable_count=sum(1 for result in results if result.is_actionable),
        results=results,
    )
