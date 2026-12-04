import { describe, expect, it } from 'vitest'
import { asRating, feedbackToast, nextRating } from './feedbackState'

describe('thumbs state', () => {
  it('up then up clears; up then down switches; down then up switches', () => {
    expect(nextRating(0, 1)).toBe(1); expect(nextRating(1, 1)).toBe(0)
    expect(nextRating(1, -1)).toBe(-1); expect(nextRating(-1, -1)).toBe(0); expect(nextRating(-1, 1)).toBe(1)
  })
  it('reads a stored value of any shape', () => { expect(asRating(1)).toBe(1); expect(asRating(-1)).toBe(-1); expect(asRating(0)).toBe(0); expect(asRating(undefined)).toBe(0); expect(asRating('1')).toBe(1) })
  it('keeps the toast for up and down, and says so when cleared', () => { expect(feedbackToast(1)).toMatch(/Thanks/); expect(feedbackToast(-1)).toBe('Feedback recorded'); expect(feedbackToast(0)).toBe('Feedback removed') })
})
