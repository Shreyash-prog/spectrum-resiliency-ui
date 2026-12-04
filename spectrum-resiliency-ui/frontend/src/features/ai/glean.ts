// glean-uniform-v2: types, parser and report exporters for the uniform Claude
// prompt. Mirrors backend/app/services/glean_prompt.py (the source of truth
// for the prompt itself); the parser also accepts the two legacy formats.

import { CSV_BOM, csvRows } from '@/lib/csv'
import { aiName } from '@/lib/gleanBridge'

export type Severity = 'critical' | 'high' | 'medium' | 'low'
export const SEVERITIES: Severity[] = ['critical', 'high', 'medium', 'low']
export const CATEGORIES = ['completeness', 'uniqueness', 'validity', 'consistency', 'referential', 'timeliness', 'reconciliation', 'business_rule', 's2t_mapping'] as const
export type Category = (typeof CATEGORIES)[number]
export const CATEGORY_LABEL: Record<string, string> = {
  completeness: 'Completeness', uniqueness: 'Uniqueness', validity: 'Validity', consistency: 'Consistency',
  referential: 'Referential integrity', timeliness: 'Timeliness', reconciliation: 'Reconciliation',
  business_rule: 'Business rule', s2t_mapping: 'Source-to-target mapping',
}
export const DISCREPANCY_TYPES = ['mapping_mismatch', 'type_mismatch', 'length_truncation', 'null_handling', 'transformation_logic', 'missing_column', 'extra_column', 'key_mismatch', 'data_drift'] as const
export const DISCREPANCY_LABEL: Record<string, string> = {
  mapping_mismatch: 'Mapping mismatch', type_mismatch: 'Type mismatch', length_truncation: 'Length truncation',
  null_handling: 'Null handling', transformation_logic: 'Transformation logic', missing_column: 'Missing column',
  extra_column: 'Extra column', key_mismatch: 'Key mismatch', data_drift: 'Data drift',
}

export type GleanTest = {
  id: string; category: Category; type?: string | null; title: string; rationale: string; sql: string; expected: string
  severity: Severity; columns: string[]; mapping_ref?: string | null; verifies: string[]; target?: string | null
  confidence?: number | null; blocked?: string
}
export type GleanDiscrepancy = {
  id: string; type: string; source?: string | null; target?: string | null; evidence: string; impact: string; recommendation: string; severity: Severity
}
export type GleanParse = {
  format: 'uniform' | 'legacy_json' | 'legacy_blocks' | 'none'
  summary: string; tests: GleanTest[]; discrepancies: GleanDiscrepancy[]; assumptions: string[]; coverage: Record<string, any>; warnings: string[]
}

// Scenario = a test as reviewed / saved through POST /ai-reliability/scenarios
export type Scenario = {
  name: string; type: string; columns: string[]; purpose?: string; sql: string; expected_result?: string; severity?: string; confidence?: number
  status: 'ACCEPTED' | 'REJECTED' | 'PENDING'; _test?: any; _target?: string; _meta?: GleanTest
}

