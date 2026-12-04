// Page motion, after the demand portal's: one easing family (power3.out, i.e. cubic-bezier(.2,0,0,1) in CSS), long
// enough to read (0.5-0.75 s), layered rather than all at once, and only transform + opacity so it runs on the GPU.
//
//  * the hero rises 12 px (0.34 s), then its title, text and actions follow 30 ms apart
//  * every other block waits below the fold and rises 16 px (0.34 s, 40 ms apart, 200 ms budget) as it scrolls into view
//  * blocks that appear later (data arriving) fade up softly where they are
//  * moving to another page of the same workspace keeps the place (Apple: spatial continuity): the coloured hero
//    stays put and only resizes to the next page's hero; its text and the blocks below leave first (accelerating,
//    0.2 s, motion-design: exits shorter than entrances) and the next page's text and blocks arrive (decelerating)
//  * stagger budgets stay under 500 ms in total, so long pages never feel slow to settle
// Reduced motion: nothing moves, everything is shown at once.
import { gsap } from 'gsap'
import { ScrollTrigger } from 'gsap/ScrollTrigger'
import { motionOff } from '@/lib/motionPref'

gsap.registerPlugin(ScrollTrigger)
export const EASE = 'expo.out'          // ~ cubic-bezier(.16, 1, .3, 1): prompt start, very gentle settle
export const reduced = () => motionOff()

const HERO = '[data-testid="page-header"], [data-testid="cc-summary"]'
const HERO_PARTS = 'h1, p, dl > div, [data-variant], [role="radiogroup"], a.link'

/** Animate a page as it mounts. A lazily loaded page first shows its placeholder; when the real page replaces it,
 *  the entrance runs again for the real content. Returns a cleanup for unmount / the next page. */
export function pageIn(page: HTMLElement): () => void {
  if (reduced()) return () => undefined
  let undo = enter(page)
  let first = page.firstElementChild
  const swap = new MutationObserver(() => { if (page.firstElementChild !== first) { first = page.firstElementChild; undo(); undo = enter(page) } })
  swap.observe(page, { childList: true })
  return () => { swap.disconnect(); undo() }
}

/** Marks the page as busy with a transition for `ms`: background work (the page-code prefetch) waits it out. */
export function transitionBusy(ms: number) { (window as unknown as { __soBusyUntil?: number }).__soBusyUntil = performance.now() + ms }
let handoff: { heroH: number; fromCard?: boolean } | null = null
/** Opening a workspace from its card: the card has become the hero (shared element), so the hero box is not faded. */
export function cardHandoff() { transitionBusy(2500); handoff = { heroH: 0, fromCard: true } }
const each = (n: number, per: number, budget = 0.45) => Math.min(per, budget / Math.max(1, n))
const heroOf = (root: Element) => root.querySelector<HTMLElement>(HERO)
const partsOf = (hero: HTMLElement) => Array.from(hero.querySelectorAll<HTMLElement>(HERO_PARTS)).filter((el, _i, a) => !a.some((x) => x !== el && x.contains(el))).slice(0, 8)
const blocksOf = (root: Element, hero: HTMLElement | null) => Array.from(root.children).filter((el) => el instanceof HTMLElement && el !== hero && !(hero && el.contains(hero)) && el.offsetHeight > 0) as HTMLElement[]


