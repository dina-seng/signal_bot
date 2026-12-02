"""Shadow evaluation gate for the pre-registered US100 N=5 ORB strategy."""

from __future__ import annotations

import argparse
import math
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import pandas as pd

SERVER_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = SERVER_ROOT.parent
if str(SERVER_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVER_ROOT))

from orb_us100.backtest import MetricSummary, compute_metric_summary  # noqa: E402
from orb_us100.params import load_preregistered_config  # noqa: E402

DEFAULT_SHADOW_LOG_PATH: Path = REPO_ROOT / "reports" / "orb_us100_shadow_log.csv"


@dataclass(frozen=True)
class ShadowEvaluation:
    trades: int
    shadow_days: int
    win_rate: float
    avg_R: float
    total_R: float
    profit_factor: float
    max_drawdown_R: float
    daily_t_stat: float
    decision: str  # INSUFFICIENT_SAMPLE | CANDIDATE_FOR_PAPER | ARCHIVE | CONTINUE_SHADOW
    rationale: str


def evaluate_shadow_log(
    log_path: Path = DEFAULT_SHADOW_LOG_PATH,
    min_trades: int = 30,
    min_pf_paper: float = 1.15,
    min_t_trending: float = 1.50,
) -> ShadowEvaluation:
    """Compute day-clustered shadow metrics and apply the graduation gate."""
    if not log_path.exists():
        return ShadowEvaluation(
            trades=0,
            shadow_days=0,
            win_rate=0.0,
            avg_R=0.0,
            total_R=0.0,
            profit_factor=0.0,
            max_drawdown_R=0.0,
            daily_t_stat=0.0,
            decision="INSUFFICIENT_SAMPLE",
            rationale=f"Shadow log not found at {log_path}; need >= {min_trades} shadow trades.",
        )

    df = pd.read_csv(log_path)
    if df.empty or "R" not in df.columns:
        return ShadowEvaluation(
            trades=0,
            shadow_days=0,
            win_rate=0.0,
            avg_R=0.0,
            total_R=0.0,
            profit_factor=0.0,
            max_drawdown_R=0.0,
            daily_t_stat=0.0,
            decision="INSUFFICIENT_SAMPLE",
            rationale=f"Shadow log has 0 trades; need >= {min_trades} shadow trades.",
        )

    df["R"] = pd.to_numeric(df["R"], errors="coerce")
    df = df.dropna(subset=["R"]).copy()
    if df.empty:
        return ShadowEvaluation(
            trades=0,
            shadow_days=0,
            win_rate=0.0,
            avg_R=0.0,
            total_R=0.0,
            profit_factor=0.0,
            max_drawdown_R=0.0,
            daily_t_stat=0.0,
            decision="INSUFFICIENT_SAMPLE",
            rationale=f"Shadow log has 0 valid trades; need >= {min_trades} shadow trades.",
        )

    trade_rs = df["R"].tolist()
    tm: MetricSummary = compute_metric_summary(trade_rs)

    # Day-clustered daily R series (sum R per date)
    daily_rs = df.groupby("date", sort=True)["R"].sum().tolist()
    dm: MetricSummary = compute_metric_summary(daily_rs)

    n = tm.count
    pf = tm.profit_factor
    daily_t = dm.t_stat

    if n < min_trades:
        decision = "INSUFFICIENT_SAMPLE"
        rationale = f"Only {n}/{min_trades} shadow trades collected; continue shadow tracking."
    elif pf < 1.0:
        decision = "ARCHIVE"
        rationale = f"Shadow PF={pf:.2f} < 1.00 after {n} trades; archive US100 ORB strategy."
    elif pf > min_pf_paper and daily_t >= min_t_trending:
        decision = "CANDIDATE_FOR_PAPER"
        rationale = (
            f"Gate passed: n={n} >= {min_trades}, PF={pf:.2f} > {min_pf_paper:.2f}, "
            f"daily t={daily_t:+.2f} >= {min_t_trending:.2f} (trending toward 2.0)."
        )
    else:
        decision = "CONTINUE_SHADOW"
        rationale = (
            f"Not yet graduated or archived: n={n}, PF={pf:.2f}, daily t={daily_t:+.2f}. "
            f"Continue forward shadow tracking."
        )

    return ShadowEvaluation(
        trades=n,
        shadow_days=len(daily_rs),
        win_rate=tm.win_rate,
        avg_R=tm.avg_R,
        total_R=tm.total_R,
        profit_factor=pf,
        max_drawdown_R=tm.max_drawdown_R,
        daily_t_stat=daily_t,
        decision=decision,
        rationale=rationale,
    )


def format_evaluation_summary(ev: ShadowEvaluation) -> str:
    prereg_date, params, _ = load_preregistered_config()
    pf_str = "inf" if not math.isfinite(ev.profit_factor) else f"{ev.profit_factor:.2f}"
    lines = [
        "=== US100 N=5 ORB Shadow Evaluation ===",
        f"Pre-registered Date : {prereg_date}",
        f"Locked Config       : or_minutes={params.or_minutes}, target_R={params.target_R}, stop_type={params.stop_type}, max_trades_per_day={params.max_trades_per_day}, rearm_required={params.rearm_required}, buffer_points={params.buffer_points}, delta={params.delta}",
        f"Trades (Shadow Days): {ev.trades} ({ev.shadow_days})",
        f"Win Rate            : {ev.win_rate * 100:.1f}%",
        f"Avg R / Total R     : {ev.avg_R:+.4f} / {ev.total_R:+.2f}",
        f"Profit Factor       : {pf_str}",
        f"Max Drawdown (R)    : {ev.max_drawdown_R:.2f}",
        f"Daily t-stat        : {ev.daily_t_stat:+.2f}",
        f"Gate Decision       : {ev.decision}",
        f"Rationale           : {ev.rationale}",
        "",
        "Limitation Note: Capital.com US100 history starts in Jan 2024 and lacks a 2022-style",
        "prolonged bear market. Shadow tracking eliminates post-hoc selection bias and tests",
        "forward robustness, but cannot compensate for missing historical bear-market regimes.",
    ]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate US100 ORB pre-registered shadow log.")
    parser.add_argument("--log-path", type=Path, default=DEFAULT_SHADOW_LOG_PATH)
    args = parser.parse_args()

    ev = evaluate_shadow_log(log_path=args.log_path)
    print(format_evaluation_summary(ev))


if __name__ == "__main__":
    main()
