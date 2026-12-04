// The AI engine card of the Insight Agent: one card, a Claude | Kiro choice for THIS person, and the chosen engine's own
// connection controls. Both engines keep their stored connection when they are not selected. The Kiro sign-in is a modal dialog
// in a portal on document.body, so nothing on the page can paint over it.
import { memo, useCallback, useEffect, useId, useRef, useState, type KeyboardEvent as ReactKeyboardEvent, type ReactNode } from 'react'
import { createPortal } from 'react-dom'
import { Link } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Bot, Check, Copy, ExternalLink, KeyRound, Loader2, Lock, PlugZap, Unplug, X } from 'lucide-react'
import { toast } from 'sonner'
import { Button, Input } from '@/components/ui/core'
import { detect as detectBridge } from '@/lib/gleanBridge'
import { api } from '@/lib/api'
import { cn } from '@/lib/utils'
import { KiroModelPicker, useClaudeBudget, useClaudeStatus, type ClaudeStatus, type KiroCredits, type KiroStatus } from './analysisSources'

export type EngineName = 'claude' | 'kiro'
export type EngineView = { engine: EngineName; default: EngineName; locked: boolean; choice?: EngineName | null; demo?: boolean
  claude: { connected: boolean; installed?: boolean; hint?: string }; kiro: { connected: boolean; installed?: boolean; account?: string } }
export const ENGINE_LABEL: Record<EngineName, string> = { claude: 'Claude', kiro: 'Kiro' }

/** Which engine answers for this person (their choice, else the server default) and whether each one is connected. */
export function useEngine() {
  return useQuery({ queryKey: ['ai-engine'], queryFn: () => api<EngineView>('/copilot/engine'), staleTime: 30_000 })
}

// ---------------------------------------------------------------- the sign-in state the dialog shows
type Login = KiroStatus['login']
export type HeldLogin = { state: Login['state']; url: string; code: string; message: string; misses: number }
export const NO_LOGIN: HeldLogin = { state: 'none', url: '', code: '', message: '', misses: 0 }
const live = (s: string) => s === 'starting' || s === 'waiting'
/** How many "no sign-in" answers in a row are tolerated while a sign-in is on screen (a poll can land on a server worker that does not know it yet). */
export const MISS_LIMIT = 2

/** What the dialog shows after one more status answer. The link and code, once known, never disappear while the sign-in is running,
 *  and identical answers return the SAME object so nothing re-renders. */
export function holdLogin(prev: HeldLogin, lg?: Login | null): HeldLogin {
  const st = lg?.state || 'none'
  let next: HeldLogin
  if (live(st)) {
    const keep = live(prev.state)
    const url = lg?.url || (keep ? prev.url : '')
    next = { state: url ? 'waiting' : 'starting', url, code: lg?.code || (keep ? prev.code : ''), message: '', misses: 0 }
  } else if (st === 'none') {
    if (!live(prev.state)) next = prev.state === 'none' ? prev : { ...prev, misses: 0 }
    else if (prev.misses < MISS_LIMIT) next = { ...prev, misses: prev.misses + 1 }
    else next = { state: 'failed', url: '', code: '', message: 'The sign-in is no longer running on the server. Try again.', misses: 0 }
  } else {
    next = { state: st, url: '', code: '', message: lg?.message || '', misses: 0 }
  }
  return next.state === prev.state && next.url === prev.url && next.code === prev.code && next.message === prev.message && next.misses === prev.misses ? prev : next
}

// ---------------------------------------------------------------- the Kiro sign-in dialog
const FOCUSABLE = 'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'

function Waiting({ children }: { children: ReactNode }) {
  return (
    <p className="flex items-center gap-2.5 rounded-xl bg-sunken px-3.5 py-3 text-[13.5px] font-medium text-ink" role="status" data-testid="kiro-waiting">
      <Loader2 className="h-4 w-4 shrink-0 text-brand-600 motion-safe:animate-[spin_1.6s_linear_infinite]" aria-hidden />{children}
    </p>
  )
}