// ---------------------------------------------------------------- materialize (after the glass-dashboard reference)
// A surface arrives the way real material does: from a soft blur and slightly small to sharp and full size, while it
// fades in; its contents follow a beat later (secondary layer). Leaving is the reverse, shorter, ease-in. Runs on the
// Web Animations API (opacity, transform and filter), which the browser can hand to the GPU instead of GSAP writing
// styles every frame. On machines that can't keep up ("motion-lite", detected at start-up) blur is left out.
const lite = () => document.documentElement.classList.contains('motion-lite')
const OUT_SMOOTH = 'cubic-bezier(.22, 1, .36, 1)', EASE_IN = 'cubic-bezier(.4, 0, 1, 1)'
function arrive(el: HTMLElement, delay: number, y = 10, blur = 10, dur = 420) {
  el.style.opacity = ''; el.style.transform = ''
  const from: Keyframe = { opacity: 0, transform: `translate3d(0, ${y}px, 0) scale(.985)` }, to: Keyframe = { opacity: 1, transform: 'none' }
  if (!lite() && blur) { from.filter = `blur(${blur}px)`; to.filter = 'blur(0px)' }
  const a = el.animate([from, to], { duration: dur, delay: delay * 1000, easing: OUT_SMOOTH, fill: 'backwards' })
  a.onfinish = () => a.cancel()
  // secondary layer: what is inside a panel settles a beat after the panel itself
  if (el.matches('.so-panel, .card, section') && !lite()) {
    Array.from(el.children).slice(0, 6).forEach((c, i) => {
      const k = (c as HTMLElement).animate([{ opacity: 0, transform: 'translate3d(0, 4px, 0)' }, { opacity: 1, transform: 'none' }],
        { duration: 300, delay: delay * 1000 + 120 + i * 30, easing: OUT_SMOOTH, fill: 'backwards' })
      k.onfinish = () => k.cancel()
    })
  }
}
function depart(els: HTMLElement[]): Promise<unknown> {
  return Promise.all(els.map((el, i) => {
    const from: Keyframe = { opacity: 1, transform: 'none' }, to: Keyframe = { opacity: 0, transform: 'translate3d(0, -6px, 0) scale(.99)' }
    if (!lite()) { from.filter = 'blur(0px)'; to.filter = 'blur(6px)' }
    return el.animate([from, to], { duration: 180, delay: Math.min(i * 15, 60), easing: EASE_IN, fill: 'forwards' }).finished.catch(() => undefined)
  }))
}

/** Start-up check: if the first frames come slowly (software rendering, an old GPU, a busy machine), use the lighter
 *  motion (no blur) for this session. Keeps the feel smooth on Linux desktops where Chrome often renders on the CPU. */
export function detectMotionBudget() {
  if (typeof window === 'undefined' || document.documentElement.classList.contains('motion-lite')) return
  try {
    const pref = sessionStorage.getItem('so_motion') || localStorage.getItem('so_motion')
    if (pref === 'full') return                                                   // forced full motion
    if (pref === 'lite') { document.documentElement.classList.add('motion-lite'); return }
  } catch { /* */ }
  // software rendering (no usable GPU: common on Linux desktops where Chrome blocklists the driver) -> lighter motion
  try {
    const gl = document.createElement('canvas').getContext('webgl') as WebGLRenderingContext | null
    const ext = gl?.getExtension('WEBGL_debug_renderer_info')
    const name = gl ? String(gl.getParameter(ext ? ext.UNMASKED_RENDERER_WEBGL : gl.RENDERER) || '') : 'none'
    if (!gl || /swiftshader|llvmpipe|softpipe|software|basic render/i.test(name)) { document.documentElement.classList.add('motion-lite'); return }
  } catch { /* no WebGL: keep the frame check below */ }
  const f: number[] = []; let last = performance.now(), n = 0
  const tick = (now: number) => {
    f.push(now - last); last = now
    if (++n < 40) { requestAnimationFrame(tick); return }
    const s = f.slice(5).sort((a, b) => a - b), p50 = s[s.length >> 1]
    if (p50 > 24) { document.documentElement.classList.add('motion-lite'); try { sessionStorage.setItem('so_motion', 'lite') } catch { /* */ } }
  }
  requestAnimationFrame(tick)
}

/** Leaving for another page of the same workspace: hero text and blocks accelerate away; the hero box stays. */
export function pageOut(page: HTMLElement | null | undefined): Promise<void> {
  const root = page?.firstElementChild as HTMLElement | null
  if (!root || reduced()) return Promise.resolve()
  const hero = heroOf(root)
  handoff = hero ? { heroH: hero.offsetHeight } : null
  const vis = blocksOf(root, hero).filter((el) => el.getBoundingClientRect().top < innerHeight)
  const parts = hero ? partsOf(hero) : []
  return depart([...parts, ...vis]).then(() => undefined)
}

