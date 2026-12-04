// The page after sign-in: six workspace cards over the supplied light/dark background loops. Each card flips to explain its area
// and opens it. Control Room appears only for administrators. Card backs show real counts from the
// command-center API (or no number at all), never invented ones.
import '@fontsource-variable/geist'
import './workspaces.css'
import './cardsCarousel.css'
import './spectrum.css'
import { useEffect, useLayoutEffect, useMemo, useRef, useState, type CSSProperties } from 'react'
import { useNavigate } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { Activity, ChevronLeft, ChevronRight, Eraser, KeyRound, LogOut } from 'lucide-react'
import { toast } from 'sonner'
import { clearSavedPageData } from '@/lib/savedData'
import { useAuth } from '@/lib/auth'
import { useEnv } from '@/lib/env'
import { api } from '@/lib/api'
import { EnvSwitcher } from '@/components/layout/Shell'
import { AREAS, type Area } from './areas'
import { ART } from './art'
import { AVATARS, avatarSVG } from './avatars'
import { Icon } from './icons'
import '@fontsource-variable/plus-jakarta-sans'
import { CardsBackdrop } from './CardsBackdrop'
import { SoundSwitch, ThemeSwitch, usePaletteFor } from './controls'
import { sfx, wireSfx } from './sfx'
import { attachCardSpring } from './cardSpring'
import { attachCarousel, type CarouselApi } from './cardsCarousel'
import { cardHandoff, coverFrom, HERO_SEL, morphCoverTo, invalidateCoverWarm, warmCover, whenRevealed } from './motion'
import { SpectrumMark } from './SignInPage'
import { motionOff, setMotionMode, useMotionOff } from '@/lib/motionPref'

type CC = { demo?: boolean; severity: Record<string, number>; incidents: { open: number }; approvals_pending: number; exports: { status: string }[]; dq: { spike?: boolean }[]; slo: { pct: number | null } }

function liveLine(a: Area, cc?: CC): string | null {
  if (!cc) return null
  const n = (v: number, one: string, many: string) => `${v} ${v === 1 ? one : many}`
  switch (a.id) {
    case 'config': return 'Dry-run before every change'
    case 'dq': return `${n(cc.dq.filter((d) => d.spike).length, 'error spike', 'error spikes')} today`
    case 'health': return `${n((cc.severity.critical || 0) + (cc.severity.warning || 0), 'product needs', 'products need')} attention · ${cc.incidents.open} open incident${cc.incidents.open === 1 ? '' : 's'}`
    case 'ctrl': return 'Every change is audited'
    case 'agent': return 'Claude only when needed'
    case 'rel': return 'Run tests on demand'
  }
}

function useGuide() {
  const id = (() => { try { return localStorage.getItem('so_guide') } catch { return null } })()
  return AVATARS.find((a: { id: string }) => a.id === id) || AVATARS[0]
}

export function AreaUserMenu() {
  const motionIsOff = useMotionOff()
  const { user, logout, roleIn } = useAuth()
  const { env } = useEnv()
  const nav = useNavigate()
  const guide = useGuide()
  const [open, setOpen] = useState(false)
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const h = (e: PointerEvent) => { if (!ref.current?.contains(e.target as Node)) setOpen(false) }
    const k = (e: KeyboardEvent) => { if (e.key === 'Escape') setOpen(false) }
    addEventListener('pointerdown', h); addEventListener('keydown', k)
    return () => { removeEventListener('pointerdown', h); removeEventListener('keydown', k) }
  }, [])
  if (!user) return null
  return (
    <div ref={ref} style={{ position: 'relative' }}>
      <button type="button" className="ws-user" data-testid="user-menu" aria-haspopup="menu" aria-expanded={open} onClick={() => setOpen(!open)}>
        <span className="uface" dangerouslySetInnerHTML={{ __html: avatarSVG(guide, 'me', { thumb: true }) }} />
        <span className="who">{user.name || user.email}<small>{user.role === 'ADMIN' ? 'Administrator' : user.role === 'EDITOR' ? 'Editor' : 'Viewer'}</small></span>
      </button>
      {open && (
        <div className="ws-menu" role="menu">
          <div className="hd"><b>{user.name}</b><small>{user.email}</small><div><span className="pill">{user.role.toLowerCase()}</span><span className="pill">{env}: {(roleIn(env) || 'no access').toLowerCase()}</span></div></div>
          <button role="menuitemcheckbox" aria-checked={!motionIsOff} data-testid="motion-menu-item" title="Motion plays the background and animations. Off shows a still background." onClick={() => { setMotionMode(motionIsOff ? 'on' : 'off'); window.location.reload() }}><Activity />Motion: {motionIsOff ? 'Off' : 'On'}</button>
          <button role="menuitem" data-testid="clear-saved-data" title="Forget the text, results and workbooks this browser kept so you can pick up where you left off" onClick={() => { setOpen(false); clearSavedPageData(); toast.success('Saved page data cleared') }}><Eraser />Clear saved page data</button>
          <button role="menuitem" onClick={() => { setOpen(false); nav('/change-password') }}><KeyRound />Change password</button>
          <button role="menuitem" className="danger" onClick={() => logout()}><LogOut />Sign out</button>
        </div>
      )}
    </div>
  )
}

