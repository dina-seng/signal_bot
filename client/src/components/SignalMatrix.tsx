import React, { useState, useEffect, useRef, useMemo } from 'react';
import {
  RefreshCw,
  Activity,
  Layers,
  Sparkles,
  SlidersHorizontal,
  TrendingUp,
  TrendingDown,
} from 'lucide-react';
import { TradeSignal, PairSymbol, AssetFilter, OrbPaperPerformanceResponse } from '../types';
import { ConfluenceCard } from './ConfluenceCard';
import { Card } from './Card';
import { AppConfig, BackendQuote } from '../services/api';
import { formatPrice, formatPnL } from '../utils/formatters';

interface SignalMatrixProps {
  signals: TradeSignal[];
  livePrices?: Record<string, number>;
  isLoading?: boolean;
  isScanning?: boolean;
  onToggleNotify: (id: string, symbol: PairSymbol, currentNotify: boolean) => void;
  onSelectSignalForChart?: (symbol: PairSymbol) => void;
  onTriggerScan?: () => void;
  executedSymbols?: string[];
  appConfig?: AppConfig | null;
  quote?: BackendQuote | null;
  assetFilter?: AssetFilter;
  onAssetFilterChange?: (filter: AssetFilter) => void;
  orbPaperData?: OrbPaperPerformanceResponse | null;
}

type TickDirection = 'up' | 'down' | null;

