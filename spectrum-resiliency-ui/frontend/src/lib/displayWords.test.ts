import { describe, expect, it } from 'vitest'
import { categoryLabel, scrubWords } from './displayWords'

describe('display words', () => {
  it('shows the stored audit category copilot as Agent and leaves others alone', () => {
    expect(categoryLabel('copilot')).toBe('Agent')
    expect(categoryLabel('COPILOT')).toBe('Agent')
    expect(categoryLabel('auth')).toBe('auth')
    expect(categoryLabel(undefined)).toBe('')
  })
  it('scrubs the word in text but not in paths or identifiers', () => {
    expect(scrubWords('Copilot answered')).toBe('Agent answered')
    expect(scrubWords('the copilot budget')).toBe('the agent budget')
    expect(scrubWords('/api/v1/copilot/ask')).toBe('/api/v1/copilot/ask')
    expect(scrubWords('copilot_convs')).toBe('copilot_convs')
  })
})
