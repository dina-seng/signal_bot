# US100 Opening Range Breakout (ORB) Walk-Forward Backtest Report

## 1. Data Coverage & Assumptions
- **Instrument / Epic:** `US100` (Capital.com `live` REST API, `MINUTE_5`)
- **Raw Cached Window (UTC):** `2024-01-01T23:00:00+00:00` to `2026-12-02T15:55:00+00:00` (2.918 years, 211317 5m bars)
- **Bid/Ask OHLC Present:** `True` (spread fallback used: `False`, fallback spread: `1.8` pts)
- **Session Filter:** `09:30-16:00 America/New_York` (DST-safe via `zoneinfo`, weekdays only)
- **Execution & Friction:** Signal evaluated strictly at bar close; fill at next bar open (`ask` for longs, `bid` for shorts); exits on adverse side (`bid` for longs, `ask` for shorts); stop-first tie-breaking if both stop and target touch in one bar; time exit at `15:55 ET` (or `last_bar - 5 min` on early-close days).
- **Walk-Forward Split:**
  - **Train:** `2024-01-22` to `2025-10-08` (444 trading days)
  - **Out-of-Sample (Untouched):** `2025-10-09` to `2026-12-01` (296 trading days)

## 2. Parameters Tested
- **Combinations tested:** 24 (<= 24 limit)
- **Axes covered:** `or_minutes` in `{5, 15, 30}`, `target_R` in `{1.0, 2.0, 3.0, None}`, `stop_type` in `{'range_opposite', 'range_mid'}`, `max_trades_per_day` in `{1, 2, 3, None}`
- **Selected Best Parameters (on Train by daily t-stat):** `or_minutes=15`, `target_R=2.0`, `stop_type=range_opposite`, `max_trades_per_day=1`, `rearm_required=True`, `k_spread=2.0`, `delta=0.0`

### Train Grid Summary (All Combinations Tested)

| N | target_R | stop_type | max_trades | Trades | Win Rate | Total R | PF | Daily t-stat |
| ---: | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 15 | 2.0 | range_opposite | 1 | 326 | 49.1% | +57.89 | 1.40 | +2.67 |
| 5 | 2.0 | range_opposite | 3 | 411 | 42.3% | +58.57 | 1.26 | +2.17 |
| 5 | 2.0 | range_opposite | None | 411 | 42.3% | +58.57 | 1.26 | +2.17 |
| 5 | 2.0 | range_opposite | 1 | 358 | 42.7% | +55.16 | 1.28 | +2.15 |
| 5 | 2.0 | range_mid | 1 | 358 | 39.1% | +54.68 | 1.25 | +2.00 |
| 15 | None | range_opposite | 1 | 326 | 46.9% | +49.49 | 1.33 | +1.99 |
| 15 | 3.0 | range_opposite | 1 | 326 | 46.9% | +44.40 | 1.29 | +1.94 |
| 5 | 2.0 | range_opposite | 2 | 408 | 41.9% | +52.57 | 1.23 | +1.93 |
| 15 | 1.0 | range_opposite | 1 | 326 | 55.5% | +31.93 | 1.25 | +1.92 |
| 30 | 1.0 | range_opposite | 1 | 288 | 55.6% | +26.35 | 1.27 | +1.86 |
| 5 | 3.0 | range_opposite | 1 | 358 | 39.7% | +51.65 | 1.25 | +1.80 |
| 5 | 1.0 | range_opposite | 1 | 358 | 54.2% | +31.27 | 1.20 | +1.68 |
| 15 | 2.0 | range_mid | 1 | 326 | 39.6% | +40.21 | 1.21 | +1.61 |
| 5 | None | range_opposite | 1 | 358 | 38.3% | +49.79 | 1.24 | +1.54 |
| 15 | None | range_mid | 1 | 326 | 33.1% | +54.13 | 1.26 | +1.54 |
| 5 | None | range_opposite | 3 | 410 | 37.8% | +51.58 | 1.21 | +1.51 |
| 5 | None | range_opposite | None | 410 | 37.8% | +51.58 | 1.21 | +1.51 |
| 30 | 3.0 | range_opposite | 1 | 288 | 50.7% | +24.39 | 1.22 | +1.38 |
| 30 | None | range_opposite | 1 | 288 | 50.7% | +23.33 | 1.22 | +1.30 |
| 5 | None | range_opposite | 2 | 407 | 37.3% | +43.33 | 1.18 | +1.27 |
| 30 | 2.0 | range_opposite | 1 | 288 | 51.0% | +20.78 | 1.19 | +1.26 |
| 5 | None | range_mid | 1 | 358 | 26.3% | +44.96 | 1.17 | +1.01 |
| 30 | 2.0 | range_mid | 1 | 288 | 41.0% | +13.20 | 1.08 | +0.62 |
| 30 | None | range_mid | 1 | 288 | 38.9% | +15.57 | 1.10 | +0.60 |

