"""SMC (Smart Money Concepts) Strategy — migrated from ConfluenceEngine.

Wraps the existing 4-pillar evaluation pipeline (Structure, Liquidity/SMC,
Momentum Indicators, Price Action) and the LTF confirmation filter into the
pluggable BaseStrategy interface.

Pillar math and weights are unchanged; the evaluators in ``evaluators.py`` are
reused by composition. Rejection gates were relaxed from hard vetoes to score
penalties so the strategy can emit B-tier setups.
"""

from datetime import datetime, timezone
from typing import Any, Optional, Sequence
from zoneinfo import ZoneInfo

from app.core.config import settings
from app.core.logging import logger
from app.services.market_data.freshness import ensure_utc_datetime, get_timeframe_delta
from app.schemas.indicators import IndicatorAnalysisResponse
from app.schemas.liquidity import AdvancedStructureAnalysisResponse
from app.schemas.signal import ScoreBreakdown, SignalDirection
from app.schemas.structure import MultiTimeframeStructureResponse, TrendDirection
from app.services.signals.evaluators import (
    ConsensusFilter,
    LiquiditySMCConsensusEvaluator,
    PriceActionConsensusEvaluator,
    StructureConsensusEvaluator,
)
from app.services.structure.ltf_confirmation import LTFConfirmationEngine
from app.services.strategies.base import BaseStrategy, StrategyResult

# Qualification floor for SMC setups (was the global 75.0 default). The lower
# floor widens the accepted band to B-tier setups; risk floors still apply.
DEFAULT_MIN_SCORE: float = 60.0

# Flat deduction when the 15m LTF structure does not confirm. Replaces the
# former 0.5x score slash, which was a de-facto hard veto.
LTF_UNCONFIRMED_PENALTY: float = 5.0


