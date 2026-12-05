import React, { useEffect, useState } from 'react';
import { Link, useLocation } from 'react-router-dom';
import { ArrowUpRight, Menu, X } from 'lucide-react';
import logoImg from '../../../assets/logo.png';

const NAV_ITEMS = [
  { label: 'Strategy', hash: '#features' },
  { label: 'Performance', hash: '#performance' },
  { label: 'How it works', hash: '#how-it-works' },
  { label: 'News', to: '/news' },
  { label: 'Market Info', to: '/markets' },
] as const;

export const PublicNav: React.FC = () => {
  const location = useLocation();
  const [mobileOpen, setMobileOpen] = useState(false);
  const onLanding = location.pathname === '/';

  useEffect(() => {
    setMobileOpen(false);
  }, [location.pathname, location.hash]);

  const anchorHref = (hash: string) => (onLanding ? hash : `/${hash}`);

  const isActive = (to?: string) =>
    Boolean(to && (location.pathname === to || location.pathname.startsWith(`${to}/`)));

  const navLinkClass = (active: boolean) =>
    `relative inline-flex items-center gap-1.5 rounded-lg px-2.5 py-2 text-[13px] font-medium transition-colors duration-200 ${
      active ? 'text-ink' : 'text-ink-secondary hover:text-ink'
    }`;

  return (
    <header className="sticky top-0 z-50 border-b border-white/[0.06] bg-void/80 backdrop-blur-2xl">
      <div className="mx-auto flex h-16 max-w-7xl items-center justify-between gap-4 px-4 sm:px-6 lg:px-8">
        <Link
          to="/"
          className="group flex shrink-0 items-center gap-2.5"
          aria-label="QuantView home"
        >
          <img
            src={logoImg}
            alt=""
            className="h-7 w-7 object-contain drop-shadow-[0_0_10px_rgba(124,58,237,0.45)] transition-[filter] duration-300 group-hover:drop-shadow-[0_0_18px_rgba(139,92,246,0.85)]"
          />
          <span className="text-[15px] font-semibold tracking-tight text-ink">
            QUANT<span className="text-neon-lavender">VIEW</span>
          </span>
          <span className="ml-1 hidden items-center gap-1.5 rounded-full border border-white/[0.08] bg-white/[0.03] px-2 py-0.5 font-mono text-[9px] uppercase tracking-micro text-ink-muted lg:inline-flex">
            <span className="h-1 w-1 rounded-full bg-profit" />
            XAU/USD · 23/5
          </span>
        </Link>

        <nav className="hidden items-center gap-0.5 lg:flex" aria-label="Main">
          {NAV_ITEMS.map((item) =>
            'hash' in item ? (
              <a
                key={item.label}
                href={anchorHref(item.hash)}
                className={navLinkClass(false)}
              >
                {item.label}
              </a>
            ) : (
              <Link
                key={item.label}
                to={item.to}
                className={navLinkClass(isActive(item.to))}
                aria-current={isActive(item.to) ? 'page' : undefined}
              >
                {item.label}
                {isActive(item.to) && (
                  <span className="absolute inset-x-2.5 -bottom-[1px] h-px bg-gradient-to-r from-transparent via-neon-lavender to-transparent" />
                )}
              </Link>
            )
          )}
        </nav>

        <div className="hidden items-center gap-2 sm:flex">
          <Link
            to="/login"
            className="rounded-lg px-3 py-2 text-xs font-medium text-ink-secondary transition-colors hover:text-ink"
          >
            Sign in
          </Link>
          <Link
            to="/dashboard"
            className="inline-flex items-center gap-1.5 rounded-lg border border-neon-lavender/25 bg-neon-violet px-3.5 py-2 text-xs font-semibold text-ink shadow-[0_0_24px_-8px_rgba(124,58,237,0.85)] transition-all duration-200 hover:bg-electric hover:shadow-[0_0_30px_-6px_rgba(139,92,246,0.9)]"
          >
            Open Dashboard
            <ArrowUpRight className="h-3.5 w-3.5" />
          </Link>
        </div>

        <button
          type="button"
          onClick={() => setMobileOpen((open) => !open)}
          className="inline-flex h-10 w-10 items-center justify-center rounded-xl border border-white/[0.08] bg-white/[0.03] text-ink-secondary transition-colors hover:border-neon-lavender/25 hover:text-ink lg:hidden"
          aria-expanded={mobileOpen}
          aria-controls="public-mobile-nav"
          aria-label={mobileOpen ? 'Close navigation' : 'Open navigation'}
        >
          {mobileOpen ? <X className="h-5 w-5" /> : <Menu className="h-5 w-5" />}
        </button>
      </div>

      {mobileOpen && (
        <div
          id="public-mobile-nav"
          className="border-t border-white/[0.06] bg-midnight/95 backdrop-blur-2xl lg:hidden"
        >
          <nav className="mx-auto max-w-7xl space-y-1 px-4 py-3 sm:px-6" aria-label="Mobile">
            {NAV_ITEMS.map((item) =>
              'hash' in item ? (
                <a
                  key={item.label}
                  href={anchorHref(item.hash)}
                  className="block rounded-lg px-3 py-2.5 text-sm font-medium text-ink-secondary transition-colors hover:bg-white/[0.04] hover:text-ink"
                >
                  {item.label}
                </a>
              ) : (
                <Link
                  key={item.label}
                  to={item.to}
                  className={`block rounded-lg px-3 py-2.5 text-sm font-medium transition-colors ${
                    isActive(item.to)
                      ? 'bg-neon-violet/10 text-ink'
                      : 'text-ink-secondary hover:bg-white/[0.04] hover:text-ink'
                  }`}
                  aria-current={isActive(item.to) ? 'page' : undefined}
                >
                  {item.label}
                </Link>
              )
            )}

            <div className="my-2 h-px bg-gradient-to-r from-transparent via-neon-lavender/20 to-transparent" />

            <div className="flex items-center gap-2 pt-1">
              <Link
                to="/login"
                className="flex-1 rounded-lg border border-white/[0.08] px-3 py-2.5 text-center text-sm font-medium text-ink-secondary transition-colors hover:text-ink"
              >
                Sign in
              </Link>
              <Link
                to="/dashboard"
                className="flex flex-1 items-center justify-center gap-1.5 rounded-lg bg-neon-violet px-3 py-2.5 text-sm font-semibold text-ink shadow-glow-violet"
              >
                Open Dashboard
                <ArrowUpRight className="h-4 w-4" />
              </Link>
            </div>
          </nav>
        </div>
      )}
    </header>
  );
};

export default PublicNav;