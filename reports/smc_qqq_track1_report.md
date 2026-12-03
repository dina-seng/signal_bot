# SMC Long-Only — Track 1 Multi-Asset Validation

**Account**: $2,000.00 | **Risk/Trade**: 1% ($20.00) | **RR**: 3R | **Single Slot**: yes | **Spread**: per-asset

## Headline comparison

| Asset | Period | Bars | Long Signals | **Signals/Week** | Trades | **Trades/Week** | Win Rate | Profit Factor | Expectancy (R) | Net P&L ($) | Max DD (%) | t-stat | 95% CI (R) | Gates |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: | :---: |
| **QQQ** | 2021-12-01 → 2026-12-01 (5.00y) | 32,626 | 323 | **1.23** | 139 | **0.53** | 27.34% | 1.117 | +0.0879R | $228.36 | 14.00% | 0.579 | [-0.2056, +0.4078] | 2/5 |

> **Signals/week** is the raw qualifying Long-Only setup frequency (the 5-6/week target metric). **Trades/week** is what actually gets filled after the one-open-position slot cap and dedup, so it is always ≤ signals/week. Both use **active trading weeks** (distinct ISO weeks with bars), not calendar span, so holiday weeks do not dilute frequency.

## Risk geometry & execution diagnostics

| Asset | pip | SL floor/cap (pips) | Avg SL | Median SL | Avg Lot | Avg Risk $ | Widened | Capped | Over-Budget | Slot Skips | Open @ End | TP / SL exits |
| :--- | ---: | :---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: |
| QQQ | 0.01 | 150/300 | 191.94 | 151.00 | 10.8705 | $19.16 | 0 | 21 | 0 | 184 | 0 | 38 / 101 |

> **Over-Budget** counts trades where the broker *minimum* lot risks more than the configured budget. Gold uses the 100-oz `exness_standard_xauusd` profile (0.01 lot at a 20-point stop = $20, exactly on budget). FX uses `exness_micro_fx` (100,000 units, 0.001 lot step) because a standard 0.01 FX lot risks $150-250 at a 15-25 pip stop — 8-12x the $20 budget. Residual FX over-budget trades are the micro lot at the 25-pip cap (~$25), the broker's true floor.

## 5-Fold Walk-Forward stability

### QQQ (2/5 positive folds)

| Fold | Window | Trades | Win % | PF | Expectancy (R) | Net P&L ($) | Max DD (%) | t-stat | Positive? |
| :---: | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: |
| 1 | 2021-12-01 → 2022-12-01 | 20 | 30.00% | 1.271 | +0.1948R | $72.05 | 5.46% | 0.463 | YES |
| 2 | 2022-12-01 → 2023-12-02 | 31 | 22.58% | 0.858 | -0.1026R | $-66.07 | 6.65% | -0.336 | NO |
| 3 | 2023-12-02 → 2024-12-01 | 29 | 24.14% | 0.932 | -0.0406R | $-29.32 | 8.12% | -0.126 | NO |
| 4 | 2024-12-01 → 2025-12-01 | 31 | 35.48% | 1.645 | +0.4139R | $247.85 | 4.51% | 1.185 | YES |
| 5 | 2025-12-01 → 2026-12-01 | 28 | 25.00% | 1.010 | -0.0053R | $3.85 | 8.00% | -0.016 | NO |

## Per-year stability

### QQQ

| Year | Trades | Win % | PF | Expectancy (R) | Net P&L ($) | Max DD (R) | t-stat |
| :---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 2022 | 22 | 27.27% | 1.117 | +0.0858R | $34.22 | 6.04R | 0.221 |
| 2023 | 30 | 23.33% | 0.906 | -0.0726R | $-48.00 | 8.12R | -0.231 |
| 2024 | 30 | 23.33% | 0.906 | -0.0727R | $-47.44 | 7.07R | -0.231 |
| 2025 | 35 | 40.00% | 1.986 | +0.5945R | $407.40 | 5.03R | 1.769 |
| 2026 | 22 | 18.18% | 0.662 | -0.2780R | $-117.82 | 8.04R | -0.826 |

## Hard gates

| Asset | t-stat > 2.0 | CI lower > 0 | PF > 1.20 | Max DD < 20% | Expectancy > 0 | Verdict |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| QQQ | FAIL | FAIL | FAIL | PASS | PASS | PARTIAL/FAIL |
