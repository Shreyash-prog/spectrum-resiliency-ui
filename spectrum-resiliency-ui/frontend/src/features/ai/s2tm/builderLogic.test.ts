import { describe, expect, it } from 'vitest'
import { builderPosition, builderRunning, builderSummary, generationStall } from './builderLogic'
import { canContinueWithout, generateBlock, leaveOutBody, needFix, counts, rowState, type Inv, type Reach } from './inventoryLogic'

const f = (o = {}) => ({ scanned: false, scanning: false, tablesOk: false, checking: false, generating: false, tests: 0, ...o })
const inv = (name: string, roles = ['source']): Inv => ({ name, schema: name.split('.')[0], table: name.split('.')[1], roles, rows: 1, mapped_columns: 1, where: [] })
const T = [inv('A.T', ['target']), inv('A.S'), inv('B.S')]
const st = (r: Record<string, Reach>, removed: string[] = []) => Object.fromEntries(T.map((t) => [t.name, rowState(t, r[t.name], new Set(removed))]))
const ok = (n: string): Reach => ({ name: n, status: 'direct', via: null, tried: [] })
const bad = (n: string): Reach => ({ name: n, status: 'unresolved', via: null, tried: [] })

describe('builder position', () => {
  it('starts at upload, moves with the work', () => {
    expect(builderPosition(f())).toEqual({ current: 0, furthest: 0 })
    expect(builderPosition(f({ scanned: true, checking: true }))).toEqual({ current: 1, furthest: 1 })
    expect(builderPosition(f({ scanned: true, tablesOk: true }))).toEqual({ current: 2, furthest: 2 })
    expect(builderPosition(f({ scanned: true, tablesOk: true, generating: true }))).toEqual({ current: 2, furthest: 2 })
    expect(builderPosition(f({ scanned: true, tests: 5 }))).toEqual({ current: 3, furthest: 3 })
  })
  it('the clock sits on the working step', () => {
    expect(builderRunning(f({ scanning: true }))).toBe(0); expect(builderRunning(f({ scanned: true, checking: true }))).toBe(1); expect(builderRunning(f({ scanned: true, generating: true }))).toBe(2); expect(builderRunning(f({ scanned: true }))).toBeUndefined()
  })
  it('a long generation is not called slow early', () => { expect(generationStall(25 * 60)).toBe('ok'); expect(generationStall(40 * 60)).toBe('slow') })
  it('summaries', () => { expect(builderSummary(1, { tables: 14, inTest: 11, removed: 3, tests: 0, withheld: 0 })).toBe('11 of 14 tables in the test, 3 removed'); expect(builderSummary(2, { tables: 0, inTest: 0, removed: 0, tests: 9, withheld: 2 })).toBe('9 tests, 2 unverified') })
})

describe('shared generate rule', () => {
  it('explains in plain words and names the fix', () => {
    const s = st({ 'A.T': ok('A.T'), 'A.S': bad('A.S'), 'B.S': bad('B.S') })
    expect(needFix(s)).toEqual(['A.S', 'B.S'])
    expect(generateBlock(counts(T, s), s)).toBe('2 tables still need a schema or database link: fix them in the table list above')
    expect(canContinueWithout(counts(T, s), s)).toBe(true)
  })
  it('clear when everything is fine, blocked while a date filter is incomplete or no target is left', () => {
    const s = st({ 'A.T': ok('A.T'), 'A.S': ok('A.S'), 'B.S': ok('B.S') })
    expect(generateBlock(counts(T, s), s)).toBe(''); expect(generateBlock(counts(T, s), s, true)).toContain('date filter')
    const g = st({ 'A.T': ok('A.T'), 'A.S': ok('A.S'), 'B.S': ok('B.S') }, ['A.T'])
    expect(generateBlock(counts(T, g), g)).toContain('under test was removed'); expect(canContinueWithout(counts(T, g), g)).toBe(false)
  })
  it('cannot continue without when nothing else is reachable', () => {
    const s = st({ 'A.T': bad('A.T'), 'A.S': bad('A.S'), 'B.S': bad('B.S') })
    expect(canContinueWithout(counts(T, s), s)).toBe(false)
  })
  it('waits while checking', () => { const s = st({}); expect(generateBlock(counts(T, s), s)).toContain('Checking') })
})

describe('leave-out dialog text', () => {
  it('lists the tables and says where they come back', () => {
    const t = leaveOutBody(['A.S', 'B.S'], true)
    expect(t).toContain('A.S\nB.S'); expect(t).toContain('in the report'); expect(leaveOutBody(['A.S'], false)).not.toContain('in the report')
  })
})
