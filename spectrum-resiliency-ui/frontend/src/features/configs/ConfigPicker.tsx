import { useMemo, useState } from 'react'
import { Search } from 'lucide-react'
import { Badge, Button, Input, Segmented, Skeleton } from '@/components/ui/core'
import { MultiSelect } from '@/components/ui/select'
import { DataTable, type Column } from '@/components/ui/table'
import { timeAgo } from '@/lib/utils'
import { HealthChips } from './ConfigList'
import { keyOf, useConfigList, type ConfigSummary } from './hooks'

/** Searchable, paginated (10/page) multi-select of every config in the env. */
export function ConfigPicker({ onPick, actionLabel, initial, max, hint }: { onPick: (rows: ConfigSummary[]) => void; actionLabel: string; initial?: Set<string>; max?: number; hint?: string }) {
  const { data, isLoading } = useConfigList('all')
  const [fw, setFw] = useState<'all' | 'eh' | 's3'>('all')
  const [q, setQ] = useState('')
  const [status, setStatus] = useState<string[]>([])
  const [sel, setSel] = useState<Set<string>>(initial || new Set())
  const rows = useMemo(() => (data?.items || []).filter((r) =>
    (fw === 'all' || r.framework === fw) && (!status.length || status.includes(r.is_active)) &&
    (!q || `${r.workflow_nm} ${r.mapping_nm} ${r.job_nm} ${r.source || ''} ${r.target || ''}`.toLowerCase().includes(q.toLowerCase()))), [data, fw, q, status])
  const cols: Column<ConfigSummary>[] = [
    { key: 'm', header: 'Mapping / job', sort: (r) => r.mapping_nm, cell: (r) => <div className="max-w-[380px]"><div className="truncate font-mono text-[12.5px] font-semibold">{r.mapping_nm}</div><div className="truncate text-[12px] text-ink-3">{r.workflow_nm} / {r.job_nm}</div></div> },
    { key: 'fw', header: 'Framework', sort: (r) => r.framework, cell: (r) => <Badge tone={r.framework === 'eh' ? 'brand' : 'info'}>{r.framework === 'eh' ? 'EH' : 'Files export'}</Badge> },
    { key: 'st', header: 'Status', cell: (r) => <Badge tone={r.is_active === 'Y' ? 'ok' : 'neutral'} dot>{r.is_active === 'Y' ? 'Active' : 'Inactive'}</Badge> },
    { key: 'h', header: 'Health', cell: (r) => <HealthChips lint={r.lint} /> },
    { key: 'u', header: 'Updated', sort: (r) => r.last_upd_iso || '', cell: (r) => <span className="text-[12.5px] text-ink-3">{timeAgo(r.last_upd_dttm)}</span> },
  ]
  if (isLoading) return <div className="space-y-2 p-4">{Array.from({ length: 6 }).map((_, i) => <Skeleton key={i} className="h-11 w-full" />)}</div>
  return (
    <div>
      <div className="flex flex-wrap items-center gap-2 border-b border-line p-3">
        <Segmented size="sm" ariaLabel="Framework" value={fw} onChange={setFw} options={[{ value: 'all', label: 'All' }, { value: 'eh', label: 'EH' }, { value: 's3', label: 'Files export' }]} />
        <div className="relative min-w-[220px] flex-1"><Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-ink-3" />
          <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Find jobs by workflow, mapping, job or table" className="pl-9" aria-label="Find jobs" /></div>
        <MultiSelect className="w-[170px]" label="Status" options={[{ value: 'Y', label: 'Active' }, { value: 'N', label: 'Inactive' }]} value={status} onChange={setStatus} />
        {max && sel.size > max && <span className="text-[12.5px] font-medium text-warn">Pick at most {max}</span>}
        {hint && !(max && sel.size > max) && <span className="text-[12.5px] text-ink-3">{hint}</span>}
        <Button variant="primary" disabled={!sel.size || (!!max && sel.size > max)} onClick={() => onPick((data?.items || []).filter((r) => sel.has(keyOf(r))))} data-testid="picker-confirm">{actionLabel} ({sel.size})</Button>
      </div>
      <DataTable rows={rows} columns={cols} rowKey={keyOf} selected={sel} onSelect={setSel} label="Jobs" dense resetKey={`${fw}|${q}|${status}`} />
    </div>
  )
}
