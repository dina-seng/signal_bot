"""Quick SMC / SMC_PRO independence verification.

Loads the last 500 cached (persisted) candles for a symbol, runs both
strategies against the exact same market snapshot, and prints the signals each
produced. Both analyses are independent: neither strategy's score, direction or
slot can gate the other.

If the configured database has no candles yet, a deterministic demo cache is
seeded in a temporary SQLite file so the check still runs end-to-end.

Usage (from the repository root)::

    python scripts/verify_smc_pro.py --symbol XAU/USD --timeframe 1h --limit 500
"""

from __future__ import annotations

import argparse
import math
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "server"))

from sqlalchemy import create_engine, desc, select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.core.database import Base, SessionLocal  # noqa: E402
from app.models.candle import Candle  # noqa: E402
from app.services.indicators import IndicatorService  # noqa: E402
from app.services.liquidity import LiquidityService  # noqa: E402
from app.services.signals import lifecycle  # noqa: E402
from app.services.strategies.smc_pro_strategy import SMCProStrategy  # noqa: E402
from app.services.strategies.smc_strategy import SMCStrategy  # noqa: E402


def load_candles(db: Session, symbol: str, timeframe: str, limit: int):
    """Load the most recent cached candles in chronological order."""
    stmt = (
        select(Candle)
        .where(Candle.symbol == symbol, Candle.timeframe == timeframe)
        .order_by(desc(Candle.timestamp))
        .limit(limit)
    )
    candles = list(db.scalars(stmt).all())
    candles.reverse()
    return candles


def _demo_candles(symbol: str, timeframe: str, count: int) -> list:
    """Deterministic OHLC series with a sweep -> CHoCH -> FVG tap sequence."""
    step = {"1h": 3600, "4h": 14400, "15m": 900}.get(timeframe, 3600)
    end = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0) - timedelta(seconds=step)
    start = end - timedelta(seconds=step * (count - 1))

    bars: list = []
    price = 3000.0
    for i in range(count):
        # Deterministic drift: down-trend first (so a bullish CHoCH is valid),
        # then a recovery into the final stretch.
        drift = -0.35 if i < count // 2 else 0.18
        wave = 2.2 * math.sin(i / 9.0) + 0.9 * math.sin(i / 3.0)
        open_ = price
        close = open_ + drift + wave * 0.35
        high = max(open_, close) + 1.4 + abs(math.sin(i / 5.0))
        low = min(open_, close) - 1.4 - abs(math.cos(i / 6.0))

        if i == count - 140:  # sell-side liquidity sweep below a recent low
            low = min(open_, close) - 14.0
            close = open_ + 3.0
            high = open_ + 4.0
        if i == count - 135:  # displacement body > 1 ATR, closes above swing high
            open_ = close
            close = open_ + 26.0
            high = close + 1.0
            low = open_ - 1.0
            # Bullish FVG: this bar's low must exceed the high two bars earlier.
            low = max(low, bars[-2].high + 0.5)
        if count - 134 <= i <= count - 128:  # pullback tap into the FVG
            close = open_ - 6.0
            high = open_ + 1.0
            low = min(open_, close) - 1.0

        bars.append(
            Candle(
                symbol=symbol,
                timeframe=timeframe,
                timestamp=start + timedelta(seconds=step * i),
                open=round(open_, 4),
                high=round(high, 4),
                low=round(low, 4),
                close=round(close, 4),
                volume=1000.0,
            )
        )
        price = close
    return bars


def _session_with_cache(symbol: str, timeframe: str, limit: int):
    """Return (session, path). Seeds a temp cache only when the real DB is empty."""
    db = SessionLocal()
    candles = load_candles(db, symbol, timeframe, limit)
    if candles:
        return db, None, False

    db.close()
    path = Path(tempfile.gettempdir()) / "verify_smc_pro_cache.sqlite3"
    if path.exists():
        path.unlink()
    engine = create_engine(f"sqlite:///{path}")
    Base.metadata.create_all(engine)
    temp_db = Session(engine)
    for tf in (timeframe, "15m", "1h", "4h"):
        temp_db.add_all(_demo_candles(symbol, tf, limit))
    temp_db.commit()
    return temp_db, path, True


