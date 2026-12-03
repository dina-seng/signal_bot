"""Targeted integration tests for live Paper Trading promotion of US100 5m ORB."""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta, timezone
from typing import List, Optional
from zoneinfo import ZoneInfo

import pytest

from app.core.config import settings
from app.models.candle import Candle
from app.models.paper import PaperTrade
from app.models.signal import Signal
from app.schemas.candle import CandleCreate
from app.schemas.market import QuoteResponse
from app.schemas.paper_trading import AutoTradeSignalRequest
from app.schemas.signal import SignalDirection
from app.services.market_data.base import BaseMarketDataProvider
from app.services.paper_trading import PaperTradingService
from app.services.signals.orb_service import (
    ORBService,
    is_ny_rth,
    is_orb_entry_window,
)
from app.services.signals.risk_engine import RiskEngine
from app.services.strategies.strategy_manager import StrategyManager
from app.services.telegram.client import MockTelegramClient

NY_TZ = ZoneInfo("America/New_York")


class FakeCapitalProvider(BaseMarketDataProvider):
    """Hermetic fake Capital.com provider serving US100 5m/1d bars & quote."""

    def __init__(self, bars_5m: List[CandleCreate], bars_1d: List[CandleCreate], quote_price: float = 21050.0):
        self._bars_5m = bars_5m
        self._bars_1d = bars_1d
        self._quote_price = quote_price
        self.fetch_calls: List[str] = []

    def is_symbol_supported(self, symbol: str) -> bool:
        return symbol.upper() == "US100"

    async def fetch_candles(
        self,
        symbol: str,
        timeframe: str,
        start_time: Optional[datetime] = None,
        end_time: Optional[datetime] = None,
        limit: int = 200,
    ) -> List[CandleCreate]:
        self.fetch_calls.append(f"{symbol}:{timeframe}")
        if timeframe == "1d":
            return list(self._bars_1d[-limit:])
        return list(self._bars_5m[-limit:])

    async def fetch_latest(self, symbol: str, timeframe: str, count: int = 50) -> List[CandleCreate]:
        return await self.fetch_candles(symbol, timeframe, limit=count)

    async def fetch_quote(self, symbol: str) -> Optional[QuoteResponse]:
        return QuoteResponse(
            symbol="US100",
            price=self._quote_price,
            bid=self._quote_price - 0.5,
            ask=self._quote_price + 0.5,
            timestamp=datetime.now(timezone.utc),
            source="capital_com",
            provider="capital_com",
            provider_symbol="US100",
        )


def _ny_dt(y: int, m: int, d: int, hh: int, mm: int) -> datetime:
    return datetime(y, m, d, hh, mm, tzinfo=NY_TZ).astimezone(timezone.utc)


def _seed_daily_bars(db, end_before: date, count: int = 16, daily_range: float = 300.0) -> List[CandleCreate]:
    out: List[CandleCreate] = []
    cur = end_before - timedelta(days=30)
    price = 20800.0
    while len(out) < count and cur < end_before:
        if cur.weekday() < 5:
            ts = datetime(cur.year, cur.month, cur.day, 9, 30, tzinfo=NY_TZ).astimezone(timezone.utc)
            c = CandleCreate(
                symbol="US100",
                timeframe="1d",
                timestamp=ts,
                open=price,
                high=price + daily_range,
                low=price,
                close=price + 50.0,
                volume=10000.0,
                source="capital_com",
            )
            out.append(c)
            db.add(
                Candle(
                    symbol="US100",
                    timeframe="1d",
                    timestamp=ts,
                    open=c.open,
                    high=c.high,
                    low=c.low,
                    close=c.close,
                    volume=c.volume,
                    source="capital_com",
                )
            )
        cur += timedelta(days=1)
    db.commit()
    return out


def test_strategy_manager_registers_orb_alongside_smc_and_isolates_symbols():
    mgr = StrategyManager()
    names = {s.name for s in mgr.strategies}
    assert "Strategy A (SMC Sniper)" in names
    assert "Strategy B (5m ORB Paper)" in names
    assert mgr.is_symbol_enabled("XAU/USD") is True
    assert mgr.is_symbol_enabled("US100") is True
    assert mgr.is_symbol_enabled("EUR/USD") is False


