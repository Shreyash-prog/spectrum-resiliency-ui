// Glean Bridge v1 - background service worker.
//
// Studio page --postMessage--> studio.js (relay) --runtime--> here --tabs--> glean.js
//
// What changed from the 0.0.2 prototype:
// - Only the Studio that issued this copy can use it: requests must decrypt
//   under the user's key (AES-256-GCM, timestamp + nonce against replay).
// - Prompts are queued, so the chat and the QA agents never collide.
// - No fixed sleeps: we poll Glean's page until the editor is ready.
// - Glean runs in its own window, so the Studio tab keeps focus.
// - The debugger stays attached while the queue is busy (one banner, faster)
//   and detaches 20 s after the last prompt.
// - Replies stream back as partial text; an end marker finishes early.
import { b64urlToBytes, fingerprint, open, seal, type Envelope } from '../../src/lib/bridgeCrypto'

declare const chrome: any
const VERSION = '1.0.3'

type Config = { baseUrl: string; studioOrigin: string; key: string; user: string; issued: string; selectors?: Record<string, string> }
let cfg: Config | null = null
let KEY: Uint8Array | null = null
const seen = new Set<string>()

async function config(): Promise<Config> {
  if (cfg) return cfg
  const base: Config = await (await fetch(chrome.runtime.getURL('config.json'))).json()
  const { overrides } = await chrome.storage.local.get('overrides')
  const c: Config = { ...base, ...(overrides || {}), key: base.key, studioOrigin: base.studioOrigin }
  KEY = b64urlToBytes(c.key)
  cfg = c
  return c
}

// ------------------------------------------------------------------ queue
type Job = { id: string; prompt: string; newChat?: boolean; endMarker?: string; timeoutMs?: number; file?: { name: string; base64: string; mime: string }; tabId: number; cancelled?: boolean }
const queue: Job[] = []
let running: Job | null = null

function enqueue(job: Job): Promise<any> {
  return new Promise((resolve) => {
    queue.push(Object.assign(job, { resolve }))
    pump()
  })
}

async function pump() {
  if (running || !queue.length) return
  const job: any = queue.shift()
  running = job
  const t0 = Date.now()
  try {
    const text = await runJob(job)
    job.resolve({ ok: true, result: text, ms: Date.now() - t0 })
  } catch (e: any) {
    job.resolve({ ok: false, error: e?.message || String(e), ms: Date.now() - t0 })
  } finally {
    running = null
    scheduleDetach()
    pump()
  }
}

// ------------------------------------------------------------------ glean window
/** Glean's chat page (https://app.glean.com/chat) rather than its home page; a configured path is kept. */
function chatUrl(base: string) {
  const u = new URL(base)
  if (u.pathname === '/' || u.pathname === '') u.pathname = '/chat'
  return u.toString()
}

async function gleanTab(fresh: boolean): Promise<{ tab: any; stale: string | null }> {
  const c = await config()
  const { gleanTabId } = await chrome.storage.session.get('gleanTabId')
  // only ever our own tab: never type into a Glean tab the user is working in
  let tab = gleanTabId ? await chrome.tabs.get(gleanTabId).catch(() => null) : null
  const url = chatUrl(c.baseUrl)
  if (!tab) {
    const win = await chrome.windows.create({ url, focused: false, width: 980, height: 900 })
    tab = win.tabs[0]
    fresh = false
  }
  // the page about to be replaced: its content script keeps answering for a moment after
  // tabs.update, and a prompt sent to it would be lost ("Receiving end does not exist")
  let stale: string | null = null
  if (fresh) {
    stale = (await chrome.tabs.sendMessage(tab.id, { type: 'status' }).catch(() => null))?.page || null
    await chrome.tabs.update(tab.id, { url })
  }
  await chrome.storage.session.set({ gleanTabId: tab.id })
  await waitLoaded(tab.id, 60_000, stale)
  return { tab, stale }
}

