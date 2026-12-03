/**
 * Strict symbol-isolation helpers for TradingChart forming-candle projection.
 *
 * Prevents quotes from one instrument (e.g. XAU/USD) or stale/invalid quotes
 * from mutating another instrument's candlestick bars (e.g. US100).
 */

export interface QuoteLike {
  symbol?: string | null;
  price?: number | null;
  is_stale?: boolean | null;
  timestamp?: string | null;
  fetched_at?: string | null;
}

export interface FormingBarLike {
  time: number;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
  ema20?: number;
  ema50?: number;
}

export function normalizeChartSymbol(symbol: string | null | undefined): string {
  return String(symbol ?? '')
    .trim()
    .toUpperCase()
    .replace(/%2F/g, '/');
}

export function isQuoteApplicable<T extends QuoteLike>(
  quote: T | null | undefined,
  selectedSymbol: string
): quote is T {
  if (!quote) return false;
  if (quote.is_stale === true) return false;
  if (typeof quote.price !== 'number' || !Number.isFinite(quote.price) || quote.price <= 0) {
    return false;
  }
  const quoteSym = normalizeChartSymbol(quote.symbol);
  const targetSym = normalizeChartSymbol(selectedSymbol);
  if (!quoteSym || !targetSym) return false;
  return quoteSym === targetSym;
}

export function resolveActiveChartQuote<T extends QuoteLike>(
  selectedSymbol: string,
  fastQuote: T | null | undefined,
  latestQuote: T | null | undefined
): T | null {
  if (isQuoteApplicable(fastQuote, selectedSymbol)) {
    return fastQuote;
  }
  if (isQuoteApplicable(latestQuote, selectedSymbol)) {
    return latestQuote;
  }
  return null;
}

export function projectFormingQuoteForSymbol<
  TBar extends FormingBarLike,
  TQuote extends QuoteLike,
>(
  bar: TBar,
  quote: TQuote | null | undefined,
  selectedSymbol: string
): TBar {
  if (!isQuoteApplicable(quote, selectedSymbol)) {
    return bar;
  }
  const price = quote.price as number;
  return {
    ...bar,
    high: Math.max(bar.high, price),
    low: Math.min(bar.low, price),
    close: price,
  };
}
