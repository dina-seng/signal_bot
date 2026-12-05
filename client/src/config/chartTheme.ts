import type { PairSymbol } from '../types';

/**
 * QuantView chart skin — dark violet terminal.
 * PnL semantics stay green/red only; violet is structural chrome (grid, axes,
 * crosshair, EMAs, overlays) and never encodes profit/loss.
 */
export const CHART_THEME = {
  background: '#080711', // Void Black
  grid: '#211735', // faint violet grid
  text: '#F5F3FF',
  crosshair: '#A78BFA', // lavender
  crosshairLabelBg: '#171126',
  border: 'rgba(167, 139, 250, 0.14)',
  profit: '#10B981',
  loss: '#F43F5E',
  ema20: '#7C3AED', // violet
  ema50: '#A78BFA', // lavender
  support: '#A78BFA',
  resistance: '#7C3AED',
  entry: '#A78BFA',
  sl: '#F43F5E',
  tp: '#10B981',
  volumeUp: 'rgba(16, 185, 129, 0.28)',
  volumeDown: 'rgba(244, 63, 94, 0.28)',
} as const;

/** Hard per-instrument timeframe gate — the backend only has these bars. */
export const INSTRUMENT_TIMEFRAMES: Record<PairSymbol, { primary: string; allowed: string[] }> = {
  'XAU/USD': { primary: '15m', allowed: ['15m', '30m', '1h', '4h', '1d'] },
  US100: { primary: '5m', allowed: ['5m'] },
};

/** Any candle/history request must settle inside this window. */
export const CHART_FETCH_TIMEOUT_MS = 4000;

export const timeframeLabel = (tf: string): string => (tf === '1d' ? '1D' : tf);

export const resolveTimeframe = (symbol: PairSymbol, requested: string): string => {
  const gate = INSTRUMENT_TIMEFRAMES[symbol] ?? INSTRUMENT_TIMEFRAMES['XAU/USD'];
  const normalized = requested.toLowerCase();
  return gate.allowed.includes(normalized) ? normalized : gate.primary;
};

/** Reject a promise if it does not settle within `ms` (prevents infinite spinners). */
export const withTimeout = <T,>(promise: Promise<T>, ms = CHART_FETCH_TIMEOUT_MS): Promise<T> =>
  new Promise<T>((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error(`Timed out after ${ms}ms`)), ms);
    promise.then(
      (value) => {
        clearTimeout(timer);
        resolve(value);
      },
      (error) => {
        clearTimeout(timer);
        reject(error);
      },
    );
  });
