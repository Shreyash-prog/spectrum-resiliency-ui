/* eslint-disable @typescript-eslint/no-explicit-any */
// Configurations: "Generate with AI". The person picks sample configs (and may paste or upload more), types the requirements, sees what
// will be sent, and gets drafts back from the engine they chose (Claude or Kiro):
//   new configs   -> a review list; each draft opens in the normal form, is edited there and saved through the normal Save
//   UPDATE/DELETE -> statements in an editable script for review, copy and download (the same hand-over as the SQL studio)
// Nothing on this page saves a config by itself or runs a statement.
import { useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { AlertTriangle, CheckCircle2, Copy, Database, Download, Eye, FilePlus2, FileUp, Pencil, RefreshCcw, Save, Sparkles, Trash2, Undo2, X, XCircle } from 'lucide-react'
import { toast } from 'sonner'
import { api, ApiError } from '@/lib/api'
import { useAuth } from '@/lib/auth'
import { useEnv } from '@/lib/env'
import { type Fw, type Identity } from '@/lib/registry'
import { cn, copyText, downloadText, stamp } from '@/lib/utils'
import { Badge, Button, Card, CardHeader, Field, Segmented, Select, Switch, Textarea } from '@/components/ui/core'
import { CodeEditor } from '@/components/ui/extras'
import { ConfirmDialog, Drawer } from '@/components/ui/overlay'
import { PageHeader } from '@/components/layout/Shell'
import { AiEngineInline } from '@/features/so/aiEngine'
import { ConfigFormDrawer, type FormValue } from './ConfigForm'
import { ConfigPicker } from './ConfigPicker'
import { useConfigList, useRegistry, type ConfigSummary, type LintResult } from './hooks'
import {
  type Inventory, type TokenUse, addUse,
  chunk, countTargets, flagDuplicates, identKey, markCounts, mergeDraft, notSavable, reviewScript, savable, stashForEditor, targetList,
  type AiKind, type AiStatement, type Batch, type GenResponse, type ReviewDraft, type SampleLine,
} from './aiGenerate'

type Options = { engine: string; engine_label: string; ok: boolean; demo: boolean; reason: string | null; connect?: { text: string; href: string }; max_samples: number; max_targets: number; batch_size: number; prompt_chars: number; env: string }
type Preview = { engine: string; engine_label: string; samples: SampleLine[]; left_out: string[]; missing: string[]; targets: { name: string; details: string }[]; sample_chars: number; prompt_chars: number; budget_chars: number; batches: number; table?: string | null; sends: string[] }
type Pasted = { name: string; text: string }
type AiEdit = { key: { workflow_nm: string; mapping_nm: string; job_nm: string; connection?: string | null }; target: string; why: string; ops: any[]; ok: boolean; changes: { path: string; before?: any; after?: any }[]; notes: string[]; error?: string | null; applied?: boolean }
type Picked = Pick<ConfigSummary, 'workflow_nm' | 'mapping_nm' | 'job_nm' | 'connection' | 'framework' | 'load_type'>

const KIND_COPY: Record<AiKind, { title: string; what: string; samples: string; ask: string }> = {
  config: { title: 'New configs', what: 'Drafts for new configurations. Each one opens in the normal form; nothing is saved until you save it there or choose Save all valid.',
    samples: 'Existing configs to learn the shape and conventions from.', ask: 'Table name, load type, schedule, columns, alert recipients, anything that should differ from the samples.' },
  update: { title: 'Update', what: 'Changes for the configs you choose. A change inside a config (a key, or one entry of a list such as one S3 destination) comes back as an edit you preview and apply here; a column change (active flag, run window) comes as an UPDATE statement to review.',
    samples: 'The configs to change. Each statement is checked against these rows.', ask: 'What to change: the keys and their new values, the list entry to add or remove (for example: remove ct-prod from the S3 destinations), or the columns (active flag, run window).' },
  delete: { title: 'Delete', what: 'DELETE statements remove whole configs, as a script to review. To remove something inside a config (one destination, one rule, one key), say so: it comes back as an edit you preview and apply here.',
    samples: 'The configs to delete. A statement that names any other row is refused.', ask: 'Which of the chosen configs to delete, and why (it goes into the script as a comment).' },
}
const fmtChars = (n: number) => (n >= 1000 ? `${(n / 1000).toFixed(1)}k characters` : `${n} characters`)
const errText = (e: unknown) => (e as Error).message || 'The request failed'

export function AiGeneratePage() {
  const [sp] = useSearchParams()
  const nav = useNavigate()
  const qc = useQueryClient()
  const { env } = useEnv()
  const { can } = useAuth()
  const { data: reg } = useRegistry()
  const { data: list } = useConfigList('all')
  const [kind, setKind] = useState<AiKind>((['config', 'update', 'delete'] as const).includes(sp.get('kind') as AiKind) ? (sp.get('kind') as AiKind) : 'config')
  const [fw, setFw] = useState<Fw>(sp.get('fw') === 's3' ? 's3' : 'eh')
  const [samples, setSamples] = useState<Picked[]>([])
  const [pasted, setPasted] = useState<Pasted[]>([])
  const [pasteText, setPasteText] = useState('')
  const [instructions, setInstructions] = useState('')
  const [targetsText, setTargetsText] = useState('')
  const [several, setSeveral] = useState(false)
  const [examples, setExamples] = useState('')
  const [picking, setPicking] = useState(false)
  const [preview, setPreview] = useState<Preview | null>(null)
  const [previewing, setPreviewing] = useState(false)
  const [busy, setBusy] = useState(false)
  const [progress, setProgress] = useState<{ done: number; of: number } | null>(null)
  const [problem, setProblem] = useState<{ text: string; connect?: { text: string; href: string } } | null>(null)
  const [meta, setMeta] = useState<{ engine: string; notes: string[]; batches: Batch[]; partial: boolean; leftOut: string[]; table?: string } | null>(null)
  const [drafts, setDrafts] = useState<ReviewDraft[]>([])
  const [statements, setStatements] = useState<AiStatement[]>([])
  const [edits, setEdits] = useState<AiEdit[]>([])
  const [applying, setApplying] = useState<number | null>(null)
  const [refused, setRefused] = useState<AiStatement[]>([])
  const [script, setScript] = useState('')
  const [formId, setFormId] = useState<string | null>(null)
  const [openId, setOpenId] = useState<string | null>(null)
  const [confirmSave, setConfirmSave] = useState(false)
  const [saving, setSaving] = useState(false)
  const fileRef = useRef<HTMLInputElement>(null)
  const stop = useRef(false)
  const opts = useQuery({ queryKey: ['config-ai-options', env], queryFn: () => api<Options>('/studio/ai/options'), staleTime: 30_000 })
  const o = opts.data
  const [measure, setMeasure] = useState(false)
  const [use, setUse] = useState<TokenUse | null>(null)                 // tokens of the last generation; back to nothing when the next one starts
  // Which database: the metadata table existing configs are read from and a saved draft is inserted into. Always one of the current environment's.
  const [conn, setConn] = useState('')
  const dbs = useQuery({ queryKey: ['config-ai-dbs', env], queryFn: () => api<{ env: string; connections: { name: string; label?: string; schema?: string; table?: string; is_primary?: boolean }[] }>('/metadata/metadata-connections'), staleTime: 300_000 })
  const dbList = dbs.data?.connections || []
  useEffect(() => { if (dbList.length && !dbList.some((c) => c.name === conn)) setConn((dbList.find((c) => c.is_primary) || dbList[0]).name) }, [dbList, conn])
  const db = dbList.find((c) => c.name === conn)
  const inv = useQuery({ queryKey: ['config-ai-inventory', env, fw, measure, conn], queryFn: () => api<Inventory>(`/studio/ai/inventory?framework=${fw}${measure ? '&measure=true' : ''}${conn ? `&connection=${encodeURIComponent(conn)}` : ''}`),
    staleTime: 300_000, retry: false })
  const dbTable = db?.table ? `${db.schema ? db.schema + '.' : ''}${db.table}` : inv.data?.table || 'the metadata table'
  const taken = useMemo(() => new Set((list?.items || []).map((i) => identKey(i))), [list])
  const nTargets = useMemo(() => countTargets(targetsText), [targetsText])
  const overTargets = !!o && nTargets > o.max_targets
  const overSamples = !!o && samples.length > o.max_samples
  const otherFw = samples.filter((s) => s.framework !== fw).length
  const body = (extra: Record<string, unknown> = {}) => ({
    kind, framework: fw, samples: samples.map((s) => ({ workflow_nm: s.workflow_nm, mapping_nm: s.mapping_nm, job_nm: s.job_nm, connection: s.connection || null })),
    pasted, instructions, targets_text: kind === 'config' ? targetsText : '', several: kind === 'config' && several, examples: kind === 'config' ? '' : examples, connection: conn || undefined, ...extra })
  const sig = JSON.stringify(body())
  useEffect(() => { setPreview(null) }, [sig])

  const runPreview = async () => {
    setPreviewing(true)
    try { setPreview(await api<Preview>('/studio/ai/preview', { body: body() })) } catch (e) { toast.error(errText(e)) } finally { setPreviewing(false) }
  }
  const fail = (e: unknown) => {
    const d = e instanceof ApiError ? (e.detail as { connect?: { text: string; href: string } } | undefined) : undefined
    setProblem({ text: errText(e), connect: d && typeof d === 'object' ? d.connect : undefined })
  }

  // every draft is checked the way the form checks it: after the form's own defaults and derivations
  const lintAll = async (ds: ReviewDraft[]): Promise<ReviewDraft[]> => {
    const live = ds.filter((d) => d.ok && d.cfg)
    if (!live.length) return flagDuplicates(ds, taken)
    try {
      const r = await api<{ results: LintResult[] }>('/studio/lint', { body: { items: live.map((d) => ({ config: d.cfg, framework: d.fw, row: { ...d.ident } })) } })
      const by = new Map(live.map((d, i) => [d.id, r.results[i]]))
      return flagDuplicates(ds.map((d) => (by.has(d.id) ? { ...d, lint: by.get(d.id) } : d)), taken)
    } catch { return flagDuplicates(ds, taken) }
  }

  const generate = async () => {
    if (!reg) return
    setBusy(true); setProblem(null); stop.current = false
    setDrafts([]); setStatements([]); setEdits([]); setRefused([]); setScript(''); setMeta(null); setUse(null)
    let used: TokenUse | null = null
    const fwReg = reg.frameworks[fw]
    try {
      if (kind !== 'config') {
        const r = await api<GenResponse>('/studio/ai/generate', { body: body() })
        used = addUse(used, r); setUse(used)
        setStatements(r.statements || []); setRefused(r.refused || []); setEdits(((r as any).edits || []) as AiEdit[])
        setScript(reviewScript(kind, r.statements || [], { env: r.env, table: r.table, engine: r.engine_label }))
        setMeta({ engine: r.engine_label, notes: r.notes, batches: r.batches, partial: r.partial, leftOut: r.left_out, table: r.table })
        return
      }
      // several targets: a few per request, so progress shows and what was generated is kept if a later batch fails
      const targets = targetList(targetsText)
      const groups = targets.length ? chunk(targets, o?.batch_size || 4) : [null]
      let all: ReviewDraft[] = []
      const m = { engine: '', notes: [] as string[], batches: [] as Batch[], partial: false, leftOut: [] as string[] }
      setProgress({ done: 0, of: groups.length })
      for (const [gi, grp] of groups.entries()) {
        if (stop.current) { m.partial = true; m.notes.push('Stopped by you: the remaining targets were not generated.'); break }
        try {
          const r = await api<GenResponse>('/studio/ai/generate', { body: body(grp ? { targets: grp, targets_text: '' } : {}) })
          used = addUse(used, r); setUse(used)
          m.engine = r.engine_label; m.notes.push(...r.notes); m.leftOut = r.left_out; m.partial = m.partial || r.partial
          m.batches.push(...r.batches.map((b) => ({ ...b, index: gi + 1, of: groups.length })))
          all = [...all, ...(r.drafts || []).map((d, i) => mergeDraft(fwReg, reg, fw, d, `g${gi}-${i}-${Date.now()}`))]
        } catch (e) {
          if (gi === 0) throw e
          m.partial = true
          m.batches.push({ index: gi + 1, of: groups.length, targets: (grp || []).map((t) => t.name), ok: false, error: errText(e) })
          all = [...all, ...groups.slice(gi).flatMap((g, k) => (g || []).map((t, i) => mergeDraft(fwReg, reg, fw, { name: t.name, ok: false, config: null, error: `Not generated: ${errText(e)}` }, `f${gi + k}-${i}`)))]
          break
        }
        setProgress({ done: gi + 1, of: groups.length })
        setDrafts(flagDuplicates(all, taken)); setMeta({ ...m })
      }
      setMeta({ ...m })
      setDrafts(await lintAll(all))
    } catch (e) { fail(e) } finally { setBusy(false); setProgress(null) }
  }

  const patch = (id: string, p: Partial<ReviewDraft>) => setDrafts((ds) => flagDuplicates(ds.map((d) => (d.id === id ? { ...d, ...p } : d)), taken))
  const formRow = drafts.find((d) => d.id === formId) || null
  const formValue = useMemo<FormValue | null>(() => (formRow ? { cfg: formRow.cfg, ident: formRow.ident, pins: new Set(formRow.pins) } : null), [formRow])
  const applyForm = async (v: FormValue) => {
    if (!formRow) return
    const next = drafts.map((d) => (d.id === formRow.id ? { ...d, cfg: v.cfg, ident: v.ident as Identity, pins: [...v.pins], lint: null } : d))
    setDrafts(await lintAll(next))
  }
  const toEditor = (d: ReviewDraft) => {
    stashForEditor({ fw: d.fw, name: d.name, engine: meta?.engine || 'AI', cfg: d.cfg, ident: d.ident, pins: d.pins, ai: d.ai, unsure: d.unsure, dropped: d.dropped, notes: d.notes, assumptions: d.assumptions })
    nav(`/configs/${d.fw}/new?ai=1`)
  }
  const valid = savable(drafts)
  // one config at a time through the normal save endpoint (its role check, lint gate and audit), with a result for every draft
  const saveAll = async () => {
    setConfirmSave(false); setSaving(true)
    let ok = 0, bad = 0
    for (const d of valid) {
      try {
        const r = await api<{ applied: boolean; results: { ok: boolean; error?: string; lint?: LintResult }[] }>('/studio/configs/bulk', {
          body: { op: 'create', items: [{ ...d.ident, config: d.cfg, framework: d.fw, connection: conn || undefined }], dry_run: false, atomic: true, connection: conn || undefined } })
        const res = r.results[0]
        if (r.applied && res.ok) { ok++; patch(d.id, { status: 'saved', saveError: undefined }) }
        else { bad++; patch(d.id, { status: 'failed', saveError: res.error || 'Not saved', lint: res.lint || d.lint }) }
      } catch (e) { bad++; patch(d.id, { status: 'failed', saveError: errText(e) }) }
    }
    setSaving(false)
    void qc.invalidateQueries({ queryKey: ['studio-configs'] })
    if (bad) toast.warning(`${ok} saved, ${bad} not saved`, { description: 'Each row says why.' })
    else toast.success(`${ok} config${ok === 1 ? '' : 's'} created`)
  }
  const addPaste = (name: string, text: string) => { if (text.trim()) setPasted((p) => [...p, { name: name.slice(0, 200), text: text.slice(0, 400_000) }].slice(0, 20)) }
  const onFiles = async (files: FileList | null) => {
    for (const f of Array.from(files || []).slice(0, 10)) {
      if (f.size > 2_000_000) { toast.error(`${f.name} is larger than 2 MB`); continue }
      addPaste(f.name, await f.text())
    }
    if (fileRef.current) fileRef.current.value = ''
  }
  const copy = KIND_COPY[kind]
  const canCreate = can('create', env)
  const hasResult = drafts.length > 0 || statements.length > 0 || refused.length > 0 || edits.length > 0
  // an edit is applied through Bulk update's own call: the same checks, optimistic lock and audit entry as a change made by hand
  const applyEdit = async (i: number) => {
    const e = edits[i]
    setApplying(i)
    try {
      const r = await api<{ results: { ok: boolean; applied?: boolean; error?: string }[]; summary: { applied: number } }>('/studio/configs/patch', { body: { keys: [e.key], ops: e.ops, dry_run: false } })
      const done = r.summary?.applied === 1
      setEdits((all) => all.map((x, j) => (j === i ? { ...x, applied: done, error: done ? null : (r.results?.[0]?.error || 'The change was not applied.') , ok: done ? x.ok : false } : x)))
      if (done) { toast.success(`${e.target} updated`); qc.invalidateQueries({ queryKey: ['configs'] }) } else toast.error(r.results?.[0]?.error || 'The change was not applied')
    } catch (err) { toast.error(errText(err)) } finally { setApplying(null) }
  }
  const ready = !!o && (o.ok || o.demo)
  const blocked = !ready ? (o?.reason || 'Checking the AI engine') : overSamples ? `Choose at most ${o!.max_samples} samples` : overTargets ? `At most ${o!.max_targets} configs per request`
    : kind !== 'config' && !samples.length ? 'Choose the configs to write statements for' : kind === 'config' && !instructions.trim() && !nTargets && !samples.length && !pasted.length ? 'Describe what you need, or choose a sample' : ''

  return (
    <div className="pb-10">
      <PageHeader title="Generate with AI" description="Sample configs and your requirements go to the AI engine you chose. What comes back is a draft: you review and edit it before anything is saved or handed over." />
      <AiEngineInline className="mb-4 rounded-xl border border-line bg-surface px-3 py-2" />
      <div className="mb-4 flex flex-wrap items-center gap-3">
        <Segmented ariaLabel="What to generate" value={kind} onChange={(k) => { setKind(k); setProblem(null) }} options={[{ value: 'config', label: 'New configs' }, { value: 'update', label: 'Update configs' }, { value: 'delete', label: 'Delete configs' }]} />
        {kind === 'config' && <Segmented ariaLabel="Framework" value={fw} onChange={setFw} options={[{ value: 'eh', label: 'EH' }, { value: 's3', label: 'Files export (ORA2S3)' }]} />}
        <span className="text-[12.5px] text-ink-3">{copy.what}</span>
      </div>

      <div className="mb-4 flex flex-wrap items-center gap-x-3 gap-y-2 rounded-xl border border-line bg-surface px-4 py-3 text-[13px] text-ink-2" data-testid="ai-database">
        <Database className="h-4 w-4 shrink-0 text-brand-700" aria-hidden />
        <label htmlFor="ai-db" className="font-semibold text-ink">Database</label>
        <Badge tone={env === 'PROD' ? 'bad' : env === 'QA' ? 'warn' : 'ok'} dot>{env}</Badge>
        {dbList.length > 1
          // the same picker as "Save to metadata DB" in the form: name and label, a fixed width (the control's own wrapper is full width)
          ? <div className="w-full sm:w-96"><Select id="ai-db" aria-label="Metadata database to read from and save to" value={conn} onChange={(e) => { setConn(e.target.value); setMeasure(false) }}>
            {dbList.map((c) => <option key={c.name} value={c.name}>{c.label && c.label !== c.name ? `${c.name} - ${c.label}` : c.name}</option>)}</Select></div>
          : <span id="ai-db" className="font-mono text-[12.5px] text-ink">{db ? (db.label && db.label !== db.name ? `${db.name} - ${db.label}` : db.name) : 'default connection'}</span>}
        <span className="min-w-[240px] flex-1">Existing configs, table columns and keys are <b className="text-ink">read from</b> <span className="font-mono text-[12.5px]">{dbTable}</span> on this connection.
          {' '}{kind === 'config' ? <>A draft you save is <b className="text-ink">inserted into</b> the same table, only when you press Save.</> : <>Statements are written for the same table and are never run from this page.</>}
          {' '}To use another environment, switch it in the header.{drafts.length > 0 && dbList.length > 1 ? ' The drafts below were generated before any change you make here; they are saved to the database chosen now.' : ''}</span>
      </div>
      <div className="grid gap-5 xl:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
        <Card>
          <CardHeader icon={<FilePlus2 className="h-4 w-4" />} title={kind === 'config' ? '1. Samples' : '1. Configs to change'} description={copy.samples}
            action={<Button size="sm" onClick={() => setPicking(true)} data-testid="ai-pick-samples">Choose configs{samples.length ? ` (${samples.length})` : ''}</Button>} />
          <div className="space-y-3 px-5 pb-5">
            {samples.length > 0 && (
              <ul className="space-y-1.5" data-testid="ai-samples">
                {samples.map((s) => (
                  <li key={`${s.workflow_nm}|${s.mapping_nm}|${s.job_nm}`} className="flex items-center gap-2 rounded-lg border border-line px-3 py-1.5 text-[12.5px]">
                    <span className="min-w-0 flex-1"><span className="block truncate font-mono font-semibold">{s.mapping_nm}</span><span className="block truncate text-[12px] text-ink-3">{s.job_nm}</span></span>
                    <Badge tone={s.framework === 'eh' ? 'brand' : 'info'}>{s.framework === 'eh' ? 'EH' : 'Files export'}</Badge>
                    {s.load_type && <Badge tone="neutral">{s.load_type === 'M' ? 'History' : 'Incremental'}</Badge>}
                    <button type="button" aria-label={`Remove ${s.mapping_nm}`} className="cursor-pointer text-ink-3 hover:text-bad" onClick={() => setSamples(samples.filter((x) => x !== s))}><X className="h-3.5 w-3.5" /></button>
                  </li>))}
              </ul>)}
            {overSamples && <p className="text-[12.5px] font-medium text-warn">Choose at most {o!.max_samples} samples.</p>}
            {kind === 'config' && otherFw > 0 && <p className="flex items-start gap-1.5 text-[12.5px] font-medium text-warn" data-testid="ai-fw-mismatch"><AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden />
              {otherFw} of the samples {otherFw === 1 ? 'is' : 'are'} not {fw === 'eh' ? 'EH' : 'Files export'} configs. They teach the wrong shape: remove them, or change the framework above.</p>}
            {kind === 'config' && inv.data && inv.data.configs > 0 && <div className="rounded-xl bg-sunken/60 p-3 text-[12.5px] text-ink-2" data-testid="ai-inventory">
              <p><b className="text-ink">Learned from {inv.data.configs} existing {fw === 'eh' ? 'EH' : 'export'} configs</b> for {inv.data.tables} tables in {inv.data.env} (read-only, nothing stored).
                {' '}{inv.data.kinds.map((k) => `${k.kind}: ${k.settled_keys} of ${k.keys} keys settled`).join(' · ')}.
                {' '}{inv.data.code?.uploaded ? `Framework code: ${inv.data.code.uploaded.file || 'uploaded'}, ${inv.data.code.uploaded.uploaded_at.slice(0, 10)}.` : 'No framework code uploaded yet (an admin adds it under Admin, Field registry, Scan).'}</p>
              {inv.data.measured ? <p className="mt-1" data-testid="ai-inventory-measured"><b className="text-ink">Measured: {inv.data.measured.accuracy_pct ?? 'n/a'}% of {inv.data.measured.keys} keys identical</b> when each of the {inv.data.measured.configs} configs is rebuilt from the others
                ({inv.data.measured.wrong} wrong, {inv.data.measured.left_open} left open for the model). Table keys such as DQ SQL and select list: {inv.data.measured.table_keys_pct ?? 'n/a'}% of {inv.data.measured.table_keys}.
                {inv.data.measured.hardest.length > 0 && <> Hardest: <span className="font-mono text-[12px]">{inv.data.measured.hardest.slice(0, 6).map((h) => `${h.path} (${h.missed}/${h.of})`).join(', ')}</span>.</>}</p>
                : <Button size="sm" variant="ghost" className="mt-1" loading={inv.isFetching && measure} onClick={() => setMeasure(true)} data-testid="ai-inventory-measure">Measure accuracy on existing configs</Button>}
            </div>}
            {kind === 'config' && <>
              <Field label="Paste a sample (optional)" hint="A config as JSON, several configs as a JSON list, or any text that shows what you want. Passwords and keys are removed before anything is sent.">
                <Textarea value={pasteText} onChange={(e) => setPasteText(e.target.value)} rows={4} className="font-mono text-[12.5px]" placeholder='{"load": {"type": "A"}, "target": {"schema": "CHARTER", "table": "ACCOUNT"}}' data-testid="ai-paste" />
              </Field>
              <div className="flex flex-wrap gap-2">
                <Button size="sm" disabled={!pasteText.trim()} onClick={() => { addPaste(`pasted sample ${pasted.length + 1}`, pasteText); setPasteText('') }} data-testid="ai-paste-add">Add pasted sample</Button>
                <Button size="sm" icon={<FileUp className="h-3.5 w-3.5" />} onClick={() => fileRef.current?.click()}>Upload sample files</Button>
                <input ref={fileRef} type="file" multiple accept=".json,.txt,.sql,.csv,.yaml,.yml" className="hidden" onChange={(e) => void onFiles(e.target.files)} data-testid="ai-files" />
              </div>
              {pasted.length > 0 && <ul className="space-y-1.5">{pasted.map((p, i) => (
                <li key={i} className="flex items-center gap-2 rounded-lg border border-dashed border-line px-3 py-1.5 text-[12.5px]"><span className="min-w-0 flex-1 truncate font-medium">{p.name}</span><span className="tabular text-ink-3">{fmtChars(p.text.length)}</span>
                  <button type="button" aria-label={`Remove ${p.name}`} className="cursor-pointer text-ink-3 hover:text-bad" onClick={() => setPasted(pasted.filter((_, j) => j !== i))}><X className="h-3.5 w-3.5" /></button></li>))}</ul>}
            </>}
            {kind !== 'config' && <Field label="Example statements (optional)" hint="Statements in the style you want. They are data for the style only.">
              <Textarea value={examples} onChange={(e) => setExamples(e.target.value)} rows={4} className="font-mono text-[12.5px]" data-testid="ai-examples" /></Field>}
          </div>
        </Card>

        <Card>
          <CardHeader icon={<Pencil className="h-4 w-4" />} title="2. Requirements" description={copy.ask} />
          <div className="space-y-3 px-5 pb-5">
            <Field label="Instructions" htmlFor="ai-instructions"><Textarea id="ai-instructions" value={instructions} onChange={(e) => setInstructions(e.target.value)} rows={6} data-testid="ai-instructions"
              placeholder={kind === 'config' ? 'Table CHARTER.BILLING, daily incremental load, partition by SNAPSHOT_DT, alerts to dq-team@cox.com' : kind === 'update' ? 'Set email.to to dq-team@cox.com and turn abort_on_error on' : 'Delete the jobs retired with the March release'} /></Field>
            {kind === 'config' && <>
              <Field label="Several configs: one target per line (optional)" htmlFor="ai-targets" hint={`A list or a pasted table: the name first, then its details (load type, schedule, keys). Up to ${o?.max_targets ?? 25} per request, generated ${o?.batch_size ?? 4} at a time.`}>
                <Textarea id="ai-targets" value={targetsText} onChange={(e) => setTargetsText(e.target.value)} rows={5} className="font-mono text-[12.5px]" placeholder={'CHARTER.BILLING, A, daily\nCHARTER.USAGE, M, monthly\nCHARTER.ORDERS'} data-testid="ai-targets" /></Field>
              <div className="flex flex-wrap items-center gap-3 text-[12.5px]">
                {nTargets > 0 ? <span className={cn('font-medium', overTargets ? 'text-warn' : 'text-ink-2')} data-testid="ai-target-count">{nTargets} target{nTargets === 1 ? '' : 's'}: one draft each{overTargets ? `. At most ${o!.max_targets} per request.` : ''}</span>
                  : <Switch checked={several} onChange={setSeveral} label="My instructions describe several configs" />}
              </div>
            </>}
            <div className="rounded-xl border border-line bg-sunken/60 p-3" data-testid="ai-preview">
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-[13px] font-semibold text-ink">What will be sent</span>
                <Button size="sm" variant="ghost" icon={<Eye className="h-3.5 w-3.5" />} loading={previewing} onClick={runPreview} data-testid="ai-preview-run">{preview ? 'Refresh' : 'Show'}</Button>
                {preview && <span className="ml-auto text-[12px] tabular text-ink-3">{fmtChars(preview.prompt_chars)} of {fmtChars(preview.budget_chars)} to {o?.demo ? 'the demo responder' : preview.engine_label}</span>}
              </div>
              {!preview && <p className="mt-1 text-[12.5px] text-ink-3">The field registry rules, the samples by name with their size, and your instructions. Passwords, tokens and keys are never sent.</p>}
              {preview && <>
                <ul className="mt-2 list-disc space-y-0.5 pl-5 text-[12.5px] text-ink-2">{preview.sends.map((s) => <li key={s}>{s}</li>)}</ul>
                {preview.samples.length > 0 && <ul className="mt-2 space-y-1" data-testid="ai-preview-samples">{preview.samples.map((s, i) => (
                  <li key={i} className={cn('flex flex-wrap items-center gap-2 rounded-lg px-2 py-1 text-[12.5px]', s.sent ? 'bg-surface' : 'bg-warn/10 text-warn')}>
                    {s.sent ? <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-ok" aria-hidden /> : <AlertTriangle className="h-3.5 w-3.5 shrink-0" aria-hidden />}
                    <span className="min-w-0 flex-1 truncate font-mono">{s.name}</span><span className="tabular text-ink-3">{fmtChars(s.chars)}</span>
                    {kind === 'config' && s.kind === 'config' && s.framework && s.framework !== fw && <Badge tone="warn">other framework</Badge>}
                    {!!s.removed_keys && <Badge tone="info">{s.removed_keys} credential key{s.removed_keys === 1 ? '' : 's'} removed</Badge>}
                    {!!s.redactions && <Badge tone="info">{s.redactions} value{s.redactions === 1 ? '' : 's'} redacted</Badge>}
                    {!s.sent && <span className="w-full text-[12px]">Left out: {s.why}</span>}
                  </li>))}</ul>}
                {preview.missing.length > 0 && <p className="mt-2 text-[12.5px] text-warn">No longer found, so not sent: {preview.missing.join(', ')}</p>}
                {kind === 'config' && preview.targets.length > 0 && <p className="mt-2 text-[12.5px] text-ink-2">{preview.targets.length} targets in {preview.batches} request{preview.batches === 1 ? '' : 's'}.</p>}
                {preview.table && <p className="mt-2 text-[12.5px] text-ink-2">Statements may touch only <span className="font-mono">{preview.table}</span>.</p>}
              </>}
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <Button variant="primary" icon={<Sparkles className="h-4 w-4" />} loading={busy} disabled={!!blocked || busy} title={blocked || undefined} onClick={generate} data-testid="ai-generate">
                {hasResult ? 'Regenerate' : 'Generate'}{o ? ` with ${o.demo ? 'the demo responder' : o.engine_label}` : ''}</Button>
              {busy && progress && progress.of > 1 && <><span className="text-[12.5px] font-medium text-ink-2" role="status" data-testid="ai-progress">Request {Math.min(progress.done + 1, progress.of)} of {progress.of}; {drafts.length} draft{drafts.length === 1 ? '' : 's'} so far</span>
                <Button size="sm" variant="ghost" onClick={() => { stop.current = true }}>Stop after this request</Button></>}
              {hasResult && !busy && <Button variant="ghost" icon={<Trash2 className="h-4 w-4" />} onClick={() => { setDrafts([]); setStatements([]); setRefused([]); setScript(''); setMeta(null); setProblem(null); setUse(null) }} data-testid="ai-discard-all">Discard all</Button>}
              {blocked && !busy && <span className="text-[12.5px] text-ink-3">{blocked}</span>}
            </div>
            {problem && <div role="alert" className="flex flex-wrap items-center gap-2 rounded-xl border border-bad/30 bg-bad/[0.06] px-3 py-2 text-[13px] text-bad" data-testid="ai-problem">
              <XCircle className="h-4 w-4 shrink-0" aria-hidden /><span className="min-w-0 flex-1">{problem.text}</span>
              {problem.connect && <Button size="sm" onClick={() => nav(problem.connect!.href)}>{problem.connect.text}</Button>}</div>}
          </div>
        </Card>
      </div>

      {meta && (meta.partial || meta.notes.length > 0 || meta.leftOut.length > 0) && (
        <div className={cn('mt-5 rounded-xl border px-4 py-3 text-[13px]', meta.partial ? 'border-warn/40 bg-warn/[0.07]' : 'border-line bg-surface')} data-testid="ai-notes">
          {meta.partial && <p className="font-semibold text-warn">Part of this request did not finish. What was generated is kept below.</p>}
          {meta.batches.filter((b) => !b.ok).map((b) => <p key={b.index} className="text-warn">Request {b.index} of {b.of}{b.targets.length ? ` (${b.targets.join(', ')})` : ''}: {b.error}</p>)}
          {meta.leftOut.length > 0 && <p className="text-warn">Samples left out because they did not fit: {meta.leftOut.join(', ')}</p>}
          {meta.notes.length > 0 && <ul className="mt-1 list-disc space-y-0.5 pl-5 text-ink-2">{[...new Set(meta.notes)].slice(0, 12).map((n) => <li key={n}>{n}</li>)}</ul>}
        </div>)}

      {use && use.calls > 0 && (
        <div className="mt-5 flex flex-wrap items-center gap-x-4 gap-y-1 rounded-xl border border-line bg-surface px-4 py-3 text-[13px] text-ink-2" data-testid="ai-token-use" role="status">
          <span className="font-semibold text-ink">This generation used {use.estimated ? 'about ' : ''}{use.total.toLocaleString()} tokens</span>
          <span>Sent {use.input.toLocaleString()}</span>
          {use.cached > 0 && <span title="Read again from the engine's cache; it counts at a small fraction">Re-read from cache {use.cached.toLocaleString()}</span>}
          <span>Received {use.output.toLocaleString()}</span>
          <span>{use.calls} request{use.calls === 1 ? '' : 's'} to {use.engine || 'the engine'}{use.model ? ` (${use.model})` : ''}</span>
          {!!use.ms && <span>{(use.ms / 1000).toFixed(1)} s</span>}
          <span className="basis-full text-[12px] text-ink-3">{use.estimated ? 'Kiro does not report token counts, so this is an estimate from the size of what was sent and received (about four characters a token). ' : ''}The count starts again at zero with each generation.</span>
        </div>)}
      {drafts.length > 0 && (
        <Card className="mt-5" data-testid="ai-drafts">
          <CardHeader icon={<Sparkles className="h-4 w-4" />} title={`${drafts.length} draft${drafts.length === 1 ? '' : 's'} from ${meta?.engine || 'the AI engine'}`}
            description="Nothing is saved yet. Open a draft in the form to edit it, accept or discard each one, then save the ones that pass their checks."
            action={<Button variant="primary" icon={<Save className="h-4 w-4" />} disabled={!valid.length || !canCreate || saving} loading={saving} onClick={() => setConfirmSave(true)}
              title={!canCreate ? `Your role in ${env} cannot create configs` : !valid.length ? 'No draft passes its checks yet' : undefined} data-testid="ai-save-all">Save all valid ({valid.length})</Button>} />
          <ul className="divide-y divide-line">
            {drafts.map((d) => {
              const why = notSavable(d)
              const mc = d.ok ? markCounts(d) : { ai: 0, unsure: 0 }
              const open = openId === d.id
              return (
                <li key={d.id} className={cn('px-5 py-3', d.status === 'discarded' && 'opacity-60')} data-testid={`ai-draft-${d.name}`}>
                  <div className="flex flex-wrap items-center gap-2">
                    <div className="min-w-[200px] flex-1">
                      <div className="flex flex-wrap items-center gap-2"><span className="font-semibold text-ink">{d.name}</span>
                        {d.status === 'saved' && <Badge tone="ok" dot>Saved</Badge>}{d.status === 'accepted' && <Badge tone="brand" dot>Accepted</Badge>}{d.status === 'discarded' && <Badge tone="neutral">Discarded</Badge>}
                        {!d.ok && <Badge tone="bad" dot>Not generated</Badge>}{d.status === 'failed' && d.ok && <Badge tone="bad" dot>Not saved</Badge>}
                        {d.duplicate && <Badge tone="warn" dot>Name already used</Badge>}</div>
                      {d.ok && <div className="truncate font-mono text-[12px] text-ink-3">{d.ident.mapping_nm || 'names not filled yet'}{d.ident.job_nm ? ` / ${d.ident.job_nm}` : ''}</div>}
                      {(d.saveError || (!d.ok && d.error) || d.duplicate) && <p className="mt-0.5 text-[12.5px] text-bad">{d.saveError || (!d.ok ? d.error : d.duplicate)}</p>}
                    </div>
                    {d.ok && <>
                      {!d.lint ? <Badge tone="neutral">Checking</Badge> : d.lint.counts.error ? <Badge tone="bad" dot>{d.lint.counts.error} error{d.lint.counts.error === 1 ? '' : 's'}</Badge>
                        : d.lint.counts.warning ? <Badge tone="warn" dot>{d.lint.counts.warning} warning{d.lint.counts.warning === 1 ? '' : 's'}</Badge> : <Badge tone="ok" dot>Checks pass</Badge>}
                      {d.confidence && <span data-testid={`ai-confidence-${d.name}`} title={`${d.confidence.backed} of ${d.confidence.keys} keys follow ${d.confidence.from_configs} existing configs${d.confidence.same_table ? ` and ${d.confidence.same_table}` : ''}. It measures how far existing configs back the draft, not whether it is right.`}>
                        <Badge tone={d.confidence.level === 'high' ? 'ok' : d.confidence.level === 'medium' ? 'warn' : 'bad'} dot>Confidence {d.confidence.pct}%</Badge></span>}
                      <Badge tone={mc.unsure ? 'warn' : 'neutral'}>{mc.unsure} unsure</Badge>
                      <Badge tone="brand">{mc.ai} set by AI</Badge>
                      {d.dropped.length > 0 && <Badge tone="info">{d.dropped.length} key{d.dropped.length === 1 ? '' : 's'} dropped</Badge>}
                    </>}
                    <div className="flex flex-wrap gap-1">
                      <Button size="sm" variant="ghost" onClick={() => setOpenId(open ? null : d.id)} aria-expanded={open}>{open ? 'Hide details' : 'Details'}</Button>
                      {d.ok && d.status !== 'saved' && <>
                        <Button size="sm" icon={<Pencil className="h-3.5 w-3.5" />} onClick={() => setFormId(d.id)} data-testid={`ai-edit-${d.name}`}>Open in the form</Button>
                        <Button size="sm" variant="ghost" onClick={() => toEditor(d)}>Full editor</Button>
                        {d.status === 'discarded' ? <Button size="sm" variant="ghost" icon={<Undo2 className="h-3.5 w-3.5" />} onClick={() => patch(d.id, { status: 'review' })}>Restore</Button>
                          : <>{d.status !== 'accepted' && <Button size="sm" variant="ghost" icon={<CheckCircle2 className="h-3.5 w-3.5" />} disabled={!!why} title={why || undefined} onClick={() => patch(d.id, { status: 'accepted' })}>Accept</Button>}
                            <Button size="sm" variant="ghost" icon={<Trash2 className="h-3.5 w-3.5" />} onClick={() => patch(d.id, { status: 'discarded' })} data-testid={`ai-discard-${d.name}`}>Discard</Button></>}
                      </>}
                    </div>
                  </div>
                  {open && (
                    <div className="mt-2 grid gap-3 rounded-xl bg-sunken/60 p-3 text-[12.5px] md:grid-cols-2">
                      <div>
                        {d.confidence && <div className="mb-2" data-testid="ai-confidence-detail">
                          <p className="font-semibold text-ink-2">Confidence {d.confidence.pct}% ({d.confidence.level})</p>
                          <div className="mt-1 h-1.5 w-full max-w-xs overflow-hidden rounded-full bg-line" role="img" aria-label={`Confidence ${d.confidence.pct} percent`}>
                            <div className={cn('h-full rounded-full', d.confidence.level === 'high' ? 'bg-ok' : d.confidence.level === 'medium' ? 'bg-warn' : 'bg-bad')} style={{ width: `${d.confidence.pct}%` }} /></div>
                          <p className="mt-1 text-ink-3">{d.confidence.backed} of {d.confidence.keys} keys follow {d.confidence.from_configs} existing configs{d.confidence.same_table ? ` and ${d.confidence.same_table} (same table)` : ''}. The figure says how far existing configs back the draft; you still review it.</p>
                          {d.confidence.differs.length > 0 && <p className="mt-1 text-warn">Differs from existing configs: <span className="font-mono text-[12px]">{d.confidence.differs.join('; ')}</span></p>}
                          {d.confidence.check.length > 0 && <p className="mt-1 text-ink-2">Written by the model, check first: <span className="font-mono text-[12px]">{d.confidence.check.join(', ')}</span></p>}
                        </div>}
                        {d.notes.length > 0 && <><p className="font-semibold text-ink-2">Notes</p><ul className="mb-2 list-disc pl-5 text-ink-2">{d.notes.map((n, i) => <li key={i}>{n}</li>)}</ul></>}
                        {d.assumptions.length > 0 && <><p className="font-semibold text-ink-2">Assumptions</p><ul className="mb-2 list-disc pl-5 text-ink-2">{d.assumptions.map((n, i) => <li key={i}>{n}</li>)}</ul></>}
                        {d.unsure.length > 0 && <><p className="font-semibold text-warn">The AI was not sure about</p><p className="mb-2 font-mono text-[12px] text-ink-2">{d.unsure.join(', ')}</p></>}
                        {why && d.ok && d.status !== 'saved' && <p className="text-ink-3">Not in Save all valid: {why}.</p>}
                      </div>
                      <div>
                        {d.dropped.length > 0 && <><p className="font-semibold text-ink-2">Removed from the model's answer</p><ul className="mb-2 space-y-0.5">{d.dropped.map((x, i) => <li key={i}><span className="font-mono text-[12px]">{x.path}</span>: {x.why}</li>)}</ul></>}
                        {d.lint && d.lint.issues.filter((i) => i.severity !== 'info').slice(0, 8).map((i, n) => <p key={n} className={i.severity === 'error' ? 'text-bad' : 'text-warn'}><span className="font-mono text-[12px]">{i.path || 'config'}</span>: {i.message}</p>)}
                      </div>
                    </div>)}
                </li>)
            })}
          </ul>
        </Card>)}

      {edits.length > 0 && (
        <Card className="mt-5" data-testid="ai-edits">
          <CardHeader title={`${edits.filter((e) => e.ok).length} change${edits.filter((e) => e.ok).length === 1 ? '' : 's'} inside configs, ready to apply`}
            description="Each was tried on the config as it is stored, so nothing you did not ask for is touched. Nothing is saved until you press Apply." />
          <ul className="divide-y divide-line">
            {edits.map((e, i) => (
              <li key={i} className="space-y-2 px-5 py-3 text-[12.5px]">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-semibold text-ink">{e.target || `Change ${i + 1}`}</span>
                  {e.applied ? <Badge tone="ok"><CheckCircle2 className="h-3 w-3" aria-hidden />applied</Badge> : e.ok ? <Badge tone="brand">{e.changes.length} path{e.changes.length === 1 ? '' : 's'} would change</Badge> : <Badge tone="bad">not applied</Badge>}
                  {e.ok && !e.applied && <Button size="sm" variant="primary" className="ml-auto" loading={applying === i} disabled={applying !== null} onClick={() => applyEdit(i)} data-testid={`ai-edit-apply-${i}`}>Apply</Button>}
                </div>
                {e.why && <p className="text-ink-2">{e.why}</p>}
                {e.error && <p className="text-bad">{e.error}</p>}
                {e.changes.map((c) => (
                  <div key={c.path} className="grid gap-2 md:grid-cols-2">
                    <div><p className="mb-0.5 font-mono text-[12px] text-ink-3">{c.path} · now</p><pre className="mono max-h-48 overflow-auto whitespace-pre-wrap break-words rounded-lg bg-bad/[0.05] p-2 text-[12px]">{c.before === undefined ? '(not set)' : JSON.stringify(c.before, null, 1)}</pre></div>
                    <div><p className="mb-0.5 font-mono text-[12px] text-ink-3">{c.path} · after</p><pre className="mono max-h-48 overflow-auto whitespace-pre-wrap break-words rounded-lg bg-ok/[0.07] p-2 text-[12px]">{c.after === undefined ? '(removed)' : JSON.stringify(c.after, null, 1)}</pre></div>
                  </div>))}
              </li>))}
          </ul>
        </Card>)}
      {(statements.length > 0 || refused.length > 0) && (
        <div className="mt-5 grid gap-5 xl:grid-cols-[minmax(0,0.8fr)_minmax(0,1.2fr)]" data-testid="ai-statements">
          <Card>
            <CardHeader title={`${statements.length} statement${statements.length === 1 ? '' : 's'} passed the checks`} description={`Each one names its row by key and touches only ${meta?.table || 'the config table'}. Nothing has been executed.`} />
            <ul className="divide-y divide-line">
              {statements.map((s, i) => (
                <li key={i} className="px-5 py-2.5 text-[12.5px]"><div className="flex flex-wrap items-center gap-2"><span className="font-semibold text-ink">{s.target || `Statement ${i + 1}`}</span>
                  <Badge tone={s.row_count === 1 ? 'ok' : s.row_count == null ? 'neutral' : 'warn'}>{s.row_count == null ? 'rows not counted' : `${s.row_count} row${s.row_count === 1 ? ' matches' : 's match'} now`}</Badge></div>
                  {s.why && <p className="text-ink-2">{s.why}</p>}{s.count_note && <p className="text-ink-3">{s.count_note}</p>}</li>))}
            </ul>
            {refused.length > 0 && <div className="border-t border-line px-5 py-3" data-testid="ai-refused">
              <p className="mb-1 flex items-center gap-1.5 text-[13px] font-semibold text-bad"><XCircle className="h-4 w-4" aria-hidden />{refused.length} refused and left out of the script</p>
              <ul className="space-y-2">{refused.map((s, i) => <li key={i} className="text-[12.5px]"><pre className="mono whitespace-pre-wrap break-words rounded-lg bg-bad/[0.05] p-2 text-[12px]">{s.sql || '(no SQL)'}</pre>
                {s.problems.map((p, n) => <p key={n} className="text-bad">{p}</p>)}</li>)}</ul></div>}
          </Card>
          <Card className="flex flex-col">
            <CardHeader title="Script for review" description="Edit it here, then copy or download it. It is handed over the same way as a SQL studio script."
              action={<div className="flex gap-2"><Button size="sm" disabled={!statements.length} icon={<Copy className="h-3.5 w-3.5" />} onClick={async () => toast[(await copyText(script)) ? 'success' : 'error']('Copied script')}>Copy</Button>
                <Button size="sm" variant="primary" disabled={!statements.length} icon={<Download className="h-3.5 w-3.5" />} onClick={() => downloadText(`ai_${kind}_${statements.length}_${env}_${stamp()}.sql`, script)} data-testid="ai-download-sql">Download .sql</Button>
                <Button size="sm" variant="ghost" icon={<RefreshCcw className="h-3.5 w-3.5" />} onClick={() => setScript(reviewScript(kind, statements, { env, table: meta?.table, engine: meta?.engine || 'AI' }))}>Reset</Button></div>} />
            <div className="px-5 pb-5"><CodeEditor value={script} onChange={setScript} lang="sql" height="52vh" label="ai-sql-output" /></div>
          </Card>
        </div>)}

      <Drawer open={picking} onClose={() => setPicking(false)} title={kind === 'config' ? 'Choose sample configs' : 'Choose the configs to change'} width="max-w-5xl"
        description={`Configs you can read in ${env}. Up to ${o?.max_samples ?? 10}.`}>
        <ConfigPicker actionLabel="Use these" max={o?.max_samples ?? 10} initial={new Set()} hint="Search by workflow, mapping, job or table"
          onPick={(rows) => {
            setSamples(rows.map((r) => ({ workflow_nm: r.workflow_nm, mapping_nm: r.mapping_nm, job_nm: r.job_nm, connection: r.connection, framework: r.framework, load_type: r.load_type })))
            // every sample is of the other framework and nothing has been generated yet: follow the samples
            if (kind === 'config' && !drafts.length && rows.length && rows.every((r) => r.framework !== fw)) { setFw(rows[0].framework); toast.message(`Framework set to ${rows[0].framework === 'eh' ? 'EH' : 'Files export'} to match your samples`) }
            setPicking(false)
          }} />
      </Drawer>
      <ConfigFormDrawer open={!!formRow} onClose={() => setFormId(null)} fw={formRow?.fw || fw} value={formValue} onApply={(v) => void applyForm(v)} title={formRow ? `AI draft: ${formRow.name}` : undefined}
        marks={formRow ? { ai: formRow.ai, unsure: formRow.unsure } : undefined} />
      <ConfirmDialog open={confirmSave} tone="primary" title={`Create ${valid.length} config${valid.length === 1 ? '' : 's'} in ${env}?`} confirmLabel="Create them"
        body={`They are inserted into ${dbTable} (${env}, connection ${db?.name || 'default'}). Each draft is saved on its own through the normal save, with the same checks and audit as the form. A draft that fails stays in the list with the reason. Existing configs are never overwritten.`}
        onClose={() => setConfirmSave(false)} onConfirm={() => void saveAll()} />
    </div>
  )
}

export default AiGeneratePage
