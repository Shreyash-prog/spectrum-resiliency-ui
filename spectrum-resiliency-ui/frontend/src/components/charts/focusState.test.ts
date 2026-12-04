import { describe, expect, it } from 'vitest'
import { escapeShouldClose, focusReducer, INITIAL, trapTarget, typesFor } from './focusState'

describe('chart focus state', () => {
  it('opens, toggles, switches type and closes', () => {
    let s = focusReducer(INITIAL, { t: 'open' }); expect(s.open).toBe(true)
    s = focusReducer(s, { t: 'toggle', k: 'labels' }); expect(s.labels).toBe(true)
    s = focusReducer(s, { t: 'type', v: 'bar' }); expect(s.type).toBe('bar')
    s = focusReducer(s, { t: 'type', v: 'bar' }); expect(s.type).toBe('auto')          // choosing the same type again returns to the chart's own
    s = focusReducer(s, { t: 'close' }); expect(s.open).toBe(false); expect(s.labels).toBe(true)
  })
  it('reset drops the view settings, stays open and remounts the chart', () => {
    let s = focusReducer(INITIAL, { t: 'open' }); s = focusReducer(s, { t: 'toggle', k: 'zoom' }); s = focusReducer(s, { t: 'type', v: 'area' })
    s = focusReducer(s, { t: 'reset' }); expect(s).toMatchObject({ open: true, zoom: false, type: 'auto', resetKey: 1 })
  })
  it('Escape closes only when nothing inside it is open', () => {
    expect(escapeShouldClose('Escape', { menuOpen: false, typing: false })).toBe(true)
    expect(escapeShouldClose('Escape', { menuOpen: true, typing: false })).toBe(false)
    expect(escapeShouldClose('Escape', { menuOpen: false, typing: true })).toBe(false)
    expect(escapeShouldClose('Enter', { menuOpen: false, typing: false })).toBe(false)
  })
  it('type choices only show in the focus layer', () => {
    expect(typesFor(['line', 'bar'], false)).toEqual([]); expect(typesFor(['line', 'bar'], true)).toEqual(['line', 'bar']); expect(typesFor(undefined, true)).toEqual([])
  })
  it('the focus trap wraps at both ends', () => {
    expect(trapTarget(4, 5, false)).toBe(0); expect(trapTarget(0, 5, true)).toBe(4); expect(trapTarget(2, 5, false)).toBeNull(); expect(trapTarget(0, 0, false)).toBeNull()
  })
})
