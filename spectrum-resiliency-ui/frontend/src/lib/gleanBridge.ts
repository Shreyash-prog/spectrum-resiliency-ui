// The transport behind the reliability tests, the Verity loop, the S2TM review and the AI chat.
// Glean has been decommissioned: these features ask the person's AI engine on the server. The engine is the same choice as the Insight Agent's
// (Claude with the person's own token, or Kiro with their own sign-in; one switch for every AI feature). No browser extension, no shared key.
// The file keeps its old name and exports so every caller keeps working.
// In demo mode a sample responder on the server answers instead so the features can be tried end to end.
import { useEffect, useSyncExternalStore } from 'react'
import { api, ApiError } from './api'

export type BridgeState = 'checking' | 'connected' | 'missing' | 'demo'
export type AiEngine = 'claude' | 'kiro'
export type ConnectTarget = { engine: AiEngine; label: string; text: string; href: string }
type Info = { available: boolean; reason: string | null; demo: boolean; engine?: AiEngine; label?: string; connect?: ConnectTarget; locked?: boolean }
const LABELS: Record<AiEngine, string> = { claude: 'Claude', kiro: 'Kiro' }
type Snapshot = { state: BridgeState; info: Info | null; busy: boolean }

let snap: Snapshot = { state: 'checking', info: null, busy: false }
const subs = new Set<() => void>()
const set = (p: Partial<Snapshot>) => { snap = { ...snap, ...p }; subs.forEach((f) => f()) }
let started = false
let inflight = 0                                    // asks in flight: `busy` stays true until the last one finishes

/** The name of the engine that answers for this person right now ('Claude' or 'Kiro'). Wording on every AI page follows it. */
export const aiName = (): string => snap.info?.label || LABELS[snap.info?.engine || 'claude']
/** Where the person connects the engine they chose (the Insight Agent's AI engine card). */
export const aiConnect = (): ConnectTarget => snap.info?.connect || { engine: snap.info?.engine || 'claude', label: aiName(), text: `Connect ${aiName()}`, href: '/intelligence/analyst' }

/** Ask the server whether the person's engine (Claude or Kiro) can answer for them: it is connected and installed (or the demo responder is on). */
export async function detect(): Promise<BridgeState> {
  try {
    const s = await api<{ ok: boolean; demo: boolean; reason: string | null; engine?: AiEngine; engine_label?: string; connect?: ConnectTarget; locked?: boolean }>('/ai/claude/status')
    set({ info: { available: s.ok, reason: s.reason, demo: s.demo, engine: s.engine || 'claude', label: s.engine_label || LABELS[s.engine || 'claude'], connect: s.connect, locked: s.locked }, state: s.demo ? 'demo' : s.ok ? 'connected' : 'missing' })
  } catch (e) {
    set({ info: { ...(snap.info || { demo: false }), available: false, reason: (e as Error).message, demo: false }, state: 'missing' })
  }
  return snap.state
}

let listening = false
const onFocus = () => { if (snap.state === 'missing') void detect() }
const onVisible = () => { if (!document.hidden && snap.state === 'missing') void detect() }
export async function startBridge() {
  if (started) return
  started = true
  await detect()
  if (!listening) {                                  // once per page, however many times the person signs in; stopBridge removes them
    listening = true
    window.addEventListener('focus', onFocus)
    document.addEventListener('visibilitychange', onVisible)
  }
}

export function stopBridge() {
  started = false
  if (listening) { listening = false; window.removeEventListener('focus', onFocus); document.removeEventListener('visibilitychange', onVisible) }
  inflight = 0
  snap = { state: 'checking', info: null, busy: false }
}

export function useBridge(): Snapshot {
  const s = useSyncExternalStore((f) => { subs.add(f); return () => subs.delete(f) }, () => snap)
  // The engine may have been connected or switched somewhere else since the last check (the Insight Agent, another tab): look again whenever a page that needs it is shown.
  useEffect(() => { if (snap.state !== 'connected' && snap.state !== 'demo') void detect() }, [])
  return s
}
export const bridgeSnapshot = () => snap

export type AskOpts = { newChat?: boolean; endMarker?: string; timeoutMs?: number; onPartial?: (t: string) => void; role?: string; signal?: AbortSignal }
export type AskResult = { ok: boolean; text?: string; error?: string; ms?: number; via: 'claude' | 'kiro' | 'demo' }

const notReady = () => `Connect ${aiName()} first (Insight Agent, AI engine). Reliability tests and the S2TM review run on the AI engine you chose, with your own account.`

/** Ask the person's engine (Claude or Kiro), or the demo responder in demo mode. Failures come back as { ok: false, error } so callers retry the same way as before. */
export async function ask(prompt: string, o: AskOpts = {}, file?: { name: string; mime: string; base64: string }): Promise<AskResult> {
  if (snap.state === 'checking' || snap.state === 'missing') await detect()   // a token connected in the Insight Agent since the last check counts at once
  const t0 = performance.now()
  if (snap.state === 'demo') {
    let r: { text: string }
    try { r = await api<{ text: string }>('/verity/demo-reply', { body: { prompt, role: o.role || 'chat' } }) }
    catch (e) { return { ok: false, error: (e as Error).message, ms: Math.round(performance.now() - t0), via: 'demo' } }
    if (o.onPartial) for (const n of [0.3, 0.65]) { o.onPartial(r.text.slice(0, Math.round(r.text.length * n))); await new Promise((res) => setTimeout(res, 120)) }
    return { ok: true, text: r.text, ms: Math.round(performance.now() - t0), via: 'demo' }
  }
  const via: AiEngine = snap.info?.engine || 'claude'
  if (snap.state !== 'connected') return { ok: false, error: snap.info?.reason || notReady(), via }
  inflight++; set({ busy: true })
  try {
    const r = await api<{ text: string; ms: number }>('/ai/claude/ask', { body: { prompt, role: o.role || 'chat', timeout_sec: Math.round((o.timeoutMs || 600_000) / 1000), file }, signal: o.signal })
    o.onPartial?.(r.text)
    return { ok: true, text: r.text, ms: r.ms, via }
  } catch (e) {
    if (e instanceof ApiError && e.status === 409) set({ state: 'missing', info: { ...(snap.info || {}), available: false, reason: e.message, demo: false } })
    return { ok: false, error: (e as Error).message, ms: Math.round(performance.now() - t0), via }
  } finally { inflight = Math.max(0, inflight - 1); set({ busy: inflight > 0 }) }
}

/** Older callers sent messages to the extension. The one still in use is the file upload for the S2TM review. */
export async function bridgeRequest(msg: Record<string, unknown>): Promise<{ ok: boolean; result?: string; error?: string }> {
  if (msg.type === 'runPromptWithFile') {
    const r = await ask(String(msg.prompt || ''), { role: 's2tm' }, { name: String(msg.fileName || 'document'), mime: String(msg.mimeType || ''), base64: String(msg.fileBase64 || '') })
    return { ok: r.ok, result: r.text, error: r.error }
  }
  if (msg.type === 'runPrompt') {
    const r = await ask(String(msg.prompt || ''), { role: 'chat' })
    return { ok: r.ok, result: r.text, error: r.error }
  }
  return { ok: false, error: 'This action is not needed any more: the AI engine runs on the server.' }
}
