// The sign-in page: planet scene, one glass panel (Resiliency UI on the left, sign-in on the right), a guide
// that reacts, and real authentication through the app's /auth/login (cookie session + CSRF as before).
import { usePaletteFor } from './controls'
import '@fontsource-variable/geist'
import './signin.css'
import './spectrum.css'
import { useEffect, useRef, useState } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { toast } from 'sonner'
import { startMove, useAuth, type MoveRequired } from '@/lib/auth'
import { MoveAccount } from './MoveAccount'
import { safeNext } from '@/features/auth/AuthPages'
import { mountSignIn } from './signinScene'
import { MotionSwitch, SoundSwitch } from './controls'
import { BackgroundVideo } from '@/components/BackgroundVideo'

const PERSONAS: [string, string, string][] = [['admin@cox.com', 'Avery', 'Admin / approver'], ['editor@cox.com', 'Eden', 'Editor / on-call'], ['viewer@cox.com', 'Vic', 'Viewer'], ['jordan.smith', 'Jordan', 'Old UI user · Cox ID']]

export function SpectrumMark({ className, id = 'smk' }: { className?: string; id?: string }) {
  // placeholder mark until the official Spectrum logo file is supplied
  return (
    <svg className={className} viewBox="0 0 32 32" aria-hidden="true">
      <defs><linearGradient id={id} x1="0" y1="0" x2="1" y2="1"><stop offset="0" stopColor="#4fb2ff" /><stop offset="1" stopColor="#0073D1" /></linearGradient></defs>
      <path d="M8.5 7.5 20.5 16 8.5 24.5z" fill={`url(#${id})`} stroke="#5cc0ff" strokeWidth=".8" strokeLinejoin="round" />
      <g className="arcs" fill="none" stroke="#00D9FF" strokeWidth="1.9" strokeLinecap="round"><path d="M23 12.6a4.6 4.6 0 0 1 0 6.8" /><path d="M26 9.6a8.8 8.8 0 0 1 0 12.8" /></g>
    </svg>
  )
}