export const KiroSignInDialog = memo(function KiroSignInDialog({ open, login, onClose, onCancel, onRetry, cancelling, retrying }: {
  open: boolean; login: HeldLogin; onClose: () => void; onCancel: () => void; onRetry: () => void; cancelling?: boolean; retrying?: boolean
}) {
  const titleId = useId()
  const panel = useRef<HTMLDivElement>(null)
  const [copied, setCopied] = useState(false)
  useEffect(() => {
    if (!open) return
    const prev = document.activeElement as HTMLElement | null
    const t = setTimeout(() => (panel.current?.querySelector<HTMLElement>('[data-autofocus]') || panel.current)?.focus(), 20)
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') { e.stopPropagation(); onClose(); return }
      if (e.key !== 'Tab' || !panel.current) return
      const els = Array.from(panel.current.querySelectorAll<HTMLElement>(FOCUSABLE))       // keep the focus inside the dialog
      if (!els.length) { e.preventDefault(); return }
      const first = els[0], last = els[els.length - 1], at = document.activeElement
      if (e.shiftKey && (at === first || !panel.current.contains(at))) { e.preventDefault(); last.focus() }
      else if (!e.shiftKey && (at === last || !panel.current.contains(at))) { e.preventDefault(); first.focus() }
    }
    document.addEventListener('keydown', onKey, true)
    return () => { clearTimeout(t); document.removeEventListener('keydown', onKey, true); prev?.focus?.() }
  }, [open, onClose])
  useEffect(() => { if (!copied) return; const t = setTimeout(() => setCopied(false), 2000); return () => clearTimeout(t) }, [copied])
  if (!open || typeof document === 'undefined') return null
  const waiting = login.state === 'waiting' && !!login.url
  const stopped = login.state === 'failed' || login.state === 'cancelled'
  const copy = async () => {
    try { await navigator.clipboard.writeText(login.code); setCopied(true) } catch { toast.message('Select the code and copy it', { description: login.code }) }
  }
  return createPortal(
    <div className="fixed inset-0 z-[90] flex items-center justify-center overflow-y-auto p-4" data-testid="kiro-signin">
      <div className="fixed inset-0 bg-navy-950/60" aria-hidden data-testid="kiro-signin-backdrop" onMouseDown={onClose} />
      <div ref={panel} role="dialog" aria-modal="true" aria-labelledby={titleId} tabIndex={-1}
        className="relative my-auto w-full max-w-[520px] rounded-2xl border border-line bg-surface text-ink shadow-lift outline-none" style={{ backgroundColor: 'rgb(var(--surface))' }}>
        <div className="flex items-center justify-between gap-4 border-b border-line px-6 py-4">
          <h2 id={titleId} className="text-[17px] font-bold text-ink">Sign in to Kiro</h2>
          <Button variant="ghost" size="icon" onClick={onClose} aria-label="Close" title="Close (the sign-in keeps running)"><X className="h-4 w-4" /></Button>
        </div>
        <div className="grid gap-4 px-6 py-5 text-[13.5px] text-ink-2">
          {stopped ? <div className="grid gap-1 rounded-xl bg-warn/10 px-3.5 py-3 ring-1 ring-warn/35" role="alert" data-testid="kiro-signin-stopped">
              <p className="font-semibold text-ink">{login.state === 'cancelled' ? 'Sign-in cancelled' : 'Sign-in did not finish'}</p>
              {login.message && login.message !== 'Cancelled' && <p className="break-words">{login.message}</p>}
            </div>
            : waiting ? <>
              <div className="grid gap-2">
                <p><span className="font-semibold text-ink">1.</span> Open the sign-in page and sign in with your company account.</p>
                <a href={login.url} target="_blank" rel="noopener noreferrer" data-autofocus data-testid="kiro-open"
                  className="inline-flex h-11 items-center justify-center gap-2 rounded-xl bg-brand-600 px-5 text-[15px] font-semibold text-white hover:brightness-110 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand-600">
                  Open sign-in page<ExternalLink className="h-4 w-4" aria-hidden /></a>
                <p className="select-all break-all rounded-lg bg-sunken px-3 py-2 font-mono text-[11.5px] leading-relaxed text-ink-2" data-testid="kiro-url">{login.url}</p>
              </div>
              {login.code && <div className="grid gap-2">
                <p><span className="font-semibold text-ink">2.</span> If the page asks for a code, enter this one.</p>
                <div className="flex items-center gap-2">
                  <code className="flex-1 select-all rounded-xl border border-line bg-sunken px-4 py-3 text-center font-mono text-[24px] font-semibold tracking-[0.18em] text-ink" data-testid="kiro-code">{login.code}</code>
                  <Button variant="secondary" size="md" onClick={copy} icon={copied ? <Check className="h-4 w-4" /> : <Copy className="h-4 w-4" />} data-testid="kiro-copy" aria-label="Copy the code">{copied ? 'Copied' : 'Copy'}</Button>
                </div>
              </div>}
              <Waiting>Waiting for you to finish signing in...</Waiting>
              <p className="-mt-2 text-[12px] text-ink-3">This closes by itself when you finish. You can close it and keep working; the sign-in keeps running.</p>
            </>
            : <Waiting>Starting your Kiro sign-in...</Waiting>}
          <p className="text-[12px] text-ink-3">Your Kiro sign-in is stored only in your own private folder on the server and is never shared with other users.</p>
        </div>
        <div className="flex flex-wrap items-center justify-end gap-2 rounded-b-2xl border-t border-line bg-sunken px-6 py-3.5">
          {stopped ? <Button variant="primary" size="md" loading={retrying} onClick={onRetry} data-autofocus data-testid="kiro-retry">Try again</Button>
            : <Button variant="secondary" size="md" loading={cancelling} onClick={onCancel} data-testid="kiro-cancel">Cancel sign-in</Button>}
          <Button variant="ghost" size="md" onClick={onClose} data-testid="kiro-close">Close</Button>
        </div>
      </div>
    </div>,
    document.body,
  )
})

