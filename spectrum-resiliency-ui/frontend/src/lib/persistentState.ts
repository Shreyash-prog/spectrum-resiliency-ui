// What a person has typed, picked or fetched on a page is kept until they cancel it or sign out, so moving to another page and back
// (or closing the tab and reopening the app in the same browser) finds the page as it was left.
//
//  - Small values (< 200 KB serialised) live in localStorage; big ones (a parsed workbook, a result table) live in IndexedDB with a
//    marker in localStorage. Everything is keyed by the signed-in person (email), so two people on one browser never see each other's work.
//  - Every entry has a timestamp; anything older than 48 hours is dropped (the same retention rule as server-side files).
//  - Sign-out calls forgetAllState(): every entry of every person is removed. Cancelling a piece of work calls forgetKey/forgetPrefix.
//  - Tokens, passwords and secrets are never written: keys that look like secrets are refused and secret-looking properties are
//    stripped from the value before it is serialised.
//  - Every storage call is guarded: private windows, blocked site data or a full quota just mean "not remembered", never an error.
import { useCallback, useEffect, useRef, useState, type Dispatch, type SetStateAction } from 'react'

const PREFIX = 'so_ps:'
export const MAX_AGE_MS = 48 * 3600_000
export const SMALL_MAX = 200_000          // characters; above this the value goes to IndexedDB
export const BIG_MAX = 12_000_000         // characters; above this it is not kept at all
const SECRET_KEY = /(token|passw|secret|api[_-]?key|authorization|cookie|credential|bearer)/i

let who = ''
const mem = new Map<string, { at: number; v: number; data: unknown }>()
const listeners = new Set<(key: string) => void>()

const ls = (): Storage | null => { try { return window.localStorage } catch { return null } }
/** The keys at this moment. Removing while walking the live list skips entries (browsers reorder it), so always walk a copy. */
const allKeys = (s: Storage): string[] => { const out: string[] = []; for (let i = 0; i < s.length; i++) { const k = s.key(i); if (k) out.push(k) } return out }
const fullKey = (key: string) => `${PREFIX}${who}:${key}`

/** Text that is shaped like a credential, wherever it sits (a token pasted into a prompt, a JWT in a response, a cloud key): it is replaced, not stored. */
const SECRET_VALUE = /\b(?:sk-ant-[\w-]{16,}|sk-[A-Za-z0-9]{32,}|eyJ[\w-]{8,}\.[\w-]{8,}\.[\w-]{8,}|gh[pousr]_[A-Za-z0-9]{30,}|xox[abprs]-[\w-]{16,}|AKIA[0-9A-Z]{16}|AIza[\w-]{30,}|Bearer\s+[\w.~+/=-]{20,})/g
export const maskSecretText = (t: string): string => t.replace(SECRET_VALUE, '[removed]')
/** Remove properties that look like secrets, at any depth, and credential-shaped text inside strings. Pure, used before anything is serialised. */
export function scrub<T>(value: T, depth = 0): T {
  if (typeof value === 'string') return maskSecretText(value) as unknown as T
  if (depth > 12 || value == null || typeof value !== 'object') return value
  if (Array.isArray(value)) return value.map((x) => scrub(x, depth + 1)) as unknown as T
  const out: Record<string, unknown> = {}
  for (const [k, v] of Object.entries(value as Record<string, unknown>)) { if (!SECRET_KEY.test(k)) out[k] = scrub(v, depth + 1) }
  return out as T
}
export const isSecretKey = (key: string) => SECRET_KEY.test(key)

// ---------------------------------------------------------------- IndexedDB (big values)
type Idb = IDBDatabase | null
let dbp: Promise<Idb> | null = null
const openDb = (): Promise<Idb> => {
  if (dbp) return dbp
  dbp = new Promise<Idb>((resolve) => {
    try {
      if (typeof indexedDB === 'undefined') return resolve(null)
      const r = indexedDB.open('so-persist', 1)
      r.onupgradeneeded = () => { r.result.createObjectStore('kv') }
      r.onsuccess = () => resolve(r.result)
      r.onerror = () => resolve(null)
      r.onblocked = () => resolve(null)
    } catch { resolve(null) }
  })
  return dbp
}
async function idb<T>(mode: IDBTransactionMode, fn: (s: IDBObjectStore) => IDBRequest<T> | void): Promise<T | undefined> {
  const db = await openDb()
  if (!db) return undefined
  return new Promise<T | undefined>((resolve) => {
    try {
      const tx = db.transaction('kv', mode)
      const req = fn(tx.objectStore('kv'))
      tx.oncomplete = () => resolve(req ? (req as IDBRequest<T>).result : undefined)
      tx.onerror = () => resolve(undefined); tx.onabort = () => resolve(undefined)
    } catch { resolve(undefined) }
  })
}
const idbPut = (k: string, val: unknown) => idb('readwrite', (s) => s.put(val, k))
const idbDel = (k: string) => idb('readwrite', (s) => s.delete(k))
const idbGet = (k: string) => idb<any>('readonly', (s) => s.get(k))
const idbKeys = () => idb<IDBValidKey[]>('readonly', (s) => s.getAllKeys())

// ---------------------------------------------------------------- the store
const notify = (key: string) => listeners.forEach((l) => l(key))

