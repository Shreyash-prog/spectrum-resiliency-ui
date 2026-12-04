import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const calls: string[] = []
let release: Array<() => void> = []
vi.mock('./api', () => ({
  api: vi.fn(async (path: string) => {
    calls.push(path)
    if (path === '/ai/claude/status') return { ok: true, demo: false, reason: null }
    if (path === '/ai/claude/ask') { await new Promise<void>((r) => release.push(r)); return { text: 'ok', ms: 1 } }
    return {}
  }),
  ApiError: class ApiError extends Error { status = 0 },
}))

const listeners: Record<string, Set<unknown>> = {}
const fakeTarget = () => ({
  addEventListener: (t: string, f: unknown) => { (listeners[t] ||= new Set()).add(f) },
  removeEventListener: (t: string, f: unknown) => { listeners[t]?.delete(f) },
})
beforeEach(() => {
  calls.length = 0; release = []; for (const k of Object.keys(listeners)) delete listeners[k]
  ;(globalThis as any).window = { ...fakeTarget(), setTimeout, clearTimeout }
  ;(globalThis as any).document = { ...fakeTarget(), hidden: false }
})
afterEach(() => { vi.resetModules() })

describe('Claude bridge', () => {
  it('registers its focus and visibility listeners once however many times a person signs in, and removes them at sign-out', async () => {
    const b = await import('./gleanBridge')
    await b.startBridge(); b.stopBridge(); await b.startBridge(); b.stopBridge(); await b.startBridge()
    expect(listeners['focus']?.size).toBe(1); expect(listeners['visibilitychange']?.size).toBe(1)
    b.stopBridge()
    expect(listeners['focus']?.size ?? 0).toBe(0); expect(listeners['visibilitychange']?.size ?? 0).toBe(0)
  })
  it('stays busy until the LAST concurrent ask finishes', async () => {
    const b = await import('./gleanBridge')
    await b.startBridge()
    const p1 = b.ask('one'), p2 = b.ask('two')
    await Promise.resolve(); await Promise.resolve()
    expect(b.bridgeSnapshot().busy).toBe(true)
    release[0](); await p1
    expect(b.bridgeSnapshot().busy).toBe(true)         // the second is still running
    release[1](); await p2
    expect(b.bridgeSnapshot().busy).toBe(false)
  })
})
