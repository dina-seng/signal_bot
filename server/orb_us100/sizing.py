"""Position sizing for US100 CFD ORB backtests."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_FLOOR


@dataclass(frozen=True)
class SizingResult:
    units: float
    risk_units_raw: float
    leverage_units_raw: float
    capped_by_leverage: bool
    estimated_risk_cash: float
    notional_value: float


def floor_to_step(value: float, lot_step: float) -> float:
    """Round ``value`` strictly DOWN to an integer multiple of ``lot_step``."""
    if value <= 0 or lot_step <= 0:
        return 0.0
    d_val = Decimal(str(value))
    d_step = Decimal(str(lot_step))
    steps = (d_val / d_step).to_integral_value(rounding=ROUND_FLOOR)
    return float(steps * d_step)


def calculate_position_size(
    equity: float,
    risk_fraction: float,
    stop_distance: float,
    entry_price: float,
    point_value: float = 1.0,
    lot_step: float = 0.1,
    min_lot: float = 0.1,
    max_leverage: float = 20.0,
) -> SizingResult:
    """Compute position size in units/contracts rounded down and leverage-capped.

    Formula:
        risk_units = (risk_fraction * equity) / (stop_distance * point_value)
        lev_units  = (max_leverage * equity) / (entry_price * point_value)
        units      = floor_to_step(min(risk_units, lev_units), lot_step)
    """
    if (
        equity <= 0
        or risk_fraction <= 0
        or stop_distance <= 0
        or entry_price <= 0
        or point_value <= 0
        or lot_step <= 0
        or max_leverage <= 0
    ):
        return SizingResult(
            units=0.0,
            risk_units_raw=0.0,
            leverage_units_raw=0.0,
            capped_by_leverage=False,
            estimated_risk_cash=0.0,
            notional_value=0.0,
        )

    risk_budget = risk_fraction * equity
    risk_units_raw = risk_budget / (stop_distance * point_value)
    leverage_units_raw = (max_leverage * equity) / (entry_price * point_value)

    capped = leverage_units_raw < risk_units_raw
    effective_raw = min(risk_units_raw, leverage_units_raw)
    units = floor_to_step(effective_raw, lot_step)

    if units < min_lot:
        units = 0.0

    return SizingResult(
        units=units,
        risk_units_raw=risk_units_raw,
        leverage_units_raw=leverage_units_raw,
        capped_by_leverage=capped,
        estimated_risk_cash=units * stop_distance * point_value,
        notional_value=units * entry_price * point_value,
    )
