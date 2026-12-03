"""Track 1 Statistical Validation for the existing SMC Strategy (Full 6.8y history).

Runs the full statistical validation suite on SMCStrategy over the cached 15m
XAU/USD history (2020-01-24 -> 2026-11-27, 161,095 open-market bars) using the
10,351 qualifying SMCStrategy signal bars:
  1. Primary Model: SMC Baseline v2 (optionB-v1 + Frozen Portfolio Rules:
     MAX_CONCURRENT=3, ONE_ENTRY_PER_SWEEP, MIN_ENTRY_SEPARATION,
     DAILY_LOSS_STOP=-3.0R, TP1=2.0R / TP2=3.0R 50%/50% with BE move,
     500-bar expiry, $0.40 round-trip spread).
  2. Unconstrained SMC Baseline v2 (one trade per opportunity_key, no slot cap).
  3. Live Dynamic-Buffered SMC (RiskEngine.resolve_levels: 20pt min SL floor,
     25pt cap, 3.0R single TP, single-slot, $100/pt fixed 0.01 lot).

Outputs:
  - reports/smc_track1_validation.json
  - reports/smc_track1_validation_report.md

Usage:
    cd server
    .\\.venv\\Scripts\\python.exe scripts/smc_track1_validation.py
"""

from __future__ import annotations

import argparse
from bisect import bisect_right
from collections import defaultdict
from datetime import datetime, timedelta, timezone
import json
import logging
import math
from pathlib import Path
import random
import sqlite3
import statistics
import sys
from typing import Any, Dict, List, Optional, Sequence, Tuple