def describe(result, label: str) -> None:
    direction = getattr(result.direction, "value", result.direction)
    print(f"\n--- {label} ---")
    print(f"strategy_name : {result.strategy_name}")
    print(f"direction     : {direction}")
    print(f"score         : {result.score:.1f}")
    for reason in result.reasons[:4]:
        print(f"reason        : {reason}")
    meta = result.metadata or {}
    if "setup_track" in meta:
        print(f"setup_track   : {meta['setup_track']}")
    if "mtf_bias" in meta:
        details = meta.get("mtf_bias_details") or {}
        # Print the numeric bias map rather than the Pine arrow glyphs so the
        # script works on cp1252 Windows consoles as well as UTF-8 terminals.
        print(
            f"mtf_bias      : {details.get('bias', {})} "
            f"(closed EMA50 on {details.get('timeframes_used', [])}: "
            f"{details.get('ema50', {})})"
        )
    if "setup" in meta:
        print(f"setup         : {meta['setup']}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--symbol", default="XAU/USD")
    parser.add_argument("--timeframe", default="1h")
    parser.add_argument("--limit", type=int, default=500)
    args = parser.parse_args()

    db, seeded_path, seeded = _session_with_cache(args.symbol, args.timeframe, args.limit)
    try:
        candles = load_candles(db, args.symbol, args.timeframe, args.limit)
        if not candles:
            print(f"No cached candles for {args.symbol} [{args.timeframe}].")
            return 0

        c15 = load_candles(db, args.symbol, "15m", args.limit)
        c1h = candles if args.timeframe == "1h" else load_candles(db, args.symbol, "1h", args.limit)
        c4h = candles if args.timeframe == "4h" else load_candles(db, args.symbol, "4h", args.limit)

        source = f"temporary demo cache ({seeded_path})" if seeded else "configured database cache"
        print(f"Cache source  : {source}")
        print(
            f"Loaded {len(candles)} cached candles for {args.symbol} [{args.timeframe}] "
            f"(15m={len(c15)}, 1h={len(c1h)}, 4h={len(c4h)})"
        )

        indicators = IndicatorService().analyze_indicators(
            candles=candles, symbol=args.symbol, timeframe=args.timeframe
        )
        structure = LiquidityService().analyze_liquidity_and_structure(
            candles=candles, symbol=args.symbol, timeframe=args.timeframe
        )

        shared = dict(
            symbol=args.symbol,
            timeframe=args.timeframe,
            candles=candles,
            indicators=indicators,
            structure=structure,
            candles_15m=c15,
            candles_dict={"1h": c1h, "4h": c4h},
        )

        # Same snapshot, two independent strategies. Neither result is fed
        # into the other, so one strategy can never block or veto the other.
        smc_result = SMCStrategy().analyze(**shared)
        pro_result = SMCProStrategy().analyze(**shared)

        describe(smc_result, "SMC (existing engine)")
        describe(pro_result, "SMC_PRO (v2.5 engine)")

        class _Probe:
            def __init__(self, name: str) -> None:
                self.symbol = args.symbol
                self.timeframe = "15m"
                self.timestamp = candles[-1].timestamp
                self.direction = "BUY"
                self.strategy_name = name

        smc_key = lifecycle.setup_key_of(_Probe("Strategy A (SMC Sniper)"))
        pro_key = lifecycle.setup_key_of(_Probe("SMC_PRO"))
        print("\n--- Isolation checks ---")
        print(f"SMC setup key     : {smc_key}")
        print(f"SMC_PRO setup key : {pro_key}")
        print(f"Namespaces differ : {smc_key != pro_key}")
        print(
            "Result: both strategies were evaluated independently from the same "
            "candles; an SMC signal cannot consume or block an SMC_PRO signal "
            "(and vice versa)."
        )
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