class SMCStrategy(BaseStrategy):
    """Smart Money Concepts 3-pillar pure SMC confluence strategy.

    Scoring pillars (max 100 pts):
        - Structure & MTF Alignment: 35 pts
        - Liquidity & SMC (Sweeps, S/R, FVGs): 40 pts
        - Price Action Confirmation: 25 pts

    Directional conflict is a fixed point penalty (never a veto), and a failed
    15m LTF confirmation deducts a flat ``LTF_UNCONFIRMED_PENALTY`` rather than
    slashing the score multiplicatively.
    """

    def __init__(
        self,
        min_score_threshold: Optional[float] = None,
        session_filter_enabled: bool = False,
        primary_timeframe: str = "1h",
        allow_short: Optional[bool] = None,
    ) -> None:
        self._min_score_threshold = (
            min_score_threshold if min_score_threshold is not None else DEFAULT_MIN_SCORE
        )
        self.session_filter_enabled = session_filter_enabled
        self.primary_timeframe = primary_timeframe
        self.allow_short: bool = (
            bool(allow_short) if allow_short is not None else bool(settings.SMC_ALLOW_SHORT)
        )
        self.structure_evaluator = StructureConsensusEvaluator()
        self.liquidity_evaluator = LiquiditySMCConsensusEvaluator()
        self.price_action_evaluator = PriceActionConsensusEvaluator()
        self.consensus_filter = ConsensusFilter(min_score_threshold=self._min_score_threshold)
        self.ltf_confirmation_engine = LTFConfirmationEngine()

    # ------------------------------------------------------------------
    # BaseStrategy interface
    # ------------------------------------------------------------------

    @property
    def name(self) -> str:
        return "Strategy A (SMC Sniper)"

    def supports_symbol(self, symbol: str) -> bool:
        """SMC Sniper evaluates XAU/USD (and research FX), never US100 ORB."""
        clean = str(symbol or "").strip().upper().replace("%2F", "/")
        return clean != "US100"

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
        """Evaluate BUY and SELL setups using the pure 3-pillar SMC framework."""

        # Optional session / killzone filter (pre-registered candidate override)
        if self.session_filter_enabled:
            last_candle = candles[-1] if candles else None
            if last_candle is not None:
                ts = getattr(last_candle, "timestamp", None)
                if ts is not None:
                    if ts.tzinfo is None:
                        ts = ts.replace(tzinfo=timezone.utc)
                    ny_ts = ts.astimezone(ZoneInfo("America/New_York"))
                    if not (3 <= ny_ts.hour < 16):
                        return StrategyResult(
                            strategy_name=self.name,
                            direction=SignalDirection.WAIT,
                            score=0.0,
                            reasons=["OUT_OF_SESSION: Outside London/NY institutional killzones (03:00-16:00 America/New_York)"],
                            metadata={"session_filtered": True},
                            score_breakdown=ScoreBreakdown(
                                structure_score=0.0,
                                liquidity_score=0.0,
                                indicators_score=0.0,
                                price_action_score=0.0,
                                total_score=0.0,
                                is_qualified=False,
                            ),
                        )

        current_price = indicators.current_price
        active_fvgs = getattr(indicators, "active_fvgs", [])

        # ----- Multi-Pillar Evaluations: BUY -----
        buy_evals = {
            "structure": self.structure_evaluator.evaluate(SignalDirection.BUY, structure, mtf),
            "liquidity": self.liquidity_evaluator.evaluate(
                SignalDirection.BUY, structure, current_price, active_fvgs=active_fvgs
            ),
            "price_action": self.price_action_evaluator.evaluate(SignalDirection.BUY, indicators),
        }
        buy_score, buy_breakdown, buy_reasons, buy_fatal = self.consensus_filter.synthesize(
            buy_evals, SignalDirection.BUY
        )
        # PA/confluence floors are enforced here (N-03): synthesize() reports
        # them via is_qualified but deliberately does not zero the score.
        buy_qualified = bool(buy_breakdown.is_qualified)

        # ----- Multi-Pillar Evaluations: SELL -----
        sell_evals = {
            "structure": self.structure_evaluator.evaluate(SignalDirection.SELL, structure, mtf),
            "liquidity": self.liquidity_evaluator.evaluate(
                SignalDirection.SELL, structure, current_price, active_fvgs=active_fvgs
            ),
            "price_action": self.price_action_evaluator.evaluate(SignalDirection.SELL, indicators),
        }
        sell_score, sell_breakdown, sell_reasons, sell_fatal = self.consensus_filter.synthesize(
            sell_evals, SignalDirection.SELL
        )
        sell_qualified = bool(sell_breakdown.is_qualified)

        # ----- LTF Confirmation Filter (penalize if 15m doesn't confirm) -----
        final_buy_score = buy_score
        final_sell_score = sell_score

        # As-of cutoff for LTF confirmation: the close of the last fully closed
        # 15m bar, i.e. the decision time. This aligns the confirmation window
        # with the 15m MTF structure used by the scoring pillars instead of
        # leaving it frozen at the 1h close (N-02). The execution price anchor
        # remains the frozen 1h close; only this strategy-side filter moves.
        ltf_decision_time: Optional[datetime] = None
        if candles_15m:
            for c in reversed(candles_15m):
                is_closed = c.get("is_closed") if isinstance(c, dict) else getattr(c, "is_closed", None)
                if is_closed is False:
                    continue
                ts = c.get("timestamp") if isinstance(c, dict) else getattr(c, "timestamp", None)
                if ts is not None:
                    try:
                        ltf_decision_time = ensure_utc_datetime(ts) + get_timeframe_delta("15m")
                    except Exception:
                        ltf_decision_time = None
                break

        if timeframe in ["1h", "4h"] and candles_15m:
            # BUY LTF check
            is_buy_confirmed, buy_ltf_reason = self.ltf_confirmation_engine.check_ltf_confirmation(
                primary_timeframe=timeframe,
                primary_direction=TrendDirection.BULLISH,
                primary_candles=candles,
                ltf_candles=candles_15m,
                max_bars_ago=5,
                decision_time=ltf_decision_time,
            )
            if not is_buy_confirmed:
                final_buy_score = max(0.0, buy_score - LTF_UNCONFIRMED_PENALTY)
                buy_reasons.append(
                    f"⚠️ LTF Confirmation Missing (BUY): {buy_ltf_reason} "
                    f"(Penalty: -{LTF_UNCONFIRMED_PENALTY:.1f} pts)"
                )
                logger.info(f"LTF confirmation failed for BUY {symbol} [{timeframe}]: {buy_ltf_reason}")

            # SELL LTF check
            is_sell_confirmed, sell_ltf_reason = self.ltf_confirmation_engine.check_ltf_confirmation(
                primary_timeframe=timeframe,
                primary_direction=TrendDirection.BEARISH,
                primary_candles=candles,
                ltf_candles=candles_15m,
                max_bars_ago=5,
                decision_time=ltf_decision_time,
            )
            if not is_sell_confirmed:
                final_sell_score = max(0.0, sell_score - LTF_UNCONFIRMED_PENALTY)
                sell_reasons.append(
                    f"⚠️ LTF Confirmation Missing (SELL): {sell_ltf_reason} "
                    f"(Penalty: -{LTF_UNCONFIRMED_PENALTY:.1f} pts)"
                )
                logger.info(f"LTF confirmation failed for SELL {symbol} [{timeframe}]: {sell_ltf_reason}")

        # ----- Direction Selection -----
        # A score alone is not a setup: the PA and confluence floors must also
        # pass (is_qualified), otherwise a floor-violating signal could be
        # accepted solely on structure + liquidity strength (N-03).
        effective_allow_short = self.allow_short
        short_suppressed = False

        if (
            final_buy_score >= final_sell_score
            and final_buy_score >= self._min_score_threshold
            and buy_qualified
        ):
            direction = SignalDirection.BUY
            total_score = final_buy_score
            breakdown = buy_breakdown
            reasons = buy_reasons
        elif (
            effective_allow_short
            and final_sell_score > final_buy_score
            and final_sell_score >= self._min_score_threshold
            and sell_qualified
        ):
            direction = SignalDirection.SELL
            total_score = final_sell_score
            breakdown = sell_breakdown
            reasons = sell_reasons
        else:
            direction = SignalDirection.WAIT
            if (
                not effective_allow_short
                and final_sell_score > final_buy_score
                and final_sell_score >= self._min_score_threshold
                and sell_qualified
            ):
                short_suppressed = True
                total_score = final_sell_score
                breakdown = sell_breakdown
                reasons = [
                    "SHORT_DISABLED: SMC Long-Only mode active (allow_short=False); SELL setup suppressed.",
                    *sell_reasons[:3],
                ]
            else:
                total_score = max(final_buy_score, final_sell_score)
                breakdown = buy_breakdown if final_buy_score >= final_sell_score else sell_breakdown

                reasons = [
                    f"MARKET BIAS: NEUTRAL / WAIT (Score: {total_score:.1f}/100, Min required: {self._min_score_threshold:.1f}).",
                    f"Market State: {structure.market_state}",
                    f"Technical Bias: {indicators.confluence_bias} (Score: {indicators.confluence_score:+.0f})",
                ]
                # Include best catalysts as context, surfacing any floor veto first.
                best_catalysts = buy_reasons if final_buy_score >= final_sell_score else sell_reasons
                best_catalysts = sorted(
                    best_catalysts,
                    key=lambda c: 0 if "Floor Not Met" in c else 1,
                )
                for c in best_catalysts[:3]:
                    if not c.startswith("MARKET BIAS"):
                        reasons.append(f"Observation: {c}")

        return StrategyResult(
            strategy_name=self.name,
            direction=direction,
            score=total_score,
            reasons=reasons,
            metadata={
                "buy_score": final_buy_score,
                "sell_score": final_sell_score,
                "buy_fatal": buy_fatal,
                "sell_fatal": sell_fatal,
                "allow_short": effective_allow_short,
                "short_suppressed": short_suppressed,
            },
            score_breakdown=breakdown,
        )
