/* eslint-disable @typescript-eslint/no-explicit-any */
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { api } from '@/lib/api'
import { useEnv } from '@/lib/env'
import { Play, Timer } from 'lucide-react'
import { cn } from '@/lib/utils'
import { Button, Select } from '@/components/ui/core'

export const STATUS_COLOR: Record<string, string> = { healthy: '#10B981', warning: '#F59E0B', critical: '#EF4444', neutral: '#94A3B8', info: '#0EA5E9' }
export const BRAND = '#1A8BEA'

export function ChartTooltip({ active, payload, label, fmt }: { active?: boolean; payload?: any[]; label?: string; fmt?: (k: string, v: any) => string }) {
  if (!active || !payload?.length) return null
  return (
    <div className="rounded-xl border border-line bg-raised px-3 py-2 text-[12.5px] shadow-lift">
      <div className="mb-1 font-semibold text-ink">{label}</div>
      {payload.map((p) => (
        <div key={p.dataKey} className="flex items-center gap-2 text-ink-2">
          <span className="h-2 w-2 rounded-full" style={{ background: p.color || p.fill }} />
          <span>{p.name}</span><span className="ml-auto pl-4 font-semibold tabular text-ink">{fmt ? fmt(p.dataKey, p.value) : typeof p.value === 'number' ? p.value.toLocaleString() : p.value}</span>
        </div>
      ))}
    </div>
  )
}

export const axis = { stroke: 'rgb(var(--ink-3))', fontSize: 12, tickLine: false, axisLine: false } as const

export function ConnectionSelect({ value, onChange, label = 'Connection' }: { value: string; onChange: (v: string) => void; label?: string }) {
  const { connections } = useEnv()
  return (
    <label className="block">
      <span className="label">{label}</span>
      <Select value={value} onChange={(e) => onChange(e.target.value)} className="min-w-[200px]">
        <option value="">Default</option>
        {connections.map((c) => <option key={c.name} value={c.name}>{c.name}</option>)}
      </Select>
    </label>
  )
}

export function Insight({ severity = 'info', title, children }: { severity?: string; title?: ReactNode; children?: ReactNode }) {
  const tone: Record<string, string> = { critical: 'border-bad/30 bg-bad/5', warning: 'border-warn/30 bg-warn/5', healthy: 'border-ok/30 bg-ok/5', info: 'border-info/30 bg-info/5' }
  return (
    <div className={cn('rounded-xl border px-3.5 py-2.5', tone[severity] || tone.info)}>
      {title && <div className="flex items-center gap-2 text-[13px] font-bold"><span className="h-2 w-2 rounded-full" style={{ background: STATUS_COLOR[severity] || STATUS_COLOR.info }} />{title}</div>}
      {children && <div className={cn('text-[12.5px] text-ink-2', title && 'mt-0.5')}>{children}</div>}
    </div>
  )
}

export function useApi<T>(key: unknown[], path: string, query: Record<string, unknown>, enabled = true, opts: { keep?: boolean } = {}) {
  const { env } = useEnv()
  // keep: show the last result (dimmed, with the running clock) while a changed query runs
  return useQuery({ queryKey: [path, env, ...key, query], queryFn: () => api<T>(path, { query }), enabled: enabled && !!env, staleTime: 60_000, retry: 0,
    placeholderData: opts.keep ? keepPreviousData : undefined })
}

export function fmtCell(v: any): string {
  if (v === null || v === undefined || v === '') return '-'
  if (typeof v === 'number') return Number.isInteger(v) ? v.toLocaleString() : v.toLocaleString(undefined, { maximumFractionDigits: 2 })
  return String(v)
}

export function humanKey(k: string): string {
  const s = k.toLowerCase().replace(/_/g, ' ').replace(/\bpct\b/, '%').replace(/\bmin\b/, '(min)').replace(/\bcnt\b/, 'count').replace(/\bnm\b/, 'name')
  return s.charAt(0).toUpperCase() + s.slice(1)
}


/** Live "Running... 3.2 s" while a query runs, then "Query took 4.81 s". */
export function useQueryClock(fetching: boolean) {
  const started = useRef<number | null>(null)
  const [now, setNow] = useState(0)
  const [last, setLast] = useState<{ ms: number; at: number } | null>(null)
  useEffect(() => {
    if (fetching) {
      started.current = performance.now()
      setNow(0)
      const t = setInterval(() => setNow(performance.now() - (started.current || performance.now())), 100)
      return () => clearInterval(t)
    }
    if (started.current != null) {
      setLast({ ms: performance.now() - started.current, at: Date.now() })
      started.current = null
    }
    return undefined
  }, [fetching])
  return { running: fetching, ms: fetching ? now : last?.ms ?? null, at: last?.at ?? null }
}

