import { beforeEach, describe, expect, it } from 'vitest'
class Mem { m = new Map<string, string>(); get length() { return this.m.size } key(i: number) { return [...this.m.keys()][i] ?? null } getItem(k: string) { return this.m.get(k) ?? null } setItem(k: string, v: string) { this.m.set(k, v) } removeItem(k: string) { this.m.delete(k) } clear() { this.m.clear() } }
import { loadState, saveState, setPersistUser } from './persistentState'
import { clearSavedPageData } from './savedData'

beforeEach(async () => { const m = new Mem(); ;(globalThis as any).window = { localStorage: m, addEventListener() {}, removeEventListener() {} }; ;(globalThis as any).localStorage = m; await setPersistUser(''); await setPersistUser('ann@cox.com') })

describe('clear saved page data (sign-out, a session that ended on its own, and the user menu)', () => {
  it('removes everything the page state kept, for everyone, and never throws', () => {
    saveState('sql.text', 'select 1'); saveState('result.rows', [[1, 2]])
    expect(loadState('sql.text')).toBe('select 1')
    expect(() => clearSavedPageData()).not.toThrow()
    expect(loadState('sql.text')).toBeUndefined(); expect(loadState('result.rows')).toBeUndefined()
    expect([...(globalThis as any).localStorage.m.keys()].filter((k: string) => k.startsWith('so_ps:'))).toEqual([])
  })
})
