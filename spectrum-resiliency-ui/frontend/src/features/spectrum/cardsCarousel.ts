// The cards as a carousel: one card centred, the others turned toward it in depth and fading away.
//
//  * position is a number of cards (carouselMath.ts) that a critically damped spring (cardSpring.springStep) pulls toward a
//    whole-card target, so a button, a key, a flick or the idle drift all arrive the same unhurried way and a new target
//    mid-move keeps the velocity it already has
//  * drag / swipe: pointer events (mouse, touch, pen); a flick's velocity decides how far it carries (never past two cards)
//  * wheel / trackpad: horizontal movement steps one card at a time (with a short cooldown, so the tail of a trackpad swipe
//    does not skip cards); a plain vertical wheel is left to the page
//  * keys: arrows, Home, End; buttons and dots call go()/next()/prev()
//  * idle drift: moves on by one card every few seconds while nobody is hovering, focused, dragging or has touched it lately
//  * only transform and a custom property are written per frame (no layout), and only while something is moving
//  * with Motion Off the same carousel runs without springs or drift: a move is a 120 ms fade to the new place
import { springStep, type S } from './cardSpring'
import { activeOf, clamp, loops, offsetOf, poseAt, rubber, snapTarget, targetFor, type Geometry } from './carouselMath'

export type CarouselApi = { go: (i: number) => void; next: () => void; prev: () => void; active: () => number; destroy: () => void }
type Opts = { reduce: boolean; start?: number; onActive: (i: number) => void; onMove?: () => void; drift?: boolean }

const DRIFT_EVERY = 7000      // ms between idle advances
const QUIET_AFTER = 20000     // ms of no interaction before the drift resumes
const OMEGA = 7.5             // spring stiffness: the move settles in about 0.7 s, with no overshoot (zeta 1)

