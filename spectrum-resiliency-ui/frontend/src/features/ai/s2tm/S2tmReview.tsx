/* eslint-disable @typescript-eslint/no-explicit-any */
// S2TM requirement review in four steps: Upload and connect, Review findings, Review SQL and approve, Run and report.
// Finished steps fold into one line with a Change link; the working state is saved as you go and can be resumed.
import { useEffect, useMemo, useRef, useState } from 'react'
import { AlertTriangle, BadgeCheck, Bot, CheckCircle2, Download, FileSearch, FileSpreadsheet, FileText, MessageSquare, Play, Presentation, RefreshCw, ShieldCheck, Upload, Wand2 } from 'lucide-react'
import { toast } from 'sonner'
import { useNavigate } from 'react-router-dom'
import { api, apiBlob } from '@/lib/api'
import { useAuth } from '@/lib/auth'
import { useEnv } from '@/lib/env'
import { ask, useBridge, aiName } from '@/lib/gleanBridge'
import { cn, downloadBlob } from '@/lib/utils'
import { Badge, Button, Card, CardHeader, Field, Input, Segmented, Select, Switch, Textarea } from '@/components/ui/core'
import { MultiSelect } from '@/components/ui/select'
import { ConfirmDialog } from '@/components/ui/overlay'
import { showBridgeSetup } from '../bridge/BridgeStatus'
import { S2tmDates, type DateFilters, type Period } from './S2tmDates'
import { S2tmFindings } from './S2tmFindings'
import { S2tmInventory, type InventoryState } from './S2tmInventory'
import { S2tmStepper } from './S2tmStepper'
import { clock, useJob } from './useJob'
import { useBusyClock } from './circuitLogic'
import { canContinueWithout, generateBlock, leaveOutBody, needFix } from './inventoryLogic'
import { counts, improvements, stateOf, stepSummary, condReady, type FMap, type Finding, type StepId } from './s2tmLogic'
import { forgetKey, forgetPrefix, loadState, usePersistentState } from '@/lib/persistentState'
import { dismissTask, startTask, useTask } from '@/lib/backgroundTasks'
import { markJobSeen } from '@/lib/activeJobs'

type Row = Record<string, any> & { id: string; where: string }
type Test = { id: string; target: string; source: string; title: string; category: string; sql: string; expected: string; severity: string; kind: string; include?: boolean; edited?: boolean; check?: any; verification?: { verified: boolean; why: string[]; tables: string[]; predicates: number } }

const BUSY_TEXT: Record<string, string> = { analyze: 'Reading the document and looking for discrepancies', glean: 'The AI engine is reviewing the mapping', recon: 'Writing the tests',
  rewrite: 'Applying schema and link changes', validate: 'The SQL Validator is checking every statement', approve: 'Recording the approval', corrected: 'Building the corrected workbook' }

