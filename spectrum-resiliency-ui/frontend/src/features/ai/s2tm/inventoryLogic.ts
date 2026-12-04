// The table inventory's decisions, kept apart from the screen so they can be tested: what each row says and offers, the live counts,
// filters, link-name checking, and what happens to saved choices when a table is renamed or its schema typed in.

export type Inv = { name: string; schema: string; table: string; roles: string[]; rows: number; mapped_columns: number; where: string[] }
export type Attempt = { link: string; ok: boolean; why: string; code?: string }
export type Reach = {
  name: string; status: 'direct' | 'link' | 'unresolved' | 'invalid' | 'skipped' | 'removed' | 'blocked' | 'error'
  via: string | null; tried: string[]; attempts?: Attempt[]; proposed?: boolean; typed?: boolean; forced?: boolean
  reason?: string; reason_code?: string; code?: string; next?: string[]
}
export type Access = { schema_default: Record<string, string>; tables: Record<string, string>; forced?: string[] }
export type Kind = 'removed' | 'ok' | 'attention' | 'pending'
export type Filter = 'all' | 'attention' | 'reachable' | 'removed'
export type RowState = { kind: Kind; label: string; reason: string; code: string; next: string[]; tone: 'ok' | 'warn' | 'bad' | 'mute'; via: string | null; note: string }