def test_orb_time_gates_and_ny_rth():
    # 2026-12-03 is a Thursday (regular trading day)
    assert is_ny_rth(_ny_dt(2026, 12, 3, 9, 30)) is True
    assert is_ny_rth(_ny_dt(2026, 12, 3, 15, 55)) is True
    assert is_ny_rth(_ny_dt(2026, 12, 3, 16, 10)) is False
    assert is_ny_rth(_ny_dt(2026, 12, 5, 10, 0)) is False  # Saturday

    assert is_orb_entry_window(_ny_dt(2026, 12, 3, 9, 34)) is False
    assert is_orb_entry_window(_ny_dt(2026, 12, 3, 9, 35)) is True
    assert is_orb_entry_window(_ny_dt(2026, 12, 3, 11, 29)) is True
    assert is_orb_entry_window(_ny_dt(2026, 12, 3, 11, 30)) is False


def test_risk_engine_orb_levels_10pct_atr_and_no_tp():
    engine = RiskEngine()
    levels = engine.resolve_orb_levels(
        symbol="US100",
        direction=SignalDirection.BUY,
        entry_price=21050.0,
        daily_atr=300.0,
        atr_stop_fraction=0.10,
        balance=10000.0,
        risk_percent=1.0,
    )
    assert levels.stop_loss == pytest.approx(21020.0)  # 10% of 300 = 30.0 pts
    assert levels.sl_distance == pytest.approx(30.0)
    assert levels.take_profit_1 is None
    assert levels.take_profit_2 is None
    # $100 risk / ($30 * $1/pt) = 3.33 contracts
    assert levels.lot_size == pytest.approx(3.33)


