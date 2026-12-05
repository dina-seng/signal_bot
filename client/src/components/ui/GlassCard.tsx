import React from 'react';
import { clsx, type ClassValue } from 'clsx';
import { twMerge } from 'tailwind-merge';

function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}

export interface GlassCardProps {
  children: React.ReactNode;
  className?: string;
  title?: React.ReactNode;
  subtitle?: React.ReactNode;
  headerAction?: React.ReactNode;
  glowColor?: 'green' | 'red' | 'purple' | 'cyan' | 'none';
  id?: string;
}

/**
 * Neon Violet Glass section surface.
 * Violet is reserved for structure/chrome; profit and loss accents remain
 * strictly green/red and are only applied to value-bearing states.
 */
export const GlassCard: React.FC<GlassCardProps> = ({
  children,
  className = '',
  title,
  subtitle,
  headerAction,
  glowColor = 'none',
  id,
}) => {
  const glowStyles = {
    none: '',
    green: 'border-profit/20 shadow-[0_0_40px_-18px_rgba(16,185,129,0.35)]',
    red: 'border-loss/20 shadow-[0_0_40px_-18px_rgba(244,63,94,0.35)]',
    purple: 'border-neon-lavender/20 shadow-[0_0_40px_-18px_rgba(124,58,237,0.40)]',
    cyan: 'border-neon-lavender/20 shadow-[0_0_40px_-18px_rgba(139,92,246,0.40)]',
  };

  return (
    <div
      id={id}
      className={cn('glass-card group/card overflow-hidden', glowStyles[glowColor], className)}
    >
      {/* Specular top edge */}
      <div
        aria-hidden="true"
        className="pointer-events-none absolute inset-x-0 top-0 z-20 h-px bg-violet-hairline"
      />

      {title && (
        <div className="relative z-10 flex items-center justify-between gap-3 border-b border-white/[0.06] px-4 py-3.5 sm:px-5">
          <div className="min-w-0">
            <h3 className="truncate text-sm font-semibold tracking-tight text-ink">{title}</h3>
            {subtitle && <p className="mt-0.5 truncate text-xs text-ink-muted">{subtitle}</p>}
          </div>
          {headerAction && <div className="flex shrink-0 items-center gap-2">{headerAction}</div>}
        </div>
      )}

      <div className="relative z-10">{children}</div>
    </div>
  );
};

export default GlassCard;