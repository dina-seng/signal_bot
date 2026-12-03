"""Risk Engine — the single SL/TP actor.

Strict separation of concerns:

  * The Signal Engine finds the entry price and passes it here.
  * This engine NEVER changes, rejects, or re-derives the entry.
  * The stop uses the nearest confirmed 15m structural swing high/low buffered
    by 0.5*ATR(14), bounded by per-instrument minimum/maximum stop distances.
    When no valid swing exists the configured fixed gap is used (see ``gap``).
    XAU/USD stops closer than ``MIN_SL_POINTS`` are widened to that floor so
    spread / minor chop cannot trigger an instant stop-out.
  * TP is placed at exactly ``rr_multiple`` times the final stop distance.
    Raw lots come from the risk budget and are floored to the broker lot step.

Affordability is deliberately NOT evaluated here — this component is a pure
SL/TP/lot calculator.
"""

from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Optional, Sequence

from app.core.config import settings
from app.core.logging import logger
from app.schemas.signal import RiskParameters, SignalDirection
from app.schemas.structure import SwingType
from app.services.market_data.symbols import (
    UnknownSymbolError,
    get_instrument_spec,
    normalize_symbol,
)
from app.services.signals.asset_config import get_asset_config
from app.services.structure.swing_detector import SwingDetector


# Minimum structural stop distance in PRICE POINTS (not pips) for XAU/USD.
# A structural stop closer than this is widened to exactly this distance from
# the entry — it survives normal spread and minor 15m chop instead of being
# stopped out almost instantly. TP stays at rr_multiple x the final distance.
MIN_SL_POINTS: float = 20.0


@dataclass(frozen=True)
class RiskLevels:
    """Immutable SL/TP placement produced by the Risk Engine."""

    symbol: str
    direction: str
    timeframe: str
    entry_price: float
    stop_loss: float
    take_profit_1: Optional[float]
    take_profit_2: Optional[float]
    sl_distance: float
    tp_distance: Optional[float]
    rr_multiple: Optional[float]
    lot_size: float
    source: str
    swing_count: int
    risk_percent: float
    risk_amount_usd: float
    min_lot_risk_usd: float
    raw_lot_size: float = 0.0
    # Set when the structural stop was too close and had to be widened.
    structural_sl: Optional[float] = None
    sl_widened: bool = False


