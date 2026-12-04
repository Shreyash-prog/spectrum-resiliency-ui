// Instant paint: the last good answer of the status pages is kept in sessionStorage (this tab, this person) and put back into the
// query cache before the first request returns. The page draws it at once, marked as "updating", and the refetch replaces it.
// Nothing is shared across tabs or people (sessionStorage, keyed by the signed-in email); entries over 600 KB are not stored.
import type { QueryClient } from '@tanstack/react-query'

const PREFIX = 'so_q:'
const MAX_BYTES = 600_000
const MAX_AGE_MS = 30 * 60_000
export const PERSISTED = ['so-cc', 'so-pipeline', 'so-products', 'so-incidents', 'so-lineage', 'so-product', 'so-product-m', 'so-incident', 'studio-configs']

const store = (): Storage | null => { try { return window.sessionStorage } catch { return null } }
export const persistKey = (who: string, key: readonly unknown[]) => `${PREFIX}${who}:${JSON.stringify(key)}`
export const isPersisted = (key: readonly unknown[]) => typeof key[0] === 'string' && PERSISTED.includes(key[0])

export function save(who: string, key: readonly unknown[], data: unknown, at = Date.now()): boolean {
  const s = store()
  if (!s || !who || !isPersisted(key) || data == null) return false
  try {
    const raw = JSON.stringify({ at, data })
    if (raw.length > MAX_BYTES) return false
    s.setItem(persistKey(who, key), raw)
    return true
  } catch { return false }                                   // quota or private mode: just skip
}

export function hydrate(qc: QueryClient, who: string, now = Date.now()): number {
  const s = store()
  if (!s || !who) return 0
  let n = 0
  const mine = `${PREFIX}${who}:`
  const snapshot: string[] = []; for (let i = 0; i < s.length; i++) { const key = s.key(i); if (key) snapshot.push(key) }   // walk a copy: removing while walking the live list skips entries
  for (const k of snapshot) {
    if (!k.startsWith(PREFIX)) continue
    if (!k.startsWith(mine)) { s.removeItem(k); continue }   // another person's entry left in this tab: remove it
    try {
      const { at, data } = JSON.parse(s.getItem(k) || '')
      if (!at || now - at > MAX_AGE_MS) { s.removeItem(k); continue }
      const key = JSON.parse(k.slice(mine.length))
      if (qc.getQueryData(key) === undefined) { qc.setQueryData(key, data, { updatedAt: at }); n++ }   // old updatedAt => stale => refetches now
    } catch { s.removeItem(k) }
  }
  return n
}

export function clear(): void {
  const s = store()
  if (!s) return
  const keys: string[] = []; for (let i = 0; i < s.length; i++) { const k = s.key(i); if (k) keys.push(k) }   // walk a copy: removing while walking the live list skips entries
  for (const k of keys) if (k.startsWith(PREFIX)) s.removeItem(k)
}

/** Write every successful persisted query as it arrives; returns the unsubscribe. */
export function watch(qc: QueryClient, who: string): () => void {
  return qc.getQueryCache().subscribe((ev) => {
    if (ev.type !== 'updated' || ev.action.type !== 'success') return
    save(who, ev.query.queryKey, ev.query.state.data)
  })
}
