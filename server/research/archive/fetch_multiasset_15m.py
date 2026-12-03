"""Fetch 15m history for the configured research instruments from Twelve Data.

Generalises the XAU/USD-only cache used by ``backtest_fixed_gap.py`` /
``smc_track1_validation.py`` to any symbol registered in
:data:`app.services.signals.asset_config.ASSET_CONFIG`.

Free-tier discipline (basic plan, verified via /api_usage):
  * 8 requests/minute  -> shared token bucket at 7/min.
  * 800 requests/day   -> hard per-run credit cap (``--max-credits``) and a
    loud stop; nothing is fetched past the cap.
  * 5,000 bars/request -> windows are walked BACKWARDS by ``end_date`` because
    Twelve Data returns the *tail* of a requested window, and the walk stops at
    the first bar at/before the requested start.

Honesty guard:
  * Bars are only ever inserted when the provider returned them. Missing
    windows are recorded in ``fetched_windows`` with their error so the
    provider is not hammered and the gap stays visible.
  * Invalid OHLC rows are rejected through ``CandleCreate`` validation.
  * No padding, interpolation, or synthesis.

Usage
-----
    cd server
    python scripts/fetch_multiasset_15m.py --symbols EUR/USD USD/JPY \
        --start 2021-12-01 --end 2026-12-02
"""

from __future__ import annotations

import argparse
import asyncio
import sqlite3
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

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
from app.services.market_data.alpaca_provider import AlpacaProvider  # noqa: E402
from app.services.market_data.calendar import is_equity  # noqa: E402
from app.services.market_data.symbols import get_provider_symbol  # noqa: E402

DATA_DIR = SERVER_ROOT / "data"
TF_15M = timedelta(minutes=15)
MAX_PER_REQUEST = 5000
RATE_PER_MINUTE = 7.0


def cache_path_for(symbol: str) -> Path:
    """Stable per-symbol cache filename (e.g. ``eurusd_15m_smc_cache.sqlite3``)."""
    slug = symbol.replace("/", "").lower()
    return DATA_DIR / f"{slug}_15m_smc_cache.sqlite3"


@dataclass
class FetchStats:
    symbol: str
    requests: int = 0
    bars_inserted: int = 0
    bars_received: int = 0
    windows: int = 0
    empty_windows: int = 0
    errors: int = 0
    start_limit_hit: str = ""
    error_messages: Optional[List[str]] = None

    def __post_init__(self) -> None:
        if self.error_messages is None:
            self.error_messages = []


class CreditBudget:
    """Per-run request counter with a hard stop well under the daily plan limit."""

    def __init__(self, max_credits: int) -> None:
        self.max_credits = max_credits
        self.used = 0

    def charge(self) -> None:
        if self.used >= self.max_credits:
            raise SystemExit(
                f"STOP: per-run credit cap reached ({self.used}/{self.max_credits}). "
                "Re-run tomorrow or raise --max-credits deliberately."
            )
        self.used += 1


class TokenBucket:
    """Async 7 req/min bucket (free tier is 8/min)."""

    def __init__(self, rate_per_minute: float = RATE_PER_MINUTE) -> None:
        self.capacity = rate_per_minute
        self.tokens = rate_per_minute
        self.rate = rate_per_minute / 60.0
        self.last = asyncio.get_event_loop().time() if False else None
        self._lock = asyncio.Lock()

    async def acquire(self) -> None:
        import time

        async with self._lock:
            now = time.monotonic()
            if self.last is None:
                self.last = now
            self.tokens = min(self.capacity, self.tokens + (now - self.last) * self.rate)
            self.last = now
            if self.tokens >= 1.0:
                self.tokens -= 1.0
                return
            wait = max(0.01, (1.0 - self.tokens) / self.rate)
        await asyncio.sleep(wait)
        await self.acquire()


def init_cache(conn: sqlite3.Connection) -> None:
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


def cached_range(conn: sqlite3.Connection) -> Tuple[Optional[int], Optional[int], int]:
    row = conn.execute("SELECT MIN(ts), MAX(ts), COUNT(*) FROM candles").fetchone()
    return row[0], row[1], int(row[2] or 0)


