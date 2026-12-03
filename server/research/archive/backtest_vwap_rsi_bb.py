"""Multi-Asset 1H XAU/USD, FX & Crypto backtest and portfolio harness for VwapRsiBbEvaluator.

Supports both single-symbol runs and Track 2 multi-asset basket + portfolio
simulation (Configuration 2C Hybrid, 1H, SL=2.0*ATR14, RR=1:1.5, Cooldown=2 bars,
per-symbol single-slot, global MAX_OPEN_POSITIONS=3 cap).

Usage:
    cd server
    python scripts/backtest_vwap_rsi_bb.py --months 12 --save-json ../reports/vwap_rsi_bb_1h_12m.json
    python scripts/backtest_vwap_rsi_bb.py --basket --months 84 --save-json ../reports/vwap_rsi_bb_portfolio_full.json
"""

from __future__ import annotations

import argparse
import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path
import sqlite3
import statistics
import sys
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[3]
SERVER_ROOT = REPO_ROOT / "server"
ARCHIVED_PKG_ROOT = SERVER_ROOT / "research" / "archived"
for _p in (str(SERVER_ROOT), str(SERVER_ROOT / "scripts"), str(ARCHIVED_PKG_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from app.schemas.candle import CandleCreate  # noqa: E402
from app.services.market_data.calendar import (  # noqa: E402
    filter_open_market_candles,
    is_forex_weekend,
    is_market_open,
)
from app.services.market_data.twelvedata_provider import TwelveDataProvider  # noqa: E402
from vwap_rsi_bb_failed_hypothesis.enricher import VwapRsiBbFeatureEnricher  # noqa: E402
from vwap_rsi_bb_failed_hypothesis.evaluator import (  # noqa: E402
    DEFAULT_MIN_SCORE,
    ExitMode,
    VwapRsiBbEvaluator,
)
from vwap_rsi_bb_failed_hypothesis.signal_generator import (  # noqa: E402
    StrategyMode,
    TrendMode,
    generate_signals,
)
from replay_harness import (  # noqa: E402
    GAP_RISK_DIVERGENCE_PCT,
    SignalRecord,
    compute_metrics,
)
from replay_metrics import compute_core_metrics, day_cluster_bootstrap_ci  # noqa: E402

SYMBOL = "XAU/USD"
DEFAULT_TIMEFRAME = "1h"
DEFAULT_DB_PATH = SERVER_ROOT / "data" / "xauusd_1h_cache.sqlite3"
DEFAULT_REPORT_PATH = REPO_ROOT / "reports" / "vwap_rsi_bb_1h.json"

EARLIEST_1H_START = datetime(2020, 1, 24, 0, 0, tzinfo=timezone.utc)
FETCH_WINDOW_DAYS = 180  # ~180 * 24 = 4,320 bars < Twelve Data 5,000 outputsize cap
MAX_FETCH_LIMIT = 5000
MAX_SPLIT_DEPTH = 4

DEFAULT_INITIAL_EQUITY = 10_000.0
DEFAULT_RISK_PER_TRADE_PCT = 1.0  # $100 per 1R on $10,000 initial equity
DEFAULT_ROUND_TRIP_SPREAD = 0.40
DEFAULT_1H_ATR_SL_MULT = 2.0
DEFAULT_1H_COOLDOWN_BARS = 2
DEFAULT_1H_RR_TARGET = 1.5
DEFAULT_MAX_HOLD_BARS = 240  # 10 days on 1H bars
MAX_OPEN_POSITIONS = 3

HARD_GATE_MIN_TRADES_PER_WEEK = 1.5
HARD_GATE_MIN_PROFIT_FACTOR = 1.20
HARD_GATE_MAX_DRAWDOWN_PCT = 5.0

PORTFOLIO_HARD_GATE_TRADES_WK = 5.0
PORTFOLIO_HARD_GATE_PF = 1.25
PORTFOLIO_HARD_GATE_MAX_DD_PCT = 10.0
PORTFOLIO_HARD_GATE_TSTAT = 2.0

CRYPTO_SYMBOLS = {"BTC/USD", "ETH/USD"}
FX_SYMBOLS = {"EUR/USD", "GBP/USD", "USD/JPY", "AUD/USD"}

DEFAULT_BASKET: List[Dict[str, Any]] = [
    {"symbol": "EUR/USD", "spread": 0.00008, "allow_short": True},
    {"symbol": "GBP/USD", "spread": 0.00012, "allow_short": True},
    {"symbol": "USD/JPY", "spread": 0.010, "allow_short": True},
    {"symbol": "AUD/USD", "spread": 0.00010, "allow_short": True},
    {"symbol": "XAU/USD", "spread": 0.40, "allow_short": False},
    {"symbol": "BTC/USD", "spread": 30.0, "allow_short": True},
    {"symbol": "ETH/USD", "spread": 1.50, "allow_short": True},
]


@dataclass
class EquityStats:
    initial_equity: float
    final_equity: float
    total_return_pct: float
    max_drawdown_pct: float
    gross_profit_usd: float
    gross_loss_usd: float
    profit_factor_usd: float
    avg_win_r: Optional[float]
    avg_loss_r: Optional[float]


def _bar_delta(timeframe: str) -> timedelta:
    tf = timeframe.lower().strip()
    if tf == "1h":
        return timedelta(hours=1)
    if tf == "15m":
        return timedelta(minutes=15)
    raise ValueError(f"Unsupported timeframe: {timeframe!r}")


def default_cache_path(symbol: str, timeframe: str = DEFAULT_TIMEFRAME) -> Path:
    safe_sym = symbol.strip().lower().replace("/", "")
    tf = timeframe.strip().lower()
    if safe_sym == "xauusd" and tf == "1h":
        return SERVER_ROOT / "data" / "xauusd_1h_cache.sqlite3"
    return SERVER_ROOT / "data" / f"vwap_rsi_bb_{safe_sym}_{tf}_cache.sqlite3"


def assign_session_ids_for_tf(
    bars: Sequence[CandleCreate],
    bar_delta: timedelta,
    symbol: str = SYMBOL,
) -> List[int]:
    """Tag each bar with a trading-session ID, incrementing across gaps/closures."""
    ids: List[int] = []
    current = 0
    previous: Optional[datetime] = None
    is_gold = symbol.strip().upper().replace("/", "") == "XAUUSD"
    for bar in bars:
        if previous is not None:
            gap_broken = (bar.timestamp - previous) > bar_delta
            gold_closed = is_gold and (not is_market_open(bar.timestamp - bar_delta))
            if gap_broken or gold_closed:
                current += 1
        ids.append(current)
        previous = bar.timestamp
    return ids


def _init_cache_db(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS candles (
            ts INTEGER PRIMARY KEY,
            open REAL NOT NULL,
            high REAL NOT NULL,
            low REAL NOT NULL,
            close REAL NOT NULL,
            volume REAL NOT NULL DEFAULT 0.0
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS fetched_windows (
            window_start INTEGER PRIMARY KEY,
            window_end INTEGER NOT NULL,
            bars INTEGER NOT NULL,
            fetched_at TEXT NOT NULL,
            error TEXT
        )
        """
    )
    conn.commit()
    return conn


async def _fetch_twelvedata_symbol_candles(
    provider: TwelveDataProvider,
    symbol: str,
    timeframe: str,
    start: datetime,
    end: datetime,
    limit: int = MAX_FETCH_LIMIT,
) -> List[CandleCreate]:
    """Fetch any TwelveData symbol using TwelveDataProvider's rate limiter & budget."""
    interval = provider._map_timeframe(timeframe)
    url = f"{provider.base_url}/time_series"
    params = {
        "symbol": symbol,
        "interval": interval,
        "outputsize": min(limit + 1, 5000),
        "timezone": "UTC",
        "apikey": provider.api_key,
        "format": "JSON",
        "order": "ASC",
        "start_date": start.strftime("%Y-%m-%d %H:%M:%S"),
        "end_date": end.strftime("%Y-%m-%d %H:%M:%S"),
    }
    data = await provider._execute_request_with_retry(url, params)
    raw_values = data.get("values", [])
    if not raw_values:
        return []

    now_utc = datetime.now(timezone.utc)
    tf_delta = _bar_delta(timeframe)
    candles: List[CandleCreate] = []
    for v in raw_values:
        try:
            ts_str = v.get("datetime", "")
            if len(ts_str) == 10:
                ts = datetime.strptime(ts_str, "%Y-%m-%d").replace(tzinfo=timezone.utc)
            else:
                ts = datetime.strptime(ts_str, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
            if ts + tf_delta > now_utc:
                continue
            o = float(v["open"])
            h = float(v["high"])
            l = float(v["low"])
            c = float(v["close"])
            vol = float(v.get("volume", 0.0) or 0.0)
            if min(o, h, l, c) <= 0 or h < max(o, c) or l > min(o, c) or h < l:
                continue
            candles.append(
                CandleCreate(
                    symbol=symbol,
                    timeframe=timeframe,
                    timestamp=ts,
                    open=o,
                    high=h,
                    low=l,
                    close=c,
                    volume=vol,
                    source="twelvedata",
                    is_closed=True,
                )
            )
        except (ValueError, TypeError, KeyError):
            continue
    return candles


async def _fetch_window_recursive(
    conn: sqlite3.Connection,
    provider: TwelveDataProvider,
    symbol: str,
    timeframe: str,
    start: datetime,
    end: datetime,
    depth: int = 0,
) -> Tuple[int, str]:
    """Fetch one window from Twelve Data, bisecting on no-data errors."""
    try:
        candles = await _fetch_twelvedata_symbol_candles(
            provider,
            symbol,
            timeframe,
            start=start,
            end=end,
            limit=MAX_FETCH_LIMIT,
        )
    except Exception as exc:
        msg = str(exc)
        if "No data is available" in msg and depth < MAX_SPLIT_DEPTH:
            mid = start + (end - start) / 2
            n1, e1 = await _fetch_window_recursive(
                conn, provider, symbol, timeframe, start, mid, depth + 1
            )
            n2, e2 = await _fetch_window_recursive(
                conn, provider, symbol, timeframe, mid, end, depth + 1
            )
            return n1 + n2, " | ".join(x for x in (e1, e2) if x)
        return 0, msg[:240]

    if not candles:
        return 0, "empty response"

    rows = [
        (int(c.timestamp.timestamp()), c.open, c.high, c.low, c.close, c.volume)
        for c in candles
    ]
    conn.executemany(
        "INSERT OR IGNORE INTO candles (ts, open, high, low, close, volume) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        rows,
    )
    conn.commit()
    return len(candles), ""


async def ensure_twelvedata_cache(
    db_path: Path,
    *,
    symbol: str = SYMBOL,
    fetch_start: datetime,
    fetch_end: datetime,
    timeframe: str = DEFAULT_TIMEFRAME,
    refresh: bool = False,
) -> None:
    """Fetch missing Twelve Data windows into SQLite cache."""
    conn = _init_cache_db(db_path)
    try:
        windows: List[Tuple[datetime, datetime]] = []
        cur = EARLIEST_1H_START
        while cur < fetch_end:
            nxt = min(cur + timedelta(days=FETCH_WINDOW_DAYS), fetch_end)
            if nxt >= fetch_start:
                windows.append((cur, nxt))
            cur = nxt

        done = {
            int(r[0]): (int(r[1]), int(r[2]))
            for r in conn.execute(
                "SELECT window_start, window_end, bars FROM fetched_windows"
            ).fetchall()
        }

        todo: List[Tuple[datetime, datetime]] = []
        for w_start, w_end in windows:
            key = int(w_start.timestamp())
            end_key = int(w_end.timestamp())
            if refresh or key not in done:
                todo.append((w_start, w_end))
            elif done[key][0] < end_key - 3600 and w_end == fetch_end:
                todo.append((datetime.fromtimestamp(done[key][0], tz=timezone.utc), w_end))

        if not todo:
            print(f"[data] [{symbol}] Using cached Twelve Data {timeframe} bars from {db_path}")
            return

        print(
            f"[data] [{symbol}] Fetching {len(todo)}/{len(windows)} {timeframe} window(s) "
            f"from Twelve Data into {db_path}..."
        )
        provider = TwelveDataProvider()
        for idx, (w_start, w_end) in enumerate(todo, 1):
            count, err = await _fetch_window_recursive(
                conn, provider, symbol, timeframe, w_start, w_end
            )
            win_start_ts = int(w_start.timestamp())
            matching_canonical = next(
                (ws for ws, we in windows if we == w_end and ws <= w_start <= we),
                None,
            )
            store_key = int(matching_canonical.timestamp()) if matching_canonical else win_start_ts
            conn.execute(
                "INSERT OR REPLACE INTO fetched_windows "
                "(window_start, window_end, bars, fetched_at, error) VALUES (?, ?, ?, ?, ?)",
                (
                    store_key,
                    int(w_end.timestamp()),
                    count,
                    datetime.now(timezone.utc).isoformat(),
                    err or None,
                ),
            )
            conn.commit()
            print(
                f"[data] [{symbol}] {idx:>2}/{len(todo)} {w_start:%Y-%m-%d}..{w_end:%Y-%m-%d}: "
                f"{count:>5} bars" + (f" ({err[:60]})" if err else ""),
                flush=True,
            )
    finally:
        conn.close()


def _filter_bars_for_symbol(symbol: str, candles: List[CandleCreate]) -> List[CandleCreate]:
    clean = symbol.strip().upper()
    if clean in ("XAU/USD", "XAUUSD"):
        return filter_open_market_candles(candles)
    if clean in CRYPTO_SYMBOLS:
        return candles
    return [c for c in candles if not is_forex_weekend(c.timestamp)]


def load_twelvedata_candles(
    db_path: Path,
    *,
    symbol: str = SYMBOL,
    months: int = 12,
    warmup_bars: int = 400,
    timeframe: str = DEFAULT_TIMEFRAME,
    refresh_data: bool = False,
) -> tuple[List[CandleCreate], int]:
    """Fetch (if needed) and load clean market candles for ``symbol`` + ``timeframe``."""
    now_utc = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    if months <= 0 or months >= 84:
        eval_start_dt = EARLIEST_1H_START
        fetch_start_dt = EARLIEST_1H_START
    else:
        eval_start_dt = now_utc - timedelta(days=int(round(months * 30.4375)))
        fetch_start_dt = max(
            EARLIEST_1H_START,
            eval_start_dt - timedelta(hours=warmup_bars * 2),
        )

    asyncio.run(
        ensure_twelvedata_cache(
            db_path,
            symbol=symbol,
            fetch_start=fetch_start_dt,
            fetch_end=now_utc,
            timeframe=timeframe,
            refresh=refresh_data,
        )
    )

    conn = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
    try:
        rows = conn.execute(
            """
            SELECT ts, open, high, low, close, volume
            FROM candles
            WHERE ts >= ?
            ORDER BY ts ASC
            """,
            (int(fetch_start_dt.timestamp()),),
        ).fetchall()
    finally:
        conn.close()

    if not rows:
        raise ValueError(f"No {symbol} {timeframe} candles loaded from {db_path}")

    candles: List[CandleCreate] = []
    for ts_sec, o, h, l, c, v in rows:
        dt = datetime.fromtimestamp(int(ts_sec), tz=timezone.utc)
        o_f, h_f, l_f, c_f, v_f = float(o), float(h), float(l), float(c), float(v or 0.0)
        if min(o_f, h_f, l_f, c_f) <= 0 or h_f < max(o_f, c_f) or l_f > min(o_f, c_f):
            continue
        candles.append(
            CandleCreate(
                symbol=symbol,
                timeframe=timeframe,
                timestamp=dt,
                open=o_f,
                high=h_f,
                low=l_f,
                close=c_f,
                volume=v_f,
                source="twelvedata",
                is_closed=True,
            )
        )

    open_candles = _filter_bars_for_symbol(symbol, candles)
    if months <= 0 or months >= 84:
        eval_start_idx = min(250, max(0, len(open_candles) - 1))
    else:
        eval_start_idx = next(
            (idx for idx, bar in enumerate(open_candles) if bar.timestamp >= eval_start_dt),
            0,
        )
    return open_candles, eval_start_idx


def load_twelvedata_1h_xauusd(
    db_path: Path,
    *,
    months: int = 12,
    warmup_bars: int = 400,
    timeframe: str = DEFAULT_TIMEFRAME,
    refresh_data: bool = False,
) -> tuple[List[CandleCreate], int]:
    """Backward-compatible wrapper for XAU/USD 1H loading."""
    return load_twelvedata_candles(
        db_path,
        symbol=SYMBOL,
        months=months,
        warmup_bars=warmup_bars,
        timeframe=timeframe,
        refresh_data=refresh_data,
    )


def simulate_tf_outcome(
    record: SignalRecord,
    bars: Sequence[CandleCreate],
    signal_index: int,
    exit_timestamps: Set[datetime],
    *,
    bar_delta: timedelta,
    use_fixed_tp: bool,
    use_dynamic_exit: bool,
    spread: float,
    max_hold_bars: int,
    session_ids: Sequence[int],
) -> None:
    """Simulate next-bar open fill with SL-first, optional 1:1.5 TP, and optional dynamic exit."""

    def _void(
        reason: str,
        fill_price: Optional[float],
        fill_time: Optional[datetime],
        fill_idx: Optional[int],
    ) -> None:
        record.filled = False
        record.exit_reason = reason
        record.void_reason = reason
        record.fill_price = fill_price
        record.fill_time = fill_time
        record.entry_time = fill_time
        record.entry_index = fill_idx
        record.exit_time = None
        record.r_multiple = None
        record.bars_held = 0
        record.spread_paid = 0.0

    entry = record.signal_price if record.signal_price is not None else record.crt_entry
    record.signal_price = entry
    sl = record.stop_loss
    tp = record.take_profit_1
    risk = abs(entry - sl)
    record.planned_risk = risk
    record.intended_stop = sl

    if risk <= 0:
        _void("INVALID_RISK", None, None, None)
        return

    n = len(bars)
    j = signal_index + 1
    if j >= n:
        _void("NO_FILL_END_OF_DATA", None, None, None)
        return
    if session_ids[j] != session_ids[signal_index]:
        _void("NO_FILL_SESSION_BOUNDARY", bars[j].open, bars[j].timestamp, j)
        return
    if bars[j].timestamp - bars[signal_index].timestamp > bar_delta:
        _void("NO_FILL_MISSING_NEXT_BAR", bars[j].open, bars[j].timestamp, j)
        return

    is_buy = record.direction == "BUY"
    fill_price = bars[j].open
    if (is_buy and fill_price <= sl) or ((not is_buy) and fill_price >= sl):
        _void("VOID_ENTRY_BEYOND_SL", fill_price, bars[j].timestamp, j)
        return
    if use_fixed_tp and ((is_buy and fill_price >= tp) or ((not is_buy) and fill_price <= tp)):
        _void("VOID_ENTRY_BEYOND_TP", fill_price, bars[j].timestamp, j)
        return

    record.filled = True
    record.fill_time = bars[j].timestamp
    record.entry_time = bars[j].timestamp
    record.entry_index = j
    record.fill_price = fill_price
    record.actual_risk_distance = abs(fill_price - sl)
    if abs(record.actual_risk_distance - risk) / risk >= GAP_RISK_DIVERGENCE_PCT:
        record.gap_risk_divergence = True

    hard_end = min(n, j + max_hold_bars)
    exit_reason = ""
    exit_time: Optional[datetime] = None
    exit_fill: Optional[float] = None
    exit_idx = j
    booked_pnl = 0.0
    closed = False

    for k in range(j, hard_end):
        bar = bars[k]
        exit_idx = k

        hit_sl = (bar.low <= sl) if is_buy else (bar.high >= sl)
        if hit_sl:
            stop_fill = min(bar.open, sl) if is_buy else max(bar.open, sl)
            booked_pnl = (stop_fill - fill_price) if is_buy else (fill_price - stop_fill)
            exit_reason = "STOP_LOSS"
            exit_time = bar.timestamp
            exit_fill = stop_fill
            closed = True
            break

        hit_tp = use_fixed_tp and ((bar.high >= tp) if is_buy else (bar.low <= tp))
        if hit_tp:
            tp_fill = max(bar.open, tp) if is_buy else min(bar.open, tp)
            booked_pnl = (tp_fill - fill_price) if is_buy else (fill_price - tp_fill)
            exit_reason = "TP_1.5R"
            exit_time = bar.timestamp
            exit_fill = tp_fill
            closed = True
            break

        if use_dynamic_exit and bar.timestamp in exit_timestamps:
            booked_pnl = (bar.close - fill_price) if is_buy else (fill_price - bar.close)
            exit_reason = "DYNAMIC_EXIT"
            exit_time = bar.timestamp
            exit_fill = bar.close
            closed = True
            break

    if not closed:
        last_bar = bars[min(n - 1, hard_end - 1)]
        booked_pnl = (last_bar.close - fill_price) if is_buy else (fill_price - last_bar.close)
        exit_reason = "TIME_EXPIRY" if hard_end < n else "END_OF_DATA"
        exit_time = last_bar.timestamp
        exit_fill = last_bar.close

    record.price_unit_realized_pnl = booked_pnl
    net_pnl = booked_pnl - spread
    record.spread_paid = spread
    record.r_multiple = round(net_pnl / risk, 4)
    record.exit_reason = exit_reason
    record.exit_time = exit_time
    record.actual_exit_fill = exit_fill
    record.bars_held = exit_idx - j


def _compute_equity_stats(
    filled_records: Sequence[SignalRecord],
    *,
    initial_equity: float,
    risk_usd_per_r: Optional[float] = None,
) -> EquityStats:
    """Compute USD equity curve, % max drawdown, profit factor, and win/loss R."""
    ordered = sorted(filled_records, key=lambda r: r.exit_time or r.signal_time)
    equity = initial_equity
    peak = initial_equity
    max_dd_pct = 0.0
    gross_profit = 0.0
    gross_loss = 0.0
    win_rs: List[float] = []
    loss_rs: List[float] = []

    for rec in ordered:
        r_mult = float(rec.r_multiple or 0.0)
        if risk_usd_per_r is not None:
            pnl_usd = r_mult * risk_usd_per_r
        else:
            planned_risk = float(rec.planned_risk or 0.0)
            pnl_usd = r_mult * planned_risk

        if pnl_usd > 0:
            gross_profit += pnl_usd
            win_rs.append(r_mult)
        else:
            gross_loss += abs(pnl_usd)
            loss_rs.append(r_mult)

        equity += pnl_usd
        peak = max(peak, equity)
        if peak > 0:
            max_dd_pct = max(max_dd_pct, ((peak - equity) / peak) * 100.0)

    pf_usd = (
        gross_profit / gross_loss
        if gross_loss > 0
        else (math.inf if gross_profit > 0 else 0.0)
    )
    total_ret_pct = ((equity - initial_equity) / initial_equity) * 100.0
    return EquityStats(
        initial_equity=initial_equity,
        final_equity=equity,
        total_return_pct=total_ret_pct,
        max_drawdown_pct=max_dd_pct,
        gross_profit_usd=gross_profit,
        gross_loss_usd=gross_loss,
        profit_factor_usd=pf_usd,
        avg_win_r=(sum(win_rs) / len(win_rs)) if win_rs else None,
        avg_loss_r=(sum(loss_rs) / len(loss_rs)) if loss_rs else None,
    )


def _compute_t_stat(rs: Sequence[float]) -> float:
    if len(rs) < 2:
        return 0.0
    sd = statistics.stdev(rs)
    if sd <= 0:
        return 0.0
    return (sum(rs) / len(rs)) / (sd / math.sqrt(len(rs)))


def run_backtest(
    *,
    label: str,
    bars: List[CandleCreate],
    enriched_df: Any,
    eval_start_idx: int,
    session_ids: List[int],
    symbol: str = SYMBOL,
    timeframe: str = DEFAULT_TIMEFRAME,
    strategy_mode: StrategyMode,
    trend_mode: TrendMode = "ema_200",
    exit_mode: ExitMode = "fixed_rr",
    allow_short: bool = True,
    rr_target: float = DEFAULT_1H_RR_TARGET,
    atr_sl_mult: float = DEFAULT_1H_ATR_SL_MULT,
    cooldown_bars: int = DEFAULT_1H_COOLDOWN_BARS,
    spread: float = DEFAULT_ROUND_TRIP_SPREAD,
    initial_equity: float = DEFAULT_INITIAL_EQUITY,
    risk_usd_per_r: Optional[float] = None,
    single_position_only: bool = True,
    return_records: bool = False,
) -> Dict[str, Any]:
    """Run one configuration using VwapRsiBbEvaluator ATR SL/TP and cooldown."""
    bar_delta = _bar_delta(timeframe)
    signals_df = generate_signals(
        enriched_df,
        strategy_mode=strategy_mode,
        trend_mode=trend_mode,
        allow_short=allow_short,
    ).reset_index(drop=True)
    ts_to_row_pos = {ts: pos for pos, ts in enumerate(signals_df["timestamp"])}
    ts_to_bar_idx = {bar.timestamp: idx for idx, bar in enumerate(bars)}

    enter_long_ts = set(signals_df.loc[signals_df["enter_long"], "timestamp"].tolist())
    exit_long_ts = set(signals_df.loc[signals_df["exit_long"], "timestamp"].tolist())
    enter_short_ts = (
        set(signals_df.loc[signals_df["enter_short"], "timestamp"].tolist())
        if allow_short
        else set()
    )
    exit_short_ts = (
        set(signals_df.loc[signals_df["exit_short"], "timestamp"].tolist())
        if allow_short
        else set()
    )
    all_entry_ts = enter_long_ts | enter_short_ts

    evaluator = VwapRsiBbEvaluator(
        strategy_mode=strategy_mode,
        trend_mode=trend_mode,
        exit_mode=exit_mode,
        allow_short=allow_short,
        rr_target=rr_target,
        atr_sl_mult=atr_sl_mult,
        use_atr_risk=True,
        cooldown_bars=cooldown_bars,
    )
    eval_start_ts = bars[eval_start_idx].timestamp
    eval_end_ts = bars[-1].timestamp
    weeks = max((eval_end_ts - eval_start_ts).total_seconds() / (7.0 * 86400.0), 1e-9)

    records: List[SignalRecord] = []
    skipped_overlapping = 0
    skipped_cooldown = 0
    active_exit_time: Optional[datetime] = None
    last_exit_idx: Optional[int] = None

    for idx in range(eval_start_idx, len(bars) - 1):
        bar = bars[idx]
        if bar.timestamp in enter_long_ts:
            trade_dir = "BUY"
            dir_exit_ts = exit_long_ts
        elif bar.timestamp in enter_short_ts:
            trade_dir = "SELL"
            dir_exit_ts = exit_short_ts
        else:
            continue

        if single_position_only and active_exit_time is not None and bar.timestamp < active_exit_time:
            skipped_overlapping += 1
            continue

        if cooldown_bars > 0 and last_exit_idx is not None and (idx - last_exit_idx) <= cooldown_bars:
            skipped_cooldown += 1
            continue

        pos = ts_to_row_pos[bar.timestamp]
        row_series = signals_df.iloc[pos]
        prev_rsi = float(signals_df["rsi_14"].iloc[pos - 1]) if pos >= 1 else None
        breakdown, _ = evaluator._score_bar(row_series, prev_rsi, allow_short=allow_short)
        if not breakdown.is_qualified or breakdown.total_score < DEFAULT_MIN_SCORE:
            continue

        entry_price = float(bar.close)
        atr_14 = float(row_series["atr_14"])
        sl_distance = max(atr_sl_mult * atr_14, 1e-6)
        if trade_dir == "BUY":
            stop_loss = round(entry_price - sl_distance, 5)
            take_profit_1 = round(entry_price + sl_distance * rr_target, 5)
        else:
            stop_loss = round(entry_price + sl_distance, 5)
            take_profit_1 = round(entry_price - sl_distance * rr_target, 5)

        rec = SignalRecord(
            signal_time=bar.timestamp,
            direction=trade_dir,
            tier="A",
            session=str(session_ids[idx]),
            entry_mode="market",
            crt_entry=entry_price,
            stop_loss=stop_loss,
            take_profit_1=take_profit_1,
            take_profit_2=take_profit_1,
            risk_price=sl_distance,
            rr_planned=rr_target,
            score=float(breakdown.total_score),
            signal_price=entry_price,
        )

        simulate_tf_outcome(
            rec,
            bars=bars,
            signal_index=idx,
            exit_timestamps=dir_exit_ts,
            bar_delta=bar_delta,
            use_fixed_tp=(exit_mode in ("fixed_rr", "hybrid")),
            use_dynamic_exit=(exit_mode in ("dynamic_signal", "hybrid")),
            spread=spread,
            max_hold_bars=DEFAULT_MAX_HOLD_BARS,
            session_ids=session_ids,
        )

        records.append(rec)
        if rec.filled and rec.exit_time is not None:
            active_exit_time = rec.exit_time
            last_exit_idx = ts_to_bar_idx.get(rec.exit_time, idx + rec.bars_held + 1)

    filled = [r for r in records if r.filled and r.r_multiple is not None]
    long_filled = [r for r in filled if r.direction == "BUY"]
    short_filled = [r for r in filled if r.direction == "SELL"]
    rs = [float(r.r_multiple) for r in filled]
    r_metrics = compute_metrics(records)
    eq_stats = _compute_equity_stats(
        filled, initial_equity=initial_equity, risk_usd_per_r=risk_usd_per_r
    )

    trades_per_week = r_metrics.n_filled / weeks
    raw_signals_in_window = len(
        all_entry_ts.intersection({b.timestamp for b in bars[eval_start_idx:]})
    )
    raw_signals_per_week = raw_signals_in_window / weeks
    avg_sl_pts = (
        sum(float(r.planned_risk or 0.0) for r in filled) / len(filled)
        if filled
        else 0.0
    )
    avg_bars_held = (
        sum(int(r.bars_held) for r in filled) / len(filled)
        if filled
        else 0.0
    )
    t_stat = _compute_t_stat(rs)
    passes_hard_gate = (
        trades_per_week >= HARD_GATE_MIN_TRADES_PER_WEEK
        and eq_stats.profit_factor_usd > HARD_GATE_MIN_PROFIT_FACTOR
        and eq_stats.max_drawdown_pct < HARD_GATE_MAX_DRAWDOWN_PCT
    )

    exit_breakdown: Dict[str, int] = {}
    for rec in filled:
        exit_breakdown[rec.exit_reason] = exit_breakdown.get(rec.exit_reason, 0) + 1

    out: Dict[str, Any] = {
        "label": label,
        "strategy_mode": strategy_mode,
        "exit_mode": exit_mode,
        "allow_short": allow_short,
        "atr_sl_mult": atr_sl_mult,
        "rr_target": rr_target,
        "cooldown_bars": cooldown_bars,
        "single_position_only": single_position_only,
        "symbol": symbol,
        "timeframe": timeframe,
        "period_start": eval_start_ts.isoformat(),
        "period_end": eval_end_ts.isoformat(),
        "weeks": round(weeks, 2),
        "bars_evaluated": len(bars) - eval_start_idx,
        "spread_cost_round_trip": spread,
        "raw_signals_in_window": raw_signals_in_window,
        "raw_signals_per_week": round(raw_signals_per_week, 2),
        "signals_triggered": len(records),
        "skipped_overlapping": skipped_overlapping,
        "skipped_cooldown": skipped_cooldown,
        "total_trades_filled": r_metrics.n_filled,
        "long_trades_filled": len(long_filled),
        "short_trades_filled": len(short_filled),
        "long_total_r": round(sum(float(r.r_multiple or 0.0) for r in long_filled), 2),
        "short_total_r": round(sum(float(r.r_multiple or 0.0) for r in short_filled), 2),
        "trades_per_week": round(trades_per_week, 2),
        "passes_hard_gate": passes_hard_gate,
        "void_entries": r_metrics.n_void_entry,
        "avg_sl_points": round(avg_sl_pts, 5 if avg_sl_pts < 1.0 else 2),
        "avg_bars_held": round(avg_bars_held, 1),
        "win_rate_pct": round(r_metrics.win_rate, 2) if r_metrics.win_rate is not None else 0.0,
        "profit_factor_r": round(r_metrics.profit_factor, 3) if r_metrics.profit_factor is not None else 0.0,
        "profit_factor_usd": round(eq_stats.profit_factor_usd, 3),
        "gross_profit_usd": round(eq_stats.gross_profit_usd, 2),
        "gross_loss_usd": round(eq_stats.gross_loss_usd, 2),
        "max_drawdown_pct": round(eq_stats.max_drawdown_pct, 2),
        "max_drawdown_r": round(r_metrics.max_drawdown_r, 2) if r_metrics.max_drawdown_r is not None else 0.0,
        "total_r": round(r_metrics.total_r, 2) if r_metrics.total_r is not None else 0.0,
        "avg_expectancy_r": round(r_metrics.avg_r, 4) if r_metrics.avg_r is not None else 0.0,
        "t_stat": round(t_stat, 3),
        "avg_win_r": round(eq_stats.avg_win_r, 3) if eq_stats.avg_win_r is not None else None,
        "avg_loss_r": round(eq_stats.avg_loss_r, 3) if eq_stats.avg_loss_r is not None else None,
        "initial_equity_usd": initial_equity,
        "final_equity_usd": round(eq_stats.final_equity, 2),
        "total_return_pct": round(eq_stats.total_return_pct, 2),
        "exit_breakdown": exit_breakdown,
    }
    if return_records:
        out["_filled_records"] = filled
    return out


def run_multi_asset_portfolio(
    *,
    basket: Sequence[Dict[str, Any]] = DEFAULT_BASKET,
    months: int = 84,
    timeframe: str = DEFAULT_TIMEFRAME,
    atr_sl_mult: float = DEFAULT_1H_ATR_SL_MULT,
    rr_target: float = DEFAULT_1H_RR_TARGET,
    cooldown_bars: int = DEFAULT_1H_COOLDOWN_BARS,
    max_open_positions: int = MAX_OPEN_POSITIONS,
    risk_per_trade_pct: float = DEFAULT_RISK_PER_TRADE_PCT,
    initial_equity: float = DEFAULT_INITIAL_EQUITY,
    refresh_data: bool = False,
) -> Dict[str, Any]:
    """Run Configuration 2C across the multi-asset basket and simulate a capped portfolio."""
    bar_delta = _bar_delta(timeframe)
    risk_usd_per_r = initial_equity * (risk_per_trade_pct / 100.0)
    evaluator = VwapRsiBbEvaluator(
        strategy_mode="shallow_bb_pullback",
        trend_mode="ema_200",
        exit_mode="hybrid",
        rr_target=rr_target,
        atr_sl_mult=atr_sl_mult,
        use_atr_risk=True,
        cooldown_bars=cooldown_bars,
    )

    per_symbol_reports: List[Dict[str, Any]] = []
    symbol_states: Dict[str, Dict[str, Any]] = {}
    daily_returns_by_symbol: Dict[str, Dict[Any, float]] = {}

    for spec in basket:
        sym = spec["symbol"]
        spread = float(spec["spread"])
        allow_short = bool(spec["allow_short"])
        db_path = default_cache_path(sym, timeframe)

        bars, eval_start_idx = load_twelvedata_candles(
            db_path,
            symbol=sym,
            months=months,
            timeframe=timeframe,
            refresh_data=refresh_data,
        )
        session_ids = assign_session_ids_for_tf(bars, bar_delta, symbol=sym)
        enriched_df = VwapRsiBbFeatureEnricher().enrich(bars, closed_only=True, dropna=True)
        signals_df = generate_signals(
            enriched_df,
            strategy_mode="shallow_bb_pullback",
            trend_mode="ema_200",
            allow_short=allow_short,
        ).reset_index(drop=True)

        solo = run_backtest(
            label=f"2C-1H {sym} ({'L+S' if allow_short else 'Long-Only'})",
            bars=bars,
            enriched_df=enriched_df,
            eval_start_idx=eval_start_idx,
            session_ids=session_ids,
            symbol=sym,
            timeframe=timeframe,
            strategy_mode="shallow_bb_pullback",
            trend_mode="ema_200",
            exit_mode="hybrid",
            allow_short=allow_short,
            rr_target=rr_target,
            atr_sl_mult=atr_sl_mult,
            cooldown_bars=cooldown_bars,
            spread=spread,
            initial_equity=initial_equity,
            risk_usd_per_r=risk_usd_per_r,
            single_position_only=True,
            return_records=True,
        )
        solo_filled: List[SignalRecord] = solo.pop("_filled_records")
        per_symbol_reports.append(solo)

        d_map: Dict[Any, float] = {}
        for rec in solo_filled:
            dt_key = (rec.exit_time or rec.signal_time).date()
            d_map[dt_key] = d_map.get(dt_key, 0.0) + float(rec.r_multiple or 0.0)
        daily_returns_by_symbol[sym] = d_map

        ts_to_row_pos = {ts: pos for pos, ts in enumerate(signals_df["timestamp"])}
        ts_to_bar_idx = {bar.timestamp: idx for idx, bar in enumerate(bars)}
        enter_long_ts = set(signals_df.loc[signals_df["enter_long"], "timestamp"].tolist())
        exit_long_ts = set(signals_df.loc[signals_df["exit_long"], "timestamp"].tolist())
        enter_short_ts = (
            set(signals_df.loc[signals_df["enter_short"], "timestamp"].tolist())
            if allow_short
            else set()
        )
        exit_short_ts = (
            set(signals_df.loc[signals_df["exit_short"], "timestamp"].tolist())
            if allow_short
            else set()
        )

        symbol_states[sym] = {
            "bars": bars,
            "eval_start_idx": eval_start_idx,
            "eval_start_ts": bars[eval_start_idx].timestamp,
            "session_ids": session_ids,
            "signals_df": signals_df,
            "ts_to_row_pos": ts_to_row_pos,
            "ts_to_bar_idx": ts_to_bar_idx,
            "enter_long_ts": enter_long_ts,
            "exit_long_ts": exit_long_ts,
            "enter_short_ts": enter_short_ts,
            "exit_short_ts": exit_short_ts,
            "spread": spread,
            "allow_short": allow_short,
            "active_exit_time": None,
            "last_exit_idx": None,
        }

    # Chronological portfolio replay with global MAX_OPEN_POSITIONS cap
    all_ts = sorted(
        {
            bar.timestamp
            for st in symbol_states.values()
            for bar in st["bars"][st["eval_start_idx"] : -1]
        }
    )
    open_positions: List[Tuple[str, datetime]] = []
    portfolio_records: List[Tuple[str, SignalRecord]] = []
    skipped_portfolio_cap = 0

    for ts in all_ts:
        open_positions = [(s, ex_t) for (s, ex_t) in open_positions if ex_t > ts]

        candidates: List[Tuple[float, str, str, int, Dict[str, Any]]] = []
        for sym, st in symbol_states.items():
            if ts < st["eval_start_ts"]:
                continue
            idx = st["ts_to_bar_idx"].get(ts)
            if idx is None or idx >= len(st["bars"]) - 1 or idx < st["eval_start_idx"]:
                continue
            if ts in st["enter_long_ts"]:
                trade_dir = "BUY"
            elif ts in st["enter_short_ts"]:
                trade_dir = "SELL"
            else:
                continue

            if st["active_exit_time"] is not None and ts < st["active_exit_time"]:
                continue
            if (
                cooldown_bars > 0
                and st["last_exit_idx"] is not None
                and (idx - st["last_exit_idx"]) <= cooldown_bars
            ):
                continue

            pos = st["ts_to_row_pos"][ts]
            row_series = st["signals_df"].iloc[pos]
            prev_rsi = float(st["signals_df"]["rsi_14"].iloc[pos - 1]) if pos >= 1 else None
            breakdown, _ = evaluator._score_bar(
                row_series, prev_rsi, allow_short=st["allow_short"]
            )
            if not breakdown.is_qualified or breakdown.total_score < DEFAULT_MIN_SCORE:
                continue
            candidates.append((float(breakdown.total_score), sym, trade_dir, idx, row_series))

        candidates.sort(key=lambda item: (-item[0], item[1]))
        slots_free = max(0, max_open_positions - len(open_positions))
        admitted = candidates[:slots_free]
        skipped_portfolio_cap += max(0, len(candidates) - len(admitted))

        for score, sym, trade_dir, idx, row_series in admitted:
            st = symbol_states[sym]
            bar = st["bars"][idx]
            entry_price = float(bar.close)
            atr_14 = float(row_series["atr_14"])
            sl_distance = max(atr_sl_mult * atr_14, 1e-6)
            if trade_dir == "BUY":
                stop_loss = round(entry_price - sl_distance, 5)
                take_profit_1 = round(entry_price + sl_distance * rr_target, 5)
                dir_exit_ts = st["exit_long_ts"]
            else:
                stop_loss = round(entry_price + sl_distance, 5)
                take_profit_1 = round(entry_price - sl_distance * rr_target, 5)
                dir_exit_ts = st["exit_short_ts"]

            rec = SignalRecord(
                signal_time=bar.timestamp,
                direction=trade_dir,
                tier="A",
                session=str(st["session_ids"][idx]),
                entry_mode="market",
                crt_entry=entry_price,
                stop_loss=stop_loss,
                take_profit_1=take_profit_1,
                take_profit_2=take_profit_1,
                risk_price=sl_distance,
                rr_planned=rr_target,
                score=score,
                signal_price=entry_price,
            )
            simulate_tf_outcome(
                rec,
                bars=st["bars"],
                signal_index=idx,
                exit_timestamps=dir_exit_ts,
                bar_delta=bar_delta,
                use_fixed_tp=True,
                use_dynamic_exit=True,
                spread=st["spread"],
                max_hold_bars=DEFAULT_MAX_HOLD_BARS,
                session_ids=st["session_ids"],
            )
            portfolio_records.append((sym, rec))
            if rec.filled and rec.exit_time is not None:
                st["active_exit_time"] = rec.exit_time
                st["last_exit_idx"] = st["ts_to_bar_idx"].get(
                    rec.exit_time, idx + rec.bars_held + 1
                )
                open_positions.append((sym, rec.exit_time))

    port_filled = [rec for (_, rec) in portfolio_records if rec.filled and rec.r_multiple is not None]
    port_start = min(st["eval_start_ts"] for st in symbol_states.values())
    port_end = max(st["bars"][-1].timestamp for st in symbol_states.values())
    port_weeks = max((port_end - port_start).total_seconds() / (7.0 * 86400.0), 1e-9)

    rs = [float(r.r_multiple) for r in port_filled]
    exit_times = [r.exit_time or r.signal_time for r in port_filled]
    clusters = [(r.fill_time or r.signal_time).date() for r in port_filled]
    core = compute_core_metrics(rs, exit_times)
    eq_stats = _compute_equity_stats(
        port_filled, initial_equity=initial_equity, risk_usd_per_r=risk_usd_per_r
    )
    ci_lo, ci_hi = day_cluster_bootstrap_ci(rs, clusters)
    t_stat = _compute_t_stat(rs)
    trades_per_week = len(port_filled) / port_weeks

    # 5 sequential walk-forward folds at portfolio level
    total_span = (port_end - port_start).total_seconds()
    folds = []
    positive_folds = 0
    for f in range(5):
        f_start = port_start + timedelta(seconds=total_span * (f / 5.0))
        f_end = port_start + timedelta(seconds=total_span * ((f + 1) / 5.0))
        f_recs = [
            r
            for r in port_filled
            if (f_start <= r.signal_time < f_end) or (f == 4 and r.signal_time == f_end)
        ]
        f_rs = [float(r.r_multiple) for r in f_recs]
        f_core = compute_core_metrics(f_rs, [r.exit_time or r.signal_time for r in f_recs])
        f_eq = _compute_equity_stats(
            f_recs, initial_equity=initial_equity, risk_usd_per_r=risk_usd_per_r
        )
        is_pos = bool(f_core["total_r"] and f_core["total_r"] > 0)
        if is_pos:
            positive_folds += 1
        folds.append(
            {
                "fold": f + 1,
                "start": f_start.date().isoformat(),
                "end": f_end.date().isoformat(),
                "trades": f_core["n"],
                "win_rate_pct": round(f_core["win_rate"] or 0.0, 2),
                "pf": round(f_eq.profit_factor_usd, 3),
                "expectancy_r": round(f_core["avg_r"] or 0.0, 4),
                "total_r": round(f_core["total_r"] or 0.0, 2),
                "positive": is_pos,
            }
        )

    # Daily return correlation matrix across symbols (solo strategy daily R)
    all_dates = sorted(
        {
            bar.timestamp.date()
            for st in symbol_states.values()
            for bar in st["bars"][st["eval_start_idx"] :]
        }
    )
    sym_names = [spec["symbol"] for spec in basket]
    daily_df = pd.DataFrame(
        {
            sym: [daily_returns_by_symbol[sym].get(d, 0.0) for d in all_dates]
            for sym in sym_names
        }
    )
    corr_df = daily_df.corr().fillna(0.0).round(3)
    corr_matrix = {
        row_sym: {col_sym: float(corr_df.loc[row_sym, col_sym]) for col_sym in sym_names}
        for row_sym in sym_names
    }

    passes_revised_gate = (
        trades_per_week >= PORTFOLIO_HARD_GATE_TRADES_WK
        and eq_stats.profit_factor_usd > PORTFOLIO_HARD_GATE_PF
        and eq_stats.max_drawdown_pct < PORTFOLIO_HARD_GATE_MAX_DD_PCT
        and ci_lo > 0.0
        and t_stat > PORTFOLIO_HARD_GATE_TSTAT
        and positive_folds >= 3
    )

    portfolio_summary = {
        "timeframe": timeframe,
        "strategy_mode": "shallow_bb_pullback",
        "exit_mode": "hybrid",
        "atr_sl_mult": atr_sl_mult,
        "rr_target": rr_target,
        "cooldown_bars": cooldown_bars,
        "max_open_positions": max_open_positions,
        "risk_per_trade_pct": risk_per_trade_pct,
        "risk_usd_per_r": risk_usd_per_r,
        "period_start": port_start.isoformat(),
        "period_end": port_end.isoformat(),
        "weeks": round(port_weeks, 2),
        "total_trades_filled": len(port_filled),
        "skipped_portfolio_cap": skipped_portfolio_cap,
        "trades_per_week": round(trades_per_week, 2),
        "win_rate_pct": round(core["win_rate"] or 0.0, 2),
        "profit_factor_usd": round(eq_stats.profit_factor_usd, 3),
        "profit_factor_r": round(core["profit_factor"] or 0.0, 3),
        "max_drawdown_pct": round(eq_stats.max_drawdown_pct, 2),
        "max_drawdown_r": round(core["max_drawdown_r"] or 0.0, 2),
        "total_r": round(core["total_r"] or 0.0, 2),
        "expectancy_r": round(core["avg_r"] or 0.0, 4),
        "t_stat": round(t_stat, 3),
        "day_cluster_bootstrap_95ci_r": [round(ci_lo, 4), round(ci_hi, 4)],
        "positive_folds": positive_folds,
        "walk_forward_folds": folds,
        "initial_equity_usd": initial_equity,
        "final_equity_usd": round(eq_stats.final_equity, 2),
        "total_return_pct": round(eq_stats.total_return_pct, 2),
        "passes_revised_hard_gate": passes_revised_gate,
    }

    return {
        "per_symbol": per_symbol_reports,
        "portfolio": portfolio_summary,
        "correlation_matrix": corr_matrix,
    }


def run_1h_comparison(
    *,
    symbol: str = SYMBOL,
    db_path: Optional[Path] = None,
    months: int = 12,
    spread: float = DEFAULT_ROUND_TRIP_SPREAD,
    atr_sl_mult: float = DEFAULT_1H_ATR_SL_MULT,
    cooldown_bars: int = DEFAULT_1H_COOLDOWN_BARS,
    single_position_only: bool = True,
    refresh_data: bool = False,
) -> List[Dict[str, Any]]:
    """Run Bi-Directional / Long-Only 1H configurations for one symbol."""
    resolved_db = db_path or default_cache_path(symbol, DEFAULT_TIMEFRAME)
    bars, eval_start_idx = load_twelvedata_candles(
        resolved_db,
        symbol=symbol,
        months=months,
        timeframe=DEFAULT_TIMEFRAME,
        refresh_data=refresh_data,
    )
    session_ids = assign_session_ids_for_tf(bars, _bar_delta(DEFAULT_TIMEFRAME), symbol=symbol)
    enriched_df = VwapRsiBbFeatureEnricher().enrich(bars, closed_only=True, dropna=True)
    is_gold = symbol.strip().upper().replace("/", "") == "XAUUSD"

    configs: List[Dict[str, Any]] = [
        {
            "label": f"1A-1H. VWAP Snap-Back ({'Long-Only' if is_gold else 'L+S'})",
            "strategy_mode": "vwap_scalp",
            "exit_mode": "fixed_rr",
            "allow_short": not is_gold,
            "rr_target": DEFAULT_1H_RR_TARGET,
        },
        {
            "label": f"2A-1H. Shallow BB Pullback ({'Long-Only' if is_gold else 'L+S'})",
            "strategy_mode": "shallow_bb_pullback",
            "exit_mode": "fixed_rr",
            "allow_short": not is_gold,
            "rr_target": DEFAULT_1H_RR_TARGET,
        },
        {
            "label": f"2C-1H. Shallow BB Hybrid ({'Long-Only' if is_gold else 'L+S'})",
            "strategy_mode": "shallow_bb_pullback",
            "exit_mode": "hybrid",
            "allow_short": not is_gold,
            "rr_target": DEFAULT_1H_RR_TARGET,
        },
    ]

    return [
        run_backtest(
            label=cfg["label"],
            bars=bars,
            enriched_df=enriched_df,
            eval_start_idx=eval_start_idx,
            session_ids=session_ids,
            symbol=symbol,
            timeframe=DEFAULT_TIMEFRAME,
            strategy_mode=cfg["strategy_mode"],
            exit_mode=cfg["exit_mode"],
            allow_short=cfg["allow_short"],
            rr_target=cfg["rr_target"],
            atr_sl_mult=atr_sl_mult,
            cooldown_bars=cooldown_bars,
            spread=spread,
            single_position_only=single_position_only,
        )
        for cfg in configs
    ]


def _print_comparison(reports: Sequence[Dict[str, Any]], title_suffix: str) -> None:
    first = reports[0]
    print("=" * 132)
    print(
        f"QUANVIEW 1H REPORT ({title_suffix}) — {first['symbol']} {first['timeframe']} | "
        f"SL={first['atr_sl_mult']}xATR | Cooldown={first['cooldown_bars']}bars | "
        f"Spread={first['spread_cost_round_trip']} | SingleSlot={first['single_position_only']}"
    )
    print(
        f"Window: {first['period_start'][:10]} -> {first['period_end'][:10]} "
        f"({first['weeks']:.1f} weeks | {first['bars_evaluated']:,} bars)"
    )
    print("=" * 132)
    header = (
        f"{'Configuration':<46} | {'Tr(L/S)':>11} | {'Tr/Wk':>5} | {'AvgSL':>7} | "
        f"{'Win%':>6} | {'PF($)':>6} | {'PF(R)':>6} | {'MaxDD%':>6} | {'TotalR':>7} | {'Gate'}"
    )
    print(header)
    print("-" * 132)
    for r in reports:
        gate = "PASS" if r["passes_hard_gate"] else "FAIL"
        tr_ls = f"{r['total_trades_filled']}({r['long_trades_filled']}/{r['short_trades_filled']})"
        print(
            f"{r['label']:<46} | {tr_ls:>11} | "
            f"{r['trades_per_week']:>5.2f} | {r['avg_sl_points']:>7} | "
            f"{r['win_rate_pct']:>5.2f}% | {r['profit_factor_usd']:>6.3f} | {r['profit_factor_r']:>6.3f} | "
            f"{r['max_drawdown_pct']:>5.2f}% | {r['total_r']:>+6.2f}R | {gate}"
        )
    print("=" * 132)


def _print_portfolio_report(bundle: Dict[str, Any], title_suffix: str) -> None:
    print("=" * 140)
    print(f"TRACK 2 MULTI-ASSET BREADTH REPORT ({title_suffix}) — Config 2C (1H, 2.0*ATR, 1:1.5 RR, Cooldown=2, $100/R = 1% Risk)")
    print("=" * 140)
    print(
        f"{'Symbol':<10} | {'Dir':<5} | {'Spread':>8} | {'Tr(L/S)':>11} | {'Tr/Wk':>5} | "
        f"{'Win%':>6} | {'PF($)':>6} | {'PF(R)':>6} | {'MaxDD%':>6} | {'Exp(R)':>8} | {'t-stat':>7} | {'TotalR':>7}"
    )
    print("-" * 140)
    for r in bundle["per_symbol"]:
        d = "L+S" if r["allow_short"] else "Long"
        tr_ls = f"{r['total_trades_filled']}({r['long_trades_filled']}/{r['short_trades_filled']})"
        print(
            f"{r['symbol']:<10} | {d:<5} | {r['spread_cost_round_trip']:>8.5g} | {tr_ls:>11} | "
            f"{r['trades_per_week']:>5.2f} | {r['win_rate_pct']:>5.2f}% | {r['profit_factor_usd']:>6.3f} | "
            f"{r['profit_factor_r']:>6.3f} | {r['max_drawdown_pct']:>5.2f}% | {r['avg_expectancy_r']:>+7.4f}R | "
            f"{r['t_stat']:>7.3f} | {r['total_r']:>+6.2f}R"
        )
    p = bundle["portfolio"]
    print("=" * 140)
    print(
        f"PORTFOLIO (MAX_OPEN_POSITIONS={p['max_open_positions']}, Per-Symbol Single-Slot, {p['period_start'][:10]}..{p['period_end'][:10]}, {p['weeks']:.1f}w):"
    )
    print(
        f"  Trades={p['total_trades_filled']} (cap skipped={p['skipped_portfolio_cap']}) | "
        f"Tr/Wk={p['trades_per_week']:.2f} | Win%={p['win_rate_pct']:.2f}% | "
        f"PF($)={p['profit_factor_usd']:.3f} | MaxDD={p['max_drawdown_pct']:.2f}% ({p['max_drawdown_r']:.2f}R)"
    )
    print(
        f"  TotalR={p['total_r']:+.2f}R | Exp={p['expectancy_r']:+.4f}R | t-stat={p['t_stat']:.3f} | "
        f"95% Day-Cluster CI={p['day_cluster_bootstrap_95ci_r']} | Positive Folds={p['positive_folds']}/5 | "
        f"REVISED GATE={'PASS' if p['passes_revised_hard_gate'] else 'FAIL'}"
    )
    print("\nWalk-Forward Folds (Portfolio):")
    for f in p["walk_forward_folds"]:
        print(
            f"  Fold {f['fold']} ({f['start']}..{f['end']}): n={f['trades']:3d} | "
            f"Win%={f['win_rate_pct']:5.2f}% | PF={f['pf']:5.3f} | Exp={f['expectancy_r']:+.4f}R | TotR={f['total_r']:+6.2f}R"
        )
    print("\nDaily Strategy Return Correlation Matrix:")
    syms = list(bundle["correlation_matrix"].keys())
    print("           " + " ".join(f"{s:>8}" for s in syms))
    for s1 in syms:
        row_vals = " ".join(f"{bundle['correlation_matrix'][s1][s2]:>8.3f}" for s2 in syms)
        print(f"{s1:<10} {row_vals}")
    print("=" * 140)


def main() -> None:
    parser = argparse.ArgumentParser(description="1H Twelve Data ATR Risk + Cooldown backtest.")
    parser.add_argument("--symbol", type=str, default=SYMBOL, help="Symbol for single-symbol mode")
    parser.add_argument("--months", type=int, default=12, help="Trailing months (84 or 0 for full history)")
    parser.add_argument("--spread", type=float, default=DEFAULT_ROUND_TRIP_SPREAD, help="Round-trip spread")
    parser.add_argument("--atr-sl-mult", type=float, default=DEFAULT_1H_ATR_SL_MULT, help="ATR SL multiplier")
    parser.add_argument("--cooldown-bars", type=int, default=DEFAULT_1H_COOLDOWN_BARS, help="Cooldown bars after exit")
    parser.add_argument("--db-path", type=Path, default=None, help="SQLite candle cache path")
    parser.add_argument("--refresh-data", action="store_true", help="Re-fetch Twelve Data windows")
    parser.add_argument("--basket", action="store_true", help="Run Track 2 multi-asset basket + portfolio")
    parser.add_argument("--save-json", type=Path, default=DEFAULT_REPORT_PATH, help="Output JSON report path")
    args = parser.parse_args()

    label = "Full 6.8y" if (args.months <= 0 or args.months >= 84) else f"{args.months}m"
    if args.basket:
        bundle = run_multi_asset_portfolio(
            months=args.months,
            atr_sl_mult=args.atr_sl_mult,
            cooldown_bars=args.cooldown_bars,
            refresh_data=args.refresh_data,
        )
        _print_portfolio_report(bundle, label)
        payload: Any = bundle
    else:
        reports = run_1h_comparison(
            symbol=args.symbol,
            db_path=args.db_path,
            months=args.months,
            spread=args.spread,
            atr_sl_mult=args.atr_sl_mult,
            cooldown_bars=args.cooldown_bars,
            single_position_only=True,
            refresh_data=args.refresh_data,
        )
        _print_comparison(reports, label)
        payload = reports

    args.save_json.parent.mkdir(parents=True, exist_ok=True)
    args.save_json.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(f"Saved JSON to: {args.save_json}")


if __name__ == "__main__":
    main()