def test_orb_full_lifecycle_paper_trade_sl_eod_telegram_and_stats(test_db_session, client):
    paper = PaperTradingService()
    account = paper.account_manager.get_or_create_default_account(test_db_session)

    # 1. Put an active XAU/USD SMC trade on the same account — must NOT block US100 ORB!
    smc_trade = PaperTrade(
        account_id=account.id,
        symbol="XAU/USD",
        direction="BUY",
        order_type="MARKET",
        status="OPEN",
        entry_price=2650.0,
        current_price=2650.0,
        stop_loss=2630.0,
        take_profit_1=2710.0,
        initial_position_size=0.01,
        remaining_position_size=0.01,
        margin_used=26.5,
        opened_at=datetime.now(timezone.utc),
    )
    test_db_session.add(smc_trade)
    test_db_session.commit()

    sess_date = date(2026, 12, 3)  # Thursday
    daily_bars = _seed_daily_bars(test_db_session, end_before=sess_date, count=16, daily_range=300.0)

    # 09:30 Green candle (21000 -> 21040 high), 09:35 breakout above 21040 -> BUY @ 21040, SL = 30 pts
    bars_5m = [
        CandleCreate(
            symbol="US100",
            timeframe="5m",
            timestamp=_ny_dt(2026, 12, 3, 9, 30),
            open=21000.0,
            high=21040.0,
            low=20995.0,
            close=21030.0,
            volume=500.0,
            source="capital_com",
        ),
        CandleCreate(
            symbol="US100",
            timeframe="5m",
            timestamp=_ny_dt(2026, 12, 3, 9, 35),
            open=21030.0,
            high=21060.0,
            low=21028.0,
            close=21055.0,
            volume=600.0,
            source="capital_com",
        ),
    ]

    fake_provider = FakeCapitalProvider(bars_5m=bars_5m, bars_1d=daily_bars, quote_price=21055.0)
    tg = MockTelegramClient()
    orb = ORBService(paper_service=paper, telegram_client=tg, market_provider=fake_provider)

    # Outside entry window (11:35 ET) -> data syncs in RTH, but NO signal generated
    res_late = asyncio.run(
        orb.run_cycle(
            test_db_session,
            now_utc=_ny_dt(2026, 12, 3, 11, 35),
            sync_data=True,
            broadcast_to_telegram=True,
            auto_paper_trade=True,
        )
    )
    assert res_late.in_rth is True
    assert res_late.in_entry_window is False
    assert res_late.signal is None
    assert res_late.paper_trade is None

    # Inside entry window (09:40 ET, right after 09:35 bar closes!) -> signal + paper trade + Telegram!
    res_entry = asyncio.run(
        orb.run_cycle(
            test_db_session,
            now_utc=_ny_dt(2026, 12, 3, 9, 40),
            sync_data=False,
            broadcast_to_telegram=True,
            auto_paper_trade=True,
        )
    )
    assert res_entry.in_entry_window is True
    assert res_entry.signal is not None
    assert res_entry.signal.direction == SignalDirection.BUY
    assert res_entry.paper_trade is not None

    orb_trade = test_db_session.get(PaperTrade, res_entry.paper_trade.id)
    assert orb_trade is not None
    assert orb_trade.symbol == "US100"
    assert orb_trade.status == "OPEN"
    assert orb_trade.broker_profile == "capital_com_us100"
    assert orb_trade.take_profit_1 == 0.0
    assert abs(orb_trade.entry_price - orb_trade.stop_loss) == pytest.approx(30.0)
    assert len(tg.sent_messages) == 1
    assert "[US100 ORB]" in tg.sent_messages[0]["text"]

    # High price move (+500 pts) before 15:55 ET must NOT trigger any TP (hold until EOD!)
    sync_midday = paper.sync_prices(
        test_db_session,
        symbol_prices={"XAU/USD": 2650.0, "US100": 21555.0},
        now_utc=_ny_dt(2026, 12, 3, 14, 0),
    )
    test_db_session.refresh(orb_trade)
    assert orb_trade.status == "OPEN"
    assert sync_midday.tp1_triggered_count == 0

    # At 15:55 ET -> forced EOD liquidation! Gold SMC trade stays OPEN!
    sync_eod = paper.sync_prices(
        test_db_session,
        symbol_prices={"XAU/USD": 2650.0, "US100": 21145.0},
        now_utc=_ny_dt(2026, 12, 3, 15, 55),
    )
    test_db_session.refresh(orb_trade)
    test_db_session.refresh(smc_trade)
    assert orb_trade.status == "CLOSED"
    assert orb_trade.exit_reason == "EOD_EXIT"
    assert orb_trade.realized_pnl > 0
    assert orb_trade.return_r > 0
    assert smc_trade.status == "OPEN"  # Gold SMC completely untouched!
    assert any("EOD_EXIT" in ev for ev in sync_eod.events)

    # Dashboard live stats endpoint calculates strictly from paper_trades
    perf_resp = client.get("/api/v1/paper/orb/performance")
    assert perf_resp.status_code == 200
    perf = perf_resp.json()
    assert perf["mode"] == "PAPER"
    assert perf["summary"]["total_trades"] == 1
    assert perf["summary"]["win_rate"] == 100.0
    assert perf["summary"]["total_R"] == pytest.approx(orb_trade.return_r)
    assert perf["trades"][0]["exit_reason"] == "EOD_EXIT"


def test_orb_10pct_atr_stop_loss_hit(test_db_session):
    paper = PaperTradingService()
    account = paper.account_manager.get_or_create_default_account(test_db_session)
    initial_bal = account.balance

    sess_date = date(2026, 12, 3)
    daily_bars = _seed_daily_bars(test_db_session, end_before=sess_date, count=16, daily_range=300.0)
    bars_5m = [
        CandleCreate(
            symbol="US100",
            timeframe="5m",
            timestamp=_ny_dt(2026, 12, 3, 9, 30),
            open=21000.0,
            high=21040.0,
            low=20995.0,
            close=21030.0,
            volume=500.0,
            source="capital_com",
        ),
        CandleCreate(
            symbol="US100",
            timeframe="5m",
            timestamp=_ny_dt(2026, 12, 3, 9, 35),
            open=21030.0,
            high=21060.0,
            low=21028.0,
            close=21055.0,
            volume=600.0,
            source="capital_com",
        ),
    ]

    fake_provider = FakeCapitalProvider(bars_5m=bars_5m, bars_1d=daily_bars, quote_price=21055.0)
    tg = MockTelegramClient()
    orb = ORBService(paper_service=paper, telegram_client=tg, market_provider=fake_provider)

    res = asyncio.run(
        orb.run_cycle(
            test_db_session,
            now_utc=_ny_dt(2026, 12, 3, 9, 40),
            sync_data=True,
            broadcast_to_telegram=True,
            auto_paper_trade=True,
        )
    )
    assert res.paper_trade is not None
    orb_trade = test_db_session.get(PaperTrade, res.paper_trade.id)

    # Price drops below 10% ATR stop loss before EOD
    sync_sl = paper.sync_prices(
        test_db_session,
        symbol_prices={"US100": orb_trade.stop_loss - 5.0},
        now_utc=_ny_dt(2026, 12, 3, 11, 15),
    )
    test_db_session.refresh(orb_trade)
    test_db_session.refresh(account)
    assert orb_trade.status == "CLOSED"
    assert orb_trade.exit_reason == "SL_HIT"
    assert orb_trade.return_r == pytest.approx(-1.0)
    assert account.balance < initial_bal
    assert any("SL_HIT" in ev for ev in sync_sl.events)


