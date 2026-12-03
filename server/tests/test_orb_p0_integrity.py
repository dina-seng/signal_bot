"""P0 correctness and data-integrity tests for US100 ORB and Capital.com config."""

from __future__ import annotations

import json
import logging
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock

import httpx
import pandas as pd
import pytest

from app.core.capital_config import (
    DEMO_BASE_URL,
    LIVE_BASE_URL,
    CapitalConfigError,
    resolve_capital_settings_from_env,
    validate_capital_startup_config,
)
from orb_us100.backtest import run_backtest
from orb_us100.bars import (
    NY_TZ,
    format_quality_diagnostics,
    prepare_cash_session_bars,
)
from orb_us100.calendar import (
    get_session_schedule,
    is_session_completed_et,
    is_us_equity_early_close,
    is_us_equity_holiday,
)
from orb_us100.data import (
    CapitalComClient,
    CapitalConfig,
    CapitalDataError,
    download_history_resumable,
    filter_completed_candles,
    inspect_cache_provenance,
    load_capital_config,
    prices_to_dataframe,
)
from orb_us100.params import ORBParams
from orb_us100.signal import dataframe_to_bar_views, evaluate_day


def _make_price_bar(ts_utc: datetime, bid: float = 21000.0, spread: float = 1.8) -> dict:
    return {
        "snapshotTimeUTC": ts_utc.strftime("%Y-%m-%dT%H:%M:%S"),
        "openPrice": {"bid": bid, "ask": bid + spread},
        "highPrice": {"bid": bid + 10.0, "ask": bid + 10.0 + spread},
        "lowPrice": {"bid": bid - 5.0, "ask": bid - 5.0 + spread},
        "closePrice": {"bid": bid + 4.0, "ask": bid + 4.0 + spread},
        "lastTradedVolume": 100,
    }


def _make_auth_and_http_mock(get_side_effect) -> MagicMock:
    mock_http = MagicMock(spec=httpx.Client)
    auth_resp = MagicMock(spec=httpx.Response)
    auth_resp.status_code = 200
    auth_resp.headers = httpx.Headers({"CST": "cst_test_secret", "X-SECURITY-TOKEN": "sec_test_secret"})
    mock_http.post.return_value = auth_resp
    mock_http.get.side_effect = get_side_effect
    return mock_http


def _ok_prices_resp(prices: list[dict]) -> MagicMock:
    resp = MagicMock(spec=httpx.Response)
    resp.status_code = 200
    resp.json.return_value = {"prices": prices}
    return resp


def _empty_404_resp() -> MagicMock:
    resp = MagicMock(spec=httpx.Response)
    resp.status_code = 404
    resp.json.return_value = {"errorCode": "error.prices.not-found"}
    return resp


def _build_et_session_bars(
    sess_date: date,
    start_hm: tuple[int, int] = (9, 30),
    end_hm: tuple[int, int] = (15, 55),
    spread: float = 1.8,
) -> pd.DataFrame:
    rows = []
    cur = datetime(sess_date.year, sess_date.month, sess_date.day, start_hm[0], start_hm[1], tzinfo=NY_TZ)
    end_dt = datetime(sess_date.year, sess_date.month, sess_date.day, end_hm[0], end_hm[1], tzinfo=NY_TZ)
    half = spread / 2.0
    idx = 0
    while cur <= end_dt:
        if idx == 0:
            o, h, l, c = 21000.0, 21010.0, 20990.0, 21006.0
        elif idx == 1:
            o, h, l, c = 21006.0, 21015.0, 21005.0, 21012.0  # breakout BUY signal
        else:
            o, h, l, c = 21013.0, 21016.0, 21011.0, 21014.0
        rows.append(
            {
                "timestamp": cur.astimezone(timezone.utc),
                "open_bid": o - half,
                "high_bid": h - half,
                "low_bid": l - half,
                "close_bid": c - half,
                "open_ask": o + half,
                "high_ask": h + half,
                "low_ask": l + half,
                "close_ask": c + half,
                "volume": 100.0,
            }
        )
        cur += timedelta(minutes=5)
        idx += 1
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# Task 2 — Incomplete candle exclusion, UTC normalization, crash recovery, dedup
# ---------------------------------------------------------------------------


