import React, { useState } from 'react';
import { Link } from 'react-router-dom';
import {
  Activity,
  Bell,
  BookOpen,
  Briefcase,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  ChevronUp,
  CandlestickChart,
  Cpu,
  ExternalLink,
  LayoutDashboard,
  Newspaper,
  Send,
  ShieldCheck,
  X,
  Zap,
} from 'lucide-react';
import { NavigationTab } from '../types';

export interface SidebarProps {
  currentTab: NavigationTab;
  onTabChange: (tab: NavigationTab) => void;
  signalsCount: number;
  positionsCount: number;
  isBlackout: boolean;
  isApiConnected?: boolean;
  isScannerRunning?: boolean;
  isAdmin?: boolean;
  /** Desktop collapse state (icon-only rail). */
  isCollapsed?: boolean;
  onToggleCollapse?: () => void;
  /** Drawer variant (mobile overlay): labels always visible, nav taps close the drawer. */
  isDrawer?: boolean;
  onCloseMobile?: () => void;
}

interface NavItem {
  id?: NavigationTab;
  to?: string;
  label: string;
  icon: typeof LayoutDashboard;
  badge?: string | null;
  badgeClass?: string;
}

interface NavGroup {
  label: string;
  items: NavItem[];
}

const buildGroups = (
  signalsCount: number,
  positionsCount: number,
  isBlackout: boolean,
  isAdmin: boolean
): NavGroup[] =>
  [
    {
      label: 'Overview',
      items: [{ id: 'dashboard' as NavigationTab, label: 'Dashboard', icon: LayoutDashboard }],
    },
    {
      label: 'Trading',
      items: [
        {
          id: 'signals' as NavigationTab,
          label: 'Signals',
          icon: Zap,
          badge: signalsCount > 0 ? `${signalsCount}` : null,
          badgeClass: 'border-profit/25 bg-profit/10 text-profit-bright',
        },
        {
          id: 'charts' as NavigationTab,
          label: 'Charts',
          icon: CandlestickChart,
        },
        {
          id: 'positions' as NavigationTab,
          label: 'Positions',
          icon: Briefcase,
          badge: positionsCount > 0 ? `${positionsCount}` : null,
          badgeClass: 'border-neon-lavender/25 bg-neon-violet/10 text-neon-lavender',
        },
      ],
    },
    {
      label: 'Research',
      items: [
        {
          id: 'news' as NavigationTab,
          label: 'News & Risk',
          icon: Newspaper,
          badge: isBlackout ? 'BLACKOUT' : 'SAFE',
          badgeClass: isBlackout
            ? 'border-loss/30 bg-loss/12 text-loss-bright'
            : 'border-profit/25 bg-profit/10 text-profit-bright',
        },
        { to: '/journal', label: 'Trade Journal', icon: BookOpen },
      ],
    },
    {
      label: 'Account',
      items: [
        ...(isAdmin
          ? [
              {
                id: 'settings' as NavigationTab,
                label: 'Daemon Settings',
                icon: Bell,
                badge: 'ADMIN',
                badgeClass: 'border-amber-400/25 bg-amber-400/10 text-amber-300',
              },
            ]
          : []),
        { to: '/', label: 'Public Site', icon: ExternalLink },
      ],
    },
  ];

/**
 * Shared sidebar body. Rendered inside the persistent rail (tablet/desktop)
 * and inside the mobile drawer (see MobileMenu.tsx).
 */