export const SignalMatrix: React.FC<SignalMatrixProps> = ({
  signals,
  livePrices: externalLivePrices,
  isLoading = false,
  isScanning = false,
  onToggleNotify,
  onSelectSignalForChart,
  onTriggerScan,
  executedSymbols = [],
  appConfig,
  quote,
  assetFilter = 'ALL',
  onAssetFilterChange,
  orbPaperData,
}) => {
  // Honest provenance: provider labels are minute-rounded, so "updated" means the
  // last time we actually fetched, not the provider minute label.
  const quoteAgeSeconds = quote
    ? Math.max(0, Math.round((Date.now() - new Date(quote.fetched_at || quote.timestamp).getTime()) / 1000))
    : null;
  const providerLabel = quote?.provider === 'twelvedata'
    ? 'Twelve Data'
    : quote?.provider === 'mock'
      ? 'Mock'
      : (quote?.provider || 'provider');
  const staleAfterLabel = appConfig?.quote_stale_after_seconds != null
    ? `${appConfig.quote_stale_after_seconds}s`
    : null;
  // Tick directions for green/red flash effect on real price changes
  const [tickDirections, setTickDirections] = useState<Record<string, TickDirection>>({});
  const prevPricesRef = useRef<Record<string, number>>({});
  const resetTimeoutsRef = useRef<Record<string, ReturnType<typeof setTimeout>>>({});

  // Derive consolidated live prices from externalLivePrices or signal definitions without mock defaults
  const resolvedPrices = useMemo(() => {
    const prices: Record<string, number> = {};
    if (externalLivePrices) {
      Object.entries(externalLivePrices).forEach(([sym, p]) => {
        if (typeof p === 'number' && p > 0) {
          prices[sym] = p;
        }
      });
    }
    signals.forEach((s) => {
      if (s.currentPrice && s.currentPrice > 0 && !prices[s.symbol]) {
        prices[s.symbol] = s.currentPrice;
      } else if (s.entryPrice && s.entryPrice > 0 && !prices[s.symbol]) {
        prices[s.symbol] = s.entryPrice;
      }
    });
    return prices;
  }, [externalLivePrices, signals]);

  // Track real tick direction changes (no fake micro-tick simulation)
  useEffect(() => {
    const newTicks: Record<string, TickDirection> = {};

    Object.entries(resolvedPrices).forEach(([sym, price]) => {
      const oldPrice = prevPricesRef.current[sym];
      if (oldPrice !== undefined && price !== oldPrice) {
        if (price > oldPrice) {
          newTicks[sym] = 'up';
        } else if (price < oldPrice) {
          newTicks[sym] = 'down';
        }
      }
      prevPricesRef.current[sym] = price;

      if (newTicks[sym]) {
        if (resetTimeoutsRef.current[sym]) {
          clearTimeout(resetTimeoutsRef.current[sym]);
        }
        resetTimeoutsRef.current[sym] = setTimeout(() => {
          setTickDirections((prev) => ({ ...prev, [sym]: null }));
        }, 1200);
      }
    });

    if (Object.keys(newTicks).length > 0) {
      setTickDirections((prev) => ({ ...prev, ...newTicks }));
    }

    return () => {
      Object.values(resetTimeoutsRef.current).forEach((t) => clearTimeout(t));
    };
  }, [resolvedPrices]);

  // Filter signals strictly to supported Gold-Only instrument: XAU/USD
  const activeSignals = signals.filter((s) => s.symbol === 'XAU/USD');
  const showSmc = assetFilter === 'ALL' || assetFilter === 'XAU/USD';
  const showOrb = assetFilter === 'ALL' || assetFilter === 'US100';
  const orbTrades = orbPaperData?.trades || [];
  const orbSummary = orbPaperData?.summary;

  return (
    <div className="space-y-4 w-full min-w-0 overflow-hidden">
      {/* Sleek Glassmorphic Header Bar — single wrapping flex row so controls can never overlap */}
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2.5 p-3 sm:p-4 rounded-xl bg-white/[0.03] border border-white/10 min-w-0">
        <div className="flex items-center gap-2 shrink-0">
          <Layers className="w-4 h-4 text-emerald-400" />
          <h2 className="text-sm font-semibold text-white tracking-wide uppercase font-sans truncate">
            Confluence Matrix
          </h2>
        </div>

        {/* Honest quote provenance / staleness badge — wraps instead of truncating */}
        {quote?.is_stale ? (
          <span
            title={`STALE • no price change in over ${staleAfterLabel ?? 'the staleness window'}`}
            className="min-w-0 max-w-full px-2 sm:px-2.5 py-0.5 rounded-full text-[9px] sm:text-[10px] font-mono bg-rose-500/10 text-rose-400 border border-rose-500/20 flex items-start gap-1.5"
          >
            <span className="mt-1 w-1.5 h-1.5 rounded-full bg-rose-400 shrink-0" />
            <span className="break-words">STALE &bull; no price change &gt;{staleAfterLabel ?? <span className="animate-pulse" aria-busy="true">—</span>}</span>
          </span>
        ) : (
          <span
            title={`1-min aggregated · ${providerLabel} · updated ${quoteAgeSeconds != null ? `${quoteAgeSeconds}s` : '--'} ago`}
            className="min-w-0 max-w-full px-2 sm:px-2.5 py-0.5 rounded-full text-[9px] sm:text-[10px] font-mono bg-emerald-500/10 text-emerald-400 border border-emerald-500/20 flex items-start gap-1.5 shadow-[0_0_12px_rgba(16,185,129,0.15)]"
          >
            <span className="mt-1 w-1.5 h-1.5 rounded-full bg-emerald-400 animate-pulse shrink-0" />
            <span className="break-words">1-min aggregated &middot; {providerLabel} &middot; updated {quoteAgeSeconds != null ? `${quoteAgeSeconds}s` : '--'} ago</span>
          </span>
        )}

        <span className="flex-shrink-0 px-2 sm:px-2.5 py-0.5 rounded-full text-[9px] sm:text-[10px] font-mono bg-emerald-500/10 text-emerald-400 border border-emerald-500/25 flex items-center gap-1.5">
          XAU/USD &bull; SMC Gold
        </span>

        <span className="flex-shrink-0 px-2 sm:px-2.5 py-0.5 rounded-full text-[9px] sm:text-[10px] font-mono bg-blue-500/10 text-blue-300 border border-blue-500/25 flex items-center gap-1.5">
          US100 &bull; 5m ORB
        </span>

        {appConfig?.smc_allow_short !== true && (
          <span
            title="Production Lock: SMC Scanner emits Long-Only (BUY) setups"
            className="flex-shrink-0 px-2 sm:px-2.5 py-0.5 rounded-full text-[9px] sm:text-[10px] font-mono bg-emerald-500/10 text-emerald-400 border border-emerald-500/25 flex items-center gap-1.5"
          >
            Long-Only (BUY)
          </span>
        )}

        {/* Asset Dropdown + Scan Markets & Threshold */}
        <div className="flex flex-wrap items-center gap-2 sm:gap-3 w-full sm:w-auto sm:ml-auto min-w-0">
          {onAssetFilterChange && (
            <select
              aria-label="Filter signals by asset"
              value={assetFilter}
              onChange={(e) => onAssetFilterChange(e.target.value as AssetFilter)}
              className="min-h-[44px] sm:min-h-0 px-2.5 py-1.5 rounded-xl bg-[#0a0b10] text-xs font-mono text-slate-200 border border-white/15 focus:outline-none focus:border-blue-400/50 cursor-pointer"
            >
              <option value="ALL">All Assets (XAU/USD + US100)</option>
              <option value="XAU/USD">XAU/USD (SMC Gold)</option>
              <option value="US100">US100 (5m ORB)</option>
            </select>
          )}
          {onTriggerScan && (
            <button
              onClick={onTriggerScan}
              disabled={isScanning}
              className={`min-h-[44px] sm:min-h-0 justify-center px-4 py-2 sm:py-1.5 rounded-xl bg-gradient-to-r from-violet-600 to-indigo-600 hover:from-violet-500 hover:to-indigo-500 text-white font-sans text-xs font-semibold flex items-center gap-2 border border-violet-400/30 shadow-[0_0_20px_rgba(124,58,237,0.35)] hover:shadow-[0_0_25px_rgba(124,58,237,0.55)] transition-all duration-300 cursor-pointer touch-manipulation shrink-0 ${
                isScanning ? 'opacity-70 cursor-wait' : ''
              }`}
              title="Run on-demand market scan across XAU/USD via GET /api/v1/signals/scan"
            >
              <RefreshCw className={`w-3.5 h-3.5 text-white ${isScanning ? 'animate-spin' : ''}`} />
              <span>{isScanning ? 'Scanning...' : 'Scan Markets'}</span>
            </button>
          )}

          <div className="text-xs font-mono text-zinc-400 flex items-center gap-2 bg-white/[0.02] sm:bg-transparent p-2 sm:p-0 rounded-xl sm:rounded-none border sm:border-0 border-white/5 shrink-0">
            <span className="text-zinc-500">Threshold:</span>
            <span className="font-semibold text-zinc-200 bg-white/5 px-2.5 py-1 sm:py-0.5 rounded-lg border border-white/10 text-center whitespace-nowrap">
              &ge;{' '}
              {appConfig ? (
                appConfig.min_confluence_score
              ) : (
                <span className="animate-pulse" aria-busy="true">—</span>
              )}{' '}
              / 100
            </span>
          </div>
        </div>
      </div>

      {/* Signal Cards Display - Responsive Grid with min-w-0 overflow safety */}
      {showSmc && (
        activeSignals.length === 0 ? (
          <div className="rounded-2xl bg-zinc-900/40 backdrop-blur-md border border-white/10 p-8 sm:p-10 text-center font-mono w-full min-w-0">
            <p className="text-sm text-zinc-300 font-semibold mb-1">No Active Signals For XAU/USD</p>
            <p className="text-xs text-zinc-500 max-w-md mx-auto">
              {appConfig?.smc_allow_short !== true
                ? 'Long-Only mode active: awaiting confirmed bullish liquidity sweep and displacement setup.'
                : 'Awaiting confirmed liquidity sweep and order-flow imbalance before triggering trade setup.'}
            </p>
          </div>
        ) : (
          <div className={activeSignals.length === 1 ? "w-full min-w-0" : "grid grid-cols-1 xl:grid-cols-2 gap-4 sm:gap-6 w-full min-w-0"}>
            {activeSignals.map((sig) => (
              <ConfluenceCard
                key={sig.id}
                signal={sig}
                livePrice={resolvedPrices[sig.symbol]}
                tickDirection={tickDirections[sig.symbol]}
                onToggleNotify={onToggleNotify}
                onSelectSignalForChart={onSelectSignalForChart}
                autoExecuted={executedSymbols.includes(sig.symbol)}
                minScore={appConfig?.min_confluence_score}
              />
            ))}
          </div>
        )
      )}

      {/* US100 5m ORB Live Paper Card */}
      {showOrb && (
        <Card
          glowOnHover="blue"
          className="p-4 sm:p-5 flex flex-col justify-between w-full min-w-0 overflow-hidden border-blue-500/25"
        >
          <div className="absolute inset-x-0 top-0 h-[2px] bg-gradient-to-r from-transparent via-blue-400/90 to-transparent" />

          <div className="space-y-3.5">
            {/* Header Row */}
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-white/[0.08] pb-3">
              <div className="flex items-center gap-2 flex-wrap">
                <span className="font-mono text-base font-bold tracking-tight text-white">
                  US100
                </span>
                <span className="rounded-md bg-blue-500/10 border border-blue-400/30 px-1.5 py-0.5 font-mono text-[10px] font-semibold text-blue-300">
                  5M ORB
                </span>
                <span className="inline-flex items-center gap-1 rounded-full bg-emerald-500/15 border border-emerald-400/40 px-2 py-0.5 font-mono text-[10px] font-bold text-emerald-300 tracking-wide">
                  <span className="w-1.5 h-1.5 rounded-full bg-emerald-400 animate-pulse" />
                  PAPER LIVE
                </span>
              </div>

              {onSelectSignalForChart && (
                <button
                  onClick={() => onSelectSignalForChart('US100')}
                  className="px-2.5 py-1 rounded-lg bg-blue-500/10 hover:bg-blue-500/20 text-blue-300 border border-blue-400/30 font-mono text-[10px] font-semibold transition-colors cursor-pointer"
                >
                  View US100 Chart
                </button>
              )}
            </div>

            {/* Live Paper Stats Strip (computed from paper_trades DB) */}
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 font-mono text-[11px]">
              <div className="rounded-lg bg-zinc-950/60 border border-white/5 px-2.5 py-1.5">
                <span className="text-[10px] text-zinc-500 block">Trades</span>
                <span className="text-white font-bold">
                  {orbSummary?.total_trades ?? 0}
                  {(orbSummary?.open_trades ?? 0) > 0 ? (
                    <span className="text-[10px] text-cyan-300 ml-1">({orbSummary?.open_trades} open)</span>
                  ) : null}
                </span>
              </div>
              <div className="rounded-lg bg-zinc-950/60 border border-white/5 px-2.5 py-1.5">
                <span className="text-[10px] text-zinc-500 block">Win Rate</span>
                <span className="text-blue-300 font-bold">{(orbSummary?.win_rate ?? 0).toFixed(1)}%</span>
              </div>
              <div className="rounded-lg bg-zinc-950/60 border border-white/5 px-2.5 py-1.5">
                <span className="text-[10px] text-zinc-500 block">Net R</span>
                <span className={`font-bold ${(orbSummary?.total_R ?? 0) >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
                  {(orbSummary?.total_R ?? 0) >= 0 ? '+' : ''}{(orbSummary?.total_R ?? 0).toFixed(2)} R
                </span>
              </div>
              <div className="rounded-lg bg-zinc-950/60 border border-white/5 px-2.5 py-1.5">
                <span className="text-[10px] text-zinc-500 block">Profit Factor</span>
                <span className="text-white font-bold">{(orbSummary?.profit_factor ?? 0).toFixed(2)}</span>
              </div>
            </div>

            {/* Recent ORB Paper Trades */}
            {orbTrades.length === 0 ? (
              <div className="rounded-xl bg-blue-950/20 border border-blue-500/20 p-4 text-center font-mono">
                <p className="text-xs text-blue-200 font-semibold">
                  US100 5m ORB Paper Strategy Active (09:35&ndash;11:30 ET Entry Gate)
                </p>
                <p className="text-[11px] text-zinc-400 mt-1">
                  Awaiting confirmed NY RTH Opening Range Breakout setup (10% 14d Daily ATR SL &bull; EOD 15:55 ET exit).
                </p>
              </div>
            ) : (
              <div className="space-y-2">
                {orbTrades.slice(0, 5).map((trade) => {
                  const isBuy = trade.side === 'BUY';
                  const isOpen = trade.status === 'OPEN' || trade.status === 'PARTIALLY_CLOSED';
                  const pnlValue = isOpen ? trade.unrealized_pnl : trade.realized_pnl;
                  const pnlMeta = formatPnL(pnlValue);
                  return (
                    <div
                      key={trade.id}
                      className="flex flex-wrap items-center justify-between gap-2 rounded-xl bg-blue-950/20 border border-blue-500/20 px-3 py-2 font-mono text-[11px]"
                    >
                      <div className="flex items-center gap-2">
                        <span className="text-zinc-400">{trade.date}</span>
                        <span
                          className={`inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[10px] font-bold border ${
                            isBuy
                              ? 'bg-emerald-500/15 text-emerald-300 border-emerald-400/30'
                              : 'bg-rose-500/15 text-rose-400 border-rose-500/30'
                          }`}
                        >
                          {isBuy ? <TrendingUp className="w-2.5 h-2.5" /> : <TrendingDown className="w-2.5 h-2.5" />}
                          {trade.side}
                        </span>
                        <span className="px-1.5 py-0.5 rounded bg-blue-500/10 text-blue-300 border border-blue-400/30 text-[9px] font-bold">
                          {isOpen ? 'OPEN' : 'PAPER'}
                        </span>
                      </div>
                      <div className="flex items-center gap-3 text-right">
                        <span className="text-zinc-400">
                          {formatPrice('US100', trade.entry)} &rarr; {formatPrice('US100', isOpen ? trade.current_price : trade.exit)}
                        </span>
                        <span className={`font-bold ${pnlMeta.colorClass}`}>
                          {pnlMeta.formatted}
                        </span>
                        <span className={`font-bold ${trade.R >= 0 ? 'text-blue-300' : 'text-rose-400'}`}>
                          {trade.R >= 0 ? '+' : ''}{trade.R.toFixed(2)} R
                        </span>
                        <span className="text-[10px] text-zinc-400">{trade.exit_reason}</span>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}

            <div className="flex items-center justify-between text-[10px] font-mono text-blue-300/80 pt-1 border-t border-white/[0.06]">
              <span>Nasdaq 100 CFD &bull; Capital.com 5m ORB</span>
              <span>10% Daily ATR SL &bull; EOD 15:55 ET</span>
            </div>
          </div>
        </Card>
      )}
    </div>
  );
};