// ------------------------------------------------------------------ normalizers
const TYPE_TO_CATEGORY: Record<string, Category> = {
  NOT_NULL: 'completeness', NULL: 'completeness', NULLS: 'completeness', COMPLETENESS: 'completeness', MISSING: 'completeness',
  UNIQUE: 'uniqueness', PK: 'uniqueness', DUPLICATE: 'uniqueness', UNIQUENESS: 'uniqueness',
  DOMAIN: 'validity', RANGE: 'validity', REGEX: 'validity', FORMAT: 'validity', VALIDITY: 'validity', PATTERN: 'validity',
  CONSISTENCY: 'consistency', CROSS_FIELD: 'consistency',
  REFERENTIAL: 'referential', FK: 'referential', ORPHAN: 'referential', LOOKUP: 'referential',
  FRESHNESS: 'timeliness', TIMELINESS: 'timeliness', LATENCY: 'timeliness',
  VOLUME: 'reconciliation', RECONCILIATION: 'reconciliation', COUNT: 'reconciliation', ROW_COUNT: 'reconciliation',
  CUSTOM: 'business_rule', BUSINESS_RULE: 'business_rule', BUSINESS: 'business_rule',
  S2T_MAPPING: 's2t_mapping', MAPPING: 's2t_mapping', TRANSFORMATION: 's2t_mapping', DIRECT_MAPPING: 's2t_mapping', DIRECT_MOVE: 's2t_mapping', DEFAULT_VALUE: 's2t_mapping',
}
const LEGACY_TO_SEV: Record<string, Severity> = { CRITICAL: 'critical', ERROR: 'high', HIGH: 'high', WARNING: 'medium', WARN: 'medium', MEDIUM: 'medium', INFO: 'low', LOW: 'low' }
const SEV_TO_LEGACY: Record<Severity, string> = { critical: 'CRITICAL', high: 'WARNING', medium: 'WARNING', low: 'INFO' }

export function categoryOf(v: unknown, fallback: Category = 'business_rule'): Category {
  const s = String(v ?? '').trim()
  if ((CATEGORIES as readonly string[]).includes(s.toLowerCase())) return s.toLowerCase() as Category
  const key = s.toUpperCase().replace(/[\s\-/]+/g, '_')
  if (TYPE_TO_CATEGORY[key]) return TYPE_TO_CATEGORY[key]
  const hit = Object.keys(TYPE_TO_CATEGORY).find((k) => key.includes(k))
  return hit ? TYPE_TO_CATEGORY[hit] : fallback
}
export function severityOf(v: unknown): Severity {
  const s = String(v ?? '').trim()
  if ((SEVERITIES as string[]).includes(s.toLowerCase())) return s.toLowerCase() as Severity
  return LEGACY_TO_SEV[s.toUpperCase()] || 'medium'
}
function discType(v: unknown): string {
  const s = String(v ?? '').trim().toLowerCase().replace(/[\s-]+/g, '_')
  if ((DISCREPANCY_TYPES as readonly string[]).includes(s)) return s
  const hit = DISCREPANCY_TYPES.find((t) => s.includes(t.split('_')[0]))
  return hit || (/drift|stat/.test(s) ? 'data_drift' : 'transformation_logic')
}
const asList = (v: unknown): string[] => (v == null ? [] : Array.isArray(v) ? v.map((x) => String(x).trim()).filter(Boolean) : String(v).split(/[,\s]+/).filter(Boolean))
export function cleanSql(v: unknown): string {
  let s = String(v ?? '').trim().replace(/^```(?:sql)?\s*|```$/g, '').trim().replace(/\s*\n\s*\/\s*$/, '')
  while (s.endsWith(';')) s = s.slice(0, -1).trimEnd()
  return s
}

function normTest(x: any, i: number, fallback: Category = 'business_rule'): GleanTest {
  const raw = x.category ?? x.type ?? x.validation_type
  const conf = x.confidence == null || x.confidence === '' ? null : Number(x.confidence)
  return {
    id: String(x.id || x.rule_id || `T${String(i + 1).padStart(2, '0')}`),
    category: categoryOf(raw, fallback),
    type: x.type ? String(x.type).toUpperCase() : null,
    title: String(x.title || x.name || x.rule_id || `Test ${i + 1}`).trim(),
    rationale: String(x.rationale || x.purpose || x.description || x.business_logic || '').trim(),
    sql: cleanSql(x.sql ?? x.query),
    expected: String(x.expected || x.expected_result || '0 rows').trim(),
    severity: severityOf(x.severity),
    columns: asList(x.columns ?? x.column ?? x.validates).map((c) => c.toUpperCase()),
    mapping_ref: x.mapping_ref ? String(x.mapping_ref) : null,
    verifies: asList(x.verifies),
    target: x.target ? String(x.target) : null,
    confidence: conf == null || Number.isNaN(conf) ? null : conf,
  }
}
function normDisc(x: any, i: number): GleanDiscrepancy {
  return {
    id: String(x.id || `D${String(i + 1).padStart(2, '0')}`), type: discType(x.type),
    source: x.source ? String(x.source) : null, target: x.target ? String(x.target) : null,
    evidence: String(x.evidence || ''), impact: String(x.impact || ''), recommendation: String(x.recommendation || ''),
    severity: severityOf(x.severity),
  }
}

