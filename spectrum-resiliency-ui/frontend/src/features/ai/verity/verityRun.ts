// Verity Loop run. Lives outside React so it keeps going while you browse;
// the page, the Pulse Board and the sidebar pulse subscribe to it.
//
//  Scope      (Studio)  volume check; big tables need a date window (asks, or picks one)
//  Planner    (Claude)   what is worth testing, from the profile
//  Fact-check (Studio)  plan and findings must match the evidence; invented names are caught
//  Author     (Claude)   one read-only Oracle SELECT per check, and repairs
//  SQL Validator (Studio)  sqlglot parse + auto-corrections + catalog check + Oracle parse
//  Guard      (Studio)  only single SELECT/WITH statements pass
//  Runner     (Studio)  runs them with a timeout and row cap
//  Critic     (Claude)   keep / fix / drop + what is missing
//  Forecaster (Studio)  Python: Holt-Winters volume forecast, anomalies, column drift
//  Reporter   (Studio)  HTML / PDF / Excel / PowerPoint
import { useSyncExternalStore } from 'react'
import { api } from '@/lib/api'
import { ask, aiName } from '@/lib/gleanBridge'
import { forgetKey, loadState, saveState } from '@/lib/persistentState'

export type StationId = 'scope' | 'planner' | 'factcheck' | 'author' | 'validator' | 'guard' | 'runner' | 'critic' | 'forecaster' | 'reporter'
export const ORDER: StationId[] = ['scope', 'planner', 'factcheck', 'author', 'validator', 'guard', 'runner', 'critic', 'forecaster', 'reporter']
export const STATIONS: Record<StationId, { name: string; by: 'Claude' | 'Studio'; color: string; what: string }> = {
  scope: { name: 'Scope', by: 'Studio', color: '#22D3EE', what: 'Sizes the table and sets a date window when it is too big to scan whole' },
  planner: { name: 'Planner', by: 'Claude', color: '#60A5FA', what: 'Decides what is worth testing, from the profile only' },
  factcheck: { name: 'Fact-check', by: 'Studio', color: '#F59E0B', what: 'Every column and number the AI cites must exist in the evidence' },
  author: { name: 'Author', by: 'Claude', color: '#38BDF8', what: 'Writes one read-only Oracle SELECT per check, and repairs them' },
  validator: { name: 'SQL Validator', by: 'Studio', color: '#34D399', what: 'Parses, corrects and validates every statement before it runs' },
  guard: { name: 'Guard', by: 'Studio', color: '#10B981', what: 'Only single SELECT/WITH statements pass' },
  runner: { name: 'Runner', by: 'Studio', color: '#FBBF24', what: 'Runs the SQL with a timeout and a 200-row cap' },
  critic: { name: 'Critic', by: 'Claude', color: '#FB923C', what: 'Challenges each test against its real result' },
  forecaster: { name: 'Forecaster', by: 'Studio', color: '#2DD4BF', what: 'Python models: volume forecast, unusual days, column drift' },
  reporter: { name: 'Reporter', by: 'Studio', color: '#2DD4BF', what: 'Builds the HTML, PDF, Excel and PowerPoint report' },
}
export type StState = 'off' | 'working' | 'done' | 'waiting' | 'rejected'
export type Station = { state: StState; calls: number; items: number; ms: number; since: number; note: string }
export type Ev = { t: number; from: StationId; to?: StationId; kind: 'say' | 'handoff' | 'error' | 'done' | 'catch'; text: string }
export type Turn = { station: StationId; round: number; prompt: string; answer: string; ms?: number; via?: string }
export type Entry = Record<string, any> & { id: string; title: string; status: string; severity: string; category: string; sql: string; observed?: string; error?: string }
export type Verdict = { id: string; verdict: 'keep' | 'fix' | 'drop'; reason: string; suggestion: string }
export type Doc = { id: string; status: 'ok' | 'corrected' | 'repair' | 'blocked'; sql: string; original: string; fixes: string[]; issues: string[]; hallucinated: string[]; earlier?: { status: string; issues: string[]; hallucinated: string[]; original: string }[] }
export type Window = { column: string; from: string; to: string; auto?: boolean; reason?: string }
export type RunOpts = { env: string; connection: string; schema: string; table: string; focus: string; maxTests?: number; fixRounds: number; window: Window | null; dateColumn: string }
export type Area = { id: string; category: string; title: string; columns: string[]; why: string; required: boolean; covered_by?: string[] }
export type ScopeInfo = { rows: number | null; needs_window: boolean; date_columns: string[]; suggested_column: string | null; budget: number; scan_limit: number; auto: (Window & { days: number; est_rows: number; rows_per_day: number }) | null }

