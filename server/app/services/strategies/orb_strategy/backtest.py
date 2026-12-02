"""Track 1 Statistical Validation engine for the 5-Minute ORB strategy."""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any, Dict, List, Optional, Sequence, Tuple

from app.schemas.candle import CandleCreate
from app.schemas.signal import SignalDirection
from app.services.market_data.calendar import filter_symbol_candles
from app.services.paper_trading.broker_spec import get_broker_spec
from app.services.signals.asset_config import AssetConfig, get_asset_config
from app.services.strategies.orb_strategy.strategy import (
    NY_TZ,
    ORBConfig,
    ORBStrategy,
    TF_5M,
    compute_opening_ranges,
    compute_prior_daily_atr,
    compute_prior_daily_atr_from_daily_bars,
)


@dataclass
class ORBSignal:
    index: int
    decision_time: datetime
    session_date: date
    direction: str
    entry_price: float
    or_high: float
    or_low: float
    daily_atr_14: float
    sl_distance: float


@dataclass
class ORBTrade:
    symbol: str
    index: int
    decision_time: datetime
    entry_time: datetime
    exit_time: datetime
    exit_index: int
    session_date: str
    direction: str
    entry: float
    stop_loss: float
    sl_pips: float
    sl_distance: float
    daily_atr_14: float
    lot_size: float
    risk_usd: float
    pnl_usd: float
    r_multiple: float
    exit_reason: str

    @property
    def exit_day(self) -> str:
        return self.exit_time.strftime("%Y-%m-%d")


@dataclass
class ORBSimResult:
    symbol: str
    trades: List[ORBTrade] = field(default_factory=list)
    signals: int = 0
    same_bar_sl_exits: int = 0
    counters: Dict[str, int] = field(default_factory=dict)


def generate_orb_signals(
    symbol: str,
    bars_5m: Sequence[CandleCreate],
    orb_config: Optional[ORBConfig] = None,
    daily_bars: Optional[Any] = None,
) -> Tuple[List[ORBSignal], Dict[str, int]]:
    """Generate 5-minute ORB signals bar-by-bar with zero lookahead."""
    cfg = orb_config or ORBConfig()
    ranges = compute_opening_ranges(bars_5m, or_start_et=cfg.or_start_et)
    atr_map = (
        compute_prior_daily_atr_from_daily_bars(daily_bars, period=cfg.atr_period)
        if daily_bars is not None
        else compute_prior_daily_atr(bars_5m, period=cfg.atr_period)
    )

    or_end_m = cfg.or_end_et[0] * 60 + cfg.or_end_et[1]
    cutoff_m = cfg.entry_cutoff_et[0] * 60 + cfg.entry_cutoff_et[1]

    signals: List[ORBSignal] = []
    triggered_dates: set[date] = set()
    counters = {
        "evaluated": 0,
        "signals": 0,
        "buy_signals": 0,
        "sell_signals": 0,
        "doji_or_skipped": 0,
        "warmup_skipped": 0,
    }
    seen_doji: set[date] = set()
    seen_warmup: set[date] = set()

    for i, bar in enumerate(bars_5m):
        counters["evaluated"] += 1
        ny_dt = bar.timestamp.astimezone(NY_TZ)
        if ny_dt.weekday() >= 5:
            continue
        m = ny_dt.hour * 60 + ny_dt.minute
        if not (or_end_m <= m < cutoff_m):
            continue

        sess_date = ny_dt.date()
        if sess_date in triggered_dates:
            continue
        opening_range = ranges.get(sess_date)
        if opening_range is None:
            continue
        if opening_range.direction is None:
            seen_doji.add(sess_date)
            continue
        daily_atr = atr_map.get(sess_date)
        if daily_atr is None or daily_atr <= 0:
            seen_warmup.add(sess_date)
            continue

        triggered, raw_entry = ORBStrategy._is_breakout_bar(
            bar, opening_range, cfg.breakout_mode
        )
        if not triggered:
            continue

        triggered_dates.add(sess_date)
        sl_distance = round(cfg.atr_stop_fraction * daily_atr, 5)
        direction_str = opening_range.direction.value
        counters["signals"] += 1
        if direction_str == "BUY":
            counters["buy_signals"] += 1
        else:
            counters["sell_signals"] += 1

        signals.append(
            ORBSignal(
                index=i,
                decision_time=bar.timestamp + TF_5M,
                session_date=sess_date,
                direction=direction_str,
                entry_price=round(raw_entry, 5),
                or_high=opening_range.or_high,
                or_low=opening_range.or_low,
                daily_atr_14=daily_atr,
                sl_distance=sl_distance,
            )
        )

    counters["doji_or_skipped"] = len(seen_doji)
    counters["warmup_skipped"] = len(seen_warmup)
    return signals, counters


