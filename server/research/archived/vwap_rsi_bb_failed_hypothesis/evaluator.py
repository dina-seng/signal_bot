"""Strategy evaluator hooking VWAP + RSI + BB Mean-Reversion into Quanview.

Implements ``BaseStrategy`` so ``VwapRsiBbEvaluator`` plugs directly into
``StrategyManager`` and ``ConfluenceEngine`` alongside ``SMCStrategy``, while
respecting the 60/100 qualification floor and resolving structural SL + TP via
``RiskEngine``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal, Optional, Sequence

import pandas as pd

from app.schemas.indicators import IndicatorAnalysisResponse
from app.schemas.liquidity import AdvancedStructureAnalysisResponse
from app.schemas.signal import ScoreBreakdown, SignalDirection
from app.schemas.structure import MultiTimeframeStructureResponse
from app.services.strategies.base import BaseStrategy, StrategyResult
from .enricher import VwapRsiBbFeatureEnricher
from .signal_generator import (
    DEFAULT_STRATEGY_MODE,
    DEFAULT_TREND_MODE,
    PRICE_ACTION_RSI_MAX,
    PRICE_ACTION_SHORT_RSI_MIN,
    RSI_EXIT_THRESHOLD,
    RSI_OVERSOLD,
    SHALLOW_BB_RSI_EXIT,
    SHALLOW_BB_RSI_MAX,
    SHALLOW_BB_SHORT_RSI_EXIT,
    SHALLOW_BB_SHORT_RSI_MIN,
    VWAP_SCALP_RSI_MAX,
    VWAP_SCALP_SHORT_RSI_MIN,
    StrategyMode,
    TrendMode,
    generate_signals,
)

if TYPE_CHECKING:
    from app.services.signals.risk_engine import RiskEngine

DEFAULT_MIN_SCORE: float = 60.0
DEFAULT_RR_TARGET: float = 1.5
DEFAULT_ATR_SL_MULT: float = 1.5
DEFAULT_COOLDOWN_BARS: int = 4
STRATEGY_NAME: str = "VWAP + RSI + BB Mean-Reversion"

ExitMode = Literal["dynamic_signal", "fixed_rr", "hybrid"]


class VwapRsiBbEvaluator(BaseStrategy):
    """Pluggable evaluator bridging Twelve Data candles to ``vwap_rsi_bb`` signals."""

    def __init__(
        self,
        *,
        min_score_threshold: float = DEFAULT_MIN_SCORE,
        strategy_mode: StrategyMode = DEFAULT_STRATEGY_MODE,
        trend_mode: TrendMode = DEFAULT_TREND_MODE,
        exit_mode: ExitMode = "fixed_rr",
        rr_target: float = DEFAULT_RR_TARGET,
        atr_sl_mult: float = DEFAULT_ATR_SL_MULT,
        use_atr_risk: bool = True,
        cooldown_bars: int = DEFAULT_COOLDOWN_BARS,
        rsi_oversold: float = RSI_OVERSOLD,
        rsi_exit_threshold: float = RSI_EXIT_THRESHOLD,
        vwap_scalp_rsi_max: float = VWAP_SCALP_RSI_MAX,
        vwap_scalp_short_rsi_min: float = VWAP_SCALP_SHORT_RSI_MIN,
        shallow_bb_rsi_max: float = SHALLOW_BB_RSI_MAX,
        shallow_bb_rsi_exit: float = SHALLOW_BB_RSI_EXIT,
        shallow_bb_short_rsi_min: float = SHALLOW_BB_SHORT_RSI_MIN,
        shallow_bb_short_rsi_exit: float = SHALLOW_BB_SHORT_RSI_EXIT,
        price_action_rsi_max: float = PRICE_ACTION_RSI_MAX,
        price_action_short_rsi_min: float = PRICE_ACTION_SHORT_RSI_MIN,
        allow_short: Optional[bool] = None,
        enricher: Optional[VwapRsiBbFeatureEnricher] = None,
        risk_engine: Optional["RiskEngine"] = None,
    ) -> None:
        self._min_score_threshold = float(min_score_threshold)
        self.strategy_mode: StrategyMode = strategy_mode
        self.trend_mode: TrendMode = trend_mode
        self.exit_mode: ExitMode = exit_mode
        self.rr_target = float(rr_target)
        self.atr_sl_mult = float(atr_sl_mult)
        self.use_atr_risk = bool(use_atr_risk)
        self.cooldown_bars = max(0, int(cooldown_bars))
        self.rsi_oversold = float(rsi_oversold)
        self.rsi_exit_threshold = float(rsi_exit_threshold)
        self.vwap_scalp_rsi_max = float(vwap_scalp_rsi_max)
        self.vwap_scalp_short_rsi_min = float(vwap_scalp_short_rsi_min)
        self.shallow_bb_rsi_max = float(shallow_bb_rsi_max)
        self.shallow_bb_rsi_exit = float(shallow_bb_rsi_exit)
        self.shallow_bb_short_rsi_min = float(shallow_bb_short_rsi_min)
        self.shallow_bb_short_rsi_exit = float(shallow_bb_short_rsi_exit)
        self.price_action_rsi_max = float(price_action_rsi_max)
        self.price_action_short_rsi_min = float(price_action_short_rsi_min)
        self.allow_short: Optional[bool] = allow_short
        self.enricher = enricher or VwapRsiBbFeatureEnricher()
        self._risk_engine = risk_engine

    @staticmethod
    def _is_xauusd(symbol: str) -> bool:
        clean = str(symbol or "").strip().upper().replace("%2F", "/").replace("/", "")
        return clean == "XAUUSD"

    def _resolve_allow_short(self, symbol: str = "XAU/USD") -> bool:
        """Default allow_short=False for XAU/USD (secular bull drift), True otherwise."""
        if self.allow_short is not None:
            return bool(self.allow_short)
        return not self._is_xauusd(symbol)

    @property
    def name(self) -> str:
        """Human-readable strategy identifier registered in ``StrategyManager``."""
        return STRATEGY_NAME

    def _get_risk_engine(self) -> "RiskEngine":
        """Lazily resolve ``RiskEngine`` to prevent signals <-> strategies import cycles."""
        if self._risk_engine is None:
            from app.services.signals.risk_engine import RiskEngine

            self._risk_engine = RiskEngine(rr_multiple=self.rr_target)
        return self._risk_engine

    def _score_bar(
        self,
        bar: pd.Series,
        prev_rsi: Optional[float],
        *,
        allow_short: Optional[bool] = None,
    ) -> tuple[ScoreBreakdown, list[str]]:
        """Translate indicator values and boolean flags into a 0-100 ``ScoreBreakdown``."""
        short_enabled = self._resolve_allow_short() if allow_short is None else bool(allow_short)
        open_p = float(bar["open"])
        high_p = float(bar["high"])
        low_p = float(bar["low"])
        close = float(bar["close"])
        ema_50 = float(bar["ema_50"])
        ema_200 = float(bar["ema_200"])
        vwap = float(bar["vwap"])
        bb_lower = float(bar["bb_lower"])
        bb_middle = float(bar["bb_middle"])
        bb_upper = float(bar["bb_upper"])
        rsi_14 = float(bar["rsi_14"])
        enter_long = bool(bar["enter_long"])
        exit_long = bool(bar["exit_long"])
        enter_short = short_enabled and bool(bar.get("enter_short", False))
        exit_short = short_enabled and bool(bar.get("exit_short", False))

        reasons: list[str] = []

        # Determine directional bias for symmetric Long/Short pillar scoring.
        if self.trend_mode == "ema_200":
            short_bias = short_enabled and (enter_short or (not enter_long and close < ema_200))
        else:
            short_bias = short_enabled and (
                enter_short or (not enter_long and close < ema_50 and close < vwap)
            )

        # 1. Trend Filter Pillar (max 35.0 pts; 25.0 base when satisfied)
        if self.trend_mode == "ema_200":
            if short_bias:
                if close < ema_200:
                    bonus = (5.0 if close < ema_50 else 0.0) + (5.0 if close < vwap else 0.0)
                    structure_score = 25.0 + bonus
                    reasons.append(f"Macro Downtrend Pass: Close ({close:.2f}) < EMA200 ({ema_200:.2f})")
                else:
                    structure_score = 0.0
                    reasons.append(f"Macro Downtrend Blocked: Close ({close:.2f}) >= EMA200 ({ema_200:.2f})")
            elif close > ema_200:
                bonus = (5.0 if close > ema_50 else 0.0) + (5.0 if close > vwap else 0.0)
                structure_score = 25.0 + bonus
                reasons.append(f"Macro Trend Pass: Close ({close:.2f}) > EMA200 ({ema_200:.2f})")
            else:
                structure_score = 0.0
                reasons.append(f"Macro Trend Blocked: Close ({close:.2f}) <= EMA200 ({ema_200:.2f})")
        else:
            if short_bias:
                if close < ema_50 and close < vwap:
                    structure_score = 35.0
                    reasons.append(f"Bearish Trend Pass: Close ({close:.2f}) < EMA50 and VWAP")
                else:
                    structure_score = 0.0
                    reasons.append(f"Bearish Trend Blocked: Close ({close:.2f}) >= EMA50 or VWAP")
            elif close > ema_50 and close > vwap:
                structure_score = 35.0
                reasons.append(f"Trend Filter Pass: Close ({close:.2f}) > EMA50 and VWAP")
            elif close > ema_50 or close > vwap:
                structure_score = 25.0
                anchor = "EMA50" if close > ema_50 else "VWAP"
                reasons.append(f"Trend Filter Pass: Close ({close:.2f}) supported above {anchor}")
            else:
                structure_score = 0.0
                reasons.append(f"Trend Filter Blocked: Close ({close:.2f}) <= EMA50 and VWAP")

        # 2. Value/Trigger Zone Pillar (max 40.0 pts; >=20.0 base when satisfied)
        bb_width = max(bb_upper - bb_lower, 1e-9)
        if self.strategy_mode == "vwap_scalp":
            if short_bias and close > vwap:
                rally_pct = max(0.0, (close - vwap) / max(vwap, 1.0))
                liquidity_score = min(40.0, 20.0 + rally_pct * 4000.0)
                reasons.append(f"VWAP Rally: Close ({close:.2f}) > VWAP ({vwap:.2f})")
            elif (not short_bias) and close < vwap:
                dip_pct = max(0.0, (vwap - close) / max(vwap, 1.0))
                liquidity_score = min(40.0, 20.0 + dip_pct * 4000.0)
                reasons.append(f"VWAP Dip: Close ({close:.2f}) < VWAP ({vwap:.2f})")
            else:
                liquidity_score = 0.0
                reasons.append(f"No VWAP Stretch: Close ({close:.2f}) vs VWAP ({vwap:.2f})")
        elif self.strategy_mode == "shallow_bb_pullback":
            if short_bias and close > bb_middle:
                penetration = max(0.0, (close - bb_middle) / bb_width)
                liquidity_score = min(40.0, 20.0 + penetration * 40.0)
                reasons.append(f"Shallow BB Rally: Close ({close:.2f}) > Middle BB ({bb_middle:.2f})")
            elif (not short_bias) and close < bb_middle:
                penetration = max(0.0, (bb_middle - close) / bb_width)
                liquidity_score = min(40.0, 20.0 + penetration * 40.0)
                reasons.append(f"Shallow BB Pullback: Close ({close:.2f}) < Middle BB ({bb_middle:.2f})")
            else:
                liquidity_score = 0.0
                reasons.append(f"No Shallow BB Zone: Close ({close:.2f}) vs Middle BB ({bb_middle:.2f})")
        elif self.strategy_mode == "price_action_rsi":
            bar_range = high_p - low_p
            if short_bias:
                pos_bottom = ((high_p - close) / bar_range) if bar_range > 0 else 0.0
                if close < open_p and pos_bottom > 0.5:
                    liquidity_score = min(40.0, 20.0 + (pos_bottom - 0.5) * 40.0)
                    reasons.append(f"Bearish Candle Close: bottom {pos_bottom * 100:.0f}% of bar range")
                else:
                    liquidity_score = 0.0
                    reasons.append("No Bearish Bottom-50% Candle Confirmation")
            else:
                pos = ((close - low_p) / bar_range) if bar_range > 0 else 0.0
                if close > open_p and pos > 0.5:
                    liquidity_score = min(40.0, 20.0 + (pos - 0.5) * 40.0)
                    reasons.append(f"Bullish Candle Close: top {pos * 100:.0f}% of bar range")
                else:
                    liquidity_score = 0.0
                    reasons.append("No Bullish Top-50% Candle Confirmation")
        else:
            if short_bias and close > bb_upper:
                penetration = max(0.0, (close - bb_upper) / bb_width)
                liquidity_score = min(40.0, 20.0 + penetration * 40.0)
                reasons.append(f"Overbought Stretch: Close ({close:.2f}) > Upper BB ({bb_upper:.2f})")
            elif (not short_bias) and close < bb_lower:
                penetration = max(0.0, (bb_lower - close) / bb_width)
                liquidity_score = min(40.0, 20.0 + penetration * 40.0)
                reasons.append(f"Mean-Reversion Stretch: Close ({close:.2f}) < Lower BB ({bb_lower:.2f})")
            else:
                liquidity_score = 0.0
                reasons.append(f"No Outer BB Stretch: Close ({close:.2f})")

        # 3. RSI Momentum/Exhaustion Pillar (max 25.0 pts; >=15.0 base when satisfied)
        if self.strategy_mode == "vwap_scalp":
            if short_bias:
                rsi_falling = prev_rsi is not None and rsi_14 < prev_rsi
                if rsi_14 > self.vwap_scalp_short_rsi_min and rsi_falling:
                    depth = max(0.0, (rsi_14 - self.vwap_scalp_short_rsi_min) / max(100.0 - self.vwap_scalp_short_rsi_min, 1.0))
                    indicators_score = min(25.0, 15.0 + depth * 10.0)
                    reasons.append(f"RSI Turning Down: {prev_rsi:.2f} -> {rsi_14:.2f} (> {self.vwap_scalp_short_rsi_min:.1f})")
                else:
                    indicators_score = 0.0
                    reasons.append(f"Short RSI Momentum Not Met: RSI={rsi_14:.2f}, prev={prev_rsi}")
            else:
                rsi_rising = prev_rsi is not None and rsi_14 > prev_rsi
                if rsi_14 < self.vwap_scalp_rsi_max and rsi_rising:
                    depth = max(0.0, (self.vwap_scalp_rsi_max - rsi_14) / max(self.vwap_scalp_rsi_max, 1.0))
                    indicators_score = min(25.0, 15.0 + depth * 10.0)
                    reasons.append(f"RSI Turning Up: {prev_rsi:.2f} -> {rsi_14:.2f} (< {self.vwap_scalp_rsi_max:.1f})")
                else:
                    indicators_score = 0.0
                    reasons.append(f"RSI Momentum Not Met: RSI={rsi_14:.2f}, prev={prev_rsi}")
        elif self.strategy_mode == "shallow_bb_pullback":
            if short_bias:
                if rsi_14 > self.shallow_bb_short_rsi_min:
                    depth = max(0.0, (rsi_14 - self.shallow_bb_short_rsi_min) / max(100.0 - self.shallow_bb_short_rsi_min, 1.0))
                    indicators_score = min(25.0, 15.0 + depth * 10.0)
                    reasons.append(f"RSI Overextended Short: RSI(14)={rsi_14:.2f} > {self.shallow_bb_short_rsi_min:.1f}")
                else:
                    indicators_score = 0.0
                    reasons.append(f"RSI Below Short Threshold: {rsi_14:.2f} <= {self.shallow_bb_short_rsi_min:.1f}")
            elif rsi_14 < self.shallow_bb_rsi_max:
                depth = max(0.0, (self.shallow_bb_rsi_max - rsi_14) / max(self.shallow_bb_rsi_max, 1.0))
                indicators_score = min(25.0, 15.0 + depth * 10.0)
                reasons.append(f"RSI Pullback: RSI(14)={rsi_14:.2f} < {self.shallow_bb_rsi_max:.1f}")
            else:
                indicators_score = 0.0
                reasons.append(f"RSI Above Pullback Threshold: {rsi_14:.2f} >= {self.shallow_bb_rsi_max:.1f}")
        elif self.strategy_mode == "price_action_rsi":
            if short_bias:
                if rsi_14 > self.price_action_short_rsi_min:
                    depth = max(0.0, (rsi_14 - self.price_action_short_rsi_min) / max(100.0 - self.price_action_short_rsi_min, 1.0))
                    indicators_score = min(25.0, 15.0 + depth * 10.0)
                    reasons.append(f"RSI Premium Zone: RSI(14)={rsi_14:.2f} > {self.price_action_short_rsi_min:.1f}")
                else:
                    indicators_score = 0.0
                    reasons.append(f"RSI Not Premium: {rsi_14:.2f} <= {self.price_action_short_rsi_min:.1f}")
            elif rsi_14 < self.price_action_rsi_max:
                depth = max(0.0, (self.price_action_rsi_max - rsi_14) / max(self.price_action_rsi_max, 1.0))
                indicators_score = min(25.0, 15.0 + depth * 10.0)
                reasons.append(f"RSI Discount Zone: RSI(14)={rsi_14:.2f} < {self.price_action_rsi_max:.1f}")
            else:
                indicators_score = 0.0
                reasons.append(f"RSI Not Discounted: {rsi_14:.2f} >= {self.price_action_rsi_max:.1f}")
        else:
            short_overbought = 100.0 - self.rsi_oversold
            if short_bias:
                if rsi_14 > short_overbought:
                    depth = max(0.0, (rsi_14 - short_overbought) / max(100.0 - short_overbought, 1.0))
                    indicators_score = min(25.0, 15.0 + depth * 10.0)
                    reasons.append(f"RSI Overbought: RSI(14)={rsi_14:.2f} > {short_overbought:.1f}")
                else:
                    indicators_score = 0.0
                    reasons.append(f"RSI Not Overbought: {rsi_14:.2f} <= {short_overbought:.1f}")
            elif rsi_14 < self.rsi_oversold:
                depth = max(0.0, (self.rsi_oversold - rsi_14) / max(self.rsi_oversold, 1.0))
                indicators_score = min(25.0, 15.0 + depth * 10.0)
                reasons.append(f"RSI Oversold: RSI(14)={rsi_14:.2f} < {self.rsi_oversold:.1f}")
            else:
                indicators_score = 0.0
                reasons.append(f"RSI Not Oversold: {rsi_14:.2f} >= {self.rsi_oversold:.1f}")

        if exit_long or exit_short:
            reasons.append("Dynamic Exit Condition Active")

        has_entry = enter_long or enter_short
        raw_total = structure_score + liquidity_score + indicators_score
        if has_entry:
            total_score = round(min(100.0, raw_total), 2)
        else:
            diagnostic_cap = max(0.0, self._min_score_threshold - 1.0)
            total_score = round(min(raw_total, diagnostic_cap), 2)

        is_qualified = has_entry and (total_score >= self._min_score_threshold)
        breakdown = ScoreBreakdown(
            structure_score=round(structure_score, 2),
            liquidity_score=round(liquidity_score, 2),
            indicators_score=round(indicators_score, 2),
            price_action_score=0.0,
            total_score=total_score,
            is_qualified=is_qualified,
        )
        return breakdown, reasons

    @staticmethod
    def _empty_result(
        strategy_name: str,
        reason: str,
        metadata: Optional[dict[str, Any]] = None,
    ) -> StrategyResult:
        """Build a standardized non-qualified WAIT result."""
        return StrategyResult(
            strategy_name=strategy_name,
            direction=SignalDirection.WAIT,
            score=0.0,
            reasons=[reason],
            metadata=metadata or {},
            score_breakdown=ScoreBreakdown(
                structure_score=0.0,
                liquidity_score=0.0,
                indicators_score=0.0,
                price_action_score=0.0,
                total_score=0.0,
                is_qualified=False,
            ),
        )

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
        """Evaluate the latest closed bar for a VWAP + RSI + BB setup."""
        source_data = kwargs.get("ohlcv_df")
        if source_data is None:
            source_data = candles

        if (
            source_data is None
            or (isinstance(source_data, pd.DataFrame) and source_data.empty)
            or (not isinstance(source_data, pd.DataFrame) and len(source_data) == 0)
        ):
            return self._empty_result(
                self.name,
                "INSUFFICIENT_DATA: No OHLCV candles supplied for VWAP + RSI + BB enrichment.",
                {"insufficient_data": True},
            )

        allow_short = self._resolve_allow_short(symbol)
        try:
            enriched_df = self.enricher.enrich(source_data, closed_only=True, dropna=True)
            signals_df = generate_signals(
                enriched_df,
                strategy_mode=self.strategy_mode,
                trend_mode=self.trend_mode,
                allow_short=allow_short,
                rsi_oversold=self.rsi_oversold,
                rsi_exit_threshold=self.rsi_exit_threshold,
                vwap_scalp_rsi_max=self.vwap_scalp_rsi_max,
                vwap_scalp_short_rsi_min=self.vwap_scalp_short_rsi_min,
                shallow_bb_rsi_max=self.shallow_bb_rsi_max,
                shallow_bb_rsi_exit=self.shallow_bb_rsi_exit,
                shallow_bb_short_rsi_min=self.shallow_bb_short_rsi_min,
                shallow_bb_short_rsi_exit=self.shallow_bb_short_rsi_exit,
                price_action_rsi_max=self.price_action_rsi_max,
                price_action_short_rsi_min=self.price_action_short_rsi_min,
            )
        except ValueError as exc:
            return self._empty_result(
                self.name,
                f"INSUFFICIENT_DATA: {exc}",
                {"insufficient_data": True},
            )

        latest = signals_df.iloc[-1]
        prev_rsi = float(signals_df["rsi_14"].iloc[-2]) if len(signals_df) >= 2 else None
        breakdown, reasons = self._score_bar(latest, prev_rsi, allow_short=allow_short)
        raw_enter_long = bool(latest["enter_long"])
        exit_long = bool(latest["exit_long"])
        raw_enter_short = allow_short and bool(latest["enter_short"])
        exit_short = allow_short and bool(latest["exit_short"])

        # Cooldown check: suppress entries within `cooldown_bars` after last exit.
        cooldown_blocked = False
        bars_since_exit = kwargs.get("bars_since_last_exit")
        last_exit_time = kwargs.get("last_exit_time")
        if (raw_enter_long or raw_enter_short) and self.cooldown_bars > 0:
            if bars_since_exit is not None:
                cooldown_blocked = int(bars_since_exit) <= self.cooldown_bars
            elif last_exit_time is not None:
                ts_series = pd.to_datetime(signals_df["timestamp"], utc=True)
                exit_ts = pd.Timestamp(last_exit_time)
                if exit_ts.tzinfo is None:
                    exit_ts = exit_ts.tz_localize("UTC")
                bars_after_exit = int((ts_series > exit_ts).sum())
                cooldown_blocked = bars_after_exit <= self.cooldown_bars

        enter_long = raw_enter_long and (not cooldown_blocked)
        enter_short = raw_enter_short and (not cooldown_blocked)
        if cooldown_blocked:
            breakdown = ScoreBreakdown(
                structure_score=breakdown.structure_score,
                liquidity_score=breakdown.liquidity_score,
                indicators_score=breakdown.indicators_score,
                price_action_score=0.0,
                total_score=round(min(breakdown.total_score, max(0.0, self._min_score_threshold - 1.0)), 2),
                is_qualified=False,
            )
            reasons.append(
                f"COOLDOWN_ACTIVE: Suppressed clustered entry within {self.cooldown_bars} bars of last exit."
            )

        if enter_long and breakdown.is_qualified:
            direction = SignalDirection.BUY
        elif enter_short and breakdown.is_qualified:
            direction = SignalDirection.SELL
        else:
            direction = SignalDirection.WAIT

        entry_price = float(latest["close"])
        atr_14 = float(latest["atr_14"])
        stop_loss: Optional[float] = None
        take_profit_1: Optional[float] = None
        take_profit_2: Optional[float] = None
        risk_reward: Optional[float] = None
        sl_source: Optional[str] = None

        if direction in (SignalDirection.BUY, SignalDirection.SELL):
            if self.use_atr_risk:
                # Strategy-specific intraday ATR risk profile plugged into RiskEngine
                # while bypassing the 20pt SMC structural SL floor.
                sl_distance = max(self.atr_sl_mult * atr_14, 1e-5)
                override_sl = round(
                    entry_price - sl_distance
                    if direction == SignalDirection.BUY
                    else entry_price + sl_distance,
                    5,
                )
                levels = self._get_risk_engine().resolve_levels(
                    symbol=symbol,
                    direction=direction,
                    entry_price=entry_price,
                    timeframe="15m",
                    balance=float(kwargs.get("account_balance", 10000.0)),
                    risk_percent=float(kwargs.get("risk_percent", 1.0)),
                    override_stop_loss=override_sl,
                    override_rr_multiple=self.rr_target,
                    override_source=f"strategy_atr14_x{self.atr_sl_mult:.2f}",
                )
            else:
                levels = self._get_risk_engine().resolve_levels(
                    symbol=symbol,
                    direction=direction,
                    entry_price=entry_price,
                    timeframe="15m",
                    candles=candles_15m,
                    balance=float(kwargs.get("account_balance", 10000.0)),
                    risk_percent=float(kwargs.get("risk_percent", 1.0)),
                )
            entry_price = levels.entry_price
            stop_loss = levels.stop_loss
            take_profit_1 = levels.take_profit_1
            take_profit_2 = levels.take_profit_2
            risk_reward = levels.rr_multiple
            sl_source = levels.source

            reasons.append(
                f"Risk Profile ({self.strategy_mode} / {self.exit_mode}): Entry {entry_price:.5f}, "
                f"SL {stop_loss:.5f} ({sl_source}), "
                f"TP1 {take_profit_1:.5f} ({risk_reward:.2f}R)"
            )
        else:
            reasons.insert(
                0,
                f"MARKET BIAS: WAIT (Score: {breakdown.total_score:.1f}/100, "
                f"Min required: {self._min_score_threshold:.1f}).",
            )

        return StrategyResult(
            strategy_name=self.name,
            direction=direction,
            score=breakdown.total_score,
            reasons=reasons,
            metadata={
                "symbol": symbol,
                "timeframe": timeframe,
                "strategy_mode": self.strategy_mode,
                "trend_mode": self.trend_mode,
                "exit_mode": self.exit_mode,
                "allow_short": allow_short,
                "rr_target": self.rr_target,
                "use_atr_risk": self.use_atr_risk,
                "atr_sl_mult": self.atr_sl_mult,
                "cooldown_bars": self.cooldown_bars,
                "cooldown_blocked": cooldown_blocked,
                "enter_long": enter_long,
                "exit_long": exit_long,
                "enter_short": enter_short,
                "exit_short": exit_short,
                "ema_50": float(latest["ema_50"]),
                "ema_200": float(latest["ema_200"]),
                "vwap": float(latest["vwap"]),
                "bb_lower": float(latest["bb_lower"]),
                "bb_middle": float(latest["bb_middle"]),
                "bb_upper": float(latest["bb_upper"]),
                "rsi_14": float(latest["rsi_14"]),
                "atr_14": atr_14,
                "vwap_volume_proxy": bool(enriched_df.attrs.get("vwap_volume_proxy", False)),
                "sl_source": sl_source,
            },
            score_breakdown=breakdown,
            entry_price=entry_price if direction in (SignalDirection.BUY, SignalDirection.SELL) else None,
            stop_loss=stop_loss,
            take_profit_1=take_profit_1,
            take_profit_2=take_profit_2,
            risk_reward=risk_reward,
        )
