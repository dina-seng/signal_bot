export type TradeDirection = 'BUY' | 'SELL';

export type PairSymbol = 'XAU/USD' | 'US100';

export type AssetFilter = 'ALL' | PairSymbol;

export interface OrbPaperTrade {
  id: string;
  symbol: 'US100' | string;
  strategy: string;
  mode: 'PAPER';
  timeframe: string;
  date: string;
  side: TradeDirection;
  status: string;
  size: number;
  entry: number;
  exit: number;
  current_price: number;
  stop_loss: number;
  realized_pnl: number;
  unrealized_pnl: number;
  R: number;
  exit_reason: string;
  entry_time?: string | null;
  exit_time?: string | null;
}

export interface OrbPaperSummary {
  total_trades: number;
  open_trades: number;
  win_rate: number;
  total_R: number;
  profit_factor: number;
  total_realized_pnl: number;
}

export interface OrbPaperPerformanceResponse {
  symbol: string;
  strategy: string;
  mode: 'PAPER';
  timeframe: string;
  stop_rule: string;
  exit_rule: string;
  summary: OrbPaperSummary;
  trades: OrbPaperTrade[];
}

export interface PerformanceStats {
  winRate: number; // e.g. 68.4
  winRateDelta: number; // e.g. +2.1%
  profitFactor: number; // e.g. 2.45
  profitFactorDelta: number;
  totalTrades: number; // e.g. 342
  totalTradesDelta: number;
  maxDrawdown: number | null; // e.g. 4.8%
  maxDrawdownDelta: number;
  sharpeRatio: number | null;
  expectancyPips: number | null;
  initialBalance?: number | null;
}

export interface EquityDataPoint {
  timestamp: string;
  equity: number;
  balance: number;
  drawdown: number;
}

export interface TradeSignal {
  id: string;
  symbol: PairSymbol;
  direction: 'BUY' | 'SELL' | 'SCANNING' | 'NO_SETUP';
  confluenceScore: number; // 0 - 100
  timeframe: string;
  entryPrice?: number;
  currentPrice?: number;
  stopLoss?: number;
  takeProfit1?: number;
  takeProfit2?: number;
  riskRewardRatio?: string;
  pipsAtRisk?: number;
  timestamp?: string;
  setupReason?: string;
  trendAlignment?: 'TREND FOLLOWING' | 'COUNTER-TREND SCALP' | string;
  htfTrend?: string;
  notifyEnabled: boolean;
  status: 'ACTIVE' | 'PENDING' | 'TRIGGERED' | 'SCANNING' | 'NO_SETUP';
  hasActiveSignal: boolean;
  aiConfidence?: number; // 0 - 100%
  aiReasoning?: string;
}

export interface Position {
  id: string;
  symbol: PairSymbol;
  side: TradeDirection;
  size: number; // in lots
  entryPrice: number;
  currentPrice: number;
  stopLoss: number;
  takeProfit: number;
  pnl: number; // in USD
  pnlPercent: number;
  pips: number;
  openTime: string;
}

export interface NewsEvent {
  id: string | number;
  time: string;
  currency: string;
  event: string;
  impact: 'HIGH' | 'MEDIUM' | 'LOW';
  actual?: string | null;
  forecast: string;
  previous: string;
  minutesUntil: number;
  isBlackoutTrigger: boolean;
  scheduledTimeRaw?: string;
}

export interface RiskStatus {
  isBlackout: boolean;
  statusText: string;
  activeEvent?: string;
  minutesRemaining?: number;
}

export interface AlertConfiguration {
  newSignalAlerts: boolean;
  positionOpenedClosed: boolean;
  takeProfitHit: boolean;
  stopLossHit: boolean;
  dailySummaryEmail: string;
  telegramBotHandle: string;
  telegramChatConnected: boolean;
}

export interface AccountSummary {
  balance: number;
  equity: number;
  unrealizedPnl: number;
  unrealizedPnlPercent: number;
  /** Realized P&L from the atomic paper snapshot (paper_summary.account.realized_pnl). */
  realizedPnl: number;
  marginUsed: number;
  marginAvailable: number;
  marginLevelPercent: number;
  activePositionsCount: number;
  todayPnl: number;
  brokerStatus: 'CONNECTED' | 'RECONNECTING' | 'OFFLINE';
  latencyMs: number;
  currency?: string;
}

export interface ClosedTrade {
  id: string;
  symbol: PairSymbol | string;
  side: TradeDirection;
  size: number;
  entryPrice: number;
  exitPrice: number;
  stopLoss: number;
  takeProfit: number;
  realizedPnl: number;
  pnlPips: number;
  returnR?: number;
  exitReason: string;
  openedAt: string;
  closedAt: string;
}

export type NavigationTab = 'dashboard' | 'signals' | 'charts' | 'positions' | 'news' | 'settings';
