"""Run US100 ORB validation: 3-month sanity check followed by full walk-forward backtest."""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

SERVER_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = SERVER_ROOT.parent
if str(SERVER_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVER_ROOT))

from orb_us100.backtest import (  # noqa: E402
    format_walk_forward_report,
    run_backtest,
    run_walk_forward,
    write_report,
)
from orb_us100.bars import prepare_cash_session_bars  # noqa: E402
from orb_us100.data import (  # noqa: E402
    build_cache_summary,
    default_cache_dir,
    load_cached_csv,
)
from orb_us100.params import ORBParams  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="Run US100 ORB walk-forward backtest from local cache.")
    parser.add_argument(
        "--cache",
        type=Path,
        default=default_cache_dir() / "us100_minute_5.csv",
        help="Path to cached US100 MINUTE_5 CSV.",
    )
    parser.add_argument(
        "--env-used",
        default="live",
        help="Environment label recorded in the report (e.g. demo or live).",
    )
    parser.add_argument(
        "--report",
        type=Path,
        default=None,
        help="Output markdown report path (defaults to reports/orb_us100_backtest_<date>.md).",
    )
    args = parser.parse_args()

    raw_df = load_cached_csv(args.cache)
    if raw_df.empty:
        raise SystemExit(f"Cache is empty or missing at {args.cache}. Run python -m orb_us100.data first.")

    cache_summary = build_cache_summary(raw_df, epic="US100", resolution="MINUTE_5")
    print("Cache summary:", json.dumps(cache_summary, indent=2))

    # 1. Short 3-month sanity check first
    t0 = time.perf_counter()
    max_ts = raw_df["timestamp"].max()
    short_df = raw_df[raw_df["timestamp"] >= (max_ts - pd.Timedelta(days=90))].copy()
    short_loaded = prepare_cash_session_bars(short_df)
    short_res = run_backtest(
        short_loaded.bars,
        ORBParams(or_minutes=5, target_R=2.0, stop_type="range_opposite", max_trades_per_day=1),
        used_spread_fallback=short_loaded.used_spread_fallback,
    )
    print(
        f"3-month sanity check: {short_res.evaluated_days} days, "
        f"{short_res.trade_metrics.count} trades, "
        f"total_R={short_res.trade_metrics.total_R:+.2f}, "
        f"daily_t={short_res.daily_all_metrics.t_stat:+.2f} "
        f"in {time.perf_counter() - t0:.2f}s"
    )

    # 2. Full history walk-forward evaluation (drop incomplete in-progress session if < 30 bars)
    t1 = time.perf_counter()
    full_loaded = prepare_cash_session_bars(raw_df)
    last_date = full_loaded.bars["session_date"].max()
    last_count = int((full_loaded.bars["session_date"] == last_date).sum())
    if last_count < 30:
        trimmed_bars = full_loaded.bars[full_loaded.bars["session_date"] < last_date].reset_index(drop=True)
        full_loaded = type(full_loaded)(
            bars=trimmed_bars,
            has_bid_ask=full_loaded.has_bid_ask,
            used_spread_fallback=full_loaded.used_spread_fallback,
            rejected_rows=full_loaded.rejected_rows,
            total_raw_rows=full_loaded.total_raw_rows,
        )
    wf = run_walk_forward(full_loaded, train_fraction=0.60)
    print(
        f"Full walk-forward ({wf.combinations_tested} combos) completed in "
        f"{time.perf_counter() - t1:.2f}s"
    )
    print(
        f"Best Train ({wf.train_start}..{wf.train_end}): "
        f"{wf.best_params} -> total_R={wf.train_result.trade_metrics.total_R:+.2f}, "
        f"daily_t={wf.train_result.daily_all_metrics.t_stat:+.2f}"
    )
    print(
        f"Untouched OOS ({wf.oos_start}..{wf.oos_end}): "
        f"trades={wf.oos_result.trade_metrics.count}, "
        f"total_R={wf.oos_result.trade_metrics.total_R:+.2f}, "
        f"daily_t={wf.oos_result.daily_all_metrics.t_stat:+.2f}"
    )

    today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    report_path = args.report or (REPO_ROOT / "reports" / f"orb_us100_backtest_{today_str}.md")
    report_text = format_walk_forward_report(wf, cache_summary=cache_summary, env_used=args.env_used)
    write_report(report_text, report_path)
    print(f"Report written to {report_path}")


if __name__ == "__main__":
    import pandas as pd

    main()
