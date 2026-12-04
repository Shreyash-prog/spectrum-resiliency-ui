import { describe, expect, it } from 'vitest'
import { BOARD, POS, SHORT, fmtTime, labelBoxes, overflow, overlaps, textWidth, wireCrossings, wirePoints } from './pulseLayout'
import type { StationId } from './verityRun'

const ids = Object.keys(POS) as StationId[]

describe('Pulse Board layout: nothing leaves the drawing', () => {
  it('formats times compactly and never longer than 9 characters', () => {
    expect(fmtTime(154)).toBe('154 ms')
    expect(fmtTime(1254)).toBe('1.3 s')
    expect(fmtTime(37_600)).toBe('37.6 s')
    expect(fmtTime(63_000)).toBe('1m 03s')
    expect(fmtTime(757_000)).toBe('12m 37s')
    expect(fmtTime(59_999)).toBe('60.0 s')
    for (const ms of [0, 5, 999, 1000, 59_949, 60_000, 3_599_000, 7_325_000]) expect(fmtTime(ms).length).toBeLessThanOrEqual(9)
  })
  it('keeps every label inside the viewBox with the longest time strings', () => {
    for (const t of ['12m 37s', '154 ms', '1.3 s', '59.9 s', '120m 05s']) expect(overflow(Object.fromEntries(ids.map((k) => [k, t])) as never)).toEqual([])
  })
  it('keeps the left-lane labels on the right of the left edge (the cut-off the user saw: "laude")', () => {
    for (const k of ['planner', 'author', 'critic'] as StationId[]) for (const b of labelBoxes(k, '12m 37s')) expect(b.x0).toBeGreaterThanOrEqual(4)
  })
  it('keeps the right-lane labels on the left of the right edge (the cut-off "SQL Validato")', () => {
    for (const k of ['scope', 'factcheck', 'validator', 'guard', 'runner', 'forecaster'] as StationId[]) for (const b of labelBoxes(k, '1.3 s')) expect(b.x1).toBeLessThanOrEqual(BOARD.W - 4)
  })
  it('the widest station name still fits beside its station at the small card size (335 px)', () => {
    const scale = 335 / BOARD.W
    expect(scale).toBeGreaterThan(0.75)
    const widest = Math.max(...ids.map((k) => textWidth(SHORT[k], 13, true)))
    expect(widest).toBeLessThan(BOARD.W - (POS.forecaster[0] + BOARD.dx + 32) - 4)
  })
  it('two lines of text beside neighbouring stations in one lane never overlap', () => {
    for (const lane of [['planner', 'author', 'critic'], ['scope', 'factcheck', 'validator', 'guard', 'runner', 'forecaster']] as StationId[][]) {
      for (let i = 0; i < lane.length - 1; i++) {
        for (const a of labelBoxes(lane[i], '12m 37s')) for (const b of labelBoxes(lane[i + 1], '12m 37s')) expect(overlaps(a, b)).toBe(false)
      }
    }
  })
  it('the lane captions sit above every station, not on a label', () => {
    // captions are drawn at drawing y = -10 (+ dy), the first station label starts well below
    const top = Math.min(...ids.flatMap((k) => labelBoxes(k, '1 s').map((b) => b.y0)))
    expect(top).toBeGreaterThan(BOARD.dy + 14)
  })
})

describe('Pulse Board wires never run through a label (QA D-13)', () => {
  it('walks every wire and finds no label box on its path', () => { expect(wireCrossings()).toEqual([]) })
  it('also with the widest times on every station', () => { expect(wireCrossings(Object.fromEntries(ids.map((k) => [k, '120m 05s'])) as never)).toEqual([]) })
  it('the path walker reaches the end of a cubic and a line', () => {
    const c = wirePoints('M0 0 C0 10, 10 10, 10 20', 10), l = wirePoints('M0 0 L0 100', 10)
    expect(c[c.length - 1]).toEqual([10 + BOARD.dx, 20 + BOARD.dy]); expect(l[l.length - 1]).toEqual([0 + BOARD.dx, 100 + BOARD.dy])
  })
})
