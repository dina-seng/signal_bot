import React, { useState, useEffect, useRef, useMemo, useCallback } from 'react';
import {
  createChart,
  createSeriesMarkers,
  CandlestickSeries,
  HistogramSeries,
  LineSeries,
  LineStyle,
  CrosshairMode,
  ColorType,
  IChartApi,
  ISeriesApi,
  ISeriesMarkersPluginApi,
  IPriceLine,
  SeriesMarker,
  UTCTimestamp,
} from 'lightweight-charts';
import {
  Layers,
  RefreshCw,
  TrendingUp,
  TrendingDown,
  Activity,
  AlertTriangle,
  CandlestickChart,
  Moon,
} from 'lucide-react';
import { PairSymbol, TradeSignal } from '../types';
import {
  CHART_THEME as T,
  CHART_FETCH_TIMEOUT_MS,
  INSTRUMENT_TIMEFRAMES,
  resolveTimeframe,
  timeframeLabel,
  withTimeout,
} from '../config/chartTheme';
import {
  quantViewApi,
  BackendFairValueGap,
  BackendIndicatorAnalysis,
  BackendLiquidityZones,
  BackendStructureAnalysis,
  BackendPosition,
  BackendQuote,
} from '../services/api';
import { formatPrice } from '../utils/formatters';
import {
  isQuoteApplicable,
  normalizeChartSymbol,
  projectFormingQuoteForSymbol,
  resolveActiveChartQuote,
} from '../utils/chartQuoteIsolation';

export interface FormedCandle {
  time: UTCTimestamp;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
  ema20?: number;
  ema50?: number;
}

interface TradingChartProps {
  selectedSymbol: PairSymbol;
  onSymbolChange: (symbol: PairSymbol) => void;
  latestQuote?: BackendQuote | null;
  signals?: TradeSignal[];
  activeSignal?: TradeSignal | null;
}

// Parse string/number timestamp into Unix seconds (UTCTimestamp)
function parseToUnixSeconds(ts: string | number | Date): UTCTimestamp {
  if (typeof ts === 'number') {
    return (ts > 1e11 ? Math.floor(ts / 1000) : Math.floor(ts)) as UTCTimestamp;
  }
  if (ts instanceof Date) {
    return Math.floor(ts.getTime() / 1000) as UTCTimestamp;
  }
  let str = String(ts).trim();
  if (!str.endsWith('Z') && !str.includes('+') && !str.includes('-')) {
    str = str.replace(' ', 'T') + 'Z';
  } else if (!str.includes('T')) {
    str = str.replace(' ', 'T');
  }
  const parsed = new Date(str).getTime();
  return (isNaN(parsed) ? Math.floor(Date.now() / 1000) : Math.floor(parsed / 1000)) as UTCTimestamp;
}

// Convert timeframe string to duration in seconds
function getTimeframeDurationSeconds(tf: string): number {
  switch (tf.toLowerCase()) {
    case '1m':
      return 60;
    case '5m':
      return 300;
    case '15m':
      return 900;
    case '30m':
      return 1800;
    case '1h':
      return 3600;
    case '4h':
      return 14400;
    case '1d':
    case '1day':
      return 86400;
    default:
      return 60; // Default to 1-minute window
  }
}

// Math helper for continuous Exponential Moving Average
function computeEMAArray(closes: number[], period: number, decimals: number): number[] {
  if (closes.length === 0) return [];
  const k = 2 / (period + 1);
  const result: number[] = [];
  let ema = closes[0];
  for (let i = 0; i < closes.length; i++) {
    ema = closes[i] * k + ema * (1 - k);
    result.push(Number(ema.toFixed(decimals)));
  }
  return result;
}

// Helper to remove duplicate candle timestamps and ensure strict ascending order
function deduplicateAndSortCandles(candles: FormedCandle[]): FormedCandle[] {
  const map = new Map<number, FormedCandle>();
  for (const c of candles) {
    map.set(c.time, c);
  }
  return Array.from(map.values()).sort((a, b) => a.time - b.time);
}

// Resolve a signal's timestamp onto the nearest candle at or before it.
// Accepts ISO timestamps and the formatted "HH:MM UTC" labels used by cards.
function matchSignalCandleTime(
  timestamp: string | undefined,
  candles: FormedCandle[],
): number | null {
  if (!timestamp || candles.length === 0) return null;

  let target: number;
  if (/\d{4}-\d{2}-\d{2}/.test(timestamp)) {
    target = parseToUnixSeconds(timestamp);
  } else {
    const match = timestamp.match(/(\d{1,2}):(\d{2})/);
    if (!match) return null;
    const last = candles[candles.length - 1];
    const anchor = new Date(last.time * 1000);
    anchor.setUTCHours(Number(match[1]), Number(match[2]), 0, 0);
    target = Math.floor(anchor.getTime() / 1000);
  }

  let best: number | null = null;
  for (const candle of candles) {
    if (candle.time <= target) best = candle.time;
    else break;
  }
  return best;
}

// Project the fast quote onto the newest bar only when it strictly matches selectedSymbol.
function projectFormingQuote(
  bar: FormedCandle,
  quote: BackendQuote | null,
  selectedSymbol: PairSymbol
): FormedCandle {
  return projectFormingQuoteForSymbol(bar, quote, selectedSymbol);
}