// ---------------------------------------------------------------- what each engine contributes to the card
type Panel = { ready: boolean; connected: boolean; lock?: ReactNode; note: string; actions: ReactNode; extra?: ReactNode; overlay?: ReactNode }
const Pill = ({ ok, id }: { ok: boolean; id: string }) => ok
  ? <span className="whitespace-nowrap rounded-full bg-ok/10 px-2 py-0.5 text-[11px] font-medium text-ok" data-testid={`${id}-connected`}>Connected</span>
  : <span className="whitespace-nowrap rounded-full bg-sunken px-2 py-0.5 text-[11px] font-medium text-ink-3">Not connected</span>

function useClaudePanel(active: boolean): Panel {
  const qc = useQueryClient()
  const st = useClaudeStatus()
  const [open, setOpen] = useState(false)
  const [token, setToken] = useState('')
  const s = st.data
  const done = (d: ClaudeStatus) => { qc.setQueryData(['claude-status'], d); void qc.invalidateQueries({ queryKey: ['copilot-budget'] }); void qc.invalidateQueries({ queryKey: ['ai-engine'] }); void detectBridge() }   // S2TM, Verity and the reliability tests share this seat
  const save = useMutation({
    mutationFn: () => api<ClaudeStatus>('/copilot/claude/token', { method: 'PUT', body: { token } }),
    onSuccess: (d) => { done(d); setToken(''); setOpen(false); toast.success('Claude connected', { description: 'Your token is encrypted on the server. "Go deeper with Claude" now runs as you, within your monthly cap.' }) },
    onError: (e) => { setToken(''); toast.error('Claude refused that token', { description: (e as Error).message }) },
  })
  const test = useMutation({ mutationFn: () => api<{ ok: boolean; cost_usd: number }>('/copilot/claude/test', { method: 'POST' }),
    onSuccess: () => toast.success('Claude answered as you'), onError: (e) => toast.error((e as Error).message) })
  const remove = useMutation({ mutationFn: () => api<ClaudeStatus>('/copilot/claude/token', { method: 'DELETE' }),
    onSuccess: (d) => { done(d); toast.message('Claude disconnected', { description: 'Your token was deleted from the server.' }) } })
  useEffect(() => { if (!active) setOpen(false) }, [active])
  if (!s) return { ready: false, connected: false, note: 'Checking your Claude connection...', actions: null }
  const x = s as ClaudeStatus & { expires_estimate_days?: number; expiry_warning?: boolean }
  const seatNote = s.engine === 'daa' ? 'Data Analysis Agent, read-only, on your own seat' : s.agent_tools ? 'Read-only tools, on your own seat' : 'No tools, on your own seat'
  const note = s.demo ? 'Demo: the evidence engine answers everything.'
    : s.connected ? `Token ${s.hint || ''}${x.expires_estimate_days != null ? ` · about ${Math.max(0, x.expires_estimate_days)} days left` : ''} · answers as you, within your monthly cap`
    : !s.installed ? 'Claude Code is not installed on this server yet.'
    : 'Add your own token. Your claude.ai seat pays, within your monthly cap.'
  return {
    ready: true, connected: !!s.connected, note,
    lock: <>
      {s.connected && x.expiry_warning && <span className="rounded-full bg-warn/10 px-2 py-0.5 text-[11px] font-medium text-warn" data-testid="token-expiry" title="A Claude token lasts about a year. Renew it with claude setup-token.">Renew soon</span>}
      <span className="inline-flex items-center gap-1 rounded-full bg-ok/10 px-2 py-0.5 text-[11px] font-medium text-ok" title={seatNote}><Lock className="h-3 w-3" aria-hidden /><span className="sr-only">Read-only</span></span></>,
    actions: s.demo ? null : s.connected ? <>
      <Button size="sm" variant="ghost" aria-label="Test the Claude connection" title="Test" icon={<PlugZap className="h-4 w-4" />} loading={test.isPending} onClick={() => test.mutate()} />
      <Button size="sm" variant="ghost" aria-label="Disconnect Claude" title="Disconnect" icon={<Unplug className="h-4 w-4" />} loading={remove.isPending} onClick={() => remove.mutate()} data-testid="claude-disconnect" />
      <Button size="sm" variant="secondary" aria-label="Replace the Claude token" title="Replace token" icon={<KeyRound className="h-4 w-4" />} onClick={() => setOpen((o) => !o)} />
    </> : s.installed ? <Button size="sm" variant="primary" className="shrink-0" onClick={() => setOpen((o) => !o)} data-testid="claude-connect">Connect Claude</Button> : null,
    overlay: open && !s.demo ? (
      <form className="clay-card absolute right-0 top-full z-40 mt-2 flex w-[min(520px,92vw)] flex-wrap items-end gap-2 p-4" data-testid="claude-token-form" onSubmit={(e) => { e.preventDefault(); if (token.trim().length >= 20) save.mutate() }} autoComplete="off">
        <p className="w-full text-[12px] text-ink-2">On your own machine, with Claude Code installed, run <code className="rounded bg-sunken px-1.5 py-0.5 font-mono text-[11.5px]">claude setup-token</code>, sign in, and paste the token it prints (it starts with <code className="font-mono text-[11.5px]">sk-ant-oat01-</code>; it is valid for a year).</p>
        <label className="grid min-w-[240px] flex-1 gap-1 text-[12px] text-ink-2">Claude Code token
          <Input type="password" value={token} onChange={(e) => setToken(e.target.value)} className="h-9" autoComplete="new-password" spellCheck={false} data-testid="claude-token" placeholder="sk-ant-oat01-…" /></label>
        <Button type="submit" size="sm" variant="primary" loading={save.isPending} disabled={token.trim().length < 20} data-testid="claude-save">Verify and save</Button>
        <p className="w-full text-[11px] text-ink-3">The token is checked with one tiny request as you, then encrypted on the server. It is never shown again and never shared with other users. {s.agent_tools ? 'Claude only gets Spectrum\'s read-only tools: every query is SELECT-only, row-capped, time-limited and logged as you; it never sees a database credential.' : 'Claude gets no tools: it reasons only over the evidence Spectrum has already gathered.'}</p>
      </form>) : null,
  }
}