function looseJson(body: string): unknown {
  const s = body.trim().replace(/[“”]/g, '"').replace(/’/g, "'").replace(/,\s*([}\]])/g, '$1')
  return JSON.parse(s)
}

function parseBlocks(text: string): GleanTest[] {
  const blocks = [...text.matchAll(/---START---([\s\S]*?)---END---/g)].map((m) => m[1])
  return blocks.map((b, i) => {
    const get = (k: string) => (b.match(new RegExp(`${k}\\s*:\\s*([\\s\\S]*?)(?=\\n[A-Z][A-Za-z_]+\\s*:|$)`)) || [])[1]?.trim() || ''
    const ref = [get('Sheet'), get('Rule_ID')].filter(Boolean).join(' / ')
    return normTest({ rule_id: get('Rule_ID') || get('Validation_Type'), type: get('Validation_Type'), validates: get('Validates'), business_logic: get('Business_Logic'), sql: get('SQL'), target: get('Target'), mapping_ref: ref || null }, i, 's2t_mapping')
  }).filter((t) => t.sql)
}

const FIRST_WORD = /^\s*(?:\(\s*)*([A-Za-z]+)/
const DML = /\b(INSERT|UPDATE|DELETE|MERGE|DROP|ALTER|TRUNCATE|CREATE|GRANT|REVOKE|EXECUTE|BEGIN)\b/i
function guardHint(sql: string): string | undefined {
  const w = (sql.match(FIRST_WORD) || [])[1]?.toUpperCase()
  if (w !== 'SELECT' && w !== 'WITH') return `Only SELECT / WITH queries are allowed (got '${w || '?'}')`
  const noStrings = sql.replace(/'(?:[^']|'')*'/g, "''")
  if (noStrings.includes(';')) return "Only one statement is allowed (';' found inside the SQL)"
  const m = noStrings.match(DML)
  return m ? `Forbidden keyword: ${m[1].toUpperCase()}` : undefined
}

export function parseGleanResponse(text: string): GleanParse {
  const t = text || ''
  const candidates = [...t.matchAll(/```[ \t]*(?:json|JSON)?[ \t]*\n?([\s\S]*?)```/g)].map((m) => m[1])
  if (t.includes('{')) candidates.push(t.slice(t.indexOf('{'), t.lastIndexOf('}') + 1))
  if (t.includes('[')) candidates.push(t.slice(t.indexOf('['), t.lastIndexOf(']') + 1))
  let doc: any = null
  for (const c of candidates) {
    try { const d = looseJson(c); if (d && typeof d === 'object') { doc = d; break } } catch { /* next */ }
  }
  const out: GleanParse = { format: 'none', summary: '', tests: [], discrepancies: [], assumptions: [], coverage: {}, warnings: [] }
  if (doc && !Array.isArray(doc) && ('tests' in doc || 'discrepancies' in doc)) {
    out.format = 'uniform'
    out.summary = String(doc.summary || '')
    out.tests = (Array.isArray(doc.tests) ? doc.tests : []).filter((x: any) => x && typeof x === 'object').map((x: any, i: number) => normTest(x, i))
    out.discrepancies = (Array.isArray(doc.discrepancies) ? doc.discrepancies : []).filter((x: any) => x && typeof x === 'object').map(normDisc)
    out.assumptions = (Array.isArray(doc.assumptions) ? doc.assumptions : []).map(String)
    out.coverage = doc.coverage && typeof doc.coverage === 'object' ? doc.coverage : {}
  } else if (Array.isArray(doc)) {
    out.format = 'legacy_json'
    out.tests = doc.filter((x) => x && typeof x === 'object').map((x, i) => normTest(x, i))
  } else {
    const b = parseBlocks(t)
    if (b.length) { out.format = 'legacy_blocks'; out.tests = b }
  }
  const seen = new Set<string>()
  out.tests = out.tests.filter((x) => {
    if (!x.sql) { out.warnings.push(`${x.id} "${x.title}" has no SQL and was skipped`); return false }
    if (seen.has(x.id)) x.id = `${x.id}_${seen.size + 1}`
    seen.add(x.id)
    const g = guardHint(x.sql)
    if (g) { x.blocked = g; out.warnings.push(`${x.id} will not run: ${g}`) }
    return true
  })
  return out
}

