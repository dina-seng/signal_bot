"""Dynamic SMC Risk Engine backtest with a MINIMUM SL BUFFER (min 20 points).

Structure copied from ``backtest_fixed_gap.py`` so both models run on the SAME
cached 15m bars and the SAME signal population. The fixed 10/25 model is also
simulated here for a side-by-side comparison table at the end of the report.

Dynamic-buffered contract (mirrors the reverted live execution path):
  * Signal  : evaluate the REAL SMC strategy on every closed 15m bar; fire only
              when the strategy emits BUY/SELL with score >= DEFAULT_MIN_SCORE
              (60.0). The floor is read from smc_strategy.py, never re-implemented.
  * Entry   : signal bar's CLOSE, adjusted by half-spread exactly like live:
              BUY = round(close + 0.5*pip_size, 5); SELL = round(close - 0.5*pip_size, 5).
  * SL      : the LIVE ``RiskEngine.resolve_levels`` on the same 15m candles:
              nearest confirmed swing low/high + 0.5*ATR(14) buffer, then the
              ``MIN_SL_POINTS`` floor (20 price points) and the engine's 25-point
              cap. A structural stop 1 point from entry is WIDENED to 20 points
              (Option A) instead of being instantly stopped out by spread/chop.
  * TP      : dynamic 1:3 from the final SL distance (``settings.MIN_RR_TP1``).
  * Lot     : FIXED 0.01, contract size 100 (Exness XAU spec) -> $1.00 per
              0.01 lot per 1.00 price point. Loss = 20-25 x $1, target = 3x that.
  * Resolve : scan SUBSEQUENT bars' High/Low. BUY: SL if Low<=SL, TP if High>=TP.
              SELL mirrors. BOTH in one bar -> SL wins (conservative, like live).
  * Slots   : one open trade at a time; overlapping signals skipped and counted.
  * Dedup   : opportunity_key = "<symbol>_1h_<DIR>_<last closed 1h bar ts>"
              (same convention as smc_baseline_v2 / smc_replay.py).
  * Costs   : half-spread embedded in entry, NO extra slippage/commission.

Data contract (honesty guard):
  * Reuses the exact same 15m XAU/USD cache and signal checkpoints as
    ``backtest_fixed_gap.py`` (2020-01-01 -> now), so the comparison is fair.
  * Missing windows only are fetched on re-runs; errors/empty windows are marked
    so the provider is not hammered.
  * If the provider cannot reach the requested start, the run starts at the
    EARLIEST bar actually returned and prints a loud warning. NO fabrication,
    interpolation, or padding of bars. True bar count and date span are reported.

Usage
-----
    cd server
    python scripts/backtest_dynamic_buffered.py
    python scripts/backtest_dynamic_buffered.py --max-months 3   # smoke test
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import logging
import math
import sqlite3
import sys
from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

# Windows consoles default to cp1252; force UTF-8 so the required warning glyph prints.
try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except (AttributeError, ValueError):
    pass

REPO_ROOT = Path(__file__).resolve().parents[3]
SERVER_ROOT = REPO_ROOT / "server"
for _p in (str(SERVER_ROOT), str(SERVER_ROOT / "scripts")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import httpx  # noqa: E402

from app.core.config import settings  # noqa: E402
from app.schemas.candle import CandleCreate  # noqa: E402
from app.schemas.signal import SignalDirection  # noqa: E402
from app.services.market_data.calendar import filter_open_market_candles  # noqa: E402
from app.services.market_data.resample import resample_ohlc  # noqa: E402
from app.services.market_data.twelvedata_provider import TwelveDataProvider  # noqa: E402
from app.services.paper_trading.broker_spec import get_broker_spec  # noqa: E402
# Import the LIVE constants and the LIVE level helper: this is the exact mirror.
from app.services.paper_trading.order_executor import (  # noqa: E402
    FIXED_LOT_SIZE,
    FIXED_SL_GAP,
    FIXED_TP_GAP,
    fixed_gap_levels,
)
from app.services.signals.confluence_engine import ConfluenceEngine  # noqa: E402
# The LIVE level resolver and the LIVE minimum buffer are imported, not copied.
from app.services.signals.risk_engine import (  # noqa: E402
    MIN_SL_POINTS,
    RiskEngine,
)
from app.services.strategies.smc_strategy import (  # noqa: E402
    DEFAULT_MIN_SCORE,
    SMCStrategy,
)

# The production strategy logs one line per rejected pillar per bar. Keep the
# backtest console clean; genuine failures still surface as exceptions/counts.
logging.getLogger("forex_signal_bot").setLevel(logging.CRITICAL)

SYMBOL = "XAU/USD"
PRIMARY_TIMEFRAME = "1h"
TF_15M = timedelta(minutes=15)
TF_1H = timedelta(hours=1)
TF_4H = timedelta(hours=4)

# Same cache / signal checkpoints as backtest_fixed_gap.py: identical bars and
# identical signal population for a like-for-like execution-model comparison.
DEFAULT_CACHE_DB = SERVER_ROOT / "data" / "xauusd_15m_fixed_gap_cache.sqlite3"
DEFAULT_CKPT_DIR = SERVER_ROOT / "data" / "fixed_gap_signal_checkpoints"
DEFAULT_REPORT = REPO_ROOT / "reports" / "dynamic_buffered" / "november_2026_1000_report.txt"

WINDOW_DAYS = 45          # 45d * 96 bars/day = 4,320 bars < provider outputsize cap (5,000)
MAX_SPLIT_DEPTH = 6       # bisect an errored window down to ~0.7 days to find the true edge
WARMUP_BARS = 100         # indicator warm-up; signals before this are not evaluated
MAX_FETCH_LIMIT = 5000

YEARS = list(range(2020, 2027))

# One-month run: November 2026, $1,000 starting balance. Execution geometry is
# unchanged (min 20pt SL / 25pt cap, 3:1 TP, 0.01 lot, contract 100).
START = datetime(2026, 11, 1, tzinfo=timezone.utc)
END = datetime(2026, 12, 1, tzinfo=timezone.utc)
STARTING_BALANCE = 1000.00
DEFAULT_START_BALANCE = STARTING_BALANCE


# ---------------------------------------------------------------------------
# Data cache
# ---------------------------------------------------------------------------
def _ts_key(dt: datetime) -> int:
    return int(dt.timestamp())


def _init_cache(conn: sqlite3.Connection) -> None:
    conn.execute(
        """CREATE TABLE IF NOT EXISTS candles (
               ts      INTEGER PRIMARY KEY,
               open    REAL NOT NULL,
               high    REAL NOT NULL,
               low     REAL NOT NULL,
               close   REAL NOT NULL,
               volume  REAL NOT NULL
           )"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS fetched_windows (
               window_start INTEGER PRIMARY KEY,
               window_end   INTEGER NOT NULL,
               bars         INTEGER NOT NULL,
               fetched_at   TEXT NOT NULL,
               error        TEXT
           )"""
    )
    conn.commit()


def _load_cached_bars(conn: sqlite3.Connection) -> List[CandleCreate]:
    rows = conn.execute(
        "SELECT ts, open, high, low, close, volume FROM candles ORDER BY ts"
    ).fetchall()
    bars: List[CandleCreate] = []
    for ts, o, h, l, c, v in rows:
        if not (h >= max(o, c) and l <= min(o, c) and h >= l and min(o, h, l, c) > 0):
            continue  # defensive: never trust a corrupt cache row
        bars.append(
            CandleCreate(
                symbol=SYMBOL,
                timeframe="15m",
                timestamp=datetime.fromtimestamp(ts, tz=timezone.utc),
                open=o, high=h, low=l, close=c, volume=v,
                source="twelvedata",
            )
        )
    return bars


async def _fetch_window_recursive(
    conn: sqlite3.Connection,
    provider: TwelveDataProvider,
    start: datetime,
    end: datetime,
    depth: int,
) -> Tuple[int, str]:
    """Fetch one window, bisecting on provider errors to locate the true data edge."""
    try:
        candles = await provider.fetch_candles(
            SYMBOL, "15m", start_time=start, end_time=end,
            limit=MAX_FETCH_LIMIT, drop_unclosed=True,
        )
    except Exception as exc:  # provider raises on HTTP 200 status=error too
        msg = str(exc)
        if "No data is available" in msg and depth < MAX_SPLIT_DEPTH:
            mid = start + (end - start) / 2
            n1, e1 = await _fetch_window_recursive(conn, provider, start, mid, depth + 1)
            n2, e2 = await _fetch_window_recursive(conn, provider, mid, end, depth + 1)
            return n1 + n2, " | ".join(x for x in (e1, e2) if x)
        return 0, msg[:240]

    if not candles:
        return 0, "empty response"

    rows = [
        (_ts_key(c.timestamp), c.open, c.high, c.low, c.close, c.volume)
        for c in candles
    ]
    conn.executemany(
        "INSERT OR IGNORE INTO candles (ts, open, high, low, close, volume) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        rows,
    )
    conn.commit()
    return len(candles), ""


@dataclass
class FetchStats:
    windows: int = 0
    bars: int = 0
    empty_windows: int = 0
    errors: int = 0


async def fetch_missing(
    conn: sqlite3.Connection,
    provider: TwelveDataProvider,
    start: datetime,
    end: datetime,
    window_days: int,
    refresh: bool,
) -> FetchStats:
    stat = FetchStats()
    windows: List[Tuple[datetime, datetime]] = []
    cur = start
    while cur < end:
        nxt = min(cur + timedelta(days=window_days), end)
        windows.append((cur, nxt))
        cur = nxt

    done = {r[0]: r[1] for r in conn.execute(
        "SELECT window_start, bars FROM fetched_windows"
    ).fetchall()}
    todo = [w for w in windows if refresh or _ts_key(w[0]) not in done]
    print(f"[data] {len(windows)} window(s) requested, {len(todo)} need fetching "
          f"({'REFRESH forced' if refresh else 'cached windows reused'}).")

    for number, (w_start, w_end) in enumerate(todo, 1):
        count, err = await _fetch_window_recursive(conn, provider, w_start, w_end, 0)
        conn.execute(
            "INSERT OR REPLACE INTO fetched_windows "
            "(window_start, window_end, bars, fetched_at, error) VALUES (?, ?, ?, ?, ?)",
            (
                _ts_key(w_start), _ts_key(w_end), count,
                datetime.now(timezone.utc).isoformat(), err or None,
            ),
        )
        conn.commit()
        stat.windows += 1
        stat.bars += count
        if not count:
            if err:
                stat.errors += 1
            else:
                stat.empty_windows += 1
        print(
            f"[data] {number:>3}/{len(todo)} {w_start:%Y-%m-%d}..{w_end:%Y-%m-%d}: "
            f"{count:>5} bars{'  (empty: ' + err[:60] + ')' if err else ''}",
            flush=True,
        )
    return stat


# ---------------------------------------------------------------------------
# Signal generation (REAL SMC strategy, bar-by-bar, zero lookahead)
# ---------------------------------------------------------------------------
def _strategy_hash() -> str:
    paths = [
        SERVER_ROOT / "app/services/strategies/smc_strategy.py",
        SERVER_ROOT / "app/services/signals/evaluators.py",
        SERVER_ROOT / "app/services/signals/confluence_engine.py",
        SERVER_ROOT / "app/services/structure/ltf_confirmation.py",
    ]
    h = hashlib.sha256()
    for p in paths:
        h.update(p.read_bytes())
    return h.hexdigest()[:16]


@dataclass
class Signal:
    index: int
    decision_time: datetime
    direction: str
    score: float
    close: float
    opportunity_key: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "index": self.index,
            "decision_time": self.decision_time.isoformat(),
            "direction": self.direction,
            "score": self.score,
            "close": self.close,
            "opportunity_key": self.opportunity_key,
        }

    @staticmethod
    def from_dict(d: Dict[str, Any]) -> "Signal":
        return Signal(
            index=int(d["index"]),
            decision_time=datetime.fromisoformat(d["decision_time"]),
            direction=str(d["direction"]),
            score=float(d["score"]),
            close=float(d["close"]),
            opportunity_key=str(d["opportunity_key"]),
        )


def _opportunity_key(symbol: str, timeframe: str, direction: str,
                     primary: Sequence[Any]) -> str:
    """smc_baseline_v2 convention: last closed primary candle timestamp."""
    bucket = primary[-1].timestamp.isoformat() if primary else "0"
    return f"{symbol}_{timeframe}_{direction}_{bucket}"


def generate_signals_for_month(
    bars: Sequence[CandleCreate],
    bar_close: Sequence[datetime],
    c1h: Sequence[CandleCreate],
    c1h_close: Sequence[datetime],
    c4h: Sequence[CandleCreate],
    c4h_close: Sequence[datetime],
    month: str,
    engine: ConfluenceEngine,
    smc: SMCStrategy,
    symbol: str,
    min_score: float,
) -> Tuple[List[Signal], int, int]:
    """Run the production analysis path at every closed 15m bar in ``month``."""
    smc_threshold = float(smc._min_score_threshold)
    floor = max(min_score, smc_threshold)
    out: List[Signal] = []
    evaluated = 0
    errors = 0
    for i in range(WARMUP_BARS, len(bars)):
        if f"{bars[i].timestamp.year:04d}-{bars[i].timestamp.month:02d}" != month:
            continue
        decision_time = bar_close[i]

        # Only candles knowable at this decision instant (zero lookahead).
        n15 = bisect_right(bar_close, decision_time)
        n1h = bisect_right(c1h_close, decision_time)
        n4h = bisect_right(c4h_close, decision_time)
        c15 = list(bars[max(0, n15 - 200):n15])
        primary = list(c1h[max(0, n1h - 200):n1h])
        ht_c4h = list(c4h[max(0, n4h - 100):n4h])
        if len(primary) < 20 or len(c15) < 50:
            continue

        evaluated += 1
        try:
            structure, indicators, mtf = engine._prepare_market_data(
                symbol=symbol, timeframe=PRIMARY_TIMEFRAME,
                c_prim=primary, c_4h=ht_c4h, c_15m=c15,
            )
            result = smc.analyze(
                symbol=symbol, timeframe=PRIMARY_TIMEFRAME,
                candles=primary, indicators=indicators, structure=structure,
                mtf=mtf, candles_15m=c15,
            )
        except Exception:
            errors += 1
            continue

        if result.direction not in (SignalDirection.BUY, SignalDirection.SELL):
            continue
        score = float(result.score)
        if score < floor:  # explicit floor; strategy already enforces >= 60
            continue

        out.append(
            Signal(
                index=i,
                decision_time=decision_time,
                direction=result.direction.value,
                score=score,
                close=float(bars[i].close),  # ENTRY = the signal 15m bar's CLOSE
                opportunity_key=_opportunity_key(
                    symbol, PRIMARY_TIMEFRAME, result.direction.value, primary
                ),
            )
        )
    return out, evaluated, errors


def load_or_compute_signals(
    bars: Sequence[CandleCreate],
    no_resume: bool,
    ckpt_dir: Path,
    max_months: Optional[int],
) -> Tuple[List[Signal], int, int, int, bool]:
    """Monthly checkpoints so long runs can resume; returns (signals, evaluated, errors, months, resumed)."""
    ckpt_dir.mkdir(parents=True, exist_ok=True)
    provenance = {
        "symbol": SYMBOL,
        "timeframe": "15m",
        "primary": PRIMARY_TIMEFRAME,
        "min_score": DEFAULT_MIN_SCORE,
        "warmup_bars": WARMUP_BARS,
        "strategy_hash": _strategy_hash(),
        "first_bar": bars[0].timestamp.isoformat() if bars else "",
        "last_bar": bars[-1].timestamp.isoformat() if bars else "",
        "n_bars": len(bars),
    }
    months = sorted({f"{b.timestamp.year:04d}-{b.timestamp.month:02d}" for b in bars})
    if max_months is not None:
        months = months[:max_months]

    c1h, c1h_close, c4h, c4h_close = (
        resample_ohlc(list(bars), "1h", calendar_aware=True),
        [],
        resample_ohlc(list(bars), "4h", calendar_aware=True),
        [],
    )
    c1h_close = [c.timestamp + TF_1H for c in c1h]
    c4h_close = [c.timestamp + TF_4H for c in c4h]
    bar_close = [b.timestamp + TF_15M for b in bars]

    engine = ConfluenceEngine()
    smc = SMCStrategy()
    all_signals: List[Signal] = []
    evaluated_total = 0
    errors_total = 0
    resumed = False

    for month in months:
        path = ckpt_dir / f"{month}.json"
        if path.exists() and not no_resume:
            payload = json.loads(path.read_text(encoding="utf-8"))
            if payload.get("provenance") == provenance:
                sigs = [Signal.from_dict(d) for d in payload.get("signals", [])]
                all_signals.extend(sigs)
                evaluated_total += int(payload.get("evaluated", 0))
                errors_total += int(payload.get("errors", 0))
                resumed = True
                print(f"[signal] {month}: {len(sigs):>4} signal bar(s) (cached)", flush=True)
                continue
        sigs, evaluated, errors = generate_signals_for_month(
            bars, bar_close, c1h, c1h_close, c4h, c4h_close,
            month, engine, smc, SYMBOL, DEFAULT_MIN_SCORE,
        )
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(
            json.dumps({
                "month": month,
                "schema_version": "v1",
                "provenance": provenance,
                "evaluated": evaluated,
                "errors": errors,
                "signals": [s.to_dict() for s in sigs],
            }),
            encoding="utf-8",
        )
        tmp.replace(path)
        all_signals.extend(sigs)
        evaluated_total += evaluated
        errors_total += errors
        print(
            f"[signal] {month}: {evaluated:>5} bars evaluated, {len(sigs):>4} signal bar(s), "
            f"{errors} error(s) (computed)",
            flush=True,
        )

    all_signals.sort(key=lambda s: s.index)
    return all_signals, evaluated_total, errors_total, len(months), resumed


# ---------------------------------------------------------------------------
# FIXED-GAP execution simulation (exact live mirror)
# ---------------------------------------------------------------------------
@dataclass
class Trade:
    signal_index: int
    decision_time: datetime
    exit_time: datetime
    year: int
    direction: str
    score: float
    entry: float
    sl: float
    tp: float
    exit_reason: str
    pnl: float
    opportunity_key: str


@dataclass
class SimResult:
    trades: List[Trade]
    qualifying_bars: int
    dedup_skips: int
    slot_skips: int
    open_at_end: int


def simulate_fixed_gap(
    signals: Sequence[Signal],
    bars: Sequence[CandleCreate],
    half_spread: float,
    usd_per_price_point: float,
) -> SimResult:
    """One open slot; fixed SL/TP from fill; same-bar SL priority; no time exit."""
    seen: set[str] = set()
    distinct: List[Signal] = []
    dedup_skips = 0
    for sig in signals:
        if sig.opportunity_key in seen:
            dedup_skips += 1
            continue
        seen.add(sig.opportunity_key)
        distinct.append(sig)

    trades: List[Trade] = []
    slot_skips = 0
    open_at_end = 0
    slot_busy_until = -1  # candle index through which the single slot is occupied

    n = len(bars)
    for sig in distinct:
        if sig.index <= slot_busy_until:
            slot_skips += 1
            continue

        is_buy = sig.direction == "BUY"
        # Entry: signal candle CLOSE + half-spread, rounded exactly like live.
        entry = round(sig.close + half_spread, 5) if is_buy else round(sig.close - half_spread, 5)
        sl, tp = fixed_gap_levels(SignalDirection.BUY if is_buy else SignalDirection.SELL, entry)

        exit_idx: Optional[int] = None
        exit_reason = ""
        for k in range(sig.index + 1, n):
            bar = bars[k]
            hit_sl = bar.low <= sl if is_buy else bar.high >= sl
            hit_tp = bar.high >= tp if is_buy else bar.low <= tp
            if hit_sl:                      # SL takes priority on same-bar ambiguity
                exit_idx, exit_reason = k, "SL"
                break
            if hit_tp:
                exit_idx, exit_reason = k, "TP"
                break

        if exit_idx is None:
            # Still open when data ends: live would still hold it. Exclude from
            # realised PnL rather than fabricate an exit price.
            open_at_end += 1
            slot_busy_until = n - 1
            continue

        exit_price = tp if exit_reason == "TP" else sl
        price_points = (exit_price - entry) if is_buy else (entry - exit_price)
        pnl = price_points * usd_per_price_point
        trades.append(
            Trade(
                signal_index=sig.index,
                decision_time=sig.decision_time,
                exit_time=bars[exit_idx].timestamp + TF_15M,
                year=sig.decision_time.year,
                direction=sig.direction,
                score=sig.score,
                entry=entry,
                sl=sl,
                tp=tp,
                exit_reason=exit_reason,
                pnl=pnl,
                opportunity_key=sig.opportunity_key,
            )
        )
        slot_busy_until = exit_idx

    return SimResult(
        trades=trades,
        qualifying_bars=len(signals),
        dedup_skips=dedup_skips,
        slot_skips=slot_skips,
        open_at_end=open_at_end,
    )


# ---------------------------------------------------------------------------
# DYNAMIC-BUFFERED execution simulation (exact reverted live mirror)
# ---------------------------------------------------------------------------
@dataclass
class DynamicTrade(Trade):
    """A fixed-model trade plus the structural SL provenance."""

    structural_sl: float = 0.0     # level before the floor/cap
    sl_distance: float = 0.0       # FINAL buffered distance used for PnL
    tp_distance: float = 0.0
    widened: bool = False          # True when the 20-point floor was applied
    source: str = ""


def simulate_dynamic_buffered(
    signals: Sequence[Signal],
    bars: Sequence[CandleCreate],
    half_spread: float,
    usd_per_price_point: float,
) -> SimResult:
    """One slot; LIVE RiskEngine structural SL + 20pt buffer; dynamic 1:3 TP.

    No lookahead: the resolver sees only the 15m candles up to and including
    the signal bar (identical window to signal generation). Exit resolution,
    dedup and slot rules are identical to ``simulate_fixed_gap``.
    """
    engine = RiskEngine(rr_multiple=float(settings.MIN_RR_TP1))
    seen: set[str] = set()
    distinct: List[Signal] = []
    dedup_skips = 0
    for sig in signals:
        if sig.opportunity_key in seen:
            dedup_skips += 1
            continue
        seen.add(sig.opportunity_key)
        distinct.append(sig)

    trades: List[Trade] = []
    slot_skips = 0
    open_at_end = 0
    slot_busy_until = -1
    n = len(bars)

    for sig in distinct:
        if sig.index <= slot_busy_until:
            slot_skips += 1
            continue

        is_buy = sig.direction == "BUY"
        side = SignalDirection.BUY if is_buy else SignalDirection.SELL
        # Fill price: signal candle CLOSE +/- half-spread, rounded exactly like
        # order_executor.execute_order.
        entry = round(sig.close + half_spread, 5) if is_buy else round(sig.close - half_spread, 5)

        # Structural stop from the LIVE Risk Engine on the SAME 15m data the
        # signal engine used (entry = signal close, no spread adjustment).
        c15 = bars[max(0, sig.index - 200):sig.index + 1]
        levels = engine.resolve_levels(
            symbol=SYMBOL,
            direction=side,
            entry_price=sig.close,
            timeframe="15m",
            candles=c15,
        )
        # Execution re-checks the buffer against the ACTUAL fill price, so a
        # structural stop 1 point away is widened to exactly MIN_SL_POINTS.
        sl, sl_distance, widened = RiskEngine.apply_min_sl_buffer(
            side, entry, levels.stop_loss, symbol=SYMBOL
        )
        tp_distance = round(sl_distance * float(settings.MIN_RR_TP1), 5)
        tp = round(
            entry + tp_distance if is_buy else entry - tp_distance, 5
        )

        exit_idx: Optional[int] = None
        exit_reason = ""
        for k in range(sig.index + 1, n):
            bar = bars[k]
            hit_sl = bar.low <= sl if is_buy else bar.high >= sl
            hit_tp = bar.high >= tp if is_buy else bar.low <= tp
            if hit_sl:                      # SL priority on same-bar ambiguity
                exit_idx, exit_reason = k, "SL"
                break
            if hit_tp:
                exit_idx, exit_reason = k, "TP"
                break

        if exit_idx is None:
            open_at_end += 1
            slot_busy_until = n - 1
            continue

        exit_price = tp if exit_reason == "TP" else sl
        price_points = (exit_price - entry) if is_buy else (entry - exit_price)
        pnl = price_points * usd_per_price_point
        trades.append(
            DynamicTrade(
                signal_index=sig.index,
                decision_time=sig.decision_time,
                exit_time=bars[exit_idx].timestamp + TF_15M,
                year=sig.decision_time.year,
                direction=sig.direction,
                score=sig.score,
                entry=entry,
                sl=sl,
                tp=tp,
                exit_reason=exit_reason,
                pnl=pnl,
                opportunity_key=sig.opportunity_key,
                structural_sl=levels.structural_sl or levels.stop_loss,
                sl_distance=sl_distance,
                tp_distance=tp_distance,
                widened=widened or levels.sl_widened,
                source=levels.source,
            )
        )
        slot_busy_until = exit_idx

    return SimResult(
        trades=trades,
        qualifying_bars=len(signals),
        dedup_skips=dedup_skips,
        slot_skips=slot_skips,
        open_at_end=open_at_end,
    )


# ---------------------------------------------------------------------------
# Metrics & report
# ---------------------------------------------------------------------------
def compute_metrics(trades: Sequence[Trade], cost: float,
                    start_balance: float) -> Dict[str, Any]:
    pnls = [t.pnl - cost for t in trades]
    n = len(pnls)
    if n == 0:
        return {
            "n": 0, "wins": 0, "win_rate": None, "net": 0.0, "pf": None,
            "max_dd": 0.0, "max_dd_pct": 0.0, "expectancy": None,
            "avg_win": None, "avg_loss": None, "gross_profit": 0.0,
            "gross_loss": 0.0,
        }
    wins = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p <= 0]
    gross_profit = sum(wins)
    gross_loss = -sum(losses)
    pf = (gross_profit / gross_loss) if gross_loss > 0 else math.inf
    equity = start_balance
    peak = equity
    max_dd = 0.0
    max_dd_pct = 0.0
    for p in pnls:
        equity += p
        peak = max(peak, equity)
        dd = peak - equity
        if dd > max_dd:
            max_dd = dd
            max_dd_pct = (100.0 * dd / peak) if peak > 0 else 0.0
    return {
        "n": n,
        "wins": len(wins),
        "win_rate": 100.0 * len(wins) / n,
        "net": sum(pnls),
        "pf": pf,
        "max_dd": max_dd,
        "max_dd_pct": max_dd_pct,
        "expectancy": sum(pnls) / n,
        "avg_win": (gross_profit / len(wins)) if wins else 0.0,
        "avg_loss": (gross_loss / len(losses)) if losses else 0.0,
        "gross_profit": gross_profit,
        "gross_loss": gross_loss,
    }


def _fmt_num(v: Optional[float], digits: int = 2) -> str:
    if v is None:
        return "n/a"
    if isinstance(v, float) and math.isinf(v):
        return "inf"
    return f"{v:,.{digits}f}"


def build_report(
    args: argparse.Namespace,
    bars: Sequence[CandleCreate],
    fetch: FetchStats,
    requested_start: datetime,
    requested_end: datetime,
    fixed_sim: SimResult,
    dyn_sim: SimResult,
    evaluated: int,
    eval_errors: int,
    months_computed: int,
    resumed: bool,
    half_spread: float,
    usd_per_price_point: float,
    start_balance: float,
) -> str:
    first = bars[0].timestamp
    last = bars[-1].timestamp
    dyn = compute_metrics(dyn_sim.trades, 0.0, start_balance)
    fixed = compute_metrics(fixed_sim.trades, 0.0, start_balance)
    break_even_dyn = 100.0 / (1.0 + float(settings.MIN_RR_TP1))
    break_even_fixed = 100.0 / (1.0 + FIXED_TP_GAP / FIXED_SL_GAP)

    L: List[str] = []
    add = L.append
    add("=" * 88)
    add("DYNAMIC SMC BACKTEST - MINIMUM SL BUFFER (MIN_SL_POINTS = 20.0)")
    add("=" * 88)
    add("EXECUTION MODEL (levels imported from the LIVE RiskEngine, not re-implemented)")
    add(f"  Signal  : REAL SMCStrategy.analyze on each closed 15m bar; BUY/SELL only, "
        f"score >= {DEFAULT_MIN_SCORE:.1f} (DEFAULT_MIN_SCORE). SAME signals as the fixed model.")
    add(f"  Entry   : signal 15m CLOSE +/- half-spread (0.5 x pip_size = {half_spread:.2f}) "
        f"-> round(..., 5), same as order_executor.execute_order.")
    add("  SL      : LIVE RiskEngine.resolve_levels on 15m candles up to the signal bar: "
        "nearest swing low/high + 0.5*ATR(14).")
    add(f"            If structural SL distance < {MIN_SL_POINTS:.0f} points -> WIDEN to exactly "
        f"{MIN_SL_POINTS:.0f} points (Option A, never reject). Engine cap: 25 points.")
    add(f"  TP      : DYNAMIC {float(settings.MIN_RR_TP1):.1f}:1 from the final SL distance "
        "(settings.MIN_RR_TP1). No fixed 25-point target.")
    add(f"  Lot     : FIXED {FIXED_LOT_SIZE:.2f} x contract {int(usd_per_price_point / FIXED_LOT_SIZE)} "
        f"-> ${usd_per_price_point:.2f} per 1.00 price point "
        "=> typical risk $20-$25, reward $60-$75.")
    add("  Resolve : SUBSEQUENT bars' High/Low; BUY SL if Low<=SL / TP if High>=TP; SELL mirrored.")
    add("            BOTH hit in one candle -> SL priority (conservative, matches live).")
    add("  Slots   : ONE open trade at a time; overlapping signals skipped and counted.")
    add("  Dedup   : opportunity_key = XAU/USD_1h_<DIR>_<last closed 1h bar ts> "
        "(smc_baseline_v2 convention).")
    add("  Costs   : half-spread embedded in entry; NO extra slippage/commission.")
    add("")
    add("COVERAGE / HONESTY GUARD (shared cache + checkpoints with backtest_fixed_gap.py)")
    add(f"  Requested range   : {requested_start:%Y-%m-%d} -> {requested_end:%Y-%m-%d} UTC")
    add(f"  Actual range      : {first.isoformat()} -> {last.isoformat()}")
    add(f"  Total 15m bars    : {len(bars):,}")
    add(f"  Fetch this run    : {fetch.windows} window(s), {fetch.bars:,} new cached bars, "
        f"{fetch.empty_windows} empty, {fetch.errors} error(s).")
    if first.date() > requested_start.date():
        add(f"  ⚠️ Data coverage starts {first:%Y-%m-%d}, NOT 2020 — plan limit. "
            f"(requested {requested_start:%Y-%m-%d}; provider's earliest 15m bar is "
            f"{first.isoformat()}; no bars fabricated, interpolated or padded.)")
    else:
        add(f"  ✅ Full requested {requested_start:%Y-%m-%d} coverage confirmed.")
    if last.date() < requested_end.date():
        add(f"  ⚠️ Data coverage ENDS {last:%Y-%m-%d}, BEFORE the requested "
            f"{requested_end:%Y-%m-%d} boundary (month not finished / not yet cached). "
            f"Only real bars through {last.isoformat()} are used; nothing fabricated, "
            "interpolated or padded.")
    add(f"  Bars evaluated    : {evaluated:,} (warm-up {WARMUP_BARS} skipped; "
        f"{eval_errors} evaluation error(s); {months_computed} month(s), "
        f"{'resumed from cache' if resumed else 'computed fresh'}).")
    add(f"  Qualifying signals: {dyn_sim.qualifying_bars:,} signal bar(s) (score >= {DEFAULT_MIN_SCORE:.1f}).")
    add(f"  Distinct opps     : {dyn_sim.qualifying_bars - dyn_sim.dedup_skips:,} "
        f"(dedup skipped {dyn_sim.dedup_skips:,}).")
    add(f"  Trades taken      : dynamic {len(dyn_sim.trades):,} / fixed {len(fixed_sim.trades):,} "
        f"(single-slot skipped {dyn_sim.slot_skips:,} / {fixed_sim.slot_skips:,}; "
        f"{dyn_sim.open_at_end} still open at end of data).")
    add("")
    dts = [t.sl_distance for t in dyn_sim.trades if isinstance(t, DynamicTrade)]
    widened = sum(1 for t in dyn_sim.trades if isinstance(t, DynamicTrade) and t.widened)
    add("MINIMUM SL BUFFER DIAGNOSTICS")
    add(f"  Stops widened to {MIN_SL_POINTS:.0f}pt floor : {widened:,} / {len(dyn_sim.trades):,} "
        f"({100.0 * widened / max(1, len(dyn_sim.trades)):.1f}%).")
    if dts:
        add(f"  Final SL distance (points) min / avg / max : {min(dts):.2f} / "
            f"{sum(dts) / len(dts):.2f} / {max(dts):.2f}.")
    add("")
    add("HEADLINE - DYNAMIC BUFFERED MODEL (half-spread in entry, no extra cost)")
    add("  Total Trades | Win Rate % | Net PnL ($) | Profit Factor | Max Drawdown ($ / %) | "
        "Expectancy ($/trade) | Avg Win / Avg Loss")
    add(f"  {dyn['n']:>11,} | {_fmt_num(dyn['win_rate']):>10}% | {_fmt_num(dyn['net']):>12} | "
        f"{_fmt_num(dyn['pf']):>13} | {_fmt_num(dyn['max_dd']):>8} / {_fmt_num(dyn['max_dd_pct']):>6}% | "
        f"{_fmt_num(dyn['expectancy']):>19} | {_fmt_num(dyn['avg_win']):>8} / {_fmt_num(dyn['avg_loss']):>9}")
    add(f"  (gross profit ${_fmt_num(dyn['gross_profit'])} | gross loss ${_fmt_num(dyn['gross_loss'])} "
        f"| starting balance ${start_balance:,.2f} used only for drawdown %)")
    add("")
    add("=" * 88)
    add("COMPARISON: [Fixed 10/25 Model] vs [Dynamic Buffered Model (Min 20pt SL)]")
    add("=" * 88)
    add("  Model                                  | Trades | Win Rate |  Net PnL $ | "
        "Profit Factor | Max Drawdown $ (%)")
    add("  " + "-" * 104)
    add(f"  {'Fixed 10/25 Model':<38} | {fixed['n']:>6,} | {_fmt_num(fixed['win_rate']):>7}% | "
        f"{_fmt_num(fixed['net']):>11} | {_fmt_num(fixed['pf']):>12} | "
        f"{_fmt_num(fixed['max_dd']):>10} ({_fmt_num(fixed['max_dd_pct'])}%)")
    add(f"  {'Dynamic Buffered (Min 20pt SL)':<38} | {dyn['n']:>6,} | {_fmt_num(dyn['win_rate']):>7}% | "
        f"{_fmt_num(dyn['net']):>11} | {_fmt_num(dyn['pf']):>12} | "
        f"{_fmt_num(dyn['max_dd']):>10} ({_fmt_num(dyn['max_dd_pct'])}%)")
    add(f"  {'Delta (Dynamic - Fixed)':<38} | {dyn['n'] - fixed['n']:>+6,} | "
        f"{(dyn['win_rate'] or 0) - (fixed['win_rate'] or 0):>+7.2f}% | "
        f"{dyn['net'] - fixed['net']:>+11,.2f} | "
        f"{(dyn['pf'] or 0) - (fixed['pf'] or 0):>+12.2f} | "
        f"{dyn['max_dd'] - fixed['max_dd']:>+10,.2f}")
    add("  " + "-" * 104)
    add(f"  Break-even win rate: fixed 2.5:1 = {break_even_fixed:.2f}% | "
        f"dynamic {float(settings.MIN_RR_TP1):.1f}:1 = {break_even_dyn:.2f}%.")
    add("  NOTE: identical bar data, SMC signals and single-slot sequencing; only SL/TP "
        "geometry differs.")
    add("")
    add(f"STRESS - additional ${args.stress_cost:.2f} round-trip per trade "
        "(applied to both models' PnL)")
    stress_dyn = compute_metrics(dyn_sim.trades, args.stress_cost, start_balance)
    stress_fixed = compute_metrics(fixed_sim.trades, args.stress_cost, start_balance)
    add(f"  Fixed 10/25   : net ${_fmt_num(stress_fixed['net'])}, "
        f"win rate {_fmt_num(stress_fixed['win_rate'])}%, PF {_fmt_num(stress_fixed['pf'])}.")
    add(f"  Dynamic buffer: net ${_fmt_num(stress_dyn['net'])}, "
        f"win rate {_fmt_num(stress_dyn['win_rate'])}%, PF {_fmt_num(stress_dyn['pf'])}.")
    add("")
    add("YEAR-BY-YEAR - DYNAMIC BUFFERED (grouped by signal/decision year)")
    add("  Year | Trades | Wins | Win %   | Net PnL ($) | PF     | Expectancy | Avg Win | Avg Loss")
    add("  " + "-" * 94)
    by_year: Dict[int, List[Trade]] = defaultdict(list)
    for t in dyn_sim.trades:
        by_year[t.year].append(t)
    for year in YEARS:
        mt = compute_metrics(by_year.get(year, []), 0.0, start_balance)
        if mt["n"] == 0:
            add(f"  {year:>4} | {'-':>6} | {'-':>4} | {'-':>7} | {'-':>12} | {'-':>6} | "
                f"{'-':>10} | {'-':>8} | {'-':>9}")
            continue
        add(f"  {year:>4} | {mt['n']:>6,} | {mt['wins']:>4,} | {_fmt_num(mt['win_rate']):>7}% | "
            f"{_fmt_num(mt['net']):>12} | {_fmt_num(mt['pf']):>6} | "
            f"{_fmt_num(mt['expectancy']):>10} | {_fmt_num(mt['avg_win']):>8} | {_fmt_num(mt['avg_loss']):>9}")
    add("")
    add("VERDICT vs BREAK-EVEN WIN RATE")
    wr = dyn["win_rate"]
    if wr is None:
        add("  DYNAMIC: INCONCLUSIVE (no closed trades).")
    else:
        verdict = "PASS" if wr >= break_even_dyn else "FAIL"
        add(f"  DYNAMIC win rate = {wr:.2f}% -> {verdict} "
            f"({'at/above' if verdict == 'PASS' else 'below'} {break_even_dyn:.2f}% break-even).")
    add("=" * 88)
    return "\n".join(L)


def _entry_sl_example() -> str:
    e = 2000.00
    return f"{fixed_gap_levels(SignalDirection.BUY, e)[0]:.2f} (entry-{FIXED_SL_GAP:.2f})"


def _entry_tp_example() -> str:
    e = 2000.00
    return f"{fixed_gap_levels(SignalDirection.BUY, e)[1]:.2f} (entry+{FIXED_TP_GAP:.2f})"


# ---------------------------------------------------------------------------
# One-month equity report (trade-by-trade balance tracking)
# ---------------------------------------------------------------------------
def build_monthly_report(sim: SimResult, start_balance: float) -> str:
    """Monthly report with a running balance for every closed trade."""
    trades = list(sim.trades)
    wins = [t for t in trades if t.pnl > 0]
    losses = [t for t in trades if t.pnl <= 0]
    gross_profit = sum(t.pnl for t in wins)
    gross_loss = -sum(t.pnl for t in losses)
    net = sum(t.pnl for t in trades)
    ending = start_balance + net
    win_rate = (100.0 * len(wins) / len(trades)) if trades else None

    L: List[str] = []
    add = L.append
    add("=" * 100)
    add(f"{START.strftime('%B %Y').upper()} MONTHLY REPORT - DYNAMIC BUFFERED "
        "(min 20pt SL, 3:1 RR, 0.01 lot)")
    add("=" * 100)
    add(f"  Starting Balance: ${start_balance:,.2f}")
    add(f"  Total Trades: {len(trades):,}")
    add(f"  Wins / Losses: {len(wins):,} / {len(losses):,}")
    add(f"  Win Rate %: {_fmt_num(win_rate)}%")
    add(f"  Gross Profit $: ${gross_profit:,.2f}")
    add(f"  Gross Loss $: ${gross_loss:,.2f}")
    add(f"  Net PnL $: ${net:,.2f}")
    add(f"  Ending Balance: ${ending:,.2f}")

    balance = start_balance
    peak = balance
    max_dd = 0.0
    streak = 0
    longest_streak = 0
    log_lines: List[str] = []
    for number, t in enumerate(trades, 1):
        balance += t.pnl
        peak = max(peak, balance)
        max_dd = max(max_dd, peak - balance)
        if t.pnl <= 0:
            streak += 1
            longest_streak = max(longest_streak, streak)
        else:
            streak = 0
        log_lines.append(
            f"  {number:>4} | {t.decision_time.strftime('%Y-%m-%d %H:%M')} | "
            f"{t.direction:<4} | {t.entry:>9.2f} | {t.sl:>9.2f} | {t.tp:>9.2f} | "
            f"{'WIN' if t.pnl > 0 else 'LOSS':<4} | {t.pnl:>+9.2f} | ${balance:>+11,.2f}"
        )
    add(f"  Max Drawdown from peak ($): ${max_dd:,.2f}")
    add(f"  Longest losing streak: {longest_streak}")
    add("")
    add("TRADE-BY-TRADE LOG (date = signal/decision time, UTC; running balance after the trade)")
    add("    #  | Date / Time      | Dir  |     Entry |        SL |        TP | Outcome |     PnL $ | Running Balance")
    add("  " + "-" * 100)
    if log_lines:
        add("\n".join(log_lines))
    else:
        add(f"  (no closed trades in {START.strftime('%B %Y')})")
    add("=" * 100)
    add(f"*** ENDING BALANCE: ${ending:,.2f} ***")
    add("=" * 100)
    return "\n".join(L)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--cache-db", default=str(DEFAULT_CACHE_DB))
    p.add_argument("--ckpt-dir", default=str(DEFAULT_CKPT_DIR))
    p.add_argument("--out-file", default=str(DEFAULT_REPORT))
    p.add_argument("--start-date", default=START.strftime("%Y-%m-%d"))
    p.add_argument("--end-date", default=END.strftime("%Y-%m-%d"),
                   help="default: 2026-12-01, i.e. the November 2026 month boundary")
    p.add_argument("--window-days", type=int, default=WINDOW_DAYS)
    p.add_argument("--refresh-data", action="store_true",
                   help="re-fetch every window instead of reusing cached ranges")
    p.add_argument("--no-resume", action="store_true",
                   help="recompute signal checkpoints instead of reusing them")
    p.add_argument("--max-months", type=int, default=None,
                   help="debug only: process only the first N months")
    p.add_argument("--stress-cost", type=float, default=0.40,
                   help="extra round-trip cost ($) for the stress line")
    p.add_argument("--starting-balance", type=float, default=STARTING_BALANCE,
                   help="account balance used for the monthly equity curve (default: $1,000.00)")
    return p.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv)
    requested_start = datetime.strptime(args.start_date, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    requested_end = (
        datetime.strptime(args.end_date, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        if args.end_date else datetime.now(timezone.utc)
    )

    print(f"[*] DYNAMIC SMC BACKTEST - {START.strftime('%B %Y').upper()} "
          f"(${STARTING_BALANCE:.2f} start) - starting", flush=True)
    print(f"[*] Requested range: {requested_start.isoformat()} -> {requested_end.isoformat()}", flush=True)

    cache_db = Path(args.cache_db)
    cache_db.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(cache_db))
    _init_cache(conn)

    # Reuse the existing 2020-2026 cache when it already covers the requested
    # month: no network call, no fabricated bars.
    cached = _load_cached_bars(conn)
    # No provider call when the cache starts at/before the requested month and
    # either reaches its end or the requested end is in the future (there are
    # no bars to fetch beyond "now"). Any shortfall is reported, never padded.
    if cached and cached[0].timestamp <= requested_start and (
        cached[-1].timestamp >= requested_end
        or requested_end > datetime.now(timezone.utc)
    ):
        print(f"[data] cached 15m bars through {cached[-1].timestamp.isoformat()} "
              "reuse as-is; no provider fetch (future window / full coverage).",
              flush=True)
        fetch = FetchStats()
    else:
        client = httpx.AsyncClient(timeout=30.0)
        provider = TwelveDataProvider(http_client=client)

        async def _run_fetch() -> FetchStats:
            try:
                return await fetch_missing(
                    conn, provider, requested_start, requested_end,
                    args.window_days, args.refresh_data,
                )
            finally:
                await client.aclose()

        fetch = asyncio.run(_run_fetch())

    bars = _load_cached_bars(conn)
    conn.close()
    if not bars:
        print("FATAL: no cached XAU/USD 15m bars available; cannot backtest.", file=sys.stderr)
        return 2
    bars = filter_open_market_candles(bars)
    if not bars:
        print("FATAL: all cached bars were filtered out by the market calendar.", file=sys.stderr)
        return 2

    usd_per_price_point = FIXED_LOT_SIZE * float(get_broker_spec(settings.BROKER_SPEC).contract_size)
    pip_size = RiskEngine.get_pip_size(SYMBOL)
    half_spread = 0.5 * pip_size
    print(f"[*] Bars loaded: {len(bars):,} "
          f"({bars[0].timestamp.isoformat()} -> {bars[-1].timestamp.isoformat()})", flush=True)
    print(f"[*] pip_size={pip_size:.2f} -> half_spread={half_spread:.2f}; "
          f"${usd_per_price_point:.2f} per 1.00 price point at {FIXED_LOT_SIZE:.2f} lot", flush=True)

    signals, evaluated, eval_errors, months, resumed = load_or_compute_signals(
        bars, args.no_resume, Path(args.ckpt_dir), args.max_months,
    )
    print(f"[*] Signals loaded from checkpoints: {sum(1 for _ in signals):,} signal bar(s)", flush=True)

    # Restrict the simulation to October 2026. Keep the full bar history so
    # indicator warm-up and the structural-SL lookback window stay identical to
    # the signal-generation path; only the EXIT horizon is capped at month end.
    month_end_idx = max(
        (i for i, b in enumerate(bars) if b.timestamp < requested_end), default=-1
    )
    if month_end_idx < 0:
        print("FATAL: no 15m bars inside the requested month.", file=sys.stderr)
        return 2
    sim_bars = bars[:month_end_idx + 1]
    month_signals = [
        s for s in signals if requested_start <= s.decision_time < requested_end
    ]
    print(f"[*] {START.strftime('%B %Y')} signals: {len(month_signals):,}; "
          f"simulation horizon ends {sim_bars[-1].timestamp.isoformat()}", flush=True)

    print("[*] Simulating FIXED 10/25 model ...", flush=True)
    fixed_sim = simulate_fixed_gap(month_signals, sim_bars, half_spread, usd_per_price_point)
    print(f"[*]   {len(fixed_sim.trades):,} trade(s) taken", flush=True)
    print("[*] Simulating DYNAMIC BUFFERED model (min 20pt SL, 3:1 TP) ...", flush=True)
    dyn_sim = simulate_dynamic_buffered(month_signals, sim_bars, half_spread, usd_per_price_point)
    print(f"[*]   {len(dyn_sim.trades):,} trade(s) taken", flush=True)

    report = build_report(
        args, sim_bars, fetch, requested_start, requested_end,
        fixed_sim, dyn_sim,
        evaluated, eval_errors, months, resumed, half_spread,
        usd_per_price_point, args.starting_balance,
    )
    monthly = build_monthly_report(dyn_sim, args.starting_balance)
    print(report, flush=True)
    print(monthly, flush=True)

    out_file = Path(args.out_file)
    out_file.parent.mkdir(parents=True, exist_ok=True)
    out_file.write_text(report + "\n\n" + monthly + "\n", encoding="utf-8")
    print(f"[*] Report also written to {out_file}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