export function QueryClock({ fetching, className }: { fetching: boolean; className?: string }) {
  const c = useQueryClock(fetching)
  if (c.ms == null && !c.running) return null
  const sec = ((c.ms || 0) / 1000).toFixed(c.running ? 1 : 2)
  return (
    <span className={cn('inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-[12px] font-semibold tabular', c.running ? 'bg-brand-50 text-brand-700 dark:bg-brand-500/10' : 'bg-sunken text-ink-2', className)}
      data-testid="query-clock" aria-live="polite">
      {c.running ? <span className="h-3 w-3 rounded-full border-2 border-brand-500 border-t-transparent motion-safe:animate-spin" /> : <Timer className="h-3.5 w-3.5" />}
      {c.running ? `Running query… ${sec} s` : `Query took ${sec} s`}
      {!c.running && c.at && <span className="font-normal text-ink-3">· {new Date(c.at).toLocaleTimeString()}</span>}
    </span>
  )
}

/** Loading placeholder with the live clock in the middle. */
export function QueryLoading({ fetching, height = 'h-96', note }: { fetching: boolean; height?: string; note?: ReactNode }) {
  return (
    <div className={cn('relative grid place-items-center overflow-hidden rounded-2xl border border-line bg-sunken/50', height)}>
      <div className="absolute inset-0 animate-pulse bg-gradient-to-r from-transparent via-white/40 to-transparent dark:via-white/5" />
      <div className="relative flex flex-col items-center gap-2 text-[13px] text-ink-2"><QueryClock fetching={fetching} /><span className="text-ink-3">{note || 'Large tables can take a minute.'}</span></div>
    </div>
  )
}

/** Keeps a busy flag up for at least `min` ms so a fast query still shows it ran. */
export function useMinBusy(busy: boolean, min = 450) {
  const [on, setOn] = useState(busy)
  const since = useRef(0)
  useEffect(() => {
    if (busy) { since.current = Date.now(); setOn(true); return undefined }
    const t = setTimeout(() => setOn(false), Math.max(0, min - (Date.now() - since.current)))
    return () => clearTimeout(t)
  }, [busy, min])
  return on
}

/**
 * Wraps a chart or table. While a new query runs over results already on screen, the
 * old results dim and a "Running query… 2.4 s" pill with a sweeping bar sits on top,
 * so a re-run never looks like the answer simply appeared.
 */
export function Busy({ busy, children, note, className }: { busy: boolean; children: ReactNode; note?: ReactNode; className?: string }) {
  const on = useMinBusy(busy)
  return (
    <div className={cn('relative', className)} aria-busy={on || undefined} data-testid={on ? 'busy-overlay' : undefined}>
      <div className={cn('h-full transition-[opacity,filter] duration-200', on && 'pointer-events-none opacity-60 saturate-50')}>{children}</div>
      {on && (
        <div className="pointer-events-none absolute inset-0 z-10 overflow-hidden rounded-2xl">
          <div className="absolute inset-x-0 top-0 h-[3px] overflow-hidden bg-brand-500/15"><div className="h-full w-1/3 animate-[busy-sweep_1.1s_ease-in-out_infinite] rounded-full bg-gradient-to-r from-transparent via-brand-500 to-transparent" /></div>
          <div className="sticky top-24 flex justify-center pt-16">
            <div className="flex flex-col items-center gap-1.5 rounded-2xl border border-line bg-raised/95 px-4 py-3 shadow-lift backdrop-blur animate-fade-up">
              <QueryClock fetching={busy || on} />
              {note && <span className="text-[12px] text-ink-3">{note}</span>}
            </div>
          </div>
        </div>
      )}
    </div>
  )
}


/** Nothing is queried while the options are being chosen: the page reads its data only when Run is pressed, with the options as they were then.
 *  `live` is the current choices; `applied` is what the last Run used (null before the first Run). */
export function useRunGate<T>(live: T) {
  const [applied, setApplied] = useState<T | null>(null)
  const key = JSON.stringify(live)
  const dirty = applied !== null && JSON.stringify(applied) !== key
  return { applied, ready: applied !== null, dirty, run: () => setApplied(JSON.parse(key) as T) }
}

/** The Run button every Data Quality page shows next to its options. After a Run it says when the options have changed since. */
export function RunButton({ gate, busy, disabled, testId = 'dq-run', className }: { gate: { ready: boolean; dirty: boolean; run: () => void }; busy?: boolean; disabled?: boolean; testId?: string; className?: string }) {
  return (
    <div className={cn('flex flex-col items-end gap-1', className)}>
      <Button variant="primary" className="clay-cta" loading={!!busy} disabled={disabled} onClick={gate.run} data-testid={testId}>{gate.ready ? 'Run again' : 'Run'}<span className="cta-dot" aria-hidden><Play className="h-3.5 w-3.5" /></span></Button>
      {gate.dirty && <span className="text-[11.5px] font-semibold" style={{ color: 'rgb(var(--warn))' }} data-testid="dq-dirty">Options changed. Press Run to update.</span>}
    </div>
  )
}

export function RunPrompt({ what }: { what: string }) {
  return (
    <div className="flex flex-col items-center justify-center px-6 py-14 text-center" data-testid="dq-run-prompt">
      <div className="mb-3 grid h-12 w-12 place-items-center rounded-2xl bg-brand-50 text-brand-600"><Play className="h-5 w-5" aria-hidden /></div>
      <h3 className="text-[15px] font-bold text-ink">Ready when you are</h3>
      <p className="mt-1 max-w-md text-[13px] text-ink-3">Choose {what}, then press Run.</p>
    </div>
  )
}
