// Which face the agent's avatar shows. Pure, so it can be tested without a browser.
export type AvatarState = 'idle' | 'thinking' | 'arrived' | 'error'
export const ARRIVED_MS = 2200, ERROR_MS = 3200

export type AvatarInput = {
  busy: boolean                                   // a question is in flight (sent, tools running, text streaming)
  last?: { streaming?: boolean; error?: string | null; cancelled?: boolean; hasAnswer?: boolean } | null   // the latest assistant turn
  settledAt: number | null                        // when the latest turn stopped streaming (ms since epoch)
  now: number
}

/** thinking while a question is in flight; then a short reaction (arrived, or error), then back to idle. */
export function avatarState({ busy, last, settledAt, now }: AvatarInput): AvatarState {
  if (busy || last?.streaming) return 'thinking'
  if (!last || settledAt == null) return 'idle'
  const age = now - settledAt
  if (last.error) return age < ERROR_MS ? 'error' : 'idle'
  if (last.cancelled) return 'idle'
  return last.hasAnswer && age < ARRIVED_MS ? 'arrived' : 'idle'
}

/** How long until the reaction should end (so the caller can re-render then), or null when nothing is pending. */
export function reactionEndsIn(s: AvatarState, settledAt: number | null, now: number): number | null {
  if (settledAt == null) return null
  if (s === 'arrived') return Math.max(0, ARRIVED_MS - (now - settledAt))
  if (s === 'error') return Math.max(0, ERROR_MS - (now - settledAt))
  return null
}

export const STATUS_LINE: Record<AvatarState, string> = { idle: '', thinking: 'Working on it', arrived: 'Here is what I found', error: 'That did not work' }
