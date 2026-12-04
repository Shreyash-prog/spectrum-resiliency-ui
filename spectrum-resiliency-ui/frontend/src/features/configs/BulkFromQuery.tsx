/* eslint-disable @typescript-eslint/no-explicit-any */
// SQL studio, "Select with SQL + changes file": a SELECT picks the configs (any filter),
// a values file lists config paths and their new values, and every matched row is loaded
// into the script builder with its changes applied. Nothing is written to the database.
import { useState } from 'react'
import { Database, Download, FileUp, ListChecks, Play } from 'lucide-react'
import { toast } from 'sonner'
import { api } from '@/lib/api'
import { downloadText } from '@/lib/utils'
import { Badge, Button, Field, Select, Textarea } from '@/components/ui/core'
import { CodeEditor } from '@/components/ui/extras'
import type { SqlRow } from '@/lib/sqlgen'

const EXAMPLE_SQL = `SELECT WORKFLOW_NM, MAPPING_NM, JOB_NM
  FROM CHARTER.INFA_PROCESS_METADATA_CFG
 WHERE IS_ACTIVE = 'Y'
   AND JSON_VALUE(CONFIG_JSON, '$.target.schema') = 'CHARTER'`
const EXAMPLE_CHANGES = `config_path,value,op
email.from,Resiliency_Team_DQ_Automation@cox.com,
abort_on_error.enabled,true,
load.lag_days,2,
old.unused_key,,unset`

export type Loaded = SqlRow & { changes: string[] }
type Preview = {
  matched: number; truncated: boolean; limit: number; runtime_ms: number; connection: string; env: string
  ops: { op: string; path: string; value: any }[]; parse_errors: string[]
  results: { key: { workflow_nm: string; mapping_nm: string; job_nm: string }; ok: boolean; error?: string; changed_paths: string[]; unchanged?: boolean; notes: string[]
    before: any; after: any; columns: Record<string, any>; columns_before?: Record<string, any>; connection?: string }[]
}

