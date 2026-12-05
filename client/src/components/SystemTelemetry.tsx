import React, { useState, useEffect } from 'react';
import {
  Activity,
  Radio,
  Clock,
  ShieldCheck,
  ShieldAlert,
  Cpu,
  Server,
} from 'lucide-react';
import { AccountSummary, RiskStatus } from '../types';
import { BackendQuote, BackendScannerStatus } from '../services/api';

interface SystemTelemetryProps {
  account: AccountSummary;
  quote: BackendQuote | null;
  scannerStatus: BackendScannerStatus | null;
  riskStatus?: RiskStatus;
  isApiConnected?: boolean;
}

/**
 * Bottom status strip. Every value shown here comes from the atomic dashboard
 * snapshot (connection, latency, quote, scanner, risk). No synthesized metrics.
 */
export const SystemTelemetry: React.FC<SystemTelemetryProps> = ({
  account,
  quote,
  scannerStatus,
  riskStatus,
  isApiConnected = true,
}) => {
  // Ticking clock so quote age stays honest between polls.
  const [now, setNow] = useState<number>(Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);

  const quoteFetchedAt = quote?.fetched_at
    ? new Date(quote.fetched_at).getTime()
    : quote?.timestamp
    ? new Date(quote.timestamp).getTime()
    : null;
  const quoteAgeSeconds = quoteFetchedAt !== null
    ? Math.max(0, (now - quoteFetchedAt) / 1000)
    : null;
  const quoteIsStale = quote?.is_stale === true;

  const providerLabel = quote?.provider === 'twelvedata'
    ? 'Twelve Data'
    : quote?.provider === 'mock'
      ? 'Mock provider'
      : quote?.provider || '—';

  const latency = account.latencyMs || 0;
  const latencyTone =
    latency < 120 ? 'text-profit-bright' : latency < 400 ? 'text-amber-300' : 'text-loss-bright';

  const isScannerRunning = scannerStatus?.is_running ?? false;
  const isScannerEnabled = scannerStatus?.is_enabled ?? false;
  const intervalMin = scannerStatus?.interval_minutes;

  const isBlackout = riskStatus?.isBlackout === true;

  return (
    <div className="w-full min-w-0 p-3.5 sm:p-4">
      <div className="mb-2.5 flex items-center justify-between gap-2 border-b border-white/[0.06] pb-2">
        <span className="flex items-center gap-1.5 font-mono text-[10px] font-semibold uppercase tracking-micro text-ink-muted">
          <Cpu className="h-3 w-3 text-ink-faint" />
          System status
        </span>
        <span className="font-mono text-[10px] text-ink-faint">
          XAU/USD &bull; Long-only
        </span>
      </div>

      <div className="grid grid-cols-2 gap-2 font-mono text-[11px] sm:grid-cols-4">
        {/* Connection + API latency */}
        <div className="min-w-0 rounded-lg border border-white/[0.07] bg-void/70 px-2.5 py-2">
          <div className="flex items-center justify-between gap-1.5 pb-1 text-[9px] uppercase tracking-wider text-ink-muted">
            <span className="flex items-center gap-1">
              <Server className="h-2.5 w-2.5 text-ink-faint" />
              API link
            </span>
            <span className={`h-1.5 w-1.5 rounded-full ${isApiConnected ? 'animate-pulse bg-profit' : 'bg-amber-400'}`} />
          </div>
          <div className="flex items-baseline gap-1.5">
            <span className={`font-semibold ${isApiConnected ? 'text-profit-bright' : 'text-amber-300'}`}>
              {isApiConnected ? 'CONNECTED' : 'OFFLINE'}
            </span>
            {isApiConnected && (
              <span className={`text-[10px] ${latencyTone}`}>{latency}ms</span>
            )}
          </div>
        </div>

        {/* Quote feed + freshness */}
        <div className="min-w-0 rounded-lg border border-white/[0.07] bg-void/70 px-2.5 py-2">
          <div className="flex items-center justify-between gap-1.5 pb-1 text-[9px] uppercase tracking-wider text-ink-muted">
            <span className="flex items-center gap-1">
              <Radio className="h-2.5 w-2.5 text-ink-faint" />
              Quote feed
            </span>
            <span className={`rounded border px-1 text-[9px] font-bold ${
              quoteIsStale
                ? 'border-loss/30 bg-loss/10 text-loss-bright'
                : 'border-profit/30 bg-profit/10 text-profit-bright'
            }`}>
              {quoteIsStale ? 'STALE' : 'FRESH'}
            </span>
          </div>
          <div className="flex items-baseline justify-between gap-1.5">
            <span className="truncate text-ink-secondary">{providerLabel}</span>
            <span className="shrink-0 text-[10px] text-ink-faint">
              {quoteAgeSeconds !== null ? `${quoteAgeSeconds.toFixed(0)}s` : '—'}
            </span>
          </div>
        </div>

        {/* Scanner cadence */}
        <div className="min-w-0 rounded-lg border border-white/[0.07] bg-void/70 px-2.5 py-2">
          <div className="flex items-center justify-between gap-1.5 pb-1 text-[9px] uppercase tracking-wider text-ink-muted">
            <span className="flex items-center gap-1">
              <Activity className="h-2.5 w-2.5 text-ink-faint" />
              Scanner
            </span>
            <span className={`rounded border px-1 text-[9px] font-bold ${
              isScannerRunning
                ? 'border-neon-lavender/30 bg-neon-violet/15 text-neon-lavender'
                : isScannerEnabled
                  ? 'border-profit/30 bg-profit/10 text-profit-bright'
                  : 'border-white/10 bg-white/[0.04] text-ink-faint'
            }`}>
              {isScannerRunning ? 'RUNNING' : isScannerEnabled ? 'ARMED' : 'IDLE'}
            </span>
          </div>
          <div className="flex items-baseline justify-between gap-1.5">
            <span className="text-ink-secondary">
              {intervalMin != null ? `${intervalMin}m cadence` : '—'}
            </span>
            <span className="shrink-0 text-[10px] text-ink-faint">
              {scannerStatus?.last_scan_at
                ? new Date(scannerStatus.last_scan_at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) + ' UTC'
                : 'standby'}
            </span>
          </div>
        </div>

        {/* Risk firewall */}
        <div className="min-w-0 rounded-lg border border-white/[0.07] bg-void/70 px-2.5 py-2">
          <div className="flex items-center justify-between gap-1.5 pb-1 text-[9px] uppercase tracking-wider text-ink-muted">
            <span className="flex items-center gap-1">
              {isBlackout
                ? <ShieldAlert className="h-2.5 w-2.5 text-loss" />
                : <ShieldCheck className="h-2.5 w-2.5 text-ink-faint" />}
              Risk firewall
            </span>
            <span className="text-[9px] text-ink-faint">
              <Clock className="mr-0.5 inline h-2.5 w-2.5" />
              {account.activePositionsCount} open
            </span>
          </div>
          <div
            className={`truncate font-semibold ${isBlackout ? 'text-loss-bright' : 'text-profit-bright'}`}
            title={riskStatus?.statusText || undefined}
          >
            {isBlackout
              ? `BLACKOUT${riskStatus?.minutesRemaining ? ` · ${riskStatus.minutesRemaining}m` : ''}`
              : 'CLEAR'}
          </div>
        </div>
      </div>
    </div>
  );
};
