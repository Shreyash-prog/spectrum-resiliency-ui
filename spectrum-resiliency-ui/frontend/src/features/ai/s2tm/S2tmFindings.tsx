// The findings work queue: filter, group, select, and decide each finding (fix, edit the fix, dismiss with a reason).
import { useMemo, useState } from 'react'
import { CheckCircle2, Pencil, X } from 'lucide-react'
import { toast } from 'sonner'
import { cn } from '@/lib/utils'
import { Badge, Button, Segmented, Textarea } from '@/components/ui/core'
import { NO_FILTER, SEVERITIES, bulk, counts, fid, filterFindings, groupFindings, stateOf, type FMap, type Filter, type Finding } from './s2tmLogic'

const TONE: Record<string, 'bad' | 'warn' | 'info' | 'neutral'> = { critical: 'bad', high: 'bad', medium: 'warn', low: 'info' }
const STATUS_LABEL: Record<string, string> = { open: 'Open', fixed: 'Fix applied', dismissed: 'Dismissed' }

export function S2tmFindings({ findings, fmap, setFmap, docName, env }: { findings: Finding[]; fmap: FMap; setFmap: (m: FMap) => void; docName: string; env: string }) {
  const [filter, setFilter] = useState<Filter>(NO_FILTER)
  const [by, setBy] = useState<'none' | 'table' | 'type'>('none')
  const [sel, setSel] = useState<string[]>([])
  const [open, setOpen] = useState<string | null>(null)
  const [reason, setReason] = useState('')
  const [asking, setAsking] = useState(false)
  const c = counts(findings, fmap)
  const shown = useMemo(() => filterFindings(findings, fmap, filter), [findings, fmap, filter])
  const groups = useMemo(() => groupFindings(shown, by), [shown, by])
  const cur = findings.find((f) => fid(f) === open) || null
  const toggleSev = (s: string) => setFilter({ ...filter, severity: filter.severity.includes(s) ? filter.severity.filter((x) => x !== s) : [...filter.severity, s] })
  const act = (ids: string[], action: 'fixed' | 'dismissed' | 'open', extra: { reason?: string } = {}) => {
    try { setFmap(bulk(fmap, ids, action, extra)); setSel([]); setAsking(false); setReason('') } catch (e) { toast.error((e as Error).message) }
  }
  const chip = (on: boolean) => cn('inline-flex min-h-[44px] items-center gap-1.5 rounded-full px-3 text-[12.5px] font-semibold ring-1 ring-inset cursor-pointer md:min-h-[32px]', on ? 'bg-brand-50 ring-brand-500/50 text-ink' : 'ring-line text-ink-2 hover:bg-hover')

  return (
    <div className="space-y-3" data-testid="s2tm-queue">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-[14px] font-bold text-ink" role="status" aria-live="polite" data-testid="resolved-counter">{c.text}</span>
        <span className="mx-1 text-ink-3" aria-hidden>|</span>
        <div role="group" aria-label="Filter by severity" className="flex flex-wrap gap-1.5">
          {SEVERITIES.map((s) => <button key={s} type="button" aria-pressed={filter.severity.includes(s)} onClick={() => toggleSev(s)} className={chip(filter.severity.includes(s))}><Badge tone={TONE[s]}>{c.by[s]}</Badge>{s}</button>)}
        </div>
        <div role="group" aria-label="Filter by status" className="flex flex-wrap gap-1.5">
          {(['all', 'open', 'resolved'] as const).map((s) => <button key={s} type="button" aria-pressed={filter.status === s} onClick={() => setFilter({ ...filter, status: s })} className={chip(filter.status === s)}>{s === 'all' ? 'All' : s === 'open' ? `Open ${c.open}` : `Resolved ${c.resolved}`}</button>)}
          {c.unverified > 0 && <button type="button" aria-pressed={filter.unverified} onClick={() => setFilter({ ...filter, unverified: !filter.unverified })} className={chip(filter.unverified)}>Unverified {c.unverified}</button>}
        </div>
        <label className="ml-auto flex items-center gap-2 text-[12.5px] text-ink-2">Group by
          <Segmented ariaLabel="Group findings by" value={by} onChange={setBy} options={[{ value: 'none', label: 'None' }, { value: 'table', label: 'Table' }, { value: 'type', label: 'Type' }]} /></label>
      </div>

      {sel.length > 0 && (
        <div className="flex flex-wrap items-center gap-2 rounded-xl bg-brand-50 px-3 py-2 text-[12.5px] dark:bg-brand-500/10" role="region" aria-label="Actions for the selected findings" data-testid="bulk-bar">
          <b>{sel.length} selected</b>
          <Button size="sm" icon={<CheckCircle2 className="h-3.5 w-3.5" />} onClick={() => act(sel, 'fixed')}>Apply fix</Button>
          {asking ? (<>
            <input aria-label="Reason for dismissing" autoFocus value={reason} onChange={(e) => setReason(e.target.value)} placeholder="Why dismiss these?" className="h-9 min-w-[200px] rounded-lg border border-line bg-surface px-2 text-[12.5px]" />
            <Button size="sm" variant="primary" onClick={() => act(sel, 'dismissed', { reason })} disabled={!reason.trim()}>Dismiss {sel.length}</Button>
          </>) : <Button size="sm" icon={<X className="h-3.5 w-3.5" />} onClick={() => setAsking(true)}>Dismiss…</Button>}
          <Button size="sm" variant="ghost" onClick={() => setSel([])}>Clear selection</Button>
        </div>)}

      <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_380px]">
        <div className="space-y-3">
          {shown.length === 0 && <p className="rounded-xl border border-dashed border-line p-4 text-[13px] text-ink-3">{findings.length ? 'No findings match these filters.' : 'Nothing was found.'}</p>}
          {groups.map((g) => (
            <section key={g.key} aria-label={g.label || 'Findings'}>
              {g.label && <h4 className="mb-1.5 flex items-center gap-2 text-[13px] font-bold text-ink"><span className="mono">{g.label}</span><span className="text-ink-3 font-normal">{g.items.length}</span></h4>}
              <ul className="space-y-1.5">
                {g.items.map((f) => {
                  const id = fid(f), st = stateOf(fmap, f), on = open === id
                  return (
                    <li key={id} className={cn('flex items-start gap-2 rounded-xl border bg-surface px-3 py-2', on ? 'border-brand-500/60' : 'border-line', st.status !== 'open' && 'opacity-80')} data-testid="finding">
                      <input type="checkbox" className="mt-1 h-5 w-5" checked={sel.includes(id)} onChange={(e) => setSel(e.target.checked ? [...sel, id] : sel.filter((x) => x !== id))} aria-label={`Select: ${f.message}`} />
                      <button type="button" onClick={() => setOpen(on ? null : id)} aria-expanded={on} className="min-h-[44px] min-w-0 flex-1 text-left cursor-pointer md:min-h-0">
                        <span className="flex flex-wrap items-center gap-1.5"><Badge tone={TONE[f.severity] || 'neutral'}>{f.severity}</Badge><span className="text-[12px] text-ink-3">{f.type.replace(/_/g, ' ')}</span>
                          {f.verified === false && <span title={f.why_unverified}><Badge tone="warn">Unverified</Badge></span>}
                          {st.status !== 'open' && <Badge tone={st.status === 'dismissed' ? 'neutral' : 'ok'}>{STATUS_LABEL[st.status]}</Badge>}</span>
                        <span className="mt-0.5 block text-[13px] text-ink">{f.message}</span>
                        <span className="mono block text-[12px] text-ink-3">{f.target || f.where}</span>
                      </button>
                    </li>)
                })}
              </ul>
            </section>))}
        </div>

        <aside className="lg:sticky lg:top-[140px] lg:self-start" aria-label="Finding detail">
          {cur ? (
            <div className="space-y-3 rounded-2xl border border-line bg-surface p-4 text-[13px]" data-testid="finding-panel">
              <div className="flex items-start justify-between gap-2"><div className="flex flex-wrap items-center gap-1.5"><Badge tone={TONE[cur.severity] || 'neutral'}>{cur.severity}</Badge>
                {cur.verified === false ? <span title={cur.why_unverified}><Badge tone="warn">Unverified</Badge></span> : null}</div>
                <button type="button" onClick={() => setOpen(null)} aria-label="Close the detail" className="grid h-11 w-11 place-items-center rounded-lg hover:bg-hover cursor-pointer"><X className="h-4 w-4" aria-hidden /></button></div>
              <div><div className="text-[12px] font-bold uppercase tracking-wide text-ink-3">What</div><p className="text-ink">{cur.message}</p><p className="mono text-[12px] text-ink-3">{cur.where}{cur.target ? ` · ${cur.target}` : ''}</p></div>
              <div><div className="text-[12px] font-bold uppercase tracking-wide text-ink-3">Why it matters</div><p className="text-ink-2">{cur.evidence || 'Reported by the review; see the row in the workbook.'}</p>
                {cur.verified === false && cur.why_unverified && <p className="mt-1 text-warn">Not confirmed: {cur.why_unverified}</p>}</div>
              <div><label className="text-[12px] font-bold uppercase tracking-wide text-ink-3" htmlFor="fix-edit">Fix</label>
                <Textarea id="fix-edit" rows={3} value={stateOf(fmap, cur).fix ?? cur.recommendation} onChange={(e) => setFmap({ ...fmap, [fid(cur)]: { ...stateOf(fmap, cur), fix: e.target.value } })} />
                <p className="mt-1 flex items-center gap-1 text-[12px] text-ink-3"><Pencil className="h-3 w-3" aria-hidden />Edit the wording; it goes into the corrected workbook.</p></div>
              <div className="flex flex-wrap gap-2">
                <Button size="sm" variant="primary" onClick={() => act([fid(cur)], 'fixed')}>Apply fix</Button>
                {stateOf(fmap, cur).status !== 'open' && <Button size="sm" variant="ghost" onClick={() => act([fid(cur)], 'open')}>Reopen</Button>}
              </div>
              <div className="space-y-1.5 border-t border-line pt-3"><label htmlFor="dismiss-reason" className="text-[12px] font-bold text-ink-3">Dismiss with a reason</label>
                <div className="flex gap-2"><input id="dismiss-reason" value={reason} onChange={(e) => setReason(e.target.value)} placeholder="e.g. known, owned by the source team" className="h-11 min-w-0 flex-1 rounded-lg border border-line bg-surface px-2 text-[13px] md:h-9" />
                  <Button size="sm" onClick={() => act([fid(cur)], 'dismissed', { reason })} disabled={!reason.trim()}>Dismiss</Button></div>
                {stateOf(fmap, cur).status === 'dismissed' && <p className="text-ink-3">Dismissed: {stateOf(fmap, cur).reason}</p>}</div>
            </div>
          ) : <p className="rounded-2xl border border-dashed border-line p-4 text-[13px] text-ink-3">Select a finding to see what it is, why it matters and the proposed fix.</p>}
        </aside>
      </div>
    </div>
  )
}