def test_task2_excludes_incomplete_candles_at_exact_5m_boundary():
    t_closed = datetime(2026, 12, 3, 14, 30, 0, tzinfo=timezone.utc)
    t_forming = datetime(2026, 12, 3, 14, 35, 0, tzinfo=timezone.utc)
    df = prices_to_dataframe([_make_price_bar(t_closed), _make_price_bar(t_forming)])

    # At 14:34:59 UTC, 14:30 bar (+5m = 14:35:00) is NOT yet closed
    filtered_before, excluded_before = filter_completed_candles(
        df, resolution="MINUTE_5", now_utc=datetime(2026, 12, 3, 14, 34, 59, tzinfo=timezone.utc)
    )
    assert len(filtered_before) == 0
    assert excluded_before == 2

    # At 14:35:00 UTC exact boundary, 14:30 is closed and 14:35 is excluded
    filtered_exact, excluded_exact = filter_completed_candles(
        df, resolution="MINUTE_5", now_utc=datetime(2026, 12, 3, 14, 35, 0, tzinfo=timezone.utc)
    )
    assert list(filtered_exact["timestamp"]) == [pd.Timestamp(t_closed)]
    assert excluded_exact == 1


def test_task2_handles_naive_and_offset_timezones_safely(tmp_path):
    t1 = datetime(2026, 12, 3, 14, 30, 0, tzinfo=timezone.utc)
    t2 = datetime(2026, 12, 3, 14, 35, 0, tzinfo=timezone.utc)
    df = prices_to_dataframe([_make_price_bar(t1), _make_price_bar(t2)])

    # Naive now_utc treated explicitly as UTC (14:36:00 -> t1 closed, t2 forming)
    f_naive, excl_naive = filter_completed_candles(
        df, resolution="MINUTE_5", now_utc=datetime(2026, 12, 3, 14, 36, 0)
    )
    assert len(f_naive) == 1
    assert excl_naive == 1

    # Non-UTC tz-aware (NY_TZ 09:40 EST == 14:40 UTC -> both t1 and t2 closed)
    ny_now = datetime(2026, 12, 3, 9, 40, 0, tzinfo=NY_TZ)
    f_ny, excl_ny = filter_completed_candles(df, resolution="MINUTE_5", now_utc=ny_now)
    assert len(f_ny) == 2
    assert excl_ny == 0


def test_task2_interrupted_forward_download_preserves_downloaded_chunks_and_prevents_dups(tmp_path):
    cache_csv = tmp_path / "us100_minute_5.csv"
    state_json = tmp_path / "us100_minute_5_state.json"

    t_seed = datetime(2026, 11, 20, 14, 30, tzinfo=timezone.utc)
    seed_df = prices_to_dataframe([_make_price_bar(t_seed, bid=21000.0)])
    seed_out = seed_df.copy()
    seed_out["timestamp"] = seed_out["timestamp"].dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    seed_out.to_csv(cache_csv, index=False)
    state_json.write_text(
        json.dumps({"capital_env": "live", "backfill_complete": True}),
        encoding="utf-8",
    )

    t_chunk1 = datetime(2026, 11, 22, 14, 30, tzinfo=timezone.utc)
    err_resp = MagicMock(spec=httpx.Response)
    err_resp.status_code = 400
    err_resp.text = "Bad request"
    err_resp.json.return_value = {"errorCode": "error.bad"}

    mock_http = _make_auth_and_http_mock(
        [
            _ok_prices_resp([_make_price_bar(t_seed), _make_price_bar(t_chunk1)]),
            err_resp,
        ]
    )
    cfg = CapitalConfig(env="live", base_url=LIVE_BASE_URL, api_key="k", identifier="id", password="pw")
    client = CapitalComClient(cfg, http_client=mock_http, session_min_interval=0.0, general_min_interval=0.0)

    # Chunk 2 fails, but Chunk 1's completed bar MUST already be flushed to disk
    with pytest.raises(CapitalDataError):
        download_history_resumable(
            client=client,
            cache_path=cache_csv,
            end_utc=datetime(2026, 11, 26, 15, 0, tzinfo=timezone.utc),
            chunk_days=3,
        )

    persisted = pd.read_csv(cache_csv)
    assert len(persisted) == 2
    assert set(persisted["timestamp"]) == {
        "2026-11-20T14:30:00Z",
        "2026-11-22T14:30:00Z",
    }

    # Repeated download over overlapping window + forming bar -> no duplicates, forming excluded
    t_forming = datetime(2026, 11, 26, 14, 57, tzinfo=timezone.utc)
    mock_http2 = _make_auth_and_http_mock(
        [
            _ok_prices_resp([_make_price_bar(t_chunk1)]),
            _ok_prices_resp([_make_price_bar(t_forming)]),
        ]
    )
    client2 = CapitalComClient(cfg, http_client=mock_http2, session_min_interval=0.0, general_min_interval=0.0)
    df2, summary2 = download_history_resumable(
        client=client2,
        cache_path=cache_csv,
        end_utc=datetime(2026, 11, 26, 15, 0, tzinfo=timezone.utc),
        chunk_days=3,
    )
    assert len(df2) == 2
    assert summary2["excluded_incomplete_candles"] == 1


