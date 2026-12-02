"""Live SMC Paper-Trading Monitoring Script (Gold-Only / XAU/USD).

Queries the paper-trading database for executed XAU/USD SMC trades over the last
30 / 60 / 90 days (plus all-time), computes rolling performance & drawdown
metrics, compares live metrics against backtested expectations, prints a
console report, and writes ``reports/live_smc_monitoring.json``.

Usage:
    cd server
    .\\.venv\\Scripts\\python.exe scripts/live_smc_monitor.py
"""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path
import sys
from typing import Any, Dict, List, Optional, Sequence

REPO_ROOT = Path(__file__).resolve().parents[2]
SERVER_ROOT = REPO_ROOT / "server"
SCRIPTS_ROOT = SERVER_ROOT / "scripts"
for _p in (str(SERVER_ROOT), str(SCRIPTS_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from app.core.config import ACTIVE_SYMBOLS, settings  # noqa: E402
from app.core.database import SessionLocal  # noqa: E402
from app.models.paper import PaperTrade, VirtualAccount  # noqa: E402
from app.services.market_data.symbols import UnknownSymbolError, normalize_symbol  # noqa: E402
from app.services.signals.risk_engine import MIN_SL_POINTS, RiskEngine  # noqa: E402
from replay_metrics import compute_core_metrics  # noqa: E402

DEFAULT_JSON_OUT = REPO_ROOT / "reports" / "live_smc_monitoring.json"
MONITORED_SYMBOL = "XAU/USD"
ROLLING_WINDOWS_DAYS = (30, 60, 90)
MIN_SAMPLE_FOR_VERDICT = 30

# Operational monitoring targets & 6.84y Live Dynamic-Buffered Gold Track 1 benchmark
BACKTEST_EXPECTATIONS: Dict[str, Any] = {
    "target_win_rate_pct": 45.0,
    "target_expectancy_r": 0.20,
    "breakeven_win_rate_at_3r_pct": 25.0,
    "live_dynamic_buffered_6_84y": {
        "n": 372,
        "win_rate_pct": 39.25,
        "expectancy_r": 0.2821,
        "pf_r": 1.480,
        "max_dd_pct": 12.45,
        "t_stat": 3.199,
        "day_cluster_95ci_r": [0.0994, 0.4590],
        "positive_folds": 5,
        "positive_years": 7,
    },
}


def _ensure_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def compute_window_metrics(
    closed_trades: Sequence[Dict[str, Any]],
    *,
    starting_equity: float,
    window_label: str,
) -> Dict[str, Any]:
    """Compute live rolling metrics & drawdowns for a slice of closed trades."""
    ordered = sorted(closed_trades, key=lambda t: t["exit_time"])
    n = len(ordered)
    if n == 0:
        return {
            "window": window_label,
            "trades": 0,
            "buy_trades": 0,
            "sell_trades": 0,
            "win_count": 0,
            "loss_count": 0,
            "win_rate_pct": 0.0,
            "avg_r": 0.0,
            "total_r": 0.0,
            "pf_r": 0.0,
            "pf_usd": 0.0,
            "net_pnl_usd": 0.0,
            "max_drawdown_usd": 0.0,
            "max_drawdown_pct": 0.0,
            "max_drawdown_r": 0.0,
            "current_drawdown_pct": 0.0,
            "vs_target_win_rate_delta_pct": None,
            "vs_target_expectancy_delta_r": None,
            "vs_backtest_win_rate_delta_pct": None,
            "vs_backtest_expectancy_delta_r": None,
            "status": "NO_TRADES",
        }

    rs = [float(t["return_r"]) for t in ordered]
    pnls = [float(t["realized_pnl"]) for t in ordered]
    exit_times = [t["exit_time"] for t in ordered]
    core = compute_core_metrics(rs, order=exit_times)

    gross_win_usd = sum(p for p in pnls if p > 0)
    gross_loss_usd = abs(sum(p for p in pnls if p <= 0))
    pf_usd = (
        gross_win_usd / gross_loss_usd
        if gross_loss_usd > 0
        else (999.0 if gross_win_usd > 0 else 0.0)
    )

    eq = float(starting_equity) if starting_equity > 0 else 1000.0
    peak_eq = eq
    max_dd_usd = 0.0
    max_dd_pct = 0.0
    for pnl in pnls:
        eq += pnl
        if eq > peak_eq:
            peak_eq = eq
        dd_usd = peak_eq - eq
        dd_pct = (100.0 * dd_usd / peak_eq) if peak_eq > 0 else 0.0
        if dd_usd > max_dd_usd:
            max_dd_usd = dd_usd
        if dd_pct > max_dd_pct:
            max_dd_pct = dd_pct
    current_dd_pct = (100.0 * (peak_eq - eq) / peak_eq) if peak_eq > 0 else 0.0

    wr = float(core["win_rate"] or 0.0)
    avg_r = float(core["avg_r"] or 0.0)
    pf_r_raw = core["profit_factor"]
    pf_r = float(pf_r_raw if pf_r_raw is not None and not math.isinf(pf_r_raw) else 999.0)

    target_wr = BACKTEST_EXPECTATIONS["target_win_rate_pct"]
    target_exp = BACKTEST_EXPECTATIONS["target_expectancy_r"]
    bt = BACKTEST_EXPECTATIONS["live_dynamic_buffered_6_84y"]

    if n < MIN_SAMPLE_FOR_VERDICT:
        status = "INSUFFICIENT_SAMPLE"
    elif avg_r >= target_exp and max_dd_pct < 25.0:
        status = "ON_TARGET"
    elif avg_r > 0.0 and max_dd_pct < 25.0:
        status = "WATCH_BELOW_TARGET"
    else:
        status = "ALERT_UNDERPERFORMING"

    return {
        "window": window_label,
        "trades": n,
        "buy_trades": sum(1 for t in ordered if t["direction"] == "BUY"),
        "sell_trades": sum(1 for t in ordered if t["direction"] == "SELL"),
        "win_count": int(core["win_count"]),
        "loss_count": int(core["loss_count"]),
        "win_rate_pct": round(wr, 2),
        "avg_r": round(avg_r, 4),
        "total_r": round(float(core["total_r"] or 0.0), 2),
        "pf_r": round(pf_r, 3),
        "pf_usd": round(pf_usd, 3),
        "net_pnl_usd": round(sum(pnls), 2),
        "max_drawdown_usd": round(max_dd_usd, 2),
        "max_drawdown_pct": round(max_dd_pct, 2),
        "max_drawdown_r": round(float(core["max_drawdown_r"] or 0.0), 2),
        "current_drawdown_pct": round(current_dd_pct, 2),
        "vs_target_win_rate_delta_pct": round(wr - target_wr, 2),
        "vs_target_expectancy_delta_r": round(avg_r - target_exp, 4),
        "vs_backtest_win_rate_delta_pct": round(wr - bt["win_rate_pct"], 2),
        "vs_backtest_expectancy_delta_r": round(avg_r - bt["expectancy_r"], 4),
        "status": status,
    }


def collect_live_smc_report(
    *,
    account_id: Optional[int] = None,
    as_of: Optional[datetime] = None,
    symbol: str = MONITORED_SYMBOL,
) -> Dict[str, Any]:
    """Query the live paper-trading DB for XAU/USD trades and compute 30/60/90d + all-time metrics."""
    now = _ensure_utc(as_of) or datetime.now(timezone.utc)
    try:
        target_symbol = normalize_symbol(symbol)
    except UnknownSymbolError:
        target_symbol = MONITORED_SYMBOL
    target_account_id = (
        int(account_id)
        if account_id is not None
        else int(settings.STRATEGY_ACCOUNT_IDS.get("SMC", 1))
    )

    db = SessionLocal()
    try:
        account = (
            db.query(VirtualAccount)
            .filter(VirtualAccount.id == target_account_id)
            .first()
        )
        trades = (
            db.query(PaperTrade)
            .filter(
                PaperTrade.account_id == target_account_id,
                PaperTrade.symbol == target_symbol,
            )
            .order_by(PaperTrade.opened_at.asc())
            .all()
        )
    finally:
        db.close()

    # Defensive guard: strictly enforce Gold-only portfolio tracking
    trades = [t for t in trades if t.symbol == target_symbol]

    initial_balance = float(account.initial_balance) if account else 1000.0
    current_balance = float(account.balance) if account else initial_balance
    current_equity = float(account.equity) if account else current_balance

    open_positions = [t for t in trades if t.status in ("OPEN", "PARTIALLY_CLOSED")]
    pending_orders = [t for t in trades if t.status == "PENDING"]
    closed_raw = [t for t in trades if t.status == "CLOSED"]

    closed_records: List[Dict[str, Any]] = []
    for t in closed_raw:
        exit_dt = _ensure_utc(t.closed_at) or _ensure_utc(t.opened_at) or now
        closed_records.append(
            {
                "id": t.id,
                "symbol": t.symbol,
                "direction": str(t.direction).upper(),
                "entry_price": float(t.entry_price),
                "exit_price": float(t.exit_price) if t.exit_price is not None else None,
                "stop_loss": float(t.stop_loss),
                "take_profit_1": float(t.take_profit_1),
                "lots": float(t.initial_position_size),
                "realized_pnl": float(t.realized_pnl),
                "return_r": float(t.return_r),
                "exit_reason": t.exit_reason,
                "opened_at": (_ensure_utc(t.opened_at) or exit_dt).isoformat(),
                "exit_time": exit_dt,
            }
        )

    windows: Dict[str, Any] = {}
    for days in ROLLING_WINDOWS_DAYS:
        cutoff = now - timedelta(days=days)
        prior_pnl = sum(
            r["realized_pnl"] for r in closed_records if r["exit_time"] < cutoff
        )
        window_start_eq = initial_balance + prior_pnl
        slice_trades = [r for r in closed_records if r["exit_time"] >= cutoff]
        windows[f"{days}d"] = compute_window_metrics(
            slice_trades,
            starting_equity=window_start_eq,
            window_label=f"Last {days}d",
        )

    windows["all_time"] = compute_window_metrics(
        closed_records,
        starting_equity=initial_balance,
        window_label="All Time",
    )

    min_sl, max_sl = RiskEngine._sl_distance_bounds(target_symbol)
    return {
        "generated_at_utc": now.isoformat(),
        "production_lock": {
            "strategy": "Strategy A (SMC Sniper)",
            "symbol": target_symbol,
            "active_symbols": list(ACTIVE_SYMBOLS),
            "smc_allow_short": bool(settings.SMC_ALLOW_SHORT),
            "min_sl_points": float(MIN_SL_POINTS),
            "max_sl_points": float(max_sl),
            "min_rr_tp1": float(settings.MIN_RR_TP1),
            "partial_close_at_tp1": bool(settings.PARTIAL_CLOSE_AT_TP1),
            "max_open_positions": int(settings.MAX_OPEN_POSITIONS),
            "broker_spec": settings.BROKER_SPEC,
        },
        "account": {
            "id": target_account_id,
            "name": account.name if account else "UNKNOWN",
            "initial_balance": round(initial_balance, 2),
            "balance": round(current_balance, 2),
            "equity": round(current_equity, 2),
            "open_positions_count": len(open_positions),
            "pending_orders_count": len(pending_orders),
        },
        "expectations": BACKTEST_EXPECTATIONS,
        "rolling_windows": windows,
        "recent_closed_trades": [
            {**{k: v for k, v in r.items() if k != "exit_time"}, "closed_at": r["exit_time"].isoformat()}
            for r in sorted(closed_records, key=lambda x: x["exit_time"], reverse=True)[:10]
        ],
    }


def format_console_report(report: Dict[str, Any]) -> str:
    """Format a human-readable console summary."""
    lock = report["production_lock"]
    acct = report["account"]
    exp = report["expectations"]
    bt = exp["live_dynamic_buffered_6_84y"]

    lines = [
        "=" * 106,
        f"LIVE SMC PAPER-TRADING MONITOR ({report['generated_at_utc'][:19]}Z)",
        f"Config Lock : {lock.get('symbol', MONITORED_SYMBOL)} Long-Only (SMC_ALLOW_SHORT={lock['smc_allow_short']}) | "
        f"SL={lock['min_sl_points']:g}-{lock['max_sl_points']:g}pts | "
        f"TP={lock['min_rr_tp1']:g}R (partial={lock['partial_close_at_tp1']}) | "
        f"MaxOpen={lock['max_open_positions']}",
        f"Account #{acct['id']} ({acct['name']}): Initial=${acct['initial_balance']:,.2f} | "
        f"Balance=${acct['balance']:,.2f} | Equity=${acct['equity']:,.2f} | "
        f"Open={acct['open_positions_count']} | Pending={acct['pending_orders_count']}",
        f"Expectations: Target WR={exp['target_win_rate_pct']:.1f}%, Target Exp>+{exp['target_expectancy_r']:.2f}R | "
        f"6.84y Dynamic Backtest: WR={bt['win_rate_pct']:.2f}%, Exp=+{bt['expectancy_r']:.4f}R, PF={bt['pf_r']:.3f}, MaxDD={bt['max_dd_pct']:.2f}%",
        "-" * 106,
        f"{'Window':<12} | {'Tr(B/S)':>9} | {'Win%':>6} | {'Avg R':>8} | {'Total R':>8} | "
        f"{'PF($)':>6} | {'Net PnL':>9} | {'MaxDD%':>7} | {'Status'}",
        "-" * 106,
    ]
    for key in ("30d", "60d", "90d", "all_time"):
        w = report["rolling_windows"][key]
        tr_bs = f"{w['trades']}({w['buy_trades']}/{w['sell_trades']})"
        lines.append(
            f"{w['window']:<12} | {tr_bs:>9} | {w['win_rate_pct']:>5.2f}% | "
            f"{w['avg_r']:>+7.4f}R | {w['total_r']:>+7.2f}R | {w['pf_usd']:>6.3f} | "
            f"${w['net_pnl_usd']:>+8.2f} | {w['max_drawdown_pct']:>6.2f}% | {w['status']}"
        )
    lines.append("=" * 106)
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Live SMC rolling paper-trading monitor.")
    parser.add_argument("--account-id", type=int, default=None, help="Virtual account ID (defaults to SMC account)")
    parser.add_argument("--json-out", type=Path, default=DEFAULT_JSON_OUT, help="Output JSON report path")
    args = parser.parse_args()

    report = collect_live_smc_report(account_id=args.account_id)
    print(format_console_report(report))

    args.json_out.parent.mkdir(parents=True, exist_ok=True)
    args.json_out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"Saved JSON report: {args.json_out}")


if __name__ == "__main__":
    main()
