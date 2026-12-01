"""Strategy evaluator hooking VWAP + RSI + BB Mean-Reversion into Quanview.

Implements ``BaseStrategy`` so ``VwapRsiBbEvaluator`` plugs directly into
``StrategyManager`` and ``ConfluenceEngine`` alongside ``SMCStrategy``, while
respecting the 60/100 qualification floor and the frozen ``optionB-v1``
execution contract (15m structural SL + single 1:3 TP).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Optional, Sequence

import pandas as pd

from app.schemas.indicators import IndicatorAnalysisResponse
from app.schemas.liquidity import AdvancedStructureAnalysisResponse
from app.schemas.signal import ScoreBreakdown, SignalDirection
from app.schemas.structure import MultiTimeframeStructureResponse
from app.services.strategies.base import BaseStrategy, StrategyResult
from app.services.strategies.vwap_rsi_bb.enricher import VwapRsiBbFeatureEnricher
from app.services.strategies.vwap_rsi_bb.signal_generator import (
    RSI_EXIT_THRESHOLD,
    RSI_OVERSOLD,
    generate_signals,
)

if TYPE_CHECKING:
    from app.services.signals.risk_engine import RiskEngine

DEFAULT_MIN_SCORE: float = 60.0
STRATEGY_NAME: str = "VWAP + RSI + BB Mean-Reversion"


class VwapRsiBbEvaluator(BaseStrategy):
    """Pluggable evaluator bridging Twelve Data candles to ``vwap_rsi_bb`` signals.

    Evaluation flow:
        1. Enrich closed OHLCV bars via ``VwapRsiBbFeatureEnricher`` (``pandas-ta``).
        2. Run vectorized ``generate_signals()`` to obtain ``enter_long`` / ``exit_long``.
        3. Score the latest closed bar against the 60/100 qualification floor and
           translate qualifying entries into ``SignalDirection.BUY`` (or ``WAIT``).
        4. Resolve 15m structural SL and single 1:3 TP via ``RiskEngine`` so both
           standalone callers and ``ConfluenceEngine`` honor the frozen execution
           contract.
    """

    def __init__(
        self,
        *,
        min_score_threshold: float = DEFAULT_MIN_SCORE,
        rsi_oversold: float = RSI_OVERSOLD,
        rsi_exit_threshold: float = RSI_EXIT_THRESHOLD,
        enricher: Optional[VwapRsiBbFeatureEnricher] = None,
        risk_engine: Optional["RiskEngine"] = None,
    ) -> None:
        self._min_score_threshold = float(min_score_threshold)
        self.rsi_oversold = float(rsi_oversold)
        self.rsi_exit_threshold = float(rsi_exit_threshold)
        self.enricher = enricher or VwapRsiBbFeatureEnricher()
        self._risk_engine = risk_engine

    @property
    def name(self) -> str:
        """Human-readable strategy identifier registered in ``StrategyManager``."""
        return STRATEGY_NAME

    def _get_risk_engine(self) -> "RiskEngine":
        """Lazily resolve ``RiskEngine`` to prevent signals <-> strategies import cycles."""
        if self._risk_engine is None:
            from app.services.signals.risk_engine import RiskEngine

            self._risk_engine = RiskEngine()
        return self._risk_engine

    def _score_bar(self, bar: pd.Series) -> tuple[ScoreBreakdown, list[str]]:
        """Translate indicator values and boolean flags into a 0-100 ``ScoreBreakdown``."""
        close = float(bar["close"])
        ema_50 = float(bar["ema_50"])
        vwap = float(bar["vwap"])
        bb_lower = float(bar["bb_lower"])
        bb_middle = float(bar["bb_middle"])
        bb_upper = float(bar["bb_upper"])
        rsi_14 = float(bar["rsi_14"])
        enter_long = bool(bar["enter_long"])
        exit_long = bool(bar["exit_long"])

        reasons: list[str] = []

        # 1. Trend Filter Pillar (max 35.0 pts)
        above_ema = close > ema_50
        above_vwap = close > vwap
        if above_ema and above_vwap:
            structure_score = 35.0
            reasons.append(
                f"Trend Filter Pass: Close ({close:.2f}) > EMA50 ({ema_50:.2f}) and VWAP ({vwap:.2f})"
            )
        elif above_ema or above_vwap:
            structure_score = 20.0
            anchor = "EMA50" if above_ema else "VWAP"
            reasons.append(f"Trend Filter Pass: Close ({close:.2f}) supported above {anchor}")
        else:
            structure_score = 0.0
            reasons.append(
                f"Trend Filter Blocked: Close ({close:.2f}) <= EMA50 ({ema_50:.2f}) and VWAP ({vwap:.2f})"
            )

        # 2. Bollinger Band Statistical Extension Pillar (max 40.0 pts)
        bb_width = max(bb_upper - bb_lower, 1e-9)
        if close < bb_lower:
            penetration = max(0.0, (bb_lower - close) / bb_width)
            liquidity_score = min(40.0, 25.0 + penetration * 30.0)
            reasons.append(
                f"Mean-Reversion Stretch: Close ({close:.2f}) < Lower BB ({bb_lower:.2f})"
            )
        else:
            liquidity_score = 0.0
            reasons.append(
                f"No Lower BB Stretch: Close ({close:.2f}) >= Lower BB ({bb_lower:.2f})"
            )

        # 3. RSI Exhaustion Pillar (max 25.0 pts)
        if rsi_14 < self.rsi_oversold:
            depth = max(0.0, (self.rsi_oversold - rsi_14) / max(self.rsi_oversold, 1.0))
            indicators_score = min(25.0, 15.0 + depth * 10.0)
            reasons.append(
                f"RSI Oversold: RSI(14) = {rsi_14:.2f} < {self.rsi_oversold:.1f}"
            )
        else:
            indicators_score = 0.0
            reasons.append(
                f"RSI Not Oversold: RSI(14) = {rsi_14:.2f} >= {self.rsi_oversold:.1f}"
            )

        if exit_long:
            reasons.append(
                f"Exit Condition Active: Close ({close:.2f}) > Middle BB ({bb_middle:.2f}) "
                f"or RSI ({rsi_14:.2f}) > {self.rsi_exit_threshold:.1f}"
            )

        raw_total = structure_score + liquidity_score + indicators_score

        # Enforce qualification floor: only bars where enter_long is True may pass 60/100.
        if enter_long:
            total_score = round(min(100.0, raw_total), 2)
        else:
            diagnostic_cap = max(0.0, self._min_score_threshold - 1.0)
            total_score = round(min(raw_total, diagnostic_cap), 2)

        is_qualified = enter_long and (total_score >= self._min_score_threshold)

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
        """Evaluate the latest closed bar for a VWAP + RSI + BB setup.

        Args:
            symbol: Instrument identifier (e.g., ``"XAU/USD"``).
            timeframe: Primary timeframe being evaluated (e.g., ``"1h"``).
            candles: Sequence of closed OHLCV candles from Twelve Data.
            indicators: Pre-computed indicator response from ``ConfluenceEngine``.
            structure: Pre-computed SMC structure response (unused by this
                statistical module, retained for ``BaseStrategy`` compatibility).
            mtf: Optional multi-timeframe structure context.
            candles_15m: Optional 15-minute candles used by ``RiskEngine`` for
                structural SL placement under the frozen execution contract.
            **kwargs: Optional overrides (e.g., ``ohlcv_df``, ``account_balance``,
                ``risk_percent``).

        Returns:
            ``StrategyResult`` ready for ``StrategyManager`` and ``ConfluenceEngine``.
        """
        source_data = kwargs.get("ohlcv_df")
        if source_data is None:
            source_data = candles

        if source_data is None or (isinstance(source_data, pd.DataFrame) and source_data.empty) or (
            not isinstance(source_data, pd.DataFrame) and len(source_data) == 0
        ):
            return self._empty_result(
                self.name,
                "INSUFFICIENT_DATA: No OHLCV candles supplied for VWAP + RSI + BB enrichment.",
                {"insufficient_data": True},
            )

        try:
            enriched_df = self.enricher.enrich(source_data, closed_only=True, dropna=True)
            signals_df = generate_signals(
                enriched_df,
                rsi_oversold=self.rsi_oversold,
                rsi_exit_threshold=self.rsi_exit_threshold,
            )
        except ValueError as exc:
            return self._empty_result(
                self.name,
                f"INSUFFICIENT_DATA: {exc}",
                {"insufficient_data": True},
            )

        latest = signals_df.iloc[-1]
        breakdown, reasons = self._score_bar(latest)
        enter_long = bool(latest["enter_long"])
        exit_long = bool(latest["exit_long"])

        direction = (
            SignalDirection.BUY
            if (enter_long and breakdown.is_qualified)
            else SignalDirection.WAIT
        )

        entry_price = float(latest["close"])
        stop_loss: Optional[float] = None
        take_profit_1: Optional[float] = None
        take_profit_2: Optional[float] = None
        risk_reward: Optional[float] = None
        sl_source: Optional[str] = None

        if direction == SignalDirection.BUY:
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
                f"Frozen Contract Risk: Entry {entry_price:.5f}, "
                f"Structural SL {stop_loss:.5f} ({sl_source}), "
                f"TP1 {take_profit_1:.5f} ({risk_reward:.1f}R)"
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
                "enter_long": enter_long,
                "exit_long": exit_long,
                "ema_50": float(latest["ema_50"]),
                "vwap": float(latest["vwap"]),
                "bb_lower": float(latest["bb_lower"]),
                "bb_middle": float(latest["bb_middle"]),
                "bb_upper": float(latest["bb_upper"]),
                "rsi_14": float(latest["rsi_14"]),
                "vwap_volume_proxy": bool(enriched_df.attrs.get("vwap_volume_proxy", False)),
                "sl_source": sl_source,
            },
            score_breakdown=breakdown,
            entry_price=entry_price if direction == SignalDirection.BUY else None,
            stop_loss=stop_loss,
            take_profit_1=take_profit_1,
            take_profit_2=take_profit_2,
            risk_reward=risk_reward,
        )
