import { useEffect, useLayoutEffect, useRef, useState, type FormEvent, type ReactNode } from 'react'
import gsap from 'gsap'
import { play } from '@/features/experience/sound'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { Eye, EyeOff, Info, Lock, Mail } from 'lucide-react'
import { toast } from 'sonner'
import { api } from '@/lib/api'
import { useAuth } from '@/lib/auth'
import { cn } from '@/lib/utils'
import { Button, Field, Input } from '@/components/ui/core'
import { motionOff } from '@/lib/motionPref'
import { BackgroundVideo } from '@/components/BackgroundVideo'
import { SpectrumMark } from '@/features/spectrum/SignInPage'
import { MotionSwitch, SoundSwitch } from '@/features/spectrum/controls'
import '@fontsource-variable/geist'
import '@/features/spectrum/signin.css'
import '@/features/spectrum/spectrum.css'
import './auth.css'

/** Only same-app paths: blocks //host, /\\host, scheme URLs and control characters (open-redirect hardening). */
export function safeNext(v: string | null): string {
  if (!v || !v.startsWith('/') || /^\/[\\/]/.test(v) || /[\u0000-\u001f\\]/.test(v) || /^\/*[a-z][a-z0-9+.-]*:/i.test(v)) return '/horizon'
  return v
}

function DemoPersonas({ onPick }: { onPick: (email: string) => void }) {
  const [demo, setDemo] = useState(false)
  useEffect(() => { fetch('/health').then((r) => r.json()).then((j) => setDemo(!!j.demo)).catch(() => undefined) }, [])
  if (!demo) return null
  const people = [['admin@cox.com', 'Avery', 'Admin / approver'], ['editor@cox.com', 'Eden', 'Editor / on-call'], ['viewer@cox.com', 'Vic', 'Viewer']]
  return (
    <div className="mt-6 rounded-xl border border-amber-400/40 bg-amber-50 p-3 dark:bg-amber-400/10" data-testid="demo-personas">
      <div className="text-[12.5px] font-semibold text-amber-800 dark:text-amber-200">DEMO environment: synthetic data, no Oracle</div>
      <div className="mt-2 flex flex-wrap gap-1.5">{people.map(([e, n, r]) => <button key={e} type="button" onClick={() => onPick(e)} className="rounded-lg border border-amber-400/50 bg-white px-2.5 py-1.5 text-left text-[12px] hover:border-amber-500 dark:bg-surface cursor-pointer"><b>{n}</b><div className="text-ink-3">{r}</div></button>)}</div>
    </div>
  )
}

const AUTH_POINTS = ['Every data product tracked against its window', 'Late, missing or short loads flagged early', 'Root cause with evidence: lineage, volumes, rejects',
  'Jira and the warehouse, analysed read-only', 'File exports checked: parts, done file, row counts', 'Ask in plain English; every answer cites its query']

/** Request access, forgot / reset / change password. Same scene, lockup and panel as the sign-in page (SignInPage), so the pages read as one. */
function AuthLayout({ title, subtitle, children, state = 'idle' }: { title: string; subtitle?: ReactNode; children: ReactNode; state?: 'idle' | 'busy' | 'ok' | 'error' }) {
  const root = useRef<HTMLDivElement>(null)
  useLayoutEffect(() => {
    document.documentElement.classList.add('si-active')            // dark page behind the scene, as on sign-in
    const el = root.current
    const ctx = el && !motionOff() ? gsap.context(() => {
      gsap.from('[data-card]', { opacity: 0, y: 18, duration: 0.5, ease: 'power3.out' })
      gsap.from('[data-intro-copy] > *', { opacity: 0, y: 12, duration: 0.5, stagger: 0.05, ease: 'power3.out' })
    }, el) : null
    return () => { ctx?.revert(); document.documentElement.classList.remove('si-active') }
  }, [])
  useEffect(() => {
    if (state === 'error' && root.current && !motionOff()) gsap.fromTo(root.current.querySelector('[data-card]'), { x: -6 }, { x: 0, duration: 0.45, ease: 'elastic.out(1, 0.35)' })
  }, [state])
  return (
    <div ref={root} className="au-root" data-testid="auth-layout">
      <BackgroundVideo name="login-bg" className="au-video" />
      <div className="au-shade" aria-hidden="true" />
      <div className="au-page">
        <header className="au-top">
          <span />
          <div className="au-lockup" aria-label="Spectrum Communications">
            <SpectrumMark className="mark" id="aumk" />
            <span><b>Spectrum</b><i>Communications</i></span>
          </div>
          <span className="au-right"><MotionSwitch /><SoundSwitch /></span>
        </header>
        <main className="au-main">
          <section className="au-pane" aria-label="Resiliency UI" data-intro-copy>
            <p className="au-hero">Resiliency <span className="u">UI</span></p>
            <p className="au-tag">Your data, delivered. Or explained.</p>
            <ul data-testid="auth-features">{AUTH_POINTS.map((t) => (
              <li key={t}><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9.5" opacity=".35" /><path d="M7.5 12.5l3 3 6-6.5" /></svg><span>{t}</span></li>))}</ul>
          </section>
          <section className="au-card" data-card data-state={state}>
            <div className="au-head" data-field>
              <div className="au-dot" aria-hidden="true" />
              <p className="au-kick">Secure access</p>
              <h1>{title}</h1>
              {subtitle && <p className="au-sub">{subtitle}</p>}
            </div>
            <div className="au-body dark">{children}</div>
          </section>
        </main>
      </div>
    </div>
  )
}

function PasswordInput({ id, value, onChange, autoComplete, invalid }: { id: string; value: string; onChange: (v: string) => void; autoComplete: string; invalid?: boolean }) {
  const [show, setShow] = useState(false)
  return (
    <div className="relative">
      <Lock className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-ink-3" aria-hidden />
      <Input id={id} type={show ? 'text' : 'password'} value={value} onChange={(e) => onChange(e.target.value)} autoComplete={autoComplete} className="pl-9 pr-10" invalid={invalid} required />
      <button type="button" onClick={() => setShow(!show)} aria-label={show ? 'Hide password' : 'Show password'}
        className="absolute right-2 top-1/2 -translate-y-1/2 rounded p-1.5 text-ink-3 hover:text-ink cursor-pointer">
        {show ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
      </button>
    </div>
  )
}

type Strength = { ok: boolean; score: number; issues: string[]; suggestions: string[] }

function StrengthMeter({ password, email, name }: { password: string; email?: string; name?: string }) {
  const [s, setS] = useState<Strength | null>(null)
  useEffect(() => {
    if (!password) { setS(null); return }
    const t = setTimeout(() => {
      api<Strength>('/auth/password-strength', { body: { password, email, display_name: name } }).then(setS).catch(() => undefined)
    }, 250)
    return () => clearTimeout(t)
  }, [password, email, name])
  if (!s) return null
  const colors = ['bg-bad', 'bg-bad', 'bg-warn', 'bg-ok', 'bg-ok']
  return (
    <div className="mt-2" aria-live="polite">
      <div className="flex gap-1">{[0, 1, 2, 3].map((i) => <div key={i} className={cn('h-1.5 flex-1 rounded-full', i < Math.max(1, s.score) ? colors[s.score] : 'bg-line')} />)}</div>
      {s.issues.length > 0 && <ul className="mt-1.5 space-y-0.5 text-[12px] text-ink-3">{s.issues.map((i) => <li key={i}>• {i}</li>)}</ul>}
      {s.ok && <p className="mt-1.5 text-[12px] font-semibold text-ok">Strong password</p>}
    </div>
  )
}

export function LoginPage() {
  const { login, user } = useAuth()
  const nav = useNavigate()
  const [sp] = useSearchParams()
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [phase, setPhase] = useState<'idle' | 'busy' | 'ok' | 'error'>('idle')
  const reason = sp.get('reason')
  // already signed in (or just signed in): leave once the exit motion has played
  useEffect(() => {
    if (!user) return
    const t = setTimeout(() => nav(safeNext(sp.get('next')), { replace: true }), phase === 'ok' ? 650 : 0)
    return () => clearTimeout(t)
  }, [user, nav, sp, phase])
  const submit = async (e: FormEvent) => {
    e.preventDefault()
    setBusy(true); setError(null); setPhase('busy')
    try {
      const { mustChange } = await login(email.trim(), password)
      if (mustChange) { toast.message('Please set a new password to continue'); nav('/change-password', { replace: true }); return }
      setPhase('ok'); play('success')
    } catch (err) {
      setError((err as Error).message); setPhase('error'); play('error')
    } finally { setBusy(false) }
  }
  return (
    <AuthLayout title="Sign in" subtitle="One sign-in for monitoring, configuration and analysis." state={phase}>
      {reason === 'expired' && (
        <div className="mb-5 flex gap-2.5 rounded-xl border border-info/30 bg-info/10 px-3.5 py-3 text-[13px] text-info">
          <Info className="mt-0.5 h-4 w-4 shrink-0" />Your session ended. Sessions last 6 hours - please sign in again.
        </div>
      )}
      <form onSubmit={submit} className="space-y-4" noValidate aria-busy={busy}>
        <div data-field><Field label="Email" htmlFor="email">
          <div className="relative">
            <Mail className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-ink-3" aria-hidden />
            <Input id="email" type="email" value={email} onChange={(e) => setEmail(e.target.value)} autoComplete="username" placeholder="first.last@spectrum.com" className="pl-9" required autoFocus />
          </div>
        </Field></div>
        <div data-field><Field label="Password" htmlFor="password" action={<Link to="/forgot-password" className="link text-[12.5px]">Forgot password?</Link>}>
          <PasswordInput id="password" value={password} onChange={setPassword} autoComplete="current-password" invalid={!!error} />
        </Field></div>
        {error && <p role="alert" className="rounded-lg bg-bad/10 px-3 py-2 text-[13px] font-medium text-bad">{error}</p>}
        <div data-field><Button type="submit" variant="primary" size="lg" className="w-full justify-center" loading={busy} disabled={!email || !password || phase === 'ok'}>
          {phase === 'busy' ? 'Verifying' : phase === 'ok' ? 'Signed in · opening Horizon' : 'Sign in'}</Button></div>
        <p role="status" aria-live="polite" className="sr-only">{phase === 'busy' ? 'Verifying your credentials' : phase === 'ok' ? 'Signed in' : ''}</p>
      </form>
      <p data-field className="mt-6 text-center text-[13.5px] text-ink-2">New here? <Link to="/signup" className="link">Request access</Link></p>
      <div data-field><DemoPersonas onPick={(e) => { setEmail(e); setPassword('Spectrum!Demo2026') }} /></div>
    </AuthLayout>
  )
}

export function SignupPage() {
  const [f, setF] = useState({ email: '', display_name: '', password: '', confirm_password: '' })
  const [busy, setBusy] = useState(false)
  const [done, setDone] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const submit = async (e: FormEvent) => {
    e.preventDefault()
    setBusy(true); setError(null)
    try {
      const r = await api<{ message: string }>('/auth/signup', { body: f })
      setDone(r.message)
    } catch (err) { setError((err as Error).message) } finally { setBusy(false) }
  }
  if (done) return (
    <AuthLayout title="Request sent" subtitle={done}>
      <Link to="/login"><Button variant="primary" size="lg" className="w-full justify-center">Back to sign in</Button></Link>
    </AuthLayout>
  )
  return (
    <AuthLayout title="Request access" subtitle="An administrator approves new accounts and sets your role per environment.">
      <form onSubmit={submit} className="space-y-4">
        <Field label="Spectrum email" htmlFor="su-email" hint="Use your Spectrum email. Already had access with a Cox ID? Sign in with it once and your account moves for you."><Input id="su-email" type="email" value={f.email} onChange={(e) => setF({ ...f, email: e.target.value })} required autoComplete="email" /></Field>
        <Field label="Display name" htmlFor="su-name"><Input id="su-name" value={f.display_name} onChange={(e) => setF({ ...f, display_name: e.target.value })} autoComplete="name" /></Field>
        <Field label="Password" htmlFor="su-pw" hint="At least 12 characters with upper, lower, digit and symbol.">
          <PasswordInput id="su-pw" value={f.password} onChange={(v) => setF({ ...f, password: v })} autoComplete="new-password" />
          <StrengthMeter password={f.password} email={f.email} name={f.display_name} />
        </Field>
        <Field label="Confirm password" htmlFor="su-pw2" error={f.confirm_password && f.confirm_password !== f.password ? 'Passwords do not match' : undefined}>
          <PasswordInput id="su-pw2" value={f.confirm_password} onChange={(v) => setF({ ...f, confirm_password: v })} autoComplete="new-password" />
        </Field>
        {error && <p role="alert" className="rounded-lg bg-bad/10 px-3 py-2 text-[13px] font-medium text-bad">{error}</p>}
        <Button type="submit" variant="primary" size="lg" className="w-full justify-center" loading={busy} disabled={!f.email || !f.password || f.password !== f.confirm_password}>Request access</Button>
      </form>
      <p className="mt-6 text-center text-[13.5px] text-ink-2">Already have an account? <Link to="/login" className="link">Sign in</Link></p>
    </AuthLayout>
  )
}

export function ForgotPasswordPage() {
  const [email, setEmail] = useState('')
  const [msg, setMsg] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  return (
    <AuthLayout title="Reset your password" subtitle="We'll notify an administrator, who sends you a one-time reset link valid for 15 minutes.">
      {msg ? (
        <div className="space-y-5">
          <p className="rounded-xl border border-ok/30 bg-ok/10 px-4 py-3 text-[13.5px] text-ok">{msg}</p>
          <Link to="/login"><Button size="lg" className="w-full justify-center">Back to sign in</Button></Link>
        </div>
      ) : (
        <form className="space-y-4" onSubmit={async (e) => {
          e.preventDefault(); setBusy(true)
          try { const r = await api<{ message: string }>('/auth/forgot-password', { body: { email } }); setMsg(r.message) }
          catch (err) { toast.error((err as Error).message) } finally { setBusy(false) }
        }}>
          <Field label="Email" htmlFor="fp-email"><Input id="fp-email" type="email" value={email} onChange={(e) => setEmail(e.target.value)} required autoFocus /></Field>
          <Button type="submit" variant="primary" size="lg" className="w-full justify-center" loading={busy} disabled={!email}>Notify an administrator</Button>
          <p className="text-center text-[13.5px]"><Link to="/login" className="link">Back to sign in</Link></p>
        </form>
      )}
    </AuthLayout>
  )
}

export function ResetPasswordPage() {
  const [sp] = useSearchParams()
  const nav = useNavigate()
  const token = sp.get('token') || ''
  const [pw, setPw] = useState('')
  const [pw2, setPw2] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  return (
    <AuthLayout title="Set a new password" subtitle="This link works once. New accounts migrated from the old sign-in also activate here.">
      {!token ? <p className="rounded-lg bg-bad/10 px-3 py-2 text-[13px] text-bad">This link is missing its token. Ask your administrator for a new one.</p> : (
        <form className="space-y-4" onSubmit={async (e) => {
          e.preventDefault(); setBusy(true); setError(null)
          try {
            await api('/auth/reset-password', { body: { token, new_password: pw, confirm_password: pw2 } })
            toast.success('Password set. You can sign in now')
            nav('/login', { replace: true })
          } catch (err) { setError((err as Error).message) } finally { setBusy(false) }
        }}>
          <Field label="New password" htmlFor="rp-1"><PasswordInput id="rp-1" value={pw} onChange={setPw} autoComplete="new-password" /><StrengthMeter password={pw} /></Field>
          <Field label="Confirm password" htmlFor="rp-2" error={pw2 && pw2 !== pw ? 'Passwords do not match' : undefined}><PasswordInput id="rp-2" value={pw2} onChange={setPw2} autoComplete="new-password" /></Field>
          {error && <p role="alert" className="rounded-lg bg-bad/10 px-3 py-2 text-[13px] font-medium text-bad">{error}</p>}
          <Button type="submit" variant="primary" size="lg" className="w-full justify-center" loading={busy} disabled={!pw || pw !== pw2}>Set password</Button>
        </form>
      )}
    </AuthLayout>
  )
}

export function ChangePasswordPage() {
  const { user, acceptToken, refresh } = useAuth()
  const nav = useNavigate()
  const [f, setF] = useState({ current_password: '', new_password: '', confirm_password: '' })
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  return (
    <AuthLayout title="Change password" subtitle={user?.must_change_password ? 'Your password has expired or was reset by an administrator.' : 'Other sessions are signed out when you change it.'}>
      <form className="space-y-4" onSubmit={async (e) => {
        e.preventDefault(); setBusy(true); setError(null)
        try {
          const r = await api<{ token?: string }>('/auth/change-password', { body: f })
          if (r.token) acceptToken(r.token)
          await refresh()
          toast.success('Password changed')
          nav('/dashboard', { replace: true })
        } catch (err) { setError((err as Error).message) } finally { setBusy(false) }
      }}>
        <Field label="Current password" htmlFor="cp-0"><PasswordInput id="cp-0" value={f.current_password} onChange={(v) => setF({ ...f, current_password: v })} autoComplete="current-password" /></Field>
        <Field label="New password" htmlFor="cp-1"><PasswordInput id="cp-1" value={f.new_password} onChange={(v) => setF({ ...f, new_password: v })} autoComplete="new-password" /><StrengthMeter password={f.new_password} email={user?.email} name={user?.name} /></Field>
        <Field label="Confirm new password" htmlFor="cp-2"><PasswordInput id="cp-2" value={f.confirm_password} onChange={(v) => setF({ ...f, confirm_password: v })} autoComplete="new-password" /></Field>
        {error && <p role="alert" className="rounded-lg bg-bad/10 px-3 py-2 text-[13px] font-medium text-bad">{error}</p>}
        <div className="flex gap-2">
          {!user?.must_change_password && <Button type="button" size="lg" onClick={() => nav(-1)}>Cancel</Button>}
          <Button type="submit" variant="primary" size="lg" className="flex-1 justify-center" loading={busy} disabled={!f.current_password || !f.new_password || f.new_password !== f.confirm_password}>Change password</Button>
        </div>
      </form>
    </AuthLayout>
  )
}
