import { describe, expect, it } from 'vitest'
import { canEditNote, chipState, formError, formOf, isDirty, linkChip, linkShown, noteError, noteMeta, reachOptions, repoLabel, switchHint, testFor, type EtlRepo, type LineageNote } from './etlRepoState'

const repo = (over: Partial<EtlRepo> = {}): EtlRepo => ({
  schema: 'INFAREP', link: '', enabled: false, saved: false, label: 'INFAREP', visible_links: ['ODS_ETL_CONTROL.WORLD', 'PEDW_READ_ONLY.WORLD'],
  link_shown_by_database: true, defaults: { schema: 'INFAREP', link: '', enabled: false }, ...over,
})

describe('ETL repository form', () => {
  it('starts from the saved setting, or INFAREP reached directly and off', () => {
    expect(formOf(null)).toEqual({ schema: 'INFAREP', link: '', enabled: false })
    expect(formOf(repo({ schema: 'PC_REPO', link: 'ODS_ETL_CONTROL.WORLD', enabled: true }))).toEqual({ schema: 'PC_REPO', link: 'ODS_ETL_CONTROL.WORLD', enabled: true })
  })

  it('accepts a plain schema and a link the database shows, and says what is wrong otherwise', () => {
    const vis = repo().visible_links
    expect(formError({ schema: 'infarep', link: '', enabled: true }, vis)).toBe('')
    expect(formError({ schema: 'INFAREP', link: 'ods_etl_control', enabled: true }, vis)).toBe('')          // the short form of a shown name.WORLD link
    expect(formError({ schema: '', link: '', enabled: false }, vis)).toMatch(/schema/)
    expect(formError({ schema: 'INFA REP; DROP', link: '', enabled: false }, vis)).toMatch(/letters, digits/)
    expect(formError({ schema: 'INFAREP', link: 'X@Y', enabled: false }, vis)).toMatch(/not a valid database link/)
    expect(formError({ schema: 'INFAREP', link: 'OTHER_LINK', enabled: false }, vis)).toMatch(/does not show a link called OTHER_LINK/)
  })

  it('offers this connection directly, then the visible links, and keeps a saved link that vanished (marked)', () => {
    const o = reachOptions(['ODS_ETL_CONTROL.WORLD'], 'GONE_LINK')
    expect(o.map((x) => x.value)).toEqual(['', 'ODS_ETL_CONTROL.WORLD', 'GONE_LINK'])
    expect(o[0].label).toBe('This connection directly')
    expect(o[2].missing).toBe(true)
    expect(reachOptions(['ODS_ETL_CONTROL.WORLD'], 'ODS_ETL_CONTROL')).toHaveLength(2)
    expect(linkShown('', [])).toBe(true)
  })

  it('knows when there is something to save', () => {
    const saved = repo({ saved: true, enabled: true, link: 'ODS_ETL_CONTROL.WORLD' })
    expect(isDirty(formOf(saved), saved)).toBe(false)
    expect(isDirty({ ...formOf(saved), enabled: false }, saved)).toBe(true)
    expect(isDirty({ ...formOf(saved), schema: 'pc_repo' }, saved)).toBe(true)
    expect(isDirty({ schema: 'infarep', link: '', enabled: false }, repo())).toBe(false)                      // case is not a change
  })

  it('a test result goes stale when the schema or the link is edited', () => {
    const tested = { schema: 'INFAREP', link: 'ODS_ETL_CONTROL.WORLD', result: { ok: true, message: 'Connected: 12 folders' } }
    expect(testFor({ schema: 'infarep', link: 'ODS_ETL_CONTROL.WORLD', enabled: true }, tested)?.ok).toBe(true)
    expect(testFor({ schema: 'INFAREP', link: '', enabled: true }, tested)).toBeNull()
    expect(testFor({ schema: 'OTHER', link: 'ODS_ETL_CONTROL.WORLD', enabled: true }, tested)).toBeNull()
    expect(testFor({ schema: 'INFAREP', link: '', enabled: true }, null)).toBeNull()
  })

  it('says plainly what on and off mean, and what is not yet known', () => {
    expect(switchHint({ schema: 'INFAREP', link: '', enabled: false }, null).tone).toBe('muted')
    expect(switchHint({ schema: 'INFAREP', link: '', enabled: true }, null)).toMatchObject({ tone: 'warn' })
    expect(switchHint({ schema: 'INFAREP', link: '', enabled: true }, { ok: false, error: 'not visible' }).tone).toBe('bad')
    expect(switchHint({ schema: 'INFAREP', link: '', enabled: true }, { ok: true }).text).toMatch(/upstream and downstream/)
  })

  it('labels the repository as schema or schema@link', () => {
    expect(repoLabel({ schema: 'infarep', link: '', enabled: true })).toBe('INFAREP')
    expect(repoLabel({ schema: 'INFAREP', link: 'ods_etl_control', enabled: true })).toBe('INFAREP@ODS_ETL_CONTROL')
  })
})

describe('toolbar chips', () => {
  it('the ETL repository chip shows On, Off, or Check when its link is gone', () => {
    expect(chipState(undefined).badge).toBe('')
    expect(chipState(repo())).toMatchObject({ on: false, badge: 'Off' })
    expect(chipState(repo({ enabled: true, label: 'INFAREP@ODS_ETL_CONTROL.WORLD', link: 'ODS_ETL_CONTROL.WORLD' }))).toMatchObject({ on: true, badge: 'On', title: 'Lineage from INFAREP@ODS_ETL_CONTROL.WORLD' })
    expect(chipState(repo({ enabled: true, link: 'GONE', link_shown_by_database: false }))).toMatchObject({ on: false, badge: 'Check' })
  })

  it('the Database links chip counts the link chosen for the ETL repository and says why it is there', () => {
    expect(linkChip(['PEDW_READ_ONLY.WORLD', 'ODS_ETL_CONTROL.WORLD'], 'ODS_ETL_CONTROL.WORLD')).toEqual({ count: 2, note: 'ODS_ETL_CONTROL.WORLD is used by the ETL repository setting' })
    expect(linkChip(['PEDW_READ_ONLY.WORLD'], '')).toEqual({ count: 1, note: '' })
    expect(linkChip([], 'ODS_ETL_CONTROL.WORLD').note).toBe('')
  })
})

describe('saved lineage notes', () => {
  const note = (over: Partial<LineageNote> = {}): LineageNote => ({ id: 'LN-1', text: 'A -> B', scope: 'me', owner: 'ana@example.com', mine: true, source: 'typed', created_at: 1000, updated_at: 1000, edges: 1, unparsed: [], ...over })

  it('refuses an empty or oversized note with a sentence', () => {
    expect(noteError('  ')).toMatch(/Write the lineage first/)
    expect(noteError('x'.repeat(4001))).toMatch(/at most 4000/)
    expect(noteError('STG_ORDERS -> ORDER_FACT via job load_orders')).toBe('')
  })

  it('only the writer or an administrator edits a note', () => {
    expect(canEditNote(note(), false)).toBe(true)
    expect(canEditNote(note({ mine: false }), false)).toBe(false)
    expect(canEditNote(note({ mine: false }), true)).toBe(true)
  })

  it('shows who, when, for whom and how many links were read', () => {
    expect(noteMeta(note(), 1000 * 1000)).toBe('You · today · only you · 1 link read')
    expect(noteMeta(note({ mine: false, scope: 'team', edges: 3, updated_at: 1000 }), (1000 + 2 * 86400) * 1000)).toBe('ana@example.com · 2 days ago · shared with the team · 3 links read')
  })
})
