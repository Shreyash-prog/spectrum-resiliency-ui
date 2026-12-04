// A small "what is running" chip in the header: shows up while anything the person started is still running (or finished while they were
// on another page), with a live clock. It opens a list: Open takes them to the page, Cancel stops the job from anywhere.
import { useEffect, useMemo, useRef, useState } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import { CheckCircle2, Loader2, X } from 'lucide-react'
import { toast } from 'sonner'
import { useAuth } from '@/lib/auth'
import { cancelTask, dismissTask, markTaskSeen, onTaskFinished, useTasks } from '@/lib/backgroundTasks'
import { cancelServerJob, dismissServerJob, finishedAway, markJobSeen, useServerJobs, type ServerJob } from '@/lib/activeJobs'
import { forgetKey } from '@/lib/persistentState'
import { stopVerity, useVerity } from '@/features/ai/verity/verityRun'

const clock = (s: number) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, '0')}`
type Row = { key: string; kind: 'server' | 'task' | 'verity'; id: string; label: string; path: string; running: boolean; failed?: boolean; startedAt: number; elapsed: number }

export function RunningJobMarker() {
  const { user } = useAuth()
  const nav = useNavigate()
  const { pathname } = useLocation()
  const { jobs, at, refresh } = useServerJobs(!!user)
  const tasks = useTasks()
  const v = useVerity()
  const [open, setOpen] = useState(false)
  const [now, setNow] = useState(() => Date.now())
  const box = useRef<HTMLDivElement>(null)
  const told = useRef<Set<string>>(new Set())
  const prev = useRef<Record<string, string>>({})

  const rows: Row[] = useMemo(() => {
    const out: Row[] = []
    for (const j of jobs) {
      const away = finishedAway([j], pathname).length > 0
      if (j.state === 'running' || away) out.push({ key: j.id, kind: 'server', id: j.id, label: j.label, path: j.path, running: j.state === 'running', failed: j.state === 'failed', startedAt: at - j.elapsed_s * 1000, elapsed: j.state === 'running' ? j.elapsed_s + Math.max(0, (now - at) / 1000) : j.elapsed_s })
    }
    for (const t of tasks) {
      const away = t.status !== 'running' && !t.seen && !(t.path && pathname.startsWith(t.path))
      if (t.status === 'running' || away) out.push({ key: t.id, kind: 'task', id: t.id, label: t.label, path: t.path, running: t.status === 'running', failed: t.status === 'error', startedAt: t.startedAt, elapsed: ((t.endedAt || now) - t.startedAt) / 1000 })
    }
    if (v.status === 'running' || v.status === 'waiting') out.push({ key: 'verity-loop', kind: 'verity', id: 'verity-loop', label: `Verity: testing ${v.opts?.table || 'a table'}`, path: '/ai/reliability', running: true, startedAt: v.startedAt, elapsed: Math.max(0, (now - v.startedAt) / 1000) })
    return out
  }, [jobs, at, tasks, v.status, v.opts?.table, v.startedAt, pathname, now])
  const running = rows.filter((r) => r.running)

  useEffect(() => { if (!rows.some((r) => r.running)) return; const t = window.setInterval(() => setNow(Date.now()), 1000); return () => window.clearInterval(t) }, [rows])
  useEffect(() => { if (!open) return; const off = (e: MouseEvent) => { if (!box.current?.contains(e.target as Node)) setOpen(false) }; document.addEventListener('mousedown', off); return () => document.removeEventListener('mousedown', off) }, [open])
  // opening a page marks what it shows as seen
  useEffect(() => { for (const r of rows) if (!r.running && r.path && pathname.startsWith(r.path)) { if (r.kind === 'server') markJobSeen(r.id); else if (r.kind === 'task') markTaskSeen(r.id) } }, [pathname, rows])
  // one toast when something finishes while the person is on another page
  useEffect(() => {
    const seen = prev.current
    for (const j of jobs) {
      if (seen[j.id] === 'running' && j.state !== 'running' && !told.current.has(j.id) && !(j.path && pathname.startsWith(j.path))) {
        told.current.add(j.id)
        toast(j.state === 'done' ? `Finished while you were away: ${j.label}` : `${j.label} ${j.state === 'failed' ? 'did not finish' : 'was cancelled'}`, { action: j.path ? { label: 'Open', onClick: () => nav(j.path) } : undefined, duration: 12000 })
      }
      seen[j.id] = j.state
    }
  }, [jobs, pathname, nav])
  const vPrev = useRef(v.status)
  useEffect(() => {
    if ((vPrev.current === 'running' || vPrev.current === 'waiting') && v.status === 'done' && !pathname.startsWith('/ai/reliability')) toast(`Finished while you were away: Verity on ${v.opts?.table || 'your table'}`, { action: { label: 'Open', onClick: () => nav('/ai/reliability') }, duration: 12000 })
    vPrev.current = v.status
  }, [v.status]) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => onTaskFinished((t) => {
    if (t.status === 'cancelled' || (t.path && window.location.pathname.startsWith(t.path))) return
    toast(t.status === 'done' ? `Finished while you were away: ${t.label}` : `${t.label} did not finish`, { action: t.path ? { label: 'Open', onClick: () => nav(t.path) } : undefined, duration: 12000 })
  }), [nav])

  if (!user || rows.length === 0) return null
  const lead = running[0]
  const shown = [...running, ...rows.filter((r) => !r.running)].slice(0, 8)         // running first; a long list of finished work is trimmed
  const go = (r: Row) => { setOpen(false); if (r.path) nav(r.path) }
  const cancel = async (r: Row) => { try { if (r.kind === 'server') { await cancelServerJob(r.id); refresh() } else if (r.kind === 'verity') stopVerity(); else { cancelTask(r.id); forgetKey(`${r.id}.jobId`) } } catch (e) { toast.error((e as Error).message) } }
  const dismiss = async (r: Row) => { if (r.kind === 'server') { await dismissServerJob(r.id); refresh() } else if (r.kind === 'task') dismissTask(r.id) }
  const dismissAll = async () => { for (const r of rows.filter((x) => !x.running)) await dismiss(r) }
  return (
    <div className="relative" ref={box}>
      <button type="button" onClick={() => setOpen(!open)} aria-expanded={open} aria-haspopup="dialog" data-testid="running-job-marker"
        title={running.length ? 'Work you started is still running' : 'Something finished while you were away'}
        className="inline-flex min-h-[36px] items-center gap-2 rounded-full border border-line bg-surface px-3 text-[12.5px] font-semibold text-ink shadow-card cursor-pointer">
        {running.length ? <Loader2 className="h-4 w-4 animate-spin text-brand-600" aria-hidden /> : <CheckCircle2 className="h-4 w-4 text-ok" aria-hidden />}
        <span>{running.length ? `${running.length} running` : `${rows.length} ready`}</span>
        {lead && <span className="tabular text-ink-2" data-testid="running-job-clock">{clock(lead.elapsed)}</span>}
      </button>
      {open && (
        <div role="dialog" aria-label="Running work" data-testid="running-job-list" className="absolute right-0 z-50 mt-2 max-h-[70vh] w-[22rem] max-w-[92vw] overflow-y-auto rounded-2xl border border-line bg-surface p-2 text-ink shadow-lg">
          <div className="flex items-start justify-between gap-2 px-2 pb-1 pt-1">
            <p className="text-[12px] font-semibold text-ink-2">Your work in progress. It keeps going while you browse, until you cancel it or sign out.</p>
            {rows.some((r) => !r.running) && <button type="button" onClick={() => void dismissAll()} className="min-h-[32px] shrink-0 rounded-full border border-line px-3 text-[12px] font-semibold text-ink-2 hover:text-ink cursor-pointer" data-testid="running-job-dismiss-all">Dismiss finished</button>}
          </div>
          {shown.map((r) => (
            <div key={r.key} className="flex items-center gap-2 rounded-xl px-2 py-2 hover:bg-hover">
              {r.running ? <Loader2 className="h-4 w-4 shrink-0 animate-spin text-brand-600" aria-hidden /> : r.failed ? <X className="h-4 w-4 shrink-0 text-bad" aria-hidden /> : <CheckCircle2 className="h-4 w-4 shrink-0 text-ok" aria-hidden />}
              <button type="button" onClick={() => go(r)} className="min-w-0 flex-1 text-left cursor-pointer">
                <span className="block truncate text-[13px] font-semibold">{r.label}</span>
                <span className="block text-[12px] text-ink-2">{r.running ? `Running · ${clock(r.elapsed)}` : r.failed ? 'Did not finish' : 'Finished while you were away. Open it to see the result.'}</span>
              </button>
              {r.running
                ? <button type="button" onClick={() => void cancel(r)} className="min-h-[32px] rounded-full border border-line px-3 text-[12px] font-semibold text-ink-2 hover:text-ink cursor-pointer" data-testid="running-job-cancel">Cancel</button>
                : <button type="button" onClick={() => void dismiss(r)} aria-label={`Dismiss ${r.label}`} className="grid h-8 w-8 place-items-center rounded-full text-ink-2 hover:text-ink cursor-pointer"><X className="h-4 w-4" aria-hidden /></button>}
            </div>))}
          {rows.length > shown.length && <p className="px-2 pb-1 pt-2 text-[12px] text-ink-2">and {rows.length - shown.length} more finished</p>}
        </div>)}
    </div>
  )
}
export type { ServerJob }