export function testToScenario(t: GleanTest): Scenario {
  return {
    name: t.title, type: t.category.toUpperCase(), columns: t.columns,
    purpose: t.mapping_ref ? `${t.rationale} [mapping: ${t.mapping_ref}]`.trim() : t.rationale,
    sql: t.sql, expected_result: t.expected, severity: SEV_TO_LEGACY[t.severity], confidence: t.confidence ?? 0.7,
    status: 'PENDING', _target: t.target || undefined, _meta: t,
  }
}

/** Backward-compatible entry point used by the review flow and the e2e test. */
export function parseScenarios(text: string): Scenario[] {
  return parseGleanResponse(text).tests.map(testToScenario)
}

export function scenarioToTest(s: Scenario, i: number): GleanTest {
  if (s._meta) return { ...s._meta, title: s.name, sql: s.sql, expected: s.expected_result || s._meta.expected, columns: s.columns }
  return normTest({ id: `T${String(i + 1).padStart(2, '0')}`, title: s.name, type: s.type, purpose: s.purpose, sql: s.sql, expected: s.expected_result, severity: s.severity, columns: s.columns }, i)
}

// ------------------------------------------------------------------ report types
export type TestStatus = 'pass' | 'fail' | 'error' | 'unknown'
export type ReportTest = {
  id: string; scenario_id?: number | null; title: string; category: string; severity: Severity; status: TestStatus
  expected: string; observed: string; observed_value?: number | null; rows_returned?: number | null; rows_capped?: boolean; runtime_ms: number
  reasoning: string; rationale: string; sql: string; columns: string[]; mapping_ref?: string | null; verifies: string[]
  sample: { columns: string[]; rows: Record<string, unknown>[]; truncated: boolean }; error?: string | null
}
export type ReportDiscrepancy = GleanDiscrepancy & {
  origin: 'glean' | 'execution'; confirmed: boolean; verification: 'confirmed' | 'not_reproduced' | 'unverified'; verification_note: string; test_ids: string[]
}
export type Bucket = { total: number; passed: number; failed: number; errored: number; unknown?: number }
export type ReliabilityReportData = {
  prompt_version: string; generated_at: string
  scope: { source?: 'run' | 'evaluate'; run_id?: number; env?: string; connection?: string; schema?: string; table?: string; started_at?: string; triggered_by?: string; status?: string }
  summary: Bucket & { unknown: number; pass_rate: number; score: number; verdict: 'healthy' | 'at_risk' | 'failing' | 'no_data'; headline: string; runtime_ms: number; discrepancies: number; confirmed_discrepancies: number }
  by_severity: Record<string, Bucket>
  by_category: (Bucket & { category: string; label: string })[]
  tests: ReportTest[]; discrepancies: ReportDiscrepancy[]; glean_summary: string; assumptions: string[]; coverage: Record<string, any>
}

export const STATUS_LABEL: Record<TestStatus, string> = { pass: 'Passed', fail: 'Failed', error: 'Error', unknown: 'Unknown' }
export const VERDICT_LABEL: Record<string, string> = { healthy: 'Healthy', at_risk: 'At risk', failing: 'Failing', no_data: 'No results' }
export const VERIFICATION_LABEL: Record<string, string> = { confirmed: 'Confirmed', not_reproduced: 'Not reproduced', unverified: 'Unverified' }

