import { describe, expect, it } from 'vitest'
import { buildSections, nextUnread, recentChats, validName, type Conv, type Project } from './chatList'

const c = (id: number, at: number, extra: Partial<Conv> = {}): Conv => ({ conversation_id: id, title: `chat ${id}`, updated_at: at, ...extra })
const P: Project[] = [{ project_id: 1, name: 'Horizon BI' }, { project_id: 2, name: 'Billing' }]

describe('chat sections', () => {
  const items = [c(1, 10), c(2, 30, { project_id: 1 }), c(3, 20, { project_id: 2 }), c(4, 5, { pinned: true, project_id: 1 }), c(5, 40, { project_id: 99 })]
  it('puts Pinned first, projects A to Z, then No project; a pinned chat shows once', () => {
    const s = buildSections(items, P, new Set())
    expect(s.map((x) => x.key)).toEqual(['pinned', 'p:2', 'p:1', 'none'])
    expect(s[0].items.map((x) => x.conversation_id)).toEqual([4])
    expect(s.find((x) => x.key === 'p:1')!.items.map((x) => x.conversation_id)).toEqual([2])
    expect(s.find((x) => x.key === 'none')!.items.map((x) => x.conversation_id)).toEqual([5, 1])      // 5's project is gone: it counts as having none; newest first
  })
  it('remembers collapsed sections and filters to one project', () => {
    expect(buildSections(items, P, new Set(['p:2'])).find((x) => x.key === 'p:2')!.collapsed).toBe(true)
    const f = buildSections(items, P, new Set(), 1)
    expect(f.map((x) => x.key)).toEqual(['p:1'])
    expect(f[0].items.map((x) => x.conversation_id)).toEqual([2, 4])                                   // filtering shows pinned chats of that project too
    expect(buildSections(items, P, new Set(), 'none').map((x) => x.key)).toEqual(['none'])
  })
  it('with no projects there is just the list (and Pinned when something is pinned)', () => {
    expect(buildSections([c(1, 1)], [], new Set()).map((x) => x.key)).toEqual(['none'])
    expect(buildSections([c(1, 1, { pinned: true })], [], new Set()).map((x) => x.key)).toEqual(['pinned'])
  })
})

describe('running and new-answer state', () => {
  it('a chat that stops while you are elsewhere gets a new-answer dot, cleared when you open it', () => {
    const t0 = nextUnread(new Set(), [c(1, 1, { running: true }), c(2, 1)], 2, new Set())
    expect([...t0.running]).toEqual([1]); expect(t0.unread.size).toBe(0)
    const t1 = nextUnread(t0.running, [c(1, 2), c(2, 1)], 2, t0.unread)
    expect([...t1.unread]).toEqual([1]); expect(t1.running.size).toBe(0)
    const t2 = nextUnread(t1.running, [c(1, 2), c(2, 1)], 1, t1.unread)
    expect(t2.unread.size).toBe(0)
  })
  it('the open chat never gets a new-answer dot, and deleted chats drop out', () => {
    expect(nextUnread(new Set([1]), [c(1, 2)], 1, new Set()).unread.size).toBe(0)
    expect(nextUnread(new Set([1]), [], null, new Set([1])).unread.size).toBe(0)
  })
})

describe('quick switcher', () => {
  it('lists running first, then unread, then newest; skips the open chat; caps the list', () => {
    const items = [c(1, 10), c(2, 20), c(3, 5, { running: true }), c(4, 1)]
    const r = recentChats(items, 2, new Set(), new Set([4]))
    expect(r.map((x) => x.id)).toEqual([3, 4, 1])
    expect(recentChats(Array.from({ length: 20 }, (_, i) => c(i + 1, i)), null, new Set(), new Set()).length).toBe(8)
  })
  it('offers the unsent blank chat when you are in another chat', () => {
    expect(recentChats([c(1, 1), c(2, 2)], 1, new Set(['new', '2']), new Set())[0]).toMatchObject({ key: 'new', draft: true })
    expect(recentChats([c(1, 1)], null, new Set(['new']), new Set()).some((x) => x.key === 'new')).toBe(false)
  })
})

describe('names', () => {
  it('accepts 1 to 120 characters after tidying spaces', () => {
    expect(validName('  a   b ')).toBe('a b'); expect(validName('   ')).toBeNull(); expect(validName('x'.repeat(121))).toBeNull(); expect(validName('x'.repeat(120))).not.toBeNull()
  })
})

import { chatsForEnv, normEnv } from './chatList'
describe('chats of the current environment', () => {
  it('normalises names (UAT counts as QA)', () => {
    expect(normEnv('dev')).toBe('DEV'); expect(normEnv('UAT')).toBe('QA'); expect(normEnv(' PROD ')).toBe('PROD'); expect(normEnv(null)).toBe('')
  })
  it('lists only the chats of the selected environment and re-filters when it changes', () => {
    const l = [c(1, 1, { env: 'DEV' }), c(2, 2, { env: 'QA' }), c(3, 3, { env: 'PROD' }), c(4, 4, { env: 'UAT' }), c(5, 5)]
    expect(chatsForEnv(l, 'DEV').map((x) => x.conversation_id)).toEqual([1])
    expect(chatsForEnv(l, 'QA').map((x) => x.conversation_id)).toEqual([2, 4])
    expect(chatsForEnv(l, 'prod').map((x) => x.conversation_id)).toEqual([3])
    expect(chatsForEnv(l, '')).toEqual([])
  })
})
