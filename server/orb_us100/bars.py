"""Bar loading, bid/ask quality auditing, DST-safe ET conversion, and prior-day ATR14."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date, datetime, time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from orb_us100.calendar import (
    NY_TZ,
    UTC_TZ,
    get_session_schedule,
    is_us_equity_holiday,
)

logger = logging.getLogger("orb_us100.bars")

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

RAW_BID_ASK_COLS: Tuple[str, ...] = tuple(f"raw_{c}" for c in BID_ASK_COLS)

DEFAULT_MINOR_CROSS_MAX_POINTS: float = 6.0


@dataclass(frozen=True)
class BarQualityRecord:
    """Audit record for a single quarantined or repaired OHLC bar."""

    timestamp: datetime
    session_date: date
    et_time: time
    is_opening_range: bool
    status: str  # "QUARANTINED" | "REPAIRED_MINOR_CROSS"
    reason: str
    max_inversion_points: float
    raw_values: Dict[str, Optional[float]]
    repaired_values: Optional[Dict[str, float]] = None


@dataclass(frozen=True)
class BarLoadResult:
    bars: pd.DataFrame
    has_bid_ask: bool
    used_spread_fallback: bool
    rejected_rows: int
    total_raw_rows: int
    quarantined_records: Tuple[BarQualityRecord, ...] = field(default_factory=tuple)
    repaired_records: Tuple[BarQualityRecord, ...] = field(default_factory=tuple)
    affected_sessions: Dict[date, Tuple[str, ...]] = field(default_factory=dict)

    @property
    def quarantined_count(self) -> int:
        return len(self.quarantined_records)

    @property
    def repaired_count(self) -> int:
        return len(self.repaired_records)

    @property
    def affected_opening_range_sessions(self) -> Tuple[date, ...]:
        dates = {
            rec.session_date
            for rec in (*self.quarantined_records, *self.repaired_records)
            if rec.is_opening_range
        }
        return tuple(sorted(dates))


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


def _ohlc_scalars_valid(o: float, h: float, l: float, c: float) -> bool:
    vals = (o, h, l, c)
    if any(not np.isfinite(v) or v <= 0 for v in vals):
        return False
    return h >= l and h >= o and h >= c and l <= o and l <= c


def _extract_raw_bid_ask(row: Any) -> Dict[str, Optional[float]]:
    out: Dict[str, Optional[float]] = {}
    for col in BID_ASK_COLS:
        val = getattr(row, col, None)
        out[col] = None if val is None or pd.isna(val) else float(val)
    return out


def format_quality_diagnostics(result: BarLoadResult) -> Dict[str, Any]:
    """Summarize data-quality repairs, quarantines, and affected sessions."""
    return {
        "total_raw_rows": result.total_raw_rows,
        "valid_or_repaired_rows": int(len(result.bars)),
        "rejected_rows": result.rejected_rows,
        "repaired_count": result.repaired_count,
        "quarantined_count": result.quarantined_count,
        "affected_sessions_count": len(result.affected_sessions),
        "affected_opening_range_sessions": [
            d.isoformat() for d in result.affected_opening_range_sessions
        ],
        "affected_sessions": {
            d.isoformat(): list(reasons) for d, reasons in sorted(result.affected_sessions.items())
        },
    }


def prepare_cash_session_bars(
    df: pd.DataFrame,
    spread_points: float = 1.8,
    session_start_et: time = time(9, 30),
    session_end_et: time = time(16, 0),
    weekdays_only: bool = True,
    repair_minor_cross: bool = True,
    minor_cross_max_points: float = DEFAULT_MINOR_CROSS_MAX_POINTS,
    apply_us_calendar: bool = False,
    or_minutes: int = 5,
) -> BarLoadResult:
    """Validate OHLC bars, audit/handle crossed spreads with provenance, convert UTC->ET,
    and filter to the cash session [session_start_et, session_end_et).
    """
    empty_cols = [
        "timestamp",
        "ts_et",
        "session_date",
        "et_time",
        "open",
        "high",
        "low",
        "close",
        *BID_ASK_COLS,
        *RAW_BID_ASK_COLS,
        "volume",
        "data_quality_status",
        "is_repaired",
        "repair_reason",
        "max_crossed_spread_points",
    ]
    if df is None or df.empty:
        return BarLoadResult(
            bars=pd.DataFrame(columns=empty_cols),
            has_bid_ask=False,
            used_spread_fallback=False,
            rejected_rows=0,
            total_raw_rows=0,
        )

    work = df.copy()
    total_raw = len(work)

    work["timestamp"] = pd.to_datetime(work["timestamp"], utc=True, errors="coerce")
    bad_ts_count = int(work["timestamp"].isna().sum())
    work = work.dropna(subset=["timestamp"]).copy()
    if work.empty:
        return BarLoadResult(
            bars=pd.DataFrame(columns=empty_cols),
            has_bid_ask=False,
            used_spread_fallback=False,
            rejected_rows=total_raw,
            total_raw_rows=total_raw,
        )

    # Compute ET coordinates upfront so quality diagnostics carry session_date & et_time
    work["ts_et"] = work["timestamp"].dt.tz_convert(NY_TZ)
    work["session_date"] = work["ts_et"].dt.date
    work["et_time"] = work["ts_et"].dt.time

    if weekdays_only:
        work = work[work["ts_et"].dt.day_of_week < 5]

    work = work[
        (work["et_time"] >= session_start_et) & (work["et_time"] < session_end_et)
    ].copy()

    if apply_us_calendar and not work.empty:
        keep_dates = []
        for d, t in zip(work["session_date"], work["et_time"]):
            sched = get_session_schedule(d)
            if not sched.is_trading_day or sched.close_et is None:
                keep_dates.append(False)
            else:
                keep_dates.append(t < sched.close_et)
        work = work[keep_dates].copy()

    if work.empty:
        return BarLoadResult(
            bars=pd.DataFrame(columns=empty_cols),
            has_bid_ask=False,
            used_spread_fallback=False,
            rejected_rows=bad_ts_count,
            total_raw_rows=total_raw,
        )

    work = (
        work.drop_duplicates(subset=["timestamp"], keep="last")
        .sort_values("timestamp", ascending=True)
        .reset_index(drop=True)
    )

    or_end_hour = session_start_et.hour + (session_start_et.minute + or_minutes) // 60
    or_end_min = (session_start_et.minute + or_minutes) % 60
    or_end_et = time(or_end_hour, or_end_min)

    has_bid_ask = all(col in work.columns for col in BID_ASK_COLS)
    used_fallback = False

    quarantined_records: List[BarQualityRecord] = []
    repaired_records: List[BarQualityRecord] = []
    affected_map: Dict[date, List[str]] = {}

    if has_bid_ask:
        for col in BID_ASK_COLS:
            work[col] = pd.to_numeric(work[col], errors="coerce").astype("float64")
            work[f"raw_{col}"] = work[col]

        if work[list(BID_ASK_COLS)].isna().any().any():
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

        # Default provenance columns
        work["data_quality_status"] = "SPREAD_FALLBACK" if used_fallback else "VALID"
        work["is_repaired"] = False
        work["repair_reason"] = None
        work["max_crossed_spread_points"] = 0.0

        keep_indices: List[int] = []
        for idx in work.index:
            ts_val = work.at[idx, "timestamp"].to_pydatetime()
            sess_d = work.at[idx, "session_date"]
            et_t = work.at[idx, "et_time"]
            is_or = session_start_et <= et_t < or_end_et

            bid_ok = bool(valid_bid.at[idx])
            ask_ok = bool(valid_ask.at[idx])
            spread_ok = bool(valid_spread.at[idx])

            if bid_ok and ask_ok and spread_ok:
                keep_indices.append(idx)
                continue

            raw_vals = {c: (None if pd.isna(work.at[idx, f"raw_{c}"]) else float(work.at[idx, f"raw_{c}"])) for c in BID_ASK_COLS}

            if not bid_ok or not ask_ok:
                reason = "invalid_bid_ohlc" if not bid_ok else "invalid_ask_ohlc"
                rec = BarQualityRecord(
                    timestamp=ts_val,
                    session_date=sess_d,
                    et_time=et_t,
                    is_opening_range=is_or,
                    status="QUARANTINED",
                    reason=reason,
                    max_inversion_points=0.0,
                    raw_values=raw_vals,
                )
                quarantined_records.append(rec)
                affected_map.setdefault(sess_d, []).append(f"{et_t.strftime('%H:%M')}:{reason}")
                continue

            # Both bid OHLC and ask OHLC are valid; check crossed spread magnitude
            inversions = [
                float(work.at[idx, f"{base}_bid"]) - float(work.at[idx, f"{base}_ask"])
                for base in ("open", "high", "low", "close")
            ]
            max_inv = max(0.0, max(inversions))

            if not repair_minor_cross or max_inv > minor_cross_max_points:
                reason = (
                    f"severe_crossed_spread(max_inv={max_inv:.2f})"
                    if max_inv > minor_cross_max_points
                    else f"crossed_spread_unrepaired(max_inv={max_inv:.2f})"
                )
                rec = BarQualityRecord(
                    timestamp=ts_val,
                    session_date=sess_d,
                    et_time=et_t,
                    is_opening_range=is_or,
                    status="QUARANTINED",
                    reason=reason,
                    max_inversion_points=max_inv,
                    raw_values=raw_vals,
                )
                quarantined_records.append(rec)
                affected_map.setdefault(sess_d, []).append(f"{et_t.strftime('%H:%M')}:{reason}")
                continue

            # Defensible minor crossed-spread repair: clamp ask = max(ask, bid) without inventing synthetic prices
            repaired_vals: Dict[str, float] = {}
            for base in ("open", "high", "low", "close"):
                b_val = float(work.at[idx, f"{base}_bid"])
                a_val = float(work.at[idx, f"{base}_ask"])
                repaired_vals[f"{base}_bid"] = b_val
                repaired_vals[f"{base}_ask"] = max(a_val, b_val)

            if not _ohlc_scalars_valid(
                repaired_vals["open_ask"],
                repaired_vals["high_ask"],
                repaired_vals["low_ask"],
                repaired_vals["close_ask"],
            ):
                reason = f"post_repair_ohlc_invalid(max_inv={max_inv:.2f})"
                rec = BarQualityRecord(
                    timestamp=ts_val,
                    session_date=sess_d,
                    et_time=et_t,
                    is_opening_range=is_or,
                    status="QUARANTINED",
                    reason=reason,
                    max_inversion_points=max_inv,
                    raw_values=raw_vals,
                )
                quarantined_records.append(rec)
                affected_map.setdefault(sess_d, []).append(f"{et_t.strftime('%H:%M')}:{reason}")
                continue

            for col, val in repaired_vals.items():
                work.at[idx, col] = val

            repair_reason = f"minor_crossed_spread_clamped_ask_to_bid(max_inv={max_inv:.2f})"
            work.at[idx, "data_quality_status"] = "REPAIRED_MINOR_CROSS"
            work.at[idx, "is_repaired"] = True
            work.at[idx, "repair_reason"] = repair_reason
            work.at[idx, "max_crossed_spread_points"] = max_inv

            rec = BarQualityRecord(
                timestamp=ts_val,
                session_date=sess_d,
                et_time=et_t,
                is_opening_range=is_or,
                status="REPAIRED_MINOR_CROSS",
                reason=repair_reason,
                max_inversion_points=max_inv,
                raw_values=raw_vals,
                repaired_values=repaired_vals,
            )
            repaired_records.append(rec)
            affected_map.setdefault(sess_d, []).append(f"{et_t.strftime('%H:%M')}:{repair_reason}")
            keep_indices.append(idx)

        work = work.loc[keep_indices].copy().reset_index(drop=True)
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
            work[f"raw_{base}_bid"] = np.nan
            work[f"raw_{base}_ask"] = np.nan
        used_fallback = True
        work["data_quality_status"] = "SPREAD_FALLBACK"
        work["is_repaired"] = False
        work["repair_reason"] = None
        work["max_crossed_spread_points"] = 0.0

        for idx in work.index[~valid_mask]:
            ts_val = work.at[idx, "timestamp"].to_pydatetime()
            sess_d = work.at[idx, "session_date"]
            et_t = work.at[idx, "et_time"]
            is_or = session_start_et <= et_t < or_end_et
            quarantined_records.append(
                BarQualityRecord(
                    timestamp=ts_val,
                    session_date=sess_d,
                    et_time=et_t,
                    is_opening_range=is_or,
                    status="QUARANTINED",
                    reason="invalid_mid_ohlc",
                    max_inversion_points=0.0,
                    raw_values={
                        "open": None if pd.isna(work.at[idx, "open"]) else float(work.at[idx, "open"]),
                        "high": None if pd.isna(work.at[idx, "high"]) else float(work.at[idx, "high"]),
                        "low": None if pd.isna(work.at[idx, "low"]) else float(work.at[idx, "low"]),
                        "close": None if pd.isna(work.at[idx, "close"]) else float(work.at[idx, "close"]),
                    },
                )
            )
            affected_map.setdefault(sess_d, []).append(f"{et_t.strftime('%H:%M')}:invalid_mid_ohlc")
        work = work[valid_mask].copy().reset_index(drop=True)

    if "volume" in work.columns:
        work["volume"] = pd.to_numeric(work["volume"], errors="coerce").fillna(0.0).astype("float64")
    else:
        work["volume"] = 0.0

    if quarantined_records:
        or_quarantines = sum(1 for r in quarantined_records if r.is_opening_range)
        logger.warning(
            "ORB bar quality audit quarantined %d RTH bar(s) (%d in opening range) across %d session(s).",
            len(quarantined_records),
            or_quarantines,
            len({r.session_date for r in quarantined_records}),
        )
    if repaired_records:
        logger.info(
            "ORB bar quality audit repaired %d minor crossed-spread bar(s) with explicit provenance.",
            len(repaired_records),
        )

    rejected_rows = len(quarantined_records) + bad_ts_count
    frozen_affected = {d: tuple(reasons) for d, reasons in affected_map.items()}

    return BarLoadResult(
        bars=work,
        has_bid_ask=has_bid_ask and not used_fallback,
        used_spread_fallback=used_fallback,
        rejected_rows=rejected_rows,
        total_raw_rows=total_raw,
        quarantined_records=tuple(quarantined_records),
        repaired_records=tuple(repaired_records),
        affected_sessions=frozen_affected,
    )


def load_bars_from_csv(
    csv_path: Path,
    spread_points: float = 1.8,
    session_start_et: time = time(9, 30),
    session_end_et: time = time(16, 0),
    repair_minor_cross: bool = True,
    minor_cross_max_points: float = DEFAULT_MINOR_CROSS_MAX_POINTS,
    apply_us_calendar: bool = False,
) -> BarLoadResult:
    """Load cached Capital.com CSV bars and prepare cash-session DataFrame."""
    raw_df = pd.read_csv(csv_path)
    return prepare_cash_session_bars(
        raw_df,
        spread_points=spread_points,
        session_start_et=session_start_et,
        session_end_et=session_end_et,
        repair_minor_cross=repair_minor_cross,
        minor_cross_max_points=minor_cross_max_points,
        apply_us_calendar=apply_us_calendar,
    )


def compute_prior_daily_atr(
    cash_bars: pd.DataFrame,
    period: int = 14,
    exclude_us_holidays: bool = False,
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

    work = cash_bars
    if exclude_us_holidays:
        work = work[~work["session_date"].map(is_us_equity_holiday)]
        if work.empty:
            return {}

    daily = (
        work.sort_values("timestamp", ascending=True)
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
