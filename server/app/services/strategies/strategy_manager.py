"""Strategy Manager — orchestrates all registered trading strategies.

The manager holds a list of ``BaseStrategy`` instances and provides a
single entry-point (``run_all_strategies``) that fans out analysis across
every strategy and collects the results.
"""

from typing import Any, FrozenSet, List, Optional, Sequence

from app.core.config import ACTIVE_SYMBOLS, ARCHIVED_FOREX_SYMBOLS
from app.core.logging import logger
from app.schemas.indicators import IndicatorAnalysisResponse
from app.schemas.liquidity import AdvancedStructureAnalysisResponse
from app.schemas.structure import MultiTimeframeStructureResponse
from app.services.market_data.symbols import UnknownSymbolError, normalize_symbol
from app.services.strategies.base import BaseStrategy, StrategyResult


class StrategyManager:
    """Orchestrator that runs every registered strategy and collects results.

    Usage::

        manager = StrategyManager()
        results = manager.run_all_strategies(
            symbol="XAU/USD",
            timeframe="1h",
            candles=c_prim,
            indicators=indicator_analysis,
            structure=structure_analysis,
        )
        for r in results:
            print(f"{r.strategy_name}: {r.direction.value} @ {r.score:.1f}")
    """

    def __init__(
        self,
        strategies: Optional[List[BaseStrategy]] = None,
        enabled_symbols: Optional[Sequence[str]] = None,
        disabled_symbols: Optional[Sequence[str]] = None,
    ) -> None:
        if strategies is not None:
            self.strategies: List[BaseStrategy] = strategies
        else:
            # Lazy imports to avoid circular dependency:
            # strategy_manager -> smc_strategy -> signals.evaluators -> signals.__init__ -> confluence_engine -> strategy_manager
            from app.services.strategies.orb_strategy.strategy import ORBStrategy
            from app.services.strategies.smc_strategy import SMCStrategy

            self.strategies = [SMCStrategy(), ORBStrategy()]
        # Live SMC scanner lock: XAU/USD only; EUR/USD and USD/JPY archived.
        # US100 is enabled separately for the promoted ORB strategy.
        self.enabled_symbols: FrozenSet[str] = frozenset(
            self._canonical(s) for s in (enabled_symbols if enabled_symbols is not None else ACTIVE_SYMBOLS)
        )
        self.disabled_symbols: FrozenSet[str] = frozenset(
            self._canonical(s) for s in (disabled_symbols if disabled_symbols is not None else ARCHIVED_FOREX_SYMBOLS)
        )
        self.orb_symbols: FrozenSet[str] = frozenset({"US100"})

    @staticmethod
    def _canonical(symbol: str) -> str:
        try:
            return normalize_symbol(symbol)
        except UnknownSymbolError:
            return str(symbol or "").strip().upper().replace("%2F", "/")

    def is_symbol_enabled(self, symbol: str) -> bool:
        """Return True when ``symbol`` is active for SMC or an active ORB strategy."""
        canonical = self._canonical(symbol)
        if canonical in self.disabled_symbols:
            return False
        if canonical in self.orb_symbols and any(
            getattr(s, "supports_symbol", lambda _sym: True)(canonical)
            and "ORB" in s.name.upper()
            for s in self.strategies
        ):
            return True
        if self.enabled_symbols and canonical not in self.enabled_symbols:
            return False
        return True


    def register(self, strategy: BaseStrategy) -> None:
        """Add a new strategy to the pipeline at runtime."""
        self.strategies.append(strategy)
        logger.info(f"Registered strategy: {strategy.name}")

    def run_all_strategies(
        self,
        symbol: str,
        timeframe: str,
        candles: Sequence[Any],
        indicators: IndicatorAnalysisResponse,
        structure: AdvancedStructureAnalysisResponse,
        mtf: Optional[MultiTimeframeStructureResponse] = None,
        candles_15m: Optional[Sequence[Any]] = None,
        htf_trend: Optional[str] = None,
        allow_disabled_symbols: bool = False,
        **kwargs: Any,
    ) -> List[StrategyResult]:
        """Execute every registered strategy and return the list of results.

        Strategies that raise exceptions are logged and skipped so a single
        broken strategy cannot take down the entire signal pipeline.
        """
        if not allow_disabled_symbols and not self.is_symbol_enabled(symbol):
            logger.info(
                f"StrategyManager: '{symbol}' is disabled/archived for live SMC scanning "
                f"(active: {sorted(self.enabled_symbols)})."
            )
            return []

        results: List[StrategyResult] = []

        # Determine HTF trend context if not passed
        current_htf_trend = htf_trend
        if current_htf_trend is None:
            if mtf is not None and hasattr(mtf, "timeframes") and "1h" in mtf.timeframes:
                t = mtf.timeframes["1h"].trend
                current_htf_trend = t.value if hasattr(t, "value") else str(t).upper()
            elif structure is not None and hasattr(structure, "trend"):
                t = structure.trend
                current_htf_trend = t.value if hasattr(t, "value") else str(t).upper()
            elif mtf is not None and hasattr(mtf, "primary_trend"):
                t = mtf.primary_trend
                current_htf_trend = t.value if hasattr(t, "value") else str(t).upper()
            else:
                current_htf_trend = "RANGING"

        for strategy in self.strategies:
            supports_fn = getattr(strategy, "supports_symbol", None)
            if callable(supports_fn) and not supports_fn(symbol):
                continue
            try:
                call_kwargs = dict(kwargs)
                call_kwargs["htf_trend"] = current_htf_trend

                result = strategy.analyze(
                    symbol=symbol,
                    timeframe=timeframe,
                    candles=candles,
                    indicators=indicators,
                    structure=structure,
                    mtf=mtf,
                    candles_15m=candles_15m,
                    **call_kwargs,
                )
                results.append(result)
                logger.debug(
                    f"Strategy '{strategy.name}' [{symbol}][{timeframe}]: "
                    f"{result.direction.value} (Score: {result.score:.1f})"
                )
            except Exception as exc:
                logger.error(
                    f"Strategy '{strategy.name}' failed for {symbol} [{timeframe}]: {exc}",
                    exc_info=True,
                )

        return results
