"""Interactive Telegram Bot Commands Processor."""

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple
import uuid
from sqlalchemy.orm import Session
from sqlalchemy import select, desc

from app.core.config import ACTIVE_SYMBOLS, settings
from app.core.logging import logger
from app.services.auth_service import AuthService
from app.models.candle import Candle
from app.models.news import NewsEvent
from app.models.paper import PaperTrade, VirtualAccount
from app.models.signal import Signal
from app.models.user import User
from app.schemas.news import NewsEventResponse
from app.schemas.signal import SignalDirection
from app.schemas.telegram import TelegramCommandRequest, TelegramCommandResponse
from app.services.backtesting import BacktestService
from app.services.market_data import (
    BaseMarketDataProvider,
    IngestionService,
    check_data_staleness,
    ensure_utc_datetime,
    filter_closed_candles,
    get_market_data_provider,
    get_timeframe_delta,
    log_latest_candle,
)
from app.services.market_data.symbols import format_price
from app.services.news import (
    BaseNewsProvider,
    NewsFilterEngine,
    NewsIngestionService,
    get_news_provider,
)
from app.services.paper_trading import PaperTradingService
from app.services.paper_trading.account_manager import VirtualAccountManager
from app.services.paper_trading.broker_spec import get_broker_spec
from app.services.signals import RiskEngine, SignalGenerator
from app.services.signals import lifecycle as signal_lifecycle
from app.services.signals.lifecycle import filter_consumed_scan_results
from app.services.telegram.client import BaseTelegramClient, get_telegram_client
from app.services.telegram.message_formatter import TelegramMessageFormatter


MASTER_FUND_FOOTER = (
    "ℹ️ <i>You are viewing the automated Master Signal Account. "
    "Trades are executed live by the QuantView engine.</i>"
)
MASTER_FUND_POSITIONS_FOOTER = (
    "ℹ️ <i>These are live positions managed by the QuantView algorithm.</i>"
)


