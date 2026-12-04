import { describe, expect, it } from 'vitest'
import { countTrust, isCited, parseTrust } from './trust'

describe('trust labels', () => {
  const text = '**Answer** The patch double counts.\n\n- August is overstated by $618K {verified} (Q-12)\n- Customers kept {inferred}\n- SBPP4 not visible {open}\n\nNext steps follow.'
  it('splits labelled findings from untagged runs', () => {
    const c = parseTrust(text)
    expect(c.filter((x) => x.trust).map((x) => x.trust)).toEqual(['verified', 'inferred', 'open'])
    expect(c[0].trust).toBeUndefined()
    expect(c.find((x) => x.trust === 'verified')!.text).toContain('(Q-12)')
    expect(c.find((x) => x.trust === 'verified')!.text).not.toContain('{verified}')
  })
  it('counts each label', () => { expect(countTrust(parseTrust(text))).toEqual({ verified: 1, inferred: 1, open: 1 }) })
  it('leaves text without labels as one chunk', () => { expect(parseTrust('plain\nanswer')).toEqual([{ text: 'plain\nanswer' }]) })
})

import { cleanLink, LINK_RX } from './dblinks'
import { snapshotOf } from './evidence'
describe('database links', () => {
  it('validates typed names as Oracle identifiers', () => {
    expect(LINK_RX.test(cleanLink(' pedw_read_only.world '))).toBe(true)
    expect(LINK_RX.test('bad name')).toBe(false); expect(LINK_RX.test('x;drop')).toBe(false); expect(LINK_RX.test('1abc')).toBe(false)
  })
  it('keeps snapshot detection unchanged', () => { expect(snapshotOf("WHERE snapshot_dt = DATE '2026-11-03'")).toBe('2026-11-03') })
  it('never splits a code fence or a table, and strips the tag from inside them', () => {
    const t = 'Intro\n```sql\nSELECT 1 {verified}\n```\n| a | b |\n|---|---|\n| 1 | 2 {open} |\nTail {inferred}'
    const c = parseTrust(t)
    expect(c.filter((x) => x.trust).map((x) => x.trust)).toEqual(['inferred'])
    expect(c[0].text).toContain('SELECT 1')
    expect(c[0].text).not.toContain('{verified}')
    expect(c[0].text).toContain('| 1 | 2 |')
    expect(c[0].text).toContain('```sql')
  })
  it('strips every tag on a line and keeps the least certain one', () => {
    const c = parseTrust('Revenue fell {verified} but the cause is unclear {open}')
    expect(c).toEqual([{ text: 'Revenue fell but the cause is unclear', trust: 'open' }])
  })
  it('knows whether a finding cites a query', () => {
    expect(isCited('August is overstated (Q-12)')).toBe(true)
    expect(isCited('see J-HRZ-3')).toBe(true)
    expect(isCited('August is overstated')).toBe(false)
  })
})
