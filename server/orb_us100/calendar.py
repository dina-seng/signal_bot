"""Deterministic US Equity (NYSE / Nasdaq) Cash-Session Calendar for US100 ORB.

Capital.com US100 is a 24-hour CFD feed that continues quoting on US market
holidays and after 13:00 ET early-close sessions. This calendar defines the
official US cash-equity trading schedule in ``America/New_York`` (DST-safe).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from functools import lru_cache
from typing import Dict, Optional, Tuple
from zoneinfo import ZoneInfo

NY_TZ = ZoneInfo("America/New_York")
UTC_TZ = ZoneInfo("UTC")
NORMAL_SESSION_START_ET = time(9, 30)
NORMAL_SESSION_CLOSE_ET = time(16, 0)
EARLY_SESSION_CLOSE_ET = time(13, 0)

# Documented one-off full market closures (e.g. Presidential days of mourning).
SPECIAL_US_EQUITY_HOLIDAYS: Dict[date, str] = {
    date(2025, 1, 9): "National Day of Mourning (President Jimmy Carter)",
}


@dataclass(frozen=True)
class CashSessionSchedule:
    """Explicit cash-market schedule for a single NY date."""

    session_date: date
    is_trading_day: bool
    is_weekend: bool
    is_holiday: bool
    is_early_close: bool
    reason: Optional[str]
    open_et: Optional[time]
    close_et: Optional[time]


def _easter_sunday(year: int) -> date:
    """Compute Gregorian Easter Sunday using Meeus/Jones/Butcher algorithm."""
    a = year % 19
    b = year // 100
    c = year % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i = c // 4
    k = c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = ((h + l - 7 * m + 114) % 31) + 1
    return date(year, month, day)


def _observed_date(d: date) -> date:
    """Standard US weekend observance: Sat -> Fri, Sun -> Mon."""
    if d.weekday() == 5:
        return d - timedelta(days=1)
    if d.weekday() == 6:
        return d + timedelta(days=1)
    return d


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    first = date(year, month, 1)
    offset = (weekday - first.weekday()) % 7
    return first + timedelta(days=offset + 7 * (n - 1))


def _last_weekday(year: int, month: int, weekday: int) -> date:
    if month == 12:
        next_month = date(year + 1, 1, 1)
    else:
        next_month = date(year, month + 1, 1)
    last_day = next_month - timedelta(days=1)
    offset = (last_day.weekday() - weekday) % 7
    return last_day - timedelta(days=offset)


@lru_cache(maxsize=64)
def get_us_equity_holidays(year: int) -> Dict[date, str]:
    """Return mapping of official NYSE/Nasdaq full-day holiday dates to names."""
    holidays: Dict[date, str] = {}

    # New Year's Day (NYSE Rule 7.2: observed on Mon if Sun; NOT observed on Dec 31 if Sat)
    nyd = date(year, 1, 1)
    if nyd.weekday() == 6:
        holidays[nyd + timedelta(days=1)] = "New Year's Day (Observed)"
    elif nyd.weekday() < 5:
        holidays[nyd] = "New Year's Day"

    # Martin Luther King Jr. Day (3rd Monday of January)
    if year >= 1998:
        holidays[_nth_weekday(year, 1, 0, 3)] = "Martin Luther King Jr. Day"

    # Washington's Birthday / Presidents' Day (3rd Monday of February)
    holidays[_nth_weekday(year, 2, 0, 3)] = "Presidents' Day"

    # Good Friday (Friday before Easter Sunday)
    holidays[_easter_sunday(year) - timedelta(days=2)] = "Good Friday"

    # Memorial Day (last Monday of May)
    holidays[_last_weekday(year, 5, 0)] = "Memorial Day"

    # Juneteenth National Independence Day (observed by NYSE since 2022)
    if year >= 2022:
        holidays[_observed_date(date(year, 6, 19))] = "Juneteenth National Independence Day"

    # Independence Day
    holidays[_observed_date(date(year, 7, 4))] = "Independence Day"

    # Labor Day (1st Monday of September)
    holidays[_nth_weekday(year, 9, 0, 1)] = "Labor Day"

    # Thanksgiving Day (4th Thursday of November)
    holidays[_nth_weekday(year, 11, 3, 4)] = "Thanksgiving Day"

    # Christmas Day
    holidays[_observed_date(date(year, 12, 25))] = "Christmas Day"

    for special_d, reason in SPECIAL_US_EQUITY_HOLIDAYS.items():
        if special_d.year == year:
            holidays[special_d] = reason

    return holidays


@lru_cache(maxsize=64)
def get_us_equity_early_closes(year: int) -> Dict[date, Tuple[time, str]]:
    """Return mapping of official NYSE/Nasdaq 13:00 ET early-close dates."""
    early: Dict[date, Tuple[time, str]] = {}
    holidays = get_us_equity_holidays(year)

    # Day after Thanksgiving (Friday)
    thanksgiving = _nth_weekday(year, 11, 3, 4)
    day_after = thanksgiving + timedelta(days=1)
    if day_after not in holidays and day_after.weekday() < 5:
        early[day_after] = (EARLY_SESSION_CLOSE_ET, "Day After Thanksgiving (13:00 ET Early Close)")

    # Independence Day Eve (July 3 if Mon-Thu and not already a holiday)
    july_3 = date(year, 7, 3)
    if july_3.weekday() in (0, 1, 2, 3) and july_3 not in holidays:
        early[july_3] = (EARLY_SESSION_CLOSE_ET, "Independence Day Eve (13:00 ET Early Close)")

    # Christmas Eve (Dec 24 if Mon-Thu and not already a holiday)
    dec_24 = date(year, 12, 24)
    if dec_24.weekday() in (0, 1, 2, 3) and dec_24 not in holidays:
        early[dec_24] = (EARLY_SESSION_CLOSE_ET, "Christmas Eve (13:00 ET Early Close)")

    return early


def get_session_schedule(session_date: date) -> CashSessionSchedule:
    """Return the explicit US equity cash-session schedule for ``session_date``."""
    if session_date.weekday() >= 5:
        return CashSessionSchedule(
            session_date=session_date,
            is_trading_day=False,
            is_weekend=True,
            is_holiday=False,
            is_early_close=False,
            reason="weekend",
            open_et=None,
            close_et=None,
        )

    holidays = get_us_equity_holidays(session_date.year)
    if session_date in holidays:
        return CashSessionSchedule(
            session_date=session_date,
            is_trading_day=False,
            is_weekend=False,
            is_holiday=True,
            is_early_close=False,
            reason=holidays[session_date],
            open_et=None,
            close_et=None,
        )

    early = get_us_equity_early_closes(session_date.year)
    if session_date in early:
        close_t, label = early[session_date]
        return CashSessionSchedule(
            session_date=session_date,
            is_trading_day=True,
            is_weekend=False,
            is_holiday=False,
            is_early_close=True,
            reason=label,
            open_et=NORMAL_SESSION_START_ET,
            close_et=close_t,
        )

    return CashSessionSchedule(
        session_date=session_date,
        is_trading_day=True,
        is_weekend=False,
        is_holiday=False,
        is_early_close=False,
        reason=None,
        open_et=NORMAL_SESSION_START_ET,
        close_et=NORMAL_SESSION_CLOSE_ET,
    )


def is_us_equity_holiday(session_date: date) -> bool:
    return session_date in get_us_equity_holidays(session_date.year)


def is_us_equity_early_close(session_date: date) -> bool:
    return session_date in get_us_equity_early_closes(session_date.year)


def get_session_close_et(session_date: date) -> Optional[time]:
    return get_session_schedule(session_date).close_et


def is_session_completed_et(session_date: date, now_utc: datetime) -> bool:
    """True once the US cash-market close (16:00 ET normal, 13:00 ET early close) has passed."""
    sched = get_session_schedule(session_date)
    if not sched.is_trading_day or sched.close_et is None:
        return False
    ref_utc = (
        now_utc.replace(tzinfo=timezone.utc)
        if now_utc.tzinfo is None
        else now_utc.astimezone(timezone.utc)
    )
    close_dt_et = datetime(
        session_date.year,
        session_date.month,
        session_date.day,
        sched.close_et.hour,
        sched.close_et.minute,
        tzinfo=NY_TZ,
    )
    return ref_utc >= close_dt_et.astimezone(timezone.utc)
