// Saved-query helpers: is this SQL already saved, and what should a new one be called.
export type SavedQuery = { query_id: number; title: string; sql_text: string }

/** The SQL with whitespace, a trailing semicolon and case differences removed, so the same statement compares equal however it was formatted. */
export const normSql = (s: string): string => (s || '').replace(/--[^\n]*/g, ' ').replace(/\s+/g, ' ').replace(/\s*;\s*$/, '').trim().toLowerCase()

export const findSaved = (sql: string, items: SavedQuery[] | undefined): SavedQuery | undefined => { const n = normSql(sql); return n ? (items || []).find((s) => normSql(s.sql_text) === n) : undefined }

export const suggestTitle = (purpose?: string, queryId?: string): string => ((purpose || '').trim() || (queryId ? `Query ${queryId}` : 'Saved query')).slice(0, 120)

/** Which of these queries are not saved yet (for "Save all"), each once. */
export function unsaved<T extends { sql: string }>(queries: T[], items: SavedQuery[] | undefined): T[] {
  const seen = new Set<string>()
  return queries.filter((q) => { const n = normSql(q.sql); if (!n || seen.has(n) || findSaved(q.sql, items)) return false; seen.add(n); return true })
}
