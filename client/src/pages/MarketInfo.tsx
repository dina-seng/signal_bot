import React, { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  Activity,
  ArrowRight,
  ArrowUpRight,
  BarChart2,
  Clock3,
  DollarSign,
  Globe2,
  Landmark,
  ShieldCheck,
} from 'lucide-react';
import { PublicBackground } from '../components/public/PublicBackground';
import { PublicFooter } from '../components/public/PublicFooter';
import { PublicNav } from '../components/public/PublicNav';

const WEEKDAY_INDEX: Record<string, number> = {
  Sun: 0,
  Mon: 1,
  Tue: 2,
  Wed: 3,
  Thu: 4,
  Fri: 5,
  Sat: 6,
};

interface ZonedClock {
  weekday: number;
  minutes: number;
  label: string;
}

const pad = (value: number): string => String(value).padStart(2, '0');

const getZonedClock = (date: Date, timeZone: string): ZonedClock => {
  const parts = new Intl.DateTimeFormat('en-US', {
    timeZone,
    weekday: 'short',
    hour: '2-digit',
    minute: '2-digit',
    hourCycle: 'h23',
  }).formatToParts(date);

  const weekdayLabel = parts.find((part) => part.type === 'weekday')?.value ?? 'Sun';
  const hour = Number(parts.find((part) => part.type === 'hour')?.value ?? '0');
  const minute = Number(parts.find((part) => part.type === 'minute')?.value ?? '0');

  return {
    weekday: WEEKDAY_INDEX[weekdayLabel] ?? 0,
    minutes: hour * 60 + minute,
    label: `${pad(hour)}:${pad(minute)}`,
  };
};

const isGoldMarketOpen = (clock: ZonedClock): boolean => {
  if (clock.weekday === 5) return clock.minutes < 17 * 60; // Friday close 17:00 NY
  if (clock.weekday === 6) return false; // Saturday
  if (clock.weekday === 0) return clock.minutes >= 18 * 60; // Sunday open 18:00 NY
  return !(clock.minutes >= 17 * 60 && clock.minutes < 18 * 60); // Mon–Thu break
};

const isUsEquityOpen = (clock: ZonedClock): boolean =>
  clock.weekday >= 1 && clock.weekday <= 5 && clock.minutes >= 9 * 60 + 30 && clock.minutes < 16 * 60;

const isSessionOpen = (clock: ZonedClock, start: number, end: number): boolean =>
  clock.weekday >= 1 && clock.weekday <= 5 && clock.minutes >= start && clock.minutes < end;

const useMarketClock = (): Date => {
  const [now, setNow] = useState(() => new Date());

  useEffect(() => {
    const timer = window.setInterval(() => setNow(new Date()), 15_000);
    return () => window.clearInterval(timer);
  }, []);

  return now;
};

const INSTRUMENTS = [
  {
    symbol: 'XAU/USD',
    name: 'Gold Spot / US Dollar',
    tag: 'Primary market',
    tagClass: 'border-neon-lavender/25 bg-neon-violet/10 text-neon-lavender',
    description:
      'The core QuantView market. Spot gold is quoted in US dollars and trades nearly around the clock from Sunday evening to Friday afternoon in New York.',
    stats: [
      { label: 'Pip size', value: '$0.10' },
      { label: 'Price digits', value: '2' },
      { label: 'Contract size', value: '100 oz' },
      { label: 'Point value', value: '$10.00 / pip' },
    ],
    strategy: 'Smart Money Concepts',
    timeframes: '15m execution · 1h structure · 4h bias',
    hours: 'Sun 18:00 – Fri 17:00 New York · daily 17:00–18:00 break',
    icon: BarChart2,
  },
  {
    symbol: 'US100',
    name: 'Nasdaq 100 Index',
    tag: 'Index market',
    tagClass: 'border-white/10 bg-white/[0.04] text-ink-secondary',
    description:
      'The index reference used for the opening-range breakout model. Liquidity concentrates in the New York regular trading hours, where the ORB scanner operates.',
    stats: [
      { label: 'Pip size', value: '0.25 pts' },
      { label: 'Price digits', value: '2' },
      { label: 'Contract size', value: '20 units' },
      { label: 'Point value', value: '$20.00 / point' },
    ],
    strategy: 'Opening Range Breakout',
    timeframes: '5m execution · New York RTH',
    hours: 'Mon–Fri 09:30–16:00 New York',
    icon: Activity,
  },
];

