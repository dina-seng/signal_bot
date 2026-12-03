"""P1 acceptance tests: legacy cache provenance & isolated ORB DB migration."""

from __future__ import annotations

import importlib.util
import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List
from zoneinfo import ZoneInfo

import pandas as pd
import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect

from app.models.orb_shadow import OrbShadowBar, OrbShadowTrade
from app.models.paper import PaperTrade
from app.models.signal import Signal
from app.services.telegram.client import MockTelegramClient
from orb_us100.data import (
    CapitalConfig,
    CapitalDataError,
    inspect_cache_provenance,
    tag_legacy_cache_provenance,
)

NY_TZ = ZoneInfo("America/New_York")
SERVER_ROOT = Path(__file__).resolve().parents[1]


def _build_session_capital_prices(
    session_day: date,
    specs: List[Dict[str, Any]],
    spread: float = 2.0,
) -> List[Dict[str, Any]]:
    """Build Capital.com API JSON price payloads for a single ET cash session."""
    half = spread / 2.0
    items: List[Dict[str, Any]] = []
    for spec in specs:
        hh, mm = spec["hm"]
        dt_utc = datetime(
            session_day.year, session_day.month, session_day.day, hh, mm, tzinfo=NY_TZ
        ).astimezone(timezone.utc)
        o, h, l, c = float(spec["o"]), float(spec["h"]), float(spec["l"]), float(spec["c"])
        items.append(
            {
                "snapshotTimeUTC": dt_utc.strftime("%Y-%m-%dT%H:%M:%S"),
                "openPrice": {"bid": o - half, "ask": o + half},
                "highPrice": {"bid": h - half, "ask": h + half},
                "lowPrice": {"bid": l - half, "ask": l + half},
                "closePrice": {"bid": c - half, "ask": c + half},
                "lastTradedVolume": 120.0,
            }
        )
    return items


def _pad_day_specs(
    first_bars: List[Dict[str, Any]],
    end_hm: tuple[int, int] = (15, 55),
    flat_price: float = 20005.0,
) -> List[Dict[str, Any]]:
    specs = list(first_bars)
    seen = {s["hm"] for s in specs}
    cur = datetime(2025, 1, 6, 9, 30)
    end_dt = datetime(2025, 1, 6, end_hm[0], end_hm[1])
    while cur <= end_dt:
        hm = (cur.hour, cur.minute)
        if hm not in seen:
            specs.append(
                {
                    "hm": hm,
                    "o": flat_price,
                    "h": flat_price + 1.0,
                    "l": flat_price - 1.0,
                    "c": flat_price,
                }
            )
        cur += timedelta(minutes=5)
    specs.sort(key=lambda s: s["hm"])
    return specs


# ---------------------------------------------------------------------------
# 1. Legacy Cache Provenance Resolution
# ---------------------------------------------------------------------------


def test_tag_legacy_cache_provenance_workflow(tmp_path):
    cache_csv = tmp_path / "us100_minute_5.csv"
    state_json = tmp_path / "us100_minute_5_state.json"

    pd.DataFrame(
        [
            {
                "timestamp": "2026-12-01T14:30:00Z",
                "open_bid": 20000.0,
                "high_bid": 20005.0,
                "low_bid": 19995.0,
                "close_bid": 20002.0,
                "open_ask": 20002.0,
                "high_ask": 20007.0,
                "low_ask": 19997.0,
                "close_ask": 20004.0,
                "volume": 10.0,
            }
        ]
    ).to_csv(cache_csv, index=False)
    state_json.write_text(json.dumps({"backfill_complete": False}), encoding="utf-8")

    before = inspect_cache_provenance(cache_csv, expected_env="live")
    assert before["status"] == "UNVERIFIED_PROVENANCE"
    assert before["verified"] is False

    tagged = tag_legacy_cache_provenance(cache_csv, "live")
    assert tagged["action"] == "tagged"
    assert tagged["capital_env"] == "live"
    assert tagged["rows"] == 1

    after = inspect_cache_provenance(cache_csv, expected_env="live")
    assert after["status"] == "VERIFIED"
    assert after["verified"] is True

    # Idempotent repeat
    repeat = tag_legacy_cache_provenance(cache_csv, "live")
    assert repeat["action"] == "already_verified"

    # Refuses conflicting env overwrite
    with pytest.raises(CapitalDataError, match="Refusing to re-tag"):
        tag_legacy_cache_provenance(cache_csv, "demo")


