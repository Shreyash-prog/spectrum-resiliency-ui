import { describe, expect, it } from 'vitest'
import { announceBucket, nodeState, runningLabel, wireState } from './circuitLogic'

describe('circuit node and wire state', () => {
  it('marks finished, current and waiting steps', () => {
    expect([0, 1, 2, 3].map((i) => nodeState(i, 1, 2))).toEqual(['done', 'current', 'waiting', 'waiting'])
  })
  it('the working step is running, then slow at 20 s and stalled at 120 s', () => {
    expect(nodeState(3, 3, 3, { step: 3, stall: 'ok' })).toBe('running')
    expect(nodeState(3, 3, 3, { step: 3, stall: 'slow' })).toBe('slow')
    expect(nodeState(3, 3, 3, { step: 3, stall: 'stalled' })).toBe('stalled')
    expect(nodeState(2, 3, 3, { step: 3 })).toBe('done')
  })
  it('wires fill behind you and pulse out of the working step', () => {
    expect([0, 1, 2].map((i) => wireState(i, 2, 2))).toEqual(['filled', 'filled', 'empty'])
    expect(wireState(0, 0, 0, { step: 0 })).toBe('pulsing')
  })
  it('announces at most every 15 seconds and labels the clock', () => {
    expect([0, 14, 15, 29, 30].map((s) => announceBucket(s))).toEqual([0, 0, 1, 1, 2])
    expect(runningLabel(75)).toBe('Running · 1:15')
  })
})
