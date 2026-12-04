// What was checked, in what order, and with which queries: the record behind an answer. Tokens and cost are not the headline: they sit in "Run details".
import { useState } from 'react'
import { AlertCircle, AlertTriangle, CheckCircle2, ChevronDown, ChevronRight, Database, Loader2, RefreshCw } from 'lucide-react'
import { cn } from '@/lib/utils'
import { fmtN } from './common'
import { QueryActions, useSaveQuery, useSavedQueries } from './QueryActions'
import { unsaved } from './savedQueries'
import { toast } from 'sonner'

export type EvQuery = { query_id: string; sql: string; row_count: number; total?: number | null; elapsed_ms: number; env?: string; source?: string; tables?: string[]; retrieved_at?: number; purpose?: string; truncated?: boolean }
export type EvStep = { id: string; name: string; purpose: string; detail?: string; ok?: boolean; ms?: number; error?: string; summary?: string; query?: EvQuery | null }

const SNAP_COL = '(?:snapshot_dt|snapshot_date|as_of_dt|activity_as_of_dt|business_dt|time_key|load_dt)'

/** The query with its subqueries cut out, so a predicate on the outermost statement is not confused with one inside a subquery on another table. */
export function topLevel(sql: string): string {
  let t = sql || '', prev = ''
  while (t !== prev) { prev = t; t = t.replace(/\(([^()]*)\)/g, (m, inner) => (/\bselect\b/i.test(inner) ? ' ' : m)) }
  return t
}

