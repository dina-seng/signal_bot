import React, { useState, useEffect, useRef } from 'react';
import { Link } from 'react-router-dom';
import {
  BookOpen,
  CheckCircle2,
  ChevronDown,
  Clock,
  ExternalLink,
  LogOut,
  Menu,
  Radio,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Wallet,
} from 'lucide-react';
import { AccountSummary, RiskStatus } from '../types';
import { formatCurrency, formatPnL } from '../utils/formatters';
import { useAuth } from '../contexts/AuthContext';

interface HeaderProps {
  pageTitle: string;
  pageSubtitle?: string;
  account: AccountSummary;
  riskStatus: RiskStatus;
  pollSecondsRemaining: number;
  isApiConnected?: boolean;
  isRefreshing?: boolean;
  lastUpdatedSecondsAgo?: number;
  apiEndpoint?: string;
  isScannerRunning?: boolean;
  onRefresh: () => void;
  onToggleMobileSidebar: () => void;
  onToggleBlackout: () => void;
}

export const Header: React.FC<HeaderProps> = ({
  pageTitle,
  pageSubtitle,
  account,
  riskStatus,
  pollSecondsRemaining,
  isApiConnected = false,
  isRefreshing = false,
  lastUpdatedSecondsAgo = 0,
  isScannerRunning = false,
  onRefresh,
  onToggleMobileSidebar,
  onToggleBlackout,
}) => {
  const { user, isAdmin, signOut } = useAuth();
  const [utcTime, setUtcTime] = useState<string>('');
  const [isStatusOpen, setIsStatusOpen] = useState<boolean>(false);
  const [isAccountOpen, setIsAccountOpen] = useState<boolean>(false);
  const [isSigningOut, setIsSigningOut] = useState<boolean>(false);

  const statusRef = useRef<HTMLDivElement>(null);
  const accountRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const updateTime = () => {
      setUtcTime(
        new Date().toLocaleTimeString('en-GB', {
          timeZone: 'UTC',
          hour12: false,
          hour: '2-digit',
          minute: '2-digit',
          second: '2-digit',
        }) + ' UTC'
      );
    };
    updateTime();
    const interval = setInterval(updateTime, 1000);
    return () => clearInterval(interval);
  }, []);

  // One outside-click + Escape handler for both popovers.
  useEffect(() => {
    const handlePointer = (event: MouseEvent) => {
      if (statusRef.current && !statusRef.current.contains(event.target as Node)) {
        setIsStatusOpen(false);
      }
      if (accountRef.current && !accountRef.current.contains(event.target as Node)) {
        setIsAccountOpen(false);
      }
    };
    const handleKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        setIsStatusOpen(false);
        setIsAccountOpen(false);
      }
    };
    document.addEventListener('mousedown', handlePointer);
    document.addEventListener('keydown', handleKey);
    return () => {
      document.removeEventListener('mousedown', handlePointer);
      document.removeEventListener('keydown', handleKey);
    };
  }, []);

  const pnlMeta = formatPnL(account.unrealizedPnl);

  const statusLabel = riskStatus.isBlackout
    ? 'Blackout Active'
    : isApiConnected
    ? 'System Operational'
    : 'Simulation Active';
  const statusTone = riskStatus.isBlackout
    ? 'border-loss/30 bg-loss/10 text-loss-bright hover:bg-loss/15'
    : isApiConnected
    ? 'border-profit/25 bg-profit/10 text-profit-bright hover:bg-profit/15'
    : 'border-amber-400/30 bg-amber-400/10 text-amber-300 hover:bg-amber-400/15';

  const displayName = user?.first_name || user?.username || 'Operator';
  const initials = displayName.slice(0, 2).toUpperCase();

  const handleSignOut = async () => {
    setIsSigningOut(true);
    try {
      await signOut();
    } finally {
      setIsSigningOut(false);
    }
  };

  return (
    <header className="sticky top-0 z-30 w-full min-w-0 overflow-x-hidden border-b border-white/[0.07] bg-void/75 px-3 py-2.5 backdrop-blur-2xl sm:px-6">
      <div className="flex min-w-0 items-center justify-between gap-2 sm:gap-3">
        {/* Left: mobile menu + page title */}
        <div className="flex min-w-0 flex-1 items-center gap-2 sm:gap-3">
          <button
            onClick={onToggleMobileSidebar}
            className="flex min-h-[44px] min-w-[44px] shrink-0 items-center justify-center rounded-xl border border-white/[0.08] bg-white/[0.04] text-ink-secondary transition-colors hover:text-ink md:hidden"
            aria-label="Open navigation menu"
          >
            <Menu className="h-4 w-4" />
          </button>

          <div className="min-w-0 flex-1">
            <h1 className="truncate text-[13px] font-semibold leading-tight tracking-tight text-ink sm:text-sm lg:text-[15px]">
              {pageTitle}
            </h1>
            {pageSubtitle && (
              <p className="hidden truncate font-mono text-[10px] uppercase tracking-micro text-ink-faint lg:block">
                {pageSubtitle}
              </p>
            )}
          </div>
        </div>

        {/* Right: status, balance, account controls. Instrument/technical tags
            live in the dashboard's "System details" disclosure instead. */}
        <div className="flex shrink-0 items-center gap-1.5 sm:gap-2">
          {/* System status pill with telemetry popover */}
          <div className="relative" ref={statusRef}>
            <button
              onClick={() => setIsStatusOpen((prev) => !prev)}
              className={`flex min-h-[36px] items-center gap-1.5 rounded-full border px-2.5 py-1 font-mono text-[11px] font-medium transition-colors sm:px-3 ${statusTone}`}
              title="View system telemetry and risk controls"
              aria-expanded={isStatusOpen}
              aria-haspopup="dialog"
            >
              <span className="relative flex h-2 w-2">
                <span
                  className={`absolute inline-flex h-full w-full animate-ping rounded-full opacity-70 ${
                    riskStatus.isBlackout ? 'bg-loss' : isApiConnected ? 'bg-profit' : 'bg-amber-400'
                  }`}
                />
                <span
                  className={`relative inline-flex h-2 w-2 rounded-full ${
                    riskStatus.isBlackout ? 'bg-loss' : isApiConnected ? 'bg-profit' : 'bg-amber-400'
                  }`}
                />
              </span>
              <span className="hidden lg:inline">{statusLabel}</span>
              <ChevronDown className={`h-3.5 w-3.5 transition-transform ${isStatusOpen ? 'rotate-180' : ''}`} />
            </button>

            {isStatusOpen && (
              <div
                role="dialog"
                aria-label="System telemetry"
                className="glass-panel absolute right-0 z-50 mt-2 w-72 max-w-[calc(100vw-2rem)] rounded-2xl p-3.5 font-mono text-xs shadow-glass-panel"
              >
                <div className="flex items-center justify-between border-b border-white/[0.08] pb-2.5">
                  <span className="text-[11px] font-semibold uppercase tracking-wider text-ink-secondary">
                    System telemetry
                  </span>
                  <span className="text-[10px] text-ink-faint">{utcTime || 'UTC'}</span>
                </div>

                <div className="space-y-2.5 py-2.5">
                  <div className="flex items-center justify-between">
                    <span className="flex items-center gap-1.5 text-ink-muted">
                      <Radio className="h-3.5 w-3.5 text-ink-faint" />
                      Data feed
                    </span>
                    <span className={`flex items-center gap-1 font-semibold ${isApiConnected ? 'text-profit-bright' : 'text-amber-300'}`}>
                      <CheckCircle2 className="h-3 w-3" />
                      {isApiConnected ? 'Connected' : 'Simulated'}
                    </span>
                  </div>

                  <div className="flex items-center justify-between">
                    <span className="flex items-center gap-1.5 text-ink-muted">
                      <RefreshCw className="h-3.5 w-3.5 text-ink-faint" />
                      Broker gateway
                    </span>
                    <span className="font-medium text-ink">
                      {isApiConnected ? `REST API (${account.latencyMs}ms)` : 'Offline'}
                    </span>
                  </div>

                  <div className="flex items-center justify-between">
                    <span className="flex items-center gap-1.5 text-ink-muted">
                      <Clock className="h-3.5 w-3.5 text-ink-faint" />
                      Last sync
                    </span>
                    <span className="text-ink-secondary">T-{lastUpdatedSecondsAgo}s ago</span>
                  </div>

                  {/* Balance / equity stay reachable when the header chips collapse */}
                  <div className="flex items-center justify-between border-t border-white/[0.08] pt-2">
                    <span className="flex items-center gap-1.5 text-ink-muted">
                      <Wallet className="h-3.5 w-3.5 text-ink-faint" />
                      Balance / equity
                    </span>
                    <span className="text-right font-semibold text-ink">
                      {formatCurrency(account.balance)}
                      <span className="ml-1.5 font-normal text-ink-muted">{formatCurrency(account.equity)}</span>
                    </span>
                  </div>

                  <div className="flex items-center justify-between border-t border-white/[0.08] pt-2">
                    <span className="flex items-center gap-1.5 text-ink-muted">
                      <ShieldCheck className="h-3.5 w-3.5 text-ink-faint" />
                      Risk firewall
                    </span>
                    <span className={`font-semibold ${riskStatus.isBlackout ? 'text-loss-bright' : 'text-profit-bright'}`}>
                      {riskStatus.isBlackout ? 'Blackout enforced' : 'Risk cleared'}
                    </span>
                  </div>
                </div>

                <div className="border-t border-white/[0.08] pt-2">
                  <button
                    onClick={onToggleBlackout}
                    className={`flex w-full items-center justify-center gap-2 rounded-xl border px-2.5 py-1.5 text-xs font-medium transition-colors ${
                      riskStatus.isBlackout
                        ? 'border-loss/40 bg-loss/15 text-loss-bright hover:bg-loss/25'
                        : 'border-white/[0.08] bg-white/[0.04] text-ink-secondary hover:bg-white/[0.07]'
                    }`}
                  >
                    <ShieldAlert className="h-3.5 w-3.5" />
                    {riskStatus.isBlackout ? 'Disable blackout override' : 'Simulate blackout'}
                  </button>
                </div>
              </div>
            )}
          </div>

          {/* Balance chip (from lg). Equity + PnL join at xl; everything stays in
              the status popover below those breakpoints so the title never clips. */}
          <div className="hidden items-center gap-1.5 font-mono lg:flex">
            <div className="flex items-baseline gap-1.5 rounded-lg border border-white/[0.07] bg-white/[0.03] px-2.5 py-1.5">
              <span className="text-[9px] font-semibold uppercase tracking-wider text-ink-muted">BAL</span>
              <span className="text-xs font-semibold text-ink">{formatCurrency(account.balance)}</span>
            </div>
            <div className="hidden items-baseline gap-1.5 rounded-lg border border-white/[0.07] bg-white/[0.03] px-2.5 py-1.5 xl:flex">
              <span className="text-[9px] font-semibold uppercase tracking-wider text-ink-muted">EQ</span>
              <span className="text-xs font-semibold text-ink">{formatCurrency(account.equity)}</span>
            </div>
          </div>

          <div
            className={`hidden items-baseline gap-1.5 rounded-lg border px-2 py-1.5 font-mono xl:flex ${
              pnlMeta.isPositive
                ? 'border-profit/20 bg-profit/10 text-profit-bright'
                : 'border-loss/20 bg-loss/10 text-loss-bright'
            }`}
            title="Floating profit and loss"
          >
            <span className="hidden text-[9px] font-semibold uppercase tracking-wider opacity-80 xl:inline">PnL</span>
            <span className="text-xs font-semibold">{pnlMeta.formatted}</span>
          </div>

          {/* Sync countdown + refresh */}
          <div className="hidden items-center gap-1.5 rounded-lg border border-white/[0.07] bg-white/[0.03] px-2.5 py-1.5 font-mono text-[10px] text-ink-muted xl:flex">
            <span className={`h-1.5 w-1.5 rounded-full ${isRefreshing ? 'animate-ping bg-neon-lavender' : 'bg-ink-faint'}`} />
            <span>SYNC {pollSecondsRemaining}s</span>
          </div>

          <button
            onClick={onRefresh}
            disabled={isRefreshing}
            className="flex min-h-[36px] min-w-[36px] shrink-0 items-center justify-center gap-1.5 rounded-lg border border-neon-lavender/30 bg-neon-violet px-2.5 py-1.5 text-xs font-semibold text-ink shadow-glow-violet transition-all hover:bg-electric disabled:cursor-wait disabled:opacity-70"
            title="Sync all API endpoints"
            aria-label="Refresh data"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${isRefreshing ? 'animate-spin' : ''}`} />
            <span className="hidden sm:inline">Sync</span>
          </button>

          {/* Account menu */}
          <div className="relative" ref={accountRef}>
            <button
              onClick={() => setIsAccountOpen((prev) => !prev)}
              className="flex min-h-[36px] items-center gap-2 rounded-lg border border-white/[0.08] bg-white/[0.04] py-1 pl-1 pr-2 transition-colors hover:border-neon-lavender/25 hover:bg-white/[0.06]"
              aria-expanded={isAccountOpen}
              aria-haspopup="menu"
              title="Account menu"
            >
              <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-md border border-neon-lavender/25 bg-neon-violet/20 font-mono text-[10px] font-bold text-neon-lavender">
                {initials}
              </span>
              <span className="hidden max-w-[9rem] truncate text-xs font-medium text-ink-secondary xl:block">
                {displayName}
              </span>
              <ChevronDown className={`hidden h-3.5 w-3.5 text-ink-faint transition-transform xl:block ${isAccountOpen ? 'rotate-180' : ''}`} />
            </button>

            {isAccountOpen && (
              <div
                role="menu"
                aria-label="Account"
                className="glass-panel absolute right-0 z-50 mt-2 w-60 rounded-2xl p-2 shadow-glass-panel"
              >
                <div className="flex items-center gap-2.5 rounded-xl bg-white/[0.03] px-2.5 py-2">
                  <span className="flex h-9 w-9 items-center justify-center rounded-lg border border-neon-lavender/25 bg-neon-violet/15 font-mono text-[11px] font-bold text-neon-lavender">
                    {initials}
                  </span>
                  <div className="min-w-0">
                    <p className="truncate text-xs font-semibold text-ink">{displayName}</p>
                    <p className="truncate font-mono text-[10px] text-ink-faint">
                      {user?.username ? `@${user.username}` : 'Telegram session'}
                    </p>
                  </div>
                </div>

                {isAdmin && (
                  <p className="mt-2 inline-flex items-center gap-1 rounded-full border border-amber-400/25 bg-amber-400/10 px-2 py-0.5 font-mono text-[9px] font-semibold uppercase tracking-wider text-amber-300">
                    <ShieldCheck className="h-2.5 w-2.5" />
                    Administrator
                  </p>
                )}

                <div className="my-2 h-px bg-gradient-to-r from-transparent via-neon-lavender/20 to-transparent" />

                <Link
                  to="/journal"
                  role="menuitem"
                  onClick={() => setIsAccountOpen(false)}
                  className="flex items-center gap-2 rounded-lg px-2.5 py-2 text-xs font-medium text-ink-secondary transition-colors hover:bg-white/[0.05] hover:text-ink"
                >
                  <BookOpen className="h-3.5 w-3.5 text-ink-faint" />
                  Trade journal
                </Link>
                <Link
                  to="/"
                  role="menuitem"
                  onClick={() => setIsAccountOpen(false)}
                  className="flex items-center gap-2 rounded-lg px-2.5 py-2 text-xs font-medium text-ink-secondary transition-colors hover:bg-white/[0.05] hover:text-ink"
                >
                  <ExternalLink className="h-3.5 w-3.5 text-ink-faint" />
                  Public site
                </Link>

                <div className="my-2 h-px bg-gradient-to-r from-transparent via-neon-lavender/20 to-transparent" />

                <button
                  role="menuitem"
                  onClick={handleSignOut}
                  disabled={isSigningOut}
                  className="flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-xs font-medium text-loss-bright transition-colors hover:bg-loss/10 disabled:opacity-60"
                >
                  <LogOut className="h-3.5 w-3.5" />
                  {isSigningOut ? 'Signing out…' : 'Sign out'}
                </button>
              </div>
            )}
          </div>
        </div>
      </div>
    </header>
  );
};