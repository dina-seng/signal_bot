import React from 'react';
import { Link } from 'react-router-dom';
import { motion, type Variants } from 'framer-motion';
import {
  ResponsiveContainer,
  AreaChart,
  Area,
  XAxis,
  YAxis,
  Tooltip,
  CartesianGrid,
} from 'recharts';
import {
  Activity,
  ArrowRight,
  BarChart2,
  CheckCircle2,
  Layers,
  Shield,
  Target,
  TrendingUp,
} from 'lucide-react';
import { SmcChartPreview } from '../components/landing/SmcChartPreview';
import { PublicBackground } from '../components/public/PublicBackground';
import { PublicFooter } from '../components/public/PublicFooter';
import { PublicNav } from '../components/public/PublicNav';

// Walk-forward equity checkpoints, 249 executed trades, +51.26R net (2025–2026)
const equityCurveData = [
  { trade: 0, date: 'Apr 2025', returnR: 0, drawdown: 0 },
  { trade: 25, date: 'Jun 2025', returnR: 6.4, drawdown: 3.2 },
  { trade: 55, date: 'Aug 2025', returnR: 14.8, drawdown: 4.8 },
  { trade: 90, date: 'Oct 2025', returnR: 24.2, drawdown: 6.5 },
  { trade: 125, date: 'Dec 2025', returnR: 19.5, drawdown: 11.2 },
  { trade: 160, date: 'Feb 2026', returnR: 31.6, drawdown: 7.9 },
  { trade: 195, date: 'May 2026', returnR: 38.4, drawdown: 15.6 },
  { trade: 220, date: 'Aug 2026', returnR: 28.9, drawdown: 22.45 },
  { trade: 238, date: 'Nov 2026', returnR: 43.8, drawdown: 9.1 },
  { trade: 249, date: 'Current', returnR: 51.26, drawdown: 3.8 },
];

const fadeUp: Variants = {
  hidden: { opacity: 0, y: 24 },
  visible: { opacity: 1, y: 0, transition: { duration: 0.6, ease: 'easeOut' } },
};

const stagger: Variants = {
  hidden: {},
  visible: { transition: { staggerChildren: 0.1 } },
};

const sectionLabel =
  'font-mono text-[10px] font-semibold uppercase tracking-micro text-neon-lavender';

const FEATURES = [
  {
    title: 'Smart Money Concepts',
    body: 'Tracks break of structure (BOS) and change of character (CHOCH) to map intent, then marks fair value gaps (FVG) left by displacement. Entries require a confirmed structural break plus a retest of the imbalance.',
    tags: ['BOS / CHOCH', 'FVG', 'Liquidity sweeps'],
    icon: TrendingUp,
  },
  {
    title: 'Multi-Timeframe Structure',
    body: 'Synchronizes 4h structural trend with 1h intermediate swings and 15m lower-timeframe execution. Signals enforce zero lookahead and require structural consensus and LTF confirmation before qualification.',
    tags: ['4h HTF bias', '1h structure', '15m LTF confirmation'],
    icon: Activity,
  },
  {
    title: 'Real-Time Risk Management',
    body: 'Stops are placed behind the structural invalidation, sized dynamically with ATR so risk adapts to volatility. Targets are set at a minimum of 1:2 R:R, with news blackouts pausing entries around high-impact events.',
    tags: ['ATR stops', '1:2+ R:R', 'News blackouts'],
    icon: Shield,
  },
];

const METRICS = [
  {
    label: 'Win Rate',
    value: '47.0%',
    detail: '324 wins / 364 losses',
    icon: Target,
    valueClass: 'text-ink',
    iconWrap: 'border-white/10 bg-white/[0.04] text-ink-secondary',
  },
  {
    label: 'Profit Factor',
    value: '1.42',
    detail: 'Gross profit / gross loss',
    icon: Activity,
    valueClass: 'text-neon-lavender',
    iconWrap: 'border-neon-lavender/20 bg-neon-violet/10 text-neon-lavender',
  },
  {
    label: 'Net Return',
    value: '+51.26R',
    detail: '0.206R expectancy per trade',
    icon: TrendingUp,
    valueClass: 'text-profit-bright',
    iconWrap: 'border-profit/25 bg-profit/10 text-profit-bright',
  },
  {
    label: 'Setups Analyzed',
    value: '688',
    detail: '249 executed after filters',
    icon: Layers,
    valueClass: 'text-ink',
    iconWrap: 'border-white/10 bg-white/[0.04] text-ink-secondary',
  },
];

