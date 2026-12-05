"""API dependencies."""

from typing import Generator, Optional
from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session
from app.core.database import get_db
from app.core.config import settings
from app.core.security import decode_session_token, extract_bearer_token
from app.models.user import User
from app.services.auth_service import AuthService
from app.services.market_data import (
    BaseMarketDataProvider,
    IngestionService,
    get_market_data_provider,
)
from app.services.market_data.cache import CachedMarketDataProvider


from app.services.structure import StructureEngine, MultiTimeframeStructureEngine
from app.services.liquidity import LiquidityService
from app.services.indicators import IndicatorService
from app.services.news import (
    BaseNewsProvider,
    ForexFactoryProvider,
    MockNewsProvider,
    NewsFilterEngine,
    NewsIngestionService,
    get_news_provider as get_news_provider_instance,
)


def get_current_user(request: Request, db: Session = Depends(get_db)) -> User:
    """Resolve the authenticated user for private routers.

    ``main.py`` already enforces a Bearer JWT on every non-public path; this
    dependency is the second layer that gives routers a concrete ``User`` and
    therefore a trustworthy ``user_id`` for row-level ownership checks.
    """
    claims = getattr(request.state, "user", None)
    if not claims:
        claims = decode_session_token(
            extract_bearer_token(request.headers.get("authorization"))
        )
    if not claims or not claims.get("sub"):
        raise HTTPException(status_code=401, detail="Not authenticated")
    user = AuthService.get_user(db, str(claims["sub"]))
    if user is None:
        raise HTTPException(status_code=401, detail="Session user no longer exists")
    return user


def get_provider(request: Request = None) -> BaseMarketDataProvider:
    """Dependency for market data provider injecting shared http_client from app.state.

    The provider is wrapped in a module-level TTL/single-flight cache so concurrent
    dashboard polls share one upstream request instead of hammering the rate limit.
    """
    http_client = None
    if request is not None and hasattr(request, "app") and hasattr(request.app, "state"):
        http_client = getattr(request.app.state, "http_client", None)
    return CachedMarketDataProvider(
        get_market_data_provider("twelvedata", http_client=http_client)
    )


def get_ingestion_service(
    db: Session = Depends(get_db),
    provider: BaseMarketDataProvider = Depends(get_provider),
) -> IngestionService:
    """Dependency for ingestion service."""
    return IngestionService(provider=provider, db=db)


def get_structure_engine() -> StructureEngine:
    """Dependency for structure engine."""
    return StructureEngine(
        default_lookback=settings.SWING_LOOKBACK,
        default_tolerance_percent=settings.SR_TOLERANCE_PERCENT,
    )


def get_mtf_structure_engine(
    structure_engine: StructureEngine = Depends(get_structure_engine),
) -> MultiTimeframeStructureEngine:
    """Dependency for multi-timeframe structure engine."""
    return MultiTimeframeStructureEngine(structure_engine=structure_engine)


def get_liquidity_service(
    structure_engine: StructureEngine = Depends(get_structure_engine),
) -> LiquidityService:
    """Dependency for liquidity and advanced structure service."""
    return LiquidityService(structure_engine=structure_engine)


def get_indicator_service() -> IndicatorService:
    """Dependency for technical indicators and price action service."""
    return IndicatorService()


def get_news_provider() -> BaseNewsProvider:
    """Dependency for economic calendar news provider."""
    return get_news_provider_instance(settings.NEWS_PROVIDER)


def get_news_ingestion_service(
    db: Session = Depends(get_db),
    provider: BaseNewsProvider = Depends(get_news_provider),
) -> NewsIngestionService:
    """Dependency for economic news ingestion service."""
    return NewsIngestionService(provider=provider, db=db)


def get_news_filter_engine() -> NewsFilterEngine:
    """Dependency for economic news blackout filter engine."""
    return NewsFilterEngine(
        before_minutes=settings.NEWS_BLACKOUT_BEFORE_MINUTES,
        after_minutes=settings.NEWS_BLACKOUT_AFTER_MINUTES,
    )


from app.services.signals import (
    ConfluenceEngine,
    RiskEngine,
    SignalGenerator,
    SignalScoringEngine,
    StrategyManager,
)


def get_risk_engine() -> RiskEngine:
    """Dependency for the single SL/TP and position-sizing engine."""
    return RiskEngine()


def get_scoring_engine() -> SignalScoringEngine:
    """Dependency for deterministic signal scoring engine."""
    return SignalScoringEngine(min_score_threshold=settings.MIN_SETUP_SCORE)


def get_strategy_manager() -> StrategyManager:
    """Dependency for pluggable strategy manager."""
    return StrategyManager()