const SESSIONS = [
  { city: 'Sydney', zone: 'Australia/Sydney', window: '07:00–16:00', start: 7 * 60, end: 16 * 60, focus: 'AUD · Asia open' },
  { city: 'Tokyo', zone: 'Asia/Tokyo', window: '09:00–15:00', start: 9 * 60, end: 15 * 60, focus: 'JPY · Asia' },
  { city: 'London', zone: 'Europe/London', window: '08:00–16:30', start: 8 * 60, end: 16 * 60 + 30, focus: 'EUR / GBP liquidity' },
  { city: 'New York', zone: 'America/New_York', window: '08:00–17:00', start: 8 * 60, end: 17 * 60, focus: 'USD · overlap' },
];

const DRIVERS = [
  {
    title: 'US dollar & real yields',
    body: 'Gold is priced in dollars. A stronger dollar or higher real yields typically raise the opportunity cost of holding a non-yielding asset.',
    icon: DollarSign,
  },
  {
    title: 'Central bank demand',
    body: 'Official-sector purchases and reserve diversification can tighten physical availability and influence the medium-term trend.',
    icon: Landmark,
  },
  {
    title: 'Risk & liquidity',
    body: 'Gold often behaves as a defensive hedge during equity stress, but liquidity can thin sharply around session handovers and macro releases.',
    icon: ShieldCheck,
  },
  {
    title: 'High-impact data',
    body: 'CPI, non-farm payrolls and FOMC decisions routinely reset short-term structure. The engine gates new entries around these windows.',
    icon: Activity,
  },
];

const EXECUTION_NOTES = [
  {
    title: 'Closed candles only',
    body: 'Signals evaluate completed 15m bars. No intrabar repainting, no lookahead and no discretionary overrides.',
  },
  {
    title: 'News-aware gating',
    body: 'High-impact events trigger a default blackout 30 minutes before and 15 minutes after the release.',
  },
  {
    title: 'Risk before reward',
    body: 'Stops sit behind structural invalidation; targets require at least 1:2 R:R before a setup qualifies.',
  },
];

