// Workspace cards as springs, not transitions. Adapted from React Bits' TiltedCard spring integrator
// (https://github.com/DavidHDev/react-bits, MIT + Commons Clause, (c) 2026 David Haz).
//
// Why springs (Apple, "Designing Fluid Interfaces"): a spring always starts from where the card is *now* and keeps its
// velocity when the target changes, so a hover that starts a flip and then leaves halfway turns the card back smoothly
// instead of cutting or restarting a fixed 1 s transition. Tilt, lift and flip are independent springs (one per axis).
//
//  tilt  critically damped-ish (zeta 0.9), follows the pointer with a soft lag
//  lift  zeta 0.95, the card rises a little toward you on hover
//  flip  zeta 0.86 - a paper card: a few percent of settle, no wobble; it starts after a 90 ms hover intent
//  deal  the first turn when the deck arrives is the same flip spring, starting face down
// The loop runs only while something is moving, and stops for off-screen cards.

type Opts = { onFlip?: (toBack: boolean) => void; reduce?: boolean; dealDelay?: number; faceUp?: boolean }
export type S = Record<string, number>

export const springStep = (s: S, k: string, target: number, omega: number, zeta: number, dt: number) => {
  const v = 'v' + k, n = Math.max(1, Math.ceil(dt / (1 / 240))), h = dt / n
  for (let i = 0; i < n; i++) { s[v] += (omega * omega * (target - s[k]) - 2 * zeta * omega * s[v]) * h; s[k] += s[v] * h }
  if (Math.abs(target - s[k]) < 0.01 && Math.abs(s[v]) < 0.02) { s[k] = target; s[v] = 0; return false }
  return true
}

export function attachCardSpring(slot: HTMLElement, o: Opts = {}): () => void {
  const tilt = slot.querySelector<HTMLElement>('.tilt'), flip = slot.querySelector<HTMLElement>('.flip'), shine = slot.querySelector<HTMLElement>('.shine')
  if (!tilt || !flip) return () => undefined
  const reduce = !!o.reduce
  const s: S = { rx: 0, vrx: 0, ry: 0, vry: 0, lift: 0, vlift: 0, flip: reduce || o.faceUp ? 0 : -180, vflip: 0 }
  let px = 0, py = 0, over = false, back = false, raf = 0, last = 0, intent = 0, visible = true

  // in the carousel only the centre card turns over; the ones beside it wait to be brought forward (data-side is set by cardsCarousel.ts)
  const isSide = () => slot.dataset.side === '1'
  const target = () => !isSide() && (back || slot.matches(':focus-within') || slot.classList.contains('flipped'))
  const frame = (now: number) => {
    // real elapsed time (substepped in step()), so a slow frame rate never makes the motion itself slower
    const dt = Math.min(0.25, (now - (last || now)) / 1000 || 1 / 60); last = now
    let busy = false
    busy = springStep(s, 'rx', over && !reduce ? -py * 8 : 0, 12, 0.95, dt) || busy
    busy = springStep(s, 'ry', over && !reduce ? px * 10 : 0, 12, 0.95, dt) || busy
    busy = springStep(s, 'lift', over && !reduce ? 1 : 0, 14, 1, dt) || busy
    busy = springStep(s, 'flip', target() ? 180 : 0, reduce ? 40 : 12.5, 0.92, dt) || busy   // settles in ~0.45 s, no visible overshoot
    tilt.style.transform = `rotateX(${s.rx.toFixed(3)}deg) rotateY(${s.ry.toFixed(3)}deg) translateZ(${(s.lift * 12).toFixed(2)}px)`
    // a physical arc: the card lifts a little while it turns (peaks at 90 deg) and settles flat (Figma smart-animate feel)
    const arc = 1 + 0.04 * Math.abs(Math.sin((s.flip * Math.PI) / 180))
    flip.style.transform = `rotateY(${s.flip.toFixed(3)}deg) scale(${arc.toFixed(4)})`
    if (shine) { shine.style.setProperty('--mx', `${((px + 0.5) * 100).toFixed(1)}%`); shine.style.setProperty('--my', `${((py + 0.5) * 100).toFixed(1)}%`) }
    raf = busy && visible ? requestAnimationFrame(frame) : 0
    if (!raf) last = 0
  }
  const kick = () => { if (!raf) raf = requestAnimationFrame(frame) }
  const setBack = (b: boolean) => { if (b !== back) { back = b; o.onFlip?.(b) } kick() }

  // while a button is held the tilt holds still, so press and release land on the same spot and the click counts
  let pressed = false
  const down = () => { pressed = true }, up = () => { pressed = false }
  // over the card's own button the card holds still: a target never moves under the pointer
  const move = (e: PointerEvent) => { if (pressed || (e.target as Element)?.closest?.('button, a')) return; const r = slot.getBoundingClientRect(); px = (e.clientX - r.left) / r.width - 0.5; py = (e.clientY - r.top) / r.height - 0.5; kick() }
  const enter = (e: PointerEvent) => {
    if (e.pointerType !== 'mouse' || isSide() || slot.closest('.dragging')) return
    over = true; move(e)
    clearTimeout(intent); intent = window.setTimeout(() => setBack(true), 70)   // hover intent: sweeping across the deck flips nothing
  }
  const leave = (e: PointerEvent) => { if (e.pointerType !== 'mouse') return; over = false; clearTimeout(intent); setBack(false) }
  const focus = () => kick()
  slot.addEventListener('pointerenter', enter); slot.addEventListener('pointerleave', leave); slot.addEventListener('pointermove', move, { passive: true })
  slot.addEventListener('focusin', focus); slot.addEventListener('focusout', focus)
  slot.addEventListener('pointerdown', down); addEventListener('pointerup', up); addEventListener('pointercancel', up)
  const mo = new MutationObserver(kick); mo.observe(slot, { attributes: true, attributeFilter: ['class'] })   // touch toggles .flipped
  const io = new IntersectionObserver((es) => { visible = es.some((x) => x.isIntersecting); if (visible) kick() }); io.observe(slot)

  // the deal: arrive face down and turn over on the flip spring
  const deal = window.setTimeout(kick, o.dealDelay ?? 0)
  if (reduce) frame(performance.now())
  return () => {
    cancelAnimationFrame(raf); clearTimeout(intent); clearTimeout(deal); mo.disconnect(); io.disconnect()
    slot.removeEventListener('pointerenter', enter); slot.removeEventListener('pointerleave', leave); slot.removeEventListener('pointermove', move)
    slot.removeEventListener('focusin', focus); slot.removeEventListener('focusout', focus)
    slot.removeEventListener('pointerdown', down); removeEventListener('pointerup', up); removeEventListener('pointercancel', up)
  }
}
