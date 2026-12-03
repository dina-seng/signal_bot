"""Run Track 1 Statistical Validation for QQQ 5-Minute ORB (Zarattini et al. 2024).

Fetches 5 years of 5-minute QQQ bars via ``AlpacaProvider`` into
``server/data/qqq_5m_orb_cache.sqlite3``, runs the exact 5-minute Opening Range
Breakout rules (09:30-09:35 ET Green/Red filter, breakout <= 11:30 ET, SL = 10%
of prior 14-day Daily ATR, no fixed TP, EOD exit at 16:00 ET), and writes the
Quantitative Performance Report.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

REPO_ROOT = Path(__file__).resolve().parents[2]
SERVER_ROOT = REPO_ROOT / "server"
for _p in (str(SERVER_ROOT), str(SERVER_ROOT / "research" / "archive")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from app.schemas.candle import CandleCreate  # noqa: E402
from app.services.market_data.alpaca_provider import AlpacaProvider  # noqa: E402
from app.services.strategies.orb_strategy.backtest import run_orb_track1  # noqa: E402

DEFAULT_CACHE_DB = SERVER_ROOT / "data" / "qqq_5m_orb_cache.sqlite3"
DEFAULT_DAILY_CACHE_DB = SERVER_ROOT / "data" / "qqq_1d_orb_cache.sqlite3"


def _fetch_timeframe_via_alpaca(
    timeframe: str,
    start: datetime,
    end: datetime,
    cache_path: Path,
    refresh: bool = False,
) -> List[CandleCreate]:
    """Load QQQ bars for ``timeframe`` from AlpacaProvider (cached locally in SQLite)."""
    from fetch_multiasset_15m import init_cache

    cache_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(cache_path))
    try:
        init_cache(conn)
        cnt = conn.execute("SELECT COUNT(*) FROM candles").fetchone()[0]
        if refresh or cnt == 0:
            df = AlpacaProvider().fetch_historical_bars("QQQ", timeframe, start, end)
            rows = [
                (
                    int(r.timestamp.timestamp()),
                    float(r.open),
                    float(r.high),
                    float(r.low),
                    float(r.close),
                    float(r.volume),
                )
                for r in df.itertuples(index=False)
            ]
            conn.executemany(
                "INSERT OR IGNORE INTO candles (ts, open, high, low, close, volume) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                rows,
            )
            conn.commit()
        db_rows = conn.execute(
            "SELECT ts, open, high, low, close, volume FROM candles ORDER BY ts"
        ).fetchall()
    finally:
        conn.close()

    out: List[CandleCreate] = []
    for ts, o, h, l, c, v in db_rows:
        if not (h >= max(o, c) and l <= min(o, c) and h >= l and min(o, h, l, c) > 0):
            continue
        out.append(
            CandleCreate(
                symbol="QQQ",
                timeframe=timeframe,
                timestamp=datetime.fromtimestamp(ts, tz=timezone.utc),
                open=float(o),
                high=float(h),
                low=float(l),
                close=float(c),
                volume=float(v),
                source="alpaca",
            )
        )
    return out


def fetch_qqq_5m_via_alpaca(
    start: datetime,
    end: datetime,
    cache_path: Path = DEFAULT_CACHE_DB,
    refresh: bool = False,
) -> List[CandleCreate]:
    """Load 5-minute QQQ bars from AlpacaProvider (cached locally in SQLite)."""
    return _fetch_timeframe_via_alpaca("5m", start, end, cache_path, refresh=refresh)


def fetch_qqq_1d_via_alpaca(
    start: datetime,
    end: datetime,
    cache_path: Path = DEFAULT_DAILY_CACHE_DB,
    refresh: bool = False,
) -> List[CandleCreate]:
    """Load Daily (1d) QQQ bars from AlpacaProvider for 14-day Daily ATR."""
    return _fetch_timeframe_via_alpaca("1d", start, end, cache_path, refresh=refresh)


def format_report(primary: Dict[str, Any], variants: Sequence[Dict[str, Any]]) -> str:
    lines: List[str] = []
    add = lines.append
    add("# QQQ 5-Minute ORB (Zarattini, Barbon, Aziz 2024) — Track 1 Validation")
    add("")
    add(
        "**Rules**: 09:30–09:35 ET first 5m candle | Green -> Long only / Red -> Short only | "
        "Breakout entry <= 11:30 ET | SL = 10% of Daily ATR(14) | No fixed TP, EOD exit 16:00 ET | "
        "**Data**: Alpaca (`SIP`, `SPLIT`-adjusted) | **Cost**: $0.02/sh round-trip (`ASSET_CONFIG['QQQ']`)"
    )
    add("")
    add("## Execution Sensitivity Comparison")
    add("")
    add(
        "| Model Variant | Trades | Win % | Profit Factor | Expectancy (R) | Net P&L ($) | "
        "Sharpe (Ann.) | Max DD (%) | t-stat | 95% CI (R) | Folds+ | Gates |"
    )
    add(
        "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: | :---: | :---: |"
    )
    for v in variants:
        m = v["metrics"]
        hg = v["hard_gates"]
        label = (
            "Paper Stop-Order (Entry-bar SL)"
            if v["breakout_mode"] == "stop_order" and v["check_entry_bar_sl"]
            else (
                "Paper Stop-Order (Next-bar SL)"
                if v["breakout_mode"] == "stop_order"
                else "5m Close Breakout"
            )
        )
        add(
            f"| **{label}** | {m['n']:,} | {m['win_rate']:.2f}% | **{m['profit_factor']:.3f}** | "
            f"{m['expectancy_r']:+.4f}R | ${m['net_pnl_usd']:,.2f} | **{m['sharpe_annualized']:.3f}** | "
            f"{m['max_dd_pct']:.2f}% | **{m['t_stat']:.3f}** | "
            f"[{m['ci_95_expectancy_r'][0]:+.4f}, {m['ci_95_expectancy_r'][1]:+.4f}] | "
            f"{v['positive_folds']}/5 | {hg['passed']}/{hg['total']} |"
        )
    add("")
    p = primary["period"]
    m = primary["metrics"]
    ex = primary["execution"]
    sg = primary["signals"]
    add("## Primary Model Details (`Paper Stop-Order, Conservative Entry-Bar SL`)")
    add("")
    add(
        f"- **Period**: `{p['start'][:10]}` → `{p['end'][:10]}` ({p['years']:.2f}y | "
        f"{p['open_market_bars']:,} RTH 5m bars | {p['active_weeks']:.0f} active weeks)"
    )
    add(
        f"- **Signals**: `{sg['signals']:,}` trades (`{sg['buy_signals']:,}` BUY / `{sg['sell_signals']:,}` SELL) | "
        f"`{sg['doji_or_skipped']}` doji OR days | `{sg['warmup_skipped']}` ATR warmup days"
    )
    add(
        f"- **Risk & Exits**: Avg SL `{m['avg_sl_pips']:.2f}` pips (`${m['avg_sl_pips'] * 0.01:.2f}`) | "
        f"Avg `{m['avg_lot']:.2f}` shares | Avg Risk `${m['avg_risk_usd']:.2f}` | "
        f"SL exits: `{m['sl_exits']:,}` (same-bar: `{ex['same_bar_sl_exits']}`) | EOD exits: `{m['eod_exits']:,}`"
    )
    add("")
    add("### Direction Split")
    add("")
    add("| Direction | Trades | Win % | PF | Expectancy (R) | Net P&L ($) | Max DD (%) | t-stat |")
    add("| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
    for side in ("BUY", "SELL"):
        ds = primary["direction_split"][side]
        add(
            f"| {side} | {ds['n']:,} | {ds['win_rate']:.2f}% | {ds['profit_factor']:.3f} | "
            f"{ds['expectancy_r']:+.4f}R | ${ds['net_pnl_usd']:,.2f} | {ds['max_dd_pct']:.2f}% | {ds['t_stat']:.3f} |"
        )
    add("")
    add(f"### 5-Fold Walk-Forward Stability ({primary['positive_folds']}/5 positive)")
    add("")
    add("| Fold | Window | Trades | Win % | PF | Expectancy (R) | Net P&L ($) | Sharpe | Max DD (%) | t-stat | Positive? |")
    add("| :---: | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: |")
    for f in primary["walk_forward_5_folds"]:
        add(
            f"| {f['fold']} | {f['start']} → {f['end']} | {f['n']} | {f['win_rate']:.2f}% | "
            f"{f['profit_factor']:.3f} | {f['expectancy_r']:+.4f}R | ${f['net_pnl_usd']:,.2f} | "
            f"{f['sharpe_annualized']:.3f} | {f['max_dd_pct']:.2f}% | {f['t_stat']:.3f} | "
            f"{'YES' if f['positive'] else 'NO'} |"
        )
    add("")
    add("### Per-Year Breakdown")
    add("")
    add("| Year | Trades | Win % | PF | Expectancy (R) | Net P&L ($) | Sharpe | Max DD (%) | t-stat |")
    add("| :---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
    for y in primary["per_year"]:
        add(
            f"| {y['year']} | {y['n']} | {y['win_rate']:.2f}% | {y['profit_factor']:.3f} | "
            f"{y['expectancy_r']:+.4f}R | ${y['net_pnl_usd']:,.2f} | {y['sharpe_annualized']:.3f} | "
            f"{y['max_dd_pct']:.2f}% | {y['t_stat']:.3f} |"
        )
    add("")
    add("### Hard Gates Evaluation")
    add("")
    g = primary["hard_gates"]["gates"]
    add("| Gate | Threshold | Actual | Status |")
    add("| :--- | :--- | ---: | :---: |")
    add(f"| Profit Factor | > 1.20 | {m['profit_factor']:.3f} | {'PASS' if g['profit_factor_gt_1_20'] else 'FAIL'} |")
    add(f"| Max Drawdown | < 20.0% | {m['max_dd_pct']:.2f}% | {'PASS' if g['max_dd_pct_lt_20'] else 'FAIL'} |")
    add(f"| t-statistic | > 2.00 | {m['t_stat']:.3f} | {'PASS' if g['t_stat_gt_2_0'] else 'FAIL'} |")
    add(f"| 95% CI Lower | > 0.00R | {m['ci_95_expectancy_r'][0]:+.4f}R | {'PASS' if g['ci_lower_gt_0'] else 'FAIL'} |")
    add(f"| Expectancy (R) | > 0.00R | {m['expectancy_r']:+.4f}R | {'PASS' if g['expectancy_r_gt_0'] else 'FAIL'} |")
    add("")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run QQQ 5m ORB Track 1 Validation.")
    parser.add_argument("--start", default="2021-12-01")
    parser.add_argument("--end", default="2026-12-02")
    parser.add_argument("--balance", type=float, default=2000.0)
    parser.add_argument("--risk-percent", type=float, default=1.0)
    parser.add_argument("--refresh-data", action="store_true")
    parser.add_argument("--json-out", type=Path, default=REPO_ROOT / "reports" / "qqq_orb_track1.json")
    parser.add_argument("--md-out", type=Path, default=REPO_ROOT / "reports" / "qqq_orb_track1_report.md")
    args = parser.parse_args()

    start_dt = datetime.strptime(args.start, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    end_dt = datetime.strptime(args.end, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    raw_bars = fetch_qqq_5m_via_alpaca(start_dt, end_dt, refresh=args.refresh_data)
    daily_bars = fetch_qqq_1d_via_alpaca(
        start_dt - timedelta(days=35), end_dt, refresh=args.refresh_data
    )

    variants = [
        run_orb_track1("QQQ", raw_bars, balance=args.balance, risk_percent=args.risk_percent, breakout_mode="stop_order", check_entry_bar_sl=True, daily_bars=daily_bars),
        run_orb_track1("QQQ", raw_bars, balance=args.balance, risk_percent=args.risk_percent, breakout_mode="stop_order", check_entry_bar_sl=False, daily_bars=daily_bars),
        run_orb_track1("QQQ", raw_bars, balance=args.balance, risk_percent=args.risk_percent, breakout_mode="close", check_entry_bar_sl=True, daily_bars=daily_bars),
    ]
    primary = variants[0]

    args.json_out.parent.mkdir(parents=True, exist_ok=True)
    args.json_out.write_text(
        json.dumps({"primary": primary, "variants": variants}, indent=2),
        encoding="utf-8",
    )
    args.md_out.write_text(format_report(primary, variants), encoding="utf-8")

    for v in variants:
        m = v["metrics"]
        print(
            f"[QQQ 5m ORB {v['breakout_mode']} entry_sl={v['check_entry_bar_sl']}] "
            f"n={m['n']} | WR={m['win_rate']:.2f}% | PF={m['profit_factor']:.3f} | "
            f"Exp={m['expectancy_r']:+.4f}R | Sharpe={m['sharpe_annualized']:.3f} | "
            f"DD={m['max_dd_pct']:.2f}% | t={m['t_stat']:.3f} | "
            f"CI={m['ci_95_expectancy_r']} | Folds={v['positive_folds']}/5 | "
            f"Gates={v['hard_gates']['passed']}/{v['hard_gates']['total']}",
            flush=True,
        )
    print(f"Saved JSON: {args.json_out}")
    print(f"Saved MD  : {args.md_out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
