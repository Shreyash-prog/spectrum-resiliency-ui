import { describe, expect, it } from 'vitest'
import { blockReason, counts, filterRows, headline, normalizeIdent, normalizeLink, removalWarning, renameKeys, rowState, schemaSuggestions, type Inv, type Reach } from './inventoryLogic'

const inv = (name: string, roles: string[] = ['source']): Inv => ({ name, schema: name.split('.')[0], table: name.split('.')[1], roles, rows: 1, mapped_columns: 1, where: [] })
const T = [inv('CHARTER.TGT', ['target']), inv('EDW.A'), inv('EDW.B'), inv('NA.C')]
const R: Record<string, Reach> = {
  'CHARTER.TGT': { name: 'CHARTER.TGT', status: 'direct', via: null, tried: [] },
  'EDW.A': { name: 'EDW.A', status: 'error', via: null, tried: ['L'], reason: 'the database could not be reached', reason_code: 'network', code: 'ORA-12541', next: ['retry', 'remove'] },
  'EDW.B': { name: 'EDW.B', status: 'link', via: 'MY.LINK', tried: ['MY.LINK'], typed: true },
  'NA.C': { name: 'NA.C', status: 'invalid', via: null, tried: [] },
}
const states = (removed: string[] = []) => Object.fromEntries(T.map((t) => [t.name, rowState(t, R[t.name], new Set(removed))]))

describe('link and identifier typing', () => {
  it('normalises what was typed', () => { expect(normalizeLink(' @pedw_read_only.world ')).toBe('PEDW_READ_ONLY.WORLD'); expect(normalizeLink('pedw')).toBe('PEDW') })
  it('refuses anything that is not a link name', () => { for (const bad of ['', 'A B', "X'; DROP", 'L@X', '1ABC', 'A..B', 'L;SELECT 1', '"Q"', 'A'.repeat(200)]) expect(normalizeLink(bad)).toBe('') })
  it('schemas and tables typed by hand must be real names, not placeholders', () => { expect(normalizeIdent('edw')).toBe('EDW'); expect(normalizeIdent('NA')).toBe(''); expect(normalizeIdent('a b')).toBe(''); expect(normalizeIdent('x;y')).toBe('') })
})

describe('row state', () => {
  it('says why a check failed and what to do next', () => {
    const s = rowState(T[1], R['EDW.A'], new Set())
    expect(s.kind).toBe('attention'); expect(s.label).toBe('Could not check'); expect(s.reason).toContain('could not be reached'); expect(s.code).toBe('ORA-12541'); expect(s.next).toEqual(['retry', 'remove'])
  })
  it('a typed link that passed is ok and says so', () => { const s = rowState(T[2], R['EDW.B'], new Set()); expect(s.kind).toBe('ok'); expect(s.via).toBe('MY.LINK'); expect(s.note).toContain('typed') })
  it('a link used anyway stays flagged', () => { const s = rowState(T[2], { ...R['EDW.B'], forced: true, reason: 'used anyway: x' }, new Set()); expect(s.kind).toBe('attention'); expect(s.note).toContain('used anyway') })
  it('an NA schema offers to fix the name', () => { const s = rowState(T[3], R['NA.C'], new Set()); expect(s.label).toBe('Fix the name'); expect(s.next).toContain('schema'); expect(s.reason).toContain('valid Oracle name') })
  it('a removed table is greyed and offers add back, whatever the check said', () => { const s = rowState(T[1], R['EDW.A'], new Set(['EDW.A'])); expect(s.kind).toBe('removed'); expect(s.next).toEqual(['add_back']) })
  it('no answer yet is pending', () => { expect(rowState(T[0], undefined, new Set()).kind).toBe('pending') })
})

describe('counts, headline and blocking', () => {
  it('counts live and updates when a table is removed', () => {
    let c = counts(T, states())
    expect(c).toMatchObject({ total: 4, inTest: 4, reachable: 2, attention: 2, removed: 0, targetsLeft: 1 })
    expect(headline(c, false)).toBe('2 of 4 tables reachable. 2 need a link, a schema or a retry.')
    c = counts(T, states(['EDW.A', 'NA.C']))
    expect(c).toMatchObject({ inTest: 2, reachable: 2, attention: 0, removed: 2 })
    expect(headline(c, false)).toBe('2 of 2 tables reachable. 2 removed from the test.')
    expect(blockReason(c, false)).toBe('')
  })
  it('blocks while tables need attention and says how to get unblocked', () => { expect(blockReason(counts(T, states()), false)).toContain('2 table(s) need a link') })
  it('blocks when no target remains', () => {
    const c = counts(T, states(['CHARTER.TGT']))
    expect(c.targetsLeft).toBe(0); expect(blockReason(c, false)).toContain('Every target table was removed')
  })
  it('does not block while still checking', () => { const c = counts(T, Object.fromEntries(T.map((t) => [t.name, rowState(t, undefined, new Set())]))); expect(blockReason(c, true)).toContain('Checking'); expect(headline(c, true)).toContain('Checking') })
})

describe('removal warning', () => {
  it('warns about the table under test', () => {
    expect(removalWarning(T, new Set(), ['EDW.A'])).toBe('')
    expect(removalWarning(T, new Set(), ['CHARTER.TGT'])).toBe('This is the table under test: removing it leaves no tests.')
    const two = [...T, inv('CHARTER.TGT2', ['target'])]
    expect(removalWarning(two, new Set(), ['CHARTER.TGT'])).toContain('its checks will not be written')
  })
})

describe('filters and search', () => {
  it('filters by what needs attention, what is reachable, what was removed, and by name', () => {
    const st = states(['EDW.B'])
    const names = (f: 'all' | 'attention' | 'reachable' | 'removed', q = '') => filterRows(T, st, f, q).map((t) => t.name)
    expect(names('all')).toHaveLength(4); expect(names('attention')).toEqual(['EDW.A', 'NA.C']); expect(names('reachable')).toEqual(['CHARTER.TGT']); expect(names('removed')).toEqual(['EDW.B'])
    expect(names('all', 'edw')).toEqual(['EDW.A', 'EDW.B'])
  })
})

describe('renaming a table', () => {
  it('moves its saved link choice, forced flag and removal to the new name', () => {
    const r = renameKeys({ schema_default: {}, tables: { 'NA.C': 'MY.LINK' }, forced: ['NA.C'] }, ['NA.C'], 'NA.C', 'EDW.C')
    expect(r.access.tables).toEqual({ 'EDW.C': 'MY.LINK' }); expect(r.access.forced).toEqual(['EDW.C']); expect(r.removed).toEqual(['EDW.C'])
  })
  it('suggests schemas seen in the workbook first, never placeholders', () => { expect(schemaSuggestions(T, ['PSTAGE', 'edw'])).toEqual(['CHARTER', 'EDW', 'PSTAGE']) })
})
