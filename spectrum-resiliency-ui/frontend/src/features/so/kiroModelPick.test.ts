import { describe, expect, it } from 'vitest'
import { modelOptionLabel } from './analysisSources'
import { detailRows, type UsageDetails } from './usageDetails'

describe('Kiro model picker label', () => {
  it('labels Auto, a model with a credit multiplier, and an unverified one', () => {
    expect(modelOptionLabel({ id: 'auto', label: 'Auto' })).toMatch(/^Auto/)
    expect(modelOptionLabel({ id: 'claude-sonnet-4.5', label: 'Claude Sonnet 4.5', credit_multiplier: 1.3, verified: false })).toBe('Claude Sonnet 4.5 · 1.3x credits (unverified)')
    expect(modelOptionLabel({ id: 'm-1', label: '', verified: true })).toBe('m-1')
  })
})

describe('Usage details for a person without dollar fields', () => {
  it('shows the percent of the allowance and never a dollar sign when the server removed the dollars', () => {
    const d: UsageDetails = { engine: 'claude', generated_at: 1, credits: { available: false, reason: 'x' }, tokens: { available: true, used: 10, remaining: null, limit: null },
      claude: { month: '2026-11', percent: 42, blocked: false, resets_on: '2026-12-01', scope: 'user' } }
    const text = JSON.stringify(detailRows(d))
    expect(text).toContain('42% of your monthly allowance')
    expect(text).not.toContain('$')
  })
})