# ---------------------------------------------------------------------------
# Task 3 — Crossed bid/ask handling, quarantine, and provenance
# ---------------------------------------------------------------------------


def test_task3_normal_and_minor_inversion_provenance_2025_08_19_case():
    # Exact 2025-08-19 09:30 ET (13:30 UTC) opening-range crossed-spread pattern (max_inv=5.4)
    ts_or = datetime(2025, 8, 19, 13, 30, tzinfo=timezone.utc)
    ts_next = datetime(2025, 8, 19, 13, 35, tzinfo=timezone.utc)
    raw_df = pd.DataFrame(
        [
            {
                "timestamp": ts_or,
                "open_bid": 23676.5,
                "open_ask": 23678.3,
                "high_bid": 23685.0,
                "high_ask": 23686.8,
                "low_bid": 23587.4,
                "low_ask": 23583.0,
                "close_bid": 23588.4,
                "close_ask": 23583.0,
                "volume": 500.0,
            },
            {
                "timestamp": ts_next,
                "open_bid": 23581.9,
                "open_ask": 23583.7,
                "high_bid": 23618.4,
                "high_ask": 23620.2,
                "low_bid": 23575.2,
                "low_ask": 23577.0,
                "close_bid": 23606.6,
                "close_ask": 23608.4,
                "volume": 420.0,
            },
        ]
    )

    # With defensible minor-inversion repair enabled:
    res = prepare_cash_session_bars(raw_df, repair_minor_cross=True, minor_cross_max_points=6.0)
    assert res.repaired_count == 1
    assert res.quarantined_count == 0
    assert res.affected_opening_range_sessions == (date(2025, 8, 19),)
    assert len(res.bars) == 2

    or_row = res.bars.iloc[0]
    next_row = res.bars.iloc[1]
    assert or_row["data_quality_status"] == "REPAIRED_MINOR_CROSS"
    assert bool(or_row["is_repaired"]) is True
    assert "minor_crossed_spread" in str(or_row["repair_reason"])
    assert or_row["max_crossed_spread_points"] == pytest.approx(5.4)
    # Clamped ask = max(ask, bid) without inventing a synthetic spread
    assert or_row["low_ask"] == pytest.approx(23587.4)
    assert or_row["close_ask"] == pytest.approx(23588.4)
    # Raw observations preserved verbatim
    assert or_row["raw_low_ask"] == pytest.approx(23583.0)
    assert or_row["raw_close_ask"] == pytest.approx(23583.0)
    assert next_row["data_quality_status"] == "VALID"
    assert bool(next_row["is_repaired"]) is False

    # With repair disabled, minor inversion is quarantined (never silently dropped)
    res_q = prepare_cash_session_bars(raw_df, repair_minor_cross=False)
    assert res_q.repaired_count == 0
    assert res_q.quarantined_count == 1
    assert res_q.quarantined_records[0].is_opening_range is True
    assert res_q.quarantined_records[0].raw_values["close_ask"] == pytest.approx(23583.0)
    assert date(2025, 8, 19) in res_q.affected_sessions


