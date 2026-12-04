// Usage for the Insight Agent: a short meter block (credits first, then tokens) that opens a details view with every figure the server can report.
// A figure the server cannot measure is shown as "Not available" with the reason, never as an estimate. Data: GET /copilot/usage/details.
import { useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Gauge, RefreshCw } from 'lucide-react'
import { api } from '@/lib/api'
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/core'
import { Modal } from '@/components/ui/overlay'

export type UsageDetails = {
  engine: 'kiro' | 'claude'; generated_at: number
  credits: { available: boolean; reason?: string; used?: number; limit?: number; remaining?: number; percent?: number; plan?: string | null; limit_source?: 'kiro' | 'configured'
    approximate?: boolean; resets_on?: string | null; resets_note?: string | null; bonus?: { used: number; limit: number; expires_in_days: number | null } | null; checked_at?: number }
  tokens: { available: boolean; used: number | null; remaining: number | null; limit: number | null; reason?: string; input?: number; output?: number; cache_read?: number; scope?: string }
  spectrum?: { today?: { credits: number; runs: number }; month?: { credits: number; runs: number }; last?: { at: number; credits: number | null } | null } | null
  daily?: DayTokens[]
  claude?: { month: string; percent: number; blocked: boolean; resets_on: string | null; scope: string } | null
}

export const num = (n: number | null | undefined, digits = 2) => (n == null ? '' : n.toLocaleString(undefined, { maximumFractionDigits: digits }))
const compact = (n: number) => (n >= 1e9 ? `${(n / 1e9).toFixed(1)}B` : n >= 1e6 ? `${(n / 1e6).toFixed(1)}M` : n >= 1e3 ? `${(n / 1e3).toFixed(n >= 1e4 ? 0 : 1)}k` : String(Math.round(n || 0)))
export type DayTokens = { day: string; input: number; output: number; cache_write: number; cache_read: number; total: number; answers: number; with_model: number }
const dayLabel = (iso: string) => { const d = new Date(iso + 'T12:00:00'); return isNaN(d.getTime()) ? iso : d.toLocaleDateString(undefined, { weekday: 'short', month: 'short', day: 'numeric' }) }
/** The last seven days of tokens as small bars, oldest on the left. The numbers are in each bar's label; the bars are only the shape. */
function DailyBars({ days }: { days: DayTokens[] }) {
  const max = Math.max(1, ...days.map((d) => d.total))
  const seq = [...days].reverse()
  return (
    <div className="pt-1" data-testid="usage-daily-bars">
      <div className="flex h-9 items-end gap-1" role="img" aria-label={`Tokens per day, last ${seq.length} days: ${seq.map((d) => `${dayLabel(d.day)} ${compact(d.total)}`).join(', ')}`}>
        {seq.map((d) => <span key={d.day} title={`${dayLabel(d.day)}: ${compact(d.total)} tokens, ${d.answers} answer${d.answers === 1 ? '' : 's'}`} className="flex-1 rounded-sm bg-brand-600/80" style={{ height: `${Math.max(d.total ? 8 : 3, Math.round(100 * d.total / max))}%`, opacity: d.total ? 1 : 0.25 }} />)}
      </div>
      <div className="mt-0.5 flex justify-between text-[10.5px] text-ink-3"><span>{dayLabel(seq[0].day)}</span><span>today</span></div>
    </div>
  )
}

export function useUsageDetails() {
  return useQuery({ queryKey: ['usage-details'], queryFn: () => api<UsageDetails>('/copilot/usage/details'), staleTime: 30_000, refetchInterval: 60_000, refetchOnWindowFocus: true })
}

