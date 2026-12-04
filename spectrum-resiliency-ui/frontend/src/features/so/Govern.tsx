import { categoryLabel } from '@/lib/displayWords'
import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ResultDownload } from './ResultDownload'
import { CheckCircle2, Download, FileSpreadsheet, FileText, Play, XCircle } from 'lucide-react'
import { toast } from 'sonner'
import { PageHeader } from '@/components/layout/Shell'
import { Button, EmptyState, Skeleton } from '@/components/ui/core'
import { CodeEditor } from '@/components/ui/extras'
import { api } from '@/lib/api'
import { dismissTask, startTask, useTask } from '@/lib/backgroundTasks'
import { usePersistentState } from '@/lib/persistentState'
import { useAuth } from '@/lib/auth'
import { useEnv } from '@/lib/env'
import { cn } from '@/lib/utils'
import { type Action, DemoBadge, fmtN, Section, SevChip } from './common'
import { useSoMeta } from './hooks'
import { ConnectionPicker, schemasLabel, useAnalysisConnection } from './analysisSources'
import { SearchSelect } from '@/components/ui/select'

export function ApprovalsPage() {
  const { env } = useEnv()
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['so-approvals', env], queryFn: () => api<{ items: Action[]; can_approve: boolean; me: string }>('/so/approvals') })
  const decide = useMutation({ mutationFn: ({ id, approve }: { id: string; approve: boolean }) => api(`/so/actions/${id}/decide`, { method: 'POST', body: { approve, comment: approve ? 'Approved from the approvals inbox' : 'Rejected from the approvals inbox' } }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['so-approvals', env] }); toast.success('Decision recorded') }, onError: (e: Error) => toast.error(e.message) })
  return (
    <div className="space-y-5">
      <PageHeader title="Releases and approvals" description="Actions waiting for an approver. You cannot approve your own." />
      <div className="so-panel">
        {q.isLoading ? <div className="p-4"><Skeleton className="h-40" /></div> : !q.data?.items.length ? <EmptyState icon={<CheckCircle2 />} title="Nothing is waiting for approval" body="Actions proposed from an incident appear here with their dry-run." /> :
          <ul className="divide-y divide-line">{q.data.items.map((a) => (
            <li key={a.action_id} className="grid gap-3 p-4 md:grid-cols-[1fr_auto]">
              <div><div className="flex items-center gap-2">{a.severity && <SevChip sev={a.severity} />}<span className="font-semibold">{a.title}</span></div>
                <div className="mt-0.5 text-[12px] text-ink-3"><Link to={`/incidents/${a.incident_id}#actions`} className="link">{a.incident_title}</Link> · proposed by {a.proposed_by} · risk {a.risk}</div>
                {a.dry_run && <ol className="ml-4 mt-1.5 list-decimal text-[12px] text-ink-2">{a.dry_run.steps.map((s, k) => <li key={k}>{s}</li>)}</ol>}</div>
              <div className="flex items-start gap-2">{q.data.can_approve && a.proposed_by !== q.data.me ? <>
                <Button size="sm" variant="primary" onClick={() => decide.mutate({ id: a.action_id, approve: true })}>Approve</Button>
                <Button size="sm" variant="secondary" onClick={() => decide.mutate({ id: a.action_id, approve: false })}>Reject</Button></>
                : <span className="text-[12px] text-ink-3">{q.data.can_approve ? 'You proposed this' : 'Needs an approver'}</span>}</div>
            </li>))}</ul>}
      </div>
    </div>
  )
}

