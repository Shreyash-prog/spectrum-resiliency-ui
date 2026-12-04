// Configurations: environment-aware defaults (S3 destinations, GPG), one key per meaning, editable derived values,
// and the cross-environment compare helpers.
import { describe, expect, it } from 'vitest'
import regJson from './__fixtures__/registry.json'
import { applyDerivations, completeness, initialPins, listPins, seedConfig, type Registry } from './registry'
import { getPath, setPath } from './paths'
import { toCsv, toHtml, viewSummary, visibleRows, type EnvCompareResult } from './envCompare'

const base = regJson as unknown as Registry
const regFor = (env: string): Registry => ({ ...base, env, constants: { ...base.constants, ...(base.env_defaults as any)[env] } })
const S3 = base.frameworks.s3
const EH = base.frameworks.eh
const TXT = S3.presets.find((p) => p.id === 'txt_bi')!
const BLOCK = 'table_to_s3_config'
const dests = (cfg: any) => getPath(cfg, `${BLOCK}.target.destinations`) as { name: string; s3_path: string; exists_behavior: string }[]
const setDest = (cfg: any, i: number, k: string, v: unknown) => setPath(cfg, `${BLOCK}.target.destinations`, dests(cfg).map((d, j) => (j === i ? { ...d, [k]: v } : d)))
const withTable = (cfg: any, table = 'CHARTER.ACCOUNT', load = 'A') => setPath(setPath(cfg, `${BLOCK}.source.table`, table), `${BLOCK}.load.type`, load)

describe('item 3 / 6: S3 destination defaults follow the selected environment', () => {
  const expected: Record<string, [string, string]> = {
    DEV: ['s3://cci-edie-charter-integration-dev/data/bi/account/incremental', 's3://ext-pi-cox-bi/data/bi/dev/account/incremental'],
    QA: ['s3://cci-edie-charter-integration-qa/data/bi/account/incremental', 's3://ext-pi-cox-bi/data/bi/dev/account/incremental'],   // 'dev' for QA ct-prod is as given
    PROD: ['s3://cci-edie-charter-integration-prod/data/bi/account/incremental', 's3://ext-pi-cox-bi/data/bi/prd/account/incremental'],
  }
  for (const env of ['DEV', 'QA', 'PROD']) {
    it(`${env}: cx-prod and ct-prod each get their own value`, () => {
      const reg = regFor(env)
      const cfg = applyDerivations(S3, reg, withTable(seedConfig(S3, reg, TXT)), {}, new Set()).cfg
      const d = dests(cfg)
      expect(d.map((x) => x.name)).toEqual(['cx-prod', 'ct-prod'])
      expect(d.map((x) => x.s3_path)).toEqual(expected[env])
      expect(d.every((x) => x.exists_behavior === 'overwrite')).toBe(true)
    })
  }
  it('history loads use /history and <table_name> is the real table', () => {
    const reg = regFor('PROD')
    const cfg = applyDerivations(S3, reg, withTable(seedConfig(S3, reg, TXT), 'CHARTER.CONTACT_REF', 'M'), {}, new Set()).cfg
    expect(dests(cfg)[0].s3_path).toBe('s3://cci-edie-charter-integration-prod/data/bi/contact_ref/history')
    expect(dests(cfg)[1].s3_path).toBe('s3://ext-pi-cox-bi/data/bi/prd/contact_ref/history')
  })
  it('picking the other target (cx-prod -> ct-prod) switches to that environment value', () => {
    const reg = regFor('QA')
    let cfg = applyDerivations(S3, reg, withTable(seedConfig(S3, reg, TXT)), {}, new Set()).cfg
    cfg = setDest(cfg, 0, 'name', 'ct-prod')
    cfg = applyDerivations(S3, reg, cfg, {}, new Set()).cfg
    expect(dests(cfg)[0].s3_path).toBe('s3://ext-pi-cox-bi/data/bi/dev/account/incremental')
  })
  it('the field is editable: a typed path survives re-derivation, clearing it hands it back', () => {
    const reg = regFor('DEV')
    const field = `${BLOCK}.target.destinations`
    let cfg = applyDerivations(S3, reg, withTable(seedConfig(S3, reg, TXT)), {}, new Set()).cfg
    let pins = new Set<string>()
    const typed = 's3://my-own-bucket/data/x'
    cfg = setDest(cfg, 0, 's3_path', typed)
    pins = listPins(pins, field, { kind: 'edit', index: 0, key: 's3_path', value: typed })
    cfg = applyDerivations(S3, reg, cfg, {}, pins).cfg
    expect(dests(cfg)[0].s3_path).toBe(typed)
    expect(dests(cfg)[1].s3_path).toBe('s3://ext-pi-cox-bi/data/bi/dev/account/incremental')   // the other row still follows the convention
    pins = listPins(pins, field, { kind: 'edit', index: 0, key: 's3_path', value: '' })
    cfg = applyDerivations(S3, reg, setDest(cfg, 0, 's3_path', ''), {}, pins).cfg
    expect(dests(cfg)[0].s3_path).toBe('s3://cci-edie-charter-integration-dev/data/bi/account/incremental')
  })
  it('an existing config keeps its stored path when it differs from the convention', () => {
    const reg = regFor('PROD')
    const cfg = setDest(applyDerivations(S3, reg, withTable(seedConfig(S3, reg, TXT)), {}, new Set()).cfg, 0, 's3_path', 's3://legacy/x')
    const pins = initialPins(S3, reg, cfg, {})
    expect(pins.has(`${BLOCK}.target.destinations[0].s3_path`)).toBe(true)
    expect(dests(applyDerivations(S3, reg, cfg, {}, pins).cfg)[0].s3_path).toBe('s3://legacy/x')
  })
  it('list pins follow their row when rows are removed or moved', () => {
    const f = `${BLOCK}.target.destinations`
    const p = new Set([`${f}[1].s3_path`])
    expect([...listPins(p, f, { kind: 'remove', index: 0 })]).toEqual([`${f}[0].s3_path`])
    expect([...listPins(p, f, { kind: 'move', from: 1, to: 0 })]).toEqual([`${f}[0].s3_path`])
    expect([...listPins(p, f, { kind: 'remove', index: 1 })]).toEqual([])
  })
})

