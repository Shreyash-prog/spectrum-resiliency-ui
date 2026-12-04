// The persistent Spectrum world: one WebGL scene for the whole app (login included), never recreated on
// navigation. A layered sculpture - far dust, a ring of real data products joined by fiber-optic lineage with
// moving data streams, orbiting glass analytical planes, an intelligence core, near particles - each layer with
// its own parallax depth. Section changes tween a single state object with GSAP (interruptible).
//
// Performance: adaptive quality (DPR, bloom, near particles) from measured frame time; rendering suspends when
// the tab is hidden; reduced motion renders still frames only on change; every GPU resource is disposed.
import * as THREE from 'three'
import gsap from 'gsap'
import { EffectComposer } from 'three/examples/jsm/postprocessing/EffectComposer.js'
import { RenderPass } from 'three/examples/jsm/postprocessing/RenderPass.js'
import { UnrealBloomPass } from 'three/examples/jsm/postprocessing/UnrealBloomPass.js'
import { OutputPass } from 'three/examples/jsm/postprocessing/OutputPass.js'
import { PRESETS, type Preset, type PresetName } from './presets'

export type WorldNode = { id: string; label: string; severity: 'critical' | 'warning' | 'healthy' | 'info' | null; kind?: string }
export type WorldEdge = { source: string; target: string }

const SEV = { critical: 0xff4d61, warning: 0xffb547, healthy: 0x35d6ff, info: 0x7aa9ff, none: 0x4d6a9c }
const BLUE = new THREE.Color(0x168bff)

function glowTex(): THREE.Texture {
  const c = document.createElement('canvas'); c.width = c.height = 128
  const g = c.getContext('2d')!
  const r = g.createRadialGradient(64, 64, 0, 64, 64, 64)
  r.addColorStop(0, 'rgba(255,255,255,1)'); r.addColorStop(0.2, 'rgba(255,255,255,.8)'); r.addColorStop(0.5, 'rgba(255,255,255,.15)'); r.addColorStop(1, 'rgba(255,255,255,0)')
  g.fillStyle = r; g.fillRect(0, 0, 128, 128)
  const t = new THREE.CanvasTexture(c); t.colorSpace = THREE.SRGBColorSpace
  return t
}

/** An "analytical surface": faint grid, a sparkline and bars, drawn once onto a canvas. */
function panelTex(seed: number): THREE.Texture {
  const c = document.createElement('canvas'); c.width = 512; c.height = 320
  const g = c.getContext('2d')!
  g.fillStyle = 'rgba(14,42,90,0.55)'; g.fillRect(0, 0, 512, 320)
  g.strokeStyle = 'rgba(120,190,255,0.16)'; g.lineWidth = 1
  for (let x = 0; x <= 512; x += 32) { g.beginPath(); g.moveTo(x, 0); g.lineTo(x, 320); g.stroke() }
  for (let y = 0; y <= 320; y += 32) { g.beginPath(); g.moveTo(0, y); g.lineTo(512, y); g.stroke() }
  let s = seed
  const rnd = () => ((s = (s * 9301 + 49297) % 233280) / 233280)
  g.strokeStyle = 'rgba(0,217,255,0.95)'; g.lineWidth = 3; g.beginPath()
  for (let i = 0; i <= 24; i++) { const x = 24 + i * 19.5, y = 150 - Math.sin(i / 3 + seed) * 40 - rnd() * 30; i ? g.lineTo(x, y) : g.moveTo(x, y) }
  g.stroke()
  for (let i = 0; i < 16; i++) { const h = 20 + rnd() * 80; g.fillStyle = i === 11 ? 'rgba(255,77,97,.85)' : 'rgba(22,139,255,.75)'; g.fillRect(28 + i * 29, 300 - h, 16, h) }
  g.fillStyle = 'rgba(201,233,255,.9)'; g.fillRect(24, 22, 120, 8); g.fillStyle = 'rgba(201,233,255,.4)'; g.fillRect(24, 38, 200, 6)
  const t = new THREE.CanvasTexture(c); t.colorSpace = THREE.SRGBColorSpace; t.anisotropy = 4
  return t
}