export function ReportsPage() {
  const { env } = useEnv()
  const qc = useQueryClient()
  const list = useQuery({ queryKey: ['so-reports', env], queryFn: () => api<{ items: { report_id: string; title: string; kind: string; created_at: number; url: string; meta: { products?: number; open_incidents?: number; source?: string } }[] }>('/so/reports') })
  const gen = useMutation({ mutationFn: (fmt: string) => api<{ title: string; url: string }>(`/so/reports?fmt=${fmt}`, { method: 'POST' }),
    onSuccess: (r) => { qc.invalidateQueries({ queryKey: ['so-reports', env] }); toast.success(`${r.title} is ready`) }, onError: (e: Error) => toast.error(e.message) })
  return (
    <div className="space-y-5">
      <PageHeader title="Reports" description="The executive report and your trending reports, kept 30 days." />
      <Section id="gen" title="Executive report">
        <div className="flex flex-wrap gap-2">
          <Button variant="primary" loading={gen.isPending && gen.variables === 'pdf'} icon={<FileText className="h-4 w-4" />} onClick={() => gen.mutate('pdf')} data-testid="gen-pdf">PDF report</Button>
          <Button variant="secondary" loading={gen.isPending && gen.variables === 'xlsx'} icon={<FileSpreadsheet className="h-4 w-4" />} onClick={() => gen.mutate('xlsx')} data-testid="gen-xlsx">Excel workbook</Button>
          <Button variant="secondary" loading={gen.isPending && gen.variables === 'pptx'} onClick={() => gen.mutate('pptx')}>PowerPoint</Button>
          <Button variant="ghost" loading={gen.isPending && gen.variables === 'html'} onClick={() => gen.mutate('html')}>HTML</Button>
        </div>
        <p className="mt-2 text-[12px] text-ink-3">Portfolio status, SLO adherence, incidents with their recovery timeline, and the queries behind every figure. Rendered with the Studio's report kit; private to you.</p>
      </Section>
      <Section id="list" title="Your reports">
        {!list.data?.items.length ? <p className="text-[13px] text-ink-3">No reports yet. Generate the executive report above, or download an HTML report on DQ, load or per-column trending and it appears here.</p> :
          <ul className="divide-y divide-line">{list.data.items.map((r) => <li key={r.report_id} className="flex items-center gap-3 py-2 text-[13px]"><FileText className="h-4 w-4 text-brand-600" /><span className="flex-1"><b>{r.title}</b> <span className="text-ink-3">· {r.meta.source || 'Executive report'} · {r.kind.toUpperCase()}{r.meta.products != null ? ` · ${r.meta.products} products, ${r.meta.open_incidents} open incidents` : ''} · {new Date(r.created_at * 1000).toLocaleString([], { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' })}</span></span>
            <a href={r.url} download className="link flex items-center gap-1" data-testid="report-download"><Download className="h-3.5 w-3.5" />Download</a></li>)}</ul>}
      </Section>
    </div>
  )
}

export function SystemHealthPage() {
  const q = useQuery({ queryKey: ['so-health'], queryFn: () => api<{ ok: boolean; demo: boolean; clock: string; checks: { name: string; ok: boolean; detail: string; ms: number }[] }>('/so/system/health') })
  const prov = useQuery({ queryKey: ['copilot-providers'], queryFn: () => api<Record<string, { available: boolean; reason: string | null; describe: string }> & { active: string; tools: { name: string; description: string }[] }>('/copilot/providers') })
  return (
    <div className="space-y-5">
      <PageHeader title="System health" description="Readiness of every component the platform needs." actions={q.data?.demo ? <DemoBadge /> : null} />
      <Section id="checks" title={q.data ? (q.data.ok ? 'All required components are healthy' : 'Some components need attention') : 'Checking…'}>
        {!q.data ? <Skeleton className="h-48" /> : <ul className="divide-y divide-line">{q.data.checks.map((c) => <li key={c.name} className="grid grid-cols-[auto_1fr_auto] items-start gap-3 py-2.5 text-[13px]">
          {c.ok ? <CheckCircle2 className="mt-0.5 h-4 w-4 st-ok" /> : <XCircle className="mt-0.5 h-4 w-4 st-crit" />}<div><div className="font-semibold">{c.name}</div><div className="text-[12px] text-ink-3 break-all">{c.detail}</div></div><span className="text-[12px] tabular text-ink-3">{c.ms} ms</span></li>)}</ul>}
      </Section>
      {prov.data && <Section id="prov" title="Analyst engines and approved tools">
        <ul className="mb-3 space-y-1.5 text-[13px]">{(['investigator', 'claude_cli'] as const).map((k) => { const p = prov.data[k]; return p && <li key={k} className="flex items-start gap-2">{p.available ? <CheckCircle2 className="mt-0.5 h-4 w-4 st-ok" /> : <XCircle className="mt-0.5 h-4 w-4 st-idle" />}<span><b>{p.describe}</b>{prov.data.active === k && <span className="ml-2 rounded bg-sunken px-1.5 text-[11px]">active</span>}{p.reason && <div className="text-[12px] text-ink-3">{p.reason}</div>}</span></li> })}</ul>
        <div className="grid gap-1.5 sm:grid-cols-2">{prov.data.tools.map((t) => <div key={t.name} className="rounded-md border border-line px-2.5 py-1.5 text-[12px]"><span className="font-mono font-semibold">{t.name}</span><div className="text-ink-3">{t.description}</div></div>)}</div>
      </Section>}
      <StoragePanel />
    </div>
  )
}

type HK = { settings: Record<string, number>; sizes: Record<string, number>; last_run: null | { at: number; elapsed_ms: number; removed: Record<string, number>; log_rotated: boolean; db_compacted: boolean; before: Record<string, number>; after: Record<string, number> } }
const mb = (b?: number) => (b == null ? '–' : b < 1024 * 1024 ? `${Math.max(1, Math.round(b / 1024))} KB` : `${(b / 1024 / 1024).toFixed(1)} MB`)

/** Administrators: what the app keeps, how big it is, and the last clean-up. */
function StoragePanel() {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['so-housekeeping'], queryFn: () => api<HK>('/so/housekeeping'), retry: false })
  const run = useMutation({ mutationFn: () => api<HK['last_run']>('/so/housekeeping/run', { method: 'POST' }),
    onSuccess: (r) => { qc.invalidateQueries({ queryKey: ['so-housekeeping'] }); const n = Object.values(r?.removed || {}).reduce((a, b) => a + b, 0); toast.success(n ? `Cleaned up ${n} old item${n === 1 ? '' : 's'}` : 'Nothing past its retention yet') },
    onError: (e: Error) => toast.error(e.message) })
  if (q.isError || !q.data) return null          // administrators only
  const { settings: st, sizes: sz, last_run: lr } = q.data
  const rows: [string, string][] = [['Audit trail', `${st.audit_days} days`], ['Query log', `${st.query_log_days} days`], ['Insight Agent chats (idle)', `${st.conversation_days} days`],
    ['Generated reports', `${st.report_days} days`], ['Closed incidents', `${st.incident_days} days (open ones are kept)`], ['Claude usage', `${st.llm_usage_days} days`],
    ['Run journals', `${st.journal_hours} hours`], ['Server log', `rotated past ${st.log_max_mb} MB, ${st.log_keep} copies`]]
  return (
    <Section id="storage" title="Storage and retention" aside={<Button size="sm" variant="secondary" loading={run.isPending} onClick={() => run.mutate()} data-testid="housekeeping-run">Run clean-up now</Button>}>
      <div className="grid gap-4 lg:grid-cols-2">
        <div>
          <div className="mb-2 grid grid-cols-2 gap-2 sm:grid-cols-4" data-testid="storage-sizes">
            {([['Database', sz.database_bytes], ['Reports', sz.reports_bytes], ['Run journals', sz.journals_bytes], ['Server log', sz.server_log_bytes]] as const).map(([k, v]) => (
              <div key={k} className="rounded-xl border border-line px-3 py-2"><div className="text-[12px] text-ink-3">{k}</div><div className="text-[17px] font-semibold tabular text-ink">{mb(v)}</div></div>))}
          </div>
          <p className="text-[12.5px] text-ink-3">{lr ? <>Last clean-up {new Date(lr.at * 1000).toLocaleString()} in {lr.elapsed_ms} ms: {Object.entries(lr.removed).filter(([, v]) => v).map(([k, v]) => `${v} ${k.replace(/_/g, ' ')}`).join(', ') || 'nothing past its retention'}{lr.log_rotated ? ', server log rotated' : ''}{lr.db_compacted ? ', database compacted' : ''}.</> : 'Runs about two minutes after start, then daily.'}</p>
        </div>
        <table className="w-full text-[13px]"><tbody>{rows.map(([k, v]) => <tr key={k} className="border-t border-line first:border-t-0"><td className="py-1.5 pr-3 text-ink-2">{k}</td><td className="py-1.5 text-right font-semibold tabular text-ink">{v}</td></tr>)}</tbody></table>
      </div>
      <p className="mt-2 text-[12px] text-ink-3">Each limit is a server setting (SO_RETAIN_*_DAYS, SO_LOG_MAX_MB); see INSTALL_LINUX.md. Every clean-up is recorded in the audit trail.</p>
    </Section>
  )
}

export function AuditTrailPage() {
  const { env } = useEnv()
  const [cat, setCat] = useState('')
  const q = useQuery({ queryKey: ['so-audit', env, cat], queryFn: () => api<{ items: { audit_id: number; at: number; correlation_id: string; actor: string; env: string; category: string; action: string; object_type: string; object_id: string; outcome: string; detail: unknown }[] }>('/so/audit', { query: { category: cat || undefined } }) })
  const ql = useQuery({ queryKey: ['so-queries', env], queryFn: () => api<{ items: { query_id: string; at: number; actor: string; source: string; purpose: string; status: string; row_count: number; elapsed_ms: number; error: string }[]; scope: string }>('/so/queries') })
  return (
    <div className="space-y-5">
      <PageHeader title="Audit trail" description={<>One trail for sign-ins, queries, Analyst answers, incidents, approvals and reports, joined by correlation id. Configuration changes are also in the <Link to="/admin/audit" className="link">Studio audit log</Link>.</>} />
      <Section id="aud" title="Events" aside={<SearchSelect label="Category" testId="audit-category" className="w-48" triggerClassName="h-8 text-[12.5px]" align="right" value={cat} onChange={setCat} options={[{ value: '', label: 'All categories' }, ...['auth', 'authz', 'query', 'copilot', 'jira', 'incident', 'action', 'approval', 'report'].map((c) => ({ value: c, label: categoryLabel(c) }))]} />}>
        {!q.data ? <Skeleton className="h-40" /> : <div className="max-h-[480px] overflow-auto" tabIndex={0} role="region" aria-label="Audit events"><table className="w-full text-[12.5px]"><thead><tr className="text-left">{['Time', 'Actor', 'Category', 'Action', 'Object', 'Outcome', 'Correlation'].map((h) => <th key={h} scope="col" className="px-2 py-1.5">{h}</th>)}</tr></thead>
          <tbody>{q.data.items.map((r) => <tr key={r.audit_id} className="border-t border-line"><td className="px-2 py-1.5 whitespace-nowrap tabular">{new Date(r.at * 1000).toLocaleString()}</td><td className="px-2 py-1.5">{r.actor}</td><td className="px-2 py-1.5">{categoryLabel(r.category)}</td><td className="px-2 py-1.5 font-semibold">{r.action}</td><td className="px-2 py-1.5 font-mono text-[11.5px]">{r.object_id}</td>
            <td className={cn('px-2 py-1.5', r.outcome !== 'OK' && 'font-semibold st-crit')}>{r.outcome}</td><td className="px-2 py-1.5 font-mono text-[11px] text-ink-3">{r.correlation_id}</td></tr>)}</tbody></table></div>}
      </Section>
      <Section id="ql" title="Query log" aside={<span className="text-[12px] text-ink-3">{ql.data?.scope}</span>}>
        {!ql.data ? <Skeleton className="h-32" /> : <div className="max-h-[360px] overflow-auto" tabIndex={0} role="region" aria-label="Query log"><table className="w-full text-[12.5px]"><thead><tr className="text-left">{['Query', 'Time', 'Actor', 'Source', 'Purpose', 'Status', 'Rows', 'ms'].map((h) => <th key={h} scope="col" className="px-2 py-1.5">{h}</th>)}</tr></thead>
          <tbody>{ql.data.items.map((r) => <tr key={r.query_id} className="border-t border-line"><td className="px-2 py-1.5 font-mono text-[11.5px]">{r.query_id}</td><td className="px-2 py-1.5 whitespace-nowrap">{new Date(r.at * 1000).toLocaleTimeString()}</td><td className="px-2 py-1.5">{r.actor}</td><td className="px-2 py-1.5">{categoryLabel(r.source)}</td><td className="px-2 py-1.5">{r.purpose}{r.error && <div className="st-crit">{r.error}</div>}</td><td className={cn('px-2 py-1.5 font-semibold', r.status !== 'OK' && 'st-crit')}>{r.status}</td><td className="px-2 py-1.5 tabular">{fmtN(r.row_count)}</td><td className="px-2 py-1.5 tabular">{r.elapsed_ms}</td></tr>)}</tbody></table></div>}
      </Section>
    </div>
  )
}

const SAMPLE = `SELECT BUSINESS_DT, PRODUCT_ID, RUN_STATUS, TGT_ROW_CNT, REJECT_ROW_CNT
FROM ETL_AUDIT.LOAD_RUN_AUDIT
WHERE BUSINESS_DT >= TRUNC(SYSDATE) - 3
ORDER BY BUSINESS_DT DESC, PRODUCT_ID`

type SqlResult = { query_id: string; columns: string[]; rows: unknown[][]; row_count: number; truncated: boolean; elapsed_ms: number; source: string; tables: string[] }
const KEEP_ROWS = 10_000          // the most rows kept for the next visit (the server's own row cap is lower)

export function SqlAnalysisPage() {
  const meta = useSoMeta()
  // the query, the result table and a query that is still running are kept until the person clears them or signs out
  const [sql, setSql] = usePersistentState('sql.analysis.text', SAMPLE)
  const [r, setR] = usePersistentState<SqlResult | null>('sql.analysis.result', null)
  const [err, setErr] = usePersistentState('sql.analysis.error', '')
  const db = useAnalysisConnection()
  const task = useTask<SqlResult>('sql.analysis.run')
  const pending = task?.status === 'running'
  const start = () => {
    setErr('')
    startTask<SqlResult>('sql.analysis.run', 'SQL analysis: running your query', '/investigate/sql', (signal) => api<SqlResult>('/so/sql', { method: 'POST', signal, body: { sql, purpose: 'SQL analysis page', connection: db.connection || undefined } }))
      .catch(() => undefined)                                    // the outcome is picked up below, whether or not this page is open
  }
  useEffect(() => {
    if (!task || task.status === 'running') return
    if (task.status === 'done' && task.result) setR(task.result.rows.length > KEEP_ROWS ? { ...task.result, rows: task.result.rows.slice(0, KEEP_ROWS), truncated: true } : task.result)
    else if (task.status === 'error') { setErr(task.error || 'It failed'); setR(null) }
    dismissTask('sql.analysis.run')
  }, [task?.status]) // eslint-disable-line react-hooks/exhaustive-deps
  const clear = () => { setR(null); setErr('') }
  return (
    <div className="space-y-5">
      <PageHeader title="SQL analysis" description="Read-only SELECTs through the Analyst's guard. Every run is logged." actions={meta.data?.demo ? <DemoBadge /> : null} />
      <Section id="ed" title="Query" aside={<span className="text-[12px] text-ink-3">Oracle dialect · schemas {db.current && !db.current.default ? schemasLabel(db.current, 8) : 'CHARTER, DODS, ETL_AUDIT'}</span>}>
        <ConnectionPicker className="mb-3" />
        <CodeEditor value={sql} onChange={setSql} lang="sql" height="180px" label="SQL" />
        <div className="mt-3 flex items-center gap-2"><Button variant="primary" icon={<Play className="h-4 w-4" />} loading={pending} onClick={start} data-testid="run-sql">Run</Button>
          <Button variant="ghost" onClick={() => setSql('DELETE FROM CHARTER.ACCOUNT WHERE 1=1')}>Try a blocked statement</Button>
          <Link to="/studio/sql" className="link ml-auto text-[12.5px]">Config SQL studio (EH)</Link></div>
        {err && <div role="alert" className="mt-3 rounded-lg border border-bad/30 bg-bad/5 p-3 text-[13px] text-bad">Refused: {err}</div>}
      </Section>
      {r && <Section id="res" title={`${r.query_id} · ${r.row_count} rows${r.truncated ? ' (row cap reached)' : ''} · ${r.elapsed_ms} ms`} aside={<span className="flex items-center gap-3"><button type="button" onClick={clear} className="link text-[12.5px] cursor-pointer" data-testid="sql-clear">Clear result</button><span className="text-[12px] text-ink-3">{r.source} · {r.tables.join(', ')}</span><ResultDownload result={r} sql={sql} /></span>}>
        <div className="max-h-[420px] overflow-auto"><table className="w-full text-[12.5px]"><thead><tr>{r.columns.map((c) => <th key={c} scope="col" className="px-2 py-1.5 text-left">{c}</th>)}</tr></thead><tbody>{r.rows.map((row, i) => <tr key={i} className="border-t border-line">{row.map((v, j) => <td key={j} className="whitespace-nowrap px-2 py-1 tabular">{v == null ? '' : String(v)}</td>)}</tr>)}</tbody></table></div>
      </Section>}
    </div>
  )
}

export function MyWorkspacePage() {
  const { user } = useAuth()
  const { env } = useEnv()
  const inc = useQuery({ queryKey: ['so-incidents', env], queryFn: () => api<{ items: { incident_id: string; title: string; severity: string; state: string; owner: string | null }[] }>('/so/incidents') })
  const ap = useQuery({ queryKey: ['so-approvals', env], queryFn: () => api<{ items: Action[]; can_approve: boolean; me: string }>('/so/approvals') })
  const convs = useQuery({ queryKey: ['copilot-convs'], queryFn: () => api<{ items: { conversation_id: number; title: string; updated_at: number }[] }>('/copilot/conversations') })
  const mine = (inc.data?.items || []).filter((i) => i.owner === user?.email && i.state !== 'CLOSED')
  const unowned = (inc.data?.items || []).filter((i) => !i.owner?.includes('@') && i.state === 'DETECTED')
  return (
    <div className="space-y-5">
      <PageHeader title={`Good to see you, ${user?.name?.split(' ')[0] || ''}`} description="What is yours to act on in this environment." />
      <div className="grid gap-5 lg:grid-cols-3">
        <Section id="mine" title="Incidents you own">{mine.length ? <ul className="space-y-2">{mine.map((i) => <li key={i.incident_id} className="flex items-center gap-2 text-[13px]"><SevChip sev={i.severity} /><Link className="link" to={`/incidents/${i.incident_id}`}>{i.title}</Link></li>)}</ul> : <p className="text-[13px] text-ink-3">None. Unacknowledged incidents: {unowned.length}. <Link className="link" to="/incidents">Pick one up</Link></p>}</Section>
        <Section id="ap" title="Approvals">{ap.data?.can_approve ? <p className="text-[13px]">{ap.data.items.filter((a) => a.proposed_by !== ap.data.me).length} waiting for you; approve them on each incident. <Link className="link" to="/incidents">Open incidents</Link></p> : <p className="text-[13px] text-ink-3">Your role doesn't approve actions in {env}.</p>}</Section>
        <Section id="cv" title="Recent Analyst conversations">{convs.data?.items.length ? <ul className="space-y-1.5 text-[13px]">{convs.data.items.slice(0, 6).map((c) => <li key={c.conversation_id} className="truncate">{c.title}</li>)}</ul> : <p className="text-[13px] text-ink-3">No conversations yet.</p>}</Section>
      </div>
    </div>
  )
}
