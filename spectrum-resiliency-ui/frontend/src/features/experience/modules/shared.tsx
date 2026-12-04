// Shared pieces for the module experiences: product types, the investigation panel, flow-edge CSS.
import { Link } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { BarChart3, CloudUpload, ExternalLink, Network, Settings2, Sparkles, Workflow, X } from 'lucide-react'
import { useEffect, useRef } from 'react'
import gsap from 'gsap'
import { takeFresh } from '@/features/so/fresh'
import { Button, EmptyState, Skeleton } from '@/components/ui/core'
import { api } from '@/lib/api'
import { useEnv } from '@/lib/env'
import { openCopilot } from '@/features/so/copilotBus'
import { whyAsk } from '@/features/so/common'
import { type Evaluation, fmtN, type Incident, SevChip, stateLabel, StatusChip } from '@/features/so/common'
import { MiniTable } from '@/features/so/Incidents'
import { motionOff } from '@/lib/motionPref'

export type ProductRow = {
  id: string; name: string; domain: string; tier: number; owner: string; kind: string; framework?: 'EH' | 'Ora2S3' | 'EH + Ora2S3'; framework_partner?: string | null; target: string; status: string; severity: string
  rows: number | null; expected: number | null; reasons: string[]; upstream: string[]; consumers: string[]
  rejects?: number | null; dq_errors?: number | null; dq_median?: number | null; dq_spike?: boolean; delivery?: Evaluation['delivery']; business_dt: string; deadline: string; tz: string
  schedule: { calendar: string; tz: string; window_open: string; deadline: string; grace_min: number }; eh?: unknown
}
export type Lineage = { nodes: { id: string; label: string; kind: string; status: string | null; severity: string | null; tier?: number; target?: string }[]; edges: { source: string; target: string }[] }

export function useProducts() {
  const { env } = useEnv()
  return useQuery({ queryKey: ['so-products', env], queryFn: () => api<{ items: ProductRow[]; source: string; evidence_unavailable?: string | null; catalog_is_demo?: boolean }>('/so/products', { query: takeFresh('products') }) })
}
export function useLineage() {
  const { env } = useEnv()
  return useQuery({ queryKey: ['so-lineage', env], queryFn: () => api<Lineage>('/so/lineage') })
}
export function useIncidents() {
  const { env } = useEnv()
  return useQuery({ queryKey: ['so-incidents', env], queryFn: () => api<{ items: Incident[] }>('/so/incidents') })
}

/** Exception kinds a product can carry today, from the status engine and DQ evidence (never invented). */
export function exceptionsOf(p: ProductRow): { kind: string; detail: string; count?: number | null }[] {
  const out: { kind: string; detail: string; count?: number | null }[] = []
  if (p.status === 'FAILED') out.push({ kind: 'Failed run', detail: p.reasons[0] || '' })
  if (p.status === 'ZERO VOLUME') out.push({ kind: 'Zero volume', detail: p.reasons[0] || '', count: 0 })
  if (p.status === 'LATE') out.push({ kind: p.kind === 'export' ? 'Delivery incomplete' : 'Missing / late load', detail: p.reasons.join('; ') })
  if (p.dq_spike) out.push({ kind: 'DQ rejection spike', detail: `${fmtN(p.dq_errors)} rejected vs median ${fmtN(p.dq_median)}`, count: p.dq_errors })
  else if (p.rejects) out.push({ kind: 'Rejected rows', detail: `${fmtN(p.rejects)} rows rejected by EH rules`, count: p.rejects })
  return out
}

type Detail = { product: { id: string; name: string; target: string; tier: number; owner: string; kind?: string; eh_config?: { workflow: string; mapping: string; job: string }; export?: unknown }
  evaluation: Evaluation; dq: { date: string; code: string; n: number }[]; reject_samples: Record<string, unknown>[]; incidents: Incident[]
  feeds: { file: string; date: string; arrived: string; bytes: number; rows: number }[]; source: string }