export type RunState = {
  status: 'idle' | 'running' | 'waiting' | 'done' | 'error' | 'stopped'
  opts: RunOpts | null
  st: Record<StationId, Station>
  active: StationId | null
  wire: [StationId, StationId] | null
  loops: { repair: number; fix: number }
  events: Ev[]
  turns: Turn[]
  scope: ScopeInfo | null
  window: Window | null
  summary: string
  plan: any[]
  planChecks: { id: string; ok: boolean; unsupported_numbers: string[]; unknown_columns: string[] }[]
  entries: Entry[]
  validation: Doc[]
  history: Record<string, { round: number; status: string; note: string }[]>
  verdicts: Record<string, Verdict>
  dropped: Entry[]
  rejected: { id: string; reason: string; sql: string }[]
  overall: string
  missing: string[]
  findings: string[]
  unverified: string[]
  caught: number
  forecast: any
  areas: Area[]
  ceiling: number
  skipped: { item: string; why: string }[]
  issues: string[]
  rounds: number
  startedAt: number
  finishedAt: number
  error: string
}
const blank = (): Record<StationId, Station> => Object.fromEntries(ORDER.map((k) => [k, { state: 'off', calls: 0, items: 0, ms: 0, since: 0, note: '' }])) as Record<StationId, Station>
const fresh = (): RunState => ({ status: 'idle', opts: null, st: blank(), active: null, wire: null, loops: { repair: 0, fix: 0 }, events: [], turns: [], scope: null, window: null, summary: '', plan: [], planChecks: [], entries: [], validation: [], history: {}, verdicts: {}, dropped: [], rejected: [], overall: '', missing: [], findings: [], unverified: [], caught: 0, forecast: null, areas: [], ceiling: 0, skipped: [], issues: [], rounds: 0, startedAt: 0, finishedAt: 0, error: '' })

let S: RunState = fresh()
const subs = new Set<() => void>()
let saveTimer: number | null = null
// A finished run (report, tests, findings) is kept until the person starts over or signs out, so it is still there after a reload or a closed tab.
const keepFinished = () => {
  if (saveTimer) window.clearTimeout(saveTimer)
  saveTimer = window.setTimeout(() => { if (S.status === 'done' || S.status === 'stopped' || S.status === 'error') saveState('verity.lastRun', S) }, 600)
}
const set = (p: Partial<RunState>) => { S = { ...S, ...p }; subs.forEach((f) => f()); if (p.status && p.status !== 'idle' && p.status !== 'running' && p.status !== 'waiting') keepFinished() }
/** Put the last finished run back (called when the page opens and nothing is running). */
export function restoreVerity(): boolean {
  if (S.status !== 'idle' || S.opts) return false
  const saved = loadState<RunState>('verity.lastRun')
  if (!saved || !saved.opts) return false
  S = { ...saved, status: saved.status === 'running' || saved.status === 'waiting' ? 'stopped' : saved.status }
  subs.forEach((f) => f()); return true
}
export const hasSavedVerity = () => loadState('verity.lastRun') != null
export const useVerity = () => useSyncExternalStore((f) => { subs.add(f); return () => subs.delete(f) }, () => S)
export const veritySnapshot = () => S

let ctrl: AbortController | null = null
let lastStation: StationId = 'scope'
let resumeWith: ((w: Window | null) => void) | null = null
class Stopped extends Error {}
const check = () => { if (ctrl?.signal.aborted) throw new Stopped('Stopped') }

