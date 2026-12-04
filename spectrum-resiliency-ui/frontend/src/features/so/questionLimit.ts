// The longest message the Analyst accepts. The server enforces the same number (backend/app/copilot/claude_direct.py MAX_QUESTION)
// and refuses more with a plain message; the composer shows a counter near the limit and does not send over it.
export const MAX_QUESTION = 32_000
/** The counter appears once the text is over this share of the limit. */
export const COUNTER_FROM = 0.8

export type QuestionLength = { length: number; limit: number; show: boolean; over: boolean; counter: string; message: string }

export function questionLength(text: string, limit = MAX_QUESTION): QuestionLength {
  const length = text.trim().length
  const over = length > limit
  const n = (v: number) => v.toLocaleString('en-US')
  return {
    length, limit, over, show: length >= Math.floor(limit * COUNTER_FROM),
    counter: `${n(length)} / ${n(limit)} characters`,
    message: over ? `This message is ${n(length)} characters; the limit is ${n(limit)}. Shorten it, or attach the long text as a file.` : '',
  }
}

/** A long draft gets the information row (size, expand / collapse) under the question box. */
export const isLongDraft = (text: string) => text.length > 1200 || text.split('\n').length > 10

/** An answer the server refused because of the request itself (too long, empty, not allowed) cannot succeed by asking again: no Retry link. */
export const canRetry = (status: number) => !(status >= 400 && status < 500 && status !== 408 && status !== 409 && status !== 429)

/** What the question box holds after the server answered a send: a message refused as written (422 and the like) comes back
 *  into the box so a long prompt is never lost; anything the person typed meanwhile wins. */
export const draftAfterSend = (status: number, sent: string, current: string) => (!canRetry(status) && !current ? sent : current)
