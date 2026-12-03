"""Per-instrument risk geometry, expressed in PIPS (single source of truth).

Why pips?
---------
The RiskEngine historically hard-coded XAU/USD stop distances in *price points*
(20 / 25), which does not generalize across instruments with different tick/pip
scales. Every instrument therefore declares its stop geometry in pips here, and
the RiskEngine converts to price units with ``pip_size`` from
:mod:`app.services.market_data.symbols`.

``min_sl_pips`` / ``max_sl_pips`` are the structural Stop-Loss floor and cap.
A structural stop closer than the floor is WIDENED to the floor (never
rejected); a structural stop farther than the cap is CLAMPED to the cap. TP
then follows at ``rr_multiple`` x the final distance.

XAU/USD keeps its frozen production geometry: ``20 / 25`` price points at
``pip_size = 0.10`` is exactly ``200 / 250`` pips, so the live model is
bit-for-bit unchanged.
"""

from dataclasses import dataclass
from typing import Dict, Optional

from app.services.market_data.symbols import (
    UnknownSymbolError,
    get_instrument_spec,
    normalize_symbol,
)


@dataclass(frozen=True)
class AssetConfig:
    """Risk geometry for one instrument, all distances in pips."""

    symbol: str
    pip_size: float
    min_sl_pips: float
    max_sl_pips: float
    spread_pips: float  # round-trip cost (entry half + exit half)
    contract_size: float = 1.0
    description: str = ""

    @property
    def min_sl_distance(self) -> float:
        """Stop floor in price units."""
        return self.min_sl_pips * self.pip_size

    @property
    def max_sl_distance(self) -> float:
        """Stop cap in price units."""
        return self.max_sl_pips * self.pip_size

    @property
    def spread_price(self) -> float:
        """Round-trip spread cost in price units."""
        return self.spread_pips * self.pip_size


# Frozen production geometry per active instrument.
#   XAU/USD : pip=0.10 -> 200/250 pips == the legacy 20/25 price-point floor/cap.
#   Future equities/ETFs (e.g. QQQ via Alpaca) can be registered here alongside XAU/USD.
ASSET_CONFIG: Dict[str, AssetConfig] = {
    "XAU/USD": AssetConfig(
        symbol="XAU/USD",
        pip_size=0.10,
        min_sl_pips=200.0,
        max_sl_pips=250.0,
        spread_pips=4.0,  # $0.40 round-trip, the frozen Live Dynamic-Buffered cost
        contract_size=100.0,
        description="Gold spot; legacy 20pt/25pt geometry preserved",
    ),
    "QQQ": AssetConfig(
        symbol="QQQ",
        pip_size=0.01,
        min_sl_pips=150.0,  # $1.50 minimum structural stop
        max_sl_pips=300.0,  # $3.00 maximum structural stop
        spread_pips=2.0,    # $0.02 round-trip execution friction (SIP)
        contract_size=1.0,  # 1 lot = 1 share
        description="Invesco QQQ Trust (Nasdaq-100 ETF); 1 lot = 1 share",
    ),
    "US100": AssetConfig(
        symbol="US100",
        pip_size=0.25,
        min_sl_pips=4.0,     # 1.00 index point minimum
        max_sl_pips=2000.0,  # 500.0 index points maximum
        spread_pips=4.0,     # 1.00 index point spread
        contract_size=1.0,   # $1 per point per 1.0 contract (Capital.com CFD)
        description="Nasdaq 100 Index CFD (Capital.com)",
    ),
}


def get_asset_config(symbol: str) -> AssetConfig:
    """Resolve the frozen risk geometry for ``symbol``.

    Falls back to the centralized instrument spec so an unlisted (but
    registered) symbol still gets a sane, pip-based configuration instead of a
    gold-scaled one.
    """
    canonical = normalize_symbol(symbol)

    if canonical in ASSET_CONFIG:
        return ASSET_CONFIG[canonical]

    spec = get_instrument_spec(canonical)
    return AssetConfig(
        symbol=canonical,
        pip_size=spec.pip_size,
        min_sl_pips=15.0,
        max_sl_pips=25.0,
        spread_pips=1.0,
        contract_size=spec.contract_size,
        description=spec.description,
    )


def is_forex_symbol(symbol: Optional[str]) -> bool:
    """True for FX pairs (not spot gold / equities / indices)."""
    if not symbol:
        return False
    try:
        canonical = normalize_symbol(symbol)
    except UnknownSymbolError:
        upper = str(symbol).upper()
        return "JPY" in upper or (upper.endswith("USD") and "XAU" not in upper)
    return "/" in canonical and "XAU" not in canonical and "XAG" not in canonical
