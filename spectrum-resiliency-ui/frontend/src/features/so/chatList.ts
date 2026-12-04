// The pure rules behind the chat list: which section a chat is in, what is running or has a new answer, and the quick-switcher order. No React here, so it is testable.
export type Conv = { conversation_id: number; title: string; updated_at: number; project_id?: number | null; pinned?: boolean; running?: boolean; env?: string | null }
export type Project = { project_id: number; name: string; color?: string; chats?: number }
export type Section = { key: string; label: string; color?: string; projectId: number | null; items: Conv[]; count: number; collapsed: boolean; kind: 'pinned' | 'project' | 'none' }

const byNewest = (a: Conv, b: Conv) => b.updated_at - a.updated_at

/** Pinned first, then each project (A to Z), then 'No project'. A pinned chat shows once, under Pinned. `filter` shows one project (or 'none') only. */
export function buildSections(items: Conv[], projects: Project[], collapsed: ReadonlySet<string>, filter: number | 'none' | null = null): Section[] {
  const pid = new Set(projects.map((p) => p.project_id))
  const inProject = (c: Conv) => (c.project_id != null && pid.has(c.project_id) ? c.project_id : null)   // a chat whose project vanished counts as having none
  const out: Section[] = []
  const pinned = filter == null ? items.filter((c) => c.pinned).sort(byNewest) : []
  if (pinned.length) out.push({ key: 'pinned', label: 'Pinned', projectId: null, items: pinned, count: pinned.length, collapsed: collapsed.has('pinned'), kind: 'pinned' })
  const rest = items.filter((c) => filter != null || !c.pinned)
  for (const p of [...projects].sort((a, b) => a.name.localeCompare(b.name, undefined, { sensitivity: 'base' }))) {
    if (filter != null && filter !== p.project_id) continue
    const list = rest.filter((c) => inProject(c) === p.project_id).sort(byNewest)
    const key = `p:${p.project_id}`
    out.push({ key, label: p.name, color: p.color, projectId: p.project_id, items: list, count: list.length, collapsed: collapsed.has(key), kind: 'project' })
  }
  if (filter == null || filter === 'none') {
    const none = rest.filter((c) => inProject(c) === null).sort(byNewest)
    if (none.length || filter === 'none') out.push({ key: 'none', label: 'No project', projectId: null, items: none, count: none.length, collapsed: collapsed.has('none'), kind: 'none' })
  }
  return out
}

/** A chat that was running and has stopped, while you were looking at another chat, has a new answer until you open it. */
export function nextUnread(prevRunning: ReadonlySet<number>, items: Conv[], current: number | null, unread: ReadonlySet<number>): { running: Set<number>; unread: Set<number> } {
  const ids = new Set(items.map((c) => c.conversation_id))
  const running = new Set(items.filter((c) => c.running).map((c) => c.conversation_id))
  const next = new Set([...unread].filter((id) => ids.has(id) && id !== current))
  for (const id of prevRunning) if (ids.has(id) && !running.has(id) && id !== current) next.add(id)
  return { running, unread: next }
}

export type Recent = { key: string; id: number | null; title: string; running: boolean; unread: boolean; draft: boolean }
/** The quick switcher: running chats first, then unread, then newest; at most `limit`; the blank chat shows if it holds a draft and is not the one open. */
export function recentChats(items: Conv[], current: number | null, drafts: ReadonlySet<string>, unread: ReadonlySet<number>, limit = 8): Recent[] {
  const list: Recent[] = items.filter((c) => c.conversation_id !== current).sort((a, b) => (Number(!!b.running) - Number(!!a.running)) || (Number(unread.has(b.conversation_id)) - Number(unread.has(a.conversation_id))) || byNewest(a, b))
    .map((c) => ({ key: String(c.conversation_id), id: c.conversation_id, title: c.title || 'New chat', running: !!c.running, unread: unread.has(c.conversation_id), draft: drafts.has(String(c.conversation_id)) }))
  if (current != null && drafts.has('new')) list.unshift({ key: 'new', id: null, title: 'New chat (unsent draft)', running: false, unread: false, draft: true })
  return list.slice(0, limit)
}

/** Title shown in the rail: the saved name, or a short stand-in for an empty one. */
export const chatTitle = (c: Pick<Conv, 'title'>) => (c.title && c.title.trim()) || 'New chat'
export const validName = (s: string, max = 120) => { const t = s.replace(/\s+/g, ' ').trim(); return t.length >= 1 && t.length <= max ? t : null }

/** Normal form of an environment name: DEV / QA / PROD (the older UAT name reads as QA); anything else is left upper-cased, empty is ''. */
export function normEnv(env?: string | null): string {
  const e = String(env || '').trim().toUpperCase()
  return e === 'UAT' ? 'QA' : e
}
/** Only the chats asked in the environment you are switched to. A chat with no recorded environment is not shown in any. */
export const chatsForEnv = (items: Conv[], env?: string | null): Conv[] => { const e = normEnv(env); return !e ? [] : items.filter((c) => normEnv(c.env) === e) }
