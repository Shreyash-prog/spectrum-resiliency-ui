// Configurations "Generate with AI": a generated config becomes a form draft the way the form builds one (defaults, then derivations),
// fields the model set carry the AI mark until the person changes them, unsure fields are kept, duplicates are flagged and never overwritten,
// and only drafts that pass their checks can be saved.
import { describe, expect, it } from 'vitest'
import regJson from '@/lib/__fixtures__/registry.json'
import { getPath, setPath } from '@/lib/paths'
import type { Registry } from '@/lib/registry'
import { chunk, countTargets, fieldOf, flagDuplicates, isAiValue, isUnsure, markCounts, mergeDraft, notSavable, overlay, reviewScript, savable, targetList, type ReviewDraft, type ServerDraft } from './aiGenerate'

const base = regJson as unknown as Registry
const regFor = (env: string): Registry => ({ ...base, env, constants: { ...base.constants, ...(base.env_defaults as any)[env] } })
const EH = base.frameworks.eh
const S3 = base.frameworks.s3
const ehDraft = (over: Partial<ServerDraft> = {}): ServerDraft => ({
  name: 'BILLING', ok: true, config: { load: { type: 'A' }, target: { schema: 'CHARTER', table: 'BILLING' }, dq_sql: 'SELECT 1 FROM DUAL', email: { to: 'dq@cox.com' } },
  unsure: ['dq_sql'], notes: ['like the sample'], assumptions: ['daily'], dropped: [{ path: 'invented', why: 'unknown key: not in the field registry' }], ...over })
const lintOk = { framework: 'eh' as const, issues: [], ok: true, counts: { error: 0, warning: 0, info: 0 } }

