import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { RunningJobMarker } from './RunningJobMarker'
import { BridgeNotice, BridgeStatus } from '@/features/ai/bridge/BridgeStatus'
import { GleanChat } from '@/features/ai/chat/GleanChat'
import { CopilotPanel } from '@/features/so/Copilot'
import type { CopilotOpen } from '@/features/so/copilotBus'
import { favorites, recents, useSoMeta } from '@/features/so/hooks'
import { setSound, soundEnabled } from '@/features/experience/sound'
import { effectsEnabled, setEffects } from '@/features/experience/WorldProvider'
import { useUi } from '@/lib/uiStore'
import { NavLink, Outlet, useLocation, useNavigate } from 'react-router-dom'
import { GitCompareArrows,
  Activity, BarChart3, CircleHelp, Columns3, Workflow, BookOpenCheck, Menu, ChevronDown, ChevronsLeft, Cloud, Code2, Command, Database,
  FileSpreadsheet, Gauge, LayoutDashboard, LogOut, Moon, Network, PanelsTopLeft, Plus, ScanSearch, Search,
  ShieldCheck, Sun, Timer, UserCog, Wand2, Layers, KeyRound, Eraser,
  Volume2, VolumeX, Waypoints, CloudUpload, Orbit, Bell, Boxes, ClipboardCheck, FileBarChart, GitBranch, HeartPulse, Home, Rows3, ScrollText, Siren, Sparkles, TestTubes, X,
} from 'lucide-react'
import { setMotionMode, useMotionOff } from '@/lib/motionPref'
import { useIsFetching, useIsMutating, useQuery } from '@tanstack/react-query'
import { motion } from 'framer-motion'
import { EASE_OUT } from '@/components/ui/motion'
import { toast } from 'sonner'
import { clearSavedPageData } from '@/lib/savedData'
import { cn } from '@/lib/utils'
import { RENEW_WINDOW_MS, useAuth } from '@/lib/auth'
import { envTone, useEnv } from '@/lib/env'
import { api, store } from '@/lib/api'
import { Badge, Kbd } from '@/components/ui/core'
import { Modal, usePopover } from '@/components/ui/overlay'
import { NavStars } from './NavStars'
import { HelpDrawer, useHelpShortcut } from './Help'

/** The mark: a play-triangle sending signal arcs - the arcs pulse gently while the app is open. */
export function SpectrumMark({ size = 32, light = true, animated = true }: { size?: number; light?: boolean; animated?: boolean }) {
  return (
    <svg viewBox="0 0 32 32" width={size} height={size} className={cn('shrink-0', animated && 'logo-live')} aria-hidden>
      <defs>
        <linearGradient id="sm-tri" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stopColor="#38A0F0" /><stop offset="1" stopColor="#0073D1" /></linearGradient>
      </defs>
      <rect width="32" height="32" rx="8" fill={light ? 'rgb(255 255 255 / 0.08)' : '#0B1F3A'} />
      <path className="logo-tri" d="M9.5 9 19.5 16 9.5 23z" fill="url(#sm-tri)" stroke="#38A0F0" strokeWidth="1" strokeLinejoin="round" />
      <g fill="none" stroke="#38A0F0" strokeWidth="1.8" strokeLinecap="round" className="logo-arcs">
        <path d="M22 13.2a4 4 0 0 1 0 5.6" />
        <path d="M24.6 10.6a7.6 7.6 0 0 1 0 10.8" />
      </g>
    </svg>
  )
}

export function SpectrumLogo({ compact, light = true }: { compact?: boolean; light?: boolean }) {
  return (
    <div className="flex items-center gap-2.5" aria-label="Spectrum Resiliency One">
      <SpectrumMark light={light} />
      {!compact && (
        <div className="leading-tight">
          <div className={cn('text-[17px] font-extrabold tracking-[-0.02em]', light ? 'text-white' : 'text-ink')}>Spectrum</div>
          <div className={cn('text-[12px] font-medium', light ? 'text-white/80' : 'text-ink-3')}>Resiliency One</div>
        </div>
      )}
    </div>
  )
}

// The Studio's Claude bridge chat kept its own browser-side conversations and drove Claude through a
// browser-extension DOM bridge. Spectrum One has ONE assistant (server-side conversations); the Claude
// chat stays available behind this flag until a supported Claude API adapter replaces the DOM bridge.
const GLEAN_ENABLED = import.meta.env.VITE_SO_GLEAN_CHAT === '1'

type NavItem = { to: string; label: string; icon: ReactNode; perm?: 'admin' | 'audit' }