function enter(page: HTMLElement): () => void {
  ScrollTrigger.getAll().forEach((t) => t.kill())
  const root = (page.firstElementChild as HTMLElement | null) || page
  // a lazily loaded page shows a placeholder first: keep the hand-off for the real page (the one with a hero)
  const hero0 = heroOf(root)
  const from = hero0 ? handoff : null
  if (hero0) handoff = null
  const ctx = gsap.context(() => {
    const hero = hero0
    const blocks = blocksOf(root, hero)
    const tl = gsap.timeline({ defaults: { ease: EASE } })
    if (hero) {
      const parts = partsOf(hero)
      if (from) {
        // same workspace: the hero stays and morphs to its new height; only its content changes
        const h = hero.offsetHeight
        if (!from.fromCard && Math.abs(h - from.heroH) > 1) tl.fromTo(hero, { height: from.heroH, overflow: 'hidden' }, { height: h, duration: 0.3, ease: 'power2.inOut', clearProps: 'height,overflow' }, 0)
        parts.forEach((el, i) => arrive(el, (from.fromCard ? 0.22 : 0.04) + i * each(parts.length, 0.04, 0.16), 6, 6, 360))
        countUp(hero, from.fromCard ? 0.24 : 0.04)
      } else {
        arrive(hero, 0, 12, 12, 440)
        parts.forEach((el, i) => arrive(el, 0.14 + i * each(parts.length, 0.04, 0.16), 6, 0, 360))
        countUp(hero, 0.12)
      }
    }
    // blocks already on screen materialize straight away; the rest wait until they scroll into view
    const base0 = hero ? (from?.fromCard ? 0.2 : 0.08) : 0
    const onScreen = blocks.filter((el) => el.getBoundingClientRect().top < innerHeight * 0.96)
    onScreen.forEach((el, i) => { const d = base0 + i * each(onScreen.length, 0.05, 0.25); arrive(el, d); countUp(el, d + 0.1) })
    const later = blocks.filter((el) => !onScreen.includes(el))
    if (later.length) {
      gsap.set(later, { opacity: 0, y: from ? 12 : 16 })
      ScrollTrigger.batch(later, {
        start: 'top 96%', once: true,
        onEnter: (b) => {
          const base = hero ? (from?.fromCard ? 0.2 : 0.08) : 0
          ;(b as HTMLElement[]).forEach((el, i) => { const d = base + i * each(b.length, 0.05, 0.25); arrive(el, d); countUp(el, d + 0.1) })
        },
      })
      requestAnimationFrame(() => ScrollTrigger.refresh())
    }
  }, root)
  // blocks that mount after the first paint (results arriving, panels opening) fade up softly in place
  const seen = new WeakSet<Element>(Array.from(root.children))
  const mo = new MutationObserver((muts) => {
    const fresh: HTMLElement[] = []
    for (const m of muts) m.addedNodes.forEach((n) => { if (n instanceof HTMLElement && n.parentElement === root && !seen.has(n)) { seen.add(n); fresh.push(n) } })
    fresh.forEach((el, i) => arrive(el, i * each(fresh.length, 0.04, 0.16), 6, 6, 340))
  })
  mo.observe(root, { childList: true })
  const nums = watchNumbers(root)
  return () => { mo.disconnect(); nums(); ctx.revert(); ScrollTrigger.getAll().forEach((t) => t.kill()) }
}


// ---------------------------------------------------------------- numbers that run up as they appear
// Any prominent number (stat tiles, hero figures, summary counts: 15 px and up) counts from 0 to its value over 1.1 s
// (power3.out) when its block appears; when a value changes later (a refresh), it rolls from the old to the new number.
// The tween writes into the existing text node, and stops the moment React writes a different value, so the page's own
// updates always win. Elements that animate themselves (CountUp components: data-self-count) are left alone.
const NUM = /^(\s*[$€£]?\s*)(-?\d{1,3}(?:,\d{3})+|-?\d+)(\.\d+)?(\s*(?:%|ms|s|k|K|M|B|x|×)?\s*)$/
const counted = new WeakMap<Text, { tween?: gsap.core.Tween; last: string }>()
function parseNum(t: string) {
  const m = NUM.exec(t); if (!m) return null
  const int = m[2], dec = m[3] || '', value = Number((int + dec).replace(/,/g, ''))
  if (!Number.isFinite(value) || Math.abs(value) < 2) return null                       // 0 and 1 have nothing to count
  return { pre: m[1], post: m[4], value, decimals: dec ? dec.length - 1 : 0, commas: int.includes(',') || Math.abs(value) >= 10000 }
}
const fmtNum = (v: number, p: NonNullable<ReturnType<typeof parseNum>>) =>
  p.pre + (p.commas ? v.toLocaleString('en-US', { minimumFractionDigits: p.decimals, maximumFractionDigits: p.decimals }) : v.toFixed(p.decimals)) + p.post
