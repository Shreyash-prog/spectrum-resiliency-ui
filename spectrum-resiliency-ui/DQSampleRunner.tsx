import React, { useEffect, useRef, useState } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import {
  PlayCircle,
  X,
  AlertCircle,
  CheckCircle2,
  Database,
  Clock,
  TrendingDown,
  Calendar,
  Columns,
} from 'lucide-react';
import toast from 'react-hot-toast';
import { api } from '../../api/client';
import { EHConfigPayload } from '../../types';

interface Props {
  open: boolean;
  onClose: () => void;
  payload: EHConfigPayload;
}

interface SampleResult {
  ok: boolean;
  error?: string;
  window_start?: string;
  window_end?: string;
  total_rows?: number;
  failed_rows?: number;
  passed_rows?: number;
  pct_failed?: number;
  pct_passed?: number;
  elapsed_ms?: number;
  sample_size_cap?: number;
  truncated?: boolean;
  error_distribution?: Array<{ error_code: string; count: number }>;
  sample_failed?: Record<string, any>[];
  sample_passed?: Record<string, any>[];
  sql_attempted?: string;
}

/**
 * Modal that triggers a DQ run on a sample window and shows what would
 * pass / fail. Works on UNSAVED configs too — backend regenerates the
 * DQ SQL from current rules.
 */
