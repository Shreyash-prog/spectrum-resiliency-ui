import { describe, expect, it } from 'vitest'
import { NEVER_NEGATIVE, pickEnv } from './DataCompare'

const all = { DEV: { accessible: true }, QA: { accessible: true }, PROD: { accessible: true } }

describe('Data compare defaults', () => {
  it('uses PROD as the reference side when the person can read it', () => { expect(pickEnv(all, 'DEV')).toBe('PROD') })
  it('never picks an environment the person cannot read (QA D-03)', () => {
    expect(pickEnv({ DEV: { accessible: true }, QA: { accessible: true }, PROD: { accessible: false } }, 'DEV')).toBe('QA')
    expect(pickEnv({ DEV: { accessible: true }, QA: { accessible: false }, PROD: { accessible: false } }, 'DEV')).toBe('DEV')   // the only one: same environment, two date ranges
  })
  it('moves off the current environment when it is PROD', () => { expect(pickEnv(all, 'PROD')).toBe('QA') })
  it('falls back to the given environment when the list is empty', () => { expect(pickEnv({}, 'DEV')).toBe('DEV') })
})

describe('Row counts', () => {
  it('are never negative (QA D-04)', () => {
    expect(NEVER_NEGATIVE(-103313842)).toBe(0)
    expect(NEVER_NEGATIVE(42)).toBe(42)
    expect(NEVER_NEGATIVE(undefined)).toBe(0)
    expect(NEVER_NEGATIVE('7')).toBe(7)
  })
})
