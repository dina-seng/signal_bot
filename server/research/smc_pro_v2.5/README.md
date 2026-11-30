# Archived Research — SMC Pro v2.5 (NOT production)

**Status: ARCHIVED / REJECTED. Do not deploy. Do not register in
`StrategyManager`.**

This folder holds the "SMC_PRO_TRADEABLE" experiment. It is kept for
reproducibility and as a record of what was tried, not as shippable code.

## What it was

A copy of the faithful Pine mirror (`app/services/strategies/smc_pro_strategy.py`)
with three added quality gates and zone-based risk geometry:

| Addition | Rule |
|---|---|
| Gate A (displacement) | BOS/CHoCH break bar body > 1.0 x ATR(14) |
| Gate B (fresh zone) | tapped zone created after the sweep (`zone.index > sweep.index`) |
| Gate C (HTF alignment) | reject when 1H EMA50 is > 1 ATR against the direction |
| Stop loss | swept extreme or tapped zone boundary, whichever is further from entry, then `RiskEngine.apply_min_sl_buffer` (20pt floor, **no 25pt cap**) |
| Take profit | 3.0R from the final buffered stop distance |

None of the above are Pine rules. The Pine source (`swing.txt`) is visual-only.

## Why it was rejected

Backtest on 161,095 bars (2020-01-24 → 2026-11-27), 0.01 lot, $1.00/point:

| Model | Trades | Win Rate | Net PnL | PF | Max DD |
|---|---:|---:|---:|---:|---:|
| Live SMC Dynamic Buffered (reference) | 458 | 27.95% | +$1,114.74 | 1.16 | ~5% |
| A — Pine mirror, structural SL | 448 | 23.88% | −$460.02 | 0.93 | 79.84% |
| B — zone SL, gates off | 331 | 25.98% | +$343.07 | 1.05 | 52.39% |
| C — zone SL + gates A/B/C | 191 | 26.70% | +$700.59 | 1.17 | 40.14% |

Scenario C cleared the surface targets (WR > 25%, PF > 1.1) but failed on the
criteria that actually matter for a live account:

1. **Unacceptable single-trade risk.** Removing the 25pt cap means the zone stop
   is honoured at any distance. Stop distance distribution: median 20pt, p95 47pt,
   **max 439.82pt**. At 0.01 lot that is **$439.82 of risk on a $1,000 account**
   for one trade. 13% of setups exceed 25pt, 4.6% exceed 50pt, 1.0% exceed 100pt.
2. **Too infrequent.** 191 trades over ~7 years ≈ **27 trades/year**, against a
   production target of 250+/year. 68% of setups are rejected by the gates
   (Gate A alone rejects 498/1,061, Gate C 420/1,061, Gate B only 49/1,061).
3. **Drawdown far worse than baseline.** 40.14% vs the live model's ~5%.
4. **No stable edge across regimes.** 2020 −$52.54, 2021 −$101.82, 2023 −$362.80,
   2024 −$35.53 — four losing years out of seven. Gate B contributes almost
   nothing (4.6% rejection) and Gate A's 1.0xATR threshold is likely curve-fitted.

It survives the $0.40 round-trip stress only marginally (net $624.19, PF 1.15),
so the thin edge is also friction-sensitive.

## Contents

* `smc_pro_tradeable.py` — `SMCProTradeableStrategy`, `name = "SMC_PRO_TRADEABLE"`.
  Self-contained; imports nothing from this folder.
* `backtest_smc_pro.py` — the A/B/C matrix runner. Imports the sibling
  `smc_pro_tradeable.py` via `RESEARCH_DIR` on `sys.path`, so it still runs.

## Running it again (for reference only)

```
cd server/research/smc_pro_v2.5
python backtest_smc_pro.py
```

Signal checkpoints are cached under `server/data/smc_pro_tradeable_checkpoints/`.
The full report is at `reports/smc_pro/phase2_tradeable_matrix_report.txt`.

## Do not

* Import this module from `app/` or `scripts/`.
* Add `SMCProTradeableStrategy` to `StrategyManager`.
* Add a `SMC_PRO_TRADEABLE` entry to `STRATEGY_ACCOUNT_IDS`.

The faithful mirror (`app/services/strategies/smc_pro_strategy.py`) is untouched
and remains parity-tested by `tests/test_smc_pro_parity_audit.py`.
