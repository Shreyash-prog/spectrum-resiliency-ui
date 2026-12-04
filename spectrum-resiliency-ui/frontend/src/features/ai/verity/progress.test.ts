import { beforeAll, describe, expect, it, vi } from 'vitest'
import { AMBER_S, RED_S, announce, clock, currentPhase, expectedText, fraction, heartbeat, recall, remember, stallOf, type Phase } from './progress'

const P = (name: string, state: Phase['state'], done = 0, total = 0): Phase => ({ name, state, done, total })
const phases = (stats: Phase): Phase[] => [P('Connecting', 'done', 1, 1), P('Reading the column list', 'done', 1, 1), P('Counting rows', 'done', 1, 1), P('Sampling rows', 'done', 1, 1), stats, P('Finishing', 'pending')]

describe('progress bar', () => {
  it('is 0 before anything runs and 1 when every phase is done', () => {
    expect(fraction([P('Connecting', 'pending'), P('Finishing', 'pending')])).toBe(0)
    expect(fraction([P('Connecting', 'done'), P('Finishing', 'done')])).toBe(1)
    expect(fraction([])).toBe(0)
  })
  it('fills by the running phase and weights column statistics most', () => {
    const half = fraction(phases(P('Computing column statistics', 'running', 7, 14)))
    const none = fraction(phases(P('Computing column statistics', 'running', 0, 14)))
    const all = fraction(phases(P('Computing column statistics', 'done', 14, 14)))
    expect(none).toBeCloseTo(6 / 15, 5)
    expect(half).toBeGreaterThan(none)
    expect(half).toBeCloseTo((6 + 4) / 15, 5)
    expect(all).toBeCloseTo(14 / 15, 5)
  })
  it('never leaves 0..1 on a bad answer', () => {
    expect(fraction(phases(P('Computing column statistics', 'running', 99, 14)))).toBeLessThanOrEqual(1)
    expect(fraction(phases(P('Computing column statistics', 'running', -5, 14)))).toBeGreaterThanOrEqual(0)
  })
})

describe('clock and heartbeat', () => {
  it('formats the clock as m:ss', () => {
    expect(clock(23)).toBe('0:23')
    expect(clock(65.9)).toBe('1:05')
    expect(clock(-3)).toBe('0:00')
  })
  it('turns amber at 20 s and red at 120 s', () => {
    expect(stallOf(AMBER_S - 1)).toBe('ok')
    expect(stallOf(AMBER_S)).toBe('slow')
    expect(stallOf(RED_S - 1)).toBe('slow')
    expect(stallOf(RED_S)).toBe('stalled')
    expect(stallOf(60, 45)).toBe('stalled')
  })
  it('words the heartbeat', () => {
    expect(heartbeat(0.4)).toBe('updating now')
    expect(heartbeat(12.7)).toBe('last update 12 s ago')
    expect(heartbeat(150)).toBe('last update 2 min ago')
  })
})

describe('expected duration', () => {
  it('says nothing until the server has history', () => {
    expect(expectedText(null, 10)).toBeNull()
    expect(expectedText(undefined, 10)).toBeNull()
  })
  it('says the usual time and when this run is longer', () => {
    expect(expectedText(45, 10)).toBe('usually about 45 s')
    expect(expectedText(300, 10)).toBe('usually about 5 min')
    expect(expectedText(40, 90)).toBe('usually about 40 s; this one is taking longer')
  })
})

describe('phase text and announcements', () => {
  it('names the running phase with its count', () => {
    expect(currentPhase(phases(P('Computing column statistics', 'running', 8, 14)))).toBe('Computing column statistics 8 of 14')
    expect(currentPhase([P('Connecting', 'running', 0, 1)])).toBe('Connecting')
  })
  it('announces at most every 15 seconds, but always the first and a forced one', () => {
    let last = { text: '', at: 0 }
    last = announce('Connecting', last, 1000, true)
    expect(last).toEqual({ text: 'Connecting', at: 1000 })
    expect(announce('Sampling rows', last, 5000)).toBe(last)                 // too soon: unchanged
    expect(announce('Sampling rows', last, 16000).text).toBe('Sampling rows')   // 15 s later
    expect(announce('Done', last, 2000, true).text).toBe('Done')               // forced (finished, failed)
    expect(announce('Connecting', last, 60000)).toBe(last)                     // same text: nothing to say
  })
})

describe('remembering a running profile', () => {
  beforeAll(() => {
    if (typeof sessionStorage === 'undefined') {
      const m = new Map<string, string>()
      vi.stubGlobal('sessionStorage', { getItem: (k: string) => m.get(k) ?? null, setItem: (k: string, v: string) => void m.set(k, v), removeItem: (k: string) => void m.delete(k), get length() { return m.size }, key: (i: number) => [...m.keys()][i] ?? null, clear: () => m.clear() })
    }
  })
  it('keeps it per person and forgets it when told to', () => {
    remember('A@cox.com', { id: 'job_1', schema: 'EDW', table: 'T', connection: 'X' })
    expect(recall('a@cox.com')?.id).toBe('job_1')
    expect(recall('b@cox.com')).toBeNull()
    remember('a@cox.com', null)
    expect(recall('a@cox.com')).toBeNull()
  })
})
