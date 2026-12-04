import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
class Mem { m = new Map<string, string>(); get length() { return this.m.size } key(i: number) { return [...this.m.keys()][i] ?? null } getItem(k: string) { return this.m.get(k) ?? null } setItem(k: string, v: string) { this.m.set(k, v) } removeItem(k: string) { this.m.delete(k) } clear() { this.m.clear() } }
const fake = () => { const m = new Mem(); ;(globalThis as any).window = { localStorage: m }; ;(globalThis as any).localStorage = m; return m }
import { MAX_AGE_MS, SMALL_MAX, forgetAllState, forgetKey, forgetPrefix, isSecretKey, keysWithPrefix, loadState, saveState, scrub, setPersistUser } from './persistentState'

beforeEach(async () => { fake(); await setPersistUser('') ; await setPersistUser('ann@cox.com') })
afterEach(() => { vi.restoreAllMocks() })

// real browsers may reorder the key list when one is removed (swap-remove); walking the live list then skips entries
class SwapMem extends Mem {
  arr: string[] = []
  override get length() { return this.arr.length }
  override key(i: number) { return this.arr[i] ?? null }
  override setItem(k: string, v: string) { if (!this.m.has(k)) this.arr.push(k); this.m.set(k, v) }
  override removeItem(k: string) { const i = this.arr.indexOf(k); if (i >= 0) { this.arr[i] = this.arr[this.arr.length - 1]; this.arr.pop() } this.m.delete(k) }
}

describe('persistent page state', () => {
  it('sign-out removes every entry even when the browser reorders keys on removal', async () => {
    const m = new SwapMem(); ;(globalThis as any).window = { localStorage: m }; ;(globalThis as any).localStorage = m
    await setPersistUser(''); await setPersistUser('ann@cox.com')
    for (let i = 0; i < 12; i++) saveState(`k${i}`, i)
    forgetAllState()
    expect(m.length).toBe(0)
  })
  it('keeps a value for the signed-in person and gives it back after a reload', async () => {
    expect(saveState('s2tm.rows', [{ a: 1 }])).toBe(true)
    await setPersistUser(''); await setPersistUser('ann@cox.com')          // what a page reload does: memory is rebuilt from storage
    expect(loadState('s2tm.rows')).toEqual([{ a: 1 }])
  })
  it('never shows one person the work of another', async () => {
    saveState('sql.text', 'select 1')
    await setPersistUser('bob@cox.com')
    expect(loadState('sql.text')).toBeUndefined()
    expect([...(globalThis as any).localStorage.m.keys()].some((k: string) => k.includes('ann@cox.com'))).toBe(false)   // her entries were removed, not left behind
  })
  it('drops anything older than 48 hours', async () => {
    saveState('old', 1, 1, Date.now() - MAX_AGE_MS - 1000)
    await setPersistUser(''); await setPersistUser('ann@cox.com')
    expect(loadState('old')).toBeUndefined()
    expect((globalThis as any).localStorage.length).toBe(0)
  })
  it('ignores a value saved by another version of the page', () => {
    saveState('shape', { a: 1 }, 1)
    expect(loadState('shape', 2)).toBeUndefined()
  })
  it('sign-out removes every entry', () => {
    saveState('a', 1); saveState('b', 2)
    forgetAllState()
    expect([...(globalThis as any).localStorage.m.keys()].filter((k: string) => k.startsWith('so_ps:'))).toEqual([])
    expect(loadState('a')).toBeUndefined()
    expect(saveState('c', 3)).toBe(false)           // nobody is signed in, nothing is kept
  })
  it('cancel removes one key or a whole prefix', () => {
    saveState('s2tm.run.job', 'job_1'); saveState('s2tm.review.rows', [1]); saveState('sql.text', 'x')
    forgetKey('s2tm.run.job'); expect(loadState('s2tm.run.job')).toBeUndefined()
    forgetPrefix('s2tm.'); expect(keysWithPrefix('s2tm.')).toEqual([]); expect(loadState('sql.text')).toBe('x')
  })
  it('never stores tokens, passwords or secrets', () => {
    expect(isSecretKey('claude.token')).toBe(true)
    expect(saveState('jira.api_key', 'x')).toBe(false)
    saveState('form', { name: 'a', password: 'p', nested: { Authorization: 'Bearer z', ok: 1 }, list: [{ secret: 's', keep: 2 }] })
    expect(loadState('form')).toEqual({ name: 'a', nested: { ok: 1 }, list: [{ keep: 2 }] })
    expect(JSON.stringify([...(globalThis as any).localStorage.m.values()])).not.toMatch(/Bearer|"p"|"s"/)
    expect(scrub({ a: { token: 1, b: 2 } })).toEqual({ a: { b: 2 } })
  })
  it('a full quota or blocked storage is "not remembered", never an error', () => {
    vi.spyOn((globalThis as any).localStorage, 'setItem').mockImplementation(() => { throw new Error('QuotaExceededError') })
    expect(() => saveState('big', { x: 'y' })).not.toThrow()
    expect(saveState('big', { x: 'y' })).toBe(false)
  })
  it('values above the size limit go to the big store and a huge one is refused', () => {
    const big = 'x'.repeat(SMALL_MAX + 10)
    expect(saveState('result.rows', big)).toBe(true)
    expect(loadState('result.rows')).toBe(big)                                   // served from memory in this page
    const marker = JSON.parse((globalThis as any).localStorage.getItem('so_ps:ann@cox.com:result.rows') || '{}')
    expect(marker.big).toBe(1); expect(marker.data).toBeUndefined()              // localStorage only holds a marker
    expect(saveState('huge', 'x'.repeat(13_000_000))).toBe(false)
  })
})

describe('what is never stored, and what a failed save leaves behind', () => {
  it('replaces credential-shaped text even under a neutral key', () => {
    const jwt = 'eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abcdefghijklmnop'
    const saved = scrub({ prompt: `please use sk-ant-api03-ABCDEFGHIJKLMNOP123456 and ${jwt} then Bearer abcdefghijklmnopqrstuvwx`, note: 'plain text stays', nested: ['AKIAABCDEFGHIJKLMNOP'] })
    expect(JSON.stringify(saved)).not.toMatch(/sk-ant|eyJhbGci|AKIA|Bearer abc/)
    expect(saved.note).toBe('plain text stays'); expect(saved.prompt).toContain('[removed]')
    saveState('chat.draft', 'my key is ghp_abcdefghijklmnopqrstuvwxyz0123456789')
    expect([...(globalThis as any).localStorage.m.values()].join('')).not.toContain('ghp_')
  })
  it('a save that fails on quota removes the older stored copy, so it cannot come back after a reload', async () => {
    expect(saveState('rows', [1, 2, 3])).toBe(true)
    const m = (globalThis as any).localStorage as Mem
    const real = m.setItem.bind(m); m.setItem = () => { throw new Error('QuotaExceededError') }
    expect(saveState('rows', [4, 5, 6])).toBe(false)
    m.setItem = real
    await setPersistUser(''); await setPersistUser('ann@cox.com')
    expect(loadState('rows')).toBeUndefined()
  })
})