describe('item 2: encryption keys', () => {
  const enc = (cfg: any) => getPath(cfg, `${BLOCK}.encryption`)
  const GPG: Record<string, [string, string]> = {
    DEV: ['/opt/app/Informatica/scripts/biday1rpt_horizon/.gnupg_dev', 'A32E 5183 FE0C 32A5 7C97 A0FE 3F8D 33A0 32A6 2060'],
    QA: ['/opt/app/Informatica/scripts/biday1rpt_horizon/.gnupg_qa', 'A32E 5183 FE0C 32A5 7C97 A0FE 3F8D 33A0 32A6 2060'],
    PROD: ['/opt/app/Informatica/scripts/biday1rpt_horizon/.gnupg_prd', 'C051 37B0 AFB7 A26F 0DEB FCD3 D63C 3A7B 61CC 7D96'],
  }
  for (const env of ['DEV', 'QA', 'PROD']) {
    it(`${env}: encryption on prefills the keyring and recipient, editable`, () => {
      const reg = regFor(env)
      const cfg = applyDerivations(S3, reg, withTable(seedConfig(S3, reg, TXT)), {}, new Set()).cfg
      expect(enc(cfg)).toMatchObject({ enabled: true, gpg_home: GPG[env][0], recipient: GPG[env][1], gpg_bin: '/usr/bin/gpg' })
      // typed over -> stays
      const typed = setPath(cfg, `${BLOCK}.encryption.recipient`, 'FFFF 0000')
      const out = applyDerivations(S3, reg, typed, {}, new Set([`${BLOCK}.encryption.recipient`])).cfg
      expect(enc(out).recipient).toBe('FFFF 0000')
    })
  }
  it('encryption off: no keys are required and none are emitted', () => {
    const reg = regFor('PROD')
    const csv = S3.presets.find((p) => p.id === 'csv_payments')!
    const cfg = applyDerivations(S3, reg, withTable(seedConfig(S3, reg, csv)), {}, new Set()).cfg
    expect(enc(cfg).enabled).toBe(false)
    expect(enc(cfg)).not.toHaveProperty('recipient')
    expect(enc(cfg)).not.toHaveProperty('gpg_home')
    expect(enc(cfg)).not.toHaveProperty('gpg_bin')
    const c = completeness(S3, cfg, {}, new Set())
    expect(c.essentials.missing.some((m) => m.path.includes('encryption'))).toBe(false)
  })
  it('turning encryption off removes the auto-filled keys; turning it on fills them again', () => {
    const reg = regFor('QA')
    let cfg = applyDerivations(S3, reg, withTable(seedConfig(S3, reg, TXT)), {}, new Set()).cfg
    cfg = applyDerivations(S3, reg, setPath(cfg, `${BLOCK}.encryption.enabled`, false), {}, new Set()).cfg
    expect(enc(cfg)).toEqual({ enabled: false, type: 'gpg' })
    cfg = applyDerivations(S3, reg, setPath(cfg, `${BLOCK}.encryption.enabled`, true), {}, new Set()).cfg
    expect(enc(cfg).gpg_home).toBe(GPG.QA[0])
  })
  it('keys somebody stored while encryption is off are kept as stored', () => {
    const reg = regFor('PROD')
    const stored = withTable({ mode: 'TABLE_TO_S3', [BLOCK]: { encryption: { enabled: false, type: 'gpg', recipient: 'ABCD 1234', gpg_home: '/x/.gnupg' } } })
    const pins = initialPins(S3, reg, stored, {})
    expect(enc(applyDerivations(S3, reg, stored, {}, pins).cfg)).toMatchObject({ recipient: 'ABCD 1234', gpg_home: '/x/.gnupg' })
  })
})