export function Header({ subtitle = 'Resiliency UI', children }: { subtitle?: string; children?: React.ReactNode }) {
  const nav = useNavigate()
  return (
    <header className="ws-top">
      <a className="ws-brand" href="/" onClick={(e) => { e.preventDefault(); nav('/') }} aria-label="Spectrum, all workspaces">
        <SpectrumMark id="wsm" />
        <span><b>Spectrum</b><i>{subtitle}</i></span>
      </a>
      {children}
    </header>
  )
}

export function WorkspacesPage() {
  usePaletteFor()
  const { user } = useAuth()
  const { env } = useEnv()
  const nav = useNavigate()
  const reduce = useMemo(() => motionOff(), [])
  const deck = useRef<HTMLDivElement>(null)
  const cards = AREAS.filter((a) => !a.admin || user?.role === 'ADMIN')
  const returning = useMemo(() => { const w = window as unknown as { __soReturnTo?: string }; const id = w.__soReturnTo; w.__soReturnTo = undefined; return id || null }, [])
  const [dealt, setDealt] = useState(() => (returning ? 99 : 0))
  // the cards are a carousel (the same carousel with Motion Off, without springs or drift): `active` is the centred card
  const [active, setActive] = useState(() => Math.max(0, cards.findIndex((c) => c.id === returning)))
  const car = useRef<CarouselApi | null>(null)
  // The live counts sit on the card backs, so they are fetched once the deal is over: the answer re-renders every card, and
  // doing that in the middle of the entrance was a visible hitch.
  const settled = dealt >= cards.length
  const [calm, setCalm] = useState(false)
  useEffect(() => { if (!settled) return; const t = window.setTimeout(() => setCalm(true), reduce ? 0 : 500); return () => clearTimeout(t) }, [settled, reduce])
  const cc = useQuery({ queryKey: ['so-cc-cards', env], enabled: !!env && calm, queryFn: () => api<CC>('/so/command-center') })
  useLayoutEffect(() => {
    if (!deck.current) return
    car.current = attachCarousel(deck.current, { reduce, start: active, onActive: setActive, onMove: invalidateCoverWarm })
    return () => { car.current?.destroy(); car.current = null }
    // mount once per set of cards
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [cards.length, reduce])
  const announce = `Workspace ${active + 1} of ${cards.length}: ${cards[active]?.title ?? ''}`

  useEffect(() => { document.title = 'Workspaces · Spectrum Resiliency UI' }, [])
  useEffect(() => {
    if (reduce || returning) { setDealt(cards.length); return }
    // the deal starts as the page becomes visible (after the sign-in cover lifts), so the whole deal is seen
    let ids: number[] = [], live = true
    whenRevealed().then(() => { if (live) ids = cards.map((_, i) => window.setTimeout(() => { setDealt(i + 1); sfx.deal(i) }, 90 + i * 60)) })
    return () => { live = false; ids.forEach(clearTimeout) }
  }, [cards.length, reduce])
  useEffect(() => (deck.current ? wireSfx(deck.current, '.open') : undefined), [])
  // tilt, lift, flip and the deal turn run on springs (cardSpring.ts); the flip sound starts with the turn
  useEffect(() => {
    const slots = Array.from(deck.current?.querySelectorAll<HTMLElement>('.ws-slot') || [])
    let off: (() => void)[] = [], live = true
    whenRevealed().then(() => { if (live) off = slots.map((el, i) => attachCardSpring(el, { reduce, faceUp: !!returning, dealDelay: returning ? 0 : 90 + i * 60, onFlip: (toBack) => (toBack ? sfx.flip() : sfx.flipBack()) })) })
    return () => { live = false; off.forEach((f) => f()) }
  }, [cards.length, reduce])

  // Opening a workspace (shared element): a cover in the card's colours sits exactly on the card, the workspace mounts
  // beneath it, and the cover morphs onto the workspace's hero (340 ms) and dissolves into it (180 ms) while the page's
  // text and blocks rise in. Clip-path and opacity only.
  const open = (a: Area, slot: HTMLElement) => {
    // already opening: a second click must not start a second cover. A cover older than 1.2 s is a leftover (a slow machine, a missed animation end): clear it instead of ignoring the click
    const covers = [...document.querySelectorAll<HTMLElement>('.so-cover')]
    for (const c of covers) if (Date.now() - Number(c.dataset.at || 0) > 1200) c.remove()
    if (document.querySelector('.so-cover')) return
    const face = slot.querySelector('.face') || slot
    sfx.open()
    if (reduce) { nav((a.sections.find((s) => !s.hidden) || a.sections[0]).to); return }
    const { cover, radius } = coverFrom(face, `linear-gradient(120deg, rgb(${a.c3}), rgb(${a.c}) 70%, rgb(${a.c2}))`)
    cardHandoff()
    // the cover is painted first, then the workspace mounts beneath it: mounting a whole page is a long task, and run inside the click
    // it delayed the cover's first frame (the card seemed to freeze); this way the stall happens while the cover is already on screen
    const to = (a.sections.find((s) => !s.hidden) || a.sections[0]).to
    let went = false; const go = () => { if (!went) { went = true; nav(to) } }
    requestAnimationFrame(() => window.setTimeout(go, 0)); window.setTimeout(go, 120)   // a slow or throttled browser may not run the frame callback: the timer opens the workspace anyway
    morphCoverTo(cover, () => document.querySelector(HERO_SEL), radius)
  }



  return (
    <div className="ws-root" data-testid="workspaces">
      <div className="amb" aria-hidden="true">
        <CardsBackdrop />
      </div>
      <Header>
        <div className="ws-right">
          {cc.data?.demo && <span className="ws-chip">DEMO · synthetic data</span>}
          <EnvSwitcher />
          <ThemeSwitch />
          
          <SoundSwitch />
          <AreaUserMenu />
        </div>
      </Header>
      <main className="ws-main">
        <h1 className="sr-only">Choose a workspace</h1>
        <header className="ws-intro" data-testid="ws-intro"><div className="ws-bubble"><p className="ws-eyebrow">Spectrum workspaces</p><p className="ws-lead">Choose where to work. Each card shows what needs you right now.</p></div></header>
        <section className="ws-stage" aria-roledescription="carousel" aria-label="Workspaces">
        <div ref={deck} className="ws-deck carousel" role="list" style={{ '--n': cards.length } as CSSProperties}>
          {cards.map((a, i) => {
            const live = liveLine(a, cc.data)
            return (
              <div key={a.id} role="listitem" tabIndex={i === active ? 0 : -1} data-testid={`card-${a.id}`} aria-roledescription="slide" aria-label={`${i + 1} of ${cards.length}: ${a.title}. ${a.blurb}`}
                className={`ws-slot ${i < dealt ? 'in' : ''}${returning ? ' instant' : ''}`} style={{ '--c': a.c, '--c2': a.c2, '--c3': a.c3 } as CSSProperties}
                onClick={(e) => {
                  if ((e.target as HTMLElement).closest('button')) return
                  if (i !== active) { car.current?.go(i); sfx.flip(); return }      // a side card: bring it forward first
                  if (matchMedia('(hover: none)').matches) { e.currentTarget.classList.toggle('flipped'); sfx.flip(); return }
                  open(a, e.currentTarget)                                          // a mouse click on the centred card opens it (no need to catch the small button on its back)
                }}
                onPointerEnter={(e) => { if (i === active && !e.currentTarget.style.willChange) warmCover(e.currentTarget.querySelector('.face') || e.currentTarget) }}
                onFocus={(e) => { if (i === active && e.target === e.currentTarget && !e.currentTarget.style.willChange) warmCover(e.currentTarget.querySelector('.face') || e.currentTarget) }}
                onKeyDown={(e) => { if (e.key === 'Enter' && e.target === e.currentTarget) open(a, e.currentTarget) }}>
                <div className="tilt"><div className="flip">
                  <div className="face front">
                    <span className="num">0{i + 1}</span><span className="ico"><Icon name={a.icon} /></span>
                    {a.admin && <span className="lock">Admin only</span>}
                    <div className="word" aria-hidden="true">{a.word[0]}<em>{a.word[1]}</em></div>
                    <div className="who" aria-hidden="true" dangerouslySetInnerHTML={{ __html: ART[a.id](a.c3) }} />
                    <div className="name"><b>{a.title}</b><small>{a.sub}</small></div>
                    <span className="shine" />
                  </div>
                  <div className="face back">
                    <span className="k">0{i + 1} · {a.sub}</span>
                    <h2>{a.title}</h2>
                    <p>{a.blurb}</p>
                    <ul>{a.items.map((t) => <li key={t}>{t}</li>)}</ul>
                    {live && <span className="live" data-testid={`live-${a.id}`}>{live}</span>}
                    <button type="button" className="open" data-sfx-off data-testid={`open-${a.id}`} onClick={(e) => open(a, e.currentTarget.closest('.ws-slot') as HTMLElement)}>Open {a.title} <span aria-hidden="true">→</span></button>
                  </div>
                </div></div>
              </div>
            )
          })}
        </div>
        {cards.length > 1 && (
          <div className="ws-pager" data-testid="ws-pager">
            <button type="button" className="ws-nav" aria-label="Previous workspace" onClick={() => { car.current?.prev(); sfx.flip() }}><ChevronLeft aria-hidden="true" /></button>
            <div className="ws-dots" role="group" aria-label="Choose a workspace">
              {cards.map((a, i) => (
                <button key={a.id} type="button" className="ws-dot" aria-label={`${a.title}, ${i + 1} of ${cards.length}`} aria-current={i === active ? 'true' : undefined} onClick={() => car.current?.go(i)}><span /></button>
              ))}
            </div>
            <button type="button" className="ws-nav" aria-label="Next workspace" onClick={() => { car.current?.next(); sfx.flip() }}><ChevronRight aria-hidden="true" /></button>
          </div>
        )}
        <p className="sr-only" role="status" aria-live="polite">{announce}</p>
        </section>
      </main>
    </div>
  )
}
