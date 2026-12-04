// "ETL repository": lineage from the Informatica PowerCenter repository for this connection, and the person's own saved lineage notes.
// Per person and connection: the repository schema, how it is reached (this connection directly, or one database link the database shows), a Test, and on / off.
// Choosing a link here approves it for the run, exactly like a link typed under Database links (the links chip counts it).
import { useEffect, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { AlertTriangle, CheckCircle2, GitBranch, Pencil, Plus, Trash2, X } from 'lucide-react'
import { toast } from 'sonner'
import { api } from '@/lib/api'
import { Switch } from '@/components/ui/core'
import { cn } from '@/lib/utils'
import { useAnalysisConnection } from './analysisSources'
import {
  canEditNote, chipState, cleanName, formError, formOf, isDirty, noteError, noteMeta, reachOptions, repoLabel, switchHint, testFor,
  type EtlForm, type EtlRepo, type EtlTest, type LineageNote,
} from './etlRepoState'

type Notes = { items: LineageNote[]; is_admin: boolean }
type Snapshot = { is_admin?: boolean; enabled: boolean; exists: boolean; built_at?: number | null; age_hours?: number | null; links?: number | null; objects?: number | null; refresh_hours: number; due?: boolean
  building?: boolean; progress?: string | null; percent?: number | null; phase?: string | null; tables_done?: number | null; tables_total?: number | null; links_so_far?: number | null
  eta_seconds?: number | null; started_by?: string | null; first_build?: boolean; last_error?: string | null; previous?: boolean; size_kb?: number; etl_repository_on: boolean; can_rebuild: boolean
  fields?: number | null; column_lineage?: string | null
  search_index?: { enabled: boolean; exists: boolean; built_at?: number | null; tables?: number | null; columns?: number | null; method?: string | null; size_kb?: number } | null }

type ViewFile = { report_id: string; url: string; title: string; objects: number; links: number; source?: string | null }

/** The interactive lineage page for one table, built on the server by code (no model call) and downloaded as a single file. */
function LineageViewMaker({ connection }: { connection: string }) {
  const [table, setTable] = useState('')
  const [direction, setDirection] = useState<'both' | 'upstream' | 'downstream'>('both')
  const make = useMutation({
    mutationFn: () => api<ViewFile>('/copilot/lineage-view', { body: { table: table.trim(), direction, connection: connection || null } }),
    onSuccess: (d) => { toast.success(`${d.title}: ${d.objects} objects, ${d.links} links`, { description: d.source ? `Read from the ${d.source}. The file is downloading.` : 'The file is downloading.' }); window.location.assign(d.url) },
    onError: (e) => toast.error((e as Error).message),
  })
  return (
    <section aria-label="Lineage view" className="space-y-1.5 rounded-xl border border-line bg-sunken/40 p-3" data-testid="lineage-view-maker">
      <h3 className="text-[12.5px] font-semibold text-ink">Interactive lineage view</h3>
      <form className="flex flex-wrap items-center gap-2" onSubmit={(e) => { e.preventDefault(); if (table.trim()) make.mutate() }}>
        <input value={table} onChange={(e) => setTable(e.target.value.toUpperCase())} aria-label="Table name" placeholder="TABLE_NAME" spellCheck={false}
          className="h-9 min-w-0 flex-1 rounded-lg border border-line bg-surface px-2.5 font-mono text-[12.5px] text-ink placeholder:text-ink-3 focus:outline-none focus-visible:ring-2 focus-visible:ring-brand-500/40" />
        <select value={direction} onChange={(e) => setDirection(e.target.value as typeof direction)} aria-label="Direction" className="h-9 rounded-lg border border-line bg-surface px-2 text-[12.5px] text-ink">
          <option value="both">Both ways</option><option value="upstream">Upstream</option><option value="downstream">Downstream</option></select>
        <button type="submit" disabled={!table.trim() || make.isPending} data-testid="lineage-view-make"
          className="inline-flex h-9 min-w-[44px] items-center justify-center rounded-lg border border-line bg-surface px-3 text-[12.5px] font-semibold text-ink-2 hover:border-line-strong cursor-pointer disabled:cursor-not-allowed disabled:opacity-60">{make.isPending ? 'Building…' : 'Download view'}</button>
      </form>
      <p className="text-[12px] text-ink-3">One file that opens in any browser: animated links, light and dark mode, click an object to light up everything that feeds it and everything it feeds, with column definitions. Built without the AI engine, so it uses no tokens.</p>
    </section>
  )
}

/** The stored copy of the repository's lineage: answers come from it in milliseconds; it is rebuilt on a schedule, in the background. */
function StoredLineage({ connection, open }: { connection: string }  & { open: boolean }) {
  const qc = useQueryClient()
  const key = ['so-lineage-snapshot', connection || '']
  const q = useQuery({ queryKey: key, queryFn: () => api<Snapshot>('/copilot/lineage-snapshot', { query: { connection: connection || '' } }), enabled: open, staleTime: 15_000,
    refetchInterval: (x) => ((x.state.data as Snapshot | undefined)?.building ? 4000 : false) })
  const rebuild = useMutation({ mutationFn: () => api<Snapshot>('/copilot/lineage-snapshot/rebuild', { method: 'POST', query: { connection: connection || '' } }),
    onSuccess: (d) => { qc.setQueryData(key, d); toast.success('Rebuilding the stored lineage in the background') }, onError: (e) => toast.error((e as Error).message) })
  const d = q.data
  if (!d || !d.enabled || !d.etl_repository_on) return null
  if (!d.is_admin) {                                                     // not an administrator: only how old the lineage is; the rebuild is not theirs to watch
    if (!d.exists || !d.built_at) return null
    return <p className="text-[12px] text-ink-3" data-testid="lineage-snapshot-date">Lineage is answered from a stored copy read {new Date(d.built_at * 1000).toLocaleString(undefined, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' })}.</p>
  }
  const when = d.built_at ? new Date(d.built_at * 1000).toLocaleString(undefined, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' }) : ''
  const every = d.refresh_hours >= 48 ? `every ${Math.round(d.refresh_hours / 24)} days` : `every ${Math.round(d.refresh_hours)} hours`
  return (
    <section aria-label="Stored lineage" className="space-y-1.5 rounded-xl border border-line bg-sunken/40 p-3" data-testid="lineage-snapshot">
      <div className="flex items-center gap-2"><h3 className="text-[12.5px] font-semibold text-ink">Stored lineage</h3>
        {d.building ? <span className="text-[12px] font-medium text-warn">Rebuilding…</span> : d.exists ? <span className={cn('text-[12px] font-medium', d.due ? 'text-warn' : 'text-ok')}>{d.due ? 'Due for a refresh' : 'Up to date'}</span> : <span className="text-[12px] font-medium text-ink-3">Not built yet</span>}
        {d.can_rebuild && <button type="button" onClick={() => rebuild.mutate()} disabled={d.building || rebuild.isPending}
          className="ml-auto inline-flex h-8 min-w-[44px] items-center justify-center rounded-lg border border-line bg-surface px-2.5 text-[12px] font-semibold text-ink-2 hover:border-line-strong cursor-pointer disabled:cursor-not-allowed disabled:opacity-60">Rebuild now</button>}
      </div>
      <p className="text-[12px] text-ink-2">{d.exists ? `${(d.links ?? 0).toLocaleString()} links between ${(d.objects ?? 0).toLocaleString()} objects, read ${when}. ` : 'Lineage is read from the repository for each question until the first copy is built. '}
        Refreshed {every}, in the background{d.exists ? `; the previous copy is kept${d.previous ? '' : ' from the next refresh on'}` : ''}. Kept in Spectrum's own data folder ({(d.size_kb ?? 0).toLocaleString()} KB), never in the database.</p>
      {d.exists && d.column_lineage && <p className="text-[12px] text-ink-2" data-testid="lineage-snapshot-columns">
        {d.column_lineage === 'on' ? `Column lineage: ${(d.fields ?? 0).toLocaleString()} field-to-field links stored.` : `Column lineage: ${d.column_lineage}`}</p>}
      {d.search_index && d.search_index.enabled && <p className="text-[12px] text-ink-2" data-testid="search-index-status">
        {d.search_index.exists ? `Search by meaning: ${(d.search_index.tables ?? 0).toLocaleString()} tables and ${(d.search_index.columns ?? 0).toLocaleString()} columns indexed (${(d.search_index.size_kb ?? 0).toLocaleString()} KB), using ${d.search_index.method ?? 'word match'}.`
          : 'Search by meaning: the index is built the first time the agent searches the catalog in plain words.'}</p>}
      {d.building && (
        <div className="space-y-1" data-testid="lineage-snapshot-progress">
          <div className="flex items-center gap-2">
            <div className="h-2 flex-1 overflow-hidden rounded-full bg-line" role="progressbar" aria-label="Lineage snapshot rebuild" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(d.percent ?? 0)}>
              <div className="h-full rounded-full bg-brand-600 transition-[width] duration-500" style={{ width: `${Math.max(d.phase === 'reading' ? 2 : 0, Math.min(100, d.percent ?? 0))}%` }} /></div>
            <span className="w-12 shrink-0 text-right text-[12px] font-semibold tabular text-ink">{d.phase === 'reading' || d.phase === 'saving' ? `${Math.round(d.percent ?? 0)}%` : '…'}</span>
          </div>
          <p role="status" className="text-[12px] text-ink-3">
            {d.phase === 'reading' ? `${(d.tables_done ?? 0).toLocaleString()} of ${(d.tables_total ?? 0).toLocaleString()} tables read, ${(d.links_so_far ?? 0).toLocaleString()} links so far` : d.progress || 'Starting'}
            {d.eta_seconds != null && d.eta_seconds > 0 ? ` · about ${d.eta_seconds >= 90 ? `${Math.round(d.eta_seconds / 60)} min` : `${d.eta_seconds} s`} left` : ''}
            {d.started_by ? ` · started by ${d.started_by}` : ''}
          </p>
          <p className="text-[12px] text-ink-3">{d.first_build ? 'This is the first copy. Lineage questions asked meanwhile are answered from the repository directly, as before.' : 'Lineage questions asked meanwhile are answered from the copy already in use.'}</p>
        </div>)}
      {d.last_error && !d.building && <p role="alert" className="text-[12px] text-bad">The last rebuild did not finish: {d.last_error} {d.exists ? 'The earlier copy is still in use.' : ''}</p>}
    </section>
  )
}
const TONE = { ok: 'text-ok', warn: 'text-warn', bad: 'text-bad', muted: 'text-ink-3' } as const

export function EtlRepo() {
  const { connection } = useAnalysisConnection()
  const qc = useQueryClient()
  const key = ['so-etl-repo', connection || '']
  const notesKey = ['so-lineage-notes', connection || '']
  const q = useQuery({ queryKey: key, queryFn: () => api<EtlRepo>('/copilot/etl-repo', { query: { connection: connection || '' } }), staleTime: 60_000 })
  const [open, setOpen] = useState(false)
  const notes = useQuery({ queryKey: notesKey, queryFn: () => api<Notes>('/copilot/lineage-notes', { query: { connection: connection || '' } }), enabled: open, staleTime: 30_000 })
  const [form, setForm] = useState<EtlForm>(formOf(null))
  const [tested, setTested] = useState<{ schema: string; link: string; result: EtlTest } | null>(null)
  const [err, setErr] = useState('')
  const [draft, setDraft] = useState('')
  const [scope, setScope] = useState<'me' | 'team'>('me')
  const [editing, setEditing] = useState<{ id: string; text: string } | null>(null)
  const box = useRef<HTMLDivElement>(null)
  useEffect(() => { if (q.data) { setForm(formOf(q.data)); setTested(null); setErr('') } }, [q.data])
  useEffect(() => {
    if (!open) return
    const off = (e: MouseEvent) => { if (box.current && !box.current.contains(e.target as Node)) setOpen(false) }
    const esc = (e: KeyboardEvent) => { if (e.key === 'Escape') setOpen(false) }
    document.addEventListener('mousedown', off); document.addEventListener('keydown', esc)
    return () => { document.removeEventListener('mousedown', off); document.removeEventListener('keydown', esc) }
  }, [open])
  const body = (f: EtlForm) => ({ connection: connection || null, schema: cleanName(f.schema), link: cleanName(f.link), enabled: f.enabled })
  const save = useMutation({
    mutationFn: (f: EtlForm) => api<EtlRepo>('/copilot/etl-repo', { method: 'PUT', body: body(f) }),
    onSuccess: (d) => { qc.setQueryData(key, d); qc.invalidateQueries({ queryKey: ['so-db-links', connection || ''] }); setErr(''); toast.success(d.enabled ? `ETL repository lineage is on (${d.label})` : 'ETL repository lineage is off') },
    onError: (e) => { setErr((e as Error).message) },
  })
  const test = useMutation({
    mutationFn: (f: EtlForm) => api<EtlTest>('/copilot/etl-repo/test', { method: 'POST', body: body(f) }),
    onSuccess: (d, f) => setTested({ schema: cleanName(f.schema), link: cleanName(f.link), result: d }),
    onError: (e, f) => setTested({ schema: cleanName(f.schema), link: cleanName(f.link), result: { ok: false, error: (e as Error).message } }),
  })
  const noteDone = { onSuccess: (d: Notes) => { qc.setQueryData(notesKey, d); setErr('') }, onError: (e: unknown) => { setErr((e as Error).message) } }
  const addNote = useMutation({ mutationFn: (v: { text: string; scope: string }) => api<Notes>('/copilot/lineage-notes', { method: 'POST', body: { connection: connection || null, ...v } }), ...noteDone })
  const editNote = useMutation({ mutationFn: (v: { id: string; text?: string; scope?: string }) => api<Notes>(`/copilot/lineage-notes/${encodeURIComponent(v.id)}`, { method: 'PUT', body: { connection: connection || null, text: v.text, scope: v.scope } }), ...noteDone })
  const dropNote = useMutation({ mutationFn: (id: string) => api<Notes>(`/copilot/lineage-notes/${encodeURIComponent(id)}`, { method: 'DELETE', query: { connection: connection || '' } }), ...noteDone })

  const d = q.data
  const visible = d?.visible_links || []
  const chip = chipState(d)
  const problem = formError(form, visible)
  const result = testFor(form, tested)
  const hint = switchHint(form, result)
  const submitNote = () => {
    const e = noteError(draft)
    if (e) { setErr(e); return }
    addNote.mutate({ text: draft.trim(), scope }, { onSuccess: () => setDraft('') })
  }
  return (
    <div ref={box} className="relative" data-testid="etl-repo">
      <button type="button" onClick={() => setOpen(!open)} aria-expanded={open} aria-haspopup="dialog" title={chip.title}
        className="inline-flex h-8 min-w-[44px] items-center gap-1.5 rounded-lg border border-line bg-surface px-2.5 text-[12.5px] font-semibold text-ink-2 hover:border-line-strong cursor-pointer">
        <GitBranch className="h-3.5 w-3.5" aria-hidden />ETL repository
        {chip.badge && <span className={cn('rounded-full px-1.5 text-[11px]', chip.on ? 'bg-brand-50 text-ink' : 'bg-sunken text-ink-3')} data-testid="etl-repo-badge">{chip.badge}</span>}
      </button>
      {open && (
        <div role="dialog" aria-label="ETL repository lineage" className="absolute left-0 top-full z-50 mt-1.5 max-h-[80vh] w-[400px] max-w-[94vw] overflow-y-auto rounded-2xl border border-line bg-surface p-3 shadow-lg">
          <p className="pr-8 text-[12.5px] text-ink-2">Let the agent trace upstream and downstream through the Informatica PowerCenter repository: workflows, sessions, mappings, their sources and targets. Read-only; connection and user tables are never read.</p>
          <form className="mt-2.5 space-y-2.5" onSubmit={(e) => { e.preventDefault(); if (!problem) save.mutate(form) }}>
            <div>
              <label htmlFor="etl-repo-schema" className="block text-[12px] font-semibold text-ink-2">Repository schema</label>
              <input id="etl-repo-schema" value={form.schema} onChange={(e) => { setForm({ ...form, schema: e.target.value }); setErr('') }} placeholder="INFAREP" autoComplete="off" spellCheck={false}
                className="mt-1 h-9 w-full rounded-lg border border-line bg-surface px-2.5 font-mono text-[12.5px]" />
            </div>
            <div>
              <label htmlFor="etl-repo-reach" className="block text-[12px] font-semibold text-ink-2">Reach it through</label>
              <select id="etl-repo-reach" value={cleanName(form.link)} onChange={(e) => { setForm({ ...form, link: e.target.value }); setErr('') }}
                className="mt-1 h-9 w-full rounded-lg border border-line bg-surface px-2 text-[12.5px]">
                {reachOptions(visible, form.link).map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
              </select>
              {cleanName(form.link) && <p className="mt-1 text-[11.5px] text-ink-3">Choosing a link here approves it for the agent on this connection; it shows under Database links.</p>}
            </div>
            <div className="flex items-center gap-2">
              <button type="button" disabled={!!problem || test.isPending} onClick={() => test.mutate(form)} data-testid="etl-repo-test"
                className="inline-flex h-9 min-w-[44px] items-center justify-center rounded-lg border border-line bg-surface px-3 text-[12.5px] font-semibold text-ink-2 hover:border-line-strong cursor-pointer disabled:cursor-not-allowed disabled:opacity-60">
                {test.isPending ? 'Testing…' : 'Test'}
              </button>
              <span className="min-w-0 flex-1 truncate font-mono text-[11.5px] text-ink-3" title={repoLabel(form)}>{repoLabel(form)}</span>
            </div>
            {result && (
              <p role="status" className={cn('flex items-start gap-1.5 text-[12px]', result.ok ? 'text-ok' : 'text-bad')} data-testid="etl-repo-test-result">
                {result.ok ? <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden /> : <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden />}
                <span>{result.ok ? result.message || 'Connected.' : result.error || 'The test failed.'}</span>
              </p>)}
            <div>
              <Switch checked={form.enabled} onChange={(v) => setForm({ ...form, enabled: v })} label="Use the ETL repository for lineage" />
              <p className={cn('mt-1 text-[11.5px]', TONE[hint.tone])} data-testid="etl-repo-hint">{hint.text}</p>
              {q.data?.auto && q.data.auto_message && (
                <p className="mt-1 text-[11.5px] text-ink-2" data-testid="etl-repo-auto">{q.data.auto_message} Saving this form replaces the automatic choice.</p>)}
            </div>
            {(problem || err) && <p role="alert" className="text-[12px] text-bad">{problem || err}</p>}
            {form.enabled && <LineageViewMaker connection={connection || ''} />}
            <StoredLineage connection={connection || ''} open={open} />
            <button type="submit" disabled={!!problem || save.isPending || !isDirty(form, d)} className="clay-btn inline-flex h-9 min-w-[44px] items-center justify-center px-3 text-[12.5px] font-semibold cursor-pointer disabled:cursor-not-allowed disabled:opacity-60">
              {save.isPending ? 'Saving…' : 'Save'}
            </button>
          </form>

          <div className="mt-3 border-t border-line pt-3" data-testid="lineage-notes">
            <h3 className="text-[12.5px] font-semibold text-ink">Your lineage notes</h3>
            <p className="mt-0.5 text-[12px] text-ink-2">What the repository cannot know: loads by scripts, files, other tools. The agent uses these with the repository and says where each link came from. Kept in Spectrum, never in the database.</p>
            <ul className="mt-2 space-y-1.5">
              {notes.data?.items.length === 0 && <li className="text-[12px] text-ink-3">None yet.</li>}
              {(notes.data?.items || []).map((n) => {
                const mayEdit = canEditNote(n, !!notes.data?.is_admin)
                const isEditing = editing?.id === n.id
                return (
                  <li key={n.id} className="rounded-xl bg-sunken px-2.5 py-2 text-[12.5px]">
                    {isEditing
                      ? <textarea aria-label="Edit lineage note" value={editing.text} onChange={(e) => setEditing({ id: n.id, text: e.target.value })} rows={3} className="w-full rounded-lg border border-line bg-surface p-2 font-mono text-[12px]" />
                      : <p className="whitespace-pre-wrap break-words font-mono text-[12px] text-ink">{n.text}</p>}
                    <p className="mt-1 text-[11px] text-ink-3">{noteMeta(n)}</p>
                    {n.unparsed.length > 0 && <p className="mt-1 text-[11px] text-warn">Not read as lineage: {n.unparsed.slice(0, 3).join(' · ')}</p>}
                    {mayEdit && (
                      <div className="mt-1 flex flex-wrap items-center gap-1">
                        {isEditing
                          ? <>
                            <button type="button" onClick={() => { const e = noteError(editing.text); if (e) { setErr(e); return } editNote.mutate({ id: n.id, text: editing.text.trim() }, { onSuccess: () => setEditing(null) }) }} className="h-8 rounded-lg border border-line bg-surface px-2.5 text-[12px] font-semibold cursor-pointer">Save note</button>
                            <button type="button" onClick={() => setEditing(null)} className="h-8 rounded-lg px-2.5 text-[12px] text-ink-2 hover:bg-hover cursor-pointer">Cancel</button>
                          </>
                          : <>
                            <button type="button" aria-label="Edit note" title="Edit note" onClick={() => setEditing({ id: n.id, text: n.text })} className="grid h-8 w-8 place-items-center rounded-lg hover:bg-hover cursor-pointer"><Pencil className="h-3.5 w-3.5" aria-hidden /></button>
                            <button type="button" aria-label="Delete note" title="Delete note" onClick={() => dropNote.mutate(n.id)} className="grid h-8 w-8 place-items-center rounded-lg hover:bg-hover cursor-pointer"><Trash2 className="h-3.5 w-3.5" aria-hidden /></button>
                            <button type="button" onClick={() => editNote.mutate({ id: n.id, scope: n.scope === 'team' ? 'me' : 'team' })} className="h-8 rounded-lg px-2 text-[11.5px] text-ink-2 hover:bg-hover cursor-pointer">{n.scope === 'team' ? 'Make it only mine' : 'Share with the team'}</button>
                          </>}
                      </div>)}
                  </li>)
              })}
            </ul>
            <form className="mt-2 space-y-1.5" onSubmit={(e) => { e.preventDefault(); submitNote() }}>
              <label className="sr-only" htmlFor="lineage-note-input">New lineage note</label>
              <textarea id="lineage-note-input" value={draft} onChange={(e) => { setDraft(e.target.value); setErr('') }} rows={3} spellCheck={false}
                placeholder={'One link per line, for example:\nSTG_ORDERS -> ORDER_FACT via job load_orders\nCUSTOMER_DIM is also loaded by the nightly job cust_load from S3 file customers.csv'}
                className="w-full rounded-lg border border-line bg-surface p-2 font-mono text-[12px]" />
              <div className="flex items-center gap-1.5">
                <label className="sr-only" htmlFor="lineage-note-scope">Who can use this note</label>
                <select id="lineage-note-scope" value={scope} onChange={(e) => setScope(e.target.value as 'me' | 'team')} className="h-9 min-w-0 flex-1 rounded-lg border border-line bg-surface px-2 text-[12.5px]">
                  <option value="me">Only me</option>
                  <option value="team">The team on this connection</option>
                </select>
                <button type="submit" disabled={addNote.isPending} aria-label="Add lineage note" className="clay-btn inline-flex h-9 min-w-[44px] items-center justify-center gap-1 px-2.5 text-[12px] font-semibold cursor-pointer"><Plus className="h-4 w-4" aria-hidden />Add</button>
              </div>
            </form>
          </div>
          <button type="button" aria-label="Close" title="Close" onClick={() => setOpen(false)} className="absolute right-2 top-2 grid h-8 w-8 place-items-center rounded-lg hover:bg-hover cursor-pointer"><X className="h-4 w-4" aria-hidden /></button>
        </div>)}
    </div>
  )
}
