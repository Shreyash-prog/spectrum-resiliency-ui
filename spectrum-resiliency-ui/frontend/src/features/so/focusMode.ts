// Focus mode for the Insight Agent chat: the pure rules (shortcut, Escape, URL, persistence, phases) and the small shared store.
// The chat stays mounted the whole time (a class on its root makes it a full-screen layer), so streaming, drafts and scroll are kept.
import { useSyncExternalStore } from 'react'
import { motionOff } from '@/lib/motionPref'

export type Phase = 'off' | 'on' | 'leaving'
export const FOCUS_KEYS = { left: 'so_focus_left', right: 'so_focus_right', def: 'so_focus_default' } as const
export const LEAVE_MS = 180

export type KeyLike = { key: string; ctrlKey: boolean; metaKey: boolean; shiftKey: boolean; altKey: boolean }
/** Ctrl or Cmd + Shift + F. */
export const isShortcut = (e: KeyLike) => (e.ctrlKey || e.metaKey) && e.shiftKey && !e.altKey && e.key.toLowerCase() === 'f'
export const shortcutLabel = (mac: boolean) => (mac ? '⌘⇧F' : 'Ctrl+Shift+F')

export type EscapeInput = { defaultPrevented: boolean; targetIsEditBox: boolean; popoverOpen: boolean; leftOpen: boolean; rightOpen: boolean }
/** What Escape does in focus mode: never steal it from an open menu, popover, dialog or the edit box; close a drawer first; otherwise leave. */
export function escapeAction(s: EscapeInput): 'ignore' | 'close-left' | 'close-right' | 'exit' {
  if (s.defaultPrevented || s.targetIsEditBox || s.popoverOpen) return 'ignore'
  if (s.rightOpen) return 'close-right'
  if (s.leftOpen) return 'close-left'
  return 'exit'
}

/** ?focus=1 (or #focus) opens the chat in focus mode. */
export function wantsFocusFromUrl(search: string, hash: string): boolean {
  const q = new URLSearchParams(search.startsWith('?') ? search.slice(1) : search)
  return q.get('focus') === '1' || hash === '#focus'
}
export function withFocusParam(search: string, on: boolean): string {
  const q = new URLSearchParams(search.startsWith('?') ? search.slice(1) : search)
  if (on) q.set('focus', '1'); else q.delete('focus')
  const s = q.toString()
  return s ? `?${s}` : ''
}

type Store = { getItem(k: string): string | null; setItem(k: string, v: string): void }
export const keyFor = (base: string, who?: string | null) => (who ? `${base}:${String(who).toLowerCase()}` : base)
export function readFlag(store: Store | null, key: string, fallback = false): boolean {
  try { const v = store?.getItem(key); return v == null ? fallback : v === '1' } catch { return fallback }
}
export function writeFlag(store: Store | null, key: string, on: boolean) { try { store?.setItem(key, on ? '1' : '0') } catch { /* private window */ } }

/** The next phase after a request to open or close. Reduced motion skips the leaving phase. */
export function nextPhase(cur: Phase, to: 'on' | 'off', reduce: boolean): Phase {
  if (to === 'on') return 'on'
  if (cur === 'off') return 'off'
  return reduce ? 'off' : 'leaving'
}

/** Show "Jump to latest" once the reader has scrolled well above the end. */
export const showJump = (el: { scrollHeight: number; scrollTop: number; clientHeight: number }, slack = 240) => el.scrollHeight - el.scrollTop - el.clientHeight > slack

// ---------------------------------------------------------------- store
type S = { phase: Phase; left: boolean; right: boolean }
const ls = (): Store | null => { try { return typeof localStorage === 'undefined' ? null : localStorage } catch { return null } }
let state: S = { phase: 'off', left: readFlag(ls(), FOCUS_KEYS.left), right: readFlag(ls(), FOCUS_KEYS.right) }
const subs = new Set<() => void>()
const set = (p: Partial<S>) => { state = { ...state, ...p }; subs.forEach((f) => f()) }
const reduced = () => typeof matchMedia !== 'undefined' && motionOff()
let timer: ReturnType<typeof setTimeout> | undefined

export const focusState = () => state
export function enterFocus() { clearTimeout(timer); set({ phase: nextPhase(state.phase, 'on', reduced()) }) }
export function exitFocus() {
  const p = nextPhase(state.phase, 'off', reduced())
  set({ phase: p })
  if (p === 'leaving') { clearTimeout(timer); timer = setTimeout(() => set({ phase: 'off' }), LEAVE_MS) }
}
export const toggleFocus = () => (state.phase === 'on' ? exitFocus() : enterFocus())
export function setDrawer(side: 'left' | 'right', open: boolean) { writeFlag(ls(), FOCUS_KEYS[side], open); set({ [side]: open } as Partial<S>) }
const subscribe = (f: () => void) => { subs.add(f); return () => { subs.delete(f) } }
export function useFocusMode() { return useSyncExternalStore(subscribe, focusState, focusState) }
/** Test hook: put the store back to a known state. */
export function resetFocusForTests(p: Partial<S> = {}) { clearTimeout(timer); state = { phase: 'off', left: false, right: false, ...p } }
