import { useMemo, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { useQueryClient } from '@tanstack/react-query'
import { AlertTriangle, CheckCircle2, Copy, Database, Columns3, FileCode2, FlaskConical, Layers, MoreHorizontal, Pencil, Plus, Power, PowerOff, Search, Trash2, Wand2, X, XCircle } from 'lucide-react'
import { toast } from 'sonner'
import { api } from '@/lib/api'
import { useAuth } from '@/lib/auth'
import { useEnv } from '@/lib/env'
import type { Fw } from '@/lib/registry'
import { cn, timeAgo } from '@/lib/utils'
import { Badge, Button, Card, EmptyState, Input, Skeleton, Tip } from '@/components/ui/core'
import { ConfirmDialog, PortalMenu, usePopover } from '@/components/ui/overlay'
import { MultiSelect } from '@/components/ui/select'
import { DataTable, type Column } from '@/components/ui/table'
import { PageHeader } from '@/components/layout/Shell'
import { editHref, keyOf, parseKey, stashSelection, useConfigListProgressive, useRegistry, type ConfigSummary, type FullConfig } from './hooks'
import { BatchTestDrawer, type BatchInput } from './TestRun'

const FW_COPY: Record<Fw, { title: string; description: string }> = {
  eh: { title: 'Exception handling', description: 'DQ-validated loads into the warehouse. Failed rows land in the error table with codes and messages.' },
  s3: { title: 'Charter files export', description: 'Table-to-S3 extracts and S3-to-S3 copies, with compression, GPG encryption and done markers.' },
}

export function HealthChips({ lint }: { lint?: { error: number; warning: number; info: number } }) {
  if (!lint) return <span className="text-ink-3">-</span>
  if (!lint.error && !lint.warning) return <Badge tone="ok"><CheckCircle2 className="h-3 w-3" />Clean</Badge>
  return (
    <div className="flex gap-1">
      {lint.error > 0 && <Badge tone="bad"><XCircle className="h-3 w-3" />{lint.error}</Badge>}
      {lint.warning > 0 && <Badge tone="warn"><AlertTriangle className="h-3 w-3" />{lint.warning}</Badge>}
    </div>
  )
}

function RowMenu({ row, onDelete, canWrite }: { row: ConfigSummary; onDelete: () => void; canWrite: boolean }) {
  const { open, setOpen, ref } = usePopover()
  const nav = useNavigate()
  const clone = () => nav(`/configs/${row.framework}/new?clone=${encodeURIComponent(keyOf(row))}`)
  return (
    <div ref={ref} className="relative" onClick={(e) => e.stopPropagation()}>
      <button aria-label={`Actions for ${row.mapping_nm}`} onClick={() => setOpen(!open)} className="rounded-lg p-1.5 text-ink-3 hover:bg-sunken hover:text-ink cursor-pointer"><MoreHorizontal className="h-4 w-4" /></button>
      {open && (
        <PortalMenu anchor={ref.current} onClose={() => setOpen(false)}>
          <Link role="menuitem" to={editHref(row)} className="flex items-center gap-2 rounded-lg px-3 py-2 text-[13px] hover:bg-sunken"><Pencil className="h-4 w-4 text-ink-3" />{canWrite ? 'Edit' : 'View'}</Link>
          {canWrite && <button role="menuitem" onClick={clone} className="flex w-full items-center gap-2 rounded-lg px-3 py-2 text-[13px] hover:bg-sunken cursor-pointer"><Copy className="h-4 w-4 text-ink-3" />Clone</button>}
          <button role="menuitem" onClick={() => { stashSelection([keyOf(row)], row.framework); nav('/studio/sql') }} className="flex w-full items-center gap-2 rounded-lg px-3 py-2 text-[13px] hover:bg-sunken cursor-pointer"><FileCode2 className="h-4 w-4 text-ink-3" />Get SQL</button>
          {canWrite && <button role="menuitem" onClick={() => { setOpen(false); onDelete() }} className="flex w-full items-center gap-2 rounded-lg px-3 py-2 text-[13px] text-bad hover:bg-bad/5 cursor-pointer"><Trash2 className="h-4 w-4" />Delete</button>}
        </PortalMenu>
      )}
    </div>
  )
}

export function ConfigListPage() {
  const { fw = 'eh' } = useParams() as { fw: Fw }
  const nav = useNavigate()
  const qc = useQueryClient()
  const { env } = useEnv()
  const { can } = useAuth()
  const { data, isLoading, error, refetch, ready } = useConfigListProgressive(fw)
  const { data: reg } = useRegistry()
  const [q, setQ] = useState('')
  const [batch, setBatch] = useState<BatchInput[] | null>(null)
  const [status, setStatus] = useState<string[]>([])
  const [loadType, setLoadType] = useState<string[]>([])
  const [health, setHealth] = useState<string[]>([])
  const [dbs, setDbs] = useState<string[]>([])
  const [modes, setModes] = useState<string[]>([])
  const [selected, setSelected] = useState<Set<string>>(new Set())
  const [confirm, setConfirm] = useState<{ keys: string[] } | null>(null)
  const [busy, setBusy] = useState(false)
  const canCreate = can('create', env), canUpdate = can('update', env), canDelete = can('delete', env)
  const items = data?.items || []

  const filtered = useMemo(() => {
    const s = q.trim().toLowerCase()
    return items.filter((r) => {
      if (s && !`${r.workflow_nm} ${r.mapping_nm} ${r.job_nm} ${r.source || ''} ${r.target || ''}`.toLowerCase().includes(s)) return false
      if (status.length && !status.includes(r.is_active)) return false
      if (loadType.length && !loadType.includes(r.load_type || '')) return false
      if (dbs.length && !dbs.includes(r.connection || '')) return false
      if (modes.length && !modes.includes(r.mode || '')) return false
      if (health.length) {
        const h = r.lint?.error ? 'error' : r.lint?.warning ? 'warning' : 'clean'
        if (!health.includes(h)) return false
      }
      return true
    })
  }, [items, q, status, loadType, health, dbs, modes])

  const activeFilters = status.length + loadType.length + health.length + dbs.length + modes.length + (q ? 1 : 0)
  const clearFilters = () => { setQ(''); setStatus([]); setLoadType([]); setHealth([]); setDbs([]); setModes([]) }
  const selKeys = [...selected]
  const dbOptions = [...new Set(items.map((i) => i.connection || ''))].filter(Boolean).map((v) => ({ value: v }))

  const doDelete = async (keys: string[]) => {
    setBusy(true)
    try {
      const r = await api<{ applied: boolean; summary: { applied: number; failed: number }; results: { error?: string }[] }>('/studio/configs/delete', {
        body: { keys: keys.map(parseKey), confirm_text: 'DELETE', atomic: true },
      })
      if (!r.applied) throw new Error(r.results.find((x) => x.error)?.error || 'Nothing deleted')
      toast.success(`Deleted ${r.summary.applied} config${r.summary.applied === 1 ? '' : 's'}`)
      setSelected(new Set()); setConfirm(null)
      qc.invalidateQueries({ queryKey: ['studio-configs'] })
    } catch (e) { toast.error((e as Error).message) } finally { setBusy(false) }
  }

  const setActive = async (flag: 'Y' | 'N') => {
    setBusy(true)
    try {
      const r = await api<{ applied: boolean; summary: { applied: number }; results: { error?: string }[] }>('/studio/configs/patch', {
        body: { keys: selKeys.map(parseKey), ops: [{ op: 'set', path: '@is_active', value: flag }], dry_run: false, atomic: true },
      })
      if (!r.applied) throw new Error(r.results.find((x) => x.error)?.error || 'No changes')
      toast.success(`${flag === 'Y' ? 'Activated' : 'Deactivated'} ${r.summary.applied} config(s)`)
      qc.invalidateQueries({ queryKey: ['studio-configs'] })
    } catch (e) { toast.error((e as Error).message) } finally { setBusy(false) }
  }

  const columns: Column<ConfigSummary>[] = [
    {
      key: 'mapping', header: 'Mapping / workflow / job', sort: (r) => r.mapping_nm,
      cell: (r) => (
        <div className="min-w-[240px] max-w-[380px]">
          <Link to={editHref(r)} onClick={(e) => e.stopPropagation()} className="block truncate font-mono text-[12.5px] font-semibold text-ink hover:text-brand-600">{r.mapping_nm}</Link>
          <div className="truncate text-[12px] text-ink-3" title={`${r.workflow_nm} / ${r.job_nm}`}>{r.workflow_nm} / {r.job_nm}</div>
        </div>
      ),
    },
    {
      key: 'flow', header: fw === 'eh' ? 'Source → target' : 'Source → destinations', sort: (r) => r.target || '',
      cell: (r) => (
        <div className="max-w-[300px] text-[12.5px]">
          <div className="truncate font-mono text-ink-2" title={r.source}>{r.source || '-'}</div>
          <div className="truncate font-mono text-ink" title={r.target}>→ {r.target || '-'}</div>
        </div>
      ),
    },
    ...(fw === 's3' ? [{ key: 'mode', header: 'Mode', sort: (r: ConfigSummary) => r.mode || '', cell: (r: ConfigSummary) => <Badge tone="info">{r.mode === 'S3_TO_S3' ? 'S3 → S3' : 'Table → S3'}</Badge> }] : []),
    { key: 'load', header: 'Load', sort: (r) => r.load_type || '', cell: (r) => r.load_type ? <Badge tone={r.load_type === 'M' ? 'warn' : 'brand'}>{r.load_type === 'M' ? 'History' : 'Incremental'}</Badge> : <span className="text-ink-3">-</span> },
    { key: 'status', header: 'Status', sort: (r) => r.is_active, cell: (r) => <Badge tone={r.is_active === 'Y' ? 'ok' : 'neutral'} dot>{r.is_active === 'Y' ? 'Active' : 'Inactive'}</Badge> },
    { key: 'health', header: 'Health', sort: (r) => (r.lint?.error || 0) * 100 + (r.lint?.warning || 0), cell: (r) => <HealthChips lint={r.lint} /> },
    {
      key: 'size', header: 'Size', sort: (r) => r.size, className: 'tabular',
      cell: (r) => <Tip text={r.size > 4000 ? `Over 4,000 characters - INSERT scripts split it into ${Math.ceil(r.size / 3999)} CLOB chunks` : 'Fits in one literal'}><span className={cn('text-[12.5px]', r.size > 4000 ? 'font-semibold text-ink' : 'text-ink-3')}>{(r.size / 1000).toFixed(1)}k</span></Tip>,
    },
    { key: 'db', header: 'Metadata DB', sort: (r) => r.connection || '', cell: (r) => <span className="inline-flex items-center gap-1 text-[12px] text-ink-3"><Database className="h-3 w-3" />{r.connection || '-'}</span> },
    { key: 'upd', header: 'Updated', sort: (r) => r.last_upd_iso || '', cell: (r) => <span className="whitespace-nowrap text-[12.5px] text-ink-3" title={r.last_upd_dttm}>{timeAgo(r.last_upd_dttm)}</span> },
    { key: 'menu', header: <span className="sr-only">Actions</span>, cell: (r) => <RowMenu row={r} canWrite={canUpdate} onDelete={() => setConfirm({ keys: [keyOf(r)] })} /> },
  ]

  const presets = reg?.frameworks[fw]?.presets || []

  return (
    <div>
      <PageHeader title={FW_COPY[fw].title} description={FW_COPY[fw].description}
        actions={canCreate && (<>
          <Button icon={<Layers className="h-4 w-4" />} onClick={() => nav(`/studio/multi-create?fw=${fw}`)}>Multi-create</Button>
          <Button variant="primary" icon={<Plus className="h-4 w-4" />} onClick={() => nav(`/configs/${fw}/new`)} data-testid="new-config">New config</Button>
        </>)} />

      {canCreate && presets.length > 0 && items.length > 0 && (
        <div className="mb-4 flex flex-wrap items-center gap-2">
          <span className="text-[12.5px] text-ink-3">Start from a pattern:</span>
          {presets.map((p) => (
            <button key={p.id} onClick={() => nav(`/configs/${fw}/new?preset=${p.id}`)}
              className="rounded-full border border-line bg-surface px-3 py-1 text-[12.5px] font-semibold text-ink-2 hover:border-brand-500 hover:text-brand-600 cursor-pointer" title={p.description}>
              {p.label}{p.share && <span className="ml-1.5 font-normal text-ink-3">{p.share}</span>}
            </button>
          ))}
        </div>
      )}

      <Card className="overflow-visible">
        <div className="flex flex-wrap items-center gap-2 border-b border-line p-3">
          <div className="relative min-w-[220px] flex-1">
            <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-ink-3" />
            <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Filter by workflow, mapping, job or table" className="pl-9" aria-label="Filter configs" />
          </div>
          <MultiSelect className="w-[170px]" label="Status" options={[{ value: 'Y', label: 'Active' }, { value: 'N', label: 'Inactive' }]} value={status} onChange={setStatus} testId="filter-status" />
          <MultiSelect className="w-[170px]" label="Load" options={[{ value: 'A', label: 'Incremental' }, { value: 'M', label: 'History' }]} value={loadType} onChange={setLoadType} />
          <MultiSelect className="w-[170px]" label="Health" options={[{ value: 'error', label: 'Has errors' }, { value: 'warning', label: 'Warnings' }, { value: 'clean', label: 'Clean' }]} value={health} onChange={setHealth} testId="filter-health" />
          {fw === 's3' && <MultiSelect className="w-[170px]" label="Mode" options={[{ value: 'TABLE_TO_S3', label: 'Table → S3' }, { value: 'S3_TO_S3', label: 'S3 → S3' }]} value={modes} onChange={setModes} />}
          {dbOptions.length > 1 && <MultiSelect className="w-[200px]" label="DB" options={dbOptions} value={dbs} onChange={setDbs} />}
          {activeFilters > 0 && <Button variant="ghost" size="sm" icon={<X className="h-3.5 w-3.5" />} onClick={clearFilters}>Clear</Button>}
        </div>

        {selected.size > 0 && (
          <div className="sticky top-16 z-20 flex flex-wrap items-center gap-2 border-b border-brand-500/20 bg-brand-50 px-4 py-2.5" data-testid="selection-bar">
            <span className="mr-2 text-[13px] font-bold text-brand-700">{selected.size} selected</span>
            <Button size="sm" icon={<FileCode2 className="h-3.5 w-3.5" />} onClick={() => { stashSelection(selKeys, fw); nav('/studio/sql') }}>Get SQL</Button>
            <Button size="sm" icon={<FlaskConical className="h-3.5 w-3.5" />} data-testid="selection-test" onClick={async () => {
              try {
                const r = await api<{ items: FullConfig[] }>('/studio/configs/fetch', { body: { keys: selKeys.slice(0, 50).map(parseKey) } })
                setBatch(r.items.map((f) => ({ key: keyOf(f.row), name: f.row.mapping_nm, config: f.config, row: f.row, framework: f.row.framework, connection: f.row.connection })))
              } catch (e) { toast.error((e as Error).message) }
            }}>Test run</Button>
            {selKeys.length >= 2 && selKeys.length <= 3 && <Button size="sm" icon={<Columns3 className="h-3.5 w-3.5" />} onClick={() => { stashSelection(selKeys, fw); nav('/studio/compare') }}>Compare</Button>}
            {canUpdate && <Button size="sm" icon={<Wand2 className="h-3.5 w-3.5" />} onClick={() => { stashSelection(selKeys, fw); nav('/studio/bulk-update') }}>Bulk update</Button>}
            {canCreate && <Button size="sm" icon={<Copy className="h-3.5 w-3.5" />} onClick={() => { stashSelection(selKeys, fw); nav(`/studio/multi-create?fw=${fw}&from=selection`) }}>Clone all</Button>}
            {canUpdate && <Button size="sm" icon={<Power className="h-3.5 w-3.5" />} loading={busy} onClick={() => setActive('Y')}>Activate</Button>}
            {canUpdate && <Button size="sm" icon={<PowerOff className="h-3.5 w-3.5" />} loading={busy} onClick={() => setActive('N')}>Deactivate</Button>}
            {canDelete && <Button size="sm" variant="danger" icon={<Trash2 className="h-3.5 w-3.5" />} onClick={() => setConfirm({ keys: selKeys })}>Delete</Button>}
            <button className="ml-auto text-[12.5px] font-semibold text-brand-700 hover:underline cursor-pointer" onClick={() => setSelected(new Set())}>Clear selection</button>
          </div>
        )}

        {data && !ready && !error && (
          <p role="status" aria-live="polite" data-testid="list-loading-rest" className="border-b border-line bg-sunken/60 px-4 py-1.5 text-[12px] text-ink-3">
            Showing the {items.length} newest of {data.total}. Search, filters and select-all cover every config once the rest has loaded.
          </p>)}
        {isLoading ? (
          <div className="space-y-2 p-4" data-testid="list-skeleton" aria-busy="true">{Array.from({ length: 10 }).map((_, i) => <Skeleton key={i} className="h-12 w-full" />)}</div>
        ) : error ? (
          <EmptyState icon={<XCircle />} title="Couldn't load configs" body={(error as Error).message} action={<Button onClick={() => refetch()}>Try again</Button>} />
        ) : (
          <DataTable rows={filtered} columns={columns} rowKey={keyOf} selected={selected} onSelect={setSelected} label="Configs"
            resetKey={`${q}|${status}|${loadType}|${health}|${dbs}|${modes}|${fw}`}
            initialSort={{ key: 'upd', dir: 'desc' }}
            onRowClick={(r) => nav(editHref(r))}
            empty={items.length === 0
              ? <EmptyState icon={<Layers />} title={`No ${FW_COPY[fw].title.toLowerCase()} configs in ${env}`} body="Create the first one from a table name - the Studio fills in the conventions." action={canCreate && <Button variant="primary" onClick={() => nav(`/configs/${fw}/new`)}>New config</Button>} />
              : <EmptyState icon={<Search />} title="No configs match these filters" action={<Button onClick={clearFilters}>Clear filters</Button>} />} />
        )}
      </Card>

      <BatchTestDrawer open={!!batch} onClose={() => setBatch(null)} items={batch || []} title={`Test ${batch?.length || 0} selected config${batch?.length === 1 ? '' : 's'}`} />
      <ConfirmDialog open={!!confirm} onClose={() => setConfirm(null)} loading={busy} onConfirm={() => confirm && doDelete(confirm.keys)}
        title={`Delete ${confirm?.keys.length || 0} config${confirm?.keys.length === 1 ? '' : 's'}?`} confirmLabel="Delete permanently" typeToConfirm="DELETE"
        body={<>
          <p>This removes the rows from <b>{env}</b>. Jobs that read them will fail on their next run. Download a backup first if you might need it.</p>
          <ul className="max-h-40 overflow-y-auto rounded-lg bg-sunken p-2 font-mono text-[12px]">{confirm?.keys.slice(0, 50).map((k) => <li key={k} className="truncate">{parseKey(k).mapping_nm}</li>)}</ul>
          <Button size="sm" icon={<FileCode2 className="h-3.5 w-3.5" />} onClick={() => { if (confirm) { stashSelection(confirm.keys, fw); nav('/studio/sql?kind=insert') } }}>Download INSERT backup</Button>
        </>} />
    </div>
  )
}