describe('a generated config fills the form as a draft', () => {
  it('lays the generated values over the form defaults and lets the form derive the rest', () => {
    const d = mergeDraft(EH, regFor('DEV'), 'eh', ehDraft(), 'd1')
    expect(d.ok).toBe(true)
    expect(getPath(d.cfg, 'target.table')).toBe('BILLING')
    expect(getPath(d.cfg, 'source.table')).toBe('BILLING_INT')                 // the form's convention, not something the model wrote
    expect(getPath(d.cfg, 'error.table')).toBe('ERR_BILLING')
    expect(getPath(d.cfg, 'load.granularity')).toBe('daily')                   // a registry default the model left out
    expect(d.ident.mapping_nm).toBe('cmd_billing_eh_inc')                      // named by the form from the table and the load type
    expect(d.pins.some((p) => p.startsWith('@'))).toBe(false)                  // so the names keep following the table while the person edits
    expect(d.status).toBe('review')
  })
  it('marks what the model set, and nothing the form filled by itself', () => {
    const d = mergeDraft(EH, regFor('DEV'), 'eh', ehDraft(), 'd1')
    expect(Object.keys(d.ai).sort()).toEqual(['dq_sql', 'email.to', 'load.type', 'target.schema', 'target.table'])
    expect(isAiValue(d.ai, 'target.table', d.cfg)).toBe(true)
    expect(isAiValue(d.ai, 'source.table', d.cfg)).toBe(false)                 // derived by the form: not an AI value
    expect(isUnsure(d.unsure, 'dq_sql')).toBe(true)
    expect(markCounts(d)).toEqual({ ai: 5, unsure: 1 })
  })
  it('drops the AI mark from a field as soon as the person changes it, and keeps it on the others', () => {
    const d = mergeDraft(EH, regFor('DEV'), 'eh', ehDraft(), 'd1')
    const edited = setPath(d.cfg, 'email.to', 'team@cox.com')
    expect(isAiValue(d.ai, 'email.to', edited)).toBe(false)
    expect(isAiValue(d.ai, 'target.table', edited)).toBe(true)
    expect(markCounts({ ...d, cfg: edited }).ai).toBe(4)
  })
  it('keeps a derivable value the model gave on purpose, and row names only when the model supplied them', () => {
    const d = mergeDraft(EH, regFor('DEV'), 'eh', ehDraft({ config: { ...ehDraft().config, source: { table: 'BILLING_STG' } }, identity: { job_nm: 'my_special_job' } }), 'd1')
    expect(getPath(d.cfg, 'source.table')).toBe('BILLING_STG')
    expect(d.pins).toContain('source.table')
    expect(d.ident.job_nm).toBe('my_special_job')
    expect(d.pins).toContain('@job_nm')
    expect(d.ident.mapping_nm).toBe('cmd_billing_eh_inc')                      // the other names still come from the form
  })
  it('S3 paths come from the selected environment, never from the model', () => {
    const cfg = { mode: 'TABLE_TO_S3', table_to_s3_config: { load: { type: 'A' }, source: { table: 'CHARTER.ACCOUNT' }, target: { destinations: [{ name: 'cx-prod', upload_variant: 'COMPRESSED' }] } } }
    const qa = mergeDraft(S3, regFor('QA'), 's3', { name: 'ACCOUNT', ok: true, config: cfg, unsure: ['table_to_s3_config.target.destinations[0].upload_variant'] }, 'd1')
    const dest = getPath(qa.cfg, 'table_to_s3_config.target.destinations')
    expect(dest[0].s3_path).toBe('s3://cci-edie-charter-integration-qa/data/bi/account/incremental')
    expect(qa.unsure).toEqual(['table_to_s3_config.target.destinations'])     // a list item is shown on its field
    expect(isAiValue(qa.ai, 'table_to_s3_config.target.destinations', qa.cfg)).toBe(true)
    expect(fieldOf(S3, 'table_to_s3_config.target.destinations[0].name')).toBe('table_to_s3_config.target.destinations')
    expect(fieldOf(S3, 'nope.nothing')).toBeNull()
  })
  it('a target that produced nothing is a failed row, not a missing one', () => {
    const d = mergeDraft(EH, regFor('DEV'), 'eh', { name: 'T9', ok: false, config: null, error: 'The model returned no config for this target.' }, 'd9')
    expect(d.ok).toBe(false)
    expect(d.status).toBe('failed')
    expect(notSavable(d)).toBe('The model returned no config for this target.')
  })
  it('overlay merges objects and replaces lists without touching its inputs', () => {
    const a = { x: { y: 1, z: [1, 2] }, k: 1 }
    expect(overlay(a, { x: { z: [9] }, n: 2 })).toEqual({ x: { y: 1, z: [9] }, k: 1, n: 2 })
    expect(a.x.z).toEqual([1, 2])
  })
})

describe('review list: duplicates and what may be saved', () => {
  const mk = (id: string, table: string, over: Partial<ReviewDraft> = {}): ReviewDraft =>
    ({ ...mergeDraft(EH, regFor('DEV'), 'eh', ehDraft({ name: table, config: { ...ehDraft().config, target: { schema: 'CHARTER', table } } }), id), lint: lintOk, ...over })
  it('flags a name that already exists and a name used twice in the list', () => {
    const drafts = flagDuplicates([mk('a', 'BILLING'), mk('b', 'USAGE'), mk('c', 'USAGE'), mk('d', 'ORDERS')], new Set(['WF_CHARTER_CDM_BILLING_INC_LOAD|cmd_billing_eh_inc|biday1rpt_billing_eh_inc']))
    expect(drafts.map((d) => !!d.duplicate)).toEqual([true, false, true, false])
    expect(drafts[0].duplicate).toContain('not overwritten')
    expect(notSavable(drafts[0])).toContain('already exists')
    expect(savable(drafts).map((d) => d.id)).toEqual(['b', 'd'])
  })
  it('a discarded draft frees its name, and errors or missing checks block saving', () => {
    const drafts = flagDuplicates([mk('a', 'USAGE', { status: 'discarded' }), mk('b', 'USAGE')], new Set())
    expect(drafts[1].duplicate).toBeUndefined()
    expect(notSavable(drafts[0])).toBe('Discarded')
    expect(notSavable(mk('x', 'T1', { lint: null }))).toBe('Not checked yet')
    expect(notSavable(mk('x', 'T1', { lint: { ...lintOk, ok: false, counts: { error: 2, warning: 0, info: 0 } } }))).toBe('2 errors to fix')
    expect(notSavable(mk('x', 'T1', { status: 'saved' }))).toBe('Already saved')
    expect(notSavable(mk('x', 'T1'))).toBeNull()
  })
})

