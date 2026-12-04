// "Start the loop": the same live panel as the profile. Its steps are the Pulse Board's stations, so the step named here is the one lit on the board.
import { useEffect, useState } from 'react'
import { ProgressPanel } from './ProgressPanel'
import type { Phase } from './progress'
import { ORDER, STATIONS, stopVerity, type RunState } from './verityRun'

/** One phase per station, in board order. Working and waiting stations are the running step; finished and rejected ones are done. */
export function loopPhases(s: Pick<RunState, 'st'>): Phase[] {
  return ORDER.map((k) => {
    const st = s.st[k].state
    return { name: STATIONS[k].name, done: 0, total: 0, state: st === 'working' || st === 'waiting' ? 'running' : st === 'done' || st === 'rejected' ? 'done' : 'pending' }
  })
}

/** The bar counts finished stations out of ten; the station in progress counts as half, so the bar moves as soon as the loop starts. */
export function loopFraction(phases: Phase[]): number {
  const done = phases.filter((p) => p.state === 'done').length, running = phases.filter((p) => p.state === 'running').length
  return Math.min(1, (done + running * 0.5) / Math.max(1, phases.length))
}

export function LoopProgress({ s }: { s: RunState }) {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => { const t = window.setInterval(() => setNow(Date.now()), 1000); return () => window.clearInterval(t) }, [])
  const phases = loopPhases(s)
  const reached = Math.max(0, ...phases.map((p, i) => (p.state === 'pending' ? 0 : i + 1)))
  const cur = s.active || (reached ? ORDER[reached - 1] : ORDER[0])
  const last = s.events.length ? s.events[s.events.length - 1] : null
  const waiting = s.status === 'waiting'
  const lastBeat = Math.max(s.startedAt, last?.t || 0)
  const idle = waiting ? 0 : Math.max(0, (now - lastBeat) / 1000)
  return (
    <ProgressPanel testId="verity-loop-progress" verb="Running" title={`Step ${Math.max(1, reached)} of ${ORDER.length} · ${STATIONS[cur].name}${waiting ? ' · needs your answer' : ''}`}
      elapsedS={Math.max(0, (now - s.startedAt) / 1000)} idleS={idle} phases={phases} frac={loopFraction(phases)} onCancel={stopVerity} cancelLabel="Stop">
      {last && <p className="truncate text-[12.5px] text-ink-3" data-testid="loop-latest"><b className="text-ink-2">{STATIONS[last.from].name}</b> · {last.text}</p>}
    </ProgressPanel>
  )
}
