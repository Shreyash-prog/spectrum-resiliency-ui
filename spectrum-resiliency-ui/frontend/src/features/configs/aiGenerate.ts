/* eslint-disable @typescript-eslint/no-explicit-any */
// Configurations: "Generate with AI". Pure logic for the page and the editor (no React, no network):
// turning a generated config into a form draft exactly as the form would build it (registry defaults, then the form's own
// derivations), which fields carry the 'AI' mark, which ones the model was unsure about, duplicate names, what may be saved,
// and the review script for generated UPDATE / DELETE statements. Nothing here saves a config or runs a statement.
import { getPath, isEmpty, leafPaths } from '@/lib/paths'
import { applyDerivations, initialPins, seedConfig, type Fw, type FrameworkReg, type Identity, type Registry } from '@/lib/registry'
import type { LintResult } from './hooks'

export type AiKind = 'config' | 'update' | 'delete'
export type Dropped = { path: string; why: string }
/** One entry of POST /studio/ai/generate (kind = config). */
export type ServerDraft = {
  name: string; ok: boolean; config: any; identity?: Partial<Identity>; notes?: string[]; assumptions?: string[]; unsure?: string[]
  dropped?: Dropped[]; missing_required?: string[]; lint?: LintResult | null; error?: string | null; duplicate?: { of: string; why: string }; confidence?: Confidence
}
/** How far the stored configs back a draft (services/config_inventory.py `rate`). It measures backing, not truth. */
export type Confidence = { pct: number; level: 'high' | 'medium' | 'low'; keys: number; backed: number; from_configs: number; kind: string; same_table: string
  check: string[]; differs: string[]; by_source: Record<string, number> }
/** GET /studio/ai/inventory: what the stored configs agree on and, when measured, how often a config rebuilt from the others is identical. */
export type Inventory = { env: string; framework: Fw; table: string; configs: number; tables: number; kinds: { kind: string; configs: number; keys: number; settled_keys: number }[]
  code?: { uploaded: { file: string; uploaded_at: string; uploaded_by: string; lines: number } | null; defaults: number; choices: number }
  measured?: { configs: number; keys: number; same: number; accuracy_pct: number | null; left_open: number; wrong: number; wrong_pct: number | null; configs_identical: number
    table_keys: number; table_keys_same: number; table_keys_pct: number | null; hardest: { path: string; missed: number; of: number }[]; how: string } }
/** Tokens one generation used. `estimated`: the engine reported none (Kiro), so it is about four characters a token. No money here, by design. */
export type TokenUse = { input: number; cached: number; output: number; total: number; calls: number; estimated: boolean; ms?: number; model?: string; engine?: string }
export const addUse = (a: TokenUse | null, r: { usage?: TokenUse; ms?: number; model?: string; engine_label?: string }): TokenUse => {
  const u = r.usage || { input: 0, cached: 0, output: 0, total: 0, calls: 0, estimated: false }
  return { input: (a?.input || 0) + u.input, cached: (a?.cached || 0) + u.cached, output: (a?.output || 0) + u.output, total: (a?.total || 0) + u.total, calls: (a?.calls || 0) + u.calls,
    estimated: !!a?.estimated || u.estimated, ms: (a?.ms || 0) + (r.ms || 0), model: r.model || a?.model, engine: r.engine_label || a?.engine }
}
export type AiStatement = { sql: string; target: string; why: string; ok: boolean; problems: string[]; row_count?: number | null; count_note?: string; count_sql?: string | null }
export type SampleLine = { name: string; framework?: string; chars: number; kind?: string; sent: boolean; why?: string; removed_keys?: number; redactions?: number }
export type Batch = { index: number; of: number; targets: string[]; ok: boolean; error?: string | null }
export type GenResponse = {
  kind: AiKind; engine: string; engine_label: string; env: string; framework: Fw; samples: SampleLine[]; left_out: string[]; missing_samples?: string[]
  notes: string[]; batches: Batch[]; partial: boolean; model?: string; ms?: number; tokens?: number; cost_usd?: number; usage?: TokenUse
  drafts?: ServerDraft[]; statements?: AiStatement[]; refused?: AiStatement[]; table?: string; executes?: boolean
}
export type DraftStatus = 'review' | 'accepted' | 'discarded' | 'saved' | 'failed'
/** A generated config as the review list holds it: already merged into a form value. */
export type ReviewDraft = {
  id: string; name: string; fw: Fw; ok: boolean; error?: string | null
  cfg: any; ident: Identity; pins: string[]
  /** field path -> the value the model gave (JSON text). A field keeps its 'AI' mark while it still has that value. */
  ai: Record<string, string>
  unsure: string[]; dropped: Dropped[]; missing: string[]; notes: string[]; assumptions: string[]
  lint?: LintResult | null; duplicate?: string; status: DraftStatus; saveError?: string; confidence?: Confidence
}