export function S2tmReview({ onStartOver }: { onStartOver?: () => void } = {}) {
  const { env, connections } = useEnv()
  const { can, user } = useAuth() as any
  const b = useBridge()
  const nav = useNavigate()
  const [step, setStep] = usePersistentState<StepId>('s2tm.review.step', 0)
  const [furthest, setFurthest] = usePersistentState<StepId>('s2tm.review.furthest', 0)
  const [file, setFile] = useState<File | null>(null)            // a File cannot be kept; its name and size are, so the draft and the summary still know it
  const [fileKey, setFileKey] = usePersistentState('s2tm.review.fileKey', '')
  const [restoredAtMount] = useState(() => loadState('s2tm.review.an') != null)
  const [connection, setConnection] = usePersistentState('s2tm.review.connection', '')
  const [checkDb, setCheckDb] = usePersistentState('s2tm.review.checkDb', true)
  const [busyRaw, setBusy] = useState('')
  const [an, setAn] = usePersistentState<any>('s2tm.review.an', null)
  const [rows, setRows] = usePersistentState<Row[]>('s2tm.review.rows', [])
  const [fmap, setFmap] = usePersistentState<FMap>('s2tm.review.fmap', {})
  const [logicFor, setLogicFor] = usePersistentState<'missing' | 'all' | 'none'>('s2tm.review.logicFor', 'missing')
  const [logicStyle, setLogicStyle] = usePersistentState<'expression' | 'select'>('s2tm.review.logicStyle', 'expression')
  const [glean, setGlean] = usePersistentState<any>('s2tm.review.glean', null)
  const [checked, setChecked] = usePersistentState<Record<string, boolean>>('s2tm.review.checked', {})
  const [schemas, setSchemas] = usePersistentState<Record<string, string>>('s2tm.review.schemas', {})
  const [links, setLinks] = usePersistentState<Record<string, string>>('s2tm.review.links', {})
  const [filters, setFilters] = usePersistentState<Record<string, { source: string; target: string }>>('s2tm.review.filters', {})
  const [dateFilters, setDateFilters] = usePersistentState<DateFilters>('s2tm.review.dateFilters', {})
  const [period, setPeriod] = usePersistentState<Period>('s2tm.review.period', null)
  const [keys, setKeys] = usePersistentState<Record<string, string[]>>('s2tm.review.keys', {})
  const [keyInfo, setKeyInfo] = usePersistentState<Record<string, { columns: string[]; label: string; source: string }>>('s2tm.review.keyInfo', {})
  const [spec, setSpec] = usePersistentState<any>('s2tm.review.spec', null)
  const [tests, setTests] = usePersistentState<Test[]>('s2tm.review.tests', [])
  const [approval, setApproval] = usePersistentState<any>('s2tm.review.approval', null)
  const [note, setNote] = usePersistentState('s2tm.review.note', '')
  const [entries, setEntries] = usePersistentState<any[]>('s2tm.review.entries', [])
  const [dl, setDl] = useState('')
  const [inv, setInv] = usePersistentState<InventoryState | null>('s2tm.review.inv', null)
  const [removed, setRemoved] = usePersistentState<string[]>('s2tm.review.removed', [])
  const [optOpen, setOptOpen] = usePersistentState('s2tm.review.optOpen', false)
  const [bigTables, setBigTables] = usePersistentState<string[]>('s2tm.review.bigTables', [])
  const [resume, setResume] = useState<any>(null)
  const [savedAt, setSavedAt] = useState('')
  const run = useJob()
  const [runJobId, setRunJobId] = usePersistentState('s2tm.review.run.jobId', '')
  const claudeTask = useTask<any>('s2tm.review.claude')
  const busy = claudeTask?.status === 'running' ? 'glean' : busyRaw          // Claude's review keeps going while you are on another page
  const fileName = file?.name || fileKey.split('|')[0] || ''
  const editor = can('create', env)
  const me = String(user?.email || user?.name || 'you')
  const meShort = me.split('@')[0]

  const findings: Finding[] = useMemo(() => [...(an?.findings || []), ...((glean?.discrepancies || []) as Finding[])], [an, glean])
  const cnt = useMemo(() => counts(findings, fmap), [findings, fmap])
  const schemaList = useMemo(() => [...new Set(rows.flatMap((r) => [r.source_schema, r.target_schema]).filter(Boolean))] as string[], [rows])
  const targets = useMemo(() => [...new Set(rows.map((r) => (r.target_table ? `${r.target_schema || ''}.${r.target_table}` : '')).filter(Boolean))] as string[], [rows])
  const skipped = useMemo(() => new Set(inv?.skipped || []), [inv])
  const liveRows = useMemo(() => rows.filter((r) => !skipped.has(`${r.target_schema}.${r.target_table}`) && !skipped.has(`${r.source_schema}.${r.source_table}`)), [rows, skipped])
  const via = useMemo(() => Object.fromEntries(Object.entries(inv?.resolved || {}).map(([k, v]) => [k, v.via])), [inv])
  const sourceColumns = useMemo(() => {
    const m: Record<string, string[]> = {}
    for (const r of rows) if (r.target_table && r.source_column) (m[`${r.target_schema || ''}.${r.target_table}`] ||= []).push(String(r.source_column))
    return m
  }, [rows])
  const dateTables = useMemo(() => targets.filter((t) => !skipped.has(t)).map((t) => ({ name: t, schema: t.split('.')[0], table: t.split('.')[1] })), [targets, skipped])
  const condsBad = Object.values(dateFilters).some((s) => [s.source, s.target].some((x) => x?.conds?.some((c) => !condReady({ ...c, use_period: c.use_period && !!period }))))
  const invalidate = () => { setApproval(null); setEntries([]); run.clear(); setRunJobId(''); forgetKey('s2tm.review.run.jobId') }

  const included = tests.filter((t) => t.include)
  const unverified = included.filter((t) => t.verification && !t.verification.verified)
  const allChecked = included.length > 0 && included.every((t) => t.check && (t.check.status === 'ok' || t.check.status === 'corrected'))
  const nPass = entries.filter((e) => e.status === 'pass').length
  const nFail = entries.filter((e) => e.status !== 'pass').length
  const fix = needFix(inv?.states)
  const blockWhy = generateBlock(inv?.counts, inv?.states, condsBad)
  const canSubset = canContinueWithout(inv?.counts, inv?.states, condsBad)
  // Continue without the tables that cannot be read: a dialog inside the page (window.confirm is silently refused in embedded
  // views, which made this button look dead), then the remaining tables are carried on straight away with visible progress.
  const [leaveAsk, setLeaveAsk] = useState(false)
  const [leaveErr, setLeaveErr] = useState('')
  const leaveOut = () => { setLeaveErr(''); setLeaveAsk(true) }
  const doLeaveOut = async () => {
    const names = [...fix]
    setLeaveAsk(false); setLeaveErr('')
    setRemoved([...new Set([...removed, ...names])]); setTests([]); invalidate()
    toast.success(`Left out ${names.length} table${names.length > 1 ? 's' : ''}. Continuing with the rest.`)
    setBusy('recon')
    try {
      const keep = new Set(names)
      const live = liveRows.filter((r) => !keep.has(`${r.target_schema}.${r.target_table}`) && !keep.has(`${r.source_schema}.${r.source_table}`))
      const r = await api<{ tests: Test[]; spec: any }>('/s2tm/recon', { body: { rows: live, schemas, links, filters, keys, resolved: inv?.resolved || {}, date_filters: dateFilters, period, removed: [...new Set([...removed, ...names])] } })
      setTests(r.tests.map((t) => ({ ...t, include: true }))); setSpec(r.spec)
    } catch (e) { const m = (e as Error).message || 'Could not continue with the remaining tables'; setLeaveErr(m); toast.error(m) } finally { setBusy('') }
  }
  const toInventory = () => { go(0); window.setTimeout(() => document.getElementById('s2tm-inventory')?.scrollIntoView({ behavior: 'smooth', block: 'start' }), 120) }

  // ---- keep furthest in step with what exists, and autosave the working state
  const reach = (n: StepId) => setFurthest((f) => (n > f ? n : f))
  const go = (n: StepId) => { setStep(n); window.scrollTo({ top: 0, behavior: 'smooth' }) }
  const draftKey = file ? `${file.name}|${file.size}|${env}` : fileKey ? `${fileKey}|${env}` : ''
  const timer = useRef<number | null>(null)
  useEffect(() => {
    if (!an || !draftKey) return
    if (timer.current) window.clearTimeout(timer.current)
    timer.current = window.setTimeout(() => {
      api<{ at: string }>('/s2tm/draft', { method: 'PUT', body: { key: draftKey, state: { rows, fmap, schemas, links, filters, dateFilters, period, keys, removed, step, furthest, note, logicFor, logicStyle, checked } } })
        .then((r) => setSavedAt(new Date(r.at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }))).catch(() => undefined)
    }, 1500)
    return () => { if (timer.current) window.clearTimeout(timer.current) }
  }, [rows, fmap, schemas, links, filters, dateFilters, period, keys, removed, step, furthest, note, logicFor, logicStyle, checked]) // eslint-disable-line react-hooks/exhaustive-deps
  const restore = () => {
    const s = resume?.state; if (!s) return
    setRows(s.rows || rows); setFmap(s.fmap || {}); setSchemas(s.schemas || {}); setLinks(s.links || {}); setFilters(s.filters || {}); setDateFilters(s.dateFilters || {}); setPeriod(s.period || null)
    setKeys(s.keys || {}); setRemoved(s.removed || []); setNote(s.note || ''); setLogicFor(s.logicFor || 'missing'); setLogicStyle(s.logicStyle || 'expression'); setChecked(s.checked || {})
    setFurthest((s.furthest || 1) as StepId); setStep(Math.min(2, s.step || 1) as StepId); setResume(null); toast.success('Picked up where you left off')
  }

  const analyze = async () => {
    if (!file) return
    setBusy('analyze'); setGlean(null); setTests([]); setFmap({}); setResume(null); invalidate()
    try {
      const fd = new FormData(); fd.append('file', file); fd.append('env', env); fd.append('connection', connection); fd.append('check_db', String(checkDb))
      const r = await api<any>('/s2tm/analyze', { form: fd })
      setAn(r); setRows(r.rows); reach(1)
      api<any>('/s2tm/keys', { body: { env, connection: connection || null, rows: r.rows } }).then((k) => { setKeyInfo(k.tables); setKeys((cur) => ({ ...Object.fromEntries(Object.entries<any>(k.tables).filter(([, v]) => v.columns.length).map(([n, v]) => [n, v.columns])), ...cur })) }).catch(() => undefined)
      api<any>('/s2tm/draft', { query: { key: `${file.name}|${file.size}|${env}` } }).then((d) => { if (d?.state) setResume(d) }).catch(() => undefined)
      toast.success(`${r.rows.length} mapping rows, ${r.findings.length} findings`)
    } catch (e) { toast.error((e as Error).message) } finally { setBusy('') }
  }
  const askClaude = () => {
    startTask<any>('s2tm.review.claude', `S2TM: ${aiName()} is reviewing the mapping`, '/ai/s2tm', async () => {
      const p = await api<{ prompt: string; end_marker: string }>('/s2tm/glean-prompt', { body: { rows, findings: an.findings, logic_for: logicFor, logic_style: logicStyle, doc_name: an.doc.name, spec } })
      const r = await ask(p.prompt, { newChat: true, endMarker: p.end_marker, timeoutMs: 600_000, role: 's2tm' })
      if (!r.ok) throw new Error(r.error || `No answer from ${aiName()}`)
      return api<any>('/s2tm/glean-parse', { body: { text: r.text, rows } })
    }).catch((e) => { if ((e as Error).message) toast.error((e as Error).message) })
  }
  // the answer is picked up here, whether the page was open when it came or the person returned to it later
  useEffect(() => {
    if (claudeTask?.status !== 'done' || !claudeTask.result) return
    const g = claudeTask.result
    setGlean(g); dismissTask('s2tm.review.claude')
    toast.success(`${aiName()}: ${g.discrepancies.filter((d: any) => d.verified).length} checked findings, ${g.logic.length} logic suggestions`)
  }, [claudeTask?.status]) // eslint-disable-line react-hooks/exhaustive-deps
  const acceptLogic = (row: string, sql: string) => { setRows(rows.map((r) => (r.id === row ? { ...r, logic_sql: sql, _logic_from: 'claude' } : r))); setTests([]); invalidate(); toast.success(`Logic applied to ${row}`) }
  const generate = async () => {
    setBusy('recon'); invalidate()
    try {
      const r = await api<{ tests: Test[]; spec: any }>('/s2tm/recon', { body: { rows: liveRows, schemas, links, filters, keys, resolved: inv?.resolved || {}, date_filters: dateFilters, period, removed } })
      setTests(r.tests.map((t) => ({ ...t, include: true }))); setSpec(r.spec)
      const bad = r.tests.filter((t) => t.verification && !t.verification.verified).length
      if (bad) toast.warning(`${bad} statement(s) could not be verified against the table list. See the marks below.`)
    } catch (e) { toast.error((e as Error).message) } finally { setBusy('') }
  }
  const reapply = async () => {
    setBusy('rewrite'); invalidate()
    try { const r = await api<{ tests: Test[] }>('/s2tm/rewrite', { body: { tests, schemas, links } }); setTests(r.tests.map((t) => ({ ...t, check: undefined }))) }
    catch (e) { toast.error((e as Error).message) } finally { setBusy('') }
  }
  const validate = async () => {
    setBusy('validate')
    try {
      const r = await api<any>('/s2tm/validate', { body: { env, connection: connection || null, tests: included, links } })
      if (r.missing_links?.length) toast.error(`Database link(s) not visible to this connection: ${r.missing_links.join(', ')}`)
      setTests(tests.map((t) => { const c = r.results.find((x: any) => x.id === t.id); return c ? { ...t, sql: c.status === 'corrected' ? c.sql : t.sql, check: c } : t }))
    } catch (e) { toast.error((e as Error).message) } finally { setBusy('') }
  }
  const approve = async () => {
    setBusy('approve')
    try { setApproval(await api<any>('/s2tm/approve', { body: { env, connection: connection || null, tests: included, schemas, links, note, doc_name: an.doc.name, resolved: inv?.resolved || {}, date_filters: dateFilters, period, filters, removed } })); reach(3); toast.success(`Approved by ${meShort}`) }
    catch (e) { toast.error((e as Error).message) } finally { setBusy('') }
  }
  const startRun = async () => { try { const j = await run.start('/s2tm/run-job', { approval_id: approval.id, env, connection: connection || null, tests: included, links, schemas, removed }); setRunJobId(j.id) } catch (e) { toast.error((e as Error).message) } }
  useEffect(() => { if (run.job?.state === 'done') { setEntries(run.job.result?.entries || []); if (runJobId) markJobSeen(runJobId) } }, [run.job?.state]) // eslint-disable-line react-hooks/exhaustive-deps
  // come back to a run that was started earlier (still going, or finished while the person was away)
  useEffect(() => { if (runJobId) run.attach(runJobId) }, []) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (run.lost && runJobId) { /* the server no longer knows it (restart or retention): stop trying */ } }, [run.lost, runJobId])
  const startOver = () => {
    if (!window.confirm('Clear this review and start again? A run in progress is cancelled.')) return
    if (run.job?.state === 'running') void run.cancel()
    forgetPrefix('s2tm.review.'); onStartOver?.()
  }

  const reportBody = () => ({ doc: an.doc, rows, removed, findings: an.findings, catalog_checked: an.catalog_checked, glean, approval, entries: entries.map((e) => ({ ...e, original: tests.find((t) => t.id === e.id)?.edited ? 'edited by the reviewer' : undefined })) })
  const stem = () => an.doc.name.replace(/\.[^.]+$/, '')
  const download = async (fmt: string) => {
    setDl(fmt)
    try { downloadBlob(`s2tm_${stem()}.${fmt}`.toLowerCase(), await apiBlob('/s2tm/report', { query: { fmt }, body: reportBody() })) } catch (e) { toast.error((e as Error).message) } finally { setDl('') }
  }
  const saveToLibrary = async () => {
    setDl('library')
    try {
      const html = await (await apiBlob('/s2tm/report', { query: { fmt: 'html' }, body: reportBody() })).text()
      await api('/so/reports/saved', { body: { title: `S2TM review: ${an.doc.name}`, source: 'S2TM review', html } })
      toast.success('Saved to Reports. You will find it under Quality, Reports.')
    } catch (e) { toast.error((e as Error).message) } finally { setDl('') }
  }
  const askAnalyst = () => {
    const q = `Explain this S2TM result for ${an.doc.name} in ${env}: ${nPass} passed, ${nFail} failed. Start with the failures: ${entries.filter((e) => e.status !== 'pass').slice(0, 8).map((e) => e.title).join('; ') || 'none'}.`
    try { sessionStorage.setItem('s2tm-ask', q) } catch { /* private window */ }
    void navigator.clipboard?.writeText(q).catch(() => undefined)
    toast.success('The question is copied. Paste it into the Analyst.')
    nav('/intelligence/analyst')
  }
  const corrected = async () => {
    setBusy('corrected')
    try {
      const dismissed = findings.filter((f) => stateOf(fmap, f).status === 'dismissed').map((f) => ({ where: f.where, target: f.target, message: f.message, reason: stateOf(fmap, f).reason }))
      const imps = [...improvements(findings, fmap), ...(glean?.improvements || []).filter((x: string) => checked[x]).map((x: string) => ({ where: 'document', target: '', change: x }))]
      downloadBlob(`${stem()}_corrected.xlsx`.toLowerCase(), await apiBlob('/s2tm/corrected-workbook', { body: { rows, improvements: imps, dismissed, doc_name: an.doc.name } }))
    } catch (e) { toast.error((e as Error).message) } finally { setBusy('') }
  }
  const covText = inv?.headline && !inv.headline.startsWith('Checking') ? inv.headline.replace(/\.$/, '') : ''
  const summaries = [0, 1, 2, 3].map((i) => stepSummary(i as StepId, { file: fileName || undefined, rows: rows.length, coverage: covText, counts: an ? cnt : undefined, statements: included.length, valid: allChecked, approvedBy: approval ? String(approval.by || '').split('@')[0] : '', pass: nPass, fail: nFail }))
  const runningStepRaw: StepId | undefined = run.job?.state === 'running' ? 3 : busy === 'analyze' ? 0 : busy === 'glean' ? 1 : ['recon', 'validate', 'approve', 'rewrite'].includes(busy) ? 2 : undefined
  const busyElapsed = useBusyClock(runningStepRaw !== undefined && runningStepRaw !== 3)
  const runningStep = runningStepRaw
  const runningInfo = runningStep !== undefined ? { step: runningStep, elapsed: runningStep === 3 ? run.elapsed : busyElapsed, stall: runningStep === 3 ? run.stall : undefined } : undefined
  const canNext = step === 0 ? !!an : step === 1 ? !!an : step === 2 ? !!approval : false
  const nextWhy = step === 0 ? (an ? '' : 'Upload a document and find discrepancies first.') : step === 2 ? (approval ? '' : 'Approve the SQL to continue.') : ''

  return (
    <div className="space-y-4 pb-28" data-testid="s2tm-review">
      <div role="status" aria-live="polite" className="sr-only">{busy ? BUSY_TEXT[busy] : ''}</div>
      {restoredAtMount && (
        <div role="status" className="flex flex-wrap items-center gap-3 rounded-xl bg-brand-50 px-4 py-3 text-[13px] text-ink dark:bg-brand-500/10" data-testid="restored-banner">
          <span className="min-w-0 flex-1">Picked up where you left off. Your work stays here until you start over or sign out.</span>
          <Button size="sm" variant="ghost" onClick={startOver} data-testid="start-over">Start over</Button>
        </div>)}
      <S2tmStepper current={step} furthest={furthest} summaries={summaries} onGo={go} running={runningInfo} />

      {resume && (
        <div role="status" className="flex flex-wrap items-center gap-3 rounded-xl bg-brand-50 px-4 py-3 text-[13px] dark:bg-brand-500/10" data-testid="resume-banner">
          <span className="min-w-0 flex-1">You have saved work on this document from {new Date(resume.at).toLocaleString()}.</span>
          <Button size="sm" variant="primary" onClick={restore}>Resume</Button><Button size="sm" variant="ghost" onClick={() => setResume(null)}>Start fresh</Button>
        </div>)}

      {/* ---------------- 1. Upload and connect */}
      {step === 0 && (<>
        <Card id="s2tm-step-0">
          <CardHeader icon={<Upload className="h-4 w-4" />} title="Upload and connect" description="Word, Excel, PDF, CSV or text, up to 25 MB. Choose the connection the tables live on." />
          <div className="grid gap-4 px-5 pb-5 md:grid-cols-4">
            <Field label="Document" className="md:col-span-2"><input type="file" accept=".docx,.xlsx,.xlsm,.pdf,.csv,.txt,.md" aria-label="Requirement document" onChange={(e) => { const f = e.target.files?.[0] || null; setFile(f); setFileKey(f ? `${f.name}|${f.size}` : ''); setAn(null); setInv(null) }} data-testid="s2tm-file"
              className="block min-h-[44px] w-full text-[13px] file:mr-3 file:rounded-lg file:border-0 file:bg-brand-50 file:px-3 file:py-2 file:font-semibold file:text-brand-700" /></Field>
            <Field label="Connection"><Select value={connection} onChange={(e) => setConnection(e.target.value)}><option value="">Default{connections.find((c) => c.is_metadata) ? ` (${connections.find((c) => c.is_metadata)!.name})` : ''}</option>{connections.map((c) => <option key={c.name} value={c.name}>{c.name}{c.is_metadata ? ' (default)' : ''}</option>)}</Select></Field>
            <div className="flex flex-col justify-end gap-2"><Switch checked={checkDb} onChange={setCheckDb} label={`Check names and types against ${env}`} />
              <Button variant="primary" icon={<FileSearch className="h-4 w-4" />} loading={busy === 'analyze'} disabled={!file} onClick={analyze} data-testid="s2tm-analyze">Find discrepancies</Button></div>
          </div>
        </Card>
        {an && (
          <div className="rounded-xl px-1 text-[15px] font-bold text-ink" role="status" aria-live="polite" data-testid="coverage-headline">
            {inv ? inv.headline : 'Checking which tables this connection can read…'}
            {an.catalog_checked && <span className="ml-2 text-[12.5px] font-normal text-ink-3">Names and types were compared with {env}: {an.catalog_tables.length} table(s) found.</span>}
          </div>)}
        {an && rows.length > 0 && <S2tmInventory rows={rows} env={env} connection={connection} removed={removed} setRemoved={(n) => { setRemoved(n); setTests([]); invalidate() }} onFixRows={(next) => { setRows(next); setTests([]); invalidate() }} onState={setInv} />}
      </>)}

      {/* ---------------- 2. Review findings */}
      {step === 1 && an && (<>
        <Card id="s2tm-step-1">
          <CardHeader icon={<AlertTriangle className="h-4 w-4" />} title="Review findings" description={`${an.doc.name}: ${rows.length} mapping rows from ${an.doc.tables} table(s) and ${an.doc.text_blocks} text block(s). Decide each finding: apply the fix, edit it, dismiss it with a reason.`} />
          <div className="space-y-4 px-5 pb-5">
            <S2tmFindings findings={findings} fmap={fmap} setFmap={(m) => { setFmap(m) }} docName={an.doc.name} env={env} />
          </div>
        </Card>
        <Card id="s2tm-step-1b">
          <CardHeader icon={<Bot className="h-4 w-4" />} title="Missing logic" description={`Many rows describe a rule in words and have no SQL. ${aiName()} can draft it; every draft is checked against the document before you can use it.`} />
          <div className="space-y-4 px-5 pb-5">
            <div className="flex flex-wrap items-end gap-3">
              <Field label={`What should ${aiName()} do?`}><Segmented ariaLabel={`What ${aiName()} should do`} value={logicFor} onChange={setLogicFor} options={[{ value: 'missing', label: 'Fill in the missing logic' }, { value: 'all', label: 'Check every row and correct it' }, { value: 'none', label: 'Review only' }]} /></Field>
              <Field label="How should the logic be written?"><Segmented ariaLabel="How the logic is written" value={logicStyle} onChange={setLogicStyle} options={[{ value: 'expression', label: 'A short formula' }, { value: 'select', label: 'A full query' }]} /></Field>
              {b.state === 'connected' || b.state === 'demo' ? <Button variant="primary" icon={<Bot className="h-4 w-4" />} loading={busy === 'glean'} onClick={askClaude} data-testid="s2tm-ask-glean">Draft with {aiName()}</Button>
                : <Button onClick={() => showBridgeSetup()}>Connect {aiName()}</Button>}
              <Button variant="ghost" onClick={() => document.getElementById('s2tm-rows')?.setAttribute('open', '')} >Write it myself</Button>
            </div>
            {!(b.state === 'connected' || b.state === 'demo') && b.info?.reason && <p className="text-[12px] text-ink-2" data-testid="claude-reason">Why {aiName()} is not available: {b.info.reason}</p>}
            {glean?.logic?.length > 0 && (
              <div className="overflow-x-auto rounded-xl border border-line" data-testid="s2tm-logic">
                <table className="w-full text-[12.5px]"><thead className="bg-sunken"><tr className="text-left text-[12px] text-ink-3"><th className="px-3 py-2">Row</th><th className="px-3 py-2">Logic from {aiName()}</th><th className="px-3 py-2">Check</th><th /></tr></thead>
                  <tbody>{glean.logic.map((l: any) => (
                    <tr key={l.row} className="border-t border-line align-top"><td className="px-3 py-2 mono">{l.row}<div className="text-[12px] text-ink-3">{l.target_column} · {l.where}</div></td>
                      <td className="px-3 py-2"><code className="mono block whitespace-pre-wrap text-[12px]">{l.logic_sql}</code><div className="text-[12px] text-ink-3">{l.explanation}</div></td>
                      <td className="px-3 py-2">{l.valid ? <Badge tone="ok">checked</Badge> : <Badge tone="warn">unverified: {l.issue}</Badge>}</td>
                      <td className="px-3 py-2 text-right">{rows.find((r) => r.id === l.row)?.logic_sql === l.logic_sql ? <Badge tone="ok">applied</Badge> : <Button size="sm" disabled={!l.valid} onClick={() => acceptLogic(l.row, l.logic_sql)} data-testid={`accept-${l.row}`}>Use it</Button>}</td></tr>))}</tbody></table></div>)}
            <details id="s2tm-rows" className="rounded-xl border border-line p-3"><summary className="min-h-[44px] cursor-pointer text-[13px] font-semibold md:min-h-0">Mapping rows read from the document ({rows.length}): edit the logic here</summary>
              <div className="mt-2 overflow-x-auto"><table className="w-full text-[12px]" aria-label="Mapping rows"><thead className="bg-surface"><tr className="text-left text-ink-3"><th className="px-2 py-1">Row</th><th className="px-2">Target</th><th className="px-2">Source</th><th className="px-2">Transformation</th><th className="px-2">Logic (SQL)</th></tr></thead>
                <tbody>{rows.map((r) => (
                  <tr key={r.id} className="border-t border-line/60 align-top"><td className="px-2 py-1 mono">{r.id}<div className="text-[12px] text-ink-3">{r.where}</div></td>
                    <td className="px-2 py-1 mono">{r.target_table}.{r.target_column}<div className="text-ink-3">{r.target_type}</div></td>
                    <td className="px-2 py-1 mono">{r.source_table}.{r.source_column}<div className="text-ink-3">{r.source_type}</div></td>
                    <td className="px-2 py-1">{r.transformation}</td>
                    <td className="px-2 py-1"><input className="h-9 w-64 rounded border border-line bg-surface px-1.5 font-mono text-[12px]" value={r.logic_sql || ''} onChange={(e) => { setRows(rows.map((x) => (x.id === r.id ? { ...x, logic_sql: e.target.value } : x))); setTests([]); invalidate() }} aria-label={`Logic for ${r.id}`} /></td></tr>))}</tbody></table></div></details>
          </div>
        </Card>
        <Card id="s2tm-step-1c">
          <CardHeader icon={<CheckCircle2 className="h-4 w-4" />} title="Improvements to the workbook" description={`Fixes you applied, and ${aiName()}'s suggestions for the document as a whole. Tick what you want in the corrected workbook.`} />
          <div className="space-y-3 px-5 pb-5">
            <ul className="space-y-1.5" data-testid="improvements">
              {improvements(findings, fmap).map((i) => <li key={i.id} className="flex items-start gap-2 text-[13px]"><CheckCircle2 className="mt-0.5 h-4 w-4 text-ok" aria-hidden /><span><b className="mono">{i.target || i.where}</b> {i.change}</span></li>)}
              {(glean?.improvements || []).map((x: string) => <li key={x}><label className="flex min-h-[44px] items-start gap-2 text-[13px] md:min-h-0"><input type="checkbox" className="mt-0.5 h-5 w-5" checked={!!checked[x]} onChange={(e) => setChecked({ ...checked, [x]: e.target.checked })} />{x}</label></li>)}
              {improvements(findings, fmap).length === 0 && !(glean?.improvements || []).length && <li className="text-[13px] text-ink-3">Nothing yet. Apply a fix on a finding and it appears here.</li>}
            </ul>
            <div className="flex flex-wrap gap-2">
              <Button icon={<FileSpreadsheet className="h-4 w-4" />} loading={busy === 'corrected'} onClick={corrected} data-testid="s2tm-corrected">Generate corrected workbook</Button>
            </div>
            <p className="text-[12px] text-ink-3">The corrected workbook is a new file; your original is never changed.</p>
          </div>
        </Card>
      </>)}

      {/* ---------------- 3. Review SQL and approve */}
      {step === 2 && an && rows.length > 0 && (<>
        <details open={optOpen || bigTables.length > 0} onToggle={(e) => setOptOpen((e.currentTarget as HTMLDetailsElement).open)} className="rounded-2xl border border-line bg-surface" data-testid="s2tm-optional">
          <summary className="min-h-[44px] cursor-pointer px-5 py-3 text-[14px] font-bold md:min-h-0">Optional: limit big tables by date, choose keys
            <span className="block text-[12.5px] font-normal text-ink-3">Skip this unless a table is very large. We pick sensible keys and a date column for you.</span></summary>
          <div className="space-y-4 px-3 pb-4">
        <S2tmDates onSpec={(d) => setBigTables(Object.entries(d).filter(([n, v]) => v.warning && !(dateFilters[n]?.source?.conds?.length || dateFilters[n]?.target?.conds?.length)).map(([n]) => n))} sourceColumns={sourceColumns} tables={dateTables} env={env} connection={connection} via={via} filters={dateFilters} setFilters={(f) => { setDateFilters(f); setTests([]); invalidate() }} period={period} setPeriod={(p) => { setPeriod(p); setTests([]); invalidate() }} />
            <div className="rounded-xl border border-line p-3"><div className="mb-2 text-[13px] font-bold">Keys per table</div>
              {targets.filter((t) => !skipped.has(t)).map((t) => (
                <div key={t} className="mb-2 space-y-1.5 border-b border-line/60 pb-2 text-[12.5px] last:border-0"><div className="flex flex-wrap items-center gap-2"><span className="mono font-semibold">{t}</span>
                  <span className={cn('text-[12px]', keyInfo[t]?.source === 'none' || !(keys[t] || []).length ? 'text-warn' : 'text-ink-3')}>{(keys[t] || []).length ? `Keys ${keyInfo[t]?.label || 'chosen by you'}` : 'No keys set, choose'}</span></div>
                  <div className="grid gap-2 md:grid-cols-2"><MultiSelect label="Key columns" options={rows.filter((r) => `${r.target_schema || ''}.${r.target_table}` === t).map((r) => ({ value: r.target_column }))} value={keys[t] || []} onChange={(v) => { setKeys({ ...keys, [t]: v }); setTests([]); invalidate() }} /></div>
                </div>))}
              <details className="mt-1"><summary className="min-h-[44px] cursor-pointer text-[12.5px] font-semibold text-ink-2 md:min-h-0">Advanced</summary>
                <div className="mt-2 space-y-2">
                  {targets.filter((t) => !skipped.has(t)).map((t) => (
                    <div key={t} className="grid gap-2 md:grid-cols-[minmax(0,200px)_1fr_1fr] md:items-center text-[12.5px]"><span className="mono font-semibold">{t}</span>
                      <Input value={filters[t]?.source || ''} onChange={(e) => { setFilters({ ...filters, [t]: { ...(filters[t] || { target: '' }), source: e.target.value } }); setTests([]) }} placeholder="Source condition" className="h-9 font-mono text-[12px]" aria-label={`Source condition for ${t}`} />
                      <Input value={filters[t]?.target || ''} onChange={(e) => { setFilters({ ...filters, [t]: { ...(filters[t] || { source: '' }), target: e.target.value } }); setTests([]) }} placeholder="Target condition" className="h-9 font-mono text-[12px]" aria-label={`Target condition for ${t}`} /></div>))}
                  {schemaList.map((sch) => (
                    <div key={sch} className="grid gap-2 md:grid-cols-[minmax(0,200px)_1fr_1fr] md:items-center text-[12.5px]"><span className="mono font-semibold">{sch}</span>
                      <Input value={schemas[sch] || ''} onChange={(e) => { setSchemas({ ...schemas, [sch]: e.target.value.toUpperCase() }); invalidate() }} placeholder={`Use schema… (${sch})`} className="h-9 font-mono text-[12px]" aria-label={`Schema for ${sch}`} data-testid={`schema-${sch}`} />
                      <Input value={links[sch] || ''} onChange={(e) => { setLinks({ ...links, [sch]: e.target.value.toUpperCase().replace(/^@/, '') }); invalidate() }} placeholder="Database link for the whole schema (optional)" className="h-9 font-mono text-[12px]" aria-label={`Database link for ${sch}`} data-testid={`link-${sch}`} /></div>))}
                </div></details>
            </div>
          </div></details>
        <Card id="s2tm-step-2">
          <CardHeader icon={<ShieldCheck className="h-4 w-4" />} title="Generate tests" description="Then check every test with the SQL Validator and approve exactly what you reviewed." />
          <div className="space-y-4 px-5 pb-5">
            {inv && inv.counts.removed > 0 && <p className="text-[12.5px] text-ink-2" data-testid="removed-note">{inv.counts.inTest} of {inv.counts.total} tables are in this test; {inv.counts.removed} removed ({removed.join(', ')}). Add them back in the table list.</p>}
            <div className="flex flex-wrap items-center gap-2">
              <div className="flex flex-col items-start"><Button variant="primary" className="min-h-[44px] md:min-h-0" icon={<Wand2 className="h-4 w-4" />} loading={busy === 'recon'} onClick={generate} disabled={!!blockWhy} title={blockWhy || undefined} data-testid="s2tm-generate">{tests.length ? 'Regenerate the tests' : `Generate tests with ${aiName()}`}</Button>
                <span className="mt-1 text-[12px] text-ink-3">One test per table pair; you review before anything runs</span></div>
              {blockWhy && <span className="text-[12.5px] text-warn" data-testid="generate-why">{blockWhy}{fix.length > 0 && <> <button type="button" className="link min-h-[44px] cursor-pointer md:min-h-0" onClick={toInventory} data-testid="go-fix-tables">Show them</button></>}</span>}
              {canSubset && <Button onClick={leaveOut} loading={busy === 'recon'} disabled={busy === 'recon'} data-testid="continue-subset">Continue without {fix.length} table{fix.length > 1 ? 's' : ''}</Button>}
              {tests.length > 0 && <Button icon={<RefreshCw className="h-4 w-4" />} loading={busy === 'rewrite'} onClick={reapply}>Apply table changes to edited tests</Button>}
              {tests.length > 0 && <Button icon={<ShieldCheck className="h-4 w-4" />} loading={busy === 'validate'} onClick={validate} data-testid="s2tm-validate">Check all with the SQL Validator</Button>}
            </div>
            {leaveErr && <p role="alert" className="text-[12.5px] text-bad" data-testid="continue-subset-error">{leaveErr}</p>}
            {busy === 'recon' && <p role="status" className="text-[12.5px] text-ink-3" data-testid="continue-subset-progress">Writing the tests for the tables that remain…</p>}
            <ConfirmDialog open={leaveAsk} onClose={() => setLeaveAsk(false)} onConfirm={() => void doLeaveOut()} tone="primary" title={`Leave out ${fix.length} table${fix.length > 1 ? 's' : ''}?`} confirmLabel="Continue without them" body={<p className="whitespace-pre-line">{leaveOutBody(fix, true)}</p>} />
            {tests.length > 0 && (
              <div className="space-y-2" data-testid="s2tm-tests">{tests.map((t, i) => (
                <div key={t.id} className={cn('rounded-xl border p-3', t.include ? 'border-line' : 'border-dashed border-line opacity-75')}>
                  <div className="flex flex-wrap items-center gap-2 text-[12.5px]">
                    <input type="checkbox" checked={!!t.include} onChange={(e) => { setTests(tests.map((x, k) => (k === i ? { ...x, include: e.target.checked } : x))); invalidate() }} aria-label={`Include ${t.id}`} className="h-5 w-5" />
                    <b className="mono">{t.id}</b><span className="font-semibold">{t.title}</span><Badge tone="neutral">{t.kind}</Badge><span className="text-ink-3">expect {t.expected}</span>
                    {t.edited && <Badge tone="warn">edited</Badge>}
                    {t.verification && !t.verification.verified && <span title={t.verification.why.join('; ')}><Badge tone="warn">Unverified</Badge></span>}
                    {t.check && <Badge tone={t.check.status === 'ok' ? 'ok' : t.check.status === 'corrected' ? 'brand' : 'bad'}>{t.check.status === 'ok' ? 'valid' : t.check.status === 'corrected' ? 'corrected' : t.check.status === 'blocked' ? 'blocked' : 'needs a fix'}</Badge>}
                  </div>
                  <Textarea value={t.sql} rows={Math.min(8, Math.max(2, t.sql.split('\n').length + 1))} onChange={(e) => { setTests(tests.map((x, k) => (k === i ? { ...x, sql: e.target.value, edited: true, check: undefined } : x))); invalidate() }} className="mt-2 font-mono text-[12px]" aria-label={`SQL for ${t.id}`} />
                  {t.verification && !t.verification.verified && <ul className="mt-1 list-disc pl-5 text-[12px] text-warn">{t.verification.why.map((w) => <li key={w}>{w}</li>)}</ul>}
                  {t.check?.fixes?.length > 0 && <div className="mt-1 text-[12px] text-ink-3">Corrected: {t.check.fixes.join('; ')}</div>}
                  {t.check?.issues?.filter((x: string) => !x.includes('was not in the profile')).length > 0 && <div className="mt-1 text-[12px] text-bad">{t.check.issues.filter((x: string) => !x.includes('was not in the profile')).join('; ')}</div>}
                </div>))}</div>)}
          </div>
        </Card>
        {tests.length > 0 && (
          <Card id="s2tm-step-2b">
            <CardHeader icon={<BadgeCheck className="h-4 w-4" />} title="Approve" description="Approval covers exactly these statements. Any later edit cancels it." />
            <div className="space-y-3 px-5 pb-5">
              {approval ? (
                <div className="flex items-start gap-3 rounded-xl border border-ok/30 bg-ok/[0.07] p-3 text-[13px]" data-testid="s2tm-approved"><CheckCircle2 className="mt-0.5 h-5 w-5 text-ok" aria-hidden />
                  <div><b>{approval.count} statements approved</b> by {approval.by} at {new Date(approval.at).toLocaleString()} (approval {approval.id}). It is recorded in the audit log.{approval.note && <div className="text-ink-2">{approval.note}</div>}</div></div>
              ) : (<>
                <Textarea value={note} onChange={(e) => setNote(e.target.value)} rows={2} placeholder="Review note (what you checked, any assumptions)" aria-label="Review note" />
                <div className="flex flex-wrap items-center gap-3">
                  <Button variant="primary" icon={<BadgeCheck className="h-4 w-4" />} loading={busy === 'approve'} disabled={!allChecked || !editor || unverified.length > 0} onClick={approve} data-testid="s2tm-approve">Approve as {meShort}</Button>
                  <span className="text-[12.5px] text-ink-3">You approve and run your own review, and the approval is logged with your name.</span>
                </div>
                {unverified.length > 0 && <p className="text-[12.5px] text-warn" role="alert">{unverified.length} included statement(s) are unverified. Fix the table list, or untick them, before approving.</p>}
                {!allChecked && unverified.length === 0 && <p className="text-[12.5px] text-ink-3">Check every included statement with the SQL Validator first.</p>}
                {!editor && <p className="text-[12.5px] text-warn">Approving needs editor access in {env}.</p>}
              </>)}
            </div>
          </Card>)}
      </>)}

      {/* ---------------- 4. Run and report */}
      {step === 3 && approval && (
        <Card id="s2tm-step-3">
          <CardHeader icon={<Play className="h-4 w-4" />} title="Run and report" description="Runs only the approved SQL, read-only, with a timeout and row cap. Results appear table by table as they finish."
            action={run.job?.state === 'running' ? <Button onClick={run.cancel}>Cancel</Button> : <Button variant="primary" icon={<Play className="h-4 w-4" />} onClick={startRun} data-testid="s2tm-run">{entries.length ? 'Run again' : 'Run approved tests'}</Button>} />
          <div className="space-y-3 px-5 pb-5">
            {run.job && run.job.state !== 'done' && (
              <div className="space-y-1 text-[12.5px] text-ink-2" role="status" aria-live="polite" data-testid="run-progress">
                {run.job.phases.map((p) => <div key={p.name} className="flex justify-between"><span>{p.name}</span><span className="tabular">{p.done}/{p.total}</span></div>)}
                {run.job.state === 'running' && <div className={run.stall === 'ok' ? 'text-ink-3' : run.stall === 'slow' ? 'text-warn' : 'text-bad'}>Running · {clock(run.elapsed)} · last update {Math.floor(run.idle)} s ago{run.stall !== 'ok' ? ' · taking longer than usual' : ''}</div>}
                {run.stall === 'stalled' && <div className="flex gap-2"><Button size="sm" onClick={run.cancel}>Cancel</Button><span className="text-ink-3">The run keeps going in the background; results already in are kept below.</span></div>}
                {run.job.state === 'cancelled' && <div className="text-warn">Cancelled. {run.job.partial} result(s) came in before it stopped.</div>}
                {run.lost && <div className="text-bad" role="alert" data-testid="job-lost">Lost contact with the server. The run may still be going. <button className="link cursor-pointer" onClick={run.retry}>Retry</button></div>}
                {run.job.state === 'failed' && <div className="text-bad">The run failed: {run.job.error}. <button className="link cursor-pointer" onClick={startRun}>Retry</button></div>}
                {Object.entries((run.job.partial_items || []).reduce((a: Record<string, number>, e: any) => ({ ...a, [e.target || 'other']: (a[e.target || 'other'] || 0) + 1 }), {})).map(([t, n]) => <div key={t} className="flex justify-between text-ink-3"><span className="mono">{t}</span><span>{n as number} done</span></div>)}
              </div>)}
            {(entries.length > 0 || (run.job?.partial_items?.length || 0) > 0) && (<>
              {entries.length > 0 && <div className="flex flex-wrap items-center gap-2">
                <Badge tone="ok">{entries.filter((e) => e.status === 'pass').length} passed</Badge><Badge tone="bad">{entries.filter((e) => e.status === 'fail').length} failed</Badge><Badge tone="warn">{entries.filter((e) => e.status === 'error').length} could not run</Badge>
                <div className="ml-auto flex flex-wrap gap-2">
                  <Button size="sm" variant="primary" icon={<FileText className="h-3.5 w-3.5" />} loading={dl === 'html'} onClick={() => download('html')} data-testid="s2tm-dl-html">HTML</Button>
                  <Button size="sm" icon={<Download className="h-3.5 w-3.5" />} loading={dl === 'pdf'} onClick={() => download('pdf')}>PDF</Button>
                  <Button size="sm" icon={<FileSpreadsheet className="h-3.5 w-3.5" />} loading={dl === 'xlsx'} onClick={() => download('xlsx')}>Excel</Button>
                  <Button size="sm" icon={<Presentation className="h-3.5 w-3.5" />} loading={dl === 'pptx'} onClick={() => download('pptx')}>PowerPoint</Button>
                  <Button size="sm" loading={dl === 'library'} onClick={saveToLibrary} data-testid="s2tm-save-library">Save to Reports</Button>
                  <Button size="sm" icon={<MessageSquare className="h-3.5 w-3.5" />} onClick={askAnalyst} data-testid="s2tm-ask-analyst">Ask the Analyst about this result</Button>
                </div></div>}
              <div className="space-y-2" data-testid="s2tm-results">{(entries.length ? entries : run.job?.partial_items || []).map((e: any) => (
                <div key={e.id} className={cn('rounded-xl border border-l-[6px] border-line p-3', e.status === 'pass' ? 'border-l-ok' : e.status === 'fail' ? 'border-l-bad' : 'border-l-warn')}>
                  <div className="flex flex-wrap items-center gap-2 text-[13px]"><span className={cn('rounded-md px-2 py-0.5 text-[12px] font-extrabold text-white', e.status === 'pass' ? 'bg-ok' : e.status === 'fail' ? 'bg-bad' : 'bg-warn')}>{e.status === 'pass' ? 'PASS' : e.status === 'fail' ? 'FAIL' : 'COULD NOT RUN'}</span><b>{e.title}</b></div>
                  <div className="mt-1 text-[12.5px] text-ink-2">Expected {e.expected} · observed {e.error || e.observed}</div>
                  <pre className="mono mt-1.5 overflow-x-auto rounded-lg bg-sunken p-2 text-[12px]">{e.sql}</pre>
                </div>))}</div>
            </>)}
          </div>
        </Card>)}

      {/* ---------------- sticky step footer */}
      <div className="fixed inset-x-0 bottom-0 z-30 border-t border-line bg-surface/95 px-4 py-2.5 backdrop-blur sm:px-6 lg:left-[var(--sidebar-w,0px)]" data-testid="s2tm-footer">
        <div className="mx-auto flex max-w-[1480px] flex-wrap items-center gap-3">
          <Button variant="ghost" disabled={step === 0} onClick={() => go((step - 1) as StepId)}>Back</Button>
          <span className="min-w-0 flex-1 truncate text-[12.5px] text-ink-3" role="status">{runningInfo ? <span className="tabular font-semibold text-ink-2" data-testid="footer-clock">Running · {clock(runningInfo.elapsed)}</span> : nextWhy || (savedAt ? `Saved ${savedAt}` : '')}</span>
          {step < 3 && <Button variant="primary" disabled={!canNext} title={nextWhy || undefined} onClick={() => { const n = (step + 1) as StepId; reach(n); go(n) }} data-testid="s2tm-next">Continue</Button>}
        </div>
      </div>
    </div>
  )
}