const STEPS = [
  {
    n: '01',
    title: 'Structure scan',
    body: 'The engine ingests closed 15m candles, resamples 1h and 4h structure, and tracks liquidity pools, order blocks and fair value gaps.',
    note: 'Continuous 15m / 1h / 4h scan',
    icon: Layers,
  },
  {
    n: '02',
    title: 'Confluence & signal',
    body: 'A setup is emitted only when the sweep, structural break and displacement checks all pass on the configured timeframe alignment.',
    note: 'Mechanical confluence gate',
    icon: CheckCircle2,
  },
  {
    n: '03',
    title: 'Risk & alert',
    body: 'Entry, ATR-based stop and a 1:2+ target are attached, then dispatched to Telegram and the dashboard with full reasoning.',
    note: 'Telegram dispatch',
    icon: Shield,
  },
];

const CHART_FOOTER = [
  { label: 'Setups detected', value: '688' },
  { label: 'Executed trades', value: '249' },
  { label: 'Median hold', value: '129h' },
  { label: 'Friction per trade', value: '$0.40' },
];

const primaryButton =
  'inline-flex items-center justify-center gap-2 rounded-xl border border-neon-lavender/30 bg-neon-violet px-5 py-3 text-sm font-semibold text-ink shadow-[0_0_30px_-8px_rgba(124,58,237,0.9)] transition-all duration-200 hover:-translate-y-0.5 hover:bg-electric hover:shadow-[0_0_38px_-6px_rgba(139,92,246,0.95)]';

const secondaryButton =
  'inline-flex items-center justify-center gap-2 rounded-xl border border-white/10 bg-white/[0.03] px-5 py-3 text-sm font-semibold text-ink-secondary transition-all duration-200 hover:-translate-y-0.5 hover:border-neon-lavender/25 hover:bg-white/[0.05] hover:text-ink';

