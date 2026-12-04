// Interface sounds for the sign-in, card and area pages, synthesised with Web Audio (no audio files).
// On by default with a remembered toggle (localStorage "so_sfx"). Browsers allow audio only after the first
// click or key press, so nothing plays until then.
const KEY = 'so_sfx'
let ctx: AudioContext | null = null
let master: GainNode | null = null
let lastHover = 0

export const sfxEnabled = () => { try { return localStorage.getItem(KEY) !== 'off' } catch { return true } }
const activated = () => { const ua = (navigator as Navigator & { userActivation?: { hasBeenActive: boolean } }).userActivation; return ua ? ua.hasBeenActive : true }

function ensure(): AudioContext | null {
  if (!sfxEnabled()) return null
  if (!ctx && !activated()) return null
  if (!ctx) {
    const AC = window.AudioContext || (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext
    if (!AC) return null
    try { ctx = new AC({ latencyHint: 'interactive' }); master = ctx.createGain(); master.gain.value = 0.9; master.connect(ctx.destination) } catch { return null }
  }
  if (ctx.state === 'suspended') ctx.resume().catch(() => undefined)
  return ctx.state === 'running' ? ctx : null
}
if (typeof window !== 'undefined') {
  const unlock = () => { ensure(); removeEventListener('pointerdown', unlock); removeEventListener('keydown', unlock) }
  addEventListener('pointerdown', unlock); addEventListener('keydown', unlock)
}

function noise(c: AudioContext, dur: number) { const b = c.createBuffer(1, Math.ceil(c.sampleRate * dur), c.sampleRate), d = b.getChannelData(0); for (let i = 0; i < d.length; i++) d[i] = Math.random() * 2 - 1; return b }
function tone(freq: number, dur: number, o: { type?: OscillatorType; gain?: number; to?: number; delay?: number } = {}) {
  const c = ensure(); if (!c || !master) return
  const t = c.currentTime + (o.delay || 0), osc = c.createOscillator(), g = c.createGain()
  osc.type = o.type || 'sine'; osc.frequency.setValueAtTime(freq, t); if (o.to) osc.frequency.exponentialRampToValueAtTime(o.to, t + dur)
  g.gain.setValueAtTime(0, t); g.gain.linearRampToValueAtTime(o.gain ?? 0.1, t + 0.005); g.gain.exponentialRampToValueAtTime(0.0001, t + dur)
  osc.connect(g).connect(master); osc.start(t); osc.stop(t + dur + 0.02)
}
function whoosh(dur: number, o: { from?: number; to?: number; gain?: number; q?: number; delay?: number } = {}) {
  const c = ensure(); if (!c || !master) return
  const t = c.currentTime + (o.delay || 0), s = c.createBufferSource(), f = c.createBiquadFilter(), g = c.createGain()
  s.buffer = noise(c, dur + 0.05); f.type = 'bandpass'; f.Q.value = o.q ?? 1.2
  f.frequency.setValueAtTime(o.from ?? 600, t); f.frequency.exponentialRampToValueAtTime(o.to ?? 3200, t + dur)
  g.gain.setValueAtTime(0, t); g.gain.linearRampToValueAtTime(o.gain ?? 0.15, t + dur * 0.35); g.gain.exponentialRampToValueAtTime(0.0001, t + dur)
  s.connect(f).connect(g).connect(master); s.start(t); s.stop(t + dur + 0.05)
}

export const sfx = {
  hover() { const n = performance.now(); if (n - lastHover < 60) return; lastHover = n; tone(2200, 0.045, { gain: 0.025 }) },
  click() { tone(880, 0.07, { gain: 0.07, to: 520, type: 'triangle' }) },
  flip() { whoosh(0.32, { from: 500, to: 2600, gain: 0.13 }); tone(1400, 0.05, { gain: 0.035, delay: 0.26, type: 'triangle' }) },
  flipBack() { whoosh(0.26, { from: 2200, to: 600, gain: 0.07 }) },
  deal(i = 0) { whoosh(0.18, { from: 900, to: 2400, gain: 0.07 }); tone(700 + i * 90, 0.06, { gain: 0.03, delay: 0.14, type: 'triangle' }) },
  open() { whoosh(0.55, { from: 300, to: 3600, gain: 0.16, q: 0.8 }); tone(520, 0.4, { gain: 0.05, to: 1040, delay: 0.1 }) },
  back() { whoosh(0.4, { from: 2600, to: 400, gain: 0.12, q: 0.8 }) },
  section() { tone(660, 0.08, { gain: 0.05, type: 'triangle' }); tone(990, 0.1, { gain: 0.04, delay: 0.06, type: 'triangle' }) },
  success() { [523, 659, 784, 1047].forEach((f, i) => tone(f, 0.35, { gain: 0.07, delay: i * 0.08 })) },
  error() { tone(220, 0.18, { gain: 0.08, type: 'square', to: 180 }); tone(196, 0.22, { gain: 0.07, type: 'square', delay: 0.14, to: 150 }) },
  type() { tone(1800 + Math.random() * 400, 0.025, { gain: 0.015, type: 'square' }) },
}

export function setSfx(on: boolean) {
  try { localStorage.setItem(KEY, on ? 'on' : 'off') } catch { /* private mode */ }
  if (on) { ensure(); sfx.click() } else if (ctx) ctx.suspend().catch(() => undefined)
  window.dispatchEvent(new CustomEvent('so-sfx', { detail: on }))
}

// ONE place decides when interface sounds play, so a control never makes two sounds and sound lands with the visual:
//  * press tick on pointerdown, the moment the control visibly presses (keyboard: on activation)
//  * hover tick when a mouse enters a control (touch has no hover), at most one per 60 ms
//  * controls with their own signature sound (tabs, open, back, card flip) carry data-sfx-off and play it from the
//    handler that starts their animation, so the sound starts with the motion
const INTERACTIVE = 'button, a[href], [role="button"], [role="tab"], [role="radio"], [role="menuitem"], [role="option"], [role="switch"], summary, [data-sfx-click]'
const quiet = (el: Element) => !!el.closest('[data-sfx-off], [data-sfx-silent]') || (el as HTMLButtonElement).disabled || el.getAttribute('aria-disabled') === 'true'
let installed = false
export function installSfx() {
  if (installed || typeof window === 'undefined') return
  installed = true
  document.addEventListener('pointerdown', (e) => {
    if (e.button !== 0) return
    const el = (e.target as Element)?.closest?.(INTERACTIVE)
    if (el && !quiet(el)) sfx.click()
  }, { capture: true, passive: true })
  document.addEventListener('click', (e) => {
    if (e.detail !== 0) return                     // pointer clicks already sounded on press; this is the keyboard
    const el = (e.target as Element)?.closest?.(INTERACTIVE)
    if (el && !quiet(el)) sfx.click()
  }, { capture: true, passive: true })
  document.addEventListener('pointerover', (e) => {
    if (e.pointerType !== 'mouse') return
    const el = (e.target as Element)?.closest?.(INTERACTIVE)
    if (el && !el.contains(e.relatedTarget as Node) && !quiet(el)) sfx.hover()
  }, { passive: true })
}

/** kept for callers: sounds are wired globally by installSfx(); this only makes sure it is installed */
export function wireSfx(_root?: HTMLElement | Document, _sel?: string) { installSfx(); return () => undefined }
