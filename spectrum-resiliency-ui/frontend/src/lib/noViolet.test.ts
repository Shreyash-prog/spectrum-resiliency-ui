// Standing product rules, enforced on the source: no purple or violet anywhere in the UI (tokens, classes, hex, rgb, hsl, space-separated channel triplets),
// and none of the words 'premium', 'command center' or 'copilot' in text a person can see.
import { readdirSync, readFileSync, statSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'

const SRC = new URL('..', import.meta.url).pathname
const ALLOW_WORDS = new Set(['lib/chartPalettes.ts', 'lib/chartPalettes.test.ts', 'lib/noViolet.test.ts'])   // these name the rule itself

function walk(dir: string, out: string[] = []): string[] {
  for (const n of readdirSync(dir)) {
    const p = join(dir, n)
    if (statSync(p).isDirectory()) walk(p, out)
    else if (/\.(css|ts|tsx)$/.test(n) && !/\.test\.tsx?$/.test(n)) out.push(p)
  }
  return out
}
const rel = (p: string) => p.slice(SRC.length)
/** Source without comments (so a note that says 'never violet' is not a violation). */
function code(src: string, isCss: boolean): string {
  let s = src.replace(/\/\*[\s\S]*?\*\//g, '')
  if (!isCss) s = s.split('\n').map((l) => l.replace(/(^|[^:'"`\\])\/\/.*$/, '$1')).join('\n')
  return s
}
function hsv(r: number, g: number, b: number): [number, number, number] {
  const mx = Math.max(r, g, b) / 255, mn = Math.min(r, g, b) / 255, d = mx - mn
  let h = 0
  if (d) { const R = r / 255, G = g / 255, B = b / 255; h = mx === R ? ((G - B) / d) % 6 : mx === G ? (B - R) / d + 2 : (R - G) / d + 4; h *= 60; if (h < 0) h += 360 }
  return [h, mx ? d / mx : 0, mx]
}
const violetish = ([h, s, v]: [number, number, number]) => h >= 243 && h <= 320 && s > 0.18 && v > 0.3

const FILES = walk(SRC)

describe('no purple or violet in the UI', () => {
  it('uses no violet/purple/fuchsia/lavender/indigo/orchid names', () => {
    const bad: string[] = []
    for (const f of FILES) {
      if (ALLOW_WORDS.has(rel(f))) continue
      code(readFileSync(f, 'utf8'), f.endsWith('.css')).split('\n').forEach((l, i) => { if (/\b(violet|purple|fuchsia|lavender|indigo|orchid)\b/i.test(l)) bad.push(`${rel(f)}:${i + 1}  ${l.trim().slice(0, 80)}`) })
    }
    expect(bad).toEqual([])
  })
  it('uses no colour whose hue is violet or purple (hex, 0x, rgb(), hsl(), and channel triplets such as "124 58 237")', () => {
    const bad: string[] = []
    for (const f of FILES) {
      if (ALLOW_WORDS.has(rel(f))) continue
      code(readFileSync(f, 'utf8'), f.endsWith('.css')).split('\n').forEach((l, i) => {
        for (const m of l.matchAll(/(?:#|0x)([0-9a-fA-F]{6})\b/g)) { const h = m[1]; if (violetish(hsv(parseInt(h.slice(0, 2), 16), parseInt(h.slice(2, 4), 16), parseInt(h.slice(4, 6), 16)))) bad.push(`${rel(f)}:${i + 1} ${m[0]}`) }
        for (const m of l.matchAll(/rgba?\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})/g)) { if (violetish(hsv(+m[1], +m[2], +m[3]))) bad.push(`${rel(f)}:${i + 1} ${m[0]}`) }
        for (const m of l.matchAll(/hsla?\(\s*(\d{1,3})/g)) { if (+m[1] >= 243 && +m[1] <= 320) bad.push(`${rel(f)}:${i + 1} ${m[0]}`) }
        if (/--[\w-]+\s*:/.test(l) || /rgb\(/.test(l)) for (const m of l.matchAll(/(?<![\w.-])(\d{1,3})\s+(\d{1,3})\s+(\d{1,3})(?![\d%.])/g)) { const [r, g, b] = [+m[1], +m[2], +m[3]]; if (Math.max(r, g, b) <= 255 && violetish(hsv(r, g, b))) bad.push(`${rel(f)}:${i + 1} ${m[0]}`) }
      })
    }
    expect(bad).toEqual([])
  })
  it('keeps no palette called purple or pastel (the violet-leaning ones)', () => {
    const css = readFileSync(join(SRC, 'palettes.css'), 'utf8')
    expect(css).not.toMatch(/data-palette="(purple|pastel)"/)
  })
})

describe('forbidden words in what people can see', () => {
  const WORDS: Array<[string, RegExp]> = [
    ['premium', /\bpremium\b/i],
    ['command center', /command[\s-]?cent(?:er|re)\b/i],
    ['copilot', /\bco-?pilot\b/i],
  ]
  /** The strings a person can read: JSX text, visible props, label-like object fields and toasts. Identifiers, routes, API paths and test ids are not text. */
  function visibleText(src: string): string[] {
    const out: string[] = []
    for (const m of src.matchAll(/>([^<>{}\n]*[A-Za-z][^<>{}\n]*)</g)) out.push(m[1])
    for (const m of src.matchAll(/\b(?:title|aria-label|placeholder|alt|label|description|heading|hint|subtitle|caption|tooltip)=(?:"([^"]*)"|'([^']*)'|\{`([^`]*)`\}|\{'([^']*)'\}|\{"([^"]*)"\})/g)) out.push(m[1] ?? m[2] ?? m[3] ?? m[4] ?? m[5] ?? '')
    for (const m of src.matchAll(/\b(?:title|label|description|body|text|message|hint|subtitle|sub|blurb|name|caption|tooltip|placeholder|empty):\s*(?:'([^'\n]*)'|"([^"\n]*)"|`([^`\n]*)`)/g)) out.push(m[1] ?? m[2] ?? m[3] ?? '')
    for (const m of src.matchAll(/toast(?:\.\w+)?\(\s*(?:'([^'\n]*)'|"([^"\n]*)"|`([^`\n]*)`)/g)) out.push(m[1] ?? m[2] ?? m[3] ?? '')
    return out
  }
  it('does not use them in JSX text, titles, labels, placeholders, descriptions or toasts', () => {
    const bad: string[] = []
    for (const f of FILES.filter((x) => x.endsWith('.tsx') || x.endsWith('.ts'))) {
      if (ALLOW_WORDS.has(rel(f))) continue
      for (const t of visibleText(code(readFileSync(f, 'utf8'), false))) for (const [name, re] of WORDS) if (re.test(t)) bad.push(`${rel(f)} [${name}] ${t.trim().slice(0, 90)}`)
    }
    expect(bad).toEqual([])
  })
  it('the matcher itself catches a visible violation and ignores a route', () => {
    expect(visibleText('<h1>Command center</h1>').some((t) => WORDS[1][1].test(t))).toBe(true)
    expect(visibleText("const u = api('/copilot/files/1'); <div data-testid=\"copilot\">Hi</div>").some((t) => WORDS[2][1].test(t))).toBe(false)
    expect(visibleText('<button title="Premium plan">x</button>').some((t) => WORDS[0][1].test(t))).toBe(true)
  })
})
