"""Paper Trading, Virtual Accounts, and Position Management API Endpoints."""

from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select, desc
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.config import settings
from app.core.security import require_admin
from app.api.deps import get_paper_trading_service
from app.models.candle import Candle
from app.models.paper import PaperTrade, VirtualAccount
from app.services.signals.risk_engine import RiskEngine
from app.schemas.paper_trading import (
    AccountDepositRequest,
    AccountResetRequest,
    AutoTradeSignalRequest,
    PaperOrderCreate,
    PaperPortfolioPerformance,
    PaperPositionCloseRequest,
    PaperPositionModifyRequest,
    PaperTradeResponse,
    PositionSyncReport,
    VirtualAccountCreate,
    VirtualAccountResponse,
)
from app.services.paper_trading import PaperTradingService

router = APIRouter(prefix="/paper", tags=["Paper Trading & Virtual Accounts"])

_OPEN_TRADE_STATUSES = {"OPEN", "PARTIALLY_CLOSED"}


class PaperSummaryResponse(BaseModel):
    """Account and open positions computed from one shared live price tick."""
    account: VirtualAccountResponse
    positions: List[PaperTradeResponse]
    tick_price: Optional[float]
    tick_source: str
    as_of: datetime


def _resolve_live_tick(db: Session, symbol: str = "XAU/USD") -> Tuple[Optional[float], str]:
    """Resolve one price tick: live quote cache first, last closed candle as fallback."""
    from app.api.v1.market import get_cached_quote

    quote = get_cached_quote(symbol)
    if quote and quote.price and quote.price > 0 and not quote.is_stale:
        return float(quote.price), "quote"

    last_candle = db.scalars(
        select(Candle)
        .where(Candle.symbol == symbol)
        .order_by(desc(Candle.timestamp))
        .limit(1)
    ).first()
    if last_candle is not None and float(last_candle.close) > 0:
        return float(last_candle.close), "candle"
    return None, "stored"


def _mark_trade_entities_to_tick(
    trades: List[PaperTrade], price: float, symbol: str = "XAU/USD"
) -> None:
    """Write the shared tick into the ORM entities that feed account equity."""
    from app.services.paper_trading.broker_spec import get_broker_spec

    pip_size = RiskEngine.get_pip_size(symbol)
    for t in trades:
        if t.symbol != symbol or t.status not in _OPEN_TRADE_STATUSES:
            continue
        t.current_price = price
        direction = getattr(t.direction, "value", t.direction)
        delta = price - t.entry_price if direction == "BUY" else t.entry_price - price
        pips = delta / pip_size if pip_size > 0 else delta
        profile = getattr(t, "broker_profile", None)
        try:
            spec = get_broker_spec(profile) if profile else get_broker_spec(symbol=symbol)
        except ValueError:
            spec = get_broker_spec(symbol=symbol)
        t.pnl_pips = round(pips, 1)
        t.unrealized_pnl = round(delta * float(spec.contract_size) * t.remaining_position_size, 2)


def _sync_paper_state_to_live_tick(
    db: Session, service: PaperTradingService, account_id: Optional[int] = None
) -> Tuple[VirtualAccount, List[PaperTrade], Optional[float], str]:
    """Mark all open trades with one tick, persist it, then recompute account equity.

    Both /paper/account and /paper/summary use this so equity and floating P&L can
    never disagree with the positions list by a price tick.
    """
    if account_id:
        account = service.account_manager.get_account(db, account_id)
    else:
        account = service.account_manager.get_or_create_default_account(db)

    trades = list(
        db.scalars(
            select(PaperTrade).where(
                PaperTrade.account_id == account.id,
                PaperTrade.status.in_(_OPEN_TRADE_STATUSES),
            )
        ).all()
    )
    tick_price, tick_source = _resolve_live_tick(db, "XAU/USD")
    changed = False
    if tick_price is not None:
        _mark_trade_entities_to_tick(trades, tick_price, symbol="XAU/USD")
        changed = True

    if any(t.symbol == "US100" for t in trades):
        orb_price, _ = _resolve_live_tick(db, "US100")
        if orb_price is not None:
            _mark_trade_entities_to_tick(trades, orb_price, symbol="US100")
            changed = True

    if changed:
        db.commit()
    return account, trades, tick_price, tick_source


