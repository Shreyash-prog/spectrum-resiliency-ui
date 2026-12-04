// Shared Spectrum One pieces: types, status vocabulary, small display components.
import { type ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { AlertOctagon, AlertTriangle, CheckCircle2, CircleDashed, Clock, Loader2, MinusCircle, PauseCircle, RotateCcw, ShieldCheck, Sparkles, XCircle } from 'lucide-react'
import { cn } from '@/lib/utils'

export type Status = 'NOT STARTED' | 'IN PROGRESS' | 'COMPLETED' | 'LATE' | 'ZERO VOLUME' | 'NO DATA' | 'NO EVIDENCE' | 'FAILED' | 'SUPPRESSED' | 'RECOVERING' | 'RECOVERED'
export type Severity = 'critical' | 'warning' | 'healthy' | 'info'

export type Evaluation = {
  product_id: string; name: string; domain: string; tier: number; owner: string; kind: string; target: string
  status: Status; severity: Severity; business_dt: string; tz: string; window_open: string; deadline: string; late_after: string
  rows: number | null; rejects?: number | null; completed_at?: string; slo_met: boolean | null; reasons: string[]
  baseline: { expected: number; lower: number; upper: number; points?: { date: string; value: number }[]; method?: string }
  dq_errors?: number; dq_median?: number; dq_robust_z?: number; dq_spike?: boolean
  delivery?: { bucket: string; prefix: string; expected_parts: number; parts_arrived: number; done_file: boolean; done_file_expected: boolean; rows_excl_header: number; source_rows: number | null
    destinations?: { name: string; parts: number; expected_parts: number; done_file: boolean; rows: number; done_rows: number | null; failed: number; complete: boolean; missing_parts: number[] }[]
    files: { key: string; destination?: string; part: number; done: boolean; failed?: boolean; rows: number; bytes: number; at: string }[] }
  runs_today?: { run_id: string; status: string; start: string; end: string | null; rows: number; src_rows: number; rejects: number; error?: string; rerun: boolean; job: string; workflow: string }[]
}

export type Incident = {
  incident_id: string; product_id: string; product_name: string; env: string; kind: string; severity: 'SEV1' | 'SEV2' | 'SEV3'; title: string; state: string
  owner: string | null; business_dt: string; detected_at: number; acknowledged_at: number | null; resolved_at: number | null; age_min: number; ack_min: number | null
  tier: number; runbook?: string; impact: { downstream_products: { product_id: string; name: string; hops: number }[]; consumers: string[]; external: string[] }
  evidence: { status?: string; reasons?: string[]; rows?: number; baseline?: Evaluation['baseline']; delivery?: Evaluation['delivery'] }
  events?: { event_id: number; at: number; actor: string; kind: string; from_state: string | null; to_state: string | null; note: string; data: unknown; correlation_id?: string }[]
  actions?: Action[]; allowed_next?: string[]; product_evaluation?: Evaluation
}

export type Action = {
  action_id: string; incident_id: string; kind: string; title: string; risk: string; requires_approval: boolean; status: string
  proposed_by: string; proposed_at: number; approved_by?: string; approved_at?: number; env: string
  dry_run?: { steps: string[]; checks: { check: string; value: unknown; ok: boolean; why?: string }[]; writes: string[]; mode: string; generated_at: string }
  incident_title?: string; severity?: string; product_id?: string
}

export const LIFECYCLE = ['DETECTED', 'TRIAGED', 'ACKNOWLEDGED', 'INVESTIGATING', 'REMEDIATION_PROPOSED', 'APPROVAL', 'RECOVERING', 'VERIFIED', 'CLOSED']
export const stateLabel = (s: string) => s.replace('_', ' ').toLowerCase().replace(/^\w/, (c) => c.toUpperCase())

const STATUS_META: Record<Status, { tone: string; icon: ReactNode; hint: string }> = {
  'FAILED': { tone: 'crit', icon: <XCircle />, hint: 'Latest run failed and nothing succeeded after it' },
  'LATE': { tone: 'crit', icon: <Clock />, hint: 'Past deadline + agreed grace and not complete' },
  'ZERO VOLUME': { tone: 'warn', icon: <AlertTriangle />, hint: 'Completed with 0 rows on a day rows are expected' },
  'RECOVERING': { tone: 'warn', icon: <RotateCcw />, hint: 'An approved recovery is running' },
  'IN PROGRESS': { tone: 'info', icon: <Loader2 />, hint: 'Running inside its window' },
  'NOT STARTED': { tone: 'idle', icon: <CircleDashed />, hint: 'Not yet due: the window is not open, or the run is still inside it' },
  'COMPLETED': { tone: 'ok', icon: <CheckCircle2 />, hint: 'Completed with rows' },
  'RECOVERED': { tone: 'ok', icon: <ShieldCheck />, hint: 'Completed after a verified recovery in the last 24h' },
  'NO DATA': { tone: 'idle', icon: <MinusCircle />, hint: 'No load expected today (calendar). Not a failure' },
  'NO EVIDENCE': { tone: 'idle', icon: <MinusCircle />, hint: 'The evidence views are not available on this warehouse yet' },
  'SUPPRESSED': { tone: 'idle', icon: <PauseCircle />, hint: 'Planned maintenance or a known condition. Not paged' },
}

export function statusTone(s: Status | string): string {
  return STATUS_META[s as Status]?.tone || 'idle'
}

export function StatusChip({ status, size = 'md', className }: { status: Status | string; size?: 'sm' | 'md'; className?: string }) {
  const m = STATUS_META[status as Status] || { tone: 'idle', icon: <MinusCircle />, hint: '' }
  return (
    <span title={m.hint} data-status={status} data-glow={m.tone === 'crit' ? 'crit' : m.tone}
      className={cn('inline-flex shrink-0 items-center gap-1 whitespace-nowrap rounded-md font-semibold ring-1 ring-inset',
        size === 'sm' ? 'px-1.5 py-0.5 text-[11px] [&>svg]:h-3 [&>svg]:w-3' : 'px-2 py-1 text-[12px] [&>svg]:h-3.5 [&>svg]:w-3.5',
        `st-${m.tone}`, className)}
      style={{ background: `rgb(var(--st-${m.tone}) / .10)`, ['--tw-ring-color' as string]: `rgb(var(--st-${m.tone}) / .35)` }}>
      <span className={cn(status === 'IN PROGRESS' && '[&>svg]:animate-spin', '[&>svg]:h-full [&>svg]:w-full inline-flex', size === 'sm' ? 'h-3 w-3' : 'h-3.5 w-3.5')}>{m.icon}</span>
      {status.toLowerCase().replace(/^\w/, (c) => c.toUpperCase())}
    </span>
  )
}

export function SevChip({ sev }: { sev: string }) {
  const tone = sev === 'SEV1' ? 'crit' : sev === 'SEV2' ? 'warn' : 'info'
  return <span data-glow={tone} className={cn('inline-flex items-center gap-1 px-2 py-0.5 text-[11px] font-bold tabular', `st-${tone}`)}>
    {sev === 'SEV1' ? <AlertOctagon className="h-3 w-3" /> : <AlertTriangle className="h-3 w-3" />}{sev}</span>
}

export function DemoBadge({ className }: { className?: string }) {
  return <span title="Synthetic demo data. No Oracle system is queried" className={cn('inline-flex items-center gap-1 rounded-md bg-warn/10 px-2.5 py-0.5 text-[11.5px] font-semibold text-warn ring-1 ring-inset ring-warn/30', className)}>DEMO data</span>
}

export function AiMark({ className }: { className?: string }) {
  return <Sparkles className={cn('so-ai-mark h-4 w-4', className)} aria-hidden />
}

export function ProductLink({ id, name }: { id: string; name: string }) {
  return <Link to={`/products/${id}`} className="font-semibold text-ink hover:text-brand-600 hover:underline underline-offset-2">{name}</Link>
}

export const fmtN = (n?: number | null) => (n == null ? '–' : Math.round(n).toLocaleString())
export const pct = (a?: number | null, b?: number | null) => (a == null || !b ? null : (100 * a) / b)

export function fmtTime(iso?: string | null, tz?: string) {
  if (!iso) return '–'
  try {
    return new Date(iso).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', timeZone: tz, timeZoneName: tz ? 'short' : undefined })
  } catch { return iso }
}

export function ago(ts?: number | null, now = Date.now() / 1000) {
  if (!ts) return '–'
  const m = Math.max(0, Math.round((now - ts) / 60))
  if (m < 60) return `${m} min`
  const h = Math.floor(m / 60)
  return h < 48 ? `${h} h ${m % 60} min` : `${Math.floor(h / 24)} days`
}

export function Section({ title, aside, children, className, id }: { title: ReactNode; aside?: ReactNode; children: ReactNode; className?: string; id?: string }) {
  return (
    <section className={cn('so-panel', className)} aria-labelledby={id}>
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line px-4 py-3">
        <h2 id={id} className="text-[14.5px] font-bold text-ink">{title}</h2>
        {aside}
      </div>
      <div className="p-4">{children}</div>
    </section>
  )
}

export function Provenance({ items }: { items: { label: string; value: ReactNode }[] }) {
  return <dl className="flex flex-wrap gap-x-4 gap-y-1 text-[12px] text-ink-3">{items.map((i) => <div key={i.label} className="flex gap-1"><dt>{i.label}:</dt><dd className="font-medium text-ink-2">{i.value}</dd></div>)}</dl>
}


/** What "Ask why" sends for a pipeline: a question that fits its status, with the pipeline's facts as page context, so a short
 *  question is never ambiguous ("Why is Account completed?" was the old behaviour). */
export function whyAsk(p: { id?: string; product_id?: string; name: string; domain?: string; target?: string }, e: { status: string; severity?: string; reasons?: string[]; business_dt?: string | null }) {
  const id = p.id || p.product_id || ''
  const st = e.status
  const bad = ['LATE', 'FAILED', 'ZERO VOLUME', 'RECOVERING'].includes(st)
  const question = bad
    ? `Why is ${p.name} ${st.toLowerCase()}? Find the root cause: its runs, the error message, the upstream, the rejects, and what it affects downstream.`
    : st === 'NOT STARTED' || st === 'IN PROGRESS'
      ? `Is ${p.name} on track for today? Check its window and deadline, the last runs and what normal looks like, and say whether anything needs attention.`
      : st === 'NO DATA' || st === 'SUPPRESSED' || st === 'NO EVIDENCE'
        ? `Why does ${p.name} show ${st.toLowerCase()}? Check whether a run is expected today, its schedule and its audit rows.`
        : `Review ${p.name}: is today's load normal against the last weeks? Compare volumes, rejects and run times, and flag anything unusual with a chart.`
  return { question, context: { page: 'product', product_id: id, product_name: p.name, target: p.target, domain: p.domain, status: st, reasons: (e.reasons || []).slice(0, 3), business_dt: e.business_dt || undefined } }
}
