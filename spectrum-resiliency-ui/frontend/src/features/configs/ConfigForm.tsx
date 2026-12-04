/* eslint-disable @typescript-eslint/no-explicit-any */
// A config edited as a form (not JSON), inside a drawer. Used by multi-create
// and the pipeline builder; the full-page editor has the same behaviour.
import { useEffect, useMemo, useState } from 'react'
import { AlertTriangle, CheckCircle2, ChevronDown, FileJson, ListChecks, Sparkles, Wand2 } from 'lucide-react'
import { api } from '@/lib/api'
import { getPath, isEmpty, setPath, unsetPath } from '@/lib/paths'
import { applyDerivations, completeness, derivedValue, fieldApplies, initialPins, isVisible, listPins, modeBlock, resolveDefault, type Field, type ListChange, type Fw, type Identity, type Section } from '@/lib/registry'
import { cn } from '@/lib/utils'
import { Badge, Button, Input } from '@/components/ui/core'
import { CodeEditor } from '@/components/ui/extras'
import { Drawer } from '@/components/ui/overlay'
import { DqBuilder } from './DqBuilder'
import { FieldInput, FieldLabel, ObjectListEditor, SelectListEditor } from './fields'
import { useRegistry, type LintResult } from './hooks'
import { fieldMark } from './aiGenerate'

export type FormValue = { cfg: any; ident: Identity; pins: Set<string> }

