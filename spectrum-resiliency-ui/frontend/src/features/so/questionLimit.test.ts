import { describe, expect, it } from 'vitest'
import { canRetry, isLongDraft, MAX_QUESTION, questionLength } from './questionLimit'

describe('question length', () => {
  it('stays quiet for an ordinary question', () => { expect(questionLength('Why is the load late?')).toMatchObject({ show: false, over: false, message: '' }) })
  it('shows a live counter from 80% of the limit', () => {
    expect(questionLength('x'.repeat(25_599)).show).toBe(false)
    expect(questionLength('x'.repeat(25_600))).toMatchObject({ show: true, over: false, counter: '25,600 / 32,000 characters' })
  })
  it('allows exactly the limit and blocks one more with a plain message', () => {
    expect(questionLength('x'.repeat(MAX_QUESTION)).over).toBe(false)
    const q = questionLength('x'.repeat(MAX_QUESTION + 1))
    expect(q.over).toBe(true)
    expect(q.message).toBe('This message is 32,001 characters; the limit is 32,000. Shorten it, or attach the long text as a file.')
  })
  it('counts what is sent (the text without the spaces around it)', () => { expect(questionLength('  hi  ').length).toBe(2) })
  it('knows a long draft', () => { expect(isLongDraft('short')).toBe(false); expect(isLongDraft('line\n'.repeat(200))).toBe(true); expect(isLongDraft('x'.repeat(1201))).toBe(true) })
  it('offers Retry only when asking again can work', () => {
    expect(canRetry(422)).toBe(false); expect(canRetry(400)).toBe(false); expect(canRetry(413)).toBe(false)
    expect(canRetry(500)).toBe(true); expect(canRetry(502)).toBe(true); expect(canRetry(429)).toBe(true); expect(canRetry(409)).toBe(true)
  })
})

import { draftAfterSend } from './questionLimit'
describe('the composer after a refused message', () => {
  it('keeps the text after a 422 so a long prompt is not lost', () => { expect(draftAfterSend(422, 'my long brief', '')).toBe('my long brief') })
  it('does not overwrite what the person typed meanwhile', () => { expect(draftAfterSend(422, 'old', 'new words')).toBe('new words') })
  it('stays empty after a normal send or a server error (the run can be retried)', () => { expect(draftAfterSend(200, 'sent', '')).toBe(''); expect(draftAfterSend(500, 'sent', '')).toBe('') })
})