def test_capital_com_provider_fetch_quote():
    from unittest.mock import MagicMock
    import httpx
    from app.services.market_data.capital_com_provider import CapitalComProvider

    mock_client = MagicMock(spec=httpx.Client)
    auth_resp = MagicMock(spec=httpx.Response)
    auth_resp.status_code = 200
    auth_resp.headers = httpx.Headers({"CST": "cst1", "X-SECURITY-TOKEN": "tok1"})
    auth_resp.json.return_value = {}

    price_resp = MagicMock(spec=httpx.Response)
    price_resp.status_code = 200
    price_resp.headers = httpx.Headers({})
    price_resp.json.return_value = {
        "prices": [
            {
                "snapshotTimeUTC": "2026-12-03T14:35:00",
                "openPrice": {"bid": 21000.0, "ask": 21002.0},
                "highPrice": {"bid": 21010.0, "ask": 21012.0},
                "lowPrice": {"bid": 20995.0, "ask": 20997.0},
                "closePrice": {"bid": 21005.0, "ask": 21007.0},
                "lastTradedVolume": 120.0,
            }
        ]
    }

    mock_client.post.return_value = auth_resp
    mock_client.get.return_value = price_resp

    prov = CapitalComProvider(
        api_key="k",
        email="e@example.com",
        password="p",
        base_url="https://api-capital.backend-capital.com",
        client=mock_client,
    )
    q = asyncio.run(prov.fetch_quote("US100"))
    assert q is not None
    assert q.symbol == "US100"
    assert q.price == pytest.approx(21006.0)
    assert q.bid == pytest.approx(21005.0)
    assert q.ask == pytest.approx(21007.0)
    assert q.provider == "capital_com"


