import { describe, expect, it, vi } from 'vitest'
import { b64urlToBytes, fingerprint, open, seal } from './bridgeCrypto'

const key = b64urlToBytes('q8Yc3d0bHmS3w9b6Rk1nTq2bL7xZ0pV4uE6aJ8fG1hI')
const other = b64urlToBytes('Aa8Yc3d0bHmS3w9b6Rk1nTq2bL7xZ0pV4uE6aJ8fG1h')

describe('bridge channel', () => {
  it('round-trips a message and hides the plaintext', () => {
    const env = seal(key, { type: 'runPrompt', prompt: 'SELECT COUNT(*) FROM T' })
    expect(env.ct).not.toContain('SELECT')
    expect(open(key, env)).toEqual({ type: 'runPrompt', prompt: 'SELECT COUNT(*) FROM T' })
  })
  it('rejects another key and any tampering', () => {
    const env = seal(key, { a: 1 })
    expect(() => open(other, env)).toThrow()
    const ct = env.ct.slice(0, 5) + (env.ct[5] === 'A' ? 'B' : 'A') + env.ct.slice(6)
    expect(() => open(key, { ...env, ct })).toThrow()
  })
  it('rejects a replayed or stale message', () => {
    const seen = new Set<string>()
    const env = seal(key, { a: 1 })
    open(key, env, seen)
    expect(() => open(key, env, seen)).toThrow(/replayed/)
    const now = Date.now()
    vi.spyOn(Date, 'now').mockReturnValue(now - 10 * 60_000)
    const old = seal(key, { a: 2 })
    vi.restoreAllMocks()
    expect(() => open(key, old)).toThrow(/stale/)
  })
  it('fingerprints match the server (sha256, first 12 hex)', () => {
    expect(fingerprint(key)).toBe('0076568d2c5f')   // same value as backend glean_bridge.fingerprint()
  })
})
