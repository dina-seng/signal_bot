# SMC Strategy — Track 1 Statistical Validation Report (Full 6.8-Year History)

**Window**: `2020-01-24` → `2026-11-27` (6.84 years | 161,095 open-market 15m bars | 10,351 qualifying `SMCStrategy` signal bars)

**Primary Validation Verdict (`SMC Baseline v2 — Portfolio-Constrained, optionB-v1`)**: FAIL / INCONCLUSIVE — NOT STATISTICALLY ROBUST AT p < 0.05

---

## 1. Executive Summary Across SMC Execution Models

| Model | Trades (n) | Win % | Expectancy (R) | PF (R) | Total R | Max DD (R / %) | t-stat | 95% Day-Cluster CI (R) | Positive Folds |
| :--- | ---: | ---: | ---: | ---: | ---: | :---: | ---: | :---: | :---: |
| **SMC Baseline v2 (Portfolio, $0.40 cost)** | 1,000 | 42.30% | +0.0796R | **1.148** | +79.58R | 33.27R / 22.42% | **1.897** | [-0.0258, +0.1931] | 4/5 |
| SMC Baseline v2 (Unconstrained, $0.40 cost) | 2,829 | 42.31% | +0.0742R | 1.139 | +209.91R | 100.78R / 42.71% | 3.010 | [-0.0141, +0.1679] | 5/5 |
| Live Dynamic-Buffered (20pt floor, $0.40 stress) | 458 | 27.95% | +0.0984R | 1.134 | +45.05R | 28.27R / 22.95% | 1.171 | [-0.0592, +0.2548] | 3/5 |

> **Day-Cluster Bootstrap (564 UTC exit-day clusters, 2000 resamples, seed=12345)**:
> - Primary Portfolio PF 95% CI: `[0.955, 1.383]`
> - Portfolio Funnel Skips: `CONCURRENCY_CAP=1,781`, `SEPARATION_RULE=23`, `DAILY_LOSS_STOP=25`

---

## 2. Regime Stability: Pre-Baseline (2020–2024) vs Baseline Window (2025–2026)

| Period | Model | n | Win % | Expectancy (R) | PF (R) | Total R | Max DD (R) | t-stat |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 2020–2024 (Pre-baseline) | Portfolio Baseline v2 | 735 | 40.41% | +0.0287R | 1.052 | +21.11R | 33.27R | 0.595 |
| 2025–2026 (Baseline window) | Portfolio Baseline v2 | 265 | 47.55% | +0.2206R | 1.443 | +58.46R | 22.07R | 2.626 |
| 2020–2024 (Pre-baseline) | Unconstrained Baseline v2 | 2,067 | 41.03% | +0.0419R | 1.077 | +86.51R | 100.78R | 1.463 |
| 2025–2026 (Baseline window) | Unconstrained Baseline v2 | 762 | 45.80% | +0.1619R | 1.317 | +123.39R | 57.36R | 3.346 |

---

## 3. 5-Fold Walk-Forward Results (Portfolio Baseline v2)

| Fold | Window | n | Win % | PF (R) | Expectancy (R) | Total R | Max DD (R) | t-stat | Positive? |
| :---: | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: |
| 1 | 2020-01-24 → 2021-06-07 | 206 | 41.75% | 1.286 | +0.1519R | +31.29R | 18.05R | 1.558 | YES |
| 2 | 2021-06-07 → 2022-10-20 | 187 | 40.11% | 0.975 | -0.0145R | -2.71R | 25.43R | -0.155 | NO |
| 3 | 2022-10-20 → 2024-03-02 | 207 | 41.06% | 1.015 | +0.0081R | +1.67R | 22.53R | 0.092 | YES |
| 4 | 2024-03-02 → 2025-07-15 | 201 | 40.30% | 1.016 | +0.0088R | +1.77R | 24.06R | 0.097 | YES |
| 5 | 2025-07-15 → 2026-11-27 | 199 | 48.24% | 1.472 | +0.2390R | +47.56R | 22.07R | 2.415 | YES |

---

## 4. Per-Year Breakdown (2020–2026, Portfolio Baseline v2)

| Year | n | Win % | PF (R) | Expectancy (R) | Total R | Max DD (R) | t-stat |
| :---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 2020 | 135 | 48.89% | 1.813 | +0.3582R | +48.35R | 10.93R | 2.934 |
| 2021 | 149 | 33.56% | 0.845 | -0.0969R | -14.44R | 18.67R | -0.904 |
| 2022 | 138 | 39.13% | 0.841 | -0.0956R | -13.19R | 24.16R | -0.908 |
| 2023 | 153 | 43.79% | 1.127 | +0.0640R | +9.80R | 19.24R | 0.626 |
| 2024 | 160 | 37.50% | 0.901 | -0.0588R | -9.41R | 24.06R | -0.581 |
| 2025 | 130 | 55.38% | 2.060 | +0.4255R | +55.32R | 12.87R | 3.587 |
| 2026 | 135 | 40.00% | 1.039 | +0.0233R | +3.14R | 22.07R | 0.199 |

---

## 5. Direction Split (Portfolio Baseline v2)

| Direction | n | Win % | PF (R) | Expectancy (R) | Total R | Max DD (R) | t-stat |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| BUY | 625 | 45.12% | 1.216 | +0.1112R | +69.53R | 34.38R | 2.125 |
| SELL | 375 | 37.60% | 1.046 | +0.0268R | +10.05R | 37.69R | 0.383 |

---

## 6. Cost Sensitivity (Round-Trip Spread Stress, Portfolio Baseline v2)

| Round-Trip Spread | n | Win % | PF (R) | Expectancy (R) | Total R | Max DD (R) | t-stat |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| $0.00 | 1009 | 41.92% | 1.160 | +0.0856R | +86.39R | 27.62R | 2.053 |
| $0.40 | 1000 | 42.30% | 1.148 | +0.0796R | +79.58R | 33.27R | 1.897 |
| $0.60 | 1000 | 42.20% | 1.128 | +0.0697R | +69.71R | 40.18R | 1.662 |
| $0.80 | 1000 | 42.10% | 1.109 | +0.0598R | +59.84R | 47.10R | 1.426 |
| $1.00 | 1000 | 42.10% | 1.090 | +0.0500R | +49.98R | 54.02R | 1.191 |
