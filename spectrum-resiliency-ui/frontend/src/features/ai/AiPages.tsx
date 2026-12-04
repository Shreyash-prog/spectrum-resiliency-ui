/* eslint-disable @typescript-eslint/no-explicit-any */
import { useEffect, useMemo, useState } from 'react'
import { AlertTriangle, Bot, ClipboardCopy, FileSpreadsheet, FlaskConical, Loader2, Play, Plug, Save, ScrollText, Sparkles, Terminal, ThumbsDown, ThumbsUp, Upload, XCircle } from 'lucide-react'
import { toast } from 'sonner'
import { api } from '@/lib/api'
import { bridgeRequest, useBridge, aiName } from '@/lib/gleanBridge'
import { useSearchParams } from 'react-router-dom'
import { useAuth } from '@/lib/auth'
import { useEnv } from '@/lib/env'
import { copyText, fmtNum } from '@/lib/utils'
import { Badge, Button, Card, CardHeader, Field, Input, Select, Tabs, Textarea } from '@/components/ui/core'
import { CodeEditor, Stat } from '@/components/ui/extras'
import { DataTable, type Column } from '@/components/ui/table'
import { PageHeader } from '@/components/layout/Shell'
import { SchemaPicker } from '@/features/configs/fields'
import { fmtCell } from '@/features/dq/common'
import { CATEGORY_LABEL, parseGleanResponse, scenarioToTest, testToScenario, type GleanParse, type ReliabilityReportData, type Scenario } from './glean'
import { ReliabilityReport, SeverityPill } from './ReliabilityReport'
import { PromptDrawer, PromptVersionBadge } from './PromptDrawer'
import { showBridgeSetup } from './bridge/BridgeStatus'
import { VerityPanel } from './verity/VerityPanel'
import { S2tmReview } from './s2tm/S2tmReview'
import { S2tmInventory, type InventoryState } from './s2tm/S2tmInventory'
import { S2tmDates, type DateFilters, type Period } from './s2tm/S2tmDates'
import { S2tmStepper } from './s2tm/S2tmStepper'
import { BUILDER_STEPS, builderPosition, builderRunning, builderSummary, generationStall } from './s2tm/builderLogic'
import { canContinueWithout, generateBlock, leaveOutBody, needFix } from './s2tm/inventoryLogic'
import { ConfirmDialog } from '@/components/ui/overlay'
import { AiEngineInline } from '@/features/so/aiEngine'
import { condReady, type StepId } from './s2tm/s2tmLogic'
import { useBusyClock } from './s2tm/circuitLogic'
import { forgetPrefix, loadState, usePersistentState } from '@/lib/persistentState'
import { dismissTask, startTask, useTask } from '@/lib/backgroundTasks'

export { parseScenarios } from './glean'
export type { Scenario } from './glean'

// ------------------------------------------------------------------ Claude (server side, the person's own token)
// Claude's availability is checked globally (header dot); these helpers reuse it.
type BridgeResp = { ok: boolean; result?: string; error?: string }
const bridgeSend = (msg: Record<string, unknown>): Promise<BridgeResp> => bridgeRequest(msg)

function BridgeSetup() {
  const b = useBridge()
  if (b.state === 'connected' || b.state === 'demo') return null
  return (
    <div className="flex flex-wrap items-center gap-2 rounded-lg bg-warn/10 px-3 py-2 text-[13px] text-warn">
      <Plug className="h-4 w-4" />Connect {aiName()} to ask it from here, or copy the prompt and paste the answer.
      <Button size="sm" onClick={() => showBridgeSetup()}>Connect {aiName()}</Button>
    </div>
  )
}

// ------------------------------------------------------------------ scenarios
// glean-uniform-v2: the parser lives in ./glean (uniform JSON + both legacy formats).
type Analysis = Pick<GleanParse, 'summary' | 'tests' | 'discrepancies' | 'assumptions' | 'coverage'>
const gleanContext = (a: Analysis | null) => (a ? { summary: a.summary, assumptions: a.assumptions, coverage: a.coverage } : undefined)
const FORMAT_LABEL: Record<string, string> = { uniform: 'Uniform JSON', legacy_json: 'Legacy JSON list', legacy_blocks: 'Legacy text blocks', none: 'Not recognised' }

function ParseSummary({ parsed }: { parsed: GleanParse }) {
  return (
    <div className="space-y-2 rounded-xl border border-line bg-sunken/50 p-3.5 text-[13px]" aria-live="polite">
      <div className="flex flex-wrap items-center gap-2">
        <Badge tone={parsed.format === 'uniform' ? 'ok' : parsed.format === 'none' ? 'bad' : 'warn'}>{FORMAT_LABEL[parsed.format]}</Badge>
        <Badge tone="brand">{parsed.tests.length} test{parsed.tests.length === 1 ? '' : 's'}</Badge>
        <Badge tone={parsed.discrepancies.length ? 'warn' : 'neutral'}>{parsed.discrepancies.length} discrepanc{parsed.discrepancies.length === 1 ? 'y' : 'ies'} reported</Badge>
        {parsed.assumptions.length > 0 && <Badge tone="neutral">{parsed.assumptions.length} assumption{parsed.assumptions.length === 1 ? '' : 's'}</Badge>}
        {parsed.format !== 'uniform' && parsed.format !== 'none' && <span className="text-[12px] text-ink-3">Older answer format: tests are read, but there are no discrepancies to confirm.</span>}
      </div>
      {parsed.summary && <p className="text-ink-2">{parsed.summary}</p>}
      {parsed.warnings.length > 0 && (
        <ul className="space-y-0.5 text-[12.5px] text-warn">
          {parsed.warnings.slice(0, 6).map((w, i) => <li key={i} className="flex gap-1.5"><AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden />{w}</li>)}
        </ul>
      )}
    </div>
  )
}

