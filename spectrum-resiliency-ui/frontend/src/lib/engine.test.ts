import { describe, expect, it } from 'vitest'
import regJson from './__fixtures__/registry.json'
import samples from './__fixtures__/samples.json'
import { evaluate, evaluateLoose } from './derive'
import { diffPaths, getPath, setPath, unsetPath } from './paths'
import { applyDerivations, completeness, detectFramework, initialPins, purgeRules, seedConfig, type Registry } from './registry'
import { chunkLiteral, clobExpr, configText, script, statement } from './sqlgen'

const reg = regJson as unknown as Registry
const EH = reg.frameworks.eh
const S3 = reg.frameworks.s3

describe('derive templates', () => {
  const ctx = { cfg: { target: { table: 'ACCOUNT_INT', schema: 'CHARTER' }, load: { type: 'M' } }, vars: { entity: 'account' } }
  it('resolves paths, vars and filters', () => {
    expect(evaluate('ERR_{target.table|strip_suffix:_int}', ctx)).toBe('ERR_ACCOUNT')
    expect(evaluate('cmd_{$entity}_eh_{load.type|map:A=inc,M=hist}', ctx)).toBe('cmd_account_eh_hist')
    expect(evaluate('{target.schema|lower}', ctx)).toBe('charter')
  })
  it('returns null when an input is missing', () => {
    expect(evaluate('ERR_{target.missing}', ctx)).toBeNull()
    expect(evaluate('{load.type|map:X=1}', ctx)).toBeNull()
  })
  it('keeps literal braces', () => {
    expect(evaluate('{$entity}_daily_{{yyyymmdd}}.txt', ctx)).toBe('account_daily_{yyyymmdd}.txt')
  })
  it('concatenation picks the side that exists', () => {
    expect(evaluateLoose('{a.x}{b.x}', { cfg: { b: { x: 'M' } } })).toBe('M')
    expect(evaluateLoose('{a.x}{b.x}', { cfg: {} })).toBeNull()
  })
})

describe('paths', () => {
  it('set / get / unset immutably and prune empty parents', () => {
    const a = { x: { y: 1 } }
    const b = setPath(a, 'x.z.w', 2)
    expect(a).toEqual({ x: { y: 1 } })
    expect(getPath(b, 'x.z.w')).toBe(2)
    expect(unsetPath(b, 'x.z.w')).toEqual({ x: { y: 1 } })
  })
  it('diffs nested objects', () => {
    expect(diffPaths({ a: 1, b: { c: 2 } }, { a: 1, b: { c: 3 }, d: 1 })).toEqual(['b.c', 'd'])
  })
})

describe('EH smart form', () => {
  it('fills source/error/log/lock/identity from the target table alone', () => {
    let cfg = seedConfig(EH, reg)
    cfg = setPath(cfg, 'target.table', 'LINE_DETAILS')
    const r = applyDerivations(EH, reg, cfg, {}, new Set())
    expect(r.cfg.source.table).toBe('LINE_DETAILS_INT')
    expect(r.cfg.error.table).toBe('ERR_LINE_DETAILS')
    expect(r.cfg.source.schema).toBe('CHARTER')
    expect(r.cfg.logging.log_dir).toBe('/opt/app/Informatica/logs/biday1rpt_horizon_wrapper_logs/line_details')
    expect(r.cfg.lock.lock_dir).toBe(r.cfg.logging.log_dir)
    expect(r.identity.mapping_nm).toBe('cmd_line_details_eh_inc')
    expect(r.identity.workflow_nm).toBe('wf_charter_cdm_line_details_inc_load')
    expect(r.identity.job_nm).toBe('biday1rpt_line_details_eh_inc')
    expect(r.cfg.abort_on_error.email.to).toBe(r.cfg.email.to)
    expect(r.cfg.abort_on_error.enabled).toBe(true)
  })
  it('switching load type to history renames the job', () => {
    let cfg = setPath(seedConfig(EH, reg), 'target.table', 'ACCOUNT')
    cfg = setPath(cfg, 'load.type', 'M')
    const r = applyDerivations(EH, reg, cfg, {}, new Set())
    expect(r.identity.mapping_nm).toBe('cmd_account_eh_hist')
  })
  it('pinned fields are left alone', () => {
    let cfg = setPath(seedConfig(EH, reg), 'target.table', 'ACCOUNT')
    cfg = setPath(cfg, 'error.table', 'ERR_CUSTOM')
    const r = applyDerivations(EH, reg, cfg, {}, new Set(['error.table']))
    expect(r.cfg.error.table).toBe('ERR_CUSTOM')
  })
  it('existing configs: values that break convention are pinned, identity never changes', () => {
    const row = samples.eh
    const cfg = row.config_json
    const ident = { workflow_nm: row.workflow_nm, mapping_nm: row.mapping_nm, job_nm: row.job_nm }
    const pins = initialPins(EH, reg, cfg, ident)
    expect(pins.has('@mapping_nm')).toBe(true)
    // LABOR_SNAPSHOT logs to /labor, not /labor_snapshot -> must be pinned
    expect(pins.has('logging.log_dir')).toBe(true)
    const r = applyDerivations(EH, reg, cfg, ident, pins)
    expect(diffPaths(cfg, r.cfg)).toEqual([])
    expect(r.identity).toEqual(ident)
  })
  it('completeness counts only what a person must decide', () => {
    const c0 = completeness(EH, seedConfig(EH, reg), {}, new Set())
    expect(c0.pct).toBeLessThan(80)
    let cfg = setPath(seedConfig(EH, reg), 'target.table', 'ACCOUNT')
    cfg = setPath(cfg, 'dq_sql', 'SELECT 1 FROM DUAL')
    const r = applyDerivations(EH, reg, cfg, {}, new Set())
    const c1 = completeness(EH, r.cfg, r.identity, r.derived)
    expect(c1.pct).toBe(100)
    expect(c1.autoFilled).toBeGreaterThan(8)
  })
})