const FRESNEL = {
  vertex: `varying vec3 vN; varying vec3 vV; void main(){ vec4 mv = modelViewMatrix*vec4(position,1.); vN = normalize(normalMatrix*normal); vV = normalize(-mv.xyz); gl_Position = projectionMatrix*mv; }`,
  fragment: `uniform vec3 uColor; uniform float uPower; uniform float uIntensity; varying vec3 vN; varying vec3 vV;
    void main(){ float f = pow(1.0 - max(dot(vN, vV), 0.0), uPower); gl_FragColor = vec4(uColor * f * uIntensity, f * uIntensity); }`,
}

type Layer = { g: THREE.Group; depth: number; spin: number }
type State = Preset & { t: number }

export class World {
  readonly canvas: HTMLCanvasElement
  private renderer: THREE.WebGLRenderer
  private composer: EffectComposer
  private bloom: UnrealBloomPass
  private scene = new THREE.Scene()
  private camera = new THREE.PerspectiveCamera(40, 1, 0.1, 200)
  private sculpture = new THREE.Group()
  private layers: Record<'dust' | 'ring' | 'planes' | 'core' | 'near', Layer>
  private glow = glowTex()
  private state: State
  private pointer = { x: 0, y: 0, tx: 0, ty: 0 }
  private raf = 0
  private clock = new THREE.Timer()
  private still: boolean
  private dirty = true
  private quality = 2
  private frames: number[] = []
  private nodeSprites: { s: THREE.Sprite; core: THREE.Mesh; n: WorldNode; base: number; phase: number }[] = []
  private streams: { curve: THREE.QuadraticBezierCurve3; crit: boolean; offs: number[] }[] = []
  private streamPts?: THREE.Points
  private arcs: THREE.Line[] = []
  private coreMat: THREE.ShaderMaterial
  private coreInner: THREE.Mesh
  private keyLight = new THREE.PointLight(0x168bff, 30, 30)
  private disposed = false
  private _prevT = 0
  private onPick?: (id: string) => void
  private hovered: string | null = null
  private ray = new THREE.Raycaster()
  private resizeObs: ResizeObserver
  private lastStateKey = ''
  private fpsCap = 0              // 0 = uncapped (display rate)
  private lastRender = 0
  readonly software: boolean
  host: HTMLElement

