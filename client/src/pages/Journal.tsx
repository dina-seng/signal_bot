import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  ArrowLeft,
  BookOpen,
  CheckCircle2,
  AlertCircle,
  Pencil,
  Trash2,
  Plus,
  TrendingUp,
  TrendingDown,
  Loader2,
  X,
} from 'lucide-react';
import {
  quantViewApi,
  type JournalDirection,
  type TradeJournalCreate,
  type TradeJournalEntry,
} from '../services/api';
import { useAuth } from '../contexts/AuthContext';

interface FormState {
  symbol: string;
  direction: JournalDirection;
  entry_price: string;
  exit_price: string;
  stop_loss: string;
  take_profit: string;
  pnl_percent: string;
  strategy: string;
  emotion: string;
  notes: string;
}

const emptyForm = (): FormState => ({
  symbol: 'XAU/USD',
  direction: 'LONG',
  entry_price: '',
  exit_price: '',
  stop_loss: '',
  take_profit: '',
  pnl_percent: '',
  strategy: 'SMC',
  emotion: '',
  notes: '',
});

const inputClass =
  'w-full rounded-lg bg-[#0B0E11] border border-white/10 px-3 py-2 text-sm text-slate-100 placeholder-slate-600 outline-none focus:border-purple-500/60 focus:ring-1 focus:ring-purple-500/30 transition-colors';
const labelClass = 'block text-[11px] font-semibold uppercase tracking-wider text-slate-400 mb-1.5';

const optionalNumber = (value: string): number | null => {
  const trimmed = value.trim();
  if (!trimmed) return null;
  const parsed = Number(trimmed);
  return Number.isFinite(parsed) ? parsed : null;
};

const formatPrice = (value: number | null): string =>
  value === null ? '—' : value.toLocaleString(undefined, { maximumFractionDigits: 2 });

const formatDate = (value: string): string => {
  const date = new Date(value);
  return Number.isNaN(date.getTime())
    ? value
    : date.toLocaleString(undefined, {
        year: 'numeric',
        month: 'short',
        day: '2-digit',
        hour: '2-digit',
        minute: '2-digit',
      });
};