describe('S3 smart form', () => {
  it('detects framework by mode', () => {
    expect(detectFramework(samples.s3.config_json)).toBe('s3')
    expect(detectFramework(samples.eh.config_json)).toBe('eh')
  })
  it('a preset + source table fills folders, names, destinations and purge rules', () => {
    let cfg = seedConfig(S3, reg, S3.presets.find((p) => p.id === 'txt_bi'))
    cfg = setPath(cfg, 'table_to_s3_config.source.table', 'CHARTER.CONTACT_FUNCTION_GROUP_REF')
    const r = applyDerivations(S3, reg, cfg, {}, new Set())
    const t = r.cfg.table_to_s3_config
    expect(t.file.output_dir).toBe('/opt/app/Informatica/pc/server/infa_shared/TgtFiles/contact_function_group_ref/')
    expect(t.file.name_template).toBe('contact_function_group_ref_daily_{yyyymmdd}.txt')
    expect(t.done_file.name_template).toBe('contact_function_group_ref_daily_{yyyymmdd}.txt.done')
    expect(t.done_file.output_dir).toBe('/opt/app/Informatica/pc/server/infa_shared/TgtFiles/contact_function_group_ref/encrypted')
    expect(t.runtime.lock_dir).toBe(t.runtime.log_dir)
    // matches the real production config for the same table
    const real = samples.s3.config_json.table_to_s3_config
    expect(t.file.output_dir).toBe(real.file.output_dir)
    expect(t.file.name_template).toBe(real.file.name_template)
    expect(t.done_file.name_template).toBe(real.done_file.name_template)
    expect(t.target.destinations.map((d: { s3_path: string }) => d.s3_path)).toEqual(real.target.destinations.map((d) => d.s3_path))
    expect(r.cfg.purge.rules).toEqual(samples.s3.config_json.purge.rules)
    expect(r.identity.mapping_nm).toBe('cmd_contact_function_group_ref_s3_upload_inc')
  })
  it('purge rules need an output dir', () => {
    expect(purgeRules(S3, reg, { mode: 'TABLE_TO_S3', table_to_s3_config: {} })).toBeNull()
  })
})

describe('SQL generation', () => {
  it('chunks long CONFIG_JSON at 3999 characters', () => {
    const text = 'x'.repeat(9000)
    const chunks = chunkLiteral(text)
    expect(chunks.map((c) => c.length)).toEqual([3999, 3999, 1002])
  })
  it('never splits an escaped quote or exceeds the byte limit', () => {
    const text = "a'".repeat(3000) + 'é'.repeat(3000)
    const chunks = chunkLiteral(text, 3999)
    for (const c of chunks) {
      expect(c.length).toBeLessThanOrEqual(3999)
      expect(new TextEncoder().encode(c).length).toBeLessThanOrEqual(3999)
      expect((c.match(/'/g) || []).length % 2).toBe(0)
    }
    expect(chunks.join('').replace(/''/g, "'")).toBe(text)
  })
  it('builds TO_CLOB concatenation for real configs', () => {
    const r = samples.eh
    const sql = statement('insert', { ...r, config: r.config_json }, { table: 'CHARTER.INFA_PROCESS_METADATA_CFG' })
    const text = configText(r.config_json)
    expect(text.length).toBeGreaterThan(4000)
    expect(sql).toContain('|| TO_CLOB(')
    expect(sql).toContain("INSERT INTO CHARTER.INFA_PROCESS_METADATA_CFG")
    expect(sql).toContain("TO_DATE('2026-10-24 00:00:00', 'YYYY-MM-DD HH24:MI:SS')")
    // reassembling the literals gives back the exact JSON
    const bodies = [...sql.matchAll(/TO_CLOB\('((?:[^']|'')*)'\)/g)].map((m) => m[1].replace(/''/g, "'"))
    expect(JSON.parse(bodies.join(''))).toEqual(r.config_json)
  })
  it('short configs use one literal', () => {
    expect(clobExpr('{"a":1}')).toBe(`TO_CLOB('{"a":1}')`)
  })
  it('scripts have SET DEFINE OFF and COMMIT, update/delete target the key', () => {
    const row = { workflow_nm: "wf_o'x", mapping_nm: 'm', job_nm: 'j', config: { a: 1 } }
    const s = script('update', [row], { table: 'T' })
    expect(s).toContain('SET DEFINE OFF;')
    expect(s.trim().endsWith('COMMIT;')).toBe(true)
    expect(s).toContain("WORKFLOW_NM = 'wf_o''x'")
    expect(script('delete', [row], { table: 'T', commit: false })).not.toContain('COMMIT')
    expect(script('merge', [row], { table: 'T' })).toContain('WHEN NOT MATCHED THEN INSERT')
  })
  it('escapes non-ASCII like the backend (ensure_ascii)', () => {
    expect(configText({ a: 'é' })).toContain('\\u00e9')
  })
})
