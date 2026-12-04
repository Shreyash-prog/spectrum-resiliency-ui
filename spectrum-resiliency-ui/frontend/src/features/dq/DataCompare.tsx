/* eslint-disable @typescript-eslint/no-explicit-any */
// Data compare: profile one table, or compare two - the same table across
// environments or date ranges, or two different tables - with date filters on
// any number of date columns. Results mirror the downloadable report.
import { useEffect, useMemo, useState } from 'react'
import { Bar, BarChart, CartesianGrid, Line, LineChart, ReferenceArea, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import '@/lib/chartMotion'
import { AlertTriangle, ArrowLeftRight, CalendarPlus, Download, FileSpreadsheet, FileText, GitCompareArrows, MinusCircle, Play, Presentation, Trash2 } from 'lucide-react'
import { toast } from 'sonner'
import { useQuery } from '@tanstack/react-query'
import { Combobox } from '@/components/ui/select'
import { api, apiBlob } from '@/lib/api'
import { useEnv } from '@/lib/env'
import { cn, compactNum, downloadBlob } from '@/lib/utils'
import { Badge, Button, Card, CardHeader, EmptyState, Field, Input, Segmented, Select, Switch } from '@/components/ui/core'
import { PageHeader } from '@/components/layout/Shell'
import { axis } from './common'
import { ChartFrame } from '@/components/charts/ChartFrame'
import { specFromRows } from '@/lib/chartSpec'

type Filter = { column: string; from: string; to: string }
type SideCfg = { label: string; env: string; connection: string; schema: string; table: string; filters: Filter[]; volume: string }
const SIDE_COLOR = ['#16A34A', '#0891B2']
const METRIC: { key: 'null_pct' | 'neg_pct' | 'zero_pct'; label: string }[] = [{ key: 'null_pct', label: 'Null %' }, { key: 'neg_pct', label: 'Negative %' }, { key: 'zero_pct', label: 'Zero %' }]
const ENV_TONE: Record<string, string> = { DEV: 'bg-sky-100 text-sky-900', QA: 'bg-amber-100 text-amber-900', UAT: 'bg-teal-100 text-teal-900', PROD: 'bg-emerald-100 text-emerald-900' }
const pct = (v: number | null | undefined) => (v == null ? '-' : v === 0 ? '0%' : `${+v.toFixed(2)}%`)
const iso = (d: Date) => d.toISOString().slice(0, 10)
export const NEVER_NEGATIVE = (n: unknown) => Math.max(0, Number(n) || 0)
/** The environment a side should default to: the first one the person can read that is not `not` (PROD first, as the reference); the same one if it is their only one. */
export function pickEnv(envs: Record<string, { accessible?: boolean }>, not: string): string {
  const ok = Object.keys(envs).filter((e) => envs[e]?.accessible !== false)
  return ['PROD', 'QA', 'UAT', 'DEV'].find((e) => ok.includes(e) && e !== not) || ok.find((e) => e !== not) || ok[0] || not
}

function useDateCols(env: string, schema: string, table: string, connection: string) {
  const [cols, setCols] = useState<{ list: string[]; suggested: string }>({ list: [], suggested: '' })
  useEffect(() => {
    if (!schema || !table) { setCols({ list: [], suggested: '' }); return }
    api<any>('/load-trending/describe', { query: { schema, table, connection }, env }).then((d) => setCols({ list: (d.date_columns || []).map((c: any) => c.column_name || c.name), suggested: d.suggested_column || '' })).catch(() => setCols({ list: [], suggested: '' }))
  }, [env, schema, table, connection])
  return cols
}

function SideEditor({ idx, v, onChange, reference }: { idx: number; v: SideCfg; onChange: (v: SideCfg) => void; reference: boolean }) {
  const { envs } = useEnv()
  const dc = useDateCols(v.env, v.schema, v.table, v.connection)
  useEffect(() => { if (dc.suggested && !v.volume) onChange({ ...v, volume: dc.suggested, filters: v.filters.length ? v.filters : [{ column: dc.suggested, from: iso(new Date(Date.now() - 7 * 864e5)), to: iso(new Date(Date.now() - 864e5)) }] }) }, [dc.suggested]) // eslint-disable-line react-hooks/exhaustive-deps
  const conns = envs[v.env]?.connections || []
  // the lists come from this side's own environment and connection, so two environments each show their own tables
  const schemas = useQuery({ queryKey: ['cmp-schemas', v.env, v.connection], queryFn: () => api<{ schemas: string[] }>('/metadata/schemas', { query: { connection: v.connection || undefined }, env: v.env }), enabled: !!v.env, staleTime: 10 * 60_000, retry: 0 })
  const tables = useQuery({ queryKey: ['cmp-tables', v.env, v.connection, v.schema], queryFn: () => api<{ tables: string[] }>('/metadata/tables', { query: { schema: v.schema, connection: v.connection || undefined }, env: v.env }), enabled: !!v.env && !!v.schema, staleTime: 10 * 60_000, retry: 0 })
  const set = (p: Partial<SideCfg>) => onChange({ ...v, ...p })
  const setF = (i: number, p: Partial<Filter>) => set({ filters: v.filters.map((f, k) => (k === i ? { ...f, ...p } : f)) })
  return (
    <Card className="overflow-hidden" data-testid={`side-${idx}`}>
      <div className="h-1" style={{ background: SIDE_COLOR[idx] }} />
      <div className="space-y-3 p-4">
        <div className="flex items-center gap-2"><b className="text-[14px]">Side {idx === 0 ? 'A' : 'B'}</b>{reference && <Badge tone="navy">reference</Badge>}</div>
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Label (optional)"><Input value={v.label} onChange={(e) => set({ label: e.target.value })} placeholder="e.g. Incremental V3.3" /></Field>
          <Field label="Environment"><Select value={v.env} onChange={(e) => set({ env: e.target.value, connection: '' })} data-testid={`side-${idx}-env`}>{Object.entries(envs).map(([e, i]) => <option key={e} value={e} disabled={!i.accessible}>{i.accessible ? e : `${e} (no access)`}</option>)}</Select></Field>
          <Field label="Connection"><Select value={v.connection} onChange={(e) => set({ connection: e.target.value })} data-testid={`side-${idx}-connection`}><option value="">Default{conns.find((c) => c.is_metadata) ? ` (${conns.find((c) => c.is_metadata)!.name})` : ''}</option>{conns.map((c) => <option key={c.name} value={c.name}>{c.name}{c.is_metadata ? ' (metadata DB)' : ''}</option>)}</Select></Field>
          <Field label="Schema"><Combobox mono value={v.schema} onChange={(x) => set({ schema: x.toUpperCase() })} loading={schemas.isFetching} options={(schemas.data?.schemas || []).map((x) => ({ value: x }))} placeholder="SCHEMA" /></Field>
          <Field label="Table" className="sm:col-span-2" hint={tables.isError ? 'The table list could not be loaded for this connection. Type the name.' : undefined}><Combobox mono value={v.table} onChange={(x) => { const t = x.toUpperCase(); if (t !== v.table) set({ table: t, volume: '', filters: [] }) }} loading={tables.isFetching} options={(tables.data?.tables || []).map((x) => ({ value: x }))} placeholder="TABLE_NAME" /></Field>
        </div>
        <div>
          <div className="mb-1.5 flex items-center justify-between"><span className="label !mb-0">Date filters</span>
            <Button size="sm" variant="ghost" icon={<CalendarPlus className="h-3.5 w-3.5" />} onClick={() => set({ filters: [...v.filters, { column: dc.list.find((c) => !v.filters.some((f) => f.column === c)) || '', from: '', to: '' }] })} data-testid={`side-${idx}-add-filter`}>Add a date column</Button></div>
          {!v.filters.length && <p className="text-[12.5px] text-ink-3">No filter: the whole table. Big tables need a filter.</p>}
          <div className="space-y-2">{v.filters.map((f, i) => (
            <div key={i} className="flex flex-wrap items-end gap-2" data-testid={`side-${idx}-filter-${i}`}>
              <Select value={f.column} onChange={(e) => setF(i, { column: e.target.value })} className="w-44" aria-label="Date column">{!f.column && <option value="">Column…</option>}{[...new Set([...dc.list, f.column].filter(Boolean))].map((c) => <option key={c}>{c}</option>)}</Select>
              <Input type="date" value={f.from} onChange={(e) => setF(i, { from: e.target.value })} className="w-40" aria-label="From" />
              <Input type="date" value={f.to} onChange={(e) => setF(i, { to: e.target.value })} className="w-40" aria-label="To" />
              <button className="rounded p-2 text-ink-3 hover:text-bad cursor-pointer" aria-label="Remove filter" onClick={() => set({ filters: v.filters.filter((_, k) => k !== i) })}><Trash2 className="h-4 w-4" /></button>
            </div>
          ))}</div>
        </div>
        <Field label="Row volume by day on"><Select value={v.volume} onChange={(e) => set({ volume: e.target.value })}><option value="">No volume chart</option>{dc.list.map((c) => <option key={c}>{c}</option>)}</Select></Field>
      </div>
    </Card>
  )
}

export function DataComparePage() {
  const { env, envs } = useEnv()
  const blank = (e: string): SideCfg => ({ label: '', env: e, connection: '', schema: 'CHARTER', table: '', filters: [], volume: '' })
  const [mode, setMode] = useState<'compare' | 'profile'>('compare')
  const [a, setA] = useState<SideCfg>(blank(env))
  const [b, setB] = useState<SideCfg>(blank(pickEnv(envs, env)))
  // the environment list can arrive after the first render; never leave a side without one
  useEffect(() => { if (env) { setA((x) => (x.env ? x : { ...x, env })); setB((x) => (x.env ? x : { ...x, env: pickEnv(envs, env) })) } }, [env])
  // the list of environments (and which of them this person can read) can arrive after the first render: never leave a side on one they cannot read
  useEffect(() => {
    if (!Object.keys(envs).length) return
    setA((x) => (envs[x.env]?.accessible === false ? { ...x, env: pickEnv(envs, '') , connection: '' } : x))
    setB((x) => (envs[x.env]?.accessible === false ? { ...x, env: pickEnv(envs, a.env), connection: '' } : x))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [envs])
  const noAccess = [a, ...(mode === 'compare' ? [b] : [])].filter((x) => envs[x.env]?.accessible === false).map((x) => x.env)
  const [threshold, setThreshold] = useState('10')
  const [distinct, setDistinct] = useState(false)
  const [res, setRes] = useState<any>(null)
  const [busy, setBusy] = useState(false)
  const [dl, setDl] = useState('')
  const preset = (p: string) => {
    if (p === 'envs') setB({ ...a, label: '', env: pickEnv(envs, a.env), connection: '' })
    if (p === 'dates') setB({ ...a, label: 'Earlier period', filters: a.filters.map((f) => { const d = (x: string) => (x ? iso(new Date(new Date(x).getTime() - 7 * 864e5)) : x); return { ...f, from: d(f.from), to: d(f.to) } }) })
    if (p === 'tables') setB({ ...a, table: '', volume: '', filters: [] })
  }
  const side = (s: SideCfg) => ({ label: s.label, env: s.env, connection: s.connection || null, schema_name: s.schema, table: s.table, filters: s.filters.filter((f) => f.column && (f.from || f.to)), volume_column: s.volume || null })
  const run = async () => {
    setBusy(true); setRes(null)
    try { setRes(await api<any>('/compare/run', { body: { sides: mode === 'compare' ? [side(a), side(b)] : [side(a)], threshold: Number(threshold) || 10, distinct } })) }
    catch (e) { toast.error((e as Error).message) } finally { setBusy(false) }
  }
  const download = async (fmt: string) => {
    setDl(fmt)
    try { downloadBlob(`${res.compare ? 'comparison' : 'profile'}_${res.sides[0].table}.${fmt}`.toLowerCase(), await apiBlob('/compare/report', { query: { fmt }, body: res })) }
    catch (e) { toast.error((e as Error).message) } finally { setDl('') }
  }
  const ready = a.schema && a.table && (mode === 'profile' || (b.schema && b.table)) && noAccess.length === 0
  return (
    <div>
      <PageHeader title="Data compare" description="Compare a table across environments or dates, or profile one." />
      <Card className="mb-5 p-4">
        <div className="flex flex-wrap items-end gap-3">
          <Field label="What"><Segmented ariaLabel="Mode" value={mode} onChange={setMode} options={[{ value: 'compare', label: 'Compare two' }, { value: 'profile', label: 'Profile one' }]} /></Field>
          {mode === 'compare' && <Field label="Start from"><div className="flex flex-wrap gap-1.5">
            <Button size="sm" onClick={() => preset('envs')} data-testid="preset-envs">Same table, two environments</Button>
            <Button size="sm" onClick={() => preset('dates')} data-testid="preset-dates">Same table, two date ranges</Button>
            <Button size="sm" onClick={() => preset('tables')}>Different tables</Button>
          </div></Field>}
          {mode === 'compare' && <Field label="Difference threshold (pp)"><Input type="number" min={0.1} step={0.5} value={threshold} onChange={(e) => setThreshold(e.target.value)} className="w-24" /></Field>}
          <div className="pb-2"><Switch checked={distinct} onChange={setDistinct} label="Distinct counts (slower)" /></div>
          <Button variant="primary" className="ml-auto" icon={<Play className="h-4 w-4" />} loading={busy} disabled={!ready} onClick={run} data-testid="compare-run">{mode === 'compare' ? 'Compare' : 'Profile'}</Button>
        </div>
      </Card>
      <div className={cn('mb-5 grid gap-5', mode === 'compare' && 'lg:grid-cols-[1fr_auto_1fr]')}>
        <SideEditor idx={0} v={a} onChange={setA} reference={false} />
        {mode === 'compare' && <>
          <div className="hidden items-center lg:flex"><button className="grid h-10 w-10 place-items-center rounded-full border border-line bg-surface text-ink-3 hover:text-ink cursor-pointer" aria-label="Swap sides" onClick={() => { setA(b); setB(a) }}><ArrowLeftRight className="h-4 w-4" /></button></div>
          <SideEditor idx={1} v={b} onChange={setB} reference />
        </>}
      </div>
      {noAccess.length > 0 && <div role="alert" data-testid="compare-no-access" className="mb-4 rounded-2xl border border-amber-400 bg-amber-50 px-4 py-3 text-[13.5px] font-semibold text-amber-950 dark:border-amber-400/50 dark:bg-amber-500/15 dark:text-amber-100">You do not have access to {[...new Set(noAccess)].join(' and ')}. Choose another environment for the side that uses it; an administrator can grant the access.</div>}
      {!res && !busy && <EmptyState icon={<GitCompareArrows />} title={mode === 'compare' ? 'Pick two sides and compare' : 'Pick a table to profile'} body="Results show here and can be downloaded as HTML, PDF, Excel or PowerPoint." />}
      {res && <Results res={res} dl={dl} onDownload={download} onChangeDates={(i) => { const el = document.querySelector<HTMLElement>(`[data-testid="side-${i}-filter-0"] input, [data-testid="side-${i}-add-filter"]`); el?.scrollIntoView({ block: 'center', behavior: 'smooth' }); el?.focus({ preventScroll: true }) }} />}
    </div>
  )
}

function Results({ res, dl, onDownload, onChangeDates }: { res: any; dl: string; onDownload: (f: string) => void; onChangeDates: (side: number) => void }) {
  const [metric, setMetric] = useState<'null_pct' | 'neg_pct' | 'zero_pct'>('null_pct')
  const [q, setQ] = useState('')
  const [only, setOnly] = useState(false)
  const [sort, setSort] = useState(false)
  const [order, setOrder] = useState<'diff' | 'name'>('diff')
  const cmp = res.compare
  const sides = res.sides
  const rows: any[] = cmp ? cmp.rows : sides[0].columns.map((c: any) => ({ name: c.name, kind: c.kind, a: c, status: 'profile', diffs: {}, max_diff_pp: 0 }))
  const chart = useMemo(() => {
    const out = rows.map((r) => {
      const a = r.a?.[metric] ?? null, b = r.b?.[metric] ?? null
      return { name: r.name, flag: r.status !== 'match' && r.status !== 'profile', missing: cmp ? (!r.a ? 0 : !r.b ? 1 : -1) : -1, a, b, diff: a != null && b != null ? +(a - b).toFixed(2) : null }
    })
    // differing / missing columns first, largest gap first; or plain A-Z
    const gap = (c: (typeof out)[number]) => (c.missing >= 0 ? 1e6 : Math.abs(c.diff ?? 0)) + (cmp ? 0 : (c.a ?? 0))
    return order === 'name' ? out.sort((x, y) => x.name.localeCompare(y.name)) : out.sort((x, y) => gap(y) - gap(x) || x.name.localeCompare(y.name))
  }, [rows, metric, order, cmp])
  const zeroSides: number[] = sides.map((x: any, i: number) => (NEVER_NEGATIVE(x.total_rows) === 0 ? i : -1)).filter((i: number) => i >= 0)
  const shown = rows.filter((r) => r.name.toLowerCase().includes(q.toLowerCase()) && (!only || (r.status !== 'match' && r.status !== 'profile')))
  if (sort) shown.sort((x, y) => (y.max_diff_pp ?? 999) - (x.max_diff_pp ?? 999))
  const tone: Record<string, string> = { action: 'border-l-amber-500', review: 'border-l-red-500', info: 'border-l-sky-600', ok: 'border-l-emerald-500' }
  const vol = useMemo(() => { const days = [...new Set(sides.flatMap((s: any) => (s.volume || []).map((v: any) => v.day)))].sort() as string[]; return days.map((d) => ({ day: d, ...Object.fromEntries(sides.map((s: any, i: number) => [`s${i}`, (s.volume || []).find((v: any) => v.day === d)?.rows ?? null])) })) }, [sides])
  return (
    <div className="space-y-5" data-testid="compare-results">
      <div className="rounded-3xl bg-[radial-gradient(120%_160%_at_0%_0%,#0B66C3_0%,#0B2A4A_45%,#06142A_100%)] p-5 text-white">
        <div className="text-[12px] font-bold text-cyan-300">{cmp ? 'Extract comparison' : 'Extract profile'}</div>
        <div className="text-[22px] font-extrabold">{[...new Set(sides.map((s: any) => `${s.schema}.${s.table}`))].join(' vs ')}</div>
        <div className="mt-3 rounded-xl border border-white/15 bg-white/[0.07] p-3 text-[13.5px]" data-testid="compare-summary">{cmp ? cmp.summary : res.notes?.[0]?.body}</div>
        <div className="mt-3 flex flex-wrap gap-2">
          <Button size="sm" variant="primary" icon={<FileText className="h-3.5 w-3.5" />} loading={dl === 'html'} onClick={() => onDownload('html')} data-testid="cmp-dl-html">HTML</Button>
          <Button size="sm" icon={<Download className="h-3.5 w-3.5" />} loading={dl === 'pdf'} onClick={() => onDownload('pdf')} data-testid="cmp-dl-pdf">PDF</Button>
          <Button size="sm" icon={<FileSpreadsheet className="h-3.5 w-3.5" />} loading={dl === 'xlsx'} onClick={() => onDownload('xlsx')} data-testid="cmp-dl-xlsx">Excel</Button>
          <Button size="sm" icon={<Presentation className="h-3.5 w-3.5" />} loading={dl === 'pptx'} onClick={() => onDownload('pptx')} data-testid="cmp-dl-pptx">PowerPoint</Button>
        </div>
      </div>
      {zeroSides.map((i) => (
        <div key={i} role="alert" data-testid="compare-zero-rows" className="flex flex-wrap items-center gap-3 rounded-2xl border border-amber-400 bg-amber-50 px-4 py-3 text-amber-950 dark:border-amber-400/50 dark:bg-amber-500/15 dark:text-amber-100">
          <AlertTriangle className="h-5 w-5 shrink-0" aria-hidden />
          <p className="min-w-[200px] flex-1 text-[13.5px] font-semibold">{sides[i].label} has no rows for the selected dates: the comparison below is not meaningful.</p>
          <Button size="sm" onClick={() => onChangeDates(i)} data-testid="compare-change-dates">Change dates</Button>
        </div>))}
      <div className="grid items-stretch gap-4 [grid-template-columns:repeat(auto-fit,minmax(min(100%,200px),1fr))]" data-testid="compare-tiles">
        {sides.map((s: any, i: number) => (
          <Card key={`side-${i}`} className="flex h-full min-w-0 flex-col overflow-hidden"><div className="h-1" style={{ background: SIDE_COLOR[i] }} /><div className="flex flex-1 flex-col p-4">
            <div className="flex items-center justify-between gap-2"><span className={cn('rounded-md px-2 py-0.5 text-[12px] font-extrabold', ENV_TONE[s.env] || 'bg-slate-100 text-slate-800')}>{s.env}</span>{cmp && i === sides.length - 1 && <Badge tone="navy">reference</Badge>}</div>
            <div className="mt-2 break-words font-extrabold">{s.label}</div><div className="mono break-all text-[12px] text-ink-2">{s.schema}.{s.table}</div>
            <div className="text-[12px] text-ink-2">{s.filters.length ? s.filters.map((f: any) => `${f.column} ${f.from || '…'} to ${f.to || '…'}`).join(' · ') : 'no date filter'}</div>
            <div className="mt-auto pt-2"><div className="text-[30px] font-black tabular leading-tight">{NEVER_NEGATIVE(s.total_rows).toLocaleString()}</div><div className="text-[12px] font-bold text-ink-2">Total rows · {s.columns.length} columns</div></div>
          </div></Card>
        ))}
        {(res.notes || []).map((n: any, i: number) => (
          <Card key={`note-${i}`} data-testid="compare-note" className={cn('flex h-full min-w-0 flex-col border-l-[5px] p-4', tone[n.tone])}><div><Badge tone={n.tone === 'ok' ? 'ok' : n.tone === 'action' ? 'warn' : n.tone === 'info' ? 'info' : 'bad'}>{n.tag}</Badge></div>
            <div className="mt-2 break-words font-extrabold">{n.title}</div>{n.body && <p className="mt-1 text-[13px] text-ink-2">{n.body}</p>}
            <div className="mt-auto flex flex-wrap gap-1 pt-1.5">{(n.chips || []).map((c: string) => <span key={c} className="mono max-w-full break-all rounded-md border border-line px-1.5 py-0.5 text-[12px] text-ink-2">{c}</span>)}</div></Card>
        ))}
      </div>
      {vol.length > 1 && (
        <Card><CardHeader title="Row volume by day" />
          <ChartFrame title="Row volume by day" paletteAware spec={specFromRows('Row volume by day', vol, 'day', sides.map((s: any, i: number) => ({ key: `s${i}`, name: s.label })), 'line')}>{(ctx) => (
          <div className="h-[230px] px-3 pb-3"><ResponsiveContainer><LineChart data={vol}><CartesianGrid stroke="rgb(var(--line))" vertical={false} /><XAxis dataKey="day" {...axis} tickFormatter={(d) => String(d).slice(5)} /><YAxis {...axis} width={70} tickFormatter={compactNum} /><Tooltip />
            {sides.map((s: any, i: number) => <Line key={i} className={i ? 'chart-prior' : 'chart-main'} type="monotone" dataKey={`s${i}`} name={s.label} stroke={ctx.colors[i % ctx.colors.length]} strokeWidth={2.6} dot={false} activeDot={{ r: 5, strokeWidth: 3 }} animationDuration={1100} animationEasing="ease-out" />)}</LineChart></ResponsiveContainer></div>)}</ChartFrame></Card>
      )}
      <Card className="overflow-hidden" data-testid="compare-profile">
        <div className="flex flex-wrap items-start justify-between gap-3 px-4 pt-4">
          <div className="min-w-[220px] flex-1"><div className="font-extrabold">Column profile</div>
            <div className="text-[12.5px] text-ink-2">One bar per column and side, longest gaps first. Shaded rows differ or are missing on one side.</div></div>
          <div className="flex flex-wrap items-center gap-2">
            <Segmented size="sm" ariaLabel="Measure" value={metric} onChange={setMetric} options={METRIC.map((m) => ({ value: m.key, label: m.label }))} />
            <Segmented size="sm" ariaLabel="Order" value={order} onChange={setOrder} options={[{ value: 'diff', label: 'By difference' }, { value: 'name', label: 'A to Z' }]} />
          </div>
        </div>
        <ChartFrame title="Column profile" spec={specFromRows('Column profile', chart, 'name', [{ key: 'a', name: sides[0].label }, ...(cmp ? [{ key: 'b', name: sides[1].label }] : [])], 'bar', { unit: '%' })}>{(ctx) => (
          <ProfileBars chart={chart} sides={sides} cmp={!!cmp} metric={metric} dark={ctx.dark} animate={!ctx.reduce} />)}
        </ChartFrame>
      </Card>
      <Card>
        <CardHeader title={cmp ? 'Side-by-side comparison' : 'Column statistics'} description={cmp ? `Red cells differ by ${cmp.threshold} pp or more from the reference.` : undefined} />
        <div className="flex flex-wrap items-center gap-2 px-4 pb-3"><Input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search column" className="max-w-sm" aria-label="Search column" />
          {cmp && <><Button size="sm" variant={only ? 'primary' : 'secondary'} onClick={() => setOnly(!only)} data-testid="only-diffs">Only differences</Button><Button size="sm" variant={sort ? 'primary' : 'secondary'} onClick={() => setSort(!sort)}>Sort by largest difference</Button></>}
          <span className="text-[12px] text-ink-3">{shown.length} columns shown</span></div>
        <div className="max-h-[640px] overflow-auto border-t border-line">
          <table data-plain className="w-full text-[12.5px]" aria-label="Compared columns">
            <thead className="sticky top-0 z-10 bg-surface"><tr><th rowSpan={2} className="px-3 py-2 text-left">COLUMN_NAME</th>{sides.map((s: any, i: number) => <th key={i} colSpan={4} className="border-t-[3px] px-2 py-1.5 text-center" style={{ borderTopColor: SIDE_COLOR[i] }}>{s.label}</th>)}{cmp && <th rowSpan={2} className="px-3 text-right">RESULT</th>}</tr>
              <tr className="text-[12px] text-ink-3">{sides.map((_: any, i: number) => ['TOTAL_ROWS', 'NEG_PCT', 'NULL_PCT', 'ZERO_PCT'].map((h) => <th key={i + h} className="px-2 py-1 text-right font-semibold">{h}</th>))}</tr></thead>
            <tbody>{shown.map((r: any, ri: number) => (
              <tr key={r.name} className={cn('border-t border-line/60 hover:bg-[rgb(var(--hover))]', ri % 2 && 'bg-[rgb(var(--zebra))]')}>
                <td className="px-3 py-1.5"><b>{r.name}</b><div className="text-[12px] text-ink-3">{r.kind}</div></td>
                {sides.map((s: any, i: number) => {
                  const c = i === 0 ? r.a : r.b
                  if (!c) return <td key={i} colSpan={4} className="bg-[repeating-linear-gradient(135deg,rgb(244_63_94/.10)_0_6px,transparent_6px_12px)] text-center"><span className="inline-flex items-center gap-1.5 text-[12.5px] font-bold text-rose-900 dark:text-rose-200"><MinusCircle className="h-3.5 w-3.5" aria-hidden />Not in {s.label}</span></td>
                  return ['total_rows', 'neg_pct', 'null_pct', 'zero_pct'].map((k) => {
                    const d = i === 0 && cmp ? r.diffs?.[k] : undefined
                    const hot = d != null && Math.abs(d) >= cmp.threshold
                    return <td key={i + k} className={cn('px-2 py-1.5 text-right tabular', hot && 'bg-rose-100 font-extrabold text-rose-900 dark:bg-rose-500/20 dark:text-rose-200')}>{k === 'total_rows' ? NEVER_NEGATIVE(c[k]).toLocaleString() : pct(c[k])}{hot && <div className="text-[12px]">{d > 0 ? '+' : ''}{d} pp</div>}</td>
                  })
                })}
                {cmp && <td className="px-3 text-right">{r.status === 'match' ? <span className="inline-block rounded-full bg-emerald-100 px-2.5 py-0.5 text-[12px] font-bold text-emerald-900 dark:bg-emerald-500/20 dark:text-emerald-200">Match</span> : r.status === 'differs' ? <span className="inline-block rounded-full bg-rose-100 px-2.5 py-0.5 text-[12px] font-bold text-rose-900 dark:bg-rose-500/20 dark:text-rose-200">{r.max_diff_pp} pp</span> : <span className="inline-block rounded-full bg-amber-100 px-2.5 py-0.5 text-[12px] font-bold text-amber-950 dark:bg-amber-500/20 dark:text-amber-100">Missing</span>}</td>}
              </tr>
            ))}</tbody>
          </table>
        </div>
      </Card>
    </div>
  )
}

type ProfileRow = { name: string; flag: boolean; missing: number; a: number | null; b: number | null; diff: number | null }

/** Column profile as horizontal bars: one row per column, one bar per side, rows that differ or are missing shaded. */
function ProfileBars({ chart, sides, cmp, metric, dark, animate }: { chart: ProfileRow[]; sides: any[]; cmp: boolean; metric: string; dark: boolean; animate: boolean }) {
  const label = METRIC.find((m) => m.key === metric)?.label || ''
  const narrow = typeof window !== 'undefined' && window.innerWidth < 640
  const lim = narrow ? 14 : 26
  const per = cmp ? 34 : 22
  const height = Math.max(240, chart.length * per + 56)
  const top = Math.max(5, Math.ceil(Math.max(0, ...chart.map((c) => Math.max(c.a ?? 0, c.b ?? 0)))))
  const flagged = chart.filter((c) => c.flag).length
  const band = dark ? '#FB7185' : '#E11D48'
  const tickFill = dark ? '#C9E9FF' : '#334155'
  const tickHot = dark ? '#FECDD3' : '#881337'
  const Tick = (p: any) => {
    const row = chart[p.index] ?? chart.find((c) => c.name === p.payload?.value)
    const hot = !!row?.flag
    const text = String(p.payload.value)
    return (<g transform={`translate(${p.x},${p.y})`}>
      <text x={-6} y={0} dy={4} textAnchor="end" fontSize={12} fontWeight={hot ? 700 : 500} fill={hot ? tickHot : tickFill}>{text.length > lim ? `${text.slice(0, lim - 1)}…` : text}<title>{text}</title></text>
    </g>)
  }
  const Tip = ({ active, payload }: any) => {
    if (!active || !payload?.length) return null
    const r: ProfileRow = payload[0].payload
    const cell = (v: number | null, missing: boolean) => (missing ? 'not in this side' : pct(v))
    return (
      <div className="rounded-xl border border-line bg-surface px-3 py-2 text-[12.5px] text-ink shadow-lg">
        <div className="mono mb-1 font-bold">{r.name}</div>
        <div className="flex items-center gap-2"><i className="inline-block h-2.5 w-2.5 rounded-sm" style={{ background: SIDE_COLOR[0] }} />{sides[0].label}: <b>{cell(r.a, r.missing === 0)}</b></div>
        {cmp && <div className="flex items-center gap-2"><i className="inline-block h-2.5 w-2.5 rounded-sm" style={{ background: SIDE_COLOR[1] }} />{sides[1].label}: <b>{cell(r.b, r.missing === 1)}</b></div>}
        {cmp && <div className="mt-1 border-t border-line pt-1 text-ink-2">{r.missing >= 0 ? `Missing in ${sides[r.missing].label}` : r.diff == null ? 'No difference to show' : <>Difference: <b className="text-ink">{r.diff > 0 ? '+' : ''}{r.diff} pp</b></>}</div>}
      </div>)
  }
  return (
    <div className="px-4 pb-4" data-testid="compare-profile-chart">
      <div className="mb-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-[12.5px] text-ink-2" aria-label="Legend">
        <span className="font-bold text-ink">{label}</span>
        {sides.slice(0, cmp ? 2 : 1).map((x: any, i: number) => <span key={i} className="inline-flex items-center gap-1.5"><i className="inline-block h-3 w-3 rounded" style={{ background: SIDE_COLOR[i] }} />{x.label}</span>)}
        {cmp && <span className="inline-flex items-center gap-1.5"><i className="inline-block h-3 w-3 rounded border" style={{ background: `${band}33`, borderColor: band }} />Differs or missing ({flagged})</span>}
      </div>
      <div className="max-h-[460px] overflow-y-auto rounded-xl border border-line" tabIndex={0} aria-label={`${label} by column`}>
        <div style={{ height }}>
          <ResponsiveContainer width="100%" height="100%">
            <BarChart data={chart} layout="vertical" margin={{ top: 8, right: 24, left: 4, bottom: 8 }} barCategoryGap={cmp ? '22%' : '30%'} barGap={2}>
              <defs>{SIDE_COLOR.map((c, i) => (
                <linearGradient key={i} id={`pf-grad-${i}`} x1="0" y1="0" x2="1" y2="0"><stop offset="0%" stopColor={c} stopOpacity={0.55} /><stop offset="100%" stopColor={c} stopOpacity={1} /></linearGradient>))}</defs>
              <CartesianGrid className="chart-grid" stroke="rgb(var(--line))" horizontal={false} />
              {chart.map((c) => c.flag ? <ReferenceArea key={c.name} y1={c.name} y2={c.name} fill={band} fillOpacity={dark ? 0.24 : 0.12} ifOverflow="visible" /> : null)}
              <XAxis type="number" orientation="top" domain={[0, top]} allowDecimals tickFormatter={(v) => `${v}%`} tick={{ fill: tickFill, fontSize: 12 }} stroke="rgb(var(--line))" />
              <YAxis type="category" dataKey="name" width={narrow ? 108 : 196} interval={0} tick={<Tick />} stroke="rgb(var(--line))" />
              <Tooltip content={<Tip />} cursor={{ fill: 'rgb(var(--hover))' }} />
              <Bar dataKey="a" name={sides[0].label} fill="url(#pf-grad-0)" radius={[0, 6, 6, 0]} barSize={cmp ? 11 : 14} isAnimationActive={animate} animationDuration={900} animationEasing="ease-out" />
              {cmp && <Bar dataKey="b" name={sides[1].label} fill="url(#pf-grad-1)" radius={[0, 6, 6, 0]} barSize={11} isAnimationActive={animate} animationDuration={900} animationEasing="ease-out" />}
            </BarChart>
          </ResponsiveContainer>
        </div>
      </div>
    </div>
  )
}