def test_task3_severe_crossed_spread_and_invalid_or_bar_are_quarantined():
    ts_or_bad = datetime(2026, 7, 2, 13, 30, tzinfo=timezone.utc)
    ts_severe_cross = datetime(2026, 7, 2, 13, 45, tzinfo=timezone.utc)
    ts_clean = datetime(2026, 7, 2, 13, 50, tzinfo=timezone.utc)

    raw_df = pd.DataFrame(
        [
            # Invalid OHLC in Opening Range: high_bid < open_bid
            {
                "timestamp": ts_or_bad,
                "open_bid": 29900.0,
                "open_ask": 29901.8,
                "high_bid": 29890.0,
                "high_ask": 29891.8,
                "low_bid": 29880.0,
                "low_ask": 29881.8,
                "close_bid": 29895.0,
                "close_ask": 29896.8,
                "volume": 100.0,
            },
            # Severe crossed spread (32.8 pts > 6.0 threshold)
            {
                "timestamp": ts_severe_cross,
                "open_bid": 29899.9,
                "open_ask": 29867.1,
                "high_bid": 29945.1,
                "high_ask": 29946.9,
                "low_bid": 29844.1,
                "low_ask": 29845.9,
                "close_bid": 29920.5,
                "close_ask": 29922.3,
                "volume": 100.0,
            },
            {
                "timestamp": ts_clean,
                "open_bid": 29920.0,
                "open_ask": 29921.8,
                "high_bid": 29930.0,
                "high_ask": 29931.8,
                "low_bid": 29915.0,
                "low_ask": 29916.8,
                "close_bid": 29925.0,
                "close_ask": 29926.8,
                "volume": 100.0,
            },
        ]
    )

    res = prepare_cash_session_bars(raw_df, repair_minor_cross=True, minor_cross_max_points=6.0)
    assert len(res.bars) == 1
    assert res.quarantined_count == 2
    assert res.repaired_count == 0
    assert res.quarantined_records[0].is_opening_range is True
    assert res.quarantined_records[0].reason == "invalid_bid_ohlc"
    assert "severe_crossed_spread" in res.quarantined_records[1].reason
    assert res.quarantined_records[1].max_inversion_points == pytest.approx(32.8)
    assert res.affected_opening_range_sessions == (date(2026, 7, 2),)

    diag = format_quality_diagnostics(res)
    assert diag["quarantined_count"] == 2
    assert diag["affected_opening_range_sessions"] == ["2026-07-02"]

    # Resulting DayEvaluationResult safely skips due to quarantined 09:30 OR bar
    views = dataframe_to_bar_views(res.bars)
    day_eval = evaluate_day(views, prior_atr14=300.0, params=ORBParams(or_minutes=5))
    assert day_eval.skipped_reason == "incomplete_opening_range"
    assert day_eval.trades == []


# ---------------------------------------------------------------------------
# Task 4 — Authoritative Capital.com configuration & provenance isolation
# ---------------------------------------------------------------------------


