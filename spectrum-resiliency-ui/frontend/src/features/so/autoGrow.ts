// The question box grows with what is typed up to a cap, then scrolls inside itself, so the Ask button and the row under it never
// leave the panel. The cap is about 40% of the window, never less than three lines, and never more than the chat panel can show.
// Once the text is sent (or cleared) the box shrinks back.
import { useLayoutEffect, type RefObject } from 'react'

/** Height to give the box: its content height, never less than `min`, never more than `frac` of the viewport. `scroll` says whether the content is taller than the cap. */
export function growHeight(contentHeight: number, viewportHeight: number, min = 44, frac = 0.5): { height: number; scroll: boolean } {
  const cap = Math.max(min, Math.floor(viewportHeight * frac))
  return { height: Math.max(min, Math.min(contentHeight, cap)), scroll: contentHeight > cap }
}

export const COMPOSER_FRAC = 0.4
/** Three lines of text plus the box's padding: the cap is never smaller than this, however short the window is. */
export const THREE_LINES = 84
/** What the conversation above the composer always keeps, so the last answer stays in sight while a long prompt is typed. */
export const KEEP_CONVERSATION = 96

/** The tallest the question box may be: `frac` of the window (the whole room when expanded), never more than the room the panel
 *  has for it (`room`: its own height plus what the conversation above can give up), never less than three lines. */
export function composerCap(viewportHeight: number, room: number | null, expanded = false, frac = COMPOSER_FRAC, floor = THREE_LINES): number {
  const byWindow = Math.floor(viewportHeight * frac)
  const byPanel = room == null || !Number.isFinite(room) ? Infinity : Math.floor(room)
  const want = expanded && byPanel !== Infinity ? byPanel : Math.min(byWindow, byPanel)
  return Math.max(floor, want)
}

/** The box's height for its content under a cap. An empty box keeps its one-line height (`min`). */
export function composerHeight(contentHeight: number, cap: number, min = 44): { height: number; scroll: boolean } {
  const top = Math.max(min, cap)
  return { height: Math.max(min, Math.min(contentHeight, top)), scroll: contentHeight > top }
}

/** Where the box should be scrolled after it was resized: to the end when the caret is at the end (typing, or a paste at the end), else where it was. */
export function caretScroll(selectionEnd: number, length: number, scrollHeight: number, previous: number): number {
  return selectionEnd >= length ? scrollHeight : previous
}

export function useAutoGrow(ref: RefObject<HTMLTextAreaElement>, value: string, opts: { scroller?: RefObject<HTMLElement>; expanded?: boolean } = {}) {
  const { scroller, expanded = false } = opts
  useLayoutEffect(() => {
    const el = ref.current
    if (!el) return
    const fit = () => {
      const sc = scroller?.current || null
      const at = el.scrollTop, convAt = sc ? sc.scrollTop : 0
      const pinned = sc ? sc.scrollHeight - sc.scrollTop - sc.clientHeight < 4 : false
      el.style.height = 'auto'                                   // measure the real content height, and how much room the panel has
      const one = el.offsetHeight
      const room = sc ? one + sc.clientHeight - KEEP_CONVERSATION : null
      const { height, scroll } = composerHeight(el.scrollHeight, composerCap(window.innerHeight, room, expanded), Math.min(one, 64) || 44)
      el.style.height = `${height}px`
      el.style.overflowY = scroll ? 'auto' : 'hidden'
      if (scroll) el.scrollTop = caretScroll(document.activeElement === el ? el.selectionEnd : 0, el.value.length, el.scrollHeight, at)   // the box scrolls to the caret; the page never moves
      if (sc) sc.scrollTop = pinned ? sc.scrollHeight : convAt   // the conversation stays where the reader left it
    }
    fit()
    window.addEventListener('resize', fit)
    const panel = el.closest('[data-testid="copilot"]')
    const ro = typeof ResizeObserver !== 'undefined' && panel ? new ResizeObserver(fit) : null   // focus mode, the usage row, a drawer: the room changes
    if (ro && panel) ro.observe(panel)
    return () => { window.removeEventListener('resize', fit); ro?.disconnect() }
  }, [ref, scroller, value, expanded])
}
