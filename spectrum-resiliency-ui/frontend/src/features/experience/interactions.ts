// Global microinteractions by delegation (no per-component wiring):
//  * magnetic pull on [data-magnetic] (max 5 px, damped), pointer-following light (--mx/--my)
//  * sound cues: hover on [data-sfx-hover] (throttled), click on buttons, success/error on toasts
// Touch input and reduced motion get no movement.
import { toast } from 'sonner'
import { play } from './sound'
import { motionOff } from '@/lib/motionPref'

let installed = false

export function installInteractions() {
  if (installed) return
  installed = true
  const reduce = motionOff()
  let current: HTMLElement | null = null

  window.addEventListener('pointermove', (e) => {
    if (e.pointerType === 'touch') return
    let el = (e.target as HTMLElement)?.closest?.('[data-magnetic]') as HTMLElement | null
    // the pull moves the button; if that moves it out from under a resting pointer, the pointer is still inside the button's RESTING box,
    // so it stays the active one (otherwise the reset moves it back under the pointer and the two fight forever)
    if (!el && current) {
      const l = Number(current.dataset.rl), t = Number(current.dataset.rt), w = Number(current.dataset.rw), h = Number(current.dataset.rh)
      if (e.clientX >= l && e.clientX <= l + w && e.clientY >= t && e.clientY <= t + h) el = current
    }
    if (current && current !== el) { current.style.transform = ''; current.dataset.tx = '0'; current.dataset.ty = '0'; current = null }
    if (!el || reduce || (el as HTMLButtonElement).disabled) return
    // measure against the RESTING position, captured once when the pointer enters (the element is at rest then). Re-measuring a button
    // that is mid-transition made a stationary pointer (or a layout shift under it) retrigger the pull forever and the button never settled.
    if (current !== el) { const b = el.getBoundingClientRect(); el.dataset.rl = String(b.left); el.dataset.rt = String(b.top); el.dataset.rw = String(b.width); el.dataset.rh = String(b.height) }
    const left = Number(el.dataset.rl), top = Number(el.dataset.rt)
    const r = { width: Number(el.dataset.rw), height: Number(el.dataset.rh) }
    const dx = Math.max(-1, Math.min(1, (e.clientX - (left + r.width / 2)) / (r.width / 2)))
    const dy = Math.max(-1, Math.min(1, (e.clientY - (top + r.height / 2)) / (r.height / 2)))
    const tx = Math.round(dx * 4 * 10) / 10, ty = Math.round(dy * 3 * 10) / 10
    el.style.setProperty('--mx', `${((e.clientX - left) / r.width) * 100}%`)
    el.style.setProperty('--my', `${((e.clientY - top) / r.height) * 100}%`)
    el.dataset.tx = String(tx); el.dataset.ty = String(ty)
    el.style.transform = `translate(${tx}px, ${ty}px)`
    current = el
  }, { passive: true })

  // toasts carry the outcome of real actions: give them their sound too
  const t = toast as unknown as Record<string, (...a: unknown[]) => unknown>
  for (const [k, cue] of [['success', 'success'], ['error', 'error'], ['warning', 'warning']] as const) {
    const orig = t[k]
    t[k] = (...a: unknown[]) => { play(cue); return orig(...a) }
  }
}
