"""Shadow-tracking runner for the pre-registered US100 N=5 ORB strategy.

Log-only + Shadow Telegram alert harness:
- Reads frozen parameters strictly from ``server/orb_us100/preregistered_config.yaml``
  (never accepts strategy parameter CLI overrides).
- Refreshes the local Capital.com MINUTE_5 cache (resumable).
- Evaluates only completed sessions strictly AFTER ``--since`` (default: 2026-12-03).
- Appends hypothetical trades idempotently to ``reports/orb_us100_shadow_log.csv``.
- Dispatches newly logged shadow trades via the existing Telegram client
  (marked clearly with "⚠️ SHADOW MODE - NO LIVE EXECUTION").
- Zero live execution, zero DB writes.
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

import pandas as pd

SERVER_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = SERVER_ROOT.parent
if str(SERVER_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVER_ROOT))

from app.core.logging import logger  # noqa: E402
from app.services.telegram.client import BaseTelegramClient  # noqa: E402
from orb_us100.bars import NY_TZ, compute_prior_daily_atr, prepare_cash_session_bars  # noqa: E402
from orb_us100.data import (  # noqa: E402
    CapitalComClient,
    default_cache_dir,
    download_history_resumable,
    load_cached_csv,
    load_capital_config,
)
from orb_us100.params import load_preregistered_config  # noqa: E402
from orb_us100.signal import dataframe_to_bar_views, evaluate_day  # noqa: E402
from orb_us100.simulate import TradeRecord  # noqa: E402
from orb_us100.telegram_alert import send_orb_shadow_trade_alert_sync  # noqa: E402

SHADOW_LOG_COLUMNS: List[str] = ["date", "side", "entry", "exit", "R", "exit_reason"]
DEFAULT_SHADOW_LOG_PATH: Path = REPO_ROOT / "reports" / "orb_us100_shadow_log.csv"


def _is_session_completed(sess_date: date, now_utc: datetime) -> bool:
    """True only after 16:00 ET on ``sess_date`` has elapsed."""
    session_close_et = datetime(sess_date.year, sess_date.month, sess_date.day, 16, 0, tzinfo=NY_TZ)
    return now_utc >= session_close_et.astimezone(timezone.utc)


def run_shadow_once(
    cache_path: Optional[Path] = None,
    log_path: Optional[Path] = None,
    config_path: Optional[Path] = None,
    since_date: Optional[date] = None,
    skip_download: bool = False,
    now_utc: Optional[datetime] = None,
    send_telegram: bool = True,
    telegram_client: Optional[BaseTelegramClient] = None,
) -> Dict[str, object]:
    """Execute one shadow-tracking update, append unseen trades, and send shadow alerts."""
    prereg_date, params, meta = load_preregistered_config(config_path=config_path)

    effective_since = since_date or prereg_date
    if effective_since < prereg_date:
        raise ValueError(
            f"--since ({effective_since}) cannot be earlier than preregistered_date ({prereg_date})."
        )

    resolved_cache = cache_path or (default_cache_dir() / "us100_minute_5.csv")
    resolved_log = log_path or DEFAULT_SHADOW_LOG_PATH
    ref_now_utc = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    epic = str(meta["epic"])

    if not skip_download:
        env_choice = os.getenv("CAP_ENV") or str(meta.get("env_default", "live"))
        cap_cfg = load_capital_config(env=env_choice)
        with CapitalComClient(cap_cfg) as client:
            client.authenticate()
            download_history_resumable(
                client=client,
                epic=epic,
                resolution=str(meta["resolution"]),
                cache_path=resolved_cache,
                end_utc=ref_now_utc,
            )

    raw_df = load_cached_csv(resolved_cache)
    if raw_df.empty:
        raise RuntimeError(f"Cache is empty or missing at {resolved_cache}")

    loaded = prepare_cash_session_bars(raw_df, spread_points=params.spread_points)
    bars = loaded.bars
    atr_map = compute_prior_daily_atr(bars, period=params.atr_period)

    resolved_log.parent.mkdir(parents=True, exist_ok=True)
    if resolved_log.exists():
        existing_log = pd.read_csv(resolved_log)
        if existing_log.empty:
            existing_log = pd.DataFrame(columns=SHADOW_LOG_COLUMNS)
    else:
        existing_log = pd.DataFrame(columns=SHADOW_LOG_COLUMNS)

    existing_keys = {
        (str(r["date"]), str(r["side"]), f"{float(r['entry']):.4f}", f"{float(r['exit']):.4f}")
        for _, r in existing_log.iterrows()
    }

    new_rows: List[Dict[str, object]] = []
    new_trades: List[TradeRecord] = []
    evaluated_dates: List[date] = []

    sorted_bars = bars.sort_values("timestamp", ascending=True)
    for sess_date, group in sorted_bars.groupby("session_date", sort=True):
        if sess_date <= effective_since:
            continue
        if not _is_session_completed(sess_date, ref_now_utc):
            continue
        prior_atr = atr_map.get(sess_date)
        if prior_atr is None:
            continue

        evaluated_dates.append(sess_date)
        views = dataframe_to_bar_views(group)
        day_res = evaluate_day(
            day_bars=views,
            prior_atr14=prior_atr,
            params=params,
            used_spread_fallback=loaded.used_spread_fallback,
        )
        for t in day_res.trades:
            row = {
                "date": t.session_date.isoformat(),
                "side": t.direction,
                "entry": round(t.entry_price, 4),
                "exit": round(t.exit_price, 4),
                "R": round(t.r_multiple, 6),
                "exit_reason": t.exit_reason,
            }
            key = (row["date"], row["side"], f"{row['entry']:.4f}", f"{row['exit']:.4f}")
            if key not in existing_keys:
                existing_keys.add(key)
                new_rows.append(row)
                new_trades.append(t)

    if new_rows:
        combined = pd.concat(
            [existing_log, pd.DataFrame(new_rows, columns=SHADOW_LOG_COLUMNS)],
            ignore_index=True,
        )
        combined = combined.sort_values("date", ascending=True).reset_index(drop=True)
    else:
        combined = (
            existing_log.loc[:, SHADOW_LOG_COLUMNS]
            if not existing_log.empty
            else pd.DataFrame(columns=SHADOW_LOG_COLUMNS)
        )

    tmp_path = resolved_log.with_suffix(".csv.tmp")
    combined.to_csv(tmp_path, index=False)
    tmp_path.replace(resolved_log)

    telegram_sent = 0
    if send_telegram and new_trades:
        for trade in new_trades:
            try:
                resp = send_orb_shadow_trade_alert_sync(
                    trade=trade,
                    epic=epic,
                    telegram_client=telegram_client,
                )
                if resp.success:
                    telegram_sent += 1
                else:
                    logger.warning(f"ORB shadow Telegram send failed: {resp.error}")
            except Exception as exc:
                logger.error(f"ORB shadow Telegram dispatch error: {exc}")

    return {
        "preregistered_date": prereg_date.isoformat(),
        "since_date": effective_since.isoformat(),
        "evaluated_sessions_after_since": len(evaluated_dates),
        "appended_trades": len(new_rows),
        "total_logged_trades": int(len(combined)),
        "telegram_alerts_sent": telegram_sent,
        "log_path": str(resolved_log),
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run pre-registered US100 ORB shadow tracker (frozen YAML config only)."
    )
    parser.add_argument(
        "--since",
        type=date.fromisoformat,
        default=None,
        help="Only evaluate completed sessions strictly after this YYYY-MM-DD date (default: preregistered_date 2026-12-03).",
    )
    parser.add_argument(
        "--skip-download",
        action="store_true",
        help="Use existing local cache without calling Capital.com API.",
    )
    parser.add_argument(
        "--no-telegram",
        action="store_true",
        help="Disable Telegram alert dispatch for this run.",
    )
    args = parser.parse_args()

    result = run_shadow_once(
        since_date=args.since,
        skip_download=args.skip_download,
        send_telegram=not args.no_telegram,
    )
    print("Shadow tracking run complete:")
    for k, v in result.items():
        print(f"  {k}: {v}")


if __name__ == "__main__":
    main()
