/* eslint-disable @typescript-eslint/no-explicit-any */
import { useEffect, useMemo, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { CheckCircle2, Download, Eye, Plus, RefreshCcw, Trash2, Wand2, XCircle } from 'lucide-react'
import { toast } from 'sonner'
import { api } from '@/lib/api'
import { useAuth } from '@/lib/auth'
import { useEnv } from '@/lib/env'
import type { Field as RegField } from '@/lib/registry'
import { script } from '@/lib/sqlgen'
import { downloadText, stamp } from '@/lib/utils'
import { Badge, Button, Card, CardHeader, EmptyState, Input, Select, Switch } from '@/components/ui/core'
import { JsonDiff } from '@/components/ui/extras'
import { ConfirmDialog } from '@/components/ui/overlay'
import { Combobox } from '@/components/ui/select'
import { DataTable, type Column } from '@/components/ui/table'
import { PageHeader } from '@/components/layout/Shell'
import { ConfigPicker } from './ConfigPicker'
import { FieldInput } from './fields'
import { parseKey, takeSelection, useRegistry, type ConfigSummary } from './hooks'

type Op = { op: 'set' | 'unset' | 'replace_text' | 'merge' | 'list_remove' | 'list_add' | 'list_update'; path: string; value?: any; find?: string; replace?: string; raw?: string; match?: any; rawMatch?: string }
/** Text typed in a value box: JSON when it parses (true, 10, {"name": "x"}), plain text otherwise. */
const loose = (raw: string): any => { try { return JSON.parse(raw) } catch { return raw } }
type Key = { workflow_nm: string; mapping_nm: string; job_nm: string; connection?: string }
type Result = { key: Key; ok: boolean; error?: string; changed_paths?: string[]; before?: any; after?: any; columns?: any; unchanged?: boolean; applied?: boolean; notes?: string[]; lint?: { error: number; warning: number } }

const COLUMN_PATHS = [
  { value: '@is_active', hint: 'IS_ACTIVE column' }, { value: '@subject_area', hint: 'SUBJECT_AREA column' },
  { value: '@start_time', hint: 'START_TIME column' }, { value: '@end_time', hint: 'END_TIME column' },
]

export function BulkUpdatePage() {
  const qc = useQueryClient()
  const { env } = useEnv()
  const { can } = useAuth()
  const { data: reg } = useRegistry()
  const [keys, setKeys] = useState<Key[]>([])
  const [ops, setOps] = useState<Op[]>([{ op: 'set', path: '' }])
  const [results, setResults] = useState<Result[] | null>(null)
  const [busy, setBusy] = useState(false)
  const [atomic, setAtomic] = useState(true)
  const [confirm, setConfirm] = useState(false)
  const [onlyChanged, setOnlyChanged] = useState(true)
  useEffect(() => { const s = takeSelection(); if (s?.keys.length) setKeys(s.keys.map(parseKey)) }, [])

  const fields = useMemo(() => {
    const all = new Map<string, RegField>()
    for (const fw of ['eh', 's3'] as const) reg?.frameworks[fw].fields.forEach((f) => all.set(f.path, f))
    return all
  }, [reg])
  const pathOptions = useMemo(() => [...COLUMN_PATHS, ...[...fields.values()].filter((f) => f.status !== 'deprecated').map((f) => ({ value: f.path, hint: f.label }))], [fields])

  const payloadOps = () => ops.filter((o) => o.path || o.op === 'replace_text').map((o) => ({ op: o.op, path: o.path || '*', value: o.value, find: o.find, replace: o.replace, match: o.match }))
  const run = async (dry: boolean) => {
    const p = payloadOps()
    if (!p.length) return toast.error('Add at least one change')
    setBusy(true)
    try {
      const r = await api<{ applied: boolean; results: Result[]; summary: { applied: number; failed: number } }>('/studio/configs/patch', { body: { keys, ops: p, dry_run: dry, atomic } })
      setResults(r.results)
      if (!dry) {
        setConfirm(false)
        qc.invalidateQueries({ queryKey: ['studio-configs'] })
        if (r.applied) toast.success(`Updated ${r.summary.applied} config(s)`)
        else toast.error('Nothing was updated - see the errors below')
      } else {
        const changed = r.results.filter((x) => x.changed_paths?.length).length
        toast.message(`${changed} of ${r.results.length} configs would change`)
      }
    } catch (e) { toast.error((e as Error).message) } finally { setBusy(false) }
  }

  if (!can('update', env)) return <EmptyState icon={<Wand2 />} title="Bulk update needs editor access" body={`Your role in ${env} doesn't allow updates.`} />

  const shown = (results || []).filter((r) => !onlyChanged || r.changed_paths?.length || !r.ok)
  const rCols: Column<Result>[] = [
    { key: 'k', header: 'Config', cell: (r) => <div className="max-w-[300px]"><div className="truncate font-mono text-[12.5px] font-semibold">{r.key.mapping_nm}</div><div className="truncate text-[12px] text-ink-3">{r.key.job_nm}</div></div> },
    { key: 's', header: 'Result', cell: (r) => r.applied ? <Badge tone="ok"><CheckCircle2 className="h-3 w-3" />updated</Badge> : !r.ok ? <span className="text-[12px] text-bad"><XCircle className="mr-1 inline h-3.5 w-3.5" />{r.error}</span> : r.unchanged ? <span><Badge tone="neutral">no change</Badge>{r.notes?.length ? <span className="mt-1 block text-[12px] text-ink-3">{r.notes.join('; ')}</span> : null}</span> : <Badge tone="brand">{r.changed_paths?.length} change(s)</Badge> },
    { key: 'd', header: 'Diff', cell: (r) => r.changed_paths?.length ? <div className="min-w-[420px]"><JsonDiff before={r.before} after={r.after} paths={r.changed_paths.filter((p) => !p.startsWith('@'))} />{r.changed_paths.filter((p) => p.startsWith('@')).map((p) => <div key={p} className="mono mt-1 text-ok">{p} → {String(r.columns?.[p.slice(1)])}</div>)}</div> : null },
  ]

  return (
    <div>
      <PageHeader title="Bulk update" description="Apply one change to many configs. Every diff is previewed first." />
      {!keys.length ? (
        <Card><CardHeader icon={<Wand2 className="h-4 w-4" />} title="Choose the configs to update" />
          <ConfigPicker actionLabel="Use these configs" onPick={(r: ConfigSummary[]) => setKeys(r.map((x) => ({ workflow_nm: x.workflow_nm, mapping_nm: x.mapping_nm, job_nm: x.job_nm, connection: x.connection })))} />
        </Card>
      ) : (
        <div className="space-y-5">
          <Card>
            <CardHeader icon={<Wand2 className="h-4 w-4" />} title={`Changes for ${keys.length} config${keys.length === 1 ? '' : 's'}`} description="Applied in order. Paths are dotted CONFIG_JSON keys; @columns change table columns."
              action={<Button size="sm" variant="ghost" icon={<RefreshCcw className="h-3.5 w-3.5" />} onClick={() => { setKeys([]); setResults(null) }}>Pick other configs</Button>} />
            <div className="space-y-3 px-5 pb-5">
              {ops.map((o, i) => {
                const f = fields.get(o.path)
                return (
                  <div key={i} className="grid items-start gap-2 rounded-xl border border-line bg-sunken/30 p-3 md:grid-cols-[160px_minmax(0,1fr)_minmax(0,1.2fr)_auto]" data-testid={`op-${i}`}>
                    <Select aria-label="Operation" value={o.op} onChange={(e) => setOps(ops.map((x, j) => (j === i ? { ...x, op: e.target.value as Op['op'] } : x)))}>
                      <option value="set">Set value</option><option value="unset">Remove key</option><option value="replace_text">Find &amp; replace</option><option value="merge">Merge JSON</option>
                      <option value="list_remove">Remove a list entry</option><option value="list_add">Add a list entry</option><option value="list_update">Change a list entry</option>
                    </Select>
                    <Combobox options={pathOptions} value={o.path} onChange={(v) => setOps(ops.map((x, j) => (j === i ? { ...x, path: v } : x)))} placeholder={o.op === 'replace_text' ? 'Path (blank = whole config)' : o.op.startsWith('list_') ? 'Path of the list, e.g. export.s3_destinations (* = every item)' : 'e.g. email.cc or @is_active'} mono />
                    {o.op === 'set' && (f ? <FieldInput field={f} value={o.value} id={`op-v-${i}`} onChange={(v) => setOps(ops.map((x, j) => (j === i ? { ...x, value: v } : x)))} ctx={{}} />
                      : o.path === '@is_active' ? <Select value={o.value || ''} onChange={(e) => setOps(ops.map((x, j) => (j === i ? { ...x, value: e.target.value } : x)))}><option value="">-</option><option value="Y">Y - active</option><option value="N">N - inactive</option></Select>
                      : <Input placeholder='Value (JSON allowed: true, 10, ["a"])' value={o.raw ?? ''} onChange={(e) => { const raw = e.target.value; let v: any = raw; try { v = JSON.parse(raw) } catch { /* plain text */ } setOps(ops.map((x, j) => (j === i ? { ...x, raw, value: v } : x))) }} className="font-mono text-[13px]" />)}
                    {o.op === 'unset' && <p className="py-2 text-[12.5px] text-ink-3">Removes the key where present.</p>}
                    {o.op === 'replace_text' && <div className="grid grid-cols-2 gap-2"><Input aria-label="Find" placeholder="Find" value={o.find || ''} onChange={(e) => setOps(ops.map((x, j) => (j === i ? { ...x, find: e.target.value } : x)))} className="font-mono text-[13px]" /><Input aria-label="Replace with" placeholder="Replace with" value={o.replace || ''} onChange={(e) => setOps(ops.map((x, j) => (j === i ? { ...x, replace: e.target.value } : x)))} className="font-mono text-[13px]" /></div>}
                    {o.op === 'merge' && <Input placeholder='{"key": "value"}' value={o.raw ?? ''} onChange={(e) => { const raw = e.target.value; let v: any; try { v = JSON.parse(raw) } catch { v = undefined } setOps(ops.map((x, j) => (j === i ? { ...x, raw, value: v } : x))) }} className="font-mono text-[13px]" />}
                    {o.op.startsWith('list_') && (
                      <div className="space-y-1.5">
                        {o.op !== 'list_add' && <Input aria-label="Which entry" placeholder='Which entry: ct-prod  or  {"name": "ct-prod"}' value={o.rawMatch ?? ''} onChange={(e) => setOps(ops.map((x, j) => (j === i ? { ...x, rawMatch: e.target.value, match: e.target.value.trim() ? loose(e.target.value.trim()) : undefined } : x)))} className="font-mono text-[13px]" />}
                        {o.op !== 'list_remove' && <Input aria-label={o.op === 'list_add' ? 'Entry to add' : 'New values for the entry'} placeholder={o.op === 'list_add' ? 'Entry to add: ct-qa  or  {"name": "ct-qa", "bucket": "..."}' : 'Keys to change in it: {"bucket": "..."}'} value={o.raw ?? ''} onChange={(e) => setOps(ops.map((x, j) => (j === i ? { ...x, raw: e.target.value, value: e.target.value.trim() ? loose(e.target.value.trim()) : undefined } : x)))} className="font-mono text-[13px]" />}
                        <p className="text-[12px] text-ink-3">{o.op === 'list_remove' ? 'Removes only the matching entry of the list; the rest of the list and the config stay as they are.' : o.op === 'list_add' ? 'Adds the entry unless an equal one is already there.' : 'Changes only the given keys of the matching entry.'} Matching ignores case and spacing. Preview first.</p>
                      </div>)}
                    <Button variant="ghost" size="icon" aria-label="Remove change" onClick={() => setOps(ops.length > 1 ? ops.filter((_, j) => j !== i) : [{ op: 'set', path: '' }])}><Trash2 className="h-4 w-4" /></Button>
                  </div>
                )
              })}
              <div className="flex flex-wrap items-center gap-2">
                <Button size="sm" icon={<Plus className="h-3.5 w-3.5" />} onClick={() => setOps([...ops, { op: 'set', path: '' }])}>Add change</Button>
                <Switch checked={atomic} onChange={setAtomic} label="All or nothing" />
                <div className="ml-auto flex gap-2">
                  <Button icon={<Eye className="h-4 w-4" />} loading={busy} onClick={() => run(true)} data-testid="preview-changes">Preview changes</Button>
                  <Button variant="primary" disabled={!results || !results.some((r) => r.changed_paths?.length) || results.some((r) => r.applied)} onClick={() => setConfirm(true)} data-testid="apply-changes">Apply to {results?.filter((r) => r.changed_paths?.length).length || 0} configs</Button>
                </div>
              </div>
            </div>
          </Card>
          {results && (
            <Card>
              <CardHeader title="Preview" description="Before / after for each config" action={<div className="flex items-center gap-3">
                <Switch checked={onlyChanged} onChange={setOnlyChanged} label="Only changed" />
                <Button size="sm" icon={<Download className="h-3.5 w-3.5" />} onClick={() => downloadText(`bulk_update_${stamp()}.sql`, script('update', results.filter((r) => r.changed_paths?.length).map((r) => ({ ...r.key, ...r.columns, config: r.after })), { table: 'CHARTER.INFA_PROCESS_METADATA_CFG', chunkSize: reg?.sql_chunk_size || 3999, header: `Bulk update preview for ${env}` }))}>Download as UPDATE SQL</Button>
              </div>} />
              <DataTable rows={shown} columns={rCols} rowKey={(r) => `${r.key.workflow_nm}|${r.key.mapping_nm}|${r.key.job_nm}`} label="Results" />
            </Card>
          )}
        </div>
      )}
      <ConfirmDialog open={confirm} onClose={() => setConfirm(false)} onConfirm={() => run(false)} loading={busy} tone="primary"
        title={`Update ${results?.filter((r) => r.changed_paths?.length).length || 0} configs in ${env}?`} confirmLabel="Apply changes"
        body="Each row is only written if nobody changed it since the preview." />
    </div>
  )
}
