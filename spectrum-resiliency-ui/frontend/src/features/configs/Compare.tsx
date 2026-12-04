/* eslint-disable @typescript-eslint/no-explicit-any */
// Compare two or three configs side by side, edit any cell, copy values across,
// then save the changes (optimistic-locked) or download UPDATE SQL.
import { useEffect, useMemo, useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { useQueryClient } from '@tanstack/react-query'
import {
  ArrowLeftRight, Check, ChevronDown, Columns3, Copy, Crown, Download, ExternalLink, FlaskConical, Pencil, RefreshCcw, Save, Search, Trash2, Undo2, X,
} from 'lucide-react'
import { toast } from 'sonner'
import { api } from '@/lib/api'
import { useAuth } from '@/lib/auth'
import { useEnv } from '@/lib/env'
import { deepClone, diffPaths, getPath, leafPaths, setPath, unsetPath } from '@/lib/paths'
import { detectFramework } from '@/lib/registry'
import { script } from '@/lib/sqlgen'
import { cn, downloadText, stamp, timeAgo } from '@/lib/utils'
import { Badge, Button, Card, EmptyState, Input, Segmented, Switch, Textarea } from '@/components/ui/core'
import { JsonDiff } from '@/components/ui/extras'
import { Modal } from '@/components/ui/overlay'
import { PageHeader } from '@/components/layout/Shell'
import { ConfigPicker } from './ConfigPicker'
import { EnvCompare } from './EnvCompare'
import { InsertGateBanner, TestRunDrawer, useInsertGate } from './TestRun'
import { editHref, parseKey, takeSelection, useRegistry, type FullConfig } from './hooks'

type Col = { id: string; full: FullConfig; orig: any; cfg: any; fw: 'eh' | 's3' }
const same = (a: any, b: any) => JSON.stringify(a) === JSON.stringify(b)
const show = (v: any) => (v === undefined ? '' : typeof v === 'string' ? v : JSON.stringify(v))
const COL_TONE = ['bg-brand-500', 'bg-sky-500', 'bg-teal-500']

function coerce(text: string, like: any): any {
  if (typeof like === 'number') { const n = Number(text); if (!Number.isNaN(n) && text.trim() !== '') return n }
  if (typeof like === 'boolean') return text === 'true'
  if (like !== undefined && typeof like === 'object') return JSON.parse(text)
  const t = text.trim()
  if (like === undefined && (t.startsWith('{') || t.startsWith('[') || t === 'true' || t === 'false')) { try { return JSON.parse(t) } catch { /* keep text */ } }
  return text
}

function CellEditor({ value, onSave, onCancel }: { value: any; onSave: (v: any) => void; onCancel: () => void }) {
  const complex = value !== null && typeof value === 'object'
  const [text, setText] = useState(complex ? JSON.stringify(value, null, 2) : value === undefined ? '' : String(value))
  const [err, setErr] = useState<string | null>(null)
  const commit = () => { try { onSave(coerce(text, value)) } catch (e) { setErr((e as Error).message) } }
  return (
    <div className="space-y-1.5" onKeyDown={(e) => { if (e.key === 'Escape') onCancel(); if (e.key === 'Enter' && (!complex || e.ctrlKey || e.metaKey)) { e.preventDefault(); commit() } }}>
      {typeof value === 'boolean' ? (
        <div className="flex gap-1">{['true', 'false'].map((b) => <Button key={b} size="sm" variant={text === b ? 'primary' : 'secondary'} onClick={() => setText(b)}>{b}</Button>)}</div>
      ) : complex || text.length > 60 ? (
        <Textarea autoFocus value={text} onChange={(e) => { setText(e.target.value); setErr(null) }} rows={Math.min(10, text.split('\n').length + 1)} className="font-mono text-[12px]" aria-label="Value" />
      ) : <Input autoFocus value={text} onChange={(e) => setText(e.target.value)} className="h-8 font-mono text-[12px]" aria-label="Value" />}
      {err && <p className="text-[12px] text-bad">{err}</p>}
      <div className="flex gap-1"><Button size="sm" variant="primary" icon={<Check className="h-3.5 w-3.5" />} onClick={commit}>Apply</Button><Button size="sm" variant="ghost" onClick={onCancel}>Cancel</Button></div>
    </div>
  )
}

/** Compare room: configs of the current environment side by side (editable), or one config across two environments (read-only). */
export function ComparePage() {
  const [sp, setSp] = useSearchParams()
  const mode = sp.get('mode') === 'envs' ? 'envs' : 'configs'
  return (
    <div>
      <div className="mb-4"><Segmented ariaLabel="Compare mode" value={mode} onChange={(m) => setSp(m === 'envs' ? { mode: 'envs' } : {}, { replace: true })}
        options={[{ value: 'configs', label: 'Selected configs' }, { value: 'envs', label: 'Across environments' }]} /></div>
      {mode === 'envs' ? (
        <>
          <PageHeader title="Compare across environments" description="Verify a release: the same config in QA and PROD (or DEV and QA), key by key. Read-only." />
          <EnvCompare />
        </>
      ) : <ConfigsCompare />}
    </div>
  )
}

function ConfigsCompare() {
  const nav = useNavigate()
  const qc = useQueryClient()
  const { env } = useEnv()
  const { can } = useAuth()
  const { data: reg } = useRegistry()
  const [cols, setCols] = useState<Col[]>([])
  const [loading, setLoading] = useState(false)
  const [base, setBase] = useState(0)
  const [onlyDiff, setOnlyDiff] = useState(true)
  const [q, setQ] = useState('')
  const [editing, setEditing] = useState<{ col: number; path: string } | null>(null)
  const [closed, setClosed] = useState<Set<string>>(new Set())
  const [review, setReview] = useState(false)
  const [saving, setSaving] = useState(false)
  const [testing, setTesting] = useState<Col | null>(null)
  const canEdit = can('update', env)

  const load = async (keys: { workflow_nm: string; mapping_nm: string; job_nm: string; connection?: string }[]) => {
    setLoading(true)
    try {
      const r = await api<{ items: FullConfig[] }>('/studio/configs/fetch', { body: { keys } })
      setCols(r.items.slice(0, 3).map((f) => ({ id: `${f.row.workflow_nm}|${f.row.mapping_nm}|${f.row.job_nm}|${f.row.connection || ''}`, full: f, orig: deepClone(f.config), cfg: deepClone(f.config), fw: detectFramework(f.config, f.row) })))
      setBase(0)
    } catch (e) { toast.error((e as Error).message) } finally { setLoading(false) }
  }
  useEffect(() => {
    const s = takeSelection()
    if (s?.keys.length) load(s.keys.slice(0, 3).map(parseKey))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const fieldInfo = useMemo(() => {
    const m = new Map<string, { label: string; section: string }>()
    for (const fw of ['eh', 's3'] as const) {
      const f = reg?.frameworks[fw]
      if (!f) continue
      const secs = new Map(f.sections.map((s) => [s.id, s.label]))
      f.fields.forEach((x) => m.set(x.path, { label: x.label, section: secs.get(x.section) || x.section }))
    }
    return m
  }, [reg])

  const rows = useMemo(() => {
    const paths = new Set<string>()
    cols.forEach((c) => { leafPaths(c.cfg).forEach((p) => paths.add(p)); leafPaths(c.orig).forEach((p) => paths.add(p)) })
    return [...paths].sort().map((p) => {
      const vals = cols.map((c) => getPath(c.cfg, p))
      const differs = vals.some((v) => !same(v, vals[0]))
      const missing = vals.some((v) => v === undefined)
      const edited = cols.map((c) => !same(getPath(c.cfg, p), getPath(c.orig, p)))
      const info = fieldInfo.get(p)
      const top = p.split('.')[0]
      const section = info?.section || (top === 'table_to_s3_config' || top === 's3_to_s3_config' ? p.split('.')[1] : top)
      return { path: p, vals, differs, missing, edited, label: info?.label, section: section.charAt(0).toUpperCase() + section.slice(1) }
    })
  }, [cols, fieldInfo])

  const visible = rows.filter((r) => (!onlyDiff || r.differs || r.edited.some(Boolean)) && (!q || `${r.path} ${r.label || ''} ${r.vals.map(show).join(' ')}`.toLowerCase().includes(q.toLowerCase())))
  const sections = useMemo(() => {
    const m = new Map<string, typeof visible>()
    visible.forEach((r) => m.set(r.section, [...(m.get(r.section) || []), r]))
    return [...m.entries()]
  }, [visible])
  const stats = useMemo(() => ({
    total: rows.length, differ: rows.filter((r) => r.differs).length, missing: rows.filter((r) => r.missing).length,
    similarity: cols.map((_, i) => rows.length ? Math.round(100 * rows.filter((r) => same(r.vals[i], r.vals[base])).length / rows.length) : 100),
  }), [rows, cols, base])
  const changes = cols.map((c) => diffPaths(c.orig, c.cfg))
  const changedCols = cols.filter((_, i) => changes[i].length)
  const gateItems = useMemo(() => cols.map((c) => ({ key: c.id, config: c.cfg, framework: c.fw, row: { ...c.full.row } })), [cols])
  const gate = useInsertGate(gateItems)

  const setVal = (ci: number, path: string, v: any) => setCols((cs) => cs.map((c, i) => (i === ci ? { ...c, cfg: v === undefined ? unsetPath(c.cfg, path) : setPath(c.cfg, path, v) } : c)))
  const copyAcross = (from: number, path: string) => {
    const v = getPath(cols[from].cfg, path)
    setCols((cs) => cs.map((c, i) => (i === from ? c : { ...c, cfg: v === undefined ? unsetPath(c.cfg, path) : setPath(c.cfg, path, deepClone(v)) })))
    toast.success(`Copied ${path.split('.').pop()} to ${cols.length - 1} other config${cols.length > 2 ? 's' : ''}`)
  }
  const matchBase = (ci: number) => {
    const b = cols[base]
    setCols((cs) => cs.map((c, i) => {
      if (i !== ci) return c
      let cfg = c.cfg
      rows.filter((r) => r.differs).forEach((r) => { const v = getPath(b.cfg, r.path); cfg = v === undefined ? unsetPath(cfg, r.path) : setPath(cfg, r.path, deepClone(v)) })
      return { ...c, cfg }
    }))
  }

  const save = async () => {
    setSaving(true)
    try {
      const items = changedCols.map((c) => ({ workflow_nm: c.full.row.workflow_nm, mapping_nm: c.full.row.mapping_nm, job_nm: c.full.row.job_nm, subject_area: c.full.row.subject_area, is_active: c.full.row.is_active, start_time: c.full.row.start_time, end_time: c.full.row.end_time, config: c.cfg, framework: c.fw, connection: c.full.row.connection, expected_last_upd: c.full.row.last_upd_iso }))
      const r = await api<{ applied: boolean; results: { ok: boolean; error?: string }[] }>('/studio/configs/bulk', { body: { op: 'update', items, dry_run: false, atomic: true } })
      if (!r.applied) throw new Error(r.results.find((x) => !x.ok)?.error || 'Nothing was saved')
      toast.success(`Saved ${items.length} config${items.length > 1 ? 's' : ''}`)
      qc.invalidateQueries({ queryKey: ['studio-configs'] })
      setReview(false)
      await load(cols.map((c) => ({ workflow_nm: c.full.row.workflow_nm, mapping_nm: c.full.row.mapping_nm, job_nm: c.full.row.job_nm, connection: c.full.row.connection })))
    } catch (e) { toast.error((e as Error).message) } finally { setSaving(false) }
  }
  const updateSql = () => script('update', changedCols.map((c) => ({ ...c.full.row, config: c.cfg })), { table: 'CHARTER.INFA_PROCESS_METADATA_CFG', chunkSize: reg?.sql_chunk_size || 3999, header: `Compare room changes for ${env}` })

  if (!cols.length) {
    return (
      <div>
        <PageHeader title="Compare configs" description="Two or three configs side by side. Differences are highlighted." />
        <Card>{loading ? <div className="p-10 text-center text-ink-3">Loading…</div> : <ConfigPicker max={3} hint="Pick 2 or 3" actionLabel="Compare" onPick={(r) => r.length < 2 ? toast.error('Pick at least two configs') : load(r.map((x) => ({ workflow_nm: x.workflow_nm, mapping_nm: x.mapping_nm, job_nm: x.job_nm, connection: x.connection })))} />}</Card>
      </div>
    )
  }

  const grid = { gridTemplateColumns: `minmax(200px,0.8fr) repeat(${cols.length}, minmax(0,1fr))` }
  return (
    <div className="pb-24">
      <PageHeader title="Compare configs" description={<span>{stats.total} keys compared · <b className="text-warn">{stats.differ} differ</b> · {stats.missing} missing in at least one</span>}
        actions={<Button icon={<RefreshCcw className="h-4 w-4" />} onClick={() => setCols([])}>Pick other configs</Button>} />
      {new Set(cols.map((c) => c.fw)).size > 1 && <p className="mb-4 rounded-xl bg-warn/10 px-4 py-2.5 text-[13px] text-warn">These configs belong to different frameworks, so most keys won’t line up.</p>}

      <div className="sticky top-16 z-20 -mx-1 mb-4 px-1 pt-1">
        <div className="grid gap-3 rounded-2xl border border-line bg-surface/95 p-3 shadow-card backdrop-blur" style={grid}>
          <div className="flex flex-col justify-center gap-2">
            <div className="relative"><Search className="pointer-events-none absolute left-2.5 top-1/2 h-4 w-4 -translate-y-1/2 text-ink-3" /><Input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Find a key or value" className="h-9 pl-8" aria-label="Find a key" /></div>
            <Switch checked={onlyDiff} onChange={setOnlyDiff} label="Only differences" />
          </div>
          {cols.map((c, i) => {
            const l = gate.results[c.id]
            return (
              <div key={c.id} className={cn('relative min-w-0 overflow-hidden rounded-xl border p-3', i === base ? 'border-brand-500/50 bg-brand-50/60' : 'border-line')} data-testid={`compare-col-${i}`}>
                <span className={cn('absolute inset-x-0 top-0 h-1', COL_TONE[i])} />
                <div className="flex items-center gap-1.5">
                  <Badge tone={c.fw === 'eh' ? 'brand' : 'info'}>{c.fw === 'eh' ? 'EH' : 'Files export'}</Badge>
                  {i === base ? <Badge tone="navy"><Crown className="h-3 w-3" />Base</Badge> : <button className="link text-[12px]" onClick={() => setBase(i)}>Make base</button>}
                  {l && (l.counts.error ? <Badge tone="bad" dot>{l.counts.error} err</Badge> : <Badge tone="ok" dot>valid</Badge>)}
                </div>
                <div className="mt-1.5 truncate font-mono text-[12.5px] font-bold" title={c.full.row.mapping_nm}>{c.full.row.mapping_nm}</div>
                <div className="truncate text-[12px] text-ink-3">{c.full.row.job_nm} · updated {timeAgo(c.full.row.last_upd_dttm)}</div>
                {i !== base && <div className="mt-2 flex items-center gap-2"><div className="h-1.5 flex-1 overflow-hidden rounded-full bg-sunken"><div className="h-full rounded-full bg-brand-500 transition-[width] duration-500" style={{ width: `${stats.similarity[i]}%` }} /></div><span className="text-[12px] tabular text-ink-3">{stats.similarity[i]}% same as base</span></div>}
                <div className="mt-2 flex flex-wrap gap-1">
                  {changes[i].length > 0 && <Badge tone="warn">{changes[i].length} edited</Badge>}
                  {canEdit && i !== base && <Button size="sm" variant="ghost" icon={<ArrowLeftRight className="h-3.5 w-3.5" />} onClick={() => matchBase(i)} title="Copy every differing value from the base">Match base</Button>}
                  {changes[i].length > 0 && <Button size="sm" variant="ghost" icon={<Undo2 className="h-3.5 w-3.5" />} onClick={() => setCols((cs) => cs.map((x, j) => (j === i ? { ...x, cfg: deepClone(x.orig) } : x)))}>Reset</Button>}
                  <Button size="sm" variant="ghost" icon={<FlaskConical className="h-3.5 w-3.5" />} onClick={() => setTesting(c)} aria-label="Test run">Test</Button>
                  <Button size="sm" variant="ghost" icon={<ExternalLink className="h-3.5 w-3.5" />} onClick={() => nav(editHref({ ...c.full.row, framework: c.fw }))} aria-label="Open in editor" />
                </div>
              </div>
            )
          })}
        </div>
      </div>

      {!visible.length ? <EmptyState icon={<Columns3 />} title={onlyDiff ? 'These configs are identical' : 'No keys match'} body={onlyDiff ? 'Turn off “Only differences” to see every key.' : 'Try another search.'} /> : (
        <div className="space-y-3" data-testid="compare-grid">
          {sections.map(([sec, rs]) => (
            <Card key={sec} className="overflow-hidden">
              <button className="flex w-full items-center gap-2 px-4 py-2.5 text-left text-[13.5px] font-bold hover:bg-sunken/60 cursor-pointer" onClick={() => setClosed((s) => { const n = new Set(s); n.has(sec) ? n.delete(sec) : n.add(sec); return n })} aria-expanded={!closed.has(sec)}>
                <ChevronDown className={cn('h-4 w-4 text-ink-3 transition-transform', closed.has(sec) && '-rotate-90')} />{sec}
                <span className="text-[12px] font-medium text-ink-3">{rs.length} key{rs.length > 1 ? 's' : ''}{rs.some((r) => r.differs) && ` · ${rs.filter((r) => r.differs).length} differ`}</span>
              </button>
              {!closed.has(sec) && rs.map((r) => (
                <div key={r.path} className={cn('grid gap-3 border-t border-line px-4 py-2', r.differs && 'bg-warn/[0.035]')} style={grid} data-testid={`compare-row-${r.path}`}>
                  <div className="min-w-0">
                    <div className="truncate text-[13px] font-medium">{r.label || r.path.split('.').pop()}</div>
                    <div className="truncate font-mono text-[12px] text-ink-3" title={r.path}>{r.path}</div>
                    {r.differs && <Badge tone="warn" className="mt-1">differs</Badge>}
                  </div>
                  {cols.map((c, ci) => {
                    const v = r.vals[ci]
                    const isEditing = editing?.col === ci && editing.path === r.path
                    const diffBase = !same(v, r.vals[base])
                    return (
                      <div key={c.id} className={cn('group relative min-w-0 rounded-lg px-2 py-1.5 ring-1 ring-inset', r.edited[ci] ? 'bg-brand-50 ring-brand-500/40' : diffBase ? 'bg-warn/10 ring-warn/30' : 'ring-transparent')}>
                        {isEditing ? <CellEditor value={v} onCancel={() => setEditing(null)} onSave={(nv) => { setVal(ci, r.path, nv); setEditing(null) }} /> : (
                          <>
                            <div className={cn('max-h-28 overflow-auto break-words font-mono text-[12px] [overflow-wrap:anywhere] scroll-thin', v === undefined && 'italic text-ink-3')}>{v === undefined ? 'not set' : show(v) === '' ? <span className="text-ink-3">(empty)</span> : show(v)}</div>
                            {r.edited[ci] && <div className="mt-0.5 text-[12px] font-semibold text-brand-600">edited · was {show(getPath(c.orig, r.path)) || 'not set'}</div>}
                            {canEdit && (
                              <div className="absolute right-1 top-1 flex gap-0.5 rounded-md bg-surface/95 opacity-0 shadow-card transition-opacity group-hover:opacity-100 group-focus-within:opacity-100">
                                <button className="rounded p-1 text-ink-3 hover:text-ink cursor-pointer" aria-label={`Edit ${r.path} in ${c.full.row.mapping_nm}`} onClick={() => setEditing({ col: ci, path: r.path })}><Pencil className="h-3.5 w-3.5" /></button>
                                {cols.length > 1 && <button className="rounded p-1 text-ink-3 hover:text-brand-600 cursor-pointer" aria-label={`Copy ${r.path} to the others`} title="Use this value in the other configs" onClick={() => copyAcross(ci, r.path)}><Copy className="h-3.5 w-3.5" /></button>}
                                {r.edited[ci] && <button className="rounded p-1 text-ink-3 hover:text-ink cursor-pointer" aria-label="Undo" onClick={() => setVal(ci, r.path, deepClone(getPath(c.orig, r.path)))}><Undo2 className="h-3.5 w-3.5" /></button>}
                                {v !== undefined && <button className="rounded p-1 text-ink-3 hover:text-bad cursor-pointer" aria-label={`Remove ${r.path}`} onClick={() => setVal(ci, r.path, undefined)}><Trash2 className="h-3.5 w-3.5" /></button>}
                              </div>
                            )}
                          </>
                        )}
                      </div>
                    )
                  })}
                </div>
              ))}
            </Card>
          ))}
        </div>
      )}

      {changedCols.length > 0 && (
        <div className="fixed inset-x-0 bottom-0 z-30 border-t border-line bg-surface/90 backdrop-blur-md lg:left-[var(--sb,256px)]">
          <div className="mx-auto flex max-w-[1480px] flex-wrap items-center gap-3 px-4 py-3 sm:px-6 lg:px-8">
            <span className="text-[13px] font-semibold text-warn">{changes.reduce((a, c) => a + c.length, 0)} change(s) in {changedCols.length} config{changedCols.length > 1 ? 's' : ''}</span>
            <div className="ml-auto flex gap-2">
              <Button icon={<X className="h-4 w-4" />} onClick={() => setCols((cs) => cs.map((c) => ({ ...c, cfg: deepClone(c.orig) })))}>Discard all</Button>
              <Button icon={<Download className="h-4 w-4" />} disabled={!gate.ok} onClick={() => downloadText(`compare_update_${changedCols.length}_${stamp()}.sql`, updateSql())}>Download UPDATE SQL</Button>
              {canEdit && <Button variant="primary" icon={<Save className="h-4 w-4" />} disabled={!gate.ok} onClick={() => setReview(true)} data-testid="compare-review">Review and save</Button>}
            </div>
          </div>
          {gate.blocked.length > 0 && <div className="mx-auto max-w-[1480px] px-4 pb-3 sm:px-6 lg:px-8"><InsertGateBanner blocked={gate.blocked} results={gate.results} names={(k) => cols.find((c) => c.id === k)?.full.row.mapping_nm || k} /></div>}
        </div>
      )}

      <Modal open={review} onClose={() => setReview(false)} size="lg" title={`Save ${changedCols.length} config${changedCols.length > 1 ? 's' : ''} in ${env}?`}
        description="Each config is checked against its last-updated time, so nobody else's change is overwritten."
        footer={<><Button onClick={() => setReview(false)}>Cancel</Button><Button variant="primary" loading={saving} onClick={save} data-testid="compare-save">Save changes</Button></>}>
        <div className="space-y-4">{cols.map((c, i) => changes[i].length ? (
          <div key={c.id}><div className="mb-1.5 font-mono text-[13px] font-bold">{c.full.row.mapping_nm}</div><JsonDiff before={c.orig} after={c.cfg} paths={changes[i]} /></div>
        ) : null)}</div>
      </Modal>
      {testing && <TestRunDrawer open onClose={() => setTesting(null)} config={testing.cfg} row={testing.full.row} framework={testing.fw} connection={testing.full.row.connection} title={<>Test run <span className="font-mono text-[14px] font-medium text-ink-3">{testing.full.row.mapping_nm}</span></>} />}
    </div>
  )
}
