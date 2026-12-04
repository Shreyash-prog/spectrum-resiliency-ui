// "Profile table" inside the Verity Loop: what the table holds before any test is planned. Reads metadata, null and distinct counts and a sample
// through the same read-only endpoint the loop's Scope step uses, and shows one row per column.
import { useCallback, useEffect, useRef, useState } from 'react'
import { Database, Download, Loader2 } from 'lucide-react'
import { toast } from 'sonner'
import { api } from '@/lib/api'
import { useAuth } from '@/lib/auth'
import { pollOutcome } from '../s2tm/useJob'
import { ProgressPanel } from './ProgressPanel'
import { PROFILE_WEIGHTS, clock, fraction, recall, remember, type Phase } from './progress'
import { downloadText, fmtNum } from '@/lib/utils'
import { Badge, Button, Card, CardHeader } from '@/components/ui/core'
import { DataTable, type Column } from '@/components/ui/table'
import { cn } from '@/lib/utils'

const PROFILE_PHASES = Object.keys(PROFILE_WEIGHTS)
type Meta = { schema: string; table: string; columns: { column_name: string; data_type: string }[]; primary_keys: string[]; row_count_approx: number | null
  column_stats?: Record<string, { null_pct?: number | null; is_numeric?: boolean; negative_count?: number; zero_count?: number }>
  distinct_counts_approx?: Record<string, number | null>; column_comments?: Record<string, string>; date_filter?: { active?: boolean } }

export type ProfileTarget = { schema: string; table: string; connection: string }
type PartialRow = { column: string; null_pct?: number | null; null_count?: number; is_numeric?: boolean; negative_count?: number | null; zero_count?: number | null; distinct?: number | null; total_rows?: number }
type ProfileJob = { id: string; state: 'running' | 'done' | 'failed' | 'cancelled'; elapsed_s: number; idle_s: number; phases: Phase[]; error?: string | null
  expected_s?: number | null; partial_items?: PartialRow[]; result?: Meta | null }

/**
 * The profile of the table chosen in the Verity form, run as a job on the server: start it, follow it once a second, keep the job's id for this person
 * in sessionStorage so that coming back to the page re-attaches to it, and show what has arrived so far. `run` is the button.
 */
