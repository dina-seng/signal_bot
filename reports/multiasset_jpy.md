# SMC Long-Only — Track 1 Multi-Asset Validation

**Account**: $2,000.00 | **Risk/Trade**: 1% ($20.00) | **RR**: 3R | **Single Slot**: yes | **Spread**: per-asset

## Headline comparison

| Asset | Period | Bars | Long Signals | **Signals/Week** | Trades | **Trades/Week** | Win Rate | Profit Factor | Expectancy (R) | Net P&L ($) | Max DD (%) | t-stat | 95% CI (R) | Gates |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: | :---: |
| **USD/JPY** | 2021-12-01 → 2026-12-02 (5.00y) | 123,636 | 1,451 | **5.54** | 584 | **2.23** | 25.68% | 1.004 | -0.0035R | $29.40 | 38.83% | -0.048 | [-0.1361, +0.1393] | 0/4 |

> **Signals/week** is the raw qualifying Long-Only setup frequency (the 5-6/week target metric). **Trades/week** is what actually gets filled after the one-open-position slot cap and dedup, so it is always ≤ signals/week. Both use **active trading weeks** (distinct ISO weeks with bars), not calendar span, so holiday weeks do not dilute frequency.

## Risk geometry & execution diagnostics

| Asset | pip | SL floor/cap (pips) | Avg SL | Median SL | Avg Lot | Avg Risk $ | Widened | Capped | Over-Budget | Slot Skips | Open @ End | TP / SL exits |
| :--- | ---: | :---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: |
| USD/JPY | 0.01 | 15/25 | 18.08 | 15.50 | 0.0010 | $18.08 | 0 | 105 | 141 | 867 | 0 | 149 / 434 |

> **Over-Budget** counts trades where the broker *minimum* lot risks more than the configured budget. Gold uses the 100-oz `exness_standard_xauusd` profile (0.01 lot at a 20-point stop = $20, exactly on budget); FX uses `exness_standard_fx` (100,000 units, 0.01 lot), so a 15-25 pip stop also lands inside $20. A non-zero count means the account is too small for the broker's minimum lot at that stop distance.

## Per-year stability

### USD/JPY

| Year | Trades | Win % | PF | Expectancy (R) | Net P&L ($) | Max DD (R) | t-stat |
| :---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 2021 | 9 | 22.22% | 0.822 | -0.1425R | $-25.43 | 4.25R | -0.242 |
| 2022 | 119 | 27.73% | 1.110 | +0.0814R | $116.40 | 17.10R | 0.494 |
| 2023 | 129 | 27.13% | 1.076 | +0.0567R | $244.97 | 23.69R | 0.361 |
| 2024 | 119 | 25.21% | 0.974 | -0.0203R | $10.03 | 21.70R | -0.127 |
| 2025 | 101 | 17.82% | 0.626 | -0.3165R | $-552.08 | 35.29R | -2.067 |
| 2026 | 107 | 29.91% | 1.215 | +0.1554R | $235.51 | 11.56R | 0.881 |

## Hard gates

| Asset | t-stat > 2.0 | CI lower > 0 | PF > 1.20 | Expectancy > 0 | Verdict |
| :--- | :---: | :---: | :---: | :---: | :---: |
| USD/JPY | FAIL | FAIL | FAIL | FAIL | PARTIAL/FAIL |
