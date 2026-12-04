// Pure layout helpers for the Run flow panel ("How this answer was produced"): where the panel sits so it stays inside the
// window, how tall it may be before it scrolls inside itself, how a step title wraps, and when the list follows the running step.

/** Up to `lines` lines of at most `max` characters, broken at spaces (a single long word is broken, never dropped). The last line ends with … when text is left over. */
export function wrapLabel(text: string, max = 15, lines = 2): string[] {
  const words = String(text || '').trim().split(/\s+/).filter(Boolean).flatMap((w) => (w.length > max ? w.match(new RegExp(`.{1,${max}}`, 'g')) || [w] : [w]))
  const out: string[] = []
  let i = 0
  while (i < words.length && out.length < lines) {
    let line = words[i++]
    while (i < words.length && (line + ' ' + words[i]).length <= max) line += ' ' + words[i++]
    out.push(line)
  }
  if (i < words.length && out.length) { const last = out[out.length - 1]; out[out.length - 1] = (last.length >= max ? last.slice(0, max - 1) : last) + '…' }
  return out.length ? out : ['']
}

export type Box = { left: number; right: number; bottom: number }
/** The panel hangs under its button, right edges aligned, but never leaves the window: `left` is relative to the button's own box,
 *  `maxHeight` is what is left under the button (never less than `minHeight`, never more than the window allows). */
export function flowPlacement(anchor: Box, viewport: { width: number; height: number }, want = 468, gap = 10, margin = 12, minHeight = 220): { left: number; width: number; maxHeight: number } {
  const width = Math.max(240, Math.min(want, viewport.width - 2 * margin))
  const x = Math.min(Math.max(anchor.right - width, margin), Math.max(margin, viewport.width - width - margin))
  const room = viewport.height - (anchor.bottom + gap) - margin * 2
  return { left: Math.round(x - anchor.left), width: Math.round(width), maxHeight: Math.round(Math.max(Math.min(minHeight, viewport.height - 2 * margin), room)) }
}

/** The scroll position that brings the running step into view, or null when it already is (the list is then left alone). */
export function followScroll(chip: { top: number; bottom: number }, view: { scrollTop: number; height: number; scrollHeight: number }, pad = 24): number | null {
  if (chip.top >= view.scrollTop + pad && chip.bottom <= view.scrollTop + view.height - pad) return null
  const centred = (chip.top + chip.bottom) / 2 - view.height / 2
  return Math.round(Math.max(0, Math.min(centred, view.scrollHeight - view.height)))
}