describe('items 1, 4, 5: one key per meaning', () => {
  const active = (fw: typeof EH, re: RegExp) => fw.fields.filter((f) => re.test(f.path) && f.status !== 'deprecated').map((f) => f.path)
  it('EH has exactly one active dq_sql field', () => {
    expect(active(EH, /^dq_sql$/i)).toEqual(['dq_sql'])
    expect(EH.fields.find((f) => f.path === 'DQ_SQL')?.status).toBe('deprecated')
  })
  it('select_columns, additional_filter_sql and order_by_sql are not offered and never seeded', () => {
    expect(active(S3, /select_columns|additional_filter_sql|order_by_sql/)).toEqual([])
    expect(active(EH, /additional_filter_sql/)).toEqual([])
    const reg = regFor('PROD')
    const cfg = applyDerivations(S3, reg, withTable(seedConfig(S3, reg, TXT)), {}, new Set()).cfg
    const src = getPath(cfg, `${BLOCK}.source`) || {}
    for (const k of ['select_columns', 'additional_filter_sql', 'order_by_sql', 'order_by']) expect(src).not.toHaveProperty(k)
  })
})

describe('item 7: cross-environment compare helpers', () => {
  const res: EnvCompareResult = {
    left: { env: 'QA', key: { workflow_nm: 'w', mapping_nm: 'cmd_x', job_nm: 'j' } },
    right: { env: 'PROD', key: { workflow_nm: 'w', mapping_nm: 'cmd_x', job_nm: 'j' } },
    rows: [
      { path: 'a.same', status: 'same', left: 1, right: 1, env_expected: false },
      { path: 'a.bucket', status: 'changed', left: 's3://qa/x', right: 's3://prod/x', env_expected: true },
      { path: 'a.size', status: 'changed', left: '1 GB', right: '2 GB', env_expected: false },
      { path: 'a.new', status: 'added', left: undefined, right: 'v, "q"', env_expected: false },
      { path: 'a.old', status: 'removed', left: '<b>', right: undefined, env_expected: false },
    ],
    summary: { total: 5, same: 1, added: 1, removed: 1, changed: 2, differ: 4, env_expected: 1, differ_excluding_env: 3 },
  }
  it('ignoring expected env differences hides them from rows and counts', () => {
    expect(visibleRows(res, { ignoreEnv: false, onlyDiff: true }).map((r) => r.path)).toEqual(['a.bucket', 'a.size', 'a.new', 'a.old'])
    expect(visibleRows(res, { ignoreEnv: true, onlyDiff: true }).map((r) => r.path)).toEqual(['a.size', 'a.new', 'a.old'])
    expect(visibleRows(res, { ignoreEnv: true, onlyDiff: false }).length).toBe(4)
    expect(viewSummary(res, { ignoreEnv: true, onlyDiff: true })).toMatchObject({ changed: 1, added: 1, removed: 1, same: 1, differ: 3 })
  })
  it('CSV has both environments as columns and quotes values', () => {
    const csv = toCsv(res, { ignoreEnv: true, onlyDiff: true })
    expect(csv.split('\r\n')[0].replace('﻿', '')).toBe('Key,Status,QA,PROD,Expected environment difference')
    expect(csv).toContain('a.new,added,,"v, ""q"""')
    expect(csv).not.toContain('a.bucket')
  })
  it('HTML escapes values and lists the rows', () => {
    const html = toHtml(res, { ignoreEnv: false, onlyDiff: true })
    expect(html).toContain('&lt;b&gt;')
    expect(html).toContain('a.bucket')
    expect(html).toContain('QA: cmd_x')
  })
})
