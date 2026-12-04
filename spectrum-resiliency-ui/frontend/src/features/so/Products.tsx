import { useEffect, useMemo, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import '@/lib/chartMotion'
import { Settings2, Sparkles, Star } from 'lucide-react'
import { PageHeader } from '@/components/layout/Shell'
import { Button, EmptyState, Skeleton } from '@/components/ui/core'
import { takeFresh, useRefreshAll } from './fresh'
import { Freshness, RowsSkeleton } from '@/components/ui/extras'
import { api } from '@/lib/api'
import { useEnv } from '@/lib/env'
import { cn } from '@/lib/utils'
import { EvidenceChart } from './Copilot'
import { openCopilot } from './copilotBus'
import { DemoBadge, type Evaluation, fmtN, type Incident, Section, SevChip, stateLabel, StatusChip, whyAsk } from './common'
import { MiniTable } from './Incidents'
import { favorites, rememberRecent, toggleFavorite } from './hooks'
import { ListBar, ListPager, nice, textMatch, useListParams, usePage } from './listing'
import { ChartFrame } from '@/components/charts/ChartFrame'
import { specFromRows } from '@/lib/chartSpec'
import { useIsDark } from '@/components/charts/ChartFrame'
import { seriesColors, useChartPalette } from '@/lib/chartPalettes'

type ProductRow = { id: string; name: string; domain: string; tier: number; owner: string; kind: string; target: string; schedule: { calendar: string; tz: string; window_open: string; deadline: string; grace_min: number }
  status: string; severity: string; rows: number | null; expected: number | null; reasons: string[]; upstream: string[]; consumers: string[] }

export function ProductsPage() {
  const { env } = useEnv()
  const refreshAll = useRefreshAll()
  const q = useQuery({ queryKey: ['so-products', env], queryFn: () => api<{ items: ProductRow[]; source: string; evidence_unavailable?: string | null; catalog_is_demo?: boolean; real?: boolean; catalog_source?: string | null; real_error?: string | null }>('/so/products', { query: takeFresh('products') }) })
  const lp = useListParams()
  const text = lp.get('q'), domain = lp.get('domain'), status = lp.get('status'), tier = lp.get('tier'), kind = lp.get('kind')
  const all = q.data?.items || []
  const items = all.filter((p) => textMatch(text, p.name, p.target, p.owner, p.id, p.domain) && (!domain || p.domain === domain) && (!status || p.status === status) && (!tier || String(p.tier) === tier) && (!kind || p.kind === kind))
  const opts = (f: (p: ProductRow) => string | number | undefined) => [...new Set(all.map(f).filter((v) => v != null && v !== '').map(String))].sort()
  const pg = usePage(items, lp.page, (n) => lp.set('page', String(n)))
  const set = lp.set
  return (
    <div className="space-y-5">
      <PageHeader title="Data products" description="Every monitored table and delivery, with its contract." actions={q.data?.source.startsWith('DEMO') ? <DemoBadge /> : null} />
      <div className="so-panel">
        <div className="flex justify-end px-4 pt-3"><Freshness fetching={q.isFetching} updatedAt={q.dataUpdatedAt} onRefresh={() => void refreshAll()} /></div>
        <ListBar q={text} onQ={(v) => set('q', v)} placeholder="Search by name, table, owner or job" get={lp.get} set={set} count={items.length} total={all.length}
          filters={[{ key: 'domain', label: q.data?.real ? 'Schema' : 'Domain', all: q.data?.real ? 'All schemas' : 'All domains', options: opts((p) => p.domain) }, { key: 'status', label: 'Status', all: 'Any status', options: opts((p) => p.status), format: nice },
            { key: 'tier', label: 'Tier', all: 'Any tier', options: opts((p) => p.tier), format: (t) => `Tier ${t}` }, { key: 'kind', label: 'Type', all: 'Loads and exports', options: opts((p) => p.kind), format: nice }]} />
        {q.data?.evidence_unavailable && <div className="mx-4 mt-3 rounded-lg bg-warn/10 px-3 py-2 text-[12.5px] text-ink" data-testid="evidence-notice"><b>No evidence yet.</b> {q.data.evidence_unavailable}</div>}
        {q.data?.real && !q.data.real_error && <div className="mx-4 mt-3 rounded-lg bg-sunken px-3 py-2 text-[12.5px] text-ink-2" data-testid="real-notice"><b className="text-ink">Real pipelines.</b> These are the active EH configurations in <code className="font-mono text-[11.5px]">{q.data.catalog_source}</code>; runs, counts and rejects come from the run audit and each pipeline's error table.</div>}
        {q.data?.real_error && <div className="mx-4 mt-3 rounded-lg bg-warn/10 px-3 py-2 text-[12.5px] text-ink" data-testid="real-error"><b>Pipelines could not be read.</b> {q.data.real_error} — the metadata connection in <code className="font-mono text-[11.5px]">config/databases.yaml</code> needs SELECT on the EH tables.</div>}
        {q.data?.catalog_is_demo && <div className="mx-4 mt-3 rounded-lg bg-sunken px-3 py-2 text-[12.5px] text-ink-2" data-testid="catalog-notice">This is the sample catalog shipped with the app. Describe your own data products in <code className="font-mono text-[11.5px]">config/data_products.yaml</code> to monitor real pipelines.</div>}
        {q.isError ? <EmptyState title="Data products could not load" body={(q.error as Error).message} action={<Button onClick={() => q.refetch()}>Try again</Button>} />
          : q.isLoading ? <RowsSkeleton rows={10} cols={6} /> : items.length === 0 ? <EmptyState title="No products match" body="Clear a filter to see more." action={<Button onClick={() => lp.clear()}>Clear filters</Button>} /> : (
          <div className="overflow-x-auto"><table className="w-full text-[13px]">
            <thead><tr className="text-left text-[12px]">{['Product', 'Status', 'Today', 'Contract', 'Owner', 'Depends on'].map((h) => <th key={h} scope="col" className="px-4 py-2 font-semibold">{h}</th>)}</tr></thead>
            <tbody>{pg.slice.map((p) => (
              <tr key={p.id} className="border-t border-line align-top">
                <td className="px-4 py-2.5"><Link to={`/products/${p.id}`} className="font-semibold hover:text-brand-600 hover:underline">{p.name}</Link><div className="font-mono text-[11px] text-ink-3">{p.target}</div></td>
                <td className="px-4 py-2.5"><StatusChip status={p.status} size="sm" /><div className="mt-1 max-w-[260px] text-[11.5px] text-ink-3">{p.reasons[0]}</div></td>
                <td className="px-4 py-2.5 tabular">{p.kind === 'export' ? 'delivery' : <>{fmtN(p.rows)}<div className="text-[11.5px] text-ink-3">expected {fmtN(p.expected)}</div></>}</td>
                <td className="px-4 py-2.5 text-[12px]">{p.schedule.calendar.replace('_', ' ')} · {p.schedule.window_open}–{p.schedule.deadline} +{p.schedule.grace_min}m<div className="text-ink-3">{p.schedule.tz}{p.tier != null ? ` · Tier ${p.tier}` : ''}</div></td>
                <td className="px-4 py-2.5 text-[12px]">{p.owner}<div className="text-ink-3">{p.domain}</div></td>
                <td className="px-4 py-2.5 text-[12px] text-ink-2">{p.upstream.join(', ') || '–'}</td>
              </tr>))}</tbody></table></div>)}
        <ListPager page={pg.page} pages={pg.pages} total={pg.total} onPage={(n) => set('page', String(n))} label="products" />
      </div>
    </div>
  )
}

type Detail = { product: { id: string; name: string; tier: number; owner: string; oncall: string; target: string; domain: string; kind?: string; load_type?: string; expect_zero_on?: string[]; schedule: ProductRow['schedule']; eh_config?: { workflow: string; mapping: string; job: string }; export?: { type: string } }
  evaluation: Evaluation; series: { date: string; rows: number | null; rejects: number | null; expected_zero?: boolean; rerun?: boolean; status?: string }[]; dq: { date: string; code: string; n: number }[]
  feeds: { file: string; date: string; arrived: string; bytes: number; rows: number }[]; incidents: Incident[]; impact: Incident['impact']; upstream: { id: string; name: string }[]; source: string }

export function ProductDetailPage() {
  const { id = '' } = useParams()
  const { env } = useEnv()
  const [days, setDays] = useState(45)
  const [view, setView] = useState<'daily' | 'monthly'>('daily')
  const q = useQuery({ queryKey: ['so-product', env, id, days], queryFn: () => api<Detail>(`/so/products/${id}`, { query: { days } }) })
  const monthly = useQuery({ queryKey: ['so-product-m', env, id], queryFn: () => api<{ items: { month: string; rows: number; runs: number; failures: number; partial: boolean }[]; note: string }>(`/so/products/${id}/monthly`), enabled: view === 'monthly' })
  const [fav, setFav] = useState(() => favorites().some((f) => f.to === `/products/${id}`))
  const d = q.data
  useEffect(() => { if (d) rememberRecent({ label: d.product.name, to: `/products/${id}`, kind: 'product' }) }, [d?.product.name]) // eslint-disable-line react-hooks/exhaustive-deps
  const dqByCode = useMemo(() => {
    const m: Record<string, Record<string, number | string>> = {}
    const codes = new Set<string>()
    for (const r of d?.dq || []) { (m[r.date] ||= { date: r.date })[r.code] = r.n; codes.add(r.code) }
    return { rows: Object.values(m).sort((a, b) => String(a.date).localeCompare(String(b.date))), codes: [...codes] }
  }, [d])
  const { palette: chartPalette } = useChartPalette(), chartDark = useIsDark()
  const palette = seriesColors(chartPalette, chartDark)       // the person's palette; never violet
  if (q.isError) return <EmptyState title="Product not found" body={(q.error as Error).message} action={<Link className="link" to="/products">All products</Link>} />
  if (!d) return <div className="space-y-4"><Skeleton className="h-16" /><Skeleton className="h-72" /></div>
  const e = d.evaluation, p = d.product
  const chart = { kind: 'line', title: `Rows loaded per business date (${days} days) with the same-weekday expected band`, x: d.series.map((s) => s.date), series: [{ name: 'Rows loaded', data: d.series.map((s) => (s.expected_zero ? null : s.rows ?? 0)) as number[] }],
    band: { lower: e.baseline.lower, upper: e.baseline.upper, expected: e.baseline.expected }, annotations: d.series.filter((s) => s.rerun).map((s) => ({ x: s.date, label: 're-run' })) }
  const ehLink = p.eh_config ? `/configs/${p.export ? 's3' : 'eh'}/edit?w=${encodeURIComponent(p.eh_config.workflow)}&m=${encodeURIComponent(p.eh_config.mapping)}&j=${encodeURIComponent(p.eh_config.job)}` : null
  return (
    <div className="space-y-5">
      <PageHeader crumbs={<><Link to="/products" className="hover:underline">Data products</Link> / {p.domain}</>} title={p.name}
        description={<span className="flex flex-wrap items-center gap-2"><StatusChip status={e.status} size="sm" /><span className="font-mono text-[12px]">{p.target}</span><span>{p.tier != null ? `· Tier ${p.tier} ` : ''}· {p.owner}{p.oncall ? ` · on-call ${p.oncall}` : ''}</span>{d.source.startsWith('DEMO') && <DemoBadge />}</span>}
        actions={<>
          <Button variant="ghost" aria-pressed={fav} icon={<Star className={cn('h-4 w-4', fav && 'fill-current text-amber-400')} />} onClick={() => setFav(toggleFavorite({ label: p.name, to: `/products/${id}` }))}>{fav ? 'Favorite' : 'Add to favorites'}</Button>
          {ehLink && <Link to={ehLink}><Button variant="secondary" icon={<Settings2 className="h-4 w-4" />}>EH configuration</Button></Link>}
          <Button variant="primary" icon={<Sparkles className="h-4 w-4" />} onClick={() => openCopilot(whyAsk({ id, name: p.name, domain: p.domain, target: p.target }, e))}>Ask why</Button>
        </>} />
      <div className="grid grid-cols-[minmax(0,1fr)] gap-5 xl:grid-cols-[minmax(0,1.6fr)_minmax(0,1fr)]">
        <Section id="trend" title="Volume trend" aside={<div className="flex items-center gap-1.5">
          {(['daily', 'monthly'] as const).map((v) => <button key={v} aria-pressed={view === v} onClick={() => setView(v)} className={cn('rounded-md px-2 py-1 text-[12px] font-semibold cursor-pointer', view === v ? 'bg-navy-900 text-white dark:bg-white dark:text-navy-900' : 'text-ink-2 hover:bg-sunken')}>{v === 'daily' ? 'Daily' : 'Monthly'}</button>)}
          {view === 'daily' && <select aria-label="Days" value={days} onChange={(ev) => setDays(Number(ev.target.value))} className="h-7 rounded-md border border-line bg-surface px-1.5 text-[12px]">{[14, 30, 45, 90, 120].map((n) => <option key={n} value={n}>{n} days</option>)}</select>}
          <Link to={`/dq/load`} className="link ml-2 text-[12px]">Hourly and per-column trending</Link></div>}>
          {p.kind === 'export' ? <p className="text-[13px] text-ink-3">Deliveries are tracked by parts, done file and header-excluded rows below.</p>
            : view === 'daily' ? <><EvidenceChart spec={chart} height={240} /><p className="mt-2 text-[11.5px] text-ink-3">{e.baseline.method}{p.expect_zero_on?.length ? ` · zero rows are normal on ${p.expect_zero_on.join(', ')} and excluded from the band` : ''}.</p></>
            : <div className="h-[260px]">{monthly.data && <ChartFrame fill title="Rows loaded by month" spec={specFromRows('Rows loaded by month', monthly.data.items, 'month', [{ key: 'rows', name: 'Rows loaded' }], 'bar')}><ResponsiveContainer><BarChart data={monthly.data.items}><CartesianGrid vertical={false} stroke="rgb(var(--line))" /><XAxis dataKey="month" tick={{ fontSize: 11 }} /><YAxis tick={{ fontSize: 11 }} tickFormatter={(v: number) => `${(v / 1e6).toFixed(1)}M`} width={48} /><Tooltip formatter={(v: number) => fmtN(v)} />
              <Bar dataKey="rows" name="Rows loaded" fill="#0B66C3" isAnimationActive={false} /></BarChart></ResponsiveContainer></ChartFrame>}<p className="text-[11.5px] text-ink-3">{monthly.data?.note}</p></div>}
        </Section>
        <Section id="today" title={`Business date ${e.business_dt}`}>
          <dl className="grid grid-cols-2 gap-3 text-[12.5px]">
            {[['Rows', fmtN(e.rows)], ['Expected', `${fmtN(e.baseline.expected)}`], ['Window', `${p.schedule.window_open}–${p.schedule.deadline} ${p.schedule.tz.split('/')[1]?.replace('_', ' ')}`], ['Grace', `${p.schedule.grace_min} min`],
              ['Calendar', p.schedule.calendar.replace('_', ' ')], ['Load type', p.load_type || (p.export?.type ?? '–')], ['Completed', e.completed_at ? new Date(e.completed_at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', timeZone: p.schedule.tz, timeZoneName: 'short' }) : '–'], ['SLO met', e.slo_met == null ? '–' : e.slo_met ? 'yes' : 'no']].map(([k, v]) => <div key={k}><dt className="text-ink-3">{k}</dt><dd className="font-semibold tabular text-ink">{v}</dd></div>)}
          </dl>
          {e.reasons.length > 0 && <ul className="mt-3 space-y-1 border-t border-line pt-3 text-[12.5px] text-ink-2">{e.reasons.map((r, k) => <li key={k}>{r}</li>)}</ul>}
          <div className="mt-3 border-t border-line pt-3 text-[12.5px]"><div className="mb-1 text-ink-3">Depends on</div>{d.upstream.map((u) => <div key={u.id}>{u.id.startsWith('feed-') ? u.name : <Link to={`/products/${u.id}`} className="link inline-block py-1">{u.name}</Link>}</div>)}{!d.upstream.length && '–'}
            <div className="mb-1 mt-2 text-ink-3">Feeds</div>{d.impact.downstream_products.map((x) => <div key={x.product_id}><Link to={`/products/${x.product_id}`} className="link inline-block py-1">{x.name}</Link></div>)}<div className="text-ink-2">{d.impact.consumers.join(', ')}</div></div>
        </Section>
      </div>
      {dqByCode.codes.length > 0 && <Section id="dqc" title="DQ rejections by error code" aside={<Link to="/dq/trending" className="link text-[12px]">Full DQ trending</Link>}>
        <ChartFrame title="DQ rejections by error code" paletteAware spec={specFromRows('DQ rejections by error code', dqByCode.rows, 'date', dqByCode.codes.map((c) => ({ key: c, name: c })), 'stacked_bar', { stacked: true })}>
        <div className="h-[220px]"><ResponsiveContainer><BarChart data={dqByCode.rows}><CartesianGrid vertical={false} stroke="rgb(var(--line))" /><XAxis dataKey="date" tick={{ fontSize: 10 }} tickFormatter={(v: string) => v.slice(5)} minTickGap={16} /><YAxis tick={{ fontSize: 10 }} width={44} /><Tooltip formatter={(v: number) => fmtN(v)} />
          {dqByCode.codes.map((c, k) => <Bar key={c} dataKey={c} stackId="a" fill={palette[k % palette.length]} isAnimationActive={false} />)}</BarChart></ResponsiveContainer></div>
        </ChartFrame>
        <div className="mt-1 flex flex-wrap gap-3 text-[11.5px]">{dqByCode.codes.map((c, k) => <span key={c} className="flex items-center gap-1"><span className="h-2.5 w-2.5 rounded-sm" style={{ background: palette[k % palette.length] }} />{c}</span>)}</div>
      </Section>}
      {e.delivery && <Section id="del" title="Delivery"><MiniTable title={`s3://${e.delivery.bucket}/${e.delivery.prefix}`} cols={['Object', 'Part', 'Delivered (UTC)', 'Rows (header excluded)', 'Bytes']} rows={e.delivery.files.map((f) => [f.key, f.done ? 'done file' : String(f.part), f.at.slice(11, 16), fmtN(f.rows), fmtN(f.bytes)])} /></Section>}
      {d.feeds.length > 0 && <Section id="feeds" title="Upstream file arrivals"><MiniTable title="Most recent first" cols={['File', 'Business date', 'Arrived (UTC)', 'Bytes', 'Data rows (header excluded)']} rows={d.feeds.map((f) => [f.file, f.date, f.arrived?.slice(11, 16), fmtN(f.bytes), fmtN(f.rows)])} hl={(r) => r[4] === '0'} /></Section>}
      <Section id="pinc" title="Incidents">{d.incidents.length ? <ul className="divide-y divide-line">{d.incidents.map((i) => <li key={i.incident_id} className="flex items-center gap-3 py-2 text-[13px]"><SevChip sev={i.severity} /><Link to={`/incidents/${i.incident_id}`} className="font-semibold hover:underline">{i.title}</Link><span className="ml-auto text-ink-3">{stateLabel(i.state)}</span></li>)}</ul> : <p className="text-[13px] text-ink-3">No incidents for this product.</p>}</Section>
    </div>
  )
}