/** Wait for the Glean tab to finish loading. Polls instead of waiting for an onUpdated
 *  event, which can fire before a listener is attached when the page loads fast. */
async function waitLoaded(tabId: number, ms: number, stale: string | null = null): Promise<void> {
  const end = Date.now() + ms
  while (Date.now() < end) {
    const t = await chrome.tabs.get(tabId).catch(() => null)
    if (!t) throw new Error('The Glean tab was closed.')
    const st = await chrome.tabs.sendMessage(tabId, { type: 'status' }).catch(() => null)
    if (stale && (!st || st.page === stale)) { await sleep(200); continue }   // still the old page, or the new one has not started
    if (st) return                                                            // the new page's content script is answering
    if (!stale && t.status === 'complete' && t.url && !t.url.startsWith('about:')) return
    await sleep(200)
  }
  throw new Error('Glean did not load in time')
}

async function toGlean(tabId: number, msg: any): Promise<any> {
  let r: any
  try {
    r = await chrome.tabs.sendMessage(tabId, msg)
  } catch (e: any) {
    // the Glean page reloaded under us: wait for the new one and try once more (not mid-answer)
    if (!/Receiving end does not exist|message port closed|message channel closed|Could not establish connection/i.test(e?.message || '') || ['wait', 'attachFile'].includes(msg?.type)) throw e
    await waitReady(tabId)
    if (msg?.type !== 'prepare' && msg?.type !== 'status') await chrome.tabs.sendMessage(tabId, { type: 'prepare', selectors: cfg?.selectors }).catch(() => null)
    r = await chrome.tabs.sendMessage(tabId, msg)
  }
  if (r?.error) throw new Error(r.error)
  return r
}

/** Poll the page until Glean's editor is there (replaces the old 1.2 s sleeps). */
async function waitReady(tabId: number, ms = 45_000, stale: string | null = null) {
  const end = Date.now() + ms
  let last: any = null
  while (Date.now() < end) {
    last = await chrome.tabs.sendMessage(tabId, { type: 'status' }).catch(() => null)
    if (last?.ready && (!stale || last.page !== stale)) return last
    await sleep(250)
  }
  if (last && last.signedIn === false) throw new Error('Sign in to Glean in the Glean window, then try again.')
  throw new Error('Glean chat box not found. Open Glean once and check you are signed in.')
}

// ------------------------------------------------------------------ CDP input
let attached: number | null = null
let detachTimer: any = null
async function attach(tabId: number) {
  clearTimeout(detachTimer)
  if (attached === tabId) return
  if (attached != null) await chrome.debugger.detach({ tabId: attached }).catch(() => {})
  await chrome.debugger.attach({ tabId }, '1.3')
  attached = tabId
}
function scheduleDetach() {
  clearTimeout(detachTimer)
  detachTimer = setTimeout(async () => {
    if (attached != null && !running && !queue.length) { await chrome.debugger.detach({ tabId: attached }).catch(() => {}); attached = null }
  }, 20_000)
}
chrome.debugger.onDetach.addListener(() => { attached = null })

async function key(tabId: number, k: string, code: string, vk: number, modifiers = 0) {
  const t = { tabId }
  await chrome.debugger.sendCommand(t, 'Input.dispatchKeyEvent', { type: 'keyDown', key: k, code, windowsVirtualKeyCode: vk, nativeVirtualKeyCode: vk, modifiers })
  await chrome.debugger.sendCommand(t, 'Input.dispatchKeyEvent', { type: 'keyUp', key: k, code, windowsVirtualKeyCode: vk, nativeVirtualKeyCode: vk, modifiers })
}

