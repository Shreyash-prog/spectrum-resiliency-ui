// Deep get / set / unset on plain JSON objects using dotted paths.
/* eslint-disable @typescript-eslint/no-explicit-any */

export type Json = any

export function getPath(obj: Json, path: string): Json {
  if (!path) return obj
  let cur = obj
  for (const p of path.split('.')) {
    if (cur == null || typeof cur !== 'object') return undefined
    cur = cur[p]
  }
  return cur
}

export function setPath<T extends Json>(obj: T, path: string, value: Json): T {
  const parts = path.split('.').filter(Boolean)
  const root: Json = Array.isArray(obj) ? [...obj] : { ...(obj || {}) }
  let cur = root
  for (let i = 0; i < parts.length - 1; i++) {
    const p = parts[i]
    const next = cur[p]
    cur[p] = next && typeof next === 'object' && !Array.isArray(next) ? { ...next } : {}
    cur = cur[p]
  }
  cur[parts[parts.length - 1]] = value
  return root
}

export function unsetPath<T extends Json>(obj: T, path: string): T {
  const parts = path.split('.').filter(Boolean)
  if (getPath(obj, path) === undefined) return obj
  const root: Json = { ...(obj || {}) }
  let cur = root
  for (let i = 0; i < parts.length - 1; i++) {
    cur[parts[i]] = { ...cur[parts[i]] }
    cur = cur[parts[i]]
  }
  delete cur[parts[parts.length - 1]]
  // prune now-empty parents
  for (let depth = parts.length - 1; depth > 0; depth--) {
    const parentPath = parts.slice(0, depth).join('.')
    const v = getPath(root, parentPath)
    if (v && typeof v === 'object' && !Array.isArray(v) && Object.keys(v).length === 0) {
      const pp = parts.slice(0, depth - 1)
      const holder = pp.length ? getPath(root, pp.join('.')) : root
      delete holder[parts[depth - 1]]
    } else break
  }
  return root
}

export function isEmpty(v: Json): boolean {
  return v === undefined || v === null || v === '' || (Array.isArray(v) && v.length === 0) ||
    (typeof v === 'object' && !Array.isArray(v) && Object.keys(v).length === 0)
}

export function deepClone<T>(v: T): T {
  return v === undefined ? v : JSON.parse(JSON.stringify(v))
}

export function leafPaths(obj: Json, prefix = ''): string[] {
  if (!obj || typeof obj !== 'object' || Array.isArray(obj)) return prefix ? [prefix] : []
  const out: string[] = []
  for (const [k, v] of Object.entries(obj)) {
    const p = prefix ? `${prefix}.${k}` : k
    if (v && typeof v === 'object' && !Array.isArray(v) && Object.keys(v).length) out.push(...leafPaths(v, p))
    else out.push(p)
  }
  return out
}

/** Paths whose values differ between a and b (added, removed or changed). */
export function diffPaths(a: Json, b: Json, prefix = ''): string[] {
  const isObj = (x: Json) => x && typeof x === 'object' && !Array.isArray(x)
  if (isObj(a) && isObj(b)) {
    const keys = new Set([...Object.keys(a), ...Object.keys(b)])
    const out: string[] = []
    for (const k of [...keys].sort()) {
      const p = prefix ? `${prefix}.${k}` : k
      if (!(k in a) || !(k in b)) out.push(p)
      else out.push(...diffPaths(a[k], b[k], p))
    }
    return out
  }
  return JSON.stringify(a) === JSON.stringify(b) ? [] : [prefix || '(root)']
}
