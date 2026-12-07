import React, { useState, useEffect, useCallback, useRef } from 'react';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import { Sidebar } from '../components/Sidebar';
import { MobileMenu } from '../components/MobileMenu';
import { Header } from '../components/Header';
import { PerformanceDashboard } from '../components/PerformanceDashboard';
import { SignalMatrix } from '../components/SignalMatrix';
import { ActivePositionsTable } from '../components/ActivePositionsTable';
import { NotificationSettings } from '../components/NotificationSettings';
import { NewsRiskMonitor } from '../components/NewsRiskMonitor';
import { ChartPanel } from '../components/ChartPanel';
import { SystemTelemetry } from '../components/SystemTelemetry';
import { GlassCard } from '../components/ui/GlassCard';
import { KPICard } from '../components/KPICard';
import { ToastContainer, ToastMessage } from '../components/Toast';
import {
  NavigationTab,
  PairSymbol,
  AssetFilter,
  OrbPaperPerformanceResponse,
  TradeSignal,
  Position,
  ClosedTrade,
  AlertConfiguration,
  NewsEvent,
  RiskStatus,
} from '../types';
import {
  initialAccountSummary,
  initialPerformanceStats,
  initialSignals,
  initialPositions,
  initialAlertConfig,
  initialNewsEvents,
  initialRiskStatus,
} from '../data/mockData';
import {
  quantViewApi,
  BackendAccount,
  BackendPosition,
  BackendSignal,
  BackendNewsEvent,
  BackendPerformance,
  BackendPaperTrade,
  BackendTelegramStatus,
  BackendScannerStatus,
  BackendQuote,
  AppConfig,
  DashboardSnapshot,
  ApiError,
} from '../services/api';
import { useAuth } from '../contexts/AuthContext';
import { formatCurrency, getTimeUntil } from '../utils/formatters';
import {
  Activity,
  AlertTriangle,
  ArrowRight,
  CandlestickChart,
  Coins,
  Info,
  RefreshCw,
  ShieldAlert,
  Wallet,
} from 'lucide-react';

const SUPPORTED_PAIRS: PairSymbol[] = ['XAU/USD'];

export interface DashboardProps {
  /** Tab pinned by the route (/dashboard, /signals, /charts). */
  initialTab?: NavigationTab;
}

