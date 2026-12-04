// Long waits that live in the browser (a Claude answer, a SQL analysis query) outlive the page that started them: the task is kept here,
// outside React, so leaving the page does not drop the answer and coming back finds it running or finished.
// A reload of the app ends them (the browser holds the request); what was typed and any finished result are kept by persistentState.
import { useSyncExternalStore } from 'react'

export type TaskStatus = 'running' | 'done' | 'error' | 'cancelled'
export type Task<T = unknown> = { id: string; label: string; path: string; status: TaskStatus; startedAt: number; endedAt?: number; result?: T; error?: string; seen: boolean }

const tasks = new Map<string, Task>()
const aborts = new Map<string, AbortController>()
const subs = new Set<() => void>()
let version = 0
let snapshot: Task[] = []
const emit = () => { version++; snapshot = [...tasks.values()].sort((a, b) => b.startedAt - a.startedAt); subs.forEach((f) => f()) }
const finishHooks = new Set<(t: Task) => void>()
export const onTaskFinished = (f: (t: Task) => void) => { finishHooks.add(f); return () => { finishHooks.delete(f) } }

/** Start (or replace) a task. fn gets an AbortSignal; the promise it returns settles the task. Resolves with the result, rejects with the error. */
export function startTask<T>(id: string, label: string, path: string, fn: (signal: AbortSignal) => Promise<T>): Promise<T> {
  aborts.get(id)?.abort()
  const ac = new AbortController(); aborts.set(id, ac)
  const t: Task<T> = { id, label, path, status: 'running', startedAt: Date.now(), seen: true }
  tasks.set(id, t as Task); emit()
  const done = (patch: Partial<Task>) => {
    if (aborts.get(id) !== ac) return                                  // replaced by a newer run of the same task
    Object.assign(t, patch, { endedAt: Date.now() }); emit()
    finishHooks.forEach((h) => { try { h(t as Task) } catch { /* a hook must never break the task */ } })
  }
  return fn(ac.signal).then(
    (r) => { done(ac.signal.aborted ? { status: 'cancelled' } : { status: 'done', result: r, seen: false }); return r },
    (e) => { done(ac.signal.aborted ? { status: 'cancelled' } : { status: 'error', error: (e as Error)?.message || 'It failed', seen: false }); throw e },
  )
}
export function cancelTask(id: string): void { aborts.get(id)?.abort() }
/** The person has looked at the result (or dismissed it). */
export function dismissTask(id: string): void { const t = tasks.get(id); if (t && t.status !== 'running') { tasks.delete(id); aborts.delete(id); emit() } }
export function markTaskSeen(id: string): void { const t = tasks.get(id); if (t && !t.seen) { t.seen = true; emit() } }
export const getTask = <T = unknown>(id: string): Task<T> | undefined => tasks.get(id) as Task<T> | undefined
export function resetTasks(): void { aborts.forEach((a) => a.abort()); tasks.clear(); aborts.clear(); emit() }   // sign-out

const subscribe = (f: () => void) => { subs.add(f); return () => { subs.delete(f) } }
export const useTasks = (): Task[] => useSyncExternalStore(subscribe, () => snapshot, () => snapshot)
export function useTask<T = unknown>(id: string): Task<T> | undefined {
  useSyncExternalStore(subscribe, () => version, () => version)
  return tasks.get(id) as Task<T> | undefined
}