export function BulkFromQuery({ connections, onLoad }: { connections: string[]; onLoad: (rows: { after: Loaded; before: SqlRow; connection?: string }[]) => void }) {
  const [conn, setConn] = useState('')
  const [sql, setSql] = useState(EXAMPLE_SQL)
  const [changes, setChanges] = useState('')
  const [fileName, setFileName] = useState('')
  const [busy, setBusy] = useState(false)
  const [p, setP] = useState<Preview | null>(null)

  const preview = async () => {
    setBusy(true); setP(null)
    try { setP(await api<Preview>('/studio/bulk-script/preview', { body: { sql, connection: conn || null, changes_text: changes, changes_name: fileName } })) }
    catch (e) { toast.error((e as Error).message) } finally { setBusy(false) }
  }
  const usable = p ? p.results.filter((r) => r.ok || !r.error) : []
  const load = () => {
    if (!p) return
    onLoad(p.results.map((r) => ({
      connection: r.connection,
      after: { ...r.key, subject_area: r.columns.subject_area, is_active: r.columns.is_active, start_time: r.columns.start_time, end_time: r.columns.end_time, config: r.after, changes: r.changed_paths },
      before: { ...r.key, ...(r.columns_before || r.columns), config: r.before },
    })))
  }
  const bad = p ? p.results.filter((r) => !r.ok) : []

  return (
    <div className="space-y-4 px-5 pb-5" data-testid="bulk-from-query">
      <p className="text-[13px] text-ink-2">Pick the configs with a SELECT (any filter you like), list the changes in a file, and every matched config is loaded into the script with them applied. Read-only: nothing is written until you run the script.</p>
      <div className="grid gap-4 lg:grid-cols-2">
        <div className="space-y-2">
          <div className="flex flex-wrap items-end gap-3">
            <Field label="Run the SELECT on"><Select value={conn} onChange={(e) => setConn(e.target.value)} data-testid="bq-connection"><option value="">Default metadata DB</option>{connections.map((c) => <option key={c}>{c}</option>)}</Select></Field>
            <span className="pb-2 text-[12px] text-ink-3">Return WORKFLOW_NM, MAPPING_NM and JOB_NM. Up to 500 configs.</span>
          </div>
          <CodeEditor value={sql} onChange={setSql} lang="sql" height="210px" label="bq-sql" />
        </div>
        <div className="space-y-2">
          <div className="flex flex-wrap items-center gap-2">
            <span className="label">Changes file</span>
            <label className="inline-flex cursor-pointer items-center gap-1.5 rounded-lg border border-line px-2.5 py-1 text-[12.5px] font-semibold hover:bg-sunken">
              <FileUp className="h-3.5 w-3.5" />Upload .csv / .json / .txt
              <input type="file" accept=".csv,.tsv,.txt,.json" className="sr-only" data-testid="bq-file" onChange={async (e) => { const f = e.target.files?.[0]; if (f) { setFileName(f.name); setChanges(await f.text()) } }} />
            </label>
            {fileName && <Badge tone="neutral">{fileName}</Badge>}
            <Button size="sm" variant="ghost" icon={<Download className="h-3.5 w-3.5" />} onClick={() => downloadText('changes_example.csv', EXAMPLE_CHANGES + '\n')}>Example</Button>
          </div>
          <Textarea value={changes} onChange={(e) => { setChanges(e.target.value); setFileName('') }} rows={9} className="font-mono text-[12px]" placeholder={EXAMPLE_CHANGES} aria-label="Changes" data-testid="bq-changes" />
          <p className="text-[12px] text-ink-3">CSV with config_path,value[,op] · JSON {'{'}"path": value{'}'} · or lines "path = value". Values are read as JSON when they are JSON (true, 5, ["a","b"]); op is set (default), unset or merge. @is_active, @subject_area, @start_time, @end_time change columns.</p>
        </div>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <Button variant="primary" icon={<Play className="h-4 w-4" />} loading={busy} disabled={!sql.trim()} onClick={preview} data-testid="bq-preview">Find the configs and preview changes</Button>
        {p && <span className="inline-flex items-center gap-1.5 text-[12.5px] text-ink-2"><Database className="h-3.5 w-3.5" />{p.matched} config{p.matched === 1 ? '' : 's'} matched in {p.env} · {p.connection} · {p.runtime_ms} ms{p.truncated ? ` · only the first ${p.limit}` : ''}</span>}
      </div>
      {p && (
        <div className="space-y-3">
          {p.parse_errors.length > 0 && <div className="rounded-xl border border-bad/30 bg-bad/[0.05] p-3 text-[12.5px]" data-testid="bq-errors"><b className="text-bad">Fix these lines in the changes file:</b><ul className="list-disc pl-5">{p.parse_errors.map((x) => <li key={x}>{x}</li>)}</ul></div>}
          {p.ops.length > 0 && <div className="rounded-xl border border-line p-3 text-[12.5px]"><b>{p.ops.length} change{p.ops.length === 1 ? '' : 's'} per config:</b>
            <ul className="mt-1 space-y-0.5 font-mono text-[12px]">{p.ops.map((o) => <li key={o.op + o.path}><Badge tone={o.op === 'unset' ? 'warn' : 'brand'}>{o.op}</Badge> {o.path}{o.op !== 'unset' && <> = <span className="text-ink-2">{JSON.stringify(o.value)}</span></>}</li>)}</ul></div>}
          {p.results.length > 0 && (
            <div className="max-h-72 overflow-auto rounded-xl border border-line">
              <table className="w-full text-[12.5px]" aria-label="Matched configs" data-testid="bq-results">
                <thead className="sticky top-0 bg-sunken text-left text-[12px] text-ink-3"><tr><th className="px-3 py-1.5">Config</th><th className="px-3 py-1.5">What changes</th><th className="px-3 py-1.5">Check</th></tr></thead>
                <tbody>{p.results.map((r) => (
                  <tr key={`${r.key.workflow_nm}|${r.key.mapping_nm}|${r.key.job_nm}`} className="border-t border-line align-top">
                    <td className="px-3 py-1.5"><div className="font-mono font-semibold">{r.key.mapping_nm}</div><div className="text-[12px] text-ink-3">{r.key.workflow_nm} / {r.key.job_nm}</div></td>
                    <td className="px-3 py-1.5">{r.unchanged ? <span className="text-ink-3">nothing (already set)</span> : <span className="font-mono text-[12px]">{r.changed_paths.join(', ')}</span>}{r.notes?.length > 0 && <div className="text-[12px] text-ink-3">{r.notes.join('; ')}</div>}</td>
                    <td className="px-3 py-1.5">{r.ok ? <Badge tone="ok">ok</Badge> : <Badge tone="bad">{(r.error || 'error').slice(0, 80)}</Badge>}</td>
                  </tr>
                ))}</tbody>
              </table>
            </div>
          )}
          {p.matched > 0 && (
            <div className="flex flex-wrap items-center gap-3">
              <Button variant="primary" icon={<ListChecks className="h-4 w-4" />} disabled={!usable.length} onClick={load} data-testid="bq-load">Load {p.results.length} into the script</Button>
              {bad.length > 0 && <span className="text-[12.5px] text-warn">{bad.length} config{bad.length === 1 ? '' : 's'} fail the config check; the script builder holds them back from INSERT / UPDATE until fixed.</span>}
            </div>
          )}
        </div>
      )}
    </div>
  )
}