describe('targets and the statement review script', () => {
  it('reads one target per line from a list or a pasted table', () => {
    const text = 'table, load type\nCHARTER.BILLING, A, daily\nCHARTER.USAGE | M\n\n# note\ncharter.billing, A\n|---|---|\nORDERS\thist'
    expect(countTargets(text)).toBe(3)
    expect(targetList(text)).toEqual([{ name: 'CHARTER.BILLING', details: 'A, daily' }, { name: 'CHARTER.USAGE', details: 'M' }, { name: 'ORDERS', details: 'hist' }])
    expect(chunk([1, 2, 3, 4, 5], 2)).toEqual([[1, 2], [3, 4], [5]])
  })
  it('builds a script for review that says nothing ran and never ends in a live COMMIT', () => {
    const s = reviewScript('delete', [{ sql: "DELETE FROM T WHERE JOB_NM = 'a';", target: 'a', why: 'retired', ok: true, problems: [], row_count: 1 },
      { sql: "DELETE FROM T WHERE JOB_NM = 'b'", target: 'b', why: '', ok: true, problems: [], row_count: null }], { env: 'QA', table: 'CHARTER.T', engine: 'Kiro' })
    expect(s).toContain('drafted with Kiro for review')
    expect(s).toContain('Nothing has been executed')
    expect(s).toContain("-- a | retired\n-- rows matched now: 1\nDELETE FROM T WHERE JOB_NM = 'a';")
    expect(s).toContain('-- rows matched now: not checked')
    expect(s.split('\n').filter((l) => /^\s*COMMIT/i.test(l))).toEqual([])
    expect((s.match(/;$/gm) || []).length).toBe(2)
  })
})

describe('hand-off to the full editor', () => {
  it('keeps the draft for the same framework until it is cleared', async () => {
    const mem = new Map<string, string>()
    ;(globalThis as any).sessionStorage = { getItem: (k: string) => mem.get(k) ?? null, setItem: (k: string, v: string) => { mem.set(k, v) }, removeItem: (k: string) => { mem.delete(k) } }
    const { clearForEditor, fieldMark, stashForEditor, takeForEditor } = await import('./aiGenerate')
    const d = mergeDraft(EH, regFor('DEV'), 'eh', ehDraft(), 'd1')
    stashForEditor({ fw: 'eh', name: d.name, engine: 'Kiro', cfg: d.cfg, ident: d.ident, pins: d.pins, ai: d.ai, unsure: d.unsure, dropped: d.dropped, notes: d.notes, assumptions: d.assumptions })
    expect(takeForEditor('s3')).toBeNull()
    const h = takeForEditor('eh')!
    expect(h.engine).toBe('Kiro')
    expect(fieldMark(h, 'dq_sql', h.cfg)).toBe('unsure')                      // unsure wins over the AI mark
    expect(fieldMark(h, 'target.table', h.cfg)).toBe('ai')
    expect(fieldMark(h, 'target.table', setPath(h.cfg, 'target.table', 'OTHER'))).toBeNull()
    expect(fieldMark(null, 'target.table', h.cfg)).toBeNull()
    expect(takeForEditor('eh')).not.toBeNull()                                 // a reload shows it again
    clearForEditor()
    expect(takeForEditor('eh')).toBeNull()
  })
})