class TelegramCommandHandler:
    """Handles incoming bot commands (/scan, /signal, /news, /account, /positions, /performance, /help, /sync)."""

    def __init__(
        self,
        signal_generator: Optional[SignalGenerator] = None,
        paper_service: Optional[PaperTradingService] = None,
        backtest_service: Optional[BacktestService] = None,
        news_filter: Optional[NewsFilterEngine] = None,
        telegram_client: Optional[BaseTelegramClient] = None,
        market_provider: Optional[BaseMarketDataProvider] = None,
        market_ingestion: Optional[IngestionService] = None,
        news_provider: Optional[BaseNewsProvider] = None,
        news_ingestion: Optional[NewsIngestionService] = None,
    ):
        self.signal_generator = signal_generator or SignalGenerator()
        self.paper_service = paper_service or PaperTradingService()
        self.backtest_service = backtest_service or BacktestService()
        self.news_filter = news_filter or NewsFilterEngine()
        self.telegram_client = telegram_client or get_telegram_client()
        self.market_provider = market_provider or get_market_data_provider(settings.MARKET_DATA_PROVIDER)
        self.market_ingestion = market_ingestion
        self.news_provider = news_provider or get_news_provider(settings.NEWS_PROVIDER)
        self.news_ingestion = news_ingestion
        self.formatter = TelegramMessageFormatter()

    def _interactive_symbols(self) -> List[str]:
        """Return symbols exposed to interactive Telegram commands (Gold SMC + US100 ORB)."""
        symbols = list(ACTIVE_SYMBOLS)
        if getattr(settings, "ORB_ENABLED", True) and "US100" not in symbols:
            symbols.append("US100")
        return symbols

    def _normalize_symbol(self, raw: str) -> str:
        """Normalize instrument symbol string across ACTIVE_SYMBOLS and US100 ORB."""
        s = raw.upper().replace("%2F", "/").strip()
        if s in ("US100", "NAS100", "NDX"):
            return "US100"
        for sym in ACTIVE_SYMBOLS:
            if sym.replace("/", "") == s.replace("/", ""):
                return sym
        return s

    def _get_strategy_accounts(self, db: Session) -> List[Tuple[str, VirtualAccount]]:
        """Return (label, VirtualAccount) pairs for active strategy accounts."""
        primary = self.paper_service.account_manager.get_or_create_default_account(db)
        accounts: List[Tuple[str, VirtualAccount]] = [("Master Fund (SMC / ORB)", primary)]
        smc_pro_acc = db.scalars(
            select(VirtualAccount)
            .where(VirtualAccount.name == VirtualAccountManager.SMC_PRO_ACCOUNT_NAME)
            .limit(1)
        ).first()
        if smc_pro_acc is not None and smc_pro_acc.id != primary.id:
            accounts.append(("SMC Pro v2.5 (smc_pro_paper)", smc_pro_acc))
        return accounts

    @staticmethod
    def _live_mark_position(p: Any) -> Tuple[float, float]:
        """Compute live-marked (current_price, unrealized_pnl) using cached quote when fresh."""
        curr = float(p.current_price)
        pnl = float(p.unrealized_pnl)
        try:
            from app.api.v1.market import get_cached_quote

            quote = get_cached_quote(p.symbol)
            if quote is not None and float(quote.price) > 0 and not quote.is_stale:
                curr = float(quote.price)
                direction = getattr(p.direction, "value", p.direction)
                delta = curr - float(p.entry_price) if str(direction).upper() == "BUY" else float(p.entry_price) - curr
                profile = getattr(p, "broker_profile", None)
                try:
                    spec = get_broker_spec(profile) if profile else get_broker_spec(symbol=p.symbol)
                except ValueError:
                    spec = get_broker_spec(symbol=p.symbol)
                pnl = round(delta * float(spec.contract_size) * float(p.remaining_position_size), 2)
        except Exception:
            pass
        return curr, pnl

    def _build_orb_scan_line(self, db: Session) -> Optional[str]:
        """Return a concise US100 5m ORB status line for /scan digest."""
        if not getattr(settings, "ORB_ENABLED", True):
            return None
        try:
            from app.services.signals.orb_service import (
                NY_TZ,
                ORBService,
                is_ny_rth,
                is_orb_entry_window,
            )

            now_utc = datetime.now(timezone.utc)
            ny_dt = now_utc.astimezone(NY_TZ)
            orb = ORBService(
                paper_service=self.paper_service,
                telegram_client=self.telegram_client,
            )
            traded_today = orb.has_traded_session(db, ny_dt.date())
            if traded_today:
                return "🇺🇸 <code>US100</code> [5m] ➔ <b>ACTIVE/TRADED</b> <code>[US100 ORB • NY Session Done]</code>"
            if is_orb_entry_window(now_utc):
                sig = orb.evaluate_signal(db, now_utc=now_utc, persist_qualified=True)
                if sig is not None:
                    icon = "🟢" if sig.direction == SignalDirection.BUY else "🔴"
                    return (
                        f"{icon} <code>US100</code> [5m] ➔ <b>{sig.direction.value}</b> "
                        f"(Score: <code>{sig.setup_score:.0f}/100</code>) <code>[US100 ORB]</code>"
                    )
                return "⚪ <code>US100</code> [5m] ➔ <b>WATCHING</b> <code>[US100 ORB • 09:35-11:30 ET Gate]</code>"
            gate_txt = "RTH Open (Entry Closed)" if is_ny_rth(now_utc) else "Outside NY RTH"
            return f"⚪ <code>US100</code> [5m] ➔ <b>WAIT</b> <code>[US100 ORB • {gate_txt}]</code>"
        except Exception as exc:
            logger.debug(f"Could not build US100 ORB digest line: {exc}")
            return None

    @staticmethod
    def _ensure_telegram_subscriber(db: Session, request: TelegramCommandRequest) -> None:
        """Persist or refresh a subscriber in ``users`` when they /start the bot."""
        telegram_id = request.user_id
        if telegram_id is None and request.chat_id and str(request.chat_id).lstrip("-").isdigit():
            telegram_id = int(request.chat_id)
        if telegram_id is None:
            return
        try:
            tid = int(telegram_id)
            user = db.scalars(select(User).where(User.telegram_id == tid)).first()
            if user is None:
                db.add(
                    User(
                        id=uuid.uuid4(),
                        telegram_id=tid,
                        username=request.user_name,
                        first_name=request.user_first_name,
                        is_admin=(settings.ADMIN_TELEGRAM_ID == tid),
                    )
                )
                db.commit()
                logger.info("Registered Telegram subscriber id=%s via /start", tid)
            else:
                changed = False
                if request.user_name and user.username != request.user_name:
                    user.username = request.user_name
                    changed = True
                if request.user_first_name and user.first_name != request.user_first_name:
                    user.first_name = request.user_first_name
                    changed = True
                if changed:
                    db.commit()
        except Exception as exc:
            db.rollback()
            logger.warning("Could not register Telegram subscriber on /start: %s", exc)

    @staticmethod
    def _build_login_reply(
        db: Session, request: TelegramCommandRequest
    ) -> Tuple[str, Optional[Dict[str, Any]]]:
        """Shared magic-link flow for /login and the /start login deep link."""
        telegram_id = request.user_id
        if telegram_id is None and request.chat_id and str(request.chat_id).lstrip("-").isdigit():
            telegram_id = int(request.chat_id)
        if telegram_id is None:
            return (
                "⚠️ Could not identify your Telegram account. Try again from a private chat.",
                None,
            )
        try:
            login_url, ttl = AuthService().create_login_link(
                db,
                telegram_id,
                username=request.user_name,
                first_name=request.user_first_name,
            )
            reply = (
                "🔐 <b>QuantView Login</b>\n"
                f"Use the button below within {ttl // 60} minutes to open your "
                "authenticated dashboard."
            )
            markup: Optional[Dict[str, Any]] = {
                "inline_keyboard": [[{
                    "text": "🔐 Click here to log in to QuantView",
                    "url": login_url,
                }]]
            }
            return reply, markup
        except Exception as exc:
            logger.error(f"Failed to create login link for {telegram_id}: {exc}")
            return "❌ Could not create a login link. Please try again.", None

    async def handle_command(self, db: Session, request: TelegramCommandRequest) -> TelegramCommandResponse:
        """Parse and execute a Telegram bot command."""
        raw_cmd = request.command.strip()
        parts = raw_cmd.split()
        cmd_name = parts[0].lower().split("@")[0] if parts else "/help"
        reply_markup: Optional[Dict[str, Any]] = None

        # -------------------------------------------------------------
        # 1. Help & Start Menu (/start login is the web deep-link payload)
        # -------------------------------------------------------------
        login_payload = (
            (request.start_parameter or "").strip().lower() == "login"
            or any(part.strip().lower() == "login" for part in parts[1:])
        )
        if cmd_name == "/start":
            self._ensure_telegram_subscriber(db, request)

        if cmd_name == "/start" and login_payload:
            reply, reply_markup = self._build_login_reply(db, request)
        elif cmd_name in ("/start", "/help"):
            reply = self.formatter.format_help_menu(active_symbols=self._interactive_symbols())

        # -------------------------------------------------------------
        # 2. Unified Multi-Timeframe Market Scanner (/scan)
        # -------------------------------------------------------------
        elif cmd_name == "/scan":
            scan_symbols = list(ACTIVE_SYMBOLS)
            primary_symbol = scan_symbols[0] if scan_symbols else "XAU/USD"

            now_utc = datetime.now(timezone.utc)
            latest_candle = db.scalars(
                select(Candle)
                .where(Candle.symbol == primary_symbol, Candle.timeframe == "15m")
                .order_by(desc(Candle.timestamp))
                .limit(1)
            ).first()
            if not latest_candle:
                latest_candle = db.scalars(
                    select(Candle)
                    .where(Candle.symbol == primary_symbol)
                    .order_by(desc(Candle.timestamp))
                    .limit(1)
                ).first()

            tf_delta_seconds = int(get_timeframe_delta("15m").total_seconds())
            now_ts = int(now_utc.timestamp())
            expected_open_ts = (now_ts // tf_delta_seconds) * tf_delta_seconds - tf_delta_seconds
            expected_open = datetime.fromtimestamp(expected_open_ts, tz=timezone.utc)

            is_stale = False
            if not latest_candle or not latest_candle.timestamp:
                is_stale = True
            else:
                candle_ts = ensure_utc_datetime(latest_candle.timestamp)
                if candle_ts < expected_open:
                    is_stale = True

            if is_stale:
                logger.info(
                    f"{primary_symbol} candles are STALE (latest: {latest_candle.timestamp if latest_candle else None} < expected_open: {expected_open}) on /scan. "
                    f"Auto-syncing fresh 15m, 30m, 1h candles..."
                )
                provider = self.market_provider or get_market_data_provider(settings.MARKET_DATA_PROVIDER)
                ingest_svc = self.market_ingestion or IngestionService(provider=provider, db=db)
                ingest_svc.db = db
                for tf in ["15m", "30m", "1h", "4h"]:
                    try:
                        await ingest_svc.sync_symbol_timeframe(
                            symbol=primary_symbol,
                            timeframe=tf,
                            limit=100,
                            force_refresh=True,
                        )
                    except Exception as e:
                        logger.error(f"Auto-refresh sync failed for {primary_symbol} [{tf}]: {e}")
                try:
                    db.commit()
                except Exception:
                    db.rollback()

            acc_balance = 10000.0
            try:
                acc_summary = self.paper_service.get_account_summary(db)
                if acc_summary and acc_summary.balance > 0:
                    acc_balance = acc_summary.balance
            except Exception:
                pass

            scan_res = self.signal_generator.scan_unified_all(
                db=db,
                symbols=scan_symbols,
                account_balance=acc_balance,
                risk_percent=settings.MAX_RISK_PERCENT,
                persist_qualified=True,
            )
            scan_res = filter_consumed_scan_results(db, scan_res)
            reply = self.formatter.format_market_scan_summary(scan_res)
            orb_line = self._build_orb_scan_line(db)
            if orb_line:
                marker = "━━━━━━━━━━━━━━━━━━━━\n💡"
                if marker in reply:
                    reply = reply.replace(marker, f"{orb_line}\n{marker}", 1)
                else:
                    reply = f"{reply}\n{orb_line}"

        # -------------------------------------------------------------
        # 3. Single Pair Unified Signal Evaluation (/signal <symbol>)
        # -------------------------------------------------------------
        elif cmd_name == "/signal":
            if len(parts) < 2:
                reply = (
                    "⚠️ <b>Usage:</b> <code>/signal &lt;symbol&gt;</code>\n"
                    "<i>Example:</i> <code>/signal XAU/USD</code> or <code>/signal US100</code>"
                )
            else:
                sym = self._normalize_symbol(parts[1])

                from app.services.market_data.mock_provider import MockMarketDataProvider
                orb_active = sym == "US100" and getattr(settings, "ORB_ENABLED", True)
                if (
                    sym not in ACTIVE_SYMBOLS
                    and not orb_active
                    and not isinstance(self.market_provider, MockMarketDataProvider)
                ):
                    sym_esc = self.formatter.escape_html(sym)
                    active_esc = ", ".join(f"<code>{s}</code>" for s in self._interactive_symbols())
                    reply = (
                        f"⚠️ <b>Asset Inactive</b>\n"
                        f"━━━━━━━━━━━━━━━━━━━━\n"
                        f"<code>{sym_esc}</code> is not active.\n"
                        f"Active instruments: {active_esc}."
                    )
                elif sym == "US100":
                    from app.services.signals.orb_service import (
                        NY_TZ,
                        ORBService,
                        is_ny_rth,
                        is_orb_entry_window,
                    )

                    orb_provider = (
                        self.market_provider
                        if isinstance(self.market_provider, MockMarketDataProvider)
                        else None
                    )
                    orb = ORBService(
                        paper_service=self.paper_service,
                        telegram_client=self.telegram_client,
                        market_provider=orb_provider,
                    )
                    now_utc = datetime.now(timezone.utc)
                    ny_dt = now_utc.astimezone(NY_TZ)
                    if is_ny_rth(now_utc):
                        try:
                            await orb.sync_us100_data(db=db, now_utc=now_utc)
                            db.commit()
                        except Exception as e:
                            db.rollback()
                            logger.warning(f"US100 ORB data refresh failed in /signal: {e}")

                    orb_sig = orb.evaluate_signal(db=db, now_utc=now_utc, persist_qualified=True)
                    if orb_sig is not None:
                        reply = self.formatter.format_signal_alert(orb_sig)
                    else:
                        in_rth = is_ny_rth(now_utc)
                        in_entry = is_orb_entry_window(now_utc)
                        traded_today = orb.has_traded_session(db, ny_dt.date())
                        daily_atr = orb.get_prior_daily_atr(db, session_date=ny_dt.date())
                        atr_str = f"{daily_atr:.1f} pts (SL: {daily_atr * 0.10:.1f} pts)" if daily_atr else "Warmup pending (<15d)"
                        gate_label = "OPEN (09:35-11:30 ET)" if in_entry else ("CLOSED (RTH Active)" if in_rth else "CLOSED (Outside NY RTH)")
                        session_state = "Already traded / open today" if traded_today else ("No breakout trigger yet" if in_entry else "Awaiting next NY RTH window")
                        reply = (
                            f"⚪ <b>[US100 ORB] SIGNAL STATUS: WAIT</b>\n"
                            f"━━━━━━━━━━━━━━━━━━━━\n"
                            f"📊 <b>Instrument:</b> <code>US100</code> [5m]\n"
                            f"🕒 <b>NY Time:</b> <code>{ny_dt.strftime('%Y-%m-%d %H:%M ET')}</code>\n"
                            f"🚪 <b>Entry Gate:</b> <code>{gate_label}</code>\n"
                            f"📏 <b>14d Daily ATR:</b> <code>{atr_str}</code>\n"
                            f"📌 <b>Session State:</b> <code>{session_state}</code>\n"
                            f"━━━━━━━━━━━━━━━━━━━━\n"
                            f"ℹ️ <i>US100 uses the 5m Opening Range Breakout strategy (10% Daily ATR SL • EOD 15:55 ET exit).</i>"
                        )
                else:
                    # 1. Provider <-> DB Synchronization: Refresh fresh candle data from provider
                    if self.market_provider:
                        ingest_svc = self.market_ingestion or IngestionService(
                            provider=self.market_provider, db=db
                        )
                        ingest_svc.db = db
                        for tf in ["1h", "4h", "30m", "15m"]:
                            try:
                                await ingest_svc.sync_symbol_timeframe(symbol=sym, timeframe=tf, limit=100)
                            except Exception as e:
                                logger.warning(f"Failed to refresh market data for {sym} [{tf}] via provider: {e}")

                    # 2. Evaluate Unified Multi-Timeframe Signal
                    acc_balance = 10000.0
                    try:
                        acc_summary = self.paper_service.get_account_summary(db)
                        if acc_summary and acc_summary.balance > 0:
                            acc_balance = acc_summary.balance
                    except Exception:
                        pass

                    scan_res = self.signal_generator.scan_unified(
                        db=db,
                        symbol=sym,
                        account_balance=acc_balance,
                        risk_percent=settings.MAX_RISK_PERCENT,
                        persist_qualified=True,
                    )

                    # A consumed setup is not an active alert, even if the
                    # evaluator just re-produced the same candle again.
                    if signal_lifecycle.is_consumed_scan_result(db, scan_res):
                        scan_res.is_actionable = False
                        scan_res.signal = None

                    if scan_res.is_actionable and scan_res.signal:
                        reply = self.formatter.format_signal_alert(scan_res.signal)
                    else:
                        sym_code = self.formatter.escape_html(sym)
                        htf_txt = self.formatter.escape_html(scan_res.htf_trend or "NEUTRAL")
                        score_txt = f"{scan_res.setup_score:.0f}/100"
                        align_txt = f" • Alignment: <code>{self.formatter.escape_html(scan_res.trend_alignment)}</code>" if scan_res.trend_alignment else ""
                        reasons_lines = "\n".join([f"  • {self.formatter.escape_html(r)}" for r in scan_res.reasons[:4]])
                        reply = (
                            f"⚪ <b>UNIFIED SIGNAL STATUS: WAIT</b>\n"
                            f"━━━━━━━━━━━━━━━━━━━━\n"
                            f"📊 <b>Pair:</b> <code>{sym_code}</code> [{scan_res.timeframe}]\n"
                            f"📈 <b>HTF Context:</b> <code>{htf_txt}</code>{align_txt}\n"
                            f"⭐ <b>Confluence Score:</b> <code>{score_txt}</code> (Min: <code>{settings.MIN_SETUP_SCORE:.0f}</code>)\n"
                            f"━━━━━━━━━━━━━━━━━━━━\n"
                            f"💡 <b>Current Market Analysis:</b>\n"
                            f"{reasons_lines}\n\n"
                            f"⚠️ <i>Awaiting confirmation before generating actionable entry.</i>"
                        )

        # -------------------------------------------------------------
        # 4. Economic News Calendar (/news)
        # -------------------------------------------------------------
        elif cmd_name == "/news":
            now = datetime.now(timezone.utc)
            news_ingest = self.news_ingestion or NewsIngestionService(
                provider=self.news_provider, db=db
            )
            news_ingest.db = db

            # DB-First Check: Only invoke external provider sync if database is empty or cache is stale (>2 hours)
            is_cache_fresh = news_ingest.is_calendar_cache_fresh(reference_time=now)
            live_failed = False

            if not is_cache_fresh and self.news_provider:
                try:
                    report = await news_ingest.sync_calendar(force_refresh=True)
                    if report.status in ("UNAVAILABLE", "ERROR") or (getattr(self.news_provider, "is_live_provider", False) and report.fetched_count == 0):
                        live_failed = True
                except Exception as e:
                    logger.warning(f"Error syncing economic news in /news command: {e}")
                    live_failed = True

            events = list(
                db.scalars(
                    select(NewsEvent)
                    .where(NewsEvent.scheduled_time >= (now - timedelta(minutes=15)))
                    .order_by(NewsEvent.scheduled_time.asc())
                    .limit(5)
                ).all()
            )
            event_resps = [NewsEventResponse.model_validate(e) for e in events]

            if not event_resps and (live_failed or (getattr(self.news_provider, "is_live_provider", False) and not is_cache_fresh)):
                reply = self.formatter.format_news_unavailable_alert()
            else:
                reply = self.formatter.format_economic_news_alert(event_resps)

        # -------------------------------------------------------------
        # 5. Virtual Paper Account (/account, /paper)
        # -------------------------------------------------------------
        elif cmd_name in ("/account", "/paper"):
            accounts = self._get_strategy_accounts(db)
            _, primary_acc = accounts[0]
            acc = self.paper_service.get_account_summary(db, account_id=primary_acc.id)
            perf = self.paper_service.get_portfolio_performance(db, account_id=primary_acc.id)
            reply = self.formatter.format_portfolio_summary(acc, perf)
            for label, extra_acc in accounts[1:]:
                extra_summary = self.paper_service.get_account_summary(db, account_id=extra_acc.id)
                extra_perf = self.paper_service.get_portfolio_performance(db, account_id=extra_acc.id)
                reply += (
                    f"\n\n🤖 <b>{self.formatter.escape_html(label)}</b>\n"
                    f"💵 Balance: <code>${extra_summary.balance:,.2f}</code> | "
                    f"Equity: <code>${extra_summary.equity:,.2f}</code>\n"
                    f"🏆 Win Rate: <code>{extra_perf.win_rate:.1f}%</code> "
                    f"({extra_perf.winning_trades}W/{extra_perf.losing_trades}L) | "
                    f"Open: <code>{extra_perf.open_trades}</code>"
                )

        # -------------------------------------------------------------
        # 6. Active Virtual Positions (/positions)
        # -------------------------------------------------------------
        elif cmd_name == "/positions":
            accounts = self._get_strategy_accounts(db)
            pos_entries: List[Tuple[str, Any]] = []
            for label, acc_obj in accounts:
                tag = "SMC PRO" if acc_obj.name == VirtualAccountManager.SMC_PRO_ACCOUNT_NAME else "SMC"
                for pos in self.paper_service.get_positions(db, account_id=acc_obj.id):
                    pos_tag = "US100 ORB" if str(pos.symbol).upper() == "US100" else tag
                    pos_entries.append((pos_tag, pos))

            if not pos_entries:
                reply = (
                    "💼 <b>No open or pending Master Fund positions currently.</b>\n"
                    f"{MASTER_FUND_POSITIONS_FOOTER}"
                )
            else:
                lines = [
                    f"📡 <b>MASTER FUND ACTIVE POSITIONS ({len(pos_entries)})</b> 📡",
                    "━━━━━━━━━━━━━━━━━━━━",
                ]
                for strat_tag, p in pos_entries:
                    dir_icon = "🟢 BUY" if p.direction == SignalDirection.BUY else "🔴 SELL"
                    curr_price, live_pnl = self._live_mark_position(p)
                    pnl_str = f"+${live_pnl:,.2f}" if live_pnl >= 0 else f"-${abs(live_pnl):,.2f}"
                    entry_f = format_price(p.entry_price, p.symbol)
                    curr_f = format_price(curr_price, p.symbol)
                    sl_f = format_price(p.stop_loss, p.symbol)
                    is_orb_pos = str(p.symbol).upper() == "US100" or getattr(p, "broker_profile", None) == "capital_com_us100"
                    unit_lbl = "Contracts" if is_orb_pos else "Lots"
                    tp_str = (
                        "EOD 15:55 ET"
                        if is_orb_pos or not p.take_profit_1 or float(p.take_profit_1) <= 0
                        else format_price(p.take_profit_1, p.symbol)
                    )
                    lines.append(
                        f"• <b>[{self.formatter.escape_html(strat_tag)}] {self.formatter.escape_html(p.symbol)}</b> "
                        f"({dir_icon} <code>{p.remaining_position_size:.2f} {unit_lbl}</code>)\n"
                        f"  Entry: <code>{entry_f}</code> | Current: <code>{curr_f}</code> | PnL: <code>{pnl_str}</code>\n"
                        f"  SL: <code>{sl_f}</code> | TP: <code>{tp_str}</code>"
                    )
                lines.extend([
                    "━━━━━━━━━━━━━━━━━━━━",
                    MASTER_FUND_POSITIONS_FOOTER,
                ])
                reply = "\n".join(lines)

        # -------------------------------------------------------------
        # 7. Portfolio Performance Statistics (/performance)
        # -------------------------------------------------------------
        elif cmd_name == "/performance":
            accounts = self._get_strategy_accounts(db)
            _, primary_acc = accounts[0]
            perf = self.paper_service.get_portfolio_performance(db, account_id=primary_acc.id)
            reply = (
                f"🏛️ <b>QUANTVIEW MASTER FUND</b> 🏛️\n"
                f"━━━━━━━━━━━━━━━━━━━━\n"
                f"💵 <b>Current Balance:</b> <code>${perf.current_balance:,.2f}</code>\n"
                f"📈 <b>Total Return:</b> <code>{perf.total_return_pct:>+6.2f}%</code>\n"
                f"📊 <b>Total Trades:</b> <code>{perf.total_trades}</code> ({perf.winning_trades}W / {perf.losing_trades}L)\n"
                f"🎯 <b>Win Rate:</b> <code>{perf.win_rate:.1f}%</code>\n"
                f"💰 <b>Profit Factor:</b> <code>{perf.profit_factor:.2f}</code>\n"
                f"💵 <b>Average Win:</b> <code>${perf.average_win:,.2f}</code>\n"
                f"🛑 <b>Average Loss:</b> <code>${perf.average_loss:,.2f}</code>\n"
                f"━━━━━━━━━━━━━━━━━━━━\n"
                f"{MASTER_FUND_FOOTER}"
            )
            for label, extra_acc in accounts[1:]:
                extra_perf = self.paper_service.get_portfolio_performance(db, account_id=extra_acc.id)
                reply += (
                    f"\n\n🤖 <b>{self.formatter.escape_html(label)}</b>\n"
                    f"💵 Balance: <code>${extra_perf.current_balance:,.2f}</code> "
                    f"(<code>{extra_perf.total_return_pct:>+6.2f}%</code>)\n"
                    f"🎯 Win Rate: <code>{extra_perf.win_rate:.1f}%</code> "
                    f"({extra_perf.winning_trades}W / {extra_perf.losing_trades}L) | "
                    f"PF: <code>{extra_perf.profit_factor:.2f}</code>"
                )

        # -------------------------------------------------------------
        # 8. Quick Strategy Backtest (/backtest <symbol>)
        # -------------------------------------------------------------
        elif cmd_name == "/backtest":
            sym = self._normalize_symbol(parts[1]) if len(parts) > 1 else (ACTIVE_SYMBOLS[0] if ACTIVE_SYMBOLS else "XAU/USD")
            if sym == "US100":
                from app.schemas.candle import CandleCreate
                from app.services.strategies.orb_strategy.backtest import (
                    generate_orb_signals,
                    simulate_orb,
                    summarize_orb_trades,
                )

                raw_5m = list(
                    db.scalars(
                        select(Candle)
                        .where(Candle.symbol == "US100", Candle.timeframe == "5m")
                        .order_by(Candle.timestamp.asc())
                    ).all()
                )
                bars_5m = [
                    CandleCreate(
                        symbol="US100",
                        timeframe="5m",
                        timestamp=ensure_utc_datetime(c.timestamp) or datetime.now(timezone.utc),
                        open=float(c.open),
                        high=float(c.high),
                        low=float(c.low),
                        close=float(c.close),
                        volume=float(c.volume or 0.0),
                        source=str(getattr(c, "source", "capital_com") or "capital_com"),
                    )
                    for c in raw_5m
                ]
                if len(bars_5m) < 30:
                    reply = "❌ Insufficient <code>5m</code> candle data in database to backtest <code>US100</code>."
                else:
                    raw_1d = list(
                        db.scalars(
                            select(Candle)
                            .where(Candle.symbol == "US100", Candle.timeframe == "1d")
                            .order_by(Candle.timestamp.asc())
                        ).all()
                    )
                    daily_bars = [
                        CandleCreate(
                            symbol="US100",
                            timeframe="1d",
                            timestamp=ensure_utc_datetime(c.timestamp) or datetime.now(timezone.utc),
                            open=float(c.open),
                            high=float(c.high),
                            low=float(c.low),
                            close=float(c.close),
                            volume=float(c.volume or 0.0),
                            source=str(getattr(c, "source", "capital_com") or "capital_com"),
                        )
                        for c in raw_1d
                    ] or None
                    orb_sigs, _ = generate_orb_signals(
                        symbol="US100", bars_5m=bars_5m, daily_bars=daily_bars
                    )
                    sim = simulate_orb(symbol="US100", bars_5m=bars_5m, signals=orb_sigs)
                    summary = summarize_orb_trades(
                        sim.trades, bars_5m, initial_equity=2000.0, signal_count=len(orb_sigs)
                    )
                    wins = sum(1 for t in sim.trades if t.r_multiple > 0)
                    losses = sum(1 for t in sim.trades if t.r_multiple <= 0)
                    reply = (
                        f"📈 <b>[US100 ORB] BACKTEST: US100 [5m]</b> 📈\n"
                        f"━━━━━━━━━━━━━━━━━━━━\n"
                        f"📊 <b>Total Trades:</b> <code>{summary['n']}</code> ({wins}W / {losses}L)\n"
                        f"🎯 <b>Win Rate:</b> <code>{summary['win_rate']:.1f}%</code>\n"
                        f"💰 <b>Profit Factor:</b> <code>{summary['profit_factor']:.2f}</code>\n"
                        f"💵 <b>Net PnL:</b> <code>${summary['net_pnl_usd']:>+,.2f}</code> (<code>{summary['total_r']:+.2f} R</code>)\n"
                        f"📉 <b>Max Drawdown:</b> <code>{summary['max_dd_pct']:.2f}%</code>\n"
                        f"⭐ <b>Sharpe (Ann.):</b> <code>{summary['sharpe_annualized']:.2f}</code>\n"
                        f"━━━━━━━━━━━━━━━━━━━━"
                    )
            else:
                candles = list(
                    db.scalars(
                        select(Candle)
                        .where(Candle.symbol == sym, Candle.timeframe == "1h")
                        .order_by(Candle.timestamp.asc())
                    ).all()
                )
                if len(candles) < 30:
                    reply = f"❌ Insufficient candle data in database to backtest <code>{self.formatter.escape_html(sym)}</code>."
                else:
                    bt_res = self.backtest_service.engine.run_simulation(
                        candles=candles,
                        symbol=sym,
                        timeframe="1h",
                    )
                    m = bt_res.metrics
                    sym_escaped = self.formatter.escape_html(sym)
                    reply = (
                        f"📈 <b>HISTORICAL STRATEGY BACKTEST: {sym_escaped} [1h]</b> 📈\n"
                        f"━━━━━━━━━━━━━━━━━━━━\n"
                        f"📊 <b>Total Trades:</b> <code>{m.total_trades}</code> ({m.winning_trades}W / {m.losing_trades}L)\n"
                        f"🎯 <b>Win Rate:</b> <code>{m.win_rate:.1f}%</code>\n"
                        f"💰 <b>Profit Factor:</b> <code>{m.profit_factor:.2f}</code>\n"
                        f"💵 <b>Net PnL:</b> <code>${m.total_pnl:>+,.2f}</code> (<code>{m.total_pnl_percent:>+6.2f}%</code>)\n"
                        f"📉 <b>Max Drawdown:</b> <code>{m.max_drawdown_pct:.2f}%</code> (<code>${m.max_drawdown_usd:,.2f}</code>)\n"
                        f"⭐ <b>Sharpe Ratio:</b> <code>{m.sharpe_ratio:.2f}</code> | <b>Calmar:</b> <code>{m.calmar_ratio:.2f}</code>\n"
                        f"━━━━━━━━━━━━━━━━━━━━"
                    )

        # -------------------------------------------------------------
        # 9. Force Fresh Data Sync (/sync)
        # -------------------------------------------------------------
        elif cmd_name == "/sync":
            reply = "🔄 <b>FORCING FRESH DATA SYNC...</b>\n━━━━━━━━━━━━━━━━━━━━\n"
            
            provider = self.market_provider or get_market_data_provider(settings.MARKET_DATA_PROVIDER)
            ingest_svc = self.market_ingestion or IngestionService(provider=provider, db=db)
            ingest_svc.db = db

            synced_count = 0
            target_timeframes = ["15m", "30m", "1h"] 
            sync_symbols = list(ACTIVE_SYMBOLS)

            for sym in sync_symbols:
                for tf in target_timeframes:
                    try:
                        await ingest_svc.sync_symbol_timeframe(
                            symbol=sym, timeframe=tf, limit=100, force_refresh=True
                        )
                        synced_count += 1
                    except Exception as e:
                        logger.error(f"Manual sync failed for {sym} [{tf}]: {e}")

            orb_synced = False
            if getattr(settings, "ORB_ENABLED", True):
                try:
                    from app.services.signals.orb_service import ORBService

                    orb = ORBService(
                        paper_service=self.paper_service,
                        telegram_client=self.telegram_client,
                    )
                    await orb.sync_us100_data(db=db)
                    orb_synced = True
                    synced_count += 1
                except Exception as e:
                    logger.warning(f"Manual US100 ORB sync skipped/failed: {e}")

            try:
                db.commit()
            except Exception:
                db.rollback()

            pairs_count = len(sync_symbols) + (1 if orb_synced else 0)
            tf_summary = ", ".join(target_timeframes) + (" + US100 [5m, 1d]" if orb_synced else "")
            reply += f"✅ <b>Sync Complete!</b>\n"
            reply += f"📊 <b>Pairs Synced:</b> {pairs_count}\n"
            reply += f"⏱ <b>Timeframes:</b> {tf_summary}\n"
            reply += f"🔄 <b>Total API Fetches:</b> {synced_count}\n"
            reply += "━━━━━━━━━━━━━━━━━━━━\n"
            reply += "<i>Database updated. Staleness blocks cleared. Ready to scan!</i>"

        # -------------------------------------------------------------
        # 10. Magic-link dashboard login
        # -------------------------------------------------------------
        elif cmd_name == "/login":
            reply, reply_markup = self._build_login_reply(db, request)

        # -------------------------------------------------------------
        # 11. Fallback for Unknown Commands (MUST BE LAST)
        # -------------------------------------------------------------
        else:
            raw_escaped = self.formatter.escape_html(raw_cmd)
            reply = f"❓ Unknown command <code>{raw_escaped}</code>. Type <code>/help</code> for available options."

        if request.chat_id:
            await self.telegram_client.send_message(
                text=reply,
                chat_id=request.chat_id,
                parse_mode="HTML",
                reply_markup=reply_markup,
            )

        return TelegramCommandResponse(
            command=raw_cmd,
            reply_text=reply,
            handled_successfully=True,
            chat_id=request.chat_id,
        )