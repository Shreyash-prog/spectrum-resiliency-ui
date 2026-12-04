// @ts-nocheck -- imperative canvas/DOM scene ported from the sign-in design prototype
// The sign-in scene: a dotted planet with communication arcs (canvas), a glowing spark that follows the
// focused field, a guide that watches and reacts, and the glass panel's states. Authentication itself is
// delegated to `opts.login` (the app's real /auth/login); nothing here decides access.
import { AVATARS, avatarSVG, startBlinking, makeGaze } from './avatars'
import { sfx, wireSfx } from './sfx'
import { motionOff } from '@/lib/motionPref'
import { transitionBusy } from './motion'

type Opts = {
  login: (email: string, password: string) => Promise<{ mustChange: boolean; migrate?: unknown }>
  onSuccess: () => void
  onMustChange: () => void
  onMigrate: (m: unknown) => void
}

export function mountSignIn(root: HTMLElement, opts: Opts) {
  const $ = (s) => root.querySelector(s)
  const reduce = motionOff()
  const DPR = Math.max(1, Math.min(1.5, devicePixelRatio || 1))   // 1-1.5x: sharp enough for a dotted planet, cheap to fill; never below 1 when the page is zoomed out
  const cleanups: (() => void)[] = []
  const on = (t, ev, fn, o?) => { t.addEventListener(ev, fn, o); cleanups.push(() => t.removeEventListener(ev, fn, o)) }
  const timers = new Set<number>()
  const later = (fn, ms) => { const id = window.setTimeout(() => { timers.delete(id); fn() }, ms); timers.add(id); return id }
  let alive = true

  /* ---------- glass pane bullets ---------- */
  const BULLETS = ['Every data product tracked against its window', 'Late, missing or short loads flagged early', 'Root cause with evidence: lineage, volumes, rejects',
    'Jira and the warehouse, analysed read-only', 'File exports checked: parts, done file, row counts', 'Ask in plain English; every answer cites its query']
  const tick = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9.5" opacity=".35"/><path d="M7.5 12.5l3 3 6-6.5"/></svg>'
  $('#si-bullets').innerHTML = BULLETS.map((b, i) => `<li style="animation-delay:${0.25 + i * 0.12}s">${tick}<span>${b}</span></li>`).join('')

  /* ---------- guides ---------- */
  let current = 0
  try { const k = localStorage.getItem('so_guide'); const i = AVATARS.findIndex((a) => a.id === k); if (i >= 0) current = i } catch { /* private mode */ }
  const avatarBox = $('#si-avatar'), pick = $('#si-pick'), pickCur = $('#si-pickCur'), pickGrid = $('#si-pickGrid')
  const chev = '<svg class="chev" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M6 15l6-6 6 6"/></svg>'
  // The twenty guide thumbnails are about 4,000 SVG nodes: they are built the first time the picker opens, not with the page. That keeps the sign-in page light
  // (every style and layout pass, and the hand-over to the cards page, touches fewer elements).
  let gridBuilt = false
  const buildGrid = () => { if (gridBuilt) return; gridBuilt = true; pickGrid.innerHTML = AVATARS.map((a, i) => `<button type="button" data-i="${i}" aria-pressed="${i === current}" aria-label="${a.name}, ${a.role}" title="${a.name} · ${a.role}"><span class="f">${avatarSVG(a, a.id + '-t', { thumb: true })}</span>${a.name}</button>`).join('') }
  const paintCur = () => { const a = AVATARS[current]; pickCur.innerHTML = `<span class="f">${avatarSVG(a, a.id + '-c', { thumb: true })}</span><span>${a.name}<small>${a.role}</small></span>${chev}` }
  function setGuide(i, animate) {
    current = i; try { localStorage.setItem('so_guide', AVATARS[i].id) } catch { /* private mode */ }
    pickGrid.querySelectorAll('button').forEach((b) => b.setAttribute('aria-pressed', String(+b.dataset.i === i))); paintCur()
    const put = () => { avatarBox.innerHTML = avatarSVG(AVATARS[i]); requestAnimationFrame(() => avatarBox.classList.remove('swap')) }
    if (animate && !reduce) { avatarBox.classList.add('swap'); later(put, 260) } else put()
  }
  setGuide(current, false)
  const openPick = (o) => { if (o) buildGrid(); pick.classList.toggle('open', o); pickCur.setAttribute('aria-expanded', String(o)); if (o) pickGrid.querySelector('[aria-pressed="true"]')?.focus() }
  on(pickCur, 'click', () => openPick(!pick.classList.contains('open')))
  on(pickGrid, 'click', (e) => { const b = e.target.closest('button'); if (b) { setGuide(+b.dataset.i, true); openPick(false); pickCur.focus() } })
  on(pickGrid, 'keydown', (e) => { const bs = [...pickGrid.querySelectorAll('button')], i = bs.indexOf(document.activeElement); if (i < 0) return
    const step = { ArrowRight: 1, ArrowLeft: -1, ArrowDown: 5, ArrowUp: -5 }[e.key]; if (step) { e.preventDefault(); bs[(i + step + bs.length) % bs.length].focus() } })
  on(window, 'keydown', (e) => { if (e.key === 'Escape' && pick.classList.contains('open')) { openPick(false); pickCur.focus() } })
  on(window, 'pointerdown', (e) => { if (pick.classList.contains('open') && !pick.contains(e.target)) openPick(false) })
  cleanups.push(wireSfx(root, 'button.go, .eye-btn, .pick button, label a, .persona'))
  cleanups.push(startBlinking(root))
  const setState = (s) => { root.classList.remove('st-idle', 'st-pass', 'st-ok', 'st-err'); root.classList.add('st-' + s) }

  /* ---------- background: a dotted planet seen from orbit, with communication arcs ---------- */
  const bg = $('#si-bg'), bx = bg.getContext('2d')
  let off, P = [], ARCS = [], GL = {}
  const rnd = (a, b) => a + Math.random() * (b - a)
  const hash = (x, y, z) => { const h = Math.sin(x * 127.1 + y * 311.7 + z * 74.7) * 43758.5453; return h - Math.floor(h) }
  function vnoise(x, y, z) {
    const xi = Math.floor(x), yi = Math.floor(y), zi = Math.floor(z), xf = x - xi, yf = y - yi, zf = z - zi
    const u = xf * xf * (3 - 2 * xf), v = yf * yf * (3 - 2 * yf), w = zf * zf * (3 - 2 * zf), L = (a, b, t) => a + (b - a) * t
    const c = (dx, dy, dz) => hash(xi + dx, yi + dy, zi + dz)
    return L(L(L(c(0, 0, 0), c(1, 0, 0), u), L(c(0, 1, 0), c(1, 1, 0), u), v), L(L(c(0, 0, 1), c(1, 0, 1), u), L(c(0, 1, 1), c(1, 1, 1), u), v), w)
  }
  const fbm3 = (x, y, z) => vnoise(x, y, z) * 0.55 + vnoise(x * 2.1, y * 2.1, z * 2.1) * 0.3 + vnoise(x * 4.3, y * 4.3, z * 4.3) * 0.15
  function buildScene() {
    const W = innerWidth, H = innerHeight
    bg.width = W * DPR; bg.height = H * DPR
    off = document.createElement('canvas'); off.width = W * DPR; off.height = H * DPR
    const o = off.getContext('2d'); o.setTransform(DPR, 0, 0, DPR, 0, 0)
    const sky = o.createLinearGradient(0, 0, 0, H); sky.addColorStop(0, '#01040b'); sky.addColorStop(0.6, '#030a1c'); sky.addColorStop(1, '#041030'); o.fillStyle = sky; o.fillRect(0, 0, W, H)
    for (const [x, y, r, c] of [[W * 0.12, H * 0.18, W * 0.35, '101,88,245'], [W * 0.88, H * 0.12, W * 0.3, '0,123,255']]) { const g = o.createRadialGradient(x, y, 0, x, y, r); g.addColorStop(0, `rgba(${c},.10)`); g.addColorStop(1, `rgba(${c},0)`); o.fillStyle = g; o.fillRect(0, 0, W, H) }
    for (let i = 0; i < 650; i++) { const a = Math.random(); o.fillStyle = `rgba(${a > .9 ? '255,236,210' : '201,233,255'},${rnd(0.1, 0.75) * (a > .97 ? 1 : .6)})`; const z = rnd(0.5, a > .97 ? 2 : 1.3); o.fillRect(rnd(0, W), rnd(0, H * 0.75), z, z) }
    const R = Math.max(W * 0.7, H * 1.1), cx = W * 0.5, cy = H * 0.235 + R
    GL = { R, cx, cy }; P = []
    const N = 42000, ga = Math.PI * (3 - Math.sqrt(5))
    for (let i = 0; i < N; i++) {
      const y = 1 - (i / (N - 1)) * 2, r = Math.sqrt(1 - y * y), th = ga * i, x = Math.cos(th) * r, z = Math.sin(th) * r
      const land = fbm3(x * 2.2 + 5, y * 2.2 + 1, z * 2.2 + 3)
      if (land > 0.53) P.push([x, y, z, 1]); else if (i % 4 === 0) P.push([x, y, z, 0])
    }
    const landPts = P.filter((p) => p[3]); ARCS = []
    while (ARCS.length < 34 && landPts.length > 2) {
      const A = landPts[Math.floor(Math.random() * landPts.length)], B = landPts[Math.floor(Math.random() * landPts.length)]
      const ang = Math.acos(Math.max(-1, Math.min(1, A[0] * B[0] + A[1] * B[1] + A[2] * B[2])))
      if (ang > 0.15 && ang < 0.7) ARCS.push({ A, B, ang, ph: Math.random(), sp: rnd(0.12, 0.3), col: Math.random() < 0.18 ? '101,88,245' : Math.random() < 0.5 ? '0,217,255' : '127,200,255' })
    }
  }
  function proj(x, y, z, rot, tilt) {
    const cr = Math.cos(rot), sr = Math.sin(rot), ct = Math.cos(tilt), st = Math.sin(tilt)
    const x1 = x * cr + z * sr, z1 = -x * sr + z * cr
    return [GL.cx + GL.R * x1, GL.cy - GL.R * (y * ct - z1 * st), y * st + z1 * ct]
  }
  const slerp = (A, B, ang, t) => { const s = Math.sin(ang), a = Math.sin((1 - t) * ang) / s, b = Math.sin(t * ang) / s; return [A[0] * a + B[0] * b, A[1] * a + B[1] * b, A[2] * a + B[2] * b] }
  // The planet turns too slowly to see (0.02 rad/s), so dots, arc paths, end glows, atmosphere and rim are drawn ONCE into
  // a cached layer (rebuilt on resize). Each frame only blits it and draws the travelling arc pulses and the flare:
  // a few hundred cheap ops instead of ~15,000 dots, 34 slerped arcs and an 18px shadow blur every frame.
  let planet = null, ARCP = [], rects = null, rectsAt = 0, col = '', colAt = -1e9
  function bakePlanet() {
    const W = innerWidth, H = innerHeight, { R, cx, cy } = GL
    planet = document.createElement('canvas'); planet.width = W * DPR; planet.height = H * DPR
    const o = planet.getContext('2d'); o.setTransform(DPR, 0, 0, DPR, 0, 0); o.drawImage(off, 0, 0, W, H)
    const rot = 1.1, tilt = 0.75
    const body = o.createRadialGradient(cx, cy - R * 0.9, R * 0.05, cx, cy, R)
    body.addColorStop(0, '#0e2d62'); body.addColorStop(0.3, '#08193d'); body.addColorStop(1, '#020914')
    o.fillStyle = body; o.beginPath(); o.arc(cx, cy, R, 0, Math.PI * 2); o.fill()
    for (const [x, y, z, land] of P) {
      const [sx, sy, d] = proj(x, y, z, rot, tilt)
      if (d <= 0.02 || sy > H + 4 || sx < -4 || sx > W + 4) continue
      const a = (land ? 0.9 : 0.24) * (0.4 + 0.6 * Math.min(1, d * 3))
      o.fillStyle = land ? `rgba(120,205,255,${a})` : `rgba(80,140,220,${a})`
      const sz = land ? 1.9 : 1.2; o.fillRect(sx - sz / 2, sy - sz / 2, sz, sz)
    }
    o.globalCompositeOperation = 'lighter'; o.lineCap = 'round'; ARCP = []
    for (const A of ARCS) {
      const mid = slerp(A.A, A.B, A.ang, 0.5); if (proj(mid[0], mid[1], mid[2], rot, tilt)[2] < 0.05) continue
      const pts = []
      for (let k = 0; k <= 36; k++) { const u = k / 36, p = slerp(A.A, A.B, A.ang, u), h = 1 + Math.sin(Math.PI * u) * A.ang * 0.22; pts.push(proj(p[0] * h, p[1] * h, p[2] * h, rot, tilt)) }
      o.strokeStyle = `rgba(${A.col},.35)`; o.lineWidth = 1.2; o.beginPath(); pts.forEach(([x, y], i) => i ? o.lineTo(x, y) : o.moveTo(x, y)); o.stroke()
      for (const e of [pts[0], pts[36]]) { const g = o.createRadialGradient(e[0], e[1], 0, e[0], e[1], 8); g.addColorStop(0, `rgba(${A.col},.8)`); g.addColorStop(1, `rgba(${A.col},0)`); o.fillStyle = g; o.fillRect(e[0] - 8, e[1] - 8, 16, 16) }
      ARCP.push({ A, pts, fills: Array.from({ length: 8 }, (_, k) => `rgba(${A.col},${((1 - k / 8) * 0.9).toFixed(2)})`) })
    }
    const atm = o.createRadialGradient(cx, cy, R * 0.985, cx, cy, R * 1.07)
    atm.addColorStop(0, 'rgba(0,160,255,0)'); atm.addColorStop(0.16, 'rgba(80,185,255,.6)'); atm.addColorStop(0.45, 'rgba(0,123,255,.2)'); atm.addColorStop(1, 'rgba(0,80,200,0)')
    o.fillStyle = atm; o.beginPath(); o.arc(cx, cy, R * 1.07, 0, Math.PI * 2); o.fill()
    o.strokeStyle = 'rgba(170,225,255,.75)'; o.lineWidth = 1.4; o.shadowColor = 'rgba(0,200,255,.9)'; o.shadowBlur = 18; o.beginPath(); o.arc(cx, cy, R, Math.PI * 1.05, Math.PI * 1.95); o.stroke(); o.shadowBlur = 0
  }
  function drawBg(t) {
    const W = innerWidth, { R, cx, cy } = GL
    if (!planet) bakePlanet()
    bx.setTransform(DPR, 0, 0, DPR, 0, 0); bx.globalCompositeOperation = 'source-over'; bx.drawImage(planet, 0, 0, W, innerHeight)
    bx.globalCompositeOperation = 'lighter'
    for (const { A, pts, fills } of ARCP) {
      const head = reduce ? 0.5 : (A.ph + t * A.sp) % 1
      for (let k = 0; k < 8; k++) { const u = head - k * 0.025; if (u < 0) break; const i = Math.min(35, Math.floor(u * 36)), f = u * 36 - i, p0 = pts[i], p1 = pts[i + 1]
        bx.fillStyle = fills[k]; bx.beginPath(); bx.arc(p0[0] + (p1[0] - p0[0]) * f, p0[1] + (p1[1] - p0[1]) * f, k ? 1.4 : 2.4, 0, 7); bx.fill() }
    }
    const fx = cx - W * 0.2 + Math.sin(reduce ? 0 : t * 0.05) * W * 0.06, fy = cy - Math.sqrt(Math.max(0, R * R - (fx - cx) ** 2)), pul = 0.85 + 0.15 * Math.sin(t * 0.6)
    bx.save(); bx.translate(fx, fy); bx.scale(1, 0.18)
    const fl = bx.createRadialGradient(0, 0, 0, 0, 0, W * 0.3); fl.addColorStop(0, `rgba(235,248,255,${0.55 * pul})`); fl.addColorStop(0.12, `rgba(120,210,255,${0.32 * pul})`); fl.addColorStop(1, 'rgba(0,123,255,0)')
    bx.fillStyle = fl; bx.fillRect(-W * 0.32, -W * 1.8, W * 0.64, W * 3.6); bx.restore()
    const core = bx.createRadialGradient(fx, fy, 0, fx, fy, 70); core.addColorStop(0, `rgba(255,255,255,${0.75 * pul})`); core.addColorStop(1, 'rgba(255,255,255,0)'); bx.fillStyle = core; bx.fillRect(fx - 70, fy - 70, 140, 140)
    bx.globalCompositeOperation = 'source-over'
  }

  /* ---------- spark (spring follower) + guide gaze ---------- */
  const spark = $('#si-spark'), email = $('#si-email'), pass = $('#si-pass'), eye = $('#si-eye'), go = $('#si-go'), kick = $('#si-kick'), gol = $('#si-gol')
  const wl = spark.querySelector('.wing.l'), wr = spark.querySelector('.wing.r')
  const lit = [...root.querySelectorAll('[data-light]')]
  const cv = $('#si-fx'), cx = cv.getContext('2d')
  function fit() { cv.width = innerWidth * DPR; cv.height = innerHeight * DPR; cx.setTransform(DPR, 0, 0, DPR, 0, 0); buildScene(); planet = null; rects = null }
  fit(); let rt; on(window, 'resize', () => { clearTimeout(rt); rt = later(fit, 150) })
  const STIFF = 0.045, DAMP = 0.8
  let x = innerWidth * 0.75, y = innerHeight * 0.4, sgx = innerWidth * 0.75, sgy = innerHeight * 0.4, vx = 0, vy = 0, hover = null, state = 'ready', px = innerWidth / 2, py = innerHeight / 2
  on(window, 'pointermove', (e) => { px = e.clientX; py = e.clientY })
  const meas = document.createElement('canvas').getContext('2d')
  // Layout reads are cached for 250 ms (the guide's targets do not move between frames): reading a rect right after the
  // previous frame wrote styles forces a layout every frame, which is what made the sign-in motion and the hand-over to the
  // cards page hitch on slower machines. The cache is dropped on resize and scroll.
  const rectCache = new Map()
  const rectOf = (el, now = performance.now()) => { const c = rectCache.get(el); if (c && now - c.at < 250) return c.r; const r = el.getBoundingClientRect(); rectCache.set(el, { r, at: now }); return r }
  on(window, 'resize', () => rectCache.clear()); on(window, 'scroll', () => rectCache.clear(), { passive: true })
  let fontKey = '', fontAt = 0
  function caretX(input) {
    const nowT = performance.now()
    if (nowT - fontAt > 400) { const cs = getComputedStyle(input); fontKey = `${cs.fontWeight} ${cs.fontSize} ${cs.fontFamily}`; fontAt = nowT }
    meas.font = fontKey
    const v = input.type === 'password' ? '•'.repeat(input.value.length) : input.value
    const r = rectOf(input), w = v ? meas.measureText(v).width + (input.type === 'password' ? v.length * 0.4 : 0) : 0
    return Math.min(r.left + 16 + w + (v ? 7 : -4), r.right - 58)
  }
  function goal(t) {
    const el = hover || (state === 'busy' || state === 'ok' ? go : null)
    if (el) { const r = rectOf(el); return el === go ? [r.left + r.width * (state === 'ok' ? 0.5 : 0.64), r.top - 4 + Math.sin(t * 2) * 3] : [r.left + r.width / 2, r.top + r.height / 2 - 14] }
    if (document.activeElement === email || document.activeElement === pass) { const i = document.activeElement, r = rectOf(i); return [caretX(i), r.top + r.height / 2] }
    // idle: a lazy wander around the guide - two frequencies so the path never repeats, a slow drifting offset, and
    // every few seconds a short dart to a nearby spot (fireflies hop), which the spring then settles out of
    const r = rectOf(haloRing)
    wander.t -= 1 / 60
    if (wander.t <= 0) { wander.dx = (Math.random() - 0.5) * r.width * 0.7; wander.dy = (Math.random() - 0.5) * r.height * 0.5; wander.t = 3 + Math.random() * 5; wander.dart = 1 }
    wander.dart *= 0.9
    return [r.left + r.width / 2 + Math.cos(t * 0.5) * r.width * 0.5 + Math.sin(t * 1.3) * r.width * 0.08 + wander.dx,
            r.top + r.height * 0.4 + Math.sin(t * 0.72) * r.height * 0.22 + Math.cos(t * 1.9) * r.height * 0.05 + wander.dy]
  }
  const wander = { dx: 0, dy: 0, t: 2, dart: 0 }
  const haloRing = $('.halo-ring')
  const halo = spark.querySelector('.halo'), core = spark.querySelector('.core')
  const trail = [], dust = []
  const litPrev = []
  on(window, 'scroll', () => { rects = null }, { passive: true })
  const gaze = makeGaze(() => avatarBox.querySelector('svg'))
  let last = performance.now(), raf = 0, frozen = false
  function frame(now) {
    if (!alive || frozen) return
    const t = now / 1000, dt = Math.min(6, (now - last) / 16.7); last = now   // up to 100 ms: slow frames keep real speed
    if (!root.querySelector('#si-video')) drawBg(t)   // the video replaces the drawn planet
    const [gx, gy] = goal(t)
    // the firefly glides on a critically damped spring (no overshoot) toward a softly smoothed goal, so moving into a
    // field or typing never makes it jump: slower when travelling, a little quicker while following the caret
    const sec = Math.min(0.1, dt / 60), typingNow = document.activeElement === email || document.activeElement === pass
    const lp = 1 - Math.exp(-sec / (typingNow ? 0.09 : 0.18)); sgx += (gx - sgx) * lp; sgy += (gy - sgy) * lp
    const om = typingNow ? 7.5 : 4.6
    if (reduce) { x = gx; y = gy } else {
      vx += (om * om * (sgx - x) - 2 * om * vx) * sec; vy += (om * om * (sgy - y) - 2 * om * vy) * sec
      x += vx * sec; y += vy * sec
    }
    const speed = Math.hypot(vx, vy) / 60, bob = reduce ? 0 : Math.sin(t * 7) * 1.4
    spark.style.transform = `translate(${x}px, ${y + bob}px)`
    if (!reduce && halo) { const glow = 0.86 + 0.14 * Math.sin(t * 2.6) + Math.min(0.5, speed * 0.12) + wander.dart * 0.35; halo.style.transform = `scale(${glow.toFixed(3)})`; halo.style.opacity = (0.75 + 0.25 * Math.sin(t * 2.6 + 1)).toFixed(3); if (core) core.style.transform = `scale(${(0.9 + 0.2 * Math.sin(t * 5.1)).toFixed(3)})` }
    const flap = reduce ? 0 : Math.sin(t * 46) * (18 + Math.min(30, speed * 6))
    wl.style.transform = `rotate(${-flap}deg)`; wr.style.transform = `rotate(${flap}deg)`
    // positions are read in one batch (cached for 300 ms) and styles written only when they change: no forced layouts
    if (!rects || now - rectsAt > 300) { rects = lit.map((el) => el.getBoundingClientRect()); rectsAt = now }
    lit.forEach((el, i) => {
      const r = rects[i], ddx = Math.max(r.left - x, 0, x - r.right), ddy = Math.max(r.top - y, 0, y - r.bottom)
      const g = Math.max(0, 1 - Math.hypot(ddx, ddy) / 130), prev = litPrev[i] || (litPrev[i] = { g: -1 })
      if (g === 0 && prev.g === 0) return
      el.style.setProperty('--g', g.toFixed(3)); el.style.setProperty('--lx', Math.round(x - r.left) + 'px'); el.style.setProperty('--ly', Math.round(y - r.top) + 'px'); prev.g = g
    })
    if (!reduce) { const typing = document.activeElement === email || document.activeElement === pass || state !== 'ready'; gaze(typing ? x : px, typing ? y : py, dt, state === 'ready') }
    cx.clearRect(0, 0, innerWidth, innerHeight)
    if (now - colAt > 400) { col = getComputedStyle(root).getPropertyValue('--spark').trim().split(' ').join(','); colAt = now }
    if (!reduce) {
      trail.push([x, y + bob]); if (trail.length > 26) trail.shift()
      trail.forEach(([qx, qy], i) => { const a = i / trail.length; cx.fillStyle = `rgba(${col},${(a * 0.1 * Math.min(1, 0.4 + speed / 3)).toFixed(3)})`; cx.beginPath(); cx.arc(qx, qy, 2 + a * 5, 0, 7); cx.fill(); cx.fillStyle = `rgba(255,255,255,${(a * 0.35 * Math.min(1, 0.3 + speed / 3)).toFixed(3)})`; cx.beginPath(); cx.arc(qx, qy, 0.6 + a * 1.6, 0, 7); cx.fill() })
      if (Math.random() < 0.14 + speed * 0.03) dust.push({ x: x + (Math.random() - .5) * 10, y: y + (Math.random() - .5) * 10, vx: (Math.random() - .5) * .5, vy: -0.15 - Math.random() * .4, life: 1, r: .6 + Math.random() * 1.4, tw: Math.random() * 6.3, c: Math.random() < 0.3 ? '255,224,160' : undefined })
    }
    for (let i = dust.length - 1; i >= 0; i--) { const d = dust[i]; d.x += d.vx * dt; d.y += d.vy * dt; d.vy += 0.03 * dt; d.vx *= 0.985; d.life -= 0.012 * dt
      if (d.life <= 0) { dust.splice(i, 1); continue }
      const tw = d.tw == null ? 1 : 0.55 + 0.45 * Math.sin(t * 7 + d.tw)      // each mote twinkles at its own phase
      cx.fillStyle = `rgba(${d.c || col},${(d.life * 0.22 * tw).toFixed(3)})`; cx.beginPath(); cx.arc(d.x, d.y, d.r * 3.2, 0, 7); cx.fill()
      cx.fillStyle = `rgba(${d.c || col},${(d.life * 0.9 * tw).toFixed(3)})`; cx.beginPath(); cx.arc(d.x, d.y, d.r, 0, 7); cx.fill() }
    cx.shadowBlur = 0
    raf = requestAnimationFrame(frame)
  }
  raf = requestAnimationFrame(frame)

  /* ---------- interactions ---------- */
  const syncPass = () => { if (state === 'ready') setState(document.activeElement === pass && pass.type === 'password' && pass.value ? 'pass' : 'idle') }
  on(pass, 'input', syncPass); on(pass, 'focus', syncPass); on(pass, 'blur', () => later(syncPass, 0)); on(email, 'focus', syncPass)
  for (const el of [eye, go]) { on(el, 'pointerenter', () => { hover = el }); on(el, 'pointerleave', () => { if (hover === el) hover = null }) }
  on(eye, 'click', () => { const show = pass.type === 'password'; pass.type = show ? 'text' : 'password'; eye.setAttribute('aria-pressed', String(show)); eye.setAttribute('aria-label', show ? 'Hide password' : 'Show password'); $('#si-slash').style.display = show ? 'none' : ''; pass.focus(); syncPass() })
  const toast = $('#si-toast')
  function showToast(ok, msg) {
    $('#si-tic').innerHTML = ok ? '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg>' : '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"><path d="M7 7l10 10M17 7L7 17"/></svg>'
    $('#si-tt').textContent = ok ? 'Access granted' : 'Access denied'
    $('#si-ts').textContent = msg
    toast.classList.add('on')
  }
  on($('#si-form'), 'submit', async (e) => {
    e.preventDefault(); if (state === 'busy' || state === 'ok') return
    root.classList.remove('err'); toast.classList.remove('on')
    if (!email.value.trim() || !pass.value) { (email.value.trim() ? pass : email).focus(); $('#si-status').textContent = 'Enter your email or Cox ID, and your password.'; return }
    state = 'busy'; hover = null; setState('idle'); gol.textContent = 'Signing in…'; kick.textContent = 'Verifying'; go.setAttribute('aria-busy', 'true')
    $('#si-status').textContent = 'Verifying your credentials'
    let res
    try { res = await opts.login(email.value.trim(), pass.value) } catch (err) {
      if (!alive) return
      sfx.error(); state = 'shown'; gol.textContent = 'Sign in'; kick.textContent = 'Access denied'; go.removeAttribute('aria-busy'); root.classList.add('err'); setState('err')
      const msg = (err && err.message) || 'Check your email and password and try again.'
      showToast(false, msg); $('#si-status').textContent = msg
      const pf = $('#si-pf'); pf.classList.remove('shake'); void pf.offsetWidth; pf.classList.add('shake')
      later(() => { toast.classList.remove('on'); root.classList.remove('err'); kick.textContent = 'Secure access'; state = 'ready'; setState('idle'); pass.select(); pass.focus() }, 2600)
      return
    }
    if (!alive) return
    if (res && res.migrate) {          // right password, account moving to its Spectrum email: the next step takes over
      sfx.success(); state = 'ready'; setState('idle'); gol.textContent = 'Sign in'; kick.textContent = 'One more step'; go.removeAttribute('aria-busy')
      $('#si-status').textContent = 'Your account is moving to your Spectrum email'; opts.onMigrate(res.migrate); return
    }
    if (res && res.mustChange) { opts.onMustChange(); return }
    transitionBusy(4500)
    sfx.success(); state = 'ok'; setState('ok'); kick.textContent = 'Access granted'; go.removeAttribute('aria-busy')
    showToast(true, `Welcome back. ${AVATARS[current].name} will see you in.`); $('#si-status').textContent = 'Signed in'
    gol.innerHTML = '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg>Opening your workspaces'
    if (!reduce) { const r = avatarBox.getBoundingClientRect(); for (let i = 0; i < 70; i++) { const a = Math.random() * Math.PI * 2, s = 1.5 + Math.random() * 5; dust.push({ x: r.left + r.width / 2, y: r.top + r.height * 0.55, vx: Math.cos(a) * s, vy: Math.sin(a) * s - 1.5, life: 1, r: 1 + Math.random() * 2.4, c: ['53,214,160', '0,217,255', '255,207,110'][i % 3] }) } }
    // hand over: a navy circle grows from the button (eased in and out, GPU clip), the cards page renders underneath
    // while it is covered, and only once that page has painted does the cover dissolve; the deal starts with the fade
    later(() => {
      const r = go.getBoundingClientRect(), w = document.createElement('div'), at = `${r.left + r.width / 2}px ${r.top + r.height / 2}px`
      w.className = 'si-sweep'
      w.style.cssText = 'position:fixed;inset:0;z-index:80;background:#030B1D;will-change:clip-path,opacity'
      document.body.appendChild(w)
      const grow = w.animate([{ clipPath: `circle(0px at ${at})` }, { clipPath: `circle(150% at ${at})` }], { duration: reduce ? 1 : 520, easing: 'cubic-bezier(.65,0,.35,1)', fill: 'forwards' })
      grow.onfinish = () => {
        // the cover now hides the whole scene: stop drawing it and stop the video, so the cards page has the thread to itself
        frozen = true; cancelAnimationFrame(raf)
        try { root.querySelector('#si-video')?.pause() } catch { /* */ }
        opts.onSuccess()
        // let the next page mount and paint (three frames), then lift the cover
        requestAnimationFrame(() => requestAnimationFrame(() => requestAnimationFrame(() => {
          w.dataset.revealed = '1'; window.dispatchEvent(new Event('so-reveal'))
          const fade = w.animate([{ opacity: 1 }, { opacity: 0 }], { duration: reduce ? 1 : 320, easing: 'cubic-bezier(.22,1,.36,1)', fill: 'forwards' })
          fade.onfinish = () => w.remove()
        })))
      }
    }, reduce ? 300 : 700)
  })

  return () => { alive = false; cancelAnimationFrame(raf); timers.forEach(clearTimeout); cleanups.forEach((f) => f()) }
}
