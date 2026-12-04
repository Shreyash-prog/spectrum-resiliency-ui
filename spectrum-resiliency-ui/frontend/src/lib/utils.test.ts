
import { afterEach, describe, expect, it } from 'vitest'
import { instantOf, setServerUtcOffset, timeAgo as ago } from './utils'
describe('timeAgo with the server clock', () => {
  afterEach(() => setServerUtcOffset(null))
  const naive = (ms: number, offMin: number) => new Date(ms + offMin * 60_000).toISOString().slice(0, 19)        // the wall clock of a server at that offset
  it('a save five minutes ago on a US Eastern server reads as 5m ago wherever the browser is', () => {
    setServerUtcOffset(-300)
    expect(ago(naive(Date.now() - 5 * 60_000, -300))).toBe('5m ago')
    expect(ago(naive(Date.now() - 3 * 3600_000, -300).replace('T', ' '))).toBe('3h ago')
  })
  it('a timestamp that states its zone is used as written, and a slightly fast server clock never gives a negative age', () => {
    setServerUtcOffset(-300)
    expect(instantOf('2026-11-26T10:00:00Z')).toBe(Date.UTC(2026, 10, 26, 10))
    expect(instantOf('2026-11-26T10:00:00+05:30')).toBe(Date.UTC(2026, 10, 26, 4, 30))
    expect(instantOf('2026-11-26T05:00:00.123456')).toBe(Date.UTC(2026, 10, 26, 10, 0, 0, 123))
    expect(ago(naive(Date.now() + 20_000, -300))).toBe('just now')
  })
})
