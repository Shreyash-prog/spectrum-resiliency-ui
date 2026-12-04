import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { api, store } from './api'
import { useAuth } from './auth'

export type Connection = { name: string; label: string; is_metadata: boolean; host?: string; port?: number; service_name?: string; user?: string; schemas: string[]; all_schemas?: boolean; schemas_note?: string | null; privileged_warning?: string | null; wildcard_ignored?: boolean }
export type EnvInfo = { label: string; connections: Connection[]; my_role: string | null; accessible: boolean }
type EnvResp = { environments: Record<string, EnvInfo>; current: string; default: string }

type EnvCtx = {
  env: string
  envs: Record<string, EnvInfo>
  setEnv: (env: string) => Promise<void>
  connections: Connection[]
  metadataConnections: Connection[]
}

const Ctx = createContext<EnvCtx | null>(null)

export const ENV_TONE: Record<string, { dot: string; chip: string; label: string }> = {
  DEV: { dot: 'bg-emerald-500', chip: 'bg-emerald-500/12 text-emerald-800 dark:text-emerald-300 ring-emerald-500/30', label: 'Development' },
  QA: { dot: 'bg-amber-500', chip: 'bg-amber-500/12 text-amber-900 dark:text-amber-300 ring-amber-500/30', label: 'Quality Assurance' },
  PROD: { dot: 'bg-rose-500', chip: 'bg-rose-500/12 text-rose-700 dark:text-rose-300 ring-rose-500/30', label: 'Production' },
}
export const envTone = (e: string) => ENV_TONE[e] || { dot: 'bg-slate-400', chip: 'bg-slate-500/10 text-ink-2 ring-line', label: e }

export function EnvProvider({ children }: { children: ReactNode }) {
  const { user } = useAuth()
  const qc = useQueryClient()
  const [env, setEnvState] = useState<string>(() => {
    const fromUrl = new URLSearchParams(window.location.search).get('env')
    return (fromUrl || store.env() || '').toUpperCase()
  })
  const { data } = useQuery({
    queryKey: ['environments', user?.email],
    queryFn: () => api<EnvResp>('/metadata/environments'),
    enabled: !!user,
    staleTime: 5 * 60_000,
  })

  // Settle on an env the user can actually use.
  useEffect(() => {
    if (!data) return
    const ok = (e: string) => data.environments[e]?.accessible
    if (env && ok(env)) return
    const fallback = [data.default, ...Object.keys(data.environments)].find((e) => e && ok(e))
    if (fallback) {
      store.setEnv(fallback)
      setEnvState(fallback)
    }
  }, [data, env])

  const setEnv = useCallback(async (next: string) => {
    await api('/metadata/switch-environment', { method: 'POST', query: { env: next }, env: next })
    store.setEnv(next)
    setEnvState(next)
    await qc.invalidateQueries({ predicate: (q) => q.queryKey[0] !== 'environments' })
    toast.success(`Switched to ${envTone(next).label}`, { description: 'Only your session changed - other users are unaffected.' })
  }, [qc])

  const value = useMemo<EnvCtx>(() => {
    const envs = data?.environments || {}
    const connections = envs[env]?.connections || []
    return { env, envs, setEnv, connections, metadataConnections: connections.filter((c) => c.is_metadata) }
  }, [data, env, setEnv])

  return <Ctx.Provider value={value}>{children}</Ctx.Provider>
}

export function useEnv() {
  const c = useContext(Ctx)
  if (!c) throw new Error('useEnv outside EnvProvider')
  return c
}
