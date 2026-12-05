/**
 * QuantView Backend API Service
 * Connects frontend dashboard to FastAPI backend endpoints:
 * - /api/v1/health
 * - /api/v1/paper/account
 * - /api/v1/paper/positions
 * - /api/v1/paper/positions/{id}/close
 * - /api/v1/paper/performance
 * - /api/v1/signals
 * - /api/v1/signals/scan
 * - /api/v1/market/{symbol}/candles
 * - /api/v1/news/calendar
 * - /api/v1/news/check/{symbol}
 * - /api/v1/telegram/status
 * - /api/v1/telegram/broadcast
 */

import { API_BASE_PATH } from '../config/sameOrigin';
import { clearAuthToken, getAuthToken } from './authToken';
import type { OrbPaperPerformanceResponse } from '../types';

// Same-origin only. Netlify (prod) and Vite (dev) proxy /api/* to the backend.
// Auth travels in a Bearer header, so no cookies or credentialed fetches.
// An absolute backend host in env is deliberately ignored.
const configuredBase = (import.meta.env.VITE_API_URL || '').trim().replace(/\/+$/, '');
const API_BASE = configuredBase.startsWith('/api') ? configuredBase : API_BASE_PATH;

/** Fired on any authenticated 401 so AuthContext can drop the JWT and route guards can redirect. */
export const UNAUTHORIZED_EVENT = 'quantview:unauthorized';

export interface HealthResponse {
  status: string;
  database_connected: boolean;
  app_version: string;
  supported_symbols: string[];
  supported_timeframes: string[];
  candle_counts: Record<string, Record<string, number>>;
  server_time_utc: string;
  scanner_enabled: boolean;
  scanner_running: boolean;
}

export interface AppConfig {
  min_confluence_score: number;
  smc_allow_short?: boolean;
  min_sl_points?: number;
  max_sl_points?: number;
  max_open_positions?: number;
  duplicate_cooldown_hours: number;
  risk_per_order_pct: number;
  news_buffer_pre_min: number;
  news_buffer_post_min: number;
  min_rr_tp1: number;
  min_rr_tp2: number;
  quote_poll_seconds: number;
  mode: string;
  provider_name: string;
  quote_max_age_seconds: number;
  quote_cache_ttl_seconds?: number;
  quote_response_cache_ttl_seconds?: number;
  derived_cache_ttl_seconds?: number;
  dashboard_poll_seconds?: number;
  quote_idle_cache_ttl_seconds?: number;
  quote_presence_ttl_seconds?: number;
  quote_stale_after_seconds?: number;
  active_symbols: string[];
  telegram_bot_username?: string;
}

export interface AuthUser {
  id: string;
  telegram_id: number | null;
  username: string | null;
  first_name: string | null;
  is_admin: boolean;
  created_at?: string | null;
}

export interface SessionResponse {
  authenticated: boolean;
  user: AuthUser | null;
  /** JWT issued by /auth/verify (magic-link flow). */
  token?: string | null;
}

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
  }
}

export interface PaperSummary {
  account: BackendAccount;
  positions: BackendPosition[];
  tick_price: number | null;
  tick_source: string;
  as_of: string;
}

/** One round-trip carrying every data group the dashboard main poll needs. */
export interface DashboardSnapshot {
  symbol: string;
  timeframe: string;
  quote: BackendQuote | null;
  /** Fast quote tick for the chart's forming bar (separate from cached candles). */
  live_quote: BackendQuote | null;
  candles: any[];
  indicators: any | null;
  structure: any | null;
  liquidity: any | null;
  paper_summary: PaperSummary | null;
  positions: BackendPosition[];
  trades: BackendPaperTrade[];
  performance: BackendPerformance | null;
  signals: BackendSignal[];
  news: BackendNewsEvent[];
  blackout: BackendBlackoutCheck | null;
  telegram_status: BackendTelegramStatus | null;
  scanner_status: BackendScannerStatus | null;
  config: AppConfig | null;
  as_of: string;
  timings_ms: Record<string, number>;
}

