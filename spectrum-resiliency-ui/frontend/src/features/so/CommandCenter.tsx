import { PipelineOverview } from './PipelineOverview'
import { takeFresh, useRefreshAll } from './fresh'
import { useEffect, useMemo, useRef } from 'react'
import gsap from 'gsap'
import { ScrollTrigger } from 'gsap/ScrollTrigger'
import { useWorld } from '@/features/experience/WorldProvider'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { CheckCircle2, CloudUpload, FileWarning, RefreshCw, Sparkles } from 'lucide-react'
import { Button, EmptyState, Skeleton } from '@/components/ui/core'
import { Freshness } from '@/components/ui/extras'
import { api } from '@/lib/api'
import { useEnv } from '@/lib/env'
import { cn } from '@/lib/utils'
import { openCopilot, statusFacts } from './copilotBus'
import { Chapter, EdgeWord, useHeroProgress } from './Cinematic'

gsap.registerPlugin(ScrollTrigger)
import { ago, DemoBadge, type Evaluation, fmtN, type Incident, Section, SevChip, stateLabel, StatusChip, statusTone } from './common'
import { CountUp } from '@/features/spectrum/CountUp'
import { ListBar, ListPager, nice, textMatch, useListParams, usePage } from './listing'

type CC = {
  generated_at: string; env: string; source: string; demo: boolean; elapsed_ms: number; health_score: number
  slo: { due: number; met: number; pct: number | null }; counts: Record<string, number>; severity: Record<string, number>
  products: (Evaluation & { run?: { start: string; end: string | null; status: string; attempts: number } })[]
  incidents: { open: number; sev1: number; unacknowledged: number; items: Incident[] }
  approvals_pending: number; exports: Evaluation[]
  dq: { product_id: string; name: string; errors: number; median: number; z: number; spike: boolean }[]
  recent_changes: { at: number; actor: string; category: string; action: string; object_type: string; object_id: string; outcome: string }[]
}

const OPS_TZ = 'America/New_York'
const FILTERS = ['all', 'attention', 'running', 'healthy', 'not expected'] as const
type Filter = typeof FILTERS[number]
const FILTER_LABEL: Record<Filter, string> = { all: 'All', attention: 'Needs attention', running: 'Not yet due / running', healthy: 'Healthy', 'not expected': 'Not expected / suppressed' }

function match(f: Filter, e: Evaluation) {
  if (f === 'all') return true
  if (f === 'attention') return e.severity === 'critical' || e.severity === 'warning' || e.dq_spike
  if (f === 'running') return e.status === 'NOT STARTED' || e.status === 'IN PROGRESS'
  if (f === 'healthy') return e.severity === 'healthy' && !e.dq_spike
  return e.status === 'NO DATA' || e.status === 'SUPPRESSED'
}

/** Hours since local midnight (ops time zone) for an ISO instant, relative to the business day of `ref`. */
function opsHour(iso: string, refDay: string): number {
  const d = new Date(iso)
  const parts = new Intl.DateTimeFormat('en-CA', { timeZone: OPS_TZ, year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }).formatToParts(d)
  const g = (t: string) => parts.find((p) => p.type === t)?.value || '0'
  const day = `${g('year')}-${g('month')}-${g('day')}`
  const dayDiff = Math.round((Date.parse(day) - Date.parse(refDay)) / 86400000)
  return dayDiff * 24 + Number(g('hour')) + Number(g('minute')) / 60
}