/** One colour per area of the Studio - used by the sidebar and page headers. */
export const ACCENTS = {
  overview: { from: '#12A6C9', to: '#0B66C3', icon: 'text-cyan-300' },
  monitor: { from: '#0B66C3', to: '#12A6C9', icon: 'text-sky-300' },
  investigate: { from: '#0B66C3', to: '#3A69A8', icon: 'text-sky-300' },
  configs: { from: '#0B66C3', to: '#12A6C9', icon: 'text-blue-300' },
  studio: { from: '#0B66C3', to: '#12A6C9', icon: 'text-blue-300' },
  dq: { from: '#0B66C3', to: '#12A6C9', icon: 'text-teal-300' },
  ai: { from: '#0F6FB3', to: '#3FA9F5', icon: 'text-sky-300' },
  admin: { from: '#3A69A8', to: '#12A6C9', icon: 'text-slate-300' },
} as const
export type AccentKey = keyof typeof ACCENTS
export function accentFor(path: string): AccentKey {
  if (/^\/(intelligence|ai)/.test(path)) return 'ai'
  if (/^\/(studio)/.test(path)) return 'studio'
  if (/^\/configs/.test(path)) return 'configs'
  if (/^\/dq/.test(path)) return 'dq'
  if (/^\/ai/.test(path)) return 'ai'
  if (/^\/admin/.test(path)) return 'admin'
  return 'overview'
}
export const GROUP_ACCENT: Record<string, AccentKey> = { Overview: 'overview', Monitor: 'monitor', Investigate: 'investigate', Build: 'configs', Intelligence: 'ai', Govern: 'admin' }
export const NAV: { group: string; items: NavItem[] }[] = [
  { group: 'Overview', items: [
    { to: '/horizon', label: 'Horizon', icon: <Gauge /> },
    { to: '/workspace', label: 'My workspace', icon: <Home /> },
  ] },
  { group: 'Monitor', items: [
    { to: '/products', label: 'Data products', icon: <Boxes /> },
    { to: '/incidents', label: 'Incidents', icon: <Siren /> },
    { to: '/monitor/exceptions', label: 'Exception flow', icon: <Waypoints /> },
    { to: '/monitor/exports', label: 'File exports', icon: <CloudUpload /> },
    { to: '/monitor/volumes', label: 'Volume trending', icon: <Rows3 /> },
    { to: '/dq/trending', label: 'DQ trending', icon: <BarChart3 /> },
    { to: '/dq/load', label: 'Load trending detail', icon: <Gauge /> },
    { to: '/dq/insights', label: 'Run history and audit insights', icon: <Activity /> },
    { to: '/dashboard', label: 'Configuration overview', icon: <LayoutDashboard /> },
  ] },
  { group: 'Investigate', items: [
    { to: '/lineage', label: 'Lineage and impact', icon: <GitBranch /> },
    { to: '/dq/compare', label: 'Data comparison', icon: <GitCompareArrows /> },
    { to: '/investigate/sql', label: 'SQL analysis', icon: <Database /> },
    { to: '/studio/compare', label: 'Config comparison', icon: <Columns3 /> },
  ] },
  { group: 'Build', items: [
    { to: '/configs/eh', label: 'EH configurations', icon: <ShieldCheck /> },
    { to: '/configs/s3', label: 'S3 export', icon: <Cloud /> },
    { to: '/studio/pipeline', label: 'Pipeline builder', icon: <Workflow /> },
    { to: '/studio/multi-create', label: 'Multi-create', icon: <Layers /> },
    { to: '/studio/bulk-update', label: 'Bulk update', icon: <Wand2 /> },
    { to: '/studio/sql', label: 'Config SQL studio', icon: <Code2 /> },
    { to: '/studio/ai-generate', label: 'Generate with AI', icon: <Sparkles /> },
    { to: '/ai/reliability', label: 'Test and validate', icon: <TestTubes /> },
    { to: '/ai/s2tm', label: 'S2TM testing', icon: <FileSpreadsheet /> },
  ] },
  { group: 'Intelligence', items: [
    { to: '/intelligence/analyst', label: 'Analyst', icon: <Sparkles /> },
    { to: '/intelligence/skills', label: 'Skills', icon: <BookOpenCheck /> },
    { to: '/intelligence/reliability', label: 'Reliability map', icon: <Orbit /> },
    { to: '/intelligence/reports', label: 'Executive reports', icon: <FileBarChart /> },
  ] },
  { group: 'Govern', items: [
    { to: '/govern/approvals', label: 'Releases and approvals', icon: <ClipboardCheck /> },
    { to: '/govern/audit', label: 'Audit trail', icon: <ScrollText />, perm: 'audit' },
    { to: '/admin/audit', label: 'Studio audit log', icon: <BookOpenCheck />, perm: 'audit' },
    { to: '/admin/users', label: 'Users and roles', icon: <UserCog />, perm: 'admin' },
    { to: '/admin/registry', label: 'Field registry', icon: <ScanSearch /> },
    { to: '/admin/connections', label: 'Connections', icon: <Network /> },
    { to: '/govern/health', label: 'System health', icon: <HeartPulse /> },
    { to: '/govern/design', label: 'Design system', icon: <Boxes /> },
  ] },
]

function useTheme() {
  const [dark, setDark] = useState(() => document.documentElement.classList.contains('dark'))
  const toggle = () => {
    const next = !dark
    document.documentElement.classList.toggle('dark', next)
    store.set('rs_theme', next ? 'dark' : 'light')
    setDark(next)
  }
  return { dark, toggle }
}

