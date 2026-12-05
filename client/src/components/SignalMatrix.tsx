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
    <div className="w-full min-w-0 space-y-3 overflow-hidden">
      {/* Header bar — single wrapping flex row so controls can never overlap */}
      <div className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-2.5 rounded-xl border border-white/[0.07] bg-[#0d0918] p-3 sm:p-4">
        <div className="flex shrink-0 items-center gap-2">
          <Layers className="h-4 w-4 text-neon-lavender" />
          <div className="min-w-0">
            <h2 className="truncate text-sm font-semibold uppercase tracking-wide text-ink">
              Signal Overview
            </h2>
            <p className="truncate font-mono text-[9px] uppercase tracking-micro text-ink-faint">
              SMC · XAU/USD &nbsp;|&nbsp; ORB · US100
            </p>
          </div>
        </div>

        {/* Honest quote provenance / staleness badge — wraps instead of truncating */}
        {quote?.is_stale ? (
          <span
            title={`STALE • no price change in over ${staleAfterLabel ?? 'the staleness window'}`}
            className="flex min-w-0 max-w-full items-start gap-1.5 rounded-full border border-loss/20 bg-loss/10 px-2 py-0.5 font-mono text-[9px] text-loss-bright sm:px-2.5 sm:text-[10px]"
          >
            <span className="mt-1 h-1.5 w-1.5 shrink-0 rounded-full bg-loss" />
            <span className="break-words">STALE &bull; no price change &gt;{staleAfterLabel ?? <span className="animate-pulse" aria-busy="true">—</span>}</span>
          </span>
        ) : (
          <span
            title={`1-min aggregated · ${providerLabel} · updated ${quoteAgeSeconds != null ? `${quoteAgeSeconds}s` : '--'} ago`}
            className="flex min-w-0 max-w-full items-start gap-1.5 rounded-full border border-profit/20 bg-profit/10 px-2 py-0.5 font-mono text-[9px] text-profit-bright sm:px-2.5 sm:text-[10px]"
          >
            <span className="mt-1 h-1.5 w-1.5 shrink-0 animate-pulse rounded-full bg-profit" />
            <span className="break-words">1-min aggregated &middot; {providerLabel} &middot; updated {quoteAgeSeconds != null ? `${quoteAgeSeconds}s` : '--'} ago</span>
          </span>
        )}

        <span className="inline-flex shrink-0 items-center gap-1.5 rounded-full border border-profit/25 bg-profit/10 px-2 py-0.5 font-mono text-[9px] text-profit-bright sm:px-2.5 sm:text-[10px]">
          XAU/USD &bull; SMC Gold
        </span>

        <span className="inline-flex shrink-0 items-center gap-1.5 rounded-full border border-neon-lavender/25 bg-neon-violet/10 px-2 py-0.5 font-mono text-[9px] text-neon-lavender sm:px-2.5 sm:text-[10px]">
          US100 &bull; 5m ORB
        </span>

        {appConfig?.smc_allow_short !== true && (
          <span
            title="Production Lock: SMC Scanner emits Long-Only (BUY) setups"
            className="inline-flex shrink-0 items-center gap-1.5 rounded-full border border-profit/25 bg-profit/10 px-2 py-0.5 font-mono text-[9px] text-profit-bright sm:px-2.5 sm:text-[10px]"
          >
            LONG-ONLY
          </span>
        )}

        {/* Asset Dropdown + Scan Markets & Threshold */}
        <div className="flex flex-wrap items-center gap-2 sm:gap-3 w-full sm:w-auto sm:ml-auto min-w-0">
          {onAssetFilterChange && (
            <select
              aria-label="Filter signals by asset"
              value={assetFilter}
              onChange={(e) => onAssetFilterChange(e.target.value as AssetFilter)}
              className="glass-input min-h-[44px] px-2.5 py-1.5 font-mono text-xs sm:min-h-0"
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
              className={`flex min-h-[44px] shrink-0 items-center justify-center gap-2 rounded-xl border border-neon-lavender/30 bg-neon-violet px-4 py-2 font-sans text-xs font-semibold text-ink shadow-glow-violet transition-all duration-200 hover:-translate-y-0.5 hover:bg-electric sm:min-h-0 ${
                isScanning ? 'cursor-wait opacity-70' : ''
              }`}
              title="Run on-demand market scan across XAU/USD via GET /api/v1/signals/scan"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${isScanning ? 'animate-spin' : ''}`} />
              <span>{isScanning ? 'Scanning...' : 'Scan Markets'}</span>
            </button>
          )}

          <div className="flex shrink-0 items-center gap-2 rounded-xl border border-white/[0.06] bg-white/[0.02] p-2 font-mono text-xs text-ink-muted sm:bg-transparent sm:p-0">
            <span className="text-ink-faint">Threshold:</span>
            <span className="whitespace-nowrap rounded-lg border border-white/[0.08] bg-white/[0.04] px-2.5 py-1 text-center font-semibold text-ink-secondary sm:py-0.5">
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

      {/* SMC engine — never mixed with the ORB engine below */}
      {showSmc && (
        <section aria-label="SMC signals on XAU/USD" className="min-w-0 space-y-2">
          <div className="flex items-center gap-2">
            <span className="h-px w-6 bg-profit/60" />
            <span className="font-mono text-[10px] font-semibold uppercase tracking-micro text-profit-bright">
              SMC · XAU/USD
            </span>
            <span className="font-mono text-[9px] text-ink-faint">15m / 1h / 4h</span>
            <span className="ml-auto font-mono text-[9px] text-ink-muted">
              {activeSignals.length} setup{activeSignals.length === 1 ? '' : 's'}
            </span>
          </div>

          {isLoading ? (
            <div className="w-full min-w-0 rounded-2xl border border-white/[0.07] bg-void/70 p-4 sm:p-5">
              <div className="flex items-center justify-between gap-3 border-b border-white/[0.08] pb-3">
                <div className="flex items-center gap-2">
                  <div className="h-5 w-20 animate-pulse rounded bg-white/[0.08]" />
                  <div className="h-4 w-14 animate-pulse rounded bg-white/[0.06]" />
                </div>
                <div className="h-6 w-24 animate-pulse rounded-lg bg-white/[0.06]" />
              </div>
              <div className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-4">
                {[0, 1, 2, 3].map((cell) => (
                  <div key={cell} className="h-12 animate-pulse rounded-lg bg-white/[0.05]" />
                ))}
              </div>
            </div>
          ) : activeSignals.length === 0 ? (
            <div className="w-full min-w-0 rounded-2xl border border-white/[0.07] bg-void/60 p-8 text-center font-mono sm:p-10">
              <p className="mb-1 text-sm font-semibold text-ink">No Active Signals For XAU/USD</p>
              <p className="mx-auto max-w-md text-xs text-ink-muted">
                {appConfig?.smc_allow_short !== true
                  ? 'Long-Only mode active: awaiting confirmed bullish liquidity sweep and displacement setup.'
                  : 'Awaiting confirmed liquidity sweep and order-flow imbalance before triggering trade setup.'}
              </p>
            </div>
          ) : (
            <div className={activeSignals.length === 1 ? 'w-full min-w-0' : 'grid w-full min-w-0 grid-cols-1 gap-4 sm:gap-6 xl:grid-cols-2'}>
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
          )}
        </section>
      )}

      {/* ORB engine — a distinct card with its own identity, never merged with SMC */}
      {showOrb && (
        <section aria-label="US100 opening range breakout status" className="min-w-0 space-y-2">
          <div className="flex items-center gap-2">
            <span className="h-px w-6 bg-neon-lavender/60" />
            <span className="font-mono text-[10px] font-semibold uppercase tracking-micro text-neon-lavender">
              ORB · US100
            </span>
            <span className="font-mono text-[9px] text-ink-faint">5m · NY RTH</span>
          </div>

          {isLoading ? (
            <div className="w-full min-w-0 rounded-2xl border border-white/[0.07] bg-void/70 p-4 sm:p-5">
              <div className="flex items-center justify-between gap-3 border-b border-white/[0.08] pb-3">
                <div className="flex items-center gap-2">
                  <div className="h-5 w-16 animate-pulse rounded bg-white/[0.08]" />
                  <div className="h-4 w-14 animate-pulse rounded bg-white/[0.06]" />
                </div>
                <div className="h-5 w-20 animate-pulse rounded-full bg-white/[0.06]" />
              </div>
              <div className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-4">
                {[0, 1, 2, 3].map((cell) => (
                  <div key={cell} className="h-12 animate-pulse rounded-lg bg-white/[0.05]" />
                ))}
              </div>
            </div>
          ) : (
          <Card
            solid
            glowOnHover="violet"
            className="flex w-full min-w-0 flex-col justify-between overflow-hidden border-neon-lavender/20 p-4 sm:p-5"
          >
            <div className="absolute inset-x-0 top-0 h-[2px] bg-gradient-to-r from-transparent via-neon-lavender to-transparent" />

          <div className="space-y-3.5">
            {/* Header Row */}
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-white/[0.08] pb-3">
              <div className="flex items-center gap-2 flex-wrap">
                <span className="font-mono text-base font-bold tracking-tight text-ink">
                  US100
                </span>
                <span className="rounded-md border border-neon-lavender/25 bg-neon-violet/10 px-1.5 py-0.5 font-mono text-[10px] font-semibold text-neon-lavender">
                  5M ORB
                </span>
                <span className="inline-flex items-center gap-1 rounded-full border border-profit/30 bg-profit/10 px-2 py-0.5 font-mono text-[10px] font-bold tracking-wide text-profit-bright">
                  <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-profit" />
                  PAPER LIVE
                </span>
              </div>

              {onSelectSignalForChart && (
                <button
                  onClick={() => onSelectSignalForChart('US100')}
                  className="rounded-lg border border-neon-lavender/25 bg-neon-violet/10 px-2.5 py-1 font-mono text-[10px] font-semibold text-neon-lavender transition-colors hover:bg-neon-violet/20"
                >
                  View US100 Chart
                </button>
              )}
            </div>

            {/* Live Paper Stats Strip (computed from paper_trades DB) */}
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 font-mono text-[11px]">
              <div className="rounded-lg bg-void/60 border border-white/[0.06] px-2.5 py-1.5">
                <span className="text-[10px] text-ink-faint block">Trades</span>
                <span className="text-white font-bold">
                  {orbSummary?.total_trades ?? 0}
                  {(orbSummary?.open_trades ?? 0) > 0 ? (
                    <span className="text-[10px] text-cyan-300 ml-1">({orbSummary?.open_trades} open)</span>
                  ) : null}
                </span>
              </div>
              <div className="rounded-lg bg-void/60 border border-white/[0.06] px-2.5 py-1.5">
                <span className="text-[10px] text-ink-faint block">Win Rate</span>
                <span className="text-neon-lavender font-bold">{(orbSummary?.win_rate ?? 0).toFixed(1)}%</span>
              </div>
              <div className="rounded-lg bg-void/60 border border-white/[0.06] px-2.5 py-1.5">
                <span className="text-[10px] text-ink-faint block">Net R</span>
                <span className={`font-bold ${(orbSummary?.total_R ?? 0) >= 0 ? 'text-profit-bright' : 'text-loss-bright'}`}>
                  {(orbSummary?.total_R ?? 0) >= 0 ? '+' : ''}{(orbSummary?.total_R ?? 0).toFixed(2)} R
                </span>
              </div>
              <div className="rounded-lg bg-void/60 border border-white/[0.06] px-2.5 py-1.5">
                <span className="text-[10px] text-ink-faint block">Profit Factor</span>
                <span className="text-white font-bold">{(orbSummary?.profit_factor ?? 0).toFixed(2)}</span>
              </div>
            </div>

            {/* Recent ORB Paper Trades */}
            {orbTrades.length === 0 ? (
              <div className="rounded-xl bg-void/50 border border-white/[0.06] p-4 text-center font-mono">
                <p className="text-xs text-ink font-semibold">
                  US100 5m ORB Paper Strategy Active (09:35&ndash;11:30 ET Entry Gate)
                </p>
                <p className="text-[11px] text-ink-muted mt-1">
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
                      className="flex flex-wrap items-center justify-between gap-2 rounded-xl bg-void/50 border border-white/[0.06] px-3 py-2 font-mono text-[11px]"
                    >
                      <div className="flex items-center gap-2">
                        <span className="text-ink-secondary">{trade.date}</span>
                        <span
                          className={`inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[10px] font-bold border ${
                            isBuy
                              ? 'border-profit/30 bg-profit/10 text-profit-bright'
                              : 'border-loss/30 bg-loss/10 text-loss-bright'
                          }`}
                        >
                          {isBuy ? <TrendingUp className="w-2.5 h-2.5" /> : <TrendingDown className="w-2.5 h-2.5" />}
                          {trade.side}
                        </span>
                        <span className="px-1.5 py-0.5 rounded bg-neon-violet/10 text-neon-lavender border border-neon-lavender/25 text-[9px] font-bold">
                          {isOpen ? 'OPEN' : 'PAPER'}
                        </span>
                      </div>
                      <div className="flex items-center gap-3 text-right">
                        <span className="text-ink-secondary">
                          {formatPrice('US100', trade.entry)} &rarr; {formatPrice('US100', isOpen ? trade.current_price : trade.exit)}
                        </span>
                        <span className={`font-bold ${pnlMeta.colorClass}`}>
                          {pnlMeta.formatted}
                        </span>
                        <span className={`font-bold ${trade.R >= 0 ? 'text-profit-bright' : 'text-loss-bright'}`}>
                          {trade.R >= 0 ? '+' : ''}{trade.R.toFixed(2)} R
                        </span>
                        <span className="text-[10px] text-ink-secondary">{trade.exit_reason}</span>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}

            <div className="flex items-center justify-between text-[10px] font-mono text-neon-lavender/80 pt-1 border-t border-white/[0.06]">
              <span>Nasdaq 100 CFD &bull; Capital.com 5m ORB</span>
              <span>10% Daily ATR SL &bull; EOD 15:55 ET</span>
            </div>
          </div>
        </Card>
          )}
        </section>
      )}
    </div>
  );
};