function ScenarioReview({ items, onChange, env, connection, schema }: { items: Scenario[]; onChange: (s: Scenario[]) => void; env: string; connection: string; schema: string }) {
  const [open, setOpen] = useState<number | null>(null)
  const [busy, setBusy] = useState<number | null>(null)
  const set = (i: number, patch: Partial<Scenario>) => onChange(items.map((s, j) => (j === i ? { ...s, ...patch } : s)))
  const test = async (i: number) => {
    setBusy(i)
    try {
      const r = await api<any>('/ai-reliability/exec-sql', { body: { env, connection, schema, sql: items[i].sql, fetch_limit: 100 } })
      set(i, { _test: r })
    } catch (e) { set(i, { _test: { ok: false, error_message: (e as Error).message } }) } finally { setBusy(null) }
  }
  const cols: Column<Scenario & { _i: number }>[] = [
    { key: 'n', header: 'Test', sort: (s) => s.name, cell: (s) => <div className="max-w-[340px]"><button className="text-left font-semibold hover:text-brand-600 cursor-pointer" onClick={() => setOpen(open === s._i ? null : s._i)}>{s.name}</button><div className="text-[12px] text-ink-3 line-clamp-2">{s._meta?.rationale || s.purpose}</div>{s._meta?.blocked && <div className="flex items-center gap-1 text-[12px] text-warn"><AlertTriangle className="h-3 w-3" aria-hidden />{s._meta.blocked}</div>}</div> },
    { key: 't', header: 'Type', sort: (s) => s._meta?.category || s.type, cell: (s) => <Badge tone="brand">{s._meta ? CATEGORY_LABEL[s._meta.category] : s.type.toLowerCase()}</Badge> },
    { key: 'sev', header: 'Severity', sort: (s) => s._meta?.severity || s.severity || '', cell: (s) => s._meta ? <SeverityPill severity={s._meta.severity} /> : <Badge tone={s.severity === 'CRITICAL' ? 'bad' : s.severity === 'WARNING' ? 'warn' : 'neutral'}>{(s.severity || '').toLowerCase()}</Badge> },
    { key: 'c', header: 'Columns', cell: (s) => <span className="mono text-ink-2 line-clamp-1">{s.columns.join(', ') || '-'}</span> },
    { key: 'tr', header: 'Test run', cell: (s) => s._test ? (s._test.ok ? <Badge tone={s._test.row_count === 0 ? 'ok' : 'warn'}>{s._test.row_count} rows · {s._test.runtime_ms}ms</Badge> : <span className="text-[12px] text-bad line-clamp-2">{s._test.error_message}</span>) : <span className="text-ink-3">-</span> },
    {
      key: 'a', header: 'Decision', cell: (s) => (
        <div className="flex items-center gap-1">
          <Button size="sm" variant="ghost" aria-label="Test SQL" loading={busy === s._i} icon={<Play className="h-3.5 w-3.5" />} onClick={() => test(s._i)} />
          <Button size="sm" variant={s.status === 'ACCEPTED' ? 'primary' : 'secondary'} icon={<ThumbsUp className="h-3.5 w-3.5" />} onClick={() => set(s._i, { status: 'ACCEPTED' })}>Accept</Button>
          <Button size="sm" variant={s.status === 'REJECTED' ? 'danger' : 'ghost'} aria-label="Reject" icon={<ThumbsDown className="h-3.5 w-3.5" />} onClick={() => set(s._i, { status: 'REJECTED' })} />
        </div>
      ),
    },
  ]
  const o = open !== null ? items[open] : null
  return (
    <div>
      <div className="flex flex-wrap items-center gap-2 px-5 pb-3">
        <Badge tone="ok">{items.filter((s) => s.status === 'ACCEPTED').length} accepted</Badge>
        <Badge tone="bad">{items.filter((s) => s.status === 'REJECTED').length} rejected</Badge>
        <Badge tone="neutral">{items.filter((s) => s.status === 'PENDING').length} undecided</Badge>
        <div className="ml-auto flex gap-2">
          <Button size="sm" onClick={() => onChange(items.map((s) => ({ ...s, status: 'ACCEPTED' })))}>Accept all</Button>
          <Button size="sm" variant="ghost" onClick={() => onChange(items.map((s) => ({ ...s, status: 'REJECTED' })))}>Reject all</Button>
        </div>
      </div>
      <DataTable rows={items.map((s, i) => ({ ...s, _i: i }))} columns={cols} rowKey={(s) => String(s._i)} label="Tests" dense />
      {o && open !== null && (
        <div className="grid gap-3 border-t border-line p-5 md:grid-cols-2">
          <Field label="Name"><Input value={o.name} onChange={(e) => set(open, { name: e.target.value })} /></Field>
          <Field label="Expected result"><Input value={o.expected_result || ''} onChange={(e) => set(open, { expected_result: e.target.value })} /></Field>
          <Field label="Purpose" className="md:col-span-2"><Input value={o.purpose || ''} onChange={(e) => set(open, { purpose: e.target.value })} /></Field>
          <div className="md:col-span-2"><span className="label">SQL</span><CodeEditor value={o.sql} onChange={(v) => set(open, { sql: v })} lang="sql" height="160px" /></div>
          {o._test?.ok && o._test.rows?.length > 0 && <div className="md:col-span-2 overflow-x-auto rounded-xl border border-line"><table className="text-[12px]"><thead><tr>{o._test.columns.map((c: string) => <th key={c} className="px-2 py-1 text-left text-ink-3">{c}</th>)}</tr></thead><tbody>{o._test.rows.slice(0, 10).map((r: any, i: number) => <tr key={i} className="border-t border-line">{o._test.columns.map((c: string) => <td key={c} className="mono px-2 py-1">{fmtCell(r[c])}</td>)}</tr>)}</tbody></table></div>}
        </div>
      )}
    </div>
  )
}

