"""Shared helpers for the multi-asset research scripts.

Kept deliberately small: cache path convention and a validated cache reader.
Both ``fetch_multiasset_15m.py`` and ``multiasset_validation.py`` import this so
the filename convention cannot drift between producer and consumer.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional

from app.schemas.candle import CandleCreate
from app.services.market_data.calendar import is_equity

SERVER_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = SERVER_ROOT / "data"

# The 6.8-year XAU/USD cache produced by the existing fixed-gap pipeline is
# reused read-only, so gold parity is preserved without a second download.
LEGACY_XAU_CACHE = DATA_DIR / "xauusd_15m_fixed_gap_cache.sqlite3"


def cache_path_for(symbol: str) -> Path:
    """Per-symbol 15m cache path, e.g. ``eurusd_15m_smc_cache.sqlite3``."""
    canonical = symbol.replace("\\", "").upper()
    if canonical in ("XAU/USD", "XAUUSD") and LEGACY_XAU_CACHE.exists():
        return LEGACY_XAU_CACHE
    slug = symbol.replace("/", "").lower()
    return DATA_DIR / f"{slug}_15m_smc_cache.sqlite3"


def load_cached_bars(
    db_path: Path, symbol: str, source: Optional[str] = None
) -> List[CandleCreate]:
    """Read every OHLC-valid bar from the cache, ordered by timestamp."""
    src = source or ("alpaca" if is_equity(symbol) else "twelvedata")
    conn = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
    try:
        rows = conn.execute(
            "SELECT ts, open, high, low, close, volume FROM candles ORDER BY ts"
        ).fetchall()
    finally:
        conn.close()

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
                source=src,
            )
        )
    return out
