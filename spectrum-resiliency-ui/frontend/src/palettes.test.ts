import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'
import { AREA_PALETTE } from './features/spectrum/controls'

const css = readFileSync(new URL('./palettes.css', import.meta.url), 'utf8')
const init = readFileSync(new URL('../public/theme-init.js', import.meta.url), 'utf8')
const TOKENS = ['bg', 'surface', 'raised', 'sunken', 'ink', 'ink-2', 'ink-3', 'line', 'brand-500', 'brand-600', 'fill', 'hero', 'ok', 'warn', 'bad', 'st-idle', 'clay-shadow', 'clay-hi', 'clay-shade', 'clay-edge']

describe('palettes', () => {
  const ids = ['blue', 'teal', 'orange', 'berry', 'slate', 'taupe', 'misty', 'sage', 'ocean', 'natural', 'terra']
  it('every workspace gets a built-in palette that exists, and no two neighbours share one', () => {
    const used = Object.values(AREA_PALETTE)
    for (const u of used) expect(ids).toContain(u)
    expect(new Set(used).size).toBe(used.length)
  })
  it('each has a light block and a dark block with every token the UI reads', () => {
    for (const id of ids) {
      const light = css.split('\n').find((l) => l.startsWith(`html[data-palette="${id}"] {`))
      const dark = css.split('\n').find((l) => l.startsWith(`html.dark[data-palette="${id}"]`))
      expect(light, `${id} light`).toBeTruthy(); expect(dark, `${id} dark`).toBeTruthy()
      for (const t of TOKENS) { expect(light).toContain(`--${t}: `); expect(dark).toContain(`--${t}: `) }
    }
  })
  it('no palette block contains black', () => {
    for (const l of css.split('\n').filter((x) => x.includes('data-palette'))) expect(l).not.toMatch(/--(bg|surface|raised|sunken|hero): 0 0 0;/)
  })
  it('the page-load script applies a built-in palette before first paint, with no user choice', () => {
    expect(init).toContain("data-palette"); expect(init).not.toContain("rs_palette")
  })
})