def test_orb_prior_daily_atr_includes_yesterday_midnight_utc_bar_and_blocks_doji_and_countertrend(test_db_session):
    """Audit regression checks:
    1) Capital.com midnight-UTC 1d bar for yesterday is included in 14d ATR (zero lookahead on today).
    2) Doji first 5m bar (open == close) produces NO trade.
    3) Red first 5m bar (close < open) ONLY allows SELL on breakdown below Low, ignoring High break.
    """
    paper = PaperTradingService()
    sess_date = date(2026, 12, 3)

    # 15 completed midnight-UTC daily bars prior to 2026-12-03:
    # First 14 days have range = 200.0; Dec 2 (yesterday) expands to 480.0.
    # Today (Dec 3) has an absurd 5000.0 range that MUST be ignored (zero lookahead).
    cur = date(2026, 11, 12)
    prior_dates: List[date] = []
    while len(prior_dates) < 15:
        if cur.weekday() < 5 and cur < sess_date:
            prior_dates.append(cur)
        cur += timedelta(days=1)

    for idx, d in enumerate(prior_dates):
        rng = 480.0 if idx == len(prior_dates) - 1 else 200.0
        test_db_session.add(
            Candle(
                symbol="US100",
                timeframe="1d",
                timestamp=datetime(d.year, d.month, d.day, 0, 0, tzinfo=timezone.utc),
                open=21000.0,
                high=21000.0 + rng,
                low=21000.0,
                close=21050.0,
                volume=10000.0,
                source="capital_com",
            )
        )
    test_db_session.add(
        Candle(
            symbol="US100",
            timeframe="1d",
            timestamp=datetime(2026, 12, 3, 0, 0, tzinfo=timezone.utc),
            open=21000.0,
            high=26000.0,
            low=21000.0,
            close=21050.0,
            volume=10000.0,
            source="capital_com",
        )
    )
    test_db_session.commit()

    orb = ORBService(paper_service=paper, telegram_client=MockTelegramClient())
    atr_val = orb.get_prior_daily_atr(test_db_session, session_date=sess_date)
    # Wilder ATR(14): first 14 bars TR=200 -> ATR=200; 15th bar (Dec 2) TR=480 -> (200*13 + 480)/14 = 220.0
    assert atr_val == pytest.approx(220.0)

    # Case A: Doji at 09:30 (open == close == 21000) followed by breakout above OR High -> NO TRADE
    doji_bars = [
        CandleCreate(
            symbol="US100",
            timeframe="5m",
            timestamp=_ny_dt(2026, 12, 3, 9, 30),
            open=21000.0,
            high=21020.0,
            low=20980.0,
            close=21000.0,
            volume=500.0,
            source="capital_com",
        ),
        CandleCreate(
            symbol="US100",
            timeframe="5m",
            timestamp=_ny_dt(2026, 12, 3, 9, 35),
            open=21000.0,
            high=21050.0,
            low=20999.0,
            close=21045.0,
            volume=500.0,
            source="capital_com",
        ),
    ]
    res_doji = orb.orb_strategy.evaluate_bar_window("US100", doji_bars, daily_atr=atr_val)
    assert res_doji.direction == SignalDirection.WAIT
    assert "OR_DOJI" in res_doji.reasons[0]

    # Case B: Red candle at 09:30 (open=21020 > close=20990, OR High=21025, OR Low=20980)
    # Price first breaks UP above OR High at 09:35 (must ignore — Red = Short ONLY), then breaks DOWN below OR Low at 09:40 -> SELL!
    red_bars = [
        CandleCreate(
            symbol="US100",
            timeframe="5m",
            timestamp=_ny_dt(2026, 12, 3, 9, 30),
            open=21020.0,
            high=21025.0,
            low=20980.0,
            close=20990.0,
            volume=500.0,
            source="capital_com",
        ),
        CandleCreate(
            symbol="US100",
            timeframe="5m",
            timestamp=_ny_dt(2026, 12, 3, 9, 35),
            open=20990.0,
            high=21035.0,
            low=20985.0,
            close=21030.0,
            volume=500.0,
            source="capital_com",
        ),
    ]
    res_up_on_red = orb.orb_strategy.evaluate_bar_window("US100", red_bars, daily_atr=atr_val)
    assert res_up_on_red.direction == SignalDirection.WAIT

    red_bars.append(
        CandleCreate(
            symbol="US100",
            timeframe="5m",
            timestamp=_ny_dt(2026, 12, 3, 9, 40),
            open=21030.0,
            high=21032.0,
            low=20975.0,
            close=20978.0,
            volume=500.0,
            source="capital_com",
        )
    )
    for b in red_bars:
        test_db_session.add(
            Candle(
                symbol=b.symbol,
                timeframe=b.timeframe,
                timestamp=b.timestamp,
                open=b.open,
                high=b.high,
                low=b.low,
                close=b.close,
                volume=b.volume,
                source=b.source,
            )
        )
    test_db_session.commit()

    cycle_short = asyncio.run(
        orb.run_cycle(
            test_db_session,
            now_utc=_ny_dt(2026, 12, 3, 9, 45),
            sync_data=False,
            broadcast_to_telegram=False,
            auto_paper_trade=True,
        )
    )
    assert cycle_short.signal is not None
    assert cycle_short.signal.direction == SignalDirection.SELL
    assert cycle_short.paper_trade is not None
    trade = test_db_session.get(PaperTrade, cycle_short.paper_trade.id)
    assert trade.direction == "SELL"
    assert trade.take_profit_1 == 0.0
    # 10% of Daily ATR14 (220.0) = 22.0 pts attached at entry
    assert abs(trade.stop_loss - trade.entry_price) == pytest.approx(22.0)