/** Investigation panel: slides in over the experience; Escape closes; focus moves into it. */
export function InvestigationPanel({ id, onClose }: { id: string | null; onClose: () => void }) {
  const { env } = useEnv()
  const ref = useRef<HTMLElement>(null)
  const q = useQuery({ queryKey: ['so-product', env, id, 30], queryFn: () => api<Detail>(`/so/products/${id}`, { query: { days: 30 } }), enabled: !!id })
  useEffect(() => {
    if (!id || !ref.current) return
    if (!motionOff()) gsap.fromTo(ref.current, { x: 40, opacity: 0 }, { x: 0, opacity: 1, duration: 0.42, ease: 'power3.out' })
    ref.current.focus()
    const k = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose() }
    window.addEventListener('keydown', k)
    return () => window.removeEventListener('keydown', k)
  }, [id, onClose])
  if (!id) return null
  const d = q.data
  const e = d?.evaluation
  const today = (d?.dq || []).filter((x) => x.date === e?.business_dt)
  const eh = d?.product.eh_config
  return (
    <aside ref={ref} tabIndex={-1} role="dialog" aria-modal="false" aria-label={`Investigation: ${d?.product.name || id}`} data-testid="investigation"
      className="glass-card fixed bottom-24 right-4 top-20 z-40 flex w-[min(520px,calc(100vw-2rem))] flex-col overflow-hidden rounded-2xl text-ink outline-none">
      <div className="flex items-start justify-between gap-3 border-b border-white/10 px-5 py-4">
        <div className="min-w-0"><div className="text-[12px] text-ink-3">Investigation</div>
          <h2 className="truncate text-[19px] font-extrabold tracking-[-0.02em]">{d?.product.name || '…'}</h2>
          {d && <div className="mt-1 flex flex-wrap items-center gap-2"><StatusChip status={e!.status} size="sm" /><span className="font-mono text-[11.5px] text-ink-3">{d.product.target}</span></div>}</div>
        <button onClick={onClose} aria-label="Close investigation" className="rounded-md p-1.5 text-ink-3 hover:bg-white/10 cursor-pointer"><X className="h-4 w-4" /></button>
      </div>
      <div className="min-h-0 flex-1 space-y-4 overflow-y-auto px-5 py-4 scroll-thin">
        {!d ? <Skeleton className="h-60" /> : <>
          {e!.reasons.length > 0 && <ul className="space-y-1 text-[13px] text-ink-2">{e!.reasons.map((r, i) => <li key={i}>• {r}</li>)}</ul>}
          <dl className="grid grid-cols-3 gap-2 text-[12px]">
            <div className="rounded-lg bg-white/5 p-2.5"><dt className="text-ink-3">Rows today</dt><dd className="text-[16px] font-bold tabular">{fmtN(e!.rows)}</dd></div>
            <div className="rounded-lg bg-white/5 p-2.5"><dt className="text-ink-3">Expected</dt><dd className="text-[16px] font-bold tabular">{fmtN(e!.baseline?.expected)}</dd></div>
            <div className="rounded-lg bg-white/5 p-2.5"><dt className="text-ink-3">Rejected</dt><dd className="text-[16px] font-bold tabular">{fmtN(e!.rejects)}</dd></div>
          </dl>
          {e!.runs_today && e!.runs_today.length > 0 && <MiniTable title="Runs today (UTC)" cols={['Run', 'Status', 'Start', 'End', 'Loaded', 'Error']}
            rows={e!.runs_today.map((r) => [r.run_id + (r.rerun ? ' (re-run)' : ''), r.status, r.start?.slice(11, 16), r.end?.slice(11, 16) || 'running', fmtN(r.rows), r.error || ''])} />}
          {today.length > 0 && <MiniTable title="Rejected rows by error code today" cols={['Error code', 'Rows']} rows={today.sort((a, b) => b.n - a.n).map((x) => [x.code, fmtN(x.n)])} />}
          {d.reject_samples.length > 0 && <MiniTable title="Sample rejected rows" cols={['Code', 'Row key', 'Column', 'Bad value', 'Source']}
            rows={d.reject_samples.slice(0, 8).map((r) => [String(r.ERROR_CD), String(r.ROW_KEY), String(r.COLUMN_NM), r.BAD_VALUE == null ? 'null' : String(r.BAD_VALUE), String(r.SOURCE_SYSTEM)])} />}
          {d.feeds.length > 0 && <MiniTable title="Upstream files" cols={['File', 'Date', 'Rows (no header)']} rows={d.feeds.slice(0, 4).map((f) => [f.file, f.date, fmtN(f.rows)])} hl={(r) => r[2] === '0'} />}
          {d.incidents.length > 0 && <div><div className="mb-1 text-[12px] font-semibold text-ink-2">Incidents</div>
            <ul className="space-y-1">{d.incidents.map((i) => <li key={i.incident_id}><Link to={`/incidents/${i.incident_id}`} className="flex items-center gap-2 text-[13px] hover:underline"><SevChip sev={i.severity} />{i.title}<span className="ml-auto text-ink-3">{stateLabel(i.state)}</span></Link></li>)}</ul></div>}
        </>}
      </div>
      <div className="flex flex-wrap gap-2 border-t border-white/10 px-5 py-3">
        <Button size="sm" variant="primary" icon={<Sparkles className="h-4 w-4" />} onClick={() => openCopilot(e && d ? whyAsk({ id, name: d.product.name, target: d.product.target }, e) : { question: `Review ${d?.product.name}`, context: { page: 'experience', product_id: id } })}>Ask why</Button>
        <Link to={`/products/${id}`}><Button size="sm" variant="secondary" icon={<ExternalLink className="h-4 w-4" />}>Open product</Button></Link>
        {eh && <Link to={`/configs/${d?.product.export ? 's3' : 'eh'}/edit?w=${encodeURIComponent(eh.workflow)}&m=${encodeURIComponent(eh.mapping)}&j=${encodeURIComponent(eh.job)}`}><Button size="sm" variant="ghost" icon={<Settings2 className="h-4 w-4" />}>EH configuration</Button></Link>}
      </div>
    </aside>
  )
}

