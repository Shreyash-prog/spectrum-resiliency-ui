import { clsx, type ClassValue } from 'clsx'

export const cn = (...v: ClassValue[]) => clsx(v)

export function fmtDate(v?: string | null, withTime = true): string {
  if (!v) return '-'
  const d = new Date(v)
  if (isNaN(d.getTime())) return String(v)
  return d.toLocaleString(undefined, withTime
    ? { month: 'short', day: 'numeric', year: 'numeric', hour: '2-digit', minute: '2-digit' }
    : { month: 'short', day: 'numeric', year: 'numeric' })
}

// Database timestamps (LAST_UPD_DTTM and the like) arrive without a time zone: they are the server's wall clock. The server says how far its clock
// is from UTC (/auth/me, server_utc_offset_min) so "5m ago" is right for someone in another zone. Until that is known, the browser's zone is assumed.
let serverOffsetMin: number | null = null
export function setServerUtcOffset(min?: number | null) { serverOffsetMin = typeof min === 'number' && Number.isFinite(min) ? min : null }
const HAS_ZONE = /(?:Z|[+-]\d{2}:?\d{2})$/i
const NAIVE = /^(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2})(?::(\d{2})(?:\.(\d{1,6}))?)?)?$/
/** The instant a timestamp means, in epoch milliseconds: with a zone as written, without one as the server's wall clock. NaN when it is not a date. */
export function instantOf(v: string): number {
  const t = String(v).trim()
  const m = !HAS_ZONE.test(t) && serverOffsetMin != null ? NAIVE.exec(t) : null
  if (!m) return new Date(t).getTime()
  return Date.UTC(+m[1], +m[2] - 1, +m[3], +(m[4] || 0), +(m[5] || 0), +(m[6] || 0), Math.floor(+`0.${m[7] || 0}` * 1000)) - serverOffsetMin! * 60_000
}

export function timeAgo(v?: string | null): string {
  if (!v) return '-'
  const d = instantOf(v)
  if (isNaN(d)) return String(v)
  const s = Math.max(0, Math.round((Date.now() - d) / 1000))
  if (s < 60) return 'just now'
  if (s < 3600) return `${Math.floor(s / 60)}m ago`
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`
  if (s < 86400 * 30) return `${Math.floor(s / 86400)}d ago`
  return fmtDate(v, false)
}

export const fmtNum = (n?: number | null) => (n == null ? '-' : n.toLocaleString())
/** Short number for chart axes: 850k, 12.5M, 1.2B (the tooltip keeps the full figure). */
export function compactNum(v: number): string {
  const a = Math.abs(v)
  const f = (x: number, u: string) => `${(v / x).toFixed(a / x >= 100 ? 0 : 1).replace(/\.0$/, '')}${u}`
  return a >= 1e9 ? f(1e9, 'B') : a >= 1e6 ? f(1e6, 'M') : a >= 1e4 ? f(1e3, 'k') : v.toLocaleString()
}

export function todayIso(): string {
  const d = new Date()
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}

/** START_TIME / END_TIME are calendar-day markers to the framework: always midnight. */
export const atMidnight = (day: string) => `${day.slice(0, 10)}T00:00:00`
export function todayMidnight(): string { return atMidnight(todayIso()) }
export function tomorrowMidnight(): string {
  const d = new Date(); d.setDate(d.getDate() + 1)
  return atMidnight(`${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`)
}
export const isMidnight = (v?: string | null) => !v || /^\d{4}-\d{2}-\d{2}([T ]00:00(:00(\.0+)?)?)?$/.test(String(v))

export function downloadText(filename: string, text: string, mime = 'text/plain') {
  const blob = new Blob([text], { type: `${mime};charset=utf-8` })
  downloadBlob(filename, blob)
}

export function downloadBlob(filename: string, blob: Blob) {
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  document.body.appendChild(a)
  a.click()
  a.remove()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

export async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text)
    return true
  } catch {
    // the Clipboard API needs https; on a plain http:// Studio fall back to a hidden textarea
    try {
      const ta = document.createElement('textarea')
      ta.value = text
      ta.setAttribute('readonly', '')
      ta.style.position = 'fixed'
      ta.style.opacity = '0'
      document.body.appendChild(ta)
      ta.select()
      const ok = document.execCommand('copy')
      ta.remove()
      return ok
    } catch {
      return false
    }
  }
}

export function stamp(): string {
  const d = new Date()
  const p = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}${p(d.getMonth() + 1)}${p(d.getDate())}_${p(d.getHours())}${p(d.getMinutes())}`
}
