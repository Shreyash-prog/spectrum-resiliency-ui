// The period every Pipeline Health page shares: 24 hours by default, then 7 days, 30 days, 2 months or a date range.
// It lives in the address bar (so a link keeps it) and in the session (so it follows you from page to page).
import { useCallback } from 'react'
import { useSearchParams } from 'react-router-dom'
import { CalendarRange } from 'lucide-react'
import { Segmented } from '@/components/ui/core'

export type PeriodKey = '24h' | '7d' | '30d' | '60d' | 'custom'
export const PERIOD_OPTIONS: { value: PeriodKey; label: string }[] = [
  { value: '24h', label: '24 hours' }, { value: '7d', label: '7 days' }, { value: '30d', label: '30 days' }, { value: '60d', label: '2 months' }, { value: 'custom', label: 'Date range' },
]
const MAX_DAYS = 60
const KEY = 'so_period'
const iso = (d: Date) => d.toISOString().slice(0, 10)
const read = (): { period?: string; from?: string; to?: string } => { try { return JSON.parse(sessionStorage.getItem(KEY) || '{}') } catch { return {} } }

export type Period = { key: PeriodKey; from?: string; to?: string; label: string; hours: number; days: number; query: Record<string, string> }

/** The current period. `hours` is the same window in hours, for pages that think in hours (run audit). */
export function usePeriod() {
  const [sp, setSp] = useSearchParams()
  const saved = read()
  const key = ((sp.get('period') || saved.period || '24h') as PeriodKey)
  const k: PeriodKey = PERIOD_OPTIONS.some((o) => o.value === key) ? key : '24h'
  const today = iso(new Date())
  const from = sp.get('from') || saved.from || iso(new Date(Date.now() - 6 * 86400000))
  const to = sp.get('to') || saved.to || today
  const set = useCallback((next: { period?: PeriodKey; from?: string; to?: string }) => {
    const n = new URLSearchParams(sp)
    const cur = { period: k, from, to, ...next }
    n.set('period', cur.period)
    if (cur.period === 'custom') { n.set('from', cur.from); n.set('to', cur.to) } else { n.delete('from'); n.delete('to') }
    n.delete('page')
    try { sessionStorage.setItem(KEY, JSON.stringify(cur)) } catch { /* private mode */ }
    setSp(n, { replace: true })
  }, [sp, setSp, k, from, to])
  const fixed = { '24h': 1, '7d': 7, '30d': 30, '60d': 60 } as const
  const span = k === 'custom' ? Math.max(1, Math.round((Date.parse(to) - Date.parse(from)) / 86400000) + 1) : fixed[k]
  const label = k === 'custom' ? `${from} to ${to}` : PERIOD_OPTIONS.find((o) => o.value === k)!.label
  const period: Period = { key: k, from: k === 'custom' ? from : undefined, to: k === 'custom' ? to : undefined, label, days: span,
    hours: k === 'custom' ? Math.min(MAX_DAYS * 24, Math.max(24, Math.round((Date.now() - Date.parse(from)) / 3600000))) : span * 24,
    query: k === 'custom' ? { period: k, from, to } : { period: k } }
  return { period, set, today, min: iso(new Date(Date.now() - (MAX_DAYS - 1) * 86400000)) }
}

export function PeriodBar({ className, note, right }: { className?: string; note?: string; right?: React.ReactNode }) {
  const { period, set, today, min } = usePeriod()
  return (
    <div className={`so-panel flex flex-wrap items-center gap-3 px-4 py-3 ${className || ''}`} data-testid="period-bar" role="group" aria-label="Period">
      <span className="inline-flex items-center gap-1.5 text-[12px] font-semibold uppercase tracking-wide text-ink-3"><CalendarRange className="h-4 w-4" aria-hidden />Period</span>
      <Segmented ariaLabel="Period" value={period.key} onChange={(v) => set({ period: v as PeriodKey })} options={PERIOD_OPTIONS} />
      {period.key === 'custom' && (
        <div className="flex flex-wrap items-center gap-2 text-[12.5px] text-ink-2" data-testid="period-range">
          <label className="flex items-center gap-1.5">From<input type="date" value={period.from} min={min} max={period.to} onChange={(e) => set({ period: 'custom', from: e.target.value })} className="clay-input h-9 rounded-xl px-2.5 text-[13px]" /></label>
          <label className="flex items-center gap-1.5">to<input type="date" value={period.to} min={period.from} max={today} onChange={(e) => set({ period: 'custom', to: e.target.value })} className="clay-input h-9 rounded-xl px-2.5 text-[13px]" /></label>
        </div>)}
      <span className="ml-auto text-[12.5px] text-ink-3" data-testid="period-label">{note || period.label}</span>
      {right}
    </div>
  )
}