const LINK_RX = /^[A-Z][A-Z0-9_$#]{0,127}(\.[A-Z][A-Z0-9_$#]{0,127}){0,3}$/
const PLACEHOLDER = new Set(['NA', 'N/A', 'NONE', 'NULL', 'TBD', 'TBC'])
const ID_RX = /^[A-Z][A-Z0-9_$#]*$/

/** What a person typed -> a database link name, or '' when it is not one (spaces inside, quotes, semicolons and the like are refused). */
export function normalizeLink(v: string): string {
  const x = String(v || '').trim().replace(/^@+/, '').trim().toUpperCase()
  return LINK_RX.test(x) ? x : ''
}

/** An Oracle schema or table name typed by hand: upper case, letters/digits/_ $ #, not a placeholder such as NA. */
export function normalizeIdent(v: string): string {
  const x = String(v || '').trim().toUpperCase()
  return ID_RX.test(x) && !PLACEHOLDER.has(x) ? x : ''
}

const LABEL: Record<string, string> = {
  direct: 'Direct', link: 'Via link', unresolved: 'Not found', invalid: 'Fix the name', blocked: 'Not available here', error: 'Could not check', skipped: 'Skipped', removed: 'Removed',
}

const NEXT_DEFAULT: Record<string, string[]> = { unresolved: ['type_link', 'schema', 'remove'], invalid: ['schema', 'remove'], blocked: ['remove'], error: ['retry', 'type_link', 'remove'] }

/** One row's state, from the check's answer and the person's choices. `pending` = the check has not answered for this table yet. */
export function rowState(t: Inv, reach: Reach | undefined, removed: Set<string>): RowState {
  if (removed.has(t.name)) return { kind: 'removed', label: LABEL.removed, reason: '', code: '', next: ['add_back'], tone: 'mute', via: null, note: '' }
  if (!reach) return { kind: 'pending', label: 'Checking…', reason: '', code: '', next: [], tone: 'mute', via: null, note: '' }
  const s = reach.status
  if (s === 'direct') return { kind: 'ok', label: LABEL.direct, reason: '', code: '', next: ['remove'], tone: 'ok', via: null, note: '' }
  if (s === 'link') {
    const note = reach.forced ? 'used anyway: the check of this link failed, so the SQL stays unverified' : reach.typed ? 'typed by you; the check passed' : reach.proposed ? 'proposed' : ''
    return { kind: reach.forced ? 'attention' : 'ok', label: LABEL.link, reason: reach.forced ? reach.reason || '' : '', code: reach.code || '', next: reach.forced ? ['type_link', 'remove'] : ['remove'], tone: reach.forced ? 'warn' : 'ok', via: reach.via, note }
  }
  if (s === 'skipped') return { kind: 'removed', label: LABEL.skipped, reason: '', code: '', next: ['add_back'], tone: 'mute', via: null, note: '' }
  const next = reach.next && reach.next.length ? reach.next : NEXT_DEFAULT[s] || ['remove']
  const reason = reach.reason || (s === 'invalid' ? 'the schema or table name in the workbook is not a valid Oracle name' : '')
  return { kind: 'attention', label: LABEL[s] || 'Could not check', reason, code: reach.code || '', next, tone: s === 'error' ? 'warn' : 'bad', via: reach.via, note: '' }
}

export type Counts = { total: number; inTest: number; reachable: number; attention: number; removed: number; pending: number; targetsLeft: number }

export function counts(inv: Inv[], states: Record<string, RowState>): Counts {
  let reachable = 0, attention = 0, removed = 0, pending = 0, targetsLeft = 0
  for (const t of inv) {
    const st = states[t.name]
    if (!st) continue
    if (st.kind === 'removed') { removed++; continue }
    if (t.roles.includes('target')) targetsLeft++
    if (st.kind === 'ok') reachable++
    else if (st.kind === 'attention') attention++
    else pending++
  }
  return { total: inv.length, inTest: inv.length - removed, reachable, attention, removed, pending, targetsLeft }
}

export function headline(c: Counts, checking: boolean): string {
  if (checking && c.pending > 0) return 'Checking which tables this connection can read…'
  const base = `${c.reachable} of ${c.inTest} tables reachable.`
  const need = c.attention ? ` ${c.attention} need a link, a schema or a retry.` : ''
  const gone = c.removed ? ` ${c.removed} removed from the test.` : ''
  return base + need + gone
}

export function filterRows<T extends { name: string }>(rows: T[], states: Record<string, RowState>, filter: Filter, query: string): T[] {
  const q = query.trim().toUpperCase()
  return rows.filter((r) => {
    const st = states[r.name]
    if (!st) return filter === 'all'
    if (filter === 'attention' && st.kind !== 'attention') return false
    if (filter === 'reachable' && st.kind !== 'ok') return false
    if (filter === 'removed' && st.kind !== 'removed') return false
    return !q || r.name.toUpperCase().includes(q)
  })
}

/** Which table names are the person's choices keyed by: when a table is renamed or gets a schema, its saved link choice and removal follow it. */
export function renameKeys(access: Access, removed: string[], from: string, to: string): { access: Access; removed: string[] } {
  if (!from || !to || from === to) return { access, removed }
  const tables = { ...access.tables }
  if (from in tables) { tables[to] = tables[from]; delete tables[from] }
  const forced = (access.forced || []).map((f) => (f === from ? to : f))
  return { access: { ...access, tables, forced }, removed: removed.map((r) => (r === from ? to : r)) }
}

/** Removing a table that is the one under test leaves nothing to test when it was the last target: say so before it is done. */
export function removalWarning(inv: Inv[], removed: Set<string>, names: string[]): string {
  const targets = inv.filter((t) => t.roles.includes('target'))
  const hit = targets.filter((t) => names.includes(t.name))
  if (!hit.length) return ''
  const left = targets.filter((t) => !removed.has(t.name) && !names.includes(t.name))
  return left.length ? `${hit.map((t) => t.name).join(', ')} is a table under test: its checks will not be written.` : 'This is the table under test: removing it leaves no tests.'
}

/** Why Generate is off because of the inventory, or ''. */
export function blockReason(c: Counts, checking: boolean): string {
  if (checking && c.pending > 0) return 'Checking which tables are reachable…'
  if (c.inTest > 0 && c.targetsLeft === 0) return 'Every target table was removed from the test. Add one back to continue.'
  if (c.attention > 0) return `${c.attention} table(s) need a link, a schema or a retry, or take them out of the test.`
  return ''
}

/** Suggested schemas for a table with none: those seen elsewhere in the workbook, then the connection's. */
export function schemaSuggestions(inv: Inv[], fromConnection: string[]): string[] {
  const seen = inv.map((t) => t.schema).filter((s) => normalizeIdent(s))
  return [...new Set([...seen, ...fromConnection].map((s) => s.toUpperCase()).filter(Boolean))].sort()
}

export const NEXT_LABEL: Record<string, string> = { type_link: 'Type a DB link', schema: 'Choose a schema', remove: 'Remove from test', retry: 'Retry', add_back: 'Add back' }

/** Names of the tables that still need a link, a schema or a retry. */
export const needFix = (states: Record<string, RowState> | undefined): string[] => Object.entries(states || {}).filter(([, s]) => s.kind === 'attention').map(([n]) => n)

/** Why Generate is off, in plain words, or ''. One rule for the review tab and the workbook builder. */
export function generateBlock(c: Counts | undefined, states: Record<string, RowState> | undefined, condsBad = false): string {
  if (!c) return 'Checking which tables are reachable…'
  if (c.pending > 0) return 'Checking which tables are reachable…'
  if (c.inTest > 0 && c.targetsLeft === 0) return 'Every table under test was removed. Add one back in the table list.'
  const n = needFix(states).length
  if (n > 0) return `${n} table${n > 1 ? 's' : ''} still need${n > 1 ? '' : 's'} a schema or database link: fix ${n > 1 ? 'them' : 'it'} in the table list above`
  return condsBad ? 'A date filter is incomplete. Finish it or clear it.' : ''
}

/** Whether the reachable tables can go on without the ones that need fixing (the person confirms once). */
export const canContinueWithout = (c: Counts | undefined, states: Record<string, RowState> | undefined, condsBad = false): boolean => {
  const n = needFix(states).length
  return !!c && n > 0 && c.inTest - n > 0 && c.targetsLeft > 0 && !condsBad
}

/** What the leave-out dialog says: the tables that go, and where they can be brought back. */
export const leaveOutBody = (names: string[], report: boolean): string =>
  `These tables cannot be read yet. The rest of the tables carry on.\n\n${names.join('\n')}\n\nThey are listed as removed${report ? ' in the report' : ''}. You can add them back in the table list.`