export const SidebarContent: React.FC<SidebarProps> = ({
  currentTab,
  onTabChange,
  signalsCount,
  positionsCount,
  isBlackout,
  isApiConnected = false,
  isScannerRunning = false,
  isAdmin = false,
  isCollapsed = false,
  onToggleCollapse,
  isDrawer = false,
  onCloseMobile,
}) => {
  const [isTelemetryOpen, setIsTelemetryOpen] = useState<boolean>(true);

  // On the collapsed desktop rail and the hover-collapsed tablet rail, text is
  // revealed on hover/focus. Drawers are always fully expanded.
  const railOnly = !isDrawer && isCollapsed;
  const labelVisibility = isDrawer
    ? ''
    : railOnly
    ? 'hidden md:group-hover:inline md:group-focus-within:inline'
    : 'hidden md:inline';
  const blockVisibility = isDrawer
    ? ''
    : railOnly
    ? 'hidden md:group-hover:block md:group-focus-within:block'
    : 'hidden md:block';

  const groups = buildGroups(signalsCount, positionsCount, isBlackout, isAdmin);

  const handleNav = (tab: NavigationTab) => {
    onTabChange(tab);
    if (isDrawer) onCloseMobile?.();
  };

  return (
    <div className="flex h-full w-full min-w-0 flex-col justify-between">
      <div className="min-w-0">
        {/* Branding */}
        <div
          className={`flex items-center justify-between gap-2 border-b border-white/[0.07] py-3.5 ${
            isDrawer ? 'px-4' : 'px-3 md:justify-center'
          } ${!isDrawer && !railOnly ? 'md:justify-between md:px-4' : ''} ${
            !isDrawer && railOnly ? 'md:group-hover:justify-between md:group-focus-within:justify-between' : ''
          }`}
        >
          <Link
            to="/"
            className="flex min-w-0 items-center gap-2.5"
            title="QuantView home"
            onClick={() => isDrawer && onCloseMobile?.()}
          >
            <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-xl border border-neon-lavender/25 bg-neon-violet/15 text-neon-lavender shadow-glow-violet">
              <ShieldCheck className="h-4 w-4" />
            </span>
            <span className={`min-w-0 ${blockVisibility}`}>
              <span className="block whitespace-nowrap text-sm font-semibold leading-tight tracking-tight text-ink">
                QUANT<span className="text-neon-lavender">VIEW</span>
              </span>
              <span className="block whitespace-nowrap font-mono text-[9px] uppercase tracking-micro text-ink-faint">
                Institutional desk
              </span>
            </span>
          </Link>

          {isDrawer && (
            <button
              onClick={onCloseMobile}
              className="flex min-h-[44px] min-w-[44px] shrink-0 items-center justify-center rounded-xl border border-white/[0.08] bg-white/[0.04] text-ink-secondary transition-colors hover:text-ink"
              aria-label="Close navigation sidebar"
            >
              <X className="h-4 w-4" />
            </button>
          )}
        </div>

        {/* Grouped navigation */}
        <nav className="scrollbar-none space-y-4 overflow-y-auto p-2.5" aria-label="Main sections">
          {groups.map((group) => (
            <div key={group.label}>
              <div
                className={`px-2.5 pb-1.5 font-mono text-[9px] font-semibold uppercase tracking-micro text-ink-faint whitespace-nowrap ${blockVisibility}`}
              >
                {group.label}
              </div>

              <div className="space-y-0.5">
                {group.items.map((item) => {
                  const Icon = item.icon;
                  const isActive = item.id ? currentTab === item.id : false;
                  const itemClass = `relative isolate flex min-h-[42px] w-full items-center justify-between gap-2 rounded-lg px-2.5 py-2 text-xs font-medium transition-all duration-200 touch-manipulation ${
                    isDrawer ? '' : 'md:justify-center'
                  } ${!isDrawer && !railOnly ? 'md:justify-start' : ''} ${
                    !isDrawer && railOnly
                      ? 'md:group-hover:justify-between md:group-focus-within:justify-between'
                      : ''
                  } ${
                    isActive
                      ? 'bg-neon-violet/[0.14] text-ink shadow-[inset_0_0_0_1px_rgba(167,139,250,0.18)]'
                      : 'text-ink-secondary hover:bg-white/[0.04] hover:text-ink'
                  }`;

                  const contents = (
                    <>
                      {isActive && (
                        <span
                          aria-hidden="true"
                          className="absolute inset-y-1.5 left-0 w-[2px] rounded-full bg-neon-violet shadow-[0_0_10px_rgba(124,58,237,0.9)]"
                        />
                      )}
                      <span className="flex min-w-0 items-center gap-2.5">
                        <Icon
                          className={`h-4 w-4 shrink-0 transition-colors ${
                            isActive ? 'text-neon-lavender' : 'text-ink-faint'
                          }`}
                        />
                        <span className={`truncate whitespace-nowrap ${labelVisibility}`}>
                          {item.label}
                        </span>
                      </span>

                      {item.badge && (
                        <span
                          className={`shrink-0 rounded-full border px-2 py-0.5 font-mono text-[9px] font-semibold ${labelVisibility} ${item.badgeClass ?? 'border-white/10 bg-white/[0.04] text-ink-muted'}`}
                        >
                          {item.badge}
                        </span>
                      )}
                    </>
                  );

                  if (item.to) {
                    return (
                      <Link
                        key={item.label}
                        to={item.to}
                        title={item.label}
                        className={itemClass}
                        onClick={() => isDrawer && onCloseMobile?.()}
                      >
                        {contents}
                      </Link>
                    );
                  }

                  return (
                    <button
                      key={item.label}
                      type="button"
                      onClick={() => item.id && handleNav(item.id)}
                      title={item.label}
                      aria-current={isActive ? 'page' : undefined}
                      className={itemClass}
                    >
                      {contents}
                    </button>
                  );
                })}
              </div>
            </div>
          ))}
        </nav>
      </div>

      {/* Footer: environment status + desktop collapse */}
      <div
        className={`border-t border-white/[0.07] bg-void/40 p-2.5 ${
          isDrawer ? '' : 'hidden md:block'
        }`}
      >
        <div className="flex items-center justify-between gap-1 pb-1.5">
          <span
            className={`px-1 font-mono text-[9px] font-semibold uppercase tracking-micro text-ink-faint whitespace-nowrap ${blockVisibility}`}
          >
            Environment
          </span>
          {isDrawer ? (
            <button
              onClick={() => setIsTelemetryOpen((prev) => !prev)}
              className="flex min-h-[28px] min-w-[28px] items-center justify-center rounded text-ink-muted hover:text-ink"
              aria-label="Toggle environment details"
              aria-expanded={isTelemetryOpen}
            >
              {isTelemetryOpen ? <ChevronUp className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />}
            </button>
          ) : (
            <button
              onClick={onToggleCollapse}
              className="hidden min-h-[28px] min-w-[28px] items-center justify-center rounded text-ink-faint transition-colors hover:text-ink lg:flex"
              aria-label={isCollapsed ? 'Expand sidebar' : 'Collapse sidebar'}
              title={isCollapsed ? 'Expand sidebar' : 'Collapse sidebar'}
            >
              {isCollapsed ? <ChevronRight className="h-3.5 w-3.5" /> : <ChevronLeft className="h-3.5 w-3.5" />}
            </button>
          )}
        </div>

        <div className={`space-y-1.5 ${isTelemetryOpen ? 'block' : 'hidden md:block'}`}>
          <div className="flex items-center justify-between gap-2 rounded-lg border border-white/[0.07] bg-white/[0.03] px-2.5 py-1.5 font-mono text-[10px]">
            <span className="flex items-center gap-1.5 whitespace-nowrap text-ink-secondary">
              <Send className="h-3 w-3 shrink-0 text-neon-lavender" />
              <span className={labelVisibility}>Telegram</span>
            </span>
            <span
              className={`flex shrink-0 items-center gap-1 font-bold ${isApiConnected ? 'text-profit-bright' : 'text-amber-400'}`}
            >
              <span className={`h-1.5 w-1.5 rounded-full ${isApiConnected ? 'bg-profit' : 'bg-amber-400'}`} />
              <span className={labelVisibility}>{isApiConnected ? 'ONLINE' : 'STANDBY'}</span>
            </span>
          </div>

          <div className="flex items-center justify-between gap-2 rounded-lg border border-white/[0.07] bg-white/[0.03] px-2.5 py-1.5 font-mono text-[10px] text-ink-muted">
            <span className="flex items-center gap-1.5 whitespace-nowrap">
              <Cpu className="h-3 w-3 shrink-0 text-ink-faint" />
              <span className={labelVisibility}>XAU/USD</span>
            </span>
            <span
              className={`shrink-0 font-semibold ${
                isScannerRunning ? 'text-profit-bright' : isApiConnected ? 'text-ink-secondary' : 'text-ink-faint'
              }`}
            >
              <span className={labelVisibility}>
                {isScannerRunning ? 'ACTIVE' : isApiConnected ? 'READY' : 'OFFLINE'}
              </span>
              {isScannerRunning && <Activity className="h-3 w-3 animate-pulse text-profit" />}
            </span>
          </div>
        </div>
      </div>
    </div>
  );
};