/** Called when the signed-in person is known (and with '' at sign-out). Entries of anybody else, and expired ones, are removed. */
export async function setPersistUser(email: string, now = Date.now()): Promise<void> {
  const next = (email || '').trim().toLowerCase()
  if (next === who) return
  who = next
  mem.clear()
  if (!who) return                                        // nobody known (loading, or signed out): keep storage as it is; sign-out calls forgetAllState()
  const s = ls()
  const mine = `${PREFIX}${who}:`
  if (s) {
    for (const k of allKeys(s)) {
      if (!k.startsWith(PREFIX)) continue
      if (!k.startsWith(mine)) { s.removeItem(k); void idbDel(k); continue }          // another person's entry left in this browser
      try {
        const e = JSON.parse(s.getItem(k) || '')
        if (!e.at || now - e.at > MAX_AGE_MS) { s.removeItem(k); void idbDel(k); continue }
        if (!e.big) mem.set(k.slice(mine.length), { at: e.at, v: e.v ?? 1, data: e.data })
      } catch { s.removeItem(k) }
    }
  }
  const keys = ((await idbKeys()) || []).map(String)
  for (const k of keys) {
    if (!k.startsWith(mine)) { void idbDel(k); continue }
    const e = await idbGet(k)
    if (!e || !e.at || now - e.at > MAX_AGE_MS) { void idbDel(k); continue }
    mem.set(k.slice(mine.length), { at: e.at, v: e.v ?? 1, data: e.data }); notify(k.slice(mine.length))
  }
}

export function loadState<T>(key: string, version = 1, now = Date.now()): T | undefined {
  const e = mem.get(key)
  if (!e || e.v !== version || now - e.at > MAX_AGE_MS) return undefined
  return e.data as T
}

export function saveState(key: string, value: unknown, version = 1, now = Date.now()): boolean {
  if (!who || isSecretKey(key)) return false
  let raw = ''
  try { raw = JSON.stringify({ at: now, v: version, data: scrub(value) }) } catch { return false }
  if (raw.length > BIG_MAX) return false
  const clean = JSON.parse(raw)
  mem.set(key, { at: now, v: version, data: clean.data })
  const s = ls(); const fk = fullKey(key)
  if (raw.length > SMALL_MAX) {
    try { s?.setItem(fk, JSON.stringify({ at: now, v: version, big: 1 })) } catch { /* quota: the marker is optional */ }
    void idbPut(fk, { at: now, v: version, data: clean.data })
    return true
  }
  try { s?.setItem(fk, raw); void idbDel(fk); return true } catch { try { s?.removeItem(fk) } catch { /* ignore */ } return false }   // quota or private window: it is just not remembered (and an older stored copy must not come back after a reload)
}

export function forgetKey(key: string): void {
  mem.delete(key)
  const fk = fullKey(key)
  try { ls()?.removeItem(fk) } catch { /* ignore */ }
  void idbDel(fk)
  notify(key)
}
export function forgetPrefix(prefix: string): void {
  for (const k of [...mem.keys()]) if (k.startsWith(prefix)) forgetKey(k)
  const s = ls(); const p = fullKey(prefix)
  if (s) for (const k of allKeys(s)) { if (k.startsWith(p)) { s.removeItem(k); void idbDel(k) } }
}
/** Sign-out: every entry of every person, in localStorage and IndexedDB. */
export function forgetAllState(): void {
  mem.clear(); who = ''
  const s = ls()
  if (s) for (const k of allKeys(s)) { if (k.startsWith(PREFIX)) s.removeItem(k) }
  void idbKeys().then((ks) => (ks || []).forEach((k) => void idbDel(String(k))))
}
export const keysWithPrefix = (prefix: string): string[] => [...mem.keys()].filter((k) => k.startsWith(prefix))

// ---------------------------------------------------------------- the hook: a drop-in for useState
export type PersistOptions = { version?: number; debounceMs?: number; skip?: boolean }
/**
 * Like useState, but the value is restored from the last visit (same person, under 48 h) and saved as it changes.
 * Use a unique key per piece of state ("s2tm.review.rows"). Only values that survive JSON are kept (no File, no functions).
 */
export function usePersistentState<T>(key: string, initial: T | (() => T), opts: PersistOptions = {}): [T, Dispatch<SetStateAction<T>>, () => void] {
  const { version = 1, debounceMs = 350, skip = false } = opts
  const restored = useRef(false)
  const [value, setValue] = useState<T>(() => {
    const saved = skip ? undefined : loadState<T>(key, version)
    if (saved !== undefined) { restored.current = true; return saved }
    return typeof initial === 'function' ? (initial as () => T)() : initial
  })
  const touched = useRef(restored.current)
  const ready = useRef(!skip)
  const set: Dispatch<SetStateAction<T>> = useCallback((v) => { touched.current = true; setValue(v) }, [])
  // a big value arrives from IndexedDB a moment after the page mounted: take it unless the person already changed something
  useEffect(() => {
    if (skip) return
    const on = (k: string) => { if (k !== key || touched.current) return; const s = loadState<T>(key, version); if (s !== undefined) { restored.current = true; touched.current = true; setValue(s) } }
    listeners.add(on)
    return () => { listeners.delete(on) }
  }, [key, version, skip])
  useEffect(() => {
    if (!ready.current || !touched.current) return          // never overwrite a stored value with the default before the person touched the page
    const t = window.setTimeout(() => { saveState(key, value, version) }, debounceMs)
    return () => window.clearTimeout(t)
  }, [key, value, version, debounceMs])
  const latest = useRef(value); latest.current = value
  useEffect(() => () => { if (ready.current && touched.current) saveState(key, latest.current, version) }, [key, version])   // leaving the page: save what was typed in the last moments
  const forget = useCallback(() => { forgetKey(key); touched.current = false }, [key])
  return [value, set, forget]
}
