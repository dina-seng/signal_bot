import React from 'react';
import { LucideIcon } from 'lucide-react';

export interface EmptyStateProps {
  icon: LucideIcon;
  title: string;
  description?: string;
  /** Optional call to action rendered under the description. */
  action?: React.ReactNode;
  className?: string;
}

/**
 * Calm, friendly placeholder for sections with no data yet.
 * Deliberately quiet: no tables, no fake rows, no fabricated numbers.
 */
export const EmptyState: React.FC<EmptyStateProps> = ({
  icon: Icon,
  title,
  description,
  action,
  className = '',
}) => (
  <div
    className={`flex w-full min-w-0 flex-col items-center justify-center gap-2 rounded-xl border border-dashed border-white/[0.08] bg-[#0d0918] px-5 py-10 text-center ${className}`}
  >
    <span className="flex h-9 w-9 items-center justify-center rounded-xl border border-white/[0.07] bg-white/[0.03] text-ink-faint">
      <Icon className="h-4 w-4" />
    </span>
    <p className="text-sm font-medium text-ink">{title}</p>
    {description && (
      <p className="max-w-sm text-xs leading-relaxed text-ink-muted">{description}</p>
    )}
    {action && <div className="pt-1">{action}</div>}
  </div>
);

export default EmptyState;
