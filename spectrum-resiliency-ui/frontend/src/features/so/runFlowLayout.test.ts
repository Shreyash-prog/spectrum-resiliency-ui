import { describe, expect, it } from 'vitest'
import { flowPlacement, followScroll, wrapLabel } from './runFlowLayout'

describe('run flow step titles', () => {
  it('keeps a short title on one line', () => { expect(wrapLabel('SQL guard')).toEqual(['SQL guard']) })
  it('wraps at a space instead of cutting a word', () => { expect(wrapLabel('SQL guard → warehouse')).toEqual(['SQL guard →', 'warehouse']) })
  it('uses at most two lines and marks what is left over', () => {
    const l = wrapLabel('Reconciliation of source and target row counts by partition')
    expect(l).toHaveLength(2); expect(l[1].endsWith('…')).toBe(true); expect(l.every((x) => x.length <= 16)).toBe(true)
  })
  it('breaks one very long word rather than dropping it', () => { expect(wrapLabel('update_requirement_document', 15).join('')).toContain('update_requirem') })
  it('copes with nothing', () => { expect(wrapLabel('')).toEqual(['']) })
})

describe('run flow panel placement', () => {
  const vp = { width: 1832, height: 983 }
  it('hangs under the button and is no taller than the window', () => {
    const p = flowPlacement({ left: 900, right: 1100, bottom: 130 }, vp)
    expect(p.width).toBe(468); expect(p.left).toBe(1100 - 468 - 900)
    expect(p.maxHeight).toBe(983 - 140 - 24)
  })
  it('moves right when the button is near the left edge', () => { expect(flowPlacement({ left: 20, right: 220, bottom: 100 }, vp).left).toBe(12 - 20) })
  it('stays inside a narrow window', () => { const p = flowPlacement({ left: 10, right: 210, bottom: 100 }, { width: 400, height: 700 }); expect(p.width).toBe(376); expect(p.left + 10 + p.width).toBeLessThanOrEqual(400 - 12) })
  it('keeps a usable height on a short window', () => { expect(flowPlacement({ left: 0, right: 200, bottom: 560 }, { width: 1280, height: 700 }).maxHeight).toBe(220) })
})

describe('following the running step', () => {
  const view = { scrollTop: 0, height: 400, scrollHeight: 1200 }
  it('leaves the list alone when the step is in view', () => { expect(followScroll({ top: 100, bottom: 160 }, view)).toBeNull() })
  it('centres a step that is below the fold', () => { expect(followScroll({ top: 800, bottom: 860 }, view)).toBe(630) })
  it('never scrolls past the ends', () => { expect(followScroll({ top: 1150, bottom: 1190 }, view)).toBe(800); expect(followScroll({ top: 0, bottom: 10 }, { ...view, scrollTop: 300 })).toBe(0) })
})
