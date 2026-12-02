# Multi-Asset SMC Long-Only Validation

This document describes the pip-based, multi-asset extension of the SMC
Long-Only Track 1 validation. It covers the asset configuration, the data
pipeline, and how to reproduce the EUR/USD and USD/JPY reports.

## 1. Asset configuration (`ASSET_CONFIG`)

File: `server/app/services/signals/asset_config.py`

All stop geometry is expressed in **pips**, then converted to price units with
the instrument's `pip_size` from `app/services/market_data/symbols.py`. This is
what removes the XAU-scaled constants that previously produced absurd FX stops.

| Symbol | pip_size | min_sl_pips | max_sl_pips | spread (pips) | Notes |
| :--- | ---: | ---: | ---: | ---: | :--- |
| XAU/USD | 0.10 | 200 | 250 | 4.0 ($0.40) | Legacy 20pt / 25pt geometry preserved exactly |
| EUR/USD | 0.0001 | 15 | 25 | 1.0 | 0.0015 / 0.0025 price |
| USD/JPY | 0.01 | 15 | 25 | 1.0 | 0.15 / 0.25 price |
| GBP/USD | 0.0001 | 15 | 25 | 1.4 | Registered, not yet validated |

Gold is bit-for-bit unchanged: 200 pips x 0.10 = the historical 20-point floor,
and 250 x 0.10 = the 25-point cap.

### RiskEngine changes

* `_sl_distance_bounds(symbol)` reads `ASSET_CONFIG` instead of branching on
  `"XAU/USD"`.
* `apply_min_sl_buffer(...)` widens any sub-floor stop to the asset's pip floor
  (all instruments, not just gold).
* `calculate_trade_risk(...)` caps structural distance with the asset's
  `max_sl_distance` rather than the old 2500 / 120 / 100 pip branches.
* When no explicit `gap=` is supplied, the fixed-gap fallback becomes the
  asset's **pip floor**. Previously the gold-scaled 10.0 price units leaked into
  FX, which is 100,000 pips on EUR/USD and always clamped to the cap.

### Position sizing

`RiskEngine.resolve_levels(..., balance, risk_percent)` sizes lots as

```
risk_usd = balance * risk_percent / 100
raw_lots = risk_usd / (sl_distance * contract_size)
lots     = floor(raw_lots, broker lot step)
```

For a $2,000 account at 1% ($20) on EUR/USD with a 15-pip stop:
`20 / (0.0015 * 100000) = 0.1333` → **0.13 lots** (risk ≈ $19.50).

## 2. Data pipeline

Script: `server/scripts/fetch_multiasset_15m.py`

* Twelve Data `time_series`, `interval=15min`, UTC, `order=ASC`, 5,000 bars per
  request (the free-tier maximum).
* Windows are walked **backwards** by `end_date` because the provider returns
  the tail of a requested range; the walk stops at the first bar at or before
  the requested start.
* Free-tier discipline: 7 requests/minute token bucket (plan allows 8), plus a
  per-run credit cap (`--max-credits`, default 400 of the 800/day limit).
* Cache per symbol: `server/data/<symbol>_15m_smc_cache.sqlite3`, with a
  `fetched_windows` audit table recording empty windows and provider errors.
  Nothing is interpolated or padded.

```powershell
cd server
.\.venv\Scripts\python.exe scripts\fetch_multiasset_15m.py `
    --symbols EUR/USD USD/JPY --start 2021-12-01 --end 2026-12-02
```

### Trading calendar

`app/services/market_data/calendar.py` gained `is_fx_market_open` and
`filter_symbol_candles`:

* **FX** trades Sunday 17:00 → Friday 17:00 America/New_York with no weekday
  break; flat (`open == high == low == close`) placeholder bars are dropped.
* **Gold** keeps the existing Friday 17:00 / Sunday 18:00 rules and the
  Mon–Thu maintenance break. `filter_symbol_candles("...", "XAU/USD")` is
  identical to `filter_open_market_candles`.

`resample_ohlc(..., market_open=...)` and
`replay_harness.build_timeframe_series(..., market_open=...)` accept the session
predicate so 1h/4h buckets are complete for FX too.

## 3. Validation harness

Script: `server/scripts/multiasset_validation.py`

* Runs the REAL `ConfluenceEngine._prepare_market_data` + `SMCStrategy.analyze`
  path bar-by-bar with `allow_short=False`.
* Executes through `RiskEngine.resolve_levels` + `apply_min_sl_buffer`, TP at
  `MIN_RR_TP1` (3.0R) from the final stop, one open slot at a time,
  deduplicated by `opportunity_key`, with a 500-bar time stop (a trade that
  neither hits SL nor TP is closed at market so the single slot cannot lock).
* Position sizing uses the **symbol-class broker profile**:
  `exness_standard_xauusd` (100 oz) for gold and `exness_standard_fx`
  (100,000 units) for FX. Without this split, FX lots were floored against the
  gold contract and every USD/JPY trade collapsed to the 0.01-lot minimum,
  risking ~$180 instead of $20.
* Reports: total trades, **signals/week** and **trades/week** (over active ISO
  weeks), win rate, profit factor, expectancy (R and $), net P&L, max drawdown
  (%, R), t-statistic, day-cluster bootstrap CI, per-year breakdown and gates.

```powershell
cd server
.\.venv\Scripts\python.exe scripts\multiasset_validation.py `
    --symbols XAU/USD EUR/USD USD/JPY --balance 2000 --risk-percent 1.0
```

Outputs:

* `reports/smc_multiasset_track1.json`
* `reports/smc_multiasset_track1_report.md`

## 4. Tests

* `tests/test_asset_config.py` — pip geometry, gold parity, FX widening/capping,
  $2,000-at-1% lot sizing, FX calendar, resampler predicate.
* `tests/test_multiasset_validation.py` — harness geometry, single-slot skipping,
  Long-Only enforcement, trades/week + drawdown metrics, credit guard.
