"""Frozen parameter definitions for the US100 ORB backtest engine."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, time
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

import yaml


@dataclass(frozen=True)
class ORBParams:
    """All tunable parameters for the US100 Opening Range Breakout strategy."""

    # Opening range & session windows (America/New_York)
    or_minutes: int = 5  # {5, 15, 30}
    session_start_et: time = time(9, 30)
    session_end_et: time = time(16, 0)
    cutoff_time_et: time = time(11, 30)
    exit_time_et: time = time(15, 55)

    # Bias & prior-day ATR filter
    atr_period: int = 14
    delta: float = 0.0  # Skip day if |C - O| < delta * ATR14
    allow_reversal: bool = False  # If False, long only when s=+1, short only when s=-1

    # Breakout & stop/target geometry
    buffer_points: float = 0.0
    stop_type: str = "range_opposite"  # "range_opposite" | "range_mid"
    target_R: Optional[float] = None  # {1.0, 2.0, 3.0, None}
    k_spread: float = 2.0  # Skip entry if risk r < k_spread * spread
    spread_points: float = 1.8  # Fallback spread when only mid prices exist

    # Multi-trade / re-arming / risk guardrails
    max_trades_per_day: Optional[int] = None
    rearm_required: bool = True
    cooldown_bars_after_stop: int = 0
    daily_loss_limit_R: Optional[float] = None

    # Optional range-ratio skip filters (off by default, tested one at a time)
    rho_min: Optional[float] = None
    rho_max: Optional[float] = None

    def __post_init__(self) -> None:
        if self.or_minutes not in (5, 15, 30):
            raise ValueError(f"or_minutes must be one of {{5, 15, 30}}, got {self.or_minutes}")
        if self.stop_type not in ("range_opposite", "range_mid"):
            raise ValueError(
                f"stop_type must be 'range_opposite' or 'range_mid', got {self.stop_type!r}"
            )
        if self.target_R is not None and self.target_R <= 0:
            raise ValueError(f"target_R must be > 0 or None, got {self.target_R}")
        if self.delta < 0:
            raise ValueError(f"delta must be >= 0, got {self.delta}")
        if self.buffer_points < 0:
            raise ValueError(f"buffer_points must be >= 0, got {self.buffer_points}")
        if self.k_spread < 0:
            raise ValueError(f"k_spread must be >= 0, got {self.k_spread}")
        if self.spread_points < 0:
            raise ValueError(f"spread_points must be >= 0, got {self.spread_points}")
        if self.max_trades_per_day is not None and self.max_trades_per_day < 1:
            raise ValueError(f"max_trades_per_day must be >= 1 or None, got {self.max_trades_per_day}")
        if self.cooldown_bars_after_stop < 0:
            raise ValueError(
                f"cooldown_bars_after_stop must be >= 0, got {self.cooldown_bars_after_stop}"
            )
        if self.daily_loss_limit_R is not None and self.daily_loss_limit_R <= 0:
            raise ValueError(
                f"daily_loss_limit_R must be > 0 or None, got {self.daily_loss_limit_R}"
            )


PREREGISTERED_CONFIG_PATH: Path = Path(__file__).resolve().with_name("preregistered_config.yaml")


def load_preregistered_config(
    config_path: Optional[Path] = None,
) -> Tuple[date, ORBParams, Dict[str, Any]]:
    """Load the frozen pre-registered ORB configuration from YAML (no CLI overrides)."""
    path = config_path or PREREGISTERED_CONFIG_PATH
    if not path.exists():
        raise FileNotFoundError(f"Pre-registered config not found at {path}")

    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or "strategy" not in raw:
        raise ValueError(f"Invalid pre-registered config structure in {path}")

    prereg_date = date.fromisoformat(str(raw["preregistered_date"]))
    strat = dict(raw["strategy"])
    params = ORBParams(
        or_minutes=int(strat["or_minutes"]),
        target_R=None if strat.get("target_R") is None else float(strat["target_R"]),
        stop_type=str(strat["stop_type"]),
        max_trades_per_day=(
            None if strat.get("max_trades_per_day") is None else int(strat["max_trades_per_day"])
        ),
        rearm_required=bool(strat["rearm_required"]),
        buffer_points=float(strat["buffer_points"]),
        delta=float(strat["delta"]),
        atr_period=int(strat["atr_period"]),
        allow_reversal=bool(strat["allow_reversal"]),
        k_spread=float(strat["k_spread"]),
        spread_points=float(strat["spread_points"]),
        cooldown_bars_after_stop=int(strat["cooldown_bars_after_stop"]),
        daily_loss_limit_R=(
            None if strat.get("daily_loss_limit_R") is None else float(strat["daily_loss_limit_R"])
        ),
        rho_min=None if strat.get("rho_min") is None else float(strat["rho_min"]),
        rho_max=None if strat.get("rho_max") is None else float(strat["rho_max"]),
    )
    meta = {
        "preregistered_date": prereg_date,
        "epic": str(raw.get("epic", "US100")),
        "resolution": str(raw.get("resolution", "MINUTE_5")),
        "env_default": str(raw.get("env_default", "live")),
        "config_path": str(path),
    }
    return prereg_date, params, meta