# ---------------------------------------------------------------------------
# 2. Alembic Migration Upgrade / Downgrade Verification
# ---------------------------------------------------------------------------


def test_alembic_orb_shadow_migration_upgrade_and_downgrade(tmp_path):
    mig_path = (
        SERVER_ROOT
        / "alembic"
        / "versions"
        / "a1b2c3d4e5f6_add_orb_shadow_tables.py"
    )
    spec = importlib.util.spec_from_file_location("mig_orb_shadow", mig_path)
    assert spec is not None and spec.loader is not None
    mig = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mig)

    assert mig.revision == "a1b2c3d4e5f6"
    assert mig.down_revision == "f2a9c4d7e1b6"

    db_file = tmp_path / "alembic_verify.db"
    engine = create_engine(f"sqlite:///{db_file}")

    with engine.begin() as conn:
        ctx = MigrationContext.configure(conn)
        with Operations.context(ctx):
            mig.upgrade()
            # Re-running upgrade is idempotent
            mig.upgrade()

    insp = inspect(engine)
    tables = set(insp.get_table_names())
    assert "orb_shadow_bars" in tables
    assert "orb_shadow_trades" in tables

    bar_cols = {c["name"] for c in insp.get_columns("orb_shadow_bars")}
    assert {"epic", "resolution", "timestamp", "open_bid", "close_ask", "capital_env"} <= bar_cols

    trade_cols = {c["name"] for c in insp.get_columns("orb_shadow_trades")}
    assert {
        "epic",
        "session_date",
        "trade_num_in_day",
        "direction",
        "entry_price",
        "exit_price",
        "r_multiple",
        "or_high",
        "or_low",
        "telegram_sent",
    } <= trade_cols

    with engine.begin() as conn:
        ctx = MigrationContext.configure(conn)
        with Operations.context(ctx):
            mig.downgrade()

    tables_after = set(inspect(engine).get_table_names())
    assert "orb_shadow_bars" not in tables_after
    assert "orb_shadow_trades" not in tables_after
    engine.dispose()


# ---------------------------------------------------------------------------
# 3. DB-Only Shadow Runner (No Local CSV) + SMC Isolation
# ---------------------------------------------------------------------------


