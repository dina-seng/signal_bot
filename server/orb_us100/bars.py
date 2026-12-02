"""Bar loading, bid/ask normalization, DST-safe ET conversion, and prior-day ATR14."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, time
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

NY_TZ = ZoneInfo("America/New_York")
UTC_TZ = ZoneInfo("UTC")

BID_ASK_COLS: Tuple[str, ...] = (
    "open_bid",
    "high_bid",
    "low_bid",
    "close_bid",
    "open_ask",
    "high_ask",
    "low_ask",
    "close_ask",
)


@dataclass(frozen=True)
class BarLoadResult:
    bars: pd.DataFrame
    has_bid_ask: bool
    used_spread_fallback: bool
    rejected_rows: int
    total_raw_rows: int


def _validate_ohlc_mask(
    df: pd.DataFrame,
    o_col: str,
    h_col: str,
    l_col: str,
    c_col: str,
) -> pd.Series:
    return (
        df[o_col].notna()
        & df[h_col].notna()
        & df[l_col].notna()
        & df[c_col].notna()
        & (df[o_col] > 0)
        & (df[h_col] > 0)
        & (df[l_col] > 0)
        & (df[c_col] > 0)
        & (df[h_col] >= df[l_col])
        & (df[h_col] >= df[o_col])
        & (df[h_col] >= df[c_col])
        & (df[l_col] <= df[o_col])
        & (df[l_col] <= df[c_col])
    )


def prepare_cash_session_bars(
    df: pd.DataFrame,
    spread_points: float = 1.8,
    session_start_et: time = time(9, 30),
    session_end_et: time = time(16, 0),
    weekdays_only: bool = True,
) -> BarLoadResult:
    """Validate OHLC bars, preserve bid/ask (or apply spread fallback), convert UTC->ET,
    and filter to the cash session [session_start_et, session_end_et).
    """
    if df is None or df.empty:
        empty = pd.DataFrame(
            columns=[
                "timestamp",
                "ts_et",
                "session_date",
                "et_time",
                "open",
                "high",
                "low",
                "close",
                *BID_ASK_COLS,
                "volume",
            ]
        )
        return BarLoadResult(
            bars=empty,
            has_bid_ask=False,
            used_spread_fallback=False,
            rejected_rows=0,
            total_raw_rows=0,
        )

    work = df.copy()
    total_raw = len(work)

    work["timestamp"] = pd.to_datetime(work["timestamp"], utc=True, errors="coerce")
    work = work.dropna(subset=["timestamp"])

    has_bid_ask = all(col in work.columns for col in BID_ASK_COLS)
    used_fallback = False

    if has_bid_ask:
        for col in BID_ASK_COLS:
            work[col] = pd.to_numeric(work[col], errors="coerce").astype("float64")
        # Check if bid/ask columns actually contain non-null values
        if work[list(BID_ASK_COLS)].isna().any().any():
            # Try partial fallback if mid columns exist, otherwise filter NaNs
            if all(c in work.columns for c in ("open", "high", "low", "close")):
                for col in ("open", "high", "low", "close"):
                    work[col] = pd.to_numeric(work[col], errors="coerce").astype("float64")
                half = float(spread_points) / 2.0
                for base in ("open", "high", "low", "close"):
                    work[f"{base}_bid"] = work[f"{base}_bid"].fillna(work[base] - half)
                    work[f"{base}_ask"] = work[f"{base}_ask"].fillna(work[base] + half)
                used_fallback = True

        valid_bid = _validate_ohlc_mask(work, "open_bid", "high_bid", "low_bid", "close_bid")
        valid_ask = _validate_ohlc_mask(work, "open_ask", "high_ask", "low_ask", "close_ask")
        valid_spread = (
            (work["open_ask"] >= work["open_bid"])
            & (work["high_ask"] >= work["high_bid"])
            & (work["low_ask"] >= work["low_bid"])
            & (work["close_ask"] >= work["close_bid"])
        )
        valid_mask = valid_bid & valid_ask & valid_spread

        work["open"] = (work["open_bid"] + work["open_ask"]) / 2.0
        work["high"] = (work["high_bid"] + work["high_ask"]) / 2.0
        work["low"] = (work["low_bid"] + work["low_ask"]) / 2.0
        work["close"] = (work["close_bid"] + work["close_ask"]) / 2.0
    else:
        for col in ("open", "high", "low", "close"):
            if col not in work.columns:
                raise ValueError(f"Missing required OHLC column '{col}'.")
            work[col] = pd.to_numeric(work[col], errors="coerce").astype("float64")

        valid_mask = _validate_ohlc_mask(work, "open", "high", "low", "close")
        half = float(spread_points) / 2.0
        for base in ("open", "high", "low", "close"):
            work[f"{base}_bid"] = work[base] - half
            work[f"{base}_ask"] = work[base] + half
        used_fallback = True

    if "volume" in work.columns:
        work["volume"] = pd.to_numeric(work["volume"], errors="coerce").fillna(0.0).astype("float64")
    else:
        work["volume"] = 0.0

    rejected_rows = int((~valid_mask).sum()) + (total_raw - len(work))
    work = work[valid_mask].copy()

    work = (
        work.drop_duplicates(subset=["timestamp"], keep="last")
        .sort_values("timestamp", ascending=True)
        .reset_index(drop=True)
    )

    if work.empty:
        return BarLoadResult(
            bars=work,
            has_bid_ask=has_bid_ask,
            used_spread_fallback=used_fallback,
            rejected_rows=rejected_rows,
            total_raw_rows=total_raw,
        )

    # DST-safe UTC -> America/New_York conversion via zoneinfo
    work["ts_et"] = work["timestamp"].dt.tz_convert(NY_TZ)
    work["session_date"] = work["ts_et"].dt.date
    work["et_time"] = work["ts_et"].dt.time

    if weekdays_only:
        work = work[work["ts_et"].dt.day_of_week < 5]

    work = work[
        (work["et_time"] >= session_start_et) & (work["et_time"] < session_end_et)
    ].reset_index(drop=True)

    return BarLoadResult(
        bars=work,
        has_bid_ask=has_bid_ask and not used_fallback,
        used_spread_fallback=used_fallback,
        rejected_rows=rejected_rows,
        total_raw_rows=total_raw,
    )


def load_bars_from_csv(
    csv_path: Path,
    spread_points: float = 1.8,
    session_start_et: time = time(9, 30),
    session_end_et: time = time(16, 0),
) -> BarLoadResult:
    """Load cached Capital.com CSV bars and prepare cash-session DataFrame."""
    raw_df = pd.read_csv(csv_path)
    return prepare_cash_session_bars(
        raw_df,
        spread_points=spread_points,
        session_start_et=session_start_et,
        session_end_et=session_end_et,
    )


def compute_prior_daily_atr(
    cash_bars: pd.DataFrame,
    period: int = 14,
) -> Dict[date, float]:
    """Compute Wilder's Daily ATR(period) per session_date using strictly PRIOR completed days.

    Zero lookahead: the ATR returned for ``session_date == D`` uses only daily
    sessions strictly earlier than ``D``. The earliest ``period`` days receive no
    entry (omitted / NaN).
    """
    if cash_bars is None or cash_bars.empty:
        return {}
    if period < 1:
        raise ValueError(f"period must be >= 1, got {period}")

    daily = (
        cash_bars.sort_values("timestamp", ascending=True)
        .groupby("session_date", sort=True)
        .agg(
            open=("open", "first"),
            high=("high", "max"),
            low=("low", "min"),
            close=("close", "last"),
        )
        .reset_index()
    )
    if len(daily) <= period:
        return {}

    highs = daily["high"].to_numpy(dtype=np.float64)
    lows = daily["low"].to_numpy(dtype=np.float64)
    closes = daily["close"].to_numpy(dtype=np.float64)
    dates: List[date] = list(daily["session_date"])

    trs = np.empty(len(daily), dtype=np.float64)
    trs[0] = highs[0] - lows[0]
    for i in range(1, len(daily)):
        prev_c = closes[i - 1]
        trs[i] = max(
            highs[i] - lows[i],
            abs(highs[i] - prev_c),
            abs(lows[i] - prev_c),
        )

    # Wilder RMA ATR on completed days; ATR available BEFORE day i is ATR[i - 1].
    atr_series = np.full(len(daily), np.nan, dtype=np.float64)
    atr_series[period - 1] = float(np.mean(trs[:period]))
    for i in range(period, len(daily)):
        atr_series[i] = ((atr_series[i - 1] * (period - 1)) + trs[i]) / float(period)

    prior_atr: Dict[date, float] = {}
    for i in range(period, len(daily)):
        val = atr_series[i - 1]
        if np.isfinite(val) and val > 0:
            prior_atr[dates[i]] = float(val)
    return prior_atr
