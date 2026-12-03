"""Multi-asset SMC Long-Only Track 1 validation (dynamic pip-based risk).

Runs the REAL production signal path (``ConfluenceEngine._prepare_market_data``
+ ``SMCStrategy.analyze`` with ``allow_short=False``) bar-by-bar over cached 15m
data, then executes every qualifying signal through the LIVE
``RiskEngine.resolve_levels`` geometry with the per-asset pip floor/cap from
:data:`app.services.signals.asset_config.ASSET_CONFIG`.

Execution contract (mirrors the live Dynamic-Buffered model):
  * Signal : strategy evaluated on each CLOSED 15m bar. Entry is the signal
             bar's close +/- half the round-trip spread.
  * SL     : nearest confirmed 15m swing low/high + 0.5*ATR, then WIDENED to
             ``min_sl_pips`` or CLAMPED to ``max_sl_pips`` (pip-denominated).
  * TP     : exactly ``settings.MIN_RR_TP1`` x the FINAL stop distance.
  * Size   : ``RiskEngine.resolve_levels(balance, risk_percent)`` -> lots on the
             broker lot grid. Risk $ comes from a $2,000 account at 1% = $20.
  * Exit   : scan subsequent bars; stop-first on same-bar ambiguity.
  * Slots  : one open position at a time (production single-slot cap).
  * Dedup  : opportunity_key = <symbol>_1h_<DIR>_<last closed 1h bar>.

Track 1 output per asset: trades, trades/week, win rate, profit factor,
max drawdown (% and R), t-statistic, and a day-cluster bootstrap CI.

Usage
-----
    cd server
    python scripts/multiasset_validation.py \
        --symbols XAU/USD EUR/USD USD/JPY --balance 2000 --risk-percent 1.0
"""

from __future__ import annotations

import argparse
import json
import logging
import math
import statistics
import sys
from bisect import bisect_right
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except (AttributeError, ValueError):
    pass

