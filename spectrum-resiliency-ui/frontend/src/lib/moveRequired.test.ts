import { describe, expect, it, vi } from 'vitest'
(globalThis as any).window = { setTimeout, clearTimeout, localStorage: { getItem: () => null, setItem() {}, removeItem() {} }, location: { origin: 'http://x' } }
import { runMoveRequired, setMoveRequiredHandler } from './api'

describe('a 428 (account must move) is handled once', () => {
  it('many calls in flight start one handler run, not one each', async () => {
    const handler = vi.fn(async () => { await new Promise((r) => setTimeout(r, 20)) })
    setMoveRequiredHandler(handler)
    for (let i = 0; i < 8; i++) runMoveRequired()
    await new Promise((r) => setTimeout(r, 60))
    expect(handler).toHaveBeenCalledTimes(1)
    setMoveRequiredHandler(null)
  })
})
