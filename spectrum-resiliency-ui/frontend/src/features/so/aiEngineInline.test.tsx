// @vitest-environment jsdom
// The compact "AI engine" line every AI feature page shows: the person's engine, the same Claude | Kiro switch as the Insight Agent's card,
// whether the chosen engine is connected, and the link to connect it. Switching re-checks the AI features and never deletes a connection.
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const calls: { path: string; method: string; body?: unknown }[] = []
let engine: 'claude' | 'kiro' = 'claude'
let locked = false
const detect = vi.fn()
vi.mock('@/lib/api', () => ({
  api: vi.fn(async (path: string, opts?: { method?: string; body?: { engine?: 'claude' | 'kiro' } }) => {
    const method = opts?.method || 'GET'
    calls.push({ path, method, body: opts?.body })
    if (path !== '/ai/engine') throw new Error(`unexpected request ${method} ${path}`)
    if (method === 'PUT') engine = opts!.body!.engine!
    return { engine, default: 'claude', locked, choice: engine, demo: false, ok: engine === 'claude', reason: engine === 'kiro' ? 'Connect your Kiro account first (Kiro card)' : null,
      connect: { engine, label: engine === 'kiro' ? 'Kiro' : 'Claude', text: `Connect ${engine === 'kiro' ? 'Kiro' : 'Claude'}`, href: '/intelligence/analyst' },
      claude: { connected: true, installed: true }, kiro: { connected: false, installed: true } }
  }),
  store: { get: () => null, set: () => undefined },
}))
vi.mock('@/lib/gleanBridge', () => ({ detect: (...a: unknown[]) => detect(...a) }))
vi.mock('@/lib/env', () => ({ useEnv: () => ({ env: 'DEV' }) }))
vi.mock('sonner', () => ({ toast: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn(), message: vi.fn() }) }))

import { AiEngineInline } from './aiEngine'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true
const $ = <T extends HTMLElement = HTMLElement>(id: string) => document.querySelector<T>(`[data-testid="${id}"]`)
const until = async (ok: () => unknown, what: string) => {
  for (let i = 0; i < 200; i++) { if (ok()) return; await act(async () => { await new Promise((r) => setTimeout(r, 5)) }) }
  throw new Error(`timed out waiting for ${what}`)
}
const click = async (el: Element | null) => { expect(el).toBeTruthy(); await act(async () => { el!.dispatchEvent(new MouseEvent('click', { bubbles: true })) }) }

let root: Root, host: HTMLDivElement, qc: QueryClient
const mount = async () => {
  qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  host = document.body.appendChild(document.createElement('div'))
  root = createRoot(host)
  await act(async () => { root.render(<MemoryRouter><QueryClientProvider client={qc}><AiEngineInline /></QueryClientProvider></MemoryRouter>) })
  await until(() => $('engine-inline-state')?.textContent !== 'Checking', 'the engine state')
}
beforeEach(() => { calls.length = 0; engine = 'claude'; locked = false; detect.mockClear() })
afterEach(async () => { await act(async () => { root.unmount() }); qc.clear(); host.remove() })

describe('AI engine line on the AI feature pages', () => {
  it('shows the label, the current choice and its connection', async () => {
    await mount()
    expect($('engine-inline')!.textContent).toContain('AI engine')
    expect($('engine-inline-claude')!.getAttribute('aria-checked')).toBe('true')
    expect($('engine-inline-state')!.textContent).toBe('Claude connected')
    expect($('engine-inline-connect')).toBeNull()
  })
  it('switching to Kiro saves the choice, re-checks the AI features and offers the link to connect Kiro', async () => {
    await mount()
    await click($('engine-inline-kiro'))
    await until(() => $('engine-inline-connect'), 'the connect link')
    expect(calls.find((c) => c.method === 'PUT')!.body).toEqual({ engine: 'kiro' })
    expect($('engine-inline-kiro')!.getAttribute('aria-checked')).toBe('true')
    expect($('engine-inline-state')!.textContent).toContain('Kiro is not connected')
    expect($('engine-inline-connect')!.textContent).toBe('Connect Kiro')
    expect($('engine-inline-connect')!.getAttribute('href')).toBe('/intelligence/analyst')
    expect(detect).toHaveBeenCalled()
    expect(calls.filter((c) => c.method === 'DELETE')).toHaveLength(0)
  })
  it('cannot be switched when an administrator set the engine for everyone', async () => {
    locked = true
    await mount()
    expect($<HTMLButtonElement>('engine-inline-kiro')!.disabled).toBe(true)
    expect($('engine-inline')!.textContent).toContain('Set by your administrator')
  })
})