function useSaveRun(env: string, connection: string, schema: string, table: string) {
  const [saving, setSaving] = useState(false)
  const [running, setRunning] = useState(false)
  const [rk, setRk] = useState(0)
  const save = async (scenarios: Scenario[], tbl = table, sch = schema) => {
    setSaving(true)
    try {
      const r = await api<{ saved: number; statuses: string[] }>('/ai-reliability/scenarios', { body: { env, connection, schema: sch, table: tbl, scenarios: scenarios.map(({ _test, _target, _meta, ...s }) => s) } })
      const c = (k: string) => r.statuses.filter((x) => x === k).length
      toast.success(`Saved ${r.saved} tests`, { description: `${c('created')} created · ${c('updated')} updated · ${c('unchanged')} unchanged` })
    } catch (e) { toast.error((e as Error).message) } finally { setSaving(false) }
  }
  const runAll = async (tbl = table, sch = schema) => {
    setRunning(true)
    try {
      const r = await api<any>('/ai-reliability/runs', { body: { env, connection, schema: sch, table: tbl } })
      if (r.message) toast.message(r.message)
      else toast.success(`Run #${r.run_id}: ${r.totals.passed} passed, ${r.totals.failed} failed`)
      setRk((k) => k + 1)
    } catch (e) { toast.error((e as Error).message) } finally { setRunning(false) }
  }
  return { save, runAll, saving, running, rk }
}

function useEvaluate(env: string, connection: string) {
  const [report, setReport] = usePersistentState<ReliabilityReportData | null>('s2tm.builder.report', null)      // the result stays until the person starts over or signs out
  const t = useTask<ReliabilityReportData>('s2tm.builder.evaluate')                                                // the run keeps going when the page is left
  const busy = t?.status === 'running'
  const run = async (items: Scenario[], parsed: GleanParse | null, schema: string, table?: string) => {
    const list = items.filter((s) => s.status !== 'REJECTED')
    if (!list.length) return toast.error('Nothing to run: every test is rejected')
    startTask<ReliabilityReportData>('s2tm.builder.evaluate', 'Running the generated tests', '/ai/s2tm', async () => {
      const r = await api<{ report: ReliabilityReportData }>('/ai-reliability/evaluate', { body: { env, connection, schema, table, tests: list.map(scenarioToTest), discrepancies: parsed?.discrepancies || [], glean: gleanContext(parsed) } })
      return r.report
    }).catch((e) => { if ((e as Error).message) toast.error((e as Error).message) })
  }
  useEffect(() => {
    if (t?.status !== 'done' || !t.result) return
    const r = t.result; setReport(r); dismissTask('s2tm.builder.evaluate')
    const s = r.summary
    toast[s.failed || s.errored ? 'warning' : 'success'](`${s.passed} passed, ${s.failed} failed, ${s.errored} errors`, { description: `${s.confirmed_discrepancies} of ${s.discrepancies} discrepancies confirmed` })
  }, [t?.status]) // eslint-disable-line react-hooks/exhaustive-deps
  return { run, busy, report, setReport }
}

// ------------------------------------------------------------------ AI reliability page

export function AiReliabilityPage() {
  useBridge()                                              // wording follows the engine the person chose; re-render when they switch
  return (
    <div>
      <PageHeader title="Data reliability tests" description={`${aiName()} plans the checks, writes the SQL and critiques the results. Profile a table first if you want to see its columns.`} />
      <AiEngineInline className="mb-4 rounded-xl border border-line bg-surface px-3 py-2" />
      <VerityPanel />
    </div>
  )
}

