// "My database links": the person's own links, per connection, tried in order when a table is not in the connection's schema.
// Typed once and remembered; only names the database shows (ALL_DB_LINKS) are used; each can be removed.
import { useEffect, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { AlertTriangle, CheckCircle2, Link2, Plus, X } from 'lucide-react'
import { toast } from 'sonner'
import { api } from '@/lib/api'
import { useAnalysisConnection } from './analysisSources'
import { linkChip } from './etlRepoState'

type Links = { links: string[]; usable: string[]; etl_repo_link?: string; not_shown: string[]; visible: string[]; found_this_session: Record<string, string> }
export const LINK_RX = /^[A-Za-z][A-Za-z0-9_$#.]*$/
export const cleanLink = (v: string) => v.trim().toUpperCase()

export function DbLinks() {
  const { connection } = useAnalysisConnection()
  const qc = useQueryClient()
  const key = ['so-db-links', connection || '']
  const q = useQuery({ queryKey: key, queryFn: () => api<Links>('/copilot/db-links', { query: { connection: connection || '' } }), staleTime: 60_000 })
  const [open, setOpen] = useState(false)
  const [draft, setDraft] = useState('')
  const [err, setErr] = useState('')
  const box = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!open) return
    const off = (e: MouseEvent) => { if (box.current && !box.current.contains(e.target as Node)) setOpen(false) }
    const esc = (e: KeyboardEvent) => { if (e.key === 'Escape') setOpen(false) }
    document.addEventListener('mousedown', off); document.addEventListener('keydown', esc)
    return () => { document.removeEventListener('mousedown', off); document.removeEventListener('keydown', esc) }
  }, [open])
  const save = useMutation({
    mutationFn: (links: string[]) => api<Links>('/copilot/db-links', { method: 'PUT', body: { connection: connection || null, links } }),
    onSuccess: (d) => { qc.setQueryData(key, d); setErr('') }, onError: (e) => { setErr((e as Error).message); toast.error((e as Error).message) },
  })
  const d = q.data
  const mine = d?.links || []
  const add = () => {
    const v = cleanLink(draft)
    if (!v) return
    if (!LINK_RX.test(v)) { setErr('A link name starts with a letter and holds letters, digits and _ $ # . only'); return }
    if (!mine.includes(v)) save.mutate([...mine, v])
    setDraft('')
  }
  return (
    <div ref={box} className="relative" data-testid="db-links">
      <button type="button" onClick={() => setOpen(!open)} aria-expanded={open} aria-haspopup="dialog" title="Database links the agent may use when a table is not in this schema"
        className="inline-flex h-8 min-w-[44px] items-center gap-1.5 rounded-lg border border-line bg-surface px-2.5 text-[12.5px] font-semibold text-ink-2 hover:border-line-strong cursor-pointer">
        <Link2 className="h-3.5 w-3.5" aria-hidden />Database links{d && d.usable.length > 0 && <span className="rounded-full bg-brand-50 px-1.5 text-[11px] tabular text-ink" data-testid="db-links-count">{d.usable.length}</span>}
      </button>
      {open && (
        <div role="dialog" aria-label="My database links" className="absolute left-0 top-full z-50 mt-1.5 w-[340px] max-w-[92vw] rounded-2xl border border-line bg-surface p-3 shadow-lg">
          <p className="text-[12.5px] text-ink-2">Your own links for this connection. When a table is not in the schema, the agent tries them in this order and tells you which one it used.</p>
          <ul className="mt-2 space-y-1.5" data-testid="db-links-list">
            {mine.length === 0 && <li className="text-[12px] text-ink-3">None yet.</li>}
            {mine.map((l) => {
              const ok = d!.usable.includes(l)
              return (
                <li key={l} className="flex items-center gap-2 rounded-xl bg-sunken px-2.5 py-1.5 text-[12.5px]">
                  {ok ? <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-ok" aria-hidden /> : <AlertTriangle className="h-3.5 w-3.5 shrink-0 text-warn" aria-hidden />}
                  <span className="min-w-0 flex-1 truncate font-mono text-[12px]">{l}</span>
                  {!ok && <span className="text-[11px] text-warn">not shown by the database</span>}
                  <button type="button" aria-label={`Remove ${l}`} title={`Remove ${l}`} onClick={() => save.mutate(mine.filter((x) => x !== l))} className="grid h-8 w-8 place-items-center rounded-lg hover:bg-hover cursor-pointer"><X className="h-4 w-4" aria-hidden /></button>
                </li>)
            })}
          </ul>
          <form className="mt-2 flex items-center gap-1.5" onSubmit={(e) => { e.preventDefault(); add() }}>
            <label className="sr-only" htmlFor="db-link-input">Database link name</label>
            <input id="db-link-input" list="db-link-visible" value={draft} onChange={(e) => { setDraft(e.target.value); setErr('') }} placeholder="Link name, e.g. PEDW_READ_ONLY.WORLD" autoComplete="off" spellCheck={false}
              className="h-9 min-w-0 flex-1 rounded-lg border border-line bg-surface px-2.5 font-mono text-[12.5px]" />
            <datalist id="db-link-visible">{(d?.visible || []).filter((v) => !mine.includes(v)).map((v) => <option key={v} value={v} />)}</datalist>
            <button type="submit" aria-label="Add database link" title="Add database link" className="clay-btn inline-flex h-9 min-w-[44px] items-center justify-center gap-1 px-2.5 text-[12px] font-semibold cursor-pointer"><Plus className="h-4 w-4" aria-hidden />Add</button>
          </form>
          {d && linkChip(d.usable, d.etl_repo_link || '').note && <p className="mt-2 text-[12px] text-ink-2" data-testid="db-links-etl">Also approved: {linkChip(d.usable, d.etl_repo_link || '').note}. Change it under ETL repository.</p>}
          {err && <p role="alert" className="mt-1.5 text-[12px] text-bad">{err}</p>}
          {d && Object.keys(d.found_this_session).length > 0 && <p className="mt-2 text-[12px] text-ink-2">Found this session: {Object.entries(d.found_this_session).map(([t, l]) => `${t} via ${l}`).join('; ')}.</p>}
        </div>)}
    </div>
  )
}