REPO_ROOT = Path(__file__).resolve().parents[3]
SERVER_ROOT = REPO_ROOT / "server"
for _p in (str(SERVER_ROOT), str(SERVER_ROOT / "scripts")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from app.core.config import settings  # noqa: E402
from app.schemas.candle import CandleCreate  # noqa: E402
from app.schemas.signal import SignalDirection  # noqa: E402
from app.services.market_data.calendar import (  # noqa: E402
    filter_symbol_candles,
    is_equity,
    is_forex,
    is_fx_market_open,
    is_us_equity_rth_open,
)
from app.services.market_data.resample import resample_ohlc  # noqa: E402
from app.services.signals.asset_config import AssetConfig, get_asset_config  # noqa: E402
from app.services.signals.confluence_engine import ConfluenceEngine  # noqa: E402
from app.services.signals.risk_engine import RiskEngine  # noqa: E402
from app.services.strategies.smc_strategy import (  # noqa: E402
    DEFAULT_MIN_SCORE,
    SMCStrategy,
)
from replay_metrics import (  # noqa: E402
    RESAMPLES,
    SEED,
    compute_core_metrics,
    day_cluster_bootstrap_ci,
)
from scripts_common import cache_path_for, load_cached_bars  # noqa: E402


def _quiet_strategy_logs() -> None:
    """Silence the per-bar strategy chatter for CLI runs only.

    Deliberately NOT executed at import time: the module is imported by the
    test suite, and a global level change there would mute ``caplog`` for every
    test collected afterwards.
    """
    logging.getLogger("forex_signal_bot").setLevel(logging.CRITICAL)

TF_15M = timedelta(minutes=15)
TF_1H = timedelta(hours=1)
TF_4H = timedelta(hours=4)
PRIMARY_TIMEFRAME = "1h"
WARMUP_BARS = 100
MAX_HOLD_BARS = 500
DEFAULT_BALANCE = 2000.0
DEFAULT_RISK_PERCENT = 1.0


# ---------------------------------------------------------------------------
# Signals
# ---------------------------------------------------------------------------
@dataclass
class SignalBar:
    index: int
    decision_time: datetime
    direction: str
    score: float
    close: float
    opportunity_key: str


def _opportunity_key(symbol: str, direction: str, primary: Sequence[Any]) -> str:
    bucket = primary[-1].timestamp.isoformat() if primary else "0"
    return f"{symbol}_{PRIMARY_TIMEFRAME}_{direction}_{bucket}"


def generate_signals(
    symbol: str,
    bars: Sequence[CandleCreate],
    c1h: Sequence[CandleCreate],
    c1h_close: Sequence[datetime],
    c4h: Sequence[CandleCreate],
    c4h_close: Sequence[datetime],
    long_only: bool = True,
) -> Tuple[List[SignalBar], Dict[str, int]]:
    """Evaluate the production SMC strategy on every closed 15m bar."""
    engine = ConfluenceEngine()
    smc = SMCStrategy(allow_short=not long_only)
    floor = float(smc._min_score_threshold)
    bar_close = [b.timestamp + TF_15M for b in bars]

    out: List[SignalBar] = []
    counters = {"evaluated": 0, "errors": 0, "buy": 0, "sell_suppressed": 0}
    seen_keys: set[str] = set()

    for i in range(WARMUP_BARS, len(bars)):
        decision_time = bar_close[i]
        n15 = bisect_right(bar_close, decision_time)
        n1h = bisect_right(c1h_close, decision_time)
        n4h = bisect_right(c4h_close, decision_time)
        c15 = list(bars[max(0, n15 - 200) : n15])
        primary = list(c1h[max(0, n1h - 200) : n1h])
        ht_c4h = list(c4h[max(0, n4h - 100) : n4h])
        if len(primary) < 20 or len(c15) < 50:
            continue

        counters["evaluated"] += 1
        try:
            structure, indicators, mtf = engine._prepare_market_data(
                symbol=symbol,
                timeframe=PRIMARY_TIMEFRAME,
                c_prim=primary,
                c_4h=ht_c4h,
                c_15m=c15,
            )
            result = smc.analyze(
                symbol=symbol,
                timeframe=PRIMARY_TIMEFRAME,
                candles=primary,
                indicators=indicators,
                structure=structure,
                mtf=mtf,
                candles_15m=c15,
            )
        except Exception:
            counters["errors"] += 1
            continue

        if result.metadata.get("short_suppressed"):
            counters["sell_suppressed"] += 1
        if result.direction not in (SignalDirection.BUY, SignalDirection.SELL):
            continue
        score = float(result.score)
        if score < floor:
            continue
        if long_only and result.direction != SignalDirection.BUY:
            continue

        key = _opportunity_key(symbol, result.direction.value, primary)
        if key in seen_keys:
            continue
        seen_keys.add(key)
        counters["buy" if result.direction == SignalDirection.BUY else "sell"] += 1
        out.append(
            SignalBar(
                index=i,
                decision_time=decision_time,
                direction=result.direction.value,
                score=score,
                close=float(bars[i].close),
                opportunity_key=key,
            )
        )
    return out, counters


# ---------------------------------------------------------------------------
# Execution
# ---------------------------------------------------------------------------
@dataclass
class Trade:
    symbol: str
    index: int
    decision_time: datetime
    entry_time: datetime
    exit_time: datetime
    exit_index: int
    direction: str
    score: float
    entry: float
    stop_loss: float
    take_profit: float
    sl_pips: float
    tp_pips: float
    sl_distance: float
    lot_size: float
    risk_usd: float
    pnl_usd: float
    r_multiple: float
    exit_reason: str
    sl_source: str
    widened: bool

    @property
    def day(self) -> str:
        return self.decision_time.strftime("%Y-%m-%d")

    @property
    def exit_day(self) -> str:
        return self.exit_time.strftime("%Y-%m-%d")


@dataclass
class SimResult:
    symbol: str
    trades: List[Trade] = field(default_factory=list)
    signals: int = 0
    dedup_skips: int = 0
    slot_skips: int = 0
    open_at_end: int = 0
    widened_count: int = 0
    capped_count: int = 0
    lot_scale_skips: int = 0
    over_budget_trades: int = 0
    counters: Dict[str, int] = field(default_factory=dict)


def simulate(
    symbol: str,
    bars: Sequence[CandleCreate],
    signals: Sequence[SignalBar],
    config: AssetConfig,
    balance: float,
    risk_percent: float,
    rr_multiple: float,
    allow_concurrency: bool = False,
    risk_pips_override: Optional[float] = None,
) -> SimResult:
    """Execute signals with live RiskEngine geometry and dynamic lot sizing."""
    engine = RiskEngine(rr_multiple=rr_multiple)
    half_spread = 0.5 * config.spread_price
    result = SimResult(symbol=symbol, signals=len(signals))

    n = len(bars)
    busy_until = -1

    for sig in signals:
        if not allow_concurrency and sig.index <= busy_until:
            result.slot_skips += 1
            continue

        is_buy = sig.direction == "BUY"
        side = SignalDirection.BUY if is_buy else SignalDirection.SELL
        entry = round(sig.close + half_spread if is_buy else sig.close - half_spread, 5)

        c15 = bars[max(0, sig.index - 200) : sig.index + 1]
        levels = engine.resolve_levels(
            symbol=symbol,
            direction=side,
            entry_price=sig.close,
            timeframe="15m",
            candles=c15,
            balance=balance,
            risk_percent=risk_percent,
        )
        sl, sl_distance, widened = RiskEngine.apply_min_sl_buffer(
            side, entry, levels.stop_loss, symbol=symbol
        )

        # Optional override for the SL-in-pips sensitivity sweep.
        if risk_pips_override is not None:
            sl_distance = risk_pips_override * config.pip_size
            sl = round(entry - sl_distance if is_buy else entry + sl_distance, 5)
            widened = False

        if sl_distance <= 0:
            continue
        capped = sl_distance >= config.max_sl_distance - 1e-12
        tp_distance = round(sl_distance * rr_multiple, 5)
        tp = round(entry + tp_distance if is_buy else entry - tp_distance, 5)

        # Dynamic lot sizing from the SAME pip-based geometry (RiskLevels uses
        # the pre-spread entry; recompute here against the executable fill).
        # Mirrors live execution: floor onto the lot grid, then never go below
        # the broker minimum lot. When the minimum lot risks more than the
        # budget the trade still runs (live behaviour) but is counted as
        # over-budget so the report cannot hide the excess risk.
        contract = engine._contract_size(symbol)
        spec = engine._spec_for(symbol)
        budget = balance * (risk_percent / 100.0)
        raw_lots = budget / (sl_distance * contract) if sl_distance > 0 else 0.0
        floored = float(spec.floor_lots(_Decimal(raw_lots)))
        lots = max(float(spec.min_lot), floored)

        exit_idx: Optional[int] = None
        exit_reason = ""
        exit_price: Optional[float] = None
        end = min(n, sig.index + 1 + MAX_HOLD_BARS)
        for k in range(sig.index + 1, end):
            bar = bars[k]
            hit_sl = bar.low <= sl if is_buy else bar.high >= sl
            hit_tp = bar.high >= tp if is_buy else bar.low <= tp
            if hit_sl:
                exit_idx, exit_reason, exit_price = k, "SL", sl
                break
            if hit_tp:
                exit_idx, exit_reason, exit_price = k, "TP", tp
                break

        if exit_idx is None:
            if end - 1 <= sig.index:
                # No bar to manage at all (end of data).
                result.open_at_end += 1
                break
            # Time stop: close at the last managed bar instead of holding the
            # single slot forever. Previously this set busy_until = n-1 and
            # silently blocked every later signal (0 trades on gold). The exit
            # is priced at that bar's close and its cost is still charged.
            exit_idx = end - 1
            exit_reason = "TIME"
            exit_price = bars[exit_idx].close

        price_points = (exit_price - entry) if is_buy else (entry - exit_price)
        # Round-trip cost is charged once in price units (half already in entry).
        net_points = price_points - half_spread
        risk_points = sl_distance
        r_multiple = net_points / risk_points
        usd_per_point = lots * contract
        pnl = net_points * usd_per_point
        risk_usd = risk_points * usd_per_point
        if risk_usd > budget * 1.05:
            result.over_budget_trades += 1

        if widened:
            result.widened_count += 1
        if capped:
            result.capped_count += 1

        result.trades.append(
            Trade(
                symbol=symbol,
                index=sig.index,
                decision_time=sig.decision_time,
                entry_time=sig.decision_time,
                exit_time=bars[exit_idx].timestamp + TF_15M,
                exit_index=exit_idx,
                direction=sig.direction,
                score=sig.score,
                entry=entry,
                stop_loss=sl,
                take_profit=tp,
                sl_pips=round(sl_distance / config.pip_size, 2),
                tp_pips=round(tp_distance / config.pip_size, 2),
                sl_distance=sl_distance,
                lot_size=lots,
                risk_usd=round(risk_usd, 2),
                pnl_usd=round(pnl, 2),
                r_multiple=round(r_multiple, 4),
                exit_reason=exit_reason,
                sl_source=levels.source,
                widened=widened,
            )
        )
        busy_until = exit_idx

    return result


def _Decimal(value: float):
    from decimal import Decimal

    return Decimal(str(value))


# ---------------------------------------------------------------------------
# Metrics
# ---------------------------------------------------------------------------
def t_stat(rs: Sequence[float]) -> float:
    if len(rs) < 2:
        return 0.0
    sd = statistics.stdev(rs)
    if sd <= 0:
        return 0.0
    return (sum(rs) / len(rs)) / (sd / math.sqrt(len(rs)))


def equity_max_dd_pct(
    pnls: Sequence[float],
    order: Sequence[datetime],
    initial_equity: float,
) -> float:
    if not pnls:
        return 0.0
    equity = peak = initial_equity
    max_dd = 0.0
    for _, pnl in sorted(zip(order, pnls), key=lambda kv: kv[0]):
        equity += float(pnl)
        peak = max(peak, equity)
        if peak > 0:
            max_dd = max(max_dd, 100.0 * (peak - equity) / peak)
    return max_dd


def active_weeks(bars: Sequence[CandleCreate]) -> float:
    """Distinct Monday-anchored ISO weeks present in the data (not calendar span)."""
    weeks = {b.timestamp.isocalendar()[:2] for b in bars}
    return float(len(weeks))


def summarize(
    trades: Sequence[Trade],
    bars: Sequence[CandleCreate],
    initial_equity: float,
    signal_count: int = 0,
) -> Dict[str, Any]:
    n = len(trades)
    weeks = active_weeks(bars)
    if n == 0:
        return {
            "n": 0,
            "active_weeks": round(weeks, 1),
            "trades_per_week": 0.0,
            "signals_per_week": 0.0,
            "win_rate": 0.0,
            "profit_factor": 0.0,
            "expectancy_r": 0.0,
            "expectancy_usd": 0.0,
            "total_r": 0.0,
            "net_pnl_usd": 0.0,
            "max_dd_pct": 0.0,
            "max_dd_r": 0.0,
            "t_stat": 0.0,
            "ci_95_expectancy_r": [0.0, 0.0],
            "ci_basis": "day_cluster",
            "avg_sl_pips": 0.0,
            "median_sl_pips": 0.0,
            "avg_lot": 0.0,
            "avg_risk_usd": 0.0,
            "avg_win_usd": 0.0,
            "avg_loss_usd": 0.0,
            "gross_profit_usd": 0.0,
            "gross_loss_usd": 0.0,
            "tp_exits": 0,
            "sl_exits": 0,
        }

    rs = [t.r_multiple for t in trades]
    pnls = [t.pnl_usd for t in trades]
    core = compute_core_metrics(rs, order=[t.exit_time for t in trades])
    ci_lo, ci_hi = day_cluster_bootstrap_ci(rs, [t.exit_day for t in trades])
    wins = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p <= 0]
    gross_profit = sum(wins)
    gross_loss = abs(sum(losses))
    pf_usd = gross_profit / gross_loss if gross_loss > 0 else (math.inf if gross_profit else 0.0)
    sl_pips = [t.sl_pips for t in trades]

    return {
        "n": n,
        "active_weeks": round(weeks, 1),
        "signals_per_week": round(signal_count / weeks, 3) if weeks else 0.0,
        "trades_per_week": round(n / weeks, 3) if weeks else 0.0,
        "win_rate": round(float(core["win_rate"] or 0.0), 2),
        "profit_factor": round(float(pf_usd if not math.isinf(pf_usd) else 999.0), 3),
        "expectancy_r": round(float(core["avg_r"] or 0.0), 4),
        "expectancy_usd": round(sum(pnls) / n, 2),
        "total_r": round(float(core["total_r"] or 0.0), 2),
        "net_pnl_usd": round(sum(pnls), 2),
        "max_dd_pct": round(equity_max_dd_pct(pnls, [t.exit_time for t in trades], initial_equity), 2),
        "max_dd_r": round(float(core["max_drawdown_r"] or 0.0), 2),
        "t_stat": round(t_stat(rs), 3),
        "ci_95_expectancy_r": [round(ci_lo, 4), round(ci_hi, 4)],
        "ci_basis": "day_cluster",
        "avg_sl_pips": round(sum(sl_pips) / n, 2),
        "median_sl_pips": round(statistics.median(sl_pips), 2),
        "avg_lot": round(sum(t.lot_size for t in trades) / n, 4),
        "avg_risk_usd": round(sum(t.risk_usd for t in trades) / n, 2),
        "avg_win_usd": round(gross_profit / len(wins), 2) if wins else 0.0,
        "avg_loss_usd": round(gross_loss / len(losses), 2) if losses else 0.0,
        "gross_profit_usd": round(gross_profit, 2),
        "gross_loss_usd": round(gross_loss, 2),
        "tp_exits": sum(1 for t in trades if t.exit_reason == "TP"),
        "sl_exits": sum(1 for t in trades if t.exit_reason == "SL"),
    }