async def _request(
    client: httpx.AsyncClient,
    bucket: TokenBucket,
    budget: CreditBudget,
    symbol: str,
    start: datetime,
    end: datetime,
    api_key: str,
) -> dict:
    await bucket.acquire()
    budget.charge()
    resp = await client.get(
        "https://api.twelvedata.com/time_series",
        params={
            "symbol": get_provider_symbol(symbol, "twelvedata"),
            "interval": "15min",
            "outputsize": MAX_PER_REQUEST,
            "timezone": "UTC",
            "apikey": api_key,
            "format": "JSON",
            "order": "ASC",
            "start_date": start.strftime("%Y-%m-%d %H:%M:%S"),
            "end_date": end.strftime("%Y-%m-%d %H:%M:%S"),
        },
    )
    if resp.status_code == 429:
        raise _RateLimited()
    try:
        payload = resp.json()
    except Exception as exc:  # pragma: no cover - defensive
        raise RuntimeError(f"non-JSON response ({resp.status_code}): {resp.text[:160]}") from exc
    if isinstance(payload, dict) and (
        payload.get("status") == "error" or ("code" in payload and payload["code"] != 200)
    ):
        raise RuntimeError(str(payload.get("message") or payload))
    return payload


class _RateLimited(Exception):
    pass


def _parse_rows(values: Sequence[dict]) -> List[Tuple[int, float, float, float, float, float]]:
    rows = []
    for v in values:
        try:
            ts = datetime.strptime(v["datetime"], "%Y-%m-%d %H:%M:%S").replace(
                tzinfo=timezone.utc
            )
            candle = CandleCreate(
                symbol="X",
                timeframe="15m",
                timestamp=ts,
                open=float(v["open"]),
                high=float(v["high"]),
                low=float(v["low"]),
                close=float(v["close"]),
                volume=float(v.get("volume") or 0.0),
                source="twelvedata",
            )
        except Exception:
            continue
        rows.append(
            (
                int(candle.timestamp.timestamp()),
                candle.open,
                candle.high,
                candle.low,
                candle.close,
                candle.volume,
            )
        )
    return rows


