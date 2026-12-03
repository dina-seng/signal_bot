"""Isolated US100 5-Minute ORB Scanner, Signal Lifecycle, and Paper Execution Service.

Runs side-by-side with Gold SMC without touching any XAU/USD SMC logic,
while hooking into the shared ``signals``, ``paper_trades``, ``virtual_accounts``,
``candles``, and Telegram ``broadcast_to_subscribers`` pipelines.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time as dt_time, timedelta, timezone
from typing import Any, Dict, List, Optional, Sequence
from zoneinfo import ZoneInfo

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.logging import logger
from app.models.candle import Candle
from app.models.paper import PaperTrade
from app.models.signal import Signal
from app.schemas.paper_trading import AutoTradeSignalRequest, PaperTradeResponse
from app.schemas.signal import (
    RiskParameters,
    SignalDirection,
    SignalResponse,
    SignalStatus,
)
from app.services.market_data.base import BaseMarketDataProvider
from app.services.market_data.freshness import ensure_utc_datetime, filter_closed_candles
from app.services.market_data.ingestion import IngestionService
from app.services.paper_trading import PaperTradingService
from app.services.paper_trading.broker_spec import get_broker_spec
from app.services.signals.confluence_engine import ConfluenceEngine
from app.services.signals.risk_engine import RiskEngine
from app.services.strategies.orb_strategy import (
    ORBConfig,
    ORBStrategy,
    compute_prior_daily_atr,
    compute_prior_daily_atr_from_daily_bars,
)
from app.services.telegram.broadcast import broadcast_to_subscribers
from app.services.telegram.client import BaseTelegramClient, get_telegram_client
from app.services.telegram.message_formatter import TelegramMessageFormatter

NY_TZ = ZoneInfo("America/New_York")


@dataclass
class ORBCycleResult:
    """Summary of one 5-minute US100 ORB evaluation cycle."""

    timestamp: datetime
    ny_time: datetime
    in_rth: bool
    in_entry_window: bool
    data_synced: bool = False
    signal: Optional[SignalResponse] = None
    paper_trade: Optional[PaperTradeResponse] = None
    exit_events: int = 0
    reason: str = ""


def _session_schedule(d: date):
    try:
        from orb_us100.calendar import get_session_schedule

        return get_session_schedule(d)
    except ImportError:
        return None


def is_ny_rth(now_utc: Optional[datetime] = None, *, buffer_after_close_minutes: int = 5) -> bool:
    """True during NY Regular Trading Hours (09:30 - 16:00 ET, +5m buffer for EOD close)."""
    ref = ensure_utc_datetime(now_utc) or datetime.now(timezone.utc)
    ny_dt = ref.astimezone(NY_TZ)
    if ny_dt.weekday() >= 5:
        return False
    sched = _session_schedule(ny_dt.date())
    if sched is not None:
        if not sched.is_trading_day or sched.open_et is None or sched.close_et is None:
            return False
        open_dt = datetime.combine(ny_dt.date(), sched.open_et, tzinfo=NY_TZ)
        close_dt = datetime.combine(ny_dt.date(), sched.close_et, tzinfo=NY_TZ) + timedelta(
            minutes=buffer_after_close_minutes
        )
        return open_dt <= ny_dt <= close_dt

    open_dt = datetime.combine(ny_dt.date(), dt_time(9, 30), tzinfo=NY_TZ)
    close_dt = datetime.combine(ny_dt.date(), dt_time(16, 0), tzinfo=NY_TZ) + timedelta(
        minutes=buffer_after_close_minutes
    )
    return open_dt <= ny_dt <= close_dt


def is_orb_entry_window(now_utc: Optional[datetime] = None) -> bool:
    """Strict ORB entry time-gate: 09:35 AM <= NY time < 11:30 AM ET on trading days."""
    ref = ensure_utc_datetime(now_utc) or datetime.now(timezone.utc)
    ny_dt = ref.astimezone(NY_TZ)
    if ny_dt.weekday() >= 5:
        return False
    sched = _session_schedule(ny_dt.date())
    if sched is not None and not sched.is_trading_day:
        return False

    cur_t = ny_dt.time()
    return dt_time(9, 35) <= cur_t < dt_time(11, 30)


def _daily_bar_session_date(ts: datetime) -> date:
    """Resolve the US trading session date for a Daily candle timestamp.

    Capital.com ``DAY`` candles use midnight UTC (e.g. ``2026-12-02T00:00:00Z``),
    which falls at 19:00 ET on the previous calendar date if naively shifted to
    NY time. Alpaca daily bars use ``09:30 ET``. Handle both consistently.
    """
    ts_utc = ensure_utc_datetime(ts)
    if ts_utc is None:
        return datetime.now(timezone.utc).date()
    if ts_utc.hour == 0 and ts_utc.minute == 0 and ts_utc.second == 0:
        return ts_utc.date()
    return ts_utc.astimezone(NY_TZ).date()


def _previous_trading_day(d: date) -> date:
    """Return the most recent NY equity trading weekday strictly before ``d``."""
    cur = d - timedelta(days=1)
    for _ in range(10):
        if cur.weekday() < 5:
            sched = _session_schedule(cur)
            if sched is None or sched.is_trading_day:
                return cur
        cur -= timedelta(days=1)
    return cur


class ORBService:
    """Dedicated US100 5m ORB scanner, risk resolver, and paper execution coordinator."""

    SYMBOL = "US100"
    TIMEFRAME = "5m"
    STRATEGY_LABEL = "US100 ORB"

    def __init__(
        self,
        orb_strategy: Optional[ORBStrategy] = None,
        risk_engine: Optional[RiskEngine] = None,
        paper_service: Optional[PaperTradingService] = None,
        telegram_client: Optional[BaseTelegramClient] = None,
        market_provider: Optional[BaseMarketDataProvider] = None,
    ) -> None:
        self.orb_strategy = orb_strategy or ORBStrategy(
            ORBConfig(
                atr_period=int(getattr(settings, "ORB_ATR_PERIOD", 14)),
                atr_stop_fraction=float(getattr(settings, "ORB_ATR_STOP_FRACTION", 0.10)),
                eod_exit_et=(
                    int(getattr(settings, "ORB_EOD_EXIT_HOUR_ET", 15)),
                    int(getattr(settings, "ORB_EOD_EXIT_MINUTE_ET", 55)),
                ),
            )
        )
        self.risk_engine = risk_engine or RiskEngine()
        self.paper_service = paper_service or PaperTradingService()
        self.telegram_client = telegram_client or get_telegram_client()
        self._market_provider = market_provider
        self.formatter = TelegramMessageFormatter()

    def _get_provider(self) -> BaseMarketDataProvider:
        if self._market_provider is not None:
            return self._market_provider
        from app.services.market_data import get_orb_market_data_provider
        from app.services.market_data.cache import CachedMarketDataProvider

        self._market_provider = CachedMarketDataProvider(get_orb_market_data_provider())
        return self._market_provider

    async def sync_us100_data(
        self,
        db: Session,
        now_utc: Optional[datetime] = None,
    ) -> bool:
        """Fetch and cache 5m (and 1d for ATR) Capital.com candles for US100."""
        ref = ensure_utc_datetime(now_utc) or datetime.now(timezone.utc)
        ny_date = ref.astimezone(NY_TZ).date()

        provider = self._get_provider()
        ingest = IngestionService(provider=provider, db=db)

        await ingest.sync_symbol_timeframe(
            symbol=self.SYMBOL,
            timeframe="5m",
            limit=120,
        )

        # Ensure we have >= 15 prior completed Daily bars for 14-day Daily ATR
        daily_rows = list(
            db.scalars(
                select(Candle)
                .where(Candle.symbol == self.SYMBOL, Candle.timeframe == "1d")
                .order_by(desc(Candle.timestamp))
                .limit(25)
            ).all()
        )
        prior_days = [
            c
            for c in daily_rows
            if _daily_bar_session_date(c.timestamp) < ny_date
        ]
        needs_daily = len(prior_days) < (self.orb_strategy.config.atr_period + 1)
        if not needs_daily and prior_days:
            latest_prior_date = max(
                _daily_bar_session_date(c.timestamp) for c in prior_days
            )
            if latest_prior_date < _previous_trading_day(ny_date):
                needs_daily = True

        if needs_daily:
            await ingest.sync_symbol_timeframe(
                symbol=self.SYMBOL,
                timeframe="1d",
                limit=30,
                force_refresh=True,
            )

        return True

    def get_prior_daily_atr(
        self,
        db: Session,
        session_date: date,
        bars_5m: Optional[Sequence[Any]] = None,
    ) -> Optional[float]:
        """Compute 14-day Daily ATR strictly from prior completed days (zero lookahead)."""
        period = self.orb_strategy.config.atr_period
        daily_rows = list(
            db.scalars(
                select(Candle)
                .where(Candle.symbol == self.SYMBOL, Candle.timeframe == "1d")
                .order_by(Candle.timestamp.asc())
            ).all()
        )
        # Keep only completed daily bars strictly prior to today's NY session date,
        # deduplicated per trading date so both Capital.com midnight-UTC DAY bars and
        # RTH-stamped daily bars compute Wilder ATR(14) through yesterday with zero lookahead.
        prior_by_date: Dict[date, Candle] = {}
        for bar in daily_rows:
            bar_date = _daily_bar_session_date(bar.timestamp)
            if bar_date < session_date:
                prior_by_date[bar_date] = bar

        completed_daily = [prior_by_date[d] for d in sorted(prior_by_date)]
        if len(completed_daily) > period:
            from app.services.indicators.atr_calculator import ATRCalculator

            atr_series = ATRCalculator().calculate_atr_series(
                highs=[float(b.high) for b in completed_daily],
                lows=[float(b.low) for b in completed_daily],
                closes=[float(b.close) for b in completed_daily],
                period=period,
            )
            last_atr = atr_series[-1] if atr_series else None
            if last_atr is not None and last_atr > 0:
                return float(last_atr)

        if bars_5m:
            atr_map_5m = compute_prior_daily_atr(bars_5m, period=period)
            if session_date in atr_map_5m:
                return atr_map_5m[session_date]
        return None

    def has_traded_session(self, db: Session, session_date: date) -> bool:
        """True if US100 ORB already opened a paper trade today or still has one open."""
        open_exists = db.scalars(
            select(PaperTrade.id)
            .where(
                PaperTrade.symbol == self.SYMBOL,
                PaperTrade.status.in_(["OPEN", "PARTIALLY_CLOSED", "PENDING"]),
            )
            .limit(1)
        ).first()
        if open_exists is not None:
            return True

        recent_trades = list(
            db.scalars(
                select(PaperTrade)
                .where(PaperTrade.symbol == self.SYMBOL)
                .order_by(desc(PaperTrade.opened_at))
                .limit(20)
            ).all()
        )
        for t in recent_trades:
            opened_utc = ensure_utc_datetime(t.opened_at)
            if opened_utc is not None and opened_utc.astimezone(NY_TZ).date() == session_date:
                return True
        return False

    def _persist_orb_signal(self, db: Session, sig_resp: SignalResponse) -> Optional[Signal]:
        existing = db.scalars(
            select(Signal).where(Signal.fingerprint == sig_resp.fingerprint)
        ).first()
        if existing is not None:
            return existing

        try:
            db.query(Signal).filter(
                Signal.symbol == self.SYMBOL,
                Signal.status == "ACTIVE",
                Signal.strategy_name == self.STRATEGY_LABEL,
            ).update({"status": "SUPERSEDED"})
            db.commit()
        except Exception:
            db.rollback()

        row = Signal(
            symbol=sig_resp.symbol,
            timeframe=sig_resp.timeframe,
            direction=sig_resp.direction.value,
            setup_score=sig_resp.setup_score,
            entry_price=sig_resp.entry_price,
            stop_loss=sig_resp.stop_loss,
            take_profit_1=None,
            take_profit_2=None,
            risk_reward=None,
            fingerprint=sig_resp.fingerprint,
            reasons=sig_resp.reasons,
            status=SignalStatus.ACTIVE.value,
            trend_alignment=sig_resp.trend_alignment,
            htf_trend=sig_resp.htf_trend,
            strategy_name=self.STRATEGY_LABEL,
            is_broadcasted=False,
            timestamp=sig_resp.timestamp,
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return row

    def evaluate_signal(
        self,
        db: Session,
        now_utc: Optional[datetime] = None,
        persist_qualified: bool = True,
    ) -> Optional[SignalResponse]:
        """Evaluate latest closed US100 5m bar strictly inside 09:35-11:30 ET."""
        ref = ensure_utc_datetime(now_utc) or datetime.now(timezone.utc)
        if not is_orb_entry_window(ref):
            return None

        ny_dt = ref.astimezone(NY_TZ)
        session_date = ny_dt.date()
        if self.has_traded_session(db, session_date):
            return None

        raw_5m = list(
            db.scalars(
                select(Candle)
                .where(Candle.symbol == self.SYMBOL, Candle.timeframe == self.TIMEFRAME)
                .order_by(desc(Candle.timestamp))
                .limit(2500)
            ).all()
        )
        raw_5m.reverse()
        bars_5m = filter_closed_candles(raw_5m, timeframe=self.TIMEFRAME, as_of=ref)
        if not bars_5m:
            return None

        daily_atr = self.get_prior_daily_atr(db, session_date=session_date, bars_5m=bars_5m)
        if daily_atr is None or daily_atr <= 0:
            logger.info("[US100 ORB] Skipping evaluation: insufficient 14d Daily ATR warmup.")
            return None

        result = self.orb_strategy.evaluate_bar_window(
            symbol=self.SYMBOL,
            bars_5m=bars_5m,
            daily_atr=daily_atr,
        )
        if result.direction not in (SignalDirection.BUY, SignalDirection.SELL):
            return None

        context = self.paper_service.get_execution_context(db)
        balance = float(context["balance"]) if context else 10000.0
        orb_risk_pct = float(getattr(settings, "ORB_RISK_PERCENT", 1.0))

        entry_price = float(result.entry_price or bars_5m[-1].close)
        levels = self.risk_engine.resolve_orb_levels(
            symbol=self.SYMBOL,
            direction=result.direction,
            entry_price=entry_price,
            daily_atr=daily_atr,
            atr_stop_fraction=self.orb_strategy.config.atr_stop_fraction,
            balance=balance,
            risk_percent=orb_risk_pct,
        )

        spec = get_broker_spec(symbol=self.SYMBOL)
        pip_size = RiskEngine.get_pip_size(self.SYMBOL)
        risk_params = RiskParameters(
            entry_price=levels.entry_price,
            stop_loss=levels.stop_loss,
            take_profit_1=None,
            take_profit_2=None,
            risk_pips=round(levels.sl_distance / pip_size, 1) if pip_size > 0 else 0.0,
            reward_pips_tp1=0.0,
            reward_pips_tp2=0.0,
            risk_reward_tp1=0.0,
            risk_reward_tp2=0.0,
            account_balance=balance,
            risk_percent=levels.risk_percent,
            risk_amount_usd=levels.risk_amount_usd,
            suggested_lot_size=levels.lot_size,
            raw_lot_size=levels.raw_lot_size,
            is_executable=True,
            min_lot_risk_usd=levels.min_lot_risk_usd,
            volume_step=float(spec.lot_step),
        )

        latest_ts = ensure_utc_datetime(bars_5m[-1].timestamp) or ref
        fingerprint = ConfluenceEngine.generate_fingerprint(
            symbol=self.SYMBOL,
            timeframe=self.TIMEFRAME,
            direction=result.direction,
            entry_price=levels.entry_price,
            stop_loss=levels.stop_loss,
            timestamp=latest_ts,
            strategy_name=self.STRATEGY_LABEL,
        )

        sig_resp = SignalResponse(
            symbol=self.SYMBOL,
            timeframe=self.TIMEFRAME,
            direction=result.direction,
            setup_score=result.score,
            entry_price=levels.entry_price,
            stop_loss=levels.stop_loss,
            take_profit_1=None,
            take_profit_2=None,
            risk_reward=None,
            fingerprint=fingerprint,
            reasons=list(result.reasons),
            status=SignalStatus.ACTIVE,
            trend_alignment="5M ORB BREAKOUT",
            htf_trend="NY RTH",
            strategy_name=self.STRATEGY_LABEL,
            timestamp=latest_ts,
            score_breakdown=result.score_breakdown,
            risk_parameters=risk_params,
        )

        if persist_qualified:
            db_sig = self._persist_orb_signal(db, sig_resp)
            if db_sig is not None:
                sig_resp.id = db_sig.id
                sig_resp.created_at = db_sig.created_at

        return sig_resp

    async def run_cycle(
        self,
        db: Session,
        *,
        now_utc: Optional[datetime] = None,
        sync_data: bool = True,
        broadcast_to_telegram: bool = True,
        auto_paper_trade: bool = True,
    ) -> ORBCycleResult:
        """Execute one 5-minute US100 ORB cycle (data sync + entry gate + EOD exit)."""
        ref = ensure_utc_datetime(now_utc) or datetime.now(timezone.utc)
        ny_dt = ref.astimezone(NY_TZ)
        in_rth = is_ny_rth(ref)
        in_entry = is_orb_entry_window(ref)

        if not getattr(settings, "ORB_ENABLED", True):
            return ORBCycleResult(
                timestamp=ref,
                ny_time=ny_dt,
                in_rth=in_rth,
                in_entry_window=in_entry,
                reason="ORB_DISABLED",
            )

        data_synced = False
        if sync_data and in_rth:
            try:
                data_synced = await self.sync_us100_data(db=db, now_utc=ref)
                db.commit()
            except Exception as exc:
                db.rollback()
                logger.warning(f"[US100 ORB] Market data sync failed: {exc}")

        sig_resp: Optional[SignalResponse] = None
        paper_trade: Optional[PaperTradeResponse] = None

        if in_entry:
            sig_resp = self.evaluate_signal(db=db, now_utc=ref, persist_qualified=True)
            if sig_resp is not None and sig_resp.id is not None:
                if (
                    auto_paper_trade
                    and settings.PAPER_TRADING
                    and settings.SCANNER_AUTO_TRADE_PAPER
                ):
                    try:
                        paper_trade = self.paper_service.trade_from_signal(
                            db=db,
                            request=AutoTradeSignalRequest(
                                signal_id=sig_resp.id,
                                symbol=self.SYMBOL,
                                timeframe=self.TIMEFRAME,
                                risk_percent=float(getattr(settings, "ORB_RISK_PERCENT", 1.0)),
                                opened_at=ref,
                            ),
                        )
                        logger.info(
                            f"[US100 ORB] PAPER TRADE #{paper_trade.id} OPENED: "
                            f"{paper_trade.direction} US100 @ {paper_trade.entry_price:.2f} "
                            f"| SL={paper_trade.stop_loss:.2f} | Lot={paper_trade.initial_position_size:.2f}"
                        )
                        if broadcast_to_telegram:
                            msg_text = self.formatter.format_auto_execution(
                                paper_trade, strategy_name=self.STRATEGY_LABEL
                            )
                            send_results = await broadcast_to_subscribers(
                                db,
                                self.telegram_client,
                                text=msg_text,
                                signal_id=sig_resp.id,
                            )
                            if any(r.success and not r.error for r in send_results):
                                db_sig = db.get(Signal, sig_resp.id)
                                if db_sig is not None:
                                    db_sig.is_broadcasted = True
                                    db.commit()
                    except Exception as exc:
                        db.rollback()
                        logger.error(f"[US100 ORB] Paper trade execution failed: {exc}", exc_info=True)
                        if broadcast_to_telegram:
                            try:
                                await broadcast_to_subscribers(
                                    db,
                                    self.telegram_client,
                                    text=self.formatter.format_trade_rejection(
                                        sig_resp, str(exc), getattr(exc, "hints", {})
                                    ),
                                    signal_id=sig_resp.id,
                                )
                            except Exception as rej_err:
                                logger.warning(f"[US100 ORB] Rejection alert failed: {rej_err}")
                elif broadcast_to_telegram:
                    db_sig = db.get(Signal, sig_resp.id)
                    if db_sig is not None and not db_sig.is_broadcasted:
                        try:
                            send_results = await broadcast_to_subscribers(
                                db,
                                self.telegram_client,
                                text=self.formatter.format_signal_alert(sig_resp),
                                signal_id=sig_resp.id,
                            )
                            if any(r.success and not r.error for r in send_results):
                                db_sig.is_broadcasted = True
                                db.commit()
                        except Exception as sig_err:
                            logger.warning(f"[US100 ORB] Signal alert failed: {sig_err}")

        # Sync any open US100 paper position (10% ATR stop loss & 15:55 ET EOD liquidation)
        exit_events_count = 0
        open_orb = db.scalars(
            select(PaperTrade)
            .where(
                PaperTrade.symbol == self.SYMBOL,
                PaperTrade.status.in_(["OPEN", "PARTIALLY_CLOSED"]),
            )
            .limit(1)
        ).first()
        if open_orb is not None:
            prices = None
            try:
                from app.api.v1.market import get_cached_quote

                quote = get_cached_quote(self.SYMBOL)
                if quote is not None and float(quote.price) > 0 and not quote.is_stale:
                    prices = {self.SYMBOL: float(quote.price)}
            except Exception:
                prices = None

            if prices is None:
                latest_c = db.scalars(
                    select(Candle)
                    .where(Candle.symbol == self.SYMBOL, Candle.timeframe == self.TIMEFRAME)
                    .order_by(desc(Candle.timestamp))
                    .limit(1)
                ).first()
                if latest_c is None:
                    latest_c = db.scalars(
                        select(Candle)
                        .where(Candle.symbol == self.SYMBOL)
                        .order_by(desc(Candle.timestamp))
                        .limit(1)
                    ).first()
                prices = {self.SYMBOL: float(latest_c.close)} if latest_c is not None else None

            sync_report = self.paper_service.sync_prices(
                db=db, symbol_prices=prices, now_utc=ref
            )
            for ev in sync_report.events:
                if any(k in ev for k in ("SL_HIT", "EOD_EXIT", "BREAK_EVEN", "MARGIN_STOP_OUT")):
                    exit_events_count += 1
                    if broadcast_to_telegram:
                        try:
                            import re
                            from app.services.telegram.scanner import AutomatedMarketScanner

                            match = re.search(r"Position #(\d+)", ev)
                            if match:
                                t = db.get(PaperTrade, int(match.group(1)))
                                if t is not None:
                                    exit_sender = AutomatedMarketScanner(
                                        telegram_client=self.telegram_client
                                    )
                                    await exit_sender._send_trade_exit_alert(t, ev, db=db)
                        except Exception as send_err:
                            logger.warning(f"[US100 ORB] Exit alert failed: {send_err}")

        return ORBCycleResult(
            timestamp=ref,
            ny_time=ny_dt,
            in_rth=in_rth,
            in_entry_window=in_entry,
            data_synced=data_synced,
            signal=sig_resp,
            paper_trade=paper_trade,
            exit_events=exit_events_count,
            reason="OK" if in_rth else "OUTSIDE_NY_RTH",
        )