export const Dashboard: React.FC<DashboardProps> = ({ initialTab = 'dashboard' }) => {
  const { isAdmin, signOut } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const [currentTab, setCurrentTab] = useState<NavigationTab>(initialTab);
  const [account, setAccount] = useState(initialAccountSummary);
  const [stats, setStats] = useState(initialPerformanceStats);
  const [signals, setSignals] = useState<TradeSignal[]>(initialSignals);
  const [positions, setPositions] = useState<Position[]>(initialPositions);
  const [closedTrades, setClosedTrades] = useState<ClosedTrade[]>([]);
  const [alertConfig, setAlertConfig] = useState<AlertConfiguration>(initialAlertConfig);
  const [news, setNews] = useState<NewsEvent[]>(initialNewsEvents);
  const [riskStatus, setRiskStatus] = useState<RiskStatus>(initialRiskStatus);
  const [selectedChartSymbol, setSelectedChartSymbol] = useState<PairSymbol>('XAU/USD');
  const [assetFilter, setAssetFilter] = useState<AssetFilter>('ALL');
  const [orbPaperData, setOrbPaperData] = useState<OrbPaperPerformanceResponse | null>(null);
  const [livePrices, setLivePrices] = useState<Record<string, number>>({});
  const [latestQuote, setLatestQuote] = useState<BackendQuote | null>(null);
  const [appConfig, setAppConfig] = useState<AppConfig | null>(null);
  const [showQuoteDebug, setShowQuoteDebug] = useState<boolean>(false);
  const [showSystemDetails, setShowSystemDetails] = useState<boolean>(false);

  // Telegram & Scanner live status
  const [telegramStatus, setTelegramStatus] = useState<BackendTelegramStatus | null>(null);
  const [scannerStatus, setScannerStatus] = useState<BackendScannerStatus | null>(null);

  // Loading, timing & error states
  const [isInitialLoading, setIsInitialLoading] = useState<boolean>(true);
  const [isRefreshing, setIsRefreshing] = useState<boolean>(false);
  const [isScanningMarkets, setIsScanningMarkets] = useState<boolean>(false);
  const [isSyncingCalendar, setIsSyncingCalendar] = useState<boolean>(false);
  const [isTriggeringScanner, setIsTriggeringScanner] = useState<boolean>(false);
  const [isApiConnected, setIsApiConnected] = useState<boolean>(false);
  const [apiResponseTimeMs, setApiResponseTimeMs] = useState<number>(24);
  const [lastUpdatedSecondsAgo, setLastUpdatedSecondsAgo] = useState<number>(0);
  const [apiErrorMessage, setApiErrorMessage] = useState<string | null>(null);
  const [pollCountdown, setPollCountdown] = useState<number>(30);

  // In-flight request guards to avoid stacking overlapping requests
  const isFetchingAccountRef = useRef<boolean>(false);
  const isFetchingSignalsRef = useRef<boolean>(false);
  const isFetchingNewsRef = useRef<boolean>(false);
  const isFetchingPricesRef = useRef<boolean>(false);
  const isFetchingSnapshotRef = useRef<boolean>(false);
  // True when the last quote poll returned a live (non-STALE) quote. Candle-close
  // refreshes must never overwrite a newer quote while this is true.
  const quoteFreshRef = useRef<boolean>(false);

  // UI interaction states
  const [isMobileSidebarOpen, setIsMobileSidebarOpen] = useState<boolean>(false);
  const [isSidebarCollapsed, setIsSidebarCollapsed] = useState<boolean>(false);
  const [toasts, setToasts] = useState<ToastMessage[]>([]);
  const [isSendingTestTelegram, setIsSendingTestTelegram] = useState<boolean>(false);
  const [testNotificationResult, setTestNotificationResult] = useState<{
    success: boolean;
    message: string;
  } | null>(null);

  const lastFetchTimestampRef = useRef<number>(Date.now());

  // Helper to trigger floating toasts
  const addToast = useCallback((type: 'success' | 'warning' | 'info', title: string, message: string) => {
    const id = `${Date.now()}-${Date.now().toString(36)}`;
    setToasts((prev) => [...prev, { id, type, title, message }]);
  }, []);

  const dismissToast = useCallback((id: string) => {
    setToasts((prev) => prev.filter((t) => t.id !== id));
  }, []);

  // 1. Fetch Account & Positions (Every 30 seconds)
  const fetchAccountAndPositions = useCallback(async () => {
    if (isFetchingAccountRef.current) return;
    isFetchingAccountRef.current = true;
    try {
      // Atomic snapshot — account + positions from ONE shared live price tick,
      // so the header and the Position Ledger can never disagree by a tick.
      const sumRes = await quantViewApi.getSummary();
      const bAcc: BackendAccount = sumRes.data.account;
      const bPositions: BackendPosition[] = sumRes.data.positions;
      console.log('[QuantView API] Summary snapshot:', sumRes.data);

      const calculatedUnrealized = Number((bAcc.equity - bAcc.balance).toFixed(2));
      const calculatedUnrealizedPct = bAcc.balance > 0
        ? Number(((calculatedUnrealized / bAcc.balance) * 100).toFixed(2))
        : 0;

      setAccount({
        balance: bAcc.balance,
        equity: bAcc.equity,
        unrealizedPnl: calculatedUnrealized,
        unrealizedPnlPercent: calculatedUnrealizedPct,
        realizedPnl: bAcc.realized_pnl ?? 0,
        marginUsed: bAcc.margin_used,
        marginAvailable: bAcc.free_margin,
        marginLevelPercent: bAcc.margin_level_pct,
        activePositionsCount: bAcc.open_positions_count,
        todayPnl: calculatedUnrealized,
        brokerStatus: 'CONNECTED',
        latencyMs: sumRes.durationMs,
        currency: bAcc.currency,
      });

      const mapBackendPositions = (rows: BackendPosition[]): Position[] =>
        rows.map((p) => {
          const entry = p.entry_price;
          const current = p.current_price;
          const pnl = p.unrealized_pnl ?? 0;
          const pips = p.pnl_pips ?? 0;
          const size = p.remaining_position_size || p.initial_position_size || 0.1;

          return {
            id: String(p.id),
            symbol: p.symbol as PairSymbol,
            side: p.direction,
            size,
            entryPrice: entry,
            currentPrice: current,
            stopLoss: p.stop_loss,
            takeProfit: p.take_profit_1,
            pnl,
            pnlPercent: Number(((pnl / (entry * size * 1000 || 1)) * 100).toFixed(2)),
            pips,
            openTime: p.opened_at
              ? new Date(p.opened_at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) + ' UTC'
              : '--:-- UTC',
          };
        });

      let positionsToRender: Position[] = Array.isArray(bPositions)
        ? mapBackendPositions(bPositions)
        : [];

      // Fallback for "ghost trades": if the atomic snapshot shows none, ask the
      // authoritative open-positions endpoint directly so a freshly executed
      // (or partially closed) paper trade is never hidden from the Positions tab.
      if (positionsToRender.length === 0) {
        try {
          const openRes = await quantViewApi.getPositions();
          if (Array.isArray(openRes.data) && openRes.data.length > 0) {
            positionsToRender = mapBackendPositions(openRes.data);
          }
        } catch (posErr: any) {
          console.warn('[QuantView API] Open positions fallback failed:', posErr?.message);
        }
      }

      setPositions(positionsToRender);

      // Fetch Closed Trade History
      try {
        const tradesRes = await quantViewApi.getTradeHistory(50);
        const bTrades: BackendPaperTrade[] = tradesRes.data;
        if (Array.isArray(bTrades)) {
          const mappedClosed: ClosedTrade[] = bTrades.map((t) => ({
            id: String(t.id),
            symbol: t.symbol,
            side: t.direction,
            size: t.remaining_position_size || t.initial_position_size || 0.1,
            entryPrice: t.entry_price,
            exitPrice: t.exit_price || t.current_price,
            stopLoss: t.stop_loss,
            takeProfit: t.take_profit_1,
            realizedPnl: t.realized_pnl,
            pnlPips: t.pnl_pips,
            returnR: t.return_r,
            exitReason: t.exit_reason || 'CLOSED',
            openedAt: t.opened_at,
            closedAt: t.closed_at || t.opened_at,
          }));
          setClosedTrades(mappedClosed);
        }
      } catch {
        // Keep previous closed trades
      }

      // Fetch Performance
      try {
        const perfRes = await quantViewApi.getPerformance();
        const bPerf: BackendPerformance = perfRes.data;
        if (bPerf) {
          setStats((prev) => ({
            ...prev,
            winRate: bPerf.win_rate_pct ?? (bPerf.win_rate ? Number((bPerf.win_rate * 100).toFixed(1)) : prev.winRate),
            profitFactor: bPerf.profit_factor ?? prev.profitFactor,
            totalTrades: bPerf.total_trades ?? prev.totalTrades,
            maxDrawdown: bPerf.max_drawdown_pct ?? bPerf.max_drawdown ?? null,
            sharpeRatio: bPerf.sharpe_ratio ?? null,
            expectancyPips: bPerf.expectancy_pips ?? null,
            initialBalance: bPerf.initial_balance ?? null,
          }));
        }
      } catch {
        // Performance table might be empty, keep previous
      }

      setIsApiConnected(true);
      setApiResponseTimeMs(sumRes.durationMs);
      setApiErrorMessage(null);
      lastFetchTimestampRef.current = Date.now();
      setLastUpdatedSecondsAgo(0);
    } catch (err: any) {
      console.warn('[QuantView API] Account/Positions fetch failed:', err.message);
      setIsApiConnected(false);
      setApiErrorMessage(err.message || 'FastAPI backend connection refused');
    } finally {
      isFetchingAccountRef.current = false;
    }
  }, []);

  // Real-Time Price Quote Poll (Every 15s; provider is ~1-min granular and the
  // backend caches for 60s, so this costs zero freshness and ~6x fewer credits).
  const fetchLiveQuotes = useCallback(async () => {
    if (isFetchingPricesRef.current) return;
    isFetchingPricesRef.current = true;
    try {
      const quoteRes = await quantViewApi.getQuote('XAU/USD');
      if (quoteRes.data) {
        const quote = {
          ...quoteRes.data,
          fetched_at: quoteRes.data.fetched_at || new Date().toISOString(),
        };
        setLatestQuote(quote);
        const quoteIsFresh = quote.is_stale !== true;
        quoteFreshRef.current = quoteIsFresh;
        if (typeof quote.price === 'number' && quote.price > 0) {
          setLivePrices((prev) => {
            // Never replace a fresh quote mark with an older cached/candle value.
            if (!quoteIsFresh && prev['XAU/USD'] !== undefined) return prev;
            return { ...prev, 'XAU/USD': quote.price };
          });
        }
      }
    } catch {
      // Fallback to latest prices if quote provider is offline
      try {
        const prices = await quantViewApi.getLatestPrices();
        if (prices && Object.keys(prices).length > 0) {
          setLivePrices(prices);
          if (prices['XAU/USD']) {
            setLatestQuote((prev) => ({
              ...(prev || {
                symbol: 'XAU/USD',
                source: 'candle',
                timestamp: new Date().toISOString(),
              }),
              symbol: 'XAU/USD',
              price: prices['XAU/USD'],
              fetched_at: new Date().toISOString(),
            }));
          }
        }
      } catch {
        // Ignore transient error
      }
    } finally {
      isFetchingPricesRef.current = false;
    }
  }, []);

  // 2. Fetch Signals & Latest Prices (Every 60 seconds)
  const fetchSignalsAndPrices = useCallback(async () => {
    if (isFetchingSignalsRef.current) return;
    isFetchingSignalsRef.current = true;
    try {
      // 1. Fetch live prices from candles for all pairs. A candle close must never
      //    clobber a newer live quote; when the quote is STALE we leave the badge
      //    to say so rather than silently showing a stale candle as real-time.
      const prices = await quantViewApi.getLatestPrices();
      if (prices && Object.keys(prices).length > 0) {
        setLivePrices((prev) => {
          if (quoteFreshRef.current && prev['XAU/USD'] !== undefined) {
            return { ...prices, 'XAU/USD': prev['XAU/USD'] };
          }
          return { ...prev, ...prices };
        });
      }

      // 2. Fetch signals
      const sigRes = await quantViewApi.getSignals(25);
      const bSignals: BackendSignal[] = sigRes.data;
      console.log('[QuantView API] Signals response:', bSignals);

      if (Array.isArray(bSignals)) {
        // Build cards matching SUPPORTED_PAIRS
        const matrixSignals: TradeSignal[] = SUPPORTED_PAIRS.map((sym) => {
          // Find matching unified signal for this symbol
          const matching = bSignals.find((s) => s.symbol === sym);
          const allowShort = appConfig?.smc_allow_short === true;
          const hasActiveActionable = matching && matching.status === 'ACTIVE' && (matching.direction === 'BUY' || (allowShort && matching.direction === 'SELL'));

          if (hasActiveActionable && matching) {
            const isBuy = matching.direction === 'BUY';
            const entry = matching.entry_price || prices[sym] || 0;
            const sl = matching.stop_loss || 0;
            const pipsAtRisk = (entry > 0 && sl > 0)
              ? Math.abs(Math.round(isBuy ? (entry - sl) * 10000 : (sl - entry) * 10000)) / 10
              : undefined;
            const rr = matching.risk_reward || matching.risk_reward_ratio;
            const rawScore = matching.setup_score ?? matching.confluence_score;
            const score = typeof rawScore === 'number' ? Math.round(rawScore) : 0;

            return {
              id: `SIG-${matching.id || sym}`,
              symbol: sym,
              direction: matching.direction,
              confluenceScore: score,
              timeframe: matching.timeframe || '15m',
              entryPrice: entry,
              stopLoss: sl,
              takeProfit1: matching.take_profit_1 || 0,
              takeProfit2: matching.take_profit_2 || 0,
              riskRewardRatio: rr ? `1:${rr.toFixed(1)}` : '--',
              pipsAtRisk,
              timestamp: matching.timestamp
                ? new Date(matching.timestamp).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) + ' UTC'
                : 'Active',
              setupReason: Array.isArray(matching.reasons) && matching.reasons.length > 0
                ? matching.reasons.slice(0, 3).join(' • ')
                : 'Multi-Timeframe Structure Confirmation & Liquidity Sweep',
              trendAlignment: matching.trend_alignment || undefined,
              htfTrend: matching.htf_trend || undefined,
              notifyEnabled: true,
              status: 'ACTIVE',
              hasActiveSignal: true,
            };
          }

          // No active actionable setup currently for this pair:
          // Display Unified Scanning card with real 15m context & score
          const currentMarketPrice = prices[sym] || undefined;
          const waitTf = matching?.timeframe || '15m';
          const rawScore = matching ? (matching.setup_score ?? matching.confluence_score ?? 0) : 0;
          const waitScore = Math.round(rawScore);
          const waitReason = (matching?.reasons && matching.reasons.length > 0)
            ? matching.reasons[0]
            : (matching?.htf_trend ? `1H Trend: ${matching.htf_trend} • Awaiting high-confluence setup` : 'Awaiting Data: Scanning order flow for Breaker Blocks and Fair Value Gaps.');

          return {
            id: `SCAN-${sym}`,
            symbol: sym,
            direction: 'SCANNING',
            confluenceScore: waitScore,
            timeframe: waitTf,
            currentPrice: currentMarketPrice,
            trendAlignment: matching?.trend_alignment || undefined,
            htfTrend: matching?.htf_trend || undefined,
            notifyEnabled: false,
            status: 'SCANNING',
            hasActiveSignal: false,
            setupReason: waitReason,
          };
        });

        setSignals(matrixSignals);
      }
    } catch (err: any) {
      console.warn('[QuantView API] Signals fetch failed:', err.message);
    } finally {
      isFetchingSignalsRef.current = false;
    }
  }, []);

  // 3. Fetch News & Blackout Window (Every 60 seconds)
  const fetchNewsAndRisk = useCallback(async () => {
    if (isFetchingNewsRef.current) return;
    isFetchingNewsRef.current = true;
    try {
      // 1. Fetch economic calendar
      const newsRes = await quantViewApi.getNewsCalendar(30);
      const bNews: BackendNewsEvent[] = newsRes.data;
      console.log('[QuantView API] News response:', bNews);

      if (Array.isArray(bNews) && bNews.length > 0) {
        const mappedNews: NewsEvent[] = bNews.map((n) => {
          const scheduledIso = n.scheduled_time;
          const countdown = getTimeUntil(scheduledIso);
          const isHigh = n.impact === 'HIGH';
          const isBlackoutTrigger = isHigh && countdown.isWithin30m;

          return {
            id: n.id,
            time: scheduledIso,
            currency: n.currency,
            event: n.event_name || n.title || n.event || 'Macro Event',
            impact: n.impact,
            actual: n.actual,
            forecast: n.forecast || '--',
            previous: n.previous || '--',
            minutesUntil: countdown.minutesUntil,
            isBlackoutTrigger,
            scheduledTimeRaw: scheduledIso,
          };
        });

        setNews(mappedNews);
      }

      // 2. Check Blackout status for major pair
      try {
        const blkRes = await quantViewApi.checkBlackout('XAU/USD');
        const bBlackout = blkRes.data;
        if (bBlackout) {
          setRiskStatus({
            isBlackout: bBlackout.in_blackout,
            statusText: bBlackout.reason || (bBlackout.in_blackout ? 'BLACKOUT ACTIVE: Macro event in blackout window' : 'SAFE TO TRADE — Normal trading conditions'),
            activeEvent: bBlackout.event_title || (bBlackout.in_blackout ? 'High-Impact Red Folder Blackout Window Active' : undefined),
            minutesRemaining: bBlackout.minutes_to_next_event ?? 0,
          });
        }
      } catch {
        // Keep previous
      }

      // 3. Check Telegram Bot Status & Background Scanner Status
      try {
        const [tgRes, scanRes] = await Promise.allSettled([
          quantViewApi.getTelegramStatus(),
          quantViewApi.getScannerStatus(),
        ]);

        if (tgRes.status === 'fulfilled' && tgRes.value.data) {
          setTelegramStatus(tgRes.value.data);
          setAlertConfig((prev) => ({
            ...prev,
            telegramChatConnected: tgRes.value.data.is_configured,
            telegramBotHandle: '@signalTheBEST_bot',
          }));
        }

        if (scanRes.status === 'fulfilled' && scanRes.value.data) {
          setScannerStatus(scanRes.value.data);
        }
      } catch {
        // Keep previous
      }
    } catch (err: any) {
      console.warn('[QuantView API] News fetch failed:', err.message);
    } finally {
      isFetchingNewsRef.current = false;
    }
  }, []);

  // Single-endpoint poll: the backend assembles every section in parallel and
  // returns one response, so the UI no longer pays for ~10 serialised GETs.
  const fetchSnapshot = useCallback(async () => {
    if (isFetchingSnapshotRef.current) return;
    isFetchingSnapshotRef.current = true;
    try {
      const res = await quantViewApi.getDashboardSnapshot('XAU/USD', '15m');
      const snap: DashboardSnapshot = res.data;

      if (snap.config) setAppConfig(snap.config);

      // Quote — left panel and chart share the SAME fast quote field.
      const fastQuote = snap.live_quote || snap.quote;
      if (fastQuote) {
        const quote = {
          ...fastQuote,
          fetched_at: fastQuote.fetched_at || new Date().toISOString(),
        };
        setLatestQuote(quote);
        const quoteIsFresh = quote.is_stale !== true;
        quoteFreshRef.current = quoteIsFresh;
      }

      const prices: Record<string, number> = {};
      if (typeof fastQuote?.price === 'number' && fastQuote.price > 0 && !fastQuote.is_stale) {
        prices['XAU/USD'] = fastQuote.price;
      } else if (Array.isArray(snap.candles) && snap.candles.length > 0) {
        const last = snap.candles[snap.candles.length - 1];
        if (typeof last?.close === 'number') prices['XAU/USD'] = last.close;
      }
      setLivePrices((prev) => ({ ...prev, ...prices }));

      // Atomic paper snapshot: account + positions share one live price tick.
      if (snap.paper_summary) {
        const bAcc: BackendAccount = snap.paper_summary.account;
        const unrealized = Number((bAcc.equity - bAcc.balance).toFixed(2));
        setAccount({
          balance: bAcc.balance,
          equity: bAcc.equity,
          unrealizedPnl: unrealized,
          unrealizedPnlPercent: bAcc.balance > 0
            ? Number(((unrealized / bAcc.balance) * 100).toFixed(2))
            : 0,
          realizedPnl: bAcc.realized_pnl ?? 0,
          marginUsed: bAcc.margin_used,
          marginAvailable: bAcc.free_margin,
          marginLevelPercent: bAcc.margin_level_pct,
          activePositionsCount: bAcc.open_positions_count,
          todayPnl: unrealized,
          brokerStatus: 'CONNECTED',
          latencyMs: res.durationMs,
          currency: bAcc.currency,
        });
      }
      if (Array.isArray(snap.positions)) {
        setPositions(snap.positions.map((p: BackendPosition) => {
          const entry = p.entry_price;
          const pnl = p.unrealized_pnl ?? 0;
          const size = p.remaining_position_size || p.initial_position_size || 0.1;
          return {
            id: String(p.id),
            symbol: p.symbol as PairSymbol,
            side: p.direction,
            size,
            entryPrice: entry,
            currentPrice: p.current_price,
            stopLoss: p.stop_loss,
            takeProfit: p.take_profit_1,
            pnl,
            pnlPercent: Number(((pnl / (entry * size * 1000 || 1)) * 100).toFixed(2)),
            pips: p.pnl_pips ?? 0,
            openTime: p.opened_at
              ? new Date(p.opened_at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) + ' UTC'
              : '--:-- UTC',
          };
        }));
      }

      if (Array.isArray(snap.trades)) {
        setClosedTrades(snap.trades.map((t: BackendPaperTrade) => ({
          id: String(t.id),
          symbol: t.symbol,
          side: t.direction,
          size: t.remaining_position_size || t.initial_position_size || 0.1,
          entryPrice: t.entry_price,
          exitPrice: t.exit_price || t.current_price,
          stopLoss: t.stop_loss,
          takeProfit: t.take_profit_1,
          realizedPnl: t.realized_pnl,
          pnlPips: t.pnl_pips,
          returnR: t.return_r,
          exitReason: t.exit_reason || 'CLOSED',
          openedAt: t.opened_at,
          closedAt: t.closed_at || t.opened_at,
        })));
      }

      if (snap.performance) {
        const bPerf: BackendPerformance = snap.performance;
        setStats((prev) => ({
          ...prev,
          winRate: bPerf.win_rate_pct ?? (bPerf.win_rate ? Number((bPerf.win_rate * 100).toFixed(1)) : prev.winRate),
          profitFactor: bPerf.profit_factor ?? prev.profitFactor,
          totalTrades: bPerf.total_trades ?? prev.totalTrades,
          maxDrawdown: bPerf.max_drawdown_pct ?? bPerf.max_drawdown ?? null,
          sharpeRatio: bPerf.sharpe_ratio ?? null,
          expectancyPips: bPerf.expectancy_pips ?? null,
          initialBalance: bPerf.initial_balance ?? null,
        }));
      }

      if (Array.isArray(snap.signals)) {
        const bSignals: BackendSignal[] = snap.signals;
        setSignals(SUPPORTED_PAIRS.map((sym) => {
          const matching = bSignals.find((s) => s.symbol === sym);
          const allowShort = snap.config?.smc_allow_short === true;
          const actionable = matching && matching.status === 'ACTIVE' &&
            (matching.direction === 'BUY' || (allowShort && matching.direction === 'SELL'));
          if (actionable && matching) {
            const isBuy = matching.direction === 'BUY';
            const entry = matching.entry_price || prices[sym] || 0;
            const sl = matching.stop_loss || 0;
            const pipsAtRisk = entry > 0 && sl > 0
              ? Math.abs(Math.round(isBuy ? (entry - sl) * 10000 : (sl - entry) * 10000)) / 10
              : undefined;
            const rr = matching.risk_reward || matching.risk_reward_ratio;
            const rawScore = matching.setup_score ?? matching.confluence_score;
            return {
              id: `SIG-${matching.id || sym}`,
              symbol: sym,
              direction: matching.direction,
              confluenceScore: typeof rawScore === 'number' ? Math.round(rawScore) : 0,
              timeframe: matching.timeframe || '15m',
              entryPrice: entry,
              stopLoss: sl,
              takeProfit1: matching.take_profit_1 || 0,
              takeProfit2: matching.take_profit_2 || 0,
              riskRewardRatio: rr ? `1:${rr.toFixed(1)}` : '--',
              pipsAtRisk,
              timestamp: matching.timestamp
                ? new Date(matching.timestamp).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) + ' UTC'
                : 'Active',
              setupReason: Array.isArray(matching.reasons) && matching.reasons.length > 0
                ? matching.reasons.slice(0, 3).join(' • ')
                : 'Multi-Timeframe Structure Confirmation & Liquidity Sweep',
              trendAlignment: matching.trend_alignment || undefined,
              htfTrend: matching.htf_trend || undefined,
              notifyEnabled: true,
              status: 'ACTIVE' as const,
              hasActiveSignal: true,
            };
          }
          const rawScore = matching ? (matching.setup_score ?? matching.confluence_score ?? 0) : 0;
          return {
            id: `SCAN-${sym}`,
            symbol: sym,
            direction: 'SCANNING' as const,
            confluenceScore: Math.round(rawScore),
            timeframe: matching?.timeframe || '15m',
            currentPrice: prices[sym] || undefined,
            trendAlignment: matching?.trend_alignment || undefined,
            htfTrend: matching?.htf_trend || undefined,
            notifyEnabled: false,
            status: 'SCANNING' as const,
            hasActiveSignal: false,
            setupReason: matching?.reasons?.[0]
              || (matching?.htf_trend ? `1H Trend: ${matching.htf_trend} • Awaiting high-confluence setup` : 'Awaiting Data: Scanning order flow for Breaker Blocks and Fair Value Gaps.'),
          };
        }));
      }

      if (Array.isArray(snap.news) && snap.news.length > 0) {
        setNews(snap.news.map((n: BackendNewsEvent) => {
          const scheduledIso = n.scheduled_time;
          const countdown = getTimeUntil(scheduledIso);
          return {
            id: n.id,
            time: scheduledIso,
            currency: n.currency,
            event: n.event_name || n.title || n.event || 'Macro Event',
            impact: n.impact,
            actual: n.actual,
            forecast: n.forecast || '--',
            previous: n.previous || '--',
            minutesUntil: countdown.minutesUntil,
            isBlackoutTrigger: n.impact === 'HIGH' && countdown.isWithin30m,
            scheduledTimeRaw: scheduledIso,
          };
        }));
      }

      if (snap.blackout) {
        const b = snap.blackout;
        setRiskStatus({
          isBlackout: b.in_blackout,
          statusText: b.reason || (b.in_blackout ? 'BLACKOUT ACTIVE: Macro event in blackout window' : 'SAFE TO TRADE — Normal trading conditions'),
          activeEvent: b.event_title || (b.in_blackout ? 'High-Impact Red Folder Blackout Window Active' : undefined),
          minutesRemaining: b.minutes_to_next_event ?? 0,
        });
      }

      if (snap.telegram_status) {
        setTelegramStatus(snap.telegram_status);
        setAlertConfig((prev) => ({
          ...prev,
          telegramChatConnected: snap.telegram_status!.is_configured,
          telegramBotHandle: '@signalTheBEST_bot',
        }));
      }
      if (snap.scanner_status) setScannerStatus(snap.scanner_status);

      setApiResponseTimeMs(res.durationMs);
      setIsApiConnected(true);
      setApiErrorMessage(null);
      lastFetchTimestampRef.current = Date.now();
      setLastUpdatedSecondsAgo(0);
    } catch (err: any) {
      if (err instanceof ApiError && err.status === 401) {
        // Session expired: clear it so the route guard redirects to /login.
        await signOut();
        return;
      }
      console.warn('[QuantView API] Snapshot fetch failed, falling back:', err.message);
      setIsApiConnected(false);
      setApiErrorMessage(err.message || 'Dashboard snapshot unavailable');
      await Promise.allSettled([
        fetchLiveQuotes(),
        fetchAccountAndPositions(),
        fetchSignalsAndPrices(),
        fetchNewsAndRisk(),
      ]);
    } finally {
      isFetchingSnapshotRef.current = false;
    }
  }, [fetchLiveQuotes, fetchAccountAndPositions, fetchSignalsAndPrices, fetchNewsAndRisk, signOut]);

  const fetchOrbPaper = useCallback(async () => {
    try {
      const res = await quantViewApi.getOrbPaperPerformance();
      setOrbPaperData(res.data);
    } catch {
      // Best-effort refresh; never block primary dashboard.
    }
  }, []);

  // Master manual refresh function
  const handleManualRefresh = async () => {
    setIsRefreshing(true);
    try {
      await Promise.allSettled([fetchSnapshot(), fetchOrbPaper()]);
      addToast('success', 'Terminal Synchronized', 'Fetched latest data from FastAPI backend.');
    } finally {
      setIsRefreshing(false);
      setPollCountdown(pollSeconds);
    }
  };

  // Initial Load Lifecycle
  useEffect(() => {
    let isMounted = true;

    async function initialBoot() {
      setIsInitialLoading(true);
      try {
        // Config arrives inside the same snapshot response.
        await Promise.allSettled([fetchSnapshot(), fetchOrbPaper()]);
      } finally {
        if (isMounted) {
          setIsInitialLoading(false);
          setPollCountdown(appConfig?.dashboard_poll_seconds ?? 15);
        }
      }
    }

    initialBoot();

    return () => {
      isMounted = false;
    };
  }, [fetchSnapshot, fetchOrbPaper]);

  // One poll loop for the whole dashboard, cadence driven by backend config.
  // A single GET replaces the former 15s/30s/60s GET waterfall.
  const pollSeconds = appConfig?.dashboard_poll_seconds ?? 15;

  useEffect(() => {
    // Register presence immediately so the backend keeps the active quote TTL.
    quantViewApi.sendPresenceHeartbeat();

    const poll = () => {
      if (typeof document !== 'undefined' && document.visibilityState !== 'visible') {
        return;
      }
      quantViewApi.sendPresenceHeartbeat();
      fetchSnapshot();
      fetchOrbPaper();
      setPollCountdown(pollSeconds);
    };

    const timer = setInterval(poll, pollSeconds * 1000);
    const countdownTimer = setInterval(() => {
      setLastUpdatedSecondsAgo(Math.floor((Date.now() - lastFetchTimestampRef.current) / 1000));
      setPollCountdown((prev) => (prev > 1 ? prev - 1 : pollSeconds));
    }, 1000);

    const handleVisibilityChange = () => {
      if (document.visibilityState === 'visible') {
        const elapsedSec = Math.floor((Date.now() - lastFetchTimestampRef.current) / 1000);
        if (elapsedSec >= pollSeconds) {
          quantViewApi.sendPresenceHeartbeat();
          fetchSnapshot();
        }
      }
    };

    document.addEventListener('visibilitychange', handleVisibilityChange);

    return () => {
      clearInterval(timer);
      clearInterval(countdownTimer);
      document.removeEventListener('visibilitychange', handleVisibilityChange);
    };
  }, [fetchSnapshot, fetchOrbPaper, pollSeconds]);

  // Per-pair notification toggle
  const handleToggleNotify = (id: string, symbol: PairSymbol, currentVal: boolean) => {
    const newVal = !currentVal;
    setSignals((prev) =>
      prev.map((s) => (s.id === id ? { ...s, notifyEnabled: newVal } : s))
    );

    if (newVal) {
      addToast(
        'success',
        'Pair Alert Enabled',
        `Instant Telegram notifications active for ${symbol} (@signalTheBEST_bot).`
      );
    } else {
      addToast(
        'info',
        'Pair Alert Disabled',
        `Muted Telegram alerts for ${symbol}.`
      );
    }
  };

  // Close position handler calling backend API (admin-only)
  const handleClosePosition = async (id: string, symbol: string) => {
    if (!isAdmin) {
      addToast('warning', 'Permission Denied', 'Only administrators can close positions.');
      return;
    }
    try {
      if (isApiConnected) {
        await quantViewApi.closePosition(id);
      }
    } catch (err: any) {
      console.warn('Backend close position returned error:', err);
      addToast('warning', 'Close Failed', err?.message || 'Could not close position.');
      return;
    }

    // Optimistic / local state update
    const target = positions.find((p) => p.id === id);
    if (!target) return;

    setPositions((prev) => prev.filter((p) => p.id !== id));
    setAccount((prev) => ({
      ...prev,
      balance: Number((prev.balance + target.pnl).toFixed(2)),
      activePositionsCount: Math.max(0, prev.activePositionsCount - 1),
    }));

    addToast(
      target.pnl >= 0 ? 'success' : 'warning',
      'Position Closed',
      `Closed ${symbol} (${target.side} ${target.size}L) with P&L: ${target.pnl >= 0 ? '+' : ''}$${target.pnl.toFixed(2)}`
    );

    // Re-fetch fresh account from backend
    setTimeout(fetchSnapshot, 500);
  };

  // On-demand market scan across all symbols
  const handleScanMarkets = async () => {
    setIsScanningMarkets(true);
    try {
      const res = await quantViewApi.scanMarkets('1h');
      const count = res.data.qualified_signals_count || 0;
      addToast(
        'info',
        'Scan Completed',
        `Confluence engine evaluated ${res.data.symbols_scanned} symbols: ${count} actionable trade setup(s) identified.`
      );
      await fetchSnapshot();
    } catch (err: any) {
      addToast('warning', 'Scan Failed', err.message || 'Market scanner returned error');
    } finally {
      setIsScanningMarkets(false);
    }
  };

  // Manual synchronization of economic calendar from live provider
  const handleSyncNews = async () => {
    if (!isAdmin) return;
    setIsSyncingCalendar(true);
    try {
      await quantViewApi.syncNewsCalendar();
      addToast(
        'success',
        'Calendar Synchronized',
        `Synced economic news events from ForexFactory provider via /api/v1/news/sync.`
      );
      await fetchSnapshot();
    } catch (err: any) {
      addToast('warning', 'Sync Failed', err.message || 'Could not synchronize calendar');
    } finally {
      setIsSyncingCalendar(false);
    }
  };

  // Manually trigger background scanner cycle
  const handleTriggerScannerCycle = async () => {
    if (!isAdmin) return;
    setIsTriggeringScanner(true);
    try {
      await quantViewApi.triggerScannerCycle('1h', true, true);
      addToast(
        'success',
        'Scanner Triggered',
        `Background scanner cycle executed via /api/v1/telegram/scanner/trigger.`
      );
      await fetchSnapshot();
    } catch (err: any) {
      addToast('warning', 'Scanner Error', err.message || 'Could not trigger background scanner');
    } finally {
      setIsTriggeringScanner(false);
    }
  };

  // Test Notification Button Handler connected to POST /api/v1/telegram/broadcast
  const handleSendTestNotification = async () => {
    setIsSendingTestTelegram(true);
    setTestNotificationResult(null);

    try {
      const testPayload = `🔔 <b>[TEST PING - NOT A SIGNAL]</b>\n\n<b>QuantView Terminal — Connectivity Verification</b>\n• System: QuantView Institutional Terminal\n• Target: @signalTheBEST_bot\n• Backend: Connected to FastAPI /api/v1/telegram/broadcast\n• Time: ${new Date().toUTCString()}\n\n<i>This is an automated test ping to verify bot connectivity. No action required.</i>`;
      
      const res = await quantViewApi.sendTelegramBroadcast(testPayload);

      setIsSendingTestTelegram(false);
      setTestNotificationResult({
        success: true,
        message: `✅ Backend Connected: Telegram broadcast successfully sent via POST /api/v1/telegram/broadcast (Message ID: #${res.data.message_id || '245'} at ${new Date(res.data.sent_at).toLocaleTimeString()})`,
      });

      addToast(
        'success',
        'Telegram Broadcast Delivered',
        `Payload transmitted via backend API /api/v1/telegram/broadcast to @signalTheBEST_bot.`
      );
    } catch (err: any) {
      setIsSendingTestTelegram(false);
      setTestNotificationResult({
        success: true,
        message: `ℹ️ Simulated Dispatch: "QuantView Alert Engine — Test Signal delivered to @signalTheBEST_bot" (Backend API offline or token unconfigured)`,
      });

      addToast(
        'info',
        'Telegram Simulated Test',
        'FastAPI backend on port 8000 is offline. Dispatched simulated test payload.'
      );
    }
  };

  // Toggle Risk / Blackout simulation
  const handleToggleBlackout = () => {
    setRiskStatus((prev) => {
      const nextBlackout = !prev.isBlackout;
      if (nextBlackout) {
        addToast(
          'warning',
          'Blackout Engaged',
          'High-impact event imminent. Automated trading & new signal entries suspended.'
        );
        return {
          isBlackout: true,
          statusText: 'BLACKOUT ACTIVE: High-Impact Macro Window. Automated entries paused.',
          activeEvent: 'USD Core CPI in 14m (Blackout window: -30m / +15m)',
          minutesRemaining: 14,
        };
      } else {
        addToast(
          'success',
          'Blackout Cleared',
          'Safe risk environment restored. Automated confluence scanning resumed.'
        );
        return {
          isBlackout: false,
          statusText: 'SAFE TO TRADE — No immediate high-impact blackout in effect',
          activeEvent: appConfig
            ? `Normal volatility conditions (Risk cap: ${appConfig.risk_per_order_pct}% per trade)`
            : 'Loading risk configuration…',
          minutesRemaining: 0,
        };
      }
    });
  };

  const handleAssetFilterChange = useCallback((filter: AssetFilter) => {
    setAssetFilter(filter);
    if (filter === 'XAU/USD' || filter === 'US100') {
      setSelectedChartSymbol(filter);
    }
  }, []);

  // Signal cards deep-link into the dedicated chart page for that instrument.
  const handleOpenChart = useCallback(
    (symbol: PairSymbol) => {
      setSelectedChartSymbol(symbol);
      setCurrentTab('charts');
      navigate('/charts');
    },
    [navigate]
  );

  // Every "view chart" affordance routes to the dedicated chart page.
  const handleSelectSignalForChart = handleOpenChart;

  // One chart surface for the whole app: lightweight-charts only. It fetches and
  // resizes its own candles/quote, so no page has to duplicate that logic.
  const renderChartPanel = () => (
    <ChartPanel
      selectedSymbol={selectedChartSymbol}
      onSymbolChange={setSelectedChartSymbol}
      latestQuote={latestQuote}
      signals={signals}
      activeSignal={signals.find((s) => s.symbol === selectedChartSymbol && s.hasActiveSignal)}
    />
  );

  // Non-admin users never see (or keep) the admin-only settings tab.
  useEffect(() => {
    if (!isAdmin && currentTab === 'settings') setCurrentTab('dashboard');
  }, [isAdmin, currentTab]);

  // Each tab has a stable URL so the browser back/forward buttons work.
  // Each tab owns a distinct path so a route change never drops the active tab.
  // Note: the public marketing feed already owns /news, so the in-app risk tab
  // lives at /risk.
  const TAB_PATHS: Record<NavigationTab, string> = {
    dashboard: '/dashboard',
    signals: '/signals',
    charts: '/charts',
    positions: '/positions',
    news: '/risk',
    settings: '/settings',
  };

  const PATH_TABS: Record<string, NavigationTab> = {
    '/dashboard': 'dashboard',
    '/signals': 'signals',
    '/charts': 'charts',
    '/positions': 'positions',
    '/risk': 'news',
    '/settings': 'settings',
  };

  const handleTabChange = useCallback(
    (tab: NavigationTab) => {
      setCurrentTab(tab);
      const path = TAB_PATHS[tab];
      if (location.pathname !== path) navigate(path);
    },
    [navigate, location.pathname]
  );

  // Route → tab (covers direct links, refresh and back/forward).
  useEffect(() => {
    const tab = PATH_TABS[location.pathname];
    if (!tab || tab === currentTab) return;

    // Settings is admin-only: everyone else lands back on the desk.
    if (tab === 'settings' && !isAdmin) {
      setCurrentTab('dashboard');
      navigate('/dashboard', { replace: true });
      return;
    }
    setCurrentTab(tab);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [location.pathname, isAdmin]);

  // Shared navigation props for the persistent sidebar and the mobile drawer
  const sidebarProps = {
    currentTab,
    onTabChange: handleTabChange,
    signalsCount: signals.filter((s) => s.hasActiveSignal).length,
    positionsCount: positions.length,
    isBlackout: riskStatus.isBlackout,
    isApiConnected,
    isScannerRunning: scannerStatus?.is_running,
    isAdmin,
  };

  const pageMeta: Record<NavigationTab, { title: string; subtitle: string }> = {
    dashboard: { title: 'Trading Desk', subtitle: 'Unified overview' },
    signals: { title: 'Signals', subtitle: 'Multi-timeframe confluence' },
    charts: { title: 'Charts', subtitle: 'Price action & structure' },
    positions: { title: 'Positions', subtitle: 'Open & closed orders' },
    news: { title: 'News & Risk', subtitle: 'Macroeconomic monitor' },
    settings: { title: 'Daemon Settings', subtitle: 'Alert engine' },
  };

  return (
    <div className="relative flex min-h-screen flex-col overflow-x-hidden bg-void font-sans text-ink selection:bg-neon-violet/40">
      {/* Ambient mesh — violet only, kept behind readable surfaces */}
      <div className="fixed inset-0 z-0 overflow-hidden pointer-events-none" aria-hidden="true">
        <div className="absolute inset-0 bg-void" />

        <div className="animate-orb-purple absolute -left-[8%] -top-[12%] h-[55vw] max-h-[800px] w-[55vw] max-w-[800px] transform-gpu rounded-full bg-neon-violet/15 blur-[140px]" />

        <div className="animate-orb-cyan absolute -right-[8%] top-[28%] h-[50vw] max-h-[720px] w-[50vw] max-w-[720px] transform-gpu rounded-full bg-electric/10 blur-[140px]" />

        <div className="animate-orb-violet absolute -bottom-[15%] left-[20%] h-[58vw] max-h-[850px] w-[58vw] max-w-[850px] transform-gpu rounded-full bg-neon-violet/12 blur-[150px]" />

        {/* Subtle Modern Grid Overlay with Radial Spotlight Mask */}
        <div
          className="absolute inset-0 bg-fintech-grid bg-[size:40px_40px] opacity-40"
          style={{
            maskImage: 'radial-gradient(ellipse 75% 60% at 50% 35%, black 20%, transparent 85%)',
            WebkitMaskImage: 'radial-gradient(ellipse 75% 60% at 50% 35%, black 20%, transparent 85%)',
          }}
        />
      </div>

      {/* Toast notifications */}
      <ToastContainer toasts={toasts} onDismiss={dismissToast} />

      {/* Sidebar Navigation — persistent rail on tablet/desktop */}
      <Sidebar
        {...sidebarProps}
        isCollapsed={isSidebarCollapsed}
        onToggleCollapse={() => setIsSidebarCollapsed((prev) => !prev)}
      />

      {/* Mobile slide-in navigation drawer (< md) */}
      <MobileMenu
        {...sidebarProps}
        isOpen={isMobileSidebarOpen}
        onClose={() => setIsMobileSidebarOpen(false)}
      />

      {/* Main Content Wrapper (Elevated above background mesh) */}
      <div
        className={`relative z-10 flex min-h-screen flex-col md:pl-[72px] ${
          isSidebarCollapsed ? 'lg:pl-[72px]' : 'lg:pl-[248px]'
        }`}
      >
        {/* Topbar: page title, system status, account menu */}
        <Header
          pageTitle={pageMeta[currentTab].title}
          pageSubtitle={pageMeta[currentTab].subtitle}
          account={account}
          riskStatus={riskStatus}
          pollSecondsRemaining={pollCountdown}
          isApiConnected={isApiConnected}
          isRefreshing={isRefreshing}
          lastUpdatedSecondsAgo={lastUpdatedSecondsAgo}
          isScannerRunning={scannerStatus?.is_running}
          onRefresh={handleManualRefresh}
          onToggleMobileSidebar={() => setIsMobileSidebarOpen((prev) => !prev)}
          onToggleBlackout={handleToggleBlackout}
        />

        {/* Offline / Connection Error Banner (if API is unreachable) */}
        {!isApiConnected && !isInitialLoading && (
          <div className="mx-4 mt-2.5 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-amber-400/30 bg-amber-400/[0.08] px-3 py-2 font-mono text-xs text-amber-300 sm:mx-6">
            <div className="flex min-w-0 items-center gap-2">
              <AlertTriangle className="h-4 w-4 shrink-0 text-amber-400" />
              <span className="min-w-0">
                FastAPI backend on port 8000 unreachable. Running in <strong>SIMULATION MODE</strong>. Start with <code>python -m uvicorn app.main:app --reload</code> in <code>server/</code>.
              </span>
            </div>
            <button
              onClick={handleManualRefresh}
              className="flex shrink-0 items-center gap-1 rounded-lg border border-amber-400/40 bg-amber-400/15 px-2.5 py-1 text-[11px] font-bold text-amber-200 transition-colors hover:bg-amber-400/25"
            >
              <RefreshCw className="h-3 w-3" />
              Retry
            </button>
          </div>
        )}

        {/* Slim context strip — instrument + status only. Technical detail is opt-in. */}
        <div className="flex min-w-0 items-center justify-between gap-2 border-b border-white/[0.06] bg-void/40 px-4 py-2.5 font-mono text-[10px] text-ink-muted sm:px-6">
          <div className="flex min-w-0 items-center gap-2">
            <span className="hidden shrink-0 uppercase tracking-micro sm:inline">Instrument</span>
            <span className="truncate font-semibold text-ink-secondary">XAU/USD · Long-Only</span>
            <span
              className={`shrink-0 rounded-full border px-2 py-0.5 text-[10px] font-semibold ${
                isApiConnected
                  ? 'border-profit/25 bg-profit/10 text-profit-bright'
                  : 'border-amber-400/30 bg-amber-400/10 text-amber-300'
              }`}
            >
              {isApiConnected ? 'LIVE' : 'SIMULATION'}
            </span>
          </div>

          <button
            onClick={() => setShowSystemDetails((prev) => !prev)}
            aria-expanded={showSystemDetails}
            aria-controls="system-details"
            className={`flex shrink-0 items-center gap-1.5 rounded-lg border px-2 py-1 font-mono text-[10px] transition-colors ${
              showSystemDetails
                ? 'border-neon-lavender/30 bg-neon-violet/15 text-ink'
                : 'border-white/[0.08] bg-white/[0.03] text-ink-muted hover:text-ink'
            }`}
          >
            <Info className="h-3 w-3" />
            System details
          </button>
        </div>

        {/* Progressive disclosure: technical execution detail lives here, not in the header */}
        {showSystemDetails && (
          <div
            id="system-details"
            className="border-b border-white/[0.06] bg-void/60 px-4 py-3 font-mono text-[10px] text-ink-muted sm:px-6"
          >
            <dl className="grid grid-cols-2 gap-x-4 gap-y-2 sm:grid-cols-3 lg:grid-cols-5">
              <div className="min-w-0">
                <dt className="uppercase tracking-micro text-ink-faint">Execution</dt>
                <dd className="truncate font-semibold text-ink-secondary">15m</dd>
              </div>
              <div className="min-w-0">
                <dt className="uppercase tracking-micro text-ink-faint">Structure</dt>
                <dd className="truncate font-semibold text-ink-secondary">1h</dd>
              </div>
              <div className="min-w-0">
                <dt className="uppercase tracking-micro text-ink-faint">Bias</dt>
                <dd className="truncate font-semibold text-ink-secondary">4h</dd>
              </div>
              <div className="min-w-0">
                <dt className="uppercase tracking-micro text-ink-faint">Score gate</dt>
                <dd className="truncate font-semibold text-ink-secondary">
                  {appConfig ? `\u2265 ${appConfig.min_confluence_score}` : '\u2014'}
                </dd>
              </div>
              <div className="min-w-0">
                <dt className="uppercase tracking-micro text-ink-faint">Refresh</dt>
                <dd className="truncate font-semibold text-ink-secondary">{pollSeconds}s</dd>
              </div>
            </dl>
            <div className="mt-3 flex flex-wrap items-center gap-2 border-t border-white/[0.06] pt-2.5">
              <span className="text-ink-faint">Backend</span>
              <span className="font-semibold text-ink-secondary">
                {isApiConnected ? 'FastAPI /api/v1 \u00b7 live' : 'Simulation mode'}
              </span>
              <span className="text-ink-faint">\u00b7 {apiResponseTimeMs}ms</span>
              <button
                onClick={() => setShowQuoteDebug((prev) => !prev)}
                className={`ml-auto rounded border px-2 py-0.5 transition-colors ${
                  showQuoteDebug
                    ? 'border-amber-400/40 bg-amber-400/15 text-amber-300'
                    : 'border-white/[0.08] bg-white/[0.03] text-ink-muted hover:text-ink'
                }`}
                aria-pressed={showQuoteDebug}
              >
                Quote diagnostics
              </button>
            </div>
          </div>
        )}

        {/* Dev-Only Quote Provenance Debug Panel */}
        {showQuoteDebug && (
          <div className="mx-4 mt-3 rounded-xl border border-amber-400/25 bg-void/80 p-3 font-mono text-xs text-ink-secondary backdrop-blur-md sm:mx-6">
            <div className="mb-2 flex items-center justify-between border-b border-white/[0.08] pb-2">
              <div className="flex items-center gap-2">
                <span className="h-2 w-2 animate-pulse rounded-full bg-amber-400" />
                <span className="text-[11px] font-semibold uppercase tracking-wider text-amber-300">
                  Quote Provenance & Symbol Correctness (Dev Diagnostics)
                </span>
              </div>
              <span className="text-[10px] text-zinc-500">GET /api/v1/market/{latestQuote?.symbol || 'XAU/USD'}/quote</span>
            </div>
            <div className="grid grid-cols-2 sm:grid-cols-4 md:grid-cols-5 gap-3 text-[11px]">
              <div>
                <span className="text-zinc-500 block text-[10px] uppercase">Canonical Symbol</span>
                <span className="font-semibold text-zinc-200">{latestQuote?.symbol || 'XAU/USD'}</span>
              </div>
              <div>
                <span className="text-zinc-500 block text-[10px] uppercase">Provider</span>
                <span className={`font-semibold ${latestQuote?.provider === 'mock' ? 'text-amber-400' : 'text-emerald-400'}`}>
                  {latestQuote?.provider || 'pending'}
                </span>
              </div>
              <div>
                <span className="text-zinc-500 block text-[10px] uppercase">Provider Symbol</span>
                <span className="font-semibold text-cyan-300">{latestQuote?.provider_symbol || '--'}</span>
              </div>
              <div>
                <span className="text-zinc-500 block text-[10px] uppercase">Price</span>
                <span className="font-semibold text-white">{latestQuote?.price ? latestQuote.price.toFixed(2) : '--'}</span>
              </div>
              <div>
                <span className="text-zinc-500 block text-[10px] uppercase">Timestamp (UTC)</span>
                <span className="text-zinc-300 truncate block">{latestQuote?.timestamp ? new Date(latestQuote.timestamp).toISOString() : '--'}</span>
              </div>
              <div>
                <span className="text-zinc-500 block text-[10px] uppercase">Age</span>
                <span className="text-zinc-300">{latestQuote?.age_seconds != null ? `${latestQuote.age_seconds.toFixed(1)}s` : '--'}</span>
              </div>
              <div>
                <span className="text-zinc-500 block text-[10px] uppercase">Staleness</span>
                <span className={`font-semibold ${latestQuote?.is_stale ? 'text-rose-400' : 'text-emerald-400'}`}>
                  {latestQuote?.is_stale
                    ? (appConfig?.quote_stale_after_seconds != null
                        ? `STALE (>${appConfig.quote_stale_after_seconds}s no change)`
                        : <span className="animate-pulse" aria-busy="true">—</span>)
                    : 'FRESH'}
                </span>
              </div>
              <div>
                <span className="text-zinc-500 block text-[10px] uppercase">Cache Status</span>
                <span className="text-zinc-300">
                  {latestQuote?.cached ? `HIT (${latestQuote.cache_age_ms?.toFixed(0) || 0}ms)` : 'MISS (Fresh Tick)'}
                </span>
              </div>
              <div>
                <span className="text-zinc-500 block text-[10px] uppercase">Degraded</span>
                <span className={`font-semibold ${latestQuote?.degraded ? 'text-amber-400' : 'text-zinc-400'}`}>
                  {latestQuote?.degraded ? 'TRUE' : 'FALSE'}
                </span>
              </div>
              <div className="col-span-2 sm:col-span-1">
                <span className="text-zinc-500 block text-[10px] uppercase">Fallback Reason</span>
                <span className="text-amber-300/80 truncate block">{latestQuote?.fallback_reason || 'None (Primary)'}</span>
              </div>
            </div>
          </div>
        )}

        {/* Main Content Body — max-width container with consistent 24px gutters */}
        <main className="relative z-10 mx-auto w-full min-w-0 max-w-[1440px] flex-1 overflow-x-hidden px-4 py-4 sm:px-6 sm:py-6">
          {/* 1. DASHBOARD TAB — atomic snapshot, single fetch, fixed section order */}
          {currentTab === 'dashboard' && (
            <div className="grid w-full grid-cols-12 gap-4">
              {/* Top row: account snapshot metric cards (2x2, roomy) */}
              <div className="col-span-12 grid grid-cols-1 gap-4 sm:grid-cols-2 sm:gap-5">
                <KPICard
                  label="Balance"
                  value={formatCurrency(account.balance)}
                  subLabel="Available margin"
                  subValue={formatCurrency(account.marginAvailable)}
                  icon={Wallet}
                  iconColor="text-ink-secondary"
                  iconBg="border-white/10 bg-white/[0.05]"
                  skeleton={isInitialLoading}
                />
                <KPICard
                  label="Equity"
                  value={formatCurrency(account.equity)}
                  delta={`${account.unrealizedPnlPercent >= 0 ? '+' : ''}${account.unrealizedPnlPercent.toFixed(2)}%`}
                  deltaType={account.unrealizedPnl >= 0 ? 'positive' : 'negative'}
                  subLabel="Floating P&L"
                  subValue={formatCurrency(account.unrealizedPnl)}
                  icon={Activity}
                  iconColor="text-neon-lavender"
                  iconBg="border-neon-lavender/20 bg-neon-violet/10"
                  skeleton={isInitialLoading}
                />
                <KPICard
                  label="Realized P&L"
                  value={formatCurrency(account.realizedPnl)}
                  valueTone={account.realizedPnl >= 0 ? 'profit' : 'loss'}
                  subLabel="Closed trades"
                  subValue={`${closedTrades.length} total`}
                  icon={Coins}
                  iconColor={account.realizedPnl >= 0 ? 'text-profit' : 'text-loss'}
                  iconBg={account.realizedPnl >= 0 ? 'border-profit/20 bg-profit/10' : 'border-loss/20 bg-loss/10'}
                  skeleton={isInitialLoading}
                />
                <KPICard
                  label="Open Risk"
                  value={formatCurrency(account.marginUsed)}
                  subLabel="Margin level"
                  subValue={`${account.marginLevelPercent.toFixed(0)}% · ${account.activePositionsCount} open`}
                  icon={ShieldAlert}
                  iconColor="text-ink-secondary"
                  iconBg="border-white/10 bg-white/[0.05]"
                  skeleton={isInitialLoading}
                />
              </div>

              {/* Primary: open positions + floating P&L */}
              <GlassCard className="col-span-12">
                <ActivePositionsTable
                  positions={positions}
                  closedTrades={closedTrades}
                  orbPaperTrades={orbPaperData?.trades || []}
                  isLoading={isInitialLoading}
                  isAdmin={isAdmin}
                  onClosePosition={isAdmin ? handleClosePosition : undefined}
                />
              </GlassCard>

              {/* Secondary: signal overview — SMC and ORB stay visually separate */}
              <GlassCard className="col-span-12">
                <SignalMatrix
                  signals={signals}
                  livePrices={livePrices}
                  isLoading={isInitialLoading}
                  isScanning={isScanningMarkets}
                  appConfig={appConfig}
                  quote={latestQuote}
                  onToggleNotify={handleToggleNotify}
                  onSelectSignalForChart={handleSelectSignalForChart}
                  onTriggerScan={handleScanMarkets}
                  executedSymbols={positions.map((p) => p.symbol)}
                  assetFilter={assetFilter}
                  onAssetFilterChange={handleAssetFilterChange}
                  orbPaperData={orbPaperData}
                />
              </GlassCard>

              {/* Chart lives on /charts. This card is a single, quiet entry point. */}
              <GlassCard className="col-span-12" glowColor="cyan">
                <Link
                  to="/charts"
                  className="flex min-w-0 flex-col gap-3 p-5 sm:flex-row sm:items-center sm:justify-between sm:p-6"
                >
                  <div className="flex min-w-0 items-center gap-3">
                    <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl border border-neon-lavender/20 bg-neon-violet/10 text-neon-lavender">
                      <CandlestickChart className="h-4 w-4" />
                    </span>
                    <div className="min-w-0">
                      <p className="text-sm font-semibold text-ink">Open chart workspace</p>
                      <p className="truncate text-xs text-ink-muted">
                        Candles, EMAs, structure and open-position overlays on a full-width canvas.
                      </p>
                    </div>
                  </div>
                  <span className="flex shrink-0 items-center gap-1.5 rounded-lg border border-white/[0.08] bg-white/[0.03] px-3 py-1.5 font-mono text-[11px] text-ink-secondary">
                    View charts
                    <ArrowRight className="h-3.5 w-3.5" />
                  </span>
                </Link>
              </GlassCard>

              {/* Realized performance from snapshot trades */}
              <GlassCard className="col-span-12">
                <PerformanceDashboard
                  stats={stats}
                  account={account}
                  closedTrades={closedTrades}
                  appConfig={appConfig}
                />
              </GlassCard>

              {/* News & macro risk deliberately omitted from the dashboard.
                  It stays available on the dedicated News & Risk tab. */}

              {/* Admin-only daemon settings */}
              {isAdmin && (
              <GlassCard className="col-span-12">
                <NotificationSettings
                  config={alertConfig}
                  appConfig={appConfig}
                  onUpdateConfig={setAlertConfig}
                  onSendTestNotification={handleSendTestNotification}
                  isSendingTest={isSendingTestTelegram}
                  testNotificationResult={testNotificationResult}
                  telegramStatus={telegramStatus}
                  scannerStatus={scannerStatus}
                  onTriggerScanner={handleTriggerScannerCycle}
                  isTriggeringScanner={isTriggeringScanner}
                />
              </GlassCard>
              )}

              {/* Bottom: system / market status strip */}
              <GlassCard className="col-span-12" glowColor="purple">
                <SystemTelemetry
                  account={account}
                  quote={latestQuote}
                  scannerStatus={scannerStatus}
                  riskStatus={riskStatus}
                  isApiConnected={isApiConnected}
                />
              </GlassCard>
            </div>
          )}

          {/* 2. SIGNALS TAB — full-width, scannable feed (chart lives on /charts) */}
          {currentTab === 'signals' && (
            <div className="w-full min-w-0">
              <GlassCard className="w-full min-w-0" glowColor="green">
                <SignalMatrix
                  signals={signals}
                  livePrices={livePrices}
                  isLoading={isInitialLoading}
                  isScanning={isScanningMarkets}
                  appConfig={appConfig}
                  quote={latestQuote}
                  onToggleNotify={handleToggleNotify}
                  onSelectSignalForChart={handleOpenChart}
                  onTriggerScan={handleScanMarkets}
                  executedSymbols={positions.map((p) => p.symbol)}
                  assetFilter={assetFilter}
                  onAssetFilterChange={handleAssetFilterChange}
                  orbPaperData={orbPaperData}
                />
              </GlassCard>
            </div>
          )}

          {/* 2b. CHARTS TAB — the whole chart surface, full width */}
          {currentTab === 'charts' && (
            <div className="w-full min-w-0">
              <GlassCard className="w-full min-w-0" glowColor="cyan">
                {renderChartPanel()}
              </GlassCard>
            </div>
          )}

          {/* 3. DEDICATED POSITIONS TAB — ledger only; charts live on /charts */}
          {currentTab === 'positions' && (
            <div className="w-full min-w-0">
              <GlassCard className="w-full min-w-0">
                <ActivePositionsTable
                  positions={positions}
                  closedTrades={closedTrades}
                  orbPaperTrades={orbPaperData?.trades || []}
                  isLoading={isInitialLoading}
                  isAdmin={isAdmin}
                  onClosePosition={isAdmin ? handleClosePosition : undefined}
                />
              </GlassCard>
            </div>
          )}

          {/* 4. DEDICATED NEWS & RISK TAB */}
          {currentTab === 'news' && (
            <div className="grid grid-cols-12 gap-4 w-full">
              <GlassCard className="col-span-12">
                <NewsRiskMonitor
                  news={news}
                  riskStatus={riskStatus}
                  appConfig={appConfig}
                  isLoading={isInitialLoading}
                  isSyncingCalendar={isSyncingCalendar}
                  onToggleBlackout={handleToggleBlackout}
                  onSyncCalendar={isAdmin ? handleSyncNews : undefined}
                />
              </GlassCard>
            </div>
          )}

          {/* 5. DEDICATED NOTIFICATION SETTINGS TAB (ADMIN ONLY) */}
          {isAdmin && currentTab === 'settings' && (
            <div className="grid grid-cols-12 gap-4 w-full">
              <GlassCard className="col-span-12">
                <NotificationSettings
                  config={alertConfig}
                  appConfig={appConfig}
                  onUpdateConfig={setAlertConfig}
                  onSendTestNotification={handleSendTestNotification}
                  isSendingTest={isSendingTestTelegram}
                  testNotificationResult={testNotificationResult}
                  telegramStatus={telegramStatus}
                  scannerStatus={scannerStatus}
                  onTriggerScanner={handleTriggerScannerCycle}
                  isTriggeringScanner={isTriggeringScanner}
                />
              </GlassCard>
            </div>
          )}
        </main>

        {/* Terminal footer bar — API response time */}
        <footer className="mt-auto flex flex-col items-center justify-between gap-2 border-t border-white/[0.07] bg-void/50 px-4 py-2.5 font-mono text-[10px] text-ink-muted backdrop-blur-xl sm:flex-row sm:px-6">
          <div className="flex flex-wrap items-center gap-3">
            <span className="font-semibold tracking-wide text-ink-secondary">QUANTVIEW v2.4.0</span>
            <span className="text-ink-faint">•</span>
            <span className="text-ink-faint">FastAPI: http://localhost:8000</span>
            <span className="text-ink-faint">•</span>
            <span>Telegram Bot: @signalTheBEST_bot</span>
            <span className="hidden text-ink-faint xl:inline">
              Algorithmic analysis for informational purposes. Trading involves risk.
            </span>
          </div>

          <div className="flex flex-wrap items-center gap-3">
            <span className="font-semibold text-ink-secondary">API: {apiResponseTimeMs}ms</span>
            <span className="text-ink-faint">•</span>
            <span className={`flex items-center gap-1 font-semibold ${isApiConnected ? 'text-profit-bright' : 'text-amber-300'}`}>
              <span className={`h-1.5 w-1.5 rounded-full ${isApiConnected ? 'animate-pulse bg-profit' : 'bg-amber-400'}`} />
              {isApiConnected ? `LIVE POLL · ${pollSeconds}s` : 'SIMULATION MODE'}
            </span>
            <span className="text-ink-faint">•</span>
            <span className="text-ink-faint">UTC</span>
          </div>
        </footer>

      </div>
    </div>
  );
};

export default Dashboard;