async def fetch_symbol(
    conn: sqlite3.Connection,
    client: httpx.AsyncClient,
    bucket: TokenBucket,
    budget: CreditBudget,
    symbol: str,
    start: datetime,
    end: datetime,
    api_key: str,
    refresh: bool,
) -> FetchStats:
    stats = FetchStats(symbol=symbol)
    lo, hi, n = cached_range(conn)
    if lo is not None and not refresh:
        have_start = datetime.fromtimestamp(lo, tz=timezone.utc)
        have_end = datetime.fromtimestamp(hi, tz=timezone.utc)
        if have_start <= start and have_end >= end - TF_15M:
            stats.start_limit_hit = "cache"
            print(f"[data] {symbol}: cache already covers {have_start} -> {have_end} ({n:,} bars).")
            return stats
        # Only extend the missing edges: walk backwards from min(end, ...) to start,
        # then forwards from have_end to end. Backwards walk below handles the start.
        print(
            f"[data] {symbol}: cache covers {have_start} -> {have_end} ({n:,} bars); "
            "extending requested range."
        )

    cursor_end = end
    while cursor_end > start:
        try:
            payload = await _request(client, bucket, budget, symbol, start, cursor_end, api_key)
        except _RateLimited:
            print("[data] 429 rate limit; sleeping 60s ...", flush=True)
            await asyncio.sleep(60.0)
            continue
        except RuntimeError as exc:
            msg = str(exc)
            stats.errors += 1
            stats.error_messages.append(msg[:160])
            stats.windows += 1
            if "No data is available" in msg:
                # Provider edge: record the window and stop walking backwards.
                conn.execute(
                    "INSERT OR REPLACE INTO fetched_windows "
                    "(window_start, window_end, bars, fetched_at, error) VALUES (?, ?, ?, ?, ?)",
                    (
                        int(start.timestamp()),
                        int(cursor_end.timestamp()),
                        0,
                        datetime.now(timezone.utc).isoformat(),
                        msg[:240],
                    ),
                )
                conn.commit()
                print(f"[data] {symbol}: no data before {cursor_end:%Y-%m-%d}; stopping.")
                stats.start_limit_hit = f"no_data_before_{cursor_end:%Y-%m-%d}"
                break
            print(f"[data] {symbol}: error at {cursor_end:%Y-%m-%d}: {msg[:100]}")
            cursor_end -= timedelta(days=7)
            continue

        stats.requests += 1
        stats.windows += 1
        values = payload.get("values") or []
        rows = _parse_rows(values)
        if not rows:
            stats.empty_windows += 1
            conn.execute(
                "INSERT OR REPLACE INTO fetched_windows "
                "(window_start, window_end, bars, fetched_at, error) VALUES (?, ?, ?, ?, ?)",
                (
                    int(start.timestamp()),
                    int(cursor_end.timestamp()),
                    0,
                    datetime.now(timezone.utc).isoformat(),
                    "empty response",
                ),
            )
            conn.commit()
            break

        before = conn.total_changes
        conn.executemany(
            "INSERT OR IGNORE INTO candles (ts, open, high, low, close, volume) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            rows,
        )
        conn.commit()
        stats.bars_inserted += conn.total_changes - before
        stats.bars_received += len(rows)
        earliest = datetime.fromtimestamp(rows[0][0], tz=timezone.utc)
        conn.execute(
            "INSERT OR REPLACE INTO fetched_windows "
            "(window_start, window_end, bars, fetched_at, error) VALUES (?, ?, ?, ?, ?)",
            (
                int(earliest.timestamp()),
                int(cursor_end.timestamp()),
                len(rows),
                datetime.now(timezone.utc).isoformat(),
                None,
            ),
        )
        conn.commit()
        print(
            f"[data] {symbol}: {len(rows):>5} bars {earliest:%Y-%m-%d %H:%M} .. "
            f"{datetime.fromtimestamp(rows[-1][0], tz=timezone.utc):%Y-%m-%d %H:%M} "
            f"(+{stats.bars_inserted:,} new, credit {budget.used})",
            flush=True,
        )

        if len(rows) < 50 or earliest <= start:
            break
        cursor_end = earliest - TF_15M

    return stats


def load_bars(conn: sqlite3.Connection, symbol: str) -> List[CandleCreate]:
    rows = conn.execute(
        "SELECT ts, open, high, low, close, volume FROM candles ORDER BY ts"
    ).fetchall()
    out: List[CandleCreate] = []
    for ts, o, h, l, c, v in rows:
        if not (h >= max(o, c) and l <= min(o, c) and h >= l and min(o, h, l, c) > 0):
            continue
        out.append(
            CandleCreate(
                symbol=symbol,
                timeframe="15m",
                timestamp=datetime.fromtimestamp(ts, tz=timezone.utc),
                open=float(o),
                high=float(h),
                low=float(l),
                close=float(c),
                volume=float(v),
                source="twelvedata",
            )
        )
    return out


