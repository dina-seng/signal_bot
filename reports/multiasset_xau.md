# SMC Long-Only — Track 1 Multi-Asset Validation

**Account**: $2,000.00 | **Risk/Trade**: 1% ($20.00) | **RR**: 3R | **Single Slot**: yes | **Spread**: per-asset

## Headline comparison

| Asset | Period | Bars | Long Signals | **Signals/Week** | Trades | **Trades/Week** | Win Rate | Profit Factor | Expectancy (R) | Net P&L ($) | Max DD (%) | t-stat | 95% CI (R) | Gates |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: | :---: |
| **XAU/USD** | 2020-01-24 → 2026-11-27 (6.84y) | 161,095 | 1,861 | **5.20** | 372 | **1.04** | 39.25% | 1.480 | +0.2821R | $2,197.60 | 12.45% | 3.199 | [+0.0994, +0.4590] | 4/4 |

> **Signals/week** is the raw qualifying Long-Only setup frequency (the 5-6/week target metric). **Trades/week** is what actually gets filled after the one-open-position slot cap and dedup, so it is always ≤ signals/week. Both use **active trading weeks** (distinct ISO weeks with bars), not calendar span, so holiday weeks do not dilute frequency.

## Risk geometry & execution diagnostics

| Asset | pip | SL floor/cap (pips) | Avg SL | Median SL | Avg Lot | Avg Risk $ | Widened | Capped | Over-Budget | Slot Skips | Open @ End | TP / SL exits |
| :--- | ---: | :---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: |
| XAU/USD | 0.1 | 200/250 | 206.08 | 202.00 | 0.0100 | $20.61 | 0 | 27 | 33 | 1,489 | 0 | 88 / 216 |

> **Over-Budget** counts trades where the broker *minimum* lot risks more than the configured budget (only possible on high-pip-value stops, e.g. XAU/USD at a 25-point stop with $2,000 @ 1%). Live execution uses `max(min_lot, floored)` and accepts them; EUR/USD and USD/JPY at 15-25 pips are fully budget-compliant.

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

## Hard gates

| Asset | t-stat > 2.0 | CI lower > 0 | PF > 1.20 | Expectancy > 0 | Verdict |
| :--- | :---: | :---: | :---: | :---: | :---: |
| XAU/USD | PASS | PASS | PASS | PASS | PASS |
