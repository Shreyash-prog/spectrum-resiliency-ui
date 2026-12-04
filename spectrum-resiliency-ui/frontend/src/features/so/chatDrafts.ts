// Unsent text per chat, so clicking another chat never loses what was being typed. Kept in memory and in localStorage (per person), for 2 days like the documents.
// Key: the chat id, or 'new' for the blank chat that has no id yet.
export type Draft = { text: string; at: number }
export const DRAFT_TTL_MS = 2 * 24 * 3600 * 1000
const PREFIX = 'so_draft:'

type Store = Pick<Storage, 'getItem' | 'setItem' | 'removeItem' | 'key' | 'length'>
const mem = new Map<string, Draft>()
const store = (): Store | null => { try { return typeof localStorage === 'undefined' ? null : localStorage } catch { return null } }
const k = (who: string, chat: number | null) => `${PREFIX}${who}:${chat ?? 'new'}`

export function saveDraft(who: string, chat: number | null, text: string, now = Date.now(), s: Store | null = store()): void {
  const key = k(who, chat)
  if (!text.trim()) { mem.delete(key); try { s?.removeItem(key) } catch { /* private window */ } return }
  const d: Draft = { text, at: now }
  mem.set(key, d)
  try { s?.setItem(key, JSON.stringify(d)) } catch { /* full or blocked: the in-memory copy still works */ }
}

export function loadDraft(who: string, chat: number | null, now = Date.now(), s: Store | null = store()): string {
  const key = k(who, chat)
  let d = mem.get(key)
  if (!d) { try { const raw = s?.getItem(key); if (raw) d = JSON.parse(raw) as Draft } catch { d = undefined } }
  if (!d || typeof d.text !== 'string' || now - d.at > DRAFT_TTL_MS) { mem.delete(key); try { s?.removeItem(key) } catch { /* ignore */ } return '' }
  return d.text
}

export const clearDraft = (who: string, chat: number | null, s: Store | null = store()): void => saveDraft(who, chat, '', Date.now(), s)

/** Which chats have an unsent draft ('new' stands for the blank chat), expired ones dropped. */
export function draftKeys(who: string, now = Date.now(), s: Store | null = store()): Set<string> {
  const out = new Set<string>()
  const seen = new Set<string>([...mem.keys()])
  try { for (let i = 0; i < (s?.length || 0); i++) { const key = s!.key(i); if (key && key.startsWith(PREFIX + who + ':')) seen.add(key) } } catch { /* ignore */ }
  for (const key of seen) {
    const id = key.slice((PREFIX + who + ':').length)
    if (loadDraft(who, id === 'new' ? null : Number(id), now, s)) out.add(id)
  }
  return out
}

export const _resetDraftMemory = () => mem.clear()