// ------------------------------------------------------------------ exporters

export function reportToCsv(r: ReliabilityReportData): string {
  const head = ['id', 'title', 'category', 'severity', 'status', 'expected', 'observed', 'rows_returned', 'runtime_ms', 'reasoning', 'columns', 'mapping_ref', 'error', 'sql']
  const rows = r.tests.map((t) => [t.id, t.title, CATEGORY_LABEL[t.category] || t.category, t.severity, STATUS_LABEL[t.status], t.expected, t.observed, t.rows_returned, t.runtime_ms, t.reasoning, t.columns.join(' '), t.mapping_ref, t.error, t.sql])
  const dHead = ['discrepancy_id', 'type', 'severity', 'verification', 'origin', 'source', 'target', 'evidence', 'impact', 'recommendation', 'tests']
  const dRows = r.discrepancies.map((d) => [d.id, DISCREPANCY_LABEL[d.type] || d.type, d.severity, VERIFICATION_LABEL[d.verification], d.origin, d.source, d.target, d.evidence, d.impact, d.recommendation, d.test_ids.join(' ')])
  return CSV_BOM + csvRows([head, ...rows]) + '\r\n\r\n' + csvRows([dHead, ...dRows]) + '\r\n'
}

const esc = (v: unknown) => String(v ?? '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;')

