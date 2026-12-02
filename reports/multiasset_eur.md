# SMC Long-Only — Track 1 Multi-Asset Validation

**Account**: $2,000.00 | **Risk/Trade**: 1% ($20.00) | **RR**: 3R | **Single Slot**: yes | **Spread**: per-asset

## Headline comparison

| Asset | Period | Bars | Long Signals | **Signals/Week** | Trades | **Trades/Week** | Win Rate | Profit Factor | Expectancy (R) | Net P&L ($) | Max DD (%) | t-stat | 95% CI (R) | Gates |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: | :---: |
| **EUR/USD** | 2021-12-01 → 2026-12-02 (5.00y) | 123,501 | 1,390 | **5.30** | 437 | **1.67** | 22.65% | 0.845 | -0.1242R | $-1,000.39 | 52.59% | -1.549 | [-0.2786, +0.0272] | 0/4 |

> **Signals/week** is the raw qualifying Long-Only setup frequency (the 5-6/week target metric). **Trades/week** is what actually gets filled after the one-open-position slot cap and dedup, so it is always ≤ signals/week. Both use **active trading weeks** (distinct ISO weeks with bars), not calendar span, so holiday weeks do not dilute frequency.

## Risk geometry & execution diagnostics

| Asset | pip | SL floor/cap (pips) | Avg SL | Median SL | Avg Lot | Avg Risk $ | Widened | Capped | Over-Budget | Slot Skips | Open @ End | TP / SL exits |
| :--- | ---: | :---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: |
| EUR/USD | 0.0001 | 15/25 | 16.91 | 15.50 | 0.1129 | $18.58 | 0 | 41 | 0 | 953 | 0 | 99 / 338 |

> **Over-Budget** counts trades where the broker *minimum* lot risks more than the configured budget. Gold uses the 100-oz `exness_standard_xauusd` profile (0.01 lot at a 20-point stop = $20, exactly on budget); FX uses `exness_standard_fx` (100,000 units, 0.01 lot), so a 15-25 pip stop also lands inside $20. A non-zero count means the account is too small for the broker's minimum lot at that stop distance.

## Per-year stability

### EUR/USD

| Year | Trades | Win % | PF | Expectancy (R) | Net P&L ($) | Max DD (R) | t-stat |
| :---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 2021 | 6 | 16.67% | 0.575 | -0.3655R | $-39.72 | 3.10R | -0.548 |
| 2022 | 100 | 18.00% | 0.633 | -0.3099R | $-571.42 | 39.31R | -2.007 |
| 2023 | 79 | 31.65% | 1.335 | +0.2357R | $345.81 | 12.38R | 1.119 |
| 2024 | 88 | 18.18% | 0.640 | -0.3038R | $-495.08 | 29.47R | -1.836 |
| 2025 | 84 | 29.76% | 1.223 | +0.1610R | $247.83 | 16.16R | 0.802 |
| 2026 | 80 | 17.50% | 0.611 | -0.3313R | $-487.81 | 30.29R | -1.938 |

## Hard gates

| Asset | t-stat > 2.0 | CI lower > 0 | PF > 1.20 | Expectancy > 0 | Verdict |
| :--- | :---: | :---: | :---: | :---: | :---: |
| EUR/USD | FAIL | FAIL | FAIL | FAIL | PARTIAL/FAIL |
