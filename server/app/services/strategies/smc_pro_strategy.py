"""SMC Pro v2.5 — faithful port of the Pine source ``swing.txt``.

Reference: ``swing.txt`` (Pine v6, "SMC Pro — Visual Analysis Only [v2.5]").
The Pine indicator is visual-only (no alerts, no score, no SL/TP). The
``StrategyResult`` score, SL/TP fields and downstream execution are integration
additions of this Python system, not Pine rules.

The state machine below mirrors the Pine script bar-by-bar, in the same order:
structure state -> sweeps -> pivot updates -> zone management -> zone creation
-> setup track -> MTF display -> bearish/bullish candle extremes (last).

All candles used by a decision are closed. Pivots use an explicit 5/5 lag, and
the 15m/60m/240m EMA50 context uses the last *closed* higher-timeframe bar.
"""

from dataclasses import dataclass, field
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Sequence, Tuple

from app.schemas.indicators import IndicatorAnalysisResponse
from app.schemas.liquidity import AdvancedStructureAnalysisResponse
from app.schemas.signal import ScoreBreakdown, SignalDirection
from app.schemas.structure import MultiTimeframeStructureResponse, SwingType
from app.services.indicators.ema_calculator import EMACalculator
from app.services.market_data.freshness import ensure_utc_datetime, filter_closed_candles
from app.services.strategies.base import BaseStrategy, StrategyResult
from app.services.structure.swing_detector import SwingDetector


@dataclass(frozen=True)
class _Bar:
    index: int
    timestamp: datetime
    open: float
    high: float
    low: float
    close: float


@dataclass
class _Zone:
    """Pine arrays zDir/zType/zTop/zBot/zBar/zTap."""

    direction: int  # 1 = bullish, -1 = bearish (Pine zDir)
    kind: int  # 0 = OB, 1 = FVG (Pine zType)
    top: float
    bot: float
    bar: int
    tap: bool = False


@dataclass(frozen=True)
class _Setup:
    side: str
    bar: int
    sweep_bar: int
    sweep_level: float
    break_bar: int
    break_event: str
    zone_bar: int
    zone_kind: str
    tap_bar: int
    equilibrium: float
    discount: bool


@dataclass
class _MachineResult:
    setups: List[_Setup] = field(default_factory=list)
    events: List[Dict[str, Any]] = field(default_factory=list)
    last_ph: Optional[float] = None
    last_pl: Optional[float] = None
    range_hi: Optional[float] = None
    range_lo: Optional[float] = None
    eq_h: Optional[float] = None
    eq_l: Optional[float] = None
    struct_trend: int = 0
    last_evt: str = "—"
    swept_hi: Optional[float] = None
    swept_lo: Optional[float] = None
    ph_l: int = 0
    ph_s: int = 0
    sw_bar_l: Optional[int] = None
    sw_bar_s: Optional[int] = None
    break_bar_l: Optional[int] = None
    break_bar_s: Optional[int] = None
    break_event_l: str = "—"
    break_event_s: str = "—"
    zones: List[_Zone] = field(default_factory=list)
    equilibrium: Optional[float] = None