function runNumber(node: Text, fromValue: number, delay = 0) {
  const final = node.nodeValue || '', p = parseNum(final); if (!p) return
  const st = counted.get(node) || { last: final }; st.tween?.kill()
  const o = { v: fromValue }
  const write = (txt: string) => { node.nodeValue = txt; st.last = txt }
  write(fmtNum(fromValue, p))
  st.tween = gsap.to(o, { v: p.value, duration: fromValue === 0 ? 0.7 : 0.4, delay, ease: 'power3.out',
    onUpdate: () => { if (node.nodeValue !== st.last) { st.tween?.kill(); return }   // React changed it: let React win
      write(fmtNum(p.decimals ? o.v : Math.round(o.v), p)) },
    onComplete: () => { if (node.nodeValue === st.last) write(final) } })
  counted.set(node, st)
}
function numbersIn(el: Element): Text[] {
  const out: Text[] = []
  const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT)
  for (let n = walker.nextNode() as Text | null; n; n = walker.nextNode() as Text | null) {
    const host = n.parentElement
    if (!host || host.closest('[data-self-count], svg, script, style, textarea, input, code, pre, .recharts-wrapper, [contenteditable]')) continue
    if (!parseNum(n.nodeValue || '') || counted.has(n)) continue
    if (parseFloat(getComputedStyle(host).fontSize) < 15) continue
    out.push(n)
  }
  return out.slice(0, 40)
}
export function countUp(el: Element, delay = 0) { if (!reduced()) numbersIn(el).forEach((n, i) => runNumber(n, 0, delay + Math.min(i * 0.04, 0.3))) }
/** Watch a page for numbers that arrive later (data loading) or change (refresh), and run them. */
export function watchNumbers(root: Element): () => void {
  if (reduced()) return () => undefined
  const mo = new MutationObserver((muts) => {
    for (const m of muts) {
      if (m.type === 'characterData' && m.target instanceof Text) {
        const st = counted.get(m.target); const now = m.target.nodeValue || ''
        if (st && now !== st.last) { const old = parseNum(m.oldValue || st.last), nw = parseNum(now); if (old && nw && old.value !== nw.value) runNumber(m.target, old.value) ; else st.last = now }
      } else m.addedNodes.forEach((n) => { if (n instanceof Element && (n as HTMLElement).offsetParent !== null) countUp(n) ; else if (n instanceof Text && n.parentElement) countUp(n.parentElement) })
    }
  })
  mo.observe(root, { subtree: true, childList: true, characterData: true, characterDataOldValue: true })
  return () => mo.disconnect()
}

/** Show everything at once (print, full-page screenshots). */
export function revealAll() {
  ScrollTrigger.getAll().forEach((t) => t.kill())
  gsap.set(document.querySelectorAll('.ar-page *'), { clearProps: 'opacity,transform' })
}
if (typeof window !== 'undefined') {
  (window as unknown as { __soRevealAll: () => void }).__soRevealAll = revealAll
  window.addEventListener('beforeprint', revealAll)
}

/** Resolves when the hand-over cover from the sign-in page starts to lift (or at once when there is none), so the next
 *  page can begin its entrance exactly as it becomes visible. */
