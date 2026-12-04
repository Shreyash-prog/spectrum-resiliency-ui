/* eslint-disable @typescript-eslint/no-explicit-any */
import { useEffect, useMemo, useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { Code2, Copy, Download, FileCode2, Pencil, RefreshCcw, Sparkles, Trash2, Undo2 } from 'lucide-react'
import { toast } from 'sonner'
import { api } from '@/lib/api'
import { useEnv } from '@/lib/env'
import { script, configText, longestLine, type SqlKind, type SqlRow } from '@/lib/sqlgen'
import { cn, copyText, downloadText, stamp } from '@/lib/utils'
import { Badge, Button, Card, CardHeader, Field, Input, Segmented, Switch, Tabs } from '@/components/ui/core'
import { CodeEditor } from '@/components/ui/extras'
import { Drawer } from '@/components/ui/overlay'
import { DataTable, type Column } from '@/components/ui/table'
import { PageHeader } from '@/components/layout/Shell'
import { InsertGateBanner, useInsertGate } from './TestRun'
import { ConfigPicker } from './ConfigPicker'
import { BulkFromQuery } from './BulkFromQuery'
import { parseKey, takeSelection, type ConfigSummary, type FullConfig } from './hooks'

type Row = SqlRow & { _id: string; _orig: SqlRow; connection?: string; edited?: boolean; changes?: string[] }

const KIND_COPY: Record<SqlKind, string> = {
  insert: 'Creates the rows. Use to promote configs to another environment.',
  update: 'Overwrites CONFIG_JSON and columns of existing rows matched on workflow / mapping / job.',
  delete: 'Removes the rows. Keep an INSERT backup.',
  merge: 'Inserts or updates - safe to run whether or not the rows exist.',
}

export function SqlStudioPage() {
  const [sp] = useSearchParams()
  const nav = useNavigate()
  const { env } = useEnv()
  const [rows, setRows] = useState<Row[]>([])
  const [loading, setLoading] = useState(false)
  const [pick, setPick] = useState<'list' | 'query'>(sp.get('mode') === 'query' ? 'query' : 'list')
  const [kind, setKind] = useState<SqlKind>((sp.get('kind') as SqlKind) || 'insert')
  const [chunk, setChunk] = useState(3999)
  const [sqlplus, setSqlplus] = useState(false)
  const [commit, setCommit] = useState(true)
  const [rollback, setRollback] = useState(false)
  const [tableOverride, setTableOverride] = useState('')
  const [editing, setEditing] = useState<Row | null>(null)
  const [editText, setEditText] = useState('')
  const [editErr, setEditErr] = useState<string | null>(null)
  const [output, setOutput] = useState('')
  const [outputDirty, setOutputDirty] = useState(false)
  const { data: mdc } = useQuery({
    queryKey: ['md-conns', env],
    queryFn: () => api<{ connections: { name: string; schema?: string; table?: string }[] }>('/metadata/metadata-connections'),
    staleTime: 10 * 60_000,
  })
  const tableFor = (conn?: string) => {
    if (tableOverride.trim()) return tableOverride.trim().toUpperCase()
    const c = mdc?.connections.find((x) => x.name === conn) || mdc?.connections[0]
    return c?.schema && c?.table ? `${c.schema}.${c.table}` : 'CHARTER.INFA_PROCESS_METADATA_CFG'
  }

  const load = async (keys: { workflow_nm: string; mapping_nm: string; job_nm: string; connection?: string }[]) => {
    setLoading(true)
    try {
      const r = await api<{ items: FullConfig[]; missing: unknown[] }>('/studio/configs/fetch', { body: { keys } })
      const next: Row[] = r.items.map((f) => {
        const base: SqlRow = { workflow_nm: f.row.workflow_nm, mapping_nm: f.row.mapping_nm, job_nm: f.row.job_nm, subject_area: f.row.subject_area, is_active: f.row.is_active, start_time: f.row.start_time, end_time: f.row.end_time, config: f.config }
        return { ...base, _id: `${base.workflow_nm}|${base.mapping_nm}|${base.job_nm}`, _orig: JSON.parse(JSON.stringify(base)), connection: f.row.connection }
      })
      setRows(next)
      if (r.missing.length) toast.warning(`${r.missing.length} config(s) no longer exist`)
    } catch (e) { toast.error((e as Error).message) } finally { setLoading(false) }
  }
  useEffect(() => {
    const s = takeSelection()
    if (s?.keys.length) load(s.keys.map(parseKey))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const generated = useMemo(() => {
    if (!rows.length) return ''
    const size = sqlplus ? 2400 : chunk
    const groups = new Map<string, Row[]>()
    rows.forEach((r) => { const t = tableFor(r.connection); groups.set(t, [...(groups.get(t) || []), r]) })
    let out = ''
    for (const [table, rs] of groups) {
      out += script(kind, rs.map((r) => ({ ...r })), { table, chunkSize: size, commit, header: `Source environment: ${env}${groups.size > 1 ? `  |  Table: ${table}` : ''}` })
      if (rollback) {
        const back: SqlKind = kind === 'insert' ? 'delete' : kind === 'delete' ? 'insert' : 'update'
        out += '\n-- ------------------------------------------------------------\n-- ROLLBACK (run only to undo the statements above)\n-- ------------------------------------------------------------\n'
        out += script(back, rs.map((r) => ({ ...r._orig })), { table, chunkSize: size, commit, header: 'Rollback - restores the rows as they were loaded' }).split('\n').map((l) => (l && !l.startsWith('--') ? `-- ${l}` : l)).join('\n')
      }
    }
    return out
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rows, kind, chunk, sqlplus, commit, rollback, tableOverride, mdc, env])

  useEffect(() => { if (!outputDirty) setOutput(generated) }, [generated, outputDirty])

  // configs with errors must never reach an INSERT / UPDATE / MERGE script
  const gateItems = useMemo(() => rows.map((r) => ({ key: r._id, config: r.config, row: { workflow_nm: r.workflow_nm, mapping_nm: r.mapping_nm, job_nm: r.job_nm, is_active: r.is_active } })), [rows])
  const gate = useInsertGate(gateItems)
  const locked = kind !== 'delete' && gate.blocked.length > 0
  const stats = useMemo(() => {
    const big = rows.filter((r) => configText(r.config).length > (sqlplus ? 2400 : chunk)).length
    const chunks = (output.match(/TO_CLOB\(/g) || []).length
    return { big, chunks, longest: longestLine(output), lines: output.split('\n').length }
  }, [rows, output, chunk, sqlplus])

  const cols: Column<Row>[] = [
    { key: 'm', header: 'Mapping / job', sort: (r) => r.mapping_nm, cell: (r) => <div className="max-w-[380px]"><div className="flex items-center gap-2"><span className="truncate font-mono text-[12.5px] font-semibold">{r.mapping_nm}</span>{r.edited && <Badge tone="warn">{r.changes?.length ? `${r.changes.length} change${r.changes.length === 1 ? '' : 's'}` : 'edited'}</Badge>}</div>{r.changes?.length ? <div className="truncate font-mono text-[12px] text-brand-600" title={r.changes.join(', ')}>{r.changes.join(', ')}</div> : null}<div className="truncate text-[12px] text-ink-3">{r.workflow_nm} / {r.job_nm}</div></div> },
    { key: 'sz', header: 'CONFIG_JSON', sort: (r) => configText(r.config).length, cell: (r) => { const n = configText(r.config).length; const c = Math.ceil(n / (sqlplus ? 2400 : chunk)); return <span className="text-[12.5px] tabular">{n.toLocaleString()} chars{c > 1 && <Badge tone="info" className="ml-2">{c} chunks</Badge>}</span> } },
    { key: 'chk', header: 'Check', cell: (r) => { const l = gate.results[r._id]; return !l ? <span className="text-[12px] text-ink-3">…</span> : l.counts.error ? <Badge tone="bad" dot>{l.counts.error} error{l.counts.error > 1 ? 's' : ''}</Badge> : l.counts.warning ? <Badge tone="warn" dot>{l.counts.warning} warning{l.counts.warning > 1 ? 's' : ''}</Badge> : <Badge tone="ok" dot>ok</Badge> } },
    { key: 't', header: 'Table', cell: (r) => <span className="font-mono text-[12px] text-ink-3">{tableFor(r.connection)}</span> },
    {
      key: 'a', header: <span className="sr-only">Actions</span>, cell: (r) => (
        <div className="flex justify-end gap-1">
          <Button size="sm" variant="ghost" icon={<Pencil className="h-3.5 w-3.5" />} onClick={() => { setEditing(r); setEditText(JSON.stringify({ workflow_nm: r.workflow_nm, mapping_nm: r.mapping_nm, job_nm: r.job_nm, subject_area: r.subject_area, is_active: r.is_active, start_time: r.start_time, end_time: r.end_time, config_json: r.config }, null, 2)); setEditErr(null) }}>Edit</Button>
          {r.edited && <Button size="sm" variant="ghost" icon={<Undo2 className="h-3.5 w-3.5" />} onClick={() => setRows(rows.map((x) => (x._id === r._id ? { ...x, ...x._orig, edited: false } : x)))}>Reset</Button>}
          <Button size="sm" variant="ghost" aria-label="Remove from script" onClick={() => setRows(rows.filter((x) => x._id !== r._id))}><Trash2 className="h-3.5 w-3.5" /></Button>
        </div>
      ),
    },
  ]

  return (
    <div>
      <PageHeader title="SQL studio" description="Build INSERT, UPDATE, DELETE or MERGE scripts. Nothing touches the database."
        actions={<Button icon={<Sparkles className="h-4 w-4" />} onClick={() => nav('/studio/ai-generate?kind=update')} data-testid="sql-ai-generate">Generate statements with AI</Button>} />
      {!rows.length ? (
        <Card>
          <CardHeader icon={<FileCode2 className="h-4 w-4" />} title="Choose the jobs" description={pick === 'list' ? 'Select one or many - pagination keeps your selection.' : 'For many configs at once: a SELECT picks them, a file says what to change.'} />
          <div className="px-5 pb-3"><Tabs value={pick} onChange={(v) => setPick(v as 'list' | 'query')} tabs={[{ value: 'list', label: 'Pick from the list' }, { value: 'query', label: 'Select with SQL + changes file' }]} /></div>
          {pick === 'query' ? <BulkFromQuery connections={(mdc?.connections || []).map((c) => c.name)} onLoad={(items) => {
            setRows(items.map(({ after, before, connection }) => ({ ...after, _id: `${after.workflow_nm}|${after.mapping_nm}|${after.job_nm}`, _orig: before, connection, edited: after.changes.length > 0 })))
            setKind('update'); setOutputDirty(false)
            toast.success(`Loaded ${items.length} configs with the changes applied`)
          }} />
            : loading ? <div className="p-8 text-center text-ink-3">Loading configs…</div> : <ConfigPicker actionLabel="Load into SQL studio" onPick={(r: ConfigSummary[]) => load(r.map((x) => ({ workflow_nm: x.workflow_nm, mapping_nm: x.mapping_nm, job_nm: x.job_nm, connection: x.connection })))} />}
        </Card>
      ) : (
        <div className="grid gap-5 xl:grid-cols-[minmax(0,0.9fr)_minmax(0,1.1fr)]">
          <div className="space-y-5">
            <Card>
              <CardHeader title="Script settings" description={KIND_COPY[kind]} icon={<Code2 className="h-4 w-4" />} />
              <div className="space-y-4 px-5 pb-5">
                <Segmented ariaLabel="Statement type" value={kind} onChange={(k) => { setKind(k); setOutputDirty(false) }} options={[{ value: 'insert', label: 'Insert' }, { value: 'update', label: 'Update' }, { value: 'merge', label: 'Merge' }, { value: 'delete', label: 'Delete' }]} />
                <div className="grid gap-4 sm:grid-cols-2">
                  <Field label="CLOB chunk size" hint="Oracle literals max out at 4,000 bytes"><Input type="number" min={100} max={3999} value={chunk} disabled={sqlplus} onChange={(e) => { setChunk(Math.min(3999, Math.max(100, Number(e.target.value) || 3999))); setOutputDirty(false) }} /></Field>
                  <Field label="Target table" hint="Blank = each row's metadata table"><Input value={tableOverride} onChange={(e) => { setTableOverride(e.target.value); setOutputDirty(false) }} placeholder={tableFor(rows[0]?.connection)} className="font-mono text-[13px]" /></Field>
                </div>
                <div className="flex flex-wrap gap-x-6 gap-y-3">
                  <Switch checked={sqlplus} onChange={(b) => { setSqlplus(b); setOutputDirty(false) }} label="SQL*Plus-safe lines (2,400 chunks)" />
                  <Switch checked={commit} onChange={(b) => { setCommit(b); setOutputDirty(false) }} label="End with COMMIT" />
                  <Switch checked={rollback} onChange={(b) => { setRollback(b); setOutputDirty(false) }} label="Append rollback (commented)" />
                </div>
              </div>
            </Card>
            <Card>
              <CardHeader title={`${rows.length} job${rows.length === 1 ? '' : 's'} in this script`} description="Edits stay in this page only." action={<Button size="sm" variant="ghost" icon={<RefreshCcw className="h-3.5 w-3.5" />} onClick={() => { setRows([]); setOutputDirty(false) }}>Pick other jobs</Button>} />
              <DataTable rows={rows} columns={cols} rowKey={(r) => r._id} label="Jobs" dense />
            </Card>
          </div>
          <Card className="flex flex-col">
            <CardHeader title="Generated script" description={<span className="tabular">{stats.lines.toLocaleString()} lines · {stats.chunks} TO_CLOB pieces · longest line {stats.longest.toLocaleString()} chars</span>}
              action={<div className="flex gap-2">
                {outputDirty && <Button size="sm" variant="ghost" icon={<Undo2 className="h-3.5 w-3.5" />} onClick={() => setOutputDirty(false)}>Regenerate</Button>}
                <Button size="sm" disabled={locked} icon={<Copy className="h-3.5 w-3.5" />} onClick={async () => toast[(await copyText(output)) ? 'success' : 'error']('Copied script')}>Copy</Button>
                <Button size="sm" variant="primary" disabled={locked} title={locked ? 'Configs with errors can’t be inserted or updated' : undefined} icon={<Download className="h-3.5 w-3.5" />} onClick={() => downloadText(`resiliency_${kind}_${rows.length}_${env}_${stamp()}.sql`, output)} data-testid="download-sql">Download .sql</Button>
              </div>} />
            {locked && <div className="mx-5 mb-3"><InsertGateBanner blocked={gate.blocked} results={gate.results} names={(k) => rows.find((r) => r._id === k)?.mapping_nm || k}
              onFix={(k) => { const r = rows.find((x) => x._id === k); if (r) { setEditing(r); setEditText(JSON.stringify({ workflow_nm: r.workflow_nm, mapping_nm: r.mapping_nm, job_nm: r.job_nm, subject_area: r.subject_area, is_active: r.is_active, start_time: r.start_time, end_time: r.end_time, config_json: r.config }, null, 2)); setEditErr(null) } }}
              onRemove={(k) => setRows(rows.filter((x) => x._id !== k))} /></div>}
            {stats.longest > 2499 && !sqlplus && <p className="mx-5 mb-2 rounded-lg bg-info/10 px-3 py-1.5 text-[12.5px] text-info">Some lines exceed 2,499 characters. SQL Developer and Toad run this fine; for SQL*Plus turn on SQL*Plus-safe lines.</p>}
            {outputDirty && <p className="mx-5 mb-2 rounded-lg bg-warn/10 px-3 py-1.5 text-[12.5px] text-warn">You edited the script by hand. Changing settings won't overwrite it until you regenerate.</p>}
            <div className="px-5 pb-5"><CodeEditor value={output} onChange={(v) => { setOutput(v); setOutputDirty(true) }} lang="sql" height="68vh" label="sql-output" /></div>
          </Card>
        </div>
      )}
      <Drawer open={!!editing} onClose={() => setEditing(null)} title="Edit before generating" description={<span className="font-mono">{editing?.mapping_nm}</span>} width="max-w-3xl"
        footer={<><Button onClick={() => setEditing(null)}>Cancel</Button><Button variant="primary" disabled={!!editErr} onClick={() => {
          try {
            const v = JSON.parse(editText)
            setRows(rows.map((x) => (x._id === editing!._id ? { ...x, workflow_nm: v.workflow_nm, mapping_nm: v.mapping_nm, job_nm: v.job_nm, subject_area: v.subject_area, is_active: v.is_active, start_time: v.start_time, end_time: v.end_time, config: v.config_json, edited: true } : x)))
            setOutputDirty(false); setEditing(null)
          } catch (e) { setEditErr((e as Error).message) }
        }}>Apply to script</Button></>}>
        <p className="mb-3 text-[13px] text-ink-2">Change names (for example when promoting to another environment), columns or any CONFIG_JSON key. The database is not changed.</p>
        <CodeEditor value={editText} height="65vh" label="row-json" onChange={(t) => { setEditText(t); try { JSON.parse(t); setEditErr(null) } catch (e) { setEditErr((e as Error).message) } }} />
        {editErr && <p className={cn('mt-2 text-[12px] text-bad')}>{editErr}</p>}
      </Drawer>
    </div>
  )
}
