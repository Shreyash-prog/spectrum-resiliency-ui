// Inside a workspace. Calm, neutral canvas (no decorative background) so data stands out; the card's colour is the
// workspace's identity: the area badge, the active-tab dot, focus rings, links and the hero card all take it.
// Floating top bar with the area's pages as pills (the active pill slides between them), a slim rail with the way back.
// The only way to another workspace is back to the cards.
import { AgentModeControls } from '@/features/so/agentPrefs'
import '@fontsource-variable/geist'
import './area.css'
import './spectrum.css'
import { useEffect, useLayoutEffect, useMemo, useRef, useState, type CSSProperties } from 'react'
import { Link, NavLink, Outlet, useLocation, useNavigate } from 'react-router-dom'
import { motion } from 'framer-motion'
import { ArrowLeft } from 'lucide-react'
import { useAuth } from '@/lib/auth'
import { EmptyState } from '@/components/ui/core'
import { RunningJobMarker } from '@/components/layout/RunningJobMarker'
import { CopilotDrawer, EnvSwitcher, SessionChip, TopProgress } from '@/components/layout/Shell'
import { areaFor, sectionFor, tabSections } from './areas'
import { Icon } from './icons'
import { SoundSwitch, ThemeSwitch, usePaletteFor } from './controls'
import { sfx, wireSfx } from './sfx'
import { coverFrom, HERO_SEL, morphCoverTo, pageIn, pageOut } from './motion'
import { Header, AreaUserMenu } from './WorkspacesPage'

function tones(_c: string, _c2: string, _c3: string): CSSProperties {
  // One accent across the product: the active palette's accent family. Workspaces keep their card art on the cards page, but inside a page colour only
  // ever means "interactive" or "status". The values are the palette tokens themselves, so changing the palette changes every use at once.
  return { '--c': 'var(--brand-500)', '--c2': 'var(--brand-400)', '--c3': 'var(--brand-600)' } as CSSProperties
}

import { useEnv } from '@/lib/env'
import { trackUx, useLiveStatus } from '@/features/so/hooks'
import { motionOff } from '@/lib/motionPref'