function Sidebar({ collapsed, onToggle, onHelp }: { collapsed: boolean; onToggle: () => void; onHelp: () => void }) {
  const { user, roleIn } = useAuth()
  const { env } = useEnv()
  const role = roleIn(env)
  const items = (it: NavItem) => {
    if (it.perm === 'admin') return user?.role === 'ADMIN'
    if (it.perm === 'audit') return role === 'EDITOR' || role === 'ADMIN'
    return true
  }
  return (
    <aside data-testid="sidebar" className={cn('fixed inset-y-0 left-0 z-40 hidden flex-col border-r border-line bg-surface text-ink transition-[width] duration-200 lg:flex', collapsed ? 'w-[76px]' : 'w-[256px]')}>
      {/* behind every menu item: the aside is its own stacking context, so -z-10 sits above its background only */}
      <div className={cn('flex h-16 items-center border-b border-line', collapsed ? 'justify-center' : 'px-5')}>
        <SpectrumLogo compact={collapsed} />
      </div>
      <nav className="flex-1 overflow-y-auto px-3 py-4 scroll-thin" aria-label="Main">
        {NAV.map((g) => {
          const visible = g.items.filter(items)
          if (!visible.length) return null
          return (
            <div key={g.group} className="mb-5">
              {!collapsed && <div className="mb-1 px-3 text-[11px] font-medium uppercase tracking-wide text-ink-3">{g.group}</div>}
              <ul className="space-y-0.5">
                {visible.map((it) => (
                  <li key={it.to}>
                    <NavLink to={it.to} title={collapsed ? it.label : undefined} data-sfx-hover=""
                      className={({ isActive }) => cn('group relative isolate flex items-center gap-3 rounded-lg px-3 py-2 text-[13.5px] font-medium transition-colors',
                        collapsed && 'justify-center px-0',
                        isActive ? 'text-white' : 'text-ink-2 hover:bg-sunken hover:text-ink')}>
                      {({ isActive }) => (<>
                        {isActive && <motion.span layoutId="nav-active" aria-hidden className="absolute inset-0 -z-10 rounded-lg bg-brand-600 shadow-card" transition={{ type: 'spring', stiffness: 420, damping: 36 }} />}
                        <span className={cn('[&>svg]:h-[17px] [&>svg]:w-[17px]', isActive ? 'text-white' : 'text-ink-3 group-hover:text-ink')}>{it.icon}</span>
                        {!collapsed && it.label}
                      </>)}
                    </NavLink>
                  </li>
                ))}
              </ul>
            </div>
          )
        })}
      </nav>
      {!collapsed && (
        <div data-testid="sidebar-cta" className="on-dark mx-3 mb-3 rounded-2xl bg-[rgb(var(--hero))] p-5 text-white shadow-lift">
          <div className="grid h-9 w-9 place-items-center rounded-xl bg-brand-600"><Sparkles className="h-[18px] w-[18px]" /></div>
          <p className="mt-3 text-[14px] font-semibold">Ask the agent</p>
          <p className="mt-1 text-[12px] leading-snug text-white/70">Plans the work, runs guarded SQL, and returns charts and reports.</p>
          <NavLink to="/intelligence/analyst" className="mt-3 inline-flex h-9 items-center rounded-full bg-white px-4 text-[13px] font-semibold text-[rgb(var(--hero))] hover:bg-white/90">Open the agent</NavLink>
        </div>
      )}
            <button onClick={onHelp} data-testid="open-help" title="Help for this page (?)"
        className={cn('mx-3 mb-3 flex h-10 items-center gap-2.5 rounded-lg border border-line bg-surface text-[13.5px] font-medium text-ink-2 transition-colors hover:bg-sunken hover:text-ink cursor-pointer', collapsed ? 'justify-center px-0' : 'px-3')}>
        <CircleHelp className="h-[18px] w-[18px] text-brand-400" />{!collapsed && <><span className="flex-1 text-left">Help for this page</span><Kbd>?</Kbd></>}
      </button>
      <button onClick={onToggle} className="flex h-11 items-center justify-center gap-2 border-t border-line text-[12.5px] text-ink-3 hover:text-ink cursor-pointer" aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}>
        <ChevronsLeft className={cn('h-4 w-4 transition-transform', collapsed && 'rotate-180')} />{!collapsed && 'Collapse'}
      </button>
    </aside>
  )
}

export function EnvSwitcher() {
  const { env, envs, setEnv } = useEnv()
  const { open, setOpen, ref } = usePopover()
  const [busy, setBusy] = useState(false)
  const tone = envTone(env)
  return (
    <div ref={ref} className="relative">
      <button onClick={() => setOpen(!open)} data-testid="env-switcher" aria-haspopup="menu" aria-expanded={open}
        className={cn('flex h-9 items-center gap-2 rounded-full px-3 text-[13px] font-bold ring-1 ring-inset cursor-pointer', tone.chip)}>
        <span className={cn('h-2 w-2 rounded-full', tone.dot)} />{env || '…'}<ChevronDown className="h-3.5 w-3.5 opacity-70" />
      </button>
      {open && (
        <div role="menu" className="absolute right-0 z-50 mt-2 w-72 rounded-xl border border-line bg-raised p-1.5 shadow-lift animate-pop">
          <div className="px-2.5 pb-1.5 pt-1 text-[12px] text-ink-3">Environment for this session only</div>
          {Object.entries(envs).map(([name, info]) => (
            <button key={name} role="menuitem" disabled={!info.accessible || busy}
              onClick={async () => {
                if (name === env) return setOpen(false)
                setBusy(true)
                try { await setEnv(name); setOpen(false) } catch (e) { toast.error((e as Error).message) } finally { setBusy(false) }
              }}
              className={cn('flex w-full items-center gap-3 rounded-lg px-2.5 py-2 text-left disabled:cursor-not-allowed disabled:opacity-45 cursor-pointer', name === env ? 'bg-sunken' : 'hover:bg-sunken')}>
              <span className={cn('h-2.5 w-2.5 rounded-full', envTone(name).dot)} />
              <span className="flex-1">
                <span className="block text-[13.5px] font-semibold">{name} <span className="font-normal text-ink-3">{info.label}</span></span>
                <span className="block text-[12px] text-ink-3">{info.accessible ? `${info.connections.length} connection(s)` : 'No access - ask an admin'}</span>
              </span>
              {info.my_role && <Badge tone={info.my_role === 'ADMIN' ? 'navy' : info.my_role === 'EDITOR' ? 'brand' : 'neutral'}>{info.my_role.toLowerCase()}</Badge>}
            </button>
          ))}
        </div>
      )}
    </div>
  )
}