export const SEV_STROKE: Record<string, string> = { critical: '#ff6374', warning: '#ffb547', healthy: '#35d6ff', info: '#7aa9ff' }

const MODULE_ICON: Record<string, React.ReactNode> = { M1: <Workflow />, M2: <CloudUpload />, M3: <BarChart3 />, M4: <Network /> }

export function ModuleHeader({ n, title, line, aside }: { n: string; title: string; line: string; aside?: React.ReactNode }) {
  return (
    <header className="mb-5 flex flex-wrap items-center justify-between gap-3" data-testid="page-header" data-module={n}>
      <div className="flex min-w-0 items-center gap-4">
        <span className="grid h-12 w-12 shrink-0 place-items-center rounded-2xl bg-brand-50 text-brand-600 ring-1 ring-brand-500/25 [&>svg]:h-6 [&>svg]:w-6" aria-hidden>{MODULE_ICON[n] ?? <Sparkles />}</span>
        <div className="min-w-0"><h1 className="text-[26px] font-extrabold leading-tight tracking-[-0.025em] text-ink">{title}</h1>
          <p className="mt-1 max-w-2xl text-[13.5px] text-ink-2">{line}</p></div></div>
      {aside}
    </header>
  )
}


/** What a module page shows when the products or evidence cannot be read: the reason, not a blank panel. */
export function EvidenceNotice({ q }: { q: { isError: boolean; error: unknown; refetch: () => unknown; data?: { evidence_unavailable?: string | null; catalog_is_demo?: boolean } } }) {
  if (q.isError) return <EmptyState title="This page could not load" body={(q.error as Error).message} action={<Button onClick={() => q.refetch()}>Try again</Button>} />
  const d = q.data
  if (!d?.evidence_unavailable && !d?.catalog_is_demo) return null
  return (
    <div className="space-y-2" data-testid="evidence-notice">
      {d.evidence_unavailable && <div className="rounded-xl bg-warn/10 px-4 py-2.5 text-[12.5px] text-ink"><b>No evidence yet.</b> {d.evidence_unavailable}</div>}
      {d.catalog_is_demo && <div className="rounded-xl bg-sunken px-4 py-2.5 text-[12.5px] text-ink-2">This is the sample catalog shipped with the app. Describe your own data products in <code className="font-mono text-[11.5px]">config/data_products.yaml</code>.</div>}
    </div>
  )
}