function useKiroPanel(active: boolean): Panel {
  const qc = useQueryClient()
  const [open, setOpen] = useState(false)
  const [held, setHeld] = useState<HeldLogin>(NO_LOGIN)
  // Polls every 2 s only while a sign-in is running. An identical answer keeps the same data object (structural sharing) and
  // holdLogin returns the same state object, so a poll that changes nothing changes no DOM and never remounts the card or the dialog.
  const st = useQuery({ queryKey: ['kiro-status'], queryFn: () => api<KiroStatus>('/copilot/kiro/status'), staleTime: 30_000,
    refetchInterval: (q) => { const d = q.state.data as KiroStatus | undefined; return !d?.connected && !d?.demo && (live(d?.login?.state || '') || live(held.state)) ? 2000 : false } })
  const s = st.data
  // This person's own Kiro credits, read live from their Kiro (the server caches a reading for about a minute).
  const cr = useQuery({ queryKey: ['kiro-usage'], queryFn: () => api<KiroCredits>('/copilot/kiro/usage'), enabled: active && !!s?.connected && !s?.demo,
    staleTime: 30_000, refetchInterval: 60_000, refetchOnWindowFocus: true })
  useEffect(() => { setHeld((p) => holdLogin(p, st.data?.login)) }, [st.data, st.dataUpdatedAt])
  const refresh = (d: KiroStatus) => { qc.setQueryData(['kiro-status'], d); void qc.invalidateQueries({ queryKey: ['ai-engine'] }) }
  const start = useMutation({ mutationFn: () => api<KiroStatus['login']>('/copilot/kiro/login/start', { method: 'POST' }),
    onMutate: () => { setHeld({ ...NO_LOGIN, state: 'starting' }); setOpen(true) },
    onSuccess: (lg) => { setHeld((p) => holdLogin(p, lg)); void qc.invalidateQueries({ queryKey: ['kiro-status'] }) },
    onError: (e) => { setHeld({ ...NO_LOGIN, state: 'failed', message: (e as Error).message }); toast.error('Could not start Kiro sign-in', { description: (e as Error).message }) } })
  const cancel = useMutation({ mutationFn: () => api<KiroStatus>('/copilot/kiro/login/cancel', { method: 'POST' }),
    onSuccess: (d) => { setHeld(NO_LOGIN); refresh(d); setOpen(false) } })
  const test = useMutation({ mutationFn: () => api<{ ok: boolean }>('/copilot/kiro/test', { method: 'POST' }),
    onSuccess: () => toast.success('Kiro is signed in as you'), onError: (e) => toast.error((e as Error).message) })
  const remove = useMutation({ mutationFn: () => api<KiroStatus>('/copilot/kiro', { method: 'DELETE' }),
    onSuccess: (d) => { setHeld(NO_LOGIN); refresh(d); void qc.invalidateQueries({ queryKey: ['copilot-budget'] }); toast.message('Kiro disconnected', { description: 'Your Kiro sign-in was removed from the server.' }) } })
  const wasLive = useRef(false)                                          // "connected" is announced once, when a sign-in seen running finishes (not for an old one on page load)
  useEffect(() => {
    if (live(held.state)) { wasLive.current = true; return }
    if (held.state === 'done' && wasLive.current) {
      toast.success('Kiro connected', { description: 'The Insight Agent now answers with Kiro.' }); setOpen(false)
      for (const k of ['copilot-budget', 'ai-engine', 'kiro-status', 'kiro-usage']) void qc.invalidateQueries({ queryKey: [k] })
    }
    wasLive.current = false
  }, [held.state, qc])
  const { mutate: startLogin } = start
  const { mutate: cancelLogin } = cancel
  const onClose = useCallback(() => setOpen(false), [])                 // closing never cancels the sign-in
  const onCancel = useCallback(() => cancelLogin(), [cancelLogin])
  const onRetry = useCallback(() => startLogin(), [startLogin])
  if (!s) return { ready: false, connected: false, note: 'Checking your Kiro connection...', actions: null }
  const waiting = live(held.state)
  const note = s.demo ? 'Demo: the evidence engine answers everything.'
    : !s.installed ? 'Kiro CLI is not installed on this server yet.'
    : s.connected ? `Signed in${s.account && s.account.includes('@') ? ` as ${s.account}` : ''} with your own Kiro account`
    : waiting ? 'Sign-in in progress. Finish it in your browser.'
    : 'Sign in with your company account.'
  const c = cr.data
  const pct = c?.percent ?? 0
  return {
    ready: true, connected: !!s.connected, note,
    actions: s.demo || !s.installed ? null : s.connected ? <>
      <Button size="sm" variant="ghost" aria-label="Test the Kiro connection" title="Test" icon={<PlugZap className="h-4 w-4" />} loading={test.isPending} onClick={() => test.mutate()} />
      <Button size="sm" variant="ghost" aria-label="Disconnect Kiro" title="Disconnect" icon={<Unplug className="h-4 w-4" />} loading={remove.isPending} onClick={() => remove.mutate()} data-testid="kiro-disconnect" />
    </> : <Button size="sm" variant="primary" className="shrink-0" onClick={() => (waiting ? setOpen(true) : startLogin())} data-testid="kiro-connect">{waiting ? 'Show sign-in' : 'Connect Kiro'}</Button>,
    extra: s.connected ? <>
      <KiroModelPicker />
      {c?.ok && c.limit ? <div data-testid="kiro-credits">
        <div className="flex flex-wrap items-center justify-between gap-x-3 text-[11px] text-ink-2"><span><b>{(c.remaining ?? 0).toLocaleString(undefined, { maximumFractionDigits: 1 })}</b> credits left of {c.limit.toLocaleString()}</span>
          <span className="text-ink-3">{c.resets_on ? `resets ${c.resets_on}` : ''}</span></div>
        <div className="mt-0.5 h-1.5 w-full overflow-hidden rounded-full bg-sunken" role="progressbar" aria-label="Kiro credits used" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(pct)}>
          <div className={cn('h-full rounded-full', pct >= 95 ? 'bg-bad' : pct >= 80 ? 'bg-amber-500' : 'bg-ok')} style={{ width: `${Math.min(pct, 100)}%` }} /></div>
      </div> : c && !c.ok ? <p className="text-[11px] text-ink-3" data-testid="kiro-credits-unavailable">Credits unavailable{c.reason ? `: ${c.reason}` : ''}</p> : null}
    </> : null,
    overlay: <KiroSignInDialog open={open && !s.demo && !s.connected} login={held} onClose={onClose} onCancel={onCancel} onRetry={onRetry} cancelling={cancel.isPending} retrying={start.isPending} />,
  }
}

