import React from 'react';
import { TradingChart } from './TradingChart';
import { PairSymbol, TradeSignal } from '../types';
import { BackendQuote } from '../services/api';

export interface ChartPanelProps {
  selectedSymbol: PairSymbol;
  onSymbolChange: (symbol: PairSymbol) => void;
  latestQuote?: BackendQuote | null;
  signals?: TradeSignal[];
  activeSignal?: TradeSignal | null;
}

/**
 * Single chart surface. Only the lightweight-charts implementation is used —
 * the alternate TradingView embed was removed so there is one source of truth
 * for candles, overlays and the forming bar.
 */
export const ChartPanel: React.FC<ChartPanelProps> = ({
  selectedSymbol,
  onSymbolChange,
  latestQuote,
  signals,
  activeSignal,
}) => (
  <div className="w-full min-w-0">
    <div className="flex min-w-0 flex-col gap-1 border-b border-white/[0.06] px-3.5 pb-3 pt-3.5 sm:px-5 sm:pt-4">
      <h2 className="text-sm font-semibold tracking-tight text-ink">Price action</h2>
      <p className="font-mono text-[10px] uppercase tracking-micro text-ink-faint">
        Candles &middot; EMAs &middot; structure overlays
        {activeSignal ? ' \u00b7 live setup' : ''}
      </p>
    </div>
    <TradingChart
      selectedSymbol={selectedSymbol}
      onSymbolChange={onSymbolChange}
      latestQuote={latestQuote}
      signals={signals}
      activeSignal={activeSignal}
    />
  </div>
);

export default ChartPanel;