def per_year(trades: Sequence[Trade], initial_equity: float) -> List[Dict[str, Any]]:
    years = sorted({t.decision_time.year for t in trades})
    out = []
    for yr in years:
        subset = [t for t in trades if t.decision_time.year == yr]
        rs = [t.r_multiple for t in subset]
        core = compute_core_metrics(rs, order=[t.exit_time for t in subset])
        out.append(
            {
                "year": yr,
                "n": len(subset),
                "win_rate": round(float(core["win_rate"] or 0.0), 2),
                "profit_factor": round(
                    float(
                        (sum(r for r in rs if r > 0) / abs(sum(r for r in rs if r <= 0)))
                        if any(r <= 0 for r in rs)
                        else 999.0
                    ),
                    3,
                ),
                "expectancy_r": round(float(core["avg_r"] or 0.0), 4),
                "net_pnl_usd": round(sum(t.pnl_usd for t in subset), 2),
                "max_dd_r": round(float(core["max_drawdown_r"] or 0.0), 2),
                "t_stat": round(t_stat(rs), 3),
            }
        )
    return out


def gates(summary: Dict[str, Any]) -> Dict[str, Any]:
    checks = {
        "t_stat_gt_2_0": summary["t_stat"] > 2.0,
        "ci_lower_gt_0": summary["ci_95_expectancy_r"][0] > 0.0,
        "profit_factor_gt_1_20": summary["profit_factor"] > 1.20,
        "max_dd_pct_lt_20": summary["max_dd_pct"] < 20.0,
        "expectancy_r_gt_0": summary["expectancy_r"] > 0.0,
    }
    return {
        "gates": checks,
        "passed": sum(1 for v in checks.values() if v),
        "total": len(checks),
        "all_passed": all(checks.values()),
    }


