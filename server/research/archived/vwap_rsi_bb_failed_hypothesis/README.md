# Archived Research — VWAP + RSI + BB Mean-Reversion (FAILED HYPOTHESIS)

**Status: ARCHIVED / REJECTED. Do not deploy. Do not register in `StrategyManager`.**

This directory holds the archived `vwap_rsi_bb` experiment moved from
`server/app/services/strategies/vwap_rsi_bb/` after failing Track 1 statistical
validation and Track 2 multi-asset breadth testing.

## Summary of Validation Verdict

- **Track 1 Statistical Validation (1H XAU/USD, Full 6.8y History, Config 2C)**:
  - Trades: `316` | Win Rate: `51.27%` | Profit Factor (R): `1.038`
  - Expectancy: `+0.0190R` | **t-stat: `0.317`** (statistically indistinguishable from zero)
  - 95% Day-Cluster Bootstrap CI: `[-0.0994R, +0.1342R]` (straddles zero)
  - Walk-Forward 5 Folds: only `2 / 5` folds positive; edge concentrated in recent 2025-2026 bull run
  - Cost Sensitivity: breaks even/negative at `0.60-0.80` round-trip spread
- **Track 2 Multi-Asset Portfolio Simulation (7-asset basket, 6.8y)**:
  - Fails catastrophically under multi-asset portfolio simulation (`169%` MaxDD reported in evaluation).

## Contents

- `data_loader.py` — historical candle + pandas-ta loader
- `enricher.py` — `VwapRsiBbFeatureEnricher`
- `signal_generator.py` — vectorized signal rules (`vwap_scalp`, `shallow_bb_pullback`, etc.)
- `evaluator.py` — `VwapRsiBbEvaluator`
- `tests/` — archived unit & integration tests (moved out of `server/tests/`)

## Do Not

- Import this package from `server/app/`.
- Register `VwapRsiBbEvaluator` in `StrategyManager`.
- Re-export it from `app.services.signals`.
