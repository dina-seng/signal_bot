"""Broker-specific lot specifications for paper-trading position sizing."""

from dataclasses import dataclass
from decimal import Decimal, ROUND_FLOOR
from typing import Dict, Optional


@dataclass(frozen=True)
class BrokerSpec:
    """Contract/lot conventions used to convert a risk budget into lots."""

    name: str
    contract_size: Decimal
    min_lot: Decimal
    lot_step: Decimal
    currency: str = "USD"

    def floor_lots(self, raw_lots: Decimal) -> Decimal:
        """Floor raw lots onto the broker lot grid — never round up."""
        steps = (raw_lots / self.lot_step).to_integral_value(rounding=ROUND_FLOOR)
        return steps * self.lot_step


# Default profile preserves the current paper-venue behaviour exactly.
BROKER_SPECS: Dict[str, BrokerSpec] = {
    "exness_standard_xauusd": BrokerSpec(
        name="exness_standard_xauusd",
        contract_size=Decimal("100"),
        min_lot=Decimal("0.01"),
        lot_step=Decimal("0.01"),
        currency="USD",
    ),
    # FX standard account: 1.00 lot = 100,000 base units, min 0.01 lot.
    # At EUR/USD 1.10 one 0.01 lot is ~$1.10 notional per pip ($0.10/pip),
    # so a 15-pip stop risks ~$1.50 — well inside a $20 budget.
    "exness_standard_fx": BrokerSpec(
        name="exness_standard_fx",
        contract_size=Decimal("100000"),
        min_lot=Decimal("0.01"),
        lot_step=Decimal("0.01"),
        currency="USD",
    ),
    # FX micro/cent profile for very small accounts: 0.001 lot step.
    "exness_micro_fx": BrokerSpec(
        name="exness_micro_fx",
        contract_size=Decimal("100000"),
        min_lot=Decimal("0.001"),
        lot_step=Decimal("0.001"),
        currency="USD",
    ),
    "theoretical_fractional": BrokerSpec(
        name="theoretical_fractional",
        contract_size=Decimal("100"),
        min_lot=Decimal("0.0001"),
        lot_step=Decimal("0.0001"),
        currency="USD",
    ),
    "alpaca_equity": BrokerSpec(
        name="alpaca_equity",
        contract_size=Decimal("1"),
        min_lot=Decimal("1"),
        lot_step=Decimal("1"),
        currency="USD",
    ),
    "capital_com_us100": BrokerSpec(
        name="capital_com_us100",
        contract_size=Decimal("1"),
        min_lot=Decimal("0.01"),
        lot_step=Decimal("0.01"),
        currency="USD",
    ),
}

DEFAULT_BROKER_SPEC_NAME = "exness_standard_xauusd"

# Symbol class -> broker profile. Gold keeps its frozen profile; FX uses a
# 100,000-unit contract. The micro profile (0.001 lot step) is the default for
# FX because a 15-25 pip stop on a standard 0.01 lot risks $150-250 — well over
# a $2,000 account's 1% ($20) budget. Without this, FX lots were floored
# against the 100-unit gold contract and every trade collapsed to a
# budget-violating minimum lot.
DEFAULT_SPEC_BY_ASSET_CLASS: Dict[str, str] = {
    "metal": "exness_standard_xauusd",
    "forex": "exness_micro_fx",
    "equity": "alpaca_equity",
    "index": "capital_com_us100",
}

FOREX_SYMBOLS = frozenset({"EUR/USD", "USD/JPY", "GBP/USD", "AUD/USD"})
EQUITY_SYMBOLS = frozenset({"QQQ"})
INDEX_SYMBOLS = frozenset({"US100"})


def broker_spec_name_for(symbol: Optional[str], default: Optional[str] = None) -> str:
    """Resolve the broker profile name appropriate for ``symbol``."""
    canonical = str(symbol or "").upper().replace(" ", "")
    if canonical in INDEX_SYMBOLS:
        return DEFAULT_SPEC_BY_ASSET_CLASS["index"]
    if canonical in EQUITY_SYMBOLS:
        return DEFAULT_SPEC_BY_ASSET_CLASS["equity"]
    if canonical in FOREX_SYMBOLS or (
        "/" in canonical and "XAU" not in canonical and "XAG" not in canonical
    ):
        return DEFAULT_SPEC_BY_ASSET_CLASS["forex"]
    return default or DEFAULT_SPEC_BY_ASSET_CLASS["metal"]


def get_broker_spec(name: Optional[str] = None, symbol: Optional[str] = None) -> BrokerSpec:
    """Resolve a profile by name; unknown names fail fast.

    When ``name`` is omitted and ``symbol`` is supplied, the symbol-class
    default is used so FX never sizes against the gold contract.
    """
    key = (name or broker_spec_name_for(symbol)).strip()
    if key not in BROKER_SPECS:
        raise ValueError(
            f"Unknown broker spec '{key}'. Available: {sorted(BROKER_SPECS)}"
        )
    return BROKER_SPECS[key]
