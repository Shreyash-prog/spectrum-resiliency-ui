import { useEffect } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { api, csrfToken } from '@/lib/api'
import { useEnv } from '@/lib/env'

export type SoMeta = { demo: boolean; clock: string; env: string; role: string; capabilities: string[]; source: string; products: number; copilot_provider: string }

export function useSoMeta() {
  const { env } = useEnv()
  return useQuery({ queryKey: ['so-meta', env], queryFn: () => api<SoMeta>('/so/meta'), staleTime: 60_000, enabled: !!env })
}

export function useCan(cap: string) {
  const { data } = useSoMeta()
  return !!data?.capabilities.includes(cap)
}

/** Remember recently opened items (per browser) for the command palette. */
export function rememberRecent(item: { label: string; to: string; kind: string }) {
  try {
    const key = 'so_recent'
    const cur = JSON.parse(localStorage.getItem(key) || '[]') as { label: string; to: string; kind: string }[]
    const next = [item, ...cur.filter((x) => x.to !== item.to)].slice(0, 8)
    localStorage.setItem(key, JSON.stringify(next))
  } catch { /* storage unavailable */ }
}

export function recents(): { label: string; to: string; kind: string }[] {
  try { return JSON.parse(localStorage.getItem('so_recent') || '[]') } catch { return [] }
}

export function favorites(): { label: string; to: string }[] {
  try { return JSON.parse(localStorage.getItem('so_favs') || '[]') } catch { return [] }
}

export function toggleFavorite(item: { label: string; to: string }): boolean {
  const cur = favorites()
  const on = !cur.some((x) => x.to === item.to)
  try { localStorage.setItem('so_favs', JSON.stringify(on ? [item, ...cur].slice(0, 20) : cur.filter((x) => x.to !== item.to))) } catch { /* ignore */ }
  window.dispatchEvent(new Event('so-favs'))
  return on
}

/** Live status: the server pushes one event when the portfolio changes (server-sent events); on an event the status queries refetch.
 *  The 30 s poll stays as the fallback, so a proxy that buffers streams only costs freshness, never correctness. */
export function useLiveStatus(env?: string) {
  const qc = useQueryClient()
  useEffect(() => {
    if (!env || typeof EventSource === 'undefined') return
    let es: EventSource | null = null
    let first = true
    try {
      es = new EventSource('/api/v1/so/live', { withCredentials: true })
      es.addEventListener('status', () => {
        if (first) { first = false; return }          // the first event is the current state, not a change
        for (const k of ['so-cc', 'so-products', 'so-incidents']) qc.invalidateQueries({ queryKey: [k] })
      })
      es.onerror = () => { /* the browser retries; the poll covers the gap */ }
    } catch { /* no live push; polling only */ }
    return () => es?.close()
  }, [env, qc])
}

/** Page views go to this server's own audit trail (no third-party analytics). Fire-and-forget; failures are ignored. */
export function trackUx(name: 'page_view' | 'filter_used' | 'report_download' | 'theme_switch' | 'ask_analyst', path = location.pathname) {
  try { void fetch('/api/v1/so/ux-event', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-SO-Client': 'web', 'X-CSRF-Token': csrfToken() }, credentials: 'include', body: JSON.stringify({ name, path }), keepalive: true }).catch(() => undefined) } catch { /* ignore */ }
}