export const MarketInfo: React.FC = () => {
  const now = useMarketClock();
  const nyClock = getZonedClock(now, 'America/New_York');
  const goldOpen = isGoldMarketOpen(nyClock);
  const usOpen = isUsEquityOpen(nyClock);
  const utcTime = new Intl.DateTimeFormat('en-GB', {
    timeZone: 'UTC',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  }).format(now);

  return (
    <div className="relative min-h-screen overflow-x-hidden bg-void font-sans text-ink selection:bg-neon-violet/40">
      <PublicBackground />
      <PublicNav />

      <main className="relative z-10 mx-auto max-w-6xl px-4 pb-20 pt-10 sm:px-6 sm:pt-14 lg:px-8">
        {/* Header */}
        <header>
          <span className="glass-pill">
            <Globe2 className="h-3 w-3 text-neon-lavender" />
            Market reference
          </span>
          <h1 className="mt-5 max-w-3xl text-3xl font-semibold tracking-[-0.03em] text-ink sm:text-4xl lg:text-[2.75rem]">
            Market <span className="text-gradient-violet">information</span>
          </h1>
          <p className="mt-3 max-w-2xl text-sm leading-relaxed text-ink-secondary sm:text-base">
            Contract specifications, cash-session windows and execution context for the
            instruments QuantView tracks. Public pricing stays read-only; live quotes and
            account data live inside the authenticated terminal.
          </p>
        </header>

        {/* Session status */}
        <section className="mt-8 grid gap-4 sm:grid-cols-3" aria-label="Market session status">
          <div className="glass-card p-5">
            <div className="flex items-center justify-between gap-3">
              <span className="font-mono text-[10px] uppercase tracking-micro text-ink-muted">
                Gold · XAU/USD
              </span>
              <span
                className={`inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 font-mono text-[10px] font-semibold ${
                  goldOpen
                    ? 'border-profit/25 bg-profit/10 text-profit-bright'
                    : 'border-white/10 bg-white/[0.04] text-ink-muted'
                }`}
              >
                <span className={`h-1.5 w-1.5 rounded-full ${goldOpen ? 'bg-profit' : 'bg-ink-faint'}`} />
                {goldOpen ? 'OPEN' : 'CLOSED'}
              </span>
            </div>
            <p className="mt-4 font-mono text-2xl font-semibold tabular-nums text-ink">
              {nyClock.label}
              <span className="ml-1.5 text-[11px] font-normal text-ink-muted">NY</span>
            </p>
            <p className="mt-1 text-[11px] leading-relaxed text-ink-muted">
              Sunday 18:00 to Friday 17:00 New York, with a daily 17:00–18:00 break.
            </p>
          </div>

          <div className="glass-card p-5">
            <div className="flex items-center justify-between gap-3">
              <span className="font-mono text-[10px] uppercase tracking-micro text-ink-muted">
                Equities · US100
              </span>
              <span
                className={`inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 font-mono text-[10px] font-semibold ${
                  usOpen
                    ? 'border-profit/25 bg-profit/10 text-profit-bright'
                    : 'border-white/10 bg-white/[0.04] text-ink-muted'
                }`}
              >
                <span className={`h-1.5 w-1.5 rounded-full ${usOpen ? 'bg-profit' : 'bg-ink-faint'}`} />
                {usOpen ? 'OPEN' : 'CLOSED'}
              </span>
            </div>
            <p className="mt-4 font-mono text-2xl font-semibold tabular-nums text-ink">
              {nyClock.label}
              <span className="ml-1.5 text-[11px] font-normal text-ink-muted">NY</span>
            </p>
            <p className="mt-1 text-[11px] leading-relaxed text-ink-muted">
              New York regular trading hours, Monday to Friday, 09:30–16:00.
            </p>
          </div>

          <div className="glass-card p-5">
            <span className="font-mono text-[10px] uppercase tracking-micro text-ink-muted">
              Reference clock
            </span>
            <p className="mt-4 font-mono text-2xl font-semibold tabular-nums text-ink">
              {utcTime}
              <span className="ml-1.5 text-[11px] font-normal text-ink-muted">UTC</span>
            </p>
            <p className="mt-1 inline-flex items-center gap-1.5 text-[11px] leading-relaxed text-ink-muted">
              <Clock3 className="h-3 w-3" />
              Session states refresh every 15 seconds.
            </p>
          </div>
        </section>

        {/* Instruments */}
        <section id="instruments" className="mt-14 scroll-mt-20">
          <div className="flex flex-wrap items-end justify-between gap-3">
            <div>
              <span className="font-mono text-[10px] font-semibold uppercase tracking-micro text-neon-lavender">
                Reference universe
              </span>
              <h2 className="mt-2 text-2xl font-semibold tracking-tight text-ink sm:text-3xl">
                Tracked instruments
              </h2>
            </div>
            <span className="glass-pill">2 instruments</span>
          </div>

          <div className="mt-6 grid gap-4 md:grid-cols-2">
            {INSTRUMENTS.map((instrument) => (
              <article key={instrument.symbol} className="glass-card overflow-hidden">
                <div className="flex items-start justify-between gap-4 border-b border-white/[0.06] px-5 py-5 sm:px-6">
                  <div className="flex items-start gap-3">
                    <div className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl border border-neon-lavender/20 bg-neon-violet/10 text-neon-lavender">
                      <instrument.icon className="h-5 w-5" />
                    </div>
                    <div>
                      <div className="flex flex-wrap items-center gap-2">
                        <h3 className="font-mono text-lg font-semibold tracking-tight text-ink">
                          {instrument.symbol}
                        </h3>
                        <span className={`rounded-full border px-2 py-0.5 text-[9px] font-semibold uppercase tracking-wider ${instrument.tagClass}`}>
                          {instrument.tag}
                        </span>
                      </div>
                      <p className="mt-0.5 text-xs text-ink-secondary">{instrument.name}</p>
                    </div>
                  </div>
                </div>

                <div className="px-5 py-5 sm:px-6">
                  <p className="text-sm leading-relaxed text-ink-secondary">
                    {instrument.description}
                  </p>

                  <dl className="mt-5 grid grid-cols-2 gap-px overflow-hidden rounded-xl border border-white/[0.06] bg-white/[0.06]">
                    {instrument.stats.map((stat) => (
                      <div key={stat.label} className="bg-[#0c0917]/95 px-3 py-3">
                        <dt className="font-mono text-[9px] uppercase tracking-micro text-ink-muted">
                          {stat.label}
                        </dt>
                        <dd className="mt-0.5 font-mono text-sm font-semibold text-ink">
                          {stat.value}
                        </dd>
                      </div>
                    ))}
                  </dl>

                  <div className="mt-4 rounded-xl border border-white/[0.06] bg-white/[0.02] px-4 py-3">
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-mono text-[9px] uppercase tracking-micro text-ink-muted">
                        Strategy model
                      </span>
                      <ArrowUpRight className="h-3 w-3 text-ink-faint" />
                    </div>
                    <p className="mt-1 text-sm font-semibold text-ink">{instrument.strategy}</p>
                    <p className="mt-0.5 font-mono text-[10px] text-ink-muted">
                      {instrument.timeframes}
                    </p>
                  </div>

                  <div className="mt-4 flex items-start gap-2 border-t border-white/[0.06] pt-3 text-[11px] leading-relaxed text-ink-muted">
                    <Clock3 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-neon-lavender/70" />
                    {instrument.hours}
                  </div>
                </div>
              </article>
            ))}
          </div>
        </section>

        {/* Session map */}
        <section className="mt-14">
          <div>
            <span className="font-mono text-[10px] font-semibold uppercase tracking-micro text-neon-lavender">
              Liquidity map
            </span>
            <h2 className="mt-2 text-2xl font-semibold tracking-tight text-ink sm:text-3xl">
              Cash-session windows
            </h2>
            <p className="mt-2 max-w-2xl text-sm leading-relaxed text-ink-secondary">
              Indicative interbank sessions, shown in each centre&rsquo;s local time. Gold
              generally trades through these windows, with liquidity concentrating around the
              London and New York overlap.
            </p>
          </div>

          <div className="glass-card mt-6 overflow-hidden">
            <div className="hidden grid-cols-[1.1fr_1fr_1fr_0.7fr] gap-4 border-b border-white/[0.06] px-5 py-3 font-mono text-[9px] uppercase tracking-micro text-ink-muted sm:grid">
              <span>Centre</span>
              <span>Local window</span>
              <span>Local time</span>
              <span className="text-right">Status</span>
            </div>

            {SESSIONS.map((session) => {
              const clock = getZonedClock(now, session.zone);
              const open = isSessionOpen(clock, session.start, session.end);

              return (
                <div
                  key={session.city}
                  className="grid grid-cols-2 gap-x-4 gap-y-2 border-b border-white/[0.05] px-5 py-4 last:border-b-0 sm:grid-cols-[1.1fr_1fr_1fr_0.7fr] sm:items-center"
                >
                  <div className="flex items-center gap-2.5">
                    <span className={`h-1.5 w-1.5 rounded-full ${open ? 'bg-profit' : 'bg-ink-faint'}`} />
                    <div>
                      <div className="text-sm font-semibold text-ink">{session.city}</div>
                      <div className="font-mono text-[9px] uppercase tracking-wide text-ink-faint">
                        {session.focus}
                      </div>
                    </div>
                  </div>
                  <div className="text-right font-mono text-xs text-ink-secondary sm:text-left">
                    {session.window}
                  </div>
                  <div className="font-mono text-xs text-ink-muted sm:text-left">
                    <span className="text-ink-secondary">{clock.label}</span> local
                  </div>
                  <div className="text-right">
                    <span
                      className={`inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 font-mono text-[9px] font-semibold ${
                        open
                          ? 'border-profit/25 bg-profit/10 text-profit-bright'
                          : 'border-white/10 bg-white/[0.03] text-ink-muted'
                      }`}
                    >
                      {open ? 'OPEN' : 'CLOSED'}
                    </span>
                  </div>
                </div>
              );
            })}
          </div>
        </section>

        {/* Drivers + execution notes */}
        <section className="mt-14 grid gap-5 lg:grid-cols-[1.15fr_0.85fr]">
          <div>
            <span className="font-mono text-[10px] font-semibold uppercase tracking-micro text-neon-lavender">
              Context
            </span>
            <h2 className="mt-2 text-2xl font-semibold tracking-tight text-ink sm:text-3xl">
              What moves gold
            </h2>
            <div className="mt-6 grid gap-3 sm:grid-cols-2">
              {DRIVERS.map((driver) => (
                <article key={driver.title} className="glass-card p-5">
                  <div className="flex h-9 w-9 items-center justify-center rounded-lg border border-neon-lavender/20 bg-neon-violet/10 text-neon-lavender">
                    <driver.icon className="h-4 w-4" />
                  </div>
                  <h3 className="mt-4 text-sm font-semibold text-ink">{driver.title}</h3>
                  <p className="mt-1.5 text-xs leading-relaxed text-ink-secondary">
                    {driver.body}
                  </p>
                </article>
              ))}
            </div>
          </div>

          <div>
            <span className="font-mono text-[10px] font-semibold uppercase tracking-micro text-neon-lavender">
              Execution discipline
            </span>
            <h2 className="mt-2 text-2xl font-semibold tracking-tight text-ink sm:text-3xl">
              How the engine reads it
            </h2>
            <div className="glass-panel mt-6 space-y-0.5 rounded-2xl p-2">
              {EXECUTION_NOTES.map((note) => (
                <div key={note.title} className="rounded-xl px-4 py-4 transition-colors hover:bg-white/[0.03]">
                  <div className="flex items-center gap-2">
                    <ShieldCheck className="h-3.5 w-3.5 text-profit/80" />
                    <h3 className="text-sm font-semibold text-ink">{note.title}</h3>
                  </div>
                  <p className="mt-1.5 text-xs leading-relaxed text-ink-secondary">{note.body}</p>
                </div>
              ))}
            </div>
          </div>
        </section>

        {/* CTA */}
        <section className="mt-14">
          <div className="glass-panel relative overflow-hidden rounded-3xl px-6 py-10 sm:px-10">
            <div
              aria-hidden="true"
              className="absolute -right-16 -top-20 h-64 w-64 rounded-full bg-neon-violet/20 blur-3xl"
            />
            <div className="relative flex flex-col gap-6 sm:flex-row sm:items-center sm:justify-between">
              <div className="max-w-xl">
                <h2 className="text-2xl font-semibold tracking-tight text-ink sm:text-3xl">
                  Live pricing lives in the terminal.
                </h2>
                <p className="mt-2 text-sm leading-relaxed text-ink-secondary">
                  Quotes, candles, active positions and the performance breakdown are available
                  after Telegram authentication. Public market news remains open to everyone.
                </p>
              </div>
              <div className="flex shrink-0 flex-col gap-2 sm:flex-row">
                <Link
                  to="/dashboard"
                  className="inline-flex items-center justify-center gap-2 rounded-xl border border-neon-lavender/30 bg-neon-violet px-5 py-3 text-sm font-semibold text-ink shadow-glow-violet transition-all duration-200 hover:-translate-y-0.5 hover:bg-electric"
                >
                  Open Dashboard
                  <ArrowRight className="h-4 w-4" />
                </Link>
                <Link
                  to="/news"
                  className="inline-flex items-center justify-center gap-2 rounded-xl border border-white/10 bg-white/[0.03] px-5 py-3 text-sm font-semibold text-ink-secondary transition-colors hover:border-neon-lavender/25 hover:text-ink"
                >
                  View market news
                </Link>
              </div>
            </div>
          </div>
        </section>
      </main>

      <PublicFooter />
    </div>
  );
};

export default MarketInfo;