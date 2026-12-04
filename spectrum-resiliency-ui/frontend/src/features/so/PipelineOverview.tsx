// Pipeline Health overview: alerts, KPIs, delivery by SLO wave, the period at a glance and the trend.
// Modelled on the Feed Delivery Monitor e-mail, generic: every feed, wave and time comes from the data.
import { Link } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { Bar, BarChart, CartesianGrid, Cell, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { AlertTriangle, CheckCircle2, Clock3, Hourglass, Layers, ListChecks, PlayCircle, ShieldAlert, Timer, TrendingUp } from 'lucide-react'
import { api } from '@/lib/api'
import { useEnv } from '@/lib/env'
import { Skeleton } from '@/components/ui/core'
import { fmtN, StatusChip } from '@/features/so/common'
import { FrameworkBadge } from '@/features/experience/modules/Exports'
import { PeriodBar, usePeriod } from './period'
import { takeFresh, useRefreshAll } from './fresh'
import { Freshness } from '@/components/ui/extras'
import { ChartFrame } from '@/components/charts/ChartFrame'
import { specFromRows } from '@/lib/chartSpec'

type Row = { id: string; name: string; framework: string; status: string; slo: string; delayed: boolean; delay_reason: string | null; reasons: string[]; sched: string; deadline: string | null
  slo_label: string; start: string | null; end: string | null; usual_end: string | null; learning: boolean; runtime_min: number | null; records: number | null; median_records: number | null
  late_by_min: number | null; impacted_by: string[] }
type Overview = {
  period: { key: string; from: string; to: string; label: string; days: number }; focus_date: string
  kpis: { feeds: number; delivered: number; in_progress: number; not_started: number; breached: number; at_risk: number; delayed: number; impacted: number; slo_pct: number | null }
  period_kpis: { product_days: number; met: number; breached: number; delayed: number; slo_pct: number | null }
  alerts: { id: string; name: string; kind: 'breached' | 'delayed'; slo_label: string; late_by_min: number | null; reason: string; downstream: string[] }[]
  waves: { label: string; deadline: string; delivered: number; total: number; breached: number; rows: Row[] }[]
  trend: { date: string; due: number; met: number; breached: number; delayed: number; slo_pct: number | null }[]
  heatmap: { days: string[]; rows: { id: string; name: string; framework: string; cells: string[] }[] }
  products: { id: string; name: string; framework: string; days_due: number; met: number; breached: number; delayed: number; slo_pct: number; last: string; slo_label: string; records: number }[]
  settings: { at_risk_min: number; lookback_days: number; tolerance_min: number; tolerance_pct: number }
}

export function usePipeline() {
  const { env } = useEnv()
  const { period } = usePeriod()
  return useQuery({ queryKey: ['so-pipeline', env, period.query], queryFn: () => api<Overview>('/so/pipeline', { query: { ...period.query, ...takeFresh('pipeline') } }), staleTime: 15_000 })
}

const dur = (m: number | null) => (m == null ? '–' : m >= 60 ? `${Math.floor(m / 60)}h ${m % 60}m` : `${m}m`)
const SLO_LABEL: Record<string, { text: string; tone: string }> = { MET: { text: 'SLO met', tone: 'ok' }, BREACHED: { text: 'SLO breached', tone: 'crit' }, AT_RISK: { text: 'At risk', tone: 'warn' }, ON_TRACK: { text: 'On track', tone: 'info' }, NA: { text: 'Not due', tone: 'idle' } }

function SloChip({ slo }: { slo: string }) {
  const m = SLO_LABEL[slo] || SLO_LABEL.NA
  return <span data-glow={m.tone} className="inline-flex items-center whitespace-nowrap px-2 py-0.5 text-[11px]">{m.text}</span>
}

function Tile({ icon, label, value, sub, tone }: { icon: React.ReactNode; label: string; value: React.ReactNode; sub?: string; tone: 'brand' | 'ok' | 'warn' | 'bad' | 'info' | 'idle' }) {
  const c = { brand: '--brand-500', ok: '--ok', warn: '--warn', bad: '--bad', info: '--info', idle: '--ink-3' }[tone]
  return (
    <div className="clay-tile p-3.5" data-testid="pl-kpi" data-tone={tone} style={{ ['--tc' as string]: `var(${c})` }}>
      <div className="flex items-start gap-2.5">
        <span className="clay-badge [&>svg]:h-[18px] [&>svg]:w-[18px]" aria-hidden>{icon}</span>
        <div className="min-w-0"><div className="text-[11.5px] font-bold uppercase tracking-wide text-ink-2">{label}</div>
          <div className="mt-1 text-[28px] font-extrabold leading-none tabular text-ink">{value}</div></div>
      </div>
      {sub && <div className="mt-2 text-[12px] text-ink-2">{sub}</div>}
    </div>
  )
}

function Alerts({ o }: { o: Overview }) {
  const bad = o.alerts.filter((a) => a.kind === 'breached'), slow = o.alerts.filter((a) => a.kind === 'delayed')
  if (!o.alerts.length) return (
    <div role="status" data-testid="pl-alerts" data-state="clear" className="so-panel flex items-center gap-3 p-4" style={{ background: 'rgb(var(--ok) / .10)', boxShadow: 'inset 0 0 0 1px rgb(var(--ok) / .4)' }}>
      <CheckCircle2 className="h-6 w-6" style={{ color: 'rgb(var(--ok))' }} aria-hidden /><p className="text-[14px] font-semibold text-ink">Every feed is on time and as fast as usual.</p>
    </div>)
  return (
    <div role="alert" data-testid="pl-alerts" data-state={bad.length ? 'breached' : 'delayed'} className="so-panel p-4" style={{ background: `rgb(var(${bad.length ? '--bad' : '--warn'}) / .09)`, boxShadow: `inset 0 0 0 1px rgb(var(${bad.length ? '--bad' : '--warn'}) / .45)` }}>
      <div className="flex items-center gap-3">
        {bad.length ? <ShieldAlert className="h-6 w-6" style={{ color: 'rgb(var(--bad))' }} aria-hidden /> : <Clock3 className="h-6 w-6" style={{ color: 'rgb(var(--warn))' }} aria-hidden />}
        <h2 className="text-[15.5px] font-bold text-ink">{bad.length ? `${bad.length} feed${bad.length > 1 ? 's' : ''} breached SLO` : ''}{bad.length && slow.length ? ' · ' : ''}{slow.length ? `${slow.length} slower than usual` : ''}</h2>
      </div>
      <ul className="mt-3 divide-y divide-line/70">
        {o.alerts.map((a) => (
          <li key={a.id} className="grid gap-x-4 gap-y-1 py-2.5 sm:grid-cols-[minmax(0,260px)_1fr]" data-testid="pl-alert">
            <div className="flex flex-wrap items-center gap-2"><span className="font-semibold text-ink">{a.name}</span>
              <span data-glow={a.kind === 'breached' ? 'crit' : 'warn'} className="px-2 py-0.5 text-[11px]">{a.kind === 'breached' ? `SLO ${a.slo_label}` : 'Slower than usual'}</span>
              {a.late_by_min != null && <span data-glow="crit" className="px-2 py-0.5 text-[11px]">Late by {dur(a.late_by_min)}</span>}</div>
            <div className="text-[12.5px] text-ink-2">{a.reason}{a.downstream.length > 0 && <span className="ml-2 text-ink-3">Feeds: {a.downstream.join(', ')}</span>}</div>
          </li>))}
      </ul>
    </div>
  )
}

function Waves({ o }: { o: Overview }) {
  return (
    <div className="space-y-4" data-testid="pl-waves">
      {o.waves.map((w) => (
        <section key={w.label} className="so-panel overflow-hidden" data-testid="pl-wave" aria-label={`${w.label} SLO wave`}>
          <header className="flex flex-wrap items-center gap-3 border-b border-line px-4 py-3">
            <h3 className="text-[15px] font-bold text-ink">{w.label} SLO wave</h3>
            <span className="text-[12.5px] text-ink-3 tabular">{w.delivered}/{w.total} delivered</span>
            <span data-glow={w.breached ? 'crit' : 'ok'} className="px-2.5 py-0.5 text-[11px]">{w.breached ? `${w.breached} breached` : 'Clean'}</span>
          </header>
          <div className="overflow-x-auto">
            <table className="w-full min-w-[980px] text-left text-[12.5px]">
              <thead><tr className="text-[11px] uppercase tracking-wide text-ink-3">
                {['Feed', 'Sched', 'Start', 'End', 'Usual end', 'Runtime', 'Records · 30-day median', 'Run', 'SLO', 'Why'].map((h) => <th key={h} className="px-3 py-2 font-semibold">{h}</th>)}</tr></thead>
              <tbody>
                {w.rows.map((r) => (
                  <tr key={r.id} className="border-t border-line align-top" data-testid={`pl-row-${r.id}`} style={r.slo === 'BREACHED' ? { background: 'rgb(var(--bad) / .07)' } : r.delayed ? { background: 'rgb(var(--warn) / .07)' } : undefined}>
                    <td className="px-3 py-2.5"><Link to={`/products/${r.id}`} className="font-semibold text-ink hover:underline">{r.name}</Link><div className="mt-0.5"><FrameworkBadge fw={r.framework} /></div></td>
                    <td className="px-3 py-2.5 tabular text-ink-2">{r.sched}</td>
                    <td className="px-3 py-2.5 tabular text-ink-2">{r.start || '–'}</td>
                    <td className="px-3 py-2.5 tabular font-semibold text-ink">{r.end || '–'}</td>
                    <td className="px-3 py-2.5 tabular text-ink-2">{r.usual_end || <span className="text-ink-3">learning</span>}</td>
                    <td className="px-3 py-2.5 tabular text-ink-2">{dur(r.runtime_min)}</td>
                    <td className="px-3 py-2.5 tabular"><span className="font-semibold text-ink">{r.records != null ? fmtN(r.records) : '–'}</span>{r.median_records != null && <span className="text-ink-3"> · {fmtN(r.median_records)}</span>}</td>
                    <td className="px-3 py-2.5"><StatusChip status={r.status} size="sm" /></td>
                    <td className="px-3 py-2.5"><div className="flex flex-wrap gap-1"><SloChip slo={r.slo} />{r.delayed && <span data-glow="warn" className="px-2 py-0.5 text-[11px]">Delayed</span>}{r.impacted_by.length > 0 && <span data-glow="info" className="px-2 py-0.5 text-[11px]">Impacted</span>}</div></td>
                    <td className="max-w-[300px] px-3 py-2.5 text-ink-2">{[r.delay_reason, ...(r.slo === 'BREACHED' || r.status === 'ZERO VOLUME' ? r.reasons.slice(0, 1) : [])].filter(Boolean).join('. ') || '–'}{r.impacted_by.length > 0 && <div className="text-ink-3">Waiting on {r.impacted_by.join(', ')}</div>}</td>
                  </tr>))}
              </tbody>
            </table>
          </div>
        </section>))}
    </div>
  )
}

function PeriodTable({ o }: { o: Overview }) {
  return (
    <section className="so-panel overflow-hidden" data-testid="pl-products">
      <header className="flex flex-wrap items-center gap-3 border-b border-line px-4 py-3"><h3 className="text-[15px] font-bold text-ink">Every feed over the period</h3><span className="text-[12.5px] text-ink-3">{o.period.label}, worst compliance first</span></header>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[820px] text-left text-[12.5px]">
          <thead><tr className="text-[11px] uppercase tracking-wide text-ink-3">{['Feed', 'SLO', 'Days due', 'Compliance', 'Breached', 'Delayed', 'Latest status', 'Records'].map((h) => <th key={h} className="px-3 py-2 font-semibold">{h}</th>)}</tr></thead>
          <tbody>{o.products.map((p) => (
            <tr key={p.id} className="border-t border-line" data-testid={`pl-product-${p.id}`}>
              <td className="px-3 py-2.5"><Link to={`/products/${p.id}`} className="font-semibold text-ink hover:underline">{p.name}</Link><div className="mt-0.5"><FrameworkBadge fw={p.framework} /></div></td>
              <td className="px-3 py-2.5 text-ink-2">{p.slo_label}</td>
              <td className="px-3 py-2.5 tabular">{p.days_due}</td>
              <td className="px-3 py-2.5"><div className="flex items-center gap-2"><div className="h-2.5 w-28 overflow-hidden rounded-full bg-sunken ring-1 ring-line clay-track"><div className="h-full rounded-full" style={{ width: `${p.slo_pct}%`, background: `rgb(var(${p.slo_pct >= 98 ? '--ok' : p.slo_pct >= 90 ? '--warn' : '--bad'}))` }} /></div><span className="font-semibold tabular">{p.slo_pct}%</span></div></td>
              <td className="px-3 py-2.5 tabular">{p.breached ? <span data-glow="crit" className="px-2 py-0.5 text-[11px]">{p.breached}</span> : '0'}</td>
              <td className="px-3 py-2.5 tabular">{p.delayed ? <span data-glow="warn" className="px-2 py-0.5 text-[11px]">{p.delayed}</span> : '0'}</td>
              <td className="px-3 py-2.5"><StatusChip status={p.last} size="sm" /></td>
              <td className="px-3 py-2.5 tabular text-ink-2">{fmtN(p.records)}</td>
            </tr>))}</tbody>
        </table>
      </div>
    </section>
  )
}

const CELL: Record<string, { c: string; t: string }> = { met: { c: '--ok', t: 'SLO met' }, breached: { c: '--bad', t: 'SLO breached' }, delayed: { c: '--warn', t: 'Met, slower than usual' }, risk: { c: '--warn', t: 'At risk' }, pending: { c: '--info', t: 'On track' }, na: { c: '--line-strong', t: 'Not due' } }

function Trend({ o }: { o: Overview }) {
  const bars = o.trend.map((t) => ({ d: t.date.slice(5), pct: t.slo_pct ?? 0, due: t.due, breached: t.breached, delayed: t.delayed }))
  return (
    <section className="so-panel p-4" data-testid="pl-trend">
      <div className="flex flex-wrap items-center gap-3"><h3 className="text-[15px] font-bold text-ink">SLO compliance by day</h3><span className="text-[12.5px] text-ink-3">{o.trend.length} days, every feed due that day</span></div>
      <ChartFrame title="SLO compliance by day" className="mt-3" spec={specFromRows('SLO compliance by day', bars, 'd', [{ key: 'pct', name: 'SLO met (%)' }], 'bar', { unit: '%' })}>
      <div className="h-[190px]" role="figure" aria-label="SLO compliance per day">
        <ResponsiveContainer><BarChart data={bars} margin={{ top: 8, right: 8, left: 0, bottom: 0 }}>
          <CartesianGrid vertical={false} stroke="rgb(var(--line))" />
          <XAxis dataKey="d" tick={{ fontSize: 11.5, fill: 'rgb(var(--ink-3))' }} axisLine={false} tickLine={false} minTickGap={14} />
          <YAxis domain={[0, 100]} tick={{ fontSize: 11.5, fill: 'rgb(var(--ink-3))' }} axisLine={false} tickLine={false} width={34} tickFormatter={(v: number) => `${v}%`} />
          <Tooltip formatter={(v: number, _n, p) => [`${v}% (${p.payload.breached} breached, ${p.payload.delayed} slower than usual of ${p.payload.due})`, 'SLO met']} />
          <Bar dataKey="pct" radius={[8, 8, 3, 3]} maxBarSize={30} isAnimationActive>{bars.map((b, i) => <Cell key={i} fill={`rgb(var(${b.pct >= 98 ? '--ok' : b.pct >= 90 ? '--warn' : '--bad'}))`} />)}</Bar>
        </BarChart></ResponsiveContainer>
      </div>
      </ChartFrame>
      <div className="mt-4 overflow-x-auto" data-testid="pl-heatmap">
        <div className="grid min-w-[560px] gap-y-1" style={{ gridTemplateColumns: `minmax(150px,220px) repeat(${o.heatmap.days.length}, minmax(22px, 1fr))` }} role="table" aria-label="Status of every feed by day">
          <div role="row" className="contents"><div role="columnheader"><span className="sr-only">Feed</span></div>{o.heatmap.days.map((d) => <div key={d} className="text-center text-[10.5px] text-ink-3" role="columnheader">{d.slice(8)}</div>)}</div>
          {o.heatmap.rows.map((r) => (
            <div key={r.id} role="row" className="contents"><div className="truncate pr-2 text-[12px] text-ink-2" role="rowheader" title={r.name}>{r.name}</div>
              {r.cells.map((c, i) => <div key={i} role="cell" title={`${r.name}, ${o.heatmap.days[i]}: ${CELL[c].t}`} className="mx-0.5 h-5 rounded-md"
                style={{ background: c === 'na' ? 'rgb(var(--sunken))' : `rgb(var(${CELL[c].c}))`, boxShadow: c === 'na' ? 'inset 0 0 0 1px rgb(var(--line))' : `0 0 8px rgb(var(${CELL[c].c}) / .45)` }} />)}</div>))}
        </div>
        <ul className="mt-3 flex flex-wrap gap-x-4 gap-y-1 text-[11.5px] text-ink-3">{Object.entries(CELL).map(([k, v]) => <li key={k} className="flex items-center gap-1.5"><span className="h-3 w-3 rounded" style={{ background: k === 'na' ? 'rgb(var(--sunken))' : `rgb(var(${v.c}))`, boxShadow: k === 'na' ? 'inset 0 0 0 1px rgb(var(--line))' : undefined }} />{v.t}</li>)}</ul>
      </div>
    </section>
  )
}

export function PipelineOverview() {
  const q = usePipeline()
  const refreshAll = useRefreshAll()
  const { period } = usePeriod()
  const o = q.data
  return (
    <div className="space-y-5" data-testid="pipeline-overview">
      <PeriodBar note={o ? (period.key === '24h' ? `Today, ${o.focus_date}` : `${o.period.from} to ${o.period.to} · ${o.period.days} days`) : undefined} right={<Freshness fetching={q.isFetching} updatedAt={q.dataUpdatedAt} onRefresh={() => void refreshAll()} />} />
      {q.isError && <div className="so-panel p-4 text-[13px]" role="alert" style={{ boxShadow: 'inset 0 0 0 1px rgb(var(--bad) / .45)' }}>The pipeline overview could not load: {(q.error as Error).message}</div>}
      {!o ? <><Skeleton className="h-24" /><Skeleton className="h-28" /><Skeleton className="h-72" /></> : <>
        <Alerts o={o} />
        <div className="grid grid-cols-2 gap-4 md:grid-cols-4" data-testid="pl-kpis" aria-label={period.key === '24h' ? 'Today' : `Latest day, ${o.focus_date}`}>
          <Tile tone="ok" icon={<ListChecks />} label="Delivered" value={<>{o.kpis.delivered}<span className="text-[16px] text-ink-3">/{o.kpis.feeds}</span></>} sub="feeds completed" />
          <Tile tone="info" icon={<PlayCircle />} label="In progress" value={o.kpis.in_progress} sub="running now" />
          <Tile tone="idle" icon={<Hourglass />} label="Not started" value={o.kpis.not_started} sub="awaiting start" />
          <Tile tone="bad" icon={<ShieldAlert />} label="SLO breached" value={o.kpis.breached} sub="late or overdue" />
          <Tile tone="warn" icon={<AlertTriangle />} label="At risk" value={o.kpis.at_risk} sub={`≤ ${o.settings.at_risk_min} min to SLO`} />
          <Tile tone="warn" icon={<Timer />} label="Slower than usual" value={o.kpis.delayed} sub="against its own pattern" />
          <Tile tone="info" icon={<Layers />} label="Impacted" value={o.kpis.impacted} sub="waiting on late upstream" />
          <Tile tone={o.kpis.slo_pct == null || o.kpis.slo_pct >= 98 ? 'ok' : o.kpis.slo_pct >= 90 ? 'warn' : 'bad'} icon={<TrendingUp />} label={period.key === '24h' ? 'Today SLO' : 'Latest day SLO'} value={o.kpis.slo_pct != null ? `${o.kpis.slo_pct}%` : '–'} sub={`${o.kpis.feeds - o.kpis.breached} of ${o.kpis.feeds} due on time`} />
        </div>
        {period.key !== '24h' && (
          <div className="so-panel flex flex-wrap items-center gap-x-8 gap-y-2 px-4 py-3 text-[13px]" data-testid="pl-period-kpis">
            <b className="text-ink">{o.period.label}</b>
            <span><span className="text-[18px] font-extrabold tabular">{o.period_kpis.slo_pct ?? '–'}%</span> <span className="text-ink-3">SLO compliance</span></span>
            <span><span className="font-bold tabular">{fmtN(o.period_kpis.product_days)}</span> <span className="text-ink-3">feed-days due</span></span>
            <span data-glow={o.period_kpis.breached ? 'crit' : 'ok'} className="px-2.5 py-0.5 text-[12px]">{o.period_kpis.breached} breached</span>
            <span data-glow={o.period_kpis.delayed ? 'warn' : 'ok'} className="px-2.5 py-0.5 text-[12px]">{o.period_kpis.delayed} slower than usual</span>
          </div>)}
        {period.key === '24h' ? <Waves o={o} /> : <PeriodTable o={o} />}
        <Trend o={o} />
        {period.key !== '24h' && <details className="so-panel p-4 text-[13px]"><summary className="cursor-pointer font-semibold text-ink">Latest day by SLO wave ({o.focus_date})</summary><div className="mt-3"><Waves o={o} /></div></details>}
        <p className="text-[12px] text-ink-3">SLO met means delivered by the deadline plus grace. Slower than usual compares a feed with its own median finish over its previous {o.settings.lookback_days} scheduled runs, with {o.settings.tolerance_min} minutes or {o.settings.tolerance_pct}% of its usual run time as grace. All times are the feed's own time zone.</p>
      </>}
    </div>
  )
}
