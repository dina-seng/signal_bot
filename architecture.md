# QuantView — Architecture Summary

QuantView is a self-hosted, paper-trading signal platform. It ingests market candles, computes technical context (indicators, structure, liquidity), runs pluggable trading strategies, scores and qualifies setups, opens virtual paper trades automatically, and publishes signals/positions to a React dashboard and a Telegram bot.

> This file is a **current, high-level summary**. For the older, line-by-line audit see [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md), plus [`docs/SERVICES.md`](docs/SERVICES.md) and [`docs/TESTING_AND_VALIDATION.md`](docs/TESTING_AND_VALIDATION.md).

---

## 1. System at a glance

| Layer | Technology | Location |
| :--- | :--- | :--- |
| API / application | Python 3.11+, FastAPI, Uvicorn, Pydantic v2 | `server/app/` |
| Persistence | SQLAlchemy 2.x + Alembic; SQLite (local) / PostgreSQL (Neon, prod) | `server/app/models/`, `server/alembic/` |
| Background jobs | APScheduler (`AsyncIOScheduler`, cron triggers) | `server/app/services/telegram/scheduler.py` |
| Analysis | pandas / numpy; pure Python indicator & structure engines | `server/app/services/{indicators,structure,liquidity}/` |
| Market data | Twelve Data (XAU/USD), Capital.com (US100 CFD), Alpaca (QQQ), mock provider | `server/app/services/market_data/` |
| Frontend | React 19 + TypeScript + Vite + Tailwind + Recharts + lightweight-charts | `client/src/` |
| Delivery | Telegram Bot API (signals, alerts, magic-link auth) | `server/app/services/telegram/` |
| Deployment | Render (API web service) + Netlify (SPA, same-origin `/api/*` proxy) | `server/render.yaml`, `netlify.toml` |

Runtime topology:

```text
Browser (React SPA on Netlify)
        │  /api/* reverse proxy (same origin, Bearer JWT)
        ▼
FastAPI app on Render  ──► APScheduler jobs (15m SMC scan, 5m ORB cycle, 0.5s exit monitor)
        │                        │
        ├──► Market-data providers (Twelve Data / Capital.com / Alpaca)
        ├──► PostgreSQL (Neon) via SQLAlchemy
        └──► Telegram Bot API (broadcast + alerts)
```

### Instruments

- **XAU/USD (spot gold)** — the live SMC strategy; 15m/30m/1h/4h/1d candles derived from 15m bars.
- **US100 (Nasdaq-100 CFD via Capital.com)** — 5-minute Opening Range Breakout (ORB) strategy, isolated account/slot.
- EUR/USD and USD/JPY are archived (failed multi-asset validation) but the pip-based sizing infrastructure remains (`services/signals/asset_config.py`).
- QQQ/Alpaca infrastructure is registered for research/future use.

### Repository layout

| Directory | Purpose |
| :--- | :--- |
| `server/` | FastAPI app, Alembic migrations, `scripts/`, `tests/`, `research/`, ORB data/checkpoints, `.env` |
| `client/` | React/TypeScript dashboard (`src/`, built `dist/`) |
| `app/` | Two legacy helper scripts (`import_history.py`, `backtest_report.py`) |
| `data/` | ORB market-data cache (`cache/us100_minute_5.csv`) and state JSON |
| `scripts/`, `run_backfill.bat` | Legacy/backfill entry points (older `D:\trade` layout) |
| `docs/`, `reports/` | Audits, contracts, experiment logs; canonical baseline v2 and replay results |
| `.github/workflows/render-keepalive.yml` | Pings `/ping` every 5 min during market hours (no CI/test pipeline) |
| `.rayu/` | Local AI workflow settings / permission allowlist |

---

## 2. Backend layout (`server/app/`)

