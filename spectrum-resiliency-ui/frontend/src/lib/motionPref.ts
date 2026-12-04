// One place that decides whether the interface moves.
//
//   On  (the default)  everything moves, whatever the operating system reports. Remote and virtual desktops often report
//                      "reduce motion" when nobody asked for it, and the product is built to be calm (slow, small, nothing that flashes
//                      more than three times a second), so the OS flag is deliberately not followed.
//   Off                a person's own choice, kept in this browser: the background shows its still frame, nothing drifts or pulses,
//                      and moves between states are short fades.
//
// The one exception to "On": a browser that says Save-Data and a person who never chose, so a metered link is not given 15 MB of video.
import { useSyncExternalStore } from 'react'

export type MotionMode = 'on' | 'off'
const KEY = 'rs_motion'

const read = (): MotionMode | null => { try { const v = localStorage.getItem(KEY); return v === 'on' || v === 'off' ? v : null } catch { return null } }
const saveData = () => !!(typeof navigator !== 'undefined' && (navigator as unknown as { connection?: { saveData?: boolean } }).connection?.saveData)

/** The person's saved choice, or null when they have never chosen. */
export const chosenMode = (): MotionMode | null => read()
/** The mode in force. */
export const motionMode = (): MotionMode => read() ?? (saveData() ? 'off' : 'on')
/** True when motion should be off. Use this where the code used to ask the media query. */
export const motionOff = (): boolean => motionMode() === 'off'

const listeners = new Set<() => void>()
/** Sets data-motion and the motion-off class on <html>; CSS keys off them. */
export function applyMotion(): void {
  if (typeof document === 'undefined') return
  const off = motionOff()
  document.documentElement.dataset.motion = off ? 'off' : 'on'
  document.documentElement.classList.toggle('motion-off', off)
}
export function setMotionMode(m: MotionMode): void {
  try { localStorage.setItem(KEY, m) } catch { /* private window: the choice lasts until reload */ }
  applyMotion(); listeners.forEach((f) => f())
}
const subscribe = (f: () => void) => { listeners.add(f); return () => { listeners.delete(f) } }

/** React hook: true while motion is off. */
export const useMotionOff = (): boolean => useSyncExternalStore(subscribe, motionOff, () => false)
export const useMotionMode = (): MotionMode => useSyncExternalStore(subscribe, motionMode, () => 'on')

applyMotion()
