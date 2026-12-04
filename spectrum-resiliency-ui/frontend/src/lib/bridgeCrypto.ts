// Shared by the Studio page and the Claude Bridge extension.
// Every request and reply between them is sealed with AES-256-GCM under the
// signed-in user's bridge key (issued by the Studio, embedded in the user's
// own download). A message also carries a timestamp and nonce so a captured
// one cannot be replayed. Pure JS (noble) because the Studio is served over
// plain http, where the browser's crypto.subtle is not available.
import { gcm } from '@noble/ciphers/aes.js'
import { sha256 } from '@noble/hashes/sha2.js'

const te = new TextEncoder()
const td = new TextDecoder()

export function b64urlToBytes(s: string): Uint8Array {
  const b = atob(s.replace(/-/g, '+').replace(/_/g, '/') + '==='.slice((s.length + 3) % 4))
  return Uint8Array.from(b, (c) => c.charCodeAt(0))
}
export function bytesToB64(u: Uint8Array): string {
  let s = ''
  for (let i = 0; i < u.length; i += 0x8000) s += String.fromCharCode(...u.subarray(i, i + 0x8000))
  return btoa(s)
}
function b64ToBytes(s: string): Uint8Array { return Uint8Array.from(atob(s), (c) => c.charCodeAt(0)) }

export function fingerprint(key: Uint8Array): string {
  return Array.from(sha256(key).slice(0, 6), (b) => b.toString(16).padStart(2, '0')).join('')
}

export type Envelope = { v: 1; iv: string; ct: string }
export const MAX_AGE_MS = 120_000

export function seal(key: Uint8Array, msg: unknown): Envelope {
  const iv = crypto.getRandomValues(new Uint8Array(12))
  const nonce = bytesToB64(crypto.getRandomValues(new Uint8Array(9)))
  const body = te.encode(JSON.stringify({ ts: Date.now(), nonce, msg }))
  return { v: 1, iv: bytesToB64(iv), ct: bytesToB64(gcm(key, iv).encrypt(body)) }
}

/** Throws if the envelope was not sealed with this key, was altered, or is stale. */
export function open<T = any>(key: Uint8Array, env: Envelope, seen?: Set<string>): T {
  if (!env || env.v !== 1) throw new Error('not a bridge message')
  const plain = gcm(key, b64ToBytes(env.iv)).decrypt(b64ToBytes(env.ct))
  const { ts, nonce, msg } = JSON.parse(td.decode(plain))
  if (typeof ts !== 'number' || Math.abs(Date.now() - ts) > MAX_AGE_MS) throw new Error('stale bridge message')
  if (seen) {
    if (seen.has(nonce)) throw new Error('replayed bridge message')
    seen.add(nonce)
    if (seen.size > 2000) seen.delete(seen.values().next().value as string)
  }
  return msg as T
}
