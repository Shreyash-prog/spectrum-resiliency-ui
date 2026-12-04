import { describe, expect, it } from 'vitest'
import { ARRIVED_MS, ERROR_MS, avatarState, reactionEndsIn } from './agentAvatarState'

const base = { busy: false, settledAt: null as number | null, now: 10_000 }
describe('agent avatar state', () => {
  it('idles with no question', () => { expect(avatarState({ ...base, last: null })).toBe('idle') })
  it('thinks as soon as a question is sent, and while the answer streams', () => {
    expect(avatarState({ ...base, busy: true, last: null })).toBe('thinking')
    expect(avatarState({ ...base, last: { streaming: true } })).toBe('thinking')
  })
  it('reacts when the answer arrives, then returns to idle', () => {
    const last = { hasAnswer: true }
    expect(avatarState({ ...base, last, settledAt: 10_000 - 100 })).toBe('arrived')
    expect(avatarState({ ...base, last, settledAt: 10_000 - ARRIVED_MS - 1 })).toBe('idle')
  })
  it('shows a different reaction for an error, for longer', () => {
    const last = { error: 'boom' }
    expect(avatarState({ ...base, last, settledAt: 10_000 - 500 })).toBe('error')
    expect(avatarState({ ...base, last, settledAt: 10_000 - ERROR_MS - 1 })).toBe('idle')
  })
  it('a cancelled run just goes back to idle', () => { expect(avatarState({ ...base, last: { cancelled: true, hasAnswer: true }, settledAt: 9_900 })).toBe('idle') })
  it('says when the reaction ends', () => {
    expect(reactionEndsIn('arrived', 9_000, 10_000)).toBe(ARRIVED_MS - 1000)
    expect(reactionEndsIn('thinking', 9_000, 10_000)).toBeNull()
    expect(reactionEndsIn('error', null, 10_000)).toBeNull()
  })
})