function say(from: StationId, text: string, kind: Ev['kind'] = 'say', to?: StationId) { set({ events: [...S.events, { t: Date.now(), from, to, kind, text }] }) }
function station(id: StationId, p: Partial<Station>) {
  const cur = S.st[id]
  const next = { ...cur, ...p }
  if (p.state === 'working' && cur.state !== 'working') { next.since = Date.now(); lastStation = id }
  if (p.state && p.state !== 'working' && cur.state === 'working') next.ms = cur.ms + (Date.now() - cur.since)
  set({ st: { ...S.st, [id]: next }, active: p.state === 'working' ? id : S.active === id && p.state ? null : S.active })
}
function hand(from: StationId, to: StationId, text: string) { set({ wire: [from, to] }); say(from, text, 'handoff', to) }

// bridge / page hiccups worth one more try (a reload under the prompt, a slow Claude tab)
const TRANSIENT = /Receiving end does not exist|channel closed|port closed|Could not establish connection|did not load|did not send the prompt|did not start answering|timed out/i

async function glean(id: StationId, role: 'planner' | 'extend' | 'qa' | 'critic' | 'fix', md: any, extra: Record<string, unknown>, round: number) {
  check()
  station(id, { state: 'working', calls: S.st[id].calls + 1 })
  const o = S.opts!
  const p = await api<{ prompt: string; end_marker: string }>('/verity/prompt', { body: { role, metadata: md, focus: o.focus, window: S.window, areas: S.areas.map(({ covered_by: _c, ...a }) => a), ceiling: S.ceiling || 40, ...extra } })
  let r = await ask(p.prompt, { newChat: true, endMarker: p.end_marker, timeoutMs: 300_000, role, signal: ctrl!.signal })
  if (!r.ok && TRANSIENT.test(r.error || '')) {
    check()
    say(id, `${aiName()} did not get the prompt (${r.error}). Trying once more.`, 'catch')
    r = await ask(p.prompt, { newChat: true, endMarker: p.end_marker, timeoutMs: 300_000, role, signal: ctrl!.signal })
  }
  check()
  if (!r.ok) { station(id, { state: 'rejected', note: r.error || '' }); throw new Error(`${STATIONS[id].name}: ${r.error}`) }
  set({ turns: [...S.turns, { station: id, round, prompt: p.prompt, answer: r.text || '', ms: r.ms, via: r.via }] })
  try {
    const parsed = await api<any>('/verity/parse', { body: { role, text: r.text } })
    station(id, { state: 'done' })
    return parsed
  } catch (e) { station(id, { state: 'rejected', note: (e as Error).message }); throw e }
}

