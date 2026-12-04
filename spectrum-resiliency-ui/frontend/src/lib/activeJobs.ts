// What is running for this person right now, anywhere in the app: server jobs (S2TM checks and test runs, Verity profile) read from
// /api/v1/jobs, plus the waits held in the browser (backgroundTasks). The running-job marker in the header reads this.
import { useEffect, useRef, useState } from 'react'
import { api } from '@/lib/api'
import { forgetKey, keysWithPrefix, loadState, saveState } from '@/lib/persistentState'

export type ServerJob = { id: string; kind: string; state: 'running' | 'done' | 'failed' | 'cancelled'; elapsed_s: number; idle_s: number; label: string; path: string; error?: string | null }

const SEEN_KEY = 'jobs.seen'
const seenIds = (): string[] => loadState<string[]>(SEEN_KEY) || []
/** The person has looked at this finished job (their page re-attached to it, or they dismissed it). */
export function markJobSeen(id: string): void { const s = seenIds(); if (!s.includes(id)) saveState(SEEN_KEY, [...s.slice(-199), id]) }
export const isJobSeen = (id: string) => seenIds().includes(id)

/** Persisted pieces of state that name a job (keys ending in ".jobId") are cleared when that job is cancelled or dismissed. */
export function forgetJobRefs(id: string): void {
  for (const k of keysWithPrefix('')) if (k.endsWith('.jobId') && loadState<string>(k) === id) forgetKey(k)
}

export const finishedAway = (jobs: ServerJob[], pathname: string) => jobs.filter((j) => j.state !== 'running' && !isJobSeen(j.id) && !(j.path && pathname.startsWith(j.path)))

/** Poll /jobs: every 3 s while something runs, every 15 s otherwise, paused while the tab is hidden. */
export function useServerJobs(enabled: boolean): { jobs: ServerJob[]; at: number; refresh: () => void } {
  const [jobs, setJobs] = useState<ServerJob[]>([])
  const [at, setAt] = useState(() => Date.now())
  const tick = useRef<() => void>(() => undefined)
  useEffect(() => {
    if (!enabled) { setJobs([]); return }
    let off = false; let t = 0
    const run = async () => {
      if (document.hidden) { t = window.setTimeout(run, 5000); return }
      let busy = false, failed = false
      try { const r = await api<{ jobs: ServerJob[] }>('/jobs'); if (!off) { setJobs(r.jobs); setAt(Date.now()); busy = r.jobs.some((j) => j.state === 'running') } }
      catch (e) {
        const st = (e as { status?: number }).status
        if (st === 401 || st === 428) return           // signed out, or an account that must move first: the app is taking the person elsewhere; polling on would only repeat the refusal
        failed = true                                  // offline or a server hiccup: try again, but not every few seconds
      }
      if (!off) t = window.setTimeout(run, failed ? 30000 : busy ? 3000 : 15000)
    }
    tick.current = () => { window.clearTimeout(t); void run() }
    void run()
    return () => { off = true; window.clearTimeout(t) }
  }, [enabled])
  return { jobs, at, refresh: () => tick.current() }
}

export async function cancelServerJob(id: string): Promise<void> {
  await api(`/jobs/${id}/cancel`, { body: {} })
  forgetJobRefs(id)
}
export async function dismissServerJob(id: string): Promise<void> {
  markJobSeen(id); forgetJobRefs(id)
  await api(`/jobs/${id}`, { method: 'DELETE' }).catch(() => undefined)
}
