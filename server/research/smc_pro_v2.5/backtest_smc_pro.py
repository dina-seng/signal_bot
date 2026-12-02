"""Phase 2 backtest — SMC Pro v2.5: mirror vs tradeable variant (A/B/C matrix).

Structure copied from ``backtest_dynamic_buffered.py``. The *only* changed input
is the signal source: ``SMCProStrategy.analyze()`` replaces ``SMCStrategy``.

Execution geometry for Scenario A is imported unchanged from the live/baseline
path:
  * entry  = signal 15m close +/- half-spread (0.5 pip), rounded to 5dp
  * SL     = RiskEngine.resolve_levels on 15m candles up to the signal bar,
             then apply_min_sl_buffer (20pt floor, engine 25pt cap)
  * TP     = 3:1 from the final buffered SL distance (settings.MIN_RR_TP1)
  * lot    = FIXED 0.01, $1.00 per 1.00 price point
  * slots  = one open trade at a time per account; overlapping signals skipped
  * dedup  = XAU/USD_1h_<DIR>_<last closed 1h bar ts>
  * both SL and TP in one bar -> SL wins (conservative, matches live)

Scenarios
---------
  A = pure Pine mirror (no filters), original structural-SL execution path.
  B = SMCProTradeableStrategy with all quality gates DISABLED -> isolates the
      zone-based stop change (swept extreme / tapped zone boundary, further of
      the two, 20pt floor, 3R TP).
  C = SMCProTradeableStrategy with all three quality gates ENABLED.
      Gate A: CHoCH/BOS break body > 1.0 x ATR(14).
      Gate B: tapped zone created AFTER the liquidity sweep.
      Gate C: 1H EMA50 not strongly against the trade direction (> 1 ATR away).

Gates and the zone stop are ADDITIONS to this system, not Pine rules.

Usage
-----
    cd server
    python scripts/backtest_smc_pro.py
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import sqlite3
import sys
from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Sequence, Tuple

try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except (AttributeError, ValueError):
    pass

# ARCHIVED RESEARCH (not production code) — see server/research/README.md.
# Paths are anchored three levels up: server/research/smc_pro_v2.5/<this file>.
REPO_ROOT = Path(__file__).resolve().parents[3]
SERVER_ROOT = REPO_ROOT / "server"
RESEARCH_DIR = Path(__file__).resolve().parent
for _p in (
    str(SERVER_ROOT),
    str(SERVER_ROOT / "scripts"),
    str(SERVER_ROOT / "research" / "archive"),
    str(RESEARCH_DIR),
):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from app.core.config import settings  # noqa: E402
from app.schemas.candle import CandleCreate  # noqa: E402
from app.schemas.signal import SignalDirection  # noqa: E402
from app.services.market_data.calendar import filter_open_market_candles  # noqa: E402
from app.services.market_data.resample import resample_ohlc  # noqa: E402
from app.services.paper_trading.broker_spec import get_broker_spec  # noqa: E402
from app.services.paper_trading.order_executor import FIXED_LOT_SIZE  # noqa: E402
from app.services.signals.risk_engine import MIN_SL_POINTS, RiskEngine  # noqa: E402
from app.services.strategies.smc_pro_strategy import SMCProStrategy  # noqa: E402
from smc_pro_tradeable import SMCProTradeableStrategy  # noqa: E402  (archived sibling)

# Reuse the baseline's exact cache loader and execution simulator so geometry,
# dedup and single-slot sequencing are bit-identical to the live SMC model.
from backtest_dynamic_buffered import (  # noqa: E402
    DEFAULT_CACHE_DB,
    WARMUP_BARS,
    DynamicTrade,
    _fmt_num,
    _load_cached_bars,
    _opportunity_key,
    compute_metrics,
    simulate_dynamic_buffered,
)
from backtest_dynamic_buffered import Signal, SimResult, Trade  # noqa: E402

logging.getLogger("forex_signal_bot").setLevel(logging.CRITICAL)

SYMBOL = "XAU/USD"
ANALYSIS_TIMEFRAME = "15m"  # Pine is a visual indicator on the 15m chart
TF_15M = timedelta(minutes=15)
TF_1H = timedelta(hours=1)
TF_4H = timedelta(hours=4)
YEARS = list(range(2020, 2027))

DEFAULT_CKPT_DIR = SERVER_ROOT / "data" / "smc_pro_signal_checkpoints"
CKPT_TRADEABLE = SERVER_ROOT / "data" / "smc_pro_tradeable_checkpoints"
DEFAULT_REPORT = REPO_ROOT / "reports" / "smc_pro" / "phase2_tradeable_matrix_report.txt"

# Baseline from reports/dynamic_buffered/backtest_report.txt (Live SMC Dynamic Buffered)
BASELINE_TRADES = 458
BASELINE_WR = 27.95
BASELINE_NET = 1114.74
BASELINE_PF = 1.16

GATE_LABELS = {
    "A_displacement": "A (break body > 1.0xATR)",
    "B_fresh_zone": "B (zone newer than sweep)",
    "C_htf_alignment": "C (1H EMA50 alignment)",
}


@dataclass
class TradeableSignal(Signal):
    """A Pine setup bar plus the zone-stop geometry and per-gate verdicts.

    The engine's own SL/TP are computed at the signal close; execution re-checks
    the buffer against the actual fill (close +/- half-spread), exactly like the
    live path, so only the RAW zone stop is carried across.
    """

    index: int = 0
    decision_time: datetime = datetime.min
    direction: str = ""
    score: float = 0.0
    close: float = 0.0
    opportunity_key: str = ""
    raw_stop: float = 0.0
    failed_gates: Tuple[str, ...] = ()
    zone_kind: str = ""
    sl_distance_at_signal: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        d = super().to_dict()
        d.update(
            {
                "raw_stop": self.raw_stop,
                "failed_gates": list(self.failed_gates),
                "zone_kind": self.zone_kind,
                "sl_distance_at_signal": self.sl_distance_at_signal,
            }
        )
        return d

    @staticmethod
    def from_dict(d: Dict[str, Any]) -> "TradeableSignal":
        return TradeableSignal(
            index=int(d["index"]),
            decision_time=datetime.fromisoformat(d["decision_time"]),
            direction=str(d["direction"]),
            score=float(d["score"]),
            close=float(d["close"]),
            opportunity_key=str(d["opportunity_key"]),
            raw_stop=float(d["raw_stop"]),
            failed_gates=tuple(d.get("failed_gates") or ()),
            zone_kind=str(d.get("zone_kind") or ""),
            sl_distance_at_signal=float(d.get("sl_distance_at_signal") or 0.0),
        )


def _strategy_hash() -> str:
    h = hashlib.sha256()
    h.update((SERVER_ROOT / "app/services/strategies/smc_pro_strategy.py").read_bytes())
    return h.hexdigest()[:16]


# ---------------------------------------------------------------------------
# Signal generation — SMCProStrategy.analyze() on every closed 15m bar
# ---------------------------------------------------------------------------
def generate_signals_for_month(
    bars: Sequence[CandleCreate],
    bar_close: Sequence[datetime],
    c1h: Sequence[CandleCreate],
    c1h_close: Sequence[datetime],
    c4h: Sequence[CandleCreate],
    c4h_close: Sequence[datetime],
    month: str,
    pro: SMCProStrategy,
    symbol: str,
) -> Tuple[List[Signal], int, int]:
    """Run the Pine-mirror engine at every closed 15m bar in ``month``.

    Only ``indicators.current_price`` is consumed by the engine; ``structure``
    and ``mtf`` are unused by the faithful Pine port, so lightweight stand-ins
    avoid recomputing pillars that cannot affect the signal.
    """
    out: List[Signal] = []
    evaluated = 0
    errors = 0
    for i in range(WARMUP_BARS, len(bars)):
        if f"{bars[i].timestamp.year:04d}-{bars[i].timestamp.month:02d}" != month:
            continue
        decision_time = bar_close[i]
        n15 = bisect_right(bar_close, decision_time)
        n1h = bisect_right(c1h_close, decision_time)
        n4h = bisect_right(c4h_close, decision_time)
        c15 = list(bars[max(0, n15 - 200):n15])
        ht_1h = list(c1h[max(0, n1h - 200):n1h])
        ht_4h = list(c4h[max(0, n4h - 100):n4h])
        if len(c15) < 50:
            continue
        evaluated += 1
        try:
            result = pro.analyze(
                symbol=symbol,
                timeframe=ANALYSIS_TIMEFRAME,
                candles=c15,
                indicators=SimpleNamespace(current_price=float(bars[i].close)),
                structure=None,  # unused by the Pine-mirror engine
                mtf=None,        # unused by the Pine-mirror engine
                candles_dict={"15m": c15, "1h": ht_1h, "4h": ht_4h},
                as_of=decision_time,
            )
        except Exception:
            errors += 1
            continue
        if result.direction not in (SignalDirection.BUY, SignalDirection.SELL):
            continue
        if float(result.score) < 100.0:  # engine emits 100 only on a Pine setup
            continue
        out.append(
            Signal(
                index=i,
                decision_time=decision_time,
                direction=result.direction.value,
                score=float(result.score),
                close=float(bars[i].close),
                opportunity_key=_opportunity_key(
                    symbol, "1h", result.direction.value, ht_1h or c15
                ),
            )
        )
    return out, evaluated, errors


def load_or_compute_signals(
    bars: Sequence[CandleCreate],
    ckpt_dir: Path,
    no_resume: bool,
) -> Tuple[List[Signal], int, int, int, bool]:
    ckpt_dir.mkdir(parents=True, exist_ok=True)
    provenance = {
        "symbol": SYMBOL,
        "analysis_timeframe": ANALYSIS_TIMEFRAME,
        "strategy": "SMC_PRO_v2.5",
        "strategy_hash": _strategy_hash(),
        "warmup_bars": WARMUP_BARS,
        "first_bar": bars[0].timestamp.isoformat() if bars else "",
        "last_bar": bars[-1].timestamp.isoformat() if bars else "",
        "n_bars": len(bars),
    }
    c1h, c4h = (
        resample_ohlc(list(bars), "1h", calendar_aware=True),
        resample_ohlc(list(bars), "4h", calendar_aware=True),
    )
    c1h_close = [c.timestamp + TF_1H for c in c1h]
    c4h_close = [c.timestamp + TF_4H for c in c4h]
    bar_close = [b.timestamp + TF_15M for b in bars]

    months = sorted({f"{b.timestamp.year:04d}-{b.timestamp.month:02d}" for b in bars})
    pro = SMCProStrategy()
    all_signals: List[Signal] = []
    evaluated_total = 0
    errors_total = 0
    resumed = False

    for month in months:
        path = ckpt_dir / f"{month}.json"
        if path.exists() and not no_resume:
            payload = json.loads(path.read_text(encoding="utf-8"))
            if payload.get("provenance") == provenance:
                sigs = [
                    Signal(
                        index=int(d["index"]),
                        decision_time=datetime.fromisoformat(d["decision_time"]),
                        direction=str(d["direction"]),
                        score=float(d["score"]),
                        close=float(d["close"]),
                        opportunity_key=str(d["opportunity_key"]),
                    )
                    for d in payload.get("signals", [])
                ]
                all_signals.extend(sigs)
                evaluated_total += int(payload.get("evaluated", 0))
                errors_total += int(payload.get("errors", 0))
                resumed = True
                print(f"[signal] {month}: {len(sigs):>4} signal bar(s) (cached)", flush=True)
                continue
        sigs, evaluated, errors = generate_signals_for_month(
            bars, bar_close, c1h, c1h_close, c4h, c4h_close, month, pro, SYMBOL
        )
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(
            json.dumps({
                "month": month,
                "schema_version": "v1",
                "provenance": provenance,
                "evaluated": evaluated,
                "errors": errors,
                "signals": [{
                    "index": s.index,
                    "decision_time": s.decision_time.isoformat(),
                    "direction": s.direction,
                    "score": s.score,
                    "close": s.close,
                    "opportunity_key": s.opportunity_key,
                } for s in sigs],
            }),
            encoding="utf-8",
        )
        tmp.replace(path)
        all_signals.extend(sigs)
        evaluated_total += evaluated
        errors_total += errors
        print(
            f"[signal] {month}: {evaluated:>5} bars evaluated, {len(sigs):>4} signal bar(s), "
            f"{errors} error(s) (computed)",
            flush=True,
        )

    all_signals.sort(key=lambda s: s.index)
    return all_signals, evaluated_total, errors_total, len(months), resumed


# ---------------------------------------------------------------------------
# Signal generation — SMCProTradeableStrategy (zone stop + gate verdicts)
# ---------------------------------------------------------------------------
def generate_tradeable_signals_for_month(
    bars: Sequence[CandleCreate],
    bar_close: Sequence[datetime],
    c1h: Sequence[CandleCreate],
    c1h_close: Sequence[datetime],
    c4h: Sequence[CandleCreate],
    c4h_close: Sequence[datetime],
    month: str,
    engine: SMCProTradeableStrategy,
    symbol: str,
) -> Tuple[List[TradeableSignal], int, int]:
    """Run the tradeable engine at every closed 15m bar in ``month``.

    The engine is constructed with ALL gates DISABLED so every Pine setup bar is
    returned; the gate verdicts are still computed and carried on the signal.
    Scenario B keeps every bar, Scenario C keeps only bars with no failed gate.
    That way gates B and C share ONE engine pass over 161k bars.
    """
    out: List[TradeableSignal] = []
    evaluated = 0
    errors = 0
    for i in range(WARMUP_BARS, len(bars)):
        if f"{bars[i].timestamp.year:04d}-{bars[i].timestamp.month:02d}" != month:
            continue
        decision_time = bar_close[i]
        n15 = bisect_right(bar_close, decision_time)
        n1h = bisect_right(c1h_close, decision_time)
        n4h = bisect_right(c4h_close, decision_time)
        c15 = list(bars[max(0, n15 - 200):n15])
        ht_1h = list(c1h[max(0, n1h - 200):n1h])
        ht_4h = list(c4h[max(0, n4h - 100):n4h])
        if len(c15) < 50:
            continue
        evaluated += 1
        try:
            result = engine.analyze(
                symbol=symbol,
                timeframe=ANALYSIS_TIMEFRAME,
                candles=c15,
                indicators=SimpleNamespace(current_price=float(bars[i].close)),
                structure=None,
                mtf=None,
                candles_dict={"15m": c15, "1h": ht_1h, "4h": ht_4h},
                as_of=decision_time,
            )
        except Exception:
            errors += 1
            continue

        meta = result.metadata or {}
        setup_meta = meta.get("setup")
        risk_meta = meta.get("risk")
        # A Pine setup bar is identified by the setup geometry, NOT by direction:
        # a gate-rejected bar returns WAIT but still carries both blocks.
        if not setup_meta or not risk_meta:
            continue
        side = "BUY" if setup_meta["side"] == "LONG" else "SELL"
        # `gate_failures` lists only BLOCKING gates (empty when gates are off), so
        # the raw verdicts must come from `gate_checks`, which is always populated.
        checks = meta.get("gate_checks") or {}
        failed_keys = tuple(sorted(key for key, info in checks.items() if info.get("failed")))
        out.append(
            TradeableSignal(
                index=i,
                decision_time=decision_time,
                direction=side,
                score=100.0,
                close=float(bars[i].close),
                opportunity_key=_opportunity_key(symbol, "1h", side, ht_1h or c15),
                raw_stop=float(risk_meta["raw_zone_stop"]),
                failed_gates=failed_keys,
                zone_kind=str(setup_meta.get("zone_kind") or ""),
                sl_distance_at_signal=float(risk_meta.get("sl_distance") or 0.0),
            )
        )
    return out, evaluated, errors


def load_or_compute_tradeable_signals(
    bars: Sequence[CandleCreate],
    ckpt_dir: Path,
    no_resume: bool,
) -> Tuple[List[TradeableSignal], int, int, int, bool]:
    ckpt_dir.mkdir(parents=True, exist_ok=True)
    provenance = {
        "symbol": SYMBOL,
        "analysis_timeframe": ANALYSIS_TIMEFRAME,
        "strategy": "SMC_PRO_TRADEABLE_v2.5",
        "strategy_hash": _tradeable_hash(),
        "gate_mode": "disabled (verdicts recorded)",
        "warmup_bars": WARMUP_BARS,
        "first_bar": bars[0].timestamp.isoformat() if bars else "",
        "last_bar": bars[-1].timestamp.isoformat() if bars else "",
        "n_bars": len(bars),
    }
    c1h, c4h = (
        resample_ohlc(list(bars), "1h", calendar_aware=True),
        resample_ohlc(list(bars), "4h", calendar_aware=True),
    )
    c1h_close = [c.timestamp + TF_1H for c in c1h]
    c4h_close = [c.timestamp + TF_4H for c in c4h]
    bar_close = [b.timestamp + TF_15M for b in bars]

    months = sorted({f"{b.timestamp.year:04d}-{b.timestamp.month:02d}" for b in bars})
    engine = SMCProTradeableStrategy(
        enable_displacement_gate=False,
        enable_fresh_zone_gate=False,
        enable_htf_gate=False,
    )
    all_signals: List[TradeableSignal] = []
    evaluated_total = 0
    errors_total = 0
    resumed = False

    for month in months:
        path = ckpt_dir / f"{month}.json"
        if path.exists() and not no_resume:
            payload = json.loads(path.read_text(encoding="utf-8"))
            if payload.get("provenance") == provenance:
                sigs = [TradeableSignal.from_dict(d) for d in payload.get("signals", [])]
                all_signals.extend(sigs)
                evaluated_total += int(payload.get("evaluated", 0))
                errors_total += int(payload.get("errors", 0))
                resumed = True
                print(f"[signal] {month}: {len(sigs):>4} setup bar(s) (cached)", flush=True)
                continue
        sigs, evaluated, errors = generate_tradeable_signals_for_month(
            bars, bar_close, c1h, c1h_close, c4h, c4h_close, month, engine, SYMBOL
        )
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(
            json.dumps({
                "month": month,
                "schema_version": "v1",
                "provenance": provenance,
                "evaluated": evaluated,
                "errors": errors,
                "signals": [s.to_dict() for s in sigs],
            }),
            encoding="utf-8",
        )
        tmp.replace(path)
        all_signals.extend(sigs)
        evaluated_total += evaluated
        errors_total += errors
        print(
            f"[signal] {month}: {evaluated:>5} bars evaluated, {len(sigs):>4} setup bar(s), "
            f"{errors} error(s) (computed)",
            flush=True,
        )

    all_signals.sort(key=lambda s: s.index)
    return all_signals, evaluated_total, errors_total, len(months), resumed


def _tradeable_hash() -> str:
    h = hashlib.sha256()
    h.update((RESEARCH_DIR / "smc_pro_tradeable.py").read_bytes())
    return h.hexdigest()[:16]


# ---------------------------------------------------------------------------
# Execution simulation — strategy-provided zone stop, same rules as baseline
# ---------------------------------------------------------------------------
def simulate_tradeable(
    signals: Sequence[TradeableSignal],
    bars: Sequence[CandleCreate],
    half_spread: float,
    usd_per_price_point: float,
) -> SimResult:
    """One slot; ZONE stop from the engine; 3R TP; same dedup/slot/exit rules.

    Only difference vs ``simulate_dynamic_buffered``: the stop comes from the
    strategy (swept extreme / zone boundary, whichever is further from entry)
    instead of ``RiskEngine.resolve_levels``. Like live execution, the buffer is
    re-checked against the ACTUAL fill (close +/- half-spread).
    """
    seen: set[str] = set()
    distinct: List[TradeableSignal] = []
    dedup_skips = 0
    for sig in signals:
        if sig.opportunity_key in seen:
            dedup_skips += 1
            continue
        seen.add(sig.opportunity_key)
        distinct.append(sig)

    trades: List[Trade] = []
    slot_skips = 0
    open_at_end = 0
    slot_busy_until = -1
    n = len(bars)

    for sig in distinct:
        if sig.index <= slot_busy_until:
            slot_skips += 1
            continue

        is_buy = sig.direction == "BUY"
        side = SignalDirection.BUY if is_buy else SignalDirection.SELL
        entry = round(sig.close + half_spread, 5) if is_buy else round(sig.close - half_spread, 5)
        sl, sl_distance, widened, _ = SMCProTradeableStrategy.buffered_zone_stop(
            side, entry, sig.raw_stop, symbol=SYMBOL
        )
        tp_distance = round(sl_distance * float(settings.MIN_RR_TP1), 5)
        tp = round(entry + tp_distance if is_buy else entry - tp_distance, 5)

        exit_idx: Optional[int] = None
        exit_reason = ""
        for k in range(sig.index + 1, n):
            bar = bars[k]
            hit_sl = bar.low <= sl if is_buy else bar.high >= sl
            hit_tp = bar.high >= tp if is_buy else bar.low <= tp
            if hit_sl:                      # SL priority on same-bar ambiguity
                exit_idx, exit_reason = k, "SL"
                break
            if hit_tp:
                exit_idx, exit_reason = k, "TP"
                break

        if exit_idx is None:
            open_at_end += 1
            slot_busy_until = n - 1
            continue

        exit_price = tp if exit_reason == "TP" else sl
        price_points = (exit_price - entry) if is_buy else (entry - exit_price)
        pnl = price_points * usd_per_price_point
        trades.append(
            DynamicTrade(
                signal_index=sig.index,
                decision_time=sig.decision_time,
                exit_time=bars[exit_idx].timestamp + TF_15M,
                year=sig.decision_time.year,
                direction=sig.direction,
                score=sig.score,
                entry=entry,
                sl=sl,
                tp=tp,
                exit_reason=exit_reason,
                pnl=pnl,
                opportunity_key=sig.opportunity_key,
                structural_sl=sig.raw_stop,
                sl_distance=sl_distance,
                tp_distance=tp_distance,
                widened=widened,
                source=f"ZONE_{sig.zone_kind or 'OB'}",
            )
        )
        slot_busy_until = exit_idx

    return SimResult(
        trades=trades,
        qualifying_bars=len(signals),
        dedup_skips=dedup_skips,
        slot_skips=slot_skips,
        open_at_end=open_at_end,
    )


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------
SCENARIOS = (
    ("A", "SMC Pro A (Pine mirror, structural SL)", "A"),
    ("B", "SMC Pro B (zone SL, gates off)", "B"),
    ("C", "SMC Pro C (zone SL + gates A/B/C)", "C"),
)


def _metric_row(label: str, m: Dict[str, Any]) -> str:
    return (
        f"  {label:<40} | {m['n']:>6,} | {_fmt_num(m['win_rate']):>7}% | "
        f"{_fmt_num(m['net']):>11} | {_fmt_num(m['pf']):>13} | "
        f"{_fmt_num(m['max_dd']):>10} ({_fmt_num(m['max_dd_pct'])}%) | "
        f"{_fmt_num(m['expectancy']):>10}"
    )


def _gate_attribution(signals: Sequence[TradeableSignal]) -> str:
    total = len(signals)
    lines = [
        "GATE ATTRIBUTION (setup bars surviving each gate, single engine pass)",
        f"  Total Pine setup bars before gates : {total:,}",
    ]
    keys = ("A_displacement", "B_fresh_zone", "C_htf_alignment")
    for key in keys:
        failing = sum(1 for s in signals if key in s.failed_gates)
        surv = total - failing
        pct = (100.0 * surv / total) if total else 0.0
        lines.append(
            f"  {GATE_LABELS[key]:<32} : rejects {failing:>6,} -> survives {surv:>6,} "
            f"({pct:5.1f}%)"
        )
    all_fail = sum(1 for s in signals if s.failed_gates)
    lines.append(
        f"  Any gate (Scenario C population)      : rejects {all_fail:>6,} -> "
        f"survives {total - all_fail:>6,} "
        f"({(100.0 * (total - all_fail) / total) if total else 0.0:5.1f}%)"
    )
    return "\n".join(lines)


def build_report(
    bars: Sequence[CandleCreate],
    sim_a: SimResult,
    sim_b: SimResult,
    sim_c: SimResult,
    tradeable_signals: Sequence[TradeableSignal],
    evaluated_a: int,
    evaluated_t: int,
    errors_a: int,
    errors_t: int,
    months: int,
    half_spread: float,
    usd_per_point: float,
    stress_cost: float,
) -> str:
    ma = compute_metrics(sim_a.trades, 0.0, 1000.0)
    mb = compute_metrics(sim_b.trades, 0.0, 1000.0)
    mc = compute_metrics(sim_c.trades, 0.0, 1000.0)
    be = 100.0 / (1.0 + float(settings.MIN_RR_TP1))
    sims = {"A": sim_a, "B": sim_b, "C": sim_c}
    mets = {"A": ma, "B": mb, "C": mc}

    L: List[str] = []
    add = L.append
    add("=" * 118)
    add("PHASE 2 BACKTEST - SMC PRO v2.5: FAITHFUL MIRROR vs TRADEABLE VARIANT")
    add("=" * 118)
    add("SIGNAL : Pine setup bar only (score == 100). Pivots 5/5, ATR14, 0.15xATR")
    add("         EQH/EQL, 0.10xATR sweeps, 20-bar sequence timeout, 120-bar zone")
    add("         life, one-shot taps, pivot-midpoint discount filter.")
    add("ENTRY  : 15m close +/- half-spread; 0.01 lot; $%.2f per 1.00 price point." % usd_per_point)
    add("EXIT   : subsequent bars' High/Low; both in one bar -> SL wins; 3.0R TP.")
    add("SLOTS  : one open trade at a time; opportunity-key dedup (XAU/USD_1h_<DIR>_<ts>).")
    add("")
    add("SCENARIOS")
    add("  A = Pine mirror, structural SL via RiskEngine.resolve_levels + 20pt floor/25pt cap.")
    add("  B = SMCProTradeableStrategy with gates A/B/C DISABLED -> isolates the ZONE STOP.")
    add("      Zone SL = swept-extreme or tapped-zone boundary, whichever is FURTHER from")
    add(f"      entry, then apply_min_sl_buffer ({MIN_SL_POINTS:.0f}pt floor, no 25pt cap). TP = 3R.")
    add("  C = SMCProTradeableStrategy with gates A/B/C ENABLED (additions, not Pine rules):")
    add("      Gate A: CHoCH/BOS break bar body > 1.0 x ATR(14)  (displacement).")
    add("      Gate B: tapped zone created AFTER the sweep (zone.index > sweep.index).")
    add("      Gate C: 1H EMA50 not strongly against the trade (> 1 x ATR(14) away).")
    add("")
    add("DATA / HONESTY GUARD")
    add(f"  Bars used           : {len(bars):,} 15m bars")
    add(f"  Actual range        : {bars[0].timestamp.isoformat()} -> {bars[-1].timestamp.isoformat()}")
    add(f"  Bars evaluated      : mirror {evaluated_a:,} ({errors_a} err) / "
        f"tradeable {evaluated_t:,} ({errors_t} err); warm-up {WARMUP_BARS}; {months} months")
    add(f"  Pine setup bars     : A {sim_a.qualifying_bars:,} / B {sim_b.qualifying_bars:,} / "
        f"C {sim_c.qualifying_bars:,}")
    add(f"  Dedup skipped       : A {sim_a.dedup_skips:,} / B {sim_b.dedup_skips:,} / "
        f"C {sim_c.dedup_skips:,}")
    add(f"  Single-slot skipped : A {sim_a.slot_skips:,} / B {sim_b.slot_skips:,} / "
        f"C {sim_c.slot_skips:,}")
    add(f"  Open at end         : A {sim_a.open_at_end} / B {sim_b.open_at_end} / "
        f"C {sim_c.open_at_end}")
    add("")
    add(_gate_attribution(tradeable_signals))
    add("")
    add(f"COMPARISON TABLE (no extra cost; half-spread embedded in entry)")
    add("  Model                                    | Trades | Win Rate |  Net PnL $ | "
        "Profit Factor | Max Drawdown $ (%) | Expectancy $")
    add("  " + "-" * 128)
    add(
        f"  {'Live SMC Dynamic Buffered (reference)':<40} | {BASELINE_TRADES:>6,} | "
        f"{BASELINE_WR:>7.2f}% | {BASELINE_NET:>11,.2f} | {BASELINE_PF:>13.2f} | "
        f"{'n/a':>10} ({'n/a':>6}) | {'n/a':>10}"
    )
    for key, label, _ in SCENARIOS:
        add(_metric_row(label, mets[key]))
    add("  " + "-" * 128)
    add(f"  Delta C - A (net PnL)                    | {mc['n'] - ma['n']:>+6,} | "
        f"{(mc['win_rate'] or 0) - (ma['win_rate'] or 0):>+7.2f}% | "
        f"{mc['net'] - ma['net']:>+11,.2f} | {(mc['pf'] or 0) - (ma['pf'] or 0):>+13.2f} | "
        f"{mc['max_dd'] - ma['max_dd']:>+10,.2f}")
    add("")
    add(f"STRESS - additional ${stress_cost:.2f} round-trip per trade (all scenarios)")
    add("  Scenario                          | Trades | Win Rate |  Net PnL $ | Profit Factor | Expectancy $")
    add("  " + "-" * 104)
    for key, label, _ in SCENARIOS:
        m = compute_metrics(sims[key].trades, stress_cost, 1000.0)
        add(f"  {label:<33} | {m['n']:>6,} | {_fmt_num(m['win_rate']):>7}% | "
            f"{_fmt_num(m['net']):>11} | {_fmt_num(m['pf']):>13} | {_fmt_num(m['expectancy']):>10}")
    add("")
    add("YEAR-BY-YEAR (grouped by decision year)")
    add("  Year | A Trd | A Win% | A Net $   | B Trd | B Win% | B Net $   | C Trd | C Win% | C Net $")
    add("  " + "-" * 104)
    by = {k: defaultdict(list) for k in sims}
    for key, sim in sims.items():
        for t in sim.trades:
            by[key][t.year].append(t)
    for year in YEARS:
        parts = [f"  {year:>4} "]
        for key in ("A", "B", "C"):
            m = compute_metrics(by[key].get(year, []), 0.0, 1000.0)
            parts.append(
                f"| {m['n']:>5,} | {_fmt_num(m['win_rate']):>6}% | {_fmt_num(m['net']):>9} "
            )
        add("".join(parts))
    add("")
    add("OCTOBER / NOVEMBER 2026 (specific months)")
    add("  Month   | Scenario                          | Trades | Win Rate | Net PnL $ | PF     | Expectancy")
    add("  " + "-" * 104)
    for month_label, month_num in (("2026-10", 10), ("2026-11", 11)):
        for key, label, _ in SCENARIOS:
            ts = [t for t in sims[key].trades
                  if t.year == 2026 and t.decision_time.month == month_num]
            m = compute_metrics(ts, 0.0, 1000.0)
            add(
                f"  {month_label:<8} | {label:<33} | {m['n']:>6,} | "
                f"{_fmt_num(m['win_rate']):>7}% | {_fmt_num(m['net']):>9} | "
                f"{_fmt_num(m['pf']):>6} | {_fmt_num(m['expectancy']):>10}"
            )
    add("")
    add("VERDICT - user success target: Scenario C win rate > 25% AND profit factor > 1.1")
    add(f"  Break-even win rate at {float(settings.MIN_RR_TP1):.1f}:1 = {be:.2f}%")
    for key, label, _ in SCENARIOS:
        m = mets[key]
        wr = m["win_rate"] or 0.0
        pf = m["pf"]
        pf_ok = pf is not None and not (isinstance(pf, float) and pf == float("inf")) and pf > 1.1
        passed = wr > 25.0 and pf_ok
        add(f"  {label:<40} WR {_fmt_num(m['win_rate']):>6}% | PF {_fmt_num(pf):>6} "
            f"-> {'PASS' if passed else 'FAIL'}")
    add("=" * 118)
    return "\n".join(L)


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--cache-db", default=str(DEFAULT_CACHE_DB))
    p.add_argument("--ckpt-dir", default=str(DEFAULT_CKPT_DIR),
                   help="Scenario A (mirror) signal checkpoints")
    p.add_argument("--tradeable-ckpt-dir", default=str(CKPT_TRADEABLE),
                   help="Scenario B/C (tradeable engine) checkbox checkpoints")
    p.add_argument("--out-file", default=str(DEFAULT_REPORT))
    p.add_argument("--no-resume", action="store_true")
    p.add_argument("--stress-cost", type=float, default=0.40)
    return p.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv)
    print("[*] SMC PRO PHASE 2 BACKTEST (A/B/C matrix) - starting", flush=True)
    conn = sqlite3.connect(str(Path(args.cache_db)))
    bars = filter_open_market_candles(_load_cached_bars(conn))
    conn.close()
    if not bars:
        print("FATAL: no cached bars; cannot backtest.", file=sys.stderr)
        return 2
    print(
        f"[*] Bars loaded: {len(bars):,} "
        f"({bars[0].timestamp.isoformat()} -> {bars[-1].timestamp.isoformat()})",
        flush=True,
    )

    usd_per_point = FIXED_LOT_SIZE * float(get_broker_spec(settings.BROKER_SPEC).contract_size)
    half_spread = 0.5 * RiskEngine.get_pip_size(SYMBOL)
    print(
        f"[*] half_spread={half_spread:.2f}; ${usd_per_point:.2f} per 1.00 price point",
        flush=True,
    )

    # ---- Scenario A: faithful Pine mirror (unchanged path) -----------------
    signals, evaluated_a, errors_a, months, resumed = load_or_compute_signals(
        bars, Path(args.ckpt_dir), args.no_resume
    )
    print(
        f"[*] Mirror signals: {len(signals):,} (evaluated {evaluated_a:,}, errors {errors_a}, "
        f"months {months}, {'resumed' if resumed else 'computed fresh'})",
        flush=True,
    )

    # ---- Scenario B/C: tradeable engine, gates disabled, verdicts recorded --
    tradeable, evaluated_t, errors_t, months_t, resumed_t = load_or_compute_tradeable_signals(
        bars, Path(args.tradeable_ckpt_dir), args.no_resume
    )
    print(
        f"[*] Tradeable setup bars: {len(tradeable):,} (evaluated {evaluated_t:,}, "
        f"errors {errors_t}, months {months_t}, "
        f"{'resumed' if resumed_t else 'computed fresh'})",
        flush=True,
    )

    sig_b = tradeable
    sig_c = [s for s in tradeable if not s.failed_gates]
    print(f"[*] Scenario C population after gates: {len(sig_c):,} / {len(tradeable):,}", flush=True)

    print("[*] Simulating Scenario A (Pine mirror, structural SL) ...", flush=True)
    sim_a = simulate_dynamic_buffered(signals, bars, half_spread, usd_per_point)
    print(f"[*]   {len(sim_a.trades):,} trade(s)", flush=True)
    print("[*] Simulating Scenario B (zone SL, gates off) ...", flush=True)
    sim_b = simulate_tradeable(sig_b, bars, half_spread, usd_per_point)
    print(f"[*]   {len(sim_b.trades):,} trade(s)", flush=True)
    print("[*] Simulating Scenario C (zone SL + gates A/B/C) ...", flush=True)
    sim_c = simulate_tradeable(sig_c, bars, half_spread, usd_per_point)
    print(f"[*]   {len(sim_c.trades):,} trade(s)", flush=True)

    # Regression guard: on the full cache, Scenario A must never drift from the
    # previous run (448 trades / 23.88% WR / -$460.02 / PF 0.93).
    if len(bars) > 150_000 and len(sim_a.trades) != 448:
        print(
            f"[!] REGRESSION WARNING: Scenario A produced {len(sim_a.trades)} trades, "
            "previous run produced 448.",
            flush=True,
        )

    report = build_report(
        bars, sim_a, sim_b, sim_c, tradeable,
        evaluated_a, evaluated_t, errors_a, errors_t, months,
        half_spread, usd_per_point, args.stress_cost,
    )
    print(report, flush=True)
    out = Path(args.out_file)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(report + "\n", encoding="utf-8")
    print(f"[*] Report also written to {out}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
