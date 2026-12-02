"""5-Minute Opening Range Breakout (ORB) Strategy package (Zarattini et al. 2024)."""

from app.services.strategies.orb_strategy.backtest import (
    ORBSignal,
    ORBSimResult,
    ORBTrade,
    evaluate_orb_gates,
    generate_orb_signals,
    run_orb_track1,
    simulate_orb,
    summarize_orb_trades,
)
from app.services.strategies.orb_strategy.strategy import (
    ORBConfig,
    ORBStrategy,
    OpeningRange,
    compute_opening_ranges,
    compute_prior_daily_atr,
    compute_prior_daily_atr_from_daily_bars,
)

__all__ = [
    "ORBConfig",
    "ORBSignal",
    "ORBSimResult",
    "ORBStrategy",
    "ORBTrade",
    "OpeningRange",
    "compute_opening_ranges",
    "compute_prior_daily_atr",
    "compute_prior_daily_atr_from_daily_bars",
    "evaluate_orb_gates",
    "generate_orb_signals",
    "run_orb_track1",
    "simulate_orb",
    "summarize_orb_trades",
]