/** Validator -> Guard -> (repair with the Author, up to 2 times) -> Runner. Returns entries that ran. */
async function validateAndRun(tests: any[], md: any, round: number): Promise<Entry[]> {
  const o = S.opts!
  const cols = (md.columns || []).map((c: any) => c.column_name)
  let pending = tests
  const ready: any[] = []
  for (let attempt = 0; attempt <= 2 && pending.length; attempt++) {
    check()
    station('validator', { state: 'working', calls: S.st.validator.calls + 1, items: S.st.validator.items + pending.length })
    const { results } = await api<{ results: Doc[] }>('/verity/validate', { body: { env: o.env, connection: o.connection || null, schema_name: o.schema, table: o.table, columns: cols, window: S.window, tests: pending } })
    // keep each statement's earlier rounds: a repaired query still shows what was wrong with it
    const merged = results.map((r) => { const prev = S.validation.find((d) => d.id === r.id); return prev ? { ...r, earlier: [...(prev.earlier || []), { status: prev.status, issues: prev.issues, hallucinated: prev.hallucinated, original: prev.original }] } : r })
    const docs = [...S.validation.filter((d) => !results.some((r) => r.id === d.id)), ...merged]
    const halluc = results.flatMap((r) => r.hallucinated)
    set({ validation: docs, caught: S.caught + halluc.length })
    const n = (k: string) => results.filter((r) => r.status === k).length
    say('validator', `Checked ${results.length}: ${n('ok')} clean, ${n('corrected')} corrected, ${n('repair')} need the Author, ${n('blocked')} blocked.${halluc.length ? ` Caught invented name${halluc.length === 1 ? '' : 's'}: ${[...new Set(halluc)].join(', ')}.` : ''}`, halluc.length ? 'catch' : 'say')
    station('validator', { state: n('repair') && attempt === 2 ? 'rejected' : 'done' })
    // guard
    const blocked = results.filter((r) => r.status === 'blocked')
    station('guard', { state: 'working', items: S.st.guard.items + results.length })
    if (blocked.length) {
      set({ rejected: [...S.rejected.filter((x) => !blocked.some((b) => b.id === x.id)), ...blocked.map((b) => ({ id: b.id, reason: b.issues[0] || 'not read-only', sql: b.original }))] })
      say('guard', `Blocked ${blocked.length} statement${blocked.length === 1 ? '' : 's'} that ${blocked.length === 1 ? 'is' : 'are'} not a single read-only SELECT.`, 'error')
    }
    station('guard', { state: blocked.length && blocked.length === results.length ? 'rejected' : 'done' })
    for (const r of results.filter((x) => x.status === 'ok' || x.status === 'corrected')) ready.push({ ...pending.find((t) => t.id === r.id), sql: r.sql })
    const repair = results.filter((r) => r.status === 'repair')
    if (!repair.length || attempt === 2) {
      if (repair.length) say('validator', `${repair.length} still invalid after 2 repairs; they are reported, not run.`, 'error')
      break
    }
    set({ loops: { ...S.loops, repair: S.loops.repair + 1 } })
    hand('validator', 'author', `Please repair ${repair.length}: ${repair.map((r) => `${r.id} (${r.issues.join('; ').slice(0, 90)})`).join(' | ')}`)
    const fx = await glean('author', 'fix', md, { tests: repair.map((r) => ({ ...pending.find((t) => t.id === r.id), sql: r.original, critic: `SQL Validator: ${r.issues.join('; ')}` })) }, round)
    say('author', `Repaired ${fx.tests.length}.`)
    hand('author', 'validator', 'Re-checking the repaired SQL.')
    pending = fx.tests
  }
  if (!ready.length) return []
  check()
  hand('guard', 'runner', `${ready.length} statement${ready.length === 1 ? '' : 's'} cleared. Running read-only${S.window ? ` inside ${S.window.from} to ${S.window.to}` : ''}.`)
  station('runner', { state: 'working', calls: S.st.runner.calls + 1, items: S.st.runner.items + ready.length })
  const { report } = await api<{ report: { tests: Entry[] } }>('/ai-reliability/evaluate', { body: { env: o.env, connection: o.connection || null, schema: o.schema, table: o.table, tests: ready } })
  const n = (s: string) => report.tests.filter((e) => e.status === s).length
  say('runner', `Ran ${report.tests.length}: ${n('pass')} passed, ${n('fail')} failed, ${n('error')} could not run.`)
  station('runner', { state: 'done' })
  const hist = { ...S.history }
  report.tests.forEach((e) => { hist[e.id] = [...(hist[e.id] || []), { round, status: e.status, note: e.error || e.observed || '' }] })
  set({ history: hist })
  return report.tests
}

const brief = (e: Entry) => ({ id: e.id, title: e.title, category: e.category, severity: e.severity, sql: e.sql, expected: e.expected, status: e.status, observed: e.observed, error: e.error, sample: Array.isArray(e.sample?.rows) ? e.sample.rows.slice(0, 5) : undefined })

function discover(o: RunOpts, w: Window | null) {
  return api<any>('/ai-reliability/discover', { body: { env: o.env, connection: o.connection || null, schema: o.schema, table: o.table, sample_size: 50, ...(w ? { date_filter_column: w.column, date_filter_start: w.from, date_filter_end: w.to } : {}) } })
}

/** A step that failed without stopping the run: noted on the board, in the feed and in the report. */
function note(id: StationId, e: unknown) {
  const msg = (e as Error)?.message || String(e)
  station(id, { state: 'rejected', note: msg })
  set({ issues: [...S.issues, `${STATIONS[id].name} did not finish (${msg})`] })
  say(id, `${STATIONS[id].name} did not finish: ${msg}. The run carries on without it; the report says so.`, 'error')
}