/** A step label a person can read. A label that looks like JSON, markup or code, or is very long, is replaced by a short plain form (the tool's name in words). */
export function stepLabel(purpose: string, name = ''): string {
  const raw = String(purpose || '').replace(/<[^>]*>/g, ' ').replace(/\s+/g, ' ').trim()
  const bad = !raw || /^[[{]/.test(raw) || /<!doctype|<html/i.test(String(purpose)) || /function\s*\(|=>\s*\{/.test(raw) || /\[\s*\{|\{\s*"|":\s*["{[\d]/.test(raw) || raw.length > 160
  const nice = (name || 'step').replace(/_/g, ' ').trim().replace(/^./, (c) => c.toUpperCase())
  if (!bad) return raw.length > 110 ? `${raw.slice(0, 107).trimEnd()}…` : raw
  const head = raw.split(/[:,{[<]/)[0].trim()
  return head && head.length <= 60 && !/[[{<]/.test(head) ? head.replace(/^./, (c) => c.toUpperCase()) : nice
}

const DOC_STEPS = /^(update|build|create|plan|propose|get|add|write|set|restyle|remove|render|cite)[_ ](document|report|file|chart|section|table|diagram|image|code|kpis|block|theme|visual|dashboard)/i
/** True when the steps only built or edited a document (no data was read): the message under 'Queries run' says so. */
export const onlyDocumentSteps = (steps: EvStep[]): boolean => steps.length > 0 && steps.every((s) => DOC_STEPS.test(s.name || '') || DOC_STEPS.test(s.purpose || ''))

/** The snapshot date a query read, when its outermost WHERE pins one: snapshot_dt = DATE '2026-11-03', time_key = '2026-11-03', or a numeric time_key = 20261103. */
export function snapshotOf(sql: string): string | null {
  const t = topLevel(sql)
  const iso = new RegExp(`${SNAP_COL}\\s*=\\s*(?:date\\s*)?'(\\d{4}-\\d{2}-\\d{2})'`, 'i').exec(t)
  if (iso) return iso[1]
  const num = new RegExp(`${SNAP_COL}\\s*=\\s*'?(\\d{4})(\\d{2})(\\d{2})'?(?!\\d)`, 'i').exec(t)
  return num ? `${num[1]}-${num[2]}-${num[3]}` : null
}

/** What to call the source of a query: the environment it really read (q.env), not a guess from the connection label. */
export const isJiraQuery = (q: { query_id?: string; source?: string }) => /^J-/.test(q.query_id || '') || /^jira\b/i.test(q.source || '')

export function sourceLabel(q: { env?: string; source?: string; query_id?: string }): string {
  if (isJiraQuery(q)) return 'Jira'
  const env = (q.env || '').toUpperCase()
  const src = (q.source || '').replace(/^Oracle \(live\)\s*/i, '').replace(/^[:\-\s]+/, '')
  return env ? (src ? `${env} · ${src}` : env) : (src || 'live')
}

/** One list of queries from everything that streamed (the steps) and the answer's own record, without duplicates. */
export function queriesOf(steps: EvStep[], provenance: EvQuery[] = []): EvQuery[] {
  const seen = new Map<string, EvQuery>()
  for (const p of provenance) if (p?.query_id) seen.set(p.query_id, p)
  for (const s of steps) if (s.query?.query_id) seen.set(s.query.query_id, { ...seen.get(s.query.query_id), ...s.query, purpose: s.query.purpose || s.purpose })
  return [...seen.values()]
}

export function QueryRow({ q }: { q: EvQuery }) {
  const [open, setOpen] = useState(false)
  const jira = isJiraQuery(q)
  const snap = jira ? null : snapshotOf(q.sql)
  const vias = [...new Set((q.tables || []).filter((t) => t.includes('@')).map((t) => t.split('@')[1]))]
  return (
    <li className="rounded-xl border border-line/80 bg-surface" data-testid="evidence-query">
      <button onClick={() => setOpen(!open)} aria-expanded={open} aria-label={`${open ? 'Hide' : 'Show'} the query ${q.query_id}`} className="flex w-full flex-wrap items-center gap-x-2.5 gap-y-1 px-3 py-2 text-left cursor-pointer">
        {open ? <ChevronDown className="h-4 w-4 text-ink-3" aria-hidden /> : <ChevronRight className="h-4 w-4 text-ink-3" aria-hidden />}
        <span className="font-mono text-[11.5px] font-semibold text-ink-2">{q.query_id}</span>
        <span className="min-w-0 flex-1 truncate text-[12.5px] text-ink">{q.purpose || 'Query'}</span>
        <span className="text-[11.5px] tabular text-ink-3">{jira ? (q.total != null && q.total > q.row_count ? `${fmtN(q.row_count)} of ${fmtN(q.total)} issues` : `${fmtN(q.row_count)} issues`) : `${fmtN(q.row_count)} rows`} · {q.elapsed_ms >= 1000 ? `${(q.elapsed_ms / 1000).toFixed(1)} s` : `${q.elapsed_ms} ms`}</span>
        {vias.map((v) => <span key={v} data-glow="info" data-testid="evidence-link" className="px-2 py-0.5 text-[11px]">via {v}</span>)}
        {snap && <span data-glow="info" className="px-2 py-0.5 text-[11px]">snapshot {snap}</span>}
        <span className="rounded-full bg-sunken px-2 py-0.5 text-[11px] text-ink-2">{sourceLabel(q)}</span>
      </button>
      <div className="px-3 pb-2"><QueryActions sql={q.sql} purpose={q.purpose} queryId={q.query_id} jira={jira} /></div>
      {open && (
        <div className="border-t border-line/70 px-3 py-2">
          <pre className="max-h-64 overflow-auto whitespace-pre-wrap break-words rounded-lg bg-sunken p-2.5 font-mono text-[11.5px] leading-relaxed text-ink-2">{q.sql}</pre>
          <p className="mt-1.5 text-[11.5px] text-ink-3">{!jira && q.tables?.length ? `Tables: ${q.tables.join(', ')}. ` : ''}{q.truncated ? (jira ? 'Only the first page of matches was read; narrow the JQL or page through the rest. ' : 'The result was capped; figures come from the capped rows. ') : ''}{q.retrieved_at ? `Read at ${new Date(q.retrieved_at * 1000).toLocaleString()}.` : ''}</p>
        </div>)}
    </li>
  )
}

type Engine = { used?: string; model?: string; mode?: unknown; cost_usd?: number; tokens?: Record<string, number | undefined>; reason?: string }
type Props = { steps: EvStep[]; provenance?: EvQuery[]; answer?: { engine?: Engine; data_source?: string; assumptions?: string[]; uncertainty?: string[] } | null; onAsk?: (q: string) => void; streaming?: boolean; builtFile?: boolean; noticeCodes?: string[] }

/** What the 'ran no new queries' warning and the Re-verify button may say about a turn: nothing for a turn that asked a question or cost nothing, a neutral line for a document built from the earlier analysis, the warning only for a Deep answer that makes new data claims. */
export function deepNotice(i: { streaming?: boolean; used?: string; mode: string; queries: number; cost?: number; builtFile?: boolean; codes?: string[] }): 'none' | 'warn' | 'built' {
  if (i.streaming || i.used !== 'claude' || i.queries > 0) return 'none'
  if (i.codes?.includes('built_from_earlier') || (i.builtFile && i.queries === 0)) return 'built'
  if (!(Number(i.cost) > 0)) return 'none'
  return i.mode.toLowerCase() === 'deep' ? 'warn' : 'none'
}

/** "Learn" / "On" / "Off", and what it saved: an answer reused from memory cost no tokens. */
function memoryLabel(e: { memory?: string; used?: string; saved_tokens?: number }): string | undefined {
  if (!e.memory) return undefined
  const name = e.memory === 'learn' ? 'Learn' : e.memory === 'use' ? 'On' : 'Off'
  if (e.used !== 'reused') return name
  return e.saved_tokens ? `${name} (answer reused: 0 tokens spent, about ${e.saved_tokens.toLocaleString()} saved)` : `${name} (answer reused: 0 tokens)`
}

export function EvidencePanel({ steps, provenance, answer, onAsk, streaming, builtFile, noticeCodes }: Props) {
  const [open, setOpen] = useState(false)
  const [details, setDetails] = useState(false)
  const qs = queriesOf(steps, provenance)
  const savedQ = useSavedQueries(), saveQ = useSaveQuery()
  const saveAll = async () => { const todo = unsaved(qs.filter((q) => !isJiraQuery(q)), savedQ.data?.items); let n = 0; for (const q of todo) { try { await saveQ.mutateAsync({ title: (q.purpose || `Query ${q.query_id}`).slice(0, 120), sql: q.sql }); n++ } catch { /* the guard refused this one */ } } toast[n ? 'success' : 'error'](n ? `Saved ${n} ${n === 1 ? 'query' : 'queries'}` : 'Nothing could be saved') }
  const reused = steps.filter((s) => /cached|reused|from memory/i.test(`${s.summary || ''}`)).length
  const e = answer?.engine
  const modeName = typeof e?.mode === 'object' && e.mode ? String((e.mode as { mode?: string }).mode || '') : String(e?.mode || '')
  const kind = deepNotice({ streaming, used: e?.used, mode: modeName, queries: qs.length, cost: e?.cost_usd ?? Object.values(e?.tokens || {}).reduce<number>((n, x) => n + (x || 0), 0), builtFile, codes: noticeCodes })
  const rows: [string, unknown][] = e ? [['Engine', e.used], ['Model', e.model], ['Mode', modeName], ['Memory', memoryLabel(e)], ['Input tokens', e.tokens?.input_tokens], ['Output tokens', e.tokens?.output_tokens],
    ['Cache write', e.tokens?.cache_creation_input_tokens], ['Cache read', e.tokens?.cache_read_input_tokens], ['Total tokens', (e.tokens?.input_tokens || 0) + (e.tokens?.output_tokens || 0) + (e.tokens?.cache_creation_input_tokens || 0) + (e.tokens?.cache_read_input_tokens || 0) || undefined]] : []
  return (
    <div className="rounded-xl border border-line" data-testid="evidence-panel">
      <button onClick={() => setOpen(!open)} aria-expanded={open} className="flex w-full items-center gap-2 px-3 py-2.5 text-left text-[13px] font-semibold text-ink-2 cursor-pointer">
        {open ? <ChevronDown className="h-4 w-4" aria-hidden /> : <ChevronRight className="h-4 w-4" aria-hidden />}How was this determined?
        <span className="ml-auto flex items-center gap-2 font-normal text-ink-3">
          <span data-testid="evidence-count">{qs.length} {qs.length === 1 ? 'query' : 'queries'}</span>{reused > 0 && <span>· {reused} reused</span>}{(qs.length > 0 && qs.every(isJiraQuery) ? 'Jira' : answer?.data_source) ? <span className="hidden sm:inline">· {qs.length > 0 && qs.every(isJiraQuery) ? 'Jira' : answer?.data_source}</span> : null}
        </span>
      </button>
      {kind === 'built' && <p data-testid="built-from-earlier" className="mx-3 mb-2 text-[12.5px] text-ink-3">Built from the earlier analysis (no new queries).{(() => { const t = Math.max(0, ...qs.map((q) => q.retrieved_at || 0)); return t ? ` Evidence read ${new Date(t * 1000).toISOString().slice(0, 10)}.` : '' })()}</p>}
      {kind === 'warn' && (
        <div role="status" data-testid="deep-no-queries" className="mx-3 mb-2 flex flex-wrap items-center gap-2 rounded-xl bg-warn/10 px-3 py-2 text-[12.5px] text-ink ring-1 ring-warn/35">
          <AlertTriangle className="h-4 w-4 shrink-0 text-warn" aria-hidden />
          <span className="min-w-0 flex-1">This Deep run ran no new queries, so nothing here was re-measured against the database.</span>
          {onAsk && (
            <button onClick={() => onAsk('Re-verify the key figures in your last answer with fresh queries: run a reconciliation and a cross-check, and tell me what changed.')} className="clay-btn inline-flex items-center gap-1.5 px-3 py-1 text-[12px] font-semibold cursor-pointer">
              <RefreshCw className="h-3.5 w-3.5" aria-hidden />Re-verify now
            </button>)}
        </div>)}
      {open && (
        <div className="space-y-3 border-t border-line px-3 py-3 text-[12.5px]">
          {steps.length > 0 && (
            <div>
              <div className="mb-1.5 text-[12px] font-bold uppercase tracking-wide text-ink-3">Steps, in order</div>
              <ol className="space-y-1" data-testid="evidence-steps">
                {steps.map((s, i) => (
                  <li key={s.id || i} className="flex items-start gap-2">
                    <span className="mt-0.5 w-5 shrink-0 text-right text-[11.5px] tabular text-ink-3">{i + 1}</span>
                    {s.ok === undefined ? <Loader2 className="mt-0.5 h-3.5 w-3.5 animate-spin text-ink-3" aria-hidden /> : s.ok ? <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 text-ok" aria-hidden /> : <AlertCircle className="mt-0.5 h-3.5 w-3.5 text-bad" aria-hidden />}
                    <span className="min-w-0 flex-1"><span className="text-ink">{stepLabel(s.purpose, s.name)}</span>{s.detail && <details className="mt-0.5"><summary className="cursor-pointer text-[11px] text-ink-3 hover:text-ink">Technical details</summary><pre className="mt-1 max-h-32 overflow-auto whitespace-pre-wrap break-all rounded-md bg-sunken p-2 font-mono text-[11px] text-ink-2" data-testid="step-detail">{String(s.detail).slice(0, 2048)}</pre></details>}{s.error && <span className="ml-1 text-bad">{s.error}</span>}</span>
                    {s.query && <span className="shrink-0 font-mono text-[11px] text-ink-3">{s.query.query_id}</span>}
                  </li>))}
              </ol>
            </div>)}
          <div>
            <div className="mb-1.5 flex items-center gap-1.5 text-[12px] font-bold uppercase tracking-wide text-ink-3"><Database className="h-3.5 w-3.5" aria-hidden />Queries run{qs.length > 1 && <button type="button" onClick={() => void saveAll()} disabled={!unsaved(qs, savedQ.data?.items).length} data-testid="save-all-queries" className="ml-auto rounded-full border border-line px-2.5 py-1 text-[11.5px] font-semibold normal-case tracking-normal text-ink-2 hover:text-ink disabled:opacity-50 cursor-pointer [@media(pointer:coarse)]:min-h-[44px]">{unsaved(qs, savedQ.data?.items).length ? 'Save all queries' : 'All saved'}</button>}</div>
            {qs.length ? <ul className="space-y-1.5" data-testid="evidence-queries">{qs.map((q) => <QueryRow key={q.query_id} q={q} />)}</ul> : <p className="text-ink-3">{onlyDocumentSteps(steps) ? 'No database query was needed: this was built from the earlier analysis.' : 'No query was run for this answer.'}</p>}
          </div>
          {!!answer?.assumptions?.length && <div><div className="mb-1 text-[12px] font-bold uppercase tracking-wide text-ink-3">Assumptions</div><ul className="ml-4 list-disc text-ink-2">{answer.assumptions.map((h, i) => <li key={i}>{h}</li>)}</ul></div>}
          {!!answer?.uncertainty?.length && <div><div className="mb-1 text-[12px] font-bold uppercase tracking-wide text-ink-3">Not established</div><ul className="ml-4 list-disc text-ink-2">{answer.uncertainty.map((h, i) => <li key={i}>{h}</li>)}</ul></div>}
          {e && (
            <div>
              <button onClick={() => setDetails(!details)} aria-expanded={details} className="inline-flex items-center gap-1 text-[12px] font-semibold text-ink-3 hover:text-ink cursor-pointer">
                {details ? <ChevronDown className="h-3.5 w-3.5" aria-hidden /> : <ChevronRight className="h-3.5 w-3.5" aria-hidden />}Run details
              </button>
              {details && (
                <dl className={cn('mt-1.5 grid grid-cols-2 gap-x-6 gap-y-1 text-[12px] sm:grid-cols-3')} data-testid="run-details">
                  {rows.filter(([, v]) => v != null && v !== '').map(([k, v]) => <div key={k}><dt className="text-ink-3">{k}</dt><dd className="font-semibold tabular text-ink">{typeof v === 'number' ? fmtN(v) : String(v)}</dd></div>)}
                </dl>)}
            </div>)}
        </div>)}
    </div>
  )
}