export const TradingChart: React.FC<TradingChartProps> = ({
  selectedSymbol,
  onSymbolChange,
  latestQuote,
  signals,
  activeSignal,
}) => {
  const [selectedTimeframe, setSelectedTimeframe] = useState<string>(
    INSTRUMENT_TIMEFRAMES[selectedSymbol].primary,
  );
  const [showEMA, setShowEMA] = useState<boolean>(true);
  const [showSR, setShowSR] = useState<boolean>(true);
  const [showFVG, setShowFVG] = useState<boolean>(true);
  const [candles, setCandles] = useState<FormedCandle[]>([]);
  const [loadState, setLoadState] = useState<'idle' | 'loading' | 'ready' | 'empty' | 'error'>('idle');
  const [loadError, setLoadError] = useState<string | null>(null);
  // Trade overlay source of truth: /api/v1/paper/positions?status=OPEN only.
  const [openPositions, setOpenPositions] = useState<BackendPosition[]>([]);
  // Fast quote from the SAME endpoint/cache as the left panel. It alone drives
  // the forming bar; snapshot candles are used only for CLOSED history.
  const [fastQuote, setFastQuote] = useState<BackendQuote | null>(null);
  const liveQuoteRef = useRef<BackendQuote | null>(null);
  const selectedSymbolRef = useRef<PairSymbol>(selectedSymbol);
  selectedSymbolRef.current = selectedSymbol;
  const isFetchingQuoteRef = useRef(false);
  const isFetchingPositionsRef = useRef(false);
  const isLoadingHistoryRef = useRef(false);
  const inflightKeyRef = useRef<string | null>(null);
  const [isRealData, setIsRealData] = useState<boolean>(false);
  const [hoveredCandle, setHoveredCandle] = useState<{
    open: number;
    high: number;
    low: number;
    close: number;
    volume?: number;
    time?: string;
  } | null>(null);

  // Backend indicators & SMC structure
  const [indicatorData, setIndicatorData] = useState<BackendIndicatorAnalysis | null>(null);
  const [liquidityZones, setLiquidityZones] = useState<BackendLiquidityZones | null>(null);
  const [structureData, setStructureData] = useState<BackendStructureAnalysis | null>(null);

  const priceDecimals = 2;

  // Open positions are the ONLY source for the trade overlay. A full exit
  // removes the row from the ledger and clears the overlay on the next sync.
  const activePosition = useMemo(
    () =>
      openPositions.find(
        (p) =>
          p.symbol === selectedSymbol &&
          (p.status === 'OPEN' || p.status === 'PARTIALLY_CLOSED'),
      ) ?? null,
    [openPositions, selectedSymbol],
  );

  // Chart DOM container and series references
  const chartContainerRef = useRef<HTMLDivElement>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const candleSeriesRef = useRef<ISeriesApi<'Candlestick'> | null>(null);
  const volumeSeriesRef = useRef<ISeriesApi<'Histogram'> | null>(null);
  const ema20SeriesRef = useRef<ISeriesApi<'Line'> | null>(null);
  const ema50SeriesRef = useRef<ISeriesApi<'Line'> | null>(null);
  const smcLinesRef = useRef<IPriceLine[]>([]);
  const srLinesRef = useRef<IPriceLine[]>([]);
  const markersRef = useRef<ISeriesMarkersPluginApi<any> | null>(null);

  // The series lifecycle is keyed by instrument + RESOLVED timeframe. Every
  // switch tears the old series down and rebuilds from scratch so no US100 price
  // scale can survive into an XAU chart (or the reverse).
  const resolvedTimeframe = resolveTimeframe(selectedSymbol, selectedTimeframe);
  const instrumentKey = `${selectedSymbol}:${resolvedTimeframe}`;
  const instrumentKeyRef = useRef<string>(instrumentKey);
  instrumentKeyRef.current = instrumentKey;

  // 1. Chart shell — created once. Series are attached by effect 1b below.
  useEffect(() => {
    if (!chartContainerRef.current) return;

    if (chartRef.current) {
      chartRef.current.remove();
      chartRef.current = null;
    }

    const container = chartContainerRef.current;

    const chart = createChart(container, {
      layout: {
        background: { type: ColorType.Solid, color: T.background },
        textColor: T.text,
        fontFamily: 'JetBrains Mono, Menlo, monospace',
        fontSize: 11,
        attributionLogo: false,
      },
      grid: {
        vertLines: { color: T.grid, style: LineStyle.Dotted },
        horzLines: { color: T.grid, style: LineStyle.Dotted },
      },
      crosshair: {
        mode: CrosshairMode.Normal,
        vertLine: {
          color: T.crosshair,
          width: 1,
          style: LineStyle.Dotted,
          labelBackgroundColor: T.crosshairLabelBg,
        },
        horzLine: {
          color: T.crosshair,
          width: 1,
          style: LineStyle.Dotted,
          labelBackgroundColor: T.crosshairLabelBg,
        },
      },
      timeScale: {
        borderColor: T.border,
        timeVisible: true,
        secondsVisible: false,
        rightOffset: 4,
      },
      rightPriceScale: {
        borderColor: T.border,
        autoScale: true,
        scaleMargins: {
          top: 0.08,
          bottom: 0.22,
        },
      },
      handleScale: {
        mouseWheel: true,
        pinch: true,
        axisPressedMouseMove: {
          time: true,
          price: true,
        },
      },
      handleScroll: {
        mouseWheel: true,
        pressedMouseMove: true,
        horzTouchDrag: true,
        vertTouchDrag: false,
      },
      autoSize: true,
    });

    // Crosshair readout reads through refs so it always targets the CURRENT series.
    chart.subscribeCrosshairMove((param) => {
      const candleSeries = candleSeriesRef.current;
      const volumeSeries = volumeSeriesRef.current;
      if (
        !candleSeries ||
        param.point === undefined ||
        !param.time ||
        param.point.x < 0 ||
        param.point.x > container.clientWidth ||
        param.point.y < 0 ||
        param.point.y > container.clientHeight
      ) {
        setHoveredCandle(null);
        return;
      }
      const cData = param.seriesData.get(candleSeries) as any;
      if (!cData) return;
      const vData = volumeSeries ? (param.seriesData.get(volumeSeries) as any) : null;
      setHoveredCandle({
        time: typeof param.time === 'number'
          ? new Date(param.time * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
          : String(param.time),
        open: cData.open,
        high: cData.high,
        low: cData.low,
        close: cData.close,
        volume: vData?.value ?? 0,
      });
    });

    chartRef.current = chart;

    const resizeObserver = new ResizeObserver((entries) => {
      if (!entries || entries.length === 0) return;
      const { width, height } = entries[0].contentRect;
      if (width > 0 && height > 0) {
        chart.applyOptions({ width, height });
      }
    });
    resizeObserver.observe(container);

    return () => {
      resizeObserver.disconnect();
      smcLinesRef.current = [];
      srLinesRef.current = [];
      markersRef.current = null;
      candleSeriesRef.current = null;
      volumeSeriesRef.current = null;
      ema20SeriesRef.current = null;
      ema50SeriesRef.current = null;
      chart.remove();
      chartRef.current = null;
    };
  }, []);

  // 1b. Series lifecycle — DESTROY then REBUILD whenever symbol or timeframe
  // changes. Never reuse a series that still carries the previous instrument's
  // price scale.
  useEffect(() => {
    const chart = chartRef.current;
    if (!chart) return;

    // Remove markers plugin first, then every series it is attached to.
    markersRef.current = null;
    for (const ref of [candleSeriesRef, volumeSeriesRef, ema20SeriesRef, ema50SeriesRef]) {
      const series = ref.current;
      if (!series) continue;
      try {
        chart.removeSeries(series);
      } catch {
        // Series may already be gone after a hard reset.
      }
      ref.current = null;
    }
    smcLinesRef.current = [];
    srLinesRef.current = [];

    // Drop stale bars so the empty/loading state renders instead of a blank scale.
    setCandles([]);
    setHoveredCandle(null);
    setIndicatorData(null);
    setLiquidityZones(null);
    setStructureData(null);
    setLoadState('loading');

    const priceFormat = {
      type: 'price' as const,
      precision: priceDecimals,
      minMove: 0.01,
    };

    const candleSeries = chart.addSeries(CandlestickSeries, {
      upColor: T.profit,
      downColor: T.loss,
      borderVisible: false,
      wickUpColor: T.profit,
      wickDownColor: T.loss,
      priceFormat,
    });

    const volumeSeries = chart.addSeries(HistogramSeries, {
      priceFormat: { type: 'volume' },
      priceScaleId: '',
    });
    volumeSeries.priceScale().applyOptions({
      scaleMargins: { top: 0.8, bottom: 0 },
    });

    const ema20Series = chart.addSeries(LineSeries, {
      color: T.ema20,
      lineWidth: 1,
      lineStyle: LineStyle.Dotted,
      priceLineVisible: false,
      lastValueVisible: false,
      title: 'EMA 20',
    });

    const ema50Series = chart.addSeries(LineSeries, {
      color: T.ema50,
      lineWidth: 1,
      lineStyle: LineStyle.Dotted,
      priceLineVisible: false,
      lastValueVisible: false,
      title: 'EMA 50',
    });

    candleSeriesRef.current = candleSeries;
    volumeSeriesRef.current = volumeSeries;
    ema20SeriesRef.current = ema20Series;
    ema50SeriesRef.current = ema50Series;
    markersRef.current = createSeriesMarkers(candleSeries, []);

    // Fresh price scale: auto-scale on, no inherited min/max from the old series.
    chart.priceScale('right').applyOptions({ autoScale: true });
  }, [instrumentKey, priceDecimals, selectedSymbol]);

  // 2. Fetch Base Historical (CLOSED) Candlesticks from FastAPI backend.
  // The snapshot's live_quote is only used to seed the forming bar immediately
  // after a history reload — never as a source for CLOSED candles.
  // Every request is raced against a 4s timeout and always resolves the view to
  // ready / empty / error — never an infinite spinner (US100 5m included).
  const loadChartData = useCallback(async () => {
    const requestSymbol = selectedSymbol;
    const tfQuery = resolveTimeframe(requestSymbol, selectedTimeframe);
    const requestKey = `${requestSymbol}:${tfQuery}`;

    // A request for a DIFFERENT instrument must never be skipped just because
    // the previous one is still in flight, or the new series stays blank.
    if (isLoadingHistoryRef.current && inflightKeyRef.current === requestKey) return;
    inflightKeyRef.current = requestKey;
    isLoadingHistoryRef.current = true;
    setLoadState((prev) => (prev === 'ready' ? prev : 'loading'));
    setLoadError(null);
    try {
      let rawCandles: any[] = [];
      let indData: any = null;
      let liqData: any = null;
      let structData: any = null;

      if (requestSymbol === 'US100') {
        const [candlesRes, quoteRes] = await Promise.allSettled([
          withTimeout(quantViewApi.getCandles('US100', tfQuery, 120), CHART_FETCH_TIMEOUT_MS),
          withTimeout(quantViewApi.getQuote('US100'), CHART_FETCH_TIMEOUT_MS),
        ]);
        if (candlesRes.status === 'fulfilled') rawCandles = candlesRes.value.data || [];
        if (
          quoteRes.status === 'fulfilled' &&
          selectedSymbolRef.current === requestSymbol &&
          isQuoteApplicable(quoteRes.value.data, requestSymbol)
        ) {
          liveQuoteRef.current = quoteRes.value.data;
        }
        setIndicatorData(null);
        setLiquidityZones(null);
        setStructureData(null);
      } else {
        try {
          // One cached round-trip instead of four parallel GETs.
          const snapRes = await withTimeout(
            quantViewApi.getDashboardSnapshot(requestSymbol, tfQuery),
            CHART_FETCH_TIMEOUT_MS,
          );
          rawCandles = snapRes.data.candles || [];
          const snapLiveQuote = snapRes.data.live_quote;
          if (
            selectedSymbolRef.current === requestSymbol &&
            isQuoteApplicable(snapLiveQuote, requestSymbol)
          ) {
            liveQuoteRef.current = snapLiveQuote;
          }
          indData = snapRes.data.indicators;
          liqData = snapRes.data.liquidity;
          structData = snapRes.data.structure;
        } catch {
          const [candlesRes, indRes, liqRes, structRes] = await Promise.allSettled([
            withTimeout(quantViewApi.getCandles(requestSymbol, tfQuery, 60), CHART_FETCH_TIMEOUT_MS),
            withTimeout(quantViewApi.getIndicators(requestSymbol, tfQuery), CHART_FETCH_TIMEOUT_MS),
            withTimeout(quantViewApi.getLiquidityZones(requestSymbol, tfQuery), CHART_FETCH_TIMEOUT_MS),
            withTimeout(quantViewApi.getStructure(requestSymbol, tfQuery), CHART_FETCH_TIMEOUT_MS),
          ]);
          if (candlesRes.status === 'fulfilled') rawCandles = candlesRes.value.data || [];
          if (indRes.status === 'fulfilled') indData = indRes.value.data;
          if (liqRes.status === 'fulfilled') liqData = liqRes.value.data;
          if (structRes.status === 'fulfilled') structData = structRes.value.data;
        }
      }

      if (selectedSymbolRef.current !== requestSymbol || instrumentKeyRef.current !== requestKey) {
        return;
      }

      if (rawCandles.length > 0) {

        const mapped: FormedCandle[] = rawCandles.map((c) => ({
          time: parseToUnixSeconds(c.timestamp),
          open: c.open,
          high: c.high,
          low: c.low,
          close: c.close,
          volume: c.volume || 0,
        }));

        const cleanCandles = deduplicateAndSortCandles(mapped);

        // Re-base only the newest bar onto the live quote when it strictly matches
        // requestSymbol and is non-stale.
        if (cleanCandles.length > 0 && isQuoteApplicable(liveQuoteRef.current, requestSymbol)) {
          const lastIndex = cleanCandles.length - 1;
          cleanCandles[lastIndex] = projectFormingQuote(
            cleanCandles[lastIndex],
            liveQuoteRef.current,
            requestSymbol
          );
        }

        // Compute EMAs
        const closes = cleanCandles.map((c) => c.close);
        const ema20Arr = computeEMAArray(closes, 20, priceDecimals);
        const ema50Arr = computeEMAArray(closes, 50, priceDecimals);
        cleanCandles.forEach((c, i) => {
          c.ema20 = ema20Arr[i];
          c.ema50 = ema50Arr[i];
        });

        // Set to state
        setCandles(cleanCandles);
        setIsRealData(true);
        setLoadState('ready');

        // Feed lightweight-charts, then explicitly re-fit BOTH axes: the price
        // scale must be recomputed from THIS instrument's data, never inherited.
        if (candleSeriesRef.current && volumeSeriesRef.current) {
          candleSeriesRef.current.setData(
            cleanCandles.map((c) => ({
              time: c.time,
              open: c.open,
              high: c.high,
              low: c.low,
              close: c.close,
            }))
          );

          volumeSeriesRef.current.setData(
            cleanCandles.map((c) => ({
              time: c.time,
              value: c.volume,
              color: c.close >= c.open ? T.volumeUp : T.volumeDown,
            }))
          );

          if (ema20SeriesRef.current && ema50SeriesRef.current) {
            ema20SeriesRef.current.setData(
              cleanCandles.map((c) => ({ time: c.time, value: c.ema20! }))
            );
            ema50SeriesRef.current.setData(
              cleanCandles.map((c) => ({ time: c.time, value: c.ema50! }))
            );
          }

          const chart = chartRef.current;
          if (chart) {
            // No manual setPriceRange anywhere — autoScale + fit is the only path.
            chart.priceScale('right').applyOptions({ autoScale: true });
            chart.timeScale().fitContent();
          }
        }
      } else {
        setCandles([]);
        setIsRealData(false);
        setLoadState('empty');
        chartRef.current?.priceScale('right').applyOptions({ autoScale: true });
      }

      if (indData) setIndicatorData(indData);
      if (liqData) setLiquidityZones(liqData);
      if (structData) setStructureData(structData);
    } catch (err: any) {
      console.warn('[TradingChart] Error loading candle data:', err);
      if (selectedSymbolRef.current === requestSymbol && instrumentKeyRef.current === requestKey) {
        setCandles([]);
        setIsRealData(false);
        setLoadState('error');
        setLoadError(err?.message || 'Chart data unavailable');
      }
    } finally {
      isLoadingHistoryRef.current = false;
      if (inflightKeyRef.current === requestKey) inflightKeyRef.current = null;
    }
  }, [selectedSymbol, selectedTimeframe, priceDecimals]);

  // Preferred forming source: this chart's 5s fast-quote tick, with the
  // dashboard's panel quote as a bootstrap fallback. Strictly symbol- and staleness-isolated.
  const activeQuote: BackendQuote | null = resolveActiveChartQuote(
    selectedSymbol,
    fastQuote,
    latestQuote
  );

  useEffect(() => {
    // Clear any previous instrument's quote immediately on symbol change and snap
    // to that instrument's primary (and only permitted) timeframe.
    setFastQuote(null);
    setLoadState('loading');
    liveQuoteRef.current = isQuoteApplicable(latestQuote, selectedSymbol) ? latestQuote : null;
    setSelectedTimeframe((prev) => resolveTimeframe(selectedSymbol, prev));
  }, [selectedSymbol]);

  useEffect(() => {
    liveQuoteRef.current = activeQuote;
  }, [activeQuote]);

  // Fast quote tick from the SAME endpoint/cache the left panel reads.
  const fetchFastQuote = useCallback(async () => {
    const requestSymbol = selectedSymbol;
    if (isFetchingQuoteRef.current) return;
    isFetchingQuoteRef.current = true;
    try {
      const res = await quantViewApi.getQuote(requestSymbol);
      const quote = res.data;
      if (
        selectedSymbolRef.current === requestSymbol &&
        isQuoteApplicable(quote, requestSymbol)
      ) {
        setFastQuote(quote);
      }
    } catch {
      // Keep the last good fast quote; the forming bar must never fall back to
      // the stale candle close.
    } finally {
      isFetchingQuoteRef.current = false;
    }
  }, [selectedSymbol]);

  const fetchOpenPositions = useCallback(async () => {
    if (isFetchingPositionsRef.current) return;
    isFetchingPositionsRef.current = true;
    try {
      const res = await quantViewApi.getPositions();
      setOpenPositions(Array.isArray(res.data) ? res.data : []);
    } catch {
      // Keep the last known ledger; never invent or resurrect an overlay.
    } finally {
      isFetchingPositionsRef.current = false;
    }
  }, []);

  // One poll loop, two refresh rates: every 5s the fast quote patches the
  // forming bar; every 6th tick (30s) the cached CLOSED history is refreshed.
  useEffect(() => {
    let historyTicks = 0;
    const tick = async () => {
      if (typeof document !== 'undefined' && document.visibilityState !== 'visible') return;
      await fetchFastQuote();
      await fetchOpenPositions();
      historyTicks += 1;
      if (historyTicks % 6 === 0) await loadChartData();
    };

    fetchFastQuote();
    fetchOpenPositions();
    loadChartData();

    const timer = setInterval(tick, 5000);
    const handleVisibility = () => {
      if (document.visibilityState === 'visible') {
        fetchFastQuote();
        fetchOpenPositions();
        loadChartData();
      }
    };
    document.addEventListener('visibilitychange', handleVisibility);

    return () => {
      clearInterval(timer);
      document.removeEventListener('visibilitychange', handleVisibility);
    };
  }, [fetchFastQuote, fetchOpenPositions, loadChartData]);

  // 3. Forming candle: driven by the fast quote tick (5s), never by the 30s
  // cached candle array. The cached bar only supplies open/volume/history.
  // - If the quote timestamp is within the current timeframe window, update
  //   the `close`, `high`, and `low` of the last bar to the live quote.
  // - Do not push a new candle until the window actually rolls over.
  useEffect(() => {
    if (!isQuoteApplicable(activeQuote, selectedSymbol)) return;
    if (normalizeChartSymbol(activeQuote.symbol) !== normalizeChartSymbol(selectedSymbol)) return;

    setCandles((prevCandles) => {
      if (prevCandles.length === 0) return prevCandles;

      const quotePrice = activeQuote.price;
      const quoteTimeSec = parseToUnixSeconds(
        activeQuote.timestamp || activeQuote.fetched_at || Date.now()
      );

      const windowSec = getTimeframeDurationSeconds(selectedTimeframe);
      const lastIndex = prevCandles.length - 1;
      const lastCandle = prevCandles[lastIndex];

      // Check whether the quote timestamp is within the current window
      // For 1m: Math.floor(quoteTimeSec / 60) <= Math.floor(lastCandle.time / 60)
      const isWithinWindow =
        windowSec === 60
          ? Math.floor(quoteTimeSec / 60) <= Math.floor(lastCandle.time / 60)
          : quoteTimeSec < lastCandle.time + windowSec;

      if (isWithinWindow) {
        // Update forming candle
        const updatedHigh = Math.max(lastCandle.high, quotePrice);
        const updatedLow = Math.min(lastCandle.low, quotePrice);
        const updatedClose = quotePrice;

        const updatedCandle: FormedCandle = {
          ...lastCandle,
          high: updatedHigh,
          low: updatedLow,
          close: updatedClose,
        };

        // Real-time tick into TradingView Candlestick series
        candleSeriesRef.current?.update({
          time: updatedCandle.time,
          open: updatedCandle.open,
          high: updatedHigh,
          low: updatedLow,
          close: updatedClose,
        });

        // Fast update EMA on forming candle
        if (showEMA && lastCandle.ema20 && lastCandle.ema50) {
          const k20 = 2 / 21;
          const k50 = 2 / 51;
          const newEma20 = Number((updatedClose * k20 + lastCandle.ema20 * (1 - k20)).toFixed(2));
          const newEma50 = Number((updatedClose * k50 + lastCandle.ema50 * (1 - k50)).toFixed(2));
          updatedCandle.ema20 = newEma20;
          updatedCandle.ema50 = newEma50;
          ema20SeriesRef.current?.update({ time: updatedCandle.time, value: newEma20 });
          ema50SeriesRef.current?.update({ time: updatedCandle.time, value: newEma50 });
        }

        const next = [...prevCandles];
        next[lastIndex] = updatedCandle;
        return next;
      } else {
        // Minute / Window has rolled over!
        const newCandleTime = (Math.floor(quoteTimeSec / windowSec) * windowSec) as UTCTimestamp;

        // Ensure strictly ascending timestamp
        if (newCandleTime <= lastCandle.time) {
          return prevCandles;
        }

        const newCandle: FormedCandle = {
          time: newCandleTime,
          open: quotePrice,
          high: quotePrice,
          low: quotePrice,
          close: quotePrice,
          volume: 0,
          ema20: lastCandle.ema20 ?? quotePrice,
          ema50: lastCandle.ema50 ?? quotePrice,
        };

        // Push new candle bar to TradingView chart
        candleSeriesRef.current?.update({
          time: newCandle.time,
          open: newCandle.open,
          high: newCandle.high,
          low: newCandle.low,
          close: newCandle.close,
        });

        volumeSeriesRef.current?.update({
          time: newCandle.time,
          value: 0,
          color: 'rgba(0, 230, 118, 0.35)',
        });

        if (showEMA && newCandle.ema20 && newCandle.ema50) {
          ema20SeriesRef.current?.update({ time: newCandle.time, value: newCandle.ema20 });
          ema50SeriesRef.current?.update({ time: newCandle.time, value: newCandle.ema50 });
        }

        return [...prevCandles, newCandle];
      }
    });
  }, [activeQuote, selectedSymbol, selectedTimeframe, showEMA]);

  // 4. Trade overlay price lines. An open position is authoritative; when none
  // exists the active signal previews its levels as lighter dotted guides.
  // Every tracked price line is removed when neither source applies.
  useEffect(() => {
    if (!candleSeriesRef.current) return;
    const series = candleSeriesRef.current;

    // Always clear first, including the no-setup case.
    smcLinesRef.current.forEach((line) => {
      try {
        series.removePriceLine(line);
      } catch {}
    });
    smcLinesRef.current = [];

    const isLive = !!activePosition;
    const levels = activePosition
      ? {
          entry: activePosition.entry_price,
          sl: activePosition.stop_loss,
          tp: activePosition.take_profit_1,
          tp1: activePosition.take_profit_2,
        }
      : activeSignal && activeSignal.hasActiveSignal
        ? {
            entry: activeSignal.entryPrice,
            sl: activeSignal.stopLoss,
            tp: activeSignal.takeProfit1,
            tp1: activeSignal.takeProfit2,
          }
        : null;

    if (!levels) return;

    const draw = (price: number | null | undefined, color: string, prefix: string) => {
      if (typeof price !== 'number' || price <= 0) return;
      smcLinesRef.current.push(
        series.createPriceLine({
          price,
          color,
          lineWidth: isLive ? 1 : 1,
          lineStyle: isLive ? LineStyle.Dashed : LineStyle.Dotted,
          axisLabelVisible: true,
          title: `${prefix} ${formatPrice(selectedSymbol, price)}`,
        }),
      );
    };

    draw(levels.entry, T.entry, 'ENTRY');
    draw(levels.sl, T.sl, 'SL');
    draw(levels.tp, T.tp, 'TP');
    draw(levels.tp1, T.tp, 'TP1');
  }, [activePosition, activeSignal, selectedSymbol, candles]);

  // 4b. Signal markers at the signal candle — LONG up / SHORT down, tooltip
  // carries strategy + confluence score. Historical signals only.
  useEffect(() => {
    if (!markersRef.current) return;

    const markers: SeriesMarker<UTCTimestamp>[] = [];
    const strategy = selectedSymbol === 'US100' ? 'ORB' : 'SMC';

    (signals || [])
      .filter(
        (s) =>
          s.symbol === selectedSymbol &&
          (s.direction === 'BUY' || s.direction === 'SELL') &&
          s.timeframe,
      )
      .slice(-12)
      .forEach((sig) => {
        const time = matchSignalCandleTime(sig.timestamp, candles);
        if (time == null) return;
        const isLong = sig.direction === 'BUY';
        markers.push({
          time: time as UTCTimestamp,
          position: isLong ? 'belowBar' : 'aboveBar',
          color: isLong ? T.profit : T.loss,
          shape: isLong ? 'arrowUp' : 'arrowDown',
          text: `${strategy} ${sig.confluenceScore}/100`,
        });
      });

    markersRef.current.setMarkers(markers);
  }, [signals, selectedSymbol, candles]);

  // 5. Support / Resistance Levels on Chart
  useEffect(() => {
    if (!candleSeriesRef.current) return;
    const series = candleSeriesRef.current;

    srLinesRef.current.forEach((line) => {
      try {
        series.removePriceLine(line);
      } catch {}
    });
    srLinesRef.current = [];

    if (showSR && liquidityZones?.sr_zones) {
      liquidityZones.sr_zones.slice(0, 4).forEach((zone) => {
        const isSupport = zone.zone_type === 'SUPPORT';
        const avgPrice = (zone.price_low + zone.price_high) / 2;
        const srLine = series.createPriceLine({
          price: avgPrice,
          color: isSupport ? T.support : T.resistance,
          lineWidth: 1,
          lineStyle: LineStyle.Dotted,
          axisLabelVisible: true,
          title: `${isSupport ? 'SUPP' : 'RES'} ${formatPrice(selectedSymbol, avgPrice)}`,
        });
        srLinesRef.current.push(srLine);
      });
    }
  }, [showSR, liquidityZones, candles]);

  // 6. Toggle EMA Visibility
  useEffect(() => {
    ema20SeriesRef.current?.applyOptions({ visible: showEMA });
    ema50SeriesRef.current?.applyOptions({ visible: showEMA });
  }, [showEMA]);

  // 7. Market-closed gate. A weekend (UTC) or a last candle older than 24h
  // means the venue is shut and the flat/scrunched bars are not real price
  // action. The clock tick lets the overlay clear itself the moment Monday
  // arrives without waiting for a data refresh.
  const [clockTick, setClockTick] = useState<number>(() => Date.now());
  useEffect(() => {
    const id = setInterval(() => setClockTick(Date.now()), 60_000);
    return () => clearInterval(id);
  }, []);

  const isMarketClosed = useMemo(() => {
    const dayUtc = new Date(clockTick).getUTCDay();
    if (dayUtc === 0 || dayUtc === 6) return true;
    const latestCandle = candles.length > 0 ? candles[candles.length - 1] : null;
    if (!latestCandle) return false;
    return clockTick - latestCandle.time * 1000 > 24 * 60 * 60 * 1000;
  }, [clockTick, candles]);

  // Current active display candle (either hovered or last forming candle)
  const lastCandle = candles.length > 0 ? candles[candles.length - 1] : null;
  const displayCandle = hoveredCandle || lastCandle;
  const isDisplayGreen = displayCandle ? displayCandle.close >= displayCandle.open : true;

  // Badge and legend follow the open-position ledger; signal props only supply
  // preview price lines and historical markers.

  return (
    <div className="relative min-w-0 w-full overflow-hidden p-3.5 sm:p-5 space-y-3 font-sans">
      {/* Chart Top Header & Toolbar: Fluid Wrapping & Horizontally Scrollable Controls on Mobile */}
      <div className="flex flex-col lg:flex-row lg:items-center lg:justify-between gap-3 pb-2.5 border-b border-[#1d2230]">
        <div className="flex items-center gap-2 sm:gap-2.5 flex-wrap min-w-0">
          {/* Symbol Select Buttons */}
          <div className="flex items-center p-0.5 rounded-lg bg-[#0a0b10] border border-[#1d2230] shrink-0">
            {(['XAU/USD', 'US100'] as PairSymbol[]).map((sym) => {
              const isOrb = sym === 'US100';
              return (
                <button
                  key={sym}
                  onClick={() => {
                    onSymbolChange(sym);
                    setSelectedTimeframe((prev) => resolveTimeframe(sym, prev));
                  }}
                  className={`min-h-[44px] sm:min-h-[32px] md:min-h-0 px-2.5 py-1 text-xs font-bold rounded flex items-center justify-center gap-1.5 transition-colors cursor-pointer touch-manipulation ${
                    selectedSymbol === sym
                      ? isOrb
                        ? 'bg-[#161922] text-blue-300 border border-blue-500/40'
                        : 'bg-[#161922] text-[#00e676] border border-[#1d2230]'
                      : 'text-slate-400 hover:text-slate-200'
                  }`}
                >
                  <span>{sym}</span>
                </button>
              );
            })}
          </div>

          {/* Timeframe gate — only timeframes the instrument's table actually has */}
          <div className="flex items-center p-0.5 rounded-lg bg-[#0a0b10] border border-[#1d2230] overflow-x-auto max-w-full snap-x scrollbar-none touch-pan-x">
            {INSTRUMENT_TIMEFRAMES[selectedSymbol].allowed.map((tf) => (
              <button
                key={tf}
                onClick={() => setSelectedTimeframe(tf)}
                className={`min-h-[44px] sm:min-h-[32px] md:min-h-0 min-w-[38px] sm:min-w-0 snap-start px-2.5 py-1 text-xs font-semibold rounded flex items-center justify-center transition-colors cursor-pointer touch-manipulation shrink-0 ${
                  resolvedTimeframe === tf
                    ? 'bg-[#171126] text-neon-lavender border border-neon-lavender/30'
                    : 'text-slate-500 hover:text-slate-300'
                }`}
              >
                {timeframeLabel(tf)}
              </button>
            ))}
          </div>

          {/* Trade overlay badge: only while an open position exists */}
          {activePosition && (
            <div className="flex items-center gap-1.5 px-2 py-1 rounded bg-zinc-950 border border-cyan-500/30 text-[10px] shrink-0">
              <span className="w-1.5 h-1.5 rounded-full bg-cyan-400 animate-ping" />
              <span className="text-cyan-300 font-bold">
                {activePosition.direction} OVERLAY ACTIVE
              </span>
              <span className="text-zinc-500 hidden sm:inline">
                ({activePosition.take_profit_1 && activePosition.take_profit_1 > 0
                  ? `TP1: ${formatPrice(selectedSymbol, activePosition.take_profit_1)}`
                  : 'EOD 15:55 ET'})
              </span>
            </div>
          )}
        </div>

        {/* Indicators Overlay Toggle & Data Source Badge: Stack / Wrap Gracefully */}
        <div className="flex items-center gap-1.5 sm:gap-2 flex-wrap w-full lg:w-auto justify-start lg:justify-end">
          <span
            className={`px-2 py-1 rounded text-[10px] font-bold border flex items-center gap-1 shrink-0 ${
              isRealData
                ? 'bg-profit/10 text-profit-bright border-profit/30'
                : 'bg-zinc-800 text-zinc-400 border-zinc-700'
            }`}
          >
            <span className="w-1.5 h-1.5 rounded-full bg-profit animate-pulse" />
            <span className="hidden xs:inline">{isRealData ? 'LIGHTWEIGHT CHARTS' : 'AWAITING DATA'}</span>
            <span className="xs:hidden">{isRealData ? 'CHART' : 'WAITING'}</span>
          </span>

          <button
            onClick={() => setShowEMA(!showEMA)}
            className={`min-h-[44px] md:min-h-0 px-2.5 sm:px-3 py-1.5 sm:py-1 rounded-lg text-xs font-medium border transition-colors flex items-center gap-1.5 cursor-pointer touch-manipulation ${
              showEMA
                ? 'bg-neon-violet/15 text-neon-lavender border-neon-lavender/30'
                : 'bg-[#0a0b10] text-slate-500 border-[#1d2230]'
            }`}
          >
            <Layers className="w-3.5 h-3.5 text-neon-lavender" />
            <span>EMA 20/50</span>
          </button>

          <button
            onClick={() => setShowSR(!showSR)}
            className={`min-h-[44px] md:min-h-0 px-2.5 sm:px-3 py-1.5 sm:py-1 rounded-lg text-xs font-medium border transition-colors flex items-center gap-1.5 cursor-pointer touch-manipulation ${
              showSR
                ? 'bg-neon-violet/15 text-neon-lavender border-neon-lavender/30'
                : 'bg-[#0a0b10] text-slate-500 border-[#1d2230]'
            }`}
          >
            <Layers className="w-3.5 h-3.5 text-neon-lavender" />
            <span>S/R {liquidityZones?.sr_zones?.length ? `(${liquidityZones.sr_zones.length})` : ''}</span>
          </button>

          <button
            onClick={loadChartData}
            title="Reload Chart Data"
            aria-label="Reload chart data"
            className="min-h-[44px] min-w-[44px] md:min-h-0 md:min-w-0 flex items-center justify-center p-2 md:p-1 rounded-lg bg-[#0a0b10] hover:bg-zinc-800 text-slate-400 hover:text-white border border-[#1d2230] transition-colors cursor-pointer touch-manipulation shrink-0"
          >
            <RefreshCw className="w-3.5 h-3.5" />
          </button>
        </div>
      </div>

      {/* Technical Indicators & Macro Bias Bar */}
      {indicatorData && (
        <div className="flex items-center justify-between gap-x-4 gap-y-2 text-[11px] px-2.5 py-1 rounded bg-[#0a0b10] border border-[#1d2230] flex-wrap tabular-nums">
          <div className="flex items-center gap-x-4 gap-y-2 flex-wrap">
            {/* RSI */}
            <div className="flex items-center gap-1">
              <span className="text-slate-500">RSI (14):</span>
              <span
                className={`font-bold tabular-nums ${
                  (indicatorData.rsi?.rsi_value || 50) > 70
                    ? 'text-loss'
                    : (indicatorData.rsi?.rsi_value || 50) < 30
                    ? 'text-profit'
                    : 'text-neon-lavender'
                }`}
              >
                {indicatorData.rsi?.rsi_value?.toFixed(1) || '--'}
              </span>
              <span className="text-slate-500 text-[10px]">
                ({indicatorData.rsi?.condition || 'NEUTRAL'})
              </span>
            </div>

            {/* ATR */}
            <div className="flex items-center gap-1">
              <span className="text-slate-500">ATR:</span>
              <span className="text-slate-200 font-bold tabular-nums">
                {indicatorData.atr?.atr_pips ? `${indicatorData.atr.atr_pips.toFixed(1)}p` : '--'}
              </span>
              <span className="text-slate-500 text-[10px]">
                ({indicatorData.atr?.volatility_state || 'NORMAL'})
              </span>
            </div>

            {/* EMA Trend */}
            <div className="flex items-center gap-1">
              <span className="text-slate-500">EMA Trend:</span>
              <span
                className={`font-bold ${
                  indicatorData.ema?.ema_trend?.includes('BULLISH')
                    ? 'text-profit'
                    : indicatorData.ema?.ema_trend?.includes('BEARISH')
                    ? 'text-loss'
                    : 'text-slate-300'
                }`}
              >
                {indicatorData.ema?.ema_trend || 'NEUTRAL'}
              </span>
            </div>

            {/* Key Support & Resistance */}
            {structureData && (
              <div className="hidden lg:flex items-center gap-3 text-slate-400 tabular-nums">
                {structureData.key_support && (
                  <span>
                    Supp: <strong className="text-profit">{formatPrice(selectedSymbol, structureData.key_support)}</strong>
                  </span>
                )}
                {structureData.key_resistance && (
                  <span>
                    Res: <strong className="text-loss">{formatPrice(selectedSymbol, structureData.key_resistance)}</strong>
                  </span>
                )}
              </div>
            )}
          </div>

          {/* Confluence Bias */}
          <div className="flex items-center gap-1.5">
            <span className="text-slate-500">Bias:</span>
            <span
              className={`px-1.5 py-0.5 rounded text-[10px] font-bold border tabular-nums ${
                indicatorData.confluence_bias?.includes('BULLISH')
                  ? 'bg-profit/10 text-profit border-profit/30'
                  : indicatorData.confluence_bias?.includes('BEARISH')
                  ? 'bg-loss/10 text-loss border-loss/30'
                  : 'bg-slate-800 text-slate-300 border-slate-700'
              }`}
            >
              {indicatorData.confluence_bias} ({indicatorData.confluence_score > 0 ? '+' : ''}
              {indicatorData.confluence_score.toFixed(0)})
            </span>
          </div>
        </div>
      )}

      {/* Crosshair readout — OHLCV + live RSI / ATR / bias, tabular figures */}
      <div className="flex items-center justify-between gap-3 text-xs md:text-[11px] px-2.5 py-1.5 rounded-xl bg-white/[0.03] border border-white/10 overflow-x-auto font-mono tabular-nums">
        <div className="flex items-center gap-3.5 whitespace-nowrap">
          <span>
            <span className="hidden md:inline">O: </span>
            <strong className="text-slate-200">{displayCandle ? formatPrice(selectedSymbol, displayCandle.open) : '--'}</strong>
          </span>
          <span>
            <span className="hidden md:inline">H: </span>
            <strong className="text-profit">{displayCandle ? formatPrice(selectedSymbol, displayCandle.high) : '--'}</strong>
          </span>
          <span>
            <span className="hidden md:inline">L: </span>
            <strong className="text-loss">{displayCandle ? formatPrice(selectedSymbol, displayCandle.low) : '--'}</strong>
          </span>
          <span>
            <span className="hidden md:inline">C: </span>
            <strong className={isDisplayGreen ? 'text-profit' : 'text-loss'}>
              {displayCandle ? formatPrice(selectedSymbol, displayCandle.close) : '--'}
            </strong>
          </span>
          {displayCandle?.volume != null && displayCandle.volume > 0 && (
            <span>
              <span className="hidden md:inline">Vol: </span>
              <strong className="text-slate-200">{displayCandle.volume.toLocaleString()}</strong>
            </span>
          )}

          {indicatorData && (
            <>
              <span className="text-slate-500">
                RSI <strong className="text-slate-200">{indicatorData.rsi?.rsi_value?.toFixed(1) || '--'}</strong>
              </span>
              <span className="text-slate-500">
                ATR <strong className="text-slate-200">{indicatorData.atr?.atr_pips?.toFixed(1) || '--'}</strong>
              </span>
              <span className="text-slate-500">
                BIAS <strong className="text-neon-lavender">{indicatorData.confluence_bias || '--'}</strong>
              </span>
            </>
          )}
        </div>

        <div className="hidden sm:flex items-center gap-2 text-[10px] text-slate-500 shrink-0">
          <span className="flex items-center gap-1 text-neon-lavender">
            <span className="w-1.5 h-1.5 rounded-full bg-neon-lavender animate-pulse" />
            <span>{hoveredCandle ? 'Crosshair locked' : 'Forming candle (5s tick)'}</span>
          </span>
        </div>
      </div>

      {/* Lightweight Charts viewport */}
      <div
        className="relative w-full h-[400px] md:h-[500px] lg:h-[600px] min-w-0 rounded-xl border overflow-hidden shadow-inner touch-manipulation"
        style={{ backgroundColor: T.background, borderColor: T.border }}
      >
        {candles.length === 0 && loadState === 'loading' && (
          <div className="absolute inset-0 z-20 flex flex-col items-center justify-center bg-[#080711]/80 text-ink-muted font-mono text-xs">
            <Activity className="w-6 h-6 animate-pulse text-neon-lavender mb-2" />
            <span>Loading {timeframeLabel(resolvedTimeframe)} candles…</span>
            <span className="mt-1 text-[10px] text-ink-faint">4s request timeout</span>
          </div>
        )}

        {candles.length === 0 && loadState === 'empty' && (
          <div className="absolute inset-0 z-20 flex flex-col items-center justify-center gap-2 bg-[#080711]/85 px-6 text-center font-mono text-xs text-ink-muted">
            <CandlestickChart className="w-6 h-6 text-neon-lavender/60" />
            <span className="font-semibold text-ink">
              No {timeframeLabel(resolvedTimeframe)} candles for {selectedSymbol} yet
            </span>
            <span className="max-w-xs text-[10px] text-ink-faint">
              {selectedSymbol === 'US100'
                ? 'US100 only publishes 5m bars during the New York session.'
                : 'The engine has no closed bars for this timeframe yet.'}
            </span>
            <button
              onClick={loadChartData}
              className="mt-1 rounded-lg border border-white/[0.08] bg-white/[0.04] px-3 py-1.5 text-[11px] text-ink-secondary hover:text-ink"
            >
              Retry
            </button>
          </div>
        )}

        {candles.length === 0 && loadState === 'error' && (
          <div className="absolute inset-0 z-20 flex flex-col items-center justify-center gap-2 bg-[#080711]/85 px-6 text-center font-mono text-xs text-ink-muted">
            <AlertTriangle className="w-6 h-6 text-loss" />
            <span className="font-semibold text-ink">Chart data unavailable</span>
            <span className="max-w-xs text-[10px] text-ink-faint">{loadError}</span>
            <button
              onClick={loadChartData}
              className="mt-1 rounded-lg border border-loss/30 bg-loss/10 px-3 py-1.5 text-[11px] text-loss-bright hover:bg-loss/20"
            >
              Retry
            </button>
          </div>
        )}

        <div ref={chartContainerRef} className="w-full h-full" />

        {isMarketClosed && (
          <div
            role="status"
            className="absolute inset-0 z-30 flex items-center justify-center bg-[#080711]/45 backdrop-blur-[3px] p-4"
          >
            <div className="flex max-w-xs flex-col items-center gap-3 rounded-2xl border border-neon-lavender/25 bg-[#171126]/70 px-8 py-7 text-center shadow-[0_20px_60px_-20px_rgba(124,58,237,0.55)] backdrop-blur-xl">
              <span className="flex h-11 w-11 items-center justify-center rounded-full border border-neon-lavender/30 bg-neon-violet/15">
                <Moon className="h-5 w-5 text-neon-lavender" />
              </span>
              <div className="space-y-1">
                <h3 className="text-sm font-semibold tracking-tight text-ink">Market Closed</h3>
                <p className="text-[11px] leading-relaxed text-ink-muted">
                  The markets are resting. See you Monday.
                </p>
              </div>
            </div>
          </div>
        )}
      </div>

      {/* Overlay key */}
      <div className="flex items-center justify-between text-[10px] font-mono text-slate-400 pt-0.5 flex-wrap gap-2">
        <div className="flex items-center gap-3.5 flex-wrap">
          <span className="flex items-center gap-1.5">
            <span className="w-2 h-2 rounded-xs bg-profit inline-block" />
            Bullish
          </span>
          <span className="flex items-center gap-1.5">
            <span className="w-2 h-2 rounded-xs bg-loss inline-block" />
            Bearish
          </span>
          {showEMA && (
            <>
              <span className="flex items-center gap-1 text-neon-violet">
                <span className="w-2.5 h-0.5 border-t border-dotted border-neon-violet inline-block" /> EMA 20
              </span>
              <span className="flex items-center gap-1 text-neon-lavender">
                <span className="w-2.5 h-0.5 border-t border-dotted border-neon-lavender inline-block" /> EMA 50
              </span>
            </>
          )}
          {activePosition && (
            <>
              <span className="flex items-center gap-1 text-neon-lavender">
                <span className="w-2.5 h-0.5 border-t border-dashed border-neon-lavender inline-block" /> Entry
              </span>
              <span className="flex items-center gap-1 text-loss">
                <span className="w-2.5 h-0.5 border-t border-dashed border-loss inline-block" /> Stop Loss
              </span>
              <span className="flex items-center gap-1 text-profit">
                <span className="w-2.5 h-0.5 border-t border-dashed border-profit inline-block" /> Take Profit
              </span>
            </>
          )}
          {showSR && (
            <span className="flex items-center gap-1 text-neon-lavender">
              <span className="w-2 h-0.5 border-t border-dotted border-neon-lavender inline-block" /> S/R Levels
            </span>
          )}
        </div>

        <div className="flex items-center gap-2 text-zinc-500 text-[10px]">
          <span>lightweight-charts v5</span>
          <span>•</span>
          <span>engine candles</span>
        </div>
      </div>
    </div>
  );
};
