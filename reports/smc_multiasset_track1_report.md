# SMC Long-Only — Track 1 Multi-Asset Validation

**Account**: $2,000.00 | **Risk/Trade**: 1% ($20.00) | **RR**: 3R | **Single Slot**: yes | **Spread**: per-asset

## Headline comparison

| Asset | Period | Bars | Long Signals | **Signals/Week** | Trades | **Trades/Week** | Win Rate | Profit Factor | Expectancy (R) | Net P&L ($) | Max DD (%) | t-stat | 95% CI (R) | Gates |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: | :---: |
| **XAU/USD** | 2020-01-24 → 2026-11-27 (6.84y) | 161,095 | 1,861 | **5.20** | 372 | **1.04** | 39.25% | 1.480 | +0.2821R | $2,197.60 | 12.45% | 3.199 | [+0.0994, +0.4590] | 4/4 |
| **EUR/USD** | 2021-12-01 → 2026-12-02 (5.00y) | 123,501 | 1,390 | **5.30** | 437 | **1.67** | 22.65% | 0.845 | -0.1242R | $-1,000.39 | 52.59% | -1.549 | [-0.2786, +0.0272] | 0/4 |
| **USD/JPY** | 2021-12-01 → 2026-12-02 (5.00y) | 123,636 | 1,451 | **5.54** | 584 | **2.23** | 25.68% | 1.004 | -0.0035R | $29.40 | 38.83% | -0.048 | [-0.1361, +0.1393] | 0/4 |

> **Signals/week** is the raw qualifying Long-Only setup frequency (the 5-6/week target metric). **Trades/week** is what actually gets filled after the one-open-position slot cap and dedup, so it is always ≤ signals/week. Both use **active trading weeks** (distinct ISO weeks with bars), not calendar span, so holiday weeks do not dilute frequency.

## Risk geometry & execution diagnostics

| Asset | pip | SL floor/cap (pips) | Avg SL | Median SL | Avg Lot | Avg Risk $ | Widened | Capped | Over-Budget | Slot Skips | Open @ End | TP / SL exits |
| :--- | ---: | :---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: |
| XAU/USD | 0.1 | 200/250 | 206.08 | 202.00 | 0.0100 | $20.61 | 0 | 27 | 33 | 1,489 | 0 | 88 / 216 |
| EUR/USD | 0.0001 | 15/25 | 16.91 | 15.50 | 0.1129 | $18.58 | 0 | 41 | 0 | 953 | 0 | 99 / 338 |
| USD/JPY | 0.01 | 15/25 | 18.08 | 15.50 | 0.0010 | $18.08 | 0 | 105 | 141 | 867 | 0 | 149 / 434 |

> **Over-Budget** counts trades where the broker *minimum* lot risks more than the configured budget. Gold uses the 100-oz `exness_standard_xauusd` profile (0.01 lot at a 20-point stop = $20, exactly on budget). FX uses `exness_micro_fx` (100,000 units, 0.001 lot step) because a standard 0.01 FX lot risks $150-250 at a 15-25 pip stop — 8-12x the $20 budget. Residual FX over-budget trades are the micro lot at the 25-pip cap (~$25), the broker's true floor.

## Per-year stability

### XAU/USD

| Year | Trades | Win % | PF | Expectancy (R) | Net P&L ($) | Max DD (R) | t-stat |
| :---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 2020 | 39 | 43.59% | 1.807 | +0.4017R | $331.06 | 6.03R | 1.521 |
| 2021 | 38 | 47.37% | 1.316 | +0.1543R | $118.43 | 5.85R | 0.731 |
| 2022 | 38 | 39.47% | 1.071 | +0.0408R | $31.28 | 12.92R | 0.175 |
| 2023 | 47 | 40.43% | 1.063 | +0.0379R | $35.98 | 10.71R | 0.182 |
| 2024 | 52 | 44.23% | 1.914 | +0.5096R | $535.31 | 5.97R | 2.011 |
| 2025 | 70 | 40.00% | 1.954 | +0.5781R | $838.34 | 7.06R | 2.466 |
| 2026 | 88 | 29.55% | 1.210 | +0.1493R | $307.20 | 11.41R | 0.773 |

### EUR/USD

| Year | Trades | Win % | PF | Expectancy (R) | Net P&L ($) | Max DD (R) | t-stat |
| :---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 2021 | 6 | 16.67% | 0.575 | -0.3655R | $-39.72 | 3.10R | -0.548 |
| 2022 | 100 | 18.00% | 0.633 | -0.3099R | $-571.42 | 39.31R | -2.007 |
| 2023 | 79 | 31.65% | 1.335 | +0.2357R | $345.81 | 12.38R | 1.119 |
| 2024 | 88 | 18.18% | 0.640 | -0.3038R | $-495.08 | 29.47R | -1.836 |
| 2025 | 84 | 29.76% | 1.223 | +0.1610R | $247.83 | 16.16R | 0.802 |
| 2026 | 80 | 17.50% | 0.611 | -0.3313R | $-487.81 | 30.29R | -1.938 |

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
| XAU/USD | PASS | PASS | PASS | PASS | PASS |
| EUR/USD | FAIL | FAIL | FAIL | FAIL | PARTIAL/FAIL |
| USD/JPY | FAIL | FAIL | FAIL | FAIL | PARTIAL/FAIL |