export function ConfigFormDrawer({ open, onClose, fw, value, onApply, title, readOnly, marks }: {
  open: boolean; onClose: () => void; fw: Fw; value: FormValue | null; onApply?: (v: FormValue) => void; title?: string; readOnly?: boolean
  /** an AI draft: which fields the model filled (path -> its value as JSON) and which ones it was unsure about */
  marks?: { ai: Record<string, string>; unsure: string[] }
}) {
  const { data: reg } = useRegistry()
  const fwReg = reg?.frameworks[fw]
  const [cfg, setCfg] = useState<any>(null)
  const [ident, setIdent] = useState<Identity | null>(null)
  const [pins, setPins] = useState<Set<string>>(new Set())
  const [derived, setDerived] = useState<Set<string>>(new Set())
  const [section, setSection] = useState<string>('')
  const [adv, setAdv] = useState(false)
  const [json, setJson] = useState<{ text: string; err?: string } | null>(null)
  const [lint, setLint] = useState<LintResult | null>(null)

  useEffect(() => {
    if (!open || !value || !fwReg || !reg) return
    // a value that differs from the convention (typed earlier, e.g. an S3 path) stays as typed when the form is reopened
    const kept = new Set([...value.pins, ...[...initialPins(fwReg, reg, value.cfg, value.ident)].filter((p) => !p.startsWith('@'))])
    const r = applyDerivations(fwReg, reg, value.cfg, value.ident, kept)
    setCfg(r.cfg); setIdent({ ...value.ident, ...(r.identity as Identity) }); setPins(kept); setDerived(r.derived)
    setSection(''); setAdv(false); setJson(null)
  }, [open, value, fwReg, reg])

  useEffect(() => {
    if (!cfg || !ident) return
    const t = setTimeout(() => {
      api<{ results: LintResult[] }>('/studio/lint', { body: { items: [{ config: cfg, framework: fw, row: { ...ident } }] } }).then((r) => setLint(r.results[0])).catch(() => undefined)
    }, 400)
    return () => clearTimeout(t)
  }, [cfg, ident, fw])

  const commit = (c: any, i: Identity, p: Set<string>) => {
    if (!fwReg || !reg) return
    const r = applyDerivations(fwReg, reg, c, i, p)
    setCfg(r.cfg); setIdent({ ...i, ...(r.identity as Identity) }); setPins(p); setDerived(r.derived)
  }

  const block = fwReg && cfg ? modeBlock(fwReg, cfg) : null
  const sections = useMemo(() => {
    if (!fwReg || !cfg) return [] as { s: Section; fields: Field[] }[]
    return fwReg.sections.filter((s) => s.id !== 'identity' && s.id !== 'mode').map((s) => ({
      s, fields: fwReg.fields.filter((f) => f.section === s.id && fieldApplies(f, fwReg, cfg) && isVisible(f, cfg, block) && (f.status !== 'deprecated' || !isEmpty(getPath(cfg, f.path))) && f.path !== 'mode'),
    })).filter((x) => x.fields.length)
  }, [fwReg, cfg, block])
  const issues = new Map((lint?.issues || []).filter((i) => i.severity !== 'info').map((i) => [i.path, i]))
  const cur = sections.find((x) => x.s.id === section) || sections[0]
  if (!open) return null
  const comp = fwReg && cfg && ident ? completeness(fwReg, cfg, ident, derived) : null

  const onField = (f: Field, v: any) => {
    const p = new Set(pins)
    if (f.derive || f.derive_fn) p.add(f.path)
    commit(v === undefined ? unsetPath(cfg, f.path) : setPath(cfg, f.path, v), ident!, p)
  }
  const onList = (f: Field, v: any, change?: ListChange) => commit(setPath(cfg, f.path, v), ident!, change ? listPins(pins, f.path, change) : new Set(pins))
  const field = (f: Field) => {
    const v = getPath(cfg, f.path)
    const derivable = !!(f.derive || f.derive_fn)
    const state = { derivable, pinned: pins.has(f.path), derived: derived.has(f.path) && !pins.has(f.path) }
    const id = `cf-${f.path}`
    const wide = ['sql', 'json', 'object_list'].includes(f.type) || ['select_list', 'destinations', 'purge_rules', 'dq_builder'].includes(f.widget || '') || f.type === 'email_csv'
    let input: React.ReactNode
    if (f.widget === 'dq_builder') input = <DqBuilder config={cfg} library={reg!.rules} initialParse={null} readOnly={readOnly} onSql={(sql) => commit(setPath(cfg, 'dq_sql', sql), ident!, pins)} />
    else if (f.widget === 'select_list') input = <SelectListEditor value={v} onChange={(x) => onField(f, x)} sourceTable={getPath(cfg, `${block}.source.table`)} watermark={getPath(cfg, `${block}.source.watermark_column`)} />
    else if (f.type === 'object_list' && f.item_fields?.length) {
      const dk = new Set<string>()
      ;(Array.isArray(v) ? v : []).forEach((_: any, i: number) => f.item_fields!.forEach((it) => { if (it.derive && !pins.has(`${f.path}[${i}].${it.key}`)) dk.add(`${i}.${it.key}`) }))
      input = <ObjectListEditor value={v} onChange={(x, ch) => onList(f, x, ch)} items={f.item_fields} derivedKeys={dk} compact={f.item_fields.length > 2} />
    } else input = <FieldInput field={f} value={v} id={id} onChange={(x) => onField(f, x)} fallback={reg && f.type === 'email' ? String(resolveDefault(f, reg) ?? '') : undefined} ctx={{ schema: getPath(cfg, f.path.startsWith('target') ? 'target.schema' : 'source.schema') || getPath(cfg, 'target.schema'), table: f.path === 'target.partition_key' ? getPath(cfg, 'target.table') : getPath(cfg, 'source.table') }} />
    const issue = issues.get(f.path)
    const mark = fieldMark(marks, f.path, cfg)
    return (
      <div key={f.path} className={cn(wide && 'md:col-span-2', mark === 'unsure' && 'rounded-xl bg-warn/[0.07] p-2 ring-1 ring-inset ring-warn/40')} data-testid={`cf-field-${f.path}`} data-ai-mark={mark || undefined}>
        {f.widget !== 'dq_builder' && <FieldLabel field={f} state={state} htmlFor={id} issue={issue} mark={mark} onUnlink={() => setPins(new Set([...pins, f.path]))} onRelink={() => { const p = new Set(pins); p.delete(f.path); commit(cfg, ident!, p) }} />}
        {input}
        {issue && <p className={cn('mt-1 text-[12px] font-medium', issue.severity === 'error' ? 'text-bad' : 'text-warn')}>{issue.message}</p>}
        {state.pinned && derivable && (() => { const dv = derivedValue(f, fwReg!, reg!, cfg, ident!); return dv !== null && typeof dv !== 'object' && JSON.stringify(dv) !== JSON.stringify(v) ? <p className="mt-1 text-[12px] text-ink-3">Convention: <span className="mono">{String(dv)}</span></p> : null })()}
      </div>
    )
  }
  const errCount = lint?.counts.error || 0

  return (
    <Drawer open={open} onClose={onClose} width="max-w-6xl" title={title || 'Edit config'}
      description={ident ? <span className="font-mono">{ident.mapping_nm || 'new config'}</span> : undefined}
      footer={<>
        <Button variant="ghost" icon={<FileJson className="h-4 w-4" />} onClick={() => setJson(json ? null : { text: JSON.stringify(cfg, null, 2) })}>{json ? 'Back to the form' : 'Edit as JSON'}</Button>
        <span className="mr-auto" />
        <Button onClick={onClose}>Cancel</Button>
        {onApply && !readOnly && <Button variant="primary" disabled={!!json?.err} onClick={() => { onApply({ cfg, ident: ident!, pins }); onClose() }} data-testid="cf-apply">Apply changes</Button>}
      </>}>
      {!cfg || !ident || !fwReg ? null : (
        <div className="space-y-4" data-testid="config-form">
          {comp && (
            <div className="flex flex-wrap items-center gap-4 rounded-2xl bg-gradient-to-r from-brand-500/10 via-cyan-400/10 to-sky-500/10 p-4 ring-1 ring-inset ring-brand-500/15">
              <div className="min-w-[180px] flex-1">
                <div className="flex items-center gap-2 text-[14px] font-bold">{comp.pct >= 100 ? <CheckCircle2 className="h-4 w-4 text-ok" /> : <ListChecks className="h-4 w-4 text-brand-600" />}{comp.pct >= 100 ? 'Every essential is filled' : `${comp.essentials.total - comp.essentials.filled} essential${comp.essentials.total - comp.essentials.filled === 1 ? '' : 's'} left`}</div>
                <div className="mt-2 h-2 overflow-hidden rounded-full bg-surface"><div className="h-full rounded-full bg-gradient-to-r from-brand-500 to-cyan-400 transition-[width] duration-500" style={{ width: `${comp.pct}%` }} /></div>
              </div>
              <span className="inline-flex items-center gap-1.5 text-[12.5px] text-ink-2"><Sparkles className="h-3.5 w-3.5 text-brand-500" />{comp.autoFilled} filled for you</span>
              {errCount ? <Badge tone="bad"><AlertTriangle className="h-3 w-3" />{errCount} error{errCount > 1 ? 's' : ''}</Badge> : lint ? <Badge tone="ok"><CheckCircle2 className="h-3 w-3" />No errors</Badge> : null}
            </div>
          )}
          <div className="grid gap-3 rounded-xl border border-line p-4 md:grid-cols-3">
            {(['workflow_nm', 'mapping_nm', 'job_nm'] as const).map((c) => (
              <label key={c} className="block"><span className="label">{{ workflow_nm: 'Workflow', mapping_nm: 'Mapping', job_nm: 'Job' }[c]}</span>
                <Input value={ident[c] || ''} disabled={readOnly} className="font-mono text-[12.5px]" data-testid={`cf-ident-${c}`} onChange={(e) => commit(cfg, { ...ident, [c]: e.target.value.trim() }, new Set([...pins, `@${c}`]))} /></label>
            ))}
          </div>
          {json ? (
            <div>
              <CodeEditor value={json.text} height="60vh" label="cf-json" onChange={(t) => { try { const p = JSON.parse(t); setJson({ text: t }); setCfg(p) } catch (e) { setJson({ text: t, err: (e as Error).message }) } }} />
              {json.err && <p className="mt-2 text-[12px] text-bad">{json.err}</p>}
            </div>
          ) : (
            <div className="grid gap-4 md:grid-cols-[220px_minmax(0,1fr)]">
              <nav className="space-y-1" aria-label="Sections">
                {sections.map(({ s, fields }) => {
                  const n = fields.filter((f) => issues.has(f.path)).length
                  const missing = comp?.essentials.missing.filter((m) => fields.some((f) => f.path === m.path)).length || 0
                  const active = (cur?.s.id || '') === s.id
                  return (
                    <button key={s.id} onClick={() => { setSection(s.id); setAdv(false) }} data-testid={`cf-section-${s.id}`}
                      className={cn('flex w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-[13px] transition-colors cursor-pointer', active ? 'bg-brand-500 text-white shadow-[0_6px_16px_-8px_rgb(0_115_209/.8)]' : 'hover:bg-brand-50 text-ink-2')}>
                      <span className="flex-1 truncate font-semibold">{s.label}</span>
                      {n > 0 ? <span className={cn('rounded-full px-1.5 text-[12px] font-bold', active ? 'bg-white/25' : 'bg-bad/15 text-bad')}>{n}</span>
                        : missing > 0 ? <span className={cn('h-2 w-2 rounded-full', active ? 'bg-white' : 'bg-warn')} title={`${missing} essential(s) missing`} />
                        : <CheckCircle2 className={cn('h-3.5 w-3.5', active ? 'text-white/80' : 'text-ok/70')} />}
                    </button>
                  )
                })}
              </nav>
              {cur && (() => {
                const major = cur.fields.filter((f) => f.tier === 'major')
                const advanced = cur.fields.filter((f) => f.tier !== 'major')
                return (
                  <div className="min-w-0 rounded-xl border border-line p-4">
                    <h3 className="text-[15px] font-bold">{cur.s.label}</h3>
                    {cur.s.description && <p className="mb-3 text-[12.5px] text-ink-3">{cur.s.description}</p>}
                    {major.length > 0 && <div className="grid gap-4 md:grid-cols-2">{major.map(field)}</div>}
                    {!major.length && <p className="mb-2 flex items-center gap-2 text-[12.5px] text-ink-3"><Wand2 className="h-3.5 w-3.5" />Everything here follows your team’s conventions. Open the settings to change any of them.</p>}
                    {advanced.length > 0 && (
                      <div className="mt-4">
                        <button type="button" onClick={() => setAdv(!adv)} className="flex w-full items-center gap-2 rounded-lg border border-dashed border-line px-3 py-2 text-left text-[12.5px] text-ink-3 hover:border-brand-500 hover:text-brand-600 cursor-pointer" aria-expanded={adv} data-testid="cf-advanced">
                          <ChevronDown className={cn('h-4 w-4 transition-transform', adv && 'rotate-180')} /><span className="font-semibold">{adv ? 'Hide' : 'Show'} {advanced.length} more setting{advanced.length > 1 ? 's' : ''}</span>
                        </button>
                        {adv && <div className="mt-4 grid gap-4 md:grid-cols-2 animate-fade-up">{advanced.map(field)}</div>}
                      </div>
                    )}
                  </div>
                )
              })()}
            </div>
          )}
        </div>
      )}
    </Drawer>
  )
}
