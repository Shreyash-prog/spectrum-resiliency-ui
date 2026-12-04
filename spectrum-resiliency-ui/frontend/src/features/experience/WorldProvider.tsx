// Mounts the one persistent World behind the whole app (sign-in included) and steers it from the route.
// The world is decorative: pointer-events never reach it, the UI is fully usable while it loads, and if WebGL
// is unavailable a still navy gradient is shown instead. Light theme hides it on application pages.
import { createContext, useContext, useEffect, useRef, useState, type ReactNode } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { api } from '@/lib/api'
import { useAuth } from '@/lib/auth'
import { useEnv } from '@/lib/env'
import { installInteractions } from './interactions'
import { initSound, play } from './sound'
import type { World, WorldEdge, WorldNode } from './world/World'
import { presetFor } from './world/presets'
import { motionOff } from '@/lib/motionPref'

type Ctx = { world: World | null; status: 'loading' | 'ready' | 'fallback' }
const WorldCtx = createContext<Ctx>({ world: null, status: 'loading' })
export const useWorld = () => useContext(WorldCtx)

export function effectsEnabled() { try { return localStorage.getItem('so_effects') !== 'off' } catch { return true } }
export function setEffects(on: boolean) {
  try { localStorage.setItem('so_effects', on ? 'on' : 'off') } catch { /* private mode */ }
  window.dispatchEvent(new CustomEvent('so-effects', { detail: on }))
}

function useDark() {
  const [dark, setDark] = useState(() => document.documentElement.classList.contains('dark'))
  useEffect(() => {
    const o = new MutationObserver(() => setDark(document.documentElement.classList.contains('dark')))
    o.observe(document.documentElement, { attributes: true, attributeFilter: ['class'] })
    return () => o.disconnect()
  }, [])
  return dark
}

export function WorldProvider({ children }: { children: ReactNode }) {
  const host = useRef<HTMLDivElement>(null)
  const [state, setState] = useState<Ctx>({ world: null, status: 'loading' })
  const [tip, setTip] = useState<{ label: string; x: number; y: number } | null>(null)
  const loc = useLocation()
  const nav = useNavigate()
  const { user } = useAuth()
  const { env } = useEnv()
  const dark = useDark()
  const isAuth = presetFor(loc.pathname) === 'login'

  const [effects, setEffectsState] = useState(effectsEnabled)
  useEffect(() => { installInteractions(); initSound() }, [])
  useEffect(() => { const h = (e: Event) => setEffectsState(!!(e as CustomEvent).detail); window.addEventListener('so-effects', h); return () => window.removeEventListener('so-effects', h) }, [])

  // create once (and again only if the person turns 3D effects back on); three.js + GSAP load lazily so the
  // sign-in form is usable immediately
  useEffect(() => {
    if (!effects) { if (host.current) host.current.dataset.webgl = 'off'; setState({ world: null, status: 'fallback' }); return }
    let w: World | null = null
    let cancelled = false
    const still = motionOff()
    import('./world/World').then(({ World }) => {
      if (cancelled || !host.current) return
      try {
        w = new World(host.current, { still })
        host.current.dataset.webgl = 'ready'
        setState({ world: w, status: 'ready' })
      } catch {
        if (host.current) host.current.dataset.webgl = 'unavailable'
        setState({ world: null, status: 'fallback' })
      }
    }).catch(() => setState({ world: null, status: 'fallback' }))
    return () => { cancelled = true; w?.dispose(); setState({ world: null, status: 'loading' }) }
  }, [effects])

  // route -> preset (same-group pages share a preset, so frequent navigation does not move the camera)
  const prev = useRef<string>('')
  useEffect(() => {
    const p = presetFor(loc.pathname)
    if (!state.world) return
    if (prev.current && prev.current !== p) play(p === 'horizon' && prev.current === 'login' ? 'transition' : 'nav')
    prev.current = p
    if (p !== 'login') state.world.go(p, 1.0)
  }, [loc.pathname, state.world])

  // the portfolio itself becomes the sculpture's ring
  const lin = useQuery({
    queryKey: ['so-lineage', env], enabled: !!user && !!env,
    queryFn: () => api<{ nodes: { id: string; label: string; kind: string; status: string | null; severity: WorldNode['severity'] }[]; edges: WorldEdge[] }>('/so/lineage'),
  })
  useEffect(() => {
    if (!state.world) return
    if (!user || !lin.data) {               // signed out: decorative ring, no data before authentication
      const n: WorldNode[] = Array.from({ length: 12 }, (_, i) => ({ id: `d${i}`, label: '', severity: i % 5 === 2 ? 'info' : 'healthy', kind: i % 4 === 0 ? 'feed' : 'table' }))
      state.world.setData(n, n.slice(1).map((x, i) => ({ source: n[i].id, target: x.id })).filter((_, i) => i % 3 !== 2))
      return
    }
    const nodes = lin.data.nodes.filter((x) => x.kind !== 'consumer').map((x) => ({ id: x.id, label: `${x.label}${x.status ? ` · ${x.status.toLowerCase()}` : ''}`, severity: x.kind === 'feed' ? 'info' as const : x.severity, kind: x.kind }))
    state.world.setData(nodes, lin.data.edges.filter((e) => !e.target.startsWith('consumer:')), (id) => { if (!id.startsWith('feed-')) nav(`/products/${id}`) })
  }, [state.world, lin.data, user, nav])

  // hover labels for product nodes (Horizon hero)
  useEffect(() => {
    const el = host.current
    if (!el) return
    const on = (e: Event) => { const d = (e as CustomEvent).detail; setTip(d && d.label ? { label: d.label, x: d.x, y: d.y } : null) }
    el.addEventListener('world-hover', on)
    return () => el.removeEventListener('world-hover', on)
  }, [])

  const hidden = !dark && !isAuth
  return (
    <WorldCtx.Provider value={state}>
      <div ref={host} aria-hidden data-testid="world" data-preset={presetFor(loc.pathname)}
        className={'pointer-events-none fixed inset-0 z-0 transition-opacity duration-700 ' + (hidden ? 'opacity-0' : 'opacity-100')}
        style={{ background: 'radial-gradient(120% 90% at 70% 20%, #0b2147 0%, #07152E 40%, #030B1D 100%)' }} />
      {tip && <div className="pointer-events-none fixed z-[60] rounded-md bg-[#030B1D]/85 px-2 py-1 text-[12px] font-semibold text-[#F4F8FF] ring-1 ring-[#00D9FF]/30 backdrop-blur" style={{ left: tip.x + 14, top: tip.y - 10 }}>{tip.label}</div>}
      <div className="relative z-10">{children}</div>
    </WorldCtx.Provider>
  )
}