function FlightBoard({ products, clock }: { products: CC['products']; clock: string }) {
  const nav = useNavigate()
  const refDay = new Intl.DateTimeFormat('en-CA', { timeZone: OPS_TZ }).format(new Date(clock))
  const now = opsHour(clock, refDay)
  const H0 = 0, H1 = 24
  const x = (h: number) => `${(Math.min(Math.max(h, H0), H1) - H0) / (H1 - H0) * 100}%`
  const w = (a: number, b: number) => `${Math.max(0.4, (Math.min(b, H1) - Math.max(a, H0)) / (H1 - H0) * 100)}%`
  const ticks = [0, 3, 6, 9, 12, 15, 18, 21, 24]
  return (
    <div role="table" aria-label="SLO flight board: expected window versus actual run for each data product" className="text-[12.5px]">
      <div role="row" className="sticky top-16 z-10 grid grid-cols-[minmax(150px,220px)_118px_1fr] items-end gap-3 border-b border-line bg-surface pb-1.5 text-[11.5px] text-ink-3 max-md:grid-cols-[1fr_100px]">
        <span role="columnheader">Data product</span><span role="columnheader">Status</span>
        <div role="columnheader" className="relative h-4 max-md:hidden">{ticks.map((t) => <span key={t} className="absolute -translate-x-1/2 tabular" style={{ left: x(t) }}>{String(t).padStart(2, '0')}:00</span>)}<span className="sr-only">Time of day, Eastern</span></div>
      </div>
      {products.map((p) => {
        const open = opsHour(p.window_open, refDay), dl = opsHour(p.deadline, refDay), late = opsHour(p.late_after, refDay)
        const rs = p.run?.start ? opsHour(p.run.start, refDay) : null
        const re = p.run?.end ? opsHour(p.run.end, refDay) : (p.run ? now : null)
        const tone = statusTone(p.status)
        const muted = p.status === 'NO DATA' || p.status === 'SUPPRESSED'
        return (
          <div role="row" key={p.product_id} onClick={() => nav(`/products/${p.product_id}`)}
            className="group grid cursor-pointer grid-cols-[minmax(150px,220px)_118px_1fr] items-center gap-3 border-b border-line/70 py-2 hover:bg-sunken/60 max-md:grid-cols-[1fr_100px]">
            <div role="cell" className="min-w-0">
              <Link to={`/products/${p.product_id}`} onClick={(e) => e.stopPropagation()} className="block truncate font-semibold text-ink group-hover:text-brand-600">{p.name}</Link>
              <div className="truncate text-[11.5px] text-ink-3">{p.tier != null ? `Tier ${p.tier}` : p.domain} · due {new Date(p.deadline).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', timeZone: p.tz, timeZoneName: 'short' })}</div>
            </div>
            <div role="cell"><StatusChip status={p.status} size="sm" /></div>
            <div role="cell" className="relative h-7 max-md:hidden" aria-label={`${p.name}: window ${fmtH(open)} to ${fmtH(dl)}, grace to ${fmtH(late)}${rs != null ? `, ran ${fmtH(rs)} to ${re != null ? fmtH(re) : 'now'}` : ', no run'}`}>
              <div className="absolute inset-y-0 left-0 right-0">{ticks.slice(1, -1).map((t) => <span key={t} className="absolute inset-y-0 w-px bg-line/60" style={{ left: x(t) }} />)}</div>
              {!muted && <>
                <span title="Agreed load window" className="absolute top-1/2 h-3 -translate-y-1/2 rounded-sm bg-ink-3/15 ring-1 ring-inset ring-ink-3/25" style={{ left: x(open), width: w(open, dl) }} />
                <span title="Grace period" className="absolute top-1/2 h-3 -translate-y-1/2 rounded-r-sm" style={{ left: x(dl), width: w(dl, late), backgroundImage: 'repeating-linear-gradient(135deg, rgb(var(--st-warn) / .35) 0 3px, transparent 3px 6px)' }} />
                <span title="Deadline" className="absolute top-0.5 bottom-0.5 w-[2px] bg-ink-2/70" style={{ left: x(dl) }} />
              </>}
              {rs != null && re != null && (
                <span title={`Run ${fmtH(rs)}–${p.run?.end ? fmtH(re) : 'running'}`} className={cn('absolute top-1/2 h-[7px] -translate-y-1/2 rounded-full', `bg-st-${tone}`)} style={{ left: x(rs), width: w(rs, Math.max(re, rs + 0.15)) }} />
              )}
              {rs == null && !muted && now > late && <span className="absolute top-1/2 -translate-y-1/2 rounded bg-[#B42323] px-1 text-[10.5px] font-bold text-white" style={{ left: `calc(${x(late)} + 4px)` }}>missing</span>}
              {muted && <span className="absolute inset-y-0 left-0 flex items-center text-[11.5px] text-ink-3">{p.reasons[0]}</span>}
              <span aria-hidden className="so-now-line pointer-events-none absolute -inset-y-2 w-[2px] bg-[rgb(var(--signal))]" style={{ left: x(now) }} />
            </div>
            <div role="cell" className="col-span-2 -mt-1 text-[11.5px] text-ink-3 md:hidden">{p.reasons[0] || (p.rows != null ? `${fmtN(p.rows)} rows` : '')}</div>
          </div>
        )
      })}
      <div className="mt-3 flex flex-wrap items-center gap-4 text-[11.5px] text-ink-3">
        <span className="flex items-center gap-1.5"><span className="h-2.5 w-5 rounded-sm bg-ink-3/15 ring-1 ring-ink-3/25" />agreed window</span>
        <span className="flex items-center gap-1.5"><span className="h-2.5 w-5" style={{ backgroundImage: 'repeating-linear-gradient(135deg, rgb(var(--st-warn) / .5) 0 3px, transparent 3px 6px)' }} />grace</span>
        <span className="flex items-center gap-1.5"><span className="h-[7px] w-5 rounded-full bg-st-ok" />actual run</span>
        <span className="flex items-center gap-1.5"><span className="h-3 w-[2px] bg-[rgb(var(--signal))]" />now ({fmtH(now)} ET)</span>
        <span>Times shown in Eastern; each product's SLO is evaluated in its own time zone (DST-aware).</span>
      </div>
    </div>
  )
}

function fmtH(h: number) {
  const hh = Math.floor(((h % 24) + 24) % 24), mm = Math.round((h - Math.floor(h)) * 60)
  return `${String(hh).padStart(2, '0')}:${String(mm === 60 ? 59 : mm).padStart(2, '0')}`
}

export function CommandCenterPage() {
  const { env } = useEnv()
  const [sp, setSp] = useSearchParams()
  const filter = (sp.get('filter') as Filter) || 'all'
  const refreshAll = useRefreshAll()
  const q = useQuery({ queryKey: ['so-cc', env], queryFn: () => api<CC>('/so/command-center', { query: takeFresh('cc') }) })
  const heroP = useHeroProgress()
  const d = q.data
  const lp = useListParams()
  const text = lp.get('q'), domain = lp.get('domain'), status = lp.get('status'), tier = lp.get('tier')
  const products = useMemo(() => (d?.products || []).filter((p) => match(filter, p) && textMatch(text, p.name, p.target, p.owner, p.product_id, p.domain) && (!domain || p.domain === domain) && (!status || p.status === status) && (!tier || String(p.tier) === tier)), [d, filter, text, domain, status, tier])
  const opts = (f: (p: Evaluation) => string | number | undefined) => [...new Set((d?.products || []).map(f).filter((v) => v != null && v !== '').map(String))].sort()
  const pg = usePage(products, lp.page, (n) => lp.set('page', String(n)))
  const attention = d ? d.products.filter((p) => p.severity === 'critical').length : 0
  const warn = d ? d.products.filter((p) => p.severity === 'warning' || p.dq_spike).length : 0
  const nav = useNavigate()
  const { world } = useWorld()
  const heroRef = useRef<HTMLDivElement>(null)
  // scrolling out of the hero moves the camera: the sculpture rises and recedes behind the chapters
  useEffect(() => {
    if (!world || !heroRef.current) return
    const st = ScrollTrigger.create({ trigger: heroRef.current, start: 'bottom 70%', onEnter: () => world.go('horizonDeep', 1.1), onLeaveBack: () => world.go('horizon', 1.0) })
    return () => st.kill()
  }, [world])
  return (
    <div className="space-y-16 pb-10">
      {/* 00 - the hero: the signal sphere is the portfolio itself */}
      <section aria-labelledby="hz-title" data-testid="cc-summary" className="relative -mx-4 -mt-[88px] overflow-hidden sm:-mx-6 lg:-mx-8">
        <div ref={heroRef} onClick={(e) => { if (!(e.target as HTMLElement).closest('a,button,input,label')) world?.pick() }}
          className="relative min-h-[420px] pb-10 pt-[104px] text-white lg:min-h-[440px]" data-testid="hero">
          <div aria-hidden className="pointer-events-none absolute inset-0 bg-[linear-gradient(90deg,rgb(3_11_29/.82)_0%,rgb(3_11_29/.6)_38%,rgb(3_11_29/0)_62%)]" />
          <EdgeWord text="Horizon" className="absolute right-3 top-28 hidden text-[88px] lg:block xl:right-8 xl:text-[120px]" />
          <div className="relative z-10 mx-auto max-w-[1480px] px-4 sm:px-6 lg:px-8" style={{ transform: `translateY(${heroP * -60}px)`, opacity: 1 - heroP * 0.6 }}>
            <div className="flex flex-wrap items-center gap-2 text-[12.5px] text-white/70">
              <span className="font-mono text-[#00D9FF]">00</span><span>Today on the horizon</span>
              {d && <><span aria-hidden>·</span><span>{new Date(d.generated_at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', timeZone: OPS_TZ, timeZoneName: 'short' })}</span><span aria-hidden>·</span><span>{d.env}</span>{d.demo && <DemoBadge />}</>}
            </div>
            <h1 id="hz-title" className="sr-only">Horizon</h1>
            {!d ? <Skeleton className="mt-8 h-40 w-[520px] max-w-full bg-white/10" /> : <>
              <div className="mt-4 grid items-end gap-x-10 gap-y-6 lg:grid-cols-[minmax(0,1fr)_auto]" data-testid="hero-compact">
                <div className="min-w-0">
                  <div className="flex items-end gap-3">
                    <span className="text-[60px] font-semibold leading-[0.85] tracking-[-0.05em] text-white tabular sm:text-[68px]" aria-label={`${attention} data products need attention`}><CountUp value={String(attention)} ms={700} /></span>
                    <p className="mb-1 max-w-[18ch] text-[19px] font-semibold leading-[1.15] tracking-[-0.02em] sm:text-[21px]">{attention === 1 ? 'data product needs attention' : attention ? 'data products need attention' : 'nothing needs attention'}</p>
                  </div>
                  <p className="mt-3 text-[13.5px] leading-relaxed text-white/90" data-testid="hero-breakdown">
                    {[warn ? `${warn} with warnings` : '', `${d.counts['NOT STARTED'] || 0} not yet due`, `${d.counts['IN PROGRESS'] || 0} running`, `${(d.counts['NO DATA'] || 0) + (d.counts['SUPPRESSED'] || 0)} not expected today`].filter(Boolean).join(' · ')}
                  </p>
              <div className="mt-4 flex flex-wrap gap-2">
                <Button variant="primary" onClick={() => nav('/incidents')}>Open {d.incidents.open} incidents</Button>
                <Button variant="secondary" icon={<Sparkles className="h-4 w-4" />} onClick={() => openCopilot({ question: attention ? `What needs attention across all pipelines today and why? Start from the portfolio status, then find the cause for each pipeline that is late, failed, zero volume or has a DQ spike, and say what it affects.` : `Give me today's health summary of all pipelines: what is on track, what is still to run, and anything unusual compared with normal.`, context: { page: 'horizon', facts: statusFacts(d) } })}>Ask why</Button>
                <Button variant="ghost" icon={<RefreshCw className={cn('h-4 w-4', q.isFetching && 'animate-spin')} />} onClick={() => void refreshAll()} className="text-white/80 hover:text-white">Refresh</Button>
              </div>
                </div>
              <dl className="grid grid-cols-2 gap-x-8 gap-y-4 sm:grid-cols-4 lg:self-center">
                <HeroStat k="On time with data" v={d.slo.pct != null ? `${d.slo.pct}%` : '–'} sub={`${d.slo.met} of ${d.slo.due} due`} hot={d.slo.pct != null && d.slo.pct < 90} />
                <HeroStat k="Open incidents" v={String(d.incidents.open)} sub={`${d.incidents.sev1} SEV1`} hot={!!d.incidents.sev1} />
                <HeroStat k="Not acknowledged" v={String(d.incidents.unacknowledged)} sub="waiting for an owner" hot={!!d.incidents.unacknowledged} />
                <HeroStat k="Need attention" v={String(attention)} sub="data products" hot={!!attention} />
              </dl>
              </div>
            </>}
          </div>
        </div>
      </section>

      <PipelineOverview />

      {q.isError && <EmptyState title="Horizon could not load" body={(q.error as Error).message} action={<Button onClick={() => q.refetch()}>Try again</Button>} />}
      {!d ? <Skeleton className="h-96" /> : <>
        <Chapter id="board" n="01" title="The horizon" line="Every product against its agreed window: grey is the window, hatched is grace, the bar is the actual run, the cyan line is now."
          aside={<div className="flex flex-wrap items-center gap-3">
            <Freshness fetching={q.isFetching} updatedAt={q.dataUpdatedAt} onRefresh={() => void refreshAll()} />
            <div role="group" aria-label="Filter products" className="flex flex-wrap gap-1">
            {FILTERS.map((f) => <button key={f} onClick={() => { const n = new URLSearchParams(sp); f === 'all' ? n.delete('filter') : n.set('filter', f); n.delete('page'); setSp(n, { replace: true }) }} aria-pressed={filter === f}
              className={cn('rounded-md px-2.5 py-1 text-[12px] font-semibold transition-colors cursor-pointer', filter === f ? 'bg-navy-900 text-white dark:bg-white dark:text-navy-900' : 'text-ink-2 hover:bg-sunken')}>{FILTER_LABEL[f]}</button>)}
          </div></div>}>
          <div className="so-panel">
            <ListBar q={text} onQ={(v) => lp.set('q', v)} placeholder="Search pipelines by name, table, owner or job" get={lp.get} set={lp.set} count={products.length} total={d.products.length} testId="board-bar"
              filters={[{ key: 'domain', label: 'Domain', options: opts((p) => p.domain) }, { key: 'status', label: 'Status', all: 'Any status', options: opts((p) => p.status), format: nice }, { key: 'tier', label: 'Tier', all: 'Any tier', options: opts((p) => p.tier), format: (t) => `Tier ${t}` }]} />
            <div className="p-4">{products.length ? <FlightBoard products={pg.slice} clock={d.generated_at} /> : <EmptyState title="Nothing matches" body="Change the search or a filter to see more pipelines." action={<Button onClick={() => lp.clear()}>Clear filters</Button>} />}</div>
            <ListPager page={pg.page} pages={pg.pages} total={pg.total} onPage={(n) => lp.set('page', String(n))} label="pipelines" />
          </div>
        </Chapter>

        <Chapter id="incq-ch" n="02" title="Incidents and deliveries" line="Who owns what, how long it has been open, and whether the files reached their buckets.">
        <div className="grid gap-5 xl:grid-cols-[1.25fr_1fr]">
          <Section id="incq" title="Incident queue" aside={<Link to="/incidents" className="link text-[12.5px]">All incidents</Link>}>
            {d.incidents.items.length ? <ul className="divide-y divide-line">{d.incidents.items.map((i) => (
              <li key={i.incident_id}>
                <Link to={`/incidents/${i.incident_id}`} className="grid grid-cols-[auto_1fr_auto] items-center gap-3 py-2.5 hover:bg-sunken/60 -mx-2 px-2 rounded-lg">
                  <SevChip sev={i.severity} />
                  <span className="min-w-0"><span className="block truncate font-semibold text-ink">{i.title}</span>
                    <span className="block truncate text-[12px] text-ink-3">{i.incident_id} · {i.owner || 'unassigned'} · {i.impact.downstream_products.length ? `impacts ${i.impact.downstream_products.map((x) => x.name).join(', ')}` : 'no downstream products'}</span></span>
                  <span className="text-right text-[12px]"><span className={cn('block font-semibold', i.acknowledged_at ? 'text-ink-2' : 'st-crit')}>{i.acknowledged_at ? stateLabel(i.state) : 'Not acknowledged'}</span><span className="text-ink-3">open {ago(i.detected_at, Date.parse(d.generated_at) / 1000)}</span></span>
                </Link></li>))}</ul>
              : <EmptyState icon={<CheckCircle2 />} title="No open incidents" body="Detections appear here with severity, owner and age." />}
          </Section>
          <Section id="exp" title="Files and exports" aside={<span className="text-[12px] text-ink-3">Rows exclude header lines</span>}>
            <ul className="space-y-3">{d.exports.map((e) => {
              const dv = e.delivery
              return (
                <li key={e.product_id} className="rounded-lg border border-line p-3">
                  <div className="flex items-center justify-between gap-2"><Link to={`/products/${e.product_id}`} className="font-semibold hover:underline">{e.name}</Link><StatusChip status={e.status} size="sm" /></div>
                  {dv && <div className="mt-2 grid grid-cols-3 gap-2 text-[12px]">
                    <div><div className="text-ink-3">Parts</div><div className={cn('font-bold tabular', dv.parts_arrived < dv.expected_parts && 'st-crit')}>{dv.parts_arrived} / {dv.expected_parts}</div></div>
                    <div><div className="text-ink-3">Done file</div><div className={cn('font-bold', !dv.done_file && 'st-crit')}>{dv.done_file ? 'Written' : 'Missing'}</div></div>
                    <div><div className="text-ink-3">Rows vs source</div><div className={cn('font-bold tabular', dv.source_rows != null && dv.rows_excl_header !== dv.source_rows && 'st-warn')}>{fmtN(dv.rows_excl_header)}{dv.source_rows != null && <span className="font-normal text-ink-3"> / {fmtN(dv.source_rows)}</span>}</div></div>
                  </div>}
                  {!!e.reasons.length && <p className="mt-2 flex items-start gap-1.5 text-[12px] text-ink-2"><FileWarning className="mt-0.5 h-3.5 w-3.5 shrink-0 st-warn" />{e.reasons.join('; ')}</p>}
                  <p className="mt-1 flex items-center gap-1 truncate font-mono text-[11px] text-ink-3"><CloudUpload className="h-3 w-3" />s3://{dv?.bucket}/{dv?.prefix}</p>
                </li>)
            })}</ul>
          </Section>
        </div>

        </Chapter>

        <Chapter id="dq-ch" n="03" title="Quality and change" line="Rejected rows against their normal level, and what changed today.">
        <div className="grid gap-5 xl:grid-cols-[1fr_1fr]">
          <Section id="dq" title="Data quality rejections today" aside={<Link to="/dq/trending" className="link text-[12.5px]">DQ trending</Link>}>
            <ul className="space-y-2.5">{[...d.dq].sort((a, b) => (b.z || 0) - (a.z || 0)).map((r) => {
              const max = Math.max(...d.dq.map((x) => Math.max(x.errors, x.median)), 1)
              return (
                <li key={r.product_id} className="grid grid-cols-[150px_1fr_110px] items-center gap-3 text-[12.5px]">
                  <Link to={`/products/${r.product_id}`} className="truncate font-semibold hover:underline">{r.name}</Link>
                  <div className="relative h-4 rounded bg-sunken" aria-label={`${r.errors} rejected today versus median ${r.median}`}>
                    <span className={cn('absolute inset-y-0 left-0 rounded', r.spike ? 'bg-st-crit' : 'bg-st-info')} style={{ width: `${100 * r.errors / max}%` }} />
                    <span title="28-day median" className="absolute -inset-y-0.5 w-[2px] bg-ink" style={{ left: `${100 * r.median / max}%` }} />
                  </div>
                  <span className={cn('text-right tabular', r.spike && 'font-bold st-crit')}>{fmtN(r.errors)} <span className="font-normal text-ink-3">vs {fmtN(r.median)}</span></span>
                </li>)
            })}</ul>
            <p className="mt-3 text-[11.5px] text-ink-3">Bar = rejected rows today; tick = 28-day median. A spike needs robust z &gt; 6 and more than 3× the median.</p>
          </Section>
          <Section id="chg" title="Recent changes and recovery">
            {d.recent_changes.length ? <ol className="relative space-y-2.5 border-l border-line pl-4">{d.recent_changes.map((c, i) => (
              <li key={i} className="text-[12.5px]"><span className="absolute -left-[5px] mt-1.5 h-2.5 w-2.5 rounded-full bg-line-strong" />
                <span className="font-semibold text-ink">{c.action.replace(/_/g, ' ').toLowerCase()}</span> <span className="text-ink-3">{c.category} {c.object_id}</span>
                <div className="text-[11.5px] text-ink-3">{c.actor} · {new Date(c.at * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', timeZone: 'America/New_York', timeZoneName: 'short' })}</div></li>))}</ol>
              : <EmptyState title="No changes yet today" body="Incident transitions, approvals and configuration changes appear here." />}
          </Section>
        </div>
        </Chapter>
      </>}
    </div>
  )
}

function HeroStat({ k, v, sub, hot }: { k: string; v: string; sub: string; hot?: boolean }) {
  return <div><dt className="text-[12.5px] font-medium text-white/85">{k}</dt><dd className={cn('mt-1.5 text-[26px] font-semibold leading-none tracking-[-0.03em] tabular', hot ? 'text-[#ff8a98]' : 'text-white')}><CountUp value={v} /></dd><dd className="mt-1 text-[12px] text-white/80">{sub}</dd></div>
}