function toBase64(buf: ArrayBuffer) {
  let s = ''
  const b = new Uint8Array(buf)
  for (let i = 0; i < b.length; i += 0x8000) s += String.fromCharCode(...b.subarray(i, i + 0x8000))
  return btoa(s)
}

export function S2tmPage() {
  const [sp, setSp] = useSearchParams()
  const [rk, setRk] = useState(0)                         // bumped by Start over: the tab mounts again with nothing kept
  const tab = sp.get('tab') === 'glean' ? 'glean' : 'review'
  useBridge()                                              // wording follows the engine the person chose; re-render when they switch
  return (
    <div>
      <PageHeader title="S2TM testing" description="Upload a requirement document, review the generated SQL, run it read-only." />
      <AiEngineInline className="mb-4 rounded-xl border border-line bg-surface px-3 py-2" />
      <div className="mb-5"><Tabs value={tab} onChange={(v) => setSp(v === 'review' ? {} : { tab: v }, { replace: true })} tabs={[{ value: 'review', label: 'Requirement review' }, { value: 'glean', label: `${aiName()} test builder (workbook)` }]} /></div>
      {tab === 'review' ? <S2tmReview key={rk} onStartOver={() => setRk((k) => k + 1)} /> : <S2tmGleanBuilder key={rk} onStartOver={() => setRk((k) => k + 1)} />}
    </div>
  )
}

