"""[LEGACY / ARCHIVED] DB-backed shadow-tracking runner for the pre-registered US100 N=5 ORB strategy.

DEPRECATED FOR LIVE DEPLOYMENT: US100 5m ORB has been promoted to live Paper Trading
inside ``trade-api``'s APScheduler (``app.services.signals.orb_service.ORBService``).
This standalone one-shot script is archived under ``server/research/archive/`` and
must ONLY be invoked as a Cron job / CLI script, never as a Render Web Service.

Log-only + Shadow Telegram alert harness (Render Cron & DB-backed):
- Reads frozen parameters strictly from ``server/orb_us100/preregistered_config.yaml``
  (never accepts strategy parameter CLI overrides).
- Fetches completed Capital.com MINUTE_5 bars directly into ``orb_shadow_bars``
  (or ingests a local cache CSV when explicitly provided).
- Evaluates only completed sessions strictly AFTER ``--since`` (default: 2026-12-03).
- Persists hypothetical shadow trades idempotently into ``orb_shadow_trades``.
- Dispatches newly recorded shadow trades via the existing Telegram client
  (marked clearly with "⚠️ SHADOW MODE - NO LIVE EXECUTION") and records ``telegram_sent``.
- Zero live execution, zero writes to SMC tables (signals, paper_trades, virtual_accounts).
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd
from sqlalchemy import func
from sqlalchemy.orm import Session

SERVER_ROOT = Path(__file__).resolve().parents[2]
REPO_ROOT = SERVER_ROOT.parent
if str(SERVER_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVER_ROOT))

import app.core.database as db_core  # noqa: E402
from app.core.logging import logger  # noqa: E402
from app.models.orb_shadow import OrbShadowBar, OrbShadowTrade  # noqa: E402
from app.services.telegram.client import BaseTelegramClient  # noqa: E402
from orb_us100.bars import (  # noqa: E402
    compute_prior_daily_atr,
    format_quality_diagnostics,
    prepare_cash_session_bars,
)
from orb_us100.calendar import is_session_completed_et  # noqa: E402
from orb_us100.data import (  # noqa: E402
    CHUNK_DAYS_M5,
    RAW_CACHE_COLUMNS,
    CapitalComClient,
    default_cache_dir,
    download_history_resumable,
    ensure_utc_datetime,
    filter_completed_candles,
    load_cached_csv,
    load_capital_config,
    prices_to_dataframe,
    resolution_timedelta,
)
from orb_us100.params import load_preregistered_config  # noqa: E402
from orb_us100.signal import dataframe_to_bar_views, evaluate_day  # noqa: E402
from orb_us100.simulate import TradeRecord  # noqa: E402
from orb_us100.telegram_alert import send_orb_shadow_trade_alert_sync  # noqa: E402

SHADOW_LOG_COLUMNS: List[str] = ["date", "side", "entry", "exit", "R", "exit_reason"]
DEFAULT_SHADOW_LOG_PATH: Path = REPO_ROOT / "reports" / "orb_us100_shadow_log.csv"
DEFAULT_DB_BOOTSTRAP_DAYS = 45
WARMUP_LOAD_DAYS = 90


def _is_session_completed(sess_date: date, now_utc: datetime) -> bool:
    """True only after the US equity cash session close (16:00 ET or 13:00 ET early close)."""
    return is_session_completed_et(sess_date, now_utc)


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _upsert_orb_shadow_bars(
    db: Session,
    bars_df: pd.DataFrame,
    *,
    epic: str,
    resolution: str,
    capital_env: str,
) -> int:
    """Idempotently insert unseen completed OHLC bid/ask bars into ``orb_shadow_bars``."""
    if bars_df is None or bars_df.empty:
        return 0

    work = bars_df.copy()
    work["timestamp"] = pd.to_datetime(work["timestamp"], utc=True, errors="coerce")
    ohlc_cols = list(RAW_CACHE_COLUMNS[1:9])
    for col in ohlc_cols:
        work[col] = pd.to_numeric(work[col], errors="coerce")
    if "volume" not in work.columns:
        work["volume"] = 0.0
    else:
        work["volume"] = pd.to_numeric(work["volume"], errors="coerce").fillna(0.0)

    work = work.dropna(subset=["timestamp", *ohlc_cols])
    if work.empty:
        return 0

    work = (
        work.drop_duplicates(subset=["timestamp"], keep="last")
        .sort_values("timestamp", ascending=True)
        .reset_index(drop=True)
    )

    min_ts = _as_utc(work["timestamp"].min().to_pydatetime())
    max_ts = _as_utc(work["timestamp"].max().to_pydatetime())

    existing_rows = (
        db.query(OrbShadowBar.timestamp)
        .filter(
            OrbShadowBar.epic == epic,
            OrbShadowBar.resolution == resolution,
            OrbShadowBar.timestamp >= min_ts,
            OrbShadowBar.timestamp <= max_ts,
        )
        .all()
    )
    existing_ts = {_as_utc(r[0]) for r in existing_rows if r[0] is not None}

    inserted = 0
    for row in work.itertuples(index=False):
        ts_utc = _as_utc(row.timestamp.to_pydatetime())
        if ts_utc in existing_ts:
            continue

        open_mid = (float(row.open_bid) + float(row.open_ask)) / 2.0
        high_mid = (float(row.high_bid) + float(row.high_ask)) / 2.0
        low_mid = (float(row.low_bid) + float(row.low_ask)) / 2.0
        close_mid = (float(row.close_bid) + float(row.close_ask)) / 2.0

        db.add(
            OrbShadowBar(
                epic=epic,
                resolution=resolution,
                timestamp=ts_utc,
                open_bid=float(row.open_bid),
                high_bid=float(row.high_bid),
                low_bid=float(row.low_bid),
                close_bid=float(row.close_bid),
                open_ask=float(row.open_ask),
                high_ask=float(row.high_ask),
                low_ask=float(row.low_ask),
                close_ask=float(row.close_ask),
                open=open_mid,
                high=high_mid,
                low=low_mid,
                close=close_mid,
                volume=float(row.volume or 0.0),
                capital_env=capital_env,
                data_quality_status="VALID",
            )
        )
        existing_ts.add(ts_utc)
        inserted += 1

    if inserted:
        db.commit()
    return inserted


def _update_bar_quality_statuses(
    db: Session,
    *,
    epic: str,
    resolution: str,
    loaded: Any,
) -> None:
    """Persist quarantined/repaired status tags onto matching ``orb_shadow_bars`` rows."""
    status_by_ts: Dict[datetime, str] = {}
    for rec in getattr(loaded, "repaired_records", ()):
        status_by_ts[_as_utc(rec.timestamp)] = rec.status
    for rec in getattr(loaded, "quarantined_records", ()):
        status_by_ts[_as_utc(rec.timestamp)] = rec.status

    if not status_by_ts:
        return

    min_ts = min(status_by_ts)
    max_ts = max(status_by_ts)
    rows = (
        db.query(OrbShadowBar)
        .filter(
            OrbShadowBar.epic == epic,
            OrbShadowBar.resolution == resolution,
            OrbShadowBar.timestamp >= min_ts,
            OrbShadowBar.timestamp <= max_ts,
        )
        .all()
    )
    dirty = False
    for row in rows:
        target_status = status_by_ts.get(_as_utc(row.timestamp))
        if target_status and row.data_quality_status != target_status:
            row.data_quality_status = target_status
            dirty = True
    if dirty:
        db.commit()


def _load_bars_df_from_db(
    db: Session,
    *,
    epic: str,
    resolution: str,
    since_ts: Optional[datetime] = None,
) -> pd.DataFrame:
    """Load persisted completed bars from ``orb_shadow_bars`` into a raw OHLC DataFrame."""
    query = db.query(OrbShadowBar).filter(
        OrbShadowBar.epic == epic,
        OrbShadowBar.resolution == resolution,
    )
    if since_ts is not None:
        query = query.filter(OrbShadowBar.timestamp >= _as_utc(since_ts))
    rows = query.order_by(OrbShadowBar.timestamp.asc()).all()
    if not rows:
        return pd.DataFrame(columns=RAW_CACHE_COLUMNS)

    records = [
        {
            "timestamp": _as_utc(r.timestamp),
            "open_bid": float(r.open_bid),
            "high_bid": float(r.high_bid),
            "low_bid": float(r.low_bid),
            "close_bid": float(r.close_bid),
            "open_ask": float(r.open_ask),
            "high_ask": float(r.high_ask),
            "low_ask": float(r.low_ask),
            "close_ask": float(r.close_ask),
            "volume": float(r.volume or 0.0),
        }
        for r in rows
    ]
    df = pd.DataFrame(records, columns=RAW_CACHE_COLUMNS)
    df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True)
    return df


def _sync_bars_from_capital_to_db(
    db: Session,
    *,
    client: CapitalComClient,
    epic: str,
    resolution: str,
    end_utc: datetime,
    capital_env: str,
    bootstrap_days: int = DEFAULT_DB_BOOTSTRAP_DAYS,
) -> int:
    """Fetch completed bars directly from Capital.com API into ``orb_shadow_bars``."""
    candle_delta = resolution_timedelta(resolution)
    min_max = (
        db.query(
            func.min(OrbShadowBar.timestamp),
            func.max(OrbShadowBar.timestamp),
        )
        .filter(
            OrbShadowBar.epic == epic,
            OrbShadowBar.resolution == resolution,
        )
        .one()
    )
    db_min_ts, db_max_ts = min_max[0], min_max[1]
    bootstrap_start = end_utc - timedelta(days=bootstrap_days)

    windows: List[Tuple[datetime, datetime]] = []
    if db_max_ts is None or db_min_ts is None:
        windows.append((bootstrap_start, end_utc))
    else:
        min_utc = _as_utc(db_min_ts)
        max_utc = _as_utc(db_max_ts)
        if min_utc > bootstrap_start + timedelta(days=5):
            windows.append((bootstrap_start, min_utc + candle_delta))
        fwd_start = max_utc - candle_delta
        if fwd_start < end_utc:
            windows.append((fwd_start, end_utc))

    total_upserted = 0
    chunk_span = timedelta(days=CHUNK_DAYS_M5 if resolution == "MINUTE_5" else 180)

    for win_start, win_end in windows:
        cursor = win_start
        while cursor < win_end:
            chunk_end = min(cursor + chunk_span, win_end)
            prices = client.fetch_prices(epic, resolution, cursor, chunk_end)
            if prices:
                chunk_df = prices_to_dataframe(prices)
                completed_df, _ = filter_completed_candles(
                    chunk_df, resolution=resolution, now_utc=end_utc
                )
                if not completed_df.empty:
                    total_upserted += _upsert_orb_shadow_bars(
                        db,
                        completed_df,
                        epic=epic,
                        resolution=resolution,
                        capital_env=capital_env,
                    )
            cursor = chunk_end

    return total_upserted


def _export_trades_csv(db: Session, *, epic: str, log_path: Path) -> None:
    """Optional compatibility CSV mirror when a caller explicitly passes ``log_path``."""
    rows = (
        db.query(OrbShadowTrade)
        .filter(OrbShadowTrade.epic == epic)
        .order_by(OrbShadowTrade.session_date.asc(), OrbShadowTrade.trade_num_in_day.asc())
        .all()
    )
    records = [
        {
            "date": r.session_date.isoformat(),
            "side": r.direction,
            "entry": float(r.entry_price),
            "exit": float(r.exit_price),
            "R": float(r.r_multiple),
            "exit_reason": r.exit_reason,
        }
        for r in rows
    ]
    out_df = (
        pd.DataFrame(records, columns=SHADOW_LOG_COLUMNS)
        if records
        else pd.DataFrame(columns=SHADOW_LOG_COLUMNS)
    )
    log_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = log_path.with_suffix(".csv.tmp")
    out_df.to_csv(tmp_path, index=False)
    tmp_path.replace(log_path)


def run_shadow_once(
    cache_path: Optional[Path] = None,
    log_path: Optional[Path] = None,
    config_path: Optional[Path] = None,
    since_date: Optional[date] = None,
    skip_download: bool = False,
    now_utc: Optional[datetime] = None,
    send_telegram: bool = True,
    telegram_client: Optional[BaseTelegramClient] = None,
    db: Optional[Session] = None,
) -> Dict[str, object]:
    """Execute one DB-backed shadow-tracking update, persist unseen trades, and alert."""
    prereg_date, params, meta = load_preregistered_config(config_path=config_path)

    effective_since = since_date or prereg_date
    if effective_since < prereg_date:
        raise ValueError(
            f"--since ({effective_since}) cannot be earlier than preregistered_date ({prereg_date})."
        )

    ref_now_utc = ensure_utc_datetime(now_utc) if now_utc is not None else datetime.now(timezone.utc)
    epic = str(meta["epic"])
    resolution = str(meta["resolution"])
    env_choice = str(meta.get("env_default", "live"))

    owns_session = db is None
    if owns_session:
        db_core.init_db()
        session: Session = db_core.SessionLocal()
    else:
        session = db

    try:
        bars_upserted = 0
        capital_env = env_choice

        if not skip_download:
            cap_cfg = load_capital_config(env=env_choice)
            capital_env = cap_cfg.env
            with CapitalComClient(cap_cfg) as client:
                client.authenticate()
                if cache_path is not None:
                    download_history_resumable(
                        client=client,
                        epic=epic,
                        resolution=resolution,
                        cache_path=cache_path,
                        end_utc=ref_now_utc,
                    )
                    csv_df = load_cached_csv(cache_path)
                    completed_df, _ = filter_completed_candles(
                        csv_df, resolution=resolution, now_utc=ref_now_utc
                    )
                    bars_upserted += _upsert_orb_shadow_bars(
                        session,
                        completed_df,
                        epic=epic,
                        resolution=resolution,
                        capital_env=capital_env,
                    )
                else:
                    bars_upserted += _sync_bars_from_capital_to_db(
                        session,
                        client=client,
                        epic=epic,
                        resolution=resolution,
                        end_utc=ref_now_utc,
                        capital_env=capital_env,
                    )
        else:
            fallback_cache = cache_path or (default_cache_dir() / "us100_minute_5.csv")
            if cache_path is not None or fallback_cache.exists():
                csv_df = load_cached_csv(fallback_cache)
                completed_df, _ = filter_completed_candles(
                    csv_df, resolution=resolution, now_utc=ref_now_utc
                )
                if not completed_df.empty:
                    bars_upserted += _upsert_orb_shadow_bars(
                        session,
                        completed_df,
                        epic=epic,
                        resolution=resolution,
                        capital_env=capital_env,
                    )

        warmup_floor = datetime.combine(
            effective_since - timedelta(days=WARMUP_LOAD_DAYS),
            time(0, 0),
            tzinfo=timezone.utc,
        )
        raw_df = _load_bars_df_from_db(
            session,
            epic=epic,
            resolution=resolution,
            since_ts=warmup_floor,
        )
        if raw_df.empty:
            raise RuntimeError(f"No completed ORB shadow bars found in DB for {epic} [{resolution}].")

        loaded = prepare_cash_session_bars(
            raw_df,
            spread_points=params.spread_points,
            apply_us_calendar=True,
            or_minutes=params.or_minutes,
        )
        _update_bar_quality_statuses(
            session,
            epic=epic,
            resolution=resolution,
            loaded=loaded,
        )

        bars = loaded.bars
        atr_map = compute_prior_daily_atr(
            bars,
            period=params.atr_period,
            exclude_us_holidays=True,
        )
        quality_diag = format_quality_diagnostics(loaded)

        existing_rows = (
            session.query(OrbShadowTrade)
            .filter(OrbShadowTrade.epic == epic)
            .all()
        )
        existing_keys = {
            (r.session_date, int(r.trade_num_in_day))
            for r in existing_rows
        }

        new_trade_pairs: List[Tuple[TradeRecord, OrbShadowTrade]] = []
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
            or_high = (
                round(float(day_res.opening_range.or_high), 4)
                if day_res.opening_range is not None
                else None
            )
            or_low = (
                round(float(day_res.opening_range.or_low), 4)
                if day_res.opening_range is not None
                else None
            )

            for t in day_res.trades:
                key = (t.session_date, int(t.trade_num_in_day))
                if key in existing_keys:
                    continue
                existing_keys.add(key)

                trade_row = OrbShadowTrade(
                    epic=epic,
                    strategy="US100 5m ORB",
                    timeframe="5m",
                    mode="SHADOW",
                    session_date=t.session_date,
                    trade_num_in_day=int(t.trade_num_in_day),
                    direction=t.direction,
                    signal_time=_as_utc(t.signal_time),
                    entry_time=_as_utc(t.entry_time),
                    exit_time=_as_utc(t.exit_time),
                    entry_price=round(float(t.entry_price), 4),
                    exit_price=round(float(t.exit_price), 4),
                    stop_price=round(float(t.stop_price), 4),
                    target_price=(
                        round(float(t.target_price), 4)
                        if t.target_price is not None
                        else None
                    ),
                    risk_points=round(float(t.risk_points), 4),
                    pnl_points=round(float(t.pnl_points), 4),
                    r_multiple=round(float(t.r_multiple), 6),
                    exit_reason=t.exit_reason,
                    entry_spread=round(float(t.entry_spread), 4),
                    or_high=or_high,
                    or_low=or_low,
                    capital_env=capital_env,
                    preregistered_date=prereg_date,
                    telegram_sent=False,
                )
                session.add(trade_row)
                new_trade_pairs.append((t, trade_row))

        if new_trade_pairs:
            session.commit()

        if log_path is not None:
            _export_trades_csv(session, epic=epic, log_path=log_path)

        telegram_sent = 0
        if send_telegram and new_trade_pairs:
            sent_any = False
            for trade, trade_row in new_trade_pairs:
                try:
                    resp = send_orb_shadow_trade_alert_sync(
                        trade=trade,
                        epic=epic,
                        telegram_client=telegram_client,
                    )
                    if resp.success:
                        trade_row.telegram_sent = True
                        telegram_sent += 1
                        sent_any = True
                    else:
                        logger.warning(f"ORB shadow Telegram send failed: {resp.error}")
                except Exception as exc:
                    logger.error(f"ORB shadow Telegram dispatch error: {exc}")
            if sent_any:
                session.commit()

        total_logged = (
            session.query(func.count(OrbShadowTrade.id))
            .filter(OrbShadowTrade.epic == epic)
            .scalar()
            or 0
        )

        return {
            "preregistered_date": prereg_date.isoformat(),
            "since_date": effective_since.isoformat(),
            "capital_env": capital_env,
            "bars_upserted": bars_upserted,
            "evaluated_sessions_after_since": len(evaluated_dates),
            "appended_trades": len(new_trade_pairs),
            "total_logged_trades": int(total_logged),
            "telegram_alerts_sent": telegram_sent,
            "log_path": str(log_path) if log_path is not None else None,
            "storage": "database",
            "quality_diagnostics": quality_diag,
        }
    finally:
        if owns_session:
            session.close()


def main() -> None:
    if os.getenv("PORT") or os.getenv("RENDER_SERVICE_TYPE") == "web":
        raise SystemExit("ERROR: Legacy ORB shadow script cannot run as a web service (use cron, or rely on trade-api APScheduler).")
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
        help="Use existing DB bars / local cache without calling Capital.com API.",
    )
    parser.add_argument(
        "--no-telegram",
        action="store_true",
        help="Disable Telegram alert dispatch for this run.",
    )
    parser.add_argument(
        "--cache-path",
        type=Path,
        default=None,
        help="Optional local CSV cache path to seed/sync before DB evaluation.",
    )
    parser.add_argument(
        "--log-path",
        type=Path,
        default=None,
        help="Optional compatibility CSV output path (DB is authoritative).",
    )
    args = parser.parse_args()

    result = run_shadow_once(
        cache_path=args.cache_path,
        log_path=args.log_path,
        since_date=args.since,
        skip_download=args.skip_download,
        send_telegram=not args.no_telegram,
    )
    print("Shadow tracking run complete:")
    for k, v in result.items():
        print(f"  {k}: {v}")


if __name__ == "__main__":
    main()