export const Journal: React.FC = () => {
  const { user } = useAuth();
  const [entries, setEntries] = useState<TradeJournalEntry[]>([]);
  const [form, setForm] = useState<FormState>(emptyForm);
  const [editingId, setEditingId] = useState<number | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [isSaving, setIsSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const loadEntries = useCallback(async () => {
    setIsLoading(true);
    setError(null);
    try {
      const res = await quantViewApi.getJournal(200, 0);
      setEntries(res.data);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to load journal entries.');
    } finally {
      setIsLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadEntries();
  }, [loadEntries]);

  const stats = useMemo(() => {
    const closed = entries.filter((entry) => typeof entry.pnl_percent === 'number');
    const wins = closed.filter((entry) => (entry.pnl_percent ?? 0) > 0).length;
    const average = closed.length
      ? closed.reduce((sum, entry) => sum + (entry.pnl_percent ?? 0), 0) / closed.length
      : 0;
    return { total: entries.length, wins, average };
  }, [entries]);

  const setField = <K extends keyof FormState>(key: K, value: FormState[K]) =>
    setForm((prev) => ({ ...prev, [key]: value }));

  const resetForm = () => {
    setForm(emptyForm());
    setEditingId(null);
  };

  const handleSubmit = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setError(null);
    setNotice(null);

    const entryPrice = Number(form.entry_price);
    if (!form.symbol.trim() || !Number.isFinite(entryPrice) || entryPrice <= 0) {
      setError('Symbol and a positive entry price are required.');
      return;
    }

    const payload: TradeJournalCreate = {
      symbol: form.symbol.trim(),
      direction: form.direction,
      entry_price: entryPrice,
      exit_price: optionalNumber(form.exit_price),
      stop_loss: optionalNumber(form.stop_loss),
      take_profit: optionalNumber(form.take_profit),
      pnl_percent: optionalNumber(form.pnl_percent),
      strategy: form.strategy.trim() || null,
      emotion: form.emotion.trim() || null,
      notes: form.notes.trim() || null,
    };

    setIsSaving(true);
    try {
      if (editingId !== null) {
        await quantViewApi.updateJournalEntry(editingId, payload);
        setNotice('Journal entry updated.');
      } else {
        await quantViewApi.createJournalEntry(payload);
        setNotice('Trade logged to your journal.');
      }
      resetForm();
      await loadEntries();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to save the journal entry.');
    } finally {
      setIsSaving(false);
    }
  };

  const handleEdit = (entry: TradeJournalEntry) => {
    setEditingId(entry.id);
    setForm({
      symbol: entry.symbol,
      direction: entry.direction,
      entry_price: String(entry.entry_price),
      exit_price: entry.exit_price === null ? '' : String(entry.exit_price),
      stop_loss: entry.stop_loss === null ? '' : String(entry.stop_loss),
      take_profit: entry.take_profit === null ? '' : String(entry.take_profit),
      pnl_percent: entry.pnl_percent === null ? '' : String(entry.pnl_percent),
      strategy: entry.strategy ?? '',
      emotion: entry.emotion ?? '',
      notes: entry.notes ?? '',
    });
    setNotice(null);
    window.scrollTo({ top: 0, behavior: 'smooth' });
  };

  const handleDelete = async (entry: TradeJournalEntry) => {
    if (!window.confirm(`Delete journal entry #${entry.id} for ${entry.symbol}?`)) return;
    setError(null);
    setNotice(null);
    try {
      await quantViewApi.deleteJournalEntry(entry.id);
      if (editingId === entry.id) resetForm();
      setNotice('Journal entry deleted.');
      await loadEntries();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to delete the journal entry.');
    }
  };

  return (
    <div className="min-h-screen bg-[#0B0E11] text-slate-200 font-sans selection:bg-purple-500/30">
      <header className="sticky top-0 z-30 border-b border-white/5 bg-[#0B0E11]/85 backdrop-blur-xl">
        <div className="mx-auto flex max-w-7xl items-center justify-between gap-3 px-4 py-3 sm:px-6 lg:px-8">
          <div className="flex items-center gap-3">
            <div className="flex h-9 w-9 items-center justify-center rounded-lg border border-purple-500/30 bg-purple-500/10 text-purple-300">
              <BookOpen className="h-5 w-5" />
            </div>
            <div>
              <h1 className="text-base font-semibold text-white">Trading Journal</h1>
              <p className="text-[11px] text-slate-500">
                Private trade log &amp; psychology notes{user?.username ? ` · @${user.username}` : ''}
              </p>
            </div>
          </div>
          <nav className="flex items-center gap-2 text-xs">
            <Link
              to="/dashboard"
              className="flex items-center gap-1.5 rounded-lg border border-white/10 bg-white/5 px-3 py-2 text-slate-300 hover:border-purple-500/40 hover:text-white transition-colors"
            >
              <ArrowLeft className="h-3.5 w-3.5" /> Dashboard
            </Link>
            <Link
              to="/news"
              className="hidden rounded-lg border border-white/10 bg-white/5 px-3 py-2 text-slate-300 hover:border-purple-500/40 hover:text-white transition-colors sm:block"
            >
              News
            </Link>
          </nav>
        </div>
      </header>

      <main className="mx-auto max-w-7xl space-y-6 px-4 py-8 sm:px-6 lg:px-8">
        {/* Summary strip */}
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
          {[
            { label: 'Total Entries', value: String(stats.total), icon: BookOpen },
            { label: 'Winning Trades', value: String(stats.wins), icon: TrendingUp },
            {
              label: 'Average P&L',
              value: `${stats.average >= 0 ? '+' : ''}${stats.average.toFixed(2)}%`,
              icon: stats.average >= 0 ? TrendingUp : TrendingDown,
            },
          ].map(({ label, value, icon: Icon }) => (
            <div key={label} className="rounded-xl border border-white/5 bg-[#131722] p-4">
              <div className="flex items-center justify-between">
                <span className="text-[10px] font-semibold uppercase tracking-widest text-slate-500">{label}</span>
                <Icon className={`h-4 w-4 ${label === 'Average P&L' && stats.average < 0 ? 'text-rose-400' : 'text-emerald-400'}`} />
              </div>
              <p className="mt-2 text-2xl font-semibold text-white">{value}</p>
            </div>
          ))}
        </div>

        {error && (
          <div role="alert" className="flex items-start gap-2 rounded-lg border border-rose-500/30 bg-rose-500/10 px-4 py-3 text-sm text-rose-200">
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
            <span className="flex-1">{error}</span>
            <button onClick={() => void loadEntries()} className="rounded border border-rose-400/30 px-2 py-1 text-xs hover:bg-rose-500/15">
              Retry
            </button>
          </div>
        )}
        {notice && (
          <div role="status" className="flex items-center gap-2 rounded-lg border border-emerald-500/30 bg-emerald-500/10 px-4 py-3 text-sm text-emerald-200">
            <CheckCircle2 className="h-4 w-4" /> {notice}
          </div>
        )}

        {/* Structured entry form */}
        <section className="rounded-xl border border-white/5 bg-[#131722] p-5">
          <div className="mb-5 flex items-center justify-between gap-3 border-b border-white/5 pb-4">
            <div>
              <h2 className="text-sm font-semibold text-white">
                {editingId === null ? 'Log a Trade' : `Editing entry #${editingId}`}
              </h2>
              <p className="mt-0.5 text-[11px] text-slate-500">
                Execution details and the mindset behind the setup. Only you can read these notes.
              </p>
            </div>
            {editingId !== null && (
              <button
                type="button"
                onClick={resetForm}
                className="flex items-center gap-1.5 rounded-lg border border-white/10 px-3 py-1.5 text-xs text-slate-300 hover:text-white"
              >
                <X className="h-3.5 w-3.5" /> Cancel edit
              </button>
            )}
          </div>

          <form onSubmit={handleSubmit} className="space-y-5">
            <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
              <div>
                <label className={labelClass} htmlFor="journal-symbol">Symbol</label>
                <input id="journal-symbol" className={inputClass} value={form.symbol} onChange={(e) => setField('symbol', e.target.value)} placeholder="XAU/USD" />
              </div>
              <div>
                <label className={labelClass} htmlFor="journal-direction">Direction</label>
                <select id="journal-direction" className={inputClass} value={form.direction} onChange={(e) => setField('direction', e.target.value as JournalDirection)}>
                  <option value="LONG">LONG</option>
                  <option value="SHORT">SHORT</option>
                </select>
              </div>
              <div>
                <label className={labelClass} htmlFor="journal-entry">Entry Price</label>
                <input id="journal-entry" type="number" step="any" className={inputClass} value={form.entry_price} onChange={(e) => setField('entry_price', e.target.value)} placeholder="0.00" required />
              </div>
              <div>
                <label className={labelClass} htmlFor="journal-exit">Exit Price</label>
                <input id="journal-exit" type="number" step="any" className={inputClass} value={form.exit_price} onChange={(e) => setField('exit_price', e.target.value)} placeholder="Optional" />
              </div>
              <div>
                <label className={labelClass} htmlFor="journal-sl">Stop Loss</label>
                <input id="journal-sl" type="number" step="any" className={inputClass} value={form.stop_loss} onChange={(e) => setField('stop_loss', e.target.value)} placeholder="Optional" />
              </div>
              <div>
                <label className={labelClass} htmlFor="journal-tp">Take Profit</label>
                <input id="journal-tp" type="number" step="any" className={inputClass} value={form.take_profit} onChange={(e) => setField('take_profit', e.target.value)} placeholder="Optional" />
              </div>
              <div>
                <label className={labelClass} htmlFor="journal-pnl">P&amp;L %</label>
                <input id="journal-pnl" type="number" step="any" className={inputClass} value={form.pnl_percent} onChange={(e) => setField('pnl_percent', e.target.value)} placeholder="e.g. -1.25" />
              </div>
              <div>
                <label className={labelClass} htmlFor="journal-strategy">Strategy</label>
                <input id="journal-strategy" className={inputClass} value={form.strategy} onChange={(e) => setField('strategy', e.target.value)} placeholder="SMC / ORB" />
              </div>
            </div>

            <div>
              <label className={labelClass} htmlFor="journal-emotion">Emotion at Entry</label>
              <input id="journal-emotion" className={inputClass} value={form.emotion} onChange={(e) => setField('emotion', e.target.value)} placeholder="Focused / FOMO / Hesitant…" />
            </div>

            <div>
              <label className={labelClass} htmlFor="journal-notes">Notes</label>
              <textarea
                id="journal-notes"
                rows={4}
                className={`${inputClass} resize-y`}
                value={form.notes}
                onChange={(e) => setField('notes', e.target.value)}
                placeholder="What was the setup? Did you follow the plan? What would you change?"
              />
            </div>

            <div className="flex justify-end">
              <button
                type="submit"
                disabled={isSaving}
                className="flex items-center gap-2 rounded-lg bg-gradient-to-r from-violet-600 to-indigo-600 px-5 py-2.5 text-sm font-semibold text-white shadow-[0_0_20px_-8px_rgba(124,58,237,0.9)] transition-opacity hover:opacity-90 disabled:cursor-wait disabled:opacity-60"
              >
                {isSaving ? <Loader2 className="h-4 w-4 animate-spin" /> : <Plus className="h-4 w-4" />}
                {editingId === null ? 'Save Entry' : 'Update Entry'}
              </button>
            </div>
          </form>
        </section>

        {/* Past trades */}
        <section className="space-y-3">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-semibold text-white">Past Trades</h2>
            <span className="text-[11px] text-slate-500">{entries.length} entries</span>
          </div>

          {isLoading ? (
            <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
              {[0, 1, 2].map((key) => (
                <div key={key} className="animate-pulse rounded-xl border border-white/5 bg-[#131722] p-5">
                  <div className="h-4 w-1/3 rounded bg-white/10" />
                  <div className="mt-4 h-8 w-2/3 rounded bg-white/10" />
                  <div className="mt-4 h-3 w-full rounded bg-white/5" />
                  <div className="mt-2 h-3 w-4/5 rounded bg-white/5" />
                </div>
              ))}
            </div>
          ) : entries.length === 0 ? (
            <div className="rounded-xl border border-dashed border-white/10 bg-[#131722]/50 px-6 py-14 text-center">
              <BookOpen className="mx-auto h-8 w-8 text-slate-600" />
              <p className="mt-3 text-sm text-slate-300">No journal entries yet.</p>
              <p className="mt-1 text-xs text-slate-500">Log your first trade above to start building the habit.</p>
            </div>
          ) : (
            <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
              {entries.map((entry) => {
                const pnl = entry.pnl_percent;
                const positive = pnl !== null && pnl > 0;
                return (
                  <article key={entry.id} className="flex flex-col rounded-xl border border-white/5 bg-[#131722] p-5 transition-colors hover:border-purple-500/30">
                    <div className="flex items-start justify-between gap-2">
                      <div>
                        <div className="flex items-center gap-2">
                          <span className="text-sm font-semibold text-white">{entry.symbol}</span>
                          <span className={`rounded border px-1.5 py-0.5 text-[9px] font-bold uppercase tracking-wider ${
                            entry.direction === 'LONG'
                              ? 'border-emerald-500/30 bg-emerald-500/10 text-emerald-400'
                              : 'border-rose-500/30 bg-rose-500/10 text-rose-400'
                          }`}>
                            {entry.direction}
                          </span>
                        </div>
                        <p className="mt-1 text-[11px] text-slate-500">{formatDate(entry.created_at)}</p>
                      </div>
                      <div className="flex gap-1">
                        <button onClick={() => handleEdit(entry)} title="Edit entry" className="rounded-lg border border-white/10 p-1.5 text-slate-400 hover:text-white hover:border-purple-500/40">
                          <Pencil className="h-3.5 w-3.5" />
                        </button>
                        <button onClick={() => void handleDelete(entry)} title="Delete entry" className="rounded-lg border border-white/10 p-1.5 text-slate-400 hover:text-rose-400 hover:border-rose-500/40">
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    </div>

                    <div className="mt-4 grid grid-cols-2 gap-x-4 gap-y-2 text-xs">
                      <div><span className="text-slate-500">Entry</span><p className="font-mono text-slate-200">{formatPrice(entry.entry_price)}</p></div>
                      <div><span className="text-slate-500">Exit</span><p className="font-mono text-slate-200">{formatPrice(entry.exit_price)}</p></div>
                      <div><span className="text-slate-500">SL</span><p className="font-mono text-slate-200">{formatPrice(entry.stop_loss)}</p></div>
                      <div><span className="text-slate-500">TP</span><p className="font-mono text-slate-200">{formatPrice(entry.take_profit)}</p></div>
                    </div>

                    <div className="mt-4 flex items-center justify-between border-t border-white/5 pt-3">
                      <span className="text-[10px] uppercase tracking-widest text-slate-500">{entry.strategy || 'No strategy tag'}</span>
                      <span className={`font-mono text-sm font-semibold ${pnl === null ? 'text-slate-400' : positive ? 'text-emerald-400' : 'text-rose-400'}`}>
                        {pnl === null ? 'Open' : `${positive ? '+' : ''}${pnl.toFixed(2)}%`}
                      </span>
                    </div>

                    {entry.emotion && (
                      <p className="mt-3 text-[11px] text-purple-300">Mindset: {entry.emotion}</p>
                    )}
                    {entry.notes && (
                      <p className="mt-2 whitespace-pre-wrap text-xs leading-relaxed text-slate-400">{entry.notes}</p>
                    )}
                  </article>
                );
              })}
            </div>
          )}
        </section>
      </main>
    </div>
  );
};

export default Journal;
