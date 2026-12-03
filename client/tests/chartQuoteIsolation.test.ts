import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import {
  isQuoteApplicable,
  projectFormingQuoteForSymbol,
  resolveActiveChartQuote,
  type FormingBarLike,
  type QuoteLike,
} from '../src/utils/chartQuoteIsolation.ts';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

const sampleXauBar: FormingBarLike = {
  time: 1733200000,
  open: 2650.0,
  high: 2654.0,
  low: 2648.0,
  close: 2652.0,
  volume: 100,
};

const sampleUs100Bar: FormingBarLike = {
  time: 1733200000,
  open: 21100.0,
  high: 21120.0,
  low: 21090.0,
  close: 21110.0,
  volume: 250,
};

test('XAU/USD selected with valid XAU/USD quote projects onto forming bar', () => {
  const quote: QuoteLike = { symbol: 'XAU/USD', price: 2656.5, is_stale: false };
  assert.equal(isQuoteApplicable(quote, 'XAU/USD'), true);

  const projected = projectFormingQuoteForSymbol(sampleXauBar, quote, 'XAU/USD');
  assert.equal(projected.close, 2656.5);
  assert.equal(projected.high, 2656.5);
  assert.equal(projected.low, 2648.0);
});

test('US100 selected with valid US100 quote projects onto forming bar', () => {
  const quote: QuoteLike = { symbol: 'US100', price: 21135.25, is_stale: false };
  assert.equal(isQuoteApplicable(quote, 'US100'), true);

  const projected = projectFormingQuoteForSymbol(sampleUs100Bar, quote, 'US100');
  assert.equal(projected.close, 21135.25);
  assert.equal(projected.high, 21135.25);
  assert.equal(projected.low, 21090.0);
});

test('US100 selected while XAU/USD quote is available NEVER receives XAU/USD price', () => {
  const xauQuote: QuoteLike = { symbol: 'XAU/USD', price: 2656.5, is_stale: false };
  assert.equal(isQuoteApplicable(xauQuote, 'US100'), false);

  const projected = projectFormingQuoteForSymbol(sampleUs100Bar, xauQuote, 'US100');
  assert.deepEqual(projected, sampleUs100Bar);
  assert.equal(resolveActiveChartQuote('US100', xauQuote, xauQuote), null);
});

test('Switching from XAU/USD to US100 while an old XAU/USD quote remains in state invalidates it', () => {
  const oldFastXauQuote: QuoteLike = { symbol: 'XAU/USD', price: 2651.0, is_stale: false };
  const dashboardLatestXauQuote: QuoteLike = { symbol: 'XAU/USD', price: 2653.0, is_stale: false };

  // When selectedSymbol is XAU/USD, fastQuote is chosen.
  const activeBefore = resolveActiveChartQuote('XAU/USD', oldFastXauQuote, dashboardLatestXauQuote);
  assert.equal(activeBefore?.symbol, 'XAU/USD');

  // After switching to US100, neither old fastQuote nor dashboard latestQuote may apply.
  const activeAfter = resolveActiveChartQuote('US100', oldFastXauQuote, dashboardLatestXauQuote);
  assert.equal(activeAfter, null);

  const projected = projectFormingQuoteForSymbol(sampleUs100Bar, oldFastXauQuote, 'US100');
  assert.deepEqual(projected, sampleUs100Bar);
});

test('Missing, empty-symbol, non-positive, or stale quote data is never projected', () => {
  assert.equal(isQuoteApplicable(null, 'XAU/USD'), false);
  assert.equal(isQuoteApplicable(undefined, 'US100'), false);
  assert.equal(isQuoteApplicable({ symbol: '', price: 2655.0, is_stale: false }, 'XAU/USD'), false);
  assert.equal(isQuoteApplicable({ symbol: 'XAU/USD', price: 0, is_stale: false }, 'XAU/USD'), false);
  assert.equal(isQuoteApplicable({ symbol: 'XAU/USD', price: -5, is_stale: false }, 'XAU/USD'), false);

  const staleXau: QuoteLike = { symbol: 'XAU/USD', price: 2660.0, is_stale: true };
  const staleUs100: QuoteLike = { symbol: 'US100', price: 21500.0, is_stale: true };
  assert.equal(isQuoteApplicable(staleXau, 'XAU/USD'), false);
  assert.equal(isQuoteApplicable(staleUs100, 'US100'), false);
  assert.deepEqual(projectFormingQuoteForSymbol(sampleXauBar, staleXau, 'XAU/USD'), sampleXauBar);
  assert.deepEqual(projectFormingQuoteForSymbol(sampleUs100Bar, staleUs100, 'US100'), sampleUs100Bar);
});

test('TradingChart.tsx wires symbol-isolated quote guards and clears quote on symbol switch', () => {
  const chartPath = path.resolve(__dirname, '../src/components/TradingChart.tsx');
  const source = fs.readFileSync(chartPath, 'utf-8');

  assert.match(source, /resolveActiveChartQuote\(\s*selectedSymbol,\s*fastQuote,\s*latestQuote\s*\)/);
  assert.match(source, /projectFormingQuoteForSymbol\(bar,\s*quote,\s*selectedSymbol\)/);
  assert.match(source, /isQuoteApplicable\(liveQuoteRef\.current,\s*requestSymbol\)/);
  assert.match(source, /setFastQuote\(null\)/);
});