export const Landing: React.FC = () => {
  return (
    <div className="relative min-h-screen overflow-x-hidden bg-void font-sans text-ink selection:bg-neon-violet/40">
      <PublicBackground />
      <PublicNav />

      <main className="relative z-10">
        {/* ===================================================================
            HERO
           =================================================================== */}
        <section className="px-4 pb-14 pt-12 sm:px-6 sm:pb-16 sm:pt-16 lg:px-8">
          <div className="mx-auto grid max-w-7xl items-center gap-12 lg:grid-cols-[1.04fr_0.96fr] lg:gap-10">
            <motion.div
              initial={{ opacity: 0, y: 22 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ duration: 0.7, ease: 'easeOut' }}
            >
              <span className="glass-pill border-profit/25 bg-profit/[0.07] text-profit-bright">
                <span className="relative flex h-1.5 w-1.5">
                  <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-profit opacity-60" />
                  <span className="relative inline-flex h-1.5 w-1.5 rounded-full bg-profit" />
                </span>
                Live scanner · XAU/USD · 15m / 1h / 4h
              </span>

              <h1 className="mt-6 max-w-2xl text-[2.65rem] font-semibold leading-[1.04] tracking-[-0.04em] text-ink sm:text-6xl xl:text-[4.15rem]">
                Precision trading indicators
                <span className="block text-gradient-violet">&amp; automated signals</span>
              </h1>

              <p className="mt-6 max-w-xl text-base leading-relaxed text-ink-secondary sm:text-lg">
                Automated Smart Money Concepts (SMC) for{' '}
                <span className="font-medium text-ink">XAU/USD</span>. Backtested on 688 trades.
              </p>
              <p className="mt-3 max-w-xl text-sm leading-relaxed text-ink-muted">
                Zero lookahead. Fully mechanical rules. Structural stops and 1:2+ risk-reward
                across 15m execution, 1h structure and 4h bias.
              </p>

              <div className="mt-8 flex flex-col gap-3 sm:flex-row">
                <Link to="/dashboard" className={primaryButton}>
                  Open Dashboard
                  <ArrowRight className="h-4 w-4" />
                </Link>
                <a href="#performance" className={secondaryButton}>
                  <BarChart2 className="h-4 w-4 text-neon-lavender" />
                  View Backtest Data
                </a>
              </div>

              <div className="mt-8 flex flex-wrap items-center gap-x-5 gap-y-2 font-mono text-[11px] text-ink-muted">
                <span className="flex items-center gap-1.5">
                  <CheckCircle2 className="h-3.5 w-3.5 text-profit/80" />
                  Zero lookahead
                </span>
                <span className="flex items-center gap-1.5">
                  <Shield className="h-3.5 w-3.5 text-neon-lavender/80" />
                  1:2+ R:R
                </span>
                <span className="flex items-center gap-1.5">
                  <BarChart2 className="h-3.5 w-3.5 text-ink-secondary" />
                  23-month walk-forward
                </span>
              </div>
            </motion.div>

            <motion.div
              initial={{ opacity: 0, y: 22 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ duration: 0.7, delay: 0.12, ease: 'easeOut' }}
              className="relative"
            >
              <div
                aria-hidden="true"
                className="absolute -inset-6 rounded-[2.5rem] bg-[radial-gradient(ellipse_at_55%_25%,rgba(124,58,237,0.20),transparent_68%)] blur-3xl"
              />
              <div className="relative">
                <SmcChartPreview />
              </div>
              <div className="mt-3 flex flex-col gap-1 px-1 sm:flex-row sm:items-center sm:justify-between sm:gap-3">
                <span className="font-mono text-[10px] uppercase tracking-micro text-ink-faint">
                  Illustrative SMC sequence · not live pricing
                </span>
                <span className="hidden font-mono text-[10px] text-ink-muted sm:inline">
                  ENTRY → SL → TP
                </span>
              </div>
            </motion.div>
          </div>
        </section>

        {/* ===================================================================
            STRATEGY
           =================================================================== */}
        <motion.section
          id="features"
          variants={stagger}
          initial="hidden"
          whileInView="visible"
          viewport={{ once: true, margin: '-80px' }}
          className="scroll-mt-20 px-4 py-16 sm:px-6 sm:py-20 lg:px-8"
        >
          <div className="mx-auto max-w-7xl">
            <motion.div variants={fadeUp} className="max-w-2xl">
              <span className={sectionLabel}>Strategy engine</span>
              <h2 className="mt-3 text-3xl font-semibold tracking-tight text-ink sm:text-4xl">
                Market structure, encoded into rules
              </h2>
              <p className="mt-3 text-sm leading-relaxed text-ink-secondary sm:text-base">
                No discretionary calls. Each signal is a mechanical sequence of structure,
                liquidity and displacement checks on gold.
              </p>
            </motion.div>

            <div className="mt-11 grid grid-cols-1 gap-4 md:grid-cols-3">
              {FEATURES.map((feature, index) => (
                <motion.article
                  key={feature.title}
                  variants={fadeUp}
                  className="glass-card glass-interactive flex flex-col overflow-hidden p-6 sm:p-7"
                >
                  <div className="absolute inset-x-0 top-0 h-px bg-violet-hairline" aria-hidden="true" />
                  <div className="flex items-center justify-between">
                    <div className="flex h-11 w-11 items-center justify-center rounded-xl border border-neon-lavender/20 bg-neon-violet/10 text-neon-lavender shadow-glow-violet">
                      <feature.icon className="h-5 w-5" />
                    </div>
                    <span className="font-mono text-[10px] text-ink-faint">
                      0{index + 1}
                    </span>
                  </div>
                  <h3 className="mt-5 text-lg font-semibold tracking-tight text-ink">
                    {feature.title}
                  </h3>
                  <p className="mt-2.5 flex-1 text-sm leading-relaxed text-ink-secondary">
                    {feature.body}
                  </p>
                  <div className="mt-6 flex flex-wrap gap-1.5 border-t border-white/[0.06] pt-4">
                    {feature.tags.map((tag) => (
                      <span key={tag} className="glass-pill text-[9px]">
                        {tag}
                      </span>
                    ))}
                  </div>
                </motion.article>
              ))}
            </div>
          </div>
        </motion.section>

        {/* ===================================================================
            PERFORMANCE
           =================================================================== */}
        <motion.section
          id="performance"
          variants={stagger}
          initial="hidden"
          whileInView="visible"
          viewport={{ once: true, margin: '-80px' }}
          className="scroll-mt-20 px-4 py-16 sm:px-6 sm:py-20 lg:px-8"
        >
          <div className="mx-auto max-w-7xl">
            <motion.div variants={fadeUp} className="flex flex-col gap-4 sm:flex-row sm:items-end sm:justify-between">
              <div className="max-w-2xl">
                <span className={sectionLabel}>Verified performance</span>
                <h2 className="mt-3 text-3xl font-semibold tracking-tight text-ink sm:text-4xl">
                  Backtested on real XAU/USD data
                </h2>
                <p className="mt-3 text-sm leading-relaxed text-ink-secondary sm:text-base">
                  Walk-forward simulation over 23 months, with $0.40 round-trip friction
                  deducted from every trade.
                </p>
              </div>
              <span className="glass-pill self-start border-white/10 bg-white/[0.03] text-ink-muted sm:self-auto">
                23-month sample
              </span>
            </motion.div>

            <motion.div variants={fadeUp} className="mt-10 grid gap-5 lg:grid-cols-[0.82fr_1.18fr]">
              {/* Metric block */}
              <div className="glass-card overflow-hidden">
                <div className="flex items-center justify-between border-b border-white/[0.06] px-5 py-4">
                  <h3 className="text-sm font-semibold tracking-tight text-ink">Track record</h3>
                  <span className="font-mono text-[10px] uppercase tracking-micro text-ink-muted">
                    249 trades
                  </span>
                </div>
                <div className="grid grid-cols-2 gap-px bg-white/[0.06]">
                  {METRICS.map((metric) => (
                    <div
                      key={metric.label}
                      className="group relative bg-[#0c0917]/95 p-5 transition-colors duration-300 hover:bg-deep-violet/35 sm:p-6"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-mono text-[9px] font-semibold uppercase tracking-micro text-ink-muted">
                          {metric.label}
                        </span>
                        <span
                          className={`flex h-7 w-7 items-center justify-center rounded-lg border ${metric.iconWrap}`}
                        >
                          <metric.icon className="h-3.5 w-3.5" />
                        </span>
                      </div>
                      <div className={`mt-5 font-mono text-[1.65rem] font-semibold tabular-nums sm:text-[2rem] ${metric.valueClass}`}>
                        {metric.value}
                      </div>
                      <div className="mt-1 text-[10px] leading-relaxed text-ink-faint">
                        {metric.detail}
                      </div>
                    </div>
                  ))}
                </div>
              </div>

              {/* Equity chart */}
              <div className="glass-chart overflow-hidden">
                <div className="flex flex-col gap-3 border-b border-white/[0.06] px-5 py-4 sm:flex-row sm:items-center sm:justify-between">
                  <div className="flex items-center gap-2.5">
                    <BarChart2 className="h-4 w-4 text-neon-lavender" />
                    <h3 className="text-sm font-semibold tracking-tight text-ink">
                      Cumulative equity
                    </h3>
                    <span className="glass-pill glass-pill-profit font-mono text-[10px]">
                      +51.26R
                    </span>
                  </div>
                  <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5 font-mono text-[10px] text-ink-muted">
                    <span className="flex items-center gap-1.5">
                      <span className="h-1.5 w-1.5 rounded-full bg-loss" />
                      Max DD 22.45R
                    </span>
                    <span className="flex items-center gap-1.5">
                      <span className="h-1.5 w-1.5 rounded-full bg-profit" />
                      Expectancy +0.206R
                    </span>
                  </div>
                </div>

                <div className="h-[280px] w-full px-1 pb-1 sm:h-[330px]">
                  <ResponsiveContainer width="100%" height="100%">
                    <AreaChart data={equityCurveData} margin={{ top: 18, right: 26, left: 0, bottom: 2 }}>
                      <defs>
                        <linearGradient id="equityGrad" x1="0" y1="0" x2="0" y2="1">
                          <stop offset="0%" stopColor="#10B981" stopOpacity={0.28} />
                          <stop offset="100%" stopColor="#10B981" stopOpacity={0} />
                        </linearGradient>
                      </defs>
                      <CartesianGrid
                        stroke="rgba(167,139,250,0.08)"
                        strokeDasharray="3 3"
                        vertical={false}
                      />
                      <XAxis
                        dataKey="date"
                        stroke="#7E7394"
                        fontSize={10}
                        tickLine={false}
                        axisLine={false}
                        fontFamily="JetBrains Mono"
                        dy={6}
                      />
                      <YAxis
                        stroke="#7E7394"
                        fontSize={10}
                        tickLine={false}
                        axisLine={false}
                        domain={[0, 'auto']}
                        tickFormatter={(value) => `+${value}R`}
                        fontFamily="JetBrains Mono"
                      />
                      <Tooltip
                        cursor={{ stroke: 'rgba(167,139,250,0.28)', strokeWidth: 1 }}
                        content={({ active, payload }) => {
                          if (active && payload && payload.length) {
                            const data = payload[0].payload;
                            return (
                              <div className="space-y-1 rounded-xl border border-white/10 bg-deep-violet/95 p-3 font-mono text-xs shadow-2xl backdrop-blur-md">
                                <p className="border-b border-white/[0.06] pb-1 text-ink-secondary">
                                  {data.date} · trade #{data.trade}
                                </p>
                                <p className="font-semibold text-profit-bright">
                                  +{data.returnR}R cumulative
                                </p>
                                <p className="text-[11px] text-loss-bright">
                                  Drawdown {data.drawdown}R
                                </p>
                              </div>
                            );
                          }
                          return null;
                        }}
                      />
                      <Area
                        type="monotone"
                        dataKey="returnR"
                        stroke="#10B981"
                        strokeWidth={2}
                        fill="url(#equityGrad)"
                        activeDot={{ r: 3, fill: '#10B981', stroke: '#080711', strokeWidth: 2 }}
                        isAnimationActive={false}
                      />
                    </AreaChart>
                  </ResponsiveContainer>
                </div>

                <div className="grid grid-cols-2 divide-x divide-y divide-white/[0.06] border-t border-white/[0.06] sm:grid-cols-4 sm:divide-y-0">
                  {CHART_FOOTER.map((fact) => (
                    <div key={fact.label} className="px-4 py-3">
                      <div className="font-mono text-[9px] uppercase tracking-micro text-ink-muted">
                        {fact.label}
                      </div>
                      <div className="mt-0.5 font-mono text-sm font-semibold text-ink">
                        {fact.value}
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            </motion.div>

            <motion.p variants={fadeUp} className="mt-4 font-mono text-[11px] text-ink-faint">
              249 executed of 688 detected setups · max drawdown 22.45R · median hold 129h ·
              source: Twelve Data 15m XAU/USD
            </motion.p>
          </div>
        </motion.section>

        {/* ===================================================================
            HOW IT WORKS
           =================================================================== */}
        <motion.section
          id="how-it-works"
          variants={stagger}
          initial="hidden"
          whileInView="visible"
          viewport={{ once: true, margin: '-80px' }}
          className="scroll-mt-20 px-4 py-16 sm:px-6 sm:py-20 lg:px-8"
        >
          <div className="mx-auto max-w-7xl">
            <motion.div variants={fadeUp} className="max-w-2xl">
              <span className={sectionLabel}>Execution</span>
              <h2 className="mt-3 text-3xl font-semibold tracking-tight text-ink sm:text-4xl">
                How a signal is produced
              </h2>
              <p className="mt-3 text-sm leading-relaxed text-ink-secondary sm:text-base">
                Three deterministic stages, from raw ticks to a fully specified trade.
              </p>
            </motion.div>

            <div className="mt-11 grid grid-cols-1 gap-4 md:grid-cols-3">
              {STEPS.map((step) => (
                <motion.article
                  key={step.n}
                  variants={fadeUp}
                  className="glass-card glass-interactive flex flex-col p-6 sm:p-7"
                >
                  <div className="flex items-center justify-between">
                    <span className="inline-flex items-center rounded-lg border border-neon-lavender/20 bg-neon-violet/10 px-2 py-1 font-mono text-[11px] font-semibold text-neon-lavender">
                      {step.n}
                    </span>
                    <step.icon className="h-4 w-4 text-ink-faint" />
                  </div>
                  <h3 className="mt-5 text-lg font-semibold tracking-tight text-ink">
                    {step.title}
                  </h3>
                  <p className="mt-2 flex-1 text-sm leading-relaxed text-ink-secondary">
                    {step.body}
                  </p>
                  <div className="mt-5 flex items-center gap-2 border-t border-white/[0.06] pt-4 font-mono text-[11px] text-ink-muted">
                    <span className="h-1.5 w-1.5 rounded-full bg-profit/80" />
                    {step.note}
                  </div>
                </motion.article>
              ))}
            </div>
          </div>
        </motion.section>

        {/* ===================================================================
            CTA
           =================================================================== */}
        <motion.section
          variants={fadeUp}
          initial="hidden"
          whileInView="visible"
          viewport={{ once: true, margin: '-80px' }}
          className="px-4 py-16 sm:px-6 sm:py-20 lg:px-8"
        >
          <div className="mx-auto max-w-7xl">
            <div className="glass-panel relative overflow-hidden rounded-3xl px-6 py-12 text-center sm:px-12 sm:py-16">
              <div
                aria-hidden="true"
                className="absolute inset-x-0 top-0 h-48 bg-[radial-gradient(ellipse_55%_100%_at_50%_0%,rgba(124,58,237,0.24),transparent_75%)]"
              />
              <div
                aria-hidden="true"
                className="absolute -bottom-24 left-1/2 h-48 w-[70%] -translate-x-1/2 rounded-full bg-neon-violet/10 blur-3xl"
              />
              <div className="relative mx-auto max-w-2xl">
                <span className="glass-pill">
                  <Shield className="h-3 w-3 text-neon-lavender" />
                  Proprietary methodology · Institutional grade
                </span>
                <h2 className="mt-5 text-3xl font-semibold tracking-tight text-ink sm:text-4xl">
                  Access the live dashboard
                </h2>
                <p className="mx-auto mt-3 max-w-xl text-sm leading-relaxed text-ink-secondary sm:text-base">
                  Review live signals, open positions and the complete performance breakdown
                  in one secure workspace.
                </p>
                <div className="mt-7 flex flex-col items-center justify-center gap-3 sm:flex-row">
                  <Link to="/dashboard" className={`${primaryButton} w-full sm:w-auto`}>
                    Open Dashboard
                    <ArrowRight className="h-4 w-4" />
                  </Link>
                  <Link to="/login" className={`${secondaryButton} w-full sm:w-auto`}>
                    <Shield className="h-4 w-4 text-ink-muted" />
                    Secure Sign In
                  </Link>
                </div>
                <p className="mt-4 font-mono text-[10px] uppercase tracking-micro text-ink-faint">
                  Telegram-authenticated access · 30-day sessions
                </p>
              </div>
            </div>
          </div>
        </motion.section>
      </main>

      <PublicFooter />
    </div>
  );
};

export default Landing;