"""Pure, DST-aware market open/closed calendar for spot FX and Spot Gold.

Empirical findings from full Twelve Data history (100,408 XAU/USD bars):
- Spot gold markets close Friday at 17:00 America/New_York (21:00 UTC EDT / 22:00 UTC EST).
- Spot gold markets reopen Sunday at 18:00 America/New_York (22:00 UTC EDT / 23:00 UTC EST).
- Closed all of Saturday.
- Daily maintenance break: Monday through Thursday 17:00 to 18:00 America/New_York (21:00-22:00 UTC EDT / 22:00-23:00 UTC EST).
- Twelve Data inserts synthetic placeholder bars with collapsed range (~0.25 USD tick spread) during closed periods.

Forex (EUR/USD, USD/JPY, GBP/USD) on the same feed:
- Closes Friday at 17:00 America/New_York and reopens Sunday at 17:00
  America/New_York (one hour earlier than gold). There is NO Mon-Thu
  maintenance break; the 17:00 hour is a live FX bar.
- Placeholder bars still appear inside Friday's close and Sunday's pre-open.
  They are removed by :func:`filter_symbol_candles` via the flat-bar rule,
  which is how the XAU pipeline already treats synthetic bars.
"""

from datetime import datetime, timezone
from typing import Optional, Sequence, TypeVar, List
from zoneinfo import ZoneInfo

NY_TZ = ZoneInfo("America/New_York")
UTC_TZ = timezone.utc

T = TypeVar("T")


EQUITY_SYMBOLS = frozenset({"QQQ", "SPY", "DIA", "IWM"})


def is_equity(symbol: Optional[str]) -> bool:
    """True for US cash equity/ETF tickers (e.g. QQQ)."""
    if not symbol:
        return False
    return str(symbol).strip().upper() in EQUITY_SYMBOLS


def is_forex(symbol: Optional[str]) -> bool:
    """True for FX pairs as opposed to spot gold / indices / equities."""
    if not symbol:
        return False
    upper = str(symbol).upper().replace("%2F", "/")
    if is_equity(upper):
        return False
    if "XAU" in upper or "XAG" in upper or "BTC" in upper or "ETH" in upper:
        return False
    if "JPY" in upper or "USD" in upper or "EUR" in upper or "GBP" in upper:
        return True
    return False



def is_market_open(ts: Optional[datetime]) -> bool:
    """Check if a bar timestamp falls within active Spot Gold (XAU/USD) market hours.

    Pure, DST-aware function anchored in America/New_York time.

    Trading week rules:
    - Friday: Closes at 17:00 America/New_York. (17:00 <= t < 24:00 is CLOSED)
    - Saturday: Closed all day.
    - Sunday: Opens at 18:00 America/New_York. (00:00 <= t < 18:00 is CLOSED, t >= 18:00 is OPEN)
    - Monday through Thursday: Daily maintenance break from 17:00 to 18:00 America/New_York.
    """
    if ts is None:
        return False
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=UTC_TZ)

    ny_dt = ts.astimezone(NY_TZ)
    wd = ny_dt.weekday()  # 0=Monday, ..., 6=Sunday
    m_since_midnight = ny_dt.hour * 60 + ny_dt.minute

    # Friday: Market closes at 17:00 NY
    if wd == 4:
        return m_since_midnight < 17 * 60

    # Saturday: Closed all day
    if wd == 5:
        return False

    # Sunday: Market opens at 18:00 NY
    if wd == 6:
        return m_since_midnight >= 18 * 60

    # Monday through Thursday (0, 1, 2, 3):
    # Daily maintenance break from 17:00 to 18:00 NY
    if 17 * 60 <= m_since_midnight < 18 * 60:
        return False

    return True


def filter_open_market_candles(candles: Sequence[T]) -> List[T]:
    """Filter out closed-market and placeholder bars at load time without mutating database."""
    return [c for c in candles if is_market_open(getattr(c, "timestamp", None))]


def is_fx_market_open(ts: Optional[datetime]) -> bool:
    """Check whether a bar timestamp falls inside live spot-FX trading hours.

    FX trades continuously from Sunday 17:00 to Friday 17:00
    America/New_York (DST-aware), with no weekday maintenance break.
    """
    if ts is None:
        return False
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=UTC_TZ)

    ny_dt = ts.astimezone(NY_TZ)
    wd = ny_dt.weekday()  # 0=Monday, ..., 6=Sunday
    m_since_midnight = ny_dt.hour * 60 + ny_dt.minute

    # Friday: market closes at 17:00 NY.
    if wd == 4:
        return m_since_midnight < 17 * 60
    # Saturday: closed all day.
    if wd == 5:
        return False
    # Sunday: opens at 17:00 NY.
    if wd == 6:
        return m_since_midnight >= 17 * 60
    # Monday-Thursday: continuously open.
    return True


def _is_flat_bar(candle: T) -> bool:
    """A synthetic provider placeholder: open == high == low == close."""
    try:
        o = float(getattr(candle, "open"))
        h = float(getattr(candle, "high"))
        l = float(getattr(candle, "low"))
        c = float(getattr(candle, "close"))
    except (AttributeError, TypeError, ValueError):
        return False
    return o == h == l == c


def is_us_equity_rth_open(ts: Optional[datetime]) -> bool:
    """Check whether a bar timestamp falls inside US equity RTH (Mon-Fri 09:30-16:00 NY)."""
    if ts is None:
        return False
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=UTC_TZ)

    ny_dt = ts.astimezone(NY_TZ)
    wd = ny_dt.weekday()
    if wd >= 5:
        return False
    m_since_midnight = ny_dt.hour * 60 + ny_dt.minute
    return 9 * 60 + 30 <= m_since_midnight < 16 * 60


def filter_symbol_candles(candles: Sequence[T], symbol: Optional[str]) -> List[T]:
    """Symbol-aware open-market filter used by the multi-asset backtests.

    Gold keeps the exact historical rules. FX uses the FX session window and
    drops flat placeholder bars. US equities filter to Regular Trading Hours
    (09:30-16:00 America/New_York) and drop flat placeholder bars.
    """
    if is_equity(symbol):
        return [
            c
            for c in candles
            if is_us_equity_rth_open(getattr(c, "timestamp", None)) and not _is_flat_bar(c)
        ]
    if not is_forex(symbol):
        return filter_open_market_candles(candles)
    return [
        c
        for c in candles
        if is_fx_market_open(getattr(c, "timestamp", None)) and not _is_flat_bar(c)
    ]



def is_forex_weekend(ts: Optional[datetime] = None) -> bool:
    """Check if a timestamp falls within the weekend market closure (Fri 17:00 NY to Sun 18:00 NY)."""
    if ts is None:
        ts = datetime.now(UTC_TZ)
    elif ts.tzinfo is None:
        ts = ts.replace(tzinfo=UTC_TZ)

    ny_dt = ts.astimezone(NY_TZ)
    wd = ny_dt.weekday()
    m_since_midnight = ny_dt.hour * 60 + ny_dt.minute

    if wd == 4 and m_since_midnight >= 17 * 60:
        return True
    if wd == 5:
        return True
    if wd == 6 and m_since_midnight < 18 * 60:
        return True

    return False
