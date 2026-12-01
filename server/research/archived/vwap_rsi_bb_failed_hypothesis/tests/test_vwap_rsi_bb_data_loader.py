"""Unit tests for the isolated VWAP + RSI + BB data_loader module."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

try:
    import pandas_ta as ta  # type: ignore[import-untyped]
except ImportError:
    import pandas_ta_classic as ta  # type: ignore[import-untyped]

from app.services.strategies.vwap_rsi_bb.data_loader import (
    OUTPUT_COLUMNS,
    fetch_ohlcv_yfinance,
    load_and_prepare_data,
    prepare_data,
)


def _make_ohlcv_df(periods: int = 120, seed: int = 7) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    timestamps = pd.date_range("2026-01-01", periods=periods, freq="1h", tz="UTC")
    close = 100.0 + np.cumsum(rng.normal(0.0, 0.5, size=periods))
    return pd.DataFrame(
        {
            "timestamp": timestamps,
            "open": close + rng.normal(0.0, 0.1, size=periods),
            "high": close + np.abs(rng.normal(0.4, 0.1, size=periods)),
            "low": close - np.abs(rng.normal(0.4, 0.1, size=periods)),
            "close": close,
            "volume": rng.integers(500, 5_000, size=periods).astype(float),
        }
    )


def test_prepare_data_columns_no_nans_and_sorted() -> None:
    raw = _make_ohlcv_df(periods=120)
    # Shuffle rows and duplicate one timestamp to verify deterministic sorting/dedup.
    shuffled = pd.concat([raw.iloc[::-1], raw.iloc[[10]]], ignore_index=True)

    result = prepare_data(shuffled)

    assert list(result.columns) == OUTPUT_COLUMNS
    assert int(result.isna().sum().sum()) == 0
    assert result["timestamp"].is_monotonic_increasing
    assert not result["timestamp"].duplicated().any()
    assert len(result) == 120 - 49  # ema_50 needs 50 bars -> first 49 dropped


def test_prepare_data_matches_pandas_ta_values() -> None:
    raw = _make_ohlcv_df(periods=100, seed=99)
    result = prepare_data(raw)

    indexed = raw.set_index("timestamp")
    expected_ema = ta.ema(indexed["close"], length=50)
    expected_bb = ta.bbands(indexed["close"], length=20, std=2.0)
    expected_rsi = ta.rsi(indexed["close"], length=14)
    expected_vwap = ta.vwap(
        indexed["high"], indexed["low"], indexed["close"], indexed["volume"], anchor="D"
    )

    last_ts = result["timestamp"].iloc[-1]
    assert result["ema_50"].iloc[-1] == pytest.approx(expected_ema.loc[last_ts])
    assert result["bb_lower"].iloc[-1] == pytest.approx(expected_bb["BBL_20_2.0"].loc[last_ts])
    assert result["bb_middle"].iloc[-1] == pytest.approx(expected_bb["BBM_20_2.0"].loc[last_ts])
    assert result["bb_upper"].iloc[-1] == pytest.approx(expected_bb["BBU_20_2.0"].loc[last_ts])
    assert result["rsi_14"].iloc[-1] == pytest.approx(expected_rsi.loc[last_ts])
    assert result["vwap"].iloc[-1] == pytest.approx(expected_vwap.loc[last_ts])


def test_prepare_data_accepts_datetime_index_and_multiindex_columns() -> None:
    raw = _make_ohlcv_df(periods=80).set_index("timestamp")
    raw.columns = pd.MultiIndex.from_tuples(
        [(col.capitalize(), "SPY") for col in raw.columns]
    )

    result = prepare_data(raw)

    assert list(result.columns) == OUTPUT_COLUMNS
    assert int(result.isna().sum().sum()) == 0
    assert (result["bb_lower"] <= result["bb_middle"]).all()
    assert (result["bb_middle"] <= result["bb_upper"]).all()


def test_prepare_data_validation_errors() -> None:
    with pytest.raises(ValueError, match="empty"):
        prepare_data(pd.DataFrame())

    missing_vol = _make_ohlcv_df(periods=80).drop(columns=["volume"])
    with pytest.raises(ValueError, match="Missing required OHLCV columns"):
        prepare_data(missing_vol)

    zero_vol = _make_ohlcv_df(periods=80)
    zero_vol["volume"] = 0.0
    with pytest.raises(ValueError, match="volume"):
        prepare_data(zero_vol)

    too_short = _make_ohlcv_df(periods=30)
    with pytest.raises(ValueError, match="No rows remain"):
        prepare_data(too_short)


def test_fetch_and_load_yfinance_mocked(monkeypatch: pytest.MonkeyPatch) -> None:
    sample = _make_ohlcv_df(periods=90).set_index("timestamp")
    sample.columns = ["Open", "High", "Low", "Close", "Volume"]

    import yfinance as yf

    monkeypatch.setattr(yf, "download", lambda **kwargs: sample)

    fetched = fetch_ohlcv_yfinance("SPY", interval="1h", period="60d")
    assert "timestamp" in fetched.columns
    assert len(fetched) == 90

    prepared = load_and_prepare_data("SPY", interval="1h", period="60d")
    assert list(prepared.columns) == OUTPUT_COLUMNS
    assert int(prepared.isna().sum().sum()) == 0