def simulate_orb(
    symbol: str,
    bars_5m: Sequence[CandleCreate],
    signals: Sequence[ORBSignal],
    balance: float = 2000.0,
    risk_percent: float = 1.0,
    asset_config: Optional[AssetConfig] = None,
    check_entry_bar_sl: bool = True,
) -> ORBSimResult:
    """Execute 5-minute ORB signals: 10% Daily ATR(14) SL, no TP, EOD exit at 16:00 ET."""
    ac = asset_config or get_asset_config(symbol)
    spec = get_broker_spec(symbol=symbol)
    contract = float(ac.contract_size)
    half_spread = 0.5 * ac.spread_price

    result = ORBSimResult(symbol=symbol, signals=len(signals))
    n = len(bars_5m)

    for sig in signals:
        is_buy = sig.direction == "BUY"
        entry = round(
            sig.entry_price + half_spread if is_buy else sig.entry_price - half_spread,
            5,
        )
        sl_distance = sig.sl_distance
        if sl_distance <= 0:
            continue

        sl = round(entry - sl_distance if is_buy else entry + sl_distance, 5)
        budget = balance * (risk_percent / 100.0)
        raw_lots = budget / (sl_distance * contract)
        floored = float(spec.floor_lots(Decimal(str(raw_lots))))
        lots = max(float(spec.min_lot), floored)

        exit_idx: Optional[int] = None
        exit_reason = ""
        exit_price = 0.0

        start_k = sig.index if check_entry_bar_sl else sig.index + 1
        last_session_bar = sig.index

        for k in range(start_k, n):
            bar = bars_5m[k]
            bar_ny = bar.timestamp.astimezone(NY_TZ)
            if bar_ny.date() != sig.session_date:
                # Session rolled over: exit at the final RTH bar of sig.session_date
                exit_idx = last_session_bar
                exit_reason = "EOD"
                exit_price = float(bars_5m[last_session_bar].close)
                break

            last_session_bar = k
            hit_sl = (bar.low <= sl) if is_buy else (bar.high >= sl)
            if hit_sl:
                exit_idx = k
                exit_reason = "SL"
                exit_price = sl
                if k == sig.index:
                    result.same_bar_sl_exits += 1
                break

            if (bar_ny.hour, bar_ny.minute) >= (15, 55):
                exit_idx = k
                exit_reason = "EOD"
                exit_price = float(bar.close)
                break

        if exit_idx is None:
            exit_idx = last_session_bar
            exit_reason = "EOD"
            exit_price = float(bars_5m[last_session_bar].close)

        price_points = (exit_price - entry) if is_buy else (entry - exit_price)
        net_points = price_points - half_spread
        r_mult = net_points / sl_distance
        usd_per_point = lots * contract
        pnl = net_points * usd_per_point
        risk_usd = sl_distance * usd_per_point

        result.trades.append(
            ORBTrade(
                symbol=symbol,
                index=sig.index,
                decision_time=sig.decision_time,
                entry_time=sig.decision_time,
                exit_time=bars_5m[exit_idx].timestamp + TF_5M,
                exit_index=exit_idx,
                session_date=sig.session_date.isoformat(),
                direction=sig.direction,
                entry=entry,
                stop_loss=sl,
                sl_pips=round(sl_distance / ac.pip_size, 2),
                sl_distance=sl_distance,
                daily_atr_14=round(sig.daily_atr_14, 4),
                lot_size=lots,
                risk_usd=round(risk_usd, 2),
                pnl_usd=round(pnl, 2),
                r_multiple=round(r_mult, 4),
                exit_reason=exit_reason,
            )
        )

    return result


def _t_stat(rs: Sequence[float]) -> float:
    if len(rs) < 2:
        return 0.0
    sd = statistics.stdev(rs)
    if sd <= 0:
        return 0.0
    return (sum(rs) / len(rs)) / (sd / math.sqrt(len(rs)))


