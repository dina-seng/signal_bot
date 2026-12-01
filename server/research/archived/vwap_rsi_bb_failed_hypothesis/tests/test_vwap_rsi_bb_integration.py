"""Integration tests for VwapRsiBbFeatureEnricher and VwapRsiBbEvaluator."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import List

import numpy as np
import pandas as pd
import pytest

from app.schemas.candle import CandleCreate
from app.schemas.indicators import (
    ATRSnapshot,
    EMASnapshot,
    IndicatorAnalysisResponse,
    RSISnapshot,
)
from app.schemas.liquidity import AdvancedStructureAnalysisResponse
from app.schemas.signal import SignalDirection
from app.schemas.structure import StructureAnalysisResponse, TrendDirection
from app.services.signals import ConfluenceEngine, VwapRsiBbEvaluator as SignalsInitEvaluator
from app.services.signals.evaluators import VwapRsiBbEvaluator as EvaluatorsModEvaluator
from app.services.strategies.base import BaseStrategy
from app.services.strategies.smc_strategy import SMCStrategy
from app.services.strategies.strategy_manager import StrategyManager
from app.services.strategies.vwap_rsi_bb.enricher import (
    ENRICHED_COLUMNS,
    VwapRsiBbFeatureEnricher,
    enrich_ohlcv,
)
from app.services.strategies.vwap_rsi_bb.evaluator import (
    DEFAULT_MIN_SCORE,
    VwapRsiBbEvaluator,
)


def _build_twelvedata_candles(
    count: int = 80,
    *,
    volume: float = 0.0,
    drop_last_bar: bool = False,
    include_forming_bar: bool = False,
) -> List[CandleCreate]:
    """Build realistic Twelve Data XAU/USD candles.

    When ``drop_last_bar=True``, constructs an uptrend across 79 bars (so EMA50
    remains below price or session VWAP is below price), then triggers a sharp
    oversold dip on the final bar so ``close < bb_lower`` and ``rsi_14 < 30``
    while keeping ``close > ema_50`` or ``close > vwap``.
    """
    start = datetime(2026, 1, 5, 0, 0, tzinfo=timezone.utc)
    candles: List[CandleCreate] = []

    price = 2600.0
    for i in range(count):
        ts = start + timedelta(hours=i)
        if drop_last_bar and i >= count - 3:
            # 3-bar pullback after tight consolidation: breaks below narrow lower BB
            # and pushes RSI < 30 while remaining above rising EMA50.
            step = -4.5 if i < count - 1 else -10.0
            open_p = price
            close_p = price + step
            high_p = open_p + 0.3
            low_p = close_p - 0.3
            price = close_p
        elif drop_last_bar and i >= count - 18:
            # Tight flat consolidation (tiny alternating moves) to compress BB width
            # and center RSI near 50 while EMA50 continues catching up from below.
            step = 0.25 if i % 2 == 0 else -0.2
            open_p = price
            close_p = price + step
            high_p = max(open_p, close_p) + 0.3
            low_p = min(open_p, close_p) - 0.3
            price = close_p
        elif drop_last_bar:
            # Steady prior uptrend so EMA50 stays below the consolidation/dip zone.
            open_p = price
            close_p = price + 1.8
            high_p = close_p + 0.5
            low_p = open_p - 0.3
            price = close_p
        else:
            open_p = price
            close_p = price + 0.8
            high_p = close_p + 1.2
            low_p = open_p - 0.8
            price = close_p

        candles.append(
            CandleCreate(
                symbol="XAU/USD",
                timeframe="1h",
                timestamp=ts,
                open=round(open_p, 2),
                high=round(max(high_p, open_p, close_p), 2),
                low=round(min(low_p, open_p, close_p), 2),
                close=round(close_p, 2),
                volume=volume,
                source="twelvedata",
                is_closed=True,
            )
        )

    if include_forming_bar:
        candles.append(
            CandleCreate(
                symbol="XAU/USD",
                timeframe="1h",
                timestamp=start + timedelta(hours=count),
                open=price,
                high=price + 5.0,
                low=price - 5.0,
                close=price + 2.0,
                volume=volume,
                source="twelvedata",
                is_closed=False,
            )
        )

    return candles


def _build_mock_context(current_price: float, ts: datetime) -> tuple[IndicatorAnalysisResponse, AdvancedStructureAnalysisResponse]:
    indicators = IndicatorAnalysisResponse(
        symbol="XAU/USD",
        timeframe="1h",
        timestamp=ts,
        current_price=current_price,
        ema=EMASnapshot(
            ema_20=current_price,
            ema_50=current_price - 10.0,
            ema_200=current_price - 20.0,
            ema_trend="BULLISH_STACK",
            price_vs_ema200="ABOVE",
            golden_cross=False,
            death_cross=False,
        ),
        rsi=RSISnapshot(rsi_value=28.0, condition="OVERSOLD"),
        atr=ATRSnapshot(atr_value=8.0, atr_pips=80.0, volatility_state="NORMAL"),
        divergences=[],
        recent_patterns=[],
        active_fvgs=[],
        confluence_bias="BULLISH",
        confluence_score=20.0,
    )
    base = StructureAnalysisResponse(
        symbol="XAU/USD",
        timeframe="1h",
        trend=TrendDirection.BULLISH,
        trend_strength=0.7,
        key_support=current_price - 30.0,
        key_resistance=current_price + 40.0,
        total_candles=80,
        total_swings=8,
        timestamp=ts,
    )
    structure = AdvancedStructureAnalysisResponse(
        symbol="XAU/USD",
        timeframe="1h",
        base_structure=base,
        trend=TrendDirection.BULLISH,
        trend_strength=0.7,
        market_state="TRENDING",
        sr_zones=[],
        liquidity_pools=[],
        timestamp=ts,
    )
    return indicators, structure


def test_exports_and_base_strategy_inheritance() -> None:
    assert VwapRsiBbEvaluator is EvaluatorsModEvaluator
    assert VwapRsiBbEvaluator is SignalsInitEvaluator
    evaluator = VwapRsiBbEvaluator()
    assert isinstance(evaluator, BaseStrategy)
    assert evaluator.name == "VWAP + RSI + BB Mean-Reversion"


def test_enricher_handles_zero_volume_twelvedata_and_drops_forming_bar() -> None:
    candles = _build_twelvedata_candles(count=240, volume=0.0, include_forming_bar=True)
    enriched = enrich_ohlcv(candles)

    assert list(enriched.columns) == ENRICHED_COLUMNS
    assert int(enriched.isna().sum().sum()) == 0
    assert enriched.attrs["vwap_volume_proxy"] is True
    # 240 closed bars -> 199 ema_200 warm-up dropped -> 41 rows (forming bar excluded)
    assert len(enriched) == 41


def test_enricher_accepts_dataframe_with_positive_volume() -> None:
    candles = _build_twelvedata_candles(count=230, volume=1500.0)
    df = pd.DataFrame([c.model_dump() for c in candles])
    enriched = VwapRsiBbFeatureEnricher().enrich(df)

    assert list(enriched.columns) == ENRICHED_COLUMNS
    assert int(enriched.isna().sum().sum()) == 0
    assert enriched.attrs["vwap_volume_proxy"] is False


def test_evaluator_translates_enter_long_with_60_floor_and_15r_contract() -> None:
    candles = _build_twelvedata_candles(count=250, volume=1000.0, drop_last_bar=True)
    candles_15m = _build_twelvedata_candles(count=30, volume=500.0)
    last_bar = candles[-1]
    indicators, structure = _build_mock_context(last_bar.close, last_bar.timestamp)

    evaluator = VwapRsiBbEvaluator(strategy_mode="strict_bb_rsi", rr_target=1.5)
    result = evaluator.analyze(
        symbol="XAU/USD",
        timeframe="1h",
        candles=candles,
        indicators=indicators,
        structure=structure,
        candles_15m=candles_15m,
    )

    assert result.direction == SignalDirection.BUY
    assert result.score >= DEFAULT_MIN_SCORE
    assert result.score_breakdown is not None
    assert result.score_breakdown.is_qualified is True
    assert result.entry_price == pytest.approx(last_bar.close)
    atr_14 = result.metadata["atr_14"]
    assert atr_14 > 0
    expected_sl = round(result.entry_price - 1.5 * atr_14, 5)
    expected_tp = round(result.entry_price + 1.5 * atr_14 * 1.5, 5)
    assert result.stop_loss == pytest.approx(expected_sl)
    assert result.take_profit_1 == pytest.approx(expected_tp)
    assert (result.entry_price - result.stop_loss) < 20.0  # bypasses 20pt SMC floor
    assert result.take_profit_2 is None
    assert result.risk_reward == pytest.approx(1.5)
    assert result.metadata["enter_long"] is True
    assert result.metadata["trend_mode"] == "ema_200"


def test_evaluator_cooldown_suppresses_clustered_entries() -> None:
    candles = _build_twelvedata_candles(count=250, volume=1000.0, drop_last_bar=True)
    last_bar = candles[-1]
    indicators, structure = _build_mock_context(last_bar.close, last_bar.timestamp)

    evaluator = VwapRsiBbEvaluator(strategy_mode="strict_bb_rsi", cooldown_bars=4)

    # Exit occurred 2 bars ago -> cooldown_bars=4 must block entry.
    blocked = evaluator.analyze(
        symbol="XAU/USD",
        timeframe="15m",
        candles=candles,
        indicators=indicators,
        structure=structure,
        last_exit_time=candles[-3].timestamp,
    )
    assert blocked.direction == SignalDirection.WAIT
    assert blocked.metadata["cooldown_blocked"] is True
    assert blocked.score_breakdown is not None and blocked.score_breakdown.is_qualified is False

    # Exit occurred 5 bars ago (> 4 bars) -> entry allowed.
    allowed = evaluator.analyze(
        symbol="XAU/USD",
        timeframe="15m",
        candles=candles,
        indicators=indicators,
        structure=structure,
        last_exit_time=candles[-6].timestamp,
    )
    assert allowed.direction == SignalDirection.BUY
    assert allowed.metadata["cooldown_blocked"] is False


def test_evaluator_returns_wait_below_floor_when_no_entry() -> None:
    candles = _build_twelvedata_candles(count=240, volume=1000.0, drop_last_bar=False)
    last_bar = candles[-1]
    indicators, structure = _build_mock_context(last_bar.close, last_bar.timestamp)

    evaluator = VwapRsiBbEvaluator()
    result = evaluator.analyze(
        symbol="XAU/USD",
        timeframe="1h",
        candles=candles,
        indicators=indicators,
        structure=structure,
    )

    assert result.direction == SignalDirection.WAIT
    assert result.score < DEFAULT_MIN_SCORE
    assert result.score_breakdown is not None
    assert result.score_breakdown.is_qualified is False
    assert result.entry_price is None


def test_evaluator_handles_insufficient_candles_gracefully() -> None:
    candles = _build_twelvedata_candles(count=60, volume=0.0)
    last_bar = candles[-1]
    indicators, structure = _build_mock_context(last_bar.close, last_bar.timestamp)

    result = VwapRsiBbEvaluator().analyze(
        symbol="XAU/USD",
        timeframe="1h",
        candles=candles,
        indicators=indicators,
        structure=structure,
    )

    assert result.direction == SignalDirection.WAIT
    assert result.score == 0.0
    assert result.metadata.get("insufficient_data") is True


def test_strategy_manager_and_confluence_engine_integration() -> None:
    candles = _build_twelvedata_candles(count=250, volume=1000.0, drop_last_bar=True)
    candles_15m = _build_twelvedata_candles(count=40, volume=500.0)

    # Shift timestamps into the past relative to now so filter_closed_candles keeps all bars.
    manager = StrategyManager(
        strategies=[SMCStrategy(), VwapRsiBbEvaluator(strategy_mode="strict_bb_rsi")]
    )
    engine = ConfluenceEngine(strategy_manager=manager)

    as_of = candles[-1].timestamp + timedelta(hours=2)
    responses = engine.evaluate_multi(
        symbol="XAU/USD",
        candles_primary=candles,
        timeframe="1h",
        candles_15m=candles_15m,
        as_of=as_of,
        backtest_mode=True,
    )

    names = [r.strategy_name for r in responses]
    assert "Strategy A (SMC Sniper)" in names
    assert "VWAP + RSI + BB Mean-Reversion" in names

    vwap_resp = next(r for r in responses if r.strategy_name == "VWAP + RSI + BB Mean-Reversion")
    assert vwap_resp.direction == SignalDirection.BUY
    assert vwap_resp.setup_score >= DEFAULT_MIN_SCORE
    assert vwap_resp.risk_parameters is not None
    assert vwap_resp.risk_parameters.risk_reward_tp1 == pytest.approx(1.5)
    assert abs(vwap_resp.entry_price - vwap_resp.stop_loss) < 20.0
    assert vwap_resp.take_profit_2 is None


def test_risk_engine_resolve_levels_supports_atr_override_bypass() -> None:
    from app.services.signals.risk_engine import RiskEngine

    engine = RiskEngine(rr_multiple=3.0)
    levels = engine.resolve_levels(
        symbol="XAU/USD",
        direction=SignalDirection.BUY,
        entry_price=2600.0,
        timeframe="15m",
        balance=10000.0,
        risk_percent=1.0,
        override_stop_loss=2588.0,
        override_rr_multiple=1.5,
        override_source="strategy_atr14_x1.50",
    )

    assert levels.stop_loss == pytest.approx(2588.0)
    assert levels.sl_distance == pytest.approx(12.0)  # < 20pt SMC floor
    assert levels.take_profit_1 == pytest.approx(2618.0)  # 1.5 * 12.0
    assert levels.rr_multiple == pytest.approx(1.5)
    assert levels.sl_widened is False
    assert levels.source == "strategy_atr14_x1.50"

    with pytest.raises(ValueError, match="Invalid override_stop_loss"):
        engine.resolve_levels(
            symbol="XAU/USD",
            direction=SignalDirection.BUY,
            entry_price=2600.0,
            timeframe="15m",
            override_stop_loss=2605.0,
        )


def test_evaluator_and_confluence_engine_support_short_atr_override() -> None:
    start = datetime(2026, 1, 5, 0, 0, tzinfo=timezone.utc)
    candles: List[CandleCreate] = []
    price = 2900.0
    # 215-bar steady downtrend so EMA200 stays well above price, followed by
    # 15-bar flat consolidation (RSI ~50, tight BB), then a 3-bar bounce above
    # bb_middle with RSI > 60 while remaining below EMA200.
    for i in range(233):
        if i < 215:
            open_p = price
            close_p = price - 1.8
            high_p = open_p + 0.5
            low_p = close_p - 0.5
            price = close_p
        elif i < 230:
            step = -0.25 if i % 2 == 0 else 0.2
            open_p = price
            close_p = price + step
            high_p = max(open_p, close_p) + 0.3
            low_p = min(open_p, close_p) - 0.3
            price = close_p
        else:
            step = 4.5 if i < 232 else 10.0
            open_p = price
            close_p = price + step
            high_p = close_p + 0.3
            low_p = open_p - 0.3
            price = close_p
        candles.append(
            CandleCreate(
                symbol="XAU/USD",
                timeframe="1h",
                timestamp=start + timedelta(hours=i),
                open=round(open_p, 2),
                high=round(max(high_p, open_p, close_p), 2),
                low=round(min(low_p, open_p, close_p), 2),
                close=round(close_p, 2),
                volume=1000.0,
                source="twelvedata",
                is_closed=True,
            )
        )

    last_bar = candles[-1]
    indicators, structure = _build_mock_context(last_bar.close, last_bar.timestamp)

    # Default allow_short resolves to False on XAU/USD (bull-market protection)
    # and True on other instruments (e.g. EUR/USD).
    default_eval = VwapRsiBbEvaluator(
        strategy_mode="shallow_bb_pullback",
        exit_mode="hybrid",
        atr_sl_mult=2.0,
        rr_target=1.5,
        cooldown_bars=2,
    )
    xau_default_res = default_eval.analyze(
        symbol="XAU/USD",
        timeframe="1h",
        candles=candles,
        indicators=indicators,
        structure=structure,
    )
    assert xau_default_res.direction == SignalDirection.WAIT
    assert xau_default_res.metadata["allow_short"] is False
    assert default_eval._resolve_allow_short("EUR/USD") is True

    evaluator = VwapRsiBbEvaluator(
        strategy_mode="shallow_bb_pullback",
        exit_mode="hybrid",
        allow_short=True,
        atr_sl_mult=2.0,
        rr_target=1.5,
        cooldown_bars=2,
    )
    result = evaluator.analyze(
        symbol="XAU/USD",
        timeframe="1h",
        candles=candles,
        indicators=indicators,
        structure=structure,
    )

    assert result.direction == SignalDirection.SELL
    assert result.metadata["enter_short"] is True
    atr_14 = result.metadata["atr_14"]
    expected_sl = round(result.entry_price + 2.0 * atr_14, 5)
    expected_tp = round(result.entry_price - 2.0 * atr_14 * 1.5, 5)
    assert result.stop_loss == pytest.approx(expected_sl)
    assert result.take_profit_1 == pytest.approx(expected_tp)
    assert result.risk_reward == pytest.approx(1.5)

    manager = StrategyManager(strategies=[evaluator])
    engine = ConfluenceEngine(strategy_manager=manager)
    responses = engine.evaluate_multi(
        symbol="XAU/USD",
        candles_primary=candles,
        timeframe="1h",
        candles_15m=_build_twelvedata_candles(count=40, volume=500.0),
        as_of=candles[-1].timestamp + timedelta(hours=2),
        backtest_mode=True,
    )
    assert len(responses) == 1
    resp = responses[0]
    assert resp.direction == SignalDirection.SELL
    assert resp.stop_loss == pytest.approx(expected_sl)
    assert resp.take_profit_1 == pytest.approx(expected_tp)
    assert resp.risk_parameters is not None
    assert resp.risk_parameters.risk_reward_tp1 == pytest.approx(1.5)