def test_task4_authoritative_config_rejects_ambiguous_or_conflicting_env(monkeypatch):
    for var in (
        "CAPITAL_COM_ENV",
        "CAP_ENV",
        "CAPITAL_COM_BASE_URL",
        "CAPITAL_COM_API_KEY",
        "CAP_API_KEY",
        "CAPITAL_COM_EMAIL",
        "CAP_IDENTIFIER",
        "CAPITAL_COM_PASSWORD",
        "CAP_API_PASSWORD",
    ):
        monkeypatch.delenv(var, raising=False)

    # Ambiguous (no env / no base_url) fails safely
    with pytest.raises(CapitalConfigError, match="Ambiguous"):
        resolve_capital_settings_from_env(
            environ={
                "CAPITAL_COM_API_KEY": "secret_k",
                "CAPITAL_COM_EMAIL": "trader@example.com",
                "CAPITAL_COM_PASSWORD": "secret_pw",
            },
            load_env=False,
        )

    # Conflicting CAPITAL_COM_ENV vs CAP_ENV fails safely
    with pytest.raises(CapitalConfigError, match="Conflicting"):
        resolve_capital_settings_from_env(
            environ={
                "CAPITAL_COM_ENV": "demo",
                "CAP_ENV": "live",
                "CAPITAL_COM_API_KEY": "k",
                "CAPITAL_COM_EMAIL": "e",
                "CAPITAL_COM_PASSWORD": "p",
            },
            load_env=False,
        )

    # Conflicting CAPITAL_COM_ENV vs CAPITAL_COM_BASE_URL fails safely
    with pytest.raises(CapitalConfigError, match="Conflicting"):
        resolve_capital_settings_from_env(
            environ={
                "CAPITAL_COM_ENV": "demo",
                "CAPITAL_COM_BASE_URL": LIVE_BASE_URL,
                "CAPITAL_COM_API_KEY": "k",
                "CAPITAL_COM_EMAIL": "e",
                "CAPITAL_COM_PASSWORD": "p",
            },
            load_env=False,
        )

    # Conflicting canonical vs legacy secrets never leak raw secret values
    with pytest.raises(CapitalConfigError) as exc_info:
        resolve_capital_settings_from_env(
            environ={
                "CAPITAL_COM_ENV": "demo",
                "CAPITAL_COM_API_KEY": "super_secret_one",
                "CAP_API_KEY": "super_secret_two",
                "CAPITAL_COM_EMAIL": "e",
                "CAPITAL_COM_PASSWORD": "p",
            },
            load_env=False,
        )
    assert "super_secret_one" not in str(exc_info.value)
    assert "super_secret_two" not in str(exc_info.value)

    # Explicit matching demo config succeeds cleanly
    resolved = resolve_capital_settings_from_env(
        environ={
            "CAPITAL_COM_ENV": "demo",
            "CAPITAL_COM_API_KEY": "k",
            "CAPITAL_COM_EMAIL": "e",
            "CAPITAL_COM_PASSWORD": "p",
        },
        load_env=False,
    )
    assert resolved.env == "demo"
    assert resolved.base_url == DEMO_BASE_URL

    # Startup validator returns warning (not crash) when credentials lack env, and raises on conflict
    env_out, warn = validate_capital_startup_config(capital_api_key="k")
    assert env_out is None
    assert warn is not None
    with pytest.raises(CapitalConfigError):
        validate_capital_startup_config(capital_com_env="live", base_url=DEMO_BASE_URL)


def test_task4_prevents_mixing_demo_live_or_unverified_legacy_cache_and_scrubs_logs(tmp_path, caplog):
    cache_csv = tmp_path / "us100_minute_5.csv"
    state_json = tmp_path / "us100_minute_5_state.json"

    t_seed = datetime(2026, 11, 20, 14, 30, tzinfo=timezone.utc)
    seed_out = prices_to_dataframe([_make_price_bar(t_seed)]).copy()
    seed_out["timestamp"] = seed_out["timestamp"].dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    seed_out.to_csv(cache_csv, index=False)

    # 1. Legacy state without capital_env -> flagged as UNVERIFIED_PROVENANCE and refused
    state_json.write_text(json.dumps({"epic": "US100", "backfill_complete": True}), encoding="utf-8")
    prov = inspect_cache_provenance(cache_csv, expected_env="live")
    assert prov["status"] == "UNVERIFIED_PROVENANCE"
    assert prov["verified"] is False

    live_cfg = CapitalConfig(
        env="live",
        base_url=LIVE_BASE_URL,
        api_key="SECRET_KEY_XYZ",
        identifier="SECRET_USER_XYZ",
        password="SECRET_PASS_XYZ",
    )
    mock_http = _make_auth_and_http_mock([_empty_404_resp()])
    live_client = CapitalComClient(live_cfg, http_client=mock_http, session_min_interval=0.0, general_min_interval=0.0)

    with pytest.raises(CapitalDataError, match="lacks environment provenance"):
        download_history_resumable(client=live_client, cache_path=cache_csv)

    # 2. Explicit demo state cannot be mixed with live client
    state_json.write_text(json.dumps({"capital_env": "demo", "backfill_complete": True}), encoding="utf-8")
    with pytest.raises(CapitalDataError, match="Refusing to mix"):
        download_history_resumable(client=live_client, cache_path=cache_csv)

    # 3. Authentication logs explicit env without any secret strings
    with caplog.at_level(logging.INFO, logger="orb_us100.data"):
        live_client.authenticate(force=True)
    log_text = caplog.text
    assert "env=live" in log_text
    assert "SECRET_KEY_XYZ" not in log_text
    assert "SECRET_USER_XYZ" not in log_text
    assert "SECRET_PASS_XYZ" not in log_text
    assert "cst_test_secret" not in log_text


