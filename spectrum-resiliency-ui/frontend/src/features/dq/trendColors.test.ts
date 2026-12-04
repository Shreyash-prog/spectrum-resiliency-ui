import { describe, expect, it } from 'vitest'
import { dqBarStyle, GLYPH, loadBarStyle, noPlottableValues, TOKENS } from './trendColors'

describe('DQ colour semantics', () => {
  it('rise is bad with an up glyph, fall is good with a down glyph', () => {
    expect(dqBarStyle({ flag: 'rise', severity: 'high', expected: 10 })).toMatchObject({ fill: TOKENS.rise, glyph: GLYPH.up, opacity: 1, tone: 'bad' })
    expect(dqBarStyle({ flag: 'fall', severity: 'medium', expected: 10 })).toMatchObject({ fill: TOKENS.fall, glyph: GLYPH.down, tone: 'ok' })
    expect(dqBarStyle({ flag: 'fall', severity: 'medium', expected: 10 }).opacity).toBeLessThan(1)
  })
  it('inside the band is brand, unscored is muted', () => {
    expect(dqBarStyle({ flag: null, expected: 10 }).fill).toBe(TOKENS.inside)
    expect(dqBarStyle({ flag: null, expected: null }).label).toBe('Not scored')
  })
})

describe('Load colour semantics', () => {
  it('drop is red, spike is amber, both with glyphs', () => {
    expect(loadBarStyle({ status: 'critical', direction: 'down' })).toMatchObject({ fill: TOKENS.drop, glyph: GLYPH.down })
    expect(loadBarStyle({ status: 'critical', direction: 'up' })).toMatchObject({ fill: TOKENS.spike, glyph: GLYPH.up })
    expect(TOKENS.drop).not.toBe(TOKENS.spike)
  })
  it('warning is a lighter shade; partial is grey; no baseline falls back to σ flags', () => {
    expect(loadBarStyle({ status: 'warning', direction: 'up' }).opacity).toBeLessThan(1)
    expect(loadBarStyle({ partial: true, status: 'neutral' }).fill).toBe(TOKENS.partial)
    expect(loadBarStyle({ is_drop: true }).glyph).toBe(GLYPH.down)
    expect(loadBarStyle({ status: 'healthy', direction: null }).fill).toBe(TOKENS.inside)
  })
})

describe('noPlottableValues', () => {
  it('is true when every day is null (reject % with no source totals)', () => {
    expect(noPlottableValues([{ value: null }, { value: undefined }])).toBe(true)
    expect(noPlottableValues([])).toBe(true)
  })
  it('is false when any day has a value, including 0', () => {
    expect(noPlottableValues([{ value: null }, { value: 0 }])).toBe(false)
    expect(noPlottableValues([{ value: 0.17 }])).toBe(false)
  })
})
