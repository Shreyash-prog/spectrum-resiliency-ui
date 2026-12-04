// A long action as a job: start it, follow it once a second, show a live clock, flag a stall, cancel it.
import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from '@/lib/api'

export type JobPhase = { name: string; done: number; total: number; state: 'pending' | 'running' | 'done' }
export type JobView = { id: string; state: 'running' | 'done' | 'failed' | 'cancelled'; elapsed_s: number; idle_s: number; stall: 'ok' | 'slow' | 'stalled'; phases: JobPhase[]; error?: string | null; result?: any; partial: number; partial_items?: any[] }

export const AMBER_S = 20
export const stallOf = (idle: number, red = 120): 'ok' | 'slow' | 'stalled' => (idle >= red ? 'stalled' : idle >= AMBER_S ? 'slow' : 'ok')
export const clock = (s: number) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, '0')}`

/** Poll bookkeeping, kept pure so it can be tested: a 404 means the server no longer knows the job; several misses in a row mean we lost contact. */
export const MAX_POLL_MISSES = 5
export function pollOutcome(misses: number, err: { status?: number } | null): { misses: number; lost: boolean } {
  if (!err) return { misses: 0, lost: false }
  if (err.status === 404) return { misses: misses + 1, lost: true }
  const n = misses + 1
  return { misses: n, lost: n >= MAX_POLL_MISSES }
}

export function useJob(redSeconds = 120) {
  const [job, setJob] = useState<JobView | null>(null)
  const [lost, setLost] = useState(false)
  const [now, setNow] = useState(() => Date.now())
  const seen = useRef(0)          // when the server last reported progress, on this device's clock
  const timer = useRef<number | null>(null)
  const current = useRef<string | null>(null)
  const inflight = useRef(false)
  const misses = useRef(0)
  const seq = useRef(0)
  const stop = () => { if (timer.current) { window.clearInterval(timer.current); timer.current = null } }
  useEffect(() => stop, [])
  useEffect(() => { if (job?.state !== 'running') return; const t = window.setInterval(() => setNow(Date.now()), 1000); return () => window.clearInterval(t) }, [job?.state])

  const follow = useCallback((id: string) => {
    stop(); current.current = id; misses.current = 0; setLost(false)
    const poll = async () => {
      if (inflight.current) return                                // a slow answer is never overtaken by a newer request
      inflight.current = true
      const mine = ++seq.current
      try {
        const j = await api<JobView>(`/s2tm/job/${id}`)
        if (current.current !== id || mine !== seq.current) return
        misses.current = 0; setLost(false)
        setJob(j); seen.current = Date.now() - j.idle_s * 1000
        if (j.state !== 'running') stop()
      } catch (e) {
        if (current.current !== id) return
        const o = pollOutcome(misses.current, e as { status?: number })
        misses.current = o.misses
        if (o.lost) { setLost(true); stop() }
      } finally { inflight.current = false }
    }
    void poll(); timer.current = window.setInterval(poll, 1000)
  }, [])
  const cancel = useCallback(async () => { if (job) { await api(`/s2tm/job/${job.id}/cancel`, { body: {} }) } }, [job])
  const start = useCallback(async (path: string, body: unknown) => {
    const prev = current.current
    if (prev && job?.state === 'running') void api(`/s2tm/job/${prev}/cancel`, { body: {} }).catch(() => undefined)   // never leave the old one holding a database connection
    const j = await api<JobView>(path, { body }); seen.current = Date.now(); setJob(j); follow(j.id); return j
  }, [follow, job])
  const retry = useCallback(() => { if (current.current) follow(current.current) }, [follow])
  const idle = job?.state === 'running' ? Math.max(0, (now - seen.current) / 1000) : 0
  const elapsed = job ? (job.state === 'running' ? job.elapsed_s + Math.max(0, (now - (seen.current + 0)) / 1000 - job.idle_s) : job.elapsed_s) : 0
  return { job, idle, elapsed, lost, retry, attach: follow, stall: job?.state === 'running' && !lost ? stallOf(idle, redSeconds) : 'ok', start, cancel, clear: () => { stop(); current.current = null; setLost(false); setJob(null) } }
}