def _normalize_symbol(symbol: str) -> str:
    """Normalize currency pair / index symbol string."""
    clean_symbol = symbol.replace("%2F", "/").strip()
    if clean_symbol.upper() == "US100":
        return "US100"
    if clean_symbol in settings.SUPPORTED_SYMBOLS:
        return clean_symbol
    for s in settings.SUPPORTED_SYMBOLS:
        if s.replace("/", "") == clean_symbol.replace("/", ""):
            return s
    return clean_symbol


@router.get("/account", response_model=VirtualAccountResponse)
def get_virtual_account(
    account_id: Optional[int] = Query(None, description="Optional account ID (defaults to primary account)"),
    db: Session = Depends(get_db),
    service: PaperTradingService = Depends(get_paper_trading_service),
):
    """Retrieve virtual trading account summary, balance, equity, and margin levels.

    Open positions are first re-marked with the shared live tick so equity and
    floating P&L match the positions endpoint exactly.
    """
    try:
        _sync_paper_state_to_live_tick(db, service, account_id)
        return service.get_account_summary(db=db, account_id=account_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.get("/summary", response_model=PaperSummaryResponse)
def get_paper_summary(
    account_id: Optional[int] = Query(None, description="Optional account ID (defaults to primary account)"),
    db: Session = Depends(get_db),
    service: PaperTradingService = Depends(get_paper_trading_service),
):
    """Atomic snapshot: account + open positions from ONE shared live price tick.

    The dashboard uses this so the header (equity / floating P&L) and the position
    ledger can never disagree due to fetch ordering or a price tick between calls.
    """
    try:
        account, trades, tick_price, tick_source = _sync_paper_state_to_live_tick(
            db, service, account_id
        )
        account_response = service.account_manager.get_account_response(db, account)
        positions = [PaperTradeResponse.model_validate(t) for t in trades]
        for pos in positions:
            pos.price_source = tick_source
        return PaperSummaryResponse(
            account=account_response,
            positions=positions,
            tick_price=tick_price,
            tick_source=tick_source,
            as_of=datetime.now(timezone.utc),
        )
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.post("/account/create", response_model=VirtualAccountResponse, dependencies=[Depends(require_admin)])
def create_virtual_account(
    request: VirtualAccountCreate,
    db: Session = Depends(get_db),
    service: PaperTradingService = Depends(get_paper_trading_service),
):
    """Create a new virtual trading account with custom balance and leverage."""
    return service.create_virtual_account(db=db, request=request)


@router.post("/account/deposit", response_model=VirtualAccountResponse, dependencies=[Depends(require_admin)])
def deposit_virtual_funds(
    request: AccountDepositRequest,
    account_id: Optional[int] = Query(None),
    db: Session = Depends(get_db),
    service: PaperTradingService = Depends(get_paper_trading_service),
):
    """Deposit or adjust funds in the virtual trading account."""
    try:
        return service.deposit_virtual_funds(db=db, request=request, account_id=account_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.post("/account/reset", response_model=VirtualAccountResponse, dependencies=[Depends(require_admin)])
def reset_virtual_account(
    request: AccountResetRequest,
    account_id: Optional[int] = Query(None),
    db: Session = Depends(get_db),
    service: PaperTradingService = Depends(get_paper_trading_service),
):
    """Reset virtual account to starting balance and liquidate all positions."""
    try:
        return service.reset_virtual_account(db=db, request=request, account_id=account_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.post("/orders", response_model=PaperTradeResponse, dependencies=[Depends(require_admin)])
def place_paper_order(
    order: PaperOrderCreate,
    db: Session = Depends(get_db),
    service: PaperTradingService = Depends(get_paper_trading_service),
):
    """Place a manual or algorithmic paper order (MARKET, LIMIT, STOP)."""
    order.symbol = _normalize_symbol(order.symbol)
    try:
        return service.place_order(db=db, order=order)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Order execution failed: {str(e)}")


@router.post("/orders/from-signal", response_model=PaperTradeResponse, status_code=201, dependencies=[Depends(require_admin)])
def trade_from_signal(
    request: AutoTradeSignalRequest,
    db: Session = Depends(get_db),
    service: PaperTradingService = Depends(get_paper_trading_service),
):
    """Auto-execute a paper trade from an active signal (201 Created).

    The SL is derived from the signal's own timeframe structure (15m entry =
    15m SL), TP is set dynamically at 1:3, and the lot size is the fixed value
    from the User Risk Profile. Wide structural stops are accepted.
    """
    request.symbol = _normalize_symbol(request.symbol)
    try:
        return service.trade_from_signal(db=db, request=request)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Signal trade execution failed: {str(e)}")


def _mark_positions_with_quote(db: Session, positions: List[PaperTradeResponse]) -> List[PaperTradeResponse]:
    """Mark open positions from the shared quote cache, falling back to the last
    closed candle only when the cached quote is unavailable or STALE."""
    if not positions:
        return positions

    from app.services.paper_trading.broker_spec import get_broker_spec

    open_statuses = {"OPEN", "PARTIALLY_CLOSED"}
    ticks: Dict[str, Tuple[Optional[float], str]] = {}

    for pos in positions:
        pos.price_source = pos.price_source or "stored"
        if pos.symbol not in ("XAU/USD", "US100") or pos.status not in open_statuses:
            continue

        if pos.symbol not in ticks:
            ticks[pos.symbol] = _resolve_live_tick(db, pos.symbol)
        price, tick_src = ticks[pos.symbol]
        if price is None:
            continue

        pos.price_source = tick_src
        pos.current_price = price
        pip_size = RiskEngine.get_pip_size(pos.symbol)
        profile = getattr(pos, "broker_profile", None)
        try:
            spec = get_broker_spec(profile) if profile else get_broker_spec(symbol=pos.symbol)
        except ValueError:
            spec = get_broker_spec(symbol=pos.symbol)
        if pip_size > 0:
            direction = getattr(pos.direction, "value", pos.direction)
            delta = price - pos.entry_price if direction == "BUY" else pos.entry_price - price
            pips = delta / pip_size
            pos.pnl_pips = round(pips, 1)
            pos.unrealized_pnl = round(delta * float(spec.contract_size) * pos.remaining_position_size, 2)
    return positions


@router.get("/positions", response_model=List[PaperTradeResponse])
def get_open_positions(
    symbol: Optional[str] = Query(None, description="Filter by symbol"),
    status: Optional[str] = Query(None, description="OPEN, PARTIALLY_CLOSED, or PENDING"),
    account_id: Optional[int] = Query(None),
    db: Session = Depends(get_db),
    service: PaperTradingService = Depends(get_paper_trading_service),
):
    """Query currently open and pending paper trading positions."""
    norm_sym = _normalize_symbol(symbol) if symbol else None
    positions = service.get_positions(db=db, account_id=account_id, symbol=norm_sym, status=status)
    return _mark_positions_with_quote(db, positions)


@router.get("/trades", response_model=List[PaperTradeResponse])
def get_trade_history(
    symbol: Optional[str] = Query(None, description="Filter by symbol"),
    limit: int = Query(50, ge=1, le=500),
    account_id: Optional[int] = Query(None),
    db: Session = Depends(get_db),
    service: PaperTradingService = Depends(get_paper_trading_service),
):
    """Query historical closed paper trades."""
    norm_sym = _normalize_symbol(symbol) if symbol else None
    return service.get_trade_history(db=db, account_id=account_id, symbol=norm_sym, limit=limit)


@router.get("/trades/{trade_id}", response_model=PaperTradeResponse)
def get_trade_by_id(
    trade_id: int,
    db: Session = Depends(get_db),
    service: PaperTradingService = Depends(get_paper_trading_service),
):
    """Retrieve specific paper trade by ID."""
    trade = service.get_trade_by_id(db=db, trade_id=trade_id)
    if not trade:
        raise HTTPException(status_code=404, detail=f"Paper trade #{trade_id} not found.")
    return trade


@router.put("/positions/{trade_id}/modify", response_model=PaperTradeResponse, dependencies=[Depends(require_admin)])
def modify_position_levels(
    trade_id: int,
    request: PaperPositionModifyRequest,
    db: Session = Depends(get_db),
    service: PaperTradingService = Depends(get_paper_trading_service),
):
    """Modify Stop Loss and Take Profit levels on an active position."""
    try:
        return service.modify_position_levels(db=db, trade_id=trade_id, request=request)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/positions/{trade_id}/close", response_model=PaperTradeResponse, dependencies=[Depends(require_admin)])
def close_position(
    trade_id: int,
    request: PaperPositionCloseRequest,
    db: Session = Depends(get_db),
    service: PaperTradingService = Depends(get_paper_trading_service),
):
    """Close an open paper position fully or partially at market price."""
    try:
        return service.close_position(db=db, trade_id=trade_id, request=request)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/monitor/sync", response_model=PositionSyncReport, dependencies=[Depends(require_admin)])
def sync_market_prices(
    prices: Optional[Dict[str, float]] = None,
    db: Session = Depends(get_db),
    service: PaperTradingService = Depends(get_paper_trading_service),
):
    """Trigger price synchronization and SL/TP auto-monitoring across active positions."""
    return service.sync_prices(db=db, symbol_prices=prices)


@router.get("/performance", response_model=PaperPortfolioPerformance)
def get_portfolio_performance(
    account_id: Optional[int] = Query(None),
    db: Session = Depends(get_db),
    service: PaperTradingService = Depends(get_paper_trading_service),
):
    """Retrieve virtual trading portfolio performance statistics and win rate."""
    try:
        return service.get_portfolio_performance(db=db, account_id=account_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.get("/orb/performance")
def get_orb_paper_performance(
    limit: int = Query(50, ge=1, le=200),
    account_id: Optional[int] = Query(None),
    db: Session = Depends(get_db),
    service: PaperTradingService = Depends(get_paper_trading_service),
):
    """Live US100 5m ORB performance stats & trades from ``paper_trades``."""
    from zoneinfo import ZoneInfo
    from app.services.market_data.freshness import ensure_utc_datetime

    ny_tz = ZoneInfo("America/New_York")
    acc = (
        service.account_manager.get_or_create_default_account(db)
        if not account_id
        else db.get(VirtualAccount, account_id)
    )
    stmt = select(PaperTrade).where(PaperTrade.symbol == "US100")
    if acc is not None:
        stmt = stmt.where(PaperTrade.account_id == acc.id)
    rows = list(db.scalars(stmt.order_by(desc(PaperTrade.opened_at)).limit(limit)).all())

    closed_rows = [r for r in rows if r.status == "CLOSED"]
    open_rows = [r for r in rows if r.status in _OPEN_TRADE_STATUSES]

    total_closed = len(closed_rows)
    wins = sum(1 for r in closed_rows if float(r.realized_pnl or 0.0) > 0.0001)
    total_r = round(sum(float(r.return_r or 0.0) for r in closed_rows), 2)
    total_realized = round(sum(float(r.realized_pnl or 0.0) for r in closed_rows), 2)
    gross_win = sum(float(r.realized_pnl or 0.0) for r in closed_rows if float(r.realized_pnl or 0.0) > 0.0001)
    gross_loss = abs(sum(float(r.realized_pnl or 0.0) for r in closed_rows if float(r.realized_pnl or 0.0) < -0.0001))
    if gross_loss > 0:
        pf = round(gross_win / gross_loss, 2)
    elif gross_win > 0:
        pf = 99.99
    else:
        pf = 0.0

    trades_payload = []
    for r in rows:
        opened_utc = ensure_utc_datetime(r.opened_at)
        closed_utc = ensure_utc_datetime(r.closed_at)
        session_date_str = (
            opened_utc.astimezone(ny_tz).date().isoformat()
            if opened_utc is not None
            else ""
        )
        trades_payload.append(
            {
                "id": str(r.id),
                "symbol": r.symbol,
                "strategy": "US100 5m ORB",
                "mode": "PAPER",
                "timeframe": "5m",
                "date": session_date_str,
                "side": str(getattr(r.direction, "value", r.direction) or "").upper(),
                "status": r.status,
                "size": float(r.remaining_position_size or r.initial_position_size or 0.0),
                "entry": float(r.entry_price),
                "exit": float(r.exit_price) if r.exit_price is not None else float(r.current_price),
                "current_price": float(r.current_price),
                "stop_loss": float(r.stop_loss),
                "realized_pnl": float(r.realized_pnl or 0.0),
                "unrealized_pnl": float(r.unrealized_pnl or 0.0),
                "R": float(r.return_r or 0.0),
                "exit_reason": r.exit_reason or ("OPEN" if r.status in _OPEN_TRADE_STATUSES else r.status),
                "entry_time": opened_utc.strftime("%Y-%m-%dT%H:%M:%SZ") if opened_utc else None,
                "exit_time": closed_utc.strftime("%Y-%m-%dT%H:%M:%SZ") if closed_utc else None,
            }
        )

    return {
        "symbol": "US100",
        "strategy": "US100 5m ORB",
        "mode": "PAPER",
        "timeframe": "5m",
        "stop_rule": "10% 14d Daily ATR",
        "exit_rule": "EOD 15:55 ET",
        "summary": {
            "total_trades": total_closed,
            "open_trades": len(open_rows),
            "win_rate": round((wins / total_closed) * 100.0, 1) if total_closed > 0 else 0.0,
            "total_R": total_r,
            "profit_factor": pf,
            "total_realized_pnl": total_realized,
        },
        "trades": trades_payload,
    }
