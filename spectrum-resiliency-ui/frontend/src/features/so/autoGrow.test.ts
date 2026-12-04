import { describe, expect, it } from 'vitest'
import { growHeight } from './autoGrow'

describe('question box height', () => {
  it('grows with the text and does not scroll while it fits', () => { expect(growHeight(120, 900)).toEqual({ height: 120, scroll: false }) })
  it('never shrinks below one comfortable line', () => { expect(growHeight(20, 900)).toEqual({ height: 44, scroll: false }) })
  it('stops at half the window and scrolls inside from there', () => { expect(growHeight(700, 900)).toEqual({ height: 450, scroll: true }) })
  it('uses the real window height (a short window gets a short cap)', () => { expect(growHeight(400, 500)).toEqual({ height: 250, scroll: true }) })
  it('is exactly at the cap without scrolling', () => { expect(growHeight(450, 900)).toEqual({ height: 450, scroll: false }) })
})

import { caretScroll, composerCap, composerHeight, KEEP_CONVERSATION, THREE_LINES } from './autoGrow'

describe('composer height cap', () => {
  it('is about 40% of the window when the panel has room', () => { expect(composerCap(1000, 700)).toBe(400) })
  it('is never more than the panel can show', () => { expect(composerCap(1000, 230)).toBe(230) })
  it('is never less than three lines, even on a very short window', () => { expect(composerCap(300, 20)).toBe(THREE_LINES); expect(composerCap(150, null)).toBe(THREE_LINES) })
  it('a short window (700px) gets a short cap', () => { expect(composerCap(700, 400)).toBe(280) })
  it('expanded uses all the room the panel has, not more', () => { expect(composerCap(1000, 620, true)).toBe(620); expect(composerCap(1000, null, true)).toBe(400) })
  it('a 200-line prompt stops at the cap and scrolls inside', () => { expect(composerHeight(200 * 22, composerCap(900, 500))).toEqual({ height: 360, scroll: true }) })
  it('a short prompt takes only what it needs and an empty one stays one line', () => {
    expect(composerHeight(120, 360)).toEqual({ height: 120, scroll: false })
    expect(composerHeight(10, 360)).toEqual({ height: 44, scroll: false })
  })
  it('keeps some of the conversation in sight', () => { expect(KEEP_CONVERSATION).toBeGreaterThan(60) })
  it('scrolls to the caret at the end after typing or a paste, and stays put when editing in the middle', () => {
    expect(caretScroll(5000, 5000, 4400, 120)).toBe(4400)
    expect(caretScroll(300, 5000, 4400, 120)).toBe(120)
  })
})