export interface BackendQuote {
  symbol: string;
  price: number;
  bid?: number | null;
  ask?: number | null;
  high?: number | null;
  low?: number | null;
  volume?: number | null;
  timestamp: string;
  provider_timestamp?: string | null;
  fetched_at?: string | null;
  last_price_change_at?: string | null;
  source: string;
  provider?: string;
  provider_symbol?: string;
  age_seconds?: number;
  is_stale?: boolean;
  degraded?: boolean;
  fallback_reason?: string | null;
  cached?: boolean;
  cache_age_ms?: number | null;
}

export interface BackendAccount {
  id: number;
  name: string;
  balance: number;
  equity: number;
  margin_used: number;
  free_margin: number;
  margin_level_pct: number;
  currency: string;
  open_positions_count: number;
  floating_pnl: number;
  realized_pnl: number;
  total_return_pct: number;
}

export interface BackendPosition {
  id: number;
  account_id: number;
  signal_id?: number | null;
  symbol: string;
  direction: 'BUY' | 'SELL';
  order_type: string;
  status: string;
  entry_price: number;
  current_price: number;
  price_source?: 'quote' | 'candle' | 'stored' | null;
  stop_loss: number;
  take_profit_1: number;
  take_profit_2?: number | null;
  initial_position_size: number;
  remaining_position_size: number;
  margin_used: number;
  unrealized_pnl: number;
  pnl_pips: number;
  opened_at: string;
}

export interface BackendPerformance {
  initial_balance?: number;
  current_balance?: number;
  current_equity?: number;
  total_realized_pnl?: number;
  total_unrealized_pnl?: number;
  total_return_pct?: number;
  margin_used?: number;
  free_margin?: number;
  margin_level_pct?: number;
  total_trades?: number;
  open_trades?: number;
  closed_trades?: number;
  winning_trades?: number;
  losing_trades?: number;
  win_rate?: number;
  win_rate_pct?: number;
  profit_factor?: number;
  max_drawdown?: number;
  max_drawdown_pct?: number;
  sharpe_ratio?: number;
  expectancy_pips?: number;
}

export interface BackendSignal {
  id: number;
  symbol: string;
  timeframe: string;
  direction: 'BUY' | 'SELL';
  setup_score?: number;
  confluence_score?: number;
  entry_price: number;
  stop_loss: number;
  take_profit_1: number;
  take_profit_2?: number;
  risk_reward?: number;
  risk_reward_ratio?: number;
  reasons?: string[];
  status: string;
  trend_alignment?: string | null;
  htf_trend?: string | null;
  is_broadcasted?: boolean;
  timestamp: string;
}

export interface BackendNewsEvent {
  id: number;
  currency: string;
  event_name?: string;
  title?: string;
  event?: string;
  impact: 'HIGH' | 'MEDIUM' | 'LOW';
  scheduled_time: string;
  previous: string;
  forecast: string;
  actual?: string | null;
}

export interface BackendBlackoutCheck {
  in_blackout: boolean;
  symbol: string;
  reason?: string;
  event_title?: string;
  minutes_to_next_event?: number;
}

export interface BackendCandle {
  id: number;
  symbol: string;
  timeframe: string;
  timestamp: string;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
}

export interface BackendTelegramStatus {
  is_configured: boolean;
  bot_token_present: boolean;
  chat_id_present: boolean;
  mode: string;
  total_messages_sent: number;
  last_message_at?: string;
}

export interface BackendPaperTrade {
  id: number;
  account_id: number;
  signal_id?: number | null;
  symbol: string;
  direction: 'BUY' | 'SELL';
  order_type: string;
  status: string;
  target_entry_price?: number | null;
  entry_price: number;
  current_price: number;
  stop_loss: number;
  take_profit_1: number;
  take_profit_2?: number | null;
  initial_position_size: number;
  remaining_position_size: number;
  margin_used: number;
  tp1_hit: boolean;
  realized_pnl: number;
  unrealized_pnl: number;
  pnl_pips: number;
  return_r: number;
  exit_price?: number | null;
  exit_reason?: string | null;
  opened_at: string;
  closed_at?: string | null;
  created_at: string;
}

