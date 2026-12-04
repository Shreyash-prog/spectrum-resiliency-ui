/* eslint-disable @typescript-eslint/no-explicit-any */
// Date filters: one reporting period defined once and mapped per table, or per-table conditions on any discovered date column.
import { useEffect, useMemo, useState } from 'react'
import { AlertTriangle, CalendarRange, Loader2, Plus, Trash2 } from 'lucide-react'
import { api } from '@/lib/api'
import { Button, Card, CardHeader, Select } from '@/components/ui/core'
import { copyToSource } from './s2tmLogic'
import { clock, useJob } from './useJob'
import { OP_LABEL, condReady, needs, newCond, type Cond } from './s2tmLogic'
import { forgetKey, usePersistentState } from '@/lib/persistentState'
import { markJobSeen } from '@/lib/activeJobs'

export type DateCol = { name: string; type: string; kind: string; min?: string; max?: string; reason: string; partition?: boolean; indexed?: boolean }
export type TableDates = { cols: DateCol[]; rows?: number | null; warning?: string | null }
export type DateFilters = Record<string, { source?: { conds: Cond[]; join: string }; target?: { conds: Cond[]; join: string } }>
export type Period = { start?: string; end?: string; month?: string } | null

/** Fragments for one table side, asked of the server so the screen shows exactly what the SQL will contain. */
function Fragment({ conds, join, period }: { conds: Cond[]; join: string; period: Period }) {
  const [w, setW] = useState('')
  const ready = conds.length > 0 && conds.every(condReady)
  useEffect(() => {
    if (!ready) { setW(''); return }
    const t = window.setTimeout(() => { api<{ where: string }>('/s2tm/date-predicate', { body: { conds, join, period } }).then((r) => setW(r.where)).catch((e) => setW(`Not valid yet: ${(e as Error).message}`)) }, 250)
    return () => window.clearTimeout(t)
  }, [JSON.stringify(conds), join, JSON.stringify(period), ready]) // eslint-disable-line react-hooks/exhaustive-deps
  return <><span className="sr-only" role="status" aria-live="polite">{ready ? 'Date filter ready' : ''}</span><code className="mono block min-h-[1.5rem] whitespace-pre-wrap rounded-lg bg-sunken px-2 py-1 text-[12px] text-ink-2" data-testid="where-fragment">{w ? `WHERE ${w}` : ready ? '…' : 'Complete the dates to see the filter.'}</code></>
}