# ---------------------------------------------------------------------------
# Task 5 — US Equity Holiday & Early-Close Calendar
# ---------------------------------------------------------------------------


def test_task5_us_equity_calendar_holidays_early_closes_weekends_and_dst():
    # Normal weekday
    normal = get_session_schedule(date(2026, 12, 3))
    assert normal.is_trading_day is True
    assert normal.is_early_close is False
    assert normal.close_et == time(16, 0)

    # Weekends
    assert get_session_schedule(date(2026, 12, 5)).is_weekend is True
    assert get_session_schedule(date(2026, 12, 6)).is_trading_day is False

    # Official holidays + special mourning closure
    for hol in (
        date(2025, 1, 1),   # New Year's Day
        date(2025, 1, 9),   # Jimmy Carter National Day of Mourning
        date(2025, 1, 20),  # MLK Day
        date(2025, 4, 18),  # Good Friday
        date(2025, 6, 19),  # Juneteenth
        date(2025, 7, 4),   # Independence Day
        date(2025, 11, 27), # Thanksgiving
        date(2025, 12, 25), # Christmas
        date(2026, 7, 3),   # July 4 2026 observed Friday
    ):
        assert is_us_equity_holiday(hol) is True, f"Expected holiday: {hol}"
        assert get_session_schedule(hol).is_trading_day is False

    # Early closes (13:00 ET)
    for ec in (date(2025, 7, 3), date(2025, 11, 28), date(2024, 12, 24), date(2025, 12, 24)):
        assert is_us_equity_early_close(ec) is True, f"Expected early close: {ec}"
        assert get_session_schedule(ec).close_et == time(13, 0)

    # 2026-12-24 is Thursday -> 13:00 ET early close; 2021-12-24 was Friday (Christmas observed) -> full holiday
    assert is_us_equity_early_close(date(2026, 12, 24)) is True
    assert is_us_equity_holiday(date(2021, 12, 24)) is True
    assert is_us_equity_early_close(date(2021, 12, 24)) is False

    # Session completion check on early-close day in EST (UTC-5): 13:00 ET == 18:00 UTC
    assert is_session_completed_et(date(2025, 12, 24), datetime(2025, 12, 24, 17, 59, tzinfo=timezone.utc)) is False
    assert is_session_completed_et(date(2025, 12, 24), datetime(2025, 12, 24, 18, 0, tzinfo=timezone.utc)) is True

    # DST check: July 3 (EDT, UTC-4) 13:00 ET == 17:00 UTC
    assert is_session_completed_et(date(2025, 7, 3), datetime(2025, 7, 3, 16, 59, tzinfo=timezone.utc)) is False
    assert is_session_completed_et(date(2025, 7, 3), datetime(2025, 7, 3, 17, 0, tzinfo=timezone.utc)) is True