export function SessionChip() {
  const { expiresAt, renew } = useAuth()
  const [, setTick] = useState(0)
  const [busy, setBusy] = useState(false)
  useEffect(() => { const id = setInterval(() => setTick((t) => t + 1), 15000); return () => clearInterval(id) }, [])
  if (!expiresAt) return null
  const left = Math.max(0, expiresAt - Date.now())
  if (left > RENEW_WINDOW_MS) return null              // the timer appears only in the last 15 minutes
  const m = Math.max(1, Math.ceil(left / 60000))
  return (
    <span data-testid="session-chip" role="status" className="inline-flex items-center gap-1.5 rounded-full bg-warn/12 py-1 pl-2.5 pr-1 text-[12px] font-semibold text-warn">
      <Timer className="h-3.5 w-3.5" aria-hidden />Session ends in {m} min
      <button type="button" disabled={busy} onClick={() => { setBusy(true); void renew().then(() => toast.success('Session renewed')).catch((e) => toast.error((e as Error).message)).finally(() => setBusy(false)) }}
        className="ml-1 inline-flex min-h-[28px] items-center rounded-full bg-warn px-2.5 text-[12px] font-semibold text-white hover:brightness-110 cursor-pointer disabled:opacity-60" data-testid="session-renew">Renew</button>
    </span>
  )
}

function UserMenu() {
  const motionIsOff = useMotionOff()
  const { user, logout, roleIn } = useAuth()
  const { env } = useEnv()
  const nav = useNavigate()
  const { open, setOpen, ref } = usePopover()
  if (!user) return null
  const initials = (user.name || user.email).split(/[\s.@]+/).slice(0, 2).map((s) => s[0]?.toUpperCase()).join('')
  return (
    <div ref={ref} className="relative">
      <button onClick={() => setOpen(!open)} aria-label="Account menu" data-testid="user-menu"
        className="flex items-center gap-2 rounded-full py-1 pl-1 pr-2 hover:bg-sunken cursor-pointer">
        <span className="grid h-8 w-8 place-items-center rounded-full bg-gradient-to-br from-brand-500 to-brand-700 text-[12px] font-bold text-white">{initials}</span>
        <ChevronDown className="h-3.5 w-3.5 text-ink-3" />
      </button>
      {open && (
        <div className="absolute right-0 z-50 mt-2 w-64 rounded-xl border border-line bg-raised p-1.5 shadow-lift animate-pop" role="menu">
          <div className="px-3 py-2">
            <div className="truncate text-[14px] font-bold">{user.name}</div>
            <div className="truncate text-[12.5px] text-ink-3">{user.email}</div>
            <div className="mt-2 flex flex-wrap gap-1">
              <Badge tone="navy">{user.role.toLowerCase()}</Badge>
              <Badge tone="brand">{env}: {(roleIn(env) || 'no access').toLowerCase()}</Badge>
            </div>
          </div>
          <div className="my-1 h-px bg-line" />
          <button role="menuitem" data-testid="effects-toggle" onClick={() => { setEffects(!effectsEnabled()); setOpen(false) }} className="flex w-full items-center gap-2 rounded-lg px-3 py-2 text-[13.5px] hover:bg-sunken cursor-pointer"><Orbit className="h-4 w-4 text-ink-3" />{effectsEnabled() ? 'Turn 3D effects off' : 'Turn 3D effects on'}</button>
          <button role="menuitemcheckbox" aria-checked={!motionIsOff} data-testid="motion-menu-item" onClick={() => { setMotionMode(motionIsOff ? 'on' : 'off'); window.location.reload() }} className="flex w-full items-center gap-2 rounded-lg px-3 py-2 text-[13.5px] hover:bg-sunken cursor-pointer"><Activity className="h-4 w-4" aria-hidden />Motion: {motionIsOff ? 'Off' : 'On'}</button>
          <button role="menuitem" data-testid="clear-saved-data" title="Forget the text, results and workbooks this browser kept so you can pick up where you left off" onClick={() => { setOpen(false); clearSavedPageData(); toast.success('Saved page data cleared') }} className="flex w-full items-center gap-2 rounded-lg px-3 py-2 text-[13.5px] hover:bg-sunken cursor-pointer"><Eraser className="h-4 w-4 text-ink-3" />Clear saved page data</button>
          <button role="menuitem" onClick={() => { setOpen(false); nav('/change-password') }} className="flex w-full items-center gap-2 rounded-lg px-3 py-2 text-[13.5px] hover:bg-sunken cursor-pointer"><KeyRound className="h-4 w-4 text-ink-3" />Change password</button>
          <button role="menuitem" onClick={() => logout()} className="flex w-full items-center gap-2 rounded-lg px-3 py-2 text-[13.5px] text-bad hover:bg-bad/5 cursor-pointer"><LogOut className="h-4 w-4" />Sign out</button>
        </div>
      )}
    </div>
  )
}

type ConfigHit = { workflow_nm: string; mapping_nm: string; job_nm: string; framework: string; connection?: string }

