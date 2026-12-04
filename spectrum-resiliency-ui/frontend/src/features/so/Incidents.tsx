import { PeriodBar, usePeriod } from './period'
import { useEffect, useMemo, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { ListBar, ListPager, nice, textMatch, useListParams, usePage } from './listing'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { CheckCircle2, CircleAlert, Sparkles, XCircle } from 'lucide-react'
import { toast } from 'sonner'
import { PageHeader } from '@/components/layout/Shell'
import { Button, EmptyState, Skeleton, Textarea } from '@/components/ui/core'
import { RowsSkeleton } from '@/components/ui/extras'
import { api } from '@/lib/api'
import { useEnv } from '@/lib/env'
import { cn } from '@/lib/utils'
import { EvidenceChart } from './Copilot'
import { openCopilot } from './copilotBus'
import { ago, DemoBadge, fmtN, type Incident, Section, SevChip, stateLabel, StatusChip } from './common'
import { rememberRecent, useCan, useSoMeta } from './hooks'

export function IncidentsPage() {
  const { env } = useEnv()
  const lp = useListParams()
  const show = lp.get('show') || 'open', text = lp.get('q'), sev = lp.get('severity'), state = lp.get('state'), prod = lp.get('product')
  const q = useQuery({ queryKey: ['so-incidents', env], queryFn: () => api<{ items: Incident[] }>('/so/incidents') })
  const meta = useSoMeta()
  const { period } = usePeriod()
  const now0 = meta.data ? Date.parse(meta.data.clock) / 1000 : Date.now() / 1000
  const from0 = period.key === 'custom' ? Date.parse(period.from + 'T00:00:00') / 1000 : now0 - period.days * 86400          // 24 hours unless the period is changed
  const to0 = period.key === 'custom' ? Date.parse(period.to + 'T00:00:00') / 1000 + 86400 : now0 + 60
  const every = q.data?.items || []
  const all = every.filter((i) => i.detected_at >= from0 && i.detected_at < to0)
  const olderOpen = every.filter((i) => i.state !== 'CLOSED' && i.detected_at < from0).length
  const items = all.filter((i) => (show === 'open' ? i.state !== 'CLOSED' : show === 'closed' ? i.state === 'CLOSED' : true)
    && textMatch(text, i.title, i.incident_id, i.owner, i.product_name, i.business_dt) && (!sev || i.severity === sev) && (!state || i.state === state) && (!prod || i.product_name === prod))
  const opts = (f: (i: Incident) => string | undefined | null) => [...new Set(all.map(f).filter((v): v is string => !!v))].sort()
  const pg = usePage(items, lp.page, (n) => lp.set('page', String(n)))
  const now = meta.data ? Date.parse(meta.data.clock) / 1000 : Date.now() / 1000
  return (
    <div className="space-y-5">
      <PageHeader title="Incidents" description="Breaches of each product's SLO, with owner and age." />
      <PeriodBar note={`Incidents detected in the ${period.label.toLowerCase()}${olderOpen ? ` · ${olderOpen} older still open` : ''}`} />
      <div className="so-panel">
        <ListBar q={text} onQ={(v) => lp.set('q', v)} placeholder="Search incidents by title, id, owner or product" get={lp.get} set={lp.set} count={items.length} total={all.length}
          filters={[{ key: 'severity', label: 'Severity', all: 'Any severity', options: opts((i) => i.severity) }, { key: 'state', label: 'State', all: 'Any state', options: opts((i) => i.state), format: nice }, { key: 'product', label: 'Product', options: opts((i) => i.product_name) }]}
          right={<div role="group" aria-label="Open or closed" className="flex gap-1">{['open', 'closed', 'all'].map((s) => <button key={s} aria-pressed={show === s} onClick={() => lp.set('show', s === 'open' ? '' : s)} className={cn('rounded-md px-2.5 py-1 text-[12.5px] font-semibold cursor-pointer', show === s ? 'bg-navy-900 text-white dark:bg-white dark:text-navy-900' : 'text-ink-2 hover:bg-sunken')}>{s[0].toUpperCase() + s.slice(1)}</button>)}</div>} />
        {q.isLoading ? <RowsSkeleton rows={6} cols={5} /> : items.length === 0 ? <EmptyState icon={<CheckCircle2 />} title="No incidents here" body="When a product breaks its contract, it appears in this list." /> : (
          <div className="overflow-x-auto"><table className="w-full text-[13px]">
            <thead><tr className="text-left text-[12px]">{['Severity', 'Incident', 'State', 'Owner', 'Acknowledged', 'Age', 'Impact'].map((h) => <th key={h} scope="col" className="px-4 py-2 font-semibold">{h}</th>)}</tr></thead>
            <tbody>{pg.slice.map((i) => (
              <tr key={i.incident_id} className="border-t border-line">
                <td className="px-4 py-2.5"><SevChip sev={i.severity} /></td>
                <td className="px-4 py-2.5"><Link to={`/incidents/${i.incident_id}`} className="font-semibold text-ink hover:text-brand-600 hover:underline">{i.title}</Link><div className="font-mono text-[11px] text-ink-3">{i.incident_id} · business date {i.business_dt}</div></td>
                <td className="px-4 py-2.5">{stateLabel(i.state)}</td>
                <td className="px-4 py-2.5">{i.owner || <span className="text-ink-3">unassigned</span>}</td>
                <td className="px-4 py-2.5">{i.acknowledged_at ? `after ${i.ack_min} min` : <span className="font-semibold st-crit">not yet</span>}</td>
                <td className="px-4 py-2.5 tabular">{ago(i.detected_at, now)}</td>
                <td className="px-4 py-2.5 text-[12px] text-ink-2">{i.impact.downstream_products.map((d) => d.name).join(', ') || '–'}{i.impact.external.length ? <div className="st-warn">external: {i.impact.external.join(', ')}</div> : null}</td>
              </tr>))}</tbody></table></div>)}
        <ListPager page={pg.page} pages={pg.pages} total={pg.total} onPage={(n) => lp.set('page', String(n))} label="incidents" />
      </div>
    </div>
  )
}

// the app tracks incidents but does not remediate them, so the stepper shows detection and triage only
const INFO_STEPS = ['DETECTED', 'ACKNOWLEDGED', 'INVESTIGATING', 'CLOSED']
function Stepper({ state }: { state: string }) {
  const steps = INFO_STEPS
  const idx = steps.indexOf(state) >= 0 ? steps.indexOf(state) : state === 'TRIAGED' ? 0 : 2
  return (
    <ol className="flex flex-wrap items-center gap-y-2" aria-label="Incident lifecycle">
      {steps.map((s, i) => (
        <li key={s} className="flex items-center" aria-current={i === idx ? 'step' : undefined}>
          <span className={cn('flex items-center gap-1.5 rounded-full px-2 py-1 text-[11.5px] font-semibold',
            i < idx ? 'text-ok' : i === idx ? 'bg-navy-900 text-white dark:bg-white dark:text-navy-900' : 'text-ink-3')}>
            {i < idx ? <CheckCircle2 className="h-3.5 w-3.5" /> : <span className="grid h-4 w-4 place-items-center rounded-full border border-current text-[9.5px]">{i + 1}</span>}{stateLabel(s)}
          </span>
          {i < steps.length - 1 && <span className={cn('mx-0.5 h-px w-3', i < idx ? 'bg-ok' : 'bg-line-strong')} />}
        </li>))}
    </ol>
  )
}

type Detail = { series: { date: string; rows: number | null; expected_zero?: boolean }[]; feeds: { feed: string; file: string; date: string; arrived: string; bytes: number; rows: number; header_rows: number }[]; reject_samples: Record<string, unknown>[]; upstream: { id: string; name: string }[] }

export function IncidentWorkspace() {
  const { id = '' } = useParams()
  const { env } = useEnv()
  const qc = useQueryClient()
  const canTriage = useCan('incident.triage')
  const inc = useQuery({ queryKey: ['so-incident', env, id], queryFn: () => api<Incident>(`/so/incidents/${id}`),
    refetchInterval: (q) => (q.state.data?.state === 'RECOVERING' ? 1500 : false) })
  const i = inc.data
  const prod = useQuery({ queryKey: ['so-product', env, i?.product_id], queryFn: () => api<Detail & { evaluation: Incident['product_evaluation'] }>(`/so/products/${i!.product_id}`, { query: { days: 35 } }), enabled: !!i, refetchInterval: i?.state === 'RECOVERING' ? 3000 : false })
  const [note, setNote] = useState('')
  useEffect(() => { if (i) rememberRecent({ label: `${i.incident_id} ${i.title}`, to: `/incidents/${i.incident_id}`, kind: 'incident' }) }, [i?.incident_id]) // eslint-disable-line react-hooks/exhaustive-deps
  const refresh = () => { qc.invalidateQueries({ queryKey: ['so-incident', env, id] }); qc.invalidateQueries({ queryKey: ['so-cc', env] }); qc.invalidateQueries({ queryKey: ['so-incidents', env] }) }
  const call = useMutation({
    mutationFn: ({ path, body }: { path: string; body?: unknown }) => api<Incident & { verification?: { check: string; value: unknown; ok: boolean; detail?: string }[] }>(path, { method: 'POST', body: body ?? {} }),
    onSuccess: (r, v) => {
      refresh()
      if (v.path.endsWith('/verify')) { (r.verification || []).every((c) => c.ok) ? toast.success('Verification passed. Incident verified') : toast.error('Verification found problems. See the timeline') }
    },
    onError: (e: Error) => toast.error(e.message),
  })
  const chart = useMemo(() => {
    const s = prod.data?.series || []
    const b = i?.product_evaluation?.baseline
    return { kind: 'line', title: 'Rows loaded per business date, with the same-weekday expected band', x: s.map((p) => p.date), series: [{ name: 'Rows loaded', data: s.map((p) => (p.expected_zero ? null : p.rows ?? 0)) as number[] }],
      band: b ? { lower: b.lower, upper: b.upper, expected: b.expected } : null, annotations: [{ x: i?.business_dt || '', label: 'incident' }] }
  }, [prod.data, i])
  if (inc.isError) return <EmptyState icon={<CircleAlert />} title="Incident not found" body="It may belong to another environment, or the link is wrong." action={<Link to="/incidents" className="link">All incidents</Link>} />
  if (!i) return <div className="space-y-4"><Skeleton className="h-16" /><Skeleton className="h-64" /></div>
  const ev = i.product_evaluation
  const askCopilot = (q: string) => openCopilot({ question: q, context: { page: 'incident', incident_id: i.incident_id, product_id: i.product_id, business_dt: i.business_dt } })
  const go = (to: string, n = '') => call.mutate({ path: `/so/incidents/${i.incident_id}/transition`, body: { to, note: n } })
  return (
    <div className="space-y-5">
      <PageHeader crumbs={<><Link to="/incidents" className="hover:underline">Incidents</Link> / {i.incident_id}</>}
        title={i.title}
        description={<span className="flex flex-wrap items-center gap-2"><SevChip sev={i.severity} />{ev && <StatusChip status={ev.status} size="sm" />}<span>Business date {i.business_dt} · owner {i.owner || 'unassigned'} · detected {new Date(i.detected_at * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', timeZone: 'America/New_York', timeZoneName: 'short' })}</span>{prod.data && (prod.data as unknown as { source: string }).source?.startsWith('DEMO') && <DemoBadge />}</span>}
        actions={<>
          <Button variant="primary" icon={<Sparkles className="h-4 w-4" />} onClick={() => askCopilot('Why did this happen?')} data-testid="ask-why">Ask why</Button>
          {canTriage && i.state === 'DETECTED' && <Button variant="secondary" onClick={() => go('ACKNOWLEDGED', 'Acknowledged')} data-testid="ack">Acknowledge</Button>}
          {canTriage && i.state === 'ACKNOWLEDGED' && <Button variant="secondary" onClick={() => go('INVESTIGATING', 'Investigation started')} data-testid="investigate">Start investigating</Button>}
        </>} />

      <div className="so-panel overflow-x-auto px-4 py-3"><Stepper state={i.state} /></div>

      <div className="grid gap-5 xl:grid-cols-[1.45fr_1fr]">
        <div className="space-y-5">
          <Section id="ev" title="Evidence" aside={<Link to={`/products/${i.product_id}`} className="link text-[12.5px]">Open {i.product_name}</Link>}>
            <ul className="mb-3 space-y-1 text-[13px]">{(ev?.reasons?.length ? ev.reasons : i.evidence.reasons || []).map((r, k) => <li key={k} className="flex gap-2"><CircleAlert className="mt-0.5 h-4 w-4 shrink-0 st-crit" />{r}</li>)}</ul>
            {ev && <div className="mb-3 grid grid-cols-2 gap-3 text-[12.5px] sm:grid-cols-4">
              <Kv k="Rows today" v={fmtN(ev.rows)} /><Kv k="Expected" v={`${fmtN(ev.baseline?.expected)}`} sub={`band ${fmtN(ev.baseline?.lower)}–${fmtN(ev.baseline?.upper)}`} />
              <Kv k="Window" v={`${new Date(ev.window_open).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', hourCycle: 'h23', timeZone: ev.tz })}–${new Date(ev.deadline).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', hourCycle: 'h23', timeZone: ev.tz, timeZoneName: 'short' })}`} />
              <Kv k="SLO met" v={ev.slo_met == null ? '–' : ev.slo_met ? 'Yes' : 'No'} />
            </div>}
            {prod.data && chart.x.length > 0 && <EvidenceChart spec={chart} height={210} />}
            {ev?.runs_today && ev.runs_today.length > 0 && <MiniTable title="Today's runs" cols={['Run', 'Status', 'Start (UTC)', 'End (UTC)', 'Source rows', 'Loaded', 'Rejected', 'Error']}
              rows={ev.runs_today.map((r) => [r.run_id + (r.rerun ? ' (re-run)' : ''), r.status, r.start?.slice(11, 16), r.end?.slice(11, 16) || 'running', fmtN(r.src_rows), fmtN(r.rows), fmtN(r.rejects), r.error || ''])} />}
            {prod.data && prod.data.feeds.length > 0 && <MiniTable title="Upstream file arrivals" cols={['File', 'Business date', 'Arrived (UTC)', 'Bytes', 'Data rows (header excluded)']}
              rows={prod.data.feeds.map((f) => [f.file, f.date, f.arrived?.slice(11, 16), fmtN(f.bytes), fmtN(f.rows)])} hl={(r) => r[4] === '0'} />}
            {ev?.delivery && <MiniTable title={`S3 delivery · s3://${ev.delivery.bucket}/${ev.delivery.prefix}`} cols={['Object', 'Part', 'Delivered (UTC)', 'Rows (header excluded)']}
              rows={ev.delivery.files.map((f) => [f.key.split('/').slice(-1)[0], f.done ? 'done file' : String(f.part), f.at.slice(11, 16), fmtN(f.rows)])} />}
            {prod.data && prod.data.reject_samples.length > 0 && <MiniTable title="Rejected-row samples" cols={['Error code', 'Row key', 'Column', 'Bad value', 'Source system']}
              rows={prod.data.reject_samples.slice(0, 10).map((r) => [String(r.ERROR_CD), String(r.ROW_KEY), String(r.COLUMN_NM), r.BAD_VALUE == null ? 'null' : String(r.BAD_VALUE), String(r.SOURCE_SYSTEM)])} />}
          </Section>
          <Section id="imp" title="Downstream impact">
            {i.impact.downstream_products.length || i.impact.consumers.length ? <div className="space-y-2 text-[13px]">
              {i.impact.downstream_products.map((d) => <div key={d.product_id} className="flex items-center gap-2"><span className="rounded bg-sunken px-1.5 text-[11px] text-ink-3">{d.hops} hop</span><Link to={`/products/${d.product_id}`} className="font-semibold hover:underline">{d.name}</Link></div>)}
              <div className="flex flex-wrap gap-1.5">{i.impact.consumers.map((c) => <span key={c} className={cn('rounded-full px-2 py-0.5 text-[12px]', c.toLowerCase().includes('external') ? 'font-semibold st-warn ring-1 ring-current' : 'bg-sunken text-ink-2')}>{c}</span>)}</div>
            </div> : <p className="text-[13px] text-ink-3">Nothing downstream depends on this product.</p>}
          </Section>
          {i.runbook && <Section id="rb" title="Runbook"><ol className="list-decimal space-y-1 pl-5 text-[13px] text-ink-2">{i.runbook.split(/\s(?=\d\))/).map((s, k) => <li key={k}>{s.replace(/^\d\)\s*/, '')}</li>)}</ol></Section>}
        </div>

        <div className="space-y-5">
          <Section id="tl" title="Timeline">
            <ol className="relative space-y-3 border-l border-line pl-4" data-testid="timeline">{(i.events || []).slice().reverse().map((e) => (
              <li key={e.event_id} className="text-[12.5px]">
                <span className={cn('absolute -left-[5px] mt-1 h-2.5 w-2.5 rounded-full', e.kind.startsWith('RECOVERY') ? 'bg-st-info' : e.kind === 'VERIFICATION' ? 'bg-st-ok' : e.kind.includes('REJECT') ? 'bg-st-crit' : 'bg-line-strong')} />
                <div className="font-semibold text-ink">{e.to_state ? `${stateLabel(e.from_state || '')} → ${stateLabel(e.to_state)}` : e.kind.replace(/_/g, ' ').toLowerCase().replace(/^\w/, (c) => c.toUpperCase())}</div>
                {e.note && <div className="text-ink-2">{e.note}</div>}
                {e.kind === 'VERIFICATION' && Array.isArray((e.data as { checks?: unknown[] })?.checks) && <ul className="mt-1 space-y-0.5">{((e.data as { checks: { check: string; value: unknown; ok: boolean }[] }).checks).map((c, k) => <li key={k} className="flex items-center gap-1.5">{c.ok ? <CheckCircle2 className="h-3.5 w-3.5 st-ok" /> : <XCircle className="h-3.5 w-3.5 st-crit" />}{c.check}: <b className="tabular">{String(c.value)}</b></li>)}</ul>}
                <div className="text-[11.5px] text-ink-3">{e.actor} · {new Date(e.at * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit', timeZone: 'America/New_York', timeZoneName: 'short' })}</div>
              </li>))}</ol>
            {canTriage && <form className="mt-4 flex gap-2" onSubmit={(e) => { e.preventDefault(); if (note.trim()) call.mutate({ path: `/so/incidents/${i.incident_id}/notes`, body: { text: note } }, { onSuccess: () => setNote('') }) }}>
              <Textarea value={note} onChange={(e) => setNote(e.target.value)} rows={1} placeholder="Add a note to the timeline" aria-label="Note" className="min-h-[38px]" /><Button type="submit" size="sm" variant="secondary">Add</Button></form>}
          </Section>
        </div>
      </div>
    </div>
  )
}

function Kv({ k, v, sub }: { k: string; v: string; sub?: string }) {
  return <div className="rounded-lg bg-sunken/70 px-3 py-2"><div className="text-[11.5px] text-ink-3">{k}</div><div className="text-[15px] font-bold tabular text-ink">{v}</div>{sub && <div className="text-[11px] text-ink-3">{sub}</div>}</div>
}

export function MiniTable({ title, cols, rows, hl }: { title: string; cols: string[]; rows: (string | undefined)[][]; hl?: (r: (string | undefined)[]) => boolean }) {
  return (
    <div className="mt-3 overflow-hidden rounded-lg border border-line">
      <div className="bg-sunken/60 px-3 py-1.5 text-[12px] font-semibold text-ink-2">{title}</div>
      <div className="overflow-x-auto"><table data-plain className="w-full text-[12px]"><thead><tr>{cols.map((c) => <th key={c} scope="col" className="whitespace-nowrap px-3 py-1.5 text-left font-semibold text-ink-3">{c}</th>)}</tr></thead>
        <tbody>{rows.map((r, k) => <tr key={k} className={cn('border-t border-line/70', hl?.(r) && 'bg-[rgb(var(--st-crit)/.07)] font-semibold')}>{r.map((v, j) => <td key={j} className="whitespace-nowrap px-3 py-1.5 tabular">{v}</td>)}</tr>)}</tbody></table></div>
    </div>
  )
}