/** The label/value rows of the details view, in the order they are shown. `value: null` means not available (the reason follows). */
export function detailRows(d: UsageDetails): { section: string; rows: { k: string; v: string | null; note?: string }[] }[] {
  const out: ReturnType<typeof detailRows> = []
  const c = d.credits
  const mark = c.approximate ? '≈ ' : ''
  const credits: { k: string; v: string | null; note?: string }[] = c.available ? [
    { k: 'Credits used so far', v: `${mark}${num(c.used)}` },
    { k: 'Credits remaining', v: `${mark}${num(c.remaining)}` },
    { k: 'Monthly limit', v: `${num(c.limit)} credits`, note: c.limit_source === 'configured' ? 'Kiro reported only a percentage, so the limit is the ceiling set on this server (SO_KIRO_CREDIT_LIMIT) and the figures are approximate.' : undefined },
    { k: 'Used', v: `${num(c.percent, 1)}%` },
    ...(c.plan ? [{ k: 'Plan', v: c.plan }] : []),
    { k: 'Resets on', v: c.resets_on || null, note: c.resets_on ? undefined : (c.resets_note || 'Not reported.') },
    ...(c.bonus ? [{ k: 'Bonus credits', v: `${num(c.bonus.used)} of ${num(c.bonus.limit)} used${c.bonus.expires_in_days != null ? `, expire in ${c.bonus.expires_in_days} days` : ''}` }] : []),
  ] : [{ k: 'Credits', v: null, note: c.reason }]
  out.push({ section: 'Credits', rows: credits })
  const t = d.tokens
  out.push({ section: 'Tokens', rows: t.available ? [
    { k: 'Tokens used this month', v: num(t.used, 0), note: t.scope === 'org' ? 'Whole team' : undefined },
    ...(t.input != null ? [{ k: 'Input / output', v: `${compact(t.input)} / ${compact(t.output || 0)}` }] : []),
    { k: 'Tokens remaining this month', v: t.remaining == null ? null : num(t.remaining, 0), note: t.remaining == null ? t.reason : undefined },
  ] : [{ k: 'Tokens', v: null, note: t.reason }] })
  if (d.daily?.length) out.push({ section: 'Tokens per day', rows: d.daily.slice(0, 14).map((x) => ({ k: dayLabel(x.day), v: num(x.total, 0),
    note: x.answers ? `${x.answers} answer${x.answers === 1 ? '' : 's'}${x.total ? ` · ${compact(x.input)} in / ${compact(x.output)} out` : x.with_model ? ' · tokens not reported by the engine' : ' · answered without a model'}` : undefined })) })
  if (d.claude) out.push({ section: 'Claude monthly allowance', rows: [
    // No dollar amount is shown on this page to anyone (the server sends none here). Limits in dollars are set in Control Room.
    { k: 'Used', v: `${num(d.claude.percent, 0)}% of your monthly allowance` },
    { k: 'Resets on', v: d.claude.resets_on }, ...(d.claude.blocked ? [{ k: 'Status', v: 'Allowance used: new runs are paused' }] : []) ] })
  if (d.spectrum) {
    const s = d.spectrum
    out.push({ section: 'Used from this app', rows: [
      { k: 'Today', v: s.today ? `${num(s.today.credits)} credits · ${s.today.runs} ${s.today.runs === 1 ? 'question' : 'questions'}` : null },
      { k: 'This month', v: s.month ? `${num(s.month.credits)} credits · ${s.month.runs} ${s.month.runs === 1 ? 'question' : 'questions'}` : null },
      { k: 'Last question', v: s.last ? (s.last.credits == null ? null : `${num(s.last.credits)} credits`) : null, note: s.last && s.last.credits == null ? 'Not recorded.' : s.last ? undefined : 'No question yet.' },
    ] })
  }
  return out
}

export function UsageDetailsModal({ open, onClose }: { open: boolean; onClose: () => void }) {
  const qc = useQueryClient()
  const q = useUsageDetails()
  const [busy, setBusy] = useState(false)
  const refresh = async () => {
    setBusy(true)
    try { qc.setQueryData(['usage-details'], await api<UsageDetails>('/copilot/usage/details', { query: { refresh: 'true' } })) } catch { /* the old figures stay */ } finally { setBusy(false) }
  }
  const d = q.data
  return (
    <Modal open={open} onClose={onClose} size="md" title="Usage details" description={d?.engine === 'kiro' ? 'Kiro credits, read from your own account.' : 'Token and budget use this month.'}
      footer={<><Button size="sm" variant="ghost" onClick={() => void refresh()} loading={busy} icon={<RefreshCw className="h-3.5 w-3.5" />} data-testid="usage-refresh">Refresh</Button><Button size="sm" variant="secondary" onClick={onClose}>Close</Button></>}>
      <div data-testid="usage-details" className="space-y-4 text-[13px]">
        {q.isPending && <p className="text-ink-3">Reading usage…</p>}
        {q.isError && <p className="text-bad" role="alert">Usage is unavailable: {(q.error as Error).message}</p>}
        {d && detailRows(d).map((s) => (
          <section key={s.section} aria-label={s.section}>
            <h3 className="mb-1.5 text-[11.5px] font-bold uppercase tracking-wide text-ink-3">{s.section}</h3>
            <dl className="space-y-1.5">{s.rows.map((r) => (
              <div key={r.k}>
                <div className="flex justify-between gap-4"><dt className="text-ink-2">{r.k}</dt><dd className={cn('text-right font-semibold tabular', r.v == null ? 'text-ink-3' : 'text-ink')}>{r.v ?? 'Not available'}</dd></div>
                {r.note && <p className="mt-0.5 text-[11.5px] text-ink-3">{r.note}</p>}
              </div>))}</dl>
          </section>))}
      </div>
    </Modal>
  )
}