/** Self-contained, printable HTML version of the report (light and dark). */
export function reportToHtml(r: ReliabilityReportData, title = 'Reliability report'): string {
  const s = r.summary
  const scope = [r.scope.env, r.scope.schema && r.scope.table ? `${r.scope.schema}.${r.scope.table}` : r.scope.schema, r.scope.run_id ? `run #${r.scope.run_id}` : 'unsaved tests'].filter(Boolean).join(' · ')
  const icon: Record<string, string> = { pass: '&#10004;', fail: '&#10008;', error: '&#9888;', unknown: '?' }
  const tests = r.tests.map((t) => `
    <details class="t ${t.status}"${t.status === 'fail' || t.status === 'error' ? ' open' : ''}>
      <summary><span class="pill ${t.status}">${icon[t.status]} ${STATUS_LABEL[t.status]}</span>
        <span class="sev ${t.severity}">${esc(t.severity)}</span><b>${esc(t.title)}</b>
        <span class="muted">${esc(CATEGORY_LABEL[t.category] || t.category)} · expected ${esc(t.expected)} · observed ${esc(t.observed)}</span></summary>
      <p class="why">${esc(t.reasoning)}</p>
      ${t.rationale ? `<p class="muted">${esc(t.rationale)}</p>` : ''}
      <pre>${esc(t.sql)}</pre>
      ${t.sample.rows.length ? `<table><tr>${t.sample.columns.map((c) => `<th>${esc(c)}</th>`).join('')}</tr>${t.sample.rows.slice(0, 10).map((row) => `<tr>${t.sample.columns.map((c) => `<td>${esc(row[c])}</td>`).join('')}</tr>`).join('')}</table>` : ''}
    </details>`).join('')
  const disc = r.discrepancies.map((d) => `
    <div class="d ${d.severity}">
      <div><span class="sev ${d.severity}">${esc(d.severity)}</span> <b>${esc(DISCREPANCY_LABEL[d.type] || d.type)}</b>
        <span class="pill ${d.verification === 'confirmed' ? 'fail' : d.verification === 'not_reproduced' ? 'pass' : 'unknown'}">${esc(VERIFICATION_LABEL[d.verification])}</span>
        <span class="muted">${esc(d.id)} · ${d.origin === 'glean' ? `reported by ${aiName()}` : 'found by execution'}</span></div>
      ${d.source || d.target ? `<p class="muted">Source: ${esc(d.source || '-')} · Target: ${esc(d.target || '-')}</p>` : ''}
      <p><b>Evidence.</b> ${esc(d.evidence)}</p>${d.impact ? `<p><b>Impact.</b> ${esc(d.impact)}</p>` : ''}${d.recommendation ? `<p><b>Recommendation.</b> ${esc(d.recommendation)}</p>` : ''}
      <p class="muted">${esc(d.verification_note)}</p>
    </div>`).join('')
  return `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>${esc(title)}</title>
<style>
:root{--bg:#f8fafc;--card:#fff;--ink:#0f172a;--mut:#64748b;--line:#e2e8f0;--ok:#059669;--warn:#d97706;--bad:#dc2626;--info:#0284c7}
@media (prefers-color-scheme:dark){:root{--bg:#0b1220;--card:#111a2e;--ink:#e2e8f0;--mut:#94a3b8;--line:#1e293b;--ok:#34d399;--warn:#fbbf24;--bad:#f87171;--info:#38bdf8}}
body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.5 system-ui,sans-serif;padding:24px}main{max-width:1000px;margin:auto}
h1{font-size:22px;margin:0}.muted{color:var(--mut)}.card{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:16px;margin:12px 0}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:10px}.kpi{border:1px solid var(--line);border-radius:12px;padding:10px;background:var(--card)}.kpi b{font-size:24px;display:block}
.pill{display:inline-block;border-radius:999px;padding:1px 9px;font-size:12px;font-weight:600;border:1px solid currentColor}
.pass{color:var(--ok)}.fail{color:var(--bad)}.error{color:var(--warn)}.unknown{color:var(--mut)}
.sev{display:inline-block;border-radius:6px;padding:0 6px;font-size:11.5px;font-weight:700;text-transform:capitalize;color:#fff}
.sev.critical{background:var(--bad)}.sev.high{background:var(--warn)}.sev.medium{background:var(--info)}.sev.low{background:var(--mut)}
details.t{background:var(--card);border:1px solid var(--line);border-left:4px solid currentColor;border-radius:12px;margin:8px 0;padding:10px 14px}
details.t summary{cursor:pointer;display:flex;gap:8px;flex-wrap:wrap;align-items:center;color:var(--ink)}
.why{font-weight:600;color:var(--ink)}pre{background:var(--bg);border:1px solid var(--line);border-radius:8px;padding:10px;overflow:auto;font-size:12px;color:var(--ink)}
table{border-collapse:collapse;font-size:12px;color:var(--ink)}td,th{border:1px solid var(--line);padding:3px 6px;text-align:left}
.d{background:var(--card);border:1px solid var(--line);border-left:4px solid var(--mut);border-radius:12px;padding:12px 14px;margin:8px 0}
.d.critical{border-left-color:var(--bad)}.d.high{border-left-color:var(--warn)}.d.medium{border-left-color:var(--info)}
</style></head><body><main>
<h1>${esc(title)}</h1><p class="muted">${esc(scope)} · generated ${esc(r.generated_at)} · prompt v${esc(r.prompt_version)}</p>
<div class="card"><p><b>${esc(VERDICT_LABEL[s.verdict])} · score ${s.score}/100 · pass rate ${s.pass_rate}%</b></p><p>${esc(s.headline)}</p>${r.glean_summary ? `<p class="muted">${esc(r.glean_summary)}</p>` : ''}
<div class="kpis"><div class="kpi">Tests<b>${s.total}</b></div><div class="kpi pass">Passed<b>${s.passed}</b></div><div class="kpi fail">Failed<b>${s.failed}</b></div><div class="kpi error">Errors<b>${s.errored}</b></div><div class="kpi">Discrepancies<b>${s.discrepancies}</b>${s.confirmed_discrepancies} confirmed</div></div></div>
<h2>Discrepancies</h2>${disc || '<p class="muted">None reported.</p>'}
<h2>Tests</h2>${tests}
${r.assumptions.length ? `<h2>Assumptions</h2><ul>${r.assumptions.map((a) => `<li>${esc(a)}</li>`).join('')}</ul>` : ''}
</main></body></html>`
}
