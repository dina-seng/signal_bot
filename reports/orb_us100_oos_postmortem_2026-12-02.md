# US100 ORB — OOS Post-Mortem & Sensitivity Diagnostic

- **Data:** `US100` `MINUTE_5` (`2024-01-01T23:00:00+00:00` to `2026-12-02T15:55:00+00:00`, 2.918 yrs)
- **Train Split:** `2024-01-22` to `2025-10-08` (444 days)
- **OOS Split:** `2025-10-09` to `2026-12-01` (296 days)

## 1. All 24 Parameter Combinations — Train vs OOS

- **OOS PF > 1.00:** `16/24` combinations
- **OOS PF > 1.10:** `11/24` combinations

| Rank (OOS PF) | N | target_R | stop_type | max_trades | Train Trades | Train PF | Train t | OOS Trades | OOS Win% | OOS Total R | OOS Avg R | OOS PF | OOS MaxDD | OOS Daily t |
| ---: | ---: | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 5 | 3.0 | range_opposite | 1 | 358 | 1.25 | +1.80 | 238 | 43.3% | +38.13 | +0.1602 | 1.31 | 6.95 | +1.71 |
| 2 | 5 | None | range_opposite | 1 | 358 | 1.24 | +1.54 | 238 | 42.9% | +34.97 | +0.1469 | 1.28 | 7.92 | +1.48 |
| 3 | 5 | None | range_opposite | 2 | 407 | 1.18 | +1.27 | 263 | 42.6% | +36.74 | +0.1397 | 1.27 | 9.69 | +1.51 |
| 4 | 5 | None | range_opposite | 3 | 410 | 1.21 | +1.51 | 264 | 42.4% | +35.74 | +0.1354 | 1.26 | 9.69 | +1.46 |
| 5 | 5 | None | range_opposite | None | 410 | 1.21 | +1.51 | 264 | 42.4% | +35.74 | +0.1354 | 1.26 | 9.69 | +1.46 |
| 6 | 5 | None | range_mid | 1 | 358 | 1.17 | +1.01 | 238 | 31.5% | +38.89 | +0.1634 | 1.24 | 12.15 | +1.20 |
| 7 | 5 | 2.0 | range_opposite | 2 | 408 | 1.23 | +1.93 | 263 | 43.7% | +26.83 | +0.1020 | 1.20 | 10.07 | +1.32 |
| 8 | 5 | 2.0 | range_opposite | 1 | 358 | 1.28 | +2.15 | 238 | 44.1% | +23.56 | +0.0990 | 1.19 | 9.60 | +1.21 |
| 9 | 5 | 2.0 | range_opposite | 3 | 411 | 1.26 | +2.17 | 264 | 43.6% | +25.83 | +0.0978 | 1.19 | 10.07 | +1.27 |
| 10 | 5 | 2.0 | range_opposite | None | 411 | 1.26 | +2.17 | 264 | 43.6% | +25.83 | +0.0978 | 1.19 | 10.07 | +1.27 |
| 11 | 15 | 2.0 | range_mid | 1 | 326 | 1.21 | +1.61 | 204 | 40.2% | +15.46 | +0.0758 | 1.13 | 21.41 | +0.81 |
| 12 | 30 | 1.0 | range_opposite | 1 | 288 | 1.27 | +1.86 | 185 | 53.0% | +5.82 | +0.0315 | 1.10 | 9.30 | +0.55 |
| 13 | 5 | 2.0 | range_mid | 1 | 358 | 1.25 | +2.00 | 238 | 37.4% | +13.39 | +0.0563 | 1.09 | 15.88 | +0.63 |
| 14 | 5 | 1.0 | range_opposite | 1 | 358 | 1.20 | +1.68 | 238 | 51.3% | +5.46 | +0.0229 | 1.05 | 10.24 | +0.37 |
| 15 | 15 | 1.0 | range_opposite | 1 | 326 | 1.25 | +1.92 | 204 | 50.5% | +1.35 | +0.0066 | 1.02 | 20.52 | +0.11 |
| 16 | 30 | 3.0 | range_opposite | 1 | 288 | 1.22 | +1.38 | 185 | 50.3% | +0.87 | +0.0047 | 1.01 | 9.88 | +0.07 |
| 17 | 30 | 2.0 | range_opposite | 1 | 288 | 1.19 | +1.26 | 185 | 50.3% | -0.11 | -0.0006 | 1.00 | 10.57 | -0.01 |
| 18 | 15 | None | range_mid | 1 | 326 | 1.26 | +1.54 | 204 | 34.3% | -0.39 | -0.0019 | 1.00 | 24.00 | -0.02 |
| 19 | 30 | None | range_opposite | 1 | 288 | 1.22 | +1.30 | 185 | 50.3% | -0.89 | -0.0048 | 0.99 | 11.02 | -0.08 |
| 20 | 15 | 3.0 | range_opposite | 1 | 326 | 1.29 | +1.94 | 204 | 44.1% | -2.43 | -0.0119 | 0.97 | 20.90 | -0.16 |
| 21 | 15 | 2.0 | range_opposite | 1 | 326 | 1.40 | +2.67 | 204 | 44.1% | -3.23 | -0.0158 | 0.97 | 22.94 | -0.22 |
| 22 | 30 | 2.0 | range_mid | 1 | 288 | 1.08 | +0.62 | 185 | 40.0% | -3.77 | -0.0204 | 0.96 | 14.71 | -0.23 |
| 23 | 15 | None | range_opposite | 1 | 326 | 1.33 | +1.99 | 204 | 44.1% | -3.57 | -0.0175 | 0.96 | 21.61 | -0.23 |
| 24 | 30 | None | range_mid | 1 | 288 | 1.10 | +0.60 | 185 | 37.8% | -8.87 | -0.0480 | 0.91 | 15.72 | -0.51 |