export default function DQSampleRunner({ open, onClose, payload }: Props) {
  const p = payload as any;
  const [result, setResult] = useState<SampleResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [winStart, setWinStart] = useState((p.load_start as string) || '');
  const [winEnd, setWinEnd] = useState((p.load_end as string) || '');
  const [sampleSize, setSampleSize] = useState(5000);
  const [tab, setTab] = useState<'failed' | 'passed' | 'sql'>('failed');

  // Date column picker — defaults to partition_key (or SNAPSHOT_DT) and
  // can be overridden from the source-table's date columns.
  const [dateColumns, setDateColumns] = useState<{ name: string; type: string }[]>([]);
  const [dateColumn, setDateColumn] = useState<string>(
    (p.partition_key as string) || ''                                /* v43-date-column */,
  );
  const [dateColsLoaded, setDateColsLoaded] = useState(false);  // v43-date-column

  const bodyRef = useRef<HTMLDivElement>(null);
  const resultsRef = useRef<HTMLDivElement>(null);

  // Fetch source-table date columns when the modal opens.
  useEffect(() => {
    // v43-date-column: fetch source-table date columns when the modal
    // opens. Pass `source_system` as the Oracle connection so we hit
    // the right DB when the source is on a non-default connection.
    // Default order:
    //   1. existing selection if it's in the returned list
    //   2. SNAPSHOT_DT exact match
    //   3. partition_key from the form
    //   4. backend's suggested_column
    //   5. first column in the list
    if (!open) return;
    const sch = (payload as any).source_schema;
    const tbl = (payload as any).source_table;
    const sys = (payload as any).source_system;
    const partKey = (payload as any).partition_key;
    setDateColsLoaded(false);
    if (!sch || !tbl) return;
    let cancelled = false;
    (async () => {
      try {
        const r: any = await (api as any).describeTargetTable?.(sch, tbl, sys);
        if (cancelled) return;
        const cols = (r && r.date_columns) || [];
        setDateColumns(cols);
        setDateColsLoaded(true);
        if (cols.length === 0) {
          setDateColumn('');
          return;
        }
        const names: string[] = cols.map((c: any) => String(c.name || c.column_name).toUpperCase());
        const has = (n: string) => names.includes(String(n).toUpperCase());
        let next: string | null = null;
        if (dateColumn && has(dateColumn)) next = dateColumn.toUpperCase();
        else if (has('SNAPSHOT_DT')) next = 'SNAPSHOT_DT';
        else if (partKey && has(partKey)) next = String(partKey).toUpperCase();
        else if (r?.suggested_column && has(r.suggested_column)) next = String(r.suggested_column).toUpperCase();
        else next = names[0];
        setDateColumn(next || '');
      } catch {
        if (!cancelled) {
          setDateColumns([]);
          setDateColsLoaded(true);
        }
      }
    })();
    return () => { cancelled = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, (payload as any).source_schema, (payload as any).source_table, (payload as any).source_system]);

  const scrollToResults = () => {
    requestAnimationFrame(() => {
      if (resultsRef.current && bodyRef.current) {
        const top = resultsRef.current.offsetTop - bodyRef.current.offsetTop - 8;
        bodyRef.current.scrollTo({ top, behavior: 'smooth' });
      }
    });
  };

  const run = async () => {
    if (!p.source_schema || !p.source_table) {
      toast.error('Source Schema and Source Table are required.');
      return;
    }
    if (!p.dq_rules?.length) {
      toast.error('Add at least one DQ rule before running.');
      return;
    }
    setBusy(true);
    setResult(null);
    try {
      const r = await api.dqSample(payload, {
        window_start: winStart || undefined,
        window_end:   winEnd   || undefined,
        sample_size:  sampleSize,
        date_column:  dateColumn || undefined,
        connection:   (payload as any).source_system || undefined,    // v43-dqsample-conn
      } as any);
      setResult(r);
      if (!r.ok) toast.error(r.error || 'DQ run failed');
      else toast.success(`Scanned ${r.total_rows} rows in ${r.elapsed_ms}ms`);
      scrollToResults();
    } catch (e: any) {
      // Surface FastAPI detail string instead of axios's generic 400 message.
      const detail = e?.response?.data?.detail;
      const msg =
        typeof detail === 'string'
          ? detail
          : Array.isArray(detail)
            ? detail.map((d: any) => d?.msg || JSON.stringify(d)).join('; ')
            : (e?.message || 'DQ run failed');
      toast.error(msg);
      setResult({ ok: false, error: msg });
      scrollToResults();
    } finally {
      setBusy(false);
    }
  };

  return (
    <AnimatePresence>
      {open && (
        <motion.div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4 backdrop-blur-sm"
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          onClick={onClose}
        >
          <motion.div
            className="flex max-h-[95vh] w-full max-w-5xl flex-col overflow-hidden rounded-2xl border border-accent/30 bg-cox-950/95 shadow-2xl"
            initial={{ scale: 0.95, y: 20 }}
            animate={{ scale: 1, y: 0 }}
            exit={{ scale: 0.95, y: 20 }}
            onClick={(e) => e.stopPropagation()}
          >
            {/* Header */}
            <div className="flex items-center justify-between border-b border-cox-500/25 bg-cox-700/30 px-5 py-3">
              <div className="flex items-center gap-2">
                <Database className="h-5 w-5 text-accent" />
                <h3 className="font-display text-lg font-semibold text-white">
                  Run DQ on Sample
                </h3>
                <span className="badge-info text-[10px]">
                  {p.source_schema}.{p.source_table}
                </span>
              </div>
              <button
                type="button"
                onClick={onClose}
                className="rounded-md p-1 text-cox-200/60 hover:bg-white/5 hover:text-white"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            {/* Controls — 4 fields + Run button */}
            <div className="grid gap-3 border-b border-cox-500/25 bg-black/20 p-4 lg:grid-cols-5">
              <div>
                <label className="field-label flex items-center gap-1">
                  <Calendar className="h-3 w-3" /> Window Start
                </label>
                <input
                  type="date"
                  className="field-input"
                  value={winStart}
                  onChange={(e) => setWinStart(e.target.value)}
                />
              </div>
              <div>
                <label className="field-label flex items-center gap-1">
                  <Calendar className="h-3 w-3" /> Window End
                </label>
                <input
                  type="date"
                  className="field-input"
                  value={winEnd}
                  onChange={(e) => setWinEnd(e.target.value)}
                />
              </div>
              <div>
                <label className="field-label flex items-center gap-1">
                  <Columns className="h-3 w-3" /> Date Column
                </label>
                <select
                  className="field-input font-mono"
                  value={dateColumn}
                  onChange={(e) => setDateColumn(e.target.value)}
                >
                  {!dateColumns.find((c) => c.name === dateColumn) && (
                    <option value={dateColumn}>{dateColumn || ''}</option>
                  )}
                  {dateColumns.map((c) => (
                    <option key={c.name} value={c.name}>
                      {c.name}{c.type ? ` (${c.type})` : ''}
                    </option>
                  ))}
                </select>
                <p className="field-help">
                  {/* v43-date-column: distinguish three states */}
                  {dateColumns.length > 0
                    ? `${dateColumns.length} date column${dateColumns.length === 1 ? '' : 's'} on source`
                    : (!(payload as any).source_schema || !(payload as any).source_table)
                      ? 'set Source Schema/Table to auto-populate'
                      : dateColsLoaded
                        ? 'No date/timestamp columns found for this table.'
                        : 'Loading date columns...'}
                </p>
              </div>
              <div>
                <label className="field-label">Sample Cap</label>
                <input
                  type="number"
                  className="field-input"
                  min={100}
                  max={50000}
                  step={100}
                  value={sampleSize}
                  onChange={(e) => setSampleSize(Number(e.target.value))}
                />
                <p className="field-help">100 – 50 000 rows</p>
              </div>
              <div className="flex items-end">
                <button
                  type="button"
                  onClick={run}
                  disabled={busy}
                  className="btn-primary flex w-full items-center justify-center gap-2 text-sm"
                >
                  <PlayCircle className="h-4 w-4" />
                  {busy ? 'Running…' : 'Run DQ Sample'}
                </button>
              </div>
            </div>

            {/* Body */}
            <div ref={bodyRef} className="flex-1 overflow-y-auto p-5">
              {/* Pre-emptive notice when there's no saved DQ SQL on the payload —
                  helpful for context, but the backend now regenerates from
                  current rules, so this isn't a blocker. */}
              {!p.dq_sql && p.dq_rules?.length > 0 && (
                <div className="mb-4 flex items-start gap-2 rounded-xl border border-sky-400/30 bg-sky-500/5 p-3 text-xs text-sky-100/85">
                  <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-sky-300" />
                  <div>
                    <p className="font-semibold text-sky-200">Live preview</p>
                    <p className="mt-0.5 leading-relaxed text-sky-100/80">
                      DQ SQL will be generated from your current rules and run against
                      the source. Save the configuration when satisfied.
                    </p>
                  </div>
                </div>
              )}

              {!result && !busy && (
                <div className="rounded-xl border border-dashed border-cox-500/30 bg-black/20 p-10 text-center">
                  <Database className="mx-auto h-10 w-10 text-cox-200/40" />
                  <p className="mt-3 text-sm text-cox-100/70">
                    Pick a window, date column, and sample cap, then click "Run DQ Sample".
                  </p>
                  <p className="mt-2 text-xs text-cox-200/50">
                    Read-only · capped at {sampleSize.toLocaleString()} rows
                  </p>
                </div>
              )}

              {busy && (
                <div className="flex items-center justify-center py-16">
                  <motion.div
                    animate={{ rotate: 360 }}
                    transition={{ repeat: Infinity, duration: 1, ease: 'linear' }}
                    className="h-8 w-8 rounded-full border-2 border-accent border-t-transparent"
                  />
                </div>
              )}

              <div ref={resultsRef} />

              {result && !result.ok && (
                <div className="rounded-xl border border-danger/40 bg-danger/10 p-4">
                  <div className="flex items-center gap-2 text-danger">
                    <AlertCircle className="h-5 w-5" />
                    <h4 className="font-semibold">Run failed</h4>
                  </div>
                  <p className="mt-2 font-mono text-xs text-cox-100/80">{result.error}</p>
                  {result.sql_attempted && (
                    <details className="mt-3">
                      <summary className="cursor-pointer text-xs text-cox-200/60 hover:text-white">
                        Show attempted SQL
                      </summary>
                      <pre className="mt-2 overflow-auto rounded bg-black/50 p-2 text-[10px] text-cox-100/80">
                        {result.sql_attempted}
                      </pre>
                    </details>
                  )}
                </div>
              )}

              {result?.ok && (
                <div className="space-y-4">
                  <div className="grid gap-3 md:grid-cols-4">
                    <KPI
                      icon={<Database className="h-4 w-4 text-accent" />}
                      label="Rows scanned"
                      value={result.total_rows!.toLocaleString()}
                      hint={result.truncated ? `(capped at ${result.sample_size_cap})` : ''}
                    />
                    <KPI
                      icon={<CheckCircle2 className="h-4 w-4 text-success" />}
                      label="Passed"
                      value={`${result.passed_rows!.toLocaleString()} (${result.pct_passed}%)`}
                      accent="success"
                    />
                    <KPI
                      icon={<TrendingDown className="h-4 w-4 text-danger" />}
                      label="Failed"
                      value={`${result.failed_rows!.toLocaleString()} (${result.pct_failed}%)`}
                      accent="danger"
                    />
                    <KPI
                      icon={<Clock className="h-4 w-4 text-cox-200" />}
                      label="Elapsed"
                      value={`${result.elapsed_ms} ms`}
                    />
                  </div>

                  {(result.error_distribution || []).length > 0 && (
                    <div className="rounded-xl border border-danger/30 bg-danger/5 p-4">
                      <h4 className="mb-2 flex items-center gap-2 text-sm font-semibold text-danger">
                        <AlertCircle className="h-4 w-4" />
                        Error Code Distribution (top {result.error_distribution!.length})
                      </h4>
                      <div className="space-y-1">
                        {result.error_distribution!.map((e) => {
                          const max = Math.max(...result.error_distribution!.map((x) => x.count));
                          const pct = (e.count / max) * 100;
                          return (
                            <div key={e.error_code} className="flex items-center gap-2 text-xs">
                              <code className="w-56 shrink-0 truncate font-mono text-danger/90">
                                {e.error_code}
                              </code>
                              <div className="flex-1 overflow-hidden rounded-full bg-black/30">
                                <div
                                  className="h-1.5 rounded-full bg-gradient-to-r from-danger/60 to-danger"
                                  style={{ width: `${pct}%` }}
                                />
                              </div>
                              <span className="w-12 text-right font-mono text-cox-100">
                                {e.count}
                              </span>
                            </div>
                          );
                        })}
                      </div>
                    </div>
                  )}

                  <div>
                    <div className="flex gap-1 border-b border-cox-500/25">
                      <TabBtn active={tab === 'failed'} onClick={() => setTab('failed')}>
                        Failed Rows ({(result.sample_failed || []).length})
                      </TabBtn>
                      <TabBtn active={tab === 'passed'} onClick={() => setTab('passed')}>
                        Passed Rows ({(result.sample_passed || []).length})
                      </TabBtn>
                      <TabBtn active={tab === 'sql'} onClick={() => setTab('sql')}>
                        SQL
                      </TabBtn>
                    </div>

                    <div className="mt-3">
                      {tab === 'failed' && (
                        <SampleTable
                          rows={result.sample_failed || []}
                          highlightCols={['ERROR_CODE', 'ERROR_MSG']}
                          emptyMsg="No failing rows in sample."
                        />
                      )}
                      {tab === 'passed' && (
                        <SampleTable
                          rows={result.sample_passed || []}
                          emptyMsg="No passing rows in sample."
                        />
                      )}
                      {tab === 'sql' && (
                        <pre className="overflow-auto rounded-lg bg-black/60 p-3 font-mono text-[10px] leading-5 text-cox-100/85">
                          {result.sql_attempted || '(no sql captured)'}
                        </pre>
                      )}
                    </div>
                  </div>
                </div>
              )}
            </div>
          </motion.div>
        </motion.div>
      )}
    </AnimatePresence>
  );
}

function KPI({
  icon, label, value, hint, accent,
}: {
  icon: React.ReactNode;
  label: string;
  value: string;
  hint?: string;
  accent?: 'success' | 'danger';
}) {
  const accentCls =
    accent === 'success'
      ? 'border-success/30 bg-success/5'
      : accent === 'danger'
      ? 'border-danger/30 bg-danger/5'
      : 'border-cox-500/25 bg-black/20';
  return (
    <div className={`rounded-xl border p-3 ${accentCls}`}>
      <div className="flex items-center gap-1.5 text-[10px] uppercase tracking-widest text-cox-200/70">
        {icon} {label}
      </div>
      <div className="mt-1 font-mono text-xl font-bold text-white">{value}</div>
      {hint && <div className="mt-0.5 text-[10px] text-cox-200/50">{hint}</div>}
    </div>
  );
}

function TabBtn({
  active, onClick, children,
}: {
  active: boolean;
  onClick: () => void;
  children: React.ReactNode;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={`px-3 py-1.5 text-xs transition ${
        active
          ? 'border-b-2 border-accent text-white'
          : 'text-cox-200/60 hover:text-white'
      }`}
    >
      {children}
    </button>
  );
}

function SampleTable({
  rows, highlightCols = [], emptyMsg,
}: {
  rows: Record<string, any>[];
  highlightCols?: string[];
  emptyMsg: string;
}) {
  if (rows.length === 0) {
    return (
      <div className="rounded-xl border border-dashed border-cox-500/30 bg-black/20 p-6 text-center text-xs text-cox-200/60">
        {emptyMsg}
      </div>
    );
  }
  const cols = Object.keys(rows[0]);
  return (
    <div className="overflow-x-auto rounded-lg border border-cox-500/25">
      <table className="min-w-full divide-y divide-cox-500/20 text-[11px]">
        <thead className="bg-cox-700/30">
          <tr>
            {cols.map((c) => (
              <th
                key={c}
                className={`whitespace-nowrap px-2 py-1.5 text-left font-mono uppercase tracking-wider ${
                  highlightCols.includes(c) ? 'text-danger' : 'text-cox-100'
                }`}
              >
                {c}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y divide-cox-500/10">
          {rows.map((r, i) => (
            <tr key={i} className="hover:bg-white/5">
              {cols.map((c) => (
                <td
                  key={c}
                  className={`whitespace-nowrap px-2 py-1.5 font-mono ${
                    highlightCols.includes(c) ? 'text-danger/90' : 'text-cox-100/85'
                  }`}
                >
                  {r[c] === null || r[c] === undefined ? (
                    <span className="text-cox-200/40">NULL</span>
                  ) : (
                    String(r[c]).slice(0, 60)
                  )}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