function CommandPalette({ open, onClose }: { open: boolean; onClose: () => void }) {
  const nav = useNavigate()
  const [q, setQ] = useState('')
  const [hi, setHi] = useState(0)
  const { env } = useEnv()
  const { data } = useQuery({
    queryKey: ['studio-configs', env, 'all', 'palette'],
    queryFn: () => api<{ items: ConfigHit[] }>('/studio/configs', { query: { framework: 'all', lint: false } }),
    enabled: open, staleTime: 60_000,
  })
  useEffect(() => { if (open) { setQ(''); setHi(0) } }, [open])
  const pages = NAV.flatMap((g) => g.items.map((i) => ({ kind: 'page' as const, label: i.label, to: i.to, group: g.group })))
  const assets = useQuery({ queryKey: ['so-palette', env], enabled: open, staleTime: 60_000,
    queryFn: async () => {
      const [p, i] = await Promise.all([api<{ items: { id: string; name: string; target: string; status: string }[] }>('/so/products'), api<{ items: { incident_id: string; title: string; state: string }[] }>('/so/incidents')])
      return [...p.items.map((x) => ({ kind: 'page' as const, label: `${x.name} (${x.target})`, to: `/products/${x.id}`, group: `Product · ${x.status.toLowerCase()}` })),
        ...i.items.filter((x) => x.state !== 'CLOSED').map((x) => ({ kind: 'page' as const, label: `${x.incident_id} ${x.title}`, to: `/incidents/${x.incident_id}`, group: 'Incident' }))]
    } })
  const memory = [...favorites().map((f) => ({ kind: 'page' as const, label: f.label, to: f.to, group: 'Favorite' })), ...recents().map((r) => ({ kind: 'page' as const, label: r.label, to: r.to, group: 'Recent' }))]
  const actions = [
    { kind: 'page' as const, label: 'New exception-handling config', to: '/configs/eh/new', group: 'Create' },
    { kind: 'page' as const, label: 'New files-export config', to: '/configs/s3/new', group: 'Create' },
  ]
  const s = q.toLowerCase()
  const results = useMemo(() => {
    const p = [...(s ? [] : memory), ...(s ? (assets.data || []) : []), ...actions, ...pages].filter((x) => !s || x.label.toLowerCase().includes(s))
    const c = (data?.items || []).filter((x) => s && `${x.workflow_nm} ${x.mapping_nm} ${x.job_nm}`.toLowerCase().includes(s)).slice(0, 8)
      .map((x) => ({ kind: 'config' as const, label: x.mapping_nm, to: `/configs/${x.framework}/edit?w=${encodeURIComponent(x.workflow_nm)}&m=${encodeURIComponent(x.mapping_nm)}&j=${encodeURIComponent(x.job_nm)}${x.connection ? `&c=${x.connection}` : ''}`, group: x.job_nm }))
    return [...p, ...c].filter((x, k, arr) => arr.findIndex((y) => y.to === x.to) === k).slice(0, 16)   // products and incidents first, then configs
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [s, data, assets.data])
  const go = (to: string) => { onClose(); nav(to) }
  return (
    <Modal open={open} onClose={onClose} title="Jump to" size="md">
      <div className="-mx-2 -mt-2">
        <div className="flex items-center gap-2 rounded-xl border border-line px-3">
          <Search className="h-4 w-4 text-ink-3" />
          <input data-autofocus value={q} onChange={(e) => { setQ(e.target.value); setHi(0) }} placeholder="Search products, incidents, pages and configs…"
            aria-label="Search" className="h-11 w-full bg-transparent outline-none"
            onKeyDown={(e) => {
              if (e.key === 'ArrowDown') { e.preventDefault(); setHi((h) => Math.min(h + 1, results.length - 1)) }
              if (e.key === 'ArrowUp') { e.preventDefault(); setHi((h) => Math.max(h - 1, 0)) }
              if (e.key === 'Enter' && results[hi]) go(results[hi].to)
            }} />
        </div>
        <ul className="mt-2 max-h-[50vh] overflow-y-auto scroll-thin" role="listbox">
          {results.map((r, i) => (
            <li key={r.to + r.label} role="option" aria-selected={i === hi} onMouseEnter={() => setHi(i)} onClick={() => go(r.to)}
              className={cn('flex cursor-pointer items-center gap-3 rounded-lg px-3 py-2', i === hi && 'bg-sunken')}>
              {r.kind === 'config' ? <Database className="h-4 w-4 text-brand-600" /> : r.group === 'Create' ? <Plus className="h-4 w-4 text-ok" /> : <PanelsTopLeft className="h-4 w-4 text-ink-3" />}
              <span className={cn('flex-1 truncate text-[13.5px]', r.kind === 'config' && 'font-mono text-[12.5px]')}>{r.label}</span>
              <span className="truncate text-[12px] text-ink-3 max-w-[40%]">{r.group}</span>
            </li>
          ))}
          {!results.length && <li className="py-8 text-center text-[13px] text-ink-3">No matches for “{q}”</li>}
        </ul>
      </div>
    </Modal>
  )
}

function FreshnessChip() {
  const meta = useSoMeta()
  if (!meta.data) return null
  const t = new Date(meta.data.clock).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', timeZone: 'America/New_York', timeZoneName: 'short' })
  return (
    <span data-testid="freshness" title={`${meta.data.source}. ${meta.data.demo ? 'The demo clock starts at 10:45 New York time and runs in real time.' : ''}`}
      className={cn('hidden items-center gap-1.5 rounded-full px-2.5 py-1 text-[12px] font-semibold xl:inline-flex', meta.data.demo ? 'bg-warn/10 text-warn ring-1 ring-warn/30' : 'bg-sunken text-ink-3')}>
      {meta.data.demo ? 'DEMO data' : 'Live'} · {t}
    </span>
  )
}

export function Notifications() {
  const { env } = useEnv()
  const nav = useNavigate()
  const { open, setOpen, ref } = usePopover()
  const q = useQuery({ queryKey: ['so-notify', env], refetchInterval: 30_000, enabled: !!env,
    queryFn: async () => {
      const [i, a] = await Promise.all([api<{ items: { incident_id: string; title: string; severity: string; acknowledged_at: number | null; state: string }[] }>('/so/incidents'), api<{ items: { action_id: string; title: string; incident_id: string }[] }>('/so/approvals')])
      return { unack: i.items.filter((x) => !x.acknowledged_at && x.state !== 'CLOSED'), approvals: a.items }
    } })
  const n = (q.data?.unack.length || 0) + (q.data?.approvals.length || 0)
  return (
    <div ref={ref} className="relative">
      <button onClick={() => setOpen(!open)} aria-label={`Notifications: ${n}`} aria-expanded={open} data-testid="notifications" className="relative grid h-9 w-9 place-items-center rounded-lg text-ink-3 hover:bg-sunken hover:text-ink cursor-pointer">
        <Bell className="h-[18px] w-[18px]" />{n > 0 && <span className="absolute right-1 top-1 grid h-4 min-w-4 place-items-center rounded-full bg-bad px-1 text-[10px] font-bold text-white">{n}</span>}
      </button>
      {open && <div className="absolute right-0 z-50 mt-2 w-80 rounded-xl border border-line bg-raised p-1.5 text-ink shadow-lift animate-pop" role="menu">
        <div className="px-2.5 py-1.5 text-[12px] font-semibold text-ink-3">Needs you in {env}</div>
        {(q.data?.unack || []).map((x) => <button key={x.incident_id} role="menuitem" onClick={() => { setOpen(false); nav(`/incidents/${x.incident_id}`) }} className="block w-full rounded-lg px-2.5 py-2 text-left text-[13px] hover:bg-sunken cursor-pointer"><b className={x.severity === 'SEV1' ? 'text-bad' : 'text-warn'}>{x.severity}</b> {x.title}<div className="text-[11.5px] text-ink-3">not acknowledged</div></button>)}
        {(q.data?.approvals || []).map((x) => <button key={x.action_id} role="menuitem" onClick={() => { setOpen(false); nav(`/incidents/${x.incident_id}#actions`) }} className="block w-full rounded-lg px-2.5 py-2 text-left text-[13px] hover:bg-sunken cursor-pointer">{x.title}<div className="text-[11.5px] text-ink-3">waiting for approval</div></button>)}
        {!n && <div className="px-2.5 py-4 text-center text-[13px] text-ink-3">Nothing needs you right now.</div>}
      </div>}
    </div>
  )
}

function SoundToggle() {
  const [on, setOn] = useState(() => soundEnabled())
  useEffect(() => { const h = (e: Event) => setOn(!!(e as CustomEvent).detail); window.addEventListener('so-sound', h); return () => window.removeEventListener('so-sound', h) }, [])
  return (
    <button onClick={() => setSound(!on)} aria-pressed={on} data-testid="sound-toggle" data-sfx-silent
      aria-label={on ? 'Turn interface sound off' : 'Turn interface sound on'} title={on ? 'Sound on' : 'Sound off'}
      className="grid h-9 w-9 place-items-center rounded-lg text-ink-3 hover:bg-sunken hover:text-ink cursor-pointer">
      {on ? <Volume2 className="h-[18px] w-[18px] text-[#00D9FF]" /> : <VolumeX className="h-[18px] w-[18px]" />}
    </button>
  )
}

function useDensity() {
  const [compact, setCompact] = useState(() => store.get('so_density') === 'compact')
  useEffect(() => { document.documentElement.classList.toggle('density-compact', compact); store.set('so_density', compact ? 'compact' : 'comfortable') }, [compact])
  return { compact, toggle: () => setCompact((c) => !c) }
}

export function CopilotDrawer({ launcher = true, fullScreen = true }: { launcher?: boolean; fullScreen?: boolean } = {}) {
  const [open, setOpen] = useState(false)
  const [initial, setInitial] = useState<{ question?: string; autoSend?: boolean; nonce?: number }>({})
  const [ctx, setCtx] = useState<CopilotOpen['context']>()
  const loc = useLocation()
  const panel = useRef<HTMLElement>(null)
  useEffect(() => { panel.current?.toggleAttribute('inert', !open) }, [open])   // closed drawer: not focusable, not announced
  useEffect(() => {
    const h = (e: Event) => { const d = (e as CustomEvent<CopilotOpen>).detail || {}; setCtx(d.context); setInitial({ question: d.question, autoSend: d.autoSend, nonce: Date.now() }); setOpen(true) }
    const k = (e: KeyboardEvent) => { if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'j') { e.preventDefault(); setOpen((o) => !o) } if (e.key === 'Escape') setOpen(false) }
    window.addEventListener('so-copilot', h); window.addEventListener('keydown', k)
    return () => { window.removeEventListener('so-copilot', h); window.removeEventListener('keydown', k) }
  }, [])
  if (loc.pathname.startsWith('/intelligence/analyst')) return null
  return (<>
    {launcher && !open && <button onClick={() => { setCtx({ page: loc.pathname }); setInitial({}); setOpen(true) }} data-testid="open-copilot" aria-label="Ask the agent (Ctrl+J)"
      className="fixed bottom-4 right-4 z-40 flex items-center gap-2 rounded-full bg-brand-600 p-3 text-[13.5px] font-semibold text-white shadow-lift hover:brightness-110 cursor-pointer sm:bottom-5 sm:right-5 sm:px-4 sm:py-2.5">
      <Sparkles className="h-5 w-5 sm:h-4 sm:w-4" /><span className="hidden sm:inline">Ask the agent</span><span className="hidden sm:inline"><Kbd>Ctrl J</Kbd></span></button>}
    <aside ref={panel} aria-label="Analyst" aria-hidden={!open} className={cn('fixed inset-y-0 right-0 z-[70] flex w-full max-w-[480px] flex-col border-l border-line bg-raised text-ink shadow-[0_0_60px_-20px_rgb(3_14_30/.6)] transition-transform duration-200', open ? 'translate-x-0' : 'pointer-events-none translate-x-full')}>
      <div className="flex h-14 items-center gap-2 border-b border-line px-4"><Sparkles className="h-4 w-4 so-ai-mark" /><span className="font-bold">Analyst</span>
        {fullScreen ? <NavLink to="/intelligence/analyst" onClick={() => setOpen(false)} className="link ml-auto text-[12px]">Full screen</NavLink> : <span className="ml-auto" />}
        <button onClick={() => setOpen(false)} aria-label="Close Analyst" className="rounded-md p-1.5 text-ink-3 hover:bg-sunken cursor-pointer"><X className="h-4 w-4" /></button></div>
      <div className="min-h-0 flex-1">{open && <CopilotPanel context={ctx} initial={initial} compact />}</div>
    </aside>
  </>)
}

