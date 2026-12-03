"""Read-only API endpoints exposing US100 ORB shadow trades & bars from the database.

Strictly isolated to ``orb_shadow_trades`` and ``orb_shadow_bars``:
never reads or writes SMC live/paper trading tables.
"""

from __future__ import annotations

import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml
from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.orb_shadow import OrbShadowBar, OrbShadowTrade

router = APIRouter(prefix="/orb-shadow", tags=["US100 ORB Shadow"])

SERVER_ROOT = Path(__file__).resolve().parents[3]
PREREG_CONFIG_PATH = SERVER_ROOT / "orb_us100" / "preregistered_config.yaml"


def _format_utc_iso(dt: Optional[datetime]) -> Optional[str]:
    if dt is None:
        return None
    utc_dt = dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
    return utc_dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _load_prereg_meta() -> Dict[str, Any]:
    defaults: Dict[str, Any] = {
        "preregistered_date": "2026-12-03",
        "epic": "US100",
        "resolution": "MINUTE_5",
        "or_minutes": 5,
        "target_R": 3.0,
        "stop_type": "range_opposite",
    }
    if not PREREG_CONFIG_PATH.exists():
        return defaults
    try:
        raw = yaml.safe_load(PREREG_CONFIG_PATH.read_text(encoding="utf-8")) or {}
        strat = raw.get("strategy") or {}
        return {
            "preregistered_date": str(raw.get("preregistered_date", "2026-12-03")),
            "epic": str(raw.get("epic", "US100")),
            "resolution": str(raw.get("resolution", "MINUTE_5")),
            "or_minutes": int(strat.get("or_minutes", 5)),
            "target_R": strat.get("target_R", 3.0),
            "stop_type": str(strat.get("stop_type", "range_opposite")),
        }
    except Exception:
        return defaults


@router.get("/signals")
def get_orb_shadow_signals(db: Session = Depends(get_db)) -> Dict[str, Any]:
    """Return read-only US100 ORB shadow trades from ``orb_shadow_trades``."""
    meta = _load_prereg_meta()
    epic = meta["epic"]

    rows = (
        db.query(OrbShadowTrade)
        .filter(OrbShadowTrade.epic == epic)
        .order_by(
            OrbShadowTrade.session_date.desc(),
            OrbShadowTrade.trade_num_in_day.desc(),
        )
        .all()
    )

    signals: List[Dict[str, Any]] = []
    for row in rows:
        date_str = row.session_date.isoformat()
        signals.append(
            {
                "id": f"ORB-{row.epic}-{date_str}-{row.trade_num_in_day}",
                "symbol": row.epic,
                "strategy": row.strategy,
                "mode": row.mode,
                "timeframe": row.timeframe,
                "date": date_str,
                "side": str(row.direction or "").strip().upper(),
                "entry": float(row.entry_price),
                "exit": float(row.exit_price),
                "R": float(row.r_multiple),
                "exit_reason": row.exit_reason,
                "stop_loss": float(row.stop_price) if row.stop_price is not None else None,
                "target_price": float(row.target_price) if row.target_price is not None else None,
                "or_high": float(row.or_high) if row.or_high is not None else None,
                "or_low": float(row.or_low) if row.or_low is not None else None,
                "entry_time": _format_utc_iso(row.entry_time),
                "exit_time": _format_utc_iso(row.exit_time),
            }
        )

    total_trades = len(signals)
    wins = sum(1 for s in signals if s["R"] > 0)
    total_r = round(sum(s["R"] for s in signals), 4)
    gross_win = sum(s["R"] for s in signals if s["R"] > 0)
    gross_loss = abs(sum(s["R"] for s in signals if s["R"] < 0))
    if gross_loss > 0:
        pf = round(gross_win / gross_loss, 2)
    elif gross_win > 0:
        pf = 999.0
    else:
        pf = 0.0

    return {
        "symbol": epic,
        "strategy": "US100 5m ORB",
        "mode": "SHADOW",
        "preregistered_date": meta["preregistered_date"],
        "or_minutes": meta["or_minutes"],
        "target_R": meta["target_R"],
        "stop_type": meta["stop_type"],
        "summary": {
            "total_trades": total_trades,
            "win_rate": round((wins / total_trades) * 100.0, 1) if total_trades > 0 else 0.0,
            "total_R": total_r,
            "profit_factor": pf if math.isfinite(pf) else 0.0,
        },
        "signals": signals,
    }


@router.get("/candles")
def get_orb_shadow_candles(
    limit: int = Query(default=120, ge=10, le=500),
    db: Session = Depends(get_db),
) -> List[Dict[str, Any]]:
    """Return latest US100 5m mid candles from ``orb_shadow_bars``."""
    meta = _load_prereg_meta()
    rows = (
        db.query(OrbShadowBar)
        .filter(
            OrbShadowBar.epic == meta["epic"],
            OrbShadowBar.resolution == meta["resolution"],
        )
        .order_by(OrbShadowBar.timestamp.desc())
        .limit(limit)
        .all()
    )
    rows.reverse()

    return [
        {
            "timestamp": _format_utc_iso(row.timestamp),
            "open": round(float(row.open), 2),
            "high": round(float(row.high), 2),
            "low": round(float(row.low), 2),
            "close": round(float(row.close), 2),
            "volume": float(row.volume or 0.0),
        }
        for row in rows
    ]
