// The state of one chart's focus layer, and the rules that go with it. Pure, so it is tested without a browser.
import type { ChartType } from '@/lib/dashboardStyle'

export type FocusState = { open: boolean; legend: boolean; labels: boolean; zoom: boolean; normalize: boolean; table: boolean; type: ChartType; resetKey: number }
export const INITIAL: FocusState = { open: false, legend: true, labels: false, zoom: false, normalize: false, table: false, type: 'auto', resetKey: 0 }
export type FocusAction = { t: 'open' } | { t: 'close' } | { t: 'toggle'; k: 'legend' | 'labels' | 'zoom' | 'normalize' | 'table' } | { t: 'type'; v: ChartType } | { t: 'reset' }

export function focusReducer(s: FocusState, a: FocusAction): FocusState {
  switch (a.t) {
    case 'open': return { ...s, open: true }
    case 'close': return { ...s, open: false }
    case 'toggle': return { ...s, [a.k]: !s[a.k] }
    case 'type': return { ...s, type: s.type === a.v ? 'auto' : a.v }
    case 'reset': return { ...INITIAL, open: s.open, resetKey: s.resetKey + 1 }     // a new key remounts the chart, which drops any zoom
  }
}
/** Escape leaves the focus layer, unless it is closing something inside it (a menu, the palette list) or the person is typing. */
export function escapeShouldClose(key: string, ctx: { menuOpen: boolean; typing: boolean }) { return key === 'Escape' && !ctx.menuOpen && !ctx.typing }
/** Which chart types a chart offers: the ones it lists, only while it is in the focus layer. */
export function typesFor(offered: ChartType[] | undefined, focus: boolean): ChartType[] { return focus && offered?.length ? offered : [] }
/** Tab stays inside the layer: from the last control to the first and back. Returns the index to focus, or null to let the browser decide. */
export function trapTarget(index: number, count: number, shift: boolean): number | null {
  if (count < 1) return null
  if (shift && index <= 0) return count - 1
  if (!shift && index >= count - 1) return 0
  return null
}