/** Drop planned checks on columns that do not exist; mark quoted numbers that are not in the profile. */
async function factCheckPlan(md: any, items: any[]) {
  if (!items.length) return []
  const fc = await api<any>('/verity/claims', { body: { metadata: md, plan: items } })
  const unknown = fc.plan.filter((p: any) => p.unknown_columns.length)
  const unsupported = fc.plan.filter((p: any) => p.unsupported_numbers.length)
  set({ planChecks: [...S.planChecks, ...fc.plan], caught: S.caught + unknown.length + unsupported.length })
  if (unknown.length || unsupported.length) {
    say('factcheck', [unknown.length && `Removed ${unknown.length} planned check${unknown.length === 1 ? '' : 's'} on columns that do not exist (${unknown.flatMap((u: any) => u.unknown_columns).join(', ')}).`,
      unsupported.length && `${unsupported.length} reason${unsupported.length === 1 ? '' : 's'} quoted numbers not in the profile (${unsupported.flatMap((u: any) => u.unsupported_numbers).slice(0, 4).join(', ')}); marked unverified.`].filter(Boolean).join(' '), 'catch')
  }
  return items.filter((p: any) => !unknown.some((u: any) => u.id === p.id))
}

/** Required areas no planned check covers (worked out by the Studio from the plan, not from Claude's own claims). */
async function coverageOf(plan: any[]) {
  const r = await api<{ areas: Area[]; uncovered: Area[] }>('/verity/coverage', { body: { metadata: {}, plan, areas: S.areas.map(({ covered_by: _c, ...a }) => a) } })
  set({ areas: r.areas })
  return r.uncovered
}

const nextId = (plan: any[]) => Math.max(0, ...plan.map((p) => Number(String(p.id).replace(/\D/g, '')) || 0)) + 1

/** The user answers Scope's question (or accepts its suggestion). */
export function provideWindow(w: Window | null) { resumeWith?.(w); resumeWith = null }