class RiskEngine:
    """Resolve a 15m structural stop and a fixed-RR target from a given entry."""

    def __init__(
        self,
        rr_multiple: Optional[float] = None,
        lot_size: Optional[float] = None,
        gap: Optional[float] = None,
        swing_lookback: Optional[int] = None,
        broker_spec: Any = None,
    ) -> None:
        # Lazy import avoids a signals <-> paper_trading package cycle.
        from app.services.paper_trading.broker_spec import get_broker_spec

        self.rr_multiple = (
            rr_multiple if rr_multiple is not None else float(settings.MIN_RR_TP1)
        )
        self._spec = broker_spec or get_broker_spec(settings.BROKER_SPEC)
        # Broker profile used for lot flooring. When the caller did not pin one,
        # the per-symbol class default is applied in ``_spec_for`` so FX is not
        # floored against the 100-unit gold contract.
        self._broker_spec_arg = broker_spec
        self._explicit_lot = lot_size is not None
        self.lot_size = (
            lot_size if lot_size is not None else float(self._spec.min_lot)
        )
        # Fixed price-unit gap used only when no valid 15m swing exists. When
        # the caller does not supply one, the asset's pip floor is used so a
        # non-gold stop is not silently XAU-scaled.
        self._explicit_gap = gap is not None
        self.gap = gap if gap is not None else 10.0
        self.swing_lookback = (
            swing_lookback if swing_lookback is not None else settings.SWING_LOOKBACK
        )
        self._detector = SwingDetector(default_lookback=self.swing_lookback)

    @staticmethod
    def _direction_value(direction: Any) -> str:
        return str(getattr(direction, "value", direction)).upper().strip()

    def _spec_for(self, symbol: str):
        """Resolve the broker profile for ``symbol``.

        An explicitly injected profile always wins (tests and research pin
        one). Otherwise the symbol-class default is used, keeping gold on its
        frozen profile while FX sizes against a 100,000-unit contract.
        """
        from app.services.paper_trading.broker_spec import get_broker_spec

        if self._broker_spec_arg is not None:
            return self._spec
        try:
            canonical = normalize_symbol(symbol)
        except UnknownSymbolError:
            canonical = str(symbol or "").upper()
        return get_broker_spec(symbol=canonical)

    @staticmethod
    def get_pip_size(symbol: str) -> float:
        """Pip size from the centralized instrument specification."""
        try:
            return get_instrument_spec(symbol).pip_size
        except UnknownSymbolError:
            clean = str(symbol or "").upper().replace("%2F", "/").strip()
            return 0.01 if "JPY" in clean else 0.0001

    @staticmethod
    def get_pip_value_per_lot(symbol: str, current_price: float = 1.0) -> float:
        """USD value per pip for one standard lot (centralized spec)."""
        try:
            return get_instrument_spec(symbol).point_value_per_lot
        except UnknownSymbolError:
            return 10.0

    @staticmethod
    def _atr(candles: Optional[Sequence[Any]], entry: float) -> float:
        """ATR(14) from true range; fallback entry*0.0015 with <15 bars."""
        if candles is None or len(candles) < 15:
            return float(entry) * 0.0015
        try:
            highs = [float(getattr(c, "high")) for c in candles]
            lows = [float(getattr(c, "low")) for c in candles]
            closes = [float(getattr(c, "close")) for c in candles]
            true_ranges = []
            for i in range(1, len(candles)):
                true_ranges.append(
                    max(
                        highs[i] - lows[i],
                        abs(highs[i] - closes[i - 1]),
                        abs(lows[i] - closes[i - 1]),
                    )
                )
            if len(true_ranges) < 14:
                return float(entry) * 0.0015
            return sum(true_ranges[-14:]) / 14.0
        except (TypeError, ValueError, IndexError, AttributeError):
            return float(entry) * 0.0015

    @staticmethod
    def _sl_distance_bounds(symbol: str) -> tuple[float, float]:
        """Minimum / maximum stop distance in PRICE UNITS for this instrument.

        Sourced from :data:`ASSET_CONFIG` (pip-denominated), keeping XAU/USD
        geometry exact while supporting pip-based sizing for future assets.
        """
        config = get_asset_config(symbol)
        return config.min_sl_distance, config.max_sl_distance

    @staticmethod
    def apply_min_sl_buffer(
        direction: Any,
        entry_price: float,
        stop_loss: float,
        symbol: str = "XAU/USD",
    ) -> tuple[float, float, bool]:
        """Widen a too-close structural stop to the asset's pip-based floor.

        Single source of truth for the "tight stop" fix: used by
        ``resolve_levels`` and by execution so no path can persist a
        sub-floor stop. Returns ``(final_sl, final_distance, was_widened)``.
        """
        config = get_asset_config(symbol)
        min_dist = config.min_sl_distance

        side = RiskEngine._direction_value(direction)
        entry = round(float(entry_price), 5)
        original_sl = float(stop_loss)
        distance = abs(entry - original_sl)
        if distance >= min_dist:
            return round(original_sl, 5), round(distance, 5), False

        sl = round(entry - min_dist if side == "BUY" else entry + min_dist, 5)
        # Gold keeps its established "points" wording (20 price points); FX
        # reports pips, which is what its traders read.
        if config.symbol == "XAU/USD":
            unit = f"{min_dist:g} points"
        else:
            unit = f"{config.min_sl_pips:g} pips ({min_dist:g} price units)"
        logger.warning(
            f"SL widened to minimum buffer of {unit}: {symbol} {side} "
            f"structural SL {original_sl:.5f} was {distance:.5f} from "
            f"entry {entry:.5f}."
        )
        return sl, round(min_dist, 5), True

    def calculate_trade_risk(
        self,
        symbol: str,
        direction: SignalDirection,
        entry_price: float,
        atr_value: Optional[float] = None,
        key_support_low: Optional[float] = None,
        key_resistance_high: Optional[float] = None,
        account_balance: Optional[float] = None,
        risk_percent: Optional[float] = None,
        min_rr: Optional[float] = None,
    ) -> RiskParameters:
        """Compatibility sizing API kept on the single RiskEngine source."""
        balance = account_balance or 10000.0
        risk_pct = risk_percent or settings.MAX_RISK_PERCENT
        req_rr_tp1 = min_rr or settings.MIN_RR_TP1
        req_rr_tp2 = settings.MIN_RR_TP2
        pip_size = self.get_pip_size(symbol)

        effective_atr = (
            atr_value if (atr_value is not None and atr_value > 0) else entry_price * 0.0015
        )
        try:
            canonical = normalize_symbol(symbol)
        except UnknownSymbolError:
            canonical = symbol.upper()

        # Structural SL cap: the per-asset pip configuration (ASSET_CONFIG) is
        # the rule for STRUCTURAL levels. The ATR fallback used when structure
        # is absent/invalid is a different regime and keeps its wider,
        # volatility-scaled safety cap. Gold keeps its historical 2500-pip
        # structural cap.
        asset = get_asset_config(canonical)
        max_structural_distance = asset.max_sl_distance
        if canonical == "XAU/USD":
            max_atr_fallback_distance = 2500.0 * pip_size
        else:
            max_atr_fallback_distance = 100.0 * pip_size

        if direction == SignalDirection.BUY:
            if key_support_low is not None and key_support_low < entry_price:
                if (entry_price - key_support_low) > max_structural_distance:
                    logger.warning("Structural support too far; falling back to ATR-based SL.")
                    stop_loss = entry_price - (effective_atr * 1.5)
                    fallback = True
                else:
                    stop_loss = key_support_low - (effective_atr * 0.5)
                    fallback = False
            else:
                stop_loss = entry_price - (effective_atr * 1.5)
                fallback = True
            if stop_loss >= entry_price:
                stop_loss = entry_price - (effective_atr * 1.5)
                fallback = True
            if fallback and (entry_price - stop_loss) > max_atr_fallback_distance:
                stop_loss = entry_price - max_atr_fallback_distance
            risk_price = entry_price - stop_loss
            tp1 = entry_price + (risk_price * req_rr_tp1)
            tp2 = entry_price + (risk_price * req_rr_tp2)
        else:
            if key_resistance_high is not None and key_resistance_high > entry_price:
                if (key_resistance_high - entry_price) > max_structural_distance:
                    logger.warning("Structural resistance too far; falling back to ATR-based SL.")
                    stop_loss = entry_price + (effective_atr * 1.5)
                    fallback = True
                else:
                    stop_loss = key_resistance_high + (effective_atr * 0.5)
                    fallback = False
            else:
                stop_loss = entry_price + (effective_atr * 1.5)
                fallback = True
            if stop_loss <= entry_price:
                stop_loss = entry_price + (effective_atr * 1.5)
                fallback = True
            if fallback and (stop_loss - entry_price) > max_atr_fallback_distance:
                stop_loss = entry_price + max_atr_fallback_distance
            risk_price = stop_loss - entry_price
            tp1 = entry_price - (risk_price * req_rr_tp1)
            tp2 = entry_price - (risk_price * req_rr_tp2)

        risk_pips = round(risk_price / pip_size, 1)
        reward_pips_tp1 = round(abs(tp1 - entry_price) / pip_size, 1)
        reward_pips_tp2 = round(abs(tp2 - entry_price) / pip_size, 1)
        rr_tp1 = round(reward_pips_tp1 / max(1e-6, risk_pips), 2)
        rr_tp2 = round(reward_pips_tp2 / max(1e-6, risk_pips), 2)

        risk_amount_usd = round(balance * (risk_pct / 100.0), 2)
        spec = self._spec_for(symbol)
        # The contract that converts a price move into USD must match the
        # broker profile actually used for lot flooring.
        contract = Decimal(str(self._contract_size(symbol)))
        raw_lots = (
            Decimal(str(risk_amount_usd)) / (Decimal(str(risk_price)) * contract)
            if risk_price > 0
            else Decimal("0")
        )
        executable = spec.floor_lots(raw_lots)
        is_executable = executable >= spec.min_lot
        suggested_lots = float(executable) if is_executable else 0.0
        min_lot_risk_usd = float(spec.min_lot * contract * Decimal(str(risk_price)))

        return RiskParameters(
            entry_price=round(entry_price, 5),
            stop_loss=round(stop_loss, 5),
            take_profit_1=round(tp1, 5),
            take_profit_2=round(tp2, 5),
            risk_pips=risk_pips,
            reward_pips_tp1=reward_pips_tp1,
            reward_pips_tp2=reward_pips_tp2,
            risk_reward_tp1=rr_tp1,
            risk_reward_tp2=rr_tp2,
            account_balance=balance,
            risk_percent=risk_pct,
            risk_amount_usd=risk_amount_usd,
            suggested_lot_size=suggested_lots,
            raw_lot_size=float(raw_lots),
            is_executable=is_executable,
            min_lot_risk_usd=min_lot_risk_usd,
            volume_step=float(spec.lot_step),
        )

    def _contract_size(self, symbol: str) -> float:
        try:
            canonical = normalize_symbol(symbol)
        except UnknownSymbolError:
            return float(self._spec_for(symbol).contract_size)
        if canonical == "XAU/USD":
            return float(self._spec_for(symbol).contract_size)
        from app.services.market_data.symbols import get_instrument_spec
        return float(get_instrument_spec(canonical).contract_size)

    def resolve_orb_levels(
        self,
        *,
        symbol: str = "US100",
        direction: Any,
        entry_price: float,
        daily_atr: float,
        atr_stop_fraction: float = 0.10,
        balance: Optional[float] = None,
        risk_percent: Optional[float] = None,
    ) -> RiskLevels:
        """Resolve ORB SL (10% of 14-day Daily ATR), no fixed TP (EOD exit), and lot size."""
        side = self._direction_value(direction)
        if side not in ("BUY", "SELL"):
            raise ValueError(f"Risk Engine requires BUY or SELL, got {side!r}.")

        entry = round(float(entry_price), 5)
        if entry <= 0:
            raise ValueError("Risk Engine requires a positive entry price.")

        atr_val = float(daily_atr or 0.0)
        if atr_val <= 0:
            raise ValueError("ORB Risk Engine requires a positive 14-day Daily ATR.")

        sl_distance = round(atr_val * float(atr_stop_fraction), 5)
        if sl_distance <= 0:
            raise ValueError("ORB stop distance must be positive.")

        stop_loss = round(
            entry - sl_distance if side == "BUY" else entry + sl_distance, 5
        )
        rpct = (
            float(risk_percent)
            if risk_percent is not None
            else float(getattr(settings, "ORB_RISK_PERCENT", 1.0))
        )
        budget = (
            round(float(balance) * (rpct / 100.0), 2)
            if balance is not None and balance > 0
            else 0.0
        )
        spec = self._spec_for(symbol)
        contract = float(spec.contract_size)
        raw_lots = (
            budget / (sl_distance * contract)
            if sl_distance > 0 and contract > 0 and budget > 0
            else 0.0
        )
        floored_lots = float(spec.floor_lots(Decimal(str(raw_lots))))
        executable_lots = max(float(spec.min_lot), floored_lots)
        lot_size = self.lot_size if self._explicit_lot else executable_lots
        min_lot_risk = round(float(spec.min_lot) * contract * sl_distance, 2)

        return RiskLevels(
            symbol=symbol,
            direction=side,
            timeframe="5m",
            entry_price=entry,
            stop_loss=stop_loss,
            take_profit_1=None,
            take_profit_2=None,
            sl_distance=sl_distance,
            tp_distance=None,
            rr_multiple=None,
            lot_size=lot_size,
            source="daily_atr14_10pct_orb",
            swing_count=0,
            risk_percent=rpct,
            risk_amount_usd=budget,
            min_lot_risk_usd=min_lot_risk,
            raw_lot_size=raw_lots,
            structural_sl=stop_loss,
            sl_widened=False,
        )

    def resolve_levels(
        self,
        *,
        symbol: str,
        direction: Any,
        entry_price: float,
        timeframe: str = "15m",
        candles: Optional[Sequence[Any]] = None,
        swings: Optional[Sequence[Any]] = None,
        balance: Optional[float] = None,
        risk_percent: Optional[float] = None,
        daily_atr: Optional[float] = None,
    ) -> RiskLevels:
        """Place SL/TP around the entry supplied by the Signal Engine.

        The entry is used verbatim (rounded only for display precision). The
        stop is ATR-buffered and bounded; the entry itself is never re-derived
        or rejected here.
        """
        tf = str(timeframe or "15m").lower().strip()
        if tf == "5m" and str(symbol or "").strip().upper() == "US100" and daily_atr is not None:
            return self.resolve_orb_levels(
                symbol=symbol,
                direction=direction,
                entry_price=entry_price,
                daily_atr=daily_atr,
                atr_stop_fraction=float(getattr(settings, "ORB_ATR_STOP_FRACTION", 0.10)),
                balance=balance,
                risk_percent=risk_percent,
            )
        side = self._direction_value(direction)
        if side not in ("BUY", "SELL"):
            raise ValueError(f"Risk Engine requires BUY or SELL, got {side!r}.")

        entry = round(float(entry_price), 5)
        if entry <= 0:
            raise ValueError("Risk Engine requires a positive entry price.")

        # Keep the fixed gap from producing a non-positive price on low-priced
        # instruments (the 10-unit default is XAU-scaled). An implicit gap is
        # the asset's pip floor, so it is instrument-correct. Gold keeps its
        # explicit 10-price-unit default, which the floor then widens (and the
        # widening is reported); FX needs no such repair.
        base_gap = self.gap if self._explicit_gap else self._sl_distance_bounds(symbol)[0]
        gap_widened_by_floor = bool(
            not self._explicit_gap and self._sl_distance_bounds(symbol)[0] > self.gap
        )
        effective_gap = min(base_gap, entry * 0.01)

        if tf != "15m":
            raise ValueError(
                f"Risk Engine is 15m-only; refusing to place levels on {tf!r}."
            )

        bar_swings: Sequence[Any] = (
            list(swings)
            if swings is not None
            else (self._detector.detect_swings(candles, lookback=self.swing_lookback)
                  if candles else [])
        )
        atr = self._atr(candles, entry)
        min_dist, max_dist = self._sl_distance_bounds(symbol)

        if side == "BUY":
            candidates = [
                float(s.price)
                for s in bar_swings
                if getattr(s, "swing_type", None) == SwingType.SWING_LOW
                and 0.0 < float(s.price) < entry
            ]
            structural_sl = max(candidates) if candidates else None
            source = f"{tf}_swing_low_atr_buffered"
            # A 0.5*ATR buffer keeps the stop past the wick tip, not on it.
            candidate_sl = (
                round(structural_sl - 0.5 * atr, 5)
                if structural_sl is not None
                else round(entry - effective_gap, 5)
            )
            if structural_sl is None:
                source = f"{tf}_fixed_gap_{base_gap:g}"
        else:
            candidates = [
                float(s.price)
                for s in bar_swings
                if getattr(s, "swing_type", None) == SwingType.SWING_HIGH
                and float(s.price) > entry > 0
            ]
            structural_sl = min(candidates) if candidates else None
            source = f"{tf}_swing_high_atr_buffered"
            candidate_sl = (
                round(structural_sl + 0.5 * atr, 5)
                if structural_sl is not None
                else round(entry + effective_gap, 5)
            )
            if structural_sl is None:
                source = f"{tf}_fixed_gap_{base_gap:g}"

        # Apply the minimum SL buffer (Option A: widen, never reject) plus the
        # per-instrument floor / maximum cap in price units.
        raw_structural_sl = float(candidate_sl)
        stop_loss, sl_distance, widened = self.apply_min_sl_buffer(
            side, entry, candidate_sl, symbol=symbol
        )
        if not self._explicit_gap and structural_sl is None:
            # Implicit gap == the asset's floor for FX, so the buffer above is a
            # no-op; gold's 10-point default really is widened by the floor.
            widened = widened or gap_widened_by_floor
        if widened:
            source += "_min_floor"
        elif sl_distance < min_dist:
            stop_loss = round(entry - min_dist if side == "BUY" else entry + min_dist, 5)
            sl_distance = round(min_dist, 5)
            source += "_min_floor"
        elif sl_distance > max_dist:
            stop_loss = round(entry - max_dist if side == "BUY" else entry + max_dist, 5)
            sl_distance = round(max_dist, 5)
            source += "_max_cap"
        else:
            sl_distance = round(sl_distance, 5)
            stop_loss = round(stop_loss, 5)
        if sl_distance <= 0:
            stop_loss = round(entry - min_dist if side == "BUY" else entry + min_dist, 5)
            sl_distance = round(min_dist, 5)

        tp_distance = round(sl_distance * self.rr_multiple, 5)
        take_profit = round(
            entry + tp_distance if side == "BUY" else entry - tp_distance, 5
        )

        rpct = (
            risk_percent if risk_percent is not None else float(settings.MAX_RISK_PERCENT)
        )
        budget = round(float(balance) * (float(rpct) / 100.0), 2) if balance is not None else 0.0
        contract = self._contract_size(symbol)
        spec = self._spec_for(symbol)
        raw_lots = (
            budget / (sl_distance * contract) if sl_distance > 0 and contract > 0 else 0.0
        )
        floored_lots = float(spec.floor_lots(Decimal(str(raw_lots))))
        executable_lots = max(float(spec.min_lot), floored_lots)
        lot_size = self.lot_size if self._explicit_lot else executable_lots
        min_lot_risk = round(float(spec.min_lot) * contract * sl_distance, 2)

        return RiskLevels(
            symbol=symbol,
            direction=side,
            timeframe=tf,
            entry_price=entry,
            stop_loss=stop_loss,
            take_profit_1=take_profit,
            take_profit_2=None,
            sl_distance=sl_distance,
            tp_distance=tp_distance,
            rr_multiple=self.rr_multiple,
            lot_size=lot_size,
            source=source,
            swing_count=len(bar_swings),
            risk_percent=float(rpct),
            risk_amount_usd=budget,
            min_lot_risk_usd=min_lot_risk,
            raw_lot_size=raw_lots,
            structural_sl=round(raw_structural_sl, 5),
            sl_widened=widened,
        )

