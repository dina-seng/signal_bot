import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  AlertCircle,
  Clock3,
  ExternalLink,
  Radio,
  RefreshCw,
  ShieldCheck,
} from 'lucide-react';
import {
  quantViewApi,
  type PublicNewsFeedResponse,
  type PublicNewsItem,
} from '../services/api';
import { PublicBackground } from '../components/public/PublicBackground';
import { PublicFooter } from '../components/public/PublicFooter';
import { PublicNav } from '../components/public/PublicNav';

type ImpactFilter = 'ALL' | 'HIGH' | 'MEDIUM' | 'LOW';

const IMPACT_STYLES: Record<
  PublicNewsItem['impact'],
  { badge: string; bar: string; dot: string }
> = {
  HIGH: {
    badge: 'border-loss/30 bg-loss/10 text-loss-bright',
    bar: 'bg-loss',
    dot: 'bg-loss',
  },
  MEDIUM: {
    badge: 'border-amber-400/25 bg-amber-400/10 text-amber-300',
    bar: 'bg-amber-400',
    dot: 'bg-amber-400',
  },
  LOW: {
    badge: 'border-neon-lavender/20 bg-neon-lavender/[0.08] text-neon-lavender',
    bar: 'bg-neon-lavender/50',
    dot: 'bg-neon-lavender',
  },
};

const formatUtc = (value: string): string => {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString('en-GB', {
    timeZone: 'UTC',
    day: '2-digit',
    month: 'short',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  }) + ' UTC';
};

