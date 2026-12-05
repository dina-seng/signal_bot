import React from 'react';
import { ArrowUpRight, ArrowDownRight, LucideIcon } from 'lucide-react';
import { Card } from './Card';

export interface KPICardProps {
  label: string;
  value: string | number;
  delta?: number | string | null;
  deltaType?: 'positive' | 'negative' | 'neutral';
  deltaLabel?: string;
  icon: LucideIcon;
  iconColor?: string;
  iconBg?: string;
  subLabel?: string;
  subValue?: string | number;
  tooltip?: string;
  /** Forces the metric value into semantic profit/loss color. */
  valueTone?: 'neutral' | 'profit' | 'loss';
  /** Renders same-size placeholder bars while the atomic snapshot loads. */
  skeleton?: boolean;
}

export const KPICard: React.FC<KPICardProps> = ({
  label,
  value,
  delta,
  deltaType = 'positive',
  deltaLabel,
  icon: Icon,
  iconColor = 'text-profit',
  iconBg = 'bg-profit/10 border-profit/20',
  subLabel,
  subValue,
  tooltip,
  valueTone = 'neutral',
  skeleton = false,
}) => {
  const isPositive = deltaType === 'positive';
  const isNegative = deltaType === 'negative';
  const glow = isPositive ? 'emerald' : isNegative ? 'rose' : 'violet';
  const valueClass =
    valueTone === 'profit'
      ? 'text-profit-bright'
      : valueTone === 'loss'
      ? 'text-loss-bright'
      : 'text-ink';

  if (skeleton) {
    return (
      <Card solid className="flex h-full w-full min-w-0 flex-col justify-between gap-6 p-6 sm:p-7" interactive={false}>
        <div>
          <div className="flex items-center justify-between gap-2">
            <div className="h-2.5 w-20 animate-pulse rounded bg-white/[0.08]" />
            <div className="h-8 w-8 animate-pulse rounded-xl bg-white/[0.06]" />
          </div>
          <div className="mt-4 h-7 w-24 animate-pulse rounded bg-white/[0.08]" />
        </div>
        <div className="mt-4 flex items-center justify-between border-t border-white/[0.06] pt-2.5">
          <div className="h-2 w-16 animate-pulse rounded bg-white/[0.06]" />
          <div className="h-2 w-20 animate-pulse rounded bg-white/[0.06]" />
        </div>
      </Card>
    );
  }

  return (
    <Card
      solid
      title={tooltip}
      glowOnHover={glow}
      className="flex h-full w-full min-w-0 flex-col justify-between gap-6 p-6 sm:p-7"
    >
      <div>
        {/* Top Header Row */}
        <div className="flex items-center justify-between gap-2">
          <span className="truncate font-mono text-[10px] font-semibold uppercase tracking-micro text-ink-muted">
            {label}
          </span>
          <div
            className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-xl border transition-transform duration-300 group-hover:scale-105 ${iconBg} ${iconColor}`}
          >
            <Icon className="h-4 w-4" />
          </div>
        </div>

        {/* Main Metric Value & Delta Badge */}
        <div className="mt-4 flex flex-wrap items-baseline gap-x-2.5 gap-y-1">
          <span className={`font-mono text-[1.75rem] font-semibold leading-none tracking-tight tabular-nums ${valueClass}`}>
            {value}
          </span>

          {delta !== undefined && delta !== null && (
            <span
              className={`inline-flex items-center font-mono text-xs font-medium ${
                isPositive
                  ? 'text-profit-bright'
                  : isNegative
                  ? 'text-loss-bright'
                  : 'text-ink-muted'
              }`}
            >
              {isPositive && <ArrowUpRight className="mr-0.5 h-3.5 w-3.5" />}
              {isNegative && <ArrowDownRight className="mr-0.5 h-3.5 w-3.5" />}
              {delta}
              {deltaLabel && <span className="ml-1 font-normal text-ink-faint">{deltaLabel}</span>}
            </span>
          )}
        </div>
      </div>

      {/* Micro Context Footer */}
      {(subLabel || subValue) && (
        <div className="mt-4 flex items-center justify-between gap-2 border-t border-white/[0.07] pt-3 font-mono text-[10px]">
          <span className="truncate text-ink-muted">{subLabel}</span>
          <span className="truncate font-medium text-ink-secondary">{subValue}</span>
        </div>
      )}
    </Card>
  );
};