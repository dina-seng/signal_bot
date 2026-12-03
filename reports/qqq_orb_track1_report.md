# QQQ 5-Minute ORB (Zarattini, Barbon, Aziz 2024) — Track 1 Validation

**Rules**: 09:30–09:35 ET first 5m candle | Green -> Long only / Red -> Short only | Breakout entry <= 11:30 ET | SL = 10% of Daily ATR(14) | No fixed TP, EOD exit 16:00 ET | **Data**: Alpaca (`SIP`, `SPLIT`-adjusted) | **Cost**: $0.02/sh round-trip (`ASSET_CONFIG['QQQ']`)

## Execution Sensitivity Comparison

| Model Variant | Trades | Win % | Profit Factor | Expectancy (R) | Net P&L ($) | Sharpe (Ann.) | Max DD (%) | t-stat | 95% CI (R) | Folds+ | Gates |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: | :---: | :---: |
| **Paper Stop-Order (Entry-bar SL)** | 1,139 | 14.75% | **0.864** | -0.1160R | $-2,603.09 | **-0.347** | 163.49% | **-1.552** | [-0.2588, +0.0347] | 0/5 | 0/5 |
| **Paper Stop-Order (Next-bar SL)** | 1,139 | 19.84% | **1.338** | +0.2721R | $6,084.89 | **1.160** | 27.89% | **3.008** | [+0.0904, +0.4532] | 5/5 | 4/5 |
| **5m Close Breakout** | 1,006 | 7.16% | **0.310** | -0.6465R | $-12,767.19 | **-1.554** | 638.36% | **-13.559** | [-0.7372, -0.5500] | 0/5 | 0/5 |

## Primary Model Details (`Paper Stop-Order, Conservative Entry-Bar SL`)

- **Period**: `2021-12-01` → `2026-12-01` (5.00y | 97,837 RTH 5m bars | 262 active weeks)
- **Signals**: `1,139` trades (`575` BUY / `564` SELL) | `4` doji OR days | `0` ATR warmup days
- **Risk & Exits**: Avg SL `81.95` pips (`$0.82`) | Avg `26.70` shares | Avg Risk `$19.60` | SL exits: `966` (same-bar: `490`) | EOD exits: `173`

### Direction Split

| Direction | Trades | Win % | PF | Expectancy (R) | Net P&L ($) | Max DD (%) | t-stat |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| BUY | 575 | 15.65% | 0.844 | -0.1318R | $-1,505.60 | 100.30% | -1.355 |
| SELL | 564 | 13.83% | 0.885 | -0.0999R | $-1,097.49 | 79.63% | -0.877 |

### 5-Fold Walk-Forward Stability (0/5 positive)

| Fold | Window | Trades | Win % | PF | Expectancy (R) | Net P&L ($) | Sharpe | Max DD (%) | t-stat | Positive? |
| :---: | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: |
| 1 | 2021-12-01 → 2022-12-01 | 227 | 12.78% | 0.675 | -0.2860R | $-1,276.64 | -1.753 | 63.83% | -2.067 | NO |
| 2 | 2022-12-01 → 2023-12-02 | 229 | 12.66% | 0.941 | -0.0489R | $-235.78 | -0.030 | 30.55% | -0.265 | NO |
| 3 | 2023-12-02 → 2024-12-01 | 225 | 14.22% | 0.829 | -0.1474R | $-657.77 | -0.657 | 51.38% | -0.880 | NO |
| 4 | 2024-12-01 → 2025-12-01 | 225 | 17.33% | 0.909 | -0.0748R | $-334.04 | -0.408 | 32.18% | -0.491 | NO |
| 5 | 2025-12-01 → 2026-12-01 | 233 | 16.74% | 0.974 | -0.0256R | $-98.86 | 0.170 | 39.94% | -0.137 | NO |

### Per-Year Breakdown

| Year | Trades | Win % | PF | Expectancy (R) | Net P&L ($) | Sharpe | Max DD (%) | t-stat |
| :---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 2021 | 19 | 10.53% | 0.400 | -0.5453R | $-203.58 | -5.074 | 12.97% | -1.635 |
| 2022 | 227 | 13.66% | 0.741 | -0.2255R | $-1,006.82 | -1.198 | 58.17% | -1.569 |
| 2023 | 227 | 12.33% | 0.928 | -0.0608R | $-285.55 | -0.067 | 30.03% | -0.328 |
| 2024 | 228 | 15.79% | 0.916 | -0.0704R | $-321.38 | -0.136 | 51.75% | -0.417 |
| 2025 | 225 | 15.11% | 0.792 | -0.1767R | $-783.04 | -0.939 | 46.92% | -1.156 |
| 2026 | 213 | 17.37% | 0.999 | -0.0043R | $-2.72 | 0.243 | 33.47% | -0.022 |

### Hard Gates Evaluation

| Gate | Threshold | Actual | Status |
| :--- | :--- | ---: | :---: |
| Profit Factor | > 1.20 | 0.864 | FAIL |
| Max Drawdown | < 20.0% | 163.49% | FAIL |
| t-statistic | > 2.00 | -1.552 | FAIL |
| 95% CI Lower | > 0.00R | -0.2588R | FAIL |
| Expectancy (R) | > 0.00R | -0.1160R | FAIL |
