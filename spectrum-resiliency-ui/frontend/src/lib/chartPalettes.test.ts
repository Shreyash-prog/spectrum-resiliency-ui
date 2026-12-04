import { describe, expect, it, vi } from 'vitest'
import { CHART_BG, PALETTES, contrast, diverging, hue, isVioletOrPink, paletteById, roles, sequential, seriesColors, setPaletteId, getPaletteId } from './chartPalettes'

describe('chart palettes', () => {
  it('offers the nine palettes, each with eight colours per theme', () => {
    expect(PALETTES.map((p) => p.id)).toEqual(['spectrum', 'colour-blind', 'teal-amber', 'ocean', 'forest', 'sunset', 'slate-rust', 'high-contrast', 'greyscale'])
    for (const p of PALETTES) { expect(p.light).toHaveLength(8); expect(p.dark).toHaveLength(8) }
  })
  it('every colour is at least 3:1 against the chart backgrounds of its theme', () => {
    for (const p of PALETTES) {
      for (const c of p.light) for (const bg of CHART_BG.light) expect(contrast(c, bg), `${p.id} ${c} on ${bg}`).toBeGreaterThanOrEqual(3)
      for (const c of p.dark) for (const bg of CHART_BG.dark) expect(contrast(c, bg), `${p.id} ${c} on ${bg}`).toBeGreaterThanOrEqual(3)
    }
  })
  it('has no purple, violet, magenta or pink in any palette', () => {
    for (const p of PALETTES) for (const c of [...p.light, ...p.dark]) expect(isVioletOrPink(c), `${p.id} ${c} hue ${hue(c)}`).toBe(false)
  })
  it('no palette repeats a colour within a theme', () => {
    for (const p of PALETTES) { expect(new Set(p.light).size).toBe(8); expect(new Set(p.dark).size).toBe(8) }
  })
  it('the default keeps blue = current, orange = defect, grey = baseline', () => {
    const r = roles(paletteById('spectrum'), false)
    expect(hue(r.current)).toBeGreaterThan(200); expect(hue(r.current)).toBeLessThan(230)
    expect(hue(r.defect)).toBeGreaterThan(20); expect(hue(r.defect)).toBeLessThan(40)
    expect(hue(r.baseline)).toBeGreaterThan(200)
  })
  it('ramps have the asked length and none is violet', () => {
    const p = paletteById('ocean')
    expect(sequential(p, false, 6)).toHaveLength(6); expect(diverging(p, true, 7)).toHaveLength(7)
    for (const c of [...sequential(p, true), ...diverging(p, false)]) expect(isVioletOrPink(c)).toBe(false)
  })
  it('persists the choice and ignores an unknown id', () => {
    const mem = new Map<string, string>()
    vi.stubGlobal('localStorage', { getItem: (k: string) => mem.get(k) ?? null, setItem: (k: string, v: string) => void mem.set(k, v) })
    setPaletteId('forest'); expect(getPaletteId()).toBe('forest'); expect(mem.get('so-chart-palette')).toBe('forest')
    setPaletteId('nope' as never); expect(getPaletteId()).toBe('forest')
    expect(seriesColors(paletteById('forest'), true)[0]).toBe('#5CC47C')
    setPaletteId('spectrum'); vi.unstubAllGlobals()
  })
})