export function S2tmDates({ tables, env, connection, via, filters, setFilters, period, setPeriod, sourceColumns, onSpec, ns = 'review' }: {
  ns?: string
  tables: { name: string; schema: string; table: string }[]; env: string; connection: string; via: Record<string, string | null>
  filters: DateFilters; setFilters: (f: DateFilters) => void; period: Period; setPeriod: (p: Period) => void; sourceColumns?: Record<string, string[]>; onSpec?: (d: Record<string, TableDates>) => void
}) {
  const [info, setInfo] = usePersistentState<Record<string, TableDates>>(`s2tm.${ns}.dates.info`, {})        // found date columns stay until the person starts over or signs out
  const [jobId, setJobId] = usePersistentState(`s2tm.${ns}.dates.jobId`, '')
  const [presets, setPresets] = useState<{ id: string; label: string; start: string; end: string }[]>([])
  const j = useJob()
  useEffect(() => { api<any>('/s2tm/period-presets').then((r) => setPresets(r.presets)).catch(() => undefined) }, [])
  const discover = () => j.start('/s2tm/dates', { env, connection: connection || null, tables: tables.map((t) => ({ schema: t.schema, table: t.table, via: via[t.name] || null })) }).then((r) => setJobId(r.id))
  useEffect(() => { if (Object.keys(info).length) onSpec?.(info); if (jobId) j.attach(jobId) }, []) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (j.job?.state !== 'done') return
    const m: Record<string, TableDates> = {}
    for (const [k, v] of Object.entries<any>(j.job.result?.tables || {})) m[k] = { cols: v.columns, rows: v.rows, warning: v.warning }
    setInfo(m); onSpec?.(m); markJobSeen(j.job.id); setJobId(''); forgetKey(`s2tm.${ns}.dates.jobId`)
  }, [j.job?.state]) // eslint-disable-line react-hooks/exhaustive-deps
  const sides = useMemo(() => tables.map((t) => ({ t, f: filters[t.name] || {} })), [tables, filters])
  const setSide = (name: string, side: 'source' | 'target', conds: Cond[], join = 'AND') => setFilters({ ...filters, [name]: { ...(filters[name] || {}), [side]: { conds, join } } })
  const [notice, setNotice] = useState<Record<string, string>>({})
  const sameOnSource = (name: string, on: boolean, conds: Cond[], join: string) => {
    if (!on) { setSide(name, 'source', [], join); setNotice({ ...notice, [name]: '' }); return }
    const { copied, skipped } = copyToSource(conds, sourceColumns?.[name])
    setSide(name, 'source', copied, join)
    setNotice({ ...notice, [name]: skipped.length ? `Not copied: ${skipped.join(', ')}. The source table is not known to have ${skipped.length > 1 ? 'those columns' : 'that column'}; check its columns first.` : '' })
  }
  const running = j.job?.state === 'running'
  const pm = period?.month || ''

  return (
    <Card data-testid="s2tm-dates">
      <CardHeader icon={<CalendarRange className="h-4 w-4" />} title="Date filters" description="Filter big tables before they are compared. The filter is applied on the side that holds the data." action={running
        ? <span className="inline-flex items-center gap-2 text-[12.5px]" role="status"><Loader2 className="h-4 w-4 animate-spin" aria-hidden />Running · <span className="tabular">{clock(j.elapsed)}</span><Button size="sm" onClick={j.cancel}>Cancel</Button></span>
        : <Button size="sm" onClick={discover} data-testid="find-date-columns">{Object.keys(info).length ? 'Find date columns again' : 'Find date columns'}</Button>} />
      <div className="space-y-4 px-5 pb-5">
        <fieldset className="rounded-xl border border-line p-3"><legend className="px-1 text-[12.5px] font-bold text-ink-2">Reporting period (set once)</legend>
          <div className="flex flex-wrap items-end gap-3 text-[12.5px]">
            <label className="flex flex-col gap-1">Start<input type="date" className="h-11 rounded-lg border border-line bg-surface px-2 md:h-9" value={period?.start || ''} onChange={(e) => setPeriod({ ...(period || {}), month: undefined, start: e.target.value })} /></label>
            <label className="flex flex-col gap-1">End<input type="date" className="h-11 rounded-lg border border-line bg-surface px-2 md:h-9" value={period?.end || ''} onChange={(e) => setPeriod({ ...(period || {}), month: undefined, end: e.target.value })} /></label>
            <label className="flex flex-col gap-1">Or a whole month<input type="month" className="h-11 rounded-lg border border-line bg-surface px-2 md:h-9" value={pm} onChange={(e) => setPeriod(e.target.value ? { month: e.target.value } : null)} /></label>
            <div className="flex flex-wrap gap-1.5" role="group" aria-label="Period presets">{presets.map((p) => <Button key={p.id} size="sm" variant="ghost" onClick={() => setPeriod({ start: p.start, end: p.end })}>{p.label}</Button>)}
              {period && <Button size="sm" variant="ghost" onClick={() => setPeriod(null)}>Clear</Button>}</div>
          </div>
          <p className="mt-2 text-[12px] text-ink-3">Tables that hold a month-end date, a first-of-month date or a yyyymm number each map this period to their own column below.</p>
        </fieldset>

        {j.lost && <p role="alert" className="text-[12.5px] text-bad" data-testid="job-lost">Lost contact with the server, so this may have stopped. <button className="link cursor-pointer" onClick={j.retry}>Retry</button> or <button className="link cursor-pointer" onClick={discover}>start again</button>.</p>}
        {j.job?.state === 'failed' && <p className="text-[12.5px] text-bad">Looking for date columns failed: {j.job.error}. <button className="link cursor-pointer" onClick={discover}>Retry</button></p>}
        {tables.length === 0 && <p className="text-[13px] text-ink-3">No tables yet.</p>}
        <div className="space-y-3">
          {sides.map(({ t, f }) => {
            const d = info[t.name]
            const side = f.source || f.target
            const conds = (f.target?.conds || [])
            const hasFilter = conds.length > 0
            return (
              <div key={t.name} className="space-y-2 rounded-xl border border-line p-3 text-[12.5px]" data-testid="date-table">
                <div className="flex flex-wrap items-center gap-2"><b className="mono">{t.name}</b>{d?.rows ? <span className="text-ink-3">about {d.rows.toLocaleString()} rows</span> : null}</div>
                {d?.warning && !hasFilter && <div role="alert" className="flex items-start gap-2 rounded-lg bg-warn/10 px-2 py-1.5 text-ink ring-1 ring-warn/30"><AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-warn" aria-hidden />{d.warning}</div>}
                {!d && <p className="text-ink-3">{running ? 'Looking…' : 'Run "Find date columns" to pick from this table\'s columns.'}</p>}
                {d && d.cols.length === 0 && <p className="text-ink-3">No date-like columns found.</p>}
                {d && d.cols.length > 0 && (<>
                  <div role="group" aria-label={`Date columns of ${t.name}`} className="flex flex-wrap gap-1.5">
                    {d.cols.map((c) => {
                      const on = conds.some((x) => x.column === c.name)
                      return <button key={c.name} type="button" aria-pressed={on} title={`${c.reason}${c.min ? ` · ${c.min} to ${c.max}` : ''}`}
                        onClick={() => setSide(t.name, 'target', on ? conds.filter((x) => x.column !== c.name) : [...conds, newCond(c)])}
                        className={`inline-flex min-h-[44px] items-center gap-1.5 rounded-full px-3 ring-1 ring-inset cursor-pointer md:min-h-[32px] ${on ? 'bg-brand-50 ring-brand-500/50 font-semibold' : 'ring-line hover:bg-hover'}`}>
                        <span className="mono">{c.name}</span><span className="text-ink-3">{c.kind.replace('_', ' ')}</span>{c.partition && <span className="text-ok">partition</span>}{c.indexed && !c.partition && <span className="text-ok">indexed</span>}
                      </button>
                    })}
                  </div>
                  {conds.map((c, i) => (
                    <div key={c.column} className="flex flex-wrap items-center gap-2" data-testid="cond">
                      <span className="mono font-semibold">{c.column}</span>
                      <Select aria-label={`Operator for ${c.column}`} value={c.op} onChange={(e: any) => setSide(t.name, 'target', conds.map((x, k) => (k === i ? { ...x, op: e.target.value, values: ['', ''] } : x)))}>
                        {Object.entries(OP_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</Select>
                      {!c.use_period && c.op !== 'in_list' && Array.from({ length: needs(c.op) }).map((_, k) => (
                        <input key={k} aria-label={`${c.column} value ${k + 1}`} type={c.op === 'last_days' ? 'number' : 'date'} className="h-11 rounded-lg border border-line bg-surface px-2 md:h-9" value={c.values[k] || ''}
                          onChange={(e) => setSide(t.name, 'target', conds.map((x, m) => (m === i ? { ...x, values: Object.assign([...x.values], { [k]: e.target.value }) } : x)))} />))}
                      {!c.use_period && c.op === 'in_list' && <input aria-label={`${c.column} dates, comma separated`} placeholder="2026-10-01, 2026-10-08" className="h-11 min-w-[220px] rounded-lg border border-line bg-surface px-2 md:h-9" value={c.values.join(', ')}
                        onChange={(e) => setSide(t.name, 'target', conds.map((x, m) => (m === i ? { ...x, values: e.target.value.split(/[,\s]+/).filter(Boolean) } : x)))} />}
                      <label className="inline-flex min-h-[44px] items-center gap-1.5 md:min-h-0"><input type="checkbox" className="h-5 w-5" checked={!!c.use_period} disabled={!period}
                        onChange={(e) => setSide(t.name, 'target', conds.map((x, m) => (m === i ? { ...x, use_period: e.target.checked } : x)))} />Use the reporting period</label>
                      {c.use_period && (
                        <Select aria-label={`How ${c.column} holds the period`} value={c.align || 'none'} onChange={(e: any) => setSide(t.name, 'target', conds.map((x, m) => (m === i ? { ...x, align: e.target.value } : x)))}>
                          <option value="none">A date in the period</option><option value="last_day">The month's last day</option><option value="first_day">The month's first day</option><option value="month_key">A yyyymm number</option></Select>)}
                      <button type="button" onClick={() => setSide(t.name, 'target', conds.filter((_, m) => m !== i))} aria-label={`Remove the filter on ${c.column}`} className="grid h-11 w-11 place-items-center rounded-lg hover:bg-hover cursor-pointer md:h-9 md:w-9"><Trash2 className="h-4 w-4" aria-hidden /></button>
                    </div>))}
                  {conds.length > 1 && <label className="flex items-center gap-2">Combine with<Select aria-label="Combine conditions" value={f.target?.join || 'AND'} onChange={(e: any) => setSide(t.name, 'target', conds, e.target.value)}><option value="AND">AND (all)</option><option value="OR">OR (any)</option></Select></label>}
                  {conds.length > 0 && (<>
                    <Fragment conds={conds} join={f.target?.join || 'AND'} period={period} />
                    <label className="flex items-center gap-2"><input type="checkbox" className="h-5 w-5" checked={!!f.source?.conds?.length} onChange={(e) => sameOnSource(t.name, e.target.checked, conds, f.target?.join || 'AND')} />Apply the same filter to the source table</label>
                    {notice[t.name] && <p role="status" className="text-[12px] text-warn">{notice[t.name]}</p>}
                  </>)}
                </>)}
                {side && !d && <Plus className="hidden" aria-hidden />}
              </div>)
          })}
        </div>
      </div>
    </Card>
  )
}
