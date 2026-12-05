import React from 'react';

export interface CardProps extends React.HTMLAttributes<HTMLDivElement> {
  children: React.ReactNode;
  className?: string;
  interactive?: boolean;
  glowOnHover?: 'emerald' | 'violet' | 'rose' | 'blue' | 'none';
  specularSheen?: boolean;
  /** Opaque surface for value-dense content (tables, metrics). Skips the frosted blur. */
  solid?: boolean;
}

/**
 * Inner content surface used inside GlassCard sections.
 * Lighter than `.glass-card` so nesting does not stack heavy blur/shadow.
 */
export const Card: React.FC<CardProps> = ({
  children,
  className = '',
  interactive = true,
  glowOnHover = 'none',
  specularSheen = true,
  solid = false,
  ...props
}) => {
  // Configurable dynamic glow styles
  const glowClasses = {
    none: 'hover:border-white/15 hover:shadow-[0_18px_40px_-24px_rgba(0,0,0,0.9)]',
    emerald:
      'hover:border-profit/25 hover:shadow-[0_18px_40px_-24px_rgba(0,0,0,0.9),0_0_30px_-12px_rgba(16,185,129,0.35)]',
    violet:
      'hover:border-neon-lavender/30 hover:shadow-[0_18px_40px_-24px_rgba(0,0,0,0.9),0_0_30px_-12px_rgba(124,58,237,0.40)]',
    rose:
      'hover:border-loss/25 hover:shadow-[0_18px_40px_-24px_rgba(0,0,0,0.9),0_0_30px_-12px_rgba(244,63,94,0.35)]',
    blue:
      'hover:border-neon-lavender/30 hover:shadow-[0_18px_40px_-24px_rgba(0,0,0,0.9),0_0_30px_-12px_rgba(139,92,246,0.40)]',
  }[glowOnHover];

  return (
    <div
      className={`group relative overflow-hidden rounded-2xl border shadow-[0_18px_40px_-26px_rgba(0,0,0,0.9),inset_0_1px_0_rgba(245,243,255,0.05)] ${
        solid
          ? 'border-white/[0.08] bg-[#120d20]'
          : 'border-white/[0.07] bg-[#130e20]/55 backdrop-blur-md'
      } ${
        interactive
          ? `transition-all duration-300 ease-smooth hover:-translate-y-0.5 ${
              solid ? 'hover:bg-[#161027]' : 'hover:bg-[#171126]/70'
            } ${glowClasses}`
          : ''
      } ${className}`}
      {...props}
    >
      {/* Specular top-edge highlight that cleanly detaches card from the mesh */}
      {specularSheen && (
        <div
          aria-hidden="true"
          className="pointer-events-none absolute inset-x-0 top-0 h-px bg-gradient-to-r from-transparent via-white/15 to-transparent opacity-60 transition-opacity duration-300 group-hover:opacity-100"
        />
      )}

      {children}
    </div>
  );
};