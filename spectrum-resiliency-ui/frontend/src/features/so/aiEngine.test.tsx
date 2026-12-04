// @vitest-environment jsdom
// The AI engine card and the Kiro sign-in dialog must not flicker: status polls and budget refetches that bring identical data
// change no DOM node, and nothing is remounted. Also: the dialog is a modal on document.body, Escape and the backdrop close it
// without cancelling the sign-in, and switching the engine never deletes a connection.
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const calls: { path: string; method: string; body?: unknown }[] = []
let login: Record<string, unknown> = { state: 'none' }
let engine: 'claude' | 'kiro' = 'kiro'
let locked = false
const respond = (path: string, opts?: { method?: string; body?: { engine?: 'claude' | 'kiro' } }): unknown => {
  const method = opts?.method || 'GET'
  calls.push({ path, method, body: opts?.body })
  const view = () => ({ engine, default: 'kiro', locked, choice: null, demo: false, claude: { connected: true, installed: true, hint: '…abcd' }, kiro: { connected: false, installed: true, account: '' } })
  if (path === '/copilot/engine') { if (method === 'PUT') engine = opts!.body!.engine!; return view() }
  if (path === '/copilot/budget') return { month: '2026-11', scope: 'user', can_change: false, percent: 12, warn: false, blocked: false, answers: {}, without_claude_pct: null, provider: 'hybrid',
    claude_available: engine === 'claude', claude_reason: null, insight_engine: engine, kiro_available: false, profile: { model: 'sonnet', effort: '', max_turns: 8, time_sec: 60, cache_min: 10, auto_escalate: false } }
  if (path === '/copilot/kiro/status') return { insight_engine: engine, installed: true, demo: false, connected: false, account: '', start_url: 'https://example.awsapps.com/start', region: 'us-east-1', reason: null, tools: 'none', login: { ...login } }
  if (path === '/copilot/kiro/login/start') { login = { state: 'waiting', url: 'https://device.sso.us-east-1.amazonaws.com/?user_code=ABCD-EFGH', code: 'ABCD-EFGH', message: '', started_at: 1 }; return { ...login } }
  if (path === '/copilot/kiro/login/cancel') { login = { state: 'cancelled', message: 'Cancelled' }; return respond('/copilot/kiro/status') }
  if (path === '/copilot/claude/status') return { connected: true, hint: '…abcd', installed: true, demo: false, read_only: true, how: '', reason: null, agent_tools: true, engine: 'spectrum', expires_estimate_days: 300 }
  if (path === '/copilot/kiro/models') return { enabled: false, items: [], selected: 'auto', auto: 'auto', verified: false, note: '' }
  throw new Error(`unexpected request ${method} ${path}`)
}
vi.mock('@/lib/api', () => ({ api: vi.fn(async (path: string, opts?: never) => JSON.parse(JSON.stringify(respond(path, opts)))), store: { get: () => null, set: () => undefined } }))
vi.mock('@/lib/gleanBridge', () => ({ detect: vi.fn() }))
vi.mock('@/lib/env', () => ({ useEnv: () => ({ env: 'DEV' }) }))
vi.mock('sonner', () => ({ toast: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn(), message: vi.fn() }) }))

import { AiEngineCard, holdLogin, MISS_LIMIT, NO_LOGIN } from './aiEngine'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true
const $ = <T extends HTMLElement = HTMLElement>(id: string) => document.querySelector<T>(`[data-testid="${id}"]`)
const until = async (ok: () => unknown, what: string) => {
  for (let i = 0; i < 200; i++) { if (ok()) return; await act(async () => { await new Promise((r) => setTimeout(r, 5)) }) }
  throw new Error(`timed out waiting for ${what}`)
}
const click = async (el: Element | null) => { expect(el).toBeTruthy(); await act(async () => { el!.dispatchEvent(new MouseEvent('click', { bubbles: true })) }) }

let root: Root, host: HTMLDivElement, qc: QueryClient
beforeEach(async () => {
  calls.length = 0; login = { state: 'none' }; engine = 'kiro'; locked = false
  qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  host = document.body.appendChild(document.createElement('div'))
  root = createRoot(host)
  await act(async () => { root.render(<QueryClientProvider client={qc}><AiEngineCard /></QueryClientProvider>) })
  await until(() => $('kiro-connect'), 'the Kiro controls')
})
afterEach(async () => { await act(async () => { root.unmount() }); qc.clear(); host.remove() })

const openSignIn = async () => {
  await click($('kiro-connect'))
  await until(() => $('kiro-code'), 'the sign-in code')
}
/** Every DOM change under <body> while `run` executes. */
const mutationsDuring = async (run: () => Promise<void>) => {
  const seen: MutationRecord[] = []
  const mo = new MutationObserver((m) => { seen.push(...m) })
  mo.observe(document.body, { subtree: true, childList: true, attributes: true, characterData: true })
  await run()
  seen.push(...mo.takeRecords()); mo.disconnect()
  return seen
}