/** A thin bar across the top whenever anything is loading or saving (background refreshes excluded). */
export function TopProgress() {
  const fetching = useIsFetching({ predicate: (q) => !(q.options as { refetchInterval?: unknown }).refetchInterval })
  const saving = useIsMutating()
  const busy = fetching + saving > 0
  const [on, setOn] = useState(false)
  useEffect(() => {
    const t = setTimeout(() => setOn(busy), busy ? 120 : 350)
    return () => clearTimeout(t)
  }, [busy])
  return (
    <div className={cn('pointer-events-none fixed inset-x-0 top-0 z-[100] h-[3px] overflow-hidden transition-opacity duration-300', on ? 'opacity-100' : 'opacity-0')}
      role="progressbar" aria-hidden={!on} aria-label="Loading" data-testid={on ? 'top-progress' : undefined}>
      <div className="h-full w-full origin-left animate-[top-progress_1.4s_cubic-bezier(.4,0,.2,1)_infinite] bg-gradient-to-r from-transparent via-[#38BDF8] to-transparent" />
    </div>
  )
}

/** The dark band at the top of every page; it reaches just past the page title so the first cards sit half on it. */
function Stage({ height }: { height: number }) {
  const { pathname } = useLocation()
  const a = ACCENTS[accentFor(pathname)]
  return (
    <div aria-hidden className="stage pointer-events-none absolute inset-x-0 top-0 overflow-hidden" data-testid="stage"
      style={{ height, ['--a1' as string]: a.from, ['--a2' as string]: a.to }}>
      <NavStars className="absolute inset-0 h-full w-full opacity-25" />
    </div>
  )
}