| Path | Responsibility |
| :--- | :--- |
| `main.py` | FastAPI entrypoint, lifespan, middleware, auth guard, router inclusion |
| `core/config.py` | Central `Settings` (Pydantic Settings + `.env`), active symbols, all thresholds |
| `core/database.py`, `core/security.py`, `core/metrics.py`, `core/time_utils.py` | DB sessions/engine, JWT/session helpers, in-memory metrics, time utils |
| `models/` | SQLAlchemy ORM models (candles, signals, paper trading, news, ORB shadow, backtests, …) |
| `schemas/` | Pydantic request/response models |
| `api/v1/` | REST routers (health, market, indicators, structure, liquidity, news, signals, paper, dashboard, auth, telegram, config, backtest, orb_shadow) |
| `services/market_data/` | Provider abstraction, ingestion, resampling, calendar/freshness filters, caching |
| `services/{indicators,structure,liquidity,sweep}/` | Pure analytical engines (ATR/EMA/RSI, swings/BOS/CHoCH/MTF, S/R & sweeps) |
| `services/signals/` | Confluence engine, strategies, scoring, risk engine, path validation, lifecycle, ORB service |
| `services/strategies/` | `BaseStrategy`, `StrategyManager`, `SMCStrategy`, `orb_strategy/` |
| `services/paper_trading/` | Account manager, order executor, position manager, exit monitor, broker specs |
| `services/telegram/` | Scanner/scheduler, client, message formatter, broadcast, command handler |
| `services/news/` | News provider + blackout filter |
| `services/backtesting/` | Walk-forward harness, backtest engine/service, metrics |

API routes are mounted at `/api/v1/*` (`api/v1/router.py`); public endpoints are `/ping`, `/`, `/docs`, `/api/v1/auth/*`, `/api/v1/health/*`, and the Telegram webhook. Every other request requires a Bearer JWT (`main.py` session middleware). Interactive docs: `http://localhost:8000/docs`.

---

## 3. Data flow — signal to execution

```mermaid
flowchart TD
    S["APScheduler cron (:00/:15/:30/:45 +10s UTC)<br/>or manual /telegram trigger"] --> SC["AutomatedMarketScanner.run_scan_cycle()"]
    SC --> P["Provider (CachedMarketDataProvider)<br/>fetch XAU/USD 15m candles"]
    P --> I["IngestionService: upsert candles table<br/>drop forming bars + closed-market bars"]
    I --> R["Resample to 30m/1h/4h/1d<br/>(closed buckets only)"]
    R --> N["NewsFilterEngine blackout check"]
    N --> SG["SignalGenerator → ConfluenceEngine.evaluate()"]
    SG --> A["Analysis: IndicatorService, MultiTimeframeStructureEngine, LiquidityService"]
    A --> M["StrategyManager.run_all_strategies()<br/>SMCStrategy + ORBStrategy"]
    M --> X["Confluence: score ≥ MIN_SETUP_SCORE (60),<br/>PathValidator, RiskEngine (SL/TP/lots)"]
    X --> D["Fingerprint + cooldown dedup<br/>(lifecycle / DB signals)"]
    D --> DB[("signals table")]
    D --> PT["PaperTradingService: auto-execute order<br/>(MAX_OPEN_POSITIONS cap)"]
    D --> TG["Telegram formatter + broadcast"]
    PT --> EM["Exit monitor (0.5s quote ticks)<br/>TP / SL / EOD exits"]
```

Key steps:

1. **Scheduling** — the scanner fires 10 seconds after each 15-minute candle close so the provider has persisted the closed bar. A separate 5-minute job runs the US100 ORB cycle. Manual triggers: `POST /api/v1/telegram/scanner/trigger`, `/webhook`.
2. **Ingestion & hygiene** — `TwelveDataProvider` enforces rate/budget limits; forming candles are dropped; `calendar.py` filters closed-market bars (DST-aware NY session); `resample.py` derives higher timeframes anchored to UTC (daily anchored to 17:00 NY).
3. **Analysis** — indicators (ATR/EMA/RSI/price action), structure (swings, BOS/CHoCH, trend), and liquidity (S/R zones, sweeps) feed the strategies. `CachedMarketDataProvider` + `derived_cache` coalesce upstream calls and serve last-good values on throttling.
4. **Strategy & consensus** — `ConfluenceEngine.evaluate_multi()` calls `StrategyManager`, which fan-outs to registered `BaseStrategy` implementations (`SMCStrategy` with structure 35 / liquidity 40 / price action 25, floor 60, long-only lock, LTF-confirmation penalty; `ORBStrategy` with 09:30–09:35 ET range/direction rules for US100). Per-strategy exceptions are isolated.
5. **Risk** — `RiskEngine.resolve_levels()` is the single SL/TP/lot calculator. Given a signal entry, it resolves the nearest 15m structural swing, buffers with 0.5·ATR(14), widens to a 20-point floor (cap per `asset_config.py`), and sets TP at a fixed R multiple. Wide structural stops are never a rejection reason.
6. **Persistence & dedup** — deterministic SHA-256 fingerprint over `(symbol, timeframe, direction, entry, SL, candle timestamp, strategy)`; in-memory + DB cooldown (`SIGNAL_COOLDOWN_HOURS`) and `lifecycle.py` executed-setup idempotency suppress repeats.
7. **Auto paper execution** — qualified signals become `paper_trades` directly in the DB, capped by `MAX_OPEN_POSITIONS` per strategy account and idempotent per signal. Telegram emits an `AUTO-EXECUTED` alert.
8. **Exits** — an app-side `exit_monitor` polls cached quote ticks every 0.5s to trigger TP/SL/EOD closes and sends close alerts. There is no external broker fill integration; execution is fully simulated via the frozen `optionB-v1` contract.

---

## 4. API & frontend

- **API** — FastAPI with CORS limited to explicit `FRONTEND_ORIGIN` values, proxy-header trust for the Netlify → Render hop, request latency middleware, and a Bearer-JWT session guard. All routes require the JWT except explicit public paths (`/ping`, `/docs`, `/api/v1/auth/*`, `/api/v1/health/*`, Telegram webhook, and the read-only `GET /api/v1/news/feed`). The private `GET/POST/PATCH/DELETE /api/v1/journal` router resolves a concrete `User` from the session and scopes every row to that `user_id`. `GET /api/v1/dashboard/snapshot` returns one atomic, concurrently-assembled snapshot (quote, candles, indicators, structure, liquidity, paper summary, positions, trades, performance, signals, news, statuses, config) so the UI cannot show disagreeing values. Section failures are isolated.
- **Frontend** — React 19 SPA (`client/src/App.tsx`, `pages/Dashboard.tsx`, `pages/{Login,Landing,AuthCallback}.tsx`) with context-based auth (`contexts/AuthContext.tsx`, JWT in localStorage, transient-failure retries), a single typed API client (`services/api.ts`, same-origin `/api/v1`, Bearer header, ~4s timeout) whose `getDashboardSnapshot()` replaces an older 10-endpoint poll waterfall, and components for the signal matrix, KPIs, active positions, confluence cards, charts (`lightweight-charts`), news/telemetry, and notification settings. Same-origin `/api` proxy in dev (Vite) and prod (Netlify); `npm run build` type-checks (`tsc`) then bundles with Vite.

---

## 5. Persistence

SQLAlchemy models in `server/app/models/` (~18 registered models), managed by Alembic (9 migrations, from `46a42123bdb1` initial through later revisions such as `f2a9c4d7e1b6`; `paper_trades.broker_profile` and ORB shadow tables were added after the old audit). Startup performs idempotent schema healing for known columns and logs the Alembic current/head revision.

Core table groups:

- **Market data:** `candles`, `api_usage`
- **Analysis:** `liquidity_events`, `structure_events`, `news_events`, `crt_sweep_events`
- **Signals:** `signals`, `signal_candidates`, `executed_setup`
- **Paper trading:** `virtual_accounts`, `account_transactions`, `paper_trades`
- **Backtests / research:** `backtest_runs`, `backtest_trades`
- **Auth / ORB / Journal:** `users`, `login_tokens`, `orb_shadow_bars`, `orb_shadow_trades`, `trade_journal` (per-user private trade/psychology notes)

Default DB is `sqlite:///./trade.db`; production uses Neon PostgreSQL. Additional local caches live under `server/app/data/` (Binance OHLCV sqlite) and `server/data/` (monthly checkpoint JSON).

`main.py` also heals legacy `PENDING` MARKET paper trades into `OPEN` on startup so "ghost" positions do not break the atomic dashboard summary.

---

## 6. Configuration & deployment

- All settings live in `server/app/core/config.py` (`Settings`, Pydantic Settings). Secrets (`TWELVE_DATA_API_KEY`, `TELEGRAM_BOT_TOKEN`, `JWT_SECRET_KEY`, `DATABASE_URL`, provider keys) come from environment / gitignored `.env`; start from `server/.env.example`.
- Notable defaults: `MIN_SETUP_SCORE=60`, `MAX_RISK_PERCENT=5`, `MAX_OPEN_POSITIONS=1`, `MIN_RR_TP1=3`, `SIGNAL_COOLDOWN_HOURS=2`, `SCANNER_TIMEFRAMES=["1h","15m"]`, `ORB_ENABLED=True`, `AUTH_ENABLED=True`.
- **Local:** `npm run dev` runs Uvicorn (`server`, port 8000) and Vite (`client`, port 3000) concurrently.
- **Production:** Netlify builds the SPA and proxies `/api/*` to the Render backend (`https://signal-bot-hemp.onrender.com`) with forwarded headers; Render installs `server/requirements.txt`, applies Alembic migrations, and starts Uvicorn. `/ping` is a keepalive for the free tier.
- Fail-fast guards reject running LIVE mode with the mock data provider and warn on the dev JWT secret in production.

---

## 7. Testing & research

- `server/tests/` — ~100 pytest files covering auto-execution, scanner/scheduler, ORB live-paper integration, auth/risk, telegram engines, strategies, execution-invariance, migrations, etc. Run with `cd server && python -m pytest -q` (README records 333 passed).
- `client` — `npm run build` for type-check + production build; one component test (`chartQuoteIsolation.test.ts`).
- CI is limited to `.github/workflows/render-keepalive.yml` (Render wake-up pings); tests are run locally.
- `server/scripts/` — backfill, history import, backtest reports, sweep backtests, paper funding.
- `server/research/` — strategy research and archived shadow runners.
- `reports/` — canonical baseline v2 and delta reports (descriptive only; control tests still fail).
- `docs/` — detailed audits, execution contract, experiment logs, freeze notes, and AI workflow rules (`RAYU.md`).

---

## 8. Architectural invariants

1. **One entry, one risk actor** — the Signal Engine finds the entry; `RiskEngine` exclusively owns SL/TP/lot placement. No ATR/candle-extreme stop fallback; structural stops are widened/clamped, never rejected.
2. **Frozen execution contract** — `optionB-v1` simulator rules (fills, gaps, voids, R denominator, costs) are unchanged by strategy work.
3. **Truthful state** — the dashboard reads a single atomic `/paper/summary` snapshot so equity, P&L, and the position ledger always agree.
4. **Closed-candle discipline** — scans run on fully closed, persisted, market-open bars; forming and synthetic closure bars are filtered.
5. **Idempotent automation** — fingerprints + cooldowns + per-signal uniqueness prevent duplicate signals/orders.
6. **Strategy isolation** — strategies are pluggable via `BaseStrategy`/`StrategyManager`; a failing strategy cannot break the pipeline, and symbols are gated by explicit enable/disable sets.