async function typeAndSubmit(tabId: number, prompt: string) {
  await attach(tabId)
  const mac = (await chrome.runtime.getPlatformInfo()).os === 'mac'
  await key(tabId, 'a', 'KeyA', 65, mac ? 4 : 2)          // select all, then clear
  await key(tabId, 'Backspace', 'Backspace', 8)
  await chrome.debugger.sendCommand({ tabId }, 'Input.insertText', { text: prompt })
  const sample = prompt.slice(-40)
  await toGlean(tabId, { type: 'waitInputHas', sample })
  const sent = async (ms?: number) => (await toGlean(tabId, { type: 'submitted', sample, waitMs: ms }))?.ok
  // 1. Enter, as a raw key (works in the chat view's editor)
  await key(tabId, 'Enter', 'Enter', 13)
  if (await sent()) return
  // 2. Enter as a full key press with its character (some composers submit on keypress)
  const t = { tabId }
  await chrome.debugger.sendCommand(t, 'Input.dispatchKeyEvent', { type: 'keyDown', key: 'Enter', code: 'Enter', windowsVirtualKeyCode: 13, nativeVirtualKeyCode: 13, text: '\r', unmodifiedText: '\r' })
  await chrome.debugger.sendCommand(t, 'Input.dispatchKeyEvent', { type: 'keyUp', key: 'Enter', code: 'Enter', windowsVirtualKeyCode: 13, nativeVirtualKeyCode: 13 })
  if (await sent()) return
  // 3. a real mouse click on the Ask / send button next to the box
  const b = await toGlean(tabId, { type: 'sendButton' })
  if (b?.found) {
    for (const type of ['mouseMoved', 'mousePressed', 'mouseReleased']) {
      await chrome.debugger.sendCommand(t, 'Input.dispatchMouseEvent', { type, x: b.x, y: b.y, button: type === 'mouseMoved' ? 'none' : 'left', clickCount: type === 'mouseMoved' ? 0 : 1 })
    }
    if (await sent(2500)) return
    // 4. last resort: click it from inside the page
    await toGlean(tabId, { type: 'sendButton', click: true })
    if (await sent(2500)) return
  }
  // 5. Ctrl+Enter (some composers send with it)
  await key(tabId, 'Enter', 'Enter', 13, mac ? 4 : 2)
  if (await sent()) return
  throw new Error(b?.found ? `Glean did not send the prompt (tried Enter, Ctrl+Enter and the "${b.label || 'send'}" button). Send it in the Glean tab, or update the bridge.`
    : 'Glean did not send the prompt and no send button was found next to the chat box. Send it in the Glean tab, or update the bridge.')
}

// ------------------------------------------------------------------ one prompt
async function runJob(job: Job): Promise<string> {
  const { tab, stale } = await gleanTab(!!job.newChat)
  await waitReady(tab.id, 45_000, stale)
  if (job.cancelled) throw new Error('Cancelled')
  await toGlean(tab.id, { type: 'prepare', selectors: cfg?.selectors })
  if (job.file) await toGlean(tab.id, { type: 'attachFile', ...job.file })
  await typeAndSubmit(tab.id, job.prompt)
  const r = await toGlean(tab.id, { type: 'wait', jobId: job.id, endMarker: job.endMarker, timeoutMs: job.timeoutMs || 240_000 })
  return r.text
}

// partial text from glean.js -> the Studio tab that asked
chrome.runtime.onMessage.addListener((m: any, sender: any) => {
  if (m?.type === 'partial' && running && running.id === m.jobId && KEY) {
    chrome.tabs.sendMessage(running.tabId, { type: 'progress', id: m.jobId, env: seal(KEY, { text: m.text }) }).catch(() => {})
  }
  return false
})

chrome.runtime.onMessage.addListener((m: any, sender: any, reply: (r: any) => void) => {
  if (m?.type !== 'studio-req') return false
  handleStudio(m, sender).then(reply)
  return true
})

async function handleStudio(m: { env: Envelope }, sender: any) {
  const c = await config()
  if (!sender?.tab?.url || new URL(sender.tab.url).origin !== c.studioOrigin) return { error: 'This page is not the Studio that issued the bridge.' }
  let msg: any
  try { msg = open(KEY!, m.env, seen) } catch (e: any) {
    return { error: `Bridge key mismatch (${e?.message}). Download the bridge again from the Studio while signed in as yourself.` }
  }
  const out = await dispatch(msg, sender.tab.id)
  return { env: seal(KEY!, out) }
}

