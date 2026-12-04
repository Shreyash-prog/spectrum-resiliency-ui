// HTTP client. Spectrum One: the session lives in an HttpOnly cookie set by the server
// (X-SO-Client: web); scripts never see the token and nothing is written to localStorage.
// Unsafe requests echo the readable so_csrf cookie in X-CSRF-Token (double-submit).
// The environment is still sent per request (X-EH-Env).

export const TOKEN_KEY = 'cox_eh_token'
export const USER_KEY = 'cox_eh_user'
export const ENV_KEY = 'cox_eh_env'
const BASE = '/api/v1'

export class ApiError extends Error {
  status: number
  detail: unknown
  constructor(status: number, message: string, detail?: unknown) {
    super(message)
    this.status = status
    this.detail = detail
  }
}

function safeGet(key: string): string | null {
  try { return localStorage.getItem(key) } catch { return null }
}
function safeSet(key: string, value: string | null) {
  try { value === null ? localStorage.removeItem(key) : localStorage.setItem(key, value) } catch { /* private mode */ }
}

export function csrfToken(): string {
  const m = document.cookie.match(/(?:^|;\s*)so_csrf=([^;]+)/)
  return m ? decodeURIComponent(m[1]) : ''
}

// Legacy token API kept for callers that still reference it: it never persists a token any more.
let sessionHint: string | null = null
export const store = {
  token: () => sessionHint,
  setToken: (t: string | null) => { sessionHint = t; safeSet(TOKEN_KEY, null) },
  env: () => safeGet(ENV_KEY),
  setEnv: (e: string) => safeSet(ENV_KEY, e),
  get: safeGet,
  set: safeSet,
}

export function errorMessage(detail: unknown, fallback = 'Request failed'): string {
  if (!detail) return fallback
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) return detail.map((d) => errorMessage(d)).join('; ')
  if (typeof detail === 'object') {
    const d = detail as Record<string, unknown>
    if (typeof d.message === 'string') {
      const issues = Array.isArray(d.issues) ? ` - ${(d.issues as string[]).join('; ')}` : ''
      return d.message + issues
    }
    if (d.detail) return errorMessage(d.detail, fallback)
    if (Array.isArray(d.errors)) {
      return (d.errors as { loc?: unknown[]; msg?: string }[])
        .map((e) => `${(e.loc || []).slice(1).join('.')}: ${e.msg}`).join('; ')
    }
    if (d.validation) {
      const v = d.validation as { issues?: { field: string; message: string }[] }
      return (v.issues || []).map((i) => `${i.field}: ${i.message}`).join('; ') || fallback
    }
  }
  return fallback
}

let onUnauthorized: ((message: string) => void) | null = null
export function setUnauthorizedHandler(fn: (message: string) => void) {
  onUnauthorized = fn
}

type Opts = { method?: string; body?: unknown; query?: Record<string, unknown>; form?: FormData; signal?: AbortSignal; env?: string }

let onMoveRequired: (() => void | Promise<void>) | null = null
let moveHandling = false
/** An account that is due to move to its Spectrum email gets 428 MIGRATE_REQUIRED from every call: the app takes the person to the move step.
 *  Several calls are usually in flight when it starts, so the handler runs once (one /auth/me, one redirect) until it has finished. */
export function setMoveRequiredHandler(fn: (() => void | Promise<void>) | null) { onMoveRequired = fn }
export function runMoveRequired(): void {
  if (!onMoveRequired || moveHandling) return
  moveHandling = true
  Promise.resolve().then(() => onMoveRequired?.()).catch(() => undefined).finally(() => { window.setTimeout(() => { moveHandling = false }, 1500) })
}
export const isMoveRequired = (detail: unknown) => !!detail && typeof detail === 'object' && (detail as { code?: string }).code === 'MIGRATE_REQUIRED'

export async function api<T = unknown>(path: string, opts: Opts = {}): Promise<T> {
  const url = new URL(BASE + path, window.location.origin)
  for (const [k, v] of Object.entries(opts.query || {})) {
    if (Array.isArray(v)) v.forEach((x) => url.searchParams.append(k, String(x)))
    else if (v !== undefined && v !== null && v !== '') url.searchParams.set(k, String(v))
  }
  const headers: Record<string, string> = { Accept: 'application/json', 'X-SO-Client': 'web' }
  const method = opts.method || (opts.form || opts.body !== undefined ? 'POST' : 'GET')
  if (method !== 'GET') headers['X-CSRF-Token'] = csrfToken()
  const env = opts.env || store.env()
  if (env) headers['X-EH-Env'] = env
  let body: BodyInit | undefined
  if (opts.form) body = opts.form
  else if (opts.body !== undefined) {
    headers['Content-Type'] = 'application/json'
    body = JSON.stringify(opts.body)
  }
  let res: Response
  try {
    res = await fetch(url.toString(), { method, headers, body, signal: opts.signal, credentials: 'same-origin' })
  } catch (e) {
    if ((e as Error).name === 'AbortError') throw e
    throw new ApiError(0, 'Cannot reach the Resiliency Studio service. Check your network or VPN.')
  }
  const text = await res.text()
  let data: unknown = undefined
  if (text) {
    try { data = JSON.parse(text) } catch { data = text }
  }
  if (!res.ok) {
    const detail = (data as { detail?: unknown })?.detail ?? data
    const msg = errorMessage(detail, `${res.status} ${res.statusText}`)
    if (res.status === 401 && !path.startsWith('/auth/login') && onUnauthorized) onUnauthorized(msg)
    if (res.status === 428 && isMoveRequired(detail)) runMoveRequired()
    throw new ApiError(res.status, msg, detail)
  }
  return data as T
}

export async function apiBlob(path: string, opts: Opts = {}): Promise<Blob> {
  return (await apiFile(path, opts)).blob
}

/** Like apiBlob, with the response headers (the export service reports the saved file's id and url there). */
export async function apiFile(path: string, opts: Opts = {}): Promise<{ blob: Blob; headers: Headers }> {
  const url = new URL(BASE + path, window.location.origin)
  for (const [k, v] of Object.entries(opts.query || {})) if (v != null && v !== '') url.searchParams.set(k, String(v))
  const headers: Record<string, string> = { 'X-SO-Client': 'web' }
  const method = opts.method || (opts.body ? 'POST' : 'GET')
  if (method !== 'GET') headers['X-CSRF-Token'] = csrfToken()
  const env = store.env()
  if (env) headers['X-EH-Env'] = env
  if (opts.body) headers['Content-Type'] = 'application/json'
  const res = await fetch(url.toString(), { method, headers, body: opts.body ? JSON.stringify(opts.body) : undefined, credentials: 'same-origin' })
  if (!res.ok) {
    let detail: unknown
    try { detail = (await res.json())?.detail } catch { /* not JSON */ }
    throw new ApiError(res.status, errorMessage(detail, `${res.status} ${res.statusText}`), detail)
  }
  return { blob: await res.blob(), headers: res.headers }
}