def test_task5_orb_skips_holidays_and_truncates_cfd_early_close_sessions():
    # 1. Holiday (Thanksgiving 2025-11-27) even with full CFD bars generates ZERO signals
    holiday_df = _build_et_session_bars(date(2025, 11, 27), start_hm=(9, 30), end_hm=(15, 55))
    loaded_hol = prepare_cash_session_bars(holiday_df, apply_us_calendar=False)
    hol_views = dataframe_to_bar_views(loaded_hol.bars)
    hol_eval = evaluate_day(hol_views, prior_atr14=200.0, params=ORBParams(or_minutes=5, target_R=3.0, max_trades_per_day=1))
    assert hol_eval.skipped_reason == "us_market_holiday"
    assert hol_eval.trades == []

    # 2. Early-close day (Christmas Eve 2025-12-24) where Capital.com CFD printed bars until 13:10 ET:
    # must truncate at 13:00 ET and time-exit at 12:50 ET before cash close.
    ec_df = _build_et_session_bars(date(2025, 12, 24), start_hm=(9, 30), end_hm=(13, 10))
    loaded_ec = prepare_cash_session_bars(ec_df, apply_us_calendar=False)
    ec_views = dataframe_to_bar_views(loaded_ec.bars)
    ec_eval = evaluate_day(ec_views, prior_atr14=200.0, params=ORBParams(or_minutes=5, target_R=3.0, max_trades_per_day=1))
    assert ec_eval.skipped_reason is None
    assert len(ec_eval.trades) == 1
    assert ec_eval.trades[0].exit_reason == "TIME_EXIT"
    assert ec_eval.trades[0].exit_time.astimezone(NY_TZ).time() == time(12, 50)

    # 3. Session cutoff at 11:30 ET: breakout at 11:30 ET must NOT enter
    normal_d = date(2025, 12, 10)
    cutoff_rows = []
    cur = datetime(normal_d.year, normal_d.month, normal_d.day, 9, 30, tzinfo=NY_TZ)
    end_dt = datetime(normal_d.year, normal_d.month, normal_d.day, 15, 55, tzinfo=NY_TZ)
    while cur <= end_dt:
        hm = (cur.hour, cur.minute)
        if hm == (9, 30):
            o, h, l, c = 21000.0, 21020.0, 20990.0, 21010.0  # Green OR (+1)
        elif hm >= (11, 30):
            o, h, l, c = 21010.0, 21030.0, 21009.0, 21025.0  # Breaks above OR at/after 11:30 cutoff
        else:
            o, h, l, c = 21005.0, 21012.0, 21000.0, 21005.0  # Inside OR before 11:30
        cutoff_rows.append(
            {
                "timestamp": cur.astimezone(timezone.utc),
                "open_bid": o - 0.9,
                "high_bid": h - 0.9,
                "low_bid": l - 0.9,
                "close_bid": c - 0.9,
                "open_ask": o + 0.9,
                "high_ask": h + 0.9,
                "low_ask": l + 0.9,
                "close_ask": c + 0.9,
                "volume": 100.0,
            }
        )
        cur += timedelta(minutes=5)
    cutoff_views = dataframe_to_bar_views(prepare_cash_session_bars(pd.DataFrame(cutoff_rows)).bars)
    cutoff_eval = evaluate_day(cutoff_views, prior_atr14=200.0, params=ORBParams(or_minutes=5, target_R=3.0, max_trades_per_day=1))
    assert cutoff_eval.trades == []

    # 4. Backtest with apply_us_calendar=True skips holiday in evaluated results
    combined_df = pd.concat([holiday_df, ec_df], ignore_index=True)
    loaded_both = prepare_cash_session_bars(combined_df, apply_us_calendar=False)
    bt = run_backtest(
        loaded_both.bars,
        ORBParams(or_minutes=5, target_R=3.0, max_trades_per_day=1),
        prior_atr_map={date(2025, 11, 27): 200.0, date(2025, 12, 24): 200.0},
        apply_us_calendar=True,
    )
    assert bt.skipped_days_by_reason.get("us_market_holiday") == 1
    assert bt.traded_days == 1