## 2. Monthly OOS Breakdown (2025-10 to 2026-12)

### A. Train-Selected Config (`N=15, target_R=2.0, range_opposite, max_trades=1`)

| Month | Days | Trades | Win% | Net R | Avg R | PF | MaxDD (R) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 2025-10 | 17 | 11 | 45.5% | +2.68 | +0.2436 | 1.59 | 2.64 |
| 2025-11 | 20 | 16 | 37.5% | -3.05 | -0.1905 | 0.63 | 4.86 |
| 2025-12 | 22 | 12 | 50.0% | +1.91 | +0.1588 | 1.36 | 4.00 |
| 2026-01 | 21 | 14 | 50.0% | +2.63 | +0.1878 | 1.75 | 1.00 |
| 2026-02 | 20 | 16 | 81.2% | +12.09 | +0.7556 | 9.26 | 1.00 |
| 2026-03 | 22 | 17 | 35.3% | -3.21 | -0.1890 | 0.71 | 6.32 |
| 2026-04 | 21 | 14 | 42.9% | -1.33 | -0.0950 | 0.81 | 2.82 |
| 2026-05 | 21 | 16 | 43.8% | -2.04 | -0.1275 | 0.73 | 3.75 |
| 2026-06 | 22 | 16 | 31.2% | -4.65 | -0.2903 | 0.51 | 7.04 |
| 2026-07 | 23 | 14 | 35.7% | -5.01 | -0.3580 | 0.40 | 5.01 |
| 2026-08 | 21 | 10 | 60.0% | +0.02 | +0.0017 | 1.00 | 2.56 |
| 2026-09 | 22 | 16 | 43.8% | -0.03 | -0.0021 | 1.00 | 4.78 |
| 2026-10 | 22 | 16 | 25.0% | -3.73 | -0.2332 | 0.56 | 5.07 |
| 2026-11 | 21 | 15 | 40.0% | -0.48 | -0.0323 | 0.93 | 2.47 |
| 2026-12 | 1 | 1 | 100.0% | +0.99 | +0.9889 | inf | 0.00 |

### B. Top OOS Combo Comparison (`N=5, target_R=3.0, range_opposite, max_trades=1`)

| Month | Days | Trades | Win% | Net R | Avg R | PF | MaxDD (R) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 2025-10 | 17 | 16 | 37.5% | +0.73 | +0.0453 | 1.08 | 6.32 |
| 2025-11 | 20 | 13 | 53.8% | +5.18 | +0.3983 | 1.86 | 2.00 |
| 2025-12 | 22 | 18 | 38.9% | -0.75 | -0.0419 | 0.93 | 5.00 |
| 2026-01 | 21 | 19 | 36.8% | +0.38 | +0.0199 | 1.04 | 4.36 |
| 2026-02 | 20 | 15 | 60.0% | +6.93 | +0.4620 | 2.15 | 4.61 |
| 2026-03 | 22 | 19 | 31.6% | -1.08 | -0.0570 | 0.92 | 6.00 |
| 2026-04 | 21 | 16 | 37.5% | +0.43 | +0.0267 | 1.04 | 4.50 |
| 2026-05 | 21 | 19 | 52.6% | +5.73 | +0.3015 | 1.64 | 4.77 |
| 2026-06 | 22 | 20 | 40.0% | +3.26 | +0.1630 | 1.27 | 4.19 |
| 2026-07 | 23 | 15 | 33.3% | -1.77 | -0.1177 | 0.82 | 5.12 |
| 2026-08 | 21 | 14 | 50.0% | +0.68 | +0.0484 | 1.12 | 2.50 |
| 2026-09 | 22 | 19 | 47.4% | +7.31 | +0.3850 | 1.87 | 3.00 |
| 2026-10 | 22 | 17 | 41.2% | +0.04 | +0.0022 | 1.00 | 3.42 |
| 2026-11 | 21 | 17 | 52.9% | +12.07 | +0.7100 | 2.92 | 3.37 |
| 2026-12 | 1 | 1 | 0.0% | -1.00 | -1.0000 | 0.00 | 1.00 |

