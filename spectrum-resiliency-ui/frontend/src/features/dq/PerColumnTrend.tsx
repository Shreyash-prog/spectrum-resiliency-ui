/* eslint-disable @typescript-eslint/no-explicit-any */
// Load trending - per-column view: every selected column across the chosen
// days (or specific dates): present, NULL, negative, zero and distinct counts.
import { useEffect, useMemo, useState } from 'react'
import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { Area, AreaChart, CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import '@/lib/chartMotion'
import { AlertTriangle, ArrowDown, ArrowUp, Check, ChevronDown, Columns3, Search } from 'lucide-react'
import { api } from '@/lib/api'
import { useAuth } from '@/lib/auth'
import { useEnv } from '@/lib/env'
import { downloadCsv, downloadReport, slug, type Report, type Tone } from '@/lib/report'
import { cn, compactNum } from '@/lib/utils'
import { Badge, Button, Card, CardHeader, EmptyState, Input, Segmented, Select, Switch } from '@/components/ui/core'
import { axis, Busy, QueryLoading } from './common'
import { NumberSetting } from './trendKit'
import { DownloadMenu } from '@/components/ui/download-menu'
import { usePopover } from '@/components/ui/overlay'
import { ChartFrame } from '@/components/charts/ChartFrame'
import { specFromRows } from '@/lib/chartSpec'
import { motionOff } from '@/lib/motionPref'

type Metric = 'null_pct' | 'neg_pct' | 'zero_pct' | 'nulls' | 'negs' | 'zeros' | 'notnull' | 'distinct'
const METRICS: { value: Metric; label: string; help: string }[] = [
  { value: 'null_pct', label: 'Null %', help: 'Share of rows where the column is NULL' },
  { value: 'neg_pct', label: 'Neg %', help: 'Share of rows below zero (number columns only)' },
  { value: 'zero_pct', label: 'Zero %', help: 'Share of rows equal to zero (number columns only)' },
  { value: 'nulls', label: 'Nulls', help: 'Rows where the column is NULL' },
  { value: 'negs', label: 'Negatives', help: 'Rows below zero (number columns only)' },
  { value: 'zeros', label: 'Zeros', help: 'Rows equal to zero (number columns only)' },
  { value: 'notnull', label: 'Present', help: 'Rows where the column has a value' },
  { value: 'distinct', label: 'Distinct', help: 'How many different values (slower to compute)' },
]
const CHUNK = 400
const PCT_OF: Partial<Record<Metric, string>> = { null_pct: 'nulls', neg_pct: 'negs', zero_pct: 'zeros' }
const isPct = (m: Metric) => m in PCT_OF

function value(row: any, col: string, m: Metric): number | null {
  const base = PCT_OF[m]
  if (base) {
    const n = row[`${col}_${base}`]
    return n == null || !row.__rows ? null : Math.round((n / row.__rows) * 10000) / 100
  }
  const v = row[`${col}_${m}`]
  return v === undefined ? null : v
}
const fmt = (v: number | null, m: Metric) => (v == null ? 'n/a' : isPct(m) ? `${v}%` : v.toLocaleString())

export type ColumnSeries = { series: any[]; columns: any[]; window_start?: string; window_end?: string }

/** column-series for any number of columns (the API takes up to 400 per call), merged by day */
export async function fetchColumnSeries(q: Record<string, any>, cols: string[], distinct = false, onProgress?: (done: number, total: number) => void): Promise<ColumnSeries> {
  const chunks: string[][] = []
  for (let i = 0; i < cols.length; i += CHUNK) chunks.push(cols.slice(i, i + CHUNK))
  let done = 0
  onProgress?.(0, chunks.length)
  const parts = await Promise.all(chunks.map((c) => api<any>('/load-trending/column-series', { query: { ...q, columns: c, include_distinct: distinct } })
    .then((r) => { onProgress?.(++done, chunks.length); return r })))
  const byDay = new Map<string, any>()
  parts.forEach((p) => p.series.forEach((r: any) => byDay.set(r.day, { ...(byDay.get(r.day) || {}), ...r })))
  return { series: [...byDay.values()].sort((a, b) => String(a.day).localeCompare(String(b.day))), columns: parts.flatMap((p) => p.columns), window_start: parts[0]?.window_start, window_end: parts[0]?.window_end }
}

/** green (good) -> amber -> red (bad) */
function tint(v: number | null, lo: number, hi: number, m: Metric, redAt = 10): string {
  if (v == null) return 'rgb(var(--sunken))'
  let t = m === 'null_pct' ? Math.min(1, v / Math.max(0.01, redAt)) : hi > lo ? (v - lo) / (hi - lo) : 0
  if (m === 'notnull' || m === 'distinct') t = 1 - t
  const hue = 145 - 145 * t
  return `hsl(${hue} 72% ${50 + (1 - t) * 6}% / ${0.14 + 0.46 * t})`
}

export function PerColumnTrend({ schema, table, dateCol, conn, windowQ, totalRows, windowLabel, onData, onExcel }: {
  schema: string; table: string; dateCol: string; conn: string; windowQ: Record<string, any>; totalRows: number; windowLabel: string
  onData?: (d: ColumnSeries | null) => void; onExcel?: () => void
}) {
  const { env } = useEnv()
  const { user } = useAuth()
  const meta = useQuery({ queryKey: ['lt-vc', schema, table, conn], queryFn: () => api<any>('/load-trending/value-columns', { query: { schema, table, connection: conn } }), enabled: !!table, staleTime: 300_000 })
  const all: any[] = useMemo(() => (meta.data?.columns || []).filter((c: any) => c.name !== dateCol), [meta.data, dateCol])
  const [sel, setSel] = useState<string[]>([])
  const [metric, setMetric] = useState<Metric>('null_pct')
  const [numbers, setNumbers] = useState(true)
  const [sortMoved, setSortMoved] = useState(false)
  const [moveT, setMoveT] = useState('')
  const [redAt, setRedAt] = useState('')
  const [progress, setProgress] = useState<{ done: number; total: number } | null>(null)
  useEffect(() => { setSel(all.slice(0, 12).map((c) => c.name)) }, [all])
  const distinct = metric === 'distinct'
  const q = useQuery({
    queryKey: ['lt-cs', schema, table, dateCol, conn, sel.join(','), JSON.stringify(windowQ), distinct],
    enabled: !!(table && dateCol && sel.length),
    staleTime: 60_000,
    queryFn: () => fetchColumnSeries({ schema, table, date_column: dateCol, connection: conn, ...windowQ }, sel, distinct, (done, total) => setProgress({ done, total })),
    placeholderData: keepPreviousData,
  })
  const falls = metric === 'notnull' || metric === 'distinct'
  const moveDef = falls ? 20 : 50
  const moveLimit = moveT === '' ? moveDef : Number(moveT)
  useEffect(() => { setMoveT('') }, [falls])
  const d = q.data
  useEffect(() => { onData?.(d || null) }, [d, onData])
  const days: any[] = d?.series || []
  const rows = useMemo(() => {
    if (!d) return []
    const metaBy = new Map(d.columns.map((c: any) => [c.name, c]))
    return sel.filter((c) => metaBy.has(c)).map((c) => {
      const vals = days.map((r) => value(r, c, metric))
      const nums = vals.filter((v): v is number => v != null)
      const lastIdx = [...days.keys()].reverse().find((i) => days[i].__rows > 0 && vals[i] != null)
      const latest = lastIdx != null ? vals[lastIdx] : null
      const prior = nums.slice(0, Math.max(0, nums.length - 1))
      const avg = prior.length ? prior.reduce((a, b) => a + b, 0) / prior.length : null
      const change = latest != null && avg != null ? (avg === 0 ? (latest === 0 ? 0 : 100) : ((latest - avg) / Math.abs(avg)) * 100) : null
      const worse = change == null ? false : falls ? change < -moveLimit : change > moveLimit && (!isPct(metric) || (latest ?? 0) - (avg ?? 0) >= 1)
      return { c, meta: metaBy.get(c) as any, vals, lo: nums.length ? Math.min(...nums) : 0, hi: nums.length ? Math.max(...nums) : 0, latest, avg, change, worse, supported: nums.length > 0 }
    })
  }, [d, days, sel, metric, falls, moveLimit])
  const shown = sortMoved ? [...rows].sort((a, b) => Math.abs(b.change ?? 0) - Math.abs(a.change ?? 0)) : rows
  const moved = rows.filter((r) => r.worse).slice(0, 6)
  const heavy = totalRows * sel.length > 200_000_000
  const progressNote = `Profiling ${sel.length} column${sel.length === 1 ? '' : 's'}${progress && progress.total > 1 ? ` · batch ${Math.min(progress.done + 1, progress.total)} of ${progress.total}` : ''}`

  const report = (): Report => ({
    title: `Per-column trend: ${schema}.${table}`, kind: 'Per-column load trend', env, author: user?.email,
    subtitle: `${METRICS.find((m) => m.value === metric)!.label} for ${rows.length} columns · ${windowLabel} · date column ${dateCol}`,
    verdict: { tone: moved.length ? 'warn' : 'ok', label: moved.length ? `${moved.length} column(s) moved against their own history` : 'No column moved noticeably', headline: moved.length ? moved.map((m) => m.c).join(', ') : 'Latest period is in line with the earlier ones for every column' },
    sections: [
      ...(moved.length ? [{ title: 'Columns that moved', blocks: moved.map((m) => ({ type: 'callout' as const, tone: 'warn' as Tone, title: m.c, body: `Latest ${fmt(m.latest, metric)} against an average of ${fmt(m.avg != null ? Math.round(m.avg * 100) / 100 : null, metric)} (${m.change! > 0 ? '+' : ''}${Math.round(m.change!)}%).` })) }] : []),
      { title: 'Values by day', blocks: [{ type: 'table' as const, columns: ['Column', ...days.map((r) => String(r.day))], rows: rows.map((r) => [{ text: r.c, mono: true }, ...r.vals.map((v) => fmt(v, metric))]), numeric: days.map((_, i) => i + 1) }] },
    ],
  })

  return (
    <div className="space-y-5" data-testid="per-column">
      <Card className="p-4">
        <div className="flex flex-wrap items-end gap-3">
          <ColumnPicker all={all} sel={sel} onChange={setSel} loading={meta.isLoading} />
          <div><span className="label">Measure</span><Segmented ariaLabel="Measure" value={metric} onChange={setMetric} options={METRICS.map((m) => ({ value: m.value, label: m.label }))} /></div>
          <div className="pb-2"><Switch checked={numbers} onChange={setNumbers} label="Show numbers" /></div>
          <div className="pb-2"><Switch checked={sortMoved} onChange={setSortMoved} label="Biggest movers first" /></div>
          <div className="ml-auto">
            {d && <DownloadMenu label="Download" testId="per-column-download" items={[
              ...(onExcel ? [{ kind: 'xlsx' as const, label: 'Excel workbook', hint: 'Totals plus nulls, negatives and zeros (count and %) for every column and day', run: onExcel }] : []),
              { kind: 'report', label: 'HTML report', hint: 'Columns that moved plus the full grid', run: () => downloadReport(report(), `per_column_${slug(table)}`, { keep: 'Per-column trending' }) },
              { kind: 'csv', label: 'All measures as CSV', hint: 'One row per day, every column and measure', run: () => {
                const keys = Object.keys(days[0] || {})
                downloadCsv(`per_column_${slug(table)}`, keys, days.map((r) => keys.map((k) => r[k])))
              } },
            ]} />}
          </div>
        </div>
        <div className="mt-3 flex flex-wrap items-end gap-5 border-t border-line pt-3">
          <NumberSetting label={falls ? 'Flag a column that drops more than' : 'Flag a column that rises more than'} testId="pc-move" value={moveT} def={moveDef} onChange={setMoveT}
            presets={falls ? [10, 20, 50] : [25, 50, 100]} min={1} max={1000} step={5} unit="%" hint="Latest period against the column's own average" />
          {metric === 'null_pct' && <NumberSetting label="Cells turn fully red at" testId="pc-redat" value={redAt} def={10} onChange={setRedAt}
            presets={[1, 5, 10, 25]} min={0.1} max={100} step={0.5} unit="% null" fmt={(v) => `${v}%`} hint="Null share that counts as worst" />}
        </div>
        <p className="mt-2 text-[12px] text-ink-3">{METRICS.find((m) => m.value === metric)!.help}. Cells run from green (normal) to red (unusual); hover a cell for the exact value.</p>
        {heavy && <p className="mt-2 flex items-center gap-2 rounded-lg bg-warn/10 px-3 py-1.5 text-[12.5px] text-warn"><AlertTriangle className="h-4 w-4" />This scans about {Math.round(totalRows / 1e6)}M rows × {sel.length} columns - it may take a while. Fewer columns or a shorter window is faster.</p>}
      </Card>

      {!sel.length ? <EmptyState icon={<Columns3 />} title="Pick columns to trend" body="Use Select all to look at every column at once." />
        : q.isLoading ? <QueryLoading fetching={q.isFetching} height="h-72" note={progressNote} />
        : q.error ? <EmptyState icon={<AlertTriangle />} title="Couldn't load per-column values" body={(q.error as Error).message} />
        : d && (<Busy busy={q.isFetching} note={progressNote} className="space-y-5">
          {moved.length > 0 && (
            <Card className="p-4" data-testid="per-column-moved">
              <div className="mb-2 text-[14px] font-bold">Columns that moved</div>
              <div className="grid gap-2 md:grid-cols-2 lg:grid-cols-3">{moved.map((m) => (
                <div key={m.c} className="rounded-xl border border-warn/30 bg-warn/[0.07] p-3">
                  <div className="font-mono text-[12.5px] font-bold">{m.c}</div>
                  <div className="mt-0.5 text-[12.5px] text-ink-2">Latest <b>{fmt(m.latest, metric)}</b> vs average {fmt(m.avg != null ? Math.round(m.avg * 100) / 100 : null, metric)} <span className="font-semibold text-warn">({m.change! > 0 ? '+' : ''}{Math.round(m.change!)}%)</span></div>
                </div>
              ))}</div>
            </Card>
          )}
          <Curves rows={rows} days={days} metric={metric} />
          <Card className="overflow-hidden">
            <CardHeader title="Values by day" description={`${rows.length} column${rows.length === 1 ? '' : 's'} × ${days.length} period${days.length === 1 ? '' : 's'} · ${windowLabel}`} />
            <div className="max-h-[560px] overflow-auto scroll-thin">
              <table data-plain className="w-max min-w-full border-separate text-[12px]" style={{ borderSpacing: 0 }} aria-label="Per-column values">
                <thead className="sticky top-0 z-10">
                  <tr className="bg-surface">
                    <th className="sticky left-0 z-20 border-b border-line bg-surface px-3 py-2 text-left font-semibold text-ink-2">Column</th>
                    <th className="border-b border-line bg-surface px-2 py-2 text-right font-semibold text-ink-2">Latest</th>
                    <th className="border-b border-line bg-surface px-2 py-2 text-right font-semibold text-ink-2">Change</th>
                    {days.map((r) => <th key={r.day} className="whitespace-nowrap border-b border-line bg-surface px-1.5 py-2 text-center font-medium text-ink-3">{String(r.day).slice(5)}</th>)}
                  </tr>
                </thead>
                <tbody>
                  {shown.map((r, ri) => (
                    <tr key={r.c} className="group">
                      <td className={cn('sticky left-0 z-10 whitespace-nowrap border-b border-line/60 px-3 py-1.5 font-mono font-semibold group-hover:bg-[rgb(var(--hover))]', ri % 2 ? 'bg-[rgb(var(--zebra))]' : 'bg-surface')}>
                        {r.c} <span className="ml-1 font-sans text-[12px] font-normal text-ink-3">{r.meta?.kind}</span>
                      </td>
                      <td className={cn('whitespace-nowrap border-b border-line/60 px-2 text-right tabular group-hover:bg-[rgb(var(--hover))]', ri % 2 && 'bg-[rgb(var(--zebra))]')}>{fmt(r.latest, metric)}</td>
                      <td className={cn('whitespace-nowrap border-b border-line/60 px-2 text-right tabular group-hover:bg-[rgb(var(--hover))]', ri % 2 && 'bg-[rgb(var(--zebra))]')}>
                        {r.change == null ? <span className="text-ink-3">-</span> : <span className={cn('inline-flex items-center gap-0.5 font-semibold', r.worse ? 'text-bad' : Math.abs(r.change) < 10 ? 'text-ink-3' : 'text-ink-2')}>{r.change > 0 ? <ArrowUp className="h-3 w-3" /> : <ArrowDown className="h-3 w-3" />}{Math.abs(Math.round(r.change))}%</span>}
                      </td>
                      {r.vals.map((v, i) => (
                        <td key={i} className="border-b border-line/60 p-0.5" title={`${r.c} · ${days[i].day}: ${fmt(v, metric)} (${(days[i].__rows || 0).toLocaleString()} rows)`}>
                          <div className={cn('grid h-7 min-w-[46px] place-items-center rounded-[5px] px-1 tabular', v == null && 'text-ink-3')} style={{ background: tint(v, r.lo, r.hi, metric, redAt === '' ? 10 : Number(redAt)) }}>
                            {numbers ? (v == null ? '·' : isPct(metric) ? `${v}%` : v >= 10000 ? `${Math.round(v / 1000)}k` : v.toLocaleString()) : ''}
                          </div>
                        </td>
                      ))}
                    </tr>
                  ))}
                  <tr>
                    <td className="sticky left-0 z-10 bg-sunken px-3 py-1.5 text-[12px] font-semibold text-ink-2">Rows loaded</td><td className="bg-sunken" /><td className="bg-sunken" />
                    {days.map((r) => <td key={r.day} className="bg-sunken px-1 text-center text-[12px] tabular text-ink-3">{r.__rows >= 1000 ? `${Math.round(r.__rows / 1000)}k` : r.__rows}</td>)}
                  </tr>
                </tbody>
              </table>
            </div>
            <div className="flex flex-wrap items-center gap-4 px-5 py-3 text-[12px] text-ink-3">
              <span className="inline-flex items-center gap-1.5"><span className="h-3 w-5 rounded" style={{ background: tint(0, 0, 1, 'nulls') }} />normal</span>
              <span className="inline-flex items-center gap-1.5"><span className="h-3 w-5 rounded" style={{ background: tint(0.5, 0, 1, 'nulls') }} />higher</span>
              <span className="inline-flex items-center gap-1.5"><span className="h-3 w-5 rounded" style={{ background: tint(1, 0, 1, 'nulls') }} />highest / unusual</span>
              <span className="inline-flex items-center gap-1.5"><span className="h-3 w-5 rounded bg-sunken" />not applicable (e.g. negatives on a text column)</span>
              {metric !== 'null_pct' && <span>Colour is relative to each column’s own range.</span>}
            </div>
          </Card>
        </Busy>)}
    </div>
  )
}

// distinct hues that stay readable on light and dark backgrounds
const LINE_COLORS = ['#2563eb', '#e11d48', '#059669', '#d97706', '#b45309', '#0891b2', '#dc2626', '#65a30d', '#0e7490', '#0d9488', '#ea580c', '#16a34a']
const MAX_LINES = 12

type Row = { c: string; meta: any; vals: (number | null)[]; change: number | null; worse: boolean; supported: boolean; hi: number }

/** Unusual points of one column: beyond its own mean ± 2σ (needs at least 5 values). */
function unusual(vals: (number | null)[]): Set<number> {
  const xs = vals.filter((v): v is number => v != null)
  if (xs.length < 5) return new Set()
  const m = xs.reduce((a, b) => a + b, 0) / xs.length
  const sd = Math.sqrt(xs.reduce((a, b) => a + (b - m) ** 2, 0) / xs.length)
  if (!sd) return new Set()
  return new Set(vals.map((v, i) => (v != null && Math.abs(v - m) > 2 * sd ? i : -1)).filter((i) => i >= 0))
}

/** One card per column: name, latest value, change against its own average, a small glowing curve, unusual days in red. */
function ColumnCard({ r, days, metric, onOpen, active }: { r: Row; days: any[]; metric: Metric; onOpen: () => void; active: boolean }) {
  const odd = useMemo(() => unusual(r.vals), [r.vals])
  const data = r.vals.map((v, i) => ({ d: String(days[i]?.day ?? i), v, odd: odd.has(i) ? v : null }))
  const latest = [...r.vals].reverse().find((v) => v != null) ?? null
  const gid = `pc-${r.c.replace(/[^\w]/g, '')}`
  const up = (r.change ?? 0) > 0
  return (
    <button type="button" onClick={onOpen} aria-pressed={active} data-testid="column-card"
      className={cn('group flex min-w-0 flex-col rounded-2xl border bg-surface p-3.5 text-left transition-[translate,box-shadow,border-color] duration-300 cursor-pointer hover:-translate-y-0.5 hover:shadow-[0_18px_36px_-22px_rgb(0_0_0/.45)] focus-visible:outline-2 focus-visible:outline-[rgb(var(--brand-600))]',
        active ? 'border-[rgb(var(--brand-600))]' : 'border-line')}>
      <div className="flex items-start gap-2">
        <span className="min-w-0 flex-1 truncate font-mono text-[12.5px] font-semibold text-ink" title={r.c}>{r.c}</span>
        <span className="shrink-0 text-[11.5px] text-ink-3">{r.meta?.kind || r.meta?.type || ''}</span>
      </div>
      <div className="mt-1.5 flex items-baseline gap-2">
        <span className="text-[22px] font-semibold leading-none tracking-[-0.02em] text-ink tabular">{fmt(latest, metric)}</span>
        {r.change != null && <span className={cn('inline-flex items-center gap-0.5 rounded-full px-1.5 py-0.5 text-[12px] font-semibold tabular', r.worse ? 'bg-bad/10 text-bad' : Math.abs(r.change) < 10 ? 'bg-sunken text-ink-3' : 'bg-sunken text-ink-2')}
          title={r.worse ? 'Flagged: past the rise limit set above' : 'Moved, but not past the flag limit set above'}>
          {up ? <ArrowUp className="h-3 w-3" /> : <ArrowDown className="h-3 w-3" />}{Math.abs(Math.round(r.change))}%</span>}
      </div>
      <div className="mt-0.5 text-[12px] text-ink-3">latest · vs its own average</div>
      <div className="mt-2 h-[58px]">
        <ResponsiveContainer>
          <AreaChart data={data} margin={{ top: 4, right: 2, left: 2, bottom: 2 }}>
            <defs><linearGradient id={gid} x1="0" x2="0" y1="0" y2="1"><stop offset="0" style={{ stopColor: 'rgb(var(--brand-500))' }} stopOpacity=".32" /><stop offset="1" style={{ stopColor: 'rgb(var(--brand-500))' }} stopOpacity="0" /></linearGradient></defs>
            <YAxis hide domain={['dataMin', 'dataMax']} />
            <Area className="chart-main" type="monotone" dataKey="v" stroke="rgb(var(--brand-500))" strokeWidth={2} fill={`url(#${gid})`} dot={false} activeDot={false} connectNulls isAnimationActive={!motionOff()} animationDuration={900} />
            <Line type="monotone" dataKey="odd" stroke="none" dot={{ r: 2.8, fill: '#ff5c6c', stroke: 'rgb(var(--surface))', strokeWidth: 1.2 }} activeDot={false} isAnimationActive={false} />
          </AreaChart>
        </ResponsiveContainer>
      </div>
      <div className="mt-1 flex items-center justify-between text-[11.5px] text-ink-3"><span>{odd.size ? `${odd.size} unusual day${odd.size === 1 ? '' : 's'}` : 'No unusual days'}</span><span className="opacity-0 transition-opacity group-hover:opacity-100">Open ›</span></div>
    </button>
  )
}

function Curves({ rows, days, metric }: { rows: Row[]; days: any[]; metric: Metric }) {
  const usable = rows.filter((r) => r.supported)
  const movers = useMemo(() => [...usable].sort((a, b) => Math.abs(b.change ?? 0) - Math.abs(a.change ?? 0)), [usable])
  const pickDefault = () => movers.slice(0, Math.min(3, movers.length)).map((r) => r.c)   // calm by default: the top 3 movers
  const [view, setView] = useState<'grid' | 'combined'>('grid')
  const [smooth, setSmooth] = useState(false)                                              // straight by default: smoothing hides real spikes
  const [onChart, setOnChart] = useState<string[]>([])
  const [focus, setFocus] = useState<string | null>(null)
  const key = usable.map((r) => r.c).join(',') + metric
  // re-pick lines when the columns or measure change; keep a focused column that still applies
  useEffect(() => { const next = pickDefault(); setOnChart(focus && usable.some((r) => r.c === focus) && !next.includes(focus) ? [focus, ...next] : next) }, [key]) // eslint-disable-line react-hooks/exhaustive-deps
  const lines = onChart.filter((c) => usable.some((r) => r.c === c))
  const color = (c: string) => LINE_COLORS[lines.indexOf(c) % LINE_COLORS.length]
  const ghosts = usable.filter((r) => !lines.includes(r.c)).map((r) => r.c)
  const data = days.map((d, i) => ({ day: String(d.day), ...Object.fromEntries(usable.map((r) => [r.c, r.vals[i]])) }))
  const focused = focus && lines.includes(focus) ? focus : null
  const addable = usable.filter((r) => !lines.includes(r.c))
  const label = METRICS.find((m) => m.value === metric)!.label
  const open = (c: string) => { setOnChart(lines.includes(c) ? lines : [c, ...lines].slice(0, MAX_LINES)); setFocus(c); setView('combined') }
  if (!usable.length) return <Card className="p-4 text-[13px] text-ink-3">{label} does not apply to the selected columns (negatives and zeros exist only for number columns).</Card>
  const viewSwitch = (
    <div role="radiogroup" aria-label="Curves view" className="flex rounded-full border border-line bg-sunken p-0.5">
      {(['grid', 'combined'] as const).map((v) => <button key={v} type="button" role="radio" aria-checked={view === v} onClick={() => setView(v)} data-testid={`curves-view-${v}`}
        className={cn('rounded-full px-3 py-1 text-[12.5px] font-semibold cursor-pointer transition-colors duration-200', view === v ? 'bg-[rgb(var(--ink))] text-[rgb(var(--surface))]' : 'text-ink-2 hover:text-ink')}>{v === 'grid' ? 'Grid' : 'Combined'}</button>)}
    </div>)
  return (
    <Card data-testid="per-column-curves">
      <CardHeader title="Curves" description={view === 'grid'
        ? `${label} by period, one card per column, biggest movers first. Red dots are unusual days for that column. Click a card to open it.`
        : `${label} by period. Coloured: the columns you picked (top 3 movers by default); grey: every other column. Click a line or a name to focus it.`} action={
        <div className="flex flex-wrap items-center gap-2">
          {viewSwitch}
          {view === 'combined' && <>
            <div role="radiogroup" aria-label="Line shape" className="flex rounded-full border border-line bg-sunken p-0.5">
              {([false, true] as const).map((v) => <button key={String(v)} type="button" role="radio" aria-checked={smooth === v} onClick={() => setSmooth(v)} data-testid={`curves-${v ? 'smooth' : 'straight'}`}
                className={cn('rounded-full px-3 py-1 text-[12.5px] font-semibold cursor-pointer transition-colors duration-200', smooth === v ? 'bg-[rgb(var(--ink))] text-[rgb(var(--surface))]' : 'text-ink-2 hover:text-ink')}>{v ? 'Smooth' : 'Straight'}</button>)}
            </div>
            <Button size="sm" variant="ghost" onClick={() => { setOnChart(pickDefault()); setFocus(null) }}>Top movers</Button>
            <Button size="sm" variant="ghost" onClick={() => { setOnChart([...usable].sort((a, b) => b.hi - a.hi).slice(0, 3).map((r) => r.c)); setFocus(null) }}>Highest values</Button>
            {addable.length > 0 && lines.length < MAX_LINES && (
              <Select aria-label="Add a column to the chart" value="" onChange={(e) => e.target.value && setOnChart([...lines, e.target.value])} className="h-8 w-48 text-[12.5px]" data-testid="curves-add">
                <option value="">Add a column…</option>{addable.map((r) => <option key={r.c} value={r.c}>{r.c}</option>)}
              </Select>)}
          </>}
        </div>} />
      {view === 'grid' ? (
        <div className="grid gap-3 px-4 pb-4 [grid-template-columns:repeat(auto-fill,minmax(220px,1fr))]" data-testid="column-grid">
          {movers.map((r) => <ColumnCard key={r.c} r={r} days={days} metric={metric} active={focus === r.c} onOpen={() => open(r.c)} />)}
        </div>
      ) : (
      <div className="grid gap-4 px-4 pb-4 lg:grid-cols-[minmax(0,1fr)_280px]">
        <div>
          <ChartFrame title="Per-column trend" spec={specFromRows('Per-column trend', data, 'day', usable.map((r) => ({ key: r.c, name: r.c })), 'line')}>
          <div className="h-[300px]">
            <ResponsiveContainer>
              <LineChart data={data} margin={{ top: 8, right: 12, left: 0, bottom: 0 }}>
                <CartesianGrid stroke="rgb(var(--line))" vertical={false} />
                <XAxis dataKey="day" {...axis} minTickGap={24} tickFormatter={(v) => String(v).slice(5)} />
                <YAxis {...axis} width={56} tickFormatter={(v) => (isPct(metric) ? `${v}%` : compactNum(v))} />
                <Tooltip formatter={(v: any, n: any) => [fmt(v as number, metric), n]} labelFormatter={(l) => `Period ${l}`} contentStyle={{ borderRadius: 14, border: '1px solid rgb(var(--line))', background: 'rgb(var(--surface) / .95)', color: 'rgb(var(--ink))', fontSize: 12.5 }}
                  itemSorter={(it: any) => -(it.value ?? 0)} filterNull />
                {ghosts.map((c) => <Line key={`g-${c}`} type={smooth ? 'monotone' : 'linear'} dataKey={c} stroke="rgb(var(--ink-3))" strokeOpacity={0.22} strokeWidth={1.2} dot={false} activeDot={false} connectNulls isAnimationActive={false} legendType="none" tooltipType="none" />)}
                {lines.map((c) => (
                  <Line key={c} type={smooth ? 'monotone' : 'linear'} dataKey={c} stroke={color(c)} dot={days.length <= 31 && !(focused && focused !== c) ? { r: 2.5 } : false} connectNulls
                    strokeWidth={focused === c ? 3.2 : 2} strokeOpacity={focused && focused !== c ? 0.2 : 1}
                    activeDot={{ r: 5, onClick: () => setFocus(c), cursor: 'pointer' }} onClick={() => setFocus(c)} style={{ cursor: 'pointer' }} isAnimationActive={typeof window === 'undefined' || !motionOff()} animationDuration={900} />
                ))}
              </LineChart>
            </ResponsiveContainer>
          </div>
          </ChartFrame>
          <div className="mt-2 flex flex-wrap gap-1.5" data-testid="curves-legend">{lines.map((c) => (
            <span key={c} className={cn('inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 font-mono text-[12px]', focused === c ? 'border-ink-2 bg-sunken font-bold' : 'border-line')}>
              <button className="inline-flex cursor-pointer items-center gap-1.5" onClick={() => setFocus(focused === c ? null : c)} aria-pressed={focused === c}><span className="h-2.5 w-2.5 rounded-full" style={{ background: color(c) }} />{c}</button>
              <button aria-label={`Remove ${c} from the chart`} className="cursor-pointer text-ink-3 hover:text-bad" onClick={() => { setOnChart(lines.filter((x) => x !== c)); if (focused === c) setFocus(null) }}>×</button>
            </span>
          ))}{ghosts.length > 0 && <span className="inline-flex items-center gap-1.5 px-1 text-[12px] text-ink-3"><span className="h-0.5 w-4 rounded bg-ink-3/40" />{ghosts.length} other column{ghosts.length === 1 ? '' : 's'} in grey</span>}</div>
        </div>
        <FocusPanel col={focused} days={days} meta={usable.find((r) => r.c === focused)?.meta} />
      </div>)}
    </Card>
  )
}

function FocusPanel({ col, days, meta }: { col: string | null; days: any[]; meta: any }) {
  if (!col) return <div className="grid place-items-center rounded-xl border border-dashed border-line p-4 text-center text-[12.5px] text-ink-3">Click a line or a column name to see its rows, nulls, negatives and zeros: lowest, highest, average and latest.</div>
  const measures: { label: string; m: Metric | 'rows'; show: boolean }[] = [
    { label: 'Rows loaded', m: 'rows', show: true },
    { label: 'Nulls', m: 'nulls', show: true }, { label: 'Null %', m: 'null_pct', show: true },
    { label: 'Negatives', m: 'negs', show: !!meta?.supports_neg }, { label: 'Neg %', m: 'neg_pct', show: !!meta?.supports_neg },
    { label: 'Zeros', m: 'zeros', show: !!meta?.supports_zero }, { label: 'Zero %', m: 'zero_pct', show: !!meta?.supports_zero },
  ]
  const stat = (m: Metric | 'rows') => {
    const vals = days.map((d) => (m === 'rows' ? d.__rows : value(d, col, m))).filter((v): v is number => v != null)
    if (!vals.length) return null
    const avg = vals.reduce((a, b) => a + b, 0) / vals.length
    return { min: Math.min(...vals), max: Math.max(...vals), avg: Math.round(avg * 100) / 100, latest: vals[vals.length - 1] }
  }
  const f = (v: number, m: Metric | 'rows') => (m !== 'rows' && isPct(m) ? `${v}%` : Math.round(v).toLocaleString())
  return (
    <div className="rounded-xl border border-line bg-sunken/40 p-3" data-testid="curves-focus">
      <div className="font-mono text-[13px] font-bold">{col}</div>
      <div className="mb-2 text-[12px] text-ink-3">{meta?.data_type || meta?.kind} · across {days.length} periods</div>
      <div className="-mx-1 overflow-x-auto px-1"><table data-plain className="w-full min-w-[248px] text-[12px]">
        <thead><tr className="text-ink-3"><th className="py-1 text-left font-medium" /><th className="text-right font-medium">Low</th><th className="text-right font-medium">High</th><th className="text-right font-medium">Avg</th><th className="text-right font-medium">Latest</th></tr></thead>
        <tbody>{measures.filter((x) => x.show).map((x) => { const s = stat(x.m); return (
          <tr key={x.label} className="border-t border-line/60"><td className="whitespace-nowrap py-1 pr-1 font-medium">{x.label}</td>
            {s ? <><td className="pl-2 text-right tabular">{f(s.min, x.m)}</td><td className="pl-2 text-right tabular">{f(s.max, x.m)}</td><td className="pl-2 text-right tabular">{f(s.avg, x.m)}</td><td className="pl-2 text-right font-semibold tabular">{f(s.latest, x.m)}</td></> : <td colSpan={4} className="text-right text-ink-3">n/a</td>}</tr>
        ) })}</tbody>
      </table></div>
      {!meta?.supports_neg && <p className="mt-2 text-[12px] text-ink-3">Negatives and zeros apply only to number columns.</p>}
    </div>
  )
}

function ColumnPicker({ all, sel, onChange, loading }: { all: any[]; sel: string[]; onChange: (v: string[]) => void; loading: boolean }) {
  const { open, setOpen, ref } = usePopover()
  const [find, setFind] = useState('')
  const list = all.filter((c) => !find || c.name.toLowerCase().includes(find.toLowerCase()))
  const set = new Set(sel)
  return (
    <div ref={ref} className="relative">
      <span className="label">Columns</span>
      <Button onClick={() => setOpen(!open)} aria-haspopup="listbox" aria-expanded={open} data-testid="column-picker" className="min-w-[220px] justify-between">
        <span>{loading ? 'Loading…' : sel.length === all.length && all.length ? `All ${all.length} columns` : `${sel.length} of ${all.length} columns`}</span><ChevronDown className="h-4 w-4 opacity-60" />
      </Button>
      {open && (
        <div className="absolute left-0 z-50 mt-2 w-80 rounded-xl border border-line bg-raised shadow-lift animate-fade-up">
          <div className="flex items-center gap-2 border-b border-line px-3 py-2">
            <Search className="h-4 w-4 text-ink-3" />
            <Input autoFocus value={find} onChange={(e) => setFind(e.target.value)} placeholder="Search columns…" className="h-8 border-0 px-0 shadow-none focus:shadow-none" aria-label="Search columns" />
          </div>
          <div className="flex items-center gap-3 border-b border-line px-3 py-1.5 text-[12px]">
            <button className="link cursor-pointer" onClick={() => onChange([...new Set([...sel, ...list.map((c) => c.name)])])} data-testid="columns-select-all">Select all{find ? ' matching' : ''}</button>
            <button className="link cursor-pointer text-ink-3" onClick={() => onChange(find ? sel.filter((c) => !list.some((x) => x.name === c)) : [])}>Clear</button>
            <span className="ml-auto text-ink-3">{sel.length} selected</span>
          </div>
          <div className="max-h-64 overflow-auto py-1 scroll-thin" role="listbox" aria-multiselectable>
            {!list.length && <div className="px-3 py-4 text-center text-[12.5px] text-ink-3">No matches</div>}
            {list.map((c) => (
              <button key={c.name} role="option" aria-selected={set.has(c.name)} onClick={() => onChange(set.has(c.name) ? sel.filter((x) => x !== c.name) : [...sel, c.name])}
                className="flex w-full items-center gap-2 px-3 py-1.5 text-left text-[12.5px] hover:bg-sunken cursor-pointer">
                <span className={cn('grid h-4 w-4 place-items-center rounded border', set.has(c.name) ? 'border-brand-600 bg-brand-600 text-white' : 'border-line-strong')}>{set.has(c.name) && <Check className="h-3 w-3" />}</span>
                <span className="flex-1 truncate font-mono">{c.name}</span>
                <Badge tone="neutral" className="!py-0 text-[12px]">{c.kind}</Badge>
              </button>
            ))}
          </div>
        </div>
      )}
    </div>
  )
}
