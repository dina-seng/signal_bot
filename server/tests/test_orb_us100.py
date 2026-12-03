"""Targeted unit tests for the independent orb_us100 research package."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

from orb_us100.backtest import compute_metric_summary, run_backtest
from orb_us100.bars import NY_TZ, compute_prior_daily_atr, prepare_cash_session_bars
from orb_us100.params import ORBParams
from orb_us100.signal import dataframe_to_bar_views, evaluate_day
from orb_us100.sizing import calculate_position_size


def _build_session_df(
    session_day: date,
    bar_specs: List[Dict[str, Any]],
    spread: float = 2.0,
) -> pd.DataFrame:
    """Build a raw bid/ask DataFrame from ET bar specs (start_hm, o, h, l, c)."""
    rows: List[Dict[str, Any]] = []
    half = spread / 2.0
    for spec in bar_specs:
        hh, mm = spec["hm"]
        dt_et = datetime(session_day.year, session_day.month, session_day.day, hh, mm, tzinfo=NY_TZ)
        dt_utc = dt_et.astimezone(timezone.utc)
        o, h, l, c = float(spec["o"]), float(spec["h"]), float(spec["l"]), float(spec["c"])
        rows.append(
            {
                "timestamp": dt_utc,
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
    return pd.DataFrame(rows)


def _pad_day_specs(
    first_bars: List[Dict[str, Any]],
    end_hm: tuple[int, int] = (15, 55),
    flat_price: float = 20005.0,
) -> List[Dict[str, Any]]:
    """Pad 5-minute bars after the provided bars up to end_hm inclusive."""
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


# 1. No-lookahead: signal at bar close, fill at next bar open + prior-day ATR14
def test_no_lookahead_signal_close_fill_next_open_and_prior_atr():
    day = date(2025, 4, 15)
    specs = _pad_day_specs(
        [
            # 09:30 OR bar: O=20000, H=20010, L=19990, C=20005 (+1 bias)
            {"hm": (9, 30), "o": 20000, "h": 20010, "l": 19990, "c": 20005},
            # 09:35 inside range
            {"hm": (9, 35), "o": 20005, "h": 20009, "l": 20001, "c": 20008},
            # 09:40 closes above H=20010 -> signal fires at 09:40 close (09:45 ET)
            {"hm": (9, 40), "o": 20008, "h": 20020, "l": 20007, "c": 20015},
            # 09:45 opens at 20018 -> fill MUST occur at 09:45 open ask (20019.0), NOT 09:40 close!
            {"hm": (9, 45), "o": 20018, "h": 20022, "l": 20014, "c": 20021},
        ]
    )
    raw = _build_session_df(day, specs, spread=2.0)
    loaded = prepare_cash_session_bars(raw)
    bars = dataframe_to_bar_views(loaded.bars)

    params = ORBParams(or_minutes=5, target_R=None, max_trades_per_day=1)
    res = evaluate_day(bars, prior_atr14=200.0, params=params)
    assert len(res.trades) == 1
    t = res.trades[0]
    assert t.signal_time == datetime(2025, 4, 15, 13, 40, tzinfo=timezone.utc)
    assert t.entry_time == datetime(2025, 4, 15, 13, 45, tzinfo=timezone.utc)
    assert t.entry_price == pytest.approx(20019.0)  # 09:45 open (20018) + half spread (1.0)

    # Prior-day ATR14 check: day 15 ATR must not exist until 15 prior days completed
    multi_frames = []
    start_d = date(2025, 4, 1)
    created = 0
    cur_d = start_d
    while created < 16:
        if cur_d.weekday() < 5:
            # Make day 15 have a huge range; day 15 itself must NOT see that huge range in its own ATR!
            rng = 500.0 if created == 14 else 20.0
            day_df = _build_session_df(
                cur_d,
                [
                    {"hm": (9, 30), "o": 20000, "h": 20000 + rng, "l": 20000 - rng, "c": 20005},
                    {"hm": (15, 55), "o": 20005, "h": 20006, "l": 20004, "c": 20005},
                ],
            )
            multi_frames.append(day_df)
            created += 1
        cur_d += timedelta(days=1)

    all_cash = prepare_cash_session_bars(pd.concat(multi_frames, ignore_index=True)).bars
    atr_map = compute_prior_daily_atr(all_cash, period=14)
    sorted_dates = sorted(all_cash["session_date"].unique())
    assert len(atr_map) == 2  # Days index 14 and 15 (0-based) have prior ATR
    # Day 14 (the huge-range day) still sees ATR from days 0..13 (40.0), NOT 1000.0!
    assert atr_map[sorted_dates[14]] == pytest.approx(40.0)
    # Day 15 now incorporates Day 14's 1000.0 TR via Wilder smoothing
    assert atr_map[sorted_dates[15]] > 40.0


# 2. Spread side: long enters ask, exits bid; short enters bid, exits ask
def test_spread_side_long_ask_bid_and_short_bid_ask():
    day = date(2025, 5, 6)
    # Case A: Long trade with spread=4.0 (half=2.0)
    long_specs = _pad_day_specs(
        [
            {"hm": (9, 30), "o": 20000, "h": 20010, "l": 19990, "c": 20006},
            {"hm": (9, 35), "o": 20006, "h": 20015, "l": 20005, "c": 20012},  # signal > 20010
            {"hm": (9, 40), "o": 20014, "h": 20016, "l": 20012, "c": 20014},  # enter ask = 20016
        ],
        flat_price=20014.0,  # at 15:55 open mid=20014 -> bid=20012
    )
    long_bars = dataframe_to_bar_views(
        prepare_cash_session_bars(_build_session_df(day, long_specs, spread=4.0)).bars
    )
    res_long = evaluate_day(long_bars, prior_atr14=200.0, params=ORBParams(or_minutes=5, target_R=None))
    assert len(res_long.trades) == 1
    tl = res_long.trades[0]
    assert tl.direction == "BUY"
    assert tl.entry_price == pytest.approx(20016.0)  # ask
    assert tl.exit_price == pytest.approx(20012.0)   # bid at 15:55 time exit
    assert tl.r_multiple < 0  # flat mid price loses the 4pt spread

    # Case B: Short trade with spread=4.0 (half=2.0)
    short_specs = _pad_day_specs(
        [
            {"hm": (9, 30), "o": 20000, "h": 20010, "l": 19990, "c": 19994},
            {"hm": (9, 35), "o": 19994, "h": 19995, "l": 19985, "c": 19988},  # signal < 19990
            {"hm": (9, 40), "o": 19986, "h": 19988, "l": 19984, "c": 19986},  # enter bid = 19984
        ],
        flat_price=19986.0,  # at 15:55 open mid=19986 -> ask=19988
    )
    short_bars = dataframe_to_bar_views(
        prepare_cash_session_bars(_build_session_df(day, short_specs, spread=4.0)).bars
    )
    res_short = evaluate_day(short_bars, prior_atr14=200.0, params=ORBParams(or_minutes=5, target_R=None))
    assert len(res_short.trades) == 1
    ts = res_short.trades[0]
    assert ts.direction == "SELL"
    assert ts.entry_price == pytest.approx(19984.0)  # bid
    assert ts.exit_price == pytest.approx(19988.0)   # ask at 15:55 time exit
    assert ts.r_multiple < 0


# 3. Stop-first when stop and target are both touched in one bar
def test_stop_first_when_stop_and_target_both_touched_same_bar():
    day = date(2025, 6, 3)
    specs = _pad_day_specs(
        [
            {"hm": (9, 30), "o": 20000, "h": 20010, "l": 19990, "c": 20006},
            {"hm": (9, 35), "o": 20006, "h": 20014, "l": 20005, "c": 20012},  # signal
            # Fill at 09:40 open ask=20014 (mid 20013 + 1), stop=19990, risk=24, target(1R)=20038
            # In same bar 09:40, low_bid=19988 <= 19990 AND high_bid=20050 >= 20038 -> STOP MUST WIN
            {"hm": (9, 40), "o": 20013, "h": 20051, "l": 19989, "c": 20040},
        ]
    )
    bars = dataframe_to_bar_views(
        prepare_cash_session_bars(_build_session_df(day, specs, spread=2.0)).bars
    )
    res = evaluate_day(
        bars,
        prior_atr14=200.0,
        params=ORBParams(or_minutes=5, target_R=1.0, max_trades_per_day=1),
    )
    assert len(res.trades) == 1
    assert res.trades[0].exit_reason == "STOP"
    assert res.trades[0].r_multiple == pytest.approx(-1.0)


# 4. DST: 09:30 ET maps to 13:30 UTC (EDT) in March-Nov and 14:30 UTC (EST) after Nov transition
def test_dst_march_and_november_transitions():
    # US DST 2025: starts Sun Mar 9, ends Sun Nov 2
    winter_pre_march = date(2025, 3, 7)    # EST (UTC-5): 09:30 ET == 14:30 UTC
    summer_post_march = date(2025, 3, 10)  # EDT (UTC-4): 09:30 ET == 13:30 UTC
    summer_pre_nov = date(2025, 10, 31)    # EDT (UTC-4): 09:30 ET == 13:30 UTC
    winter_post_nov = date(2025, 11, 3)    # EST (UTC-5): 09:30 ET == 14:30 UTC

    raw_rows = [
        # Pre-March 9 (EST): 14:30 UTC is 09:30 ET; 13:30 UTC is 08:30 ET (must be excluded)
        {"timestamp": datetime(2025, 3, 7, 13, 30, tzinfo=timezone.utc), "open": 19000, "high": 19999, "low": 18000, "close": 19000},
        {"timestamp": datetime(2025, 3, 7, 14, 30, tzinfo=timezone.utc), "open": 20000, "high": 20020, "low": 19990, "close": 20010},
        # Post-March 9 (EDT): 13:30 UTC is 09:30 ET
        {"timestamp": datetime(2025, 3, 10, 12, 30, tzinfo=timezone.utc), "open": 19000, "high": 19999, "low": 18000, "close": 19000},
        {"timestamp": datetime(2025, 3, 10, 13, 30, tzinfo=timezone.utc), "open": 20100, "high": 20120, "low": 20090, "close": 20110},
        # Pre-Nov 2 (EDT): 13:30 UTC is 09:30 ET
        {"timestamp": datetime(2025, 10, 31, 13, 30, tzinfo=timezone.utc), "open": 21000, "high": 21020, "low": 20990, "close": 21010},
        # Post-Nov 2 (EST): 14:30 UTC is 09:30 ET; 13:30 UTC is 08:30 ET (must be excluded)
        {"timestamp": datetime(2025, 11, 3, 13, 30, tzinfo=timezone.utc), "open": 19000, "high": 19999, "low": 18000, "close": 19000},
        {"timestamp": datetime(2025, 11, 3, 14, 30, tzinfo=timezone.utc), "open": 21100, "high": 21120, "low": 21090, "close": 21110},
    ]
    loaded = prepare_cash_session_bars(pd.DataFrame(raw_rows), spread_points=2.0)
    assert loaded.used_spread_fallback is True
    df = loaded.bars
    assert list(df["session_date"]) == [
        winter_pre_march,
        summer_post_march,
        summer_pre_nov,
        winter_post_nov,
    ]
    assert all(t == time(9, 30) for t in df["et_time"])
    assert list(df["open"]) == [20000.0, 20100.0, 21000.0, 21100.0]


# 5. Re-arm, max_trades_per_day cap, and daily_loss_limit_R
def test_rearm_required_max_trades_cap_and_daily_loss_limit():
    day = date(2025, 7, 15)
    # OR: L=19990, H=20010, bias=+1
    specs = _pad_day_specs(
        [
            {"hm": (9, 30), "o": 20000, "h": 20010, "l": 19990, "c": 20006},
            # Trade 1 signal (09:35) -> fill 09:40 at ask 20014, stop=19990, risk=24, TP(1R)=20038
            {"hm": (9, 35), "o": 20006, "h": 20015, "l": 20005, "c": 20012},
            # 09:40 hits TP at 20038 (bid >= 20038)
            {"hm": (9, 40), "o": 20013, "h": 20045, "l": 20012, "c": 20040},
            # 09:45 closes OUTSIDE [L,H] at 20025 -> still disarmed! Must NOT re-enter at 09:50
            {"hm": (9, 45), "o": 20040, "h": 20042, "l": 20020, "c": 20025},
            # 09:50 closes INSIDE [L,H] at 20005 -> RE-ARMED!
            {"hm": (9, 50), "o": 20020, "h": 20021, "l": 20000, "c": 20005},
            # 09:55 closes > H at 20015 -> Trade 2 signal! Fill 10:00 at ask 20016
            {"hm": (9, 55), "o": 20005, "h": 20016, "l": 20004, "c": 20015},
            # 10:00 enters and hits STOP at 19990 (-1R)
            {"hm": (10, 0), "o": 20015, "h": 20016, "l": 19988, "c": 19995},
            # 10:05 re-arms inside [L, H]
            {"hm": (10, 5), "o": 19995, "h": 20005, "l": 19992, "c": 20002},
            # 10:10 breaks out again -> Trade 3 signal!
            {"hm": (10, 10), "o": 20002, "h": 20018, "l": 20001, "c": 20016},
            # 10:15 enters and hits STOP (-1R)
            {"hm": (10, 15), "o": 20015, "h": 20017, "l": 19985, "c": 19990},
        ],
        flat_price=20002.0,
    )
    bars = dataframe_to_bar_views(
        prepare_cash_session_bars(_build_session_df(day, specs, spread=2.0)).bars
    )

    # Unlimited trades with re-arm: Trade 1 (+1R at 09:40), 09:45 ignored (not re-armed),
    # Trade 2 (-1R at 10:00), Trade 3 (-1R at 10:15) -> 3 trades total
    res_unlim = evaluate_day(
        bars,
        prior_atr14=200.0,
        params=ORBParams(or_minutes=5, target_R=1.0, max_trades_per_day=None, rearm_required=True),
    )
    assert len(res_unlim.trades) == 3
    assert res_unlim.trades[1].entry_time == datetime(2025, 7, 15, 14, 0, tzinfo=timezone.utc)  # 10:00 ET, NOT 09:50 ET!

    # max_trades_per_day=2 caps at 2 trades
    res_cap2 = evaluate_day(
        bars,
        prior_atr14=200.0,
        params=ORBParams(or_minutes=5, target_R=1.0, max_trades_per_day=2, rearm_required=True),
    )
    assert len(res_cap2.trades) == 2

    # daily_loss_limit_R=0.5 with Trade 1 stopping out -> stops trading after Trade 1 (-1R <= -0.5R)
    loss_specs = _pad_day_specs(
        [
            {"hm": (9, 30), "o": 20000, "h": 20010, "l": 19990, "c": 20006},
            {"hm": (9, 35), "o": 20006, "h": 20015, "l": 20005, "c": 20012},
            {"hm": (9, 40), "o": 20013, "h": 20015, "l": 19988, "c": 19995},  # STOP (-1R)
            {"hm": (9, 45), "o": 19995, "h": 20005, "l": 19992, "c": 20002},  # re-arms
            {"hm": (9, 50), "o": 20002, "h": 20018, "l": 20001, "c": 20016},  # would trigger Trade 2
        ],
        flat_price=20002.0,
    )
    loss_bars = dataframe_to_bar_views(
        prepare_cash_session_bars(_build_session_df(day, loss_specs, spread=2.0)).bars
    )
    res_loss_limit = evaluate_day(
        loss_bars,
        prior_atr14=200.0,
        params=ORBParams(or_minutes=5, target_R=2.0, daily_loss_limit_R=0.5),
    )
    assert len(res_loss_limit.trades) == 1
    assert res_loss_limit.trades[0].exit_reason == "STOP"


# 6. Time exit at 15:55 ET and on a half-day (last bar - 5 min)
def test_time_exit_full_day_and_half_day():
    # Full day -> exit at 15:55 ET
    full_day = date(2025, 8, 5)
    full_specs = _pad_day_specs(
        [
            {"hm": (9, 30), "o": 20000, "h": 20010, "l": 19990, "c": 20006},
            {"hm": (9, 35), "o": 20006, "h": 20015, "l": 20005, "c": 20012},
        ],
        end_hm=(15, 55),
        flat_price=20020.0,
    )
    full_bars = dataframe_to_bar_views(
        prepare_cash_session_bars(_build_session_df(full_day, full_specs, spread=2.0)).bars
    )
    res_full = evaluate_day(full_bars, prior_atr14=200.0, params=ORBParams(or_minutes=5, target_R=None))
    assert len(res_full.trades) == 1
    assert res_full.trades[0].exit_reason == "TIME_EXIT"
    assert res_full.trades[0].exit_time.astimezone(NY_TZ).time() == time(15, 55)

    # Half-day (e.g. session bars end at 12:55 ET -> last bar - 5 min = 12:50 ET)
    half_day = date(2025, 11, 28)  # Day after Thanksgiving
    half_specs = _pad_day_specs(
        [
            {"hm": (9, 30), "o": 20000, "h": 20010, "l": 19990, "c": 20006},
            {"hm": (9, 35), "o": 20006, "h": 20015, "l": 20005, "c": 20012},
        ],
        end_hm=(12, 55),
        flat_price=20020.0,
    )
    half_bars = dataframe_to_bar_views(
        prepare_cash_session_bars(_build_session_df(half_day, half_specs, spread=2.0)).bars
    )
    res_half = evaluate_day(half_bars, prior_atr14=200.0, params=ORBParams(or_minutes=5, target_R=None))
    assert len(res_half.trades) == 1
    assert res_half.trades[0].exit_reason == "TIME_EXIT"
    assert res_half.trades[0].exit_time.astimezone(NY_TZ).time() == time(12, 50)


# 7. Sizing: rounding down and leverage cap
def test_sizing_floor_and_leverage_cap():
    # Risk-limited case: equity=10_000, risk_fraction=0.01 ($100), stop_distance=30, point_value=1
    # raw = 100 / 30 = 3.3333... -> floored to 0.1 step = 3.3
    s1 = calculate_position_size(
        equity=10_000.0,
        risk_fraction=0.01,
        stop_distance=30.0,
        entry_price=20_000.0,
        point_value=1.0,
        lot_step=0.1,
        min_lot=0.1,
        max_leverage=20.0,
    )
    assert s1.capped_by_leverage is False
    assert s1.units == pytest.approx(3.3)
    assert s1.estimated_risk_cash <= 100.0 + 1e-9

    # Leverage-capped case: tiny stop_distance=1.0 -> raw risk units = 100.0,
    # but max_leverage=20 -> max notional = 200_000 / 20_000 = 10.0 units
    s2 = calculate_position_size(
        equity=10_000.0,
        risk_fraction=0.01,
        stop_distance=1.0,
        entry_price=20_000.0,
        point_value=1.0,
        lot_step=0.1,
        min_lot=0.1,
        max_leverage=20.0,
    )
    assert s2.capped_by_leverage is True
    assert s2.units == pytest.approx(10.0)
    assert s2.notional_value <= 200_000.0 + 1e-9

    # Below min_lot returns 0.0
    s3 = calculate_position_size(
        equity=100.0,
        risk_fraction=0.01,
        stop_distance=50.0,
        entry_price=20_000.0,
        point_value=1.0,
        lot_step=0.1,
        min_lot=0.1,
        max_leverage=20.0,
    )
    assert s3.units == 0.0


def test_metrics_t_stat_and_profit_factor():
    summary = compute_metric_summary([1.0, 2.0, -1.0, 2.0])
    assert summary.count == 4
    assert summary.win_rate == pytest.approx(0.75)
    assert summary.total_R == pytest.approx(4.0)
    assert summary.profit_factor == pytest.approx(5.0)
    assert summary.max_drawdown_R == pytest.approx(1.0)
    assert summary.longest_losing_streak == 1
    assert summary.t_stat > 0


def test_capital_client_reuses_session_and_parses_bid_ask(tmp_path):
    from unittest.mock import MagicMock
    import httpx
    from orb_us100.data import (
        CapitalComClient,
        CapitalConfig,
        download_history_resumable,
    )

    mock_http = MagicMock(spec=httpx.Client)
    auth_resp = MagicMock(spec=httpx.Response)
    auth_resp.status_code = 200
    auth_resp.headers = httpx.Headers({"CST": "cst_demo", "X-SECURITY-TOKEN": "sec_demo"})

    mkt_resp = MagicMock(spec=httpx.Response)
    mkt_resp.status_code = 200
    mkt_resp.json.return_value = {"markets": [{"epic": "US100", "instrumentName": "US Tech 100"}]}

    price_resp = MagicMock(spec=httpx.Response)
    price_resp.status_code = 200
    price_resp.json.return_value = {
        "prices": [
            {
                "snapshotTimeUTC": "2026-11-02T14:30:00",
                "openPrice": {"bid": 25000.0, "ask": 25001.8},
                "highPrice": {"bid": 25010.0, "ask": 25011.8},
                "lowPrice": {"bid": 24995.0, "ask": 24996.8},
                "closePrice": {"bid": 25005.0, "ask": 25006.8},
                "lastTradedVolume": 321,
            }
        ]
    }
    empty_resp = MagicMock(spec=httpx.Response)
    empty_resp.status_code = 404
    empty_resp.json.return_value = {"errorCode": "error.prices.not-found"}

    mock_http.post.return_value = auth_resp
    mock_http.get.side_effect = [mkt_resp, price_resp, empty_resp, empty_resp]

    cfg = CapitalConfig(
        env="demo",
        base_url="https://demo-api-capital.backend-capital.com",
        api_key="k",
        identifier="id",
        password="pw",
    )
    client = CapitalComClient(
        config=cfg,
        http_client=mock_http,
        session_min_interval=0.0,
        general_min_interval=0.0,
    )
    epic_info = client.search_epic("US100")
    assert epic_info["epic"] == "US100"

    cache_csv = tmp_path / "us100_m5.csv"
    df, summary = download_history_resumable(
        client=client,
        epic="US100",
        resolution="MINUTE_5",
        cache_path=cache_csv,
        end_utc=datetime(2026, 11, 2, 15, 0, tzinfo=timezone.utc),
        earliest_probe_utc=datetime(2026, 10, 30, 0, 0, tzinfo=timezone.utc),
        chunk_days=3,
        max_consecutive_empty_chunks=2,
    )
    # Authenticated once and reused tokens across all GET requests
    assert mock_http.post.call_count == 1
    assert len(df) == 1
    assert summary["has_bid_ask"] is True
    assert df["close_ask"].iloc[0] - df["close_bid"].iloc[0] == pytest.approx(1.8)


def test_preregistered_config_loads_exact_locked_parameters():
    from orb_us100.params import load_preregistered_config

    prereg_date, params, meta = load_preregistered_config()
    assert prereg_date == date(2026, 12, 3)
    assert meta["epic"] == "US100"
    assert params.or_minutes == 5
    assert params.target_R == pytest.approx(3.0)
    assert params.stop_type == "range_opposite"
    assert params.max_trades_per_day == 1
    assert params.rearm_required is True
    assert params.buffer_points == pytest.approx(0.0)
    assert params.delta == pytest.approx(0.0)


def test_shadow_runner_appends_only_after_preregistered_date_idempotently(tmp_path, test_db_session):
    from research.archive.run_orb_us100_shadow import SHADOW_LOG_COLUMNS, run_shadow_once

    # Build 15 prior warmup days (before 2026-12-03) + 1 day ON 2026-12-03 (must be excluded)
    # + 1 completed day AFTER 2026-12-03 (2026-12-04, must be included).
    frames = []
    cur = date(2026, 11, 10)
    while cur <= date(2026, 12, 4):
        if cur.weekday() < 5:
            if cur == date(2026, 12, 4):
                specs = _pad_day_specs(
                    [
                        {"hm": (9, 30), "o": 20000, "h": 20010, "l": 19990, "c": 20006},
                        {"hm": (9, 35), "o": 20006, "h": 20016, "l": 20005, "c": 20014},
                        {"hm": (9, 40), "o": 20015, "h": 20105, "l": 20014, "c": 20098},  # hits 3R TP
                    ]
                )
            else:
                specs = _pad_day_specs(
                    [
                        {"hm": (9, 30), "o": 20000, "h": 20010, "l": 19990, "c": 20006},
                        {"hm": (9, 35), "o": 20006, "h": 20016, "l": 20005, "c": 20014},
                    ]
                )
            frames.append(_build_session_df(cur, specs, spread=2.0))
        cur += timedelta(days=1)

    cache_csv = tmp_path / "cache.csv"
    df_all = pd.concat(frames, ignore_index=True)
    df_all["timestamp"] = pd.to_datetime(df_all["timestamp"], utc=True).dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    df_all.to_csv(cache_csv, index=False)

    log_csv = tmp_path / "shadow_log.csv"
    now_after_dec4 = datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc)

    # Rejects --since before preregistered_date
    with pytest.raises(ValueError, match="preregistered_date"):
        run_shadow_once(
            cache_path=cache_csv,
            log_path=log_csv,
            since_date=date(2026, 12, 1),
            skip_download=True,
            now_utc=now_after_dec4,
            db=test_db_session,
        )

    res1 = run_shadow_once(
        cache_path=cache_csv,
        log_path=log_csv,
        skip_download=True,
        now_utc=now_after_dec4,
        send_telegram=False,
        db=test_db_session,
    )
    assert res1["evaluated_sessions_after_since"] == 1
    assert res1["appended_trades"] == 1
    assert res1["total_logged_trades"] == 1
    assert res1["telegram_alerts_sent"] == 0

    logged = pd.read_csv(log_csv)
    assert list(logged.columns) == SHADOW_LOG_COLUMNS
    assert list(logged["date"]) == ["2026-12-04"]
    assert logged["side"].iloc[0] == "BUY"
    assert logged["exit_reason"].iloc[0] == "TARGET"
    assert logged["R"].iloc[0] == pytest.approx(3.0)

    # Second run on same data is idempotent (0 duplicates appended)
    res2 = run_shadow_once(
        cache_path=cache_csv,
        log_path=log_csv,
        skip_download=True,
        now_utc=now_after_dec4,
        send_telegram=False,
        db=test_db_session,
    )
    assert res2["appended_trades"] == 0
    assert res2["total_logged_trades"] == 1


def test_shadow_runner_dispatches_telegram_alert_via_existing_client(tmp_path, test_db_session):
    from app.services.telegram.client import MockTelegramClient
    from orb_us100.telegram_alert import SHADOW_FOOTER
    from research.archive.run_orb_us100_shadow import run_shadow_once

    frames = []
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
            frames.append(_build_session_df(cur, specs, spread=2.0))
        cur += timedelta(days=1)

    cache_csv = tmp_path / "cache.csv"
    df_all = pd.concat(frames, ignore_index=True)
    df_all["timestamp"] = pd.to_datetime(df_all["timestamp"], utc=True).dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    df_all.to_csv(cache_csv, index=False)

    log_csv = tmp_path / "shadow_log.csv"
    mock_tg = MockTelegramClient()
    now_after_dec4 = datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc)

    res1 = run_shadow_once(
        cache_path=cache_csv,
        log_path=log_csv,
        skip_download=True,
        now_utc=now_after_dec4,
        send_telegram=True,
        telegram_client=mock_tg,
        db=test_db_session,
    )
    assert res1["appended_trades"] == 1
    assert res1["telegram_alerts_sent"] == 1
    assert len(mock_tg.sent_messages) == 1

    msg = mock_tg.sent_messages[0]
    assert msg["parse_mode"] == "HTML"
    text = msg["text"]
    assert "US100 ORB SHADOW ALERT" in text
    assert "2026-12-04" in text
    assert "LONG (BUY)" in text
    assert "Entry:" in text and "20016.00" in text
    assert "Stop:" in text and "19990.00" in text
    assert "Net R:" in text and "+3.00 R" in text
    assert SHADOW_FOOTER in text

    # Re-run does NOT resend duplicate Telegram alert
    res2 = run_shadow_once(
        cache_path=cache_csv,
        log_path=log_csv,
        skip_download=True,
        now_utc=now_after_dec4,
        send_telegram=True,
        telegram_client=mock_tg,
        db=test_db_session,
    )
    assert res2["telegram_alerts_sent"] == 0
    assert len(mock_tg.sent_messages) == 1


def test_shadow_evaluation_gate_decisions(tmp_path):
    from research.evaluate_orb_us100_shadow import evaluate_shadow_log

    log_csv = tmp_path / "shadow.csv"

    # 1. < 30 trades -> INSUFFICIENT_SAMPLE
    pd.DataFrame(
        {
            "date": [f"2026-12-{4 + i:02d}" for i in range(10)],
            "side": ["BUY"] * 10,
            "entry": [20000.0] * 10,
            "exit": [20010.0] * 10,
            "R": [1.0] * 10,
            "exit_reason": ["TIME_EXIT"] * 10,
        }
    ).to_csv(log_csv, index=False)
    ev_small = evaluate_shadow_log(log_path=log_csv)
    assert ev_small.decision == "INSUFFICIENT_SAMPLE"
    assert ev_small.trades == 10

    # 2. >= 30 trades, PF > 1.15, daily t >= 1.5 -> CANDIDATE_FOR_PAPER
    rs_pass = [3.0, -1.0, 1.5, -1.0, 2.0, 1.0] * 5  # 30 trades, strong positive PF and t
    dates_30 = [date(2026, 12, 4) + timedelta(days=i) for i in range(30)]
    pd.DataFrame(
        {
            "date": [d.isoformat() for d in dates_30],
            "side": ["BUY"] * 30,
            "entry": [20000.0] * 30,
            "exit": [20010.0] * 30,
            "R": rs_pass,
            "exit_reason": ["TARGET"] * 30,
        }
    ).to_csv(log_csv, index=False)
    ev_pass = evaluate_shadow_log(log_path=log_csv)
    assert ev_pass.trades == 30
    assert ev_pass.profit_factor > 1.15
    assert ev_pass.daily_t_stat >= 1.5
    assert ev_pass.decision == "CANDIDATE_FOR_PAPER"

    # 3. >= 30 trades, PF < 1.0 -> ARCHIVE
    rs_fail = [-1.0, -1.0, 1.0] * 10  # 30 trades, PF = 0.50
    pd.DataFrame(
        {
            "date": [d.isoformat() for d in dates_30],
            "side": ["BUY"] * 30,
            "entry": [20000.0] * 30,
            "exit": [19990.0] * 30,
            "R": rs_fail,
            "exit_reason": ["STOP"] * 30,
        }
    ).to_csv(log_csv, index=False)
    ev_fail = evaluate_shadow_log(log_path=log_csv)
    assert ev_fail.profit_factor < 1.0
    assert ev_fail.decision == "ARCHIVE"