export interface BackendFairValueGap {
  index: number;
  timestamp: string;
  fvg_type: 'BULLISH_FVG' | 'BEARISH_FVG';
  top_price: number;
  bottom_price: number;
  gap_size: number;
  gap_pips: number;
  is_mitigated: boolean;
  mitigated_timestamp?: string | null;
}

export interface BackendIndicatorAnalysis {
  symbol: string;
  timeframe: string;
  timestamp: string;
  current_price: number;
  ema: {
    ema_fast?: number | null;
    ema_mid?: number | null;
    ema_slow?: number | null;
    ema_trend: string;
    golden_cross: boolean;
    death_cross: boolean;
    price_vs_ema200?: string | null;
  };
  rsi: {
    rsi_value?: number | null;
    condition: string;
    is_overbought: boolean;
    is_oversold: boolean;
  };
  atr: {
    atr_value?: number | null;
    atr_pips?: number | null;
    volatility_state: string;
    suggested_sl_distance_pips?: number | null;
    suggested_tp_distance_pips?: number | null;
  };
  divergences?: Array<{
    divergence_type: string;
    start_timestamp: string;
    end_timestamp: string;
    price_start: number;
    price_end: number;
    rsi_start: number;
    rsi_end: number;
    strength: number;
  }>;
  recent_patterns?: Array<{
    index: number;
    timestamp: string;
    pattern_type: string;
    confidence: number;
    description: string;
  }>;
  active_fvgs: BackendFairValueGap[];
  confluence_bias: string;
  confluence_score: number;
}

export interface BackendLiquidityZones {
  symbol: string;
  timeframe: string;
  sr_zones: Array<{
    zone_type: 'SUPPORT' | 'RESISTANCE';
    price_low: number;
    price_high: number;
    center_price: number;
    touch_count: number;
    strength: number;
    is_fresh: boolean;
    last_touch_timestamp?: string | null;
  }>;
  liquidity_pools: Array<{
    pool_type: 'EQUAL_HIGHS' | 'EQUAL_LOWS';
    price_level: number;
    touch_points: number;
    first_timestamp: string;
    last_timestamp: string;
    is_swept: boolean;
  }>;
}

export interface BackendStructureAnalysis {
  symbol: string;
  timeframe: string;
  trend: string;
  trend_strength: number;
  key_resistance?: number | null;
  key_support?: number | null;
  last_swing_high?: any;
  last_swing_low?: any;
  higher_highs_count?: number;
  higher_lows_count?: number;
  lower_highs_count?: number;
  lower_lows_count?: number;
  equal_highs_count?: number;
  equal_lows_count?: number;
}

export interface BackendScannerStatus {
  is_enabled: boolean;
  interval_minutes: number;
  scanned_symbols: string[];
  scanned_timeframes: string[];
  auto_paper_trade: boolean;
  is_running: boolean;
  last_scan_at?: string | null;
  next_scan_at?: string | null;
  last_scan_signals_count: number;
  total_scans_completed: number;
}

export interface BackendMarketScanResult {
  scan_time: string;
  timeframe: string;
  symbols_scanned: number;
  qualified_signals_count: number;
  signals: Array<{
    symbol: string;
    timeframe: string;
    direction: string;
    setup_score: number;
    is_actionable: boolean;
    signal?: BackendSignal | null;
    blackout_blocked: boolean;
    reasons: string[];
  }>;
}

export interface BackendMarketSymbolInfo {
  symbol: string;
  base_currency: string;
  quote_currency: string;
  pip_size: number;
  description: string;
}