def get_confluence_engine(
    liquidity_service: LiquidityService = Depends(get_liquidity_service),
    mtf_engine: MultiTimeframeStructureEngine = Depends(get_mtf_structure_engine),
    indicator_service: IndicatorService = Depends(get_indicator_service),
    news_filter: NewsFilterEngine = Depends(get_news_filter_engine),
    risk_engine: RiskEngine = Depends(get_risk_engine),
    strategy_manager: StrategyManager = Depends(get_strategy_manager),
) -> ConfluenceEngine:
    """Dependency for unified multi-strategy consensus engine."""
    return ConfluenceEngine(
        liquidity_service=liquidity_service,
        mtf_engine=mtf_engine,
        indicator_service=indicator_service,
        news_filter=news_filter,
        risk_engine=risk_engine,
        min_score_threshold=settings.MIN_SETUP_SCORE,
        strategy_manager=strategy_manager,
    )


def get_signal_generator(
    confluence_engine: ConfluenceEngine = Depends(get_confluence_engine),
    scoring_engine: SignalScoringEngine = Depends(get_scoring_engine),
) -> SignalGenerator:
    """Dependency for signal generator and market scanner service."""
    return SignalGenerator(
        confluence_engine=confluence_engine,
        scoring_engine=scoring_engine,
    )


from app.services.backtesting import BacktestEngine, ParameterOptimizer, BacktestService


def get_backtest_engine(
    signal_generator: SignalGenerator = Depends(get_signal_generator),
    risk_engine: RiskEngine = Depends(get_risk_engine),
) -> BacktestEngine:
    """Dependency for BacktestEngine."""
    return BacktestEngine(signal_generator=signal_generator, risk_engine=risk_engine)


def get_backtest_service(
    engine: BacktestEngine = Depends(get_backtest_engine),
) -> BacktestService:
    """Dependency for BacktestService."""
    return BacktestService(engine=engine)


from app.services.paper_trading import (
    VirtualAccountManager,
    PaperOrderExecutor,
    PaperPositionManager,
    PaperTradingService,
)


def get_virtual_account_manager() -> VirtualAccountManager:
    """Dependency for VirtualAccountManager."""
    return VirtualAccountManager()


def get_paper_trading_service(
    account_manager: VirtualAccountManager = Depends(get_virtual_account_manager),
    risk_engine: RiskEngine = Depends(get_risk_engine),
    signal_generator: SignalGenerator = Depends(get_signal_generator),
) -> PaperTradingService:
    """Dependency for PaperTradingService."""
    order_executor = PaperOrderExecutor(
        account_manager=account_manager,
        risk_engine=risk_engine,
        signal_generator=signal_generator,
    )
    position_manager = PaperPositionManager(
        account_manager=account_manager,
        risk_engine=risk_engine,
    )
    return PaperTradingService(
        account_manager=account_manager,
        order_executor=order_executor,
        position_manager=position_manager,
    )


from app.services.telegram import (
    BaseTelegramClient,
    get_telegram_client,
    TelegramCommandHandler,
    AutomatedMarketScanner,
    TelegramBotService,
    get_shared_scanner,
)


_singleton_telegram_client: Optional[BaseTelegramClient] = None
_singleton_bot_service: Optional[TelegramBotService] = None


def get_telegram_client_dep() -> BaseTelegramClient:
    """Dependency for Telegram client."""
    global _singleton_telegram_client
    if _singleton_telegram_client is None:
        _singleton_telegram_client = get_telegram_client()
    return _singleton_telegram_client


def get_telegram_bot_service(
    telegram_client: BaseTelegramClient = Depends(get_telegram_client_dep),
    signal_generator: SignalGenerator = Depends(get_signal_generator),
    paper_service: PaperTradingService = Depends(get_paper_trading_service),
    news_filter: NewsFilterEngine = Depends(get_news_filter_engine),
    market_provider: BaseMarketDataProvider = Depends(get_provider),
    news_provider: BaseNewsProvider = Depends(get_news_provider),
) -> TelegramBotService:
    """Dependency for TelegramBotService."""
    global _singleton_bot_service
    if _singleton_bot_service is None or _singleton_bot_service.client != telegram_client:
        cmd_handler = TelegramCommandHandler(
            signal_generator=signal_generator,
            paper_service=paper_service,
            news_filter=news_filter,
            telegram_client=telegram_client,
            market_provider=market_provider,
            news_provider=news_provider,
        )
        scanner = get_shared_scanner()
        scanner.signal_generator = signal_generator
        scanner.paper_service = paper_service
        scanner.telegram_client = telegram_client
        scanner.market_provider = market_provider
        scanner.news_provider = news_provider
        _singleton_bot_service = TelegramBotService(
            client=telegram_client,
            command_handler=cmd_handler,
            scanner=scanner,
        )
    return _singleton_bot_service