export async function startVerity(o: RunOpts) {
  if (S.status === 'running' || S.status === 'waiting') return
  ctrl = new AbortController()
  S = { ...fresh(), status: 'running', opts: o, startedAt: Date.now(), window: o.window }
  set({})
  try {
    // ---------------------------------------------------------- scope
    station('scope', { state: 'working', calls: 1 })
    say('scope', `Sizing ${o.schema}.${o.table} in ${o.env}…`)
    let md = await discover(o, o.window)
    check()
    const scope = await api<ScopeInfo>('/verity/scope', { body: { env: o.env, connection: o.connection || null, schema_name: o.schema, table: o.table, rows: md.row_count_approx ?? null, date_column: o.window?.column || o.dateColumn || null } })
    set({ scope })
    if (scope.needs_window && !o.window) {
      station('scope', { state: 'waiting', note: 'needs a date window' })
      say('scope', `About ${Math.round((scope.rows || 0) / 1e6).toLocaleString()} million rows - too many to test whole (limit ${Math.round(scope.scan_limit / 1e6)} million). ${scope.auto ? `I suggest ${scope.auto.column} ${scope.auto.from} to ${scope.auto.to} (${scope.auto.reason}).` : 'Pick a date column and range.'}`, 'catch')
      set({ status: 'waiting' })
      const picked = await new Promise<Window | null>((res) => { resumeWith = res; ctrl!.signal.addEventListener('abort', () => res(null)) })
      check()
      if (!picked) throw new Stopped('Stopped')
      const w: Window = { column: picked.column, from: picked.from, to: picked.to, auto: picked.auto, reason: picked.reason }
      set({ status: 'running', window: w })
      station('scope', { state: 'working' })
      say('scope', `Using ${w.column} ${w.from} to ${w.to}${w.auto ? ' (the Studio\'s choice)' : ''}. Every query will stay inside it.`)
      md = await discover(o, w)
      check()
    }
    station('scope', { state: 'done', items: (md.columns || []).length })
    hand('scope', 'planner', `Profile of ${o.schema}.${o.table}: ${(md.columns || []).length} columns, ${md.row_count_approx != null ? `about ${Number(md.row_count_approx).toLocaleString()} rows${S.window ? ' in the window' : ''}` : 'row count unknown'}, keys ${(md.primary_keys || []).join(', ') || 'not declared'}.`)

    // ---------------------------------------------------------- coverage: the Studio says WHAT must be covered
    const cov = await api<{ areas: Area[]; ceiling: number }>('/verity/coverage', { body: { metadata: md, window: S.window } })
    set({ areas: cov.areas, ceiling: cov.ceiling })
    say('scope', `${cov.areas.length} areas to cover (${cov.areas.filter((x) => x.required).length} required): ${[...new Set(cov.areas.map((x) => x.title.replace(/ \(group \d+\)$/, '')))].slice(0, 6).join('; ')}${cov.areas.length > 6 ? '…' : ''}. ${aiName()} decides how many tests that takes (up to ${cov.ceiling}).`)

    // ---------------------------------------------------------- plan + fact-check
    const plan = await glean('planner', 'planner', md, {}, 0)
    say('planner', `${plan.summary} I planned ${plan.plan.length} checks.`)
    station('factcheck', { state: 'working', calls: 1, items: plan.plan.length })
    let keptPlan = await factCheckPlan(md, plan.plan)
    set({ summary: plan.summary })
    // coverage gaps go back to Claude once
    let gaps = await coverageOf(keptPlan)
    if (gaps.length) {
      say('factcheck', `The plan leaves ${gaps.length} required area${gaps.length === 1 ? '' : 's'} uncovered: ${gaps.map((g) => g.title).join('; ')}. Asking the Planner for more.`, 'catch')
      station('factcheck', { state: 'done' })
      hand('factcheck', 'planner', `Please add checks for: ${gaps.map((g) => `${g.id} ${g.title}`).join('; ')}.`)
      try {
        const more = await glean('planner', 'extend', md, { plan: keptPlan, uncovered: gaps, missing: [], next_id: nextId(keptPlan) }, 0)
        station('factcheck', { state: 'working', calls: S.st.factcheck.calls + 1, items: S.st.factcheck.items + more.plan.length })
        keptPlan = [...keptPlan, ...(await factCheckPlan(md, more.plan))]
        set({ skipped: [...S.skipped, ...(more.skipped || [])] })
        gaps = await coverageOf(keptPlan)
        say('factcheck', gaps.length ? `Still uncovered: ${gaps.map((g) => g.title).join('; ')}. Reported as gaps.` : `Every required area is now covered by ${keptPlan.length} checks.`, gaps.length ? 'catch' : 'say')
      } catch (e) { if (e instanceof Stopped) throw e; note('planner', e) }
    } else say('factcheck', `All ${keptPlan.length} checks use real columns, and together they cover every required area.`)
    set({ plan: keptPlan })
    station('factcheck', { state: 'done' })

    // ---------------------------------------------------------- author -> validator -> guard -> runner
    hand('factcheck', 'author', `Please write SQL for ${keptPlan.length} checks${S.window ? `, all inside ${S.window.column} ${S.window.from} to ${S.window.to}` : ''}.`)
    const qa = await glean('author', 'qa', md, { plan: keptPlan }, 1)
    say('author', `Wrote ${qa.tests.length} SELECT${qa.tests.length === 1 ? '' : 's'}.`)
    hand('author', 'validator', 'Checking every statement before anything runs.')
    let entries = await validateAndRun(qa.tests, md, 1)
    set({ entries, rounds: 1 })

    // ---------------------------------------------------------- critic loop (a Critic failure does not lose the run)
    let review = entries
    let extended = false
    try {
      for (let round = 1; review.length; round++) {
        hand('runner', 'critic', `Results for ${review.length} test${review.length === 1 ? '' : 's'} are in. Please review.`)
        const cr = await glean('critic', 'critic', md, { results: review.map(brief) }, round)
        const verdicts = { ...S.verdicts }
        cr.verdicts.forEach((v: Verdict) => { verdicts[v.id] = v })
        const n = (k: string) => cr.verdicts.filter((v: Verdict) => v.verdict === k).length
        set({ verdicts, overall: round === 1 ? cr.overall || S.overall : S.overall, missing: [...new Set([...S.missing, ...cr.missing])], findings: [...new Set([...S.findings, ...cr.data_findings])] })
        say('critic', `${cr.overall} Keep ${n('keep')}, fix ${n('fix')}, drop ${n('drop')}.${cr.missing.length ? ` Missing: ${cr.missing.slice(0, 3).join('; ')}.` : ''}`)
        const toFix = review.filter((e) => verdicts[e.id]?.verdict === 'fix').map((e) => ({ ...brief(e), critic: verdicts[e.id].reason, suggestion: verdicts[e.id].suggestion }))
        let again: Entry[] = []
        if (toFix.length && round <= o.fixRounds) {
          set({ loops: { ...S.loops, fix: S.loops.fix + 1 } })
          hand('critic', 'author', `Sending back ${toFix.length}: ${toFix.map((t) => `${t.id} (${String(t.critic).slice(0, 70)})`).join('; ')}`)
          const fx = await glean('author', 'fix', md, { tests: toFix }, round + 1)
          say('author', `Rewrote ${fx.tests.length}.`)
          hand('author', 'validator', 'Checking the rewritten statements.')
          again = await validateAndRun(fx.tests, md, round + 1)
        } else if (toFix.length) say('critic', `${toFix.length} still need work; out of fix rounds, so they are reported as they are.`)
        // checks the Critic says are missing become new tests, once, within the ceiling
        let added: Entry[] = []
        const room = Number.POSITIVE_INFINITY            // no cap on the number of tests
        if (!extended && cr.missing.length && room > 0) {
          extended = true
          hand('critic', 'planner', `The Critic says these are missing: ${cr.missing.slice(0, 5).join('; ')}. Please plan them.`)
          const more = await glean('planner', 'extend', md, { plan: S.plan, uncovered: [], missing: cr.missing.slice(0, 8), next_id: nextId(S.plan) }, round)
          const extra = (await factCheckPlan(md, more.plan)).slice(0, room)
          set({ plan: [...S.plan, ...extra], skipped: [...S.skipped, ...(more.skipped || [])] })
          if (extra.length) {
            hand('planner', 'author', `Please write SQL for ${extra.length} more check${extra.length === 1 ? '' : 's'}.`)
            const q2 = await glean('author', 'qa', md, { plan: extra }, round + 1)
            hand('author', 'validator', 'Checking the new statements.')
            added = await validateAndRun(q2.tests, md, round + 1)
          }
        }
        if (!again.length && !added.length) break
        entries = [...entries.filter((e) => !again.some((x) => x.id === e.id) && !added.some((x) => x.id === e.id)), ...again, ...added]
        set({ entries, rounds: round + 1 })
        review = [...again, ...added]
      }
    } catch (e) {
      if (e instanceof Stopped) throw e
      note('critic', e)
    }

    // ---------------------------------------------------------- findings fact-check + final coverage
    hand('critic', 'factcheck', 'Checking each claimed problem against the test results.')
    station('factcheck', { state: 'working', calls: S.st.factcheck.calls + 1 })
    const kept = entries.filter((e) => S.verdicts[e.id]?.verdict !== 'drop')
    const fv = await api<any>('/verity/claims', { body: { metadata: md, findings: S.findings, entries: kept } })
    set({ findings: fv.verified, unverified: fv.unverified, caught: S.caught + fv.unverified.length })
    // coverage counted from tests that actually ran (not from the plan)
    const ranPlan = S.plan.filter((pl) => kept.some((e) => e.id === 'T' + String(pl.id).slice(1) && e.status !== 'error'))
    const fin = await api<{ areas: Area[] }>('/verity/coverage', { body: { metadata: {}, plan: ranPlan, areas: S.areas.map(({ covered_by: _c, ...x }) => x) } })
    set({ areas: fin.areas.map((x) => ({ ...x, covered_by: (x.covered_by || []).map((id) => 'T' + String(id).slice(1)) })) })
    const notTested = fin.areas.filter((x) => x.required && !(x.covered_by || []).length)
    say('factcheck', `${fv.verified.length} finding${fv.verified.length === 1 ? '' : 's'} proven by failing tests${fv.unverified.length ? `; ${fv.unverified.length} claim${fv.unverified.length === 1 ? '' : 's'} no test proved, kept aside as unverified` : ''}. Coverage: ${fin.areas.length - notTested.length} of ${fin.areas.length} areas tested${notTested.length ? ` (required but not tested: ${notTested.map((x) => x.title).join('; ')})` : ''}.`, fv.unverified.length || notTested.length ? 'catch' : 'say')
    station('factcheck', { state: 'done' })

    // ---------------------------------------------------------- forecast (optional: the report still comes out without it)
    const dateCol = S.window?.column || o.dateColumn || S.scope?.suggested_column || ''
    hand('factcheck', 'forecaster', dateCol ? `Forecasting volume and column drift on ${dateCol}.` : 'No date column, so only the outlook.')
    station('forecaster', { state: 'working', calls: 1 })
    try {
      const cols = [...new Set(kept.filter((e) => ['completeness', 'validity'].includes(e.category)).flatMap((e) => e.columns || []))]
      const forecast = await api<any>('/verity/forecast', { body: { env: o.env, connection: o.connection || null, schema_name: o.schema, table: o.table, date_column: dateCol || null, columns: cols, entries: kept, large: !!S.scope?.needs_window } })
      set({ forecast })
      station('forecaster', { state: 'done', items: (forecast.drift || []).length + (forecast.volume?.forecast?.length || 0) })
      say('forecaster', forecast.volume?.ok ? `Outlook ${forecast.outlook.score}/100 (${forecast.outlook.band}). ${forecast.outlook.lines.slice(1, 2).join(' ')}` : `Outlook ${forecast.outlook.score}/100. ${forecast.volume?.reason || ''}`)
    } catch (e) { if (e instanceof Stopped) throw e; note('forecaster', e) }

    // ---------------------------------------------------------- report
    hand('forecaster', 'reporter', 'Writing up the report.')
    station('reporter', { state: 'working', calls: 1 })
    const dropped = entries.filter((e) => S.verdicts[e.id]?.verdict === 'drop')
    set({ dropped, entries: kept })
    station('reporter', { state: 'done', items: 4 })
    say('reporter', `Report ready: ${kept.filter((e) => e.status === 'pass').length} of ${kept.length} tests passed${dropped.length ? `, ${dropped.length} dropped by the Critic` : ''}${S.caught ? `, ${S.caught} ${aiName()} mistake${S.caught === 1 ? '' : 's'} caught` : ''}${S.issues.length ? `. Note: ${S.issues.join('; ')}` : ''}. Download it as HTML, PDF, Excel or PowerPoint.`, 'done')
    set({ status: 'done', wire: null, active: null, finishedAt: Date.now() })
  } catch (e) {
    const stopped = e instanceof Stopped || ctrl?.signal.aborted
    const where = S.active || lastStation
    const st = { ...S.st }
    ORDER.forEach((k) => { if (st[k].state === 'working' || st[k].state === 'waiting') st[k] = { ...st[k], state: 'rejected' } })
    set({ st, status: stopped ? 'stopped' : 'error', error: stopped ? '' : (e as Error).message, wire: null, active: null, finishedAt: Date.now() })
    say(where, stopped ? 'Stopped.' : (e as Error).message, 'error')
  } finally { ctrl = null; resumeWith = null }
}

export function stopVerity() { ctrl?.abort() }
export function resetVerity() { if (S.status !== 'running' && S.status !== 'waiting') { forgetKey('verity.lastRun'); S = fresh(); set({}) } }
/** Sign-out: stop whatever is running and forget the run (the saved copy is removed by forgetAllState). */
export function forgetVerity() { ctrl?.abort(); S = fresh(); subs.forEach((f) => f()) }

/** The finished run in the shape the report endpoint expects. */
export function reportPayload(s: RunState) {
  return { opts: s.opts, window: s.window, rounds: s.rounds, startedAt: s.startedAt, finishedAt: s.finishedAt, summary: s.summary, overall: s.overall,
    areas: s.areas, ceiling: s.ceiling, skipped: s.skipped, issues: s.issues, status: s.status, error: s.error, plan: s.plan,
    findings: s.findings, unverified: s.unverified, missing: s.missing, entries: s.entries, verdicts: s.verdicts, validation: s.validation, dropped: s.dropped,
    rejected: s.rejected, events: s.events, forecast: s.forecast }
}