export function useTableProfile(p: { env: string; connection: string; schema: string; table: string; dateColumn?: string; from?: string; to?: string }) {
  const { user } = useAuth()
  const email = user?.email || ''
  const [job, setJob] = useState<ProfileJob | null>(null)
  const [target, setTarget] = useState<ProfileTarget | null>(null)
  const [meta, setMeta] = useState<Meta | null>(null)
  const [lost, setLost] = useState(false)
  const [starting, setStarting] = useState(false)
  const [now, setNow] = useState(() => Date.now())
  const seen = useRef(Date.now())            // when the server last said it was alive, on this device's clock
  const timer = useRef<number | null>(null)
  const current = useRef<string | null>(null)
  const misses = useRef(0)
  const inflight = useRef(false)
  const stop = () => { if (timer.current) { window.clearInterval(timer.current); timer.current = null } }
  useEffect(() => stop, [])
  const live = starting || job?.state === 'running'
  useEffect(() => { if (!live) return; const t = window.setInterval(() => setNow(Date.now()), 1000); return () => window.clearInterval(t) }, [live])

  const follow = useCallback((id: string, who: ProfileTarget) => {
    stop(); current.current = id; misses.current = 0; setLost(false)
    const poll = async () => {
      if (inflight.current) return
      inflight.current = true
      try {
        const j = await api<ProfileJob>(`/ai-reliability/profile-job/${id}`)
        if (current.current !== id) return
        misses.current = 0; setLost(false); setJob(j); seen.current = Date.now() - j.idle_s * 1000
        if (j.state !== 'running') {
          stop(); remember(email, null)
          if (j.state === 'done' && j.result) setMeta(j.result)
        } else remember(email, { id, ...who })
      } catch (e) {
        if (current.current !== id) return
        const o = pollOutcome(misses.current, e as { status?: number })
        misses.current = o.misses
        if (o.lost) { setLost(true); stop(); if ((e as { status?: number }).status === 404) remember(email, null) }
      } finally { inflight.current = false }
    }
    void poll(); timer.current = window.setInterval(poll, 1000)
  }, [email])

  // coming back to the page: pick the running profile up again
  useEffect(() => {
    const r = email ? recall(email) : null
    if (!r || timer.current) return   // (React strict mode runs this twice: the first run's timer is cleaned up, so test the timer, not the id)
    const who = { schema: r.schema, table: r.table, connection: r.connection }
    setTarget(who); seen.current = Date.now(); follow(r.id, who)
  }, [email, follow])

  const run = async () => {
    const who = { schema: p.schema, table: p.table, connection: p.connection }
    if (current.current && job?.state === 'running') void api(`/ai-reliability/profile-job/${current.current}/cancel`, { body: {} }).catch(() => undefined)
    setMeta(null); setJob(null); setLost(false); setTarget(who); setStarting(true); seen.current = Date.now(); setNow(Date.now())
    try {
      const j = await api<ProfileJob>('/ai-reliability/profile-job', { body: { env: p.env, connection: p.connection, schema: p.schema, table: p.table, sample_size: 100, include_distinct: false, numeric_cast_columns: [],
        ...(p.dateColumn && p.from && p.to ? { date_filter_column: p.dateColumn, date_filter_start: p.from, date_filter_end: p.to } : {}) } })
      seen.current = Date.now(); setJob(j); remember(email, { id: j.id, ...who }); follow(j.id, who)
    } catch (e) { setTarget(null); toast.error((e as Error).message) } finally { setStarting(false) }
  }
  const cancel = async () => {
    const id = current.current
    if (!id) return
    try { const j = await api<ProfileJob>(`/ai-reliability/profile-job/${id}/cancel`, { body: {} }); setJob(j) } catch { /* it may already be over */ }
    remember(email, null)                                               // the poll shows the final state (cancelled) and stops
  }
  const retry = () => { if (lost && current.current && target) follow(current.current, target); else void run() }
  const clear = () => { stop(); current.current = null; remember(email, null); setJob(null); setMeta(null); setLost(false); setTarget(null) }
  const elapsed = job ? (job.state === 'running' ? job.elapsed_s + Math.max(0, (now - seen.current) / 1000 - job.idle_s) : job.elapsed_s) : starting ? Math.max(0, (now - seen.current) / 1000) : 0
  const idle = live ? Math.max(0, (now - seen.current) / 1000) : 0
  const busy = !!live
  const partial = job?.partial_items ?? []
  return { meta, busy, run, clear, cancel, retry, job, lost, elapsed, idle, partial, target, starting }
}

/** The button: while the profile runs it is disabled and says so, with the clock. */
export function ProfileButton({ busy, disabled, onClick, elapsed }: { busy: boolean; disabled?: boolean; onClick: () => void; elapsed?: number }) {
  return <Button icon={busy ? <Loader2 className="h-4 w-4 animate-spin motion-reduce:animate-none" /> : <Database className="h-4 w-4" />} disabled={disabled || busy} onClick={onClick} data-testid="verity-profile" aria-busy={busy}>
    {busy ? <>Profiling… <span className="tabular">{clock(elapsed ?? 0)}</span></> : 'Profile table'}</Button>
}

