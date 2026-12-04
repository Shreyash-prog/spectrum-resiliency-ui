import { beforeEach, describe, expect, it } from 'vitest'
import { QueryClient } from '@tanstack/react-query'
import { clear, hydrate, isPersisted, save } from './queryPersist'

class Mem { m = new Map<string, string>(); get length() { return this.m.size } key(i: number) { return [...this.m.keys()][i] ?? null } getItem(k: string) { return this.m.get(k) ?? null } setItem(k: string, v: string) { this.m.set(k, v) } removeItem(k: string) { this.m.delete(k) } clear() { this.m.clear() } }

beforeEach(() => { (globalThis as unknown as { window: unknown }).window = { sessionStorage: new Mem() } })

describe('instant paint cache', () => {
  it('puts the last answer back, marked old so it refetches at once', () => {
    save('a@x.com', ['so-cc', 'DEV'], { health_score: 80 }, 1000)
    const qc = new QueryClient()
    expect(hydrate(qc, 'a@x.com', 2000)).toBe(1)
    expect(qc.getQueryData(['so-cc', 'DEV'])).toEqual({ health_score: 80 })
    expect(qc.getQueryState(['so-cc', 'DEV'])?.dataUpdatedAt).toBe(1000)
  })
  it("never restores another person's data (and removes it)", () => {
    save('a@x.com', ['so-cc', 'DEV'], { secret: 1 })
    const qc = new QueryClient()
    expect(hydrate(qc, 'b@x.com')).toBe(0)
    expect(qc.getQueryData(['so-cc', 'DEV'])).toBeUndefined()
    expect(hydrate(qc, 'a@x.com')).toBe(0)                    // it was removed when b looked
  })
  it('drops entries older than 30 minutes and ignores other keys', () => {
    save('a@x.com', ['so-cc', 'DEV'], { x: 1 }, 0)
    expect(save('a@x.com', ['configs', 'x'], { y: 1 })).toBe(false)
    expect(isPersisted(['so-products', 'DEV'])).toBe(true)
    expect(hydrate(new QueryClient(), 'a@x.com', 31 * 60_000)).toBe(0)
  })
  it('skips very large answers and clears on sign-out', () => {
    expect(save('a@x.com', ['so-cc', 'DEV'], { blob: 'x'.repeat(700_000) })).toBe(false)
    save('a@x.com', ['so-cc', 'DEV'], { x: 1 })
    clear()
    expect(hydrate(new QueryClient(), 'a@x.com')).toBe(0)
  })
})

describe('first rows from the last visit', () => {
  it('keeps the config lists and the pipeline overview for an instant repaint', async () => {
    const { isPersisted } = await import('./queryPersist')
    expect(isPersisted(['studio-configs', 'DEV', 'eh', 'first'])).toBe(true)
    expect(isPersisted(['studio-configs', 'DEV', 'eh'])).toBe(true)
    expect(isPersisted(['so-pipeline', 'DEV', {}])).toBe(true)
    expect(isPersisted(['meta-tables', 'DEV'])).toBe(false)
  })
  it('does not store a list too big to be a quick snapshot', async () => {
    const { save } = await import('./queryPersist')
    const big = { items: Array.from({ length: 6000 }, (_, i) => ({ id: i, name: 'x'.repeat(120) })) }
    expect(save('a@b.c', ['studio-configs', 'DEV', 'eh'], big)).toBe(false)
    expect(save('a@b.c', ['studio-configs', 'DEV', 'eh', 'first'], { items: [{ id: 1 }] })).toBe(true)
  })
})
