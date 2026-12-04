// The signal sphere: a slowly turning lattice with data products as glowing nodes and lineage as arcs.
// Critical products glow ember and pulse; a soft halo behind the sphere takes the colour of the worst state.
// three.js is lazy-loaded with this module only. Reduced motion renders a single still frame.
import { useEffect, useRef } from 'react'
import * as THREE from 'three'
import { motionOff } from '@/lib/motionPref'

export type SceneNode = { id: string; label: string; severity: 'critical' | 'warning' | 'healthy' | 'info' | null }
export type SceneEdge = { source: string; target: string }

const COLORS = { critical: 0xff4d5e, warning: 0xf5b04c, healthy: 0x3ee0b0, info: 0x7fb3ff, none: 0x5a6b8c }

function glowTexture(): THREE.Texture {
  const c = document.createElement('canvas')
  c.width = c.height = 128
  const g = c.getContext('2d')!
  const grd = g.createRadialGradient(64, 64, 0, 64, 64, 64)
  grd.addColorStop(0, 'rgba(255,255,255,1)')
  grd.addColorStop(0.18, 'rgba(255,255,255,.85)')
  grd.addColorStop(0.45, 'rgba(255,255,255,.18)')
  grd.addColorStop(1, 'rgba(255,255,255,0)')
  g.fillStyle = grd
  g.fillRect(0, 0, 128, 128)
  const t = new THREE.CanvasTexture(c)
  t.colorSpace = THREE.SRGBColorSpace
  return t
}

function fib(i: number, n: number, r: number): THREE.Vector3 {
  const y = 1 - (2 * (i + 0.5)) / n
  const rad = Math.sqrt(1 - y * y)
  const th = Math.PI * (3 - Math.sqrt(5)) * i
  return new THREE.Vector3(Math.cos(th) * rad * r, y * r, Math.sin(th) * rad * r)
}