export function attachCarousel(deck: HTMLElement, o: Opts): CarouselApi {
  const stage = deck.parentElement || deck
  const slots = Array.from(deck.querySelectorAll<HTMLElement>('.ws-slot'))
  const n = slots.length
  if (n < 2) {
    // one card (or none): nothing to move
    o.onActive(0)
    return { go: () => undefined, next: () => undefined, prev: () => undefined, active: () => 0, destroy: () => undefined }
  }
  const infinite = loops(n)
  const s: S = { pos: clamp(o.start ?? 0, 0, n - 1), vpos: 0 }
  let tgt = s.pos
  let geo: Geometry = { step: 220, depth: 150, angle: 36 }
  let raf = 0, last = 0, busy = false
  let dragging = false, moved = false, id = -1, x0 = 0, p0 = 0
  let samples: { t: number; x: number }[] = []
  let shownActive = -1, interactedAt = 0, hovering = false, wheelAcc = 0, wheelAt = 0, driftT = 0

  const measure = () => {
    const cw = slots[0].offsetWidth || 280
    const narrow = deck.clientWidth < 700
    geo = { step: cw * (narrow ? 0.8 : 0.74), depth: narrow ? 110 : 150, angle: narrow ? 30 : 36 }
  }

  const apply = () => {
    const act = activeOf(s.pos, n, infinite)
    for (let i = 0; i < n; i++) {
      const el = slots[i], off = offsetOf(i, s.pos, n, infinite), p = poseAt(off, geo)
      el.style.transform = `translate3d(${p.x.toFixed(2)}px, 0, ${p.z.toFixed(2)}px) rotateY(${p.rot.toFixed(3)}deg) scale(${p.scale.toFixed(4)})`
      el.style.setProperty('--o', p.opacity.toFixed(3))
      el.style.zIndex = String(p.zIndex)
      el.style.visibility = p.visible ? '' : 'hidden'
      const side = i !== act
      if ((el.dataset.side === '1') !== side || el.getAttribute('aria-current') == null) {
        if (side) { el.dataset.side = '1'; el.classList.remove('flipped') } else delete el.dataset.side
        el.tabIndex = side ? -1 : 0
        el.setAttribute('aria-current', side ? 'false' : 'true')
      }
    }
    if (act !== shownActive) { shownActive = act; o.onActive(act) }
  }

  const settle = () => { busy = false; deck.style.removeProperty('--moving'); slots.forEach((el) => { el.style.willChange = '' }) }
  const frame = (now: number) => {
    const dt = Math.min(0.1, (now - (last || now)) / 1000 || 1 / 60); last = now
    if (!dragging) {
      // Motion Off: no spring, the cards go straight to their place and CSS fades them over 120 ms
      const more = o.reduce ? (s.pos = tgt, s.vpos = 0, false) : springStep(s, 'pos', tgt, OMEGA, 1, dt)
      apply()
      if (more) { raf = requestAnimationFrame(frame); return }
    } else { apply(); raf = requestAnimationFrame(frame); return }
    raf = 0; last = 0; settle()
  }
  const kick = () => {
    if (!busy) { busy = true; slots.forEach((el) => { el.style.willChange = 'transform' }) }
    if (!raf) raf = requestAnimationFrame(frame)
  }

  const touch = () => { interactedAt = Date.now(); o.onMove?.() }
  const go = (i: number) => { touch(); tgt = targetFor(i, tgt, n, infinite); kick() }
  const step = (d: number) => { touch(); tgt = infinite ? Math.round(tgt) + d : clamp(Math.round(tgt) + d, 0, n - 1); kick() }

  // ---- drag / swipe
  const isControl = (t: EventTarget | null) => !!(t as Element | null)?.closest?.('button, a, input, textarea, select, [role="menu"]')
  const down = (e: PointerEvent) => {
    if (e.button !== 0 || isControl(e.target)) return
    id = e.pointerId; x0 = e.clientX; p0 = s.pos; moved = false; samples = [{ t: e.timeStamp, x: e.clientX }]
  }
  const move = (e: PointerEvent) => {
    if (e.pointerId !== id) return
    const dx = e.clientX - x0
    if (!dragging) {
      if (Math.abs(dx) < 6) return
      dragging = true; moved = true; touch(); deck.classList.add('dragging'); try { deck.setPointerCapture(id) } catch { /* the pointer ended */ }
      kick()
    }
    const raw = p0 - dx / geo.step
    s.pos = infinite ? raw : rubber(raw, n); s.vpos = 0
    samples.push({ t: e.timeStamp, x: e.clientX }); while (samples.length > 2 && e.timeStamp - samples[0].t > 100) samples.shift()
  }
  const up = (e: PointerEvent) => {
    if (e.pointerId !== id) return
    id = -1
    if (!dragging) return
    dragging = false; deck.classList.remove('dragging'); try { deck.releasePointerCapture(e.pointerId) } catch { /* already released */ }
    const a = samples[0], b = samples[samples.length - 1]
    const vx = a && b && b.t > a.t ? ((b.x - a.x) / (b.t - a.t)) * 1000 : 0       // px/s, positive = dragged right
    tgt = snapTarget(s.pos, -vx / geo.step, n, infinite)                           // dragging right brings the previous card
    last = 0; kick()
    window.setTimeout(() => { moved = false }, 0)
  }
  // a drag ends in a click on whatever is under the pointer: swallow it, so letting go over a card does not open or flip it
  const click = (e: Event) => { if (moved) { e.stopPropagation(); e.preventDefault() } }

  // ---- wheel / trackpad: horizontal only
  const wheel = (e: WheelEvent) => {
    const horizontal = Math.abs(e.deltaX) > Math.abs(e.deltaY) || e.shiftKey
    if (!horizontal) return
    e.preventDefault()
    const d = Math.abs(e.deltaX) > Math.abs(e.deltaY) ? e.deltaX : e.deltaY
    const now = performance.now()
    if (now - wheelAt > 160) wheelAcc = 0                      // a new gesture
    wheelAcc += d
    if (Math.abs(wheelAcc) > 40 && now - wheelAt > 380) { step(wheelAcc > 0 ? 1 : -1); wheelAcc = 0; wheelAt = now }
    else if (Math.abs(wheelAcc) > 40) wheelAcc = 0
  }

  // ---- keys
  const key = (e: KeyboardEvent) => {
    if ((e.target as Element | null)?.closest?.('input, textarea, select')) return
    const k = e.key
    if (k !== 'ArrowLeft' && k !== 'ArrowRight' && k !== 'Home' && k !== 'End') return
    e.preventDefault()
    const inDeck = deck.contains(e.target as Node)
    if (k === 'ArrowLeft') step(-1); else if (k === 'ArrowRight') step(1); else go(k === 'Home' ? 0 : n - 1)
    if (inDeck) requestAnimationFrame(() => slots[activeOf(tgt, n, infinite)]?.focus({ preventScroll: true }))   // roving focus: the new centre card
  }

  // ---- idle drift: pauses for hover, focus, a drag, a hidden tab and for a while after any interaction
  const quiet = () => !hovering && !dragging && !document.hidden && !stage.matches(':focus-within') && Date.now() - interactedAt > QUIET_AFTER
  const arm = () => {
    clearTimeout(driftT)
    if (o.drift === false || o.reduce) return        // no idle drift when motion is off
    driftT = window.setTimeout(() => { if (quiet()) { tgt = infinite ? Math.round(tgt) + 1 : (Math.round(tgt) + 1 >= n ? 0 : Math.round(tgt) + 1); kick() } arm() }, DRIFT_EVERY)
  }
  const enter = () => { hovering = true }
  const leave = () => { hovering = false }

  deck.addEventListener('pointerdown', down); deck.addEventListener('pointermove', move); deck.addEventListener('pointerup', up); deck.addEventListener('pointercancel', up)
  deck.addEventListener('click', click, true)
  deck.addEventListener('wheel', wheel, { passive: false })
  stage.addEventListener('keydown', key)
  const docKey = (e: KeyboardEvent) => { if (e.target === document.body) key(e) }      // nothing focused yet: the arrows still work on this page
  document.addEventListener('keydown', docKey)
  stage.addEventListener('pointerenter', enter); stage.addEventListener('pointerleave', leave)
  const ro = new ResizeObserver(() => { measure(); apply() }); ro.observe(deck)
  measure(); apply(); arm()

  return {
    go, next: () => step(1), prev: () => step(-1), active: () => activeOf(s.pos, n, infinite),
    destroy: () => {
      cancelAnimationFrame(raf); clearTimeout(driftT); ro.disconnect()
      deck.removeEventListener('pointerdown', down); deck.removeEventListener('pointermove', move); deck.removeEventListener('pointerup', up); deck.removeEventListener('pointercancel', up)
      deck.removeEventListener('click', click, true); deck.removeEventListener('wheel', wheel)
      stage.removeEventListener('keydown', key); document.removeEventListener('keydown', docKey); stage.removeEventListener('pointerenter', enter); stage.removeEventListener('pointerleave', leave)
      slots.forEach((el) => { el.style.transform = ''; el.style.willChange = ''; el.style.visibility = ''; el.style.zIndex = ''; el.style.removeProperty('--o'); delete el.dataset.side })
      deck.classList.remove('dragging')
    },
  }
}