const bar = (pct: number) => (
  <span className="mt-1 block h-1.5 w-full overflow-hidden rounded-full bg-sunken" role="meter" aria-label="Used" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(pct)}>
    <span className={cn('block h-full rounded-full', pct >= 95 ? 'bg-bad' : pct >= 80 ? 'bg-amber-500' : 'bg-ok')} style={{ width: `${Math.min(100, pct)}%` }} /></span>)

/** The meter block of the run-details panel. The whole block is one button that opens the details view. Credits come first; tokens follow only where they are measured. */
export function UsageMeterBlock() {
  const q = useUsageDetails()
  const [open, setOpen] = useState(false)
  const d = q.data
  const c = d?.credits
  return (
    <>
      <button type="button" onClick={() => setOpen(true)} data-testid="usage-meter" aria-haspopup="dialog" title="Open usage details"
        className="block w-full rounded-lg border border-transparent p-1.5 -m-1.5 text-left hover:border-line hover:bg-hover cursor-pointer">
        {!d ? <span className="text-ink-3">{q.isError ? 'Usage is unavailable.' : 'Reading usage…'}</span> : <dl className="space-y-1">
          {d.engine === 'kiro' || c?.available ? (c?.available
            ? <>
                <div className="flex justify-between gap-3"><dt className="text-ink-3">Credits used so far</dt><dd className="font-medium text-ink tabular" data-testid="usage-credits-used">{c.approximate ? '≈ ' : ''}{num(c.used)} of {num(c.limit)}</dd></div>
                {bar(c.percent ?? 0)}
                <div className="flex justify-between gap-3"><dt className="text-ink-3">Credits remaining</dt><dd className="font-medium text-ink tabular">{num(c.remaining)}</dd></div>
                <div className="flex justify-between gap-3"><dt className="text-ink-3">Resets</dt><dd className="font-medium text-ink">{c.resets_on || 'Not reported'}</dd></div>
              </>
            : <div className="flex justify-between gap-3"><dt className="text-ink-3">Credits</dt><dd className="text-right text-ink-3" data-testid="usage-credits-unavailable">Not available{c?.reason ? `: ${c.reason}` : ''}</dd></div>)
            : null}
          {d.tokens.available && <div className="flex justify-between gap-3"><dt className="text-ink-3">Tokens this month</dt><dd className="font-medium text-ink tabular">{compact(d.tokens.used ?? 0)}</dd></div>}
          {d.tokens.available && d.tokens.remaining != null && <div className="flex justify-between gap-3"><dt className="text-ink-3">Tokens remaining this month</dt><dd className="font-medium text-ink tabular">{compact(d.tokens.remaining)}</dd></div>}
          {d.daily?.length ? <div className="flex justify-between gap-3"><dt className="text-ink-3">Tokens today</dt><dd className="font-medium text-ink tabular" data-testid="usage-tokens-today">{compact(d.daily[0].total)}</dd></div> : null}
          {d.daily && d.daily.length > 1 ? <DailyBars days={d.daily.slice(0, 7)} /> : null}
          {d.claude && <div className="flex justify-between gap-3"><dt className="text-ink-3">Monthly allowance</dt><dd className="font-medium text-ink tabular">{num(d.claude.percent, 0)}% used</dd></div>}
          {d.claude?.blocked && <div role="status" className="mt-1 rounded-lg bg-bad/10 p-2 text-bad">Monthly allowance used: new runs are paused.</div>}
        </dl>}
        <span className="mt-1.5 block text-[11.5px] font-semibold text-brand-600">Details</span>
      </button>
      <UsageDetailsModal open={open} onClose={() => setOpen(false)} />
    </>
  )
}

/** A compact "Details" button for the toolbar's usage row. */
export function UsageDetailsButton() {
  const [open, setOpen] = useState(false)
  return (
    <>
      <button type="button" onClick={() => setOpen(true)} data-testid="usage-details-open" aria-haspopup="dialog"
        className="inline-flex h-7 items-center gap-1 rounded-full border border-line px-2.5 text-[12px] font-semibold text-ink-2 hover:text-ink hover:bg-hover cursor-pointer"><Gauge className="h-3.5 w-3.5" aria-hidden />Usage details</button>
      <UsageDetailsModal open={open} onClose={() => setOpen(false)} />
    </>
  )
}

