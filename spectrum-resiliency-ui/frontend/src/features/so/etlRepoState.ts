// "ETL repository" in the Analyst toolbar: the pure state logic of the form (schema, how it is reached, test, on / off) and of the saved lineage notes.
// No React here, so it is tested directly (etlRepoState.test.ts).

export type EtlRepo = {
  schema: string; link: string; enabled: boolean; saved: boolean; label: string
  /** true when nobody saved a setting: Spectrum looks for the repository itself */
  auto?: boolean; auto_state?: 'found' | 'not_found' | 'not_looked'; auto_message?: string
  visible_links: string[]; link_shown_by_database: boolean; defaults: { schema: string; link: string; enabled: boolean }
}
export type EtlForm = { schema: string; link: string; enabled: boolean }
export type EtlTest = { ok: boolean; message?: string; error?: string; folders?: number; repository?: string }
export type LineageNote = {
  id: string; text: string; scope: 'me' | 'team'; owner: string; mine: boolean; source: string
  created_at: number; updated_at: number; edges: number; unparsed: string[]
}

export const SCHEMA_RX = /^[A-Z][A-Z0-9_$#]{0,29}$/
export const ETL_LINK_RX = /^[A-Z][A-Z0-9_$#]{0,29}(\.[A-Z0-9_.]+)?$/
export const DIRECT = ''
export const NOTE_MAX = 4000

export const cleanName = (v: string) => (v || '').trim().toUpperCase()

export function formOf(r?: EtlRepo | null): EtlForm {
  return { schema: r?.schema || 'INFAREP', link: r?.link || DIRECT, enabled: !!r?.enabled }
}

/** '' when the form can be saved or tested; otherwise the sentence to show. */
export function formError(f: EtlForm, visible: string[]): string {
  const schema = cleanName(f.schema)
  if (!schema) return 'Give the repository schema, for example INFAREP'
  if (!SCHEMA_RX.test(schema)) return 'A schema name starts with a letter and holds letters, digits and _ $ # only (30 at most)'
  const link = cleanName(f.link)
  if (link && !ETL_LINK_RX.test(link)) return 'That is not a valid database link name'
  if (link && !linkShown(link, visible)) return `The database does not show a link called ${link} for this connection`
  return ''
}

/** A typed short name counts when the database shows it with a domain (ODS_ETL_CONTROL for ODS_ETL_CONTROL.WORLD). */
export function linkShown(link: string, visible: string[]): boolean {
  const l = cleanName(link)
  return !l || visible.some((v) => v === l || v.startsWith(l + '.'))
}

/** The choices of "Reach it through": this connection directly, then every link the database shows; a saved link that is no longer shown stays listed, marked. */
export function reachOptions(visible: string[], current: string): { value: string; label: string; missing?: boolean }[] {
  const out: { value: string; label: string; missing?: boolean }[] = [{ value: DIRECT, label: 'This connection directly' }]
  for (const v of visible) out.push({ value: v, label: `Database link ${v}` })
  const cur = cleanName(current)
  if (cur && !linkShown(cur, visible)) out.push({ value: cur, label: `Database link ${cur} (not shown by the database)`, missing: true })
  return out
}

export function isDirty(f: EtlForm, saved?: EtlRepo | null): boolean {
  const s = formOf(saved)
  return cleanName(f.schema) !== s.schema || cleanName(f.link) !== s.link || f.enabled !== s.enabled || !saved?.saved && f.enabled
}

/** A test result belongs to the schema and link it ran with: editing either makes it stale. */
export function testFor(f: EtlForm, tested: { schema: string; link: string; result: EtlTest } | null): EtlTest | null {
  if (!tested) return null
  return tested.schema === cleanName(f.schema) && tested.link === cleanName(f.link) ? tested.result : null
}

/** What the line under the switch says. Switching on is allowed without a test, but the person is told what is not yet known. */
export function switchHint(f: EtlForm, test: EtlTest | null): { tone: 'ok' | 'warn' | 'bad' | 'muted'; text: string } {
  if (!f.enabled) return { tone: 'muted', text: 'Off: the agent answers lineage from the catalog, SQL and what you supply.' }
  if (!test) return { tone: 'warn', text: 'On, not tested with these values yet. Press Test to check the agent can read the repository.' }
  if (!test.ok) return { tone: 'bad', text: 'On, but the test failed. The agent will say what to fix instead of showing repository lineage.' }
  return { tone: 'ok', text: 'On: the agent can trace upstream and downstream through the ETL repository.' }
}

export function repoLabel(f: EtlForm): string {
  const s = cleanName(f.schema) || 'INFAREP'
  const l = cleanName(f.link)
  return l ? `${s}@${l}` : s
}

/** The toolbar chip: its badge and tooltip. */
export function chipState(r?: EtlRepo | null): { on: boolean; badge: string; title: string } {
  if (!r) return { on: false, badge: '', title: 'ETL repository lineage' }
  if (!r.enabled && r.auto) return { on: false, badge: 'Not found', title: r.auto_message || 'The Informatica repository was not found automatically for this connection' }
  if (!r.enabled) return { on: false, badge: 'Off', title: 'ETL repository lineage is off for this connection' }
  if (r.link && !r.link_shown_by_database) return { on: false, badge: 'Check', title: `The database no longer shows the link ${r.link}` }
  if (r.auto) return { on: true, badge: 'Auto', title: `Lineage from ${r.label}, found automatically` }
  return { on: true, badge: 'On', title: `Lineage from ${r.label}` }
}

/** Choosing a link under "ETL repository" approves it for the run: the Database links chip counts it and says why. */
export function linkChip(usable: string[], etlLink: string): { count: number; note: string } {
  const l = cleanName(etlLink)
  return { count: usable.length, note: l && usable.includes(l) ? `${l} is used by the ETL repository setting` : '' }
}

export function noteError(text: string): string {
  const t = (text || '').trim()
  if (!t) return 'Write the lineage first, for example: STG_ORDERS -> ORDER_FACT via job load_orders'
  if (t.length > NOTE_MAX) return `A note holds at most ${NOTE_MAX} characters; split it`
  return ''
}

export function canEditNote(n: Pick<LineageNote, 'mine'>, isAdmin: boolean): boolean {
  return n.mine || isAdmin
}

export function noteMeta(n: LineageNote, now = Date.now()): string {
  const who = n.mine ? 'You' : n.owner
  const days = Math.floor((now / 1000 - n.updated_at) / 86400)
  const when = days <= 0 ? 'today' : days === 1 ? 'yesterday' : `${days} days ago`
  const scope = n.scope === 'team' ? 'shared with the team' : 'only you'
  return `${who} · ${when} · ${scope} · ${n.edges} ${n.edges === 1 ? 'link' : 'links'} read`
}