def _equity_max_dd_pct(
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


def _annualized_sharpe(
    trades: Sequence[ORBTrade],
    bars_5m: Sequence[CandleCreate],
    initial_equity: float,
) -> float:
    """Compute annualized Sharpe ratio across all active NY trading days in the sample."""
    trading_days = sorted({b.timestamp.astimezone(NY_TZ).date().isoformat() for b in bars_5m})
    if len(trading_days) < 2 or not trades:
        return 0.0
    pnl_by_day: Dict[str, float] = {d: 0.0 for d in trading_days}
    for t in trades:
        pnl_by_day[t.session_date] = pnl_by_day.get(t.session_date, 0.0) + t.pnl_usd

    equity = initial_equity
    daily_returns: List[float] = []
    for d in trading_days:
        day_pnl = pnl_by_day[d]
        ret = day_pnl / equity if equity > 0 else 0.0
        daily_returns.append(ret)
        equity += day_pnl

    sd = statistics.stdev(daily_returns)
    if sd <= 0:
        return 0.0
    return (sum(daily_returns) / len(daily_returns)) / sd * math.sqrt(252.0)


def _day_cluster_bootstrap_ci(
    values: Sequence[float],
    clusters: Sequence[Any],
    resamples: int = 2000,
    seed: int = 12345,
) -> Tuple[float, float]:
    import random

    if not values or len(values) != len(clusters):
        return (0.0, 0.0)
    rng = random.Random(seed)
    by_cluster: Dict[Any, List[float]] = {}
    for v, c in zip(values, clusters):
        by_cluster.setdefault(c, []).append(float(v))
    keys = list(by_cluster)
    means: List[float] = []
    for _ in range(resamples):
        picked = [keys[rng.randrange(len(keys))] for _ in range(len(keys))]
        sample = [v for key in picked for v in by_cluster[key]]
        means.append(sum(sample) / len(sample))
    means.sort()
    return (
        round(means[int(0.025 * resamples)], 4),
        round(means[int(0.975 * resamples) - 1], 4),
    )


def summarize_orb_trades(
    trades: Sequence[ORBTrade],
    bars_5m: Sequence[CandleCreate],
    initial_equity: float,
    signal_count: int = 0,
) -> Dict[str, Any]:
    """Compute canonical Track 1 metrics + annualized Sharpe for ORB trades."""
    weeks = float(len({b.timestamp.isocalendar()[:2] for b in bars_5m}))
    n = len(trades)
    if n == 0:
        return {
            "n": 0,
            "active_weeks": round(weeks, 1),
            "signals_per_week": 0.0,
            "trades_per_week": 0.0,
            "win_rate": 0.0,
            "profit_factor": 0.0,
            "expectancy_r": 0.0,
            "expectancy_usd": 0.0,
            "total_r": 0.0,
            "net_pnl_usd": 0.0,
            "max_dd_pct": 0.0,
            "max_dd_r": 0.0,
            "sharpe_annualized": 0.0,
            "t_stat": 0.0,
            "ci_95_expectancy_r": [0.0, 0.0],
            "avg_sl_pips": 0.0,
            "avg_lot": 0.0,
            "avg_risk_usd": 0.0,
            "sl_exits": 0,
            "eod_exits": 0,
        }

    rs = [t.r_multiple for t in trades]
    pnls = [t.pnl_usd for t in trades]
    order = [t.exit_time for t in trades]
    ordered_rs = [r for _, r in sorted(zip(order, rs), key=lambda kv: kv[0])]

    cum_r = peak_r = max_dd_r = 0.0
    for r in ordered_rs:
        cum_r += r
        peak_r = max(peak_r, cum_r)
        max_dd_r = max(max_dd_r, peak_r - cum_r)

    wins_usd = [p for p in pnls if p > 0]
    losses_usd = [p for p in pnls if p <= 0]
    gross_profit = sum(wins_usd)
    gross_loss = abs(sum(losses_usd))
    pf = gross_profit / gross_loss if gross_loss > 0 else (999.0 if gross_profit else 0.0)
    ci_lo, ci_hi = _day_cluster_bootstrap_ci(rs, [t.exit_day for t in trades])

    return {
        "n": n,
        "active_weeks": round(weeks, 1),
        "signals_per_week": round(signal_count / weeks, 3) if weeks else 0.0,
        "trades_per_week": round(n / weeks, 3) if weeks else 0.0,
        "win_rate": round(100.0 * sum(1 for r in rs if r > 0) / n, 2),
        "profit_factor": round(pf, 3),
        "expectancy_r": round(sum(rs) / n, 4),
        "expectancy_usd": round(sum(pnls) / n, 2),
        "total_r": round(sum(rs), 2),
        "net_pnl_usd": round(sum(pnls), 2),
        "max_dd_pct": round(_equity_max_dd_pct(pnls, order, initial_equity), 2),
        "max_dd_r": round(max_dd_r, 2),
        "sharpe_annualized": round(_annualized_sharpe(trades, bars_5m, initial_equity), 3),
        "t_stat": round(_t_stat(rs), 3),
        "ci_95_expectancy_r": [ci_lo, ci_hi],
        "avg_sl_pips": round(sum(t.sl_pips for t in trades) / n, 2),
        "avg_lot": round(sum(t.lot_size for t in trades) / n, 2),
        "avg_risk_usd": round(sum(t.risk_usd for t in trades) / n, 2),
        "sl_exits": sum(1 for t in trades if t.exit_reason == "SL"),
        "eod_exits": sum(1 for t in trades if t.exit_reason == "EOD"),
    }


def evaluate_orb_gates(summary: Dict[str, Any]) -> Dict[str, Any]:
    checks = {
        "profit_factor_gt_1_20": summary["profit_factor"] > 1.20,
        "max_dd_pct_lt_20": summary["max_dd_pct"] < 20.0,
        "t_stat_gt_2_0": summary["t_stat"] > 2.0,
        "ci_lower_gt_0": summary["ci_95_expectancy_r"][0] > 0.0,
        "expectancy_r_gt_0": summary["expectancy_r"] > 0.0,
    }
    return {
        "gates": checks,
        "passed": sum(1 for v in checks.values() if v),
        "total": len(checks),
        "all_passed": all(checks.values()),
    }


def run_orb_track1(
    symbol: str,
    raw_bars_5m: Sequence[CandleCreate],
    balance: float = 2000.0,
    risk_percent: float = 1.0,
    breakout_mode: str = "stop_order",
    check_entry_bar_sl: bool = True,
    daily_bars: Optional[Any] = None,
) -> Dict[str, Any]:
    """Run full Track 1 validation suite for 5-Minute ORB over ``raw_bars_5m``."""
    ac = get_asset_config(symbol)
    bars = filter_symbol_candles(raw_bars_5m, symbol)
    orb_cfg = ORBConfig(breakout_mode=breakout_mode)
    signals, counters = generate_orb_signals(
        symbol=symbol, bars_5m=bars, orb_config=orb_cfg, daily_bars=daily_bars
    )
    sim = simulate_orb(
        symbol=symbol,
        bars_5m=bars,
        signals=signals,
        balance=balance,
        risk_percent=risk_percent,
        asset_config=ac,
        check_entry_bar_sl=check_entry_bar_sl,
    )

    period_start = bars[0].timestamp
    period_end = bars[-1].timestamp + TF_5M
    span_years = round((period_end - period_start).total_seconds() / (365.25 * 86400.0), 2)
    overall = summarize_orb_trades(sim.trades, bars, balance, signal_count=len(signals))

    # 5 sequential equal-time walk-forward folds
    total_span = (period_end - period_start).total_seconds()
    folds: List[Dict[str, Any]] = []
    positive_folds = 0
    for f in range(5):
        f_start = period_start + timedelta(seconds=total_span * (f / 5.0))
        f_end = period_start + timedelta(seconds=total_span * ((f + 1) / 5.0))
        f_trades = [
            t
            for t in sim.trades
            if (f_start <= t.decision_time < f_end) or (f == 4 and t.decision_time == f_end)
        ]
        f_bars = [
            b
            for b in bars
            if (f_start <= b.timestamp < f_end) or (f == 4 and b.timestamp == f_end)
        ]
        f_sum = summarize_orb_trades(f_trades, f_bars, balance)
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

    # Per-year breakdown
    years = sorted({t.decision_time.year for t in sim.trades})
    per_year = []
    for yr in years:
        y_trades = [t for t in sim.trades if t.decision_time.year == yr]
        y_bars = [b for b in bars if b.timestamp.year == yr]
        per_year.append({"year": yr, **summarize_orb_trades(y_trades, y_bars, balance)})

    # Direction split
    buy_sum = summarize_orb_trades(
        [t for t in sim.trades if t.direction == "BUY"], bars, balance
    )
    sell_sum = summarize_orb_trades(
        [t for t in sim.trades if t.direction == "SELL"], bars, balance
    )

    return {
        "symbol": symbol,
        "strategy": "Strategy B (5m ORB Paper - Zarattini, Barbon, Aziz 2024)",
        "breakout_mode": breakout_mode,
        "check_entry_bar_sl": check_entry_bar_sl,
        "asset_config": {
            "pip_size": ac.pip_size,
            "spread_pips": ac.spread_pips,
            "contract_size": ac.contract_size,
        },
        "period": {
            "start": period_start.isoformat(),
            "end": period_end.isoformat(),
            "years": span_years,
            "open_market_bars": len(bars),
            "active_weeks": overall["active_weeks"],
        },
        "signals": counters,
        "execution": {
            "balance": balance,
            "risk_percent": risk_percent,
            "risk_usd": round(balance * risk_percent / 100.0, 2),
            "same_bar_sl_exits": sim.same_bar_sl_exits,
        },
        "metrics": overall,
        "direction_split": {"BUY": buy_sum, "SELL": sell_sum},
        "positive_folds": positive_folds,
        "walk_forward_5_folds": folds,
        "per_year": per_year,
        "hard_gates": evaluate_orb_gates(overall),
    }