export function whenRevealed(): Promise<void> {
  const cover = typeof document === 'undefined' ? null : document.querySelector<HTMLElement>('.si-sweep')
  if (!cover || cover.dataset.revealed) return Promise.resolve()          // no cover, or it is already lifting
  return new Promise((done) => {
    const t = window.setTimeout(done, 2500)
    window.addEventListener('so-reveal', () => { clearTimeout(t); done() }, { once: true })
  })
}

// ---------------------------------------------------------------- shared element: card <-> workspace hero
// A colour "cover" is laid exactly over the element you clicked, the next screen mounts beneath it, and the cover's
// clip morphs to where the matching element sits on the new screen (a card becomes the hero, the hero becomes its
// card). Then the cover dissolves into the real element. Only clip-path and opacity animate.
const IO = 'cubic-bezier(.65, 0, .35, 1)', OUT = 'cubic-bezier(.22, 1, .36, 1)'
const inset = (r: DOMRect, rad: number) => `inset(${r.top}px ${innerWidth - r.right}px ${innerHeight - r.bottom}px ${r.left}px round ${rad}px)`

/** Measure an element ahead of time (hovering or focusing the card), so opening it does not wait for a layout in the click. */
const warmRect = new WeakMap<Element, { r: DOMRect; radius: number; at: number; epoch: number; w: number; h: number; y: number }>()
let warmEpoch = 0
/** The cards moved (the carousel turned): measurements taken before are stale. */
export function invalidateCoverWarm() { warmEpoch++ }
export function warmCover(el: Element) { warmRect.set(el, { r: el.getBoundingClientRect(), radius: parseFloat(getComputedStyle(el).borderTopLeftRadius) || 22, at: performance.now(), epoch: warmEpoch, w: innerWidth, h: innerHeight, y: scrollY }) }
export function coverFrom(el: Element, background: string): { cover: HTMLDivElement; radius: number } {
  const warm = warmRect.get(el), fresh = !!warm && performance.now() - warm.at < 8000 && warm.epoch === warmEpoch && warm.w === innerWidth && warm.h === innerHeight && warm.y === scrollY
  const r = fresh ? warm!.r : el.getBoundingClientRect(), radius = fresh ? warm!.radius : parseFloat(getComputedStyle(el).borderTopLeftRadius) || 22
  transitionBusy(2500)
  const cover = document.createElement('div')
  cover.className = 'so-cover'
  cover.dataset.at = String(Date.now())                                     // so a cover that was left behind can be told from one that is opening right now
  cover.style.cssText = `position:fixed;inset:0;z-index:60;pointer-events:none;background:${background};clip-path:${inset(r, radius)};will-change:clip-path,opacity`
  document.body.appendChild(cover)
  return { cover, radius }
}

/** Wait (up to ~0.9 s) for the destination element to exist and have a size, then morph the cover onto it and dissolve. */
export function morphCoverTo(cover: HTMLDivElement, find: () => Element | null, fromRadius: number, done?: () => void) {
  window.setTimeout(() => cover.remove(), 6000)                           // never leave a cover behind, whatever happens on a slow machine
  const end = () => { const f = cover.animate([{ opacity: 1 }, { opacity: 0 }], { duration: reduced() ? 1 : 180, easing: OUT, fill: 'forwards' }); f.onfinish = () => { cover.remove(); done?.() } }
  const t0 = performance.now()
  const tick = () => {
    const el = find()
    const r = el ? el.getBoundingClientRect() : null
    if (!el || !r || r.height < 8) { if (performance.now() - t0 < 900) { if (!el) { window.setTimeout(() => requestAnimationFrame(tick), 40); return } requestAnimationFrame(tick); return } end(); return }
    const rad = parseFloat(getComputedStyle(el).borderTopLeftRadius) || 22
    const from = getComputedStyle(cover).clipPath
    const m = cover.animate([{ clipPath: from }, { clipPath: inset(r, rad) }], { duration: reduced() ? 1 : 340, easing: IO, fill: 'forwards' })
    m.onfinish = end
    void fromRadius
  }
  requestAnimationFrame(tick)
}
export const HERO_SEL = '.ar-stage [data-testid="page-header"], .ar-stage section[data-testid="cc-summary"]'

if (typeof window !== 'undefined') detectMotionBudget()