const isObj = (v: any) => v && typeof v === 'object' && !Array.isArray(v)

/** `over` laid over `base`: objects merge key by key, everything else (lists included) is replaced. Neither input is changed. */
export function overlay(base: any, over: any): any {
  if (!isObj(base) || !isObj(over)) return over === undefined ? base : JSON.parse(JSON.stringify(over))
  const out: any = { ...base }
  for (const [k, v] of Object.entries(over)) out[k] = isObj(v) && isObj(base[k]) ? overlay(base[k], v) : JSON.parse(JSON.stringify(v))
  return out
}

/** The registry field a config path belongs to: the path itself, or the field that holds it (a list item, a key inside a JSON field). */
export function fieldOf(fw: FrameworkReg, path: string): string | null {
  const clean = path.replace(/\[\d+\]/g, '')
  let best: string | null = null
  for (const f of fw.fields) if (clean === f.path || clean.startsWith(f.path + '.')) { if (!best || f.path.length > best.length) best = f.path }
  return best
}

const newIdent = (): Identity => ({ workflow_nm: '', mapping_nm: '', job_nm: '', subject_area: 'CHARTER', is_active: 'Y' })

/**
 * A generated config as a form draft, built the way the form builds a new config: the registry's defaults first, the generated
 * values over them, then the form's own derivations (names from the table, environment S3 paths, GPG settings, log folders).
 * A value the model gave for a derivable field stays as given (pinned) only when it differs from the convention; row names are
 * pinned only when the model supplied them. Returns the form value plus the AI marks.
 */
export function mergeDraft(fwReg: FrameworkReg, reg: Registry, fw: Fw, d: ServerDraft, id: string, base?: { ident?: Partial<Identity> }): ReviewDraft {
  const blank: ReviewDraft = { id, name: d.name, fw, ok: false, error: d.error || 'No config was generated for this target.', cfg: null, ident: newIdent(), pins: [], ai: {},
    unsure: [], dropped: d.dropped || [], missing: d.missing_required || [], notes: d.notes || [], assumptions: d.assumptions || [], lint: null, status: 'failed' }
  if (!d.ok || !isObj(d.config)) return blank
  const seeded = overlay(seedConfig(fwReg, reg), d.config)
  const given = d.identity || {}
  const ident: Identity = { ...newIdent(), ...(base?.ident || {}), ...given } as Identity
  const pins = new Set<string>([...initialPins(fwReg, reg, seeded, ident)].filter((p) => !p.startsWith('@')))
  for (const col of ['workflow_nm', 'mapping_nm', 'job_nm', 'subject_area'] as const) if (given[col]) pins.add(`@${col}`)
  const r = applyDerivations(fwReg, reg, seeded, ident, pins)
  const cfg = r.cfg
  const ai: Record<string, string> = {}
  for (const leaf of leafPaths(d.config)) {
    const f = fieldOf(fwReg, leaf)
    if (!f) continue
    const now = getPath(cfg, f)
    if (!isEmpty(now)) ai[f] = JSON.stringify(now)                 // what the form holds for this field right after the merge
  }
  const unsure = [...new Set((d.unsure || []).map((p) => fieldOf(fwReg, p) || p))]
  return { id, name: d.name, fw, ok: true, error: null, cfg, ident: { ...ident, ...(r.identity as Identity) }, pins: [...pins], ai, unsure, dropped: d.dropped || [],
    missing: d.missing_required || [], notes: d.notes || [], assumptions: d.assumptions || [], lint: null, status: 'review', confidence: d.confidence }
}

