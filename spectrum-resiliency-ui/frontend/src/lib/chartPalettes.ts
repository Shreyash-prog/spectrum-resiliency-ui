// The chart colour palettes: one list for every chart in the app and for the HTML, PowerPoint, Excel, PDF and Word exports.
// Rules: no purple, violet or pink; every colour is at least 3:1 against the backgrounds its theme draws charts on (checked in
// chartPalettes.test.ts); the default keeps the product's colour contract: blue = current / correct, orange = defect, grey = baseline.
import { useSyncExternalStore } from 'react'

export type PaletteId = 'spectrum' | 'colour-blind' | 'teal-amber' | 'ocean' | 'forest' | 'sunset' | 'slate-rust' | 'high-contrast' | 'greyscale'
export type Palette = { id: PaletteId; name: string; note: string; light: string[]; dark: string[]; dashes?: boolean }

export const PALETTES: Palette[] = [
  { id: 'spectrum', name: 'Spectrum blue and orange', note: 'Blue is current, orange is a defect, grey is the baseline',
    light: ['#2F7DF6', '#CF6A0E', '#7B8499', '#0F988F', '#2E9A5F', '#A97F00', '#DC3F45', '#2890BF'], dark: ['#5B9CFF', '#FFA24D', '#A3ABBD', '#2CC4B9', '#5CC48C', '#F2C230', '#FF6B6F', '#5CC2EE'] },
  { id: 'colour-blind', name: 'Colour-blind safe', note: 'Blue, orange and green separated by lightness as well as hue',
    light: ['#0072B2', '#C27400', '#2C8FC9', '#00875F', '#AB8100', '#C24E00', '#5E6B7A', '#007F8C'], dark: ['#4DA3E0', '#F2A93B', '#7CC6F2', '#2CC6A0', '#E8D44D', '#F0834A', '#B4BCC8', '#35C0CF'] },
  { id: 'teal-amber', name: 'Teal and amber', note: 'Cool teal against warm amber',
    light: ['#0E8F86', '#BD7900', '#0A6D8F', '#C37323', '#2C9867', '#8A6D1E', '#4C7F8C', '#B35C1E'], dark: ['#2CC4B9', '#F2B134', '#4FB6DA', '#F59F4B', '#5CC48C', '#D9B25A', '#8FB8C4', '#F08A4B'] },
  { id: 'ocean', name: 'Ocean', note: 'Blues and sea greens',
    light: ['#1C6FD1', '#0C92AE', '#2A5BA8', '#2B8EC9', '#0F8A8A', '#5B7FA3', '#167B9E', '#3A6FB0'], dark: ['#5AA2F5', '#34C3DF', '#7AA4E6', '#7CC2EE', '#2CC4B9', '#9DB7D4', '#4FB4D6', '#6FA0E0'] },
  { id: 'forest', name: 'Forest', note: 'Greens, olive and gold',
    light: ['#2F8F4E', '#8A7A1F', '#1F7A6E', '#68962D', '#B07A22', '#3F7F5A', '#7E8F3A', '#2B6F4A'], dark: ['#5CC47C', '#D9C34A', '#35B5A3', '#9CCB52', '#E3A94A', '#6FBF93', '#B4C75A', '#52AD7C'] },
  { id: 'sunset', name: 'Sunset', note: 'Warm reds, oranges and golds',
    light: ['#D8512A', '#BA7800', '#B8372F', '#D3691F', '#A8641A', '#C4452E', '#9C4A24', '#D9603B'], dark: ['#FF7A52', '#F5B536', '#FF6B5E', '#FF9A4D', '#E0A04A', '#FF8068', '#D98A55', '#FF8A63'] },
  { id: 'slate-rust', name: 'Slate and rust', note: 'Steel blue-grey with a rust accent',
    light: ['#4D6177', '#B5502B', '#7A8A99', '#8C5A3C', '#3B7C8C', '#A8742E', '#5F7A5A', '#6C7C8C'], dark: ['#9DB1C6', '#F08A5A', '#B8C4D0', '#D49A78', '#6FBBCB', '#E0B26A', '#9CC096', '#AEBBC8'] },
  { id: 'high-contrast', name: 'High contrast', note: 'Strong colours for projectors and low vision',
    light: ['#0044CC', '#B34700', '#006B45', '#8F6A00', '#B3001B', '#006B8F', '#444444', '#7A3B00'], dark: ['#7DB0FF', '#FFB066', '#4DE0A0', '#FFD84D', '#FF7A8A', '#66D9FF', '#E6E6E6', '#FFC999'] },
  { id: 'greyscale', name: 'Greyscale for print', note: 'Greys, with dashes and markers so colour is not the only cue',
    light: ['#2B2B2B', '#6A6A6A', '#878787', '#4A4A4A', '#767676', '#5A5A5A', '#888888', '#3A3A3A'], dark: ['#F2F2F2', '#C8C8C8', '#A8A8A8', '#E0E0E0', '#B8B8B8', '#D0D0D0', '#989898', '#EAEAEA'], dashes: true },
]
export const DEFAULT_PALETTE: PaletteId = 'spectrum'
/** Backgrounds a chart is drawn on: the page surfaces of the light themes and of the dark ones. */
export const CHART_BG = { light: ['#FFFFFF', '#F0F7FF', '#EFF1F5'], dark: ['#07152E', '#1E2030', '#2C3047'] } as const