## 3. Train vs Out-of-Sample Results

### Train Period (In-Sample Selected) (2024-01-22 to 2025-10-08, 444 session days, 326 traded days)

| Scope | Count | Win Rate | Avg R | Total R | Profit Factor | Max DD (R) | Longest Losing Streak | t-stat |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Per Trade | 326 | 49.1% | +0.1776 | +57.89 | 1.40 | 10.74 | 8 | +2.68 |
| Per Day (All Sessions) | 444 | 36.0% | +0.1304 | +57.89 | 1.40 | 10.74 | 5 | +2.67 |
| Per Day (Traded Days) | 326 | 49.1% | +0.1776 | +57.89 | 1.40 | 10.74 | 8 | +2.68 |

**Breakdown by Trade Number Within Day:**

| Trade # | Count | Win Rate | Avg R | Total R | Profit Factor |
| --- | ---: | ---: | ---: | ---: | ---: |
| 1st | 326 | 49.1% | +0.1776 | +57.89 | 1.40 |
| 2nd | 0 | 0.0% | +0.0000 | +0.00 | 0.00 |
| 3rd | 0 | 0.0% | +0.0000 | +0.00 | 0.00 |
| 4th+ | 0 | 0.0% | +0.0000 | +0.00 | 0.00 |

**Breakdown by Exit Reason:**

| Exit Reason | Count | Win Rate | Avg R | Total R |
| --- | ---: | ---: | ---: | ---: |
| STOP | 136 | 0.0% | -1.0006 | -136.08 |
| TARGET | 65 | 100.0% | +2.0000 | +130.00 |
| TIME_EXIT | 125 | 76.0% | +0.5118 | +63.98 |

### Out-of-Sample Period (Untouched) (2025-10-09 to 2026-12-01, 296 session days, 204 traded days)

| Scope | Count | Win Rate | Avg R | Total R | Profit Factor | Max DD (R) | Longest Losing Streak | t-stat |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Per Trade | 204 | 44.1% | -0.0158 | -3.23 | 0.97 | 22.94 | 6 | -0.22 |
| Per Day (All Sessions) | 296 | 30.4% | -0.0109 | -3.23 | 0.97 | 22.94 | 5 | -0.22 |
| Per Day (Traded Days) | 204 | 44.1% | -0.0158 | -3.23 | 0.97 | 22.94 | 6 | -0.22 |

**Breakdown by Trade Number Within Day:**

| Trade # | Count | Win Rate | Avg R | Total R | Profit Factor |
| --- | ---: | ---: | ---: | ---: | ---: |
| 1st | 204 | 44.1% | -0.0158 | -3.23 | 0.97 |
| 2nd | 0 | 0.0% | +0.0000 | +0.00 | 0.00 |
| 3rd | 0 | 0.0% | +0.0000 | +0.00 | 0.00 |
| 4th+ | 0 | 0.0% | +0.0000 | +0.00 | 0.00 |

**Breakdown by Exit Reason:**

| Exit Reason | Count | Win Rate | Avg R | Total R |
| --- | ---: | ---: | ---: | ---: |
| STOP | 83 | 0.0% | -1.0000 | -83.00 |
| TARGET | 19 | 100.0% | +2.0000 | +38.00 |
| TIME_EXIT | 102 | 69.6% | +0.4095 | +41.77 |

## 4. Range-Ratio Skip Filter Sensitivity (One at a Time)

| Filter | Train Trades | Train Total R | Train Daily t | OOS Trades | OOS Total R | OOS Daily t |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| rho_min=0.05 | 326 | +57.89 | +2.67 | 204 | -3.23 | -0.22 |
| rho_max=0.35 | 252 | +47.18 | +2.38 | 135 | -12.24 | -0.98 |

## 5. Limitations & Notes
- Capital.com US100 is a 24-hour CFD index quote rather than a primary Nasdaq cash exchange feed; US market holidays (when cash equities are closed) still produce CFD quotes unless filtered by a dedicated NYSE holiday calendar.
- Capital.com `MINUTE_5` historical depth covers `2.918 years` (`2024-01-01T23:00:00+00:00` to `2026-12-02T15:55:00+00:00`), which limits multi-cycle regime coverage compared to 5–10 year equity datasets.
- Backtest results are net of actual bar bid/ask spreads at fill/exit bars, before overnight financing (intraday flat by 15:55 ET).