def test_shadow_runner_writes_db_without_csv_in_render_mode(monkeypatch, test_db_session):
    import research.archive.run_orb_us100_shadow as runner

    all_prices: List[Dict[str, Any]] = []
    cur = date(2026, 11, 10)
    while cur <= date(2026, 12, 4):
        if cur.weekday() < 5:
            if cur == date(2026, 12, 4):
                specs = _pad_day_specs(
                    [
                        {"hm": (9, 30), "o": 20000, "h": 20010, "l": 19990, "c": 20006},
                        {"hm": (9, 35), "o": 20006, "h": 20016, "l": 20005, "c": 20014},
                        {"hm": (9, 40), "o": 20015, "h": 20105, "l": 20014, "c": 20098},
                    ]
                )
            else:
                specs = _pad_day_specs(
                    [
                        {"hm": (9, 30), "o": 20000, "h": 20010, "l": 19990, "c": 20006},
                        {"hm": (9, 35), "o": 20006, "h": 20016, "l": 20005, "c": 20014},
                    ]
                )
            all_prices.extend(_build_session_capital_prices(cur, specs, spread=2.0))
        cur += timedelta(days=1)

    class FakeCapitalClient:
        def __init__(self, config):
            self.config = config

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return None

        def authenticate(self):
            return {"CST": "fake", "X-SECURITY-TOKEN": "fake"}

        def fetch_prices(self, epic, resolution, from_utc, to_utc, max_candles=1000):
            matched = []
            for item in all_prices:
                ts = datetime.strptime(item["snapshotTimeUTC"], "%Y-%m-%dT%H:%M:%S").replace(
                    tzinfo=timezone.utc
                )
                if from_utc <= ts <= to_utc:
                    matched.append(item)
            return matched

    monkeypatch.setattr(
        runner,
        "load_capital_config",
        lambda env=None: CapitalConfig(
            env="live",
            base_url="https://api-capital.backend-capital.com",
            api_key="k",
            identifier="u",
            password="p",
        ),
    )
    monkeypatch.setattr(runner, "CapitalComClient", FakeCapitalClient)

    mock_tg = MockTelegramClient()
    now_after_dec4 = datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc)

    # First DB-only run (cache_path=None, log_path=None)
    res1 = runner.run_shadow_once(
        cache_path=None,
        log_path=None,
        skip_download=False,
        now_utc=now_after_dec4,
        send_telegram=True,
        telegram_client=mock_tg,
        db=test_db_session,
    )

    assert res1["storage"] == "database"
    assert res1["log_path"] is None
    assert res1["capital_env"] == "live"
    assert res1["bars_upserted"] > 0
    assert res1["evaluated_sessions_after_since"] == 1
    assert res1["appended_trades"] == 1
    assert res1["total_logged_trades"] == 1
    assert res1["telegram_alerts_sent"] == 1

    db_bars_count = test_db_session.query(OrbShadowBar).count()
    assert db_bars_count == res1["bars_upserted"]

    trades = test_db_session.query(OrbShadowTrade).all()
    assert len(trades) == 1
    tr = trades[0]
    assert tr.epic == "US100"
    assert tr.mode == "SHADOW"
    assert tr.session_date == date(2026, 12, 4)
    assert tr.direction == "BUY"
    assert tr.or_high == pytest.approx(20010.0)
    assert tr.or_low == pytest.approx(19990.0)
    assert tr.r_multiple == pytest.approx(3.0)
    assert tr.telegram_sent is True

    # Strictly isolated from SMC tables
    assert test_db_session.query(Signal).count() == 0
    assert test_db_session.query(PaperTrade).count() == 0

    # Idempotent second run: 0 new bars, 0 new trades, 0 extra Telegram alerts
    res2 = runner.run_shadow_once(
        cache_path=None,
        log_path=None,
        skip_download=False,
        now_utc=now_after_dec4,
        send_telegram=True,
        telegram_client=mock_tg,
        db=test_db_session,
    )
    assert res2["appended_trades"] == 0
    assert res2["total_logged_trades"] == 1
    assert res2["telegram_alerts_sent"] == 0
    assert len(mock_tg.sent_messages) == 1


# ---------------------------------------------------------------------------
# 4. API Endpoints Read From DB (/orb-shadow/signals & /orb-shadow/candles)
# ---------------------------------------------------------------------------