export const News: React.FC = () => {
  const [feed, setFeed] = useState<PublicNewsFeedResponse | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [filter, setFilter] = useState<ImpactFilter>('ALL');

  const loadFeed = useCallback(async () => {
    setIsLoading(true);
    setError(null);
    try {
      const res = await quantViewApi.getPublicNewsFeed(40);
      setFeed(res.data);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to load the news feed.');
    } finally {
      setIsLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadFeed();
  }, [loadFeed]);

  const visibleItems = useMemo(
    () =>
      (feed?.items ?? []).filter(
        (item) => filter === 'ALL' || item.impact === filter
      ),
    [feed, filter]
  );

  return (
    <div className="relative min-h-screen overflow-x-hidden bg-void font-sans text-ink selection:bg-neon-violet/40">
      <PublicBackground />
      <PublicNav />

      <main className="relative z-10 mx-auto max-w-6xl px-4 pb-20 pt-10 sm:px-6 sm:pt-14 lg:px-8">
        {/* Header */}
        <header>
          <div className="flex flex-wrap items-center gap-2">
            <span className="glass-pill border-profit/25 bg-profit/[0.07] text-profit-bright">
              <span className="relative flex h-1.5 w-1.5">
                <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-profit opacity-60" />
                <span className="relative inline-flex h-1.5 w-1.5 rounded-full bg-profit" />
              </span>
              Public feed
            </span>
            {feed?.is_live && (
              <span className="glass-pill">
                <Radio className="h-3 w-3 text-profit" />
                Live provider
              </span>
            )}
            {feed && <span className="glass-pill">Source · {feed.source}</span>}
          </div>

          <h1 className="mt-5 max-w-3xl text-3xl font-semibold tracking-[-0.03em] text-ink sm:text-4xl lg:text-[2.75rem]">
            Economic News{' '}
            <span className="text-gradient-violet">&amp; Market Events</span>
          </h1>
          <p className="mt-3 max-w-2xl text-sm leading-relaxed text-ink-secondary sm:text-base">
            Upcoming and recently released macro events that move XAU/USD. High-impact releases
            trigger an automatic trading blackout 30 minutes before and 15 minutes after the event.
          </p>

          <div className="mt-6 flex flex-wrap items-center gap-x-5 gap-y-2 border-y border-white/[0.06] py-3 font-mono text-[10px] text-ink-muted">
            <span className="inline-flex items-center gap-1.5">
              <Radio className="h-3 w-3 text-profit" />
              {feed?.is_live ? 'Live provider connected' : 'Calendar database'}
            </span>
            <span className="inline-flex items-center gap-1.5">
              <Clock3 className="h-3 w-3 text-neon-lavender" />
              Snapshot {feed ? formatUtc(feed.fetched_at) : 'pending'}
            </span>
            <span className="inline-flex items-center gap-1.5">
              <ShieldCheck className="h-3 w-3 text-ink-secondary" />
              Blackout 30m before / 15m after
            </span>
          </div>
        </header>

        {/* Controls */}
        <section
          className="glass-panel mt-6 rounded-2xl p-3 sm:p-4"
          aria-label="News feed controls"
        >
          <div className="flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
            <div
              className="flex flex-wrap items-center gap-1.5"
              role="group"
              aria-label="Filter by impact"
            >
              {(['ALL', 'HIGH', 'MEDIUM', 'LOW'] as ImpactFilter[]).map((value) => {
                const active = filter === value;
                return (
                  <button
                    key={value}
                    type="button"
                    onClick={() => setFilter(value)}
                    aria-pressed={active}
                    className={`rounded-lg border px-3 py-2 font-mono text-[10px] font-semibold uppercase tracking-wider transition-all duration-200 ${
                      active
                        ? 'border-neon-violet/40 bg-neon-violet/15 text-ink shadow-inner'
                        : 'border-white/[0.07] bg-white/[0.02] text-ink-secondary hover:border-neon-lavender/25 hover:text-ink'
                    }`}
                  >
                    {value}
                  </button>
                );
              })}
            </div>

            <div className="flex items-center justify-between gap-3 sm:justify-end">
              <span className="font-mono text-[10px] text-ink-muted">
                {visibleItems.length} event{visibleItems.length === 1 ? '' : 's'}
                {feed ? ` · source: ${feed.source}` : ''}
              </span>
              <button
                type="button"
                onClick={() => void loadFeed()}
                disabled={isLoading}
                className="inline-flex items-center gap-1.5 rounded-lg border border-white/[0.08] bg-white/[0.03] px-3 py-2 text-xs font-medium text-ink-secondary transition-colors hover:border-neon-lavender/25 hover:text-ink disabled:cursor-not-allowed disabled:opacity-60"
              >
                <RefreshCw className={`h-3.5 w-3.5 ${isLoading ? 'animate-spin' : ''}`} />
                Refresh
              </button>
            </div>
          </div>
        </section>

        {/* Error */}
        {error && (
          <div
            role="alert"
            className="mt-4 flex items-start gap-2.5 rounded-2xl border border-loss/30 bg-loss/[0.06] px-4 py-3.5 text-sm text-loss-bright"
          >
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
            <span className="flex-1">{error}</span>
            <button
              type="button"
              onClick={() => void loadFeed()}
              className="rounded-lg border border-loss/30 px-2.5 py-1 text-xs font-medium transition-colors hover:bg-loss/10"
            >
              Try again
            </button>
          </div>
        )}

        {/* Skeleton loaders */}
        {isLoading && (
          <div className="mt-4 space-y-3" aria-busy="true" aria-label="Loading news feed">
            {[0, 1, 2, 3, 4, 5].map((key) => (
              <div
                key={key}
                className="animate-pulse rounded-2xl border border-white/[0.06] bg-midnight/60 p-4 sm:p-5"
              >
                <div className="flex items-center gap-3">
                  <div className="h-4 w-14 rounded bg-white/[0.08]" />
                  <div className="h-4 w-20 rounded bg-white/[0.06]" />
                  <div className="ml-auto h-3 w-24 rounded bg-white/[0.04]" />
                </div>
                <div className="mt-4 h-4 w-2/3 rounded bg-white/[0.06]" />
                <div className="mt-4 grid grid-cols-3 gap-4 border-t border-white/[0.04] pt-3">
                  <div className="h-3 rounded bg-white/[0.04]" />
                  <div className="h-3 rounded bg-white/[0.04]" />
                  <div className="h-3 rounded bg-white/[0.04]" />
                </div>
              </div>
            ))}
          </div>
        )}

        {/* Feed */}
        {!isLoading && !error && (
          <>
            {visibleItems.length === 0 ? (
              <div className="mt-4 rounded-3xl border border-dashed border-neon-lavender/20 bg-midnight/40 px-6 py-16 text-center">
                <ShieldCheck className="mx-auto h-9 w-9 text-profit/70" />
                <p className="mt-3 text-sm font-medium text-ink">
                  No events to show{filter !== 'ALL' ? ` for ${filter} impact` : ''}.
                </p>
                <p className="mt-1 text-xs text-ink-muted">
                  Sync the economic calendar from the authenticated dashboard to populate the feed.
                </p>
              </div>
            ) : (
              <div className="mt-4 space-y-3">
                {visibleItems.map((item) => {
                  const style = IMPACT_STYLES[item.impact];
                  return (
                    <article
                      key={`${item.source}-${item.id ?? item.title}-${item.published_at}`}
                      className="group relative overflow-hidden rounded-2xl border border-white/[0.07] bg-midnight/60 p-4 transition-all duration-200 hover:border-neon-lavender/25 hover:bg-midnight/80 sm:p-5"
                    >
                      <div
                        aria-hidden="true"
                        className={`absolute inset-y-0 left-0 w-[2px] ${style.bar}`}
                      />

                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="rounded-md border border-white/10 bg-white/[0.04] px-2 py-0.5 font-mono text-[10px] font-bold text-ink-secondary">
                            {item.currency}
                          </span>
                          <span
                            className={`inline-flex items-center gap-1.5 rounded-md border px-2 py-0.5 text-[10px] font-bold uppercase tracking-wider ${style.badge}`}
                          >
                            <span className={`h-1 w-1 rounded-full ${style.dot}`} />
                            {item.impact}
                          </span>
                          {item.impact === 'HIGH' && (
                            <span className="text-[10px] font-medium text-loss-bright/80">
                              Blackout window applies
                            </span>
                          )}
                          <span className="font-mono text-[9px] uppercase tracking-wide text-ink-faint">
                            {item.source === 'provider' ? 'Live provider' : 'Calendar DB'}
                          </span>
                        </div>
                        <span className="inline-flex items-center gap-1.5 font-mono text-[10px] text-ink-muted">
                          <Clock3 className="h-3 w-3" />
                          {formatUtc(item.published_at)}
                        </span>
                      </div>

                      <h2 className="mt-3 text-sm font-semibold leading-snug text-ink sm:text-[15px]">
                        {item.title}
                      </h2>

                      <div className="mt-4 grid max-w-xl grid-cols-3 gap-3 border-t border-white/[0.06] pt-3">
                        <div>
                          <span className="block font-mono text-[9px] uppercase tracking-micro text-ink-muted">
                            Previous
                          </span>
                          <span className="font-mono text-xs text-ink-secondary">
                            {item.previous || '—'}
                          </span>
                        </div>
                        <div>
                          <span className="block font-mono text-[9px] uppercase tracking-micro text-ink-muted">
                            Forecast
                          </span>
                          <span className="font-mono text-xs text-ink-secondary">
                            {item.forecast || '—'}
                          </span>
                        </div>
                        <div>
                          <span className="block font-mono text-[9px] uppercase tracking-micro text-ink-muted">
                            Actual
                          </span>
                          <span
                            className={`font-mono text-xs ${
                              item.actual ? 'text-ink' : 'text-ink-faint'
                            }`}
                          >
                            {item.actual || '—'}
                          </span>
                        </div>
                      </div>
                    </article>
                  );
                })}
              </div>
            )}
          </>
        )}

        <div className="mt-10 flex items-center justify-center gap-2 text-center text-[11px] text-ink-faint">
          <ExternalLink className="h-3 w-3 shrink-0" />
          Data sourced from the QuantView economic calendar. For informational purposes only.
        </div>
      </main>

      <PublicFooter />
    </div>
  );
};

export default News;