class SMCProStrategy(BaseStrategy):
    """Pine v2.5 SMC Pro state machine with no session gate and no MTF veto."""

    # swing.txt:10-13
    PIVOT_LEFT = 5
    PIVOT_RIGHT = 5
    ATR_PERIOD = 14
    DISPLACEMENT_ATR_MULT = 1.0

    # swing.txt:16-18,21
    EQUAL_LEVEL_TOLERANCE_ATR = 0.15
    SWEEP_EPSILON_ATR = 0.10
    SEQUENCE_MAX_BARS = 20
    ZONE_LIFE_BARS = 120

    # swing.txt:25-27,190-198 — display-only MTF chain
    MTF_TIMEFRAMES = ("15m", "60m", "240m")
    EMA_PERIOD = 50

    # Integration only (not a Pine rule)
    RR = 3.0

    _MIN_BARS = PIVOT_LEFT + PIVOT_RIGHT + 2

    def __init__(self) -> None:
        self.swing_detector = SwingDetector()
        self.ema_calculator = EMACalculator()

    @property
    def name(self) -> str:
        return "SMC_PRO"

    # ------------------------------------------------------------------
    # BaseStrategy interface
    # ------------------------------------------------------------------

    def analyze(
        self,
        symbol: str,
        timeframe: str,
        candles: Sequence[Any],
        indicators: IndicatorAnalysisResponse,
        structure: AdvancedStructureAnalysisResponse,
        mtf: Optional[MultiTimeframeStructureResponse] = None,
        candles_15m: Optional[Sequence[Any]] = None,
        **kwargs: Any,
    ) -> StrategyResult:
        """Run the faithful Pine state machine and emit an SMC_PRO result."""
        bars = self._closed_bars(candles, timeframe, kwargs.get("as_of"))
        if len(bars) < self._MIN_BARS:
            return self._no_setup(
                f"INSUFFICIENT_DATA: need >= {self._MIN_BARS} closed candles, got {len(bars)}",
                bars=bars,
            )

        machine = self._run_state_machine(bars)
        current_price = float(getattr(indicators, "current_price", bars[-1].close))
        mtf_str, mtf_details = self._mtf_bias(
            symbol=symbol,
            timeframe=timeframe,
            primary_candles=candles,
            kwargs=kwargs,
            mtf=mtf,
        )

        metadata: Dict[str, Any] = {
            "engine": "SMC_PRO_v2.5",
            "source": "swing.txt (Pine v6, visual-only)",
            "pivot_lag": f"{self.PIVOT_LEFT}/{self.PIVOT_RIGHT}",
            "eq_tolerance_atr": self.EQUAL_LEVEL_TOLERANCE_ATR,
            "sweep_depth_atr": self.SWEEP_EPSILON_ATR,
            "sequence_max_bars": self.SEQUENCE_MAX_BARS,
            "zone_life_bars": self.ZONE_LIFE_BARS,
            "struct_trend": machine.struct_trend,
            "last_event": machine.last_evt,
            "last_ph": machine.last_ph,
            "last_pl": machine.last_pl,
            "eqh_level": machine.eq_h,
            "eql_level": machine.eq_l,
            "equilibrium": machine.equilibrium,
            "setup_track": self._track_label(machine),
            "active_zones": len(machine.zones),
            "swept_hi_level": machine.swept_hi,
            "swept_lo_level": machine.swept_lo,
            "mtf_bias": mtf_str,
            "mtf_bias_details": mtf_details,
            "mtf_is_display_only": True,
            "session_window_is_visual_only": True,
            "setup_events": [self._setup_dict(s) for s in machine.setups[-12:]],
            "recent_events": machine.events[-12:],
        }

        # Pine fires setupLong/setupShort only on the bar where the one-shot
        # tap occurs (bar_index), never on later bars. Re-emitting an older
        # setup on every subsequent evaluation would create stale duplicate
        # candidates in scan/backtest loops.
        setup = machine.setups[-1] if machine.setups else None
        if setup is not None and setup.bar != len(bars) - 1:
            setup = None
        if setup is None:
            return self._no_setup(
                "SMC_PRO v2.5: no Pine setupLong/setupShort on closed candles.",
                bars=bars,
                metadata=metadata,
            )

        direction = SignalDirection.BUY if setup.side == "LONG" else SignalDirection.SELL
        stop_loss = setup.equilibrium  # overwritten below using the tapped zone
        for zone in machine.zones:
            if zone.bar == setup.zone_bar:
                stop_loss = zone.bot if direction == SignalDirection.BUY else zone.top
                break
        take_profit_1 = round(
            current_price + self.RR * abs(current_price - stop_loss)
            if direction == SignalDirection.BUY
            else current_price - self.RR * abs(current_price - stop_loss),
            5,
        )
        stop_loss = round(stop_loss, 5)
        metadata["setup"] = self._setup_dict(setup)

        return StrategyResult(
            strategy_name="SMC_PRO",
            direction=direction,
            score=100.0,
            reasons=[
                f"SMC_PRO v2.5 {setup.side} SETUP @ bar {setup.bar}: "
                f"sweep[{setup.sweep_bar}] -> {setup.break_event} @ {setup.break_bar} "
                f"-> {setup.zone_kind} tap @ {setup.tap_bar} "
                f"(equilibrium {setup.equilibrium:.5f})."
            ],
            metadata=metadata,
            score_breakdown=self._breakdown(100.0, True),
            entry_price=current_price,
            stop_loss=stop_loss,
            take_profit_1=take_profit_1,
            risk_reward=self.RR,
        )

    # ------------------------------------------------------------------
    # Candle preparation
    # ------------------------------------------------------------------

    @staticmethod
    def _value(candle: Any, key: str) -> Any:
        if isinstance(candle, dict):
            return candle.get(key)
        return getattr(candle, key, None)

    @classmethod
    def _closed_bars(
        cls, candles: Optional[Sequence[Any]], timeframe: str, as_of: Optional[datetime]
    ) -> List[_Bar]:
        """Return fully closed candles, chronologically ordered.

        Dict candles are normalised to attribute-style objects because
        ``filter_closed_candles`` reads ``candle.timestamp`` directly; without
        this conversion the time filter silently fails open for dict inputs.
        """
        if not candles:
            return []
        tf = str(timeframe or "").lower().strip() or "1h"
        kept: List[Any] = []
        for candle in candles:
            if cls._value(candle, "is_closed") is False:
                continue
            kept.append(
                SimpleNamespace(**candle) if isinstance(candle, dict) else candle
            )
        try:
            closed = filter_closed_candles(kept, timeframe=tf, as_of=as_of)
        except Exception:
            closed = list(kept)
        closed.sort(
            key=lambda c: ensure_utc_datetime(cls._value(c, "timestamp"))
            or datetime.min.replace(tzinfo=timezone.utc)
        )

        bars: List[_Bar] = []
        for i, candle in enumerate(closed):
            ts = ensure_utc_datetime(cls._value(candle, "timestamp"))
            if ts is None:
                continue
            try:
                bars.append(
                    _Bar(
                        index=i,
                        timestamp=ts,
                        open=float(cls._value(candle, "open")),
                        high=float(cls._value(candle, "high")),
                        low=float(cls._value(candle, "low")),
                        close=float(cls._value(candle, "close")),
                    )
                )
            except (TypeError, ValueError):
                continue
        return bars

    # ------------------------------------------------------------------
    # Pine state machine
    # ------------------------------------------------------------------

    @staticmethod
    def _atr_series(bars: Sequence[_Bar], period: int = 14) -> List[float]:
        """Wilder ATR with expanding SMA seed (Pine ``ta.atr`` equivalent)."""
        if not bars:
            return []
        trs: List[float] = []
        for i, bar in enumerate(bars):
            if i == 0:
                trs.append(bar.high - bar.low)
            else:
                prev_close = bars[i - 1].close
                trs.append(
                    max(
                        bar.high - bar.low,
                        abs(bar.high - prev_close),
                        abs(bar.low - prev_close),
                    )
                )
        atr: List[float] = []
        for i, tr in enumerate(trs):
            if i == 0:
                atr.append(tr)
            elif i < period:
                atr.append(sum(trs[: i + 1]) / (i + 1))
            else:
                atr.append((atr[-1] * (period - 1) + tr) / period)
        return atr

    def _pivot_map(self, bars: Sequence[_Bar]) -> Dict[int, set]:
        """Pine ``ta.pivothigh/low(high/low,5,5)`` confirmed at bar k+5."""
        detected = self.swing_detector.detect_swings(
            bars,
            lookback_left=self.PIVOT_LEFT,
            lookback_right=self.PIVOT_RIGHT,
        )
        result: Dict[int, set] = {}
        for swing in detected:
            idx = int(swing.index)
            kind = "HIGH" if swing.swing_type == SwingType.SWING_HIGH else "LOW"
            result.setdefault(idx, set()).add(kind)
        return result

    def _run_state_machine(self, bars: Sequence[_Bar]) -> _MachineResult:
        """Bar-by-bar port of swing.txt:38-187 and 239-245."""
        state = _MachineResult()
        atr_series = self._atr_series(bars, self.ATR_PERIOD)
        pivots = self._pivot_map(bars)

        bear_h: Optional[float] = None
        bear_l: Optional[float] = None
        bull_h: Optional[float] = None
        bull_l: Optional[float] = None

        for i, bar in enumerate(bars):
            atr = atr_series[i] if atr_series else max(bar.high - bar.low, 1e-9)

            # --- Structure (swing.txt:48-64) ----------------------------
            c_body = abs(bar.close - bar.open)
            bull_break = state.last_ph is not None and bar.close > state.last_ph
            bear_break = state.last_pl is not None and bar.close < state.last_pl
            is_disp = c_body > self.DISPLACEMENT_ATR_MULT * atr
            choch_bull = bull_break and state.struct_trend < 0
            choch_bear = bear_break and state.struct_trend > 0
            if bull_break:
                state.last_evt = "CHoCH+" if choch_bull else "BOS+"
                state.struct_trend = 1
                state.last_ph = None
                state.eq_h = None
            if bear_break:
                state.last_evt = "CHoCH-" if choch_bear else "BOS-"
                state.struct_trend = -1
                state.last_pl = None
                state.eq_l = None

            # --- Liquidity sweeps (swing.txt:67-72) ---------------------
            sweep_low = (
                state.last_pl is not None
                and state.last_pl != state.swept_lo
                and bar.low < state.last_pl - self.SWEEP_EPSILON_ATR * atr
                and bar.close > state.last_pl
            )
            sweep_high = (
                state.last_ph is not None
                and state.last_ph != state.swept_hi
                and bar.high > state.last_ph + self.SWEEP_EPSILON_ATR * atr
                and bar.close < state.last_ph
            )
            if sweep_low:
                state.swept_lo = state.last_pl
            if sweep_high:
                state.swept_hi = state.last_ph

            # --- New confirmed pivots (swing.txt:73-85) ----------------
            confirmed = pivots.get(i - self.PIVOT_RIGHT, set())
            if "HIGH" in confirmed:
                # Pine's ta.pivothigh at bar i returns the high of bar i-RIGHT.
                pivot_bar = bars[i - self.PIVOT_RIGHT]
                ph_value = pivot_bar.high
                if (
                    state.last_ph is not None
                    and abs(ph_value - state.last_ph)
                    < self.EQUAL_LEVEL_TOLERANCE_ATR * atr
                ):
                    state.eq_h = ph_value
                state.last_ph = ph_value
                state.range_hi = ph_value
            if "LOW" in confirmed:
                pivot_bar = bars[i - self.PIVOT_RIGHT]
                pl_value = pivot_bar.low
                if (
                    state.last_pl is not None
                    and abs(pl_value - state.last_pl)
                    < self.EQUAL_LEVEL_TOLERANCE_ATR * atr
                ):
                    state.eq_l = pl_value
                state.last_pl = pl_value
                state.range_lo = pl_value

            if state.range_hi is not None and state.range_lo is not None:
                state.equilibrium = (state.range_hi + state.range_lo) / 2.0
            in_discount = (
                state.equilibrium is not None and bar.close < state.equilibrium
            )

            # --- Zone management (swing.txt:109-151) -------------------
            tap_bull = False
            tap_bear = False
            tap_bull_top: Optional[float] = None
            tap_bear_bot: Optional[float] = None
            for zone in reversed(state.zones):
                remove = i - zone.bar > self.ZONE_LIFE_BARS
                if not remove:
                    if zone.direction > 0:
                        if bar.low < zone.bot:
                            remove = True
                        elif not zone.tap and bar.low <= zone.top:
                            zone.tap = True
                            tap_bull = True
                            tap_bull_top = zone.top
                    else:
                        if bar.high > zone.top:
                            remove = True
                        elif not zone.tap and bar.high >= zone.bot:
                            zone.tap = True
                            tap_bear = True
                            tap_bear_bot = zone.bot
                if remove:
                    state.zones.remove(zone)

            # --- Zone creation (swing.txt:153-162) ---------------------
            if is_disp:
                if bar.close > bar.open:
                    if bear_h is not None and bear_l is not None and bear_h > bear_l:
                        state.zones.append(_Zone(1, 0, bear_h, bear_l, i))
                    if i >= 2 and bar.low > bars[i - 2].high:
                        state.zones.append(_Zone(1, 1, bar.low, bars[i - 2].high, i))
                elif bar.close < bar.open:
                    if bull_h is not None and bull_l is not None and bull_h > bull_l:
                        state.zones.append(_Zone(-1, 0, bull_h, bull_l, i))
                    if i >= 2 and bar.high < bars[i - 2].low:
                        state.zones.append(_Zone(-1, 1, bars[i - 2].low, bar.high, i))

            # --- Setup track (swing.txt:164-187) ----------------------
            if sweep_low and state.ph_l == 0:
                state.ph_l = 1
                state.sw_bar_l = i
            if sweep_high and state.ph_s == 0:
                state.ph_s = 1
                state.sw_bar_s = i
            if bull_break and state.ph_l == 1 and state.sw_bar_l is not None:
                if i - state.sw_bar_l <= self.SEQUENCE_MAX_BARS:
                    state.ph_l = 2
                    state.break_bar_l = i
                    state.break_event_l = state.last_evt
            if bear_break and state.ph_s == 1 and state.sw_bar_s is not None:
                if i - state.sw_bar_s <= self.SEQUENCE_MAX_BARS:
                    state.ph_s = 2
                    state.break_bar_s = i
                    state.break_event_s = state.last_evt
            if state.ph_l == 1 and state.sw_bar_l is not None:
                if i - state.sw_bar_l > self.SEQUENCE_MAX_BARS:
                    state.ph_l = 0
            if state.ph_s == 1 and state.sw_bar_s is not None:
                if i - state.sw_bar_s > self.SEQUENCE_MAX_BARS:
                    state.ph_s = 0

            setup_long = state.ph_l == 2 and tap_bull and in_discount
            setup_short = state.ph_s == 2 and tap_bear and not in_discount
            if setup_long:
                state.setups.append(
                    _Setup(
                        side="LONG",
                        bar=i,
                        sweep_bar=int(state.sw_bar_l or 0),
                        sweep_level=float(state.swept_lo or 0.0),
                        break_bar=int(state.break_bar_l or i),
                        break_event=state.break_event_l,
                        zone_bar=next(
                            (z.bar for z in state.zones if z.direction > 0 and z.tap),
                            i,
                        ),
                        zone_kind="OB",
                        tap_bar=i,
                        equilibrium=float(state.equilibrium or 0.0),
                        discount=True,
                    )
                )
                state.ph_l = 0
            if setup_short:
                state.setups.append(
                    _Setup(
                        side="SHORT",
                        bar=i,
                        sweep_bar=int(state.sw_bar_s or 0),
                        sweep_level=float(state.swept_hi or 0.0),
                        break_bar=int(state.break_bar_s or i),
                        break_event=state.break_event_s,
                        zone_bar=next(
                            (z.bar for z in state.zones if z.direction < 0 and z.tap),
                            i,
                        ),
                        zone_kind="OB",
                        tap_bar=i,
                        equilibrium=float(state.equilibrium or 0.0),
                        discount=False,
                    )
                )
                state.ph_s = 0

            state.events.append(
                {
                    "bar": i,
                    "event": state.last_evt,
                    "sweep_low": sweep_low,
                    "sweep_high": sweep_high,
                    "displacement": is_disp,
                    "tap_bull": tap_bull,
                    "tap_bear": tap_bear,
                    "tap_bull_top": tap_bull_top,
                    "tap_bear_bot": tap_bear_bot,
                    "in_discount": in_discount,
                    "equilibrium": state.equilibrium,
                    "active_zones": len(state.zones),
                    "ph_l": state.ph_l,
                    "ph_s": state.ph_s,
                    "setup_long": setup_long,
                    "setup_short": setup_short,
                }
            )

            # --- Candle extremes for OB capture (swing.txt:239-245) ----
            if bar.close < bar.open:
                bear_h, bear_l = bar.high, bar.low
            if bar.close > bar.open:
                bull_h, bull_l = bar.high, bar.low

        return state

    # ------------------------------------------------------------------
    # MTF — display only (swing.txt:189-198)
    # ------------------------------------------------------------------

    @staticmethod
    def _arrow(value: int) -> str:
        return "▲" if value > 0 else "▼" if value < 0 else "—"

    def _mtf_bias(
        self,
        symbol: str,
        timeframe: str,
        primary_candles: Sequence[Any],
        kwargs: Dict[str, Any],
        mtf: Optional[MultiTimeframeStructureResponse],
    ) -> Tuple[str, Dict[str, Any]]:
        """Reproduce ``f_bias`` for 15m/60m/240m from closed candles only."""
        candle_map = kwargs.get("candles_dict") or {}
        if not isinstance(candle_map, dict):
            candle_map = {}
        primary_tf = str(timeframe or "").lower().strip()

        values: Dict[str, Dict[str, Any]] = {}
        for tf in self.MTF_TIMEFRAMES:
            source = (
                kwargs.get(f"candles_{tf}")
                or candle_map.get(tf)
                or candle_map.get(tf.upper())
            )
            if source is None and primary_tf == tf:
                source = primary_candles
            # Pine calls 60/240 "60"/"240"; accept "1h"/"4h" aliases too.
            if source is None:
                source = candle_map.get({"60m": "1h", "240m": "4h"}.get(tf, ""))
            bias = 0
            ema_value: Optional[float] = None
            close_value: Optional[float] = None
            if source:
                closed = self._closed_bars(source, tf, kwargs.get("as_of"))
                if len(closed) >= self.EMA_PERIOD:
                    closes = [b.close for b in closed]
                    series = self.ema_calculator.calculate_ema_series(closes, self.EMA_PERIOD)
                    ema_value = series[-1] if series else None
                    close_value = closes[-1]
                    if ema_value is not None:
                        bias = 1 if close_value > ema_value else -1 if close_value < ema_value else 0
                        ema_value = round(float(ema_value), 5)
            values[tf] = {
                "bias": bias,
                "ema50": ema_value,
                "close": close_value,
                "closed_candles_only": True,
            }

        display = " · ".join(
            f"{tf} {self._arrow(values[tf]['bias'])}" for tf in self.MTF_TIMEFRAMES
        )
        details = {
            "symbol": symbol,
            "timeframes_used": list(self.MTF_TIMEFRAMES),
            "bias": {tf: values[tf]["bias"] for tf in self.MTF_TIMEFRAMES},
            "ema50": {tf: values[tf]["ema50"] for tf in self.MTF_TIMEFRAMES},
            "close": {tf: values[tf]["close"] for tf in self.MTF_TIMEFRAMES},
            "lookahead": "prior confirmed HTF bar only",
            "closed_candles_only": True,
            "is_display_only": True,
        }
        return display, details

    # ------------------------------------------------------------------
    # Result helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _track_label(machine: _MachineResult) -> str:
        def label(phase: int) -> str:
            return "idle" if phase == 0 else "swept→CHoCH" if phase == 1 else "CHoCH→tap"

        return f"L: {label(machine.ph_l)} · S: {label(machine.ph_s)}"

    @staticmethod
    def _setup_dict(setup: _Setup) -> Dict[str, Any]:
        return {
            "side": setup.side,
            "bar": setup.bar,
            "sweep_bar": setup.sweep_bar,
            "sweep_level": round(setup.sweep_level, 5),
            "break_bar": setup.break_bar,
            "break_event": setup.break_event,
            "zone_bar": setup.zone_bar,
            "zone_kind": setup.zone_kind,
            "tap_bar": setup.tap_bar,
            "equilibrium": round(setup.equilibrium, 5),
            "discount": setup.discount,
        }

    @staticmethod
    def _breakdown(score: float, qualified: bool) -> ScoreBreakdown:
        return ScoreBreakdown(
            structure_score=35.0 if qualified else 0.0,
            liquidity_score=40.0 if qualified else 0.0,
            indicators_score=0.0,
            price_action_score=25.0 if qualified else 0.0,
            total_score=score,
            is_qualified=qualified,
        )

    def _no_setup(
        self,
        reason: str,
        bars: Sequence[_Bar],
        metadata: Optional[Dict[str, Any]] = None,
    ) -> StrategyResult:
        base: Dict[str, Any] = {
            "engine": "SMC_PRO_v2.5",
            "source": "swing.txt (Pine v6, visual-only)",
            "setup_track": "L: idle · S: idle",
            "closed_bars": len(bars),
            "session_window_is_visual_only": True,
            "mtf_is_display_only": True,
        }
        if metadata:
            base.update(metadata)
        return StrategyResult(
            strategy_name="SMC_PRO",
            direction=SignalDirection.WAIT,
            score=0.0,
            reasons=[reason],
            metadata=base,
            score_breakdown=self._breakdown(0.0, False),
        )