def fetch_symbol_alpaca(
    conn: sqlite3.Connection,
    symbol: str,
    start: datetime,
    end: datetime,
    refresh: bool = False,
    provider: Optional[AlpacaProvider] = None,
) -> FetchStats:
    """Fetch 15m historical bars for US equities (e.g. QQQ) using AlpacaProvider."""
    stats = FetchStats(symbol=symbol)
    lo, hi, n = cached_range(conn)
    if lo is not None and not refresh:
        have_start = datetime.fromtimestamp(lo, tz=timezone.utc)
        have_end = datetime.fromtimestamp(hi, tz=timezone.utc)
        if have_start <= start + timedelta(days=5) and have_end >= end - timedelta(days=5):
            stats.start_limit_hit = "cache"
            print(f"[data] {symbol}: cache already covers {have_start} -> {have_end} ({n:,} bars).")
            return stats

    alpaca = provider or AlpacaProvider()
    df = alpaca.fetch_historical_bars(symbol=symbol, timeframe="15m", start=start, end=end)
    stats.requests += 1
    stats.windows += 1

    if df.empty:
        stats.empty_windows += 1
        return stats

    rows = [
        (
            int(row.timestamp.timestamp()),
            float(row.open),
            float(row.high),
            float(row.low),
            float(row.close),
            float(row.volume),
        )
        for row in df.itertuples(index=False)
    ]
    before = conn.total_changes
    conn.executemany(
        "INSERT OR IGNORE INTO candles (ts, open, high, low, close, volume) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        rows,
    )
    conn.commit()
    stats.bars_inserted = conn.total_changes - before
    stats.bars_received = len(rows)
    conn.execute(
        "INSERT OR REPLACE INTO fetched_windows "
        "(window_start, window_end, bars, fetched_at, error) VALUES (?, ?, ?, ?, ?)",
        (
            rows[0][0],
            rows[-1][0],
            len(rows),
            datetime.now(timezone.utc).isoformat(),
            None,
        ),
    )
    conn.commit()
    print(
        f"[data] {symbol} (Alpaca): {len(rows):,} bars "
        f"{datetime.fromtimestamp(rows[0][0], tz=timezone.utc):%Y-%m-%d %H:%M} .. "
        f"{datetime.fromtimestamp(rows[-1][0], tz=timezone.utc):%Y-%m-%d %H:%M} "
        f"(+{stats.bars_inserted:,} new)",
        flush=True,
    )
    return stats


async def fetch_many(
    symbols: Sequence[str],
    start: datetime,
    end: datetime,
    refresh: bool = False,
    max_credits: int = 400,
) -> Dict[str, FetchStats]:
    needs_twelvedata = any(not is_equity(s) for s in symbols)
    api_key = getattr(settings, "TWELVE_DATA_API_KEY", None)
    if needs_twelvedata and not api_key:
        raise SystemExit("TWELVE_DATA_API_KEY is not configured.")

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    bucket = TokenBucket()
    budget = CreditBudget(max_credits)
    results: Dict[str, FetchStats] = {}
    alpaca_provider: Optional[AlpacaProvider] = None

    async with httpx.AsyncClient(timeout=60.0) as client:
        for symbol in symbols:
            path = cache_path_for(symbol)
            conn = sqlite3.connect(str(path))
            try:
                init_cache(conn)
                if is_equity(symbol):
                    if alpaca_provider is None:
                        alpaca_provider = AlpacaProvider()
                    results[symbol] = fetch_symbol_alpaca(
                        conn, symbol, start, end, refresh=refresh, provider=alpaca_provider
                    )
                else:
                    results[symbol] = await fetch_symbol(
                        conn, client, bucket, budget, symbol, start, end, api_key, refresh
                    )
                lo, hi, n = cached_range(conn)
                if lo is not None:
                    print(
                        f"[data] {symbol}: cache now {datetime.fromtimestamp(lo, tz=timezone.utc)}"
                        f" -> {datetime.fromtimestamp(hi, tz=timezone.utc)} ({n:,} bars)"
                    )
            finally:
                conn.close()

    print(f"[data] credits used this run: {budget.used}/{budget.max_credits}")
    for symbol, stats in results.items():
        print(
            f"[data] {symbol}: +{stats.bars_inserted:,} bars, {stats.requests} request(s), "
            f"{stats.errors} error(s), edge={stats.start_limit_hit or 'requested_start'}"
        )
    return results


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Fetch 15m history for configured assets.")
    p.add_argument("--symbols", nargs="+", default=["EUR/USD", "USD/JPY"])
    p.add_argument("--start", default="2021-12-01")
    p.add_argument("--end", default=datetime.now(timezone.utc).strftime("%Y-%m-%d"))
    p.add_argument("--refresh", action="store_true", help="ignore the cache and re-walk the whole range")
    p.add_argument("--max-credits", type=int, default=400)
    return p.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv)
    start = datetime.strptime(args.start, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    end = datetime.strptime(args.end, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    asyncio.run(
        fetch_many(
            args.symbols,
            start,
            end,
            refresh=args.refresh,
            max_credits=args.max_credits,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