describe('holdLogin', () => {
  it('returns the same object for an identical answer', () => {
    const a = holdLogin(NO_LOGIN, { state: 'waiting', url: 'https://x', code: 'AAAA-BBBB' })
    expect(holdLogin(a, { state: 'waiting', url: 'https://x', code: 'AAAA-BBBB' })).toBe(a)
    expect(holdLogin(NO_LOGIN, { state: 'none' })).toBe(NO_LOGIN)
  })
  it('keeps the link and code while the sign-in runs, even when an answer omits them or says there is none', () => {
    let h = holdLogin(NO_LOGIN, { state: 'starting' })
    expect(h.state).toBe('starting')
    h = holdLogin(h, { state: 'waiting', url: 'https://x', code: 'AAAA-BBBB' })
    h = holdLogin(h, { state: 'starting' })
    expect(h).toMatchObject({ state: 'waiting', url: 'https://x', code: 'AAAA-BBBB' })
    for (let i = 0; i < MISS_LIMIT; i++) h = holdLogin(h, { state: 'none' })
    expect(h).toMatchObject({ state: 'waiting', url: 'https://x', code: 'AAAA-BBBB' })
    expect(holdLogin(h, { state: 'waiting', url: 'https://x', code: 'AAAA-BBBB' }).misses).toBe(0)
    expect(holdLogin(h, { state: 'none' })).toMatchObject({ state: 'failed', url: '', code: '' })      // really gone: say so instead of waiting for ever
  })
  it('drops the link and code when the sign-in ends', () => {
    const h = holdLogin(NO_LOGIN, { state: 'waiting', url: 'https://x', code: 'AAAA-BBBB' })
    expect(holdLogin(h, { state: 'failed', message: 'nope' })).toMatchObject({ state: 'failed', url: '', code: '', message: 'nope' })
    expect(holdLogin(h, { state: 'done' })).toMatchObject({ state: 'done', url: '', code: '' })
  })
})

