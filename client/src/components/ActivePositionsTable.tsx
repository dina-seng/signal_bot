import React, { useState } from 'react';
import {
  TrendingUp,
  TrendingDown,
  XCircle,
  Clock,
  History,
  Briefcase,
  CheckCircle,
  AlertOctagon,
  Activity,
} from 'lucide-react';
import { Position, ClosedTrade, OrbPaperTrade } from '../types';
import { formatPrice, formatPnL } from '../utils/formatters';
import { EmptyState } from './EmptyState';

interface ActivePositionsTableProps {
  positions: Position[];
  closedTrades?: ClosedTrade[];
  orbPaperTrades?: OrbPaperTrade[];
  isLoading?: boolean;
  isAdmin?: boolean;
  onClosePosition?: (id: string, symbol: string) => void;
}

export const ActivePositionsTable: React.FC<ActivePositionsTableProps> = ({
  positions,
  closedTrades = [],
  orbPaperTrades = [],
  isLoading = false,
  isAdmin = false,
  onClosePosition,
}) => {
  const canClose = isAdmin && typeof onClosePosition === 'function';
  const [activeTab, setActiveTab] = useState<'open' | 'closed' | 'orb_paper'>('open');

  const totalFloatingPnl = positions.reduce((acc, p) => acc + (p.pnl || 0), 0);
  const totalFloatingPnlFormatted = formatPnL(totalFloatingPnl);

  const totalRealizedPnl = closedTrades.reduce((acc, t) => acc + (t.realizedPnl || 0), 0);
  const totalRealizedPnlFormatted = formatPnL(totalRealizedPnl);

  const winningTrades = closedTrades.filter((t) => t.realizedPnl > 0).length;
  const winRate = closedTrades.length > 0
    ? ((winningTrades / closedTrades.length) * 100).toFixed(1)
    : '0.0';

  const orbClosed = orbPaperTrades.filter((t) => t.status === 'CLOSED');
  const orbClosedCount = orbClosed.length;
  const orbNetR = orbClosed.reduce((acc, t) => acc + t.R, 0);

  return (
    <div className="w-full min-w-0 space-y-3 font-mono overflow-hidden">
      {/* Top Header & Tab Controls */}
      <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
        <div className="min-w-0 space-y-2.5">
          <div className="flex min-w-0 flex-wrap items-center gap-2.5">
            <h2 className="truncate text-sm font-semibold uppercase tracking-wide text-ink">
              Position Ledger
            </h2>
            <div className="flex shrink-0 items-center rounded-lg border border-white/[0.08] bg-[#0a0714] p-0.5">
              <button
                onClick={() => setActiveTab('open')}
                className={`flex min-h-[44px] items-center gap-1.5 rounded px-2.5 py-1 text-xs font-bold transition-colors md:min-h-0 ${
                  activeTab === 'open'
                    ? 'border border-neon-lavender/25 bg-neon-violet/15 text-ink'
                    : 'text-ink-muted hover:text-ink'
                }`}
              >
                <Briefcase className="h-3 w-3" />
                <span>Open ({positions.length})</span>
              </button>
              <button
                onClick={() => setActiveTab('closed')}
                className={`flex min-h-[44px] items-center gap-1.5 rounded px-2.5 py-1 text-xs font-bold transition-colors md:min-h-0 ${
                  activeTab === 'closed'
                    ? 'border border-profit/25 bg-profit/10 text-profit-bright'
                    : 'text-ink-muted hover:text-ink'
                }`}
              >
                <History className="h-3 w-3" />
                <span>History ({closedTrades.length})</span>
              </button>
              <button
                onClick={() => setActiveTab('orb_paper')}
                className={`flex min-h-[44px] items-center gap-1.5 rounded px-2.5 py-1 text-xs font-bold transition-colors md:min-h-0 ${
                  activeTab === 'orb_paper'
                    ? 'border border-neon-lavender/25 bg-neon-violet/15 text-neon-lavender'
                    : 'text-ink-muted hover:text-ink'
                }`}
              >
                <Activity className="h-3 w-3" />
                <span>US100 ORB ({orbPaperTrades.length})</span>
              </button>
            </div>
          </div>

          {/* Primary read: the number a trader scans first */}
          <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1 font-mono">
            <span className="text-[10px] uppercase tracking-micro text-ink-muted">
              {activeTab === 'closed' ? 'Realized P&L' : activeTab === 'orb_paper' ? 'ORB Net R' : 'Floating P&L'}
            </span>
            <span
              className={`text-2xl font-semibold leading-none tracking-tight tabular-nums ${
                activeTab === 'closed'
                  ? totalRealizedPnlFormatted.colorClass
                  : activeTab === 'orb_paper'
                  ? orbNetR >= 0 ? 'text-profit-bright' : 'text-loss-bright'
                  : totalFloatingPnlFormatted.colorClass
              }`}
            >
              {activeTab === 'closed'
                ? totalRealizedPnlFormatted.formatted
                : activeTab === 'orb_paper'
                ? `${orbNetR >= 0 ? '+' : ''}${orbNetR.toFixed(2)} R`
                : totalFloatingPnlFormatted.formatted}
            </span>
            <span className="text-[10px] text-ink-faint">
              {activeTab === 'closed'
                ? `Win ${winRate}% · ${winningTrades}/${closedTrades.length}`
                : activeTab === 'orb_paper'
                ? `${orbClosedCount} closed · ${orbPaperTrades.length - orbClosedCount} open`
                : `${positions.length} ${positions.length === 1 ? 'position' : 'positions'} open`}
            </span>
          </div>
        </div>
      </div>

      {/* Table container — solid surface for values; glass stays on the outer panel */}
      <div className="w-full min-w-0 overflow-x-auto rounded-xl border border-white/[0.07] bg-[#0b0814] shadow-inner">
        {activeTab === 'open' ? (
          !isLoading && positions.length === 0 ? (
            <EmptyState
              icon={Briefcase}
              title="No open positions yet"
              description="Qualified setups appear here automatically once a signal is executed. You can also run a scan to look for one."
            />
          ) : (
          /* OPEN POSITIONS TABLE */
          <table className="w-full min-w-[640px] text-left text-xs">
            <thead className="border-b border-white/[0.07] bg-void/60 text-[10px] uppercase tracking-wider text-ink-muted">
              <tr>
                <th scope="col" className="py-2.5 px-3.5">Pair</th>
                <th scope="col" className="py-2.5 px-3.5">Side</th>
                <th scope="col" className="hidden md:table-cell py-2.5 px-3.5 text-right">Size</th>
                <th scope="col" className="py-2.5 px-3.5 text-right">Entry</th>
                <th scope="col" className="py-2.5 px-3.5 text-right">Current</th>
                <th scope="col" className="py-2.5 px-3.5 text-right">SL</th>
                <th scope="col" className="py-2.5 px-3.5 text-right">TP</th>
                <th scope="col" className="py-2.5 px-3.5 text-right">P&amp;L ($ / Pips)</th>
                {canClose && (
                  <th scope="col" className="py-2.5 px-3.5 text-center">Action</th>
                )}
              </tr>
            </thead>
            <tbody className="divide-y divide-white/[0.06] text-[11px]">
              {isLoading ? (
                [0, 1, 2].map((row) => (
                  <tr key={row}>
                    {(canClose ? [0, 1, 2, 3, 4, 5, 6, 7, 8] : [0, 1, 2, 3, 4, 5, 6, 7]).map((cell) => (
                      <td key={cell} className="py-2.5 px-3.5">
                        <div className="h-3 w-full animate-pulse rounded bg-white/[0.07]" />
                      </td>
                    ))}
                  </tr>
                ))
              ) : (
                positions.map((pos) => {
                  const isBuy = pos.side === 'BUY';
                  const pnlMeta = formatPnL(pos.pnl);

                  return (
                    <tr
                      key={pos.id}
                      className="transition-colors hover:bg-white/[0.03]"
                    >
                      {/* Pair */}
                      <td className="py-2.5 px-3.5 font-bold whitespace-nowrap text-ink">
                        <span>{pos.symbol}</span>
                        <span className="ml-1.5 text-[10px] font-normal text-ink-faint">
                          {pos.openTime}
                        </span>
                      </td>

                      {/* Side */}
                      <td className="py-2.5 px-3.5 whitespace-nowrap">
                        <span
                          title={`${pos.side} order side`}
                          className={`inline-flex items-center gap-1 rounded border px-1.5 py-0.5 text-[10px] font-bold ${
                            isBuy
                              ? 'border-profit/30 bg-profit/10 text-profit-bright'
                              : 'border-loss/30 bg-loss/10 text-loss-bright'
                          }`}
                        >
                          {isBuy ? (
                            <TrendingUp className="h-2.5 w-2.5" />
                          ) : (
                            <TrendingDown className="h-2.5 w-2.5" />
                          )}
                          {isBuy ? 'LONG' : 'SHORT'}
                        </span>
                      </td>

                      {/* Size */}
                      <td className="hidden py-2.5 px-3.5 text-right text-ink-secondary md:table-cell">
                        {pos.size.toFixed(2)}L
                      </td>

                      {/* Entry Price */}
                      <td className="py-2.5 px-3.5 text-right text-ink-muted">
                        {formatPrice(pos.symbol, pos.entryPrice)}
                      </td>

                      {/* Current Price */}
                      <td className="py-2.5 px-3.5 text-right font-bold text-ink">
                        <span className="rounded border border-white/[0.08] bg-void px-1 py-0.5">
                          {formatPrice(pos.symbol, pos.currentPrice)}
                        </span>
                      </td>

                      {/* SL */}
                      <td className="py-2.5 px-3.5 text-right text-loss-bright">
                        {formatPrice(pos.symbol, pos.stopLoss)}
                      </td>

                      {/* TP */}
                      <td className="py-2.5 px-3.5 text-right text-profit-bright">
                        {pos.symbol === 'US100' && (!pos.takeProfit || pos.takeProfit <= 0)
                          ? 'EOD 15:55 ET'
                          : formatPrice(pos.symbol, pos.takeProfit)}
                      </td>

                      {/* P&L */}
                      <td className="py-2.5 px-3.5 text-right whitespace-nowrap">
                        <div
                          className={`font-bold flex items-center justify-end gap-1 ${pnlMeta.colorClass}`}
                        >
                          <span>{pnlMeta.formatted}</span>
                          <span className="text-[10px] opacity-75">
                            ({pos.pips >= 0 ? '+' : ''}
                            {pos.pips.toFixed(1)}p)
                          </span>
                        </div>
                      </td>

                      {/* Action (admin-only) */}
                      {canClose && (
                        <td className="py-2.5 px-3.5 text-center">
                          <button
                            onClick={() => onClosePosition!(pos.id, pos.symbol)}
                            className="flex min-h-[44px] min-w-[44px] items-center justify-center rounded border border-white/[0.08] bg-white/[0.03] p-1 text-ink-muted transition-colors hover:border-loss/40 hover:bg-loss/10 hover:text-loss-bright md:min-h-0 md:min-w-0"
                            title={`Close ${pos.symbol} position #${pos.id}`}
                          >
                            <XCircle className="w-3.5 h-3.5" />
                          </button>
                        </td>
                      )}
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
          )
        ) : activeTab === 'orb_paper' ? (
          !isLoading && orbPaperTrades.length === 0 ? (
            <EmptyState
              icon={Activity}
              title="No US100 ORB trades recorded"
              description="The opening-range breakout strategy runs during the New York session, 09:35–11:30 ET. Trades land here once a breakout confirms."
            />
          ) : (
          /* US100 ORB LIVE PAPER TRADES TABLE (from paper_trades DB) */
          <table className="w-full min-w-[640px] text-left text-xs">
            <thead className="border-b border-neon-lavender/15 bg-void/60 text-[10px] uppercase tracking-wider text-ink-muted">
              <tr>
                <th scope="col" className="py-2.5 px-3.5">ID / Date</th>
                <th scope="col" className="py-2.5 px-3.5">Side</th>
                <th scope="col" className="hidden md:table-cell py-2.5 px-3.5 text-right">Size</th>
                <th scope="col" className="py-2.5 px-3.5 text-right">Entry</th>
                <th scope="col" className="py-2.5 px-3.5 text-right">Exit / Mark</th>
                <th scope="col" className="py-2.5 px-3.5 text-right">SL (10% ATR)</th>
                <th scope="col" className="py-2.5 px-3.5 text-right">P&amp;L ($)</th>
                <th scope="col" className="py-2.5 px-3.5 text-right">Net R</th>
                <th scope="col" className="py-2.5 px-3.5 text-center">Exit / Status</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-white/[0.06] text-[11px]">
              {isLoading ? (
                [0, 1, 2].map((row) => (
                  <tr key={row}>
                    {[0, 1, 2, 3, 4, 5, 6, 7, 8].map((cell) => (
                      <td key={cell} className="py-2.5 px-3.5">
                        <div className="h-3 w-full animate-pulse rounded bg-white/[0.07]" />
                      </td>
                    ))}
                  </tr>
                ))
              ) : (
                orbPaperTrades.map((trade) => {
                  const isBuy = trade.side === 'BUY';
                  const isOpen = trade.status === 'OPEN' || trade.status === 'PARTIALLY_CLOSED';
                  const pnlValue = isOpen ? trade.unrealized_pnl : trade.realized_pnl;
                  const pnlMeta = formatPnL(pnlValue);
                  return (
                    <tr key={trade.id} className="transition-colors hover:bg-white/[0.03]">
                      <td className="py-2.5 px-3.5 whitespace-nowrap">
                        <span className="mr-1.5 text-[10px] text-ink-faint">#{trade.id}</span>
                        <span className="font-bold text-neon-lavender">{trade.symbol}</span>
                        <span className="ml-2 text-ink-secondary">{trade.date}</span>
                      </td>
                      <td className="py-2.5 px-3.5 whitespace-nowrap">
                        <span
                          className={`inline-flex items-center rounded border px-1.5 py-0.5 text-[10px] font-bold ${
                            isBuy
                              ? 'border-profit/30 bg-profit/10 text-profit-bright'
                              : 'border-loss/30 bg-loss/10 text-loss-bright'
                          }`}
                        >
                          {isBuy ? 'LONG' : 'SHORT'}
                        </span>
                      </td>
                      <td className="hidden py-2.5 px-3.5 text-right text-ink-secondary md:table-cell">
                        {trade.size.toFixed(2)}
                      </td>
                      <td className="py-2.5 px-3.5 text-right text-ink-secondary">
                        {formatPrice(trade.symbol, trade.entry)}
                      </td>
                      <td className="py-2.5 px-3.5 text-right font-bold text-ink">
                        {formatPrice(trade.symbol, isOpen ? trade.current_price : trade.exit)}
                      </td>
                      <td className="py-2.5 px-3.5 text-right text-loss-bright">
                        {formatPrice(trade.symbol, trade.stop_loss)}
                      </td>
                      <td className="py-2.5 px-3.5 text-right whitespace-nowrap font-bold">
                        <span className={pnlMeta.colorClass}>{pnlMeta.formatted}</span>
                      </td>
                      <td className="py-2.5 px-3.5 text-right whitespace-nowrap font-bold">
                        <span className={trade.R >= 0 ? 'text-profit-bright' : 'text-loss-bright'}>
                          {trade.R >= 0 ? '+' : ''}{trade.R.toFixed(2)} R
                        </span>
                      </td>
                      <td className="py-2.5 px-3.5 text-center whitespace-nowrap">
                        <span className="rounded border border-neon-lavender/20 bg-neon-violet/10 px-1.5 py-0.5 text-[10px] font-medium text-neon-lavender">
                          {trade.exit_reason}
                        </span>
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
          )
        ) : (
          !isLoading && closedTrades.length === 0 ? (
            <EmptyState
              icon={History}
              title="No closed trades yet"
              description="Completed positions and their realized results will appear here as soon as the first trade closes."
            />
          ) : (
          /* CLOSED TRADES HISTORY TABLE */
          <table className="w-full min-w-[640px] text-left text-xs">
            <thead className="border-b border-white/[0.07] bg-void/60 text-[10px] uppercase tracking-wider text-ink-muted">
              <tr>
                <th scope="col" className="py-2.5 px-3.5">ID / Pair</th>
                <th scope="col" className="py-2.5 px-3.5">Side</th>
                <th scope="col" className="hidden md:table-cell py-2.5 px-3.5 text-right">Size</th>
                <th scope="col" className="py-2.5 px-3.5 text-right">Entry</th>
                <th scope="col" className="py-2.5 px-3.5 text-right">Exit</th>
                <th scope="col" className="py-2.5 px-3.5 text-right">Realized P&L</th>
                <th scope="col" className="py-2.5 px-3.5 text-right">Pips</th>
                <th scope="col" className="py-2.5 px-3.5 text-center">Exit Reason</th>
                <th scope="col" className="py-2.5 px-3.5 text-right">Closed (UTC)</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-white/[0.06] text-[11px]">
              {isLoading ? (
                [0, 1, 2].map((row) => (
                  <tr key={row}>
                    {[0, 1, 2, 3, 4, 5, 6, 7, 8].map((cell) => (
                      <td key={cell} className="py-2.5 px-3.5">
                        <div className="h-3 w-full animate-pulse rounded bg-white/[0.07]" />
                      </td>
                    ))}
                  </tr>
                ))
              ) : (
                closedTrades.map((trade) => {
                  const isBuy = trade.side === 'BUY';
                  const isProfit = trade.realizedPnl >= 0;
                  const pnlMeta = formatPnL(trade.realizedPnl);

                  return (
                    <tr
                      key={trade.id}
                      className="transition-colors hover:bg-white/[0.03]"
                    >
                      {/* ID / Pair */}
                      <td className="py-2.5 px-3.5 whitespace-nowrap">
                        <span className="mr-1.5 text-[10px] text-ink-faint">#{trade.id}</span>
                        <span className="font-bold text-ink">{trade.symbol}</span>
                      </td>

                      {/* Side */}
                      <td className="py-2.5 px-3.5 whitespace-nowrap">
                        <span
                          className={`inline-flex items-center rounded border px-1.5 py-0.5 text-[10px] font-bold ${
                            isBuy
                              ? 'border-profit/30 bg-profit/10 text-profit-bright'
                              : 'border-loss/30 bg-loss/10 text-loss-bright'
                          }`}
                        >
                          {isBuy ? 'LONG' : 'SHORT'}
                        </span>
                      </td>

                      {/* Size */}
                      <td className="hidden py-2.5 px-3.5 text-right text-ink-secondary md:table-cell">
                        {trade.size.toFixed(2)}L
                      </td>

                      {/* Entry */}
                      <td className="py-2.5 px-3.5 text-right text-ink-muted">
                        {formatPrice(trade.symbol, trade.entryPrice)}
                      </td>

                      {/* Exit Price */}
                      <td className="py-2.5 px-3.5 text-right font-bold text-ink">
                        {trade.exitPrice ? formatPrice(trade.symbol, trade.exitPrice) : '--'}
                      </td>

                      {/* Realized P&L */}
                      <td className="py-2.5 px-3.5 text-right whitespace-nowrap font-bold">
                        <span className={isProfit ? 'text-profit-bright' : 'text-loss-bright'}>
                          {pnlMeta.formatted}
                        </span>
                      </td>

                      {/* Pips */}
                      <td className="py-2.5 px-3.5 text-right">
                        <span className={trade.pnlPips >= 0 ? 'text-profit-bright' : 'text-loss-bright'}>
                          {trade.pnlPips >= 0 ? '+' : ''}{trade.pnlPips.toFixed(1)}p
                        </span>
                      </td>

                      {/* Exit Reason */}
                      <td className="py-2.5 px-3.5 text-center whitespace-nowrap">
                        <span
                          className={`rounded border px-1.5 py-0.5 text-[10px] font-medium ${
                            trade.exitReason?.includes('TP')
                              ? 'border-profit/30 bg-profit/10 text-profit-bright'
                              : trade.exitReason?.includes('SL')
                              ? 'border-loss/30 bg-loss/10 text-loss-bright'
                              : 'border-white/[0.08] bg-white/[0.03] text-ink-muted'
                          }`}
                        >
                          {trade.exitReason || 'CLOSED'}
                        </span>
                      </td>

                      {/* Closed Time */}
                      <td className="py-2.5 px-3.5 text-right whitespace-nowrap text-[10px] text-ink-faint">
                        {trade.closedAt
                          ? new Date(trade.closedAt).toLocaleString('en-GB', {
                              timeZone: 'UTC',
                              month: 'short',
                              day: 'numeric',
                              hour: '2-digit',
                              minute: '2-digit',
                            }) + ' UTC'
                          : '--'}
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
          )
        )}
      </div>
    </div>
  );
};