export function AppShell() {
  const collapsed = useUi((u) => u.collapsed)
  const setCollapsed = (v: boolean) => useUi.getState().setCollapsed(v)
  useEffect(() => { const f = () => useUi.getState().fit(window.innerWidth); f(); window.addEventListener('resize', f); return () => window.removeEventListener('resize', f) }, [])
  const [palette, setPalette] = useState(false)
  const [help, setHelp] = useState(false)
  const openHelp = useCallback(() => setHelp(true), [])
  useHelpShortcut(openHelp)
  const [mobileNav, setMobileNav] = useState(false)
  const { dark, toggle } = useTheme()
  const density = useDensity()
  const { user } = useAuth()
  const loc = useLocation()
  useEffect(() => {
    const h = (e: KeyboardEvent) => { if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); setPalette(true) } }
    window.addEventListener('keydown', h)
    return () => window.removeEventListener('keydown', h)
  }, [])
  useEffect(() => setMobileNav(false), [loc.pathname])
  // the band ends 88px below the page title (or at 264px on pages without one)
  const col = useRef<HTMLDivElement>(null)
  const [stageH, setStageH] = useState(264)
  useLayoutEffect(() => {
    const measure = () => {
      const h = col.current?.querySelector('[data-testid="page-header"]')?.getBoundingClientRect()
      const top = col.current?.getBoundingClientRect().top ?? 0
      setStageH(h ? Math.round(h.bottom - top + 88) : 264)
    }
    measure()
    const ro = new ResizeObserver(measure)
    if (col.current) ro.observe(col.current)
    window.addEventListener('resize', measure)
    const t = setTimeout(measure, 400)
    return () => { ro.disconnect(); window.removeEventListener('resize', measure); clearTimeout(t) }
  }, [loc.pathname])
  const [scrolled, setScrolled] = useState(false)
  useEffect(() => {
    const h = () => setScrolled(window.scrollY > 8)
    h(); window.addEventListener('scroll', h, { passive: true })
    return () => window.removeEventListener('scroll', h)
  }, [])
  return (
    <div className="min-h-screen" style={{ ['--sb' as string]: collapsed ? '76px' : '256px' }}>
      <Sidebar collapsed={collapsed} onHelp={openHelp} onToggle={() => { setCollapsed(!collapsed); store.set('rs_sidebar', collapsed ? '0' : '1') }} />
      <HelpDrawer open={help} onClose={() => setHelp(false)} />
      {mobileNav && (
        <div className="fixed inset-0 z-50 lg:hidden">
          <div className="absolute inset-0 bg-navy-950/50" onClick={() => setMobileNav(false)} />
          <div className="absolute inset-y-0 left-0 w-[256px] [&>aside]:flex [&>aside]:relative"><Sidebar collapsed={false} onHelp={() => { setMobileNav(false); openHelp() }} onToggle={() => setMobileNav(false)} /></div>
        </div>
      )}
      <TopProgress />
      <div ref={col} className={cn('relative isolate transition-[padding] duration-200', collapsed ? 'lg:pl-[76px]' : 'lg:pl-[256px]')}>
        <Stage height={stageH} />
        <header className={cn('on-dark sticky top-0 z-30 flex h-16 items-center gap-3 border-b px-4 text-ink transition-[background-color,box-shadow,border-color] duration-200 sm:px-6',
          scrolled ? 'border-white/10 bg-[#061a36]/85 shadow-[0_8px_30px_-16px_rgb(3_14_30/.8)] backdrop-blur-xl' : 'border-transparent bg-transparent')}>
          <button className="rounded-lg p-2 hover:bg-sunken lg:hidden cursor-pointer" aria-label="Open navigation" onClick={() => setMobileNav(true)}><Menu className="h-5 w-5" /></button>
          <button onClick={() => setPalette(true)} data-testid="open-palette"
            aria-label="Search products, incidents, configs and pages"
            className="flex h-9 w-9 shrink-0 items-center justify-center gap-2 rounded-xl border border-white/20 bg-white/[0.07] text-[13px] text-ink-2 backdrop-blur transition-colors hover:border-white/40 hover:bg-white/[0.12] cursor-pointer sm:w-full sm:min-w-0 sm:max-w-md sm:shrink sm:justify-start sm:px-3">
            <Search className="h-4 w-4 shrink-0" /><span className="hidden flex-1 text-left truncate sm:block">Search products, incidents, configs…</span>
            <span className="hidden gap-1 sm:flex"><Kbd><Command className="h-3 w-3" /></Kbd><Kbd>K</Kbd></span>
          </button>
          <div className="ml-auto flex shrink-0 items-center gap-1 sm:gap-2">
            {GLEAN_ENABLED && <BridgeStatus />}
            <FreshnessChip />
            <RunningJobMarker />
            <SessionChip />
            <EnvSwitcher />
            <Notifications />
            <SoundToggle />
            <button onClick={density.toggle} className="hidden h-9 w-9 place-items-center rounded-lg text-ink-3 hover:bg-sunken hover:text-ink cursor-pointer lg:grid" aria-label={density.compact ? 'Use comfortable density' : 'Use compact density'} aria-pressed={density.compact} title="Density">
              <Rows3 className="h-[18px] w-[18px]" />
            </button>
            <button onClick={toggle} className="grid h-9 w-9 place-items-center rounded-lg text-ink-3 hover:bg-sunken hover:text-ink cursor-pointer" aria-label={dark ? 'Switch to light theme' : 'Switch to dark theme'}>
              {dark ? <Sun className="h-[18px] w-[18px]" /> : <Moon className="h-[18px] w-[18px]" />}
            </button>
            <UserMenu />
          </div>
        </header>
        {GLEAN_ENABLED && <BridgeNotice />}
        {user?.legacy && (
          <div className="border-b border-warn/30 bg-warn/10 px-6 py-2 text-[13px] text-warn">
            You signed in with email only, so access is read-only. Ask an administrator for an activation link to set a password.
          </div>
        )}
        <main className="relative mx-auto w-full max-w-[1480px] px-4 py-6 sm:px-6 lg:px-8">
          <motion.div key={loc.pathname} initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.3, ease: EASE_OUT }}><Outlet /></motion.div>
        </main>
      </div>
      <CommandPalette open={palette} onClose={() => setPalette(false)} />
      {GLEAN_ENABLED && <GleanChat key={user?.email} />}
      <CopilotDrawer />
    </div>
  )
}

