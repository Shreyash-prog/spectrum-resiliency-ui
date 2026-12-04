import { describe, expect, it } from 'vitest'
import { NO_FILTER, bulk, condReady, counts, fid, filterFindings, groupFindings, improvements, newCond, stepSummary, type Finding, type FMap } from './s2tmLogic'

const F = (id: string, severity: string, type: string, target: string, extra: Partial<Finding> = {}): Finding => ({ id, severity, type, where: 'Sheet1 row 3', target, message: 'm', evidence: 'e', recommendation: 'r', source: 'studio', ...extra })
const fs = [F('1', 'high', 'length_truncation', 'EDW.A.X'), F('2', 'low', 'null_handling', 'EDW.A.Y'), F('3', 'high', 'length_truncation', 'EDW.B.Z', { source: 'glean', verified: false })]

describe('findings queue', () => {
  it('counts resolved of total', () => {
    const m: FMap = { [fid(fs[0])]: { status: 'fixed' }, [fid(fs[1])]: { status: 'dismissed', reason: 'known' } }
    expect(counts(fs, m)).toMatchObject({ resolved: 2, open: 1, unverified: 1, text: '2 of 3 resolved' })
  })
  it('filters by severity, status and unverified', () => {
    const m: FMap = { [fid(fs[0])]: { status: 'fixed' } }
    expect(filterFindings(fs, m, { ...NO_FILTER, severity: ['high'] }).map((f) => f.id)).toEqual(['1', '3'])
    expect(filterFindings(fs, m, { ...NO_FILTER, status: 'open' }).map((f) => f.id)).toEqual(['2', '3'])
    expect(filterFindings(fs, m, { ...NO_FILTER, unverified: true }).map((f) => f.id)).toEqual(['3'])
  })
  it('groups by table and by type, largest first', () => {
    expect(groupFindings(fs, 'table').map((g) => [g.label, g.items.length])).toEqual([['EDW.A', 2], ['EDW.B', 1]])
    expect(groupFindings(fs, 'type')[0]).toMatchObject({ label: 'length truncation' })
    expect(groupFindings(fs, 'none')).toHaveLength(1)
  })
  it('bulk dismiss needs a reason; fixed findings become the improvements list', () => {
    const ids = fs.map(fid)
    expect(() => bulk({}, ids, 'dismissed')).toThrow(/reason/)
    const m = bulk({}, ids.slice(0, 2), 'dismissed', { reason: 'out of scope' })
    expect(m[ids[0]]).toEqual({ status: 'dismissed', reason: 'out of scope' })
    const m2 = bulk({ [ids[0]]: { status: 'open', fix: 'Widen to 50' } }, [ids[0]], 'fixed')
    expect(improvements(fs, m2)).toEqual([{ id: ids[0], where: 'Sheet1 row 3', target: 'EDW.A.X', change: 'Widen to 50' }])
    expect(bulk(m2, [ids[0]], 'open')[ids[0]]).toEqual({ status: 'open' })
  })
})

describe('date conditions and step summaries', () => {
  it('knows when a condition is complete', () => {
    const c = newCond({ name: 'LOAD_DT', kind: 'date' })
    expect(condReady(c)).toBe(false)
    expect(condReady({ ...c, values: ['2026-10-01', '2026-10-31'] })).toBe(true)
    expect(condReady({ ...c, values: ['2026-10-01', "x' OR 1=1"] })).toBe(false)
    expect(condReady({ ...c, use_period: true })).toBe(true)
    expect(condReady({ ...c, op: 'last_days', values: ['30'] })).toBe(true)
    expect(condReady({ ...c, op: 'last_days', values: ['0'] })).toBe(false)
    expect(condReady({ ...c, kind: 'number_yyyymm', op: 'eq', values: ['202610'] })).toBe(true)
  })
  it('summarises a finished step in one line', () => {
    const base = { rows: 24, statements: 0, valid: false, pass: 0, fail: 0 }
    expect(stepSummary(0, { ...base, file: 'm.xlsx', coverage: '3 of 23 tables reachable' })).toBe('m.xlsx · 24 mapping rows · 3 of 23 tables reachable')
    expect(stepSummary(2, { ...base, statements: 12, valid: true, approvedBy: 'dana' })).toBe('12 statements · all valid · approved by dana')
    expect(stepSummary(3, { ...base, pass: 9, fail: 3 })).toBe('9 passed · 3 failed')
    expect(stepSummary(1, base)).toBe('')
  })
})

import { copyToSource } from './s2tmLogic'
describe('same filter on the source table', () => {
  it('copies only columns the source has', () => {
    const r = copyToSource([{ column: 'LOAD_DT' }, { column: 'ACTIVITY_DT' }], ['load_dt', 'ID'])
    expect(r.copied).toEqual([{ column: 'LOAD_DT' }]); expect(r.skipped).toEqual(['ACTIVITY_DT'])
  })
  it('copies nothing when the source columns are unknown', () => { expect(copyToSource([{ column: 'D' }], undefined)).toEqual({ copied: [], skipped: ['D'] }) })
})