def test_orb_shadow_api_reads_signals_and_candles_from_db(client, test_db_session):
    # Empty DB state
    r_empty_sig = client.get("/api/v1/orb-shadow/signals")
    assert r_empty_sig.status_code == 200
    payload_empty = r_empty_sig.json()
    assert payload_empty["symbol"] == "US100"
    assert payload_empty["mode"] == "SHADOW"
    assert payload_empty["summary"] == {
        "total_trades": 0,
        "win_rate": 0.0,
        "total_R": 0.0,
        "profit_factor": 0.0,
    }
    assert payload_empty["signals"] == []

    r_empty_candles = client.get("/api/v1/orb-shadow/candles?limit=20")
    assert r_empty_candles.status_code == 200
    assert r_empty_candles.json() == []

    # Populate DB directly (no CSV files involved)
    base_ts = datetime(2026, 12, 4, 14, 30, tzinfo=timezone.utc)
    for i in range(15):
        ts = base_ts + timedelta(minutes=5 * i)
        mid = 20000.0 + i * 2.0
        test_db_session.add(
            OrbShadowBar(
                epic="US100",
                resolution="MINUTE_5",
                timestamp=ts,
                open_bid=mid - 1.0,
                high_bid=mid + 3.0,
                low_bid=mid - 3.0,
                close_bid=mid + 1.0,
                open_ask=mid + 1.0,
                high_ask=mid + 5.0,
                low_ask=mid - 1.0,
                close_ask=mid + 3.0,
                open=mid,
                high=mid + 4.0,
                low=mid - 2.0,
                close=mid + 2.0,
                volume=50.0 + i,
                capital_env="live",
                data_quality_status="VALID",
            )
        )

    test_db_session.add_all(
        [
            OrbShadowTrade(
                epic="US100",
                strategy="US100 5m ORB",
                timeframe="5m",
                mode="SHADOW",
                session_date=date(2026, 12, 4),
                trade_num_in_day=1,
                direction="BUY",
                signal_time=datetime(2026, 12, 4, 14, 40, tzinfo=timezone.utc),
                entry_time=datetime(2026, 12, 4, 14, 45, tzinfo=timezone.utc),
                exit_time=datetime(2026, 12, 4, 15, 0, tzinfo=timezone.utc),
                entry_price=20016.0,
                exit_price=20094.0,
                stop_price=19990.0,
                target_price=20094.0,
                risk_points=26.0,
                pnl_points=78.0,
                r_multiple=3.0,
                exit_reason="TARGET",
                entry_spread=2.0,
                or_high=20010.0,
                or_low=19990.0,
                capital_env="live",
                preregistered_date=date(2026, 12, 3),
                telegram_sent=True,
            ),
            OrbShadowTrade(
                epic="US100",
                strategy="US100 5m ORB",
                timeframe="5m",
                mode="SHADOW",
                session_date=date(2026, 12, 5),
                trade_num_in_day=1,
                direction="SELL",
                signal_time=datetime(2026, 12, 5, 14, 40, tzinfo=timezone.utc),
                entry_time=datetime(2026, 12, 5, 14, 45, tzinfo=timezone.utc),
                exit_time=datetime(2026, 12, 5, 14, 55, tzinfo=timezone.utc),
                entry_price=20100.0,
                exit_price=20120.0,
                stop_price=20120.0,
                target_price=20040.0,
                risk_points=20.0,
                pnl_points=-20.0,
                r_multiple=-1.0,
                exit_reason="STOP",
                entry_spread=2.0,
                or_high=20120.0,
                or_low=20102.0,
                capital_env="live",
                preregistered_date=date(2026, 12, 3),
                telegram_sent=True,
            ),
        ]
    )
    test_db_session.commit()

    r_sig = client.get("/api/v1/orb-shadow/signals")
    assert r_sig.status_code == 200
    data = r_sig.json()
    assert data["summary"]["total_trades"] == 2
    assert data["summary"]["win_rate"] == 50.0
    assert data["summary"]["total_R"] == 2.0
    assert data["summary"]["profit_factor"] == 3.0

    # Newest first
    assert [s["date"] for s in data["signals"]] == ["2026-12-05", "2026-12-04"]
    latest = data["signals"][0]
    assert latest["side"] == "SELL"
    assert latest["stop_loss"] == 20120.0
    assert latest["target_price"] == 20040.0
    assert latest["or_high"] == 20120.0
    assert latest["or_low"] == 20102.0

    r_candles = client.get("/api/v1/orb-shadow/candles?limit=10")
    assert r_candles.status_code == 200
    candles = r_candles.json()
    assert len(candles) == 10
    # Returned sorted ascending from tail 10 of 15 (bars 5..14)
    assert candles[0]["timestamp"] == "2026-12-04T14:55:00Z"
    assert candles[-1]["timestamp"] == "2026-12-04T15:40:00Z"
    assert candles[0]["open"] == 20010.0
    assert candles[-1]["volume"] == 64.0


def test_legacy_shadow_script_fails_fast_when_launched_as_web_service(monkeypatch):
    import research.archive.run_orb_us100_shadow as runner

    monkeypatch.setenv("PORT", "10000")
    with pytest.raises(SystemExit, match="use cron"):
        runner.main()