export function PageHeader({ title, description, actions, crumbs }: { title: ReactNode; description?: ReactNode; actions?: ReactNode; crumbs?: ReactNode }) {
  const { pathname } = useLocation()
  const a = ACCENTS[accentFor(pathname)]
  const item = NAV.flatMap((g) => g.items).filter((i) => pathname.startsWith(i.to)).sort((x, y) => y.to.length - x.to.length)[0]
  return (
    <div className="on-dark relative mb-6 pt-1 text-ink" data-testid="page-header">
      <div className="relative flex flex-wrap items-center justify-between gap-4">
        <div className="flex min-w-0 items-start gap-4">
          {item && <span className="hidden h-12 w-12 shrink-0 place-items-center rounded-2xl text-white shadow-[0_10px_30px_-10px_rgb(0_0_0/.7)] ring-1 ring-white/20 sm:grid [&>svg]:h-6 [&>svg]:w-6" style={{ background: `linear-gradient(135deg, ${a.from}, ${a.to})` }}>{item.icon}</span>}
          <div className="min-w-0">
            {crumbs && <div className="mb-0.5 text-[12.5px] text-ink-3">{crumbs}</div>}
            <h1 className="text-[26px] font-extrabold leading-tight tracking-[-0.025em] text-white [text-shadow:0_2px_18px_rgb(3_14_30/.55)]">{title}</h1>
            {description && <p className="mt-1.5 max-w-3xl text-[13.5px] text-ink-2">{description}</p>}
          </div>
        </div>
        {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
      </div>
    </div>
  )
}
