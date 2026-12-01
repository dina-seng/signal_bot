# SMC Strategy (Long-Only (`allow_short=False`)) — Track 1 Statistical Validation Report (Full 6.8-Year History)

**Window**: `2020-01-24` → `2026-11-27` (6.84 years | 161,095 open-market 15m bars | 6,820 qualifying `SMCStrategy` signal bars)

**Primary Validation Verdict (`SMC Baseline v2 — Portfolio-Constrained, optionB-v1`)**: FAIL / PARTIAL — HARD GATE NOT FULLY CLEARED

## 0. Delta vs Bi-Directional Baseline & Hard-Gate Verdict

| Metric | Bi-Directional Baseline | Long-Only (`allow_short=False`) | Delta | Hard Gate | Status |
| :--- | ---: | ---: | ---: | :--- | :---: |
| Trades (n) | 1,000 | 748 | -252 | — | — |
| Win Rate | 42.30% | 44.79% | +2.49% | — | — |
| Expectancy (R) | +0.0796R | +0.1189R | +0.0393R | — | — |
| **Profit Factor (R)** | 1.148 | **1.229** | **+0.081** | `PF(R) > 1.20` | PASS |
| Total R | +79.58R | +88.92R | +9.34R | — | — |
| **t-stat** | 1.897 | **2.463** | **+0.566** | `t-stat > 2.0` | PASS |
| **95% Day-Cluster CI Lower** | -0.0258R | **-0.0175R** | **+0.0083R** | `CI_lo > 0.0` | FAIL |
| **Max DD (%)** | 22.42% (33.27R) | **30.95%** (42.26R) | **+8.53%** (+8.99R) | `Max DD < 25%` | FAIL |
| Positive Walk-Forward Folds | 4/5 | 3/5 | -1 | — | — |

---

## 1. Executive Summary Across SMC Execution Models

| Model | Trades (n) | Win % | Expectancy (R) | PF (R) | Total R | Max DD (R / %) | t-stat | 95% Day-Cluster CI (R) | Positive Folds |
| :--- | ---: | ---: | ---: | ---: | ---: | :---: | ---: | :---: | :---: |
| **SMC Baseline v2 (Portfolio, $0.40 cost)** | 748 | 44.79% | +0.1189R | **1.229** | +88.92R | 42.26R / 30.95% | **2.463** | [-0.0175, +0.2606] | 3/5 |
| SMC Baseline v2 (Unconstrained, $0.40 cost) | 1,861 | 44.87% | +0.1126R | 1.221 | +209.54R | 83.65R / 47.33% | 3.743 | [-0.0084, +0.2428] | 4/5 |
| Live Dynamic-Buffered (20pt floor, $0.40 stress) | 330 | 32.73% | +0.2895R | 1.422 | +95.52R | 17.04R / 13.24% | 2.797 | [+0.0747, +0.4955] | 5/5 |

> **Day-Cluster Bootstrap (394 UTC exit-day clusters, 2000 resamples, seed=12345)**:
> - Primary Portfolio PF 95% CI: `[0.969, 1.550]`
> - Portfolio Funnel Skips: `CONCURRENCY_CAP=1,096`, `SEPARATION_RULE=17`, `DAILY_LOSS_STOP=0`

---

## 2. Regime Stability: Pre-Baseline (2020–2024) vs Baseline Window (2025–2026)

| Period | Model | n | Win % | Expectancy (R) | PF (R) | Total R | Max DD (R) | t-stat |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 2020–2024 (Pre-baseline) | Portfolio Baseline v2 | 554 | 41.88% | +0.0441R | 1.081 | +24.43R | 42.26R | 0.797 |
| 2025–2026 (Baseline window) | Portfolio Baseline v2 | 194 | 53.09% | +0.3324R | 1.759 | +64.49R | 16.16R | 3.428 |
| 2020–2024 (Pre-baseline) | Unconstrained Baseline v2 | 1,354 | 42.54% | +0.0526R | 1.099 | +71.26R | 83.65R | 1.511 |
| 2025–2026 (Baseline window) | Unconstrained Baseline v2 | 507 | 51.08% | +0.2728R | 1.600 | +138.29R | 53.00R | 4.623 |

---

## 3. 5-Fold Walk-Forward Results (Portfolio Baseline v2)

| Fold | Window | n | Win % | PF (R) | Expectancy (R) | Total R | Max DD (R) | t-stat | Positive? |
| :---: | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: |
| 1 | 2020-01-24 → 2021-06-07 | 157 | 40.76% | 1.228 | +0.1207R | +18.96R | 20.59R | 1.104 | YES |
| 2 | 2021-06-07 → 2022-10-20 | 140 | 42.86% | 0.941 | -0.0311R | -4.35R | 27.45R | -0.321 | NO |
| 3 | 2022-10-20 → 2024-03-02 | 151 | 39.74% | 0.929 | -0.0407R | -6.15R | 25.61R | -0.389 | NO |
| 4 | 2024-03-02 → 2025-07-15 | 156 | 46.79% | 1.424 | +0.2195R | +34.24R | 12.12R | 1.938 | YES |
| 5 | 2025-07-15 → 2026-11-27 | 144 | 54.17% | 1.739 | +0.3209R | +46.21R | 16.16R | 2.900 | YES |

---

## 4. Per-Year Breakdown (2020–2026, Portfolio Baseline v2)

| Year | n | Win % | PF (R) | Expectancy (R) | Total R | Max DD (R) | t-stat |
| :---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 2020 | 102 | 46.08% | 1.720 | +0.3265R | +33.30R | 10.94R | 2.319 |
| 2021 | 113 | 36.28% | 0.763 | -0.1367R | -15.45R | 20.59R | -1.276 |
| 2022 | 102 | 43.14% | 0.907 | -0.0525R | -5.35R | 28.89R | -0.444 |
| 2023 | 114 | 35.96% | 0.784 | -0.1307R | -14.90R | 24.19R | -1.127 |
| 2024 | 123 | 47.97% | 1.414 | +0.2181R | +26.83R | 12.12R | 1.687 |
| 2025 | 103 | 60.19% | 2.714 | +0.6228R | +64.15R | 13.11R | 4.468 |
| 2026 | 91 | 45.05% | 1.007 | +0.0038R | +0.34R | 16.16R | 0.030 |

---

## 5. Direction Split (Portfolio Baseline v2)

| Direction | n | Win % | PF (R) | Expectancy (R) | Total R | Max DD (R) | t-stat |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| BUY | 748 | 44.79% | 1.229 | +0.1189R | +88.92R | 42.26R | 2.463 |
| SELL | 0 | 0.00% | 0.000 | +0.0000R | +0.00R | 0.00R | 0.000 |

---

## 6. Cost Sensitivity (Round-Trip Spread Stress, Portfolio Baseline v2)

| Round-Trip Spread | n | Win % | PF (R) | Expectancy (R) | Total R | Max DD (R) | t-stat |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| $0.00 | 748 | 45.05% | 1.275 | +0.1393R | +104.17R | 36.65R | 2.889 |
| $0.40 | 748 | 44.79% | 1.229 | +0.1189R | +88.92R | 42.26R | 2.463 |
| $0.60 | 748 | 44.65% | 1.207 | +0.1087R | +81.29R | 45.06R | 2.251 |
| $0.80 | 748 | 44.52% | 1.186 | +0.0985R | +73.66R | 48.24R | 2.038 |
| $1.00 | 748 | 44.52% | 1.164 | +0.0883R | +66.03R | 52.83R | 1.826 |