/** Shown in place while the profile runs: clock, named steps, honest bar, heartbeat, Cancel / Retry, and the columns that are done so far. */
export function ProfileProgress({ profile }: { profile: ReturnType<typeof useTableProfile> }) {
  const { job, target, lost } = profile
  const phases: Phase[] = job?.phases ?? PROFILE_PHASES.map((name) => ({ name, done: 0, total: 0, state: 'pending' as const }))
  const failed = job?.state === 'failed' ? (job.error || 'The profile failed.') : job?.state === 'cancelled' ? 'Cancelled. The columns below were done before you cancelled.' : null
  return (
    <ProgressPanel testId="verity-profile-progress" verb="Profiling" title={`Profiling ${target ? `${target.schema}.${target.table}` : 'the table'}`} elapsedS={profile.elapsed} idleS={profile.idle}
      phases={phases} frac={job ? (job.state === 'done' ? 1 : fraction(phases)) : 0} expectedS={job?.expected_s} lost={lost} failed={failed}
      onCancel={job?.state === 'running' || profile.starting ? profile.cancel : profile.clear} cancelLabel={job?.state === 'running' || profile.starting ? 'Cancel' : 'Close'}
      onRetry={job?.state === 'running' || profile.starting ? (lost ? profile.retry : undefined) : profile.retry}>
      {profile.partial.length > 0 && (
        <div className="overflow-x-auto scroll-thin" data-testid="profile-partial">
          <table className="w-full text-left text-[12.5px]"><caption className="sr-only">Columns profiled so far</caption>
            <thead><tr className="text-ink-3"><th className="py-1 pr-3 font-semibold">Column</th><th className="pr-3 font-semibold">Null %</th><th className="pr-3 font-semibold">Distinct ~</th><th className="font-semibold">Neg / zero</th></tr></thead>
            <tbody>{profile.partial.slice(-12).map((r) => (
              <tr key={r.column} className="border-t border-line"><td className="mono py-1 pr-3 font-semibold">{r.column}</td>
                <td className="tabular pr-3">{r.null_pct == null ? '-' : `${r.null_pct}%`}</td><td className="tabular pr-3">{r.distinct ?? '-'}</td>
                <td className="tabular">{r.is_numeric ? `${r.negative_count ?? 0} / ${r.zero_count ?? 0}` : '-'}</td></tr>))}</tbody></table>
          {profile.partial.length > 12 && <p className="mt-1 text-[12px] text-ink-3">Showing the latest 12 of {profile.partial.length} columns; all of them appear when it finishes.</p>}
        </div>)}
    </ProgressPanel>
  )
}

export function ProfileCard({ meta, onClose }: { meta: Meta; onClose: () => void }) {
  const st = meta.column_stats || {}
  const cols: Column<{ column_name: string; data_type: string }>[] = [
    { key: 'c', header: 'Column', sort: (r) => r.column_name, cell: (r) => <span className="mono font-semibold">{r.column_name}{meta.primary_keys?.includes(r.column_name) && <Badge tone="navy" className="ml-1.5">pk</Badge>}</span> },
    { key: 't', header: 'Type', cell: (r) => <span className="text-ink-3">{r.data_type}</span> },
    { key: 'n', header: 'Null %', sort: (r) => st[r.column_name]?.null_pct ?? 0, cell: (r) => { const p = st[r.column_name]?.null_pct; return p == null ? '-' : <span className={cn('tabular', p > 50 ? 'font-semibold text-bad' : p > 10 ? 'text-warn' : '')}>{p}%</span> } },
    { key: 'd', header: 'Distinct ~', cell: (r) => <span className="tabular">{meta.distinct_counts_approx?.[r.column_name] ?? '-'}</span> },
    { key: 'z', header: 'Neg / zero', cell: (r) => { const s = st[r.column_name]; return s?.is_numeric ? <span className="tabular">{s.negative_count ?? 0} / {s.zero_count ?? 0}</span> : '-' } },
    { key: 'm', header: 'Comment', cell: (r) => <span className="line-clamp-1 text-[12px] text-ink-3">{meta.column_comments?.[r.column_name]}</span> },
  ]
  return (
    <Card data-testid="verity-profile-card">
      <CardHeader icon={<Database className="h-4 w-4" />} title={`${meta.schema}.${meta.table}`}
        description={`${meta.columns.length} columns · ${fmtNum(meta.row_count_approx)} rows${meta.date_filter?.active ? ' in the window' : ' (approx.)'}${meta.primary_keys?.length ? ` · key ${meta.primary_keys.join(', ')}` : ''}`}
        action={<div className="flex gap-2">
          <Button size="sm" variant="ghost" icon={<Download className="h-3.5 w-3.5" />} onClick={() => downloadText(`${meta.schema}_${meta.table}_column_profile.csv`, ['column,type,null_pct,distinct', ...meta.columns.map((c) => `${c.column_name},${c.data_type},${st[c.column_name]?.null_pct ?? ''},${meta.distinct_counts_approx?.[c.column_name] ?? ''}`)].join('\n'))}>CSV</Button>
          <Button size="sm" variant="ghost" onClick={onClose}>Hide</Button></div>} />
      <DataTable rows={meta.columns} columns={cols} rowKey={(r) => r.column_name} label="Columns" dense />
    </Card>
  )
}
