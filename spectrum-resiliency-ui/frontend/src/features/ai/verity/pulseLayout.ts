// Where everything on the Pulse Board sits, worked out in one place so that no label can leave the drawing.
// The board is an SVG with a fixed viewBox that scales to the card (about 335 px wide on a laptop). Labels are anchored beside their station:
// to the left of the stations in the left lane, to the right of those in the right lane. Each side has to hold the widest label, so the
// viewBox keeps a margin and the labels are short: a station name and its time (the lane captions already say who does the work).
import type { StationId } from './verityRun'

export const BOARD = { W: 432, H: 668, dx: 10, dy: 28 }              // drawing size; dx/dy shift the original 400 x 640 layout inside it
export const LABEL_GAP = 32                                           // from the station centre to the label
export const NAME_SIZE = 13
export const TIME_SIZE = 11.5

/** Station centres in the original layout (before the dx/dy shift). Left lane x=110 (Claude), right lane x=290 (Studio). */
export const POS: Record<StationId, [number, number]> = {
  scope: [290, 58], planner: [110, 118], factcheck: [290, 180], author: [110, 246], validator: [290, 308],
  guard: [290, 372], runner: [290, 436], critic: [110, 470], forecaster: [290, 534], reporter: [200, 600],
}

/** The short names drawn on the board (the full name stays in the tooltip). */
export const SHORT: Record<StationId, string> = {
  scope: 'Scope', planner: 'Planner', factcheck: 'Fact-check', author: 'Author', validator: 'SQL check',
  guard: 'Guard', runner: 'Runner', critic: 'Critic', forecaster: 'Forecaster', reporter: 'Reporter',
}

/** Time shown under a station: 154 ms, 1.3 s, 12m 37s. Compact, so it always fits beside the station. */
export function fmtTime(ms: number): string {
  if (ms < 1000) return `${Math.round(ms)} ms`
  if (ms < 60_000) return `${(ms / 1000).toFixed(1)} s`
  const m = Math.floor(ms / 60_000), s = Math.round((ms % 60_000) / 1000)
  return s === 60 ? `${m + 1}m 00s` : `${m}m ${String(s).padStart(2, '0')}s`
}

/** A safe over-estimate of a text's drawn width in drawing units (no DOM needed, so tests can use it). */
export function textWidth(text: string, fontSize: number, bold = false): number {
  let w = 0
  for (const ch of text) {
    if ('il.,:;\'|!1 '.includes(ch)) w += 0.34
    else if ('mwMW'.includes(ch)) w += 0.95
    else if (ch >= 'A' && ch <= 'Z') w += 0.72
    else if (ch >= '0' && ch <= '9') w += 0.62
    else w += 0.6
  }
  return w * fontSize * (bold ? 1.1 : 1.04)
}

export type Box = { id: string; x0: number; x1: number; y0: number; y1: number }

/** Left and right edge of a station's two label lines, in drawing units (dx applied). */
export function labelBoxes(k: StationId, time: string): Box[] {
  const [x, y] = POS[k]
  const left = x < 200
  const nameW = textWidth(SHORT[k], NAME_SIZE, true), timeW = textWidth(time, TIME_SIZE)
  const edge = left ? x + BOARD.dx - LABEL_GAP : x + BOARD.dx + LABEL_GAP
  const span = (w: number) => (left ? [edge - w, edge] : [edge, edge + w])
  const [n0, n1] = span(nameW), [t0, t1] = span(timeW)
  const Y = y + BOARD.dy
  return [{ id: `${k}:name`, x0: n0, x1: n1, y0: Y - 6 - NAME_SIZE * 0.78, y1: Y - 6 + 3 }, { id: `${k}:time`, x0: t0, x1: t1, y0: Y + 13 - TIME_SIZE * 0.78, y1: Y + 13 + 3 }]
}

/** Every label box for the longest strings the board can show, and whether each stays inside the drawing with a margin. */
export function overflow(times: Partial<Record<StationId, string>> = {}, margin = 4): Box[] {
  const bad: Box[] = []
  for (const k of Object.keys(POS) as StationId[]) {
    for (const b of labelBoxes(k, times[k] ?? '12m 37s')) if (b.x0 < margin || b.x1 > BOARD.W - margin || b.y0 < 0 || b.y1 > BOARD.H) bad.push(b)
  }
  return bad
}