/**
 * Persistent sidebar:
 *  - Desktop (>= lg): 248px expanded, 72px collapsed (persisted by the parent).
 *  - Tablet (md..lg): 72px icon rail that expands to 248px on hover/focus.
 *  - Mobile (< md): hidden; rendered on demand by MobileMenu.
 */
export const Sidebar: React.FC<SidebarProps> = ({ isCollapsed = false, ...props }) => {
  return (
    <aside
      className={`group fixed inset-y-0 left-0 z-50 hidden flex-col overflow-hidden border-r border-white/[0.07] bg-midnight/90 backdrop-blur-2xl transition-[width] duration-300 ease-smooth md:flex ${
        isCollapsed
          ? 'w-[72px] md:group-hover:w-[248px] md:group-focus-within:w-[248px] lg:hover:w-[72px] lg:focus-within:w-[72px] lg:w-[72px]'
          : 'w-[72px] md:group-hover:w-[248px] md:group-focus-within:w-[248px] lg:w-[248px] lg:hover:w-[248px]'
      }`}
      aria-label="Main navigation"
    >
      <div
        aria-hidden="true"
        className="pointer-events-none absolute inset-y-0 right-0 w-px bg-gradient-to-b from-transparent via-neon-lavender/20 to-transparent"
      />
      <SidebarContent {...props} isCollapsed={isCollapsed} isDrawer={false} />
    </aside>
  );
};