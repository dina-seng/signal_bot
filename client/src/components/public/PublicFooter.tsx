import React from 'react';
import { Link } from 'react-router-dom';
import { ArrowUpRight, ShieldCheck } from 'lucide-react';
import logoImg from '../../../assets/logo.png';

const EXPLORE_LINKS = [
  { label: 'Overview', href: '/' },
  { label: 'Strategy engine', href: '/#features' },
  { label: 'Backtest data', href: '/#performance' },
  { label: 'Market news', href: '/news' },
  { label: 'Market info', href: '/markets' },
];

const PLATFORM_LINKS = [
  { label: 'Open dashboard', to: '/dashboard' },
  { label: 'Trade journal', to: '/journal' },
  { label: 'Secure sign in', to: '/login' },
];

export const PublicFooter: React.FC = () => {
  const year = new Date().getFullYear();

  return (
    <footer className="relative z-10 border-t border-white/[0.06] bg-void/60">
      <div className="mx-auto max-w-7xl px-4 py-12 sm:px-6 lg:px-8">
        <div className="grid gap-10 md:grid-cols-[1.6fr_1fr_1fr]">
          <div>
            <Link to="/" className="inline-flex items-center gap-2.5" aria-label="QuantView home">
              <img src={logoImg} alt="" className="h-7 w-7 object-contain" />
              <span className="text-[15px] font-semibold tracking-tight text-ink">
                QUANT<span className="text-neon-lavender">VIEW</span>
              </span>
            </Link>
            <p className="mt-4 max-w-sm text-sm leading-relaxed text-ink-secondary">
              A proprietary Smart Money Concepts engine for XAU/USD. Mechanical structure,
              liquidity and risk rules — no discretionary overrides.
            </p>
            <div className="mt-5 inline-flex items-center gap-2 rounded-lg border border-profit/20 bg-profit/[0.06] px-3 py-2 text-[11px] font-medium text-profit-bright">
              <ShieldCheck className="h-3.5 w-3.5" />
              Zero-lookahead execution · 1:2+ R:R
            </div>
          </div>

          <div>
            <h2 className="font-mono text-[10px] font-semibold uppercase tracking-micro text-ink-muted">
              Explore
            </h2>
            <ul className="mt-4 space-y-2.5">
              {EXPLORE_LINKS.map((link) => (
                <li key={link.label}>
                  <a
                    href={link.href}
                    className="text-sm text-ink-secondary transition-colors hover:text-ink"
                  >
                    {link.label}
                  </a>
                </li>
              ))}
            </ul>
          </div>

          <div>
            <h2 className="font-mono text-[10px] font-semibold uppercase tracking-micro text-ink-muted">
              Platform
            </h2>
            <ul className="mt-4 space-y-2.5">
              {PLATFORM_LINKS.map((link) => (
                <li key={link.label}>
                  <Link
                    to={link.to}
                    className="inline-flex items-center gap-1 text-sm text-ink-secondary transition-colors hover:text-ink"
                  >
                    {link.label}
                    {link.to === '/dashboard' && <ArrowUpRight className="h-3.5 w-3.5" />}
                  </Link>
                </li>
              ))}
            </ul>
          </div>
        </div>

        <div className="mt-10 flex flex-col gap-4 border-t border-white/[0.06] pt-6 lg:flex-row lg:items-start lg:justify-between">
          <p className="text-[11px] text-ink-muted">
            © {year} QuantView. Proprietary and confidential. All rights reserved.
          </p>
          <p className="max-w-2xl text-[11px] leading-relaxed text-ink-faint lg:text-right">
            Trading leveraged instruments carries substantial risk of loss and is not suitable
            for every investor. Past performance and backtested results do not guarantee future
            returns. This platform is for informational and decision-support purposes only.
          </p>
        </div>
      </div>
    </footer>
  );
};

export default PublicFooter;