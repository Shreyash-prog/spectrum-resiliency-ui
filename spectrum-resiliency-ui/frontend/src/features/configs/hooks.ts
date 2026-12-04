/* eslint-disable @typescript-eslint/no-explicit-any */
import { useQuery } from '@tanstack/react-query'
import { api, store } from '@/lib/api'
import { useEnv } from '@/lib/env'
import type { Fw, Registry } from '@/lib/registry'

export type Lint = { error: number; warning: number; info: number }
export type ConfigSummary = {
  workflow_nm: string
  mapping_nm: string
  job_nm: string
  subject_area?: string
  is_active: 'Y' | 'N'
  framework: Fw
  mode?: string
  load_type?: string
  source?: string
  target?: string
  start_time?: string
  end_time?: string
  create_dttm?: string
  last_upd_dttm?: string
  last_upd_iso?: string
  connection?: string
  size: number
  has_dq?: boolean
  lint?: Lint
  parse_error?: string
}
export type Issue = { severity: 'error' | 'warning' | 'info'; path: string; message: string }
export type LintResult = { framework: Fw; issues: Issue[]; ok: boolean; counts: Lint; size?: number }
export type DqParse = {
  ok: boolean
  canonical: boolean
  structure: { outer_alias?: string; src_alias?: string; source_schema?: string; source_table?: string; window_column?: string; extra_where?: string; has_cte?: boolean }
  rules: DqRule[]
  warnings: string[]
  roundtrip: 'semantic' | 'none'
  stats: { checks: number; typed: number; custom: number }
}
export type DqRule = { rule_id: string; column?: string; column_b?: string; columns?: string[]; values?: any[]; min?: number; max?: number; length?: number; regex?: string; expression?: string; error_code?: string; error_msg?: string; ref_schema?: string; ref_table?: string; ref_column?: string; precision?: number; scale?: number; min_date?: string; max_date?: string; _match?: string; _inferred?: boolean }
export type FullConfig = { row: ConfigSummary; config: any; raw_text?: string | null; lint: LintResult; dq?: DqParse }

export const keyOf = (r: { workflow_nm: string; mapping_nm: string; job_nm: string; connection?: string | null }) =>
  [r.workflow_nm, r.mapping_nm, r.job_nm, r.connection || ''].join('␟')

export function parseKey(k: string) {
  const [workflow_nm, mapping_nm, job_nm, connection] = k.split('␟')
  return { workflow_nm, mapping_nm, job_nm, connection: connection || undefined }
}

export function editHref(r: ConfigSummary | { workflow_nm: string; mapping_nm: string; job_nm: string; connection?: string; framework: Fw }) {
  const q = new URLSearchParams({ w: r.workflow_nm, m: r.mapping_nm, j: r.job_nm })
  if (r.connection) q.set('c', r.connection)
  return `/configs/${r.framework}/edit?${q.toString()}`
}

export function useRegistry() {
  const { env } = useEnv()
  return useQuery({ queryKey: ['registry', env], queryFn: () => api<Registry>('/studio/registry'), staleTime: 5 * 60_000, enabled: !!env })
}

export type ConfigListResp = { total: number; items: ConfigSummary[]; partial?: boolean }
const FIRST_PAGE = 10

export function useConfigList(framework: Fw | 'all', opts: { enabled?: boolean } = {}) {
  const { env } = useEnv()
  return useQuery({
    queryKey: ['studio-configs', env, framework],
    queryFn: () => api<ConfigListResp>('/studio/configs', { query: { framework } }),
    enabled: !!env && opts.enabled !== false,
    staleTime: 30_000,
  })
}

/** The first rows come first: the 10 newest in one small request (and from the last visit's copy, drawn before any request returns),
 *  then the whole list behind them for the instant filters and select-all. `ready` says the whole list is in. */
export function useConfigListProgressive(framework: Fw | 'all') {
  const { env } = useEnv()
  const first = useQuery({
    queryKey: ['studio-configs', env, framework, 'first'],
    queryFn: () => api<ConfigListResp>('/studio/configs', { query: { framework, limit: FIRST_PAGE } }),
    enabled: !!env,
    staleTime: 30_000,
  })
  const full = useConfigList(framework, { enabled: first.isSuccess || first.isError })
  const data = full.data ?? first.data
  return {
    data,
    ready: !!full.data,
    isLoading: !data && (first.isLoading || full.isLoading),
    error: data ? null : (first.error || full.error),
    refetch: () => { void first.refetch(); void full.refetch() },
  }
}

export function useMetaTables(schema?: string, connection?: string) {
  const { env } = useEnv()
  return useQuery({
    queryKey: ['meta-tables', env, schema, connection],
    queryFn: () => api<{ tables: string[] }>('/metadata/tables', { query: { schema, connection } }),
    enabled: !!schema && !!env, staleTime: 10 * 60_000, retry: 0,
  })
}

export function useMetaSchemas(connection?: string) {
  const { env } = useEnv()
  return useQuery({
    queryKey: ['meta-schemas', env, connection],
    queryFn: () => api<{ schemas: string[] }>('/metadata/schemas', { query: { connection } }),
    enabled: !!env, staleTime: 10 * 60_000, retry: 0,
  })
}

export type ColumnMeta = { column_name: string; data_type: string; nullable: boolean; data_length?: number; data_precision?: number; data_scale?: number }
export function useMetaColumns(schema?: string, table?: string, connection?: string) {
  const { env } = useEnv()
  return useQuery({
    queryKey: ['meta-columns', env, schema, table, connection],
    queryFn: () => api<{ columns: ColumnMeta[]; primary_keys: string[] }>('/metadata/columns', { query: { schema, table, connection } }),
    enabled: !!schema && !!table && !!env, staleTime: 10 * 60_000, retry: 0,
  })
}

// Selection hand-off between list -> SQL studio / bulk update / multi-create.
const SEL_KEY = 'rs_selection'
export function stashSelection(keys: string[], framework?: Fw) {
  store.set(SEL_KEY, JSON.stringify({ keys, framework, at: Date.now() }))
}
export function takeSelection(): { keys: string[]; framework?: Fw } | null {
  try {
    const raw = store.get(SEL_KEY)
    if (!raw) return null
    store.set(SEL_KEY, null)
    const v = JSON.parse(raw)
    return Date.now() - v.at < 10 * 60_000 ? v : null
  } catch { return null }
}