def walk_forward_folds(
    trades: Sequence[Trade],
    bars: Sequence[CandleCreate],
    period_start: datetime,
    period_end: datetime,
    initial_equity: float,
    n_folds: int = 5,
) -> Tuple[List[Dict[str, Any]], int]:
    """Evaluate performance across sequential equal-time walk-forward folds."""
    total_span = (period_end - period_start).total_seconds()
    folds: List[Dict[str, Any]] = []
    positive_folds = 0
    for f in range(n_folds):
        f_start = period_start + timedelta(seconds=total_span * (f / n_folds))
        f_end = period_start + timedelta(seconds=total_span * ((f + 1) / n_folds))
        f_trades = [
            t
            for t in trades
            if (f_start <= t.decision_time < f_end) or (f == n_folds - 1 and t.decision_time == f_end)
        ]
        f_bars = [
            b
            for b in bars
            if (f_start <= b.timestamp < f_end) or (f == n_folds - 1 and b.timestamp == f_end)
        ]
        f_sum = summarize(f_trades, f_bars, initial_equity)
        is_pos = bool(f_sum["total_r"] > 0)
        if is_pos:
            positive_folds += 1
        folds.append(
            {
                "fold": f + 1,
                "start": f_start.date().isoformat(),
                "end": f_end.date().isoformat(),
                "positive": is_pos,
                **f_sum,
            }
        )
    return folds, positive_folds


