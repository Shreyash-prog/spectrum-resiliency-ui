import { describe, expect, it } from 'vitest'
import { modelOptionLabel, routingLines, usageLabel } from './kiroUtil'

describe('kiroUtil', () => {
  it('labels models, Auto first, with the multiplier and an unverified flag', () => {
    expect(modelOptionLabel({ id: 'auto', label: 'Auto (Kiro chooses)' })).toBe('Auto · Spectrum picks per question')
    expect(modelOptionLabel({ id: 'm1', label: 'Model One', credit_multiplier: 1.3, verified: true })).toBe('Model One · 1.3x credits')
    expect(modelOptionLabel({ id: 'm2', label: '', verified: false })).toBe('m2 (unverified)')
  })
  it('shows Kiro usage in its own unit and says so when nothing was reported', () => {
    expect(usageLabel({ usage_unit: 'credits', usage_amount: 0.37, usage_reported: true })).toBe('0.37 credits')
    expect(usageLabel({ usage_unit: 'credits', usage_amount: 12.04, usage_reported: true })).toBe('12.0 credits')
    expect(usageLabel({ usage_unit: 'credits', usage_amount: null, usage_reported: false })).toBe('Kiro usage not reported')
    expect(usageLabel(null)).toBe('')
  })
  it('summarises the routing table', () => {
    expect(routingLines({ intent_tier: { lookup: 'small', followup: 'small', why: 'strong' }, tiers: { small: { label: 'Fast and light' }, strong: { label: 'Strongest' } } }))
      .toEqual(['lookup, followup → Fast and light', 'why → Strongest'])
  })
})
