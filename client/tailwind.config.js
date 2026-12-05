/** @type {import('tailwindcss').Config} */
export default {
  content: [
    "./index.html",
    "./src/**/*.{js,ts,jsx,tsx}",
  ],
  // Foundation classes are kept available even before pages consume them
  // (and for status variants composed dynamically, e.g. glass-pill-${state}).
  safelist: [
    'glass-card',
    'glass-panel',
    'glass-chart',
    'glass-interactive',
    'glass-input',
    'glass-pill',
    'glass-pill-profit',
    'glass-pill-loss',
    'glass-divider',
    'pnl-positive',
    'pnl-negative',
    'text-primary',
    'text-secondary',
    'text-muted',
    'text-gradient-violet',
  ],
  darkMode: 'class',
  theme: {
    extend: {
      screens: {
        xs: '480px',
      },

      /* ==========================================================================
         QuantView — Neon Violet Glass design tokens
         Surfaces are tinted violet-black; accents are violet-family only.
         Profit/Loss (and Buy/Sell) are strictly green/red — never violet.
         ========================================================================== */
      colors: {
        /* Core surfaces */
        'void': '#080711',
        'midnight': '#100B1C',
        'deep-violet': '#171126',
        surface: {
          DEFAULT: '#211735',
          elevated: '#2A1D44',
          sunken: '#130E20',
        },

        /* Accents */
        neon: {
          violet: '#7C3AED',
          electric: '#8B5CF6',
          lavender: '#A78BFA',
        },
        accent: {
          DEFAULT: '#7C3AED',
          hover: '#8B5CF6',
          soft: '#A78BFA',
          deep: '#5B21B6',
        },

        /* Typography */
        ink: {
          DEFAULT: '#F5F3FF',
          primary: '#F5F3FF',
          secondary: '#A7A0B8',
          muted: '#7E7394',
          faint: '#574E6A',
          inverse: '#080711',
        },

        /* Semantic PnL — green/red only, never purple */
        profit: {
          DEFAULT: '#10B981',
          bright: '#34D399',
          deep: '#059669',
          soft: 'rgba(16, 185, 129, 0.12)',
          border: 'rgba(16, 185, 129, 0.30)',
        },
        loss: {
          DEFAULT: '#F43F5E',
          bright: '#FB7185',
          deep: '#E11D48',
          soft: 'rgba(244, 63, 94, 0.12)',
          border: 'rgba(244, 63, 94, 0.30)',
        },

        /* Backwards-compatible aliases (kept for existing markup) */
        background: '#080711',
        terminal: '#080711',
        panel: 'rgba(33, 23, 53, 0.55)',
        'panel-border': 'rgba(167, 139, 250, 0.14)',
        buy: {
          DEFAULT: '#10B981',
          glow: 'rgba(16, 185, 129, 0.15)',
          muted: 'rgba(16, 185, 129, 0.20)',
        },
        sell: {
          DEFAULT: '#F43F5E',
          glow: 'rgba(244, 63, 94, 0.15)',
          muted: 'rgba(244, 63, 94, 0.20)',
        },
      },

      fontFamily: {
        sans: ['Geist', 'Inter', '-apple-system', 'BlinkMacSystemFont', 'sans-serif'],
        mono: ['"JetBrains Mono"', 'monospace'],
      },
      letterSpacing: {
        micro: '0.14em',
      },
      borderRadius: {
        '4xl': '2rem',
      },

      backgroundImage: {
        'fintech-grid':
          'linear-gradient(to right, rgba(167, 139, 250, 0.055) 1px, transparent 1px), linear-gradient(to bottom, rgba(167, 139, 250, 0.055) 1px, transparent 1px)',
        'radial-spotlight':
          'radial-gradient(ellipse 65% 55% at 50% 30%, rgba(124, 58, 237, 0.16), transparent 80%)',
        'aurora':
          'radial-gradient(ellipse 60% 50% at 12% -10%, rgba(124, 58, 237, 0.20), transparent 70%), radial-gradient(ellipse 45% 45% at 88% 0%, rgba(139, 92, 246, 0.14), transparent 72%), radial-gradient(ellipse 55% 50% at 50% 110%, rgba(33, 23, 53, 0.85), transparent 78%)',
        'glass-sheen':
          'linear-gradient(135deg, rgba(245, 243, 255, 0.07) 0%, rgba(245, 243, 255, 0.02) 38%, transparent 62%)',
        'violet-hairline':
          'linear-gradient(90deg, transparent, rgba(167, 139, 250, 0.35), transparent)',
      },

      boxShadow: {
        /* Legacy names retained */
        'glass-sm': 'inset 0 1px 0 0 rgba(245, 243, 255, 0.06)',
        'glass-card':
          '0 24px 48px -24px rgba(0, 0, 0, 0.85), inset 0 1px 0 0 rgba(245, 243, 255, 0.07)',
        'glass-hover':
          '0 28px 56px -22px rgba(0, 0, 0, 0.9), 0 0 34px -10px rgba(124, 58, 237, 0.28), inset 0 1px 0 0 rgba(245, 243, 255, 0.10)',
        'glow-emerald': '0 0 24px -4px rgba(16, 185, 129, 0.35)',
        'glow-rose': '0 0 24px -4px rgba(244, 63, 94, 0.35)',

        /* Neon Violet Glass */
        'glass-panel':
          '0 32px 64px -32px rgba(0, 0, 0, 0.90), inset 0 1px 0 0 rgba(245, 243, 255, 0.05)',
        'inner-hairline': 'inset 0 1px 0 0 rgba(245, 243, 255, 0.08)',
        'glow-violet': '0 0 24px -4px rgba(124, 58, 237, 0.45)',
        'glow-violet-lg': '0 0 48px -8px rgba(139, 92, 246, 0.45)',
        'glow-profit': '0 0 24px -4px rgba(16, 185, 129, 0.40)',
        'glow-loss': '0 0 24px -4px rgba(244, 63, 94, 0.40)',
      },

      transitionTimingFunction: {
        smooth: 'cubic-bezier(0.22, 1, 0.36, 1)',
        'out-expo': 'cubic-bezier(0.16, 1, 0.3, 1)',
      },

      keyframes: {
        'mesh-1': {
          '0%': { transform: 'translate(0px, 0px) scale(1)' },
          '33%': { transform: 'translate(60px, -40px) scale(1.08)' },
          '66%': { transform: 'translate(-30px, 50px) scale(0.95)' },
          '100%': { transform: 'translate(0px, 0px) scale(1)' },
        },
        'mesh-2': {
          '0%': { transform: 'translate(0px, 0px) scale(1)' },
          '33%': { transform: 'translate(-50px, 35px) scale(0.94)' },
          '66%': { transform: 'translate(45px, -30px) scale(1.06)' },
          '100%': { transform: 'translate(0px, 0px) scale(1)' },
        },
        'mesh-3': {
          '0%, 100%': { transform: 'scale(1)', opacity: '0.5' },
          '50%': { transform: 'scale(1.15)', opacity: '0.8' },
        },
        'tick-up': {
          '0%': { textShadow: '0 0 18px rgba(16, 185, 129, 0.9)', color: '#34d399' },
          '100%': { textShadow: 'none' },
        },
        'tick-down': {
          '0%': { textShadow: '0 0 18px rgba(244, 63, 94, 0.9)', color: '#fb7185' },
          '100%': { textShadow: 'none' },
        },
        'float': {
          '0%, 100%': { transform: 'translateY(0)' },
          '50%': { transform: 'translateY(-6px)' },
        },
        'glow-pulse': {
          '0%, 100%': { opacity: '0.55' },
          '50%': { opacity: '1' },
        },
        'shimmer': {
          '0%': { backgroundPosition: '-200% 0' },
          '100%': { backgroundPosition: '200% 0' },
        },
      },
      animation: {
        'mesh-1': 'mesh-1 24s ease-in-out infinite alternate',
        'mesh-2': 'mesh-2 28s ease-in-out infinite alternate',
        'mesh-3': 'mesh-3 20s ease-in-out infinite alternate',
        'tick-up': 'tick-up 0.7s ease-out',
        'tick-down': 'tick-down 0.7s ease-out',
        'float': 'float 6s ease-in-out infinite',
        'glow-pulse': 'glow-pulse 3.2s ease-in-out infinite',
        'shimmer': 'shimmer 2.4s linear infinite',
      },
    },
  },
  plugins: [],
}