def _ensure_alpaca_equity_cache(
    symbol: str,
    cache_db: Path,
    start: datetime,
    end: datetime,
    refresh: bool = False,
) -> None:
    """Fetch 15m equity bars via AlpacaProvider into the symbol cache if missing or refreshed."""
    import sqlite3
    from fetch_multiasset_15m import fetch_symbol_alpaca, init_cache

    cache_db.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(cache_db))
    try:
        init_cache(conn)
        fetch_symbol_alpaca(conn, symbol, start, end, refresh=refresh)
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------
def run_symbol(
    symbol: str,
    cache_db: Path,
    balance: float,
    risk_percent: float,
    rr_multiple: float,
    long_only: bool,
    allow_concurrency: bool,
    risk_pips_override: Optional[float],
    max_bars: Optional[int],
    fetch_start: Optional[datetime] = None,
    fetch_end: Optional[datetime] = None,
    refresh_data: bool = False,
) -> Tuple[Dict[str, Any], SimResult, List[CandleCreate]]:
    config = get_asset_config(symbol)
    equity = is_equity(symbol)
    if equity and (not cache_db.exists() or refresh_data):
        end_dt = fetch_end or datetime.now(timezone.utc)
        start_dt = fetch_start or (end_dt - timedelta(days=5 * 365))
        _ensure_alpaca_equity_cache(symbol, cache_db, start_dt, end_dt, refresh=refresh_data)

    if not cache_db.exists():
        raise SystemExit(f"Cache not found: {cache_db}")

    raw = load_cached_bars(cache_db, symbol)
    forex = is_forex(symbol)
    bars = filter_symbol_candles(raw, symbol)
    if max_bars:
        bars = bars[-max_bars:]
    if len(bars) < WARMUP_BARS + 50:
        raise SystemExit(f"{symbol}: not enough open-market bars ({len(bars)}).")

    market_open = (
        is_us_equity_rth_open if equity else (is_fx_market_open if forex else None)
    )
    c1h = resample_ohlc(list(bars), "1h", calendar_aware=True, market_open=market_open)
    c4h = resample_ohlc(list(bars), "4h", calendar_aware=True, market_open=market_open)
    c1h_close = [c.timestamp + TF_1H for c in c1h]
    c4h_close = [c.timestamp + TF_4H for c in c4h]

    period_start = bars[0].timestamp
    period_end = bars[-1].timestamp + TF_15M
    span_days = (period_end - period_start).total_seconds() / 86400.0

    print(
        f"[{symbol}] {len(bars):,} open-market bars | {period_start:%Y-%m-%d} -> "
        f"{period_end:%Y-%m-%d} ({span_days / 365.25:.2f}y) | pip={config.pip_size} "
        f"| SL {config.min_sl_pips:g}-{config.max_sl_pips:g} pips",
        flush=True,
    )
    signals, counters = generate_signals(
        symbol, bars, c1h, c1h_close, c4h, c4h_close, long_only=long_only
    )
    print(
        f"[{symbol}] evaluated {counters['evaluated']:,} bars -> {len(signals):,} "
        f"long signals ({counters['errors']} errors, "
        f"{counters['sell_suppressed']} SELL suppressed)",
        flush=True,
    )

    sim = simulate(
        symbol=symbol,
        bars=bars,
        signals=signals,
        config=config,
        balance=balance,
        risk_percent=risk_percent,
        rr_multiple=rr_multiple,
        allow_concurrency=allow_concurrency,
        risk_pips_override=risk_pips_override,
    )
    sim.counters = counters
    summary = summarize(sim.trades, bars, balance, signal_count=len(signals))
    wf_folds, pos_folds = walk_forward_folds(sim.trades, bars, period_start, period_end, balance)

    bundle = {
        "symbol": symbol,
        "data_source": "alpaca" if equity else "twelvedata",
        "asset_config": {
            "pip_size": config.pip_size,
            "min_sl_pips": config.min_sl_pips,
            "max_sl_pips": config.max_sl_pips,
            "spread_pips": config.spread_pips,
            "contract_size": config.contract_size,
        },
        "period": {
            "start": period_start.isoformat(),
            "end": period_end.isoformat(),
            "years": round(span_days / 365.25, 2),
            "open_market_bars": len(bars),
            "active_weeks": summary["active_weeks"],
        },
        "signals": {
            "evaluated_bars": counters["evaluated"],
            "qualifying_long_signals": len(signals),
            "sell_suppressed": counters["sell_suppressed"],
            "errors": counters["errors"],
        },
        "execution": {
            "balance": balance,
            "risk_percent": risk_percent,
            "risk_usd": round(balance * risk_percent / 100.0, 2),
            "rr_multiple": rr_multiple,
            "single_slot": not allow_concurrency,
            "slot_skips": sim.slot_skips,
            "open_at_end": sim.open_at_end,
            "lot_scale_skips": sim.lot_scale_skips,
            "over_budget_trades": sim.over_budget_trades,
            "widened_to_floor": sim.widened_count,
            "clamped_to_cap": sim.capped_count,
        },
        "metrics": summary,
        "positive_folds": pos_folds,
        "walk_forward_5_folds": wf_folds,
        "per_year": per_year(sim.trades, balance),
        "hard_gates": gates(summary),
    }
    return bundle, sim, bars


def _fmt(value: Any, digits: int = 2) -> str:
    if value is None:
        return "n/a"
    if isinstance(value, float):
        return f"{value:,.{digits}f}"
    return str(value)


def format_report(bundles: Sequence[Dict[str, Any]], args: argparse.Namespace) -> str:
    lines: List[str] = []
    add = lines.append
    add("# SMC Long-Only — Track 1 Multi-Asset Validation")
    add("")
    add(
        f"**Account**: ${args.balance:,.2f} | **Risk/Trade**: {args.risk_percent:g}% "
        f"(${args.balance * args.risk_percent / 100.0:,.2f}) | "
        f"**RR**: {args.rr_multiple:g}R | **Single Slot**: "
        f"{'no' if args.allow_concurrency else 'yes'} | **Spread**: per-asset"
    )
    add("")
    add("## Headline comparison")
    add("")
    add(
        "| Asset | Period | Bars | Long Signals | **Signals/Week** | Trades | "
        "**Trades/Week** | Win Rate | Profit Factor | Expectancy (R) | Net P&L ($) | "
        "Max DD (%) | t-stat | 95% CI (R) | Gates |"
    )
    add(
        "| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: | :---: |"
    )
    for b in bundles:
        m = b["metrics"]
        p = b["period"]
        add(
            f"| **{b['symbol']}** | {p['start'][:10]} → {p['end'][:10]} ({p['years']:.2f}y) | "
            f"{p['open_market_bars']:,} | {b['signals']['qualifying_long_signals']:,} | "
            f"**{m['signals_per_week']:.2f}** | {m['n']:,} | **{m['trades_per_week']:.2f}** | "
            f"{m['win_rate']:.2f}% | {m['profit_factor']:.3f} | {m['expectancy_r']:+.4f}R | "
            f"${m['net_pnl_usd']:,.2f} | {m['max_dd_pct']:.2f}% | "
            f"{m['t_stat']:.3f} | [{m['ci_95_expectancy_r'][0]:+.4f}, "
            f"{m['ci_95_expectancy_r'][1]:+.4f}] | "
            f"{b['hard_gates']['passed']}/{b['hard_gates']['total']} |"
        )
    add("")
    add(
        "> **Signals/week** is the raw qualifying Long-Only setup frequency (the "
        "5-6/week target metric). **Trades/week** is what actually gets filled "
        "after the one-open-position slot cap and dedup, so it is always ≤ "
        "signals/week. Both use **active trading weeks** (distinct ISO weeks with "
        "bars), not calendar span, so holiday weeks do not dilute frequency."
    )
    add("")

    add("## Risk geometry & execution diagnostics")
    add("")
    add(
        "| Asset | pip | SL floor/cap (pips) | Avg SL | Median SL | Avg Lot | Avg Risk $ | "
        "Widened | Capped | Over-Budget | Slot Skips | Open @ End | TP / SL exits |"
    )
    add("| :--- | ---: | :---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: |")
    for b in bundles:
        m = b["metrics"]
        ac = b["asset_config"]
        ex = b["execution"]
        add(
            f"| {b['symbol']} | {ac['pip_size']} | {ac['min_sl_pips']:g}/{ac['max_sl_pips']:g} | "
            f"{m['avg_sl_pips']:.2f} | {m['median_sl_pips']:.2f} | {m['avg_lot']:.4f} | "
            f"${m['avg_risk_usd']:.2f} | {ex['widened_to_floor']} | {ex['clamped_to_cap']} | "
            f"{ex['over_budget_trades']:,} | {ex['slot_skips']:,} | {ex['open_at_end']} | "
            f"{m['tp_exits']} / {m['sl_exits']} |"
        )
    add("")
    add(
        "> **Over-Budget** counts trades where the broker *minimum* lot risks more "
        "than the configured budget. Gold uses the 100-oz `exness_standard_xauusd` "
        "profile (0.01 lot at a 20-point stop = $20, exactly on budget). FX uses "
        "`exness_micro_fx` (100,000 units, 0.001 lot step) because a standard 0.01 "
        "FX lot risks $150-250 at a 15-25 pip stop — 8-12x the $20 budget. "
        "Residual FX over-budget trades are the micro lot at the 25-pip cap "
        "(~$25), the broker's true floor."
    )
    add("")

    add("## 5-Fold Walk-Forward stability")
    add("")
    for b in bundles:
        add(f"### {b['symbol']} ({b['positive_folds']}/{len(b['walk_forward_5_folds'])} positive folds)")
        add("")
        add("| Fold | Window | Trades | Win % | PF | Expectancy (R) | Net P&L ($) | Max DD (%) | t-stat | Positive? |")
        add("| :---: | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: |")
        for f in b["walk_forward_5_folds"]:
            add(
                f"| {f['fold']} | {f['start']} → {f['end']} | {f['n']} | {f['win_rate']:.2f}% | "
                f"{f['profit_factor']:.3f} | {f['expectancy_r']:+.4f}R | ${f['net_pnl_usd']:,.2f} | "
                f"{f['max_dd_pct']:.2f}% | {f['t_stat']:.3f} | {'YES' if f['positive'] else 'NO'} |"
            )
        add("")

    add("## Per-year stability")
    add("")
    for b in bundles:
        add(f"### {b['symbol']}")
        add("")
        add("| Year | Trades | Win % | PF | Expectancy (R) | Net P&L ($) | Max DD (R) | t-stat |")
        add("| :---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
        for y in b["per_year"]:
            add(
                f"| {y['year']} | {y['n']} | {y['win_rate']:.2f}% | {y['profit_factor']:.3f} | "
                f"{y['expectancy_r']:+.4f}R | ${y['net_pnl_usd']:,.2f} | "
                f"{y['max_dd_r']:.2f}R | {y['t_stat']:.3f} |"
            )
        add("")

    add("## Hard gates")
    add("")
    add("| Asset | t-stat > 2.0 | CI lower > 0 | PF > 1.20 | Max DD < 20% | Expectancy > 0 | Verdict |")
    add("| :--- | :---: | :---: | :---: | :---: | :---: | :---: |")
    for b in bundles:
        g = b["hard_gates"]["gates"]
        add(
            f"| {b['symbol']} | {'PASS' if g['t_stat_gt_2_0'] else 'FAIL'} | "
            f"{'PASS' if g['ci_lower_gt_0'] else 'FAIL'} | "
            f"{'PASS' if g['profit_factor_gt_1_20'] else 'FAIL'} | "
            f"{'PASS' if g['max_dd_pct_lt_20'] else 'FAIL'} | "
            f"{'PASS' if g['expectancy_r_gt_0'] else 'FAIL'} | "
            f"{'PASS' if b['hard_gates']['all_passed'] else 'PARTIAL/FAIL'} |"
        )
    add("")
    return "\n".join(lines)


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--symbols", nargs="+", default=["XAU/USD", "EUR/USD", "USD/JPY"])
    p.add_argument("--balance", type=float, default=DEFAULT_BALANCE)
    p.add_argument("--risk-percent", type=float, default=DEFAULT_RISK_PERCENT)
    p.add_argument("--rr-multiple", type=float, default=float(settings.MIN_RR_TP1))
    p.add_argument("--allow-short", action="store_true", help="disable the Long-Only lock")
    p.add_argument("--allow-concurrency", action="store_true", help="no single-slot cap")
    p.add_argument(
        "--risk-pips",
        type=float,
        default=None,
        help="override SL distance in pips (sensitivity only)",
    )
    p.add_argument("--max-bars", type=int, default=None, help="smoke test on the last N bars")
    p.add_argument("--start", type=str, default=None, help="optional fetch start date YYYY-MM-DD (Alpaca equities)")
    p.add_argument("--end", type=str, default=None, help="optional fetch end date YYYY-MM-DD (Alpaca equities)")
    p.add_argument("--refresh-data", action="store_true", help="re-fetch data via provider before running")
    p.add_argument("--json-out", type=Path, default=REPO_ROOT / "reports" / "smc_multiasset_track1.json")
    p.add_argument("--md-out", type=Path, default=REPO_ROOT / "reports" / "smc_multiasset_track1_report.md")
    return p.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv)
    _quiet_strategy_logs()
    fetch_start = (
        datetime.strptime(args.start, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        if args.start
        else None
    )
    fetch_end = (
        datetime.strptime(args.end, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        if args.end
        else None
    )
    bundles: List[Dict[str, Any]] = []
    for symbol in args.symbols:
        bundle, sim, bars = run_symbol(
            symbol=symbol,
            cache_db=cache_path_for(symbol),
            balance=args.balance,
            risk_percent=args.risk_percent,
            rr_multiple=args.rr_multiple,
            long_only=not args.allow_short,
            allow_concurrency=args.allow_concurrency,
            risk_pips_override=args.risk_pips,
            max_bars=args.max_bars,
            fetch_start=fetch_start,
            fetch_end=fetch_end,
            refresh_data=args.refresh_data,
        )
        m = bundle["metrics"]
        print(
            f"[{symbol}] trades={m['n']:,} | {m['trades_per_week']:.2f}/week | "
            f"signals={m['signals_per_week']:.2f}/week | "
            f"WR={m['win_rate']:.2f}% | PF={m['profit_factor']:.3f} | "
            f"Exp={m['expectancy_r']:+.4f}R | Net=${m['net_pnl_usd']:,.2f} | "
            f"DD={m['max_dd_pct']:.2f}% | t={m['t_stat']:.3f}",
            flush=True,
        )
        bundle["trades"] = [
            {
                "decision_time": t.decision_time.isoformat(),
                "exit_time": t.exit_time.isoformat(),
                "direction": t.direction,
                "entry": t.entry,
                "stop_loss": t.stop_loss,
                "take_profit": t.take_profit,
                "sl_pips": t.sl_pips,
                "lot_size": t.lot_size,
                "risk_usd": t.risk_usd,
                "pnl_usd": t.pnl_usd,
                "r_multiple": t.r_multiple,
                "exit_reason": t.exit_reason,
                "sl_source": t.sl_source,
            }
            for t in sim.trades
        ]
        bundles.append(bundle)

    args.json_out.parent.mkdir(parents=True, exist_ok=True)
    args.json_out.write_text(json.dumps({"runs": bundles}, indent=2), encoding="utf-8")
    report = format_report(bundles, args)
    args.md_out.write_text(report, encoding="utf-8")
    print(f"Saved JSON: {args.json_out}")
    print(f"Saved MD  : {args.md_out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
