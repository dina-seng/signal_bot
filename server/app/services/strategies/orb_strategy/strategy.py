"""5-Minute Opening Range Breakout (ORB) Strategy (Zarattini, Barbon, Aziz, 2024).

Rules (strict adherence to paper):
- Timeframe: 5-minute bars (US equity Regular Trading Hours: 09:30-16:00 ET).
- Opening Range: High and Low of the first 5-minute candle (09:30-09:35 ET).
- Direction Filter:
  - First 5-min candle closes > open (Green) -> ONLY Long (BUY) entries allowed.
  - First 5-min candle closes < open (Red)   -> ONLY Short (SELL) entries allowed.
  - First 5-min candle closes == open (Doji) -> No trade.
- Entry: Trigger when price breaks the High (Long) or Low (Short) of the first
  5-minute candle before 11:30 AM ET (09:35 <= bar_open_et < 11:30).
- Risk Management:
  - Stop Loss distance = 10% of the 14-day Daily ATR (computed strictly from
    prior completed trading days, zero lookahead).
  - Exit: NO fixed Take Profit; hold until Stop Loss is hit or End of Day
    (4:00 PM ET).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple
from zoneinfo import ZoneInfo

from app.schemas.indicators import IndicatorAnalysisResponse
from app.schemas.liquidity import AdvancedStructureAnalysisResponse
from app.schemas.signal import ScoreBreakdown, SignalDirection
from app.schemas.structure import MultiTimeframeStructureResponse
from app.services.indicators.atr_calculator import ATRCalculator
from app.services.strategies.base import BaseStrategy, StrategyResult

NY_TZ = ZoneInfo("America/New_York")
TF_5M = timedelta(minutes=5)


@dataclass(frozen=True)
class ORBConfig:
    """Configuration for the 5-minute Opening Range Breakout strategy."""

    or_start_et: Tuple[int, int] = (9, 30)
    or_end_et: Tuple[int, int] = (9, 35)
    entry_cutoff_et: Tuple[int, int] = (11, 30)
    eod_exit_et: Tuple[int, int] = (16, 0)
    atr_period: int = 14
    atr_stop_fraction: float = 0.10
    breakout_mode: str = "stop_order"  # "stop_order" (paper) or "close"


@dataclass(frozen=True)
class OpeningRange:
    """First 5-minute NY Opening Range (09:30-09:35 ET) for one session day."""

    session_date: date
    or_open: float
    or_high: float
    or_low: float
    or_close: float
    direction: Optional[SignalDirection]
    completed_at: datetime


def _ensure_utc(ts: datetime) -> datetime:
    if ts.tzinfo is None:
        return ts.replace(tzinfo=timezone.utc)
    return ts.astimezone(timezone.utc)


def _bar_attr(bar: Any, key: str) -> Any:
    return bar[key] if isinstance(bar, dict) else getattr(bar, key)


def _minutes_of_day(ny_dt: datetime) -> int:
    return ny_dt.hour * 60 + ny_dt.minute


def compute_opening_ranges(
    candles_5m: Sequence[Any],
    or_start_et: Tuple[int, int] = (9, 30),
) -> Dict[date, OpeningRange]:
    """Extract the 09:30-09:35 ET 5-minute Opening Range per NY session date."""
    target_m = or_start_et[0] * 60 + or_start_et[1]
    ranges: Dict[date, OpeningRange] = {}

    for bar in candles_5m:
        ts_utc = _ensure_utc(_bar_attr(bar, "timestamp"))
        ny_dt = ts_utc.astimezone(NY_TZ)
        if ny_dt.weekday() >= 5:
            continue
        if _minutes_of_day(ny_dt) != target_m:
            continue

        sess_date = ny_dt.date()
        o = float(_bar_attr(bar, "open"))
        h = float(_bar_attr(bar, "high"))
        l = float(_bar_attr(bar, "low"))
        c = float(_bar_attr(bar, "close"))
        if c > o:
            direction: Optional[SignalDirection] = SignalDirection.BUY
        elif c < o:
            direction = SignalDirection.SELL
        else:
            direction = None

        ranges[sess_date] = OpeningRange(
            session_date=sess_date,
            or_open=o,
            or_high=h,
            or_low=l,
            or_close=c,
            direction=direction,
            completed_at=ts_utc + TF_5M,
        )
    return ranges


def compute_prior_daily_atr_from_daily_bars(
    daily_bars: Sequence[Any],
    period: int = 14,
) -> Dict[date, float]:
    """Compute Daily ATR(14) from Alpaca Daily bars mapped strictly from prior days.

    Supports either a sequence of CandleCreate/bar objects or a pandas DataFrame
    returned by ``AlpacaProvider.fetch_historical_bars(symbol, "1d", ...)``.
    """
    records: List[Tuple[date, float, float, float]] = []
    if hasattr(daily_bars, "itertuples"):
        for row in daily_bars.itertuples(index=False):
            ts_utc = _ensure_utc(row.timestamp.to_pydatetime())
            ny_date = ts_utc.astimezone(NY_TZ).date()
            records.append((ny_date, float(row.high), float(row.low), float(row.close)))
    else:
        for bar in daily_bars:
            ts_utc = _ensure_utc(_bar_attr(bar, "timestamp"))
            ny_date = ts_utc.astimezone(NY_TZ).date()
            records.append(
                (
                    ny_date,
                    float(_bar_attr(bar, "high")),
                    float(_bar_attr(bar, "low")),
                    float(_bar_attr(bar, "close")),
                )
            )

    records.sort(key=lambda r: r[0])
    if len(records) <= period:
        return {}

    dates = [r[0] for r in records]
    highs = [r[1] for r in records]
    lows = [r[2] for r in records]
    closes = [r[3] for r in records]
    atr_series = ATRCalculator().calculate_atr_series(
        highs=highs, lows=lows, closes=closes, period=period
    )
    out: Dict[date, float] = {}
    for idx in range(1, len(dates)):
        prev_atr = atr_series[idx - 1]
        if prev_atr is not None and prev_atr > 0:
            out[dates[idx]] = float(prev_atr)
    return out


def compute_prior_daily_atr(
    candles_5m: Sequence[Any],
    period: int = 14,
) -> Dict[date, float]:
    """Compute Daily RTH ATR(14) mapped strictly from prior completed days.

    For session date ``d``, returns the ATR(14) computed from Daily RTH bars
    ending on the trading day immediately preceding ``d`` (zero lookahead).
    """
    daily_buckets: Dict[date, List[Tuple[datetime, float, float, float, float]]] = {}
    for bar in candles_5m:
        ts_utc = _ensure_utc(_bar_attr(bar, "timestamp"))
        ny_dt = ts_utc.astimezone(NY_TZ)
        if ny_dt.weekday() >= 5:
            continue
        m = _minutes_of_day(ny_dt)
        if not (9 * 60 + 30 <= m < 16 * 60):
            continue
        daily_buckets.setdefault(ny_dt.date(), []).append(
            (
                ts_utc,
                float(_bar_attr(bar, "open")),
                float(_bar_attr(bar, "high")),
                float(_bar_attr(bar, "low")),
                float(_bar_attr(bar, "close")),
            )
        )

    ordered_dates = sorted(daily_buckets)
    if len(ordered_dates) <= period:
        return {}

    highs: List[float] = []
    lows: List[float] = []
    closes: List[float] = []
    for d in ordered_dates:
        day_bars = sorted(daily_buckets[d], key=lambda x: x[0])
        highs.append(max(b[2] for b in day_bars))
        lows.append(min(b[3] for b in day_bars))
        closes.append(day_bars[-1][4])

    atr_series = ATRCalculator().calculate_atr_series(
        highs=highs, lows=lows, closes=closes, period=period
    )
    out: Dict[date, float] = {}
    for idx in range(1, len(ordered_dates)):
        prev_atr = atr_series[idx - 1]
        if prev_atr is not None and prev_atr > 0:
            out[ordered_dates[idx]] = float(prev_atr)
    return out


class ORBStrategy(BaseStrategy):
    """5-Minute Opening Range Breakout (Zarattini, Barbon, Aziz, 2024)."""

    def __init__(self, config: Optional[ORBConfig] = None) -> None:
        self.config = config or ORBConfig()

    @property
    def name(self) -> str:
        return "Strategy B (5m ORB Paper)"

    def supports_symbol(self, symbol: str) -> bool:
        """US100 5m ORB is dedicated exclusively to US100 (and QQQ in unit backtests)."""
        clean = str(symbol or "").strip().upper().replace("%2F", "/")
        return clean in {"US100", "QQQ"}

    @staticmethod
    def _wait_result(strategy_name: str, reason: str, **meta: Any) -> StrategyResult:
        return StrategyResult(
            strategy_name=strategy_name,
            direction=SignalDirection.WAIT,
            score=0.0,
            reasons=[reason],
            metadata=meta,
            score_breakdown=ScoreBreakdown(
                structure_score=0.0,
                liquidity_score=0.0,
                indicators_score=0.0,
                price_action_score=0.0,
                total_score=0.0,
                is_qualified=False,
            ),
        )

    @staticmethod
    def _is_breakout_bar(
        bar: Any,
        opening_range: OpeningRange,
        breakout_mode: str,
    ) -> Tuple[bool, float]:
        """Return (triggered, raw_entry_price) for the given 5m bar."""
        direction = opening_range.direction
        if direction is None:
            return False, 0.0
        o = float(_bar_attr(bar, "open"))
        h = float(_bar_attr(bar, "high"))
        l = float(_bar_attr(bar, "low"))
        c = float(_bar_attr(bar, "close"))

        if breakout_mode == "close":
            if direction == SignalDirection.BUY and c > opening_range.or_high:
                return True, c
            if direction == SignalDirection.SELL and c < opening_range.or_low:
                return True, c
            return False, 0.0

        # Default: paper's stop-entry order placed at OR High (Long) or OR Low (Short)
        if direction == SignalDirection.BUY and h >= opening_range.or_high:
            return True, max(o, opening_range.or_high)
        if direction == SignalDirection.SELL and l <= opening_range.or_low:
            return True, min(o, opening_range.or_low)
        return False, 0.0

    def evaluate_bar_window(
        self,
        symbol: str,
        bars_5m: Sequence[Any],
        daily_atr: Optional[float] = None,
    ) -> StrategyResult:
        """Evaluate the latest closed 5m bar in ``bars_5m`` with zero lookahead."""
        if not bars_5m:
            return self._wait_result(self.name, "NO_DATA: Empty 5m bar sequence")

        current_bar = bars_5m[-1]
        ts_utc = _ensure_utc(_bar_attr(current_bar, "timestamp"))
        ny_dt = ts_utc.astimezone(NY_TZ)
        m = _minutes_of_day(ny_dt)

        or_end_m = self.config.or_end_et[0] * 60 + self.config.or_end_et[1]
        cutoff_m = self.config.entry_cutoff_et[0] * 60 + self.config.entry_cutoff_et[1]

        if ny_dt.weekday() >= 5 or not (or_end_m <= m < cutoff_m):
            return self._wait_result(
                self.name,
                "OUTSIDE_ORB_WINDOW: Bar outside 09:35-11:30 ET entry window",
                ny_time=ny_dt.isoformat(),
            )

        sess_date = ny_dt.date()
        try:
            from orb_us100.calendar import get_session_schedule

            sched = get_session_schedule(sess_date)
            if not sched.is_trading_day:
                return self._wait_result(
                    self.name,
                    f"MARKET_HOLIDAY: {sched.reason or 'Non-trading day'}",
                    session_date=sess_date.isoformat(),
                )
        except ImportError:
            pass
        session_bars = [
            b
            for b in bars_5m
            if _ensure_utc(_bar_attr(b, "timestamp")).astimezone(NY_TZ).date() == sess_date
            and _ensure_utc(_bar_attr(b, "timestamp")) <= ts_utc
        ]
        ranges = compute_opening_ranges(session_bars, or_start_et=self.config.or_start_et)
        opening_range = ranges.get(sess_date)
        if opening_range is None:
            return self._wait_result(
                self.name,
                "OR_MISSING: Missing 09:30-09:35 ET Opening Range candle",
                session_date=sess_date.isoformat(),
            )

        if opening_range.direction is None:
            return self._wait_result(
                self.name,
                "OR_DOJI: First 5m candle closed flat (open == close); no directional bias",
                session_date=sess_date.isoformat(),
            )

        eff_atr = daily_atr
        if eff_atr is None:
            atr_map = compute_prior_daily_atr(
                [b for b in bars_5m if _ensure_utc(_bar_attr(b, "timestamp")) <= ts_utc],
                period=self.config.atr_period,
            )
            eff_atr = atr_map.get(sess_date)

        if eff_atr is None or eff_atr <= 0:
            return self._wait_result(
                self.name,
                f"ATR_WARMUP: Need {self.config.atr_period} prior Daily RTH sessions",
                session_date=sess_date.isoformat(),
            )

        # Ensure this is the FIRST breakout on this session date
        for prev_bar in session_bars[:-1]:
            prev_ts = _ensure_utc(_bar_attr(prev_bar, "timestamp"))
            prev_m = _minutes_of_day(prev_ts.astimezone(NY_TZ))
            if or_end_m <= prev_m < cutoff_m:
                prev_hit, _ = self._is_breakout_bar(
                    prev_bar, opening_range, self.config.breakout_mode
                )
                if prev_hit:
                    return self._wait_result(
                        self.name,
                        "ORB_ALREADY_TRIGGERED: Session already triggered an ORB entry",
                        session_date=sess_date.isoformat(),
                    )

        triggered, raw_entry = self._is_breakout_bar(
            current_bar, opening_range, self.config.breakout_mode
        )
        if not triggered:
            return self._wait_result(
                self.name,
                "NO_BREAKOUT: Price has not broken the 5m Opening Range boundary",
                session_date=sess_date.isoformat(),
                or_high=opening_range.or_high,
                or_low=opening_range.or_low,
                bias=opening_range.direction.value,
            )

        sl_distance = round(self.config.atr_stop_fraction * eff_atr, 5)
        entry = round(raw_entry, 5)
        direction = opening_range.direction
        if direction == SignalDirection.BUY:
            stop_loss = round(entry - sl_distance, 5)
            breach = opening_range.or_high
        else:
            stop_loss = round(entry + sl_distance, 5)
            breach = opening_range.or_low

        return StrategyResult(
            strategy_name=self.name,
            direction=direction,
            score=85.0,
            reasons=[
                f"5M_ORB_{direction.value}: broke {breach:.2f} (09:30 bar bias {direction.value})",
                f"SL @ {stop_loss:.2f} (10% of Daily ATR14 ${eff_atr:.2f} = ${sl_distance:.2f}); EOD exit 15:55 ET",
            ],
            metadata={
                "session_date": sess_date.isoformat(),
                "or_open": opening_range.or_open,
                "or_high": opening_range.or_high,
                "or_low": opening_range.or_low,
                "or_close": opening_range.or_close,
                "daily_atr_14": round(eff_atr, 5),
                "sl_distance": sl_distance,
                "exit_rule": "SL_OR_EOD_1555_ET",
            },
            score_breakdown=ScoreBreakdown(
                structure_score=35.0,
                liquidity_score=30.0,
                indicators_score=0.0,
                price_action_score=20.0,
                total_score=85.0,
                is_qualified=True,
            ),
            entry_price=entry,
            stop_loss=stop_loss,
            take_profit_1=None,
            risk_reward=None,
            breach_point=breach,
        )

    def analyze(
        self,
        symbol: str,
        timeframe: str,
        candles: Sequence[Any],
        indicators: Optional[IndicatorAnalysisResponse] = None,
        structure: Optional[AdvancedStructureAnalysisResponse] = None,
        mtf: Optional[MultiTimeframeStructureResponse] = None,
        candles_15m: Optional[Sequence[Any]] = None,
        **kwargs: Any,
    ) -> StrategyResult:
        """BaseStrategy entrypoint evaluating a 5-minute bar sequence."""
        bars_5m = kwargs.get("candles_5m") or candles
        daily_atr = kwargs.get("daily_atr")
        return self.evaluate_bar_window(
            symbol=symbol,
            bars_5m=bars_5m,
            daily_atr=daily_atr,
        )