async function dispatch(msg: any, studioTabId: number): Promise<any> {
  const c = await config()
  switch (msg.type) {
    case 'ping': {
      const { gleanTabId } = await chrome.storage.session.get('gleanTabId')
      const tab = gleanTabId ? await chrome.tabs.get(gleanTabId).catch(() => null) : null
      const st = tab ? await chrome.tabs.sendMessage(tab.id, { type: 'status' }).catch(() => null) : null
      return { ok: true, version: VERSION, user: c.user, baseUrl: c.baseUrl, glean: { open: !!tab, ready: !!st?.ready, signedIn: st?.signedIn ?? null }, busy: !!running, queued: queue.length }
    }
    case 'openGlean': {
      const { tab } = await gleanTab(false)
      await chrome.windows.update(tab.windowId, { focused: true })
      return { ok: true }
    }
    case 'runPrompt':
    case 'runPromptWithFile':
      return enqueue({ id: msg.jobId || crypto.randomUUID(), prompt: String(msg.prompt || ''), newChat: msg.newChat, endMarker: msg.endMarker, timeoutMs: msg.timeoutMs, tabId: studioTabId,
        file: msg.fileBase64 ? { name: msg.fileName, base64: msg.fileBase64, mime: msg.mimeType } : undefined })
    case 'cancel': {
      const q = queue.findIndex((j) => j.id === msg.jobId)
      if (q >= 0) { const [j]: any = queue.splice(q, 1); j.resolve({ ok: false, error: 'Cancelled' }) }
      const cur = running as Job | null
      if (cur && cur.id === msg.jobId) {
        cur.cancelled = true
        const { gleanTabId } = await chrome.storage.session.get('gleanTabId')
        if (gleanTabId) chrome.tabs.sendMessage(gleanTabId, { type: 'cancel', jobId: msg.jobId }).catch(() => {})
      }
      return { ok: true }
    }
    case 'configure': {
      const overrides: any = {}
      if (msg.baseUrl && /^https:\/\/[a-z0-9.-]+\.glean\.com\/?/i.test(msg.baseUrl)) overrides.baseUrl = msg.baseUrl.replace(/\/+$/, '/')
      if (msg.selectors && typeof msg.selectors === 'object') overrides.selectors = msg.selectors
      await chrome.storage.local.set({ overrides })
      cfg = null
      return { ok: true }
    }
    default:
      return { ok: false, error: `unknown request ${msg.type}` }
  }
}

// relay announces itself with this (only the issuing Studio gets an answer)
chrome.runtime.onMessage.addListener((m: any, sender: any, reply: (r: any) => void) => {
  if (m?.type !== 'hello-info') return false
  config().then((c) => reply(sender?.tab?.url && new URL(sender.tab.url).origin === c.studioOrigin ? { user: c.user, fp: fingerprint(KEY!), studio: c.studioOrigin } : null))
  return true
})

// popup status
chrome.runtime.onMessage.addListener((m: any, _s: any, reply: (r: any) => void) => {
  if (m?.type !== 'popup-status') return false
  config().then(async (c) => reply({ version: VERSION, user: c.user, studio: c.studioOrigin, baseUrl: c.baseUrl, fp: fingerprint(KEY!), busy: !!running, queued: queue.length }))
  return true
})
chrome.runtime.onMessage.addListener((m: any, _s: any, reply: (r: any) => void) => {
  if (m?.type !== 'popup-run') return false
  enqueue({ id: crypto.randomUUID(), prompt: m.prompt, tabId: -1 }).then(reply)
  return true
})

function sleep(ms: number) { return new Promise((r) => setTimeout(r, ms)) }