REPO_ROOT = Path(__file__).resolve().parents[3]
SERVER_ROOT = REPO_ROOT / "server"
SCRIPTS_ROOT = SERVER_ROOT / "scripts"
for _p in (str(SERVER_ROOT), str(SCRIPTS_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from app.core.config import settings  # noqa: E402
from app.schemas.candle import CandleCreate  # noqa: E402
from app.schemas.signal import SignalDirection  # noqa: E402
from app.services.indicators.atr_calculator import ATRCalculator  # noqa: E402
from app.services.market_data.calendar import filter_open_market_candles  # noqa: E402
from app.services.signals.confluence_engine import ConfluenceEngine  # noqa: E402
from app.services.signals.risk_engine import RiskEngine  # noqa: E402
from replay_harness import (  # noqa: E402
    SignalRecord,
    assign_session_ids,
    build_timeframe_series,
    simulate_outcome,
)
from replay_metrics import (  # noqa: E402
    RESAMPLES,
    SEED,
    compute_core_metrics,
    day_cluster_bootstrap_ci,
)

logging.getLogger("forex_signal_bot").setLevel(logging.CRITICAL)

SYMBOL = "XAU/USD"
TF_15M = timedelta(minutes=15)
DEFAULT_CACHE_DB = SERVER_ROOT / "data" / "xauusd_15m_fixed_gap_cache.sqlite3"
DEFAULT_CKPT_DIR = SERVER_ROOT / "data" / "fixed_gap_signal_checkpoints"
DEFAULT_JSON_OUT = REPO_ROOT / "reports" / "smc_track1_validation.json"
DEFAULT_MD_OUT = REPO_ROOT / "reports" / "smc_track1_validation_report.md"

# Frozen portfolio constants (docs/SMC_FREEZE_V2.md)
MAX_CONCURRENT = 3
DAILY_LOSS_STOP = -3.0
SEPARATION_ATR_MULT = 1.0
SEPARATION_MIN_HOURS = 1.0
DEFAULT_SPREAD = 0.40
COST_SENSITIVITY_SPREADS = (0.0, 0.40, 0.60, 0.80, 1.00)
INITIAL_EQUITY_USD = 10_000.0
RISK_USD_PER_R = 100.0


def load_open_market_15m(db_path: Path) -> List[CandleCreate]:
    """Load validated open-market 15m XAU/USD candles from SQLite cache."""
    conn = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
    try:
        rows = conn.execute(
            "SELECT ts, open, high, low, close, volume FROM candles ORDER BY ts"
        ).fetchall()
    finally:
        conn.close()

    raw: List[CandleCreate] = []
    for ts, o, h, l, c, v in rows:
        if not (h >= max(o, c) and l <= min(o, c) and h >= l and min(o, h, l, c) > 0):
            continue
        raw.append(
            CandleCreate(
                symbol=SYMBOL,
                timeframe="15m",
                timestamp=datetime.fromtimestamp(ts, tz=timezone.utc),
                open=float(o),
                high=float(h),
                low=float(l),
                close=float(c),
                volume=float(v),
                source="twelvedata",
            )
        )
    return filter_open_market_candles(raw)


def load_signal_checkpoints(ckpt_dir: Path) -> List[Dict[str, Any]]:
    """Load all cached SMCStrategy qualifying signal bars across months."""
    files = sorted(ckpt_dir.glob("*.json"))
    if not files:
        raise SystemExit(f"No signal checkpoints found in {ckpt_dir}")
    all_sigs: List[Dict[str, Any]] = []
    for fpath in files:
        payload = json.loads(fpath.read_text(encoding="utf-8"))
        all_sigs.extend(payload.get("signals", []))
    all_sigs.sort(key=lambda s: (s["decision_time"], int(s["index"])))
    return all_sigs


def compute_t_stat(rs: Sequence[float]) -> float:
    """Compute one-sample t-statistic against mean R = 0."""
    if len(rs) < 2:
        return 0.0
    sd = statistics.stdev(rs)
    if sd <= 0:
        return 0.0
    return (sum(rs) / len(rs)) / (sd / math.sqrt(len(rs)))


def day_cluster_bootstrap_pf_ci(
    values: Sequence[float],
    clusters: Sequence[Any],
    resamples: int = RESAMPLES,
    seed: int = SEED,
) -> Tuple[float, float]:
    """Deterministic UTC-day cluster bootstrap 95% CI for Profit Factor (R)."""
    if not values or len(values) != len(clusters):
        return (float("nan"), float("nan"))
    rng = random.Random(seed)
    by_cluster: Dict[Any, List[float]] = {}
    for value, cluster in zip(values, clusters):
        by_cluster.setdefault(cluster, []).append(float(value))
    keys = list(by_cluster)
    pfs: List[float] = []
    for _ in range(resamples):
        picked = [keys[rng.randrange(len(keys))] for _ in range(len(keys))]
        sample = [v for key in picked for v in by_cluster[key]]
        gw = sum(v for v in sample if v > 0)
        gl = abs(sum(v for v in sample if v <= 0))
        pfs.append((gw / gl) if gl > 0 else 999.0)
    ordered = sorted(pfs)
    lo = ordered[int(0.025 * resamples)]
    hi = ordered[int(0.975 * resamples) - 1]
    return (lo, hi)


def compute_equity_max_dd_pct(
    rs: Sequence[float],
    order: Sequence[Any],
    initial_equity: float = INITIAL_EQUITY_USD,
    risk_usd_per_r: float = RISK_USD_PER_R,
) -> float:
    """Compute percentage max drawdown on fixed-1R dollar equity curve."""
    if not rs:
        return 0.0
    paired = sorted(zip(order, rs), key=lambda kv: kv[0])
    equity = initial_equity
    peak = initial_equity
    max_dd_pct = 0.0
    for _, r in paired:
        equity += float(r) * risk_usd_per_r
        if equity > peak:
            peak = equity
        if peak > 0:
            dd_pct = 100.0 * (peak - equity) / peak
            if dd_pct > max_dd_pct:
                max_dd_pct = dd_pct
    return max_dd_pct


def summarize_trades(trades: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """Compute canonical Track 1 metrics from standardized trade dicts."""
    n = len(trades)
    if n == 0:
        return {
            "n": 0,
            "win_rate": 0.0,
            "pf_r": 0.0,
            "exp_r": 0.0,
            "median_r": 0.0,
            "total_r": 0.0,
            "max_dd_r": 0.0,
            "max_dd_pct": 0.0,
            "t_stat": 0.0,
        }
    rs = [float(t["r"]) for t in trades]
    order = [t["exit_dt"] for t in trades]
    core = compute_core_metrics(rs, order=order)
    max_dd_pct = compute_equity_max_dd_pct(rs, order)
    pf = core["profit_factor"]
    return {
        "n": int(core["n"]),
        "win_rate": round(float(core["win_rate"] or 0.0), 2),
        "pf_r": round(float(pf if pf is not None and not math.isinf(pf) else 999.0), 3),
        "exp_r": round(float(core["avg_r"] or 0.0), 4),
        "median_r": round(float(core["median_r"] or 0.0), 4),
        "total_r": round(float(core["total_r"] or 0.0), 2),
        "max_dd_r": round(float(core["max_drawdown_r"] or 0.0), 2),
        "max_dd_pct": round(max_dd_pct, 2),
        "t_stat": round(compute_t_stat(rs), 3),
    }


def apply_portfolio_rules(
    distinct_trades: Sequence[Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], Dict[str, int]]:
    """Apply frozen SMC v2 portfolio rules to distinct trades."""
    entered: List[Dict[str, Any]] = []
    open_positions: List[Dict[str, Any]] = []
    skips = {"DAILY_LOSS_STOP": 0, "CONCURRENCY_CAP": 0, "SEPARATION_RULE": 0}

    for t in distinct_trades:
        dt = t["decision_dt"]
        day_str = t["day"]
        direction = t["direction"]
        entry_px = t["entry"]
        atr = t["atr_15m"]

        open_positions = [pos for pos in open_positions if pos["exit_dt"] > dt]

        today_realized_r = sum(
            pos["r"]
            for pos in entered
            if pos["exit_day"] == day_str and pos["exit_dt"] <= dt
        )
        if today_realized_r <= DAILY_LOSS_STOP:
            skips["DAILY_LOSS_STOP"] += 1
            continue

        if len(open_positions) >= MAX_CONCURRENT:
            skips["CONCURRENCY_CAP"] += 1
            continue

        sep_violation = False
        for pos in open_positions:
            if pos["direction"] != direction:
                continue
            if (dt - pos["decision_dt"]) < timedelta(hours=SEPARATION_MIN_HOURS) and abs(
                entry_px - pos["entry"]
            ) < (SEPARATION_ATR_MULT * atr):
                sep_violation = True
                break
        if sep_violation:
            skips["SEPARATION_RULE"] += 1
            continue

        entered.append(t)
        open_positions.append(t)

    return entered, skips


def build_distinct_option_b_trades(
    *,
    bars: Sequence[CandleCreate],
    session_ids: Sequence[int],
    c1h: Sequence[CandleCreate],
    c1h_close: Sequence[datetime],
    c4h: Sequence[CandleCreate],
    c4h_close: Sequence[datetime],
    all_sigs: Sequence[Dict[str, Any]],
    atr_15m_series: Sequence[Optional[float]],
    spread: float = DEFAULT_SPREAD,
    prepared_cache: Optional[Dict[int, Tuple[float, float, Optional[float], Optional[float]]]] = None,
) -> Tuple[List[Dict[str, Any]], int, Dict[int, Tuple[float, float, Optional[float], Optional[float]]]]:
    """Build Option B v1 distinct (ONE_ENTRY_PER_SWEEP) filled trades across all signals."""
    bar_close = [b.timestamp + TF_15M for b in bars]
    engine = ConfluenceEngine()
    risk_engine = RiskEngine()
    cache = prepared_cache if prepared_cache is not None else {}

    seen_keys: set[str] = set()
    distinct: List[Dict[str, Any]] = []
    void_count = 0

    for sig in all_sigs:
        opp_key = str(sig["opportunity_key"])
        if opp_key in seen_keys:
            continue

        i = int(sig["index"])
        dt = bar_close[i]

        if i not in cache:
            n15 = bisect_right(bar_close, dt)
            n1h = bisect_right(c1h_close, dt)
            n4h = bisect_right(c4h_close, dt)
            c15 = list(bars[max(0, n15 - 200) : n15])
            primary = list(c1h[max(0, n1h - 200) : n1h])
            ht_c4h = list(c4h[max(0, n4h - 100) : n4h])
            if len(primary) < 20 or len(c15) < 50:
                continue
            structure, indicators, _ = engine._prepare_market_data(
                symbol=SYMBOL,
                timeframe="1h",
                c_prim=primary,
                c_4h=ht_c4h,
                c_15m=c15,
            )
            atr_1h = float(getattr(getattr(indicators, "atr", None), "atr_value", 0.0) or 0.0)
            cp = float(getattr(indicators, "current_price", 0.0) or 0.0)
            base = getattr(structure, "base_structure", None)
            ks = getattr(base, "key_support", None)
            kr = getattr(base, "key_resistance", None)
            cache[i] = (cp, atr_1h, ks, kr)

        cp, atr_1h, ks, kr = cache[i]
        if cp <= 0:
            continue

        direction = str(sig["direction"])
        sd = SignalDirection.BUY if direction == "BUY" else SignalDirection.SELL
        params = risk_engine.calculate_trade_risk(
            symbol=SYMBOL,
            direction=sd,
            entry_price=cp,
            atr_value=atr_1h if atr_1h > 0 else None,
            key_support_low=ks,
            key_resistance_high=kr,
            min_rr=2.0,
        )
        entry = float(params.entry_price)
        sl = float(params.stop_loss)
        tp1 = float(params.take_profit_1)
        tp2 = float(params.take_profit_2)
        risk = abs(entry - sl)
        if risk <= 0 or tp1 <= 0 or tp2 <= 0:
            continue

        rec = SignalRecord(
            signal_time=dt,
            direction=direction,
            tier=None,
            session=None,
            entry_mode="market",
            crt_entry=entry,
            stop_loss=sl,
            take_profit_1=tp1,
            take_profit_2=tp2,
            risk_price=risk,
            rr_planned=params.risk_reward_tp1,
            score=float(sig["score"]),
            sweep_key=opp_key,
        )
        simulate_outcome(
            rec,
            bars=bars,
            signal_index=i,
            spread=spread,
            expiry_bars=8,
            max_hold_bars=500,
            session_ids=session_ids,
        )
        if rec.void_reason or not rec.filled or rec.exit_time is None or rec.r_multiple is None:
            void_count += 1
            continue

        seen_keys.add(opp_key)
        atr_15m = atr_15m_series[i] if atr_15m_series[i] and atr_15m_series[i] > 0 else 2.0
        distinct.append(
            {
                "index": i,
                "decision_dt": dt,
                "exit_dt": rec.exit_time,
                "day": dt.strftime("%Y-%m-%d"),
                "exit_day": rec.exit_time.strftime("%Y-%m-%d"),
                "year": dt.year,
                "direction": direction,
                "score": float(sig["score"]),
                "entry": entry,
                "r": float(rec.r_multiple),
                "exit_reason": rec.exit_reason,
                "bars_held": rec.bars_held,
                "atr_15m": float(atr_15m),
                "opportunity_key": opp_key,
            }
        )

    return distinct, void_count, cache


def build_dynamic_buffered_trades(
    *,
    bars: Sequence[CandleCreate],
    all_sigs: Sequence[Dict[str, Any]],
    spread: float = 0.0,
) -> List[Dict[str, Any]]:
    """Run Live Dynamic-Buffered SMC model (20pt min SL / 25pt cap / 3.0R / single-slot)."""
    engine = RiskEngine(rr_multiple=float(settings.MIN_RR_TP1))
    pip_size = RiskEngine.get_pip_size(SYMBOL)
    half_spread = 0.5 * pip_size
    seen: set[str] = set()
    distinct: List[Dict[str, Any]] = []
    for sig in all_sigs:
        k = str(sig["opportunity_key"])
        if k not in seen:
            seen.add(k)
            distinct.append(sig)

    trades: List[Dict[str, Any]] = []
    slot_busy_until = -1
    n = len(bars)

    for sig in distinct:
        i = int(sig["index"])
        if i <= slot_busy_until:
            continue
        is_buy = sig["direction"] == "BUY"
        side = SignalDirection.BUY if is_buy else SignalDirection.SELL
        close_px = float(sig["close"])
        entry = round(close_px + half_spread, 5) if is_buy else round(close_px - half_spread, 5)

        c15 = bars[max(0, i - 200) : i + 1]
        levels = engine.resolve_levels(
            symbol=SYMBOL,
            direction=side,
            entry_price=close_px,
            timeframe="15m",
            candles=c15,
        )
        sl, sl_distance, _ = RiskEngine.apply_min_sl_buffer(
            side, entry, levels.stop_loss, symbol=SYMBOL
        )
        tp_distance = round(sl_distance * float(settings.MIN_RR_TP1), 5)
        tp = round(entry + tp_distance if is_buy else entry - tp_distance, 5)

        exit_idx: Optional[int] = None
        exit_reason = ""
        for k in range(i + 1, n):
            b = bars[k]
            hit_sl = b.low <= sl if is_buy else b.high >= sl
            hit_tp = b.high >= tp if is_buy else b.low <= tp
            if hit_sl:
                exit_idx, exit_reason = k, "SL"
                break
            if hit_tp:
                exit_idx, exit_reason = k, "TP"
                break

        if exit_idx is None:
            slot_busy_until = n - 1
            continue

        exit_price = tp if exit_reason == "TP" else sl
        price_pts = (exit_price - entry) if is_buy else (entry - exit_price)
        r_mult = (price_pts - spread) / sl_distance
        dt = bars[i].timestamp + TF_15M
        exit_dt = bars[exit_idx].timestamp + TF_15M
        trades.append(
            {
                "index": i,
                "decision_dt": dt,
                "exit_dt": exit_dt,
                "day": dt.strftime("%Y-%m-%d"),
                "exit_day": exit_dt.strftime("%Y-%m-%d"),
                "year": dt.year,
                "direction": sig["direction"],
                "score": float(sig["score"]),
                "entry": entry,
                "r": round(r_mult, 4),
                "exit_reason": exit_reason,
                "bars_held": exit_idx - i,
                "opportunity_key": sig["opportunity_key"],
            }
        )
        slot_busy_until = exit_idx

    return trades


def run_track1_suite(
    trades: Sequence[Dict[str, Any]],
    period_start: datetime,
    period_end: datetime,
) -> Dict[str, Any]:
    """Compute Track 1 validation suite (overall, bootstrap CI, 5-fold WF, per-year)."""
    overall = summarize_trades(trades)
    rs = [float(t["r"]) for t in trades]
    clusters = [t["exit_day"] for t in trades]
    ci_lo, ci_hi = day_cluster_bootstrap_ci(rs, clusters)
    pf_lo, pf_hi = day_cluster_bootstrap_pf_ci(rs, clusters)

    # 5 sequential equal-time walk-forward folds
    total_span = (period_end - period_start).total_seconds()
    folds: List[Dict[str, Any]] = []
    positive_folds = 0
    for f in range(5):
        f_start = period_start + timedelta(seconds=total_span * (f / 5.0))
        f_end = period_start + timedelta(seconds=total_span * ((f + 1) / 5.0))
        f_trades = [
            t
            for t in trades
            if (f_start <= t["decision_dt"] < f_end) or (f == 4 and t["decision_dt"] == f_end)
        ]
        f_sum = summarize_trades(f_trades)
        is_pos = bool(f_sum["total_r"] > 0)
        if is_pos:
            positive_folds += 1
        folds.append(
            {
                "fold": f + 1,
                "start": f_start.date().isoformat(),
                "end": f_end.date().isoformat(),
                **f_sum,
                "positive": is_pos,
            }
        )

    # Per-year breakdown
    years = sorted({int(t["year"]) for t in trades})
    per_year = []
    positive_years = 0
    for yr in years:
        y_trades = [t for t in trades if t["year"] == yr]
        y_sum = summarize_trades(y_trades)
        if y_sum["total_r"] > 0:
            positive_years += 1
        per_year.append({"year": yr, **y_sum})

    # Direction split
    buy_sum = summarize_trades([t for t in trades if t["direction"] == "BUY"])
    sell_sum = summarize_trades([t for t in trades if t["direction"] == "SELL"])

    # Regime / Period comparison: Pre-baseline (2020-2024) vs Baseline window (2025-2026)
    split_dt = datetime(2025, 1, 1, tzinfo=timezone.utc)
    pre_2025 = summarize_trades([t for t in trades if t["decision_dt"] < split_dt])
    from_2025 = summarize_trades([t for t in trades if t["decision_dt"] >= split_dt])

    return {
        "overall": overall,
        "bootstrap_95_ci": {
            "expectancy_r": [round(ci_lo, 4), round(ci_hi, 4)],
            "pf_r": [round(pf_lo, 3), round(pf_hi, 3)],
            "clusters_days": len(set(clusters)),
            "resamples": RESAMPLES,
            "seed": SEED,
        },
        "positive_folds": positive_folds,
        "walk_forward_5_folds": folds,
        "positive_years": positive_years,
        "per_year": per_year,
        "direction_split": {"BUY": buy_sum, "SELL": sell_sum},
        "subperiod_check": {"2020_2024": pre_2025, "2025_2026": from_2025},
    }


def evaluate_hard_gates(suite: Dict[str, Any]) -> Dict[str, Any]:
    """Evaluate Sprint 1 Long-Only hard gates."""
    ov = suite["overall"]
    ci_lo = float(suite["bootstrap_95_ci"]["expectancy_r"][0])
    gates = {
        "t_stat_gt_2_0": ov["t_stat"] > 2.0,
        "ci_lower_gt_0": ci_lo > 0.0,
        "max_dd_pct_lt_25": ov["max_dd_pct"] < 25.0,
        "pf_r_gt_1_20": ov["pf_r"] > 1.20,
    }
    return {
        "gates": gates,
        "passed_count": sum(1 for v in gates.values() if v),
        "total_gates": len(gates),
        "all_passed": all(gates.values()),
    }


def compute_baseline_delta(
    long_suite: Dict[str, Any],
    baseline_json_path: Path,
) -> Optional[Dict[str, Any]]:
    """Compute delta between Long-Only and bi-directional baseline JSON."""
    if not baseline_json_path.exists():
        return None
    base = json.loads(baseline_json_path.read_text(encoding="utf-8"))
    b_ov = base["primary_portfolio_baseline_v2"]["overall"]
    b_ci = base["primary_portfolio_baseline_v2"]["bootstrap_95_ci"]
    l_ov = long_suite["overall"]
    l_ci = long_suite["bootstrap_95_ci"]
    return {
        "baseline_path": str(baseline_json_path),
        "baseline": {
            "n": b_ov["n"],
            "win_rate": b_ov["win_rate"],
            "exp_r": b_ov["exp_r"],
            "pf_r": b_ov["pf_r"],
            "total_r": b_ov["total_r"],
            "max_dd_r": b_ov["max_dd_r"],
            "max_dd_pct": b_ov["max_dd_pct"],
            "t_stat": b_ov["t_stat"],
            "ci_95_r": b_ci["expectancy_r"],
            "positive_folds": base["primary_portfolio_baseline_v2"]["positive_folds"],
        },
        "long_only": {
            "n": l_ov["n"],
            "win_rate": l_ov["win_rate"],
            "exp_r": l_ov["exp_r"],
            "pf_r": l_ov["pf_r"],
            "total_r": l_ov["total_r"],
            "max_dd_r": l_ov["max_dd_r"],
            "max_dd_pct": l_ov["max_dd_pct"],
            "t_stat": l_ov["t_stat"],
            "ci_95_r": l_ci["expectancy_r"],
            "positive_folds": long_suite["positive_folds"],
        },
        "delta": {
            "n": l_ov["n"] - b_ov["n"],
            "win_rate": round(l_ov["win_rate"] - b_ov["win_rate"], 2),
            "exp_r": round(l_ov["exp_r"] - b_ov["exp_r"], 4),
            "pf_r": round(l_ov["pf_r"] - b_ov["pf_r"], 3),
            "total_r": round(l_ov["total_r"] - b_ov["total_r"], 2),
            "max_dd_r": round(l_ov["max_dd_r"] - b_ov["max_dd_r"], 2),
            "max_dd_pct": round(l_ov["max_dd_pct"] - b_ov["max_dd_pct"], 2),
            "t_stat": round(l_ov["t_stat"] - b_ov["t_stat"], 3),
            "ci_lower_r": round(l_ci["expectancy_r"][0] - b_ci["expectancy_r"][0], 4),
            "positive_folds": long_suite["positive_folds"] - base["primary_portfolio_baseline_v2"]["positive_folds"],
        },
    }


def format_markdown_report(bundle: Dict[str, Any]) -> str:
    """Format an executive Markdown validation report."""
    meta = bundle["meta"]
    p = bundle["primary_portfolio_baseline_v2"]
    u = bundle["unconstrained_baseline_v2"]
    d = bundle["live_dynamic_buffered"]

    ov = p["overall"]
    ci = p["bootstrap_95_ci"]
    hg = bundle.get("hard_gate_evaluation") or evaluate_hard_gates(p)
    verdict_pass = hg["all_passed"]
    mode_tag = "Long-Only (`allow_short=False`)" if meta.get("long_only") else "Bi-Directional"

    lines: List[str] = [
        f"# SMC Strategy ({mode_tag}) — Track 1 Statistical Validation Report (Full 6.8-Year History)",
        "",
        f"**Window**: `{meta['period_start'][:10]}` → `{meta['period_end'][:10]}` "
        f"({meta['years']:.2f} years | {meta['open_market_bars']:,} open-market 15m bars | "
        f"{meta['qualifying_signal_bars']:,} qualifying `SMCStrategy` signal bars)",
        "",
        f"**Primary Validation Verdict (`SMC Baseline v2 — Portfolio-Constrained, optionB-v1`)**: "
        f"{'PASS — ALL HARD GATES CLEARED' if verdict_pass else 'FAIL / PARTIAL — HARD GATE NOT FULLY CLEARED'}",
        "",
    ]

    delta_info = bundle.get("delta_vs_bidirectional")
    if delta_info:
        b = delta_info["baseline"]
        l = delta_info["long_only"]
        dl = delta_info["delta"]
        lines.extend([
            "## 0. Delta vs Bi-Directional Baseline & Hard-Gate Verdict",
            "",
            "| Metric | Bi-Directional Baseline | Long-Only (`allow_short=False`) | Delta | Hard Gate | Status |",
            "| :--- | ---: | ---: | ---: | :--- | :---: |",
            f"| Trades (n) | {b['n']:,} | {l['n']:,} | {dl['n']:+,} | — | — |",
            f"| Win Rate | {b['win_rate']:.2f}% | {l['win_rate']:.2f}% | {dl['win_rate']:+.2f}% | — | — |",
            f"| Expectancy (R) | {b['exp_r']:+.4f}R | {l['exp_r']:+.4f}R | {dl['exp_r']:+.4f}R | — | — |",
            f"| **Profit Factor (R)** | {b['pf_r']:.3f} | **{l['pf_r']:.3f}** | **{dl['pf_r']:+.3f}** | `PF(R) > 1.20` | {'PASS' if hg['gates']['pf_r_gt_1_20'] else 'FAIL'} |",
            f"| Total R | {b['total_r']:+.2f}R | {l['total_r']:+.2f}R | {dl['total_r']:+.2f}R | — | — |",
            f"| **t-stat** | {b['t_stat']:.3f} | **{l['t_stat']:.3f}** | **{dl['t_stat']:+.3f}** | `t-stat > 2.0` | {'PASS' if hg['gates']['t_stat_gt_2_0'] else 'FAIL'} |",
            f"| **95% Day-Cluster CI Lower** | {b['ci_95_r'][0]:+.4f}R | **{l['ci_95_r'][0]:+.4f}R** | **{dl['ci_lower_r']:+.4f}R** | `CI_lo > 0.0` | {'PASS' if hg['gates']['ci_lower_gt_0'] else 'FAIL'} |",
            f"| **Max DD (%)** | {b['max_dd_pct']:.2f}% ({b['max_dd_r']:.2f}R) | **{l['max_dd_pct']:.2f}%** ({l['max_dd_r']:.2f}R) | **{dl['max_dd_pct']:+.2f}%** ({dl['max_dd_r']:+.2f}R) | `Max DD < 25%` | {'PASS' if hg['gates']['max_dd_pct_lt_25'] else 'FAIL'} |",
            f"| Positive Walk-Forward Folds | {b['positive_folds']}/5 | {l['positive_folds']}/5 | {dl['positive_folds']:+d} | — | — |",
            "",
        ])

    lines.extend([
        "---",
        "",
        "## 1. Executive Summary Across SMC Execution Models",
        "",
        "| Model | Trades (n) | Win % | Expectancy (R) | PF (R) | Total R | Max DD (R / %) | t-stat | 95% Day-Cluster CI (R) | Positive Folds |",
        "| :--- | ---: | ---: | ---: | ---: | ---: | :---: | ---: | :---: | :---: |",
        f"| **SMC Baseline v2 (Portfolio, $0.40 cost)** | {ov['n']:,} | {ov['win_rate']:.2f}% | {ov['exp_r']:+.4f}R | **{ov['pf_r']:.3f}** | {ov['total_r']:+.2f}R | {ov['max_dd_r']:.2f}R / {ov['max_dd_pct']:.2f}% | **{ov['t_stat']:.3f}** | [{ci['expectancy_r'][0]:+.4f}, {ci['expectancy_r'][1]:+.4f}] | {p['positive_folds']}/5 |",
        f"| SMC Baseline v2 (Unconstrained, $0.40 cost) | {u['overall']['n']:,} | {u['overall']['win_rate']:.2f}% | {u['overall']['exp_r']:+.4f}R | {u['overall']['pf_r']:.3f} | {u['overall']['total_r']:+.2f}R | {u['overall']['max_dd_r']:.2f}R / {u['overall']['max_dd_pct']:.2f}% | {u['overall']['t_stat']:.3f} | [{u['bootstrap_95_ci']['expectancy_r'][0]:+.4f}, {u['bootstrap_95_ci']['expectancy_r'][1]:+.4f}] | {u['positive_folds']}/5 |",
        f"| Live Dynamic-Buffered (20pt floor, $0.40 stress) | {d['overall']['n']:,} | {d['overall']['win_rate']:.2f}% | {d['overall']['exp_r']:+.4f}R | {d['overall']['pf_r']:.3f} | {d['overall']['total_r']:+.2f}R | {d['overall']['max_dd_r']:.2f}R / {d['overall']['max_dd_pct']:.2f}% | {d['overall']['t_stat']:.3f} | [{d['bootstrap_95_ci']['expectancy_r'][0]:+.4f}, {d['bootstrap_95_ci']['expectancy_r'][1]:+.4f}] | {d['positive_folds']}/5 |",
        "",
        f"> **Day-Cluster Bootstrap ({ci['clusters_days']} UTC exit-day clusters, {ci['resamples']} resamples, seed={ci['seed']})**:",
        f"> - Primary Portfolio PF 95% CI: `[{ci['pf_r'][0]:.3f}, {ci['pf_r'][1]:.3f}]`",
        f"> - Portfolio Funnel Skips: `CONCURRENCY_CAP={meta['portfolio_skips']['CONCURRENCY_CAP']:,}`, "
        f"`SEPARATION_RULE={meta['portfolio_skips']['SEPARATION_RULE']:,}`, "
        f"`DAILY_LOSS_STOP={meta['portfolio_skips']['DAILY_LOSS_STOP']:,}`",
        "",
        "---",
        "",
        "## 2. Regime Stability: Pre-Baseline (2020–2024) vs Baseline Window (2025–2026)",
        "",
        "| Period | Model | n | Win % | Expectancy (R) | PF (R) | Total R | Max DD (R) | t-stat |",
        "| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        f"| 2020–2024 (Pre-baseline) | Portfolio Baseline v2 | {p['subperiod_check']['2020_2024']['n']:,} | {p['subperiod_check']['2020_2024']['win_rate']:.2f}% | {p['subperiod_check']['2020_2024']['exp_r']:+.4f}R | {p['subperiod_check']['2020_2024']['pf_r']:.3f} | {p['subperiod_check']['2020_2024']['total_r']:+.2f}R | {p['subperiod_check']['2020_2024']['max_dd_r']:.2f}R | {p['subperiod_check']['2020_2024']['t_stat']:.3f} |",
        f"| 2025–2026 (Baseline window) | Portfolio Baseline v2 | {p['subperiod_check']['2025_2026']['n']:,} | {p['subperiod_check']['2025_2026']['win_rate']:.2f}% | {p['subperiod_check']['2025_2026']['exp_r']:+.4f}R | {p['subperiod_check']['2025_2026']['pf_r']:.3f} | {p['subperiod_check']['2025_2026']['total_r']:+.2f}R | {p['subperiod_check']['2025_2026']['max_dd_r']:.2f}R | {p['subperiod_check']['2025_2026']['t_stat']:.3f} |",
        f"| 2020–2024 (Pre-baseline) | Unconstrained Baseline v2 | {u['subperiod_check']['2020_2024']['n']:,} | {u['subperiod_check']['2020_2024']['win_rate']:.2f}% | {u['subperiod_check']['2020_2024']['exp_r']:+.4f}R | {u['subperiod_check']['2020_2024']['pf_r']:.3f} | {u['subperiod_check']['2020_2024']['total_r']:+.2f}R | {u['subperiod_check']['2020_2024']['max_dd_r']:.2f}R | {u['subperiod_check']['2020_2024']['t_stat']:.3f} |",
        f"| 2025–2026 (Baseline window) | Unconstrained Baseline v2 | {u['subperiod_check']['2025_2026']['n']:,} | {u['subperiod_check']['2025_2026']['win_rate']:.2f}% | {u['subperiod_check']['2025_2026']['exp_r']:+.4f}R | {u['subperiod_check']['2025_2026']['pf_r']:.3f} | {u['subperiod_check']['2025_2026']['total_r']:+.2f}R | {u['subperiod_check']['2025_2026']['max_dd_r']:.2f}R | {u['subperiod_check']['2025_2026']['t_stat']:.3f} |",
        "",
        "---",
        "",
        "## 3. 5-Fold Walk-Forward Results (Portfolio Baseline v2)",
        "",
        "| Fold | Window | n | Win % | PF (R) | Expectancy (R) | Total R | Max DD (R) | t-stat | Positive? |",
        "| :---: | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: |",
    ])
    for f in p["walk_forward_5_folds"]:
        lines.append(
            f"| {f['fold']} | {f['start']} → {f['end']} | {f['n']} | {f['win_rate']:.2f}% | "
            f"{f['pf_r']:.3f} | {f['exp_r']:+.4f}R | {f['total_r']:+.2f}R | {f['max_dd_r']:.2f}R | "
            f"{f['t_stat']:.3f} | {'YES' if f['positive'] else 'NO'} |"
        )

    lines.extend([
        "",
        "---",
        "",
        "## 4. Per-Year Breakdown (2020–2026, Portfolio Baseline v2)",
        "",
        "| Year | n | Win % | PF (R) | Expectancy (R) | Total R | Max DD (R) | t-stat |",
        "| :---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ])
    for y in p["per_year"]:
        lines.append(
            f"| {y['year']} | {y['n']} | {y['win_rate']:.2f}% | {y['pf_r']:.3f} | "
            f"{y['exp_r']:+.4f}R | {y['total_r']:+.2f}R | {y['max_dd_r']:.2f}R | {y['t_stat']:.3f} |"
        )

    lines.extend([
        "",
        "---",
        "",
        "## 5. Direction Split (Portfolio Baseline v2)",
        "",
        "| Direction | n | Win % | PF (R) | Expectancy (R) | Total R | Max DD (R) | t-stat |",
        "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ])
    for side in ("BUY", "SELL"):
        ds = p["direction_split"][side]
        lines.append(
            f"| {side} | {ds['n']} | {ds['win_rate']:.2f}% | {ds['pf_r']:.3f} | "
            f"{ds['exp_r']:+.4f}R | {ds['total_r']:+.2f}R | {ds['max_dd_r']:.2f}R | {ds['t_stat']:.3f} |"
        )

    lines.extend([
        "",
        "---",
        "",
        "## 6. Cost Sensitivity (Round-Trip Spread Stress, Portfolio Baseline v2)",
        "",
        "| Round-Trip Spread | n | Win % | PF (R) | Expectancy (R) | Total R | Max DD (R) | t-stat |",
        "| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ])
    for cs in bundle["cost_sensitivity"]:
        lines.append(
            f"| ${cs['spread']:.2f} | {cs['n']} | {cs['win_rate']:.2f}% | {cs['pf_r']:.3f} | "
            f"{cs['exp_r']:+.4f}R | {cs['total_r']:+.2f}R | {cs['max_dd_r']:.2f}R | {cs['t_stat']:.3f} |"
        )

    lines.append("")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Track 1 Statistical Validation on SMCStrategy (6.8y).")
    parser.add_argument("--cache-db", type=Path, default=DEFAULT_CACHE_DB)
    parser.add_argument("--ckpt-dir", type=Path, default=DEFAULT_CKPT_DIR)
    parser.add_argument("--long-only", action="store_true", help="Filter signals to Long-Only (allow_short=False)")
    parser.add_argument(
        "--compare-baseline",
        type=Path,
        default=DEFAULT_JSON_OUT,
        help="Bi-directional baseline JSON path for delta comparison when --long-only is set",
    )
    parser.add_argument("--json-out", type=Path, default=None)
    parser.add_argument("--md-out", type=Path, default=None)
    args = parser.parse_args()

    json_out = args.json_out or (
        REPO_ROOT / "reports" / "smc_track1_validation_long_only.json"
        if args.long_only
        else DEFAULT_JSON_OUT
    )
    md_out = args.md_out or (
        REPO_ROOT / "reports" / "smc_track1_validation_long_only_report.md"
        if args.long_only
        else DEFAULT_MD_OUT
    )

    print(f"[*] Loading open-market 15m candles from {args.cache_db} ...", flush=True)
    bars = load_open_market_15m(args.cache_db)
    session_ids = assign_session_ids(bars)
    c1h, c1h_close, c4h, c4h_close = build_timeframe_series(bars)
    atr_15m = ATRCalculator().calculate_atr_series(
        [b.high for b in bars], [b.low for b in bars], [b.close for b in bars], period=14
    )
    all_sigs = load_signal_checkpoints(args.ckpt_dir)
    if args.long_only:
        raw_count = len(all_sigs)
        all_sigs = [s for s in all_sigs if str(s.get("direction")).upper() == "BUY"]
        print(
            f"[*] Long-Only filter active (allow_short=False): kept {len(all_sigs):,} BUY bars, "
            f"suppressed {raw_count - len(all_sigs):,} SELL bars",
            flush=True,
        )

    period_start = bars[0].timestamp
    period_end = bars[-1].timestamp + TF_15M
    years = (period_end - period_start).total_seconds() / (365.25 * 86400.0)
    print(
        f"[*] Loaded {len(bars):,} bars ({period_start.date()} -> {period_end.date()}, {years:.2f}y) "
        f"| {len(all_sigs):,} qualifying signal bars",
        flush=True,
    )

    prepared_cache: Dict[int, Tuple[float, float, Optional[float], Optional[float]]] = {}
    print("[*] Simulating SMC Baseline v2 (optionB-v1, spread=0.40) ...", flush=True)
    distinct_base, void_count, prepared_cache = build_distinct_option_b_trades(
        bars=bars,
        session_ids=session_ids,
        c1h=c1h,
        c1h_close=c1h_close,
        c4h=c4h,
        c4h_close=c4h_close,
        all_sigs=all_sigs,
        atr_15m_series=atr_15m,
        spread=DEFAULT_SPREAD,
        prepared_cache=prepared_cache,
    )
    portfolio_base, port_skips = apply_portfolio_rules(distinct_base)

    print("[*] Running Track 1 suites (Portfolio, Unconstrained, Live Dynamic-Buffered) ...", flush=True)
    primary_suite = run_track1_suite(portfolio_base, period_start, period_end)
    unconstrained_suite = run_track1_suite(distinct_base, period_start, period_end)

    dyn_trades = build_dynamic_buffered_trades(bars=bars, all_sigs=all_sigs, spread=0.40)
    dyn_suite = run_track1_suite(dyn_trades, period_start, period_end)

    print("[*] Running Cost Sensitivity sweep (spread = 0.0, 0.4, 0.6, 0.8, 1.0) ...", flush=True)
    cost_sensitivity: List[Dict[str, Any]] = []
    for sp in COST_SENSITIVITY_SPREADS:
        if abs(sp - DEFAULT_SPREAD) < 1e-9:
            sp_port = portfolio_base
        else:
            sp_dist, _, _ = build_distinct_option_b_trades(
                bars=bars,
                session_ids=session_ids,
                c1h=c1h,
                c1h_close=c1h_close,
                c4h=c4h,
                c4h_close=c4h_close,
                all_sigs=all_sigs,
                atr_15m_series=atr_15m,
                spread=sp,
                prepared_cache=prepared_cache,
            )
            sp_port, _ = apply_portfolio_rules(sp_dist)
        cost_sensitivity.append({"spread": sp, **summarize_trades(sp_port)})

    hard_gate = evaluate_hard_gates(primary_suite)
    delta_vs_bi = (
        compute_baseline_delta(primary_suite, args.compare_baseline)
        if args.long_only
        else None
    )

    bundle = {
        "meta": {
            "strategy": "Strategy A (SMC Sniper)",
            "long_only": bool(args.long_only),
            "allow_short": not bool(args.long_only),
            "period_start": period_start.isoformat(),
            "period_end": period_end.isoformat(),
            "years": round(years, 2),
            "open_market_bars": len(bars),
            "qualifying_signal_bars": len(all_sigs),
            "distinct_filled_opportunities": len(distinct_base),
            "void_entries": void_count,
            "portfolio_entered_trades": len(portfolio_base),
            "portfolio_skips": port_skips,
            "default_spread": DEFAULT_SPREAD,
        },
        "hard_gate_evaluation": hard_gate,
        "delta_vs_bidirectional": delta_vs_bi,
        "primary_portfolio_baseline_v2": primary_suite,
        "unconstrained_baseline_v2": unconstrained_suite,
        "live_dynamic_buffered": dyn_suite,
        "cost_sensitivity": cost_sensitivity,
    }

    json_out.parent.mkdir(parents=True, exist_ok=True)
    json_out.write_text(json.dumps(bundle, indent=2), encoding="utf-8")
    md_text = format_markdown_report(bundle)
    md_out.write_text(md_text, encoding="utf-8")

    ov = primary_suite["overall"]
    ci = primary_suite["bootstrap_95_ci"]
    print("=" * 96)
    print(
        f"SMC TRACK 1 VALIDATION ({'LONG-ONLY ' if args.long_only else ''}6.8y) | "
        f"Portfolio n={ov['n']} | WR={ov['win_rate']:.2f}% | "
        f"PF={ov['pf_r']:.3f} | Exp={ov['exp_r']:+.4f}R | TotalR={ov['total_r']:+.2f}R | "
        f"MaxDD={ov['max_dd_pct']:.2f}% | t={ov['t_stat']:.3f} | "
        f"95% CI={ci['expectancy_r']} | PosFolds={primary_suite['positive_folds']}/5 | "
        f"HARD_GATE={'PASS' if hard_gate['all_passed'] else 'FAIL'}"
    )
    print(f"Saved JSON: {json_out}")
    print(f"Saved MD  : {md_out}")
    print("=" * 96)


if __name__ == "__main__":
    main()
