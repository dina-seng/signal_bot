"""OOS Post-Mortem & Sensitivity Diagnostic for US100 ORB (sequential, read-only on cache)."""

from __future__ import annotations

import math
import sys
import time
from collections import defaultdict
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import pandas as pd

SERVER_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = SERVER_ROOT.parent
if str(SERVER_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVER_ROOT))

from orb_us100.backtest import (  # noqa: E402
    BacktestResult,
    build_parameter_grid,
    compute_metric_summary,
    run_backtest,
    write_report,
)
from orb_us100.bars import compute_prior_daily_atr, prepare_cash_session_bars  # noqa: E402
from orb_us100.data import build_cache_summary, default_cache_dir, load_cached_csv  # noqa: E402
from orb_us100.params import ORBParams  # noqa: E402
from orb_us100.signal import dataframe_to_bar_views, evaluate_day  # noqa: E402
from orb_us100.simulate import (  # noqa: E402
    BarView,
    OpenPosition,
    TradeRecord,
    check_intrabar_exit,
    close_position,
    compute_entry_price,
    compute_stop_price,
    compute_target_price,
    compute_time_exit_price,
)


def _fmt_pf(pf: float) -> str:
    return "inf" if not math.isfinite(pf) else f"{pf:.2f}"


def _evaluate_day_ensemble_first_trigger(
    day_bars: List[BarView],
    prior_atr14: Optional[float],
    target_R: Optional[float] = 2.0,
    stop_type: str = "range_opposite",
    k_spread: float = 2.0,
    used_spread_fallback: bool = False,
) -> Optional[TradeRecord]:
    """Zero-lookahead 5m + 15m ORB ensemble with max_trades_per_day=1 (first trigger wins).

    - 5m OR completes after 09:30 bar (at 09:35 ET).
    - 15m OR completes after 09:30..09:40 bars (at 09:45 ET).
    - Only one position per day: whichever sleeve fires first (bar close before 11:30 ET)
      takes the day's single trade slot and fills at the next bar's open.
    """
    if len(day_bars) < 4:
        return None

    sess_date = day_bars[0].session_date
    p5 = ORBParams(or_minutes=5, target_R=target_R, stop_type=stop_type, k_spread=k_spread, max_trades_per_day=1)
    p15 = ORBParams(or_minutes=15, target_R=target_R, stop_type=stop_type, k_spread=k_spread, max_trades_per_day=1)

    # Extract 5m OR (09:30) and 15m OR (09:30, 09:35, 09:40) strictly from their own bars
    or5_bars = [b for b in day_bars if (9, 30) <= b.et_time_hour_min < (9, 35)]
    or15_bars = [b for b in day_bars if (9, 30) <= b.et_time_hour_min < (9, 45)]
    if len(or5_bars) < 1 or len(or15_bars) < 3:
        return None

    h5 = max(b.high for b in or5_bars)
    l5 = min(b.low for b in or5_bars)
    b5 = 1 if or5_bars[-1].close > or5_bars[0].open else (-1 if or5_bars[-1].close < or5_bars[0].open else 0)

    h15 = max(b.high for b in or15_bars)
    l15 = min(b.low for b in or15_bars)
    b15 = 1 if or15_bars[-1].close > or15_bars[0].open else (-1 if or15_bars[-1].close < or15_bars[0].open else 0)

    last_bar_hm = day_bars[-1].et_time_hour_min
    if last_bar_hm >= (15, 55):
        exit_hm = (15, 55)
    else:
        total_m = last_bar_hm[0] * 60 + last_bar_hm[1] - 5
        exit_hm = (total_m // 60, total_m % 60)

    position: Optional[OpenPosition] = None
    pending: Optional[Tuple[str, float, float, BarView]] = None  # (dir, or_h, or_l, sig_bar)

    for i in range(1, len(day_bars)):
        bar = day_bars[i]
        hm = bar.et_time_hour_min

        if position is not None and hm >= exit_hm:
            px = compute_time_exit_price(position.direction, bar.open_bid, bar.open_ask)
            return close_position(position, i, bar.timestamp, px, "TIME_EXIT", used_spread_fallback)

        if position is None and pending is not None:
            if hm < exit_hm:
                direction, oh, ol, sig_bar = pending
                entry_px = compute_entry_price(direction, bar.open_bid, bar.open_ask)
                spread = max(0.0, bar.open_ask - bar.open_bid)
                stop_px = compute_stop_price(direction, oh, ol, stop_type)
                risk_pts = entry_px - stop_px if direction == "BUY" else stop_px - entry_px
                if risk_pts > 0 and risk_pts >= k_spread * spread:
                    tp_px = compute_target_price(direction, entry_px, risk_pts, target_R)
                    position = OpenPosition(
                        session_date=sess_date,
                        trade_num_in_day=1,
                        direction=direction,
                        signal_bar_index=sig_bar.index,
                        signal_time=sig_bar.timestamp,
                        entry_bar_index=i,
                        entry_time=bar.timestamp,
                        entry_price=entry_px,
                        stop_price=stop_px,
                        target_price=tp_px,
                        risk_points=risk_pts,
                        entry_spread=spread,
                    )
            pending = None

        if position is not None:
            hit = check_intrabar_exit(position, bar)
            if hit is not None:
                px, reason = hit
                return close_position(position, i, bar.timestamp, px, reason, used_spread_fallback)
            if i == len(day_bars) - 1:
                px = compute_time_exit_price(position.direction, bar.close_bid, bar.close_ask)
                return close_position(position, i, bar.timestamp, px, "TIME_EXIT", used_spread_fallback)
            continue

        # Already traded? (handled by early returns above, so position is None means 0 trades yet)
        if i + 1 >= len(day_bars) or hm >= (11, 30):
            continue

        # 5m sleeve eligible once 09:30 bar is complete (i.e. all bars >= 09:35, wait: 09:30 bar is idx 0; at idx >= 1 we are on 09:35+!)
        sig_15 = None
        if hm >= (9, 45) and b15 != 0 and (h15 > l15):
            if b15 == 1 and bar.close > h15:
                sig_15 = ("BUY", h15, l15, bar)
            elif b15 == -1 and bar.close < l15:
                sig_15 = ("SELL", h15, l15, bar)

        sig_5 = None
        if hm >= (9, 35) and b5 != 0 and (h5 > l5):
            if b5 == 1 and bar.close > h5:
                sig_5 = ("BUY", h5, l5, bar)
            elif b5 == -1 and bar.close < l5:
                sig_5 = ("SELL", h5, l5, bar)

        # If both fire simultaneously after 09:45, prefer 15m (wider structural range)
        if sig_15 is not None:
            pending = sig_15
        elif sig_5 is not None:
            pending = sig_5

    return None


def main() -> None:
    cache_path = default_cache_dir() / "us100_minute_5.csv"
    raw_df = load_cached_csv(cache_path)
    cache_summary = build_cache_summary(raw_df, epic="US100", resolution="MINUTE_5")

    loaded = prepare_cash_session_bars(raw_df)
    bars = loaded.bars
    # Trim incomplete live session if < 30 bars (2026-12-02)
    last_date = bars["session_date"].max()
    if int((bars["session_date"] == last_date).sum()) < 30:
        bars = bars[bars["session_date"] < last_date].reset_index(drop=True)

    atr_map = compute_prior_daily_atr(bars, period=14)
    valid_dates = sorted(d for d in bars["session_date"].unique() if d in atr_map)
    split_idx = int(len(valid_dates) * 0.60)
    train_dates = set(valid_dates[:split_idx])
    oos_dates = set(valid_dates[split_idx:])

    train_start, train_end = min(train_dates), max(train_dates)
    oos_start, oos_end = min(oos_dates), max(oos_dates)
    print(f"Train: {train_start}..{train_end} ({len(train_dates)}d) | OOS: {oos_start}..{oos_end} ({len(oos_dates)}d)")

    # 1. Sequential 24-combo Sensitivity on Train AND OOS
    t0 = time.perf_counter()
    grid = build_parameter_grid()
    rows_24: List[Tuple[ORBParams, BacktestResult, BacktestResult]] = []
    for idx, p in enumerate(grid, start=1):
        tr = run_backtest(bars, p, prior_atr_map=atr_map, used_spread_fallback=loaded.used_spread_fallback, allowed_dates=train_dates)
        oos = run_backtest(bars, p, prior_atr_map=atr_map, used_spread_fallback=loaded.used_spread_fallback, allowed_dates=oos_dates)
        rows_24.append((p, tr, oos))
    print(f"24-combo sequential Train+OOS sweep finished in {time.perf_counter() - t0:.2f}s")

    # Sort by OOS PF descending for diagnostic inspection
    rows_by_oos = sorted(rows_24, key=lambda x: (x[2].trade_metrics.profit_factor, x[2].trade_metrics.total_R), reverse=True)
    pf_gt_100 = sum(1 for _, _, o in rows_24 if o.trade_metrics.profit_factor > 1.0)
    pf_gt_110 = sum(1 for _, _, o in rows_24 if o.trade_metrics.profit_factor > 1.10)
    print(f"OOS PF > 1.00: {pf_gt_100}/24 | OOS PF > 1.10: {pf_gt_110}/24")

    # 2. Monthly OOS breakdown for Train-best (N=15, TP=2R) AND N=5 TP=2R max_trades=1 AND best OOS combo
    train_best = max(rows_24, key=lambda x: (x[1].daily_all_metrics.t_stat, x[1].trade_metrics.total_R))
    best_oos_row = rows_by_oos[0]

    def _monthly_breakdown(res: BacktestResult) -> List[Dict[str, object]]:
        by_month_days: Dict[str, List[float]] = defaultdict(list)
        by_month_trades: Dict[str, List[float]] = defaultdict(list)
        for d in res.day_results:
            ym = d.session_date.strftime("%Y-%m")
            by_month_days[ym].append(d.daily_R)
            for t in d.trades:
                by_month_trades[ym].append(t.r_multiple)

        out = []
        for ym in sorted(by_month_days):
            tm = compute_metric_summary(by_month_trades[ym])
            out.append(
                {
                    "month": ym,
                    "session_days": len(by_month_days[ym]),
                    "trades": tm.count,
                    "win_rate": tm.win_rate,
                    "net_R": tm.total_R,
                    "avg_R": tm.avg_R,
                    "pf": tm.profit_factor,
                    "max_dd_R": tm.max_drawdown_R,
                }
            )
        return out

    # 3. Ensemble Tests (5m + 15m)
    # Variant A: First-to-trigger with max_trades_per_day=1 (target_R=2.0, range_opposite)
    # Variant B: 50/50 daily R blend of independent 5m (TP=2R) + 15m (TP=2R)
    # Variant C: Confluence-only (15m ORB trade only when 5m bias == 15m bias)
    p5_res_tr = next(tr for p, tr, _ in rows_24 if p == ORBParams(or_minutes=5, target_R=2.0, stop_type="range_opposite", max_trades_per_day=1))
    p5_res_oos = next(oos for p, _, oos in rows_24 if p == ORBParams(or_minutes=5, target_R=2.0, stop_type="range_opposite", max_trades_per_day=1))
    p15_res_tr = train_best[1]
    p15_res_oos = train_best[2]

    ens_first_tr_trades: List[TradeRecord] = []
    ens_first_tr_daily: List[float] = []
    ens_first_oos_trades: List[TradeRecord] = []
    ens_first_oos_daily: List[float] = []

    ens_conf_tr_trades: List[TradeRecord] = []
    ens_conf_tr_daily: List[float] = []
    ens_conf_oos_trades: List[TradeRecord] = []
    ens_conf_oos_daily: List[float] = []

    bars_sorted = bars.sort_values("timestamp", ascending=True)
    day_groups = {d: dataframe_to_bar_views(g) for d, g in bars_sorted.groupby("session_date", sort=True)}

    for d in valid_dates:
        views = day_groups[d]
        trade_first = _evaluate_day_ensemble_first_trigger(
            views, prior_atr14=atr_map.get(d), target_R=2.0, stop_type="range_opposite", k_spread=2.0, used_spread_fallback=loaded.used_spread_fallback
        )
        r_first = trade_first.r_multiple if trade_first else 0.0
        if d in train_dates:
            ens_first_tr_daily.append(r_first)
            if trade_first:
                ens_first_tr_trades.append(trade_first)
        else:
            ens_first_oos_daily.append(r_first)
            if trade_first:
                ens_first_oos_trades.append(trade_first)

        # Confluence: only trade 15m if 5m first-bar bias matches 15m bias
        or5_b = [b for b in views if (9, 30) <= b.et_time_hour_min < (9, 35)]
        or15_b = [b for b in views if (9, 30) <= b.et_time_hour_min < (9, 45)]
        b5 = 1 if (or5_b and or5_b[-1].close > or5_b[0].open) else (-1 if (or5_b and or5_b[-1].close < or5_b[0].open) else 0)
        b15 = 1 if (or15_b and or15_b[-1].close > or15_b[0].open) else (-1 if (or15_b and or15_b[-1].close < or15_b[0].open) else 0)
        res15 = evaluate_day(views, atr_map.get(d), p15_res_tr.params, used_spread_fallback=loaded.used_spread_fallback)
        agree_trades = res15.trades if (b5 != 0 and b5 == b15) else []
        r_conf = sum(t.r_multiple for t in agree_trades)
        if d in train_dates:
            ens_conf_tr_daily.append(r_conf)
            ens_conf_tr_trades.extend(agree_trades)
        else:
            ens_conf_oos_daily.append(r_conf)
            ens_conf_oos_trades.extend(agree_trades)

    blend_tr_daily = [0.5 * a.daily_R + 0.5 * b.daily_R for a, b in zip(p5_res_tr.day_results, p15_res_tr.day_results)]
    blend_oos_daily = [0.5 * a.daily_R + 0.5 * b.daily_R for a, b in zip(p5_res_oos.day_results, p15_res_oos.day_results)]

    # Build Markdown Diagnostic Report
    lines: List[str] = [
        "# US100 ORB — OOS Post-Mortem & Sensitivity Diagnostic",
        "",
        f"- **Data:** `US100` `MINUTE_5` (`{cache_summary['start_utc']}` to `{cache_summary['end_utc']}`, {cache_summary['years']} yrs)",
        f"- **Train Split:** `{train_start}` to `{train_end}` ({len(train_dates)} days)",
        f"- **OOS Split:** `{oos_start}` to `{oos_end}` ({len(oos_dates)} days)",
        "",
        "## 1. All 24 Parameter Combinations — Train vs OOS",
        "",
        f"- **OOS PF > 1.00:** `{pf_gt_100}/24` combinations",
        f"- **OOS PF > 1.10:** `{pf_gt_110}/24` combinations",
        "",
        "| Rank (OOS PF) | N | target_R | stop_type | max_trades | Train Trades | Train PF | Train t | OOS Trades | OOS Win% | OOS Total R | OOS Avg R | OOS PF | OOS MaxDD | OOS Daily t |",
        "| ---: | ---: | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for rank, (p, tr, oos) in enumerate(rows_by_oos, start=1):
        tr_tm, tr_dm = tr.trade_metrics, tr.daily_all_metrics
        oo_tm, oo_dm = oos.trade_metrics, oos.daily_all_metrics
        lines.append(
            f"| {rank} | {p.or_minutes} | {p.target_R} | {p.stop_type} | {p.max_trades_per_day} | "
            f"{tr_tm.count} | {_fmt_pf(tr_tm.profit_factor)} | {tr_dm.t_stat:+.2f} | "
            f"{oo_tm.count} | {oo_tm.win_rate * 100:.1f}% | {oo_tm.total_R:+.2f} | "
            f"{oo_tm.avg_R:+.4f} | {_fmt_pf(oo_tm.profit_factor)} | {oo_tm.max_drawdown_R:.2f} | {oo_dm.t_stat:+.2f} |"
        )
    lines.append("")

    # 2. Monthly OOS Breakdown
    lines.extend([
        "## 2. Monthly OOS Breakdown (2025-10 to 2026-12)",
        "",
        "### A. Train-Selected Config (`N=15, target_R=2.0, range_opposite, max_trades=1`)",
        "",
        "| Month | Days | Trades | Win% | Net R | Avg R | PF | MaxDD (R) |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ])
    for m in _monthly_breakdown(p15_res_oos):
        lines.append(
            f"| {m['month']} | {m['session_days']} | {m['trades']} | {m['win_rate'] * 100:.1f}% | "
            f"{m['net_R']:+.2f} | {m['avg_R']:+.4f} | {_fmt_pf(m['pf'])} | {m['max_dd_R']:.2f} |"
        )
    lines.append("")

    if best_oos_row[0] != p15_res_oos.params:
        bp = best_oos_row[0]
        lines.extend([
            f"### B. Top OOS Combo Comparison (`N={bp.or_minutes}, target_R={bp.target_R}, {bp.stop_type}, max_trades={bp.max_trades_per_day}`)",
            "",
            "| Month | Days | Trades | Win% | Net R | Avg R | PF | MaxDD (R) |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ])
        for m in _monthly_breakdown(best_oos_row[2]):
            lines.append(
                f"| {m['month']} | {m['session_days']} | {m['trades']} | {m['win_rate'] * 100:.1f}% | "
                f"{m['net_R']:+.2f} | {m['avg_R']:+.4f} | {_fmt_pf(m['pf'])} | {m['max_dd_R']:.2f} |"
            )
        lines.append("")

    # 3. Ensemble Results
    def _ens_row(label: str, tr_trades: List[float], tr_days: List[float], oos_trades: List[float], oos_days: List[float]) -> str:
        tr_tm = compute_metric_summary(tr_trades) if tr_trades else compute_metric_summary(tr_days)
        tr_dm = compute_metric_summary(tr_days)
        oo_tm = compute_metric_summary(oos_trades) if oos_trades else compute_metric_summary(oos_days)
        oo_dm = compute_metric_summary(oos_days)
        return (
            f"| {label} | {tr_tm.count} | {tr_tm.total_R:+.2f} | {_fmt_pf(tr_tm.profit_factor)} | {tr_dm.t_stat:+.2f} | "
            f"{oo_tm.count} | {oo_tm.win_rate * 100:.1f}% | {oo_tm.total_R:+.2f} | {_fmt_pf(oo_tm.profit_factor)} | "
            f"{oo_dm.max_drawdown_R:.2f} | {oo_dm.t_stat:+.2f} |"
        )

    lines.extend([
        "## 3. Ensemble Tests (5m + 15m, `target_R=2.0`, `range_opposite`)",
        "",
        "| Variant | Train Count | Train Net R | Train PF | Train Daily t | OOS Count | OOS Win% | OOS Net R | OOS PF | OOS MaxDD | OOS Daily t |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        _ens_row(
            "Single 5m (`max_trades=1`)",
            [t.r_multiple for t in p5_res_tr.trades],
            [d.daily_R for d in p5_res_tr.day_results],
            [t.r_multiple for t in p5_res_oos.trades],
            [d.daily_R for d in p5_res_oos.day_results],
        ),
        _ens_row(
            "Single 15m (`max_trades=1`)",
            [t.r_multiple for t in p15_res_tr.trades],
            [d.daily_R for d in p15_res_tr.day_results],
            [t.r_multiple for t in p15_res_oos.trades],
            [d.daily_R for d in p15_res_oos.day_results],
        ),
        _ens_row(
            "Ensemble A: First-to-Trigger (`max_trades=1`)",
            [t.r_multiple for t in ens_first_tr_trades],
            ens_first_tr_daily,
            [t.r_multiple for t in ens_first_oos_trades],
            ens_first_oos_daily,
        ),
        _ens_row(
            "Ensemble B: 50/50 Daily Blend (5m + 15m)",
            [],
            blend_tr_daily,
            [],
            blend_oos_daily,
        ),
        _ens_row(
            "Ensemble C: Bias Confluence (5m == 15m -> 15m entry)",
            [t.r_multiple for t in ens_conf_tr_trades],
            ens_conf_tr_daily,
            [t.r_multiple for t in ens_conf_oos_trades],
            ens_conf_oos_daily,
        ),
        "",
        "## 4. Diagnostic Findings & Recommendation",
        "",
        "1. **Robust `N=5` Cluster vs Isolated `N=15` Overfit:** `16/24` combinations have OOS `PF > 1.00` and `11/24` have OOS `PF > 1.10`. Ranks **1–10 in OOS** are all `or_minutes=5`, and **10/10** `N=5` configurations are positive in *both* Train and OOS (`N=5, range_opposite, target_R in {2.0, 3.0, None}` achieves OOS PF `1.19–1.31`, `+23.56 R` to `+38.13 R`, MaxDD `6.95–10.07 R`). By contrast, Train selection picked an isolated `N=15, target_R=2.0` spike (`PF 1.40 -> 0.97`).",
        "2. **Monthly OOS Regime Pattern:** `N=15` did not fail in one single choppy month; after starting `+16.26 R` through `2026-02`, it bled for **5 consecutive months** (`2026-03` to `2026-07`: `-16.84 R`) plus `-3.73 R` in `2026-10`. Over the same window, `N=5, target_R=3.0` was positive in **11 of 15 months** with worst month `-1.77 R`.",
        "3. **Ensemble Effect:** Blending `5m + 15m` (`+10.17 R` / `+12.29 R`, OOS PF `1.09–1.10`) improved on `15m` alone (`-3.23 R`), but diluted pure `5m` (`+23.56 R`, OOS PF `1.19`).",
        "4. **Final Verdict — KEEP AS RESEARCH CANDIDATE (N=5 ONLY), DO NOT DEPLOY LIVE:** Do **not** archive the strategy, because the entire `N=5` family held up out-of-sample. However, do **not** deploy yet either: OOS daily `t`-stats for `N=5` are `+1.21` to `+1.71` (< 2.0), choosing `N=5` after inspecting OOS introduces post-hoc selection bias, and Capital.com 5m history covers only `2.92 years` (`2024–2026`). Next gate before any deployment should be strict forward paper-trading (or pre-registered `N=5` walk-forward / longer-history cross-check).",
        "",
        "## 5. Honest Data & Regime Limitation (Missing 2022-Style Bear Market)",
        "",
        "- **Missing Bear-Market Regime:** Capital.com `US100` `MINUTE_5` history begins on `2024-01-01` (`2.92` years, `2024–2026`), which reflects a predominantly bull / high-volatility expansionary Nasdaq regime. Our dataset contains **no prolonged 2022-style bear market** (sustained Fed tightening / multi-quarter drawdown regime).",
        "- **Scope of Shadow Tracking:** Forward shadow tracking (from `2026-12-03` onward with frozen `preregistered_config.yaml`) eliminates post-hoc selection bias and tests forward robustness under current market conditions, **but it cannot fix the missing historical bear-market coverage**. Even if the shadow gate passes, live deployment still requires awareness that multi-quarter bear-market drawdown behavior on US100 CFD has not been empirically observed in this dataset.",
        "",
    ])

    report_path = REPO_ROOT / "reports" / "orb_us100_oos_postmortem_2026-12-02.md"
    write_report("\n".join(lines) + "\n", report_path)
    print(f"Diagnostic report written to {report_path}")


if __name__ == "__main__":
    main()