// ---- colour maths
const lin = (c: number) => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4)
export function rgbOf(hex: string): [number, number, number] { const h = hex.replace('#', ''); return [0, 2, 4].map((i) => parseInt(h.slice(i, i + 2), 16)) as [number, number, number] }
export function luminance(hex: string) { const [r, g, b] = rgbOf(hex).map((v) => lin(v / 255)); return 0.2126 * r + 0.7152 * g + 0.0722 * b }
export function contrast(a: string, b: string) { const la = luminance(a), lb = luminance(b); return (Math.max(la, lb) + 0.05) / (Math.min(la, lb) + 0.05) }
export function hue(hex: string) {
  const [r, g, b] = rgbOf(hex).map((v) => v / 255), mx = Math.max(r, g, b), mn = Math.min(r, g, b), d = mx - mn
  if (d < 0.05) return -1                                   // grey: no hue
  const h = mx === r ? ((g - b) / d) % 6 : mx === g ? (b - r) / d + 2 : (r - g) / d + 4
  return Math.round(((h * 60) + 360) % 360)
}
/** Violet, purple, magenta and pink live between 255 and 345 degrees. */
export const isVioletOrPink = (hex: string) => { const h = hue(hex); return h >= 255 && h <= 345 }
export const mix = (a: string, b: string, t: number) => '#' + rgbOf(a).map((v, i) => Math.round(v + (rgbOf(b)[i] - v) * t).toString(16).padStart(2, '0')).join('')

// ---- the active palette (one choice per person, in this browser)
const KEY = 'so-chart-palette'
const read = (): PaletteId => { try { const v = localStorage.getItem(KEY) as PaletteId | null; if (v && PALETTES.some((p) => p.id === v)) return v } catch { /* private window */ } return DEFAULT_PALETTE }
let current: PaletteId = typeof window === 'undefined' ? DEFAULT_PALETTE : read()
const subs = new Set<() => void>()
export const getPaletteId = () => current
export function setPaletteId(id: PaletteId) {
  if (!PALETTES.some((p) => p.id === id) || id === current) return
  current = id
  try { localStorage.setItem(KEY, id) } catch { /* private window */ }
  subs.forEach((f) => f())
}
const subscribe = (f: () => void) => { subs.add(f); return () => { subs.delete(f) } }
export const paletteById = (id: string): Palette => PALETTES.find((p) => p.id === id) || PALETTES[0]

/** The palette in use, and a setter; every chart that calls this redraws when the person picks another one. */
export function useChartPalette() {
  const id = useSyncExternalStore(subscribe, getPaletteId, () => DEFAULT_PALETTE)
  return { id, palette: paletteById(id), setPalette: setPaletteId }
}
export const seriesColors = (p: Palette, dark: boolean) => (dark ? p.dark : p.light)
/** Product roles: blue = current / correct, orange = defect, grey = baseline (the first three colours of every palette). */
export const roles = (p: Palette, dark: boolean) => { const c = seriesColors(p, dark); return { current: c[0], defect: c[1], baseline: c[2], good: c[4], bad: c[6] } }
/** A sequential ramp (for heat maps): the palette's first colour from a pale tint to full strength. */
export const sequential = (p: Palette, dark: boolean, n = 6) => { const c = seriesColors(p, dark)[0], from = dark ? '#1E2030' : '#F0F4FB'; return Array.from({ length: n }, (_, i) => mix(from, c, 0.12 + (0.88 * i) / Math.max(1, n - 1))) }
/** A diverging ramp: defect colour, a neutral middle, current colour. */
export const diverging = (p: Palette, dark: boolean, n = 7) => {
  const r = roles(p, dark), mid = dark ? '#3A3F5A' : '#EEF1F6'
  return Array.from({ length: n }, (_, i) => { const t = i / (n - 1); return t < 0.5 ? mix(r.defect, mid, t * 2) : mix(mid, r.current, (t - 0.5) * 2) })
}
