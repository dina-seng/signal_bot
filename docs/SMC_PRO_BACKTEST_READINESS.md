# SMC Pro v2.5 — Backtesting readiness boundaries

This document separates the **indicator** from the **execution model**. Only the
first section is claimed to represent the original Pine Script v2.5 rules.

## 1. Indicator signal generation (SMC Pro engine)

File: `server/app/services/strategies/smc_pro_strategy.py`.

Emits `StrategyResult(strategy_name="SMC_PRO", direction, score)`. A complete
setup scores exactly `100.0`; no setup scores `0.0`. The engine consumes closed
OHLC candles, applies 5/5 pivots, ATR(14), displacement, structure, sweeps,
EQH/EQL, zones and the sweep → CHoCH → zone-tap track, plus MTF bias. It performs
**no** order-fill simulation and holds **no** account state.

> **Current status: research only, not registered.** `SMCProStrategy` is no
> longer instantiated by `StrategyManager`; the live scanner runs the SMC Sniper
> engine alone. The engine remains importable and parity-tested.
>
> **Source-of-truth note.** The original Pine file is `swing.txt` (245 lines,
> `//@version=6`, "SMC Pro — Visual Analysis Only [v2.5]"). It is a **visual
> dashboard**: it draws labels and a table and explicitly declares "No alerts".
> It never produces a score, SL, TP, or order. The Python score of `100.0/0.0`,
> the SL/TP fields on `StrategyResult`, and any auto-execution are **integration
> additions**, not Pine rules.
>
> Parity is now enforced by `server/tests/test_smc_pro_parity_audit.py`: 5/5
> pivots, ATR(14), 1.0×ATR displacement, 0.15×ATR EQH/EQL, 0.10×ATR sweep depth,
> strict sweep closes with consumed-level dedup, broken-swing reset and
> `structTrend`-driven BOS/CHoCH, 20-bar sequence timeout, 120-bar zone lifetime,
> wick-based zone invalidation, one-shot taps, uncapped OB capture, pivot-midpoint
> equilibrium, BOS-or-CHoCH setup trigger with phase reset, and a display-only
> 15m/60m/240m EMA50 chain. The Pine `1600-1800` UTC window is **visual shading
> only** (`swing.txt:32,36,217,237`); there is deliberately no signal-time gate.
> `test_smc_pro_infrastructure.py` covers isolation.

## 2. Entry execution assumptions (NOT a Pine rule)

File: `server/app/services/paper_trading/order_executor.py`, `execute_order()`.

* MARKET fills add a **half-spread of 0.5 pip** to the last market price
  (BUY up, SELL down). Slippage comments in the code are historical; the
  implemented adjustment is the half-spread only.
* LIMIT / STOP orders use `target_entry_price` and are stored as `PENDING`.

These are paper-broker assumptions of the Python system. The Pine script does
not define them and they must not be reported as Pine-derived rules.

## 3. Stop-loss rules (NOT a Pine rule)

Files: `server/app/services/signals/risk_engine.py` (`apply_min_sl_buffer`),
`server/app/core/config.py`.

* Structural SL is re-derived from closed **15m** candles only.
* A **minimum 20-point stop buffer** (`MIN_SL_POINTS`) is applied at execution;
  a tighter structural stop is widened. This is an execution guard, not an SMC
  Pro / Pine rule.
* `StrategyResult.stop_loss` from the engine is informational; the Risk Engine
  output is authoritative at fill time.

## 4. Take-profit rules (NOT a Pine rule)

Files: `server/app/services/paper_trading/order_executor.py`,
`server/app/core/config.py` (`MIN_RR_TP1 = 3.0`).

* TP1 is derived from the **actual fill price** and the buffered SL distance at
  exactly **3:1 R:R**.
* `take_profit_2` is `None` under the current single full-3R exit policy.
* Fixed lot size is `0.01` for every paper trade (`FIXED_LOT_SIZE`).

The 3R target and fixed lot size are execution policy. They are **not** part of
the Pine Script v2.5 signal logic and must be labelled as backtest assumptions
when performance figures are reported.

## 5. Deployment status

* **SMC_PRO is research-only and is NOT registered in `StrategyManager`.** As of
  the Phase 2 archive decision, `StrategyManager` instantiates
  `SMCStrategy` ("Strategy A (SMC Sniper)") alone; SMC Sniper is the sole active
  strategy. See `server/research/smc_pro_v2.5/README.md`.
* **SMC_PRO_TRADEABLE was evaluated and REJECTED** (uncapped single-trade risk of
  $439 on a $1,000 account, ~27 trades/year, 40% max drawdown vs the baseline's
  ~5%, and four losing years out of seven). It is archived at
  `server/research/smc_pro_v2.5/` and must not be imported by `app/` or
  `scripts/`.
* Pine parity gaps are closed in code and asserted by tests; no line-by-line
  differential runner against TradingView output exists, so parity is verified
  structurally rather than by matched bar-for-bar signal logs.
* Database migration `f2a9c4d7e1b6` is applied to PostgreSQL; `ExecutedSetup`
  now namespaces setups by `strategy_name` (default `SMC` for legacy rows).
* The Phase 1 infrastructure — lifecycle namespacing, per-account slot caps
  (`open_position_count(account_id=)`), account routing via
  `STRATEGY_ACCOUNT_IDS`, and `has_recent_sl_hit(account_id=)` — is retained as
  a permanent upgrade and works independently of strategy registration.
* `smc_pro_paper` exists and is funded; the routing layer uses
  `STRATEGY_ACCOUNT_IDS` and never auto-creates or copies a balance.
* Automatic SMC_PRO execution is **not** enabled; live trading stays off.
