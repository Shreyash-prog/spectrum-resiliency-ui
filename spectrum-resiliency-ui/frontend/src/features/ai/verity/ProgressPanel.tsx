// One live progress panel for the Verity page: used by "Profile table" and "Start the loop".
// Shows a clock, the named steps with their counts, an honest bar, a "last update" heartbeat (amber at 20 s, red at 120 s) and Cancel / Retry.
// Screen readers hear one short line, and not more often than every 15 seconds.
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { AlertTriangle, Check, Circle, Loader2, RotateCcw, Square } from 'lucide-react'
import { cn } from '@/lib/utils'
import { Button, Card } from '@/components/ui/core'
import { announce, clock, expectedText, heartbeat, stallOf, type Phase } from './progress'

export type PanelProps = {
  title: string                           // "Profiling EDW.T_ONE"
  verb: string                            // "Profiling" (the clock reads "Profiling · 0:23")
  elapsedS: number
  idleS: number
  redS?: number
  phases: Phase[]
  frac: number                            // 0..1
  expectedS?: number | null
  lost?: boolean                          // lost contact with the server
  failed?: string | null
  onCancel?: () => void
  onRetry?: () => void
  cancelLabel?: string
  testId?: string
  children?: ReactNode                    // partial results, shown under the steps
}

/** Throttled text for the live region: the newest text, changed at most once per 15 s (a failure or a finish is spoken at once). */
export function useAnnouncer(text: string, force = false): string {
  const [out, setOut] = useState({ text: '', at: 0 })
  const ref = useRef(out)
  useEffect(() => {
    const next = announce(text, ref.current, Date.now(), force || ref.current.at === 0)
    if (next !== ref.current) { ref.current = next; setOut(next) }
  })
  return out.text
}

const ICON = (p: Phase) => p.state === 'done' ? <Check className="h-3.5 w-3.5 text-ok" aria-hidden /> : p.state === 'running' ? <Loader2 className="h-3.5 w-3.5 animate-spin text-brand-600" aria-hidden /> : <Circle className="h-3.5 w-3.5 text-ink-3" aria-hidden />

export function ProgressPanel(p: PanelProps) {
  const stall = p.lost ? 'stalled' : stallOf(p.idleS, p.redS)
  const exp = expectedText(p.expectedS, p.elapsedS)
  const pct = Math.round(p.frac * 100)
  const running = p.phases.find((x) => x.state === 'running')
  const say = useAnnouncer(p.failed ? `${p.verb} failed. ${p.failed}` : p.lost ? `${p.verb}: lost contact with the server` : `${p.verb}: ${running ? running.name : 'working'}, ${pct} percent`, !!p.failed || !!p.lost)
  const tone = stall === 'stalled' ? 'text-bad' : stall === 'slow' ? 'text-warn' : 'text-ink-3'
  return (
    <Card data-testid={p.testId || 'progress-panel'} className="overflow-hidden">
      <div className="space-y-3 p-5">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
          <div className="flex min-w-0 items-center gap-2 font-bold">
            <Loader2 className={cn('h-4 w-4 shrink-0 text-brand-600', !p.failed && 'animate-spin motion-reduce:animate-none')} aria-hidden />
            <span className="truncate" data-testid="progress-title">{p.title}</span>
          </div>
          <span className="tabular rounded-full bg-sunken px-2.5 py-0.5 text-[12.5px] font-semibold text-ink-2" data-testid="progress-clock">{p.verb} · {clock(p.elapsedS)}</span>
          {exp && <span className="text-[12.5px] text-ink-3" data-testid="progress-expected">{exp}</span>}
          <div className="ml-auto flex gap-2">
            {(p.lost || stall === 'stalled' || p.failed) && p.onRetry && <Button size="sm" icon={<RotateCcw className="h-3.5 w-3.5" />} onClick={p.onRetry} data-testid="progress-retry">Retry</Button>}
            {p.onCancel && <Button size="sm" variant="ghost" icon={<Square className="h-3.5 w-3.5" />} onClick={p.onCancel} data-testid="progress-cancel">{p.cancelLabel || 'Cancel'}</Button>}
          </div>
        </div>
        <div className="h-2 overflow-hidden rounded-full bg-sunken" role="progressbar" aria-label={`${p.verb} progress`} aria-valuemin={0} aria-valuemax={100} aria-valuenow={pct} data-testid="progress-bar">
          <div className={cn('h-full rounded-full transition-[width] duration-500 motion-reduce:transition-none', stall === 'stalled' ? 'bg-bad' : stall === 'slow' ? 'bg-warn' : 'bg-[rgb(var(--fill))]')} style={{ width: `${Math.max(2, pct)}%` }} />
        </div>
        <div className="flex flex-wrap items-center justify-between gap-2 text-[12.5px]">
          <span className={cn('inline-flex items-center gap-1.5', tone)} data-testid="progress-heartbeat" data-stall={stall}>
            {stall !== 'ok' && <AlertTriangle className="h-3.5 w-3.5" aria-hidden />}
            {p.lost ? 'Lost contact with the server' : heartbeat(p.idleS)}
            {!p.lost && stall === 'slow' && ' · still working, this step is slow'}
            {!p.lost && stall === 'stalled' && ' · no news for a while; you can cancel and retry'}
          </span>
          <span className="tabular text-ink-3">{pct}%</span>
        </div>
        {p.failed && <p className="rounded-lg bg-bad/10 px-3 py-2 text-[13px] text-bad" role="alert">{p.failed}</p>}
        <ol className="grid gap-x-6 gap-y-1 sm:grid-cols-2" aria-label="Steps">
          {p.phases.map((x) => (
            <li key={x.name} className={cn('flex items-center gap-2 text-[13px]', x.state === 'pending' ? 'text-ink-3' : 'text-ink')} data-state={x.state}>
              {ICON(x)}<span className="min-w-0 flex-1 truncate">{x.name}</span>
              {x.total > 1 && x.state !== 'pending' && <span className="tabular text-[12px] text-ink-3">{x.done}/{x.total}</span>}
            </li>
          ))}
        </ol>
        {p.children}
        <span className="sr-only" role="status" aria-live="polite" data-testid="progress-live">{say}</span>
      </div>
    </Card>
  )
}
