"""Read-only API endpoints exposing US100 ORB shadow log & cached bars.

Strictly file-backed and read-only: never reads or writes live trading DB tables.
"""

from __future__ import annotations

import csv
import math
from pathlib import Path
from typing import Any, Dict, List

import yaml
from fastapi import APIRouter, Query

router = APIRouter(prefix="/orb-shadow", tags=["US100 ORB Shadow"])

SERVER_ROOT = Path(__file__).resolve().parents[3]
REPO_ROOT = SERVER_ROOT.parent
SHADOW_LOG_PATH = REPO_ROOT / "reports" / "orb_us100_shadow_log.csv"
PREREG_CONFIG_PATH = SERVER_ROOT / "orb_us100" / "preregistered_config.yaml"
M5_CACHE_PATH = REPO_ROOT / "data" / "cache" / "us100_minute_5.csv"


def _load_prereg_meta() -> Dict[str, Any]:
    defaults: Dict[str, Any] = {
        "preregistered_date": "2026-12-03",
        "epic": "US100",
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
            "or_minutes": int(strat.get("or_minutes", 5)),
            "target_R": strat.get("target_R", 3.0),
            "stop_type": str(strat.get("stop_type", "range_opposite")),
        }
    except Exception:
        return defaults


@router.get("/signals")
def get_orb_shadow_signals() -> Dict[str, Any]:
    """Return read-only US100 ORB shadow trades from reports/orb_us100_shadow_log.csv."""
    meta = _load_prereg_meta()
    signals: List[Dict[str, Any]] = []

    if SHADOW_LOG_PATH.exists():
        with SHADOW_LOG_PATH.open("r", encoding="utf-8", newline="") as f:
            reader = csv.DictReader(f)
            for idx, row in enumerate(reader):
                try:
                    entry_val = float(row["entry"])
                    exit_val = float(row["exit"])
                    r_val = float(row["R"])
                except (KeyError, TypeError, ValueError):
                    continue
                date_str = str(row.get("date", "")).strip()
                side_str = str(row.get("side", "")).strip().upper()
                exit_reason = str(row.get("exit_reason", "")).strip()
                signals.append(
                    {
                        "id": f"ORB-US100-{date_str}-{idx}",
                        "symbol": meta["epic"],
                        "strategy": "US100 5m ORB",
                        "mode": "SHADOW",
                        "timeframe": "5m",
                        "date": date_str,
                        "side": side_str,
                        "entry": entry_val,
                        "exit": exit_val,
                        "R": r_val,
                        "exit_reason": exit_reason,
                    }
                )

    # Newest first for dashboard display
    signals.sort(key=lambda s: s["date"], reverse=True)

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
        "symbol": meta["epic"],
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
) -> List[Dict[str, Any]]:
    """Return latest cached US100 5m mid candles (read-only) for chart inspection."""
    if not M5_CACHE_PATH.exists():
        return []

    rows: List[Dict[str, Any]] = []
    # Read efficiently from tail using simple line buffer
    with M5_CACHE_PATH.open("r", encoding="utf-8", newline="") as f:
        header_line = f.readline()
        if not header_line:
            return []
        headers = [h.strip() for h in header_line.split(",")]
        all_lines = f.readlines()[-limit:]

    for line in all_lines:
        parts = line.strip().split(",")
        if len(parts) != len(headers):
            continue
        rec = dict(zip(headers, parts))
        try:
            o = (float(rec["open_bid"]) + float(rec["open_ask"])) / 2.0
            h = (float(rec["high_bid"]) + float(rec["high_ask"])) / 2.0
            l = (float(rec["low_bid"]) + float(rec["low_ask"])) / 2.0
            c = (float(rec["close_bid"]) + float(rec["close_ask"])) / 2.0
            v = float(rec.get("volume", 0.0) or 0.0)
        except (KeyError, ValueError):
            continue
        rows.append(
            {
                "timestamp": rec["timestamp"],
                "open": round(o, 2),
                "high": round(h, 2),
                "low": round(l, 2),
                "close": round(c, 2),
                "volume": v,
            }
        )
    return rows