  constructor(host: HTMLElement, opts: { still?: boolean } = {}) {
    this.host = host
    this.still = !!opts.still
    this.renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true, powerPreference: 'high-performance' })
    this.renderer.setClearColor(0x030b1d, 1)
    this.renderer.toneMapping = THREE.ACESFilmicToneMapping
    this.renderer.toneMappingExposure = 1.05
    this.canvas = this.renderer.domElement
    this.canvas.setAttribute('aria-hidden', 'true')
    this.canvas.style.cssText = 'position:absolute;inset:0;width:100%;height:100%;display:block'
    host.appendChild(this.canvas)
    this.state = { ...PRESETS.login, t: 0 }
    // software rasterisers (VDI desktops, no GPU): start in the lightest mode at a modest frame rate
    const gl = this.renderer.getContext()
    const info = gl.getExtension('WEBGL_debug_renderer_info')
    const name = String(info ? gl.getParameter(info.UNMASKED_RENDERER_WEBGL) : gl.getParameter(gl.RENDERER))
    this.software = /swiftshader|llvmpipe|software|softpipe|basic render/i.test(name)
    if (this.software) { this.quality = 0; this.fpsCap = 12 }
    host.dataset.renderer = this.software ? 'software' : 'gpu'

    this.scene.fog = new THREE.FogExp2(0x030b1d, 0.035)
    this.scene.add(this.camera)
    this.scene.add(this.sculpture)
    this.scene.add(new THREE.AmbientLight(0x6fa8ff, 0.35))
    this.scene.add(this.keyLight)
    const rim = new THREE.DirectionalLight(0x00d9ff, 1.4); rim.position.set(-6, 4, -4); this.scene.add(rim)

    const mk = (depth: number, spin: number): Layer => { const g = new THREE.Group(); this.sculpture.add(g); return { g, depth, spin } }
    this.layers = { dust: mk(0.15, 0.004), ring: mk(0.55, 0.05), planes: mk(0.8, -0.03), core: mk(0.35, 0.12), near: mk(1.6, 0.01) }
    // dust and near particles live outside the sculpture so the sculpture can move without them
    this.scene.add(this.layers.dust.g); this.scene.add(this.layers.near.g)

    this.buildDust()
    if (this.software) this.layers.dust.g.children.filter((o) => (o as THREE.Sprite).isSprite).forEach((o) => { o.visible = false })
    this.coreMat = new THREE.ShaderMaterial({ vertexShader: FRESNEL.vertex, fragmentShader: FRESNEL.fragment, transparent: true, blending: THREE.AdditiveBlending, depthWrite: false,
      uniforms: { uColor: { value: new THREE.Color(0x3fb4ff) }, uPower: { value: 2.4 }, uIntensity: { value: 1.2 } } })
    this.coreInner = new THREE.Mesh(new THREE.IcosahedronGeometry(0.42, 3), new THREE.MeshBasicMaterial({ color: 0x9fe6ff }))
    this.buildCore()
    this.buildPlanes()
    this.buildNear()

    this.composer = new EffectComposer(this.renderer)
    this.composer.addPass(new RenderPass(this.scene, this.camera))
    this.bloom = new UnrealBloomPass(new THREE.Vector2(512, 512), 0.8, 0.5, 0.2)
    this.composer.addPass(this.bloom)
    this.composer.addPass(new OutputPass())

    this.resize()
    this.resizeObs = new ResizeObserver(() => this.resize())
    this.resizeObs.observe(host)
    window.addEventListener('pointermove', this.onMove, { passive: true })
    document.addEventListener('visibilitychange', this.onVis)
    this.loop()
  }

  // ------------------------------------------------------------------ build

  private buildDust() {
    const n = 1400, p: number[] = []
    for (let i = 0; i < n; i++) p.push((Math.random() - 0.5) * 70, (Math.random() - 0.5) * 40, -10 - Math.random() * 40)
    const g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.Float32BufferAttribute(p, 3))
    this.layers.dust.g.add(new THREE.Points(g, new THREE.PointsMaterial({ size: 0.09, map: this.glow, color: 0x8fbcff, transparent: true, opacity: 0.6, depthWrite: false, blending: THREE.AdditiveBlending })))
    const neb = new THREE.Sprite(new THREE.SpriteMaterial({ map: this.glow, color: 0x0e9aa7, transparent: true, opacity: 0.16, depthWrite: false, blending: THREE.AdditiveBlending }))
    neb.scale.set(48, 30, 1); neb.position.set(-10, 4, -38); this.layers.dust.g.add(neb)
    const neb2 = new THREE.Sprite(new THREE.SpriteMaterial({ map: this.glow, color: 0x007bff, transparent: true, opacity: 0.18, depthWrite: false, blending: THREE.AdditiveBlending }))
    neb2.scale.set(40, 26, 1); neb2.position.set(12, -6, -34); this.layers.dust.g.add(neb2)
  }

  private buildCore() {
    const g = this.layers.core.g
    g.add(new THREE.Mesh(new THREE.SphereGeometry(1.05, 64, 64), this.coreMat))
    const wire = new THREE.LineSegments(new THREE.EdgesGeometry(new THREE.IcosahedronGeometry(0.85, 1)), new THREE.LineBasicMaterial({ color: 0x5cc8ff, transparent: true, opacity: 0.55 }))
    wire.name = 'wire'; g.add(wire)
    g.add(this.coreInner)
    const halo = new THREE.Sprite(new THREE.SpriteMaterial({ map: this.glow, color: 0x168bff, transparent: true, opacity: 0.55, depthWrite: false, blending: THREE.AdditiveBlending }))
    halo.scale.setScalar(5.2); halo.name = 'halo'; g.add(halo)
    if (this.software) halo.scale.setScalar(2.6)
    // orbital rings around the core
    for (const [r, tilt, op] of [[1.6, 0.4, 0.35], [2.05, -0.55, 0.22], [2.6, 1.1, 0.14]] as const) {
      const ring = new THREE.Mesh(new THREE.TorusGeometry(r, 0.008, 8, 200), new THREE.MeshBasicMaterial({ color: 0x7fd6ff, transparent: true, opacity: op }))
      ring.rotation.set(Math.PI / 2 + tilt, tilt * 0.6, 0); g.add(ring)
    }
  }

  private buildPlanes() {
    const g = this.layers.planes.g
    const spots = [[-3.4, 1.4, -0.6, 0.35], [3.2, -1.2, 0.4, -0.4], [-2.6, -1.9, 1.2, 0.2], [2.8, 2.0, -1.4, -0.25]]
    spots.forEach(([x, y, z, ry], i) => {
      const tex = panelTex(i + 3)
      const m = new THREE.Mesh(new THREE.PlaneGeometry(2.3, 1.44), new THREE.MeshPhysicalMaterial({ map: tex, transparent: true, opacity: 0.62, roughness: 0.18, metalness: 0.2, clearcoat: 1, side: THREE.DoubleSide, depthWrite: false, emissive: new THREE.Color(0x0a3a80), emissiveIntensity: 0.35 }))
      m.position.set(x, y, z); m.rotation.y = ry; m.userData.base = m.position.clone()
      const edge = new THREE.LineSegments(new THREE.EdgesGeometry(new THREE.PlaneGeometry(2.3, 1.44)), new THREE.LineBasicMaterial({ color: 0x8fdcff, transparent: true, opacity: 0.55 }))
      m.add(edge)
      g.add(m)
    })
  }

  private buildNear() {
    const n = 220, p: number[] = []
    for (let i = 0; i < n; i++) p.push((Math.random() - 0.5) * 18, (Math.random() - 0.5) * 11, 2 + Math.random() * 5)
    const geo = new THREE.BufferGeometry(); geo.setAttribute('position', new THREE.Float32BufferAttribute(p, 3))
    this.layers.near.g.add(new THREE.Points(geo, new THREE.PointsMaterial({ size: 0.05, map: this.glow, color: 0xc9e9ff, transparent: true, opacity: 0.5, depthWrite: false, blending: THREE.AdditiveBlending })))
  }

  /** Real data products on the ring, lineage as fiber-optic arcs, data streams flowing along them. */
  setData(nodes: WorldNode[], edges: WorldEdge[], onPick?: (id: string) => void) {
    this.onPick = onPick
    const g = this.layers.ring.g
    for (const o of [...g.children]) { g.remove(o); this.disposeObj(o) }
    this.nodeSprites = []; this.streams = []; this.arcs = []; this.streamPts = undefined
    const R = 3.1, pos: Record<string, THREE.Vector3> = {}
    nodes.forEach((n, i) => {
      const a = (i / Math.max(1, nodes.length)) * Math.PI * 2
      const y = Math.sin(a * 3) * 0.55 + (n.kind === 'feed' ? -0.9 : n.kind === 'export' ? 0.9 : 0)
      const r = R * (n.kind === 'feed' ? 1.22 : n.kind === 'export' ? 0.86 : 1)
      const v = new THREE.Vector3(Math.cos(a) * r, y, Math.sin(a) * r)
      pos[n.id] = v
      const color = SEV[n.severity || 'none']
      const base = n.severity === 'critical' ? 0.85 : n.severity === 'warning' ? 0.65 : n.kind === 'feed' ? 0.38 : 0.5
      const s = new THREE.Sprite(new THREE.SpriteMaterial({ map: this.glow, color, transparent: true, depthWrite: false, blending: THREE.AdditiveBlending }))
      s.position.copy(v); s.scale.setScalar(base); s.userData.id = n.id
      const core = new THREE.Mesh(new THREE.SphereGeometry(0.055, 16, 16), new THREE.MeshBasicMaterial({ color: n.severity === 'critical' ? 0xffd2d8 : 0xf4f8ff }))
      core.position.copy(v)
      g.add(s); g.add(core)
      this.nodeSprites.push({ s, core, n, base, phase: Math.random() * 6.28 })
    })
    const sp: number[] = []
    for (const e of edges) {
      const a = pos[e.source], b = pos[e.target]
      if (!a || !b) continue
      const mid = a.clone().add(b).multiplyScalar(0.5)
      const lift = mid.clone().setLength(mid.length() * 0.35).add(new THREE.Vector3(0, 0.9 + a.distanceTo(b) * 0.18, 0))
      const curve = new THREE.QuadraticBezierCurve3(a, lift, b)
      const crit = nodes.find((n) => n.id === e.source)?.severity === 'critical'
      const line = new THREE.Line(new THREE.BufferGeometry().setFromPoints(curve.getPoints(64)),
        new THREE.LineBasicMaterial({ color: crit ? 0xff4d61 : 0x2f8fff, transparent: true, opacity: crit ? 0.75 : 0.42 }))
      g.add(line); this.arcs.push(line)
      const offs = Array.from({ length: crit ? 3 : 6 }, (_, k) => k / (crit ? 3 : 6))
      this.streams.push({ curve, crit, offs })
      offs.forEach(() => sp.push(0, 0, 0))
    }
    if (sp.length) {
      const geo = new THREE.BufferGeometry(); geo.setAttribute('position', new THREE.Float32BufferAttribute(sp, 3))
      const cols: number[] = []
      for (const s of this.streams) for (let k = 0; k < s.offs.length; k++) { const c = new THREE.Color(s.crit ? 0xff6b7d : 0x9feaff); cols.push(c.r, c.g, c.b) }
      geo.setAttribute('color', new THREE.Float32BufferAttribute(cols, 3))
      this.streamPts = new THREE.Points(geo, new THREE.PointsMaterial({ size: 0.16, map: this.glow, vertexColors: true, transparent: true, depthWrite: false, blending: THREE.AdditiveBlending }))
      g.add(this.streamPts)
    }
    const crit = nodes.filter((n) => n.severity === 'critical').length
    gsap.to((this.coreMat.uniforms.uColor.value as THREE.Color), { r: crit ? 0.32 : 0.25, g: crit ? 0.62 : 0.7, b: 1, duration: 1 })
    this.dirty = true
  }

  // ------------------------------------------------------------------ control

  /** Move to a section preset. Interruptible: a new call overwrites the running tween. */
  go(name: PresetName, duration = 1.0) {
    const p = PRESETS[name] || PRESETS.quiet
    const key = name
    if (key === this.lastStateKey && duration > 0) return
    this.lastStateKey = key
    const d = this.still ? 0 : duration
    gsap.to(this.state, { ...p, duration: d, ease: 'power3.inOut', overwrite: true, onUpdate: () => { this.dirty = true }, onComplete: () => { this.dirty = true } })
    gsap.to(this.keyLight.color, { r: new THREE.Color(p.light).r, g: new THREE.Color(p.light).g, b: new THREE.Color(p.light).b, duration: d })
    this.dirty = true
  }

  /** The login opening: fade in from deep navy, particles wake, the core lights, the camera approaches. */
  intro(): gsap.core.Timeline {
    const s = this.state
    const tl = gsap.timeline()
    if (this.still) { Object.assign(s, PRESETS.login); this.dirty = true; return tl }
    Object.assign(s, PRESETS.login, { camZ: 21, dim: 0, coreGlow: 0, bloom: 0.2 })
    tl.to(s, { dim: PRESETS.login.dim, duration: 1.2, ease: 'power2.out' }, 0)
      .to(s, { coreGlow: PRESETS.login.coreGlow, bloom: PRESETS.login.bloom, duration: 1.6, ease: 'power2.inOut' }, 0.5)
      .to(s, { camZ: PRESETS.login.camZ, duration: 2.6, ease: 'power3.out' }, 0.2)
    this.lastStateKey = 'login'
    return tl
  }

  /** Brief brighten of the core (successful action, sign-in). */
  pulse() {
    if (this.still) return
    gsap.fromTo(this.state, { coreGlow: this.state.coreGlow + 0.9 }, { coreGlow: this.state.coreGlow, duration: 1.1, ease: 'power2.out' })
  }

  // ------------------------------------------------------------------ loop

  private onMove = (e: PointerEvent) => {
    if (e.pointerType === 'touch') return       // touch: stable composition
    this.pointer.tx = (e.clientX / window.innerWidth) * 2 - 1
    this.pointer.ty = -((e.clientY / window.innerHeight) * 2 - 1)
    if (this.still) return
    // hover a product node (only when the sculpture is in front)
    if (this.onPick && this.state.dim > 0.6) {
      this.ray.setFromCamera(new THREE.Vector2(this.pointer.tx, this.pointer.ty), this.camera)
      const hit = this.ray.intersectObjects(this.nodeSprites.map((x) => x.s))[0]
      this.hovered = hit ? (hit.object.userData.id as string) : null
      this.host.dispatchEvent(new CustomEvent('world-hover', { detail: this.hovered ? { id: this.hovered, label: this.nodeSprites.find((x) => x.n.id === this.hovered)?.n.label, x: e.clientX, y: e.clientY } : null }))
    }
  }

  pick() { if (this.hovered && this.onPick) this.onPick(this.hovered) }

  private onVis = () => {
    if (document.hidden) cancelAnimationFrame(this.raf)
    else { this.clock.reset(); this.loop() }
  }

  private resize() {
    const w = this.host.clientWidth, h = this.host.clientHeight
    const dpr = this.software ? 0.5 : Math.min(window.devicePixelRatio || 1, this.quality === 2 ? 1.75 : this.quality === 1 ? 1.25 : 0.85)
    this.renderer.setPixelRatio(dpr)
    this.renderer.setSize(w, h, false)
    this.composer.setPixelRatio(dpr)
    this.composer.setSize(w, h)
    this.camera.aspect = w / Math.max(1, h)
    this.camera.updateProjectionMatrix()
    this.dirty = true
  }

  private adapt(dt: number) {
    this.frames.push(dt)
    if (this.frames.length < 90) return
    const avg = this.frames.reduce((a, b) => a + b, 0) / this.frames.length
    this.frames = []
    if (avg > 0.026 && this.quality > 0) {          // slower than ~38 fps: step quality down
      this.quality--
      this.layers.near.g.visible = this.quality > 0
      if (this.quality === 0 && !this.fpsCap) this.fpsCap = 30
      this.resize()
    } else if (avg > 0.06 && this.quality === 0 && this.fpsCap !== 12) {
      this.fpsCap = 12                                // still struggling: keep the scene alive, spend little
    }
    this.host.dataset.quality = String(this.quality)
  }

  private loop = () => {
    if (this.disposed) return
    this.raf = requestAnimationFrame(this.loop)
    this.clock.update()
    const dt = Math.min(this.clock.getDelta(), 0.1)
    if (this.still && !this.dirty) return
    // frame-rate cap: tighter when the sculpture is dimmed behind operational pages
    const cap = Math.min(this.fpsCap || 120, this.state.dim < 0.4 ? 30 : 120)
    const nowMs = performance.now()
    if (cap < 120 && nowMs - this.lastRender < 1000 / cap - 1 && !this.dirty) return
    this.lastRender = nowMs
    if (!this.still) this.state.t += Math.min(0.1, (nowMs - (this._prevT || nowMs)) / 1000); this._prevT = nowMs
    const s = this.state, t = s.t
    // damped pointer
    this.pointer.x += (this.pointer.tx - this.pointer.x) * Math.min(1, dt * 3.2)
    this.pointer.y += (this.pointer.ty - this.pointer.y) * Math.min(1, dt * 3.2)
    const px = this.still ? 0 : this.pointer.x, py = this.still ? 0 : this.pointer.y
    // camera
    this.camera.position.set(s.camX + px * 0.55, s.camY + py * 0.35, s.camZ)
    this.camera.lookAt(s.lookX + px * 0.15, s.lookY + py * 0.1, 0)
    this.camera.fov = s.fov; this.camera.updateProjectionMatrix()
    // sculpture placement
    this.sculpture.position.set(s.sculX, s.sculY, s.sculZ)
    this.sculpture.scale.setScalar(s.sculS)
    for (const [k, L] of Object.entries(this.layers)) {
      const dep = L.depth
      L.g.position.x = (k === 'dust' || k === 'near' ? 0 : 0) + px * dep * 0.45
      L.g.position.y = py * dep * 0.3
      if (k !== 'dust' && k !== 'near') L.g.rotation.y = t * L.spin * s.speed + px * dep * 0.25
      else L.g.rotation.y = t * L.spin
      L.g.rotation.x = (k === 'ring' ? 0.32 : 0) - py * dep * 0.12
    }
    // planes spread and float
    this.layers.planes.g.children.forEach((m, i) => {
      const b = m.userData.base as THREE.Vector3
      m.position.set(b.x * s.spread, b.y * s.spread + Math.sin(t * 0.6 + i) * 0.12, b.z)
      ;((m as THREE.Mesh).material as THREE.MeshPhysicalMaterial).opacity = 0.62 * s.planes
      m.lookAt(this.camera.position.x * 0.3, this.camera.position.y * 0.3, 10)
    })
    // core
    const glow = s.coreGlow * (1 + Math.sin(t * 1.4) * 0.06)
    this.coreMat.uniforms.uIntensity.value = 0.8 * glow * s.dim
    ;(this.coreInner.material as THREE.MeshBasicMaterial).color.setScalar(0.25 + 0.75 * Math.min(1, glow)).multiply(new THREE.Color(0x9fe6ff))
    const halo = this.layers.core.g.getObjectByName('halo') as THREE.Sprite
    ;(halo.material as THREE.SpriteMaterial).opacity = 0.3 * glow * s.dim
    this.keyLight.intensity = 30 * glow * s.dim
    this.layers.core.g.scale.setScalar(s.coreS)
    ;(this.layers.core.g.getObjectByName('wire') as THREE.LineSegments).rotation.set(t * 0.2, t * 0.3, 0)
    // nodes, arcs, streams
    for (const x of this.nodeSprites) {
      const pulse = x.n.severity === 'critical' ? 1 + Math.sin(t * 3.2 + x.phase) * 0.3 : 1 + Math.sin(t * 1.3 + x.phase) * 0.06
      x.s.scale.setScalar(x.base * pulse * (this.hovered === x.n.id ? 1.7 : 1) * s.ringS)
      ;(x.s.material as THREE.SpriteMaterial).opacity = s.dim
    }
    this.layers.ring.g.scale.setScalar(s.ringS)
    for (const a of this.arcs) (a.material as THREE.LineBasicMaterial).opacity = ((a.material as THREE.LineBasicMaterial).color.r > 0.9 ? 0.55 + Math.sin(t * 3) * 0.25 : 0.42) * s.dim
    if (this.streamPts) {
      const arr = (this.streamPts.geometry.attributes.position as THREE.BufferAttribute)
      let k = 0
      for (const st of this.streams) for (const o of st.offs) {
        const u = (o + t * (st.crit ? 0.09 : 0.18) * s.speed) % 1
        const v = st.curve.getPoint(u)
        arr.setXYZ(k++, v.x, v.y, v.z)
      }
      arr.needsUpdate = true
      ;(this.streamPts.material as THREE.PointsMaterial).opacity = s.dim
    }
    // overall level
    this.renderer.toneMappingExposure = 0.55 + 0.6 * s.dim
    this.bloom.strength = this.quality === 2 ? s.bloom : 0
    if (this.quality === 2) this.composer.render(); else this.renderer.render(this.scene, this.camera)
    this.dirty = false
    if (!this.still) { const cost = (performance.now() - nowMs) / 1000; this.adapt(this.fpsCap || cap < 120 ? cost : Math.max(cost, dt)) }   // uncapped: frame interval; capped: render cost
  }

  // ------------------------------------------------------------------ teardown

  private disposeObj(o: THREE.Object3D) {
    o.traverse((x) => {
      const m = x as THREE.Mesh
      m.geometry?.dispose?.()
      const mat = m.material as THREE.Material | THREE.Material[] | undefined
      if (Array.isArray(mat)) mat.forEach((y) => y.dispose()); else mat?.dispose?.()
    })
  }

  dispose() {
    this.disposed = true
    cancelAnimationFrame(this.raf)
    gsap.killTweensOf(this.state)
    this.resizeObs.disconnect()
    window.removeEventListener('pointermove', this.onMove)
    document.removeEventListener('visibilitychange', this.onVis)
    this.disposeObj(this.scene)
    this.glow.dispose()
    this.composer.dispose()
    this.renderer.dispose()
    this.canvas.remove()
  }
}

export { BLUE }
