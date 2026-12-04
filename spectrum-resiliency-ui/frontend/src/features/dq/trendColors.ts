/* Colour semantics for DQ trending and Load trending (theme tokens, light + dark).
 *
 * DQ error counts / reject rate: a rise is bad (red ▲), a fall is good (green ▼),
 * inside the expected band is neutral (brand blue). Load volume: both directions are
 * anomalies, but a drop (missing data) is red ▼ and a spike (duplicates, backfill) is
 * amber ▲. Colour is never the only signal: every flagged bar also carries a glyph and
 * a text label.
 */

export const TOKENS = {
  rise: 'rgb(var(--bad))',
  fall: 'rgb(var(--ok))',
  inside: 'rgb(var(--bar-base, var(--brand-500)))',   // inside a workspace: neutral ink bars, like the reference
  band: 'rgb(var(--brand-500))',
  expected: 'rgb(var(--ink-2))',
  stat: 'rgb(var(--info))',
  pending: 'rgb(var(--ink-3))',
  spike: 'rgb(var(--bar-hi, var(--warn)))',           // inside a workspace: the area colour
  drop: 'rgb(var(--bad))',
  partial: 'rgb(var(--line-strong))',
} as const

export const GLYPH = { up: '▲', down: '▼' } as const

export type BarStyle = { fill: string; opacity: number; glyph: string; label: string; tone: 'bad' | 'ok' | 'warn' | 'brand' | 'neutral' }

/** DQ point -> bar style. `flag` / `severity` / `expected` come from the series' method fields. */
export function dqBarStyle(p: { flag?: string | null; severity?: string | null; expected?: number | null }): BarStyle {
  const strong = p.severity === 'high'
  if (p.flag === 'rise') return { fill: TOKENS.rise, opacity: strong ? 1 : 0.7, glyph: GLYPH.up, label: strong ? 'Strong rise' : 'Rise', tone: 'bad' }
  if (p.flag === 'fall') return { fill: TOKENS.fall, opacity: strong ? 1 : 0.7, glyph: GLYPH.down, label: strong ? 'Strong fall' : 'Fall', tone: 'ok' }
  if (p.expected == null) return { fill: TOKENS.pending, opacity: 0.4, glyph: '', label: 'Not scored', tone: 'neutral' }
  return { fill: TOKENS.inside, opacity: 0.85, glyph: '', label: 'Inside band', tone: 'brand' }
}

/** Load point -> bar style. Uses the server's `direction` (up/down) and `status`. */
export function loadBarStyle(p: { partial?: boolean; status?: string; direction?: string | null; is_spike?: boolean; is_drop?: boolean }): BarStyle {
  if (p.partial) return { fill: TOKENS.partial, opacity: 0.8, glyph: '', label: 'In progress', tone: 'neutral' }
  const dir = p.direction ?? (p.is_spike ? 'up' : p.is_drop ? 'down' : null)
  const strong = p.status !== 'warning'
  if (dir === 'down') return { fill: TOKENS.drop, opacity: strong ? 1 : 0.55, glyph: GLYPH.down, label: strong ? 'Drop' : 'Slightly low', tone: 'bad' }
  if (dir === 'up') return { fill: TOKENS.spike, opacity: strong ? 1 : 0.55, glyph: GLYPH.up, label: strong ? 'Spike' : 'Slightly high', tone: 'warn' }
  return { fill: TOKENS.inside, opacity: 0.85, glyph: '', label: p.status === 'neutral' ? 'Not scored' : 'Inside range', tone: 'brand' }
}

/** True when no day has a value for the chosen measure (e.g. Reject % with no source totals): the chart would be blank, so the page says why instead. */
export function noPlottableValues(rows: { value?: number | null }[]): boolean {
  return !rows.some((r) => r.value != null && Number.isFinite(Number(r.value)))
}
