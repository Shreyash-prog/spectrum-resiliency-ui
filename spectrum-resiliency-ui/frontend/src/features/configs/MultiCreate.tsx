/* eslint-disable @typescript-eslint/no-explicit-any */
import { useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { useQueryClient } from '@tanstack/react-query'
import { AlertTriangle, ArrowRight, CheckCircle2, CopyPlus, Download, FileJson, FileUp, FlaskConical, Layers, ListPlus, Loader2, Pencil, Rocket, ShieldCheck, Sparkles, Trash2, Wand2, XCircle } from 'lucide-react'
import { toast } from 'sonner'
import { api } from '@/lib/api'
import { useAuth } from '@/lib/auth'
import { useEnv } from '@/lib/env'
import { getPath, setPath } from '@/lib/paths'
import { applyDerivations, completeness, seedConfig, type Fw, type Identity } from '@/lib/registry'
import { script } from '@/lib/sqlgen'
import { cn, downloadText, stamp, todayMidnight, tomorrowMidnight } from '@/lib/utils'
import { Badge, Button, Card, EmptyState, Field, Input, Segmented, Select, Switch, Textarea } from '@/components/ui/core'
import { CodeEditor } from '@/components/ui/extras'
import { ConfirmDialog, Drawer } from '@/components/ui/overlay'
import { DataTable, type Column } from '@/components/ui/table'
import { PageHeader } from '@/components/layout/Shell'
import { uniqueCopyNames } from './ConfigEditor'
import { ConfigPicker } from './ConfigPicker'
import { ConfigFormDrawer } from './ConfigForm'
import { BatchTestDrawer, InsertGateBanner, TestRunDrawer, useInsertGate } from './TestRun'
import { parseKey, takeSelection, useConfigList, useRegistry, type ConfigSummary, type DqParse, type FullConfig, type LintResult } from './hooks'

type Row = {
  id: string
  ident: Identity
  cfg: any
  fw: Fw
  pins: Set<string>
  result?: { ok: boolean; error?: string; lint?: LintResult; exists?: boolean; applied?: boolean }
}
type Source = 'tables' | 'clone' | 'import'
const ANCHOR: Record<Fw, string> = { eh: 'target.table', s3: 'table_to_s3_config.source.table' }

export function MultiCreatePage() {
  const [sp] = useSearchParams()
  const nav = useNavigate()
  const qc = useQueryClient()
  const { env, metadataConnections } = useEnv()
  const { can } = useAuth()
  const { data: reg } = useRegistry()
  const { data: list } = useConfigList('all')
  const [fw, setFw] = useState<Fw>((sp.get('fw') as Fw) || 'eh')
  const [source, setSource] = useState<Source>(sp.get('from') === 'selection' ? 'clone' : 'tables')
  const [rows, setRows] = useState<Row[]>([])
  const [tablesText, setTablesText] = useState('')
  const [preset, setPreset] = useState('')
  const [template, setTemplate] = useState('')
  const [dqMode, setDqMode] = useState<'suggest' | 'template' | 'empty'>('suggest')
  const [loadType, setLoadType] = useState('A')
  const [building, setBuilding] = useState(false)
  const [validating, setValidating] = useState(false)
  const [creating, setCreating] = useState(false)
  const [confirm, setConfirm] = useState(false)
  const [atomic, setAtomic] = useState(true)
  const [conn, setConn] = useState('')
  const [editing, setEditing] = useState<Row | null>(null)
  const [testing, setTesting] = useState<Row | null>(null)
  const [testAll, setTestAll] = useState(false)
  const [formRow, setFormRow] = useState<Row | null>(null)
  const formValue = useMemo(() => (formRow ? { cfg: formRow.cfg, ident: formRow.ident, pins: formRow.pins } : null), [formRow])
  const [bulk, setBulk] = useState({ emailTo: '', emailFrom: '', active: '' })
  const [editText, setEditText] = useState('')
  const [editErr, setEditErr] = useState<string | null>(null)
  const fwReg = reg?.frameworks[fw]
  // Exports need destinations, which only the patterns carry - start S3 on the most common one.
  const presetFor = useRef('')
  useEffect(() => {
    if (!fwReg || presetFor.current === fw) return
    presetFor.current = fw
    if (fw === 's3' && !template) setPreset(fwReg.presets[0]?.id || '')
    if (fw === 'eh') setPreset('')
  }, [fw, fwReg, template])
  const taken = useMemo(() => new Set((list?.items || []).map((i) => `${i.workflow_nm}|${i.mapping_nm}|${i.job_nm}`)), [list])
  useEffect(() => { setConn(reg?.metadata_connections[0] || '') }, [reg])

  // clone hand-off from the list page
  useEffect(() => {
    if (source !== 'clone') return
    const s = takeSelection()
    if (s?.keys.length) cloneFrom(s.keys.map(parseKey))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [reg])

  const derive = (f: Fw, cfg: any, ident: Identity, pins: Set<string>) => {
    const r = applyDerivations(reg!.frameworks[f], reg!, cfg, ident, pins)
    return { cfg: r.cfg, ident: { ...ident, ...(r.identity as Identity) } }
  }

  const cloneFrom = async (keys: { workflow_nm: string; mapping_nm: string; job_nm: string; connection?: string }[]) => {
    if (!reg) return
    setBuilding(true)
    try {
      const r = await api<{ items: FullConfig[] }>('/studio/configs/fetch', { body: { keys } })
      const used = new Set(taken)
      const unreadable = r.items.filter((f) => !f.config || typeof f.config !== 'object')
      if (unreadable.length) toast.warning(`Skipped ${unreadable.length}: CONFIG_JSON could not be read (${unreadable.map((f) => f.row?.workflow_nm).join(', ')})`)
      setRows(r.items.filter((f) => f.config && typeof f.config === 'object').map((f, i) => {
        const base = { workflow_nm: f.row.workflow_nm, mapping_nm: f.row.mapping_nm, job_nm: f.row.job_nm }
        const names = uniqueCopyNames(base, used)
        used.add(`${names.workflow_nm}|${names.mapping_nm}|${names.job_nm}`)
        const pins = new Set<string>(['@workflow_nm', '@mapping_nm', '@job_nm', ...reg.frameworks[f.row.framework].fields.filter((x) => x.derive || x.derive_fn).map((x) => x.path)])
        return { id: `c${i}`, fw: f.row.framework, cfg: f.config, pins, ident: { ...names, subject_area: f.row.subject_area, is_active: f.row.is_active, start_time: f.row.start_time, end_time: f.row.end_time } }
      }))
      toast.success(`Cloned ${r.items.length} configs - names end in _copy`)
    } catch (e) { toast.error((e as Error).message) } finally { setBuilding(false) }
  }

  const buildFromTables = async () => {
    if (!reg || !fwReg) return
    const tables = [...new Set(tablesText.split(/[\s,;]+/).map((t) => t.trim().toUpperCase()).filter(Boolean))]
    if (!tables.length) return toast.error('Add at least one table')
    setBuilding(true)
    try {
      let base = seedConfig(fwReg, reg, fwReg.presets.find((p) => p.id === preset))
      let templateSql = ''
      let templateTable = ''
      if (template) {
        const t = await api<FullConfig>('/studio/configs/one', { query: parseKey(template) })
        if (!t.config || typeof t.config !== 'object') throw new Error('The template config has no readable CONFIG_JSON. Pick another template.')
        base = JSON.parse(JSON.stringify(t.config))
        templateSql = t.config.dq_sql || ''
        templateTable = getPath(t.config, 'source.table') || ''
      }
      const typePath = fw === 'eh' ? 'load.type' : 'table_to_s3_config.load.type'
      base = setPath(base, typePath, loadType)
      const out: Row[] = []
      for (const [i, raw] of tables.entries()) {
        let anchor = raw
        if (fw === 's3' && !anchor.includes('.')) anchor = `CHARTER.${anchor}`
        if (fw === 'eh' && anchor.includes('.')) {
          const [s, t] = anchor.split('.')
          base = setPath(base, 'target.schema', s); anchor = t
        }
        let cfg = setPath(JSON.parse(JSON.stringify(base)), ANCHOR[fw], anchor)
        const d = derive(fw, cfg, { workflow_nm: '', mapping_nm: '', job_nm: '', subject_area: 'CHARTER', is_active: 'Y' }, new Set())
        cfg = d.cfg
        if (fw === 'eh') {
          if (dqMode === 'template' && templateSql && templateTable) cfg.dq_sql = templateSql.split(templateTable).join(cfg.source.table)
          else if (dqMode === 'suggest') {
            try {
              const s = await api<{ suggestions: any[] }>('/metadata/recommendations', { query: { schema: cfg.source.schema, table: cfg.source.table } })
              const rules = s.suggestions.filter((x) => x.confidence >= 0.7).map((x) => ({ rule_id: x.rule_id, column: x.column, columns: x.columns, values: x.values }))
              if (rules.length) {
                const b = await api<{ dq_sql: string; parse: DqParse }>('/studio/dq/build', { body: { structure: { source_schema: cfg.source.schema, source_table: cfg.source.table, src_alias: 'A', window_column: cfg.target.partition_key || 'SNAPSHOT_DT' }, rules } })
                cfg.dq_sql = b.dq_sql
              }
            } catch { /* table may not exist yet - leave dq_sql empty */ }
          } else if (dqMode === 'empty') delete cfg.dq_sql
        }
        out.push({ id: `t${i}`, fw, cfg, ident: { start_time: todayMidnight(), end_time: tomorrowMidnight(), ...d.ident }, pins: new Set() })
      }
      setRows(out)
      toast.success(`Drafted ${out.length} configs`)
    } catch (e) { toast.error((e as Error).message) } finally { setBuilding(false) }
  }

  const importJson = (text: string) => {
    let data: any
    try { data = JSON.parse(text) } catch (e) { toast.error(`Not valid JSON: ${(e as Error).message}`); return }
    const arr: any[] = Array.isArray(data) ? data : Array.isArray(data?.items) ? data.items : Array.isArray(data?.configs) ? data.configs : [data]
    const out: Row[] = []
    const skipped: number[] = []
    arr.forEach((x: any, i: number) => {
      if (!x || typeof x !== 'object') { skipped.push(i + 1); return }
      // a wrapped row ({workflow_nm, ..., config_json}) or a bare CONFIG_JSON object
      let c = x.config_json ?? x.config ?? x.CONFIG_JSON
      if (typeof c === 'string') { try { c = JSON.parse(c) } catch { c = undefined } }
      if (c == null && (x.source || x.target || x.mode || x.dq_sql !== undefined || x.load)) c = x
      if (!c || typeof c !== 'object' || Array.isArray(c)) { skipped.push(i + 1); return }
      const id = (k: string) => x[k] ?? x[k.toUpperCase()] ?? ''
      out.push({ id: `i${i}`, fw: c.mode ? 's3' : 'eh', cfg: c, pins: new Set(['@workflow_nm', '@mapping_nm', '@job_nm']),
        ident: { workflow_nm: id('workflow_nm'), mapping_nm: id('mapping_nm'), job_nm: id('job_nm'), subject_area: x.subject_area ?? x.SUBJECT_AREA ?? 'CHARTER', is_active: x.is_active ?? x.IS_ACTIVE ?? 'Y',
          start_time: x.start_time ?? x.START_TIME ?? todayMidnight(), end_time: x.end_time ?? x.END_TIME ?? tomorrowMidnight() } })
    })
    if (!out.length) { toast.error('No configs found. Paste CONFIG_JSON objects, or rows with workflow_nm, mapping_nm, job_nm and config_json.'); return }
    setRows(out)
    toast.success(`Imported ${out.length} config${out.length === 1 ? '' : 's'}`)
    if (skipped.length) toast.warning(`Skipped item${skipped.length === 1 ? '' : 's'} ${skipped.join(', ')}: no CONFIG_JSON found`)
  }

  const setRow = (id: string, patch: Partial<Row>) => setRows((rs) => rs.map((r) => (r.id === id ? { ...r, ...patch, result: undefined } : r)))


  const items = () => rows.map((r) => ({ ...r.ident, config: r.cfg, framework: r.fw, connection: conn || undefined }))
  const validate = async () => {
    setValidating(true)
    try {
      const res = await api<{ results: { ok: boolean; error?: string; lint: LintResult }[] }>('/studio/configs/bulk', { body: { op: 'create', items: items(), dry_run: true, connection: conn || undefined } })
      setRows((rs) => rs.map((r, i) => ({ ...r, result: res.results[i] })))
      const bad = res.results.filter((x) => !x.ok).length
      if (bad) toast.warning(`${bad} of ${rows.length} need attention`)
      else toast.success(`All ${rows.length} configs are valid`)
      return bad === 0
    } catch (e) { toast.error((e as Error).message); return false } finally { setValidating(false) }
  }
  const create = async () => {
    setCreating(true)
    try {
      const res = await api<{ applied: boolean; results: { ok: boolean; error?: string; applied?: boolean; lint: LintResult }[]; summary: { applied: number; failed: number } }>('/studio/configs/bulk', {
        body: { op: 'create', items: items(), dry_run: false, atomic, connection: conn || undefined },
      })
      setRows((rs) => rs.map((r, i) => ({ ...r, result: res.results[i] })))
      setConfirm(false)
      qc.invalidateQueries({ queryKey: ['studio-configs'] })
      if (res.applied && !res.summary.failed) { toast.success(`Created ${res.summary.applied} configs in ${env}`); }
      else toast.error(`${res.summary.failed} failed${atomic ? ' - nothing was created' : `, ${res.summary.applied} created`}`)
    } catch (e) { toast.error((e as Error).message) } finally { setCreating(false) }
  }

  const applyBulk = () => {
    setRows((rs) => rs.map((r) => {
      let cfg = r.cfg
      if (bulk.emailTo && r.fw === 'eh') cfg = setPath(cfg, 'email.to', bulk.emailTo)
      if (bulk.emailFrom && r.fw === 'eh') cfg = setPath(cfg, 'email.from', bulk.emailFrom)
      return { ...r, cfg, ident: bulk.active ? { ...r.ident, is_active: bulk.active } : r.ident, result: undefined }
    }))
    toast.success(`Applied to ${rows.length} draft${rows.length === 1 ? '' : 's'}`)
  }
  const gateItems = useMemo(() => rows.map((r) => ({ key: r.id, config: r.cfg, framework: r.fw, row: { ...r.ident } })), [rows])
  const gate = useInsertGate(gateItems)
  const sql = () => script('insert', rows.map((r) => ({ ...r.ident, config: r.cfg })), { table: 'CHARTER.INFA_PROCESS_METADATA_CFG', chunkSize: reg?.sql_chunk_size || 3999, header: `Multi-create draft for ${env}` })

  const summary = (r: Row) => {
    if (r.fw === 'eh') {
      const dq = String(r.cfg?.dq_sql || '')
      const checks = (dq.match(/CASE\s+WHEN/gi) || []).length
      return { from: `${getPath(r.cfg, 'source.schema') || '?'}.${getPath(r.cfg, 'source.table') || '?'}`, to: `${getPath(r.cfg, 'target.schema') || '?'}.${getPath(r.cfg, 'target.table') || '?'}`, extra: dq ? `${checks} DQ check${checks === 1 ? '' : 's'}` : 'no DQ checks yet' }
    }
    const b = r.cfg?.mode === 'S3_TO_S3' ? r.cfg.s3_to_s3_config : r.cfg?.table_to_s3_config
    const dests = (getPath(b, 'target.destinations') || []).map((d: any) => d?.name).filter(Boolean)
    return { from: getPath(b, 'source.table') || getPath(b, 'source_s3.s3_path') || '?', to: dests.length ? dests.join(' + ') : 'no destinations yet', extra: getPath(b, 'file.name_template') || '' }
  }
  const pct = (r: Row) => {
    const f = reg?.frameworks[r.fw]
    if (!f || !reg) return 0
    return completeness(f, r.cfg, r.ident, applyDerivations(f, reg, r.cfg, r.ident, r.pins).derived).pct
  }

  const cols: Column<Row>[] = [
    {
      key: 'names', header: 'Config', cell: (r) => (
        <div className="grid min-w-[300px] gap-0.5">
          {(['mapping_nm', 'workflow_nm', 'job_nm'] as const).map((c) => (
            <input key={c} aria-label={`${c} for row ${r.id}`} value={r.ident[c]} onChange={(e) => setRow(r.id, { ident: { ...r.ident, [c]: e.target.value.trim() }, pins: new Set([...r.pins, `@${c}`]) })}
              title={{ mapping_nm: 'Mapping', workflow_nm: 'Workflow', job_nm: 'Job' }[c]}
              className={cn('h-7 rounded-md border border-transparent bg-transparent px-1.5 font-mono outline-none hover:border-line focus:border-brand-500 focus:bg-surface', c === 'mapping_nm' ? 'text-[12.5px] font-bold' : 'text-[12px] text-ink-3', taken.has(`${r.ident.workflow_nm}|${r.ident.mapping_nm}|${r.ident.job_nm}`) && 'text-bad')} />
          ))}
        </div>
      ),
    },
    {
      key: 'flow', header: 'What it does', cell: (r) => { const s = summary(r); return (
        <div className="min-w-[260px] text-[12.5px]">
          <div className="flex flex-wrap items-center gap-1.5"><span className="rounded-md bg-sunken px-1.5 py-0.5 font-mono text-[12px]">{s.from}</span><ArrowRight className="h-3.5 w-3.5 text-brand-500" /><span className="rounded-md bg-brand-50 px-1.5 py-0.5 font-mono text-[12px] text-brand-700">{s.to}</span></div>
          {s.extra && <div className="mt-1 truncate text-[12px] text-ink-3">{s.extra}</div>}
        </div>) },
    },
    {
      key: 'pct', header: 'Filled', cell: (r) => { const p = pct(r); return (
        <div className="w-24"><div className="mb-1 text-[12px] font-semibold tabular">{p}%</div><div className="h-1.5 overflow-hidden rounded-full bg-sunken"><div className={cn('h-full rounded-full', p >= 100 ? 'bg-ok' : 'bg-gradient-to-r from-brand-500 to-cyan-400')} style={{ width: `${p}%` }} /></div></div>) },
    },
    {
      key: 'res', header: 'Status', cell: (r) => {
        const l = gate.results[r.id]
        if (r.result?.applied) return <Badge tone="ok"><CheckCircle2 className="h-3 w-3" />created</Badge>
        if (r.result && !r.result.ok) return <span className="inline-flex max-w-[240px] items-start gap-1 text-[12px] text-bad" title={r.result.error}><XCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" /><span className="line-clamp-2">{r.result.error}</span></span>
        if (l?.counts.error) return <Badge tone="bad" dot>{l.counts.error} to fix</Badge>
        if (r.result?.ok) return <Badge tone="ok"><ShieldCheck className="h-3 w-3" />ready</Badge>
        return l ? <Badge tone="brand" dot>looks good</Badge> : <Badge>checking…</Badge>
      },
    },
    {
      key: 'a', header: <span className="sr-only">Actions</span>, cell: (r) => (
        <div className="flex justify-end gap-1">
          <Button size="sm" variant="primary" icon={<Pencil className="h-3.5 w-3.5" />} onClick={() => setFormRow(r)} data-testid={`edit-${r.id}`}>Edit</Button>
          <Button size="sm" variant="ghost" icon={<FlaskConical className="h-3.5 w-3.5" />} onClick={() => setTesting(r)} aria-label={`Test run ${r.ident.mapping_nm}`}>Test</Button>
          <Button size="sm" variant="ghost" icon={<FileJson className="h-3.5 w-3.5" />} onClick={() => { setEditing(r); setEditText(JSON.stringify(r.cfg, null, 2)); setEditErr(null) }} aria-label="Edit JSON">JSON</Button>
          <Button size="sm" variant="ghost" aria-label="Remove row" onClick={() => setRows(rows.filter((x) => x.id !== r.id))}><Trash2 className="h-3.5 w-3.5" /></Button>
        </div>
      ),
    },
  ]

  const ready = gate.ok && rows.length > 0 && rows.every((r) => r.result?.ok && !r.result.applied)
  const allDone = rows.length > 0 && rows.every((r) => r.result?.applied)
  const step = !rows.length ? 1 : allDone ? 3 : rows.some((r) => r.result) ? 3 : 2
  if (!can('create', env)) return <EmptyState icon={<Layers />} title="Multi-create needs editor access" body={`Your role in ${env} doesn't allow creating configs.`} />

  const SOURCES: { id: Source; title: string; body: string; icon: React.ReactNode; tone: string }[] = [
    { id: 'tables', title: 'From table names', body: 'Type the tables. Each one becomes a config named, foldered and checked the way your team does it.', icon: <ListPlus className="h-5 w-5" />, tone: 'from-brand-500 to-cyan-500' },
    { id: 'clone', title: 'Clone existing configs', body: 'Pick working configs to copy. Names get _copy so nothing is overwritten.', icon: <CopyPlus className="h-5 w-5" />, tone: 'from-sky-500 to-teal-500' },
    { id: 'import', title: 'Import a JSON file', body: 'Paste or upload configs exported from this Studio or another environment.', icon: <FileUp className="h-5 w-5" />, tone: 'from-amber-500 to-orange-500' },
  ]
  const STEPS = ['Choose how to start', 'Review and edit', 'Check and create']

  return (
    <div className="pb-6">
      <PageHeader title="Multi-create" description="Create many configs at once from table names, copies or a file." />
      <ol className="mb-5 grid gap-2 sm:grid-cols-3" aria-label="Steps" data-testid="mc-steps">
        {STEPS.map((t, i) => (
          <li key={t} className={cn('flex items-center gap-3 rounded-2xl border px-4 py-3 transition-colors', step === i + 1 ? 'border-brand-500/40 bg-gradient-to-r from-brand-500/12 to-cyan-400/10 shadow-card' : step > i + 1 ? 'border-ok/30 bg-ok/5' : 'border-line bg-surface')} aria-current={step === i + 1 ? 'step' : undefined}>
            <span className={cn('grid h-8 w-8 shrink-0 place-items-center rounded-full text-[13px] font-bold', step > i + 1 ? 'bg-ok text-white' : step === i + 1 ? 'bg-brand-500 text-white' : 'bg-sunken text-ink-3')}>{step > i + 1 ? <CheckCircle2 className="h-4 w-4" /> : i + 1}</span>
            <span className={cn('text-[13.5px] font-semibold', step === i + 1 ? 'text-ink' : 'text-ink-3')}>{t}</span>
          </li>
        ))}
      </ol>

      {!rows.length ? (
        <div className="space-y-5">
          <div className="grid gap-3 md:grid-cols-3">
            {SOURCES.map((o) => (
              <button key={o.id} onClick={() => setSource(o.id)} data-testid={`mc-source-${o.id}`} aria-pressed={source === o.id}
                className={cn('group relative overflow-hidden rounded-2xl border bg-surface p-5 text-left transition-all cursor-pointer hover:-translate-y-0.5 hover:shadow-lift', source === o.id ? 'border-brand-500 ring-4 ring-brand-500/15' : 'border-line')}>
                <span className={cn('grid h-11 w-11 place-items-center rounded-xl bg-gradient-to-br text-white shadow-card', o.tone)}>{o.icon}</span>
                <div className="mt-3 text-[15px] font-bold">{o.title}</div>
                <p className="mt-1 text-[12.5px] leading-relaxed text-ink-3">{o.body}</p>
                {source === o.id && <CheckCircle2 className="absolute right-4 top-4 h-5 w-5 text-brand-500" />}
              </button>
            ))}
          </div>

          {source === 'tables' && reg && (
            <Card className="p-5">
              <div className="grid gap-6 lg:grid-cols-[1fr_1.2fr]">
                <div className="space-y-4">
                  <div>
                    <span className="label">What do you want to create?</span>
                    <div className="grid gap-2 sm:grid-cols-2">
                      {([['eh', 'Exception handling', 'Loads a table into the warehouse with DQ checks; bad rows go to an error table.'], ['s3', 'Files export', 'Extracts a table to a file and delivers it to S3.']] as const).map(([v, t, b]) => (
                        <button key={v} onClick={() => setFw(v)} aria-pressed={fw === v} data-testid={`mc-fw-${v}`}
                          className={cn('rounded-xl border p-3 text-left transition-colors cursor-pointer', fw === v ? 'border-brand-500 bg-brand-50' : 'border-line hover:bg-sunken')}>
                          <div className="text-[13.5px] font-bold">{t}</div><div className="mt-0.5 text-[12px] text-ink-3">{b}</div>
                        </button>
                      ))}
                    </div>
                  </div>
                  <Field label={fw === 'eh' ? 'Target tables' : 'Source tables (SCHEMA.TABLE)'} hint="One per line, or separated by commas. Each table becomes one config.">
                    <Textarea value={tablesText} onChange={(e) => setTablesText(e.target.value)} rows={6} className="font-mono text-[13px]" placeholder={fw === 'eh' ? 'ACCOUNT\nLINE_DETAILS\nWORK_ORDER' : 'CHARTER.ACCOUNT\nCHARTER.LINE_DETAILS'} data-testid="tables-input" />
                  </Field>
                  <Field label="Load type"><Segmented ariaLabel="Load type" value={loadType} onChange={setLoadType} options={[{ value: 'A', label: 'Incremental (A)' }, { value: 'M', label: 'History (M)' }]} /></Field>
                </div>
                <div className="space-y-4">
                  <div>
                    <span className="label">Start from a pattern</span>
                    <div className="grid gap-2 sm:grid-cols-2">
                      <button onClick={() => { setPreset(''); setTemplate('') }} aria-pressed={!preset && !template} className={cn('rounded-xl border p-3 text-left transition-colors cursor-pointer', !preset && !template ? 'border-brand-500 bg-brand-50' : 'border-line hover:bg-sunken')}>
                        <div className="text-[13px] font-bold">Team defaults</div><div className="mt-0.5 text-[12px] text-ink-3">The most common value for every setting.</div></button>
                      {fwReg?.presets.map((p) => (
                        <button key={p.id} onClick={() => { setPreset(p.id); setTemplate('') }} aria-pressed={preset === p.id} data-testid={`mc-preset-${p.id}`}
                          className={cn('rounded-xl border p-3 text-left transition-colors cursor-pointer', preset === p.id ? 'border-brand-500 bg-brand-50' : 'border-line hover:bg-sunken')}>
                          <div className="flex items-center gap-2 text-[13px] font-bold">{p.label}{p.share && <Badge tone="info" className="!py-0 text-[12px]">{p.share}</Badge>}</div>
                          {p.description && <div className="mt-0.5 text-[12px] text-ink-3">{p.description}</div>}
                        </button>
                      ))}
                    </div>
                  </div>
                  <Field label="…or copy the settings of an existing config" hint="Table-specific values are re-derived for each new table.">
                    <Select value={template} onChange={(e) => { setTemplate(e.target.value); if (e.target.value) setPreset('') }} aria-label="Copy an existing config">
                      <option value="">- none -</option>
                      {(list?.items || []).filter((i) => i.framework === fw).slice(0, 300).map((i: ConfigSummary) => <option key={i.mapping_nm + i.job_nm} value={[i.workflow_nm, i.mapping_nm, i.job_nm, i.connection || ''].join('␟')}>{i.mapping_nm}</option>)}
                    </Select>
                  </Field>
                  {fw === 'eh' && (
                    <Field label="DQ checks" hint="Suggestions come from the table’s columns, keys and nullability.">
                      <Segmented ariaLabel="DQ checks" value={dqMode} onChange={setDqMode} options={[{ value: 'suggest', label: 'Suggest from metadata' }, ...(template ? [{ value: 'template' as const, label: "Copy template's" }] : []), { value: 'empty', label: 'Add later' }]} />
                    </Field>
                  )}
                  <Button variant="primary" size="lg" icon={<Rocket className="h-4 w-4" />} loading={building} onClick={buildFromTables} data-testid="draft-configs">Draft configs</Button>
                </div>
              </div>
            </Card>
          )}
          {source === 'clone' && <Card>{building ? <div className="flex items-center justify-center gap-2 p-10 text-ink-3"><Loader2 className="h-4 w-4 animate-spin" />Cloning…</div>
            : <ConfigPicker actionLabel="Clone selected" onPick={(r) => cloneFrom(r.map((x) => ({ workflow_nm: x.workflow_nm, mapping_nm: x.mapping_nm, job_nm: x.job_nm, connection: x.connection })))} />}</Card>}
          {source === 'import' && (
            <Card className="space-y-3 p-5">
              <p className="text-[13px] text-ink-2">Paste CONFIG_JSON objects (one or an array), or rows of <span className="mono">{'{ workflow_nm, mapping_nm, job_nm, subject_area?, is_active?, config_json }'}</span>, or upload a file exported from this Studio.</p>
              <input type="file" accept=".json,application/json" onChange={async (e) => { const f = e.target.files?.[0]; if (f) importJson(await f.text()) }} className="text-[13px]" aria-label="Upload JSON" />
              <CodeEditor value={editText} onChange={setEditText} height="260px" label="import-json" />
              <Button variant="primary" icon={<FileJson className="h-4 w-4" />} disabled={!editText.trim()} onClick={() => importJson(editText)}>Import</Button>
            </Card>
          )}
        </div>
      ) : (
        <div className="space-y-4">
          <div className="flex flex-wrap items-start gap-3 rounded-2xl bg-gradient-to-r from-brand-500/10 via-cyan-400/10 to-teal-400/10 p-4 ring-1 ring-inset ring-brand-500/15">
            <span className="grid h-10 w-10 shrink-0 place-items-center rounded-xl bg-gradient-to-br from-brand-500 to-cyan-500 text-white"><Sparkles className="h-5 w-5" /></span>
            <div className="min-w-0 flex-1">
              <div className="text-[15px] font-bold">{rows.length} draft config{rows.length === 1 ? '' : 's'}</div>
              <p className="text-[12.5px] text-ink-2">Names, tables, folders{rows[0]?.fw === 'eh' ? ', error tables and DQ checks' : ', file names and S3 paths'} were filled in from your team’s conventions. Use <b>Edit</b> to change anything in a form, or rename inline. Nothing is saved until you create them.</p>
            </div>
            <Button size="sm" variant="ghost" onClick={() => setRows([])}>Start over</Button>
          </div>

          <Card className="p-4">
            <div className="flex flex-wrap items-end gap-3">
              <div className="min-w-[200px]"><div className="text-[13.5px] font-bold">Apply to all drafts</div><p className="text-[12px] text-ink-3">Set a value once instead of editing every draft.</p></div>
              {rows[0]?.fw === 'eh' && <label className="block min-w-[260px] flex-1"><span className="label">Alert email to</span><Input value={bulk.emailTo} onChange={(e) => setBulk({ ...bulk, emailTo: e.target.value })} placeholder="team-dl@spectrum.com" /></label>}
              {rows[0]?.fw === 'eh' && <label className="block min-w-[220px]"><span className="label">From</span><Input value={bulk.emailFrom} onChange={(e) => setBulk({ ...bulk, emailFrom: e.target.value })} placeholder={reg?.email_defaults?.from || 'sender@cox.com'} data-testid="bulk-from" /></label>}
              <label className="block"><span className="label">Active</span><Select value={bulk.active} onChange={(e) => setBulk({ ...bulk, active: e.target.value })}><option value="">keep</option><option value="Y">Yes</option><option value="N">No</option></Select></label>
              <Button icon={<Wand2 className="h-4 w-4" />} disabled={!bulk.emailTo && !bulk.emailFrom && !bulk.active} onClick={applyBulk} data-testid="apply-all">Apply to {rows.length}</Button>
            </div>
          </Card>

          <Card className="overflow-hidden">
            <DataTable rows={rows} columns={cols} rowKey={(r) => r.id} label="Drafts" />
            <div className="flex flex-wrap items-center gap-3 border-t border-line bg-sunken/40 px-5 py-3.5">
              {metadataConnections.length > 1 && <Select value={conn} onChange={(e) => setConn(e.target.value)} className="w-56" aria-label="Metadata DB">{metadataConnections.map((c) => <option key={c.name} value={c.name}>{c.name}</option>)}</Select>}
              <Switch checked={atomic} onChange={setAtomic} label="All or nothing" />
              <div className="ml-auto flex flex-wrap gap-2">
                <Button icon={<FileJson className="h-4 w-4" />} onClick={() => downloadText(`multi_create_${stamp()}.json`, JSON.stringify(rows.map((r) => ({ ...r.ident, config_json: r.cfg })), null, 2), 'application/json')}>Download JSON</Button>
                <Button icon={<Download className="h-4 w-4" />} disabled={!gate.ok} title={gate.blocked.length ? 'Configs with errors can’t be inserted' : undefined} onClick={() => downloadText(`multi_create_insert_${rows.length}_${stamp()}.sql`, sql())} data-testid="download-insert">Download INSERT SQL</Button>
                <Button icon={<FlaskConical className="h-4 w-4" />} onClick={() => setTestAll(true)} data-testid="test-all">Test all</Button>
                <Button icon={<ShieldCheck className="h-4 w-4" />} loading={validating} onClick={validate} data-testid="validate-all">Validate all</Button>
                {allDone ? <Button variant="primary" onClick={() => nav(`/configs/${rows[0].fw}`)}>View configs</Button>
                  : <Button variant="primary" icon={<Rocket className="h-4 w-4" />} disabled={!ready} onClick={() => setConfirm(true)} data-testid="create-all">Create {rows.length} configs</Button>}
              </div>
            </div>
            {gate.blocked.length > 0 && <div className="px-5 pb-4"><InsertGateBanner blocked={gate.blocked} results={gate.results} names={(k) => rows.find((r) => r.id === k)?.ident.mapping_nm || k}
              onFix={(k) => { const r = rows.find((x) => x.id === k); if (r) setFormRow(r) }}
              onRemove={(k) => setRows(rows.filter((x) => x.id !== k))} /></div>}
            {!ready && !allDone && !gate.blocked.length && rows.some((r) => r.result) && <p className="flex items-center gap-2 px-5 pb-3 text-[12.5px] text-warn"><AlertTriangle className="h-4 w-4" />Fix the rows marked in red, then validate again.</p>}
            {!rows.some((r) => r.result) && !gate.blocked.length && <p className="px-5 pb-3 text-[12.5px] text-ink-3">Next: <b>Validate all</b> checks every draft the way the database would, then <b>Create</b> writes them in one go.</p>}
          </Card>
        </div>
      )}
      <ConfirmDialog open={confirm} onClose={() => setConfirm(false)} onConfirm={create} loading={creating} tone="primary" confirmLabel={`Create ${rows.length} configs`}
        title={`Create ${rows.length} configs in ${env}?`} body={atomic ? 'They are written in one transaction - if any row fails, none are created.' : 'Rows are written one by one; failures do not stop the rest.'} />
      <BatchTestDrawer open={testAll} onClose={() => setTestAll(false)} title={`Test ${rows.length} draft configs`} items={rows.map((r) => ({ key: r.id, name: r.ident.mapping_nm || r.id, config: r.cfg, row: { ...r.ident }, framework: r.fw }))} />
      {testing && <TestRunDrawer open onClose={() => setTesting(null)} config={testing.cfg} row={testing.ident} framework={testing.fw} title={<>Test run <span className="font-mono text-[14px] font-medium text-ink-3">{testing.ident.mapping_nm}</span></>} />}
      <ConfigFormDrawer open={!!formRow} onClose={() => setFormRow(null)} fw={formRow?.fw || 'eh'} title="Edit draft" value={formValue}
        onApply={(v) => formRow && setRow(formRow.id, { cfg: v.cfg, ident: v.ident, pins: v.pins })} />
      <Drawer open={!!editing} onClose={() => setEditing(null)} title="Edit CONFIG_JSON" description={<span className="font-mono">{editing?.ident.mapping_nm}</span>} width="max-w-3xl"
        footer={<><Button onClick={() => setEditing(null)}>Cancel</Button><Button variant="primary" disabled={!!editErr} onClick={() => { setRow(editing!.id, { cfg: JSON.parse(editText) }); setEditing(null) }}>Apply</Button></>}>
        <CodeEditor value={editText} height="70vh" label="draft-json" onChange={(t) => { setEditText(t); try { JSON.parse(t); setEditErr(null) } catch (e) { setEditErr((e as Error).message) } }} />
        {editErr && <p className="mt-2 text-[12px] text-bad">{editErr}</p>}
      </Drawer>
    </div>
  )
}