function S2tmGleanBuilder({ onStartOver }: { onStartOver?: () => void }) {
  const { env, connections } = useEnv()
  const { can } = useAuth()
  const [file, setFile] = useState<File | null>(null)
  const [summary, setSummary] = usePersistentState<any>('s2tm.builder.summary', null)
  const [busy, setBusy] = useState(false)
  const [dialect, setDialect] = usePersistentState('s2tm.builder.dialect', 'Oracle')
  const [prefix, setPrefix] = usePersistentState('s2tm.builder.prefix', 'CHARTER.')
  const [connection, setConnection] = usePersistentState('s2tm.builder.connection', '')
  const [response, setResponse] = usePersistentState('s2tm.builder.response', '')
  const [fileKey, setFileKey] = usePersistentState('s2tm.builder.fileKey', '')          // a File cannot be kept; its name and size are
  const askTask = useTask<string>('s2tm.builder.ask')                                    // the Claude wait lives outside this page, so it survives leaving it
  const asking = askTask?.status === 'running'
  const [elapsed, setElapsed] = useState(0)
  const fileName = file?.name || fileKey.split('|')[0] || ''
  const [restoredAtMount] = useState(() => loadState('s2tm.builder.summary') != null)
  const [scenarios, setScenarios] = usePersistentState<Scenario[]>('s2tm.builder.scenarios', [])
  const [parsed, setParsed] = usePersistentState<GleanParse | null>('s2tm.builder.parsed', null)
  const [promptInfo, setPromptInfo] = useState<{ prompt: string; version?: string; end_marker?: string } | null>(null)
  const [promptOpen, setPromptOpen] = useState(false)
  const [rows, setRows] = usePersistentState<any[]>('s2tm.builder.rows', [])
  const [removed, setRemoved] = usePersistentState<string[]>('s2tm.builder.removed', [])
  const [inv, setInv] = usePersistentState<InventoryState | null>('s2tm.builder.inv', null)
  const [dateFilters, setDateFilters] = usePersistentState<DateFilters>('s2tm.builder.dateFilters', {})
  const [period, setPeriod] = usePersistentState<Period>('s2tm.builder.period', null)
  const [keys, setKeys] = usePersistentState<Record<string, string[]>>('s2tm.builder.keys', {})
  const [spec, setSpec] = usePersistentState<any>('s2tm.builder.spec', null)
  const [unverified, setUnverified] = usePersistentState<{ name: string; why: string[] }[]>('s2tm.builder.unverified', [])
  const sr = useSaveRun(env, connection, '', '')
  const ev = useEvaluate(env, connection)
  const hasTables = rows.length > 0
  const condsBad = Object.values(dateFilters).some((s) => [s.source, s.target].some((x) => x?.conds?.some((c) => !condReady({ ...c, use_period: c.use_period && !!period }))))
  const fix = needFix(inv?.states)
  const blockWhy = !summary ? 'Upload and scan the workbook first.' : hasTables ? generateBlock(inv?.counts, inv?.states, condsBad) : ''
  const canSubset = hasTables && canContinueWithout(inv?.counts, inv?.states, condsBad)
  const checking = hasTables && !inv
  const skippedSet = useMemo(() => new Set(inv?.skipped || []), [inv])
  const dateTables = useMemo(() => [...new Set(rows.map((r) => (r.target_table ? `${r.target_schema || ''}.${r.target_table}` : '')).filter(Boolean))].filter((t) => !skippedSet.has(t)).map((t) => ({ name: t, schema: t.split('.')[0], table: t.split('.')[1] })), [rows, skippedSet])
  const sourceColumns = useMemo(() => { const m: Record<string, string[]> = {}; for (const r of rows) if (r.target_table && r.source_column) (m[`${r.target_schema || ''}.${r.target_table}`] ||= []).push(String(r.source_column)); return m }, [rows])
  const via = useMemo(() => Object.fromEntries(Object.entries(inv?.resolved || {}).map(([k, v]) => [k, v.via])), [inv])
  const [optOpen, setOptOpen] = usePersistentState('s2tm.builder.optOpen', false)
  const [bigTables, setBigTables] = usePersistentState<string[]>('s2tm.builder.bigTables', [])
  useEffect(() => { if (!connection && connections.length) setConnection(connections[0].name) }, [connections, connection])
  useEffect(() => {
    if (!asking || !askTask) return
    const tick = () => setElapsed(Math.floor((Date.now() - askTask.startedAt) / 1000)); tick()
    const t = setInterval(tick, 1000); return () => clearInterval(t)
  }, [asking, askTask?.startedAt]) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (askTask?.status !== 'done' || typeof askTask.result !== 'string') return
    const text = askTask.result
    setResponse(text); const p = readResponse(text); dismissTask('s2tm.builder.ask')
    toast.success(`Parsed ${p.tests.length} tests`, { description: `${p.discrepancies.length} discrepancies reported` })
  }, [askTask?.status]) // eslint-disable-line react-hooks/exhaustive-deps
  // glean-uniform-v2: the S2TM prompt comes from the same backend template as data reliability tests
  useEffect(() => {
    let off = false
    const t = setTimeout(() => {
      api<{ prompt: string; version?: string; end_marker?: string }>('/ai-reliability/build-prompt', { body: { mode: 's2tm', s2tm: { summary, dialect, schema_prefix: prefix, spec } } })
        .then((r) => { if (!off) setPromptInfo(r) }).catch((e) => { if (!off) toast.error((e as Error).message) })
    }, 250)
    return () => { off = true; clearTimeout(t) }
  }, [summary, dialect, prefix, spec])
  // the reviewer's decisions (access map, removed tables, date ranges, keys) in the review tab's format, built by the server
  useEffect(() => {
    if (!hasTables || !inv) { setSpec(null); return }
    let off = false
    const t = setTimeout(() => {
      api<any>('/s2tm/builder-spec', { body: { rows, schemas: {}, links: {}, resolved: inv.resolved, date_filters: dateFilters, period, keys, removed } })
        .then((r) => { if (!off) setSpec(r.spec) }).catch((e) => { if (!off) { setSpec(null); toast.error((e as Error).message) } })
    }, 300)
    return () => { off = true; clearTimeout(t) }
  }, [rows, inv, dateFilters, period, keys, removed, hasTables])
  const prompt = promptInfo?.prompt || ''
  const verifyList = async (list: Scenario[]) => {
    setUnverified([])
    if (!hasTables || !inv) return
    try {
      const r = await api<{ tests: any[] }>('/s2tm/builder-verify', { body: { rows, schemas: {}, links: {}, resolved: inv.resolved, date_filters: dateFilters, period, keys, removed, tests: list.map((s, i) => ({ id: String(i), target: s._target || '', sql: s.sql || '', include: true })) } })
      setUnverified(r.tests.filter((t) => t.verification && !t.verification.verified).map((t) => ({ name: list[Number(t.id)]?.name || t.id, why: t.verification.why })))
    } catch (e) { toast.error((e as Error).message) }
  }
  const readResponse = (text: string) => { const p = parseGleanResponse(text); const list = p.tests.map(testToScenario); setParsed(p); setScenarios(list); ev.setReport(null); void verifyList(list); return p }

  const summarize = async () => {
    if (!file) return
    setBusy(true)
    try {
      const fd = new FormData(); fd.append('file', file)
      setSummary(await api<any>('/ai-reliability/s2tm/summarize', { form: fd }))
      setRows([]); setInv(null); setRemoved([]); setDateFilters({}); setPeriod(null); setKeys({}); setSpec(null); setUnverified([])
      const fd2 = new FormData(); fd2.append('file', file)
      api<any>('/s2tm/workbook-rows', { form: fd2 }).then((r) => setRows(r.rows || [])).catch(() => undefined)   // the table list needs the rows; a workbook it cannot read just has no list
    } catch (e) { toast.error((e as Error).message) } finally { setBusy(false) }
  }
  const ask = () => {
    if (!file || !prompt) return
    startTask<string>('s2tm.builder.ask', `${aiName()} test builder: generating tests`, '/ai/s2tm', async () => {
      const r = await bridgeSend({ type: 'runPromptWithFile', prompt, fileName: file.name, fileBase64: toBase64(await file.arrayBuffer()), mimeType: file.type || 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', endMarker: promptInfo?.end_marker || '===MAPPING_VALIDATION_SUMMARY_END===' })
      if (!r.ok) throw new Error(r.error || `No answer from ${aiName()} - paste it manually`)
      return r.result || ''
    }).catch((e) => { if ((e as Error).message) toast.error((e as Error).message) })
  }
  useEffect(() => {
    if (!rows.length) return
    api<any>('/s2tm/keys', { body: { env, connection: connection || null, rows } }).then((k) => setKeys((cur) => ({ ...Object.fromEntries(Object.entries<any>(k.tables).filter(([, v]) => v.columns.length).map(([n, v]) => [n, v.columns])), ...cur }))).catch(() => undefined)
  }, [rows.length, env, connection]) // eslint-disable-line react-hooks/exhaustive-deps
  const scanClock = useBusyClock(busy)
  const checkClock = useBusyClock(checking)
  const facts = { scanned: !!summary, scanning: busy, tablesOk: !hasTables || (!!inv && !blockWhy), checking, generating: asking, tests: scenarios.length }
  const pos = builderPosition(facts)
  const runStep = builderRunning(facts)
  const runElapsed = runStep === 0 ? scanClock : runStep === 1 ? checkClock : elapsed
  const goStep = (i: StepId) => document.getElementById(`gb-${i}`)?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  const [leaveAsk, setLeaveAsk] = useState(false)
  const leaveOut = () => setLeaveAsk(true)   // an in-page dialog: window.confirm is silently refused in embedded views, which made this button look dead
  const doLeaveOut = () => {
    const names = [...fix]
    setLeaveAsk(false)
    setRemoved([...new Set([...removed, ...names])])
    toast.success(`Left out ${names.length} table${names.length > 1 ? 's' : ''}. Continuing with the rest.`)
  }
  const byTable = useMemo(() => {
    const m = new Map<string, Scenario[]>()
    scenarios.forEach((s) => { const k = s._target || 'Unassigned'; m.set(k, [...(m.get(k) || []), s]) })
    return m
  }, [scenarios])
  const saveAll = async () => {
    for (const [target, list] of byTable) {
      const [sch, tbl] = target.includes('.') ? target.split('.') : [prefix.replace('.', ''), target]
      const acc = list.filter((s) => s.status !== 'PENDING')
      if (acc.length) await sr.save(acc, tbl, sch)
    }
  }

  return (
    <div>
      <div className="space-y-5">
        {restoredAtMount && (
          <div role="status" className="flex flex-wrap items-center gap-3 rounded-xl bg-brand-50 px-4 py-3 text-[13px] text-ink dark:bg-brand-500/10" data-testid="restored-banner">
            <span className="min-w-0 flex-1">Picked up where you left off. Your work stays here until you start over or sign out.</span>
            <Button size="sm" variant="ghost" data-testid="start-over" onClick={() => { if (!window.confirm('Clear this builder and start again?')) return; forgetPrefix('s2tm.builder.'); onStartOver?.() }}>Start over</Button>
          </div>)}
        <S2tmStepper steps={BUILDER_STEPS} label="Test builder steps" current={pos.current} furthest={pos.furthest} onGo={goStep}
          summaries={[0, 1, 2, 3].map((i) => builderSummary(i as StepId, { file: fileName || undefined, tables: inv?.counts.total || 0, inTest: inv?.counts.inTest || 0, removed: inv?.counts.removed || 0, tests: scenarios.length, withheld: unverified.length }))}
          running={runStep !== undefined ? { step: runStep, elapsed: runElapsed, stall: runStep === 2 ? generationStall(elapsed) : undefined } : undefined} />
        <Card id="gb-0">
          <CardHeader icon={<FileSpreadsheet className="h-4 w-4" />} title="1. Upload and scan" description=".xlsx up to 25 MB" />
          <div className="grid gap-4 px-5 pb-5 md:grid-cols-4">
            <Field label="Workbook" className="md:col-span-2"><input type="file" accept=".xlsx" aria-label="S2TM workbook" onChange={(e) => { const f = e.target.files?.[0] || null; setFile(f); setFileKey(f ? `${f.name}|${f.size}` : ''); setSummary(null) }} className="block w-full text-[13px] file:mr-3 file:rounded-lg file:border-0 file:bg-brand-50 file:px-3 file:py-2 file:font-semibold file:text-brand-700" /></Field>
            <Field label="Target dialect"><Select value={dialect} onChange={(e) => setDialect(e.target.value)}>{['Oracle', 'Snowflake', 'Athena', 'Postgres', 'Generic ANSI'].map((d) => <option key={d}>{d}</option>)}</Select></Field>
            <Field label="Schema prefix"><Input value={prefix} onChange={(e) => setPrefix(e.target.value.toUpperCase())} className="font-mono" /></Field>
            <Field label="Run against"><Select value={connection} onChange={(e) => setConnection(e.target.value)}>{connections.map((c) => <option key={c.name}>{c.name}</option>)}</Select></Field>
            <div className="flex items-end md:col-span-3"><Button variant="primary" icon={<Upload className="h-4 w-4" />} loading={busy} disabled={!file} onClick={summarize}>Summarize workbook</Button></div>
          </div>
          {summary && (
            <div className="grid grid-cols-2 gap-3 border-t border-line p-5 md:grid-cols-4">
              <Stat label="Sheets" value={summary.sheet_names.length} />
              <Stat label="Mapping rows" value={fmtNum(summary.total_mappings)} />
              <Stat label="Target tables" value={summary.target_tables?.length || 0} />
              <Stat label="File size" value={`${((file?.size || Number(fileKey.split('|')[1]) || 0) / 1024 / 1024).toFixed(1)} MB`} />
            </div>
          )}
        </Card>
        {summary && hasTables && (
          <div id="gb-1" className="space-y-4" data-testid="gb-tables">
            <S2tmInventory ns="builder" key={`${connection}|${fileName}`} title="2. Check tables, links and dates" rows={rows} env={env} connection={connection} removed={removed} setRemoved={setRemoved}
              onFixRows={(next) => { setRows(next); setScenarios([]); setParsed(null); setUnverified([]) }} onState={setInv} />
            <details open={optOpen || bigTables.length > 0} onToggle={(e) => setOptOpen((e.currentTarget as HTMLDetailsElement).open)} className="rounded-2xl border border-line bg-surface" data-testid="gb-optional">
              <summary className="min-h-[44px] cursor-pointer px-5 py-3 text-[14px] font-bold md:min-h-0">Optional: limit big tables by date
                <span className="block text-[12.5px] font-normal text-ink-3">Skip this unless a table is very large. {aiName()} is told which date range to use for each table, and every test is checked against it.</span></summary>
              <div className="space-y-4 px-3 pb-4">
                <S2tmDates ns="builder" tables={dateTables} env={env} connection={connection} via={via} filters={dateFilters} setFilters={setDateFilters} period={period} setPeriod={setPeriod} sourceColumns={sourceColumns}
                  onSpec={(d) => setBigTables(Object.entries(d).filter(([n, v]) => v.warning && !(dateFilters[n]?.source?.conds?.length || dateFilters[n]?.target?.conds?.length)).map(([n]) => n))} />
              </div>
            </details>
          </div>
        )}
        {summary && !hasTables && <p id="gb-1" className="rounded-xl border border-line px-4 py-3 text-[13px] text-ink-2" data-testid="gb-no-tables">No source and target table list could be read from this workbook, so {aiName()} will read the sheets itself. Tests are not checked against a table list.</p>}
        {summary && (
          <Card id="gb-2">
            <CardHeader icon={<Sparkles className="h-4 w-4" />} title={`3. Generate tests with ${aiName()}`} description={`One test per mapping rule, using the links, schemas and date ranges above. Large workbooks can take 10-30 minutes; ${aiName()} is given up to an hour.`} action={<PromptVersionBadge version={promptInfo?.version} />} />
            <div className="space-y-4 px-5 pb-5">
              <BridgeSetup />
              {inv && inv.counts.removed > 0 && <p className="text-[12.5px] text-ink-2" data-testid="gb-removed-note">{inv.counts.inTest} of {inv.counts.total} tables are in this test; {inv.counts.removed} removed.</p>}
              <div className="flex flex-wrap items-center gap-2">
                <div className="flex flex-col items-start">
                  <Button variant="primary" className="min-h-[44px] md:min-h-0" icon={asking ? <Loader2 className="h-4 w-4 animate-spin" /> : <Bot className="h-4 w-4" />} disabled={asking || !prompt || !!blockWhy} title={blockWhy || undefined} onClick={ask} data-testid="gb-generate">{asking ? `Waiting for ${aiName()}… ${Math.floor(elapsed / 60)}m ${elapsed % 60}s` : `Generate tests with ${aiName()}`}</Button>
                  <span className="mt-1 text-[12px] text-ink-3">The workbook is sent to {aiName()} with your decisions; you review every test before anything runs</span></div>
                {blockWhy && <span className="text-[12.5px] text-warn" data-testid="gb-why">{blockWhy}{fix.length > 0 && <> <button type="button" className="link min-h-[44px] cursor-pointer md:min-h-0" onClick={() => goStep(1)}>Show them</button></>}</span>}
                {canSubset && <Button onClick={leaveOut} data-testid="gb-continue-subset">Continue without {fix.length} table{fix.length > 1 ? 's' : ''}</Button>}
                <ConfirmDialog open={leaveAsk} onClose={() => setLeaveAsk(false)} onConfirm={doLeaveOut} tone="primary" title={`Leave out ${fix.length} table${fix.length > 1 ? 's' : ''}?`} confirmLabel="Continue without them" body={<p className="whitespace-pre-line">{leaveOutBody(fix, false)}</p>} />
              </div>
              <details className="rounded-xl border border-line p-3" data-testid="gb-advanced"><summary className="min-h-[44px] cursor-pointer text-[13px] font-semibold text-ink-2 md:min-h-0">Advanced: do it by hand</summary>
                <div className="mt-3 space-y-3">
                  <div className="flex flex-wrap items-center gap-2">
                    <Button icon={<ClipboardCopy className="h-4 w-4" />} disabled={!prompt} onClick={async () => toast[(await copyText(prompt)) ? 'success' : 'error']('Prompt copied')}>Copy prompt</Button>
                    <Button variant="ghost" icon={<ScrollText className="h-4 w-4" />} onClick={() => setPromptOpen(true)}>View prompt</Button>
                  </div>
                  <Field label="Or paste the response"><Textarea rows={6} value={response} onChange={(e) => setResponse(e.target.value)} className="font-mono text-[12px]" /></Field>
                  <Button disabled={!response.trim()} onClick={() => { const p = readResponse(response); toast[p.tests.length ? 'success' : 'error'](p.tests.length ? `Parsed ${p.tests.length} tests` : 'No tests found in the response', p.tests.length ? { description: `${p.discrepancies.length} discrepancies reported` } : undefined) }}>Read tests from response</Button>
                </div></details>
              {parsed && <ParseSummary parsed={parsed} />}
              {unverified.length > 0 && (
                <div role="alert" className="rounded-xl bg-warn/10 px-3 py-2 text-[12.5px] ring-1 ring-warn/30" data-testid="gb-unverified">
                  <b>{unverified.length} test{unverified.length > 1 ? 's' : ''} could not be verified</b> against your table list and date ranges. Fix or leave them out before you run:
                  <ul className="mt-1 list-disc pl-5">{unverified.slice(0, 20).map((u) => <li key={u.name}><b>{u.name}</b>: {u.why.join('; ')}</li>)}</ul></div>)}
            </div>
          </Card>
        )}
        {scenarios.length > 0 && (
          <Card id="gb-3">
            <CardHeader title={`4. Review and run: ${scenarios.length} tests across ${byTable.size} table(s)`} action={can('create', env) && (
              <div className="flex flex-wrap gap-2">
                <Button icon={<FlaskConical className="h-4 w-4" />} loading={ev.busy} onClick={() => ev.run(scenarios, parsed, prefix.replace('.', ''))}>Run tests and report</Button>
                <Button variant="primary" icon={<Save className="h-4 w-4" />} loading={sr.saving} onClick={saveAll}>Save decisions</Button>
              </div>
            )} />
            <ScenarioReview items={scenarios} onChange={setScenarios} env={env} connection={connection} schema={prefix.replace('.', '')} />
          </Card>
        )}
        {ev.report && (
          <Card>
            <CardHeader icon={<FlaskConical className="h-4 w-4" />} title="Mapping test report" description="Every test that is not rejected, run once. Nothing is saved." />
            <ReliabilityReport key={ev.report.generated_at + ev.report.summary.total} report={ev.report} fileStem={`s2tm_${(fileName || 'mapping').replace(/\.xlsx$/i, '')}_report`.toLowerCase()} />
          </Card>
        )}
        <AdhocSql />
      </div>
      <PromptDrawer open={promptOpen} onClose={() => setPromptOpen(false)} prompt={prompt} version={promptInfo?.version} fileStem="glean_prompt_s2tm" />
    </div>
  )
}

function AdhocSql() {
  const { env, connections } = useEnv()
  const { can } = useAuth()
  const [connection, setConnection] = useState('')
  const [schema, setSchema] = useState('CHARTER')
  const [sql, setSql] = useState('SELECT * FROM DUAL')
  const [res, setRes] = useState<any>(null)
  const [busy, setBusy] = useState(false)
  useEffect(() => { if (!connection && connections.length) setConnection(connections[0].name) }, [connections, connection])
  if (!can('create', env)) return null
  const run = async () => {
    setBusy(true)
    try { setRes(await api<any>('/ai-reliability/exec-sql', { body: { env, connection, schema, sql, fetch_limit: 1000 } })) } catch (e) { setRes({ ok: false, error_message: (e as Error).message }) } finally { setBusy(false) }
  }
  const cols: Column<any>[] = (res?.columns || []).slice(0, 20).map((c: string) => ({ key: c, header: c, cell: (r: any) => <span className="mono whitespace-nowrap">{fmtCell(r[c])}</span> }))
  return (
    <Card>
      <CardHeader icon={<Terminal className="h-4 w-4" />} title="Ad-hoc query" description="Read-only SELECT / WITH, 60-second timeout, up to 1,000 rows. Every run is audited." />
      <div className="space-y-3 px-5 pb-5">
        <div className="flex flex-wrap gap-3">
          <Field label="Connection"><Select value={connection} onChange={(e) => setConnection(e.target.value)}>{connections.map((c) => <option key={c.name}>{c.name}</option>)}</Select></Field>
          <Field label="Schema"><SchemaPicker value={schema} onChange={setSchema} /></Field>
        </div>
        <CodeEditor value={sql} onChange={setSql} lang="sql" height="140px" label="adhoc-sql" />
        <div className="flex items-center gap-3">
          <Button variant="primary" icon={<Play className="h-4 w-4" />} loading={busy} onClick={run}>Run query</Button>
          {res && (res.ok ? <span className="text-[12.5px] text-ink-3">{res.row_count} rows · {res.runtime_ms}ms{res.truncated && ' · truncated'}</span> : <span className="flex items-center gap-1 text-[12.5px] text-bad"><XCircle className="h-4 w-4" />{res.error_message}</span>)}
        </div>
        {res?.ok && <div className="overflow-hidden rounded-xl border border-line"><DataTable rows={res.rows} columns={cols} rowKey={(r) => JSON.stringify(r)} label="Rows" dense /></div>}
      </div>
    </Card>
  )
}