describe('AI engine card', () => {
  it('shows one card with a Claude | Kiro radiogroup and the selected engine controls', () => {
    const group = document.querySelector('[role="radiogroup"]')!
    expect(group.querySelectorAll('[role="radio"]')).toHaveLength(2)
    expect($('engine-kiro')!.getAttribute('aria-checked')).toBe('true')
    expect($('engine-claude')!.getAttribute('aria-checked')).toBe('false')
    expect($('engine-claude')!.textContent).toContain('connected')                      // Claude stays visible and keeps its connection
    expect(document.querySelectorAll('[data-testid="engine-card"]')).toHaveLength(1)
  })

  it('opens the sign-in as a modal dialog on document.body with the link, the code and a waiting state', async () => {
    await openSignIn()
    const dlg = $('kiro-signin')!
    expect(dlg.parentElement).toBe(document.body)                                          // a portal: nothing in the page can paint over it
    expect(host.contains(dlg)).toBe(false)
    const panel = dlg.querySelector('[role="dialog"]')!
    expect(panel.getAttribute('aria-modal')).toBe('true')
    expect(document.getElementById(panel.getAttribute('aria-labelledby')!)!.textContent).toBe('Sign in to Kiro')
    const open = $<HTMLAnchorElement>('kiro-open')!
    expect(open.textContent).toContain('Open sign-in page')
    expect(open.getAttribute('href')).toBe('https://device.sso.us-east-1.amazonaws.com/?user_code=ABCD-EFGH')
    expect(open.target).toBe('_blank'); expect(open.rel).toContain('noopener')
    expect($('kiro-url')!.textContent).toBe(open.getAttribute('href'))
    expect($('kiro-code')!.textContent).toBe('ABCD-EFGH')
    expect($('kiro-copy')).toBeTruthy()
    expect($('kiro-waiting')!.textContent).toContain('Waiting for you to finish signing in...')
    expect($('kiro-connect')!.textContent).toBe('Show sign-in')
  })

  it('does not touch the DOM or remount anything when polls and refetches bring identical data', async () => {
    await openSignIn()
    const before = { card: $('engine-card'), dlg: $('kiro-signin'), code: $('kiro-code'), open: $('kiro-open'), btn: $('kiro-connect'), sw: $('engine-switch') }
    const polls = calls.filter((c) => c.path === '/copilot/kiro/status').length
    const seen = await mutationsDuring(async () => {
      for (let i = 0; i < 4; i++) await act(async () => { await qc.refetchQueries({ queryKey: ['kiro-status'] }) })
      await act(async () => { await qc.refetchQueries({ queryKey: ['copilot-budget'] }) })
      await act(async () => { await qc.refetchQueries({ queryKey: ['ai-engine'] }) })
      await act(async () => { await qc.invalidateQueries({ queryKey: ['copilot-budget'] }) })
      await act(async () => { await qc.refetchQueries({ queryKey: ['claude-status'] }) })
    })
    expect(calls.filter((c) => c.path === '/copilot/kiro/status').length).toBeGreaterThanOrEqual(polls + 4)
    expect(seen.map((m) => `${m.type} ${(m.target as Element).nodeName} ${m.attributeName || ''}`)).toEqual([])
    const after = { card: $('engine-card'), dlg: $('kiro-signin'), code: $('kiro-code'), open: $('kiro-open'), btn: $('kiro-connect'), sw: $('engine-switch') }
    for (const k of Object.keys(before) as (keyof typeof before)[]) { expect(after[k]).toBe(before[k]); expect(after[k]!.isConnected).toBe(true) }
  })

  it('keeps the link and code when one poll says there is no sign-in (another server worker answered)', async () => {
    await openSignIn()
    const code = $('kiro-code')
    const real = login
    login = { state: 'none' }
    const seen = await mutationsDuring(async () => { await act(async () => { await qc.refetchQueries({ queryKey: ['kiro-status'] }) }) })
    expect(seen).toEqual([])
    login = real
    await act(async () => { await qc.refetchQueries({ queryKey: ['kiro-status'] }) })
    expect($('kiro-code')).toBe(code)
    expect($('kiro-code')!.textContent).toBe('ABCD-EFGH')
  })

  it('Escape and the backdrop close the dialog without cancelling the sign-in', async () => {
    await openSignIn()
    await act(async () => { document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true })) })
    expect($('kiro-signin')).toBeNull()
    await click($('kiro-connect'))                                                       // "Show sign-in" reopens it; no second sign-in is started
    expect($('kiro-code')!.textContent).toBe('ABCD-EFGH')
    await act(async () => { $('kiro-signin-backdrop')!.dispatchEvent(new MouseEvent('mousedown', { bubbles: true })) })
    expect($('kiro-signin')).toBeNull()
    expect(calls.filter((c) => c.path === '/copilot/kiro/login/cancel')).toHaveLength(0)
    expect(calls.filter((c) => c.path === '/copilot/kiro/login/start')).toHaveLength(1)
    expect($('engine-card')!.isConnected).toBe(true)
  })

  it('Cancel stops the sign-in, and a failed sign-in offers Try again', async () => {
    await openSignIn()
    await click($('kiro-cancel'))
    await until(() => !$('kiro-signin'), 'the dialog to close')
    expect(calls.filter((c) => c.path === '/copilot/kiro/login/cancel')).toHaveLength(1)
    login = { state: 'none' }
    await click($('kiro-connect'))
    await until(() => $('kiro-code'), 'the new code')
    login = { state: 'failed', message: 'Kiro sign-in stopped (exit 1)' }
    await act(async () => { await qc.refetchQueries({ queryKey: ['kiro-status'] }) })
    await until(() => $('kiro-signin-stopped'), 'the failed state')
    expect($('kiro-signin-stopped')!.textContent).toContain('Kiro sign-in stopped (exit 1)')
    expect($('kiro-code')).toBeNull()
    await click($('kiro-retry'))
    await until(() => $('kiro-code'), 'the code after Try again')
    expect(calls.filter((c) => c.path === '/copilot/kiro/login/start')).toHaveLength(3)
  })

  it('switching the engine keeps the card mounted and never deletes a connection', async () => {
    const card = $('engine-card')
    await click($('engine-claude'))
    await until(() => $('claude-disconnect'), 'the Claude controls')
    expect($('engine-card')).toBe(card)
    expect($('engine-claude')!.getAttribute('aria-checked')).toBe('true')
    expect($('engine-note')!.textContent).toContain('Token …abcd')
    expect(calls.find((c) => c.path === '/copilot/engine' && c.method === 'PUT')!.body).toEqual({ engine: 'claude' })
    expect(calls.filter((c) => c.method === 'DELETE')).toHaveLength(0)
    await click($('engine-kiro'))
    await until(() => $('kiro-connect'), 'the Kiro controls again')
    expect($('engine-card')).toBe(card)
    expect(calls.filter((c) => c.method === 'DELETE')).toHaveLength(0)
  })

  it('a locked engine disables the choice and says who set it', async () => {
    locked = true
    await act(async () => { await qc.refetchQueries({ queryKey: ['ai-engine'] }) })
    await until(() => $('engine-locked'), 'the lock hint')
    expect($<HTMLButtonElement>('engine-claude')!.disabled).toBe(true)
    expect($('engine-locked')!.textContent).toContain('Set by your administrator')
    await click($('engine-claude'))
    expect(calls.filter((c) => c.method === 'PUT')).toHaveLength(0)
  })
})