// ---------------------------------------------------------------- the card
/** One card: who answers for this person (Claude or Kiro) and that engine's connection. The card itself is always mounted;
 *  loading and polling only change the text inside it. */
export function AiEngineCard() {
  const qc = useQueryClient()
  const eng = useEngine()
  const budget = useClaudeBudget()
  const engine: EngineName = eng.data?.engine ?? budget.data?.insight_engine ?? 'claude'
  const locked = !!eng.data?.locked
  const claude = useClaudePanel(engine === 'claude')
  const kiro = useKiroPanel(engine === 'kiro')
  const choose = useMutation({
    mutationFn: (e: EngineName) => api<EngineView>('/copilot/engine', { method: 'PUT', body: { engine: e } }),
    onMutate: (e) => { const before = qc.getQueryData<EngineView>(['ai-engine']); if (before) qc.setQueryData<EngineView>(['ai-engine'], { ...before, engine: e }); return { before } },
    onError: (err, _e, ctx) => { if (ctx?.before) qc.setQueryData(['ai-engine'], ctx.before); toast.error('Could not change the AI engine', { description: (err as Error).message }) },
    onSuccess: (d) => {
      qc.setQueryData(['ai-engine'], d)
      for (const k of ['copilot-budget', 'kiro-usage', 'usage-details', 'kiro-status', 'claude-status']) void qc.invalidateQueries({ queryKey: [k] })
      toast.success(`${ENGINE_LABEL[d.engine]} now answers your questions`, { description: d[d.engine].connected || d.demo ? 'Your other connection is kept. You can switch back at any time.' : `Connect ${ENGINE_LABEL[d.engine]} on this card to start.` })
    },
  })
  const p = engine === 'kiro' ? kiro : claude
  const conn: Record<EngineName, boolean | undefined> = { claude: eng.data?.claude.connected ?? (claude.ready ? claude.connected : undefined), kiro: eng.data?.kiro.connected ?? (kiro.ready ? kiro.connected : undefined) }
  const onKey = (e: ReactKeyboardEvent<HTMLDivElement>) => {
    if (locked || !['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown'].includes(e.key)) return
    e.preventDefault()
    const other: EngineName = engine === 'claude' ? 'kiro' : 'claude'
    choose.mutate(other)
    ;(e.currentTarget.querySelector(`[data-engine="${other}"]`) as HTMLElement | null)?.focus()
  }
  return (
    <section className="so-panel relative z-40 flex h-full items-center px-4 py-3" data-testid="engine-card" data-engine={engine} aria-label="AI engine">
      <div className="flex w-full min-w-0 items-start gap-3">
        <span className="clay-chip grid h-11 w-11 shrink-0 place-items-center text-brand-600"><Bot className="h-[18px] w-[18px]" aria-hidden /></span>
        <div className="grid min-w-0 flex-1 gap-1.5" data-testid={`${engine}-card`}>
          <div className="flex flex-wrap items-center gap-x-2 gap-y-1.5">
            <h2 className="text-[14px] font-semibold text-ink">AI engine</h2>
            <div role="radiogroup" aria-label="AI engine that answers your questions" aria-disabled={locked || undefined} onKeyDown={onKey}
              className="inline-flex shrink-0 items-center rounded-full bg-sunken p-0.5 ring-1 ring-line" data-testid="engine-switch"
              title={locked ? 'Set by your administrator for everyone.' : 'Choose who answers your questions. Both connections are kept.'}>
              {(['claude', 'kiro'] as const).map((e) => (
                <button key={e} type="button" role="radio" aria-checked={engine === e} data-engine={e} data-testid={`engine-${e}`} tabIndex={engine === e ? 0 : -1}
                  disabled={locked || !eng.data} onClick={() => { if (engine !== e) choose.mutate(e) }}
                  className={cn('inline-flex h-7 items-center gap-1.5 rounded-full px-3 text-[12.5px] font-semibold focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-brand-600',
                    engine === e ? 'bg-brand-600 text-white' : 'text-ink-2 hover:text-ink', locked || !eng.data ? 'cursor-not-allowed' : 'cursor-pointer', locked && engine !== e && 'opacity-60')}>
                  {ENGINE_LABEL[e]}
                  {conn[e] != null && <span className={cn('h-1.5 w-1.5 rounded-full', conn[e] ? (engine === e ? 'bg-white' : 'bg-ok') : (engine === e ? 'bg-white/45' : 'bg-line-strong'))} aria-hidden />}
                  {conn[e] != null && <span className="sr-only">{conn[e] ? 'connected' : 'not connected'}</span>}
                </button>))}
            </div>
            {p.ready && <Pill ok={p.connected} id={engine} />}
            {p.ready && p.lock}
            {p.actions && <div className="ml-auto flex shrink-0 items-center gap-1.5">{p.actions}</div>}
          </div>
          <p className="break-words text-[12px] leading-snug text-ink-3" data-testid="engine-note">{p.note}</p>
          {p.extra}
          {locked && <p className="flex items-center gap-1 text-[11px] text-ink-3" data-testid="engine-locked"><Lock className="h-3 w-3 shrink-0" aria-hidden />Set by your administrator for everyone.</p>}
        </div>
      </div>
      {claude.overlay}{kiro.overlay}
    </section>
  )
}

