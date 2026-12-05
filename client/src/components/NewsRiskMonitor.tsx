import React from 'react';
import { ShieldAlert, ShieldCheck } from 'lucide-react';
import { NewsEvent, RiskStatus } from '../types';
import { AppConfig } from '../services/api';

interface NewsRiskMonitorProps {
  news: NewsEvent[];
  riskStatus: RiskStatus;
  appConfig?: AppConfig | null;
  isLoading?: boolean;
  isSyncingCalendar?: boolean;
  onToggleBlackout: () => void;
  onSyncCalendar?: () => void;
}

export const NewsRiskMonitor: React.FC<NewsRiskMonitorProps> = ({
  news,
  riskStatus,
  appConfig,
  isLoading = false,
  isSyncingCalendar = false,
  onToggleBlackout,
  onSyncCalendar,
}) => {
  return (
    <div className="space-y-4 font-mono w-full min-w-0">
      {/* Risk Status Banner */}
      <div
        className={`rounded-lg p-4 border transition-colors ${
          riskStatus.isBlackout
            ? 'bg-[#181116] border-[#ff3366]/40 text-slate-200'
            : 'bg-[#111614] border-[#00e676]/30 text-slate-200'
        }`}
      >
        <div className="flex flex-col md:flex-row md:items-center md:justify-between gap-3">
          <div className="flex items-center gap-3">
            <div
              className={`p-2 rounded shrink-0 ${
                riskStatus.isBlackout
                  ? 'bg-[#ff3366]/15 text-[#ff3366]'
                  : 'bg-[#00e676]/10 text-[#00e676]'
              }`}
            >
              {riskStatus.isBlackout ? (
                <ShieldAlert className="w-5 h-5" />
              ) : (
                <ShieldCheck className="w-5 h-5" />
              )}
            </div>

            <div className="space-y-0.5">
              <div className="flex items-center gap-2 flex-wrap">
                <span
                  className={`text-[10px] font-bold px-2 py-0.5 rounded uppercase tracking-wider border ${
                    riskStatus.isBlackout
                      ? 'bg-[#ff3366]/20 text-[#ff3366] border-[#ff3366]/40'
                      : 'bg-[#00e676]/10 text-[#00e676] border-[#00e676]/30'
                  }`}
                >
                  {riskStatus.isBlackout ? '● BLACKOUT ACTIVE' : '○ SAFE TO TRADE'}
                </span>
                <span className="text-[11px] text-slate-400">
                  Risk Per Order:{' '}
                  {appConfig ? (
                    <strong className="text-white">{appConfig.risk_per_order_pct}%</strong>
                  ) : (
                    <span className="inline-block min-w-[2.5rem] animate-pulse rounded bg-white/10 align-middle" aria-busy="true" aria-label="Loading risk per order" />
                  )}
                </span>
                <span className="text-slate-600 hidden sm:inline">|</span>
                <span className="text-[10px] text-slate-500 hidden sm:inline">
                  Buffer: -30m / +15m Red Folder
                </span>
              </div>

              <div className="text-xs font-semibold text-white pt-0.5">
                {riskStatus.isBlackout
                  ? 'Automated Order Flow Suspended (High-Impact Macro Event)'
                  : 'Institutional Flow Normal — All Systems Operating Safely'}
              </div>

              <p className="text-[11px] text-slate-400 italic">
                {riskStatus.activeEvent || 'No high-impact economic releases scheduled within the risk buffer window.'}
              </p>
            </div>
          </div>

          {/* Quick Simulation / Test Toggle */}
          <div className="flex items-center gap-2 shrink-0">
            <button
              onClick={onToggleBlackout}
              className={`px-3 py-1.5 rounded text-xs font-semibold border transition-colors cursor-pointer ${
                riskStatus.isBlackout
                  ? 'bg-[#161922] text-slate-300 hover:text-white border-[#1d2230]'
                  : 'bg-[#ff3366]/15 text-[#ff3366] border-[#ff3366]/30 hover:bg-[#ff3366]/25'
              }`}
            >
              {riskStatus.isBlackout ? 'Deactivate Blackout' : 'Test Blackout'}
            </button>
          </div>
        </div>
      </div>

    </div>
  );
};