/** Does this field still hold the value the model gave? (The 'AI' mark goes away as soon as the person changes it.) */
export const isAiValue = (ai: Record<string, string> | undefined, path: string, cfg: any): boolean =>
  !!ai && path in ai && ai[path] === JSON.stringify(getPath(cfg, path))
/** The mark a field shows in the form: 'unsure' wins over 'ai'; nothing once the person has changed an AI value (unsure stays until saved). */
export function fieldMark(marks: { ai: Record<string, string>; unsure: string[] } | null | undefined, path: string, cfg: any): 'ai' | 'unsure' | null {
  if (!marks) return null
  if (marks.unsure.includes(path)) return 'unsure'
  return isAiValue(marks.ai, path, cfg) ? 'ai' : null
}
export const isUnsure = (unsure: string[] | undefined, path: string): boolean => !!unsure && unsure.includes(path)
/** How many fields still carry the AI's value, and how many of the unsure ones the person has not touched or confirmed. */
export function markCounts(d: Pick<ReviewDraft, 'ai' | 'unsure' | 'cfg'>): { ai: number; unsure: number } {
  return { ai: Object.keys(d.ai).filter((p) => isAiValue(d.ai, p, d.cfg)).length, unsure: d.unsure.length }
}

export const identKey = (i: Partial<Identity>) => `${i.workflow_nm || ''}|${i.mapping_nm || ''}|${i.job_nm || ''}`.toLowerCase()

/** Duplicate names: a config that already exists in this environment is never overwritten, and two drafts cannot share a name. */
export function flagDuplicates(drafts: ReviewDraft[], taken: Set<string>): ReviewDraft[] {
  const have = new Set([...taken].map((k) => k.toLowerCase()))
  const seen = new Set<string>()
  return drafts.map((d) => {
    if (!d.ok || d.status === 'discarded' || d.status === 'saved') return { ...d, duplicate: undefined }
    const k = identKey(d.ident)
    const complete = !!(d.ident.workflow_nm && d.ident.mapping_nm && d.ident.job_nm)
    let duplicate: string | undefined
    if (complete && have.has(k)) duplicate = 'A config with these names already exists in this environment. It is not overwritten: rename this draft or discard it.'
    else if (complete && seen.has(k)) duplicate = 'Another draft in this list has the same names.'
    if (complete) seen.add(k)
    return { ...d, duplicate }
  })
}

/** Why a draft cannot be saved right now, or null when it can. "Save all valid" takes only the drafts where this is null. */
export function notSavable(d: ReviewDraft): string | null {
  if (!d.ok) return d.error || 'Nothing was generated'
  if (d.status === 'discarded') return 'Discarded'
  if (d.status === 'saved') return 'Already saved'
  if (!d.ident.workflow_nm || !d.ident.mapping_nm || !d.ident.job_nm) return 'The row names are not filled yet'
  if (d.duplicate) return d.duplicate
  if (!d.lint) return 'Not checked yet'
  if (d.lint.counts.error) return `${d.lint.counts.error} error${d.lint.counts.error === 1 ? '' : 's'} to fix`
  return null
}
export const savable = (drafts: ReviewDraft[]) => drafts.filter((d) => notSavable(d) === null)