export function AreaShell() {
  const { pathname } = useLocation()
  const { user } = useAuth()
  const nav = useNavigate()
  const area = areaFor(pathname)
  const section = area ? sectionFor(area, pathname) : undefined
  const { env } = useEnv()
  useLiveStatus(area?.id === 'health' ? env : undefined)           // Pipeline Health pages refresh when the server pushes a change
  const root = useRef<HTMLDivElement>(null)
  const stage = useRef<HTMLElement>(null)
  const switching = useRef(false)
  const [pending, setPending] = useState<string | null>(null)   // the tab being moved to: its pill glides at the click, not after
  const reduce = useMemo(() => motionOff(), [])

  usePaletteFor(area?.id)
  useEffect(() => { if (area) trackUx('page_view', pathname) }, [area?.id, pathname])
  useEffect(() => { if (area) document.title = `${section?.label || area.title} · ${area.title} · Spectrum` }, [area, section])
  useEffect(() => (root.current ? wireSfx(root.current, '.ar-tabs a, .ar-crumb a, .sp-thm, .ar-back') : undefined), [])
  useEffect(() => { if (window.scrollY > 0) window.scrollTo({ top: 0 }) }, [pathname])
  // each page builds in layers (hero, then its parts, then blocks as they scroll into view); see motion.ts
  useLayoutEffect(() => {
    switching.current = false; setPending(null)
    const pg = stage.current?.querySelector<HTMLElement>('.ar-page'); return pg ? pageIn(pg) : undefined
  }, [pathname])
  // keep the active tab in view when the section names are wider than the bar
  useEffect(() => {
    // only when the tab bar is wider than its box (reading the sizes is cheap here: the bar was laid out with the header); never smooth during the page's own entrance
    const tabs = root.current?.querySelector<HTMLElement>('.ar-tabs ul') || root.current?.querySelector<HTMLElement>('.ar-tabs')
    if (!tabs || tabs.scrollWidth <= tabs.clientWidth + 2) return
    root.current?.querySelector<HTMLElement>('.ar-tabs a.on')?.scrollIntoView({ block: 'nearest', inline: 'center', behavior: 'auto' })
  }, [pathname])

  // When the section names do not fit beside the rest of the top bar (the Configurator has nine), the bar moves to its own row under it instead of being cut
  // off at the edge ("Co"). It is measured with the bar in its inline place, so the choice cannot flip back and forth.
  useLayoutEffect(() => {
    const nav = root.current?.querySelector<HTMLElement>('.ar-tabs'), ul = nav?.querySelector<HTMLElement>('ul')
    if (!nav || !ul) return
    const fit = () => { nav.removeAttribute('data-own-row'); if (ul.scrollWidth > ul.clientWidth + 2) nav.setAttribute('data-own-row', '1') }
    fit()
    const ro = new ResizeObserver(fit); ro.observe(document.body)
    return () => ro.disconnect()
  }, [area?.id, pathname])

  // routes outside every area (legacy redirects, not-found) still resolve: redirects run, unknown pages get a plain frame
  if (!area) return (
    <div className="ar-root" data-testid="area-none" style={tones('0 123 255', '90 180 255', '6 74 170')}>
      <Header><div className="ws-right"><ThemeSwitch /><SoundSwitch /><AreaUserMenu /></div></Header>
      <div className="ar-shell ar-shell-plain"><main className="ar-stage"><Outlet /></main></div>
    </div>
  )
  const allowed = !area.admin || user?.role === 'ADMIN'
  // Moving to another page of this workspace: the current page fades and lifts away (0.2 s, GPU only), then the next
  // page builds in (motion.ts). The section sound plays as the tab pill starts to move, so sound and motion agree.
  const go = (e: React.MouseEvent, to: string) => {
    if (e.metaKey || e.ctrlKey || e.shiftKey || e.button !== 0 || to === pathname) return
    e.preventDefault()
    if (switching.current) return
    if (reduce || !stage.current) { sfx.section(); nav(to); return }
    switching.current = true
    sfx.section()                                       // the pill starts gliding now, with the sound
    setPending(to)
    pageOut(stage.current.querySelector<HTMLElement>('.ar-page')).then(() => nav(to))
  }
  const back = (e: React.MouseEvent) => {
    e.preventDefault(); sfx.back()
    if (reduce || !stage.current) return nav('/')
    // shared element in reverse: the hero becomes its card again on the cards page (already dealt, no replay)
    const hero = stage.current.querySelector(HERO_SEL.replace(/\.ar-stage /g, ''))
    if (hero) {
      const { cover, radius } = coverFrom(hero, getComputedStyle(hero).backgroundImage || `rgb(${area.c})`)
      ;(window as unknown as { __soReturnTo?: string }).__soReturnTo = area.id
      stage.current.classList.add('ar-leave')
      setTimeout(() => { nav('/'); morphCoverTo(cover, () => document.querySelector(`[data-testid="card-${area.id}"] .face.front, [data-testid="card-${area.id}"] .face`), radius) }, 140)
      return
    }
    stage.current.classList.add('ar-leave'); setTimeout(() => nav('/'), 200)
  }

  return (
    <div ref={root} className="ar-root" data-area={area.id} data-testid="area-shell" style={tones(area.c, area.c2, area.c3)}>
      <TopProgress />
      <Header>
        <nav className="ar-crumb" aria-label="Breadcrumb">
          <a href="/" onClick={back} data-sfx-off data-testid="crumb-workspaces">Workspaces</a><span className="sl" aria-hidden="true">/</span>
          <span className="sw" aria-hidden="true" /><span aria-current="page">{area.title}</span>
        </nav>
        <nav className="ar-tabs" aria-label={`${area.title} sections`} data-testid="area-rail" style={tabSections(area).length < 2 ? { visibility: 'hidden' } : undefined} aria-hidden={tabSections(area).length < 2 ? true : undefined}>
          <ul>
            {tabSections(area).map((s) => {
              const on = (pending || section?.to) === s.to
              return (
                <li key={s.to}>
                  <NavLink to={s.to} data-sfx-off onClick={(e) => go(e, s.to)} className={() => (on ? 'on' : '')} aria-current={on ? 'page' : undefined}>
                    {on && <motion.span layoutId={`ar-pill-${area.id}`} className="pill" transition={reduce ? { duration: 0 } : { type: 'spring', stiffness: 520, damping: 46, mass: 1 }} />}
                    <span className="lbl">{s.label}</span>
                  </NavLink>
                </li>
              )
            })}
          </ul>
        </nav>
        <div className="ws-right">
          <RunningJobMarker />
          <SessionChip />
          <EnvSwitcher />
          <ThemeSwitch />
          <SoundSwitch />
          <AreaUserMenu />
        </div>
      </Header>
      {user?.legacy && <div className="ar-legacy">You signed in with email only, so access is read-only. Ask an administrator for an activation link to set a password.</div>}
      <div className="ar-shell">
        <aside className="ar-rail" aria-label="Workspace">
          <a href="/" className="ar-back" onClick={back} data-sfx-off data-testid="back-to-cards" title="All workspaces"><ArrowLeft className="h-[18px] w-[18px]" aria-hidden="true" /><span className="ar-lbl">All workspaces</span></a>
          <div className="ar-badge" data-testid="area-hero" title={`${area.title} · ${area.sub}`}><Icon name={area.icon} /><span className="ar-lbl ar-lbl-title"><b>{area.title}</b><i>{area.sub}</i></span><span className="sr-only">{area.title}, {area.sub}</span></div>
          <span className="ar-rail-sep" aria-hidden="true" />
          {area.sections.filter((s) => !s.hidden).map((s) => (
            <NavLink key={s.to} to={s.to} data-sfx-off onClick={(e) => go(e, s.to)} className={() => (section?.to === s.to ? 'ar-ico on' : 'ar-ico')} title={s.label} aria-label={s.label} tabIndex={-1}>
              <Icon name={s.icon} className="h-[18px] w-[18px]" /><span className="ar-lbl">{s.label}</span>
            </NavLink>
          ))}
          {area.id === 'agent' && <><span className="ar-rail-sep" aria-hidden="true" /><AgentModeControls /></>}
          {area.id !== 'agent' && (        /* inside the Analyst workspace the same shortcut would repeat the "Ask the agent" item above it */
            <div className="ar-cta on-dark" data-testid="sidebar-cta">
              <p>Ask the agent</p><span>Plans the work, runs guarded SQL, returns charts and reports.</span>
              <Link to="/intelligence/analyst" data-sfx-off>Open the agent</Link>
            </div>)}
        </aside>
        <main ref={stage} className="ar-stage" data-testid="area-stage">
          <div className="ar-title">
            <span className="ar-kicker"><span className="dot" aria-hidden="true" />{area.title}</span>
          </div>
          {allowed
            ? <div key={pathname} className="ar-page"><Outlet /></div>
            : <EmptyState title="Administrators only" body="The Control Room is available to administrators. Ask an administrator if you need access." action={<Link to="/" className="link">Back to all workspaces</Link>} />}
        </main>
      </div>
      {/* the Analyst opens beside the page only from in-context actions such as "Ask why"; no cross-area launcher */}
      <CopilotDrawer launcher={false} fullScreen={area.id === 'agent'} />
    </div>
  )
}