// ---------------------------------------------------------------- the same switch, compact, for every other page with an AI feature
export type EngineAny = EngineView & { ok?: boolean; reason?: string | null; connect?: { engine: EngineName; label: string; text: string; href: string } }
/** The person's engine as every AI feature sees it (GET /ai/engine: open to everyone signed in, same choice as the Insight Agent's card). */
export function useEngineAny() {
  return useQuery({ queryKey: ['ai-engine-any'], queryFn: () => api<EngineAny>('/ai/engine'), staleTime: 30_000 })
}

/** One line: "AI engine", the Claude | Kiro switch, whether the chosen engine is connected, and the link to connect it.
 *  Used by the reliability tests, the Verity loop, the S2TM pages and the Configurations "Generate with AI" page. */
export function AiEngineInline({ className, onChanged }: { className?: string; onChanged?: (e: EngineName) => void }) {
  const qc = useQueryClient()
  const q = useEngineAny()
  const d = q.data
  const engine: EngineName = d?.engine ?? 'claude'
  const locked = !!d?.locked
  const choose = useMutation({
    mutationFn: (e: EngineName) => api<EngineAny>('/ai/engine', { method: 'PUT', body: { engine: e } }),
    onSuccess: (v) => {
      qc.setQueryData(['ai-engine-any'], v)
      for (const k of ['ai-engine', 'copilot-budget', 'kiro-usage', 'usage-details', 'kiro-status', 'claude-status', 'config-ai-options']) void qc.invalidateQueries({ queryKey: [k] })
      void detectBridge()
      onChanged?.(v.engine)
      toast.success(`${ENGINE_LABEL[v.engine]} now runs the AI features`, { description: v[v.engine].connected || v.demo ? 'Your other connection is kept. You can switch back at any time.' : `Connect ${ENGINE_LABEL[v.engine]} to start.` })
    },
    onError: (err) => toast.error('Could not change the AI engine', { description: (err as Error).message }),
  })
  const connected = d ? (d.demo ? true : d[engine].connected) : undefined
  return (
    <div className={cn('flex flex-wrap items-center gap-x-2.5 gap-y-1.5 text-[12.5px]', className)} data-testid="engine-inline" data-engine={engine}>
      <span className="inline-flex items-center gap-1.5 font-semibold text-ink-2"><Bot className="h-3.5 w-3.5 text-brand-600" aria-hidden />AI engine</span>
      <div role="radiogroup" aria-label="AI engine for the AI features" aria-disabled={locked || undefined} className="inline-flex shrink-0 items-center rounded-full bg-sunken p-0.5 ring-1 ring-line"
        title={locked ? 'Set by your administrator for everyone.' : 'One choice for the Insight Agent and every AI feature. Both connections are kept.'}>
        {(['claude', 'kiro'] as const).map((e) => (
          <button key={e} type="button" role="radio" aria-checked={engine === e} data-testid={`engine-inline-${e}`} disabled={locked || !d || choose.isPending}
            onClick={() => { if (engine !== e) choose.mutate(e) }}
            className={cn('inline-flex h-6 items-center gap-1.5 rounded-full px-2.5 text-[12px] font-semibold focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-brand-600',
              engine === e ? 'bg-brand-600 text-white' : 'text-ink-2 hover:text-ink', locked || !d ? 'cursor-not-allowed' : 'cursor-pointer', locked && engine !== e && 'opacity-60')}>
            {ENGINE_LABEL[e]}
          </button>))}
      </div>
      {d?.demo ? <span className="text-ink-3" data-testid="engine-inline-state">Demo mode: sample answers</span>
        : connected == null ? <span className="text-ink-3" data-testid="engine-inline-state">Checking</span>
        : connected ? <span className="inline-flex items-center gap-1 font-medium text-ok" data-testid="engine-inline-state"><Check className="h-3.5 w-3.5" aria-hidden />{ENGINE_LABEL[engine]} connected</span>
        : <span className="inline-flex flex-wrap items-center gap-1.5 text-warn" data-testid="engine-inline-state">{ENGINE_LABEL[engine]} is not connected
          <Link to={d?.connect?.href || '/intelligence/analyst'} className="link font-semibold" data-testid="engine-inline-connect">Connect {ENGINE_LABEL[engine]}</Link></span>}
      {locked && <span className="inline-flex items-center gap-1 text-[11.5px] text-ink-3"><Lock className="h-3 w-3" aria-hidden />Set by your administrator</span>}
    </div>
  )
}
