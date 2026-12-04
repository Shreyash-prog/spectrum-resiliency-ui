// Compare one config across two environments (QA vs PROD, DEV vs QA): read-only.
// Both configs are loaded by the server with SELECTs (POST /studio/configs/compare-env) under the same
// per-environment role check as switching to that environment; nothing here can write.
import { useEffect, useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { ArrowRight, Download, FileCode2, GitCompareArrows, Search } from 'lucide-react'
import { toast } from 'sonner'
import { api } from '@/lib/api'
import { envTone, useEnv } from '@/lib/env'
import { show, toCsv, toHtml, viewSummary, visibleRows, type DiffStatus, type EnvCompareResult } from '@/lib/envCompare'
import { cn, downloadText, stamp } from '@/lib/utils'
import { Badge, Button, Card, EmptyState, Input, Select, Switch } from '@/components/ui/core'
import { keyOf, type ConfigListResp, type ConfigSummary } from './hooks'

const STATUS_TONE: Record<DiffStatus, 'ok' | 'bad' | 'warn' | 'neutral'> = { added: 'ok', removed: 'bad', changed: 'warn', same: 'neutral' }
const ROW_BG: Record<DiffStatus, string> = { added: 'bg-ok/10', removed: 'bg-bad/10', changed: 'bg-warn/10', same: '' }

function SidePicker({ title, env, setEnv, value, onChange, envNames, onList }: {
  title: string; env: string; setEnv: (e: string) => void; value: string; onChange: (k: string) => void; envNames: { name: string; ok: boolean }[]
  onList: (items: ConfigSummary[]) => void
}) {
  const [q, setQ] = useState('')
  const { data, isFetching, error } = useQuery({
    queryKey: ['studio-configs-env', env], enabled: !!env, staleTime: 30_000,
    queryFn: () => api<ConfigListResp>('/studio/configs', { query: { framework: 'all', lint: false }, env }),
  })
  const items = data?.items
  useEffect(() => { if (items) onList(items) }, [items]) // eslint-disable-line react-hooks/exhaustive-deps
  const shown = useMemo(() => (items || []).filter((r) => !q || `${r.workflow_nm} ${r.mapping_nm} ${r.job_nm}`.toLowerCase().includes(q.toLowerCase())).slice(0, 300), [items, q])
  const tone = envTone(env)
  return (
    <div className="min-w-0 rounded-2xl border border-line p-4" data-testid={`envcmp-side-${title.toLowerCase()}`}>
      <div className="mb-3 flex items-center gap-2">
        <span className={cn('h-2.5 w-2.5 rounded-full', tone.dot)} />
        <span className="text-[13px] font-bold uppercase tracking-wide text-ink-3">{title}</span>
      </div>
      <label className="block"><span className="label">Environment</span>
        <Select value={env} onChange={(e) => { setEnv(e.target.value); onChange('') }} aria-label={`${title} environment`} data-testid={`envcmp-env-${title.toLowerCase()}`}>
          {envNames.map((e) => <option key={e.name} value={e.name} disabled={!e.ok}>{envTone(e.name).label}{e.ok ? '' : ' (no access)'}</option>)}
        </Select></label>
      <label className="mt-3 block"><span className="label">Config</span>
        <div className="relative mb-2"><Search className="pointer-events-none absolute left-2.5 top-1/2 h-4 w-4 -translate-y-1/2 text-ink-3" />
          <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Filter by workflow, mapping or job" className="pl-8" aria-label={`Filter ${title} configs`} /></div>
        <Select value={value} onChange={(e) => onChange(e.target.value)} aria-label={`${title} config`} data-testid={`envcmp-config-${title.toLowerCase()}`}>
          <option value="">{isFetching ? 'Loading…' : `Pick a config (${items?.length ?? 0})`}</option>
          {shown.map((r) => <option key={keyOf(r)} value={keyOf(r)}>{r.mapping_nm} · {r.job_nm}</option>)}
        </Select></label>
      {error ? <p className="mt-2 text-[12.5px] text-bad">{(error as Error).message}</p> : null}
    </div>
  )
}

export function EnvCompare() {
  const { envs, env: current } = useEnv()
  const names = useMemo(() => Object.keys(envs).map((name) => ({ name, ok: !!envs[name]?.accessible })), [envs])
  const pick = (want: string) => names.find((n) => n.name === want && n.ok)?.name || names.find((n) => n.ok)?.name || current
  const [leftEnv, setLeftEnv] = useState(() => pick('QA'))
  const [rightEnv, setRightEnv] = useState(() => pick('PROD'))
  const [left, setLeft] = useState('')
  const [right, setRight] = useState('')
  const [rightItems, setRightItems] = useState<ConfigSummary[]>([])
  const [leftItems, setLeftItems] = useState<ConfigSummary[]>([])
  const [res, setRes] = useState<EnvCompareResult | null>(null)
  const [busy, setBusy] = useState(false)
  const [ignoreEnv, setIgnoreEnv] = useState(true)
  const [onlyDiff, setOnlyDiff] = useState(true)
  const [q, setQ] = useState('')

  // picking a config on one side offers the same job on the other side
  const counterpart = (k: string, from: ConfigSummary[], to: ConfigSummary[]) => {
    const l = from.find((r) => keyOf(r) === k)
    return l ? to.find((r) => r.workflow_nm === l.workflow_nm && r.mapping_nm === l.mapping_nm && r.job_nm === l.job_nm) : undefined
  }
  useEffect(() => {
    if (left && !right) { const m = counterpart(left, leftItems, rightItems); if (m) setRight(keyOf(m)) }
  }, [left, rightItems]) // eslint-disable-line react-hooks/exhaustive-deps

  const sideSpec = (envName: string, k: string, items: ConfigSummary[]) => {
    const r = items.find((x) => keyOf(x) === k)
    return r ? { env: envName, workflow_nm: r.workflow_nm, mapping_nm: r.mapping_nm, job_nm: r.job_nm, connection: r.connection } : null
  }
  const run = async () => {
    const l = sideSpec(leftEnv, left, leftItems), r = sideSpec(rightEnv, right, rightItems)
    if (!l || !r) return toast.error('Pick a config on both sides')
    setBusy(true)
    try { setRes(await api<EnvCompareResult>('/studio/configs/compare-env', { body: { left: l, right: r } })) } catch (e) { toast.error((e as Error).message) } finally { setBusy(false) }
  }

  const opts = { ignoreEnv, onlyDiff }
  const rows = useMemo(() => (res ? visibleRows(res, opts).filter((r) => !q || `${r.path} ${show(r.left)} ${show(r.right)}`.toLowerCase().includes(q.toLowerCase())) : []), [res, ignoreEnv, onlyDiff, q]) // eslint-disable-line react-hooks/exhaustive-deps
  const sum = res ? viewSummary(res, opts) : null
  const fileBase = res ? `compare_${res.left.env}_vs_${res.right.env}_${res.left.key.mapping_nm}_${stamp()}` : ''

  return (
    <div data-testid="env-compare">
      <div className="grid gap-4 md:grid-cols-[1fr_auto_1fr] md:items-start">
        <SidePicker title="Left" env={leftEnv} setEnv={setLeftEnv} value={left} onChange={setLeft} envNames={names} onList={setLeftItems} />
        <div className="hidden pt-16 md:block"><ArrowRight className="h-5 w-5 text-ink-3" /></div>
        <SidePicker title="Right" env={rightEnv} setEnv={setRightEnv} value={right} onChange={setRight} envNames={names} onList={setRightItems} />
      </div>
      <div className="mt-4 flex flex-wrap items-center gap-3">
        <Button variant="primary" icon={<GitCompareArrows className="h-4 w-4" />} loading={busy} disabled={!left || !right} onClick={run} data-testid="envcmp-run">Compare</Button>
        <span className="text-[12.5px] text-ink-3">Read-only: both configs are read with SELECTs, nothing is changed in either environment.</span>
      </div>

      {res && sum && (
        <div className="mt-5 space-y-3" data-testid="envcmp-result">
          <div className="flex flex-wrap items-center gap-2">
            <Badge tone="ok">{sum.added} added</Badge><Badge tone="bad">{sum.removed} removed</Badge><Badge tone="warn">{sum.changed} changed</Badge><Badge tone="neutral">{sum.same} identical</Badge>
            {ignoreEnv && res.summary.env_expected > 0 && <span className="text-[12.5px] text-ink-3">{res.summary.env_expected} expected environment difference{res.summary.env_expected > 1 ? 's' : ''} hidden</span>}
            <span className="ml-auto flex flex-wrap gap-2">
              <Button size="sm" icon={<Download className="h-3.5 w-3.5" />} onClick={() => downloadText(`${fileBase}.csv`, toCsv(res, opts), 'text/csv')} data-testid="envcmp-csv">Download CSV</Button>
              <Button size="sm" icon={<FileCode2 className="h-3.5 w-3.5" />} onClick={() => downloadText(`${fileBase}.html`, toHtml(res, opts), 'text/html')} data-testid="envcmp-html">Download HTML</Button>
            </span>
          </div>
          <div className="flex flex-wrap items-center gap-4">
            <Switch checked={ignoreEnv} onChange={setIgnoreEnv} label="Ignore expected environment differences (buckets, gpg_home, recipient)" />
            <Switch checked={onlyDiff} onChange={setOnlyDiff} label="Only differences" />
            <div className="relative min-w-[220px] flex-1"><Search className="pointer-events-none absolute left-2.5 top-1/2 h-4 w-4 -translate-y-1/2 text-ink-3" /><Input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Find a key or value" className="h-9 pl-8" aria-label="Find a key" /></div>
          </div>
          {!rows.length ? <EmptyState icon={<GitCompareArrows />} title={onlyDiff ? 'No differences' : 'No keys match'} body={onlyDiff ? `${res.left.env} and ${res.right.env} match${ignoreEnv ? ' once expected environment differences are set aside' : ''}.` : 'Try another search.'} /> : (
            <Card className="overflow-hidden">
              <div className="grid grid-cols-[minmax(160px,0.8fr)_90px_1fr_1fr] gap-3 border-b border-line bg-sunken px-4 py-2 text-[12px] font-bold uppercase tracking-wide text-ink-3">
                <span>Key</span><span>Status</span><span>{res.left.env} · {res.left.key.mapping_nm}</span><span>{res.right.env} · {res.right.key.mapping_nm}</span>
              </div>
              {rows.map((r) => (
                <div key={r.path} className={cn('grid grid-cols-[minmax(160px,0.8fr)_90px_1fr_1fr] gap-3 border-t border-line px-4 py-2', ROW_BG[r.status])} data-testid={`envcmp-row-${r.path}`}>
                  <div className="min-w-0 break-words font-mono text-[12px] [overflow-wrap:anywhere]">{r.path}</div>
                  <div><Badge tone={STATUS_TONE[r.status]}>{r.status}</Badge>{r.env_expected && <div className="mt-1 text-[11px] text-ink-3">env</div>}</div>
                  <div className={cn('min-w-0 break-words font-mono text-[12px] [overflow-wrap:anywhere]', r.status === 'added' && 'italic text-ink-3')}>{r.status === 'added' ? 'not set' : show(r.left) || <span className="text-ink-3">(empty)</span>}</div>
                  <div className={cn('min-w-0 break-words font-mono text-[12px] [overflow-wrap:anywhere]', r.status === 'removed' && 'italic text-ink-3')}>{r.status === 'removed' ? 'not set' : show(r.right) || <span className="text-ink-3">(empty)</span>}</div>
                </div>
              ))}
            </Card>
          )}
        </div>
      )}
    </div>
  )
}
