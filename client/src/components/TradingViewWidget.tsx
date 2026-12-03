import React, { useEffect, useId, useRef, useState } from 'react';
import { Activity, AlertTriangle } from 'lucide-react';
import { PairSymbol } from '../types';

export const TRADINGVIEW_CHART_SYMBOLS: Record<string, string> = {
  'XAU/USD': 'CAPITALCOM:XAUUSD',
  'US100': 'CAPITALCOM:US100',
};

export function getTradingViewSymbol(symbol: PairSymbol | string): string {
  return TRADINGVIEW_CHART_SYMBOLS[symbol] || symbol;
}

export function getDefaultTradingViewInterval(symbol: PairSymbol | string): string {
  if (symbol === 'US100') return '5';
  if (symbol === 'XAU/USD') return '15';
  return '15';
}

interface TradingViewWidgetInstance {
  remove?: () => void;
}

interface TradingViewWidgetOptions {
  autosize?: boolean;
  width?: number | string;
  height?: number | string;
  symbol: string;
  interval: string;
  timezone?: string;
  theme?: 'light' | 'dark';
  style?: string;
  locale?: string;
  backgroundColor?: string;
  gridColor?: string;
  toolbar_bg?: string;
  enable_publishing?: boolean;
  hide_top_toolbar?: boolean;
  hide_side_toolbar?: boolean;
  allow_symbol_change?: boolean;
  save_image?: boolean;
  withdateranges?: boolean;
  container_id: string;
}

interface TradingViewGlobal {
  widget: new (options: TradingViewWidgetOptions) => TradingViewWidgetInstance;
}

declare global {
  interface Window {
    TradingView?: TradingViewGlobal;
  }
}

const TV_SCRIPT_SRC = 'https://s3.tradingview.com/tv.js';
let tvScriptPromise: Promise<void> | null = null;

function loadTradingViewScript(): Promise<void> {
  if (typeof window === 'undefined') {
    return Promise.reject(new Error('TradingView widget requires a browser environment'));
  }

  if (window.TradingView?.widget) {
    return Promise.resolve();
  }

  if (tvScriptPromise) {
    return tvScriptPromise;
  }

  tvScriptPromise = new Promise<void>((resolve, reject) => {
    const existingScript = document.querySelector<HTMLScriptElement>(
      `script[src="${TV_SCRIPT_SRC}"]`
    );

    if (existingScript) {
      if (window.TradingView?.widget) {
        resolve();
        return;
      }
      existingScript.addEventListener('load', () => resolve(), { once: true });
      existingScript.addEventListener(
        'error',
        () => {
          tvScriptPromise = null;
          reject(new Error('Failed to load TradingView chart script'));
        },
        { once: true }
      );
      return;
    }

    const script = document.createElement('script');
    script.src = TV_SCRIPT_SRC;
    script.type = 'text/javascript';
    script.async = true;
    script.onload = () => resolve();
    script.onerror = () => {
      tvScriptPromise = null;
      reject(new Error('Failed to load TradingView chart script'));
    };
    document.head.appendChild(script);
  });

  return tvScriptPromise;
}

export interface TradingViewWidgetProps {
  symbol: PairSymbol | string;
  interval?: string;
  height?: number | string;
}

export const TradingViewWidget: React.FC<TradingViewWidgetProps> = ({
  symbol,
  interval,
  height,
}) => {
  const reactId = useId();
  const containerId = `tradingview-advanced-chart-${reactId.replace(/[^a-zA-Z0-9_-]/g, '')}`;
  const containerRef = useRef<HTMLDivElement>(null);
  const widgetRef = useRef<TradingViewWidgetInstance | null>(null);
  const [status, setStatus] = useState<'loading' | 'ready' | 'error'>('loading');

  const tvSymbol = getTradingViewSymbol(symbol);
  const resolvedInterval = interval || getDefaultTradingViewInterval(symbol);

  useEffect(() => {
    let isCancelled = false;
    const container = containerRef.current;
    if (!container) return;

    const destroyWidget = () => {
      if (widgetRef.current) {
        try {
          widgetRef.current.remove?.();
        } catch {
          // Ignore errors if the underlying iframe was already detached
        }
        widgetRef.current = null;
      }
      if (container) {
        container.innerHTML = '';
      }
    };

    destroyWidget();
    setStatus('loading');

    loadTradingViewScript()
      .then(() => {
        if (isCancelled || !containerRef.current || !window.TradingView?.widget) {
          return;
        }

        // Prepare a dedicated mount element for this widget instance
        containerRef.current.innerHTML = '';
        const widgetMount = document.createElement('div');
        widgetMount.id = containerId;
        widgetMount.style.width = '100%';
        widgetMount.style.height = '100%';
        containerRef.current.appendChild(widgetMount);

        const widget = new window.TradingView.widget({
          autosize: true,
          symbol: tvSymbol,
          interval: resolvedInterval,
          timezone: 'Etc/UTC',
          theme: 'dark',
          style: '1',
          locale: 'en',
          backgroundColor: '#0f172a',
          gridColor: 'rgba(148, 163, 184, 0.08)',
          toolbar_bg: '#0f172a',
          enable_publishing: false,
          hide_top_toolbar: false,
          hide_side_toolbar: false,
          allow_symbol_change: false,
          save_image: false,
          withdateranges: true,
          container_id: containerId,
        });

        widgetRef.current = widget;
        setStatus('ready');
      })
      .catch(() => {
        if (!isCancelled) {
          setStatus('error');
        }
      });

    return () => {
      isCancelled = true;
      destroyWidget();
    };
  }, [tvSymbol, resolvedInterval, containerId]);

  return (
    <div
      className="relative w-full h-[460px] md:h-[560px] lg:h-[640px] min-w-0 rounded-xl border border-white/10 bg-[#0f172a] overflow-hidden shadow-inner"
      style={height !== undefined ? { height } : undefined}
    >
      {status === 'loading' && (
        <div className="absolute inset-0 z-10 flex flex-col items-center justify-center bg-[#0f172a]/95 text-slate-400 font-mono text-xs pointer-events-none">
          <Activity className="w-6 h-6 animate-pulse text-cyan-400 mb-2" />
          <span>Loading Live TradingView Chart ({tvSymbol})...</span>
        </div>
      )}

      {status === 'error' && (
        <div className="absolute inset-0 z-10 flex flex-col items-center justify-center bg-[#0f172a] text-slate-400 font-mono text-xs p-6 text-center">
          <AlertTriangle className="w-6 h-6 text-amber-400 mb-2" />
          <span className="text-slate-200 font-semibold">Unable to load TradingView widget</span>
          <span className="text-slate-500 mt-1">
            Check network connectivity or content blockers for s3.tradingview.com.
          </span>
        </div>
      )}

      <div ref={containerRef} className="w-full h-full" />
    </div>
  );
};

export default TradingViewWidget;
