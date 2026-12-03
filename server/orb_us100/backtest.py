"""Backtest runner, walk-forward evaluation, metrics, and Markdown report writer."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

from orb_us100.bars import BarLoadResult, compute_prior_daily_atr
from orb_us100.params import ORBParams
from orb_us100.signal import DayEvaluationResult, dataframe_to_bar_views, evaluate_day
from orb_us100.simulate import TradeRecord


@dataclass(frozen=True)
class MetricSummary:
    count: int
    win_rate: float
    avg_R: float
    total_R: float
    profit_factor: float
    max_drawdown_R: float
    longest_losing_streak: int
    t_stat: float


@dataclass(frozen=True)
class BacktestResult:
    params: ORBParams
    start_date: Optional[date]
    end_date: Optional[date]
    evaluated_days: int
    traded_days: int
    skipped_days_by_reason: Dict[str, int]
    day_results: List[DayEvaluationResult]
    trades: List[TradeRecord]
    trade_metrics: MetricSummary
    daily_all_metrics: MetricSummary
    daily_active_metrics: MetricSummary
    by_trade_number: Dict[str, MetricSummary]
    by_exit_reason: Dict[str, MetricSummary]
    used_spread_fallback: bool


def compute_metric_summary(values: Sequence[float]) -> MetricSummary:
    """Compute core performance metrics in R for a sequence of R outcomes."""
    n = len(values)
    if n == 0:
        return MetricSummary(
            count=0,
            win_rate=0.0,
            avg_R=0.0,
            total_R=0.0,
            profit_factor=0.0,
            max_drawdown_R=0.0,
            longest_losing_streak=0,
            t_stat=0.0,
        )

    arr = np.asarray(values, dtype=np.float64)
    wins = int(np.sum(arr > 0))
    win_rate = wins / float(n)
    avg_r = float(np.mean(arr))
    total_r = float(np.sum(arr))

    gross_win = float(np.sum(arr[arr > 0]))
    gross_loss = float(np.abs(np.sum(arr[arr < 0])))
    if gross_loss > 0:
        pf = gross_win / gross_loss
    elif gross_win > 0:
        pf = float("inf")
    else:
        pf = 0.0

    # Max drawdown in R from cumulative equity curve starting at 0.0
    equity = 0.0
    peak = 0.0
    max_dd = 0.0
    cur_streak = 0
    longest_streak = 0
    for val in arr:
        equity += float(val)
        if equity > peak:
            peak = equity
        dd = peak - equity
        if dd > max_dd:
            max_dd = dd

        if val < 0:
            cur_streak += 1
            if cur_streak > longest_streak:
                longest_streak = cur_streak
        else:
            cur_streak = 0

    if n >= 2:
        std = float(np.std(arr, ddof=1))
        t_stat = (avg_r / (std / math.sqrt(n))) if std > 0 else 0.0
    else:
        t_stat = 0.0

    return MetricSummary(
        count=n,
        win_rate=win_rate,
        avg_R=avg_r,
        total_R=total_r,
        profit_factor=pf,
        max_drawdown_R=max_dd,
        longest_losing_streak=longest_streak,
        t_stat=t_stat,
    )


def _bucket_trade_num(num: int) -> str:
    if num == 1:
        return "1st"
    if num == 2:
        return "2nd"
    if num == 3:
        return "3rd"
    return "4th+"


def run_backtest(
    bars_df: pd.DataFrame,
    params: ORBParams,
    prior_atr_map: Optional[Dict[date, float]] = None,
    used_spread_fallback: bool = False,
    require_prior_atr: bool = True,
    allowed_dates: Optional[set[date]] = None,
    apply_us_calendar: bool = True,
) -> BacktestResult:
    """Run ORB backtest across cash-session bars grouped by session_date."""
    if bars_df is None or bars_df.empty:
        empty_m = compute_metric_summary([])
        return BacktestResult(
            params=params,
            start_date=None,
            end_date=None,
            evaluated_days=0,
            traded_days=0,
            skipped_days_by_reason={},
            day_results=[],
            trades=[],
            trade_metrics=empty_m,
            daily_all_metrics=empty_m,
            daily_active_metrics=empty_m,
            by_trade_number={},
            by_exit_reason={},
            used_spread_fallback=used_spread_fallback,
        )

    atr_lookup = (
        prior_atr_map
        if prior_atr_map is not None
        else compute_prior_daily_atr(
            bars_df,
            period=params.atr_period,
            exclude_us_holidays=apply_us_calendar,
        )
    )

    day_results: List[DayEvaluationResult] = []
    all_trades: List[TradeRecord] = []
    skipped_counts: Dict[str, int] = {}

    sorted_df = bars_df.sort_values("timestamp", ascending=True)
    for sess_date, group in sorted_df.groupby("session_date", sort=True):
        if allowed_dates is not None and sess_date not in allowed_dates:
            continue
        prior_atr = atr_lookup.get(sess_date)
        if require_prior_atr and prior_atr is None:
            continue

        day_bars = dataframe_to_bar_views(group)
        res = evaluate_day(
            day_bars=day_bars,
            prior_atr14=prior_atr,
            params=params,
            used_spread_fallback=used_spread_fallback,
            respect_us_calendar=apply_us_calendar,
        )
        day_results.append(res)
        if res.skipped_reason:
            skipped_counts[res.skipped_reason] = skipped_counts.get(res.skipped_reason, 0) + 1
        all_trades.extend(res.trades)

    trade_rs = [t.r_multiple for t in all_trades]
    daily_all_rs = [d.daily_R for d in day_results]
    daily_active_rs = [d.daily_R for d in day_results if d.trades]

    trade_num_groups: Dict[str, List[float]] = {"1st": [], "2nd": [], "3rd": [], "4th+": []}
    exit_reason_groups: Dict[str, List[float]] = {"STOP": [], "TARGET": [], "TIME_EXIT": []}
    for t in all_trades:
        trade_num_groups[_bucket_trade_num(t.trade_num_in_day)].append(t.r_multiple)
        exit_reason_groups.setdefault(t.exit_reason, []).append(t.r_multiple)

    by_trade_num = {k: compute_metric_summary(v) for k, v in trade_num_groups.items()}
    by_exit_reason = {k: compute_metric_summary(v) for k, v in exit_reason_groups.items()}

    return BacktestResult(
        params=params,
        start_date=day_results[0].session_date if day_results else None,
        end_date=day_results[-1].session_date if day_results else None,
        evaluated_days=len(day_results),
        traded_days=sum(1 for d in day_results if d.trades),
        skipped_days_by_reason=skipped_counts,
        day_results=day_results,
        trades=all_trades,
        trade_metrics=compute_metric_summary(trade_rs),
        daily_all_metrics=compute_metric_summary(daily_all_rs),
        daily_active_metrics=compute_metric_summary(daily_active_rs),
        by_trade_number=by_trade_num,
        by_exit_reason=by_exit_reason,
        used_spread_fallback=used_spread_fallback,
    )


def build_parameter_grid() -> List[ORBParams]:
    """Build a bounded <= 24 combination grid covering N, target_R, stop_type, max_trades_per_day."""
    grid: List[ORBParams] = []
    # 12 combos: N in {5, 15, 30} x target_R in {1, 2, 3, None}, range_opposite, max_trades=1
    for n in (5, 15, 30):
        for target_r in (1.0, 2.0, 3.0, None):
            grid.append(
                ORBParams(
                    or_minutes=n,
                    target_R=target_r,
                    stop_type="range_opposite",
                    max_trades_per_day=1,
                )
            )
    # 6 combos: N in {5, 15, 30} x target_R in {2.0, None}, range_mid, max_trades=1
    for n in (5, 15, 30):
        for target_r in (2.0, None):
            grid.append(
                ORBParams(
                    or_minutes=n,
                    target_R=target_r,
                    stop_type="range_mid",
                    max_trades_per_day=1,
                )
            )
    # 6 combos: multi-trade caps {2, 3, None} on N=5 (target_R=2.0 & None)
    for max_trades in (2, 3, None):
        for target_r in (2.0, None):
            grid.append(
                ORBParams(
                    or_minutes=5,
                    target_R=target_r,
                    stop_type="range_opposite",
                    max_trades_per_day=max_trades,
                )
            )
    assert len(grid) <= 24
    return grid


@dataclass(frozen=True)
class WalkForwardResult:
    train_start: date
    train_end: date
    oos_start: date
    oos_end: date
    combinations_tested: int
    best_params: ORBParams
    grid_train_results: List[BacktestResult]
    train_result: BacktestResult
    oos_result: BacktestResult
    filter_sensitivity: List[Tuple[str, BacktestResult, BacktestResult]]


def run_walk_forward(
    load_result: BarLoadResult,
    train_fraction: float = 0.60,
    grid: Optional[Sequence[ORBParams]] = None,
    min_train_trades: int = 30,
) -> WalkForwardResult:
    """Split sessions chronologically into Train and untouched OOS, select on Train, evaluate on OOS."""
    bars = load_result.bars
    if bars.empty:
        raise ValueError("Cannot run walk-forward on empty bars.")

    atr_map = compute_prior_daily_atr(bars, period=14)
    valid_dates = sorted(d for d in bars["session_date"].unique() if d in atr_map)
    if len(valid_dates) < 40:
        raise ValueError(f"Insufficient valid trading days ({len(valid_dates)}) for walk-forward.")

    split_idx = int(len(valid_dates) * train_fraction)
    split_idx = max(20, min(split_idx, len(valid_dates) - 20))
    train_dates = set(valid_dates[:split_idx])
    oos_dates = set(valid_dates[split_idx:])

    param_grid = list(grid) if grid is not None else build_parameter_grid()
    if len(param_grid) > 24:
        raise ValueError(f"Parameter grid exceeds 24 combinations ({len(param_grid)}).")

    train_results: List[BacktestResult] = []
    for p in param_grid:
        res = run_backtest(
            bars_df=bars,
            params=p,
            prior_atr_map=atr_map,
            used_spread_fallback=load_result.used_spread_fallback,
            require_prior_atr=True,
            allowed_dates=train_dates,
        )
        train_results.append(res)

    eligible = [r for r in train_results if r.trade_metrics.count >= min_train_trades]
    pool = eligible if eligible else train_results
    best_train = max(
        pool,
        key=lambda r: (
            r.daily_all_metrics.t_stat,
            r.trade_metrics.total_R,
            r.trade_metrics.profit_factor if math.isfinite(r.trade_metrics.profit_factor) else 999.0,
        ),
    )
    best_params = best_train.params

    # Evaluate winning parameters ONLY once on untouched OOS
    oos_result = run_backtest(
        bars_df=bars,
        params=best_params,
        prior_atr_map=atr_map,
        used_spread_fallback=load_result.used_spread_fallback,
        require_prior_atr=True,
        allowed_dates=oos_dates,
    )

    # One-at-a-time range_ratio skip filter sensitivity on best_params
    sensitivity: List[Tuple[str, BacktestResult, BacktestResult]] = []
    one_at_a_time_variants = [
        ("rho_min=0.05", ORBParams(**{**best_params.__dict__, "rho_min": 0.05})),
        ("rho_max=0.35", ORBParams(**{**best_params.__dict__, "rho_max": 0.35})),
    ]
    for label, variant_params in one_at_a_time_variants:
        tr_v = run_backtest(
            bars_df=bars,
            params=variant_params,
            prior_atr_map=atr_map,
            used_spread_fallback=load_result.used_spread_fallback,
            require_prior_atr=True,
            allowed_dates=train_dates,
        )
        oos_v = run_backtest(
            bars_df=bars,
            params=variant_params,
            prior_atr_map=atr_map,
            used_spread_fallback=load_result.used_spread_fallback,
            require_prior_atr=True,
            allowed_dates=oos_dates,
        )
        sensitivity.append((label, tr_v, oos_v))

    sorted_train_dates = sorted(train_dates)
    sorted_oos_dates = sorted(oos_dates)
    return WalkForwardResult(
        train_start=sorted_train_dates[0],
        train_end=sorted_train_dates[-1],
        oos_start=sorted_oos_dates[0],
        oos_end=sorted_oos_dates[-1],
        combinations_tested=len(param_grid),
        best_params=best_params,
        grid_train_results=train_results,
        train_result=best_train,
        oos_result=oos_result,
        filter_sensitivity=sensitivity,
    )


def _fmt_pf(pf: float) -> str:
    return "inf" if not math.isfinite(pf) else f"{pf:.2f}"


def _metrics_table_rows(title: str, res: BacktestResult) -> List[str]:
    tm = res.trade_metrics
    dm = res.daily_all_metrics
    da = res.daily_active_metrics
    return [
        f"### {title} ({res.start_date} to {res.end_date}, {res.evaluated_days} session days, {res.traded_days} traded days)",
        "",
        "| Scope | Count | Win Rate | Avg R | Total R | Profit Factor | Max DD (R) | Longest Losing Streak | t-stat |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        (
            f"| Per Trade | {tm.count} | {tm.win_rate * 100:.1f}% | {tm.avg_R:+.4f} | "
            f"{tm.total_R:+.2f} | {_fmt_pf(tm.profit_factor)} | {tm.max_drawdown_R:.2f} | "
            f"{tm.longest_losing_streak} | {tm.t_stat:+.2f} |"
        ),
        (
            f"| Per Day (All Sessions) | {dm.count} | {dm.win_rate * 100:.1f}% | {dm.avg_R:+.4f} | "
            f"{dm.total_R:+.2f} | {_fmt_pf(dm.profit_factor)} | {dm.max_drawdown_R:.2f} | "
            f"{dm.longest_losing_streak} | {dm.t_stat:+.2f} |"
        ),
        (
            f"| Per Day (Traded Days) | {da.count} | {da.win_rate * 100:.1f}% | {da.avg_R:+.4f} | "
            f"{da.total_R:+.2f} | {_fmt_pf(da.profit_factor)} | {da.max_drawdown_R:.2f} | "
            f"{da.longest_losing_streak} | {da.t_stat:+.2f} |"
        ),
        "",
        "**Breakdown by Trade Number Within Day:**",
        "",
        "| Trade # | Count | Win Rate | Avg R | Total R | Profit Factor |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
        *[
            (
                f"| {bucket} | {m.count} | {m.win_rate * 100:.1f}% | {m.avg_R:+.4f} | "
                f"{m.total_R:+.2f} | {_fmt_pf(m.profit_factor)} |"
            )
            for bucket, m in res.by_trade_number.items()
        ],
        "",
        "**Breakdown by Exit Reason:**",
        "",
        "| Exit Reason | Count | Win Rate | Avg R | Total R |",
        "| --- | ---: | ---: | ---: | ---: |",
        *[
            (
                f"| {reason} | {m.count} | {m.win_rate * 100:.1f}% | {m.avg_R:+.4f} | "
                f"{m.total_R:+.2f} |"
            )
            for reason, m in res.by_exit_reason.items()
        ],
        "",
    ]


def format_walk_forward_report(
    wf: WalkForwardResult,
    cache_summary: Dict[str, Any],
    env_used: str,
) -> str:
    p = wf.best_params
    lines: List[str] = [
        "# US100 Opening Range Breakout (ORB) Walk-Forward Backtest Report",
        "",
        "## 1. Data Coverage & Assumptions",
        f"- **Instrument / Epic:** `{cache_summary.get('epic', 'US100')}` (Capital.com `{env_used}` REST API, `MINUTE_5`)",
        f"- **Raw Cached Window (UTC):** `{cache_summary.get('start_utc')}` to `{cache_summary.get('end_utc')}` ({cache_summary.get('years')} years, {cache_summary.get('rows')} 5m bars)",
        f"- **Bid/Ask OHLC Present:** `{cache_summary.get('has_bid_ask')}` (spread fallback used: `{wf.train_result.used_spread_fallback}`, fallback spread: `{p.spread_points}` pts)",
        "- **Session Filter:** `09:30-16:00 America/New_York` (DST-safe via `zoneinfo`, weekdays only)",
        "- **Execution & Friction:** Signal evaluated strictly at bar close; fill at next bar open (`ask` for longs, `bid` for shorts); exits on adverse side (`bid` for longs, `ask` for shorts); stop-first tie-breaking if both stop and target touch in one bar; time exit at `15:55 ET` (or `last_bar - 5 min` on early-close days).",
        "- **Walk-Forward Split:**",
        f"  - **Train:** `{wf.train_start}` to `{wf.train_end}` ({wf.train_result.evaluated_days} trading days)",
        f"  - **Out-of-Sample (Untouched):** `{wf.oos_start}` to `{wf.oos_end}` ({wf.oos_result.evaluated_days} trading days)",
        "",
        "## 2. Parameters Tested",
        f"- **Combinations tested:** {wf.combinations_tested} (<= 24 limit)",
        "- **Axes covered:** `or_minutes` in `{5, 15, 30}`, `target_R` in `{1.0, 2.0, 3.0, None}`, `stop_type` in `{'range_opposite', 'range_mid'}`, `max_trades_per_day` in `{1, 2, 3, None}`",
        f"- **Selected Best Parameters (on Train by daily t-stat):** `or_minutes={p.or_minutes}`, `target_R={p.target_R}`, `stop_type={p.stop_type}`, `max_trades_per_day={p.max_trades_per_day}`, `rearm_required={p.rearm_required}`, `k_spread={p.k_spread}`, `delta={p.delta}`",
        "",
        "### Train Grid Summary (All Combinations Tested)",
        "",
        "| N | target_R | stop_type | max_trades | Trades | Win Rate | Total R | PF | Daily t-stat |",
        "| ---: | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]

    sorted_grid = sorted(
        wf.grid_train_results,
        key=lambda r: (r.daily_all_metrics.t_stat, r.trade_metrics.total_R),
        reverse=True,
    )
    for r in sorted_grid:
        rp = r.params
        tm = r.trade_metrics
        dm = r.daily_all_metrics
        lines.append(
            f"| {rp.or_minutes} | {rp.target_R} | {rp.stop_type} | {rp.max_trades_per_day} | "
            f"{tm.count} | {tm.win_rate * 100:.1f}% | {tm.total_R:+.2f} | "
            f"{_fmt_pf(tm.profit_factor)} | {dm.t_stat:+.2f} |"
        )
    lines.append("")

    lines.append("## 3. Train vs Out-of-Sample Results")
    lines.append("")
    lines.extend(_metrics_table_rows("Train Period (In-Sample Selected)", wf.train_result))
    lines.extend(_metrics_table_rows("Out-of-Sample Period (Untouched)", wf.oos_result))

    lines.append("## 4. Range-Ratio Skip Filter Sensitivity (One at a Time)")
    lines.append("")
    lines.append("| Filter | Train Trades | Train Total R | Train Daily t | OOS Trades | OOS Total R | OOS Daily t |")
    lines.append("| --- | ---: | ---: | ---: | ---: | ---: | ---: |")
    for label, tr_v, oos_v in wf.filter_sensitivity:
        lines.append(
            f"| {label} | {tr_v.trade_metrics.count} | {tr_v.trade_metrics.total_R:+.2f} | "
            f"{tr_v.daily_all_metrics.t_stat:+.2f} | {oos_v.trade_metrics.count} | "
            f"{oos_v.trade_metrics.total_R:+.2f} | {oos_v.daily_all_metrics.t_stat:+.2f} |"
        )
    lines.append("")

    lines.extend(
        [
            "## 5. Limitations & Notes",
            "- Capital.com US100 is a 24-hour CFD index quote rather than a primary Nasdaq cash exchange feed; US market holidays (when cash equities are closed) still produce CFD quotes unless filtered by a dedicated NYSE holiday calendar.",
            f"- Capital.com `MINUTE_5` historical depth covers `{cache_summary.get('years')} years` (`{cache_summary.get('start_utc')}` to `{cache_summary.get('end_utc')}`), which lacks a 2022-style prolonged bear market. Forward shadow tracking adds forward-robustness and eliminates selection bias, but cannot substitute for missing bear-regime history.",
            "- Backtest results are net of actual bar bid/ask spreads at fill/exit bars, before overnight financing (intraday flat by 15:55 ET).",
        ]
    )
    return "\n".join(lines) + "\n"


def write_report(report_text: str, output_path: Path) -> Path:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(report_text, encoding="utf-8")
    return output_path
