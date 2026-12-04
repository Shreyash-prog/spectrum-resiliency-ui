// Pure logic behind the circuit stepper: what each node and each wire looks like, from where the person is and what is running.
import { useEffect, useRef, useState } from 'react'
import { clock } from './useJob'
import type { StepId } from './s2tmLogic'

export type NodeState = 'done' | 'current' | 'running' | 'slow' | 'stalled' | 'waiting'
export type Stall = 'ok' | 'slow' | 'stalled'

/** done = finished and left behind; running/slow/stalled = the step that is working now; current = where you are, idle; waiting = not reached. */
export function nodeState(i: number, current: StepId, furthest: StepId, running?: { step: StepId; stall?: Stall }): NodeState {
  if (running && running.step === i) return running.stall === 'stalled' ? 'stalled' : running.stall === 'slow' ? 'slow' : 'running'
  if (i === current) return 'current'
  if (i < furthest) return 'done'
  return 'waiting'
}

/** The wire from node i to node i+1: filled once step i is behind you, pulsing while step i is working, empty otherwise. */
export function wireState(i: number, _current: StepId, furthest: StepId, running?: { step: StepId }): 'filled' | 'pulsing' | 'empty' {
  if (running && running.step === i) return 'pulsing'
  return i < furthest ? 'filled' : 'empty'
}

/** Announce the clock to screen readers at most every `every` seconds, and never while nothing is running. */
export const announceBucket = (elapsedS: number, every = 15) => Math.floor(Math.max(0, elapsedS) / every)

/** A live m:ss for an action the page itself is waiting on (no job id): starts at 0 when `active` turns on. */
export function useBusyClock(active: boolean): number {
  const t0 = useRef(0)
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    if (!active) return
    t0.current = Date.now(); setNow(Date.now())
    const t = window.setInterval(() => setNow(Date.now()), 1000)
    return () => window.clearInterval(t)
  }, [active])
  return active ? Math.max(0, (now - t0.current) / 1000) : 0
}

export const runningLabel = (elapsedS: number) => `Running · ${clock(elapsedS)}`
