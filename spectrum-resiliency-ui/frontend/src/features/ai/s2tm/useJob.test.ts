import { describe, expect, it } from 'vitest'
import { clock, stallOf } from './useJob'

describe('job liveness', () => {
  it('turns amber at 20 s and red at the configured limit', () => {
    expect(stallOf(5)).toBe('ok'); expect(stallOf(20)).toBe('slow'); expect(stallOf(119)).toBe('slow'); expect(stallOf(120)).toBe('stalled')
    expect(stallOf(60, 45)).toBe('stalled')
  })
  it('shows m:ss', () => { expect(clock(0)).toBe('0:00'); expect(clock(75.9)).toBe('1:15'); expect(clock(600)).toBe('10:00') })
})

import { MAX_POLL_MISSES, pollOutcome } from './useJob'
describe('lost contact', () => {
  it('a 404 is lost at once', () => { expect(pollOutcome(0, { status: 404 }).lost).toBe(true) })
  it('several misses in a row are lost, one is not', () => {
    let m = 0; let lost = false
    for (let i = 0; i < MAX_POLL_MISSES - 1; i++) { const o = pollOutcome(m, { status: 500 }); m = o.misses; lost = o.lost }
    expect(lost).toBe(false)
    expect(pollOutcome(m, { status: 500 }).lost).toBe(true)
  })
  it('a good answer resets the count', () => { expect(pollOutcome(4, null)).toEqual({ misses: 0, lost: false }) })
})