export function SignalScene({ nodes, edges, onPick, className, offsetX = 0.28, scale = 1, progress = 0 }: {
  nodes: SceneNode[]; edges: SceneEdge[]; onPick?: (id: string) => void; className?: string; offsetX?: number; scale?: number; progress?: number
}) {
  const host = useRef<HTMLDivElement>(null)
  const prog = useRef(progress)
  prog.current = progress
  const tip = useRef<HTMLDivElement>(null)

  useEffect(() => {
    const el = host.current
    if (!el) return
    const still = motionOff()
    let renderer: THREE.WebGLRenderer
    try {
      renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true, powerPreference: 'low-power' })
    } catch {
      el.dataset.webgl = 'unavailable'
      return
    }
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2))
    renderer.setClearColor(0x000000, 0)
    el.appendChild(renderer.domElement)
    renderer.domElement.setAttribute('aria-hidden', 'true')

    const scene = new THREE.Scene()
    const camera = new THREE.PerspectiveCamera(38, 1, 0.1, 100)
    camera.position.set(0, 0, 9)
    const tex = glowTexture()
    const R = 2.35 * scale
    const world = new THREE.Group()
    scene.add(world)

    // starfield (depth cue)
    const stars = new THREE.BufferGeometry()
    const sp: number[] = []
    for (let i = 0; i < 700; i++) sp.push((Math.random() - 0.5) * 40, (Math.random() - 0.5) * 24, -8 - Math.random() * 20)
    stars.setAttribute('position', new THREE.Float32BufferAttribute(sp, 3))
    scene.add(new THREE.Points(stars, new THREE.PointsMaterial({ size: 0.05, color: 0x8fb4ff, transparent: true, opacity: 0.55, depthWrite: false })))

    // lattice sphere
    const N = 2200
    const lp: number[] = []
    for (let i = 0; i < N; i++) { const v = fib(i, N, R); lp.push(v.x, v.y, v.z) }
    const lat = new THREE.BufferGeometry()
    lat.setAttribute('position', new THREE.Float32BufferAttribute(lp, 3))
    const latMat = new THREE.PointsMaterial({ size: 0.075, color: 0x6fd6f2, transparent: true, opacity: 0.8, map: tex, blending: THREE.AdditiveBlending, depthWrite: false })
    world.add(new THREE.Points(lat, latMat))
    // a dark body inside the lattice gives the globe solidity: points on the far side read dimmer
    world.add(new THREE.Mesh(new THREE.SphereGeometry(R * 0.985, 48, 48), new THREE.MeshBasicMaterial({ color: 0x050a16, transparent: true, opacity: 0.72 })))

    // equator rings
    for (const [r, o, tilt] of [[R * 1.32, 0.16, 0.35], [R * 1.55, 0.08, -0.22]] as const) {
      const ring = new THREE.Mesh(new THREE.TorusGeometry(r, 0.006, 6, 160), new THREE.MeshBasicMaterial({ color: 0x9fd8ff, transparent: true, opacity: o }))
      ring.rotation.x = Math.PI / 2 + tilt
      world.add(ring)
    }

    // halo ("moon") behind the sphere, coloured by the worst severity
    const worst = nodes.some((n) => n.severity === 'critical') ? COLORS.critical : nodes.some((n) => n.severity === 'warning') ? COLORS.warning : 0x2fb8e0
    const halo = new THREE.Sprite(new THREE.SpriteMaterial({ map: tex, color: worst, transparent: true, opacity: 0.32, depthWrite: false, blending: THREE.AdditiveBlending }))
    halo.scale.set(R * 5.2, R * 5.2, 1)
    halo.position.set(0, 0, -2.4)
    scene.add(halo)

    // product nodes
    const pos: Record<string, THREE.Vector3> = {}
    const sprites: { s: THREE.Sprite; n: SceneNode; base: number; phase: number }[] = []
    nodes.forEach((n, i) => {
      const v = fib(Math.round(((i + 0.5) / nodes.length) * N * 0.94 + N * 0.03), N, R * 1.015)
      pos[n.id] = v
      const color = COLORS[n.severity || 'none']
      const base = n.severity === 'critical' ? 0.62 : n.severity === 'warning' ? 0.5 : 0.36
      const s = new THREE.Sprite(new THREE.SpriteMaterial({ map: tex, color, transparent: true, depthWrite: false, blending: THREE.AdditiveBlending }))
      s.position.copy(v)
      s.scale.setScalar(base)
      s.userData = { id: n.id }
      world.add(s)
      sprites.push({ s, n, base, phase: Math.random() * Math.PI * 2 })
      const core = new THREE.Mesh(new THREE.SphereGeometry(0.035, 12, 12), new THREE.MeshBasicMaterial({ color: 0xffffff }))
      core.position.copy(v)
      world.add(core)
    })

    // lineage arcs lifted off the surface
    const arcs: { line: THREE.Line; crit: boolean }[] = []
    for (const e of edges) {
      const a = pos[e.source], b = pos[e.target]
      if (!a || !b) continue
      const mid = a.clone().add(b).multiplyScalar(0.5)
      const lift = mid.clone().normalize().multiplyScalar(R * 1.35 + a.distanceTo(b) * 0.25)
      const curve = new THREE.QuadraticBezierCurve3(a, lift, b)
      const crit = nodes.find((n) => n.id === e.source)?.severity === 'critical'
      const line = new THREE.Line(new THREE.BufferGeometry().setFromPoints(curve.getPoints(48)),
        new THREE.LineBasicMaterial({ color: crit ? COLORS.critical : 0x7fd3ff, transparent: true, opacity: crit ? 0.85 : 0.28 }))
      world.add(line)
      arcs.push({ line, crit })
    }

    // interaction
    const mouse = new THREE.Vector2(0, 0)
    const target = { x: 0, y: 0 }
    const ray = new THREE.Raycaster()
    let hovered: string | null = null
    const onMove = (ev: PointerEvent) => {
      const r = el.getBoundingClientRect()
      mouse.set(((ev.clientX - r.left) / r.width) * 2 - 1, -((ev.clientY - r.top) / r.height) * 2 + 1)
      target.x = mouse.x * 0.35
      target.y = mouse.y * 0.22
      ray.setFromCamera(mouse, camera)
      const hit = ray.intersectObjects(sprites.map((x) => x.s))[0]
      hovered = hit ? (hit.object.userData.id as string) : null
      el.style.cursor = hovered && onPick ? 'pointer' : ''
      if (tip.current) {
        const n = hovered ? nodes.find((x) => x.id === hovered) : null
        tip.current.hidden = !n
        if (n) { tip.current.textContent = n.label; tip.current.style.left = `${ev.clientX - r.left + 14}px`; tip.current.style.top = `${ev.clientY - r.top - 10}px` }
      }
    }
    const onClick = () => { if (hovered && onPick) onPick(hovered) }
    window.addEventListener('pointermove', onMove, { passive: true })
    el.addEventListener('click', onClick)

    const resize = () => {
      const w = el.clientWidth, h = el.clientHeight
      renderer.setSize(w, h, false)
      renderer.domElement.style.width = '100%'
      renderer.domElement.style.height = '100%'
      camera.aspect = w / Math.max(h, 1)
      camera.updateProjectionMatrix()
      // shift the sphere to the right on wide screens, centre it on narrow ones
      world.position.x = w > 900 ? R * offsetX * 2.6 : 0
      halo.position.x = world.position.x
    }
    resize()
    const ro = new ResizeObserver(resize)
    ro.observe(el)

    let raf = 0
    const clock = new THREE.Clock()
    const frame = () => {
      const t = clock.getElapsedTime()
      world.rotation.y = t * 0.06 + target.x * 0.6
      world.rotation.x = 0.18 + target.y * 0.5
      const p = prog.current
      world.position.y = p * 1.6
      world.scale.setScalar(1 + p * 0.25)
      camera.position.x += (target.x * 0.8 - camera.position.x) * 0.04
      camera.position.y += (target.y * 0.5 - camera.position.y) * 0.04
      camera.lookAt(0, 0, 0)
      for (const x of sprites) {
        const pulse = x.n.severity === 'critical' ? 1 + Math.sin(t * 3 + x.phase) * 0.28 : 1 + Math.sin(t * 1.2 + x.phase) * 0.06
        x.s.scale.setScalar(x.base * pulse * (hovered === x.n.id ? 1.6 : 1))
      }
      for (const a of arcs) if (a.crit) (a.line.material as THREE.LineBasicMaterial).opacity = 0.55 + Math.sin(t * 3) * 0.3
      ;(halo.material as THREE.SpriteMaterial).opacity = 0.28 + Math.sin(t * 0.7) * 0.05
      renderer.render(scene, camera)
      if (!still) raf = requestAnimationFrame(frame)
    }
    frame()
    el.dataset.webgl = 'ready'

    return () => {
      cancelAnimationFrame(raf)
      ro.disconnect()
      window.removeEventListener('pointermove', onMove)
      el.removeEventListener('click', onClick)
      scene.traverse((o) => {
        const m = o as THREE.Mesh
        m.geometry?.dispose?.()
        const mat = m.material as THREE.Material | THREE.Material[] | undefined
        if (Array.isArray(mat)) mat.forEach((x) => x.dispose()); else mat?.dispose?.()
      })
      tex.dispose()
      renderer.dispose()
      renderer.domElement.remove()
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [JSON.stringify(nodes), JSON.stringify(edges), offsetX, scale])

  return (
    <div ref={host} className={className} data-testid="signal-scene">
      <div ref={tip} hidden className="pointer-events-none absolute z-10 rounded-md bg-[rgb(44_48_71/.94)] px-2 py-1 text-[12px] font-semibold text-white ring-1 ring-white/15" />
    </div>
  )
}

export default SignalScene
