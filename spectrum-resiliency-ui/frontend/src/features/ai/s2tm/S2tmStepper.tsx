// The four steps as a circuit: nodes on a wire. Finished wire is filled, the wire out of a working step carries a slow pulse,
// the working node shows "Running · m:ss", and a finished node shows its summary and a Change link. Static under reduced motion.
import { Check } from 'lucide-react'
import { cn } from '@/lib/utils'
import { STEPS, type StepId } from './s2tmLogic'
import { announceBucket, nodeState, runningLabel, wireState, type Stall } from './circuitLogic'
import { clock } from './useJob'

type Running = { step: StepId; elapsed: number; stall?: Stall }

const CSS = `
@keyframes s2c-flow { 0% { transform: translate(-100%, 0) } 100% { transform: translate(100%, 0) } }
@keyframes s2c-flow-v { 0% { transform: translate(0, -100%) } 100% { transform: translate(0, 100%) } }
@keyframes s2c-glow { 0%,100% { box-shadow: 0 0 0 0 rgb(var(--brand-500) / .35) } 50% { box-shadow: 0 0 0 7px rgb(var(--brand-500) / 0) } }
.s2c-pulse::after { content: ''; position: absolute; inset: 0; width: 40%; background: linear-gradient(90deg, transparent, rgb(var(--brand-600) / .9), transparent); }
html[data-motion='on'] .s2c-pulse::after { animation: s2c-flow 1.8s ease-in-out infinite }
@media (max-width: 767px) { html[data-motion='on'] .s2c-pulse::after { width: 100%; height: 40%; background: linear-gradient(180deg, transparent, rgb(var(--brand-600) / .9), transparent); animation-name: s2c-flow-v } }
html[data-motion='on'] .s2c-node-run { animation: s2c-glow 2s ease-in-out infinite }`

const NODE: Record<string, string> = {
  done: 'bg-ok text-white ring-ok/40', current: 'bg-brand-600 text-white ring-brand-500/40', running: 'bg-brand-600 text-white ring-brand-500/50 s2c-node-run',
  slow: 'bg-warn text-white ring-warn/50', stalled: 'bg-bad text-white ring-bad/50', waiting: 'bg-sunken text-ink-3 ring-line',
}

export function S2tmStepper({ current, furthest, summaries, running, onGo, steps = STEPS, label = 'Review steps' }: { current: StepId; furthest: StepId; summaries: string[]; running?: Running; onGo: (i: StepId) => void; steps?: readonly string[]; label?: string }) {
  return (
    <nav aria-label={label} className="rounded-2xl border border-line bg-surface px-3 py-3 lg:sticky lg:top-[96px] lg:z-30" data-testid="s2tm-stepper">
      <style>{CSS}</style>
      <div className="mb-1 flex min-h-[20px] items-center justify-end px-1 text-[12.5px]" data-testid="stepper-header">
        {running && <span className={cn('tabular font-semibold', running.stall === 'stalled' ? 'text-bad' : running.stall === 'slow' ? 'text-warn' : 'text-ink-2')} data-testid="stepper-header-clock">{runningLabel(running.elapsed)}</span>}
      </div>
      {/* heard by screen readers at most every 15 s */}
      <span className="sr-only" role="status" aria-live="polite" data-testid="stepper-live">{running ? `Step ${running.step + 1}, ${steps[running.step]}, running ${clock(announceBucket(running.elapsed) * 15)}` : ''}</span>
      <ol className="flex flex-col md:flex-row">
        {steps.map((label, i) => {
          const id = i as StepId
          const st = nodeState(i, current, furthest, running)
          const wire = i < steps.length - 1 ? wireState(i, current, furthest, running) : null
          const done = st === 'done'
          const live = st === 'running' || st === 'slow' || st === 'stalled'
          const reachable = i <= furthest
          return (
            <li key={label} aria-current={i === current ? 'step' : undefined} data-state={st} className="relative flex flex-1 gap-3 pb-4 md:flex-col md:items-center md:gap-1.5 md:pb-0 md:text-center">
              {wire && (
                <span aria-hidden data-wire={wire}
                  className={cn('absolute left-[21px] top-[44px] -bottom-0 w-[3px] overflow-hidden rounded-full md:left-1/2 md:top-[21px] md:bottom-auto md:h-[3px] md:w-full',
                    wire === 'empty' ? 'bg-line' : 'bg-brand-500/45', wire === 'filled' && '!bg-ok/70', wire === 'pulsing' && 's2c-pulse')} />)}
              <button type="button" disabled={!reachable} onClick={() => onGo(id)} aria-label={`Step ${i + 1} of ${steps.length}: ${label}${done ? ', done. Go back to change it' : i === current ? ', current' : ''}`}
                className="relative z-10 grid h-11 w-11 shrink-0 place-items-center rounded-full bg-surface disabled:cursor-default cursor-pointer">
                <span className={cn('grid h-8 w-8 place-items-center rounded-full text-[13px] font-bold ring-4 ring-inset', NODE[st])}>{done ? <Check className="h-4 w-4" aria-hidden /> : i + 1}</span>
              </button>
              <span className="min-w-0 flex-1 pt-1.5 md:flex-none md:pt-0 md:px-2">
                <span className={cn('block text-[13px] font-semibold', reachable ? 'text-ink' : 'text-ink-3')}>{label}</span>
                {live && running && <span className={cn('block text-[12px] tabular', st === 'stalled' ? 'text-bad' : st === 'slow' ? 'text-warn' : 'text-ink-2')} data-testid="stepper-clock">
                  {runningLabel(running.elapsed)}{st !== 'running' ? ' · taking longer than usual' : ''}</span>}
                {done && summaries[i] && <span className="block truncate text-[12px] text-ink-3 md:max-w-[200px]" title={summaries[i]}>{summaries[i]}</span>}
                {done && <button type="button" onClick={() => onGo(id)} className="link min-h-[44px] text-[12px] cursor-pointer md:min-h-0" aria-label={`Change step ${i + 1}: ${label}`}>Change</button>}
              </span>
            </li>)
        })}
      </ol>
    </nav>
  )
}
