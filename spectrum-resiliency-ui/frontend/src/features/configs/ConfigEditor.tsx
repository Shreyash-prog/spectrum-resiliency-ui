/* eslint-disable @typescript-eslint/no-explicit-any */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useBlocker, useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { useQueryClient } from '@tanstack/react-query'
import {
  Activity, BadgeCheck, BellRing, CalendarRange, ChartColumn, CheckCircle2, ChevronDown, CloudDownload, CloudUpload, Copy, Cpu, Database,
  Download, FileCheck, FileJson, FileText, FlaskConical, Fingerprint, FolderCog, Gauge, GitFork, History, Link2, Lock, LockKeyhole, OctagonX, PanelRightClose, PanelRightOpen,
  RotateCcw, RotateCw, Save, Settings2, ShieldCheck, Sparkles, Target, Trash2, TriangleAlert, Undo2, Workflow, XCircle,
} from 'lucide-react'
import { toast } from 'sonner'
import { api, store } from '@/lib/api'
import { useAuth } from '@/lib/auth'
import { envTone, useEnv } from '@/lib/env'
import { diffPaths, getPath, isEmpty, setPath, unsetPath } from '@/lib/paths'
import {
  applyDerivations, completeness, derivedValue, fieldApplies, IDENTITY_COLS, initialPins, isVisible, modeBlock,
  listPins, resolveDefault, seedConfig, type Field, type ListChange, type Fw, type FrameworkReg, type Identity, type Registry, type Section,
} from '@/lib/registry'
import { script, configText, type SqlKind } from '@/lib/sqlgen'
import { atMidnight, cn, copyText, downloadText, fmtDate, isMidnight, stamp, todayMidnight, tomorrowMidnight } from '@/lib/utils'
import { Badge, Button, Card, EmptyState, Field as FormField, Input, Segmented, Select, Skeleton, Switch, Tabs } from '@/components/ui/core'
import { CodeEditor, CompletenessBanner, JsonDiff } from '@/components/ui/extras'
import { ConfirmDialog } from '@/components/ui/overlay'
import { PageHeader } from '@/components/layout/Shell'
import { DqBuilder } from './DqBuilder'
import { TestRunDrawer } from './TestRun'
import { FieldInput, FieldLabel, ObjectListEditor, SelectListEditor } from './fields'
import { editHref, keyOf, parseKey, useConfigList, useRegistry, type FullConfig, type LintResult } from './hooks'
import { clearForEditor, fieldMark, isAiValue, takeForEditor, type EditorHandoff } from './aiGenerate'

type Ident = Identity
// new configs start on today's midnight: the framework treats START_TIME / END_TIME as day markers and an A-load needs START_TIME
const emptyIdent = (): Ident => ({ workflow_nm: '', mapping_nm: '', job_nm: '', subject_area: 'CHARTER', is_active: 'Y', start_time: todayMidnight(), end_time: tomorrowMidnight() })

const SECTION_ICONS: Record<string, typeof Settings2> = {
  'fingerprint': Fingerprint, 'calendar-range': CalendarRange, 'database': Database, 'target': Target,
  'triangle-alert': TriangleAlert, 'shield-check': ShieldCheck, 'bell-ring': BellRing, 'octagon-x': OctagonX,
  'cpu': Cpu, 'chart-column': ChartColumn, 'rotate-cw': RotateCw, 'folder-cog': FolderCog, 'activity': Activity,
  'gauge': Gauge, 'workflow': Workflow, 'cloud-download': CloudDownload, 'file-text': FileText,
  'lock-keyhole': LockKeyhole, 'file-check': FileCheck, 'cloud-upload': CloudUpload, 'git-fork': GitFork,
  'badge-check': BadgeCheck, 'trash-2': Trash2,
}

function SectionIcon({ name }: { name: string }) {
  const Cmp = SECTION_ICONS[name] || Settings2
  return <Cmp className="h-4 w-4" />
}

export function uniqueCopyNames(src: { workflow_nm: string; mapping_nm: string; job_nm: string }, taken: Set<string>) {
  for (let n = 1; n < 100; n++) {
    const suf = n === 1 ? '_copy' : `_copy${n}`
    const cand = { workflow_nm: src.workflow_nm + suf, mapping_nm: src.mapping_nm + suf, job_nm: src.job_nm + suf }
    if (!taken.has(`${cand.workflow_nm}|${cand.mapping_nm}|${cand.job_nm}`)) return cand
  }
  return { workflow_nm: src.workflow_nm + '_copy', mapping_nm: src.mapping_nm + '_copy', job_nm: src.job_nm + '_copy' }
}