export interface BackendNewsSyncReport {
  timestamp: string;
  events_ingested: number;
  events_updated: number;
  total_events_in_db: number;
  source: string;
}

/** Public read-only news feed (GET /api/v1/news/feed). */
export interface PublicNewsItem {
  id: number | null;
  currency: string;
  title: string;
  impact: 'HIGH' | 'MEDIUM' | 'LOW';
  published_at: string;
  previous: string | null;
  forecast: string | null;
  actual: string | null;
  source: 'database' | 'provider';
}

export interface PublicNewsFeedResponse {
  items: PublicNewsItem[];
  source: 'database' | 'provider' | 'unavailable';
  count: number;
  fetched_at: string;
  is_live: boolean;
}

/** Private trading journal (GET/POST/PATCH/DELETE /api/v1/journal). */
export type JournalDirection = 'LONG' | 'SHORT';

export interface TradeJournalEntry {
  id: number;
  user_id: string;
  symbol: string;
  direction: JournalDirection;
  entry_price: number;
  exit_price: number | null;
  stop_loss: number | null;
  take_profit: number | null;
  pnl_percent: number | null;
  strategy: string | null;
  emotion: string | null;
  notes: string | null;
  created_at: string;
  updated_at: string;
}

export type TradeJournalCreate = Pick<
  TradeJournalEntry,
  | 'symbol'
  | 'direction'
  | 'entry_price'
  | 'exit_price'
  | 'stop_loss'
  | 'take_profit'
  | 'pnl_percent'
  | 'strategy'
  | 'emotion'
  | 'notes'
>;

export type TradeJournalUpdate = Partial<TradeJournalCreate>;

export interface TelegramBroadcastResponse {
  success: boolean;
  message_id?: number | null;
  chat_id?: string | null;
  text_sent: string;
  sent_at: string;
  error?: string | null;
}

// Fetch wrapper with timeout and response timing
async function fetchWithTiming<T>(url: string, options: RequestInit = {}, timeoutMs = 4000): Promise<{ data: T; durationMs: number }> {
  const start = performance.now();
  const controller = new AbortController();
  const id = setTimeout(() => controller.abort(), timeoutMs);

  try {
    const method = (options.method || 'GET').toUpperCase();
    const hasBody = method !== 'GET' && method !== 'HEAD' && options.body !== undefined;
    const token = getAuthToken();
    const res = await fetch(url, {
      ...options,
      signal: controller.signal,
      headers: {
        // Only send Content-Type when there is a body. On bodyless GETs this
        // header is what forces a CORS preflight before every dashboard poll.
        ...(hasBody ? { 'Content-Type': 'application/json' } : {}),
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
        ...(options.headers || {}),
      },
    });
    const durationMs = Math.round(performance.now() - start);

    // Guard: if the response is not JSON (e.g. Netlify HTML error page when
    // Render is cold-starting, or a proxy 502/504 that slips through as 200),
    // treat it as a server error so callers never hit a SyntaxError.
    const contentType = res.headers.get('content-type') ?? '';
    const isJson = contentType.includes('application/json');

    if (!res.ok) {
      // A 401 from any private endpoint means the session is no longer usable.
      // Notify AuthContext so protected routes redirect to /login immediately.
      if (res.status === 401 && typeof window !== 'undefined') {
        window.dispatchEvent(new Event(UNAUTHORIZED_EVENT));
      }
      // Surface the backend `detail` so operators see the real rejection reason
      // (e.g. staleness, no 15m candles) instead of a generic "Bad Request".
      let detail = '';
      if (isJson) {
        try {
          const body = await res.json();
          detail = typeof body?.detail === 'string' ? body.detail : JSON.stringify(body?.detail ?? body);
        } catch {
          detail = res.statusText;
        }
      } else {
        detail = res.statusText || `non-JSON response (content-type: ${contentType || 'none'})`;
      }
      throw new ApiError(res.status, `HTTP ${res.status}: ${detail || res.statusText}`);
    }

    // Even a 200 can carry an HTML body (Netlify CDN 200 for the SPA when the
    // proxy rule is missed, or a cold-start redirect that lands on /index.html).
    if (!isJson) {
      throw new ApiError(
        502,
        `Expected JSON but got "${contentType || 'unknown content-type'}" from ${url}. ` +
        `This usually means the /api/* proxy rule is not matching or Render is returning an error page.`
      );
    }

    const data = await res.json();
    return { data, durationMs };
  } finally {
    clearTimeout(id);
  }
}

