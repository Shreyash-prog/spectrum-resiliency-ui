import { beforeEach, describe, expect, it } from 'vitest'
import { _resetDraftMemory, clearDraft, DRAFT_TTL_MS, draftKeys, loadDraft, saveDraft } from './chatDrafts'

const fake = () => { const m = new Map<string, string>(); return { getItem: (k: string) => m.get(k) ?? null, setItem: (k: string, v: string) => void m.set(k, v), removeItem: (k: string) => void m.delete(k), key: (i: number) => [...m.keys()][i] ?? null, get length() { return m.size } } }

describe('chat drafts', () => {
  beforeEach(() => _resetDraftMemory())
  it('keeps a draft per chat and per person, and restores it', () => {
    const s = fake()
    saveDraft('a@x.com', 5, 'check the SBPP4 feed', 1000, s); saveDraft('a@x.com', 6, 'other', 1000, s); saveDraft('b@x.com', 5, 'not mine', 1000, s)
    expect(loadDraft('a@x.com', 5, 2000, s)).toBe('check the SBPP4 feed')
    expect(loadDraft('a@x.com', 6, 2000, s)).toBe('other')
    expect(loadDraft('b@x.com', 5, 2000, s)).toBe('not mine')
    expect(loadDraft('a@x.com', 7, 2000, s)).toBe('')
  })
  it('keeps the blank (new) chat draft under its own key', () => {
    const s = fake(); saveDraft('a@x.com', null, 'half a question', 1, s)
    expect(loadDraft('a@x.com', null, 2, s)).toBe('half a question')
    expect([...draftKeys('a@x.com', 2, s)]).toEqual(['new'])
  })
  it('survives a reload (read back from storage) and expires after 2 days', () => {
    const s = fake(); saveDraft('a@x.com', 9, 'kept', 1000, s)
    _resetDraftMemory()                                              // a new page load: only storage remains
    expect(loadDraft('a@x.com', 9, 1000 + DRAFT_TTL_MS - 1, s)).toBe('kept')
    _resetDraftMemory()
    expect(loadDraft('a@x.com', 9, 1000 + DRAFT_TTL_MS + 1, s)).toBe('')
    expect(s.getItem('so_draft:a@x.com:9')).toBeNull()               // the expired copy is removed
  })
  it('an empty draft removes the entry; works with no storage at all', () => {
    const s = fake(); saveDraft('a@x.com', 1, 'x', 1, s); clearDraft('a@x.com', 1, s)
    expect(loadDraft('a@x.com', 1, 2, s)).toBe('')
    saveDraft('a@x.com', 2, 'memory only', 1, null)
    expect(loadDraft('a@x.com', 2, 2, null)).toBe('memory only')
  })
  it('lists which chats have drafts, newest rules aside, ignoring other people', () => {
    const s = fake(); saveDraft('a@x.com', 3, 'd', 1, s); saveDraft('a@x.com', 4, 'd', 1, s); saveDraft('b@x.com', 8, 'd', 1, s)
    expect([...draftKeys('a@x.com', 2, s)].sort()).toEqual(['3', '4'])
  })
})