export function ConfigEditorPage() {
  const { fw = 'eh' } = useParams() as { fw: Fw }
  const [sp] = useSearchParams()
  const nav = useNavigate()
  const qc = useQueryClient()
  const { env, metadataConnections } = useEnv()
  const { can } = useAuth()
  const { data: reg, isLoading: regLoading } = useRegistry()
  const { data: list } = useConfigList(fw)
  const isEdit = !!sp.get('w')
  const cloneKey = sp.get('clone')
  const presetId = sp.get('preset')
  const editKey = isEdit ? { workflow_nm: sp.get('w')!, mapping_nm: sp.get('m')!, job_nm: sp.get('j')!, connection: sp.get('c') || undefined } : null
  const fwReg: FrameworkReg | undefined = reg?.frameworks[fw]

  const [cfg, setCfg] = useState<any>(null)
  const [testing, setTesting] = useState(false)
  const [showPreview, setShowPreview] = useState(() => store.get('rs_preview') !== '0')
  const [ident, setIdent] = useState<Ident>(emptyIdent())
  const [pins, setPins] = useState<Set<string>>(new Set())
  const [derived, setDerived] = useState<Set<string>>(new Set())
  const [original, setOriginal] = useState<{ cfg: any; ident: Ident; lastUpd?: string; connection?: string; full?: FullConfig } | null>(null)
  const [loadErr, setLoadErr] = useState<string | null>(null)
  const [openAdv, setOpenAdv] = useState<Record<string, boolean>>({})
  const [allAdv, setAllAdv] = useState(false)
  const [jsonMode, setJsonMode] = useState(false)
  const [jsonText, setJsonText] = useState('')
  const [jsonErr, setJsonErr] = useState<string | null>(null)
  const [tab, setTab] = useState<'json' | 'sql' | 'checks' | 'changes'>('json')
  const [lint, setLint] = useState<LintResult | null>(null)
  const [saving, setSaving] = useState(false)
  const [targetConn, setTargetConn] = useState<string>('')
  const [sqlKind, setSqlKind] = useState<SqlKind>(isEdit ? 'update' : 'insert')
  const [draft, setDraft] = useState<{ cfg: any; ident: Ident; at: number } | null>(null)
  const [confirmLeave, setConfirmLeave] = useState(false)
  const [attempted, setAttempted] = useState(false)
  // an AI draft handed over from Generate with AI: it fills the form like any draft; these are only the marks and the notes
  const [aiDraft, setAiDraft] = useState<EditorHandoff | null>(null)
  const savedRef = useRef(false)
  const readOnly = isEdit ? !can('update', env) : !can('create', env)

  // ---------------------------------------------------------------- derive + commit
  const commit = useCallback((nextCfg: any, nextIdent: Ident, nextPins: Set<string>) => {
    if (!fwReg || !reg) return
    const r = applyDerivations(fwReg, reg, nextCfg, nextIdent, nextPins)
    setCfg(r.cfg)
    setIdent({ ...nextIdent, ...(r.identity as Ident) })
    setDerived(r.derived)
    setPins(nextPins)
  }, [fwReg, reg])

  // ---------------------------------------------------------------- load
  useEffect(() => {
    if (!fwReg || !reg) return
    let cancel = false
    const load = async () => {
      setLoadErr(null)
      try {
        if (editKey || cloneKey) {
          const key = editKey || parseKey(cloneKey!)
          const full = await api<FullConfig>('/studio/configs/one', { query: key })
          if (cancel) return
          const row = full.row
          const base: Ident = { workflow_nm: row.workflow_nm, mapping_nm: row.mapping_nm, job_nm: row.job_nm, subject_area: row.subject_area || 'CHARTER', is_active: row.is_active, start_time: row.start_time || null, end_time: row.end_time || null }
          const p = initialPins(fwReg, reg, full.config, base)
          if (cloneKey) {
            const taken = new Set((list?.items || []).map((i) => `${i.workflow_nm}|${i.mapping_nm}|${i.job_nm}`))
            const names = uniqueCopyNames(base, taken)
            const id = { ...base, ...names }
            setOriginal(null)
            setTargetConn(row.connection || '')
            commit(full.config, id, p)
            toast.message('Cloned - names end in _copy so nothing is overwritten', { description: 'Rename them, review, then create.' })
          } else {
            setOriginal({ cfg: full.config, ident: base, lastUpd: row.last_upd_iso, connection: row.connection, full })
            setTargetConn(row.connection || '')
            setLint(full.lint)
            commit(full.config, base, p)
          }
        } else {
          const preset = fwReg.presets.find((x) => x.id === presetId)
          const seeded = seedConfig(fwReg, reg, preset)
          const handed = sp.get('ai') ? takeForEditor(fw) : null
          const raw = store.get(`rs_draft_${fw}`)
          if (raw && !preset && !handed) { try { setDraft(JSON.parse(raw)) } catch { /* ignore */ } }
          setOriginal(null)
          setTargetConn(reg.metadata_connections[0] || '')
          if (handed) {
            // the AI draft fills the form; nothing is saved until the person chooses Create config
            setAiDraft(handed)
            setTab('checks')
            commit(handed.cfg, { ...emptyIdent(), ...handed.ident }, new Set(handed.pins))
          } else commit(seeded, emptyIdent(), new Set())
        }
      } catch (e) { setLoadErr((e as Error).message) }
    }
    load()
    return () => { cancel = true }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [fwReg, reg, sp.toString(), env])

  // ---------------------------------------------------------------- draft autosave (new only)
  useEffect(() => {
    if (isEdit || cloneKey || !cfg) return
    const t = setTimeout(() => store.set(`rs_draft_${fw}`, JSON.stringify({ cfg, ident, at: Date.now() })), 800)
    return () => clearTimeout(t)
  }, [cfg, ident, isEdit, cloneKey, fw])

  // ---------------------------------------------------------------- live lint
  useEffect(() => {
    if (!cfg) return
    const t = setTimeout(() => {
      api<{ results: LintResult[] }>('/studio/lint', { body: { items: [{ config: cfg, framework: fw, row: { ...ident } }] } })
        .then((r) => setLint(r.results[0])).catch(() => undefined)
    }, 500)
    return () => clearTimeout(t)
  }, [cfg, ident, fw])

  const dirty = useMemo(() => {
    if (!cfg) return false
    if (!original) return !!(ident.workflow_nm || ident.mapping_nm || !isEmpty(getPath(cfg, fw === 'eh' ? 'target.table' : 'table_to_s3_config.source.table')))
    return JSON.stringify(original.cfg) !== JSON.stringify(cfg) || IDENTITY_COLS.some((c) => original.ident[c] !== ident[c]) ||
      original.ident.is_active !== ident.is_active || original.ident.subject_area !== ident.subject_area ||
      (original.ident.start_time || '') !== (ident.start_time || '') || (original.ident.end_time || '') !== (ident.end_time || '')
  }, [cfg, ident, original, fw])

  const blocker = useBlocker(({ currentLocation, nextLocation }) => dirty && !savedRef.current && currentLocation.pathname + currentLocation.search !== nextLocation.pathname + nextLocation.search)
  useEffect(() => { if (blocker.state === 'blocked') setConfirmLeave(true) }, [blocker.state])
  useEffect(() => {
    const h = (e: BeforeUnloadEvent) => { if (dirty && !savedRef.current) { e.preventDefault(); e.returnValue = '' } }
    window.addEventListener('beforeunload', h)
    return () => window.removeEventListener('beforeunload', h)
  }, [dirty])

  // ---------------------------------------------------------------- field ops
  const fieldMap = useMemo(() => new Map((fwReg?.fields || []).map((f) => [f.path, f])), [fwReg])
  const onField = (f: Field, v: any) => {
    const nextPins = new Set(pins)
    if (f.derive || f.derive_fn) nextPins.add(f.path)
    const next = v === undefined ? unsetPath(cfg, f.path) : setPath(cfg, f.path, v)
    commit(next, ident, nextPins)
  }
  const onList = (f: Field, v: any, change?: ListChange) => {
    const nextPins = change ? listPins(pins, f.path, change) : new Set(pins)
    commit(setPath(cfg, f.path, v), ident, nextPins)
  }
  const unlink = (path: string) => { const p = new Set(pins); p.add(path); setPins(p) }
  const relink = (path: string) => { const p = new Set(pins); p.delete(path); commit(cfg, ident, p) }
  const onIdent = (col: keyof Ident, v: any) => {
    const p = new Set(pins)
    if (fwReg?.identity?.[col]) p.add(`@${col}`)
    commit(cfg, { ...ident, [col]: v }, p)
  }
  const jump = (path: string) => {
    const f = fieldMap.get(path)
    if (f && f.tier === 'advanced') setOpenAdv((o) => ({ ...o, [f.section]: true }))
    setTimeout(() => {
      const el = document.getElementById(`f-${path}`)
      el?.scrollIntoView({ behavior: 'smooth', block: 'center' })
      el?.querySelector<HTMLElement>('input,select,textarea,button,[contenteditable]')?.focus({ preventScroll: true })
    }, 60)
  }

  // ---------------------------------------------------------------- save
  const save = async () => {
    if (!cfg) return
    setSaving(true)
    setAttempted(true)
    try {
      const item = { ...ident, config: cfg, framework: fw, connection: targetConn || undefined, expected_last_upd: original?.lastUpd }
      const r = await api<{ applied: boolean; results: { ok: boolean; error?: string; lint?: LintResult }[] }>('/studio/configs/bulk', {
        body: { op: isEdit ? 'update' : 'create', items: [item], dry_run: false, atomic: true },
      })
      const res = r.results[0]
      if (!r.applied || !res.ok) {
        if (res.lint) setLint(res.lint)
        setTab('checks')
        throw new Error(res.error || 'Not saved')
      }
      savedRef.current = true
      store.set(`rs_draft_${fw}`, null)
      if (aiDraft) { clearForEditor(); setAiDraft(null) }      // saved through the normal save: it is a config now, not an AI draft
      qc.invalidateQueries({ queryKey: ['studio-configs'] })
      toast.success(isEdit ? 'Config updated' : 'Config created', { description: ident.mapping_nm })
      if (!isEdit) nav(editHref({ ...ident, framework: fw, connection: targetConn || undefined }), { replace: true })
      else {
        const full = await api<FullConfig>('/studio/configs/one', { query: { ...editKey } })
        setOriginal({ cfg: full.config, ident: { ...ident }, lastUpd: full.row.last_upd_iso, connection: full.row.connection, full })
        savedRef.current = false
      }
    } catch (e) {
      toast.error((e as Error).message)
    } finally { setSaving(false) }
  }

  const sqlText = useMemo(() => {
    if (!cfg) return ''
    const conn = metadataConnections.find((c) => c.name === (targetConn || original?.connection))
    void conn
    return script(sqlKind, [{ ...ident, config: cfg }], { table: 'CHARTER.INFA_PROCESS_METADATA_CFG', chunkSize: reg?.sql_chunk_size || 3999, header: `Environment: ${env}` })
  }, [cfg, ident, sqlKind, reg, env, metadataConnections, targetConn, original])

  // ---------------------------------------------------------------- render
  if (regLoading || (!cfg && !loadErr)) return <div className="space-y-4"><Skeleton className="h-28 w-full" /><Skeleton className="h-64 w-full" /><Skeleton className="h-64 w-full" /></div>
  if (loadErr) return <EmptyState icon={<XCircle />} title="Couldn't open this config" body={loadErr} action={<Button onClick={() => nav(`/configs/${fw}`)}>Back to list</Button>} />
  if (!fwReg || !reg) return null

  const block = modeBlock(fwReg, cfg)
  const comp = completeness(fwReg, cfg, ident, derived)
  const sqlLocked = !!lint?.counts.error
  const issuesByPath = new Map((lint?.issues || []).filter((i) => i.severity !== 'info').map((i) => [i.path, i]))
  const titleVerb = isEdit ? (readOnly ? 'View' : 'Edit') : cloneKey ? 'Clone' : 'New'
  const fwLabel = fwReg.label.toLowerCase()
  const changed = original ? diffPaths(original.cfg, cfg) : []
  const srcTable = fw === 'eh' ? getPath(cfg, 'source.table') : undefined

  const visibleFields = (s: Section) => fwReg.fields.filter((f) => f.section === s.id && fieldApplies(f, fwReg, cfg) && isVisible(f, cfg, block) &&
    (f.status !== 'deprecated' || !isEmpty(getPath(cfg, f.path))) && f.path !== 'mode')

  const renderField = (f: Field) => {
    const v = getPath(cfg, f.path)
    const derivable = !!(f.derive || f.derive_fn)
    const state = { derivable, pinned: pins.has(f.path), derived: derived.has(f.path) && !pins.has(f.path) }
    const id = `in-${f.path}`
    const wide = ['sql', 'json', 'object_list'].includes(f.type) || ['select_list', 'destinations', 'purge_rules', 'dq_builder'].includes(f.widget || '') || f.type === 'email_csv'
    let input: React.ReactNode
    if (f.widget === 'dq_builder') {
      input = <DqBuilder config={cfg} library={reg.rules} initialParse={original?.full?.dq || null} readOnly={readOnly}
        onSql={(sql) => commit(setPath(cfg, 'dq_sql', sql), ident, pins)} />
    } else if (f.widget === 'select_list') {
      input = <SelectListEditor value={v} onChange={(x) => onField(f, x)} sourceTable={getPath(cfg, `${block}.source.table`)} watermark={getPath(cfg, `${block}.source.watermark_column`)} />
    } else if (f.type === 'object_list' && f.item_fields?.length) {
      const dk = new Set<string>()
      ;(Array.isArray(v) ? v : []).forEach((_: any, i: number) => f.item_fields!.forEach((it) => { if (it.derive && !pins.has(`${f.path}[${i}].${it.key}`)) dk.add(`${i}.${it.key}`) }))
      const templates = f.widget === 'destinations' ? [
        { label: 'cx-prod', item: { name: 'cx-prod', aws_profile: 'cx-prod', upload_variant: 'COMPRESSED', exists_behavior: 'overwrite' } },
        { label: 'ct-prod', item: { name: 'ct-prod', aws_profile: 'ct-prod', upload_variant: 'COMPRESSED_ENCRYPTED', exists_behavior: 'overwrite' } },
      ] : undefined
      input = <ObjectListEditor value={v} onChange={(x, ch) => onList(f, x, ch)} items={f.item_fields} derivedKeys={dk} addTemplates={templates} compact={f.item_fields.length > 2} />
    } else {
      input = <FieldInput field={f} value={v} id={id} onChange={(x) => onField(f, x)} fallback={reg && f.type === 'email' ? String(resolveDefault(f, reg) ?? '') : undefined}
        ctx={{ schema: f.path.startsWith('target') ? getPath(cfg, 'target.schema') : f.path.startsWith('error') ? getPath(cfg, 'error.schema') : getPath(cfg, 'source.schema') || getPath(cfg, 'target.schema'), table: f.path === 'target.partition_key' ? getPath(cfg, 'target.table') : srcTable }} />
    }
    const issue = issuesByPath.get(f.path)
    const mark = fieldMark(aiDraft, f.path, cfg)
    return (
      <div key={f.path} id={`f-${f.path}`} className={cn('scroll-mt-28', wide && 'md:col-span-2', f.widget === 'dq_builder' && 'md:col-span-2', mark === 'unsure' && 'rounded-xl bg-warn/[0.07] p-2 ring-1 ring-inset ring-warn/40')} data-testid={`field-${f.path}`} data-ai-mark={mark || undefined}>
        {f.widget !== 'dq_builder' && <FieldLabel field={f} state={state} htmlFor={id} onUnlink={() => unlink(f.path)} onRelink={() => relink(f.path)} issue={issue} mark={mark} />}
        {f.widget === 'dq_builder' && mark && <p className={cn('mb-1 text-[12px] font-semibold', mark === 'unsure' ? 'text-warn' : 'text-brand-700')}>{mark === 'unsure' ? 'The AI was not sure about these rules. Check them.' : 'Filled by the AI draft.'}</p>}
        {input}
        {issue && <p className={cn('mt-1 text-[12px] font-medium', issue.severity === 'error' ? 'text-bad' : 'text-warn')}>{issue.message}</p>}
        {state.pinned && derivable && (() => { const dv = derivedValue(f, fwReg, reg, cfg, ident); return dv !== null && JSON.stringify(dv) !== JSON.stringify(v) && typeof dv !== 'object' ? <p className="mt-1 text-[12px] text-ink-3">Convention: <span className="mono">{String(dv)}</span></p> : null })()}
      </div>
    )
  }

  return (
    <div className="pb-24">
      <PageHeader
        crumbs={<button className="link font-medium" onClick={() => nav(`/configs/${fw}`)}>{fwReg.label}</button>}
        title={`${titleVerb} ${fwLabel} config`}
        description={isEdit ? <span className="font-mono text-[13px]">{original?.ident.mapping_nm}</span> : 'Fill the essentials - everything else follows your team’s conventions and stays editable under Advanced.'}
        actions={<>
          {!isEdit && !readOnly && <Button icon={<Sparkles className="h-4 w-4" />} onClick={() => nav(`/studio/ai-generate?fw=${fw}`)} data-testid="open-ai-generate">Generate with AI</Button>}
          {isEdit && !readOnly && <Button icon={<Copy className="h-4 w-4" />} onClick={() => nav(`/configs/${fw}/new?clone=${encodeURIComponent(keyOf({ ...original!.ident, connection: original!.connection }))}`)}>Clone</Button>}
          <Button className="hidden xl:inline-flex" icon={showPreview ? <PanelRightClose className="h-4 w-4" /> : <PanelRightOpen className="h-4 w-4" />} aria-pressed={showPreview} data-testid="toggle-preview"
            onClick={() => { store.set('rs_preview', showPreview ? '0' : '1'); setShowPreview(!showPreview) }}>{showPreview ? 'Hide preview' : 'Show preview'}</Button>
          <Button icon={<FlaskConical className="h-4 w-4" />} onClick={() => setTesting(true)}>Test run</Button>
          <Button icon={<FileJson className="h-4 w-4" />} onClick={() => { setJsonText(JSON.stringify(cfg, null, 2)); setJsonErr(null); setJsonMode(!jsonMode) }} data-testid="toggle-json">{jsonMode ? 'Back to form' : 'Edit as JSON'}</Button>
        </>} />

      {readOnly && <div className="mb-4 flex items-center gap-2 rounded-xl border border-line bg-sunken px-4 py-2.5 text-[13px] text-ink-2"><Lock className="h-4 w-4" />You have read-only access in {env}. Ask an administrator for editor access to make changes.</div>}
      {draft && !isEdit && !cloneKey && (
        <div className="mb-4 flex flex-wrap items-center gap-3 rounded-xl border border-brand-500/30 bg-brand-50 px-4 py-2.5 text-[13px] text-brand-700">
          <History className="h-4 w-4" />You have an unsaved draft from {fmtDate(new Date(draft.at).toISOString())}.
          <Button size="sm" variant="primary" onClick={() => { commit(draft.cfg, draft.ident, new Set()); setDraft(null) }}>Restore draft</Button>
          <Button size="sm" variant="ghost" onClick={() => { store.set(`rs_draft_${fw}`, null); setDraft(null) }}>Discard</Button>
        </div>
      )}

      {aiDraft && !isEdit && (() => {
        const aiLeft = Object.keys(aiDraft.ai).filter((p) => isAiValue(aiDraft.ai, p, cfg)).length
        return (
          <div className="mb-4 rounded-xl border border-brand-500/30 bg-brand-50 px-4 py-3 text-[13px] text-brand-700" data-testid="ai-draft-banner">
            <div className="flex flex-wrap items-center gap-3">
              <Sparkles className="h-4 w-4 shrink-0" />
              <span className="min-w-0 flex-1"><b>Draft from {aiDraft.engine}{aiDraft.name ? ` for ${aiDraft.name}` : ''}.</b> It is not saved. Check every field, edit what is not right, then choose Create config. {aiLeft} field{aiLeft === 1 ? '' : 's'} still as the AI set {aiLeft === 1 ? 'it' : 'them'}{aiDraft.unsure.length ? `; ${aiDraft.unsure.length} it was not sure about (highlighted)` : ''}.</span>
              <Button size="sm" onClick={() => nav(`/studio/ai-generate?fw=${fw}`)} data-testid="ai-regenerate">Regenerate</Button>
              <Button size="sm" variant="ghost" onClick={() => { clearForEditor(); setAiDraft(null); store.set(`rs_draft_${fw}`, null); commit(seedConfig(fwReg, reg), emptyIdent(), new Set()) }} data-testid="ai-discard">Discard</Button>
            </div>
            {aiDraft.unsure.length > 0 && <p className="mt-1.5 text-[12.5px]">Not sure about: {aiDraft.unsure.map((p) => <button key={p} type="button" className="link mr-2 font-mono text-[12px]" onClick={() => jump(p)}>{p}</button>)}</p>}
            {(aiDraft.assumptions.length > 0 || aiDraft.notes.length > 0) && <ul className="mt-1.5 list-disc space-y-0.5 pl-5 text-[12.5px]">{[...aiDraft.assumptions.map((a) => `Assumed: ${a}`), ...aiDraft.notes].slice(0, 8).map((n) => <li key={n}>{n}</li>)}</ul>}
            {aiDraft.dropped.length > 0 && <p className="mt-1.5 text-[12.5px]">Removed from the model's answer: {aiDraft.dropped.slice(0, 6).map((d) => `${d.path} (${d.why})`).join('; ')}{aiDraft.dropped.length > 6 ? `; and ${aiDraft.dropped.length - 6} more` : ''}</p>}
          </div>)
      })()}

      <div className="sticky top-16 z-20 -mx-1 mb-5 px-1 pt-1">
        <CompletenessBanner pct={comp.pct} essentials={comp.essentials} overall={comp.overall} autoFilled={comp.autoFilled} missing={comp.essentials.missing} onJump={jump}
          title={comp.pct >= 100 ? 'Ready to save' : `${comp.essentials.total - comp.essentials.filled} essential${comp.essentials.total - comp.essentials.filled === 1 ? '' : 's'} left`}
          subtitle={ident.mapping_nm ? <span className="font-mono">{ident.mapping_nm}</span> : fw === 'eh' ? 'Start with the target table' : 'Start with the source table'}
          right={<div className="flex items-center gap-2">
            {lint && (dirty || isEdit) && <Badge tone={lint.counts.error ? 'bad' : lint.counts.warning ? 'warn' : 'ok'} className="!bg-white/10 !text-white !ring-white/20">{lint.counts.error ? `${lint.counts.error} error(s)` : lint.counts.warning ? `${lint.counts.warning} warning(s)` : 'No problems'}</Badge>}
            <span className={cn('chip ring-1 ring-inset !bg-white/10 !text-white !ring-white/20')}><span className={cn('h-1.5 w-1.5 rounded-full', envTone(env).dot)} />{env}</span>
          </div>} />
      </div>

      <div className={cn('grid gap-5', showPreview && 'xl:grid-cols-[minmax(0,1fr)_420px]')}>
        <fieldset disabled={readOnly} className="min-w-0 space-y-5">
          {fw === 's3' && !jsonMode && (
            <Card className="p-5">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div><h3 className="text-[15px] font-bold">Pipeline</h3><p className="text-[12.5px] text-ink-3">Switching keeps the other block until you save.</p></div>
                <Segmented ariaLabel="Pipeline mode" value={String(cfg.mode || 'TABLE_TO_S3')}
                  onChange={(m) => {
                    let next = setPath(cfg, 'mode', m)
                    const b = fwReg.mode_blocks?.[m]
                    if (b && !next[b]) for (const f of fwReg.fields) if (f.path.startsWith(b + '.') && f.status === 'active' && f.default !== undefined) next = setPath(next, f.path, resolveDefault(f, reg))
                    commit(next, ident, pins)
                  }}
                  options={[{ value: 'TABLE_TO_S3', label: 'Table → S3' }, { value: 'S3_TO_S3', label: 'S3 → S3' }]} />
              </div>
            </Card>
          )}

          <Card className="p-5" id="f-@identity">
            <div className="mb-4 flex items-center gap-2"><span className="grid h-8 w-8 place-items-center rounded-lg bg-brand-50 text-brand-600"><Fingerprint className="h-4 w-4" /></span>
              <div><h3 className="text-[15px] font-bold">Job identity</h3><p className="text-[12.5px] text-ink-3">{isEdit ? 'The key of this row - change names by cloning.' : 'Named from the table and load type. Edit to override.'}</p></div></div>
            <div className="grid gap-4 md:grid-cols-3">
              {IDENTITY_COLS.map((col) => {
                const auto = !pins.has(`@${col}`) && derived.has(`@${col}`)
                return (
                  <div key={col} id={`f-@${col}`} className="scroll-mt-28">
                    <div className="mb-1.5 flex items-center justify-between">
                      <label htmlFor={`in-${col}`} className="text-[12.5px] font-semibold text-ink-2">{col === 'workflow_nm' ? 'Workflow' : col === 'mapping_nm' ? 'Mapping' : 'Job'}<span className="text-bad"> *</span></label>
                      {!isEdit && fwReg.identity[col] && (auto
                        ? <button type="button" onClick={() => unlink(`@${col}`)} className="inline-flex items-center gap-1 rounded-md bg-brand-50 px-1.5 py-0.5 text-[12px] font-semibold text-brand-700 cursor-pointer"><Link2 className="h-3 w-3" />Auto</button>
                        : pins.has(`@${col}`)
                          ? <button type="button" onClick={() => relink(`@${col}`)} className="inline-flex items-center gap-1 text-[12px] font-semibold text-ink-3 hover:text-brand-600 cursor-pointer"><RotateCcw className="h-3 w-3" />Re-link</button>
                          : <span className="text-[12px] text-ink-3">fills from the table</span>)}
                    </div>
                    <Input id={`in-${col}`} value={ident[col] || ''} disabled={isEdit} onChange={(e) => onIdent(col, e.target.value.trim())} className="font-mono text-[13px]" maxLength={200} invalid={(attempted || !!ident[col]) && !!issuesByPath.get(col)} />
                  </div>
                )
              })}
              <FormField label="Subject area" htmlFor="in-sa"><Input id="in-sa" value={ident.subject_area || ''} onChange={(e) => onIdent('subject_area', e.target.value.toUpperCase())} /></FormField>
              <FormField label="Run window start" htmlFor="in-st" hint="START_TIME, saved at midnight (00:00:00)"><Input id="in-st" type="date" value={(ident.start_time || '').slice(0, 10)} onChange={(e) => onIdent('start_time', e.target.value ? atMidnight(e.target.value) : null)} data-testid="in-start-time" /></FormField>
              <FormField label="Run window end" htmlFor="in-et" hint="END_TIME, saved at midnight (00:00:00)"><Input id="in-et" type="date" value={(ident.end_time || '').slice(0, 10)} onChange={(e) => onIdent('end_time', e.target.value ? atMidnight(e.target.value) : null)} data-testid="in-end-time" /></FormField>
              {(!isMidnight(ident.start_time) || !isMidnight(ident.end_time)) && (
                <div className="flex flex-wrap items-center gap-2 rounded-lg border border-warn/30 bg-warn/[0.07] px-3 py-2 text-[12.5px] md:col-span-2" data-testid="not-midnight">
                  This row has a time that is not midnight ({[ident.start_time, ident.end_time].filter((x) => !isMidnight(x)).join(', ')}). The framework expects midnight.
                  <Button size="sm" onClick={() => commit(cfg, { ...ident, start_time: ident.start_time ? atMidnight(ident.start_time) : null, end_time: ident.end_time ? atMidnight(ident.end_time) : null }, pins)}>Set to midnight</Button>
                </div>
              )}
              <div className="flex items-center"><Switch checked={ident.is_active === 'Y'} onChange={(b) => onIdent('is_active', b ? 'Y' : 'N')} label={ident.is_active === 'Y' ? 'Active - the job picks it up' : 'Inactive'} /></div>
              {!isEdit && metadataConnections.length > 1 && (
                <FormField label="Save to metadata DB" htmlFor="in-conn">
                  <Select id="in-conn" value={targetConn} onChange={(e) => setTargetConn(e.target.value)}>{metadataConnections.map((c) => <option key={c.name} value={c.name}>{c.name} - {c.label}</option>)}</Select>
                </FormField>
              )}
            </div>
          </Card>

          {jsonMode ? (
            <Card className="p-5">
              <div className="mb-3 flex items-center justify-between"><h3 className="text-[15px] font-bold">CONFIG_JSON</h3>{jsonErr ? <Badge tone="bad">{jsonErr}</Badge> : <Badge tone="ok">Valid JSON</Badge>}</div>
              <CodeEditor value={jsonText} height="620px" label="config-json" readOnly={readOnly} onChange={(t) => {
                setJsonText(t)
                try { const parsed = JSON.parse(t); setJsonErr(null); commit(parsed, ident, new Set([...pins, ...fwReg.fields.filter((f) => f.derive || f.derive_fn).map((f) => f.path)])) } catch (e) { setJsonErr((e as Error).message.slice(0, 80)) }
              }} />
              <p className="mt-2 text-[12px] text-ink-3">Every key is kept as typed, including ones the form doesn't know. Auto-fill is paused while you edit JSON.</p>
            </Card>
          ) : fwReg.sections.filter((s) => s.id !== 'identity' && s.id !== 'mode').map((s) => {
            const fields = visibleFields(s)
            if (!fields.length) return null
            const major = fields.filter((f) => f.tier === 'major')
            const adv = fields.filter((f) => f.tier !== 'major')
            const open = allAdv || openAdv[s.id] || !major.length && false
            const autoCount = adv.filter((f) => derived.has(f.path) && !pins.has(f.path)).length
            const filledAdv = adv.filter((f) => !isEmpty(getPath(cfg, f.path))).length
            const secIssues = fields.filter((f) => issuesByPath.has(f.path)).length
            return (
              <Card key={s.id} className="overflow-visible" data-testid={`section-${s.id}`}>
                <div className="flex items-start gap-3 px-5 pt-4">
                  <span className="mt-0.5 grid h-8 w-8 shrink-0 place-items-center rounded-lg bg-brand-50 text-brand-600"><SectionIcon name={s.icon} /></span>
                  <div className="min-w-0 flex-1"><h3 className="text-[15px] font-bold">{s.label}</h3>{s.description && <p className="text-[12.5px] text-ink-3">{s.description}</p>}</div>
                  {secIssues > 0 && <Badge tone="bad">{secIssues} issue{secIssues === 1 ? '' : 's'}</Badge>}
                </div>
                {major.length > 0 && <div className="grid gap-4 px-5 pb-1 pt-4 md:grid-cols-2">{major.map(renderField)}</div>}
                {adv.length > 0 && (
                  <div className="px-5 pb-4 pt-3">
                    <button type="button" onClick={() => setOpenAdv((o) => ({ ...o, [s.id]: !open }))} aria-expanded={open} data-testid={`advanced-${s.id}`}
                      className="flex w-full items-center gap-2 rounded-lg border border-dashed border-line px-3 py-2 text-left text-[12.5px] text-ink-3 hover:border-brand-500 hover:text-brand-600 cursor-pointer">
                      <ChevronDown className={cn('h-4 w-4 transition-transform', open && 'rotate-180')} />
                      <span className="font-semibold">{open ? 'Hide' : 'Show'} advanced</span>
                      <span>{adv.length} setting{adv.length === 1 ? '' : 's'} · {filledAdv} set{autoCount ? ` · ${autoCount} auto-filled` : ''}</span>
                      {autoCount > 0 && <Sparkles className="ml-auto h-3.5 w-3.5 text-brand-500" />}
                    </button>
                    {open && <div className="mt-4 grid gap-4 md:grid-cols-2 animate-fade-up">{adv.map(renderField)}</div>}
                  </div>
                )}
              </Card>
            )
          })}
          {!jsonMode && <div className="flex justify-center"><Button variant="ghost" size="sm" onClick={() => setAllAdv(!allAdv)}>{allAdv ? 'Collapse all advanced settings' : 'Expand all advanced settings'}</Button></div>}
        </fieldset>

        <aside className={cn('min-w-0', !showPreview && 'xl:hidden')}>
          <Card className="sticky top-[180px] overflow-hidden">
            <Tabs value={tab} onChange={setTab} tabs={[
              { value: 'json', label: 'JSON' }, { value: 'sql', label: 'SQL' },
              { value: 'checks', label: 'Checks', count: lint ? lint.counts.error + lint.counts.warning : undefined },
              ...(isEdit ? [{ value: 'changes' as const, label: 'Changes', count: changed.length }] : []),
            ]} />
            <div className="p-4">
              {tab === 'json' && <>
                <div className="mb-2 flex items-center justify-between text-[12px] text-ink-3"><span className="tabular">{configText(cfg).length.toLocaleString()} characters{configText(cfg).length > 4000 && ' · CLOB chunks in SQL'}</span>
                  <button className="link cursor-pointer" onClick={async () => toast[(await copyText(JSON.stringify(cfg, null, 2))) ? 'success' : 'error']('Copied JSON')}>Copy</button></div>
                <CodeEditor value={JSON.stringify(cfg, null, 2)} readOnly height="56vh" label="preview-json" />
              </>}
              {tab === 'sql' && <>
                <div className="mb-2 flex flex-wrap items-center gap-2">
                  <Segmented size="sm" ariaLabel="Statement type" value={sqlKind} onChange={setSqlKind} options={[{ value: 'insert', label: 'Insert' }, { value: 'update', label: 'Update' }, { value: 'merge', label: 'Merge' }]} />
                  <Button size="sm" variant="ghost" disabled={sqlLocked} icon={<Download className="h-3.5 w-3.5" />} onClick={() => downloadText(`${ident.mapping_nm || 'config'}_${sqlKind}_${stamp()}.sql`, sqlText)}>Download</Button>
                </div>
                {sqlLocked && <p className="mb-2 flex items-start gap-2 rounded-lg bg-bad/10 px-3 py-2 text-[12.5px] text-bad" data-testid="sql-locked"><Lock className="mt-0.5 h-3.5 w-3.5 shrink-0" />Download is locked: {lint!.counts.error} error(s) must be fixed before this config can be inserted. <button className="link font-semibold" onClick={() => setTab('checks')}>See them</button></p>}
                <CodeEditor value={sqlText} readOnly lang="sql" height="56vh" label="preview-sql" />
              </>}
              {tab === 'checks' && (
                <div className="max-h-[60vh] space-y-1.5 overflow-y-auto scroll-thin" data-testid="checks-panel">
                  {!lint && <p className="text-[13px] text-ink-3">Checking…</p>}
                  {lint && !lint.issues.length && <p className="flex items-center gap-2 text-[13px] text-ok"><CheckCircle2 className="h-4 w-4" />No problems found.</p>}
                  {lint?.issues.slice().sort((a, b) => ['error', 'warning', 'info'].indexOf(a.severity) - ['error', 'warning', 'info'].indexOf(b.severity)).map((i, n) => (
                    <button key={n} onClick={() => jump(i.path)} className="flex w-full items-start gap-2 rounded-lg px-2 py-1.5 text-left hover:bg-sunken cursor-pointer">
                      <span className={cn('mt-1.5 h-2 w-2 shrink-0 rounded-full', i.severity === 'error' ? 'bg-bad' : i.severity === 'warning' ? 'bg-warn' : 'bg-info')} />
                      <span className="min-w-0"><span className="block truncate font-mono text-[12px] text-ink-3">{i.path || 'config'}</span><span className="text-[12.5px] text-ink">{i.message}</span></span>
                    </button>
                  ))}
                </div>
              )}
              {tab === 'changes' && <div className="max-h-[60vh] overflow-y-auto scroll-thin"><JsonDiff before={original?.cfg} after={cfg} paths={changed} /></div>}
            </div>
          </Card>
        </aside>
      </div>

      {!readOnly && (
        <div className="fixed inset-x-0 bottom-0 z-30 border-t border-line bg-surface/90 backdrop-blur-md lg:left-[var(--sb,256px)]">
          <div className="mx-auto flex max-w-[1480px] flex-wrap items-center gap-3 px-4 py-3 sm:px-6 lg:px-8">
            <span className="text-[13px] text-ink-3">{dirty ? <span className="font-semibold text-warn">Unsaved changes</span> : isEdit ? `Last updated ${fmtDate(original?.full?.row.last_upd_dttm)}` : 'Nothing entered yet'}</span>
            <div className="ml-auto flex gap-2">
              {isEdit && dirty && <Button icon={<Undo2 className="h-4 w-4" />} onClick={() => original && commit(original.cfg, original.ident, initialPins(fwReg, reg, original.cfg, original.ident))}>Discard changes</Button>}
              <Button icon={<FlaskConical className="h-4 w-4" />} onClick={() => setTesting(true)} data-testid="open-testrun">Test run</Button>
              <Button icon={<Download className="h-4 w-4" />} disabled={sqlLocked} title={sqlLocked ? 'Fix the errors first - configs with errors can’t be inserted' : undefined} onClick={() => downloadText(`${ident.mapping_nm || 'config'}_${sqlKind}_${stamp()}.sql`, sqlText)} data-testid="download-config-sql">Download SQL</Button>
              <Button variant="primary" icon={<Save className="h-4 w-4" />} loading={saving} onClick={save} disabled={!dirty && isEdit} data-testid="save-config">
                {isEdit ? 'Save changes' : 'Create config'}
              </Button>
            </div>
          </div>
        </div>
      )}

      {cfg && <TestRunDrawer open={testing} onClose={() => setTesting(false)} config={cfg} row={ident} framework={fw} connection={targetConn || undefined}
        title={<>Test run <span className="font-mono text-[14px] font-medium text-ink-3">{ident.mapping_nm}</span></>} />}
      <ConfirmDialog open={confirmLeave} tone="primary" title="Leave without saving?" confirmLabel="Leave"
        body="Your changes to this config will be lost."
        onClose={() => { setConfirmLeave(false); blocker.reset?.() }}
        onConfirm={() => { setConfirmLeave(false); blocker.proceed?.() }} />
    </div>
  )
}

export default ConfigEditorPage
export type { Registry }