/** Targets as the server reads them (one per line; the first cell is the name), for the count shown before sending. */
export function countTargets(text: string): number {
  const seen = new Set<string>()
  let first = true
  for (const ln of text.split('\n')) {
    const s = ln.trim().replace(/^\|/, '').replace(/\|$/, '').trim()
    if (!s || s.startsWith('#') || /^[-|+ :]+$/.test(s)) continue
    const cell = s.split(/[\t,;|]/).map((c) => c.trim()).filter(Boolean)[0]
    if (!cell) continue
    if (first && /^(table|table[_ ]?name|name|job|job[_ ]?name|target|source)$/i.test(cell)) { first = false; continue }
    first = false
    seen.add(cell.toLowerCase())
  }
  return seen.size
}
export function targetList(text: string): { name: string; details: string }[] {
  const out: { name: string; details: string }[] = []
  const seen = new Set<string>()
  let first = true
  for (const ln of text.split('\n')) {
    const s = ln.trim().replace(/^\|/, '').replace(/\|$/, '').trim()
    if (!s || s.startsWith('#') || /^[-|+ :]+$/.test(s)) continue
    const cells = s.split(/[\t,;|]/).map((c) => c.trim()).filter(Boolean)
    if (!cells.length) continue
    if (first && /^(table|table[_ ]?name|name|job|job[_ ]?name|target|source)$/i.test(cells[0])) { first = false; continue }
    first = false
    if (seen.has(cells[0].toLowerCase())) continue
    seen.add(cells[0].toLowerCase())
    out.push({ name: cells[0].slice(0, 200), details: cells.slice(1).join(', ').slice(0, 1000) })
  }
  return out
}
export function chunk<T>(xs: T[], n: number): T[][] {
  const out: T[][] = []
  for (let i = 0; i < xs.length; i += Math.max(1, n)) out.push(xs.slice(i, i + Math.max(1, n)))
  return out
}

/** The review script for generated statements: every statement with its target, reason and row count as comments. Text only. */
export function reviewScript(kind: AiKind, st: AiStatement[], o: { env: string; table?: string; engine: string }): string {
  const lines = ['-- ============================================================',
    `-- ${kind.toUpperCase()} statements drafted with ${o.engine} for review  |  ${st.length} statement(s)  |  Environment: ${o.env}`,
    o.table ? `-- Table: ${o.table}` : '', '-- Nothing has been executed. Review every statement, then hand the script over as you do with any SQL studio script.',
    '-- ============================================================', ''].filter((l, i) => l !== '' || i === 5)
  for (const s of st) {
    lines.push(`-- ${[s.target, s.why].filter(Boolean).join(' | ') || 'statement'}`)
    lines.push(`-- rows matched now: ${s.row_count == null ? 'not checked' : s.row_count}`)
    lines.push(s.sql.trim().replace(/;+\s*$/, '') + ';', '')
  }
  lines.push('-- COMMIT;   (add it when the script has been reviewed)')
  return lines.join('\n') + '\n'
}

// ---------------------------------------------------------------- hand-off to the full-page editor (session only)
const DRAFT_KEY = 'rs_ai_draft'
export type EditorHandoff = { fw: Fw; name: string; engine: string; cfg: any; ident: Identity; pins: string[]; ai: Record<string, string>; unsure: string[]; dropped: Dropped[]; notes: string[]; assumptions: string[] }
export function stashForEditor(h: EditorHandoff) { try { sessionStorage.setItem(DRAFT_KEY, JSON.stringify(h)) } catch { /* private mode */ } }
export function takeForEditor(fw: Fw): EditorHandoff | null {
  try {
    const raw = sessionStorage.getItem(DRAFT_KEY)
    if (!raw) return null
    const h = JSON.parse(raw) as EditorHandoff
    return h.fw === fw ? h : null                                   // kept until it is saved or discarded, so a reload of the editor shows it again
  } catch { return null }
}
export function clearForEditor() { try { sessionStorage.removeItem(DRAFT_KEY) } catch { /* private mode */ } }