export const quantViewApi = {
  // 0. Configuration check (read-only, single source of truth)
  async getConfig(): Promise<{ data: AppConfig; durationMs: number }> {
    console.log('[API] GET /api/v1/config');
    return fetchWithTiming<AppConfig>(`${API_BASE}/config`);
  },

  // 1. Health check
  async getHealth(): Promise<{ data: HealthResponse; durationMs: number }> {
    console.log('[API] GET /api/v1/health');
    return fetchWithTiming<HealthResponse>(`${API_BASE}/health`);
  },

  // 2. Paper Trading Account
  async getAccount(): Promise<{ data: BackendAccount; durationMs: number }> {
    console.log('[API] GET /api/v1/paper/account');
    return fetchWithTiming<BackendAccount>(`${API_BASE}/paper/account`);
  },

  // 3. Atomic paper snapshot (account + positions from one live price tick)
  async getSummary(): Promise<{ data: PaperSummary; durationMs: number }> {
    console.log('[API] GET /api/v1/paper/summary');
    return fetchWithTiming<PaperSummary>(`${API_BASE}/paper/summary`);
  },

  // 3a. Single dashboard snapshot — replaces the 10-endpoint poll waterfall.
  async getDashboardSnapshot(
    symbol = 'XAU/USD',
    timeframe = '15m',
  ): Promise<{ data: DashboardSnapshot; durationMs: number }> {
    console.log('[API] GET /api/v1/dashboard/snapshot');
    const url = `${API_BASE}/dashboard/snapshot?symbol=${encodeURIComponent(symbol)}&timeframe=${encodeURIComponent(timeframe)}`;
    const timeout = Number(import.meta.env.VITE_SNAPSHOT_TIMEOUT_MS || 10000);
    return fetchWithTiming<DashboardSnapshot>(url, {}, timeout);
  },

  // 3b. Paper Trading Open Positions
  async getPositions(): Promise<{ data: BackendPosition[]; durationMs: number }> {
    console.log('[API] GET /api/v1/paper/positions?status=OPEN');
    return fetchWithTiming<BackendPosition[]>(`${API_BASE}/paper/positions?status=OPEN`);
  },

  // 4. Close Position
  async closePosition(tradeId: number | string): Promise<{ data: BackendPosition; durationMs: number }> {
    console.log(`[API] POST /api/v1/paper/positions/${tradeId}/close`);
    return fetchWithTiming<BackendPosition>(`${API_BASE}/paper/positions/${tradeId}/close`, {
      method: 'POST',
      body: JSON.stringify({
        close_ratio: 1.0,
        exit_reason: 'MANUAL_CLOSE_DASHBOARD',
      }),
    });
  },

  // 5. Portfolio Performance Metrics
  async getPerformance(): Promise<{ data: BackendPerformance; durationMs: number }> {
    console.log('[API] GET /api/v1/paper/performance');
    return fetchWithTiming<BackendPerformance>(`${API_BASE}/paper/performance`);
  },

  // 6. Paper Trading Trade History (Closed Positions)
  async getTradeHistory(limit = 50): Promise<{ data: BackendPaperTrade[]; durationMs: number }> {
    console.log(`[API] GET /api/v1/paper/trades?limit=${limit}`);
    return fetchWithTiming<BackendPaperTrade[]>(`${API_BASE}/paper/trades?limit=${limit}`);
  },

  // 8. Signals (Default unified=true for multi-timeframe consensus)
  // Balance and risk % are resolved server-side from the active paper account.
  async getSignals(limit = 20, unified = true): Promise<{ data: BackendSignal[]; durationMs: number }> {
    console.log(`[API] GET /api/v1/signals?limit=${limit}&unified=${unified}`);
    return fetchWithTiming<BackendSignal[]>(`${API_BASE}/signals?limit=${limit}&unified=${unified}`);
  },

  // 9. Scan All Markets On-Demand (Unified Multi-Timeframe)
  // No balance/risk arguments: backend uses the authoritative paper-account context.
  async scanMarkets(timeframe = '1h', unified = true): Promise<{ data: BackendMarketScanResult; durationMs: number }> {
    console.log(`[API] GET /api/v1/signals/scan?unified=${unified}&timeframe=${timeframe}`);
    return fetchWithTiming<BackendMarketScanResult>(`${API_BASE}/signals/scan?unified=${unified}&timeframe=${timeframe}&persist_qualified=true`);
  },

  // 10. Technical Indicators (EMA 20/50/200, RSI, ATR, FVGs, Divergences, Patterns)
  async getIndicators(symbol: string, timeframe = '15m', limit = 200): Promise<{ data: BackendIndicatorAnalysis; durationMs: number }> {
    const encodedSym = encodeURIComponent(symbol);
    console.log(`[API] GET /api/v1/indicators/${encodedSym}?timeframe=${timeframe}`);
    return fetchWithTiming<BackendIndicatorAnalysis>(`${API_BASE}/indicators/${encodedSym}?timeframe=${timeframe}&limit=${limit}`);
  },

  // 11. Liquidity, Support/Resistance Zones & Equal High/Low Pools
  async getLiquidityZones(symbol: string, timeframe = '15m', limit = 200): Promise<{ data: BackendLiquidityZones; durationMs: number }> {
    const encodedSym = encodeURIComponent(symbol);
    console.log(`[API] GET /api/v1/liquidity/${encodedSym}/zones?timeframe=${timeframe}`);
    return fetchWithTiming<BackendLiquidityZones>(`${API_BASE}/liquidity/${encodedSym}/zones?timeframe=${timeframe}&limit=${limit}`);
  },

  // 12. Market Structure Analysis (HH, HL, LH, LL, Swings)
  async getStructure(symbol: string, timeframe = '15m', limit = 200): Promise<{ data: BackendStructureAnalysis; durationMs: number }> {
    const encodedSym = encodeURIComponent(symbol);
    console.log(`[API] GET /api/v1/structure/${encodedSym}?timeframe=${timeframe}`);
    return fetchWithTiming<BackendStructureAnalysis>(`${API_BASE}/structure/${encodedSym}?timeframe=${timeframe}&limit=${limit}`);
  },

  // 13. News Calendar
  async getNewsCalendar(limit = 25): Promise<{ data: BackendNewsEvent[]; durationMs: number }> {
    console.log(`[API] GET /api/v1/news/calendar?limit=${limit}`);
    return fetchWithTiming<BackendNewsEvent[]>(`${API_BASE}/news/calendar?limit=${limit}`);
  },

  // 13b. Public news feed (unauthenticated, real provider/DB data)
  async getPublicNewsFeed(limit = 20): Promise<{ data: PublicNewsFeedResponse; durationMs: number }> {
    console.log(`[API] GET /api/v1/news/feed?limit=${limit}`);
    return fetchWithTiming<PublicNewsFeedResponse>(`${API_BASE}/news/feed?limit=${limit}`);
  },

  // 14. Sync Economic News Calendar from Provider
  async syncNewsCalendar(): Promise<{ data: BackendNewsSyncReport; durationMs: number }> {
    console.log('[API] POST /api/v1/news/sync');
    return fetchWithTiming<BackendNewsSyncReport>(`${API_BASE}/news/sync`, { method: 'POST' });
  },

  // 15. News Blackout Check
  async checkBlackout(symbol: string): Promise<{ data: BackendBlackoutCheck; durationMs: number }> {
    const encodedSym = encodeURIComponent(symbol);
    console.log(`[API] GET /api/v1/news/check/${encodedSym}`);
    return fetchWithTiming<BackendBlackoutCheck>(`${API_BASE}/news/check/${encodedSym}`);
  },

  // 16. Historical Candlesticks for Charts & Pricing
  async getCandles(symbol: string, timeframe = '15m', limit = 30): Promise<{ data: BackendCandle[]; durationMs: number }> {
    const encodedSym = encodeURIComponent(symbol);
    console.log(`[API] GET /api/v1/market/${encodedSym}/candles?timeframe=${timeframe}&limit=${limit}`);
    return fetchWithTiming<BackendCandle[]>(`${API_BASE}/market/${encodedSym}/candles?timeframe=${timeframe}&limit=${limit}`);
  },

  // 17. Real-Time Price Quote from Provider
  async getQuote(symbol = 'XAU/USD'): Promise<{ data: BackendQuote; durationMs: number }> {
    const encodedSym = encodeURIComponent(symbol);
    console.log(`[API] GET /api/v1/market/${encodedSym}/quote`);
    return fetchWithTiming<BackendQuote>(`${API_BASE}/market/${encodedSym}/quote`);
  },

  // 17b. Dashboard presence heartbeat. Keeps quote polling on the active cadence;
  // without it the backend stretches the quote cache to the idle TTL.
  async sendPresenceHeartbeat(): Promise<void> {
    try {
      const token = getAuthToken();
      await fetch(`${API_BASE}/market/presence`, {
        method: 'POST',
        headers: token ? { Authorization: `Bearer ${token}` } : {},
      });
    } catch {
      // Presence is best-effort; never break the dashboard on a heartbeat failure.
    }
  },

  // 18. Fetch latest market prices for active pairs (Real-time quote with candle fallback)
  async getLatestPrices(): Promise<Record<string, number>> {
    try {
      const quoteRes = await this.getQuote('XAU/USD');
      if (quoteRes.data && typeof quoteRes.data.price === 'number' && quoteRes.data.price > 0) {
        return { 'XAU/USD': quoteRes.data.price };
      }
    } catch {
      // Fallback to candle close if quote provider is offline or busy
    }

    const symbols = ['XAU/USD'];
    const prices: Record<string, number> = {};

    await Promise.allSettled(
      symbols.map(async (sym) => {
        try {
          const res = await this.getCandles(sym, '15m', 1);
          if (res.data && res.data.length > 0) {
            prices[sym] = res.data[res.data.length - 1].close;
          }
        } catch {
          // Keep empty if failed
        }
      })
    );

    return prices;
  },

  // 19. Supported Symbols Metadata
  async getSymbols(): Promise<{ data: BackendMarketSymbolInfo[]; durationMs: number }> {
    console.log('[API] GET /api/v1/market/symbols');
    return fetchWithTiming<BackendMarketSymbolInfo[]>(`${API_BASE}/market/symbols`);
  },

  // 20. Sync Market Data from Provider
  async syncMarketData(symbol?: string, timeframe?: string, limit = 100): Promise<{ data: any; durationMs: number }> {
    console.log('[API] POST /api/v1/market/sync');
    return fetchWithTiming<any>(`${API_BASE}/market/sync`, {
      method: 'POST',
      body: JSON.stringify({ symbol, timeframe, limit }),
    });
  },

  // 20. Telegram Bot Status
  async getTelegramStatus(): Promise<{ data: BackendTelegramStatus; durationMs: number }> {
    console.log('[API] GET /api/v1/telegram/status');
    return fetchWithTiming<BackendTelegramStatus>(`${API_BASE}/telegram/status`);
  },

  // 21. Send Telegram Test Alert / Broadcast
  async sendTelegramBroadcast(text: string): Promise<{ data: TelegramBroadcastResponse; durationMs: number }> {
    console.log('[API] POST /api/v1/telegram/broadcast');
    return fetchWithTiming<TelegramBroadcastResponse>(`${API_BASE}/telegram/broadcast`, {
      method: 'POST',
      body: JSON.stringify({
        text,
        parse_mode: 'Markdown',
      }),
    });
  },

  // 22. Automated Scanner Status
  async getScannerStatus(): Promise<{ data: BackendScannerStatus; durationMs: number }> {
    console.log('[API] GET /api/v1/telegram/scanner/status');
    return fetchWithTiming<BackendScannerStatus>(`${API_BASE}/telegram/scanner/status`);
  },

  // 23. Manually Trigger Market Scanner Cycle
  async triggerScannerCycle(timeframe = '1h', broadcast = true, autoTrade = true): Promise<{ data: any; durationMs: number }> {
    console.log(`[API] POST /api/v1/telegram/scanner/trigger?timeframe=${timeframe}`);
    return fetchWithTiming<any>(
      `${API_BASE}/telegram/scanner/trigger?timeframe=${timeframe}&broadcast=${broadcast}&auto_trade=${autoTrade}`,
      { method: 'POST' }
    );
  },

  // 24. Telegram magic-link session
  async verifyLogin(token: string): Promise<{ data: SessionResponse; durationMs: number }> {
    return fetchWithTiming<SessionResponse>(`${API_BASE}/auth/verify`, {
      method: 'POST',
      body: JSON.stringify({ token }),
    });
  },

  async getSession(): Promise<{ data: SessionResponse; durationMs: number }> {
    // Cold starts / proxy hiccups must not abort the session bootstrap early.
    return fetchWithTiming<SessionResponse>(`${API_BASE}/auth/me`, {}, 15000);
  },

  async logout(): Promise<void> {
    try {
      await fetchWithTiming(`${API_BASE}/auth/logout`, { method: 'POST' });
    } catch {
      // Best effort — local state is cleared by the caller regardless.
    } finally {
      clearAuthToken();
    }
  },

  // 26. Private Trading Journal (Bearer JWT required; user_id comes from the session)
  async getJournal(
    limit = 100,
    offset = 0,
  ): Promise<{ data: TradeJournalEntry[]; durationMs: number }> {
    console.log(`[API] GET /api/v1/journal?limit=${limit}&offset=${offset}`);
    return fetchWithTiming<TradeJournalEntry[]>(
      `${API_BASE}/journal?limit=${limit}&offset=${offset}`
    );
  },

  async createJournalEntry(
    payload: TradeJournalCreate,
  ): Promise<{ data: TradeJournalEntry; durationMs: number }> {
    console.log('[API] POST /api/v1/journal');
    return fetchWithTiming<TradeJournalEntry>(`${API_BASE}/journal`, {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  async updateJournalEntry(
    id: number,
    payload: TradeJournalUpdate,
  ): Promise<{ data: TradeJournalEntry; durationMs: number }> {
    console.log(`[API] PATCH /api/v1/journal/${id}`);
    return fetchWithTiming<TradeJournalEntry>(`${API_BASE}/journal/${id}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    });
  },

  async deleteJournalEntry(id: number): Promise<{ data: { success: boolean; id: number }; durationMs: number }> {
    console.log(`[API] DELETE /api/v1/journal/${id}`);
    return fetchWithTiming<{ success: boolean; id: number }>(`${API_BASE}/journal/${id}`, {
      method: 'DELETE',
    });
  },

  // 25. US100 ORB Live Paper Performance (from paper_trades DB)
  async getOrbPaperPerformance(limit = 50): Promise<{ data: OrbPaperPerformanceResponse; durationMs: number }> {
    console.log('[API] GET /api/v1/paper/orb/performance');
    return fetchWithTiming<OrbPaperPerformanceResponse>(`${API_BASE}/paper/orb/performance?limit=${limit}`);
  },
};