## 3. Ensemble Tests (5m + 15m, `target_R=2.0`, `range_opposite`)

| Variant | Train Count | Train Net R | Train PF | Train Daily t | OOS Count | OOS Win% | OOS Net R | OOS PF | OOS MaxDD | OOS Daily t |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Single 5m (`max_trades=1`) | 358 | +55.16 | 1.28 | +2.15 | 238 | 44.1% | +23.56 | 1.19 | 9.60 | +1.21 |
| Single 15m (`max_trades=1`) | 326 | +57.89 | 1.40 | +2.67 | 204 | 44.1% | -3.23 | 0.97 | 22.94 | -0.22 |
| Ensemble A: First-to-Trigger (`max_trades=1`) | 408 | +70.08 | 1.32 | +2.59 | 262 | 42.7% | +12.29 | 1.09 | 13.46 | +0.62 |
| Ensemble B: 50/50 Daily Blend (5m + 15m) | 444 | +56.53 | 1.37 | +2.74 | 296 | 39.9% | +10.17 | 1.10 | 12.05 | +0.67 |
| Ensemble C: Bias Confluence (5m == 15m -> 15m entry) | 244 | +26.22 | 1.24 | +1.45 | 154 | 44.8% | +0.45 | 1.01 | 14.29 | +0.04 |

## 4. Diagnostic Findings & Recommendation

1. **Robust `N=5` Cluster vs Isolated `N=15` Overfit:** `16/24` combinations have OOS `PF > 1.00` and `11/24` have OOS `PF > 1.10`. Ranks **1–10 in OOS** are all `or_minutes=5`, and **10/10** `N=5` configurations are positive in *both* Train and OOS (`N=5, range_opposite, target_R in {2.0, 3.0, None}` achieves OOS PF `1.19–1.31`, `+23.56 R` to `+38.13 R`, MaxDD `6.95–10.07 R`). By contrast, Train selection picked an isolated `N=15, target_R=2.0` spike (`PF 1.40 -> 0.97`).
2. **Monthly OOS Regime Pattern:** `N=15` did not fail in one single choppy month; after starting `+16.26 R` through `2026-02`, it bled for **5 consecutive months** (`2026-03` to `2026-07`: `-16.84 R`) plus `-3.73 R` in `2026-10`. Over the same window, `N=5, target_R=3.0` was positive in **11 of 15 months** with worst month `-1.77 R`.
3. **Ensemble Effect:** Blending `5m + 15m` (`+10.17 R` / `+12.29 R`, OOS PF `1.09–1.10`) improved on `15m` alone (`-3.23 R`), but diluted pure `5m` (`+23.56 R`, OOS PF `1.19`).
4. **Final Verdict — KEEP AS RESEARCH CANDIDATE (N=5 ONLY), DO NOT DEPLOY LIVE:** Do **not** archive the strategy, because the entire `N=5` family held up out-of-sample. However, do **not** deploy yet either: OOS daily `t`-stats for `N=5` are `+1.21` to `+1.71` (< 2.0), choosing `N=5` after inspecting OOS introduces post-hoc selection bias, and Capital.com 5m history covers only `2.92 years` (`2024–2026`). Next gate before any deployment should be strict forward paper-trading (or pre-registered `N=5` walk-forward / longer-history cross-check).

## 5. Honest Data & Regime Limitation (Missing 2022-Style Bear Market)

- **Missing Bear-Market Regime:** Capital.com `US100` `MINUTE_5` history begins on `2024-01-01` (`2.92` years, `2024–2026`), which reflects a predominantly bull / high-volatility expansionary Nasdaq regime. Our dataset contains **no prolonged 2022-style bear market** (sustained Fed tightening / multi-quarter drawdown regime).
- **Scope of Shadow Tracking:** Forward shadow tracking (from `2026-12-03` onward with frozen `preregistered_config.yaml`) eliminates post-hoc selection bias and tests forward robustness under current market conditions, **but it cannot fix the missing historical bear-market coverage**. Even if the shadow gate passes, live deployment still requires awareness that multi-quarter bear-market drawdown behavior on US100 CFD has not been empirically observed in this dataset.

