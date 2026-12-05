import React from 'react';

/**
 * Ambient backdrop for all public pages.
 * Decorative only — kept behind content and out of the accessibility tree.
 * Glass surfaces on top of this layer stay readable because the orbs are low-opacity.
 */
export const PublicBackground: React.FC = () => {
  return (
    <div
      aria-hidden="true"
      className="pointer-events-none fixed inset-0 z-0 overflow-hidden"
    >
      <div className="absolute inset-0 bg-void" />

      {/* Violet aurora anchored to the top of the viewport */}
      <div className="absolute inset-x-0 top-0 h-[70vh] bg-[radial-gradient(ellipse_65%_60%_at_50%_-10%,rgba(124,58,237,0.20),transparent_72%)]" />
      <div className="absolute -left-[18%] top-[12%] h-[46vw] w-[46vw] rounded-full bg-[radial-gradient(circle,rgba(139,92,246,0.10),transparent_68%)] blur-3xl" />
      <div className="absolute -right-[16%] top-[42%] h-[42vw] w-[42vw] rounded-full bg-[radial-gradient(circle,rgba(124,58,237,0.09),transparent_70%)] blur-3xl" />

      {/* Faint structural grid, faded out at the edges */}
      <div
        className="absolute inset-0 bg-fintech-grid bg-[size:52px_52px] opacity-50"
        style={{
          maskImage:
            'radial-gradient(ellipse 78% 62% at 50% 8%, black 12%, transparent 78%)',
          WebkitMaskImage:
            'radial-gradient(ellipse 78% 62% at 50% 8%, black 12%, transparent 78%)',
        }}
      />

      <div className="absolute inset-x-0 top-0 h-px bg-gradient-to-r from-transparent via-neon-lavender/25 to-transparent" />
    </div>
  );
};

export default PublicBackground;