/** Do two boxes overlap (used to check that two lines of text on the board never sit on each other)? */
export const overlaps = (a: Box, b: Box, pad = 0) => a.x0 < b.x1 + pad && b.x0 < a.x1 + pad && a.y0 < b.y1 + pad && b.y0 < a.y1 + pad

// ----------------------------------------------------------------------------------------------------------------------------------
// The wires between stations. They live here (not in the component) so a test can walk along each one and prove that none runs through a
// label. The two 'link' wires used to loop around the right-hand edge, straight through the Validator / Guard / Runner labels; they now
// run through the free gap between the two lanes.
export type WirePath = { from: StationId; to: StationId; d: string; loop?: 'repair' | 'fix'; link?: boolean }

export function curve(a: StationId, b: StationId): string {
  const [x1, y1] = POS[a]
  const [x2, y2] = POS[b]
  const my = (y1 + y2) / 2
  return `M${x1} ${y1} C${x1} ${my}, ${x2} ${my}, ${x2} ${y2}`
}

export const WIRES: WirePath[] = [
  { from: 'scope', to: 'planner', d: curve('scope', 'planner') },
  { from: 'planner', to: 'factcheck', d: curve('planner', 'factcheck') },
  { from: 'factcheck', to: 'author', d: curve('factcheck', 'author') },
  { from: 'author', to: 'validator', d: curve('author', 'validator') },
  { from: 'validator', to: 'guard', d: 'M290 308 L290 372' },
  { from: 'guard', to: 'runner', d: 'M290 372 L290 436' },
  { from: 'runner', to: 'critic', d: curve('runner', 'critic') },
  { from: 'validator', to: 'author', d: 'M262 300 C215 300, 180 262, 136 254', loop: 'repair' },
  { from: 'critic', to: 'author', d: 'M134 464 C170 440, 170 290, 134 258', loop: 'fix' },
  { from: 'critic', to: 'factcheck', d: 'M136 462 C196 430, 226 300, 266 190', link: true },
  { from: 'factcheck', to: 'forecaster', d: 'M268 196 C176 280, 176 450, 266 528', link: true },
  { from: 'forecaster', to: 'reporter', d: curve('forecaster', 'reporter') },
]

/** Points along an SVG path made only of M, L and C commands (absolute), in drawing units (dx / dy applied). */
export function wirePoints(d: string, steps = 60): [number, number][] {
  const t = d.replace(/[MLC]/g, (m) => ` ${m} `).replace(/,/g, ' ').trim().split(/\s+/)
  const out: [number, number][] = []
  let i = 0, cx = 0, cy = 0
  const num = () => parseFloat(t[i++])
  while (i < t.length) {
    const cmd = t[i++]
    if (cmd === 'M') { cx = num(); cy = num(); out.push([cx, cy]) }
    else if (cmd === 'L') { const x = num(), y = num(); for (let s = 1; s <= steps; s++) out.push([cx + ((x - cx) * s) / steps, cy + ((y - cy) * s) / steps]); cx = x; cy = y }
    else if (cmd === 'C') {
      const x1 = num(), y1 = num(), x2 = num(), y2 = num(), x = num(), y = num()
      for (let s = 1; s <= steps; s++) {
        const u = s / steps, v = 1 - u
        out.push([v ** 3 * cx + 3 * v * v * u * x1 + 3 * v * u * u * x2 + u ** 3 * x, v ** 3 * cy + 3 * v * v * u * y1 + 3 * v * u * u * y2 + u ** 3 * y])
      }
      cx = x; cy = y
    }
  }
  return out.map(([x, y]) => [x + BOARD.dx, y + BOARD.dy])
}

/** Every (wire, label) pair where the wire passes through the label box (padded by `pad`), for the longest strings. */
export function wireCrossings(times: Partial<Record<StationId, string>> = {}, pad = 3): { wire: string; label: string }[] {
  const hits: { wire: string; label: string }[] = []
  for (const w of WIRES) {
    const pts = wirePoints(w.d)
    for (const k of Object.keys(POS) as StationId[]) {
      for (const b of labelBoxes(k, times[k] ?? '12m 37s')) {
        if (pts.some(([x, y]) => x > b.x0 - pad && x < b.x1 + pad && y > b.y0 - pad && y < b.y1 + pad)) hits.push({ wire: `${w.from}>${w.to}${w.loop ? ':' + w.loop : w.link ? ':link' : ''}`, label: b.id })
      }
    }
  }
  return hits
}