export function SignInPage() {
  usePaletteFor()
  const { login, user, logout } = useAuth()
  const nav = useNavigate()
  const [sp] = useSearchParams()
  const root = useRef<HTMLDivElement>(null)
  const playing = useRef(false)
  const [demo, setDemo] = useState(false)
  const [move, setMove] = useState<MoveRequired | null>(null)
  const raw = sp.get('next')
  const next = raw ? safeNext(raw) : '/'
  const reason = sp.get('reason')

  useEffect(() => { fetch('/health').then((r) => r.json()).then((j) => setDemo(!!j.demo)).catch(() => undefined) }, [])
  // already signed in: go straight on (but let a sign-in that is playing its success motion finish)
  useEffect(() => { if (user && !user.needs_migration && !playing.current) nav(next, { replace: true }) }, [user, nav, next])
  // signed in (a session opened before the move was switched on) but due to move: ask for the move step straight away
  const asked = useRef(false)
  useEffect(() => {
    if (!user?.needs_migration || asked.current) return
    asked.current = true
    startMove().then((m) => setMove(m)).catch((e) => { asked.current = false; toast.error((e as Error).message || 'Could not start the move to your Spectrum email') })
  }, [user])

  useEffect(() => {
    const el = root.current
    if (!el) return
    document.documentElement.classList.add('si-active')
    const stop = mountSignIn(el, {
      login: async (email, password) => { playing.current = true; try { return await login(email, password) } catch (e) { playing.current = false; throw e } },
      onSuccess: () => nav(next, { replace: true }),
      onMustChange: () => { toast.message('Please set a new password to continue'); nav('/change-password', { replace: true }) },
      onMigrate: (m) => { playing.current = false; setMove(m as MoveRequired) },
    })
    return () => { stop(); document.documentElement.classList.remove('si-active') }
    // mount once
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const fill = (email: string) => {
    const e = root.current?.querySelector<HTMLInputElement>('#si-email'), p = root.current?.querySelector<HTMLInputElement>('#si-pass')
    if (!e || !p) return
    e.value = email; p.value = 'Spectrum!Demo2026'
    p.focus()
  }

  return (
    <div ref={root} className="si-root st-idle" data-testid="signin">
      <BackgroundVideo name="login-bg" id="si-video" className="si-video" />
      <canvas id="si-bg" aria-hidden="true" /><div id="shade" aria-hidden="true" /><canvas id="si-fx" aria-hidden="true" />
      <div className="page">
        <header className="si-top">
          <span />
          <div className="lockup" aria-label="Spectrum Communications">
            <SpectrumMark className="mark" />
            <span className="words"><b>Spectrum</b><i>Communications</i></span>
          </div>
          <span className="right-top">{demo && <span className="chip">DEMO · synthetic data</span>}<MotionSwitch /><SoundSwitch /></span>
        </header>

        <main className="si-main">
          <section className="pane" aria-labelledby="si-pane-h">
            <h2 id="si-pane-h" className="hero"><span className="r">Resiliency</span> <span className="u">UI</span></h2>
            <p className="tag">Your data, delivered. Or explained.</p>
            <ul id="si-bullets" />
            {demo && <p className="note"><b>DEMO environment</b> · synthetic data, no production systems</p>}
          </section>

          <section className="si-stage">
            <div className="halo-ring" aria-hidden="true" />
            <div className="avatar" id="si-avatar" />
            <div className="si-card">
              <div className="head">
                <div className="dot" />
                <p className="kick" id="si-kick">Secure access</p>
                <h1>Welcome <span>back</span></h1>
                <p className="sub">Sign in to continue to your workspaces</p>
              </div>
              {reason === 'expired' && <p className="si-note" role="status">Your session ended. Sessions last 6 hours, so please sign in again.</p>}
              <form id="si-form" noValidate>
                <label htmlFor="si-email">Email or Cox ID</label>
                <div className="field" data-light><input id="si-email" name="email" type="text" inputMode="email" autoCapitalize="off" spellCheck={false} autoComplete="username" placeholder="first.last@spectrum.com or your Cox ID" /></div>
                <label htmlFor="si-pass">Password <Link to="/forgot-password">Forgot?</Link></label>
                <div className="field" data-light id="si-pf"><input id="si-pass" name="password" type="password" autoComplete="current-password" placeholder="••••••••" />
                  <button type="button" className="eye-btn" id="si-eye" aria-label="Show password" aria-pressed="false">
                    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z" /><circle cx="12" cy="12" r="3" /><path id="si-slash" d="M3 3l18 18" /></svg>
                  </button></div>
                <button className="go" id="si-go" type="submit" data-light><span className="label" id="si-gol">Sign in</span></button>
                <p role="status" aria-live="polite" className="sr-only" id="si-status" />
              </form>
              <p className="demo">Signed in before with a Cox ID? Sign in with it once and we will move you to your Spectrum email. New here? <Link to="/signup">Request access with your Spectrum email</Link></p>
              {demo && (
                <div className="personas" data-testid="demo-personas" aria-label="Demo accounts">
                  {PERSONAS.map(([e, n, r]) => <button key={e} type="button" className="persona" onClick={() => fill(e)}><b>{n}</b><small>{r}</small></button>)}
                </div>
              )}
              <div className="pick" id="si-pick"><small>Your guide</small><button type="button" className="cur" id="si-pickCur" aria-haspopup="dialog" aria-expanded="false" />
                <div className="pick-pop" role="dialog" aria-label="Choose your guide"><h2>Choose your guide · 20</h2><div className="grid" id="si-pickGrid" /></div></div>
              {move && <MoveAccount move={move} onDone={() => { toast.success('Your account now uses your Spectrum email'); nav(next, { replace: true }) }} onCancel={() => { if (user?.needs_migration) logout(); else setMove(null) }} />}
              <div className="toast" id="si-toast" role="status" aria-live="polite"><div className="ic" id="si-tic" /><b id="si-tt" /><span id="si-ts" /></div>
            </div>
          </section>
        </main>
      </div>
      <div id="si-spark" aria-hidden="true"><span className="halo" /><span className="wing l" /><span className="wing r" /><span className="core" /></div>
    </div>
  )
}
