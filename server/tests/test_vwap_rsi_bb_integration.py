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
    candles = _build_twelvedata_candles(count=80, volume=0.0, include_forming_bar=True)
    enriched = enrich_ohlcv(candles)

    assert list(enriched.columns) == ENRICHED_COLUMNS
    assert int(enriched.isna().sum().sum()) == 0
    assert enriched.attrs["vwap_volume_proxy"] is True
    # 80 closed bars -> 49 warm-up dropped -> 31 rows (forming bar excluded)
    assert len(enriched) == 31


def test_enricher_accepts_dataframe_with_positive_volume() -> None:
    candles = _build_twelvedata_candles(count=75, volume=1500.0)
    df = pd.DataFrame([c.model_dump() for c in candles])
    enriched = VwapRsiBbFeatureEnricher().enrich(df)

    assert list(enriched.columns) == ENRICHED_COLUMNS
    assert int(enriched.isna().sum().sum()) == 0
    assert enriched.attrs["vwap_volume_proxy"] is False


def test_evaluator_translates_enter_long_with_60_floor_and_3r_contract() -> None:
    candles = _build_twelvedata_candles(count=90, volume=1000.0, drop_last_bar=True)
    candles_15m = _build_twelvedata_candles(count=30, volume=500.0)
    last_bar = candles[-1]
    indicators, structure = _build_mock_context(last_bar.close, last_bar.timestamp)

    evaluator = VwapRsiBbEvaluator()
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
    assert result.stop_loss is not None and result.stop_loss < result.entry_price
    assert result.take_profit_1 is not None and result.take_profit_1 > result.entry_price
    assert result.take_profit_2 is None  # single full 3R exit policy
    assert result.risk_reward == pytest.approx(3.0)
    assert result.metadata["enter_long"] is True


def test_evaluator_returns_wait_below_floor_when_no_entry() -> None:
    candles = _build_twelvedata_candles(count=80, volume=1000.0, drop_last_bar=False)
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
    candles = _build_twelvedata_candles(count=20, volume=0.0)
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
    candles = _build_twelvedata_candles(count=90, volume=1000.0, drop_last_bar=True)
    candles_15m = _build_twelvedata_candles(count=40, volume=500.0)

    # Shift timestamps into the past relative to now so filter_closed_candles keeps all bars.
    manager = StrategyManager(strategies=[SMCStrategy(), VwapRsiBbEvaluator()])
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
    assert vwap_resp.risk_parameters.risk_reward_tp1 == pytest.approx(3.0)
    assert vwap_resp.take_profit_2 is None
