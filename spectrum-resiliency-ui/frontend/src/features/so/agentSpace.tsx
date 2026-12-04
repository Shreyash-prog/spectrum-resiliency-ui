// The Insight Agent's own space: `/` intents and @-mentions in the composer, Summary / Detailed depth, follow-up buttons with their cost,
// the left library (reports, saved queries, customize) and the right panel (scope, run log, meters, connectors, open items).
import { useEffect, useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { AlertCircle, BookMarked, ChevronDown, ChevronUp, Download, FileText, Gauge, ListChecks, Settings2, Trash2, Copy, Pencil } from 'lucide-react'
import { toast } from 'sonner'
import { api } from '@/lib/api'
import { useEnv } from '@/lib/env'
import { cn, copyText } from '@/lib/utils'
import { queriesOf, type EvQuery, type EvStep } from './evidence'
import { schemasLabel, shortConnName, useAnalysisConnection, useClaudeBudget, useJiraStatus } from './analysisSources'
import { countTrust, parseTrust } from './trust'
import { CODE_SLASH } from './intents'
import { UsageMeterBlock } from './usageDetails'
import { useEngine } from './aiEngine'

// ------------------------------------------------------------------ `/` intents and @-mentions
export type Slash = { cmd: string; label: string; hint: string; prefix: string }
export const SLASH: Slash[] = [
  { cmd: '/lineage', label: 'Lineage', hint: 'Where a column or table comes from', prefix: 'Where does ' },
  { cmd: '/why', label: 'Why', hint: 'The cause of a change', prefix: 'Why did ' },
  { cmd: '/changed', label: 'What changed', hint: 'Compare with the last look', prefix: 'What changed since the last version of ' },
  { cmd: '/compare', label: 'Compare', hint: 'Two things side by side', prefix: 'Compare ' },
  { cmd: '/report', label: 'Report', hint: 'Build a document (the only intent that does)', prefix: 'Build a report on ' },
  ...CODE_SLASH.map(({ cmd, label, hint, prefix }) => ({ cmd, label, hint, prefix })),
  { cmd: '/summary', label: 'Summary depth', hint: 'Answer first, detail on request', prefix: '' },
  { cmd: '/detailed', label: 'Detailed depth', hint: 'In-depth analysis with sections, method and checks', prefix: '' },
]
/** Commands that match what the person has typed after a leading `/` (nothing once a space follows the command). */
export function slashMatches(draft: string, extra: Slash[] = []): Slash[] {
  const m = /^\/([\w-]*)$/.exec(draft)
  return m ? [...SLASH, ...extra].filter((s) => s.cmd.slice(1).startsWith(m[1].toLowerCase())) : []
}
/** The person's saved skills (and their team's) as `/slug` entries for the same menu, so a skill is picked from the chat box the way it was created. */
export type SkillRow = { slug: string; name: string; description: string; mine: boolean }
export function skillSlashItems(items: SkillRow[]): Slash[] {
  const builtin = new Set(SLASH.map((s) => s.cmd))
  return items.filter((s) => !builtin.has(`/${s.slug}`)).map((s) => ({ cmd: `/${s.slug}`, label: s.name, hint: `${s.mine ? 'Your skill' : 'Team skill'}${s.description ? ` · ${s.description.slice(0, 60)}` : ''}`, prefix: `/${s.slug} ` }))
}
export function useSkillSlash(): Slash[] {
  const { env } = useEnv()
  const q = useQuery({ queryKey: ['my-skills', env], queryFn: () => api<{ items: SkillRow[] }>('/copilot/skills/mine'), staleTime: 60_000, enabled: !!env })
  return useMemo(() => skillSlashItems(q.data?.items || []), [q.data])
}
export const MENTIONS = [{ tag: '@jira', hint: 'Look in Jira' }, { tag: '@workbook', hint: 'Use the attached workbook' }, { tag: '@database', hint: 'Query the connected database' }]
export function mentionMatches(draft: string): { tag: string; hint: string }[] {
  const m = /(?:^|\s)(@\w*)$/.exec(draft)
  return m ? MENTIONS.filter((x) => x.tag.startsWith(m[1].toLowerCase())) : []
}
export function applyMention(draft: string, tag: string): string { return draft.replace(/@\w*$/, tag + ' ') }

export function SuggestMenu({ items, onPick }: { items: { key: string; label: string; hint: string }[]; onPick: (key: string) => void }) {
  if (!items.length) return null
  return (
    <ul role="listbox" aria-label="Suggestions" data-testid="suggest-menu" className="absolute bottom-full left-3 right-3 z-30 mb-1 overflow-hidden rounded-xl border border-line bg-raised p-1 shadow-lift">
      {items.map((s) => (
        <li key={s.key} role="option" aria-selected={false}>
          <button type="button" onMouseDown={(e) => e.preventDefault()} onClick={() => onPick(s.key)} className="flex min-h-[44px] w-full items-center gap-3 rounded-lg px-3 text-left text-[13px] hover:bg-hover cursor-pointer">
            <span className="font-mono text-[12px] font-semibold text-ink">{s.key}</span><span className="text-ink">{s.label}</span><span className="ml-auto text-[12px] text-ink-3">{s.hint}</span>
          </button>
        </li>))}
    </ul>
  )
}

// ------------------------------------------------------------------ depth and settings
export type Depth = 'summary' | 'detailed'
const DEPTH_KEY = 'so_depth'
export function readDepth(fallback: Depth = 'summary'): Depth { try { const v = localStorage.getItem(DEPTH_KEY); return v === 'detailed' || v === 'summary' ? v : fallback } catch { return fallback } }
export function DepthSwitch({ value, onChange }: { value: Depth; onChange: (d: Depth) => void }) {
  return (
    <div role="radiogroup" aria-label="Answer depth" data-testid="depth-switch" className="flex rounded-full border border-line bg-sunken p-0.5 text-[12px]">
      {(['summary', 'detailed'] as Depth[]).map((d) => (
        <button key={d} type="button" role="radio" aria-checked={value === d} title={d === 'summary' ? 'Answer first, with the few numbers that matter' : 'In-depth analysis: summary, scope, a section per question, method, what was not verified, recommendations. Longer and slower.'}
          onClick={() => { onChange(d); try { localStorage.setItem(DEPTH_KEY, d) } catch { /* private mode */ } }}
          className={cn('min-h-[28px] rounded-full px-2.5 font-semibold cursor-pointer', value === d ? 'bg-[rgb(var(--fill))] text-white' : 'text-ink-2 hover:text-ink')}>{d === 'summary' ? 'Summary' : 'Detailed'}</button>))}
    </div>
  )
}
export type AgentSettings = { model_picker: boolean; default_depth: Depth; is_admin: boolean }
export function useAgentSettings() {
  return useQuery({ queryKey: ['agent-settings'], queryFn: () => api<AgentSettings>('/copilot/settings'), staleTime: 5 * 60_000 })
}

// ------------------------------------------------------------------ follow-ups
export type Followup = { label: string; question: string; est_queries: number; est_seconds: number; note: string }
/** What to do next: one compact row of chips under the answer (wraps to at most two rows, then scrolls inside itself), so the answer keeps the room. The estimate sits in the chip; the full note is the tooltip. */
export function FollowupButtons({ items, onAsk, disabled }: { items: Followup[]; onAsk: (q: string) => void; disabled?: boolean }) {
  if (!items.length) return null
  return (
    <div className="mt-2 flex max-h-[84px] flex-wrap gap-1.5 overflow-y-auto overscroll-contain pr-1" role="group" aria-label="What next" data-testid="followups">
      {items.map((f) => (
        <button key={f.label} type="button" disabled={disabled} onClick={() => onAsk(f.question)} title={`${f.label}: ${f.note}`}
          className="inline-flex min-h-[36px] max-w-full items-center gap-1.5 rounded-full border border-line bg-surface px-3 text-left text-[12.5px] font-semibold text-ink hover:border-line-strong cursor-pointer disabled:opacity-50 [@media(pointer:coarse)]:min-h-[44px]">
          <span className="truncate">{f.label}</span><span className="hidden shrink-0 truncate text-[11px] font-normal text-ink-3 sm:inline">{f.note}</span>
        </button>))}
    </div>
  )
}

// ------------------------------------------------------------------ left: reports library, saved queries, customize
type LibItem = { report_id: string; title: string; format: string; url: string; chat: string; conversation_id: number; created_at: number; version: number }
type Saved = { query_id: number; title: string; sql_text: string }
export function AgentLibrary({ onAsk, onOpenChat, onCompose }: { onAsk: (q: string) => void; onOpenChat: (id: number) => void; onCompose?: (text: string) => void }) {
  const qc = useQueryClient()
  const lib = useQuery({ queryKey: ['agent-library'], queryFn: () => api<{ items: LibItem[] }>('/copilot/library'), staleTime: 30_000 })
  const saved = useQuery({ queryKey: ['agent-saved'], queryFn: () => api<{ items: Saved[] }>('/copilot/saved-queries'), staleTime: 30_000 })
  const st = useAgentSettings()
  const [tab, setTab] = useState<'reports' | 'queries' | 'customize'>('reports')
  // the library can fold away so the chat list gets the room; the choice is remembered
  const [open, setOpen] = useState(() => { try { return localStorage.getItem('agent-lib-open') !== '0' } catch { return true } })
  const toggle = () => setOpen((v) => { try { localStorage.setItem('agent-lib-open', v ? '0' : '1') } catch { /* private window */ } return !v })
  const set = useMutation({ mutationFn: (b: Partial<AgentSettings>) => api<AgentSettings>('/copilot/settings', { method: 'PUT', body: b }), onSuccess: (d) => qc.setQueryData(['agent-settings'], d), onError: (e) => toast.error((e as Error).message) })
  const del = useMutation({ mutationFn: (id: number) => api<{ items: Saved[] }>(`/copilot/saved-queries/${id}`, { method: 'DELETE' }), onSuccess: (d) => qc.setQueryData(['agent-saved'], d) })
  const ren = useMutation({ mutationFn: (b: { id: number; title: string }) => api<{ items: Saved[] }>(`/copilot/saved-queries/${b.id}`, { method: 'PATCH', body: { title: b.title } }), onSuccess: (d) => qc.setQueryData(['agent-saved'], d), onError: () => toast.error('Could not rename') })
  const [renaming, setRenaming] = useState<number | null>(null)
  const [newName, setNewName] = useState('')
  useEffect(() => { const show = () => { setTab('queries'); setOpen(true) }; window.addEventListener('agent:open-saved', show); return () => window.removeEventListener('agent:open-saved', show) }, [])
  const tabs = [{ id: 'reports', label: 'Reports', Icon: FileText }, { id: 'queries', label: 'Saved queries', Icon: BookMarked }, { id: 'customize', label: 'Customize', Icon: Settings2 }] as const
  return (
    <section className="shrink-0 border-t border-line bg-surface" aria-label="Library" data-testid="agent-library">
      <button type="button" onClick={toggle} aria-expanded={open} aria-controls="agent-lib-body" data-testid="agent-library-toggle"
        className="flex min-h-[40px] w-full items-center justify-between gap-2 px-3 text-[12px] font-bold uppercase tracking-wide text-ink-3 hover:text-ink cursor-pointer">
        <span>Library</span><span className="inline-flex items-center gap-1 normal-case font-semibold">{open ? 'Hide' : 'Show'}{open ? <ChevronDown className="h-4 w-4" aria-hidden /> : <ChevronUp className="h-4 w-4" aria-hidden />}</span>
      </button>
      <div id="agent-lib-body" hidden={!open}>
      <div role="tablist" aria-label="Library" className="flex gap-1 px-2 pb-2">
        {tabs.map(({ id, label, Icon }) => (
          <button key={id} type="button" role="tab" aria-selected={tab === id} onClick={() => setTab(id)} title={label}
            className={cn('inline-flex min-h-[36px] flex-1 items-center justify-center gap-1 rounded-lg px-1.5 text-[11.5px] font-semibold cursor-pointer', tab === id ? 'bg-brand-50 text-ink' : 'text-ink-2 hover:bg-hover')}><Icon className="h-3.5 w-3.5" aria-hidden />{label}</button>))}
      </div>
      <div className="max-h-56 overflow-y-auto px-2 pb-3 scroll-thin" role="tabpanel">
        {tab === 'reports' && (lib.data?.items.length ? <ul className="space-y-1" data-testid="reports-library">{lib.data.items.map((r) => (
          <li key={`${r.report_id}-${r.created_at}`} className="flex items-center gap-2 rounded-lg px-2 py-1.5 text-[12.5px] hover:bg-hover">
            <button type="button" onClick={() => onOpenChat(r.conversation_id)} className="min-w-0 flex-1 truncate text-left cursor-pointer" title={`Open the chat: ${r.chat}`}>{r.title}<span className="ml-1 text-ink-3">v{r.version} · {String(r.format || '').toUpperCase()}</span></button>
            {r.url && <a href={r.url} download aria-label={`Download ${r.title}`} title="Download" className="grid h-8 w-8 place-items-center rounded-lg hover:bg-sunken"><Download className="h-4 w-4" aria-hidden /></a>}
          </li>))}</ul> : <p className="px-2 py-3 text-[12.5px] text-ink-3">No reports yet. Ask for one and it lands here.</p>)}
        {tab === 'queries' && (saved.data?.items.length ? <ul className="space-y-1" data-testid="saved-queries">{saved.data.items.map((s) => (
          <li key={s.query_id} className="flex items-center gap-2 rounded-lg px-2 py-1.5 text-[12.5px] hover:bg-hover">
            {renaming === s.query_id
              ? <form className="flex min-w-0 flex-1 items-center gap-1" onSubmit={(e) => { e.preventDefault(); if (newName.trim()) ren.mutate({ id: s.query_id, title: newName.trim() }); setRenaming(null) }}>
                  <input autoFocus aria-label={`New name for ${s.title}`} value={newName} maxLength={120} onChange={(e) => setNewName(e.target.value)} onKeyDown={(e) => { if (e.key === 'Escape') setRenaming(null) }} className="h-8 min-w-0 flex-1 rounded-lg border border-line bg-surface px-2 text-[12px] text-ink [@media(pointer:coarse)]:h-11" />
                  <button type="submit" className="rounded-lg px-2 text-[12px] font-semibold text-ink hover:bg-sunken cursor-pointer [@media(pointer:coarse)]:min-h-[44px]">Save</button></form>
              : <button type="button" className="min-w-0 flex-1 truncate text-left cursor-pointer" title={`Put in the message box: ${s.sql_text}`} data-testid="saved-query-use" onClick={() => (onCompose ? onCompose(s.sql_text) : onAsk(`Run this saved query and explain the result:\n${s.sql_text}`))}>{s.title}</button>}
            <button type="button" aria-label={`Copy the SQL of ${s.title}`} title="Copy SQL" onClick={async () => toast[(await copyText(s.sql_text)) ? 'success' : 'error']('SQL copied')} className="grid h-8 w-8 place-items-center rounded-lg hover:bg-sunken cursor-pointer [@media(pointer:coarse)]:h-11 [@media(pointer:coarse)]:w-11"><Copy className="h-4 w-4" aria-hidden /></button>
            <button type="button" aria-label={`Rename ${s.title}`} title="Rename" onClick={() => { setRenaming(s.query_id); setNewName(s.title) }} className="grid h-8 w-8 place-items-center rounded-lg hover:bg-sunken cursor-pointer [@media(pointer:coarse)]:h-11 [@media(pointer:coarse)]:w-11"><Pencil className="h-4 w-4" aria-hidden /></button>
            <button type="button" aria-label={`Delete saved query ${s.title}`} title="Delete" onClick={() => del.mutate(s.query_id)} className="grid h-8 w-8 place-items-center rounded-lg hover:bg-sunken cursor-pointer [@media(pointer:coarse)]:h-11 [@media(pointer:coarse)]:w-11"><Trash2 className="h-4 w-4" aria-hidden /></button>
          </li>))}</ul> : <p className="px-2 py-3 text-[12.5px] text-ink-3">Nothing saved. Save a query from an answer's evidence.</p>)}
        {tab === 'customize' && st.data && (
          <div className="space-y-2 px-1 py-1 text-[12.5px] text-ink-2">
            <p>Default depth for answers: <strong className="text-ink">{st.data.default_depth === 'detailed' ? 'Detailed' : 'Summary'}</strong>{st.data.is_admin && <button type="button" className="link ml-2 cursor-pointer" onClick={() => set.mutate({ default_depth: st.data!.default_depth === 'detailed' ? 'summary' : 'detailed' })}>Change</button>}</p>
            <label className="flex min-h-[44px] items-center gap-2"><input type="checkbox" checked={st.data.model_picker} disabled={!st.data.is_admin} onChange={(e) => set.mutate({ model_picker: e.target.checked })} />Let people pick the model{!st.data.is_admin && <span className="text-ink-3"> (administrator setting)</span>}</label>
          </div>)}
      </div>
      </div>
    </section>
  )
}

// ------------------------------------------------------------------ right: scope, run log, meters, connectors, open items
type PanelTurn = { tools: EvStep[]; text: string; answer?: { provenance?: EvQuery[] } | null }
export function AgentPanel({ turn }: { turn?: PanelTurn }) {
  const db = useAnalysisConnection()
  const budgetQ = useClaudeBudget()
  const budget = budgetQ.data
  const eng = useEngine().data                                            // the same answer the AI engine card at the top shows: the two must never disagree
  const jira = useJiraStatus().data
  const qc = useQueryClient()
  const links = useQuery({ queryKey: ['so-db-links', db.connection || ''], queryFn: () => api<{ usable: string[] }>('/copilot/db-links', { query: { connection: db.connection || '' } }), staleTime: 60_000 })
  const override = useMutation({ mutationFn: () => api('/copilot/budget/override', { method: 'POST', body: { hours: 24 } }), onSuccess: () => { void qc.invalidateQueries({ queryKey: ['copilot-budget'] }); toast.success('New runs allowed for 24 hours') }, onError: (e) => toast.error((e as Error).message) })
  const qs = turn ? queriesOf(turn.tools || [], turn.answer?.provenance || []) : []
  const counts = turn ? countTrust(parseTrust(turn.text || '')) : { verified: 0, inferred: 0, open: 0 }
  const open = counts.open
  const engineName = budget?.insight_engine || eng?.engine || 'claude'
  const engineOn = engineName === 'kiro' ? (budget?.kiro_available ?? eng?.kiro.connected) : (budget ? budget.claude_available || budget.claude_connected : eng?.claude.connected)
  const engineState = !budget && !eng ? 'Checking' : engineOn ? (budget && engineName !== 'kiro' && !budget.claude_available ? 'Connected, paused' : 'Connected') : 'Not connected'
  // a statement of the ETL repository reports its rows as `rows`, a data query as `row_count`; neither known: only the time it took
  const rowsOf = (q: EvQuery) => { const n = typeof q.row_count === 'number' ? q.row_count : typeof (q as any).rows === 'number' ? (q as any).rows : Array.isArray((q as any).rows) ? (q as any).rows.length : null
    return n === null ? (q.elapsed_ms ? `${(q.elapsed_ms / 1000).toFixed(1)} s` : '') : `${n.toLocaleString()} row${n === 1 ? '' : 's'}` }
  const Row = ({ k, v }: { k: string; v: string }) => <div className="flex justify-between gap-3"><dt className="text-ink-3">{k}</dt><dd className="min-w-0 truncate text-right font-medium text-ink">{v}</dd></div>
  return (
    <aside className="hidden min-h-0 flex-col gap-4 overflow-y-auto border-l border-line p-3 text-[12.5px] scroll-thin xl:flex" aria-label="Run details" data-testid="agent-panel">
      <section aria-label="Scope"><h2 className="mb-1.5 text-[11.5px] font-bold uppercase tracking-wide text-ink-3">Scope</h2>
        <dl className="space-y-1"><Row k="Database" v={db.current ? shortConnName(db.current) : 'Default'} /><Row k="Schemas" v={schemasLabel(db.current) || 'default'} /><Row k="Database links" v={links.data?.usable.length ? links.data.usable.join(', ') : 'none'} /></dl></section>
      <section aria-label="Run log"><h2 className="mb-1.5 text-[11.5px] font-bold uppercase tracking-wide text-ink-3">Run log</h2>
        {qs.length ? <ul className="space-y-1" data-testid="panel-run-log">{qs.slice(-8).map((q) => <li key={q.query_id} className="flex justify-between gap-2"><span className="truncate">{q.purpose || q.query_id}</span><span className="shrink-0 tabular text-ink-3">{rowsOf(q)}</span></li>)}</ul> : <p className="text-ink-3">No query yet in this chat.</p>}</section>
      <section aria-label="Meters"><h2 className="mb-1.5 flex items-center gap-1 text-[11.5px] font-bold uppercase tracking-wide text-ink-3"><Gauge className="h-3.5 w-3.5" aria-hidden />Meters</h2>
        {/* the meter reads usage itself; the allowance status is a second request, and when that one fails the panel says so instead of "Not connected" */}
        <UsageMeterBlock />
        {budget?.blocked && budget.insight_engine !== 'kiro' && budget.can_change && <div className="mt-1.5 text-bad"><button type="button" onClick={() => override.mutate()} className="link cursor-pointer font-semibold">Allow for 24 h</button></div>}
        {!budget && budgetQ.isError && <p className="mt-1.5 text-warn" data-testid="panel-budget-error">The allowance status could not be read: {(budgetQ.error as Error)?.message || 'no answer'}.</p>}</section>
      <section aria-label="Connectors"><h2 className="mb-1.5 text-[11.5px] font-bold uppercase tracking-wide text-ink-3">Connectors</h2>
        <dl className="space-y-1"><Row k={engineName === 'kiro' ? 'Kiro' : 'Claude'} v={engineState} /><Row k="Jira" v={jira ? (jira.connected ? 'Connected' : 'Not connected') : 'Checking'} /></dl></section>
      <section aria-label="Open items"><h2 className="mb-1.5 flex items-center gap-1 text-[11.5px] font-bold uppercase tracking-wide text-ink-3"><ListChecks className="h-3.5 w-3.5" aria-hidden />Open items</h2>
        {open > 0 ? <p className="flex items-start gap-1.5 text-warn"><AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden />{open} finding{open > 1 ? 's' : ''} not measured yet. Filter the answer by Open to see {open > 1 ? 'them' : 'it'}.</p> : <p className="text-ink-3">Nothing open.</p>}</section>
    </aside>
  )
}
