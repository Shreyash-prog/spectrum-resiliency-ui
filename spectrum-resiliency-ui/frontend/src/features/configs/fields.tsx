/* eslint-disable @typescript-eslint/no-explicit-any */
import { useState, type ReactNode } from 'react'
import { ArrowDown, ArrowUp, Info, Link2, Link2Off, Plus, RotateCcw, Sparkles, Trash2, Wand } from 'lucide-react'
import { toast } from 'sonner'
import { api } from '@/lib/api'
import { enumOptions, type Field, type ItemField, type ListChange } from '@/lib/registry'
import { cn } from '@/lib/utils'
import { Badge, Button, Input, Segmented, Select, Switch, Tip } from '@/components/ui/core'
import { Combobox } from '@/components/ui/select'
import { CodeEditor } from '@/components/ui/extras'
import { useMetaColumns, useMetaSchemas, useMetaTables } from './hooks'

const EMAIL_RE = /^[A-Za-z0-9._%+'-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$/

export function TokenInput({ value, onChange, placeholder, validate, numeric, mono, id }: {
  value: (string | number)[]; onChange: (v: (string | number)[]) => void; placeholder?: string; validate?: (s: string) => boolean; numeric?: boolean; mono?: boolean; id?: string
}) {
  const [draft, setDraft] = useState('')
  const add = (raw: string) => {
    const parts = raw.split(/[,;\s]+/).map((s) => s.trim()).filter(Boolean)
    if (!parts.length) return
    const next = [...value]
    for (const p of parts) {
      const v = numeric ? Number(p) : p
      if (numeric && !Number.isFinite(v as number)) continue
      if (!next.some((x) => String(x).toLowerCase() === String(v).toLowerCase())) next.push(v)
    }
    onChange(next)
    setDraft('')
  }
  return (
    <div className="input flex h-auto min-h-10 flex-wrap items-center gap-1.5 py-1.5 cursor-text" onClick={(e) => (e.currentTarget.querySelector('input') as HTMLInputElement)?.focus()}>
      {value.map((v, i) => {
        const bad = validate && !validate(String(v))
        return (
          <span key={`${v}-${i}`} className={cn('chip max-w-full', bad ? 'bg-bad/10 text-bad ring-1 ring-bad/30' : 'bg-sunken text-ink-2', mono && 'font-mono font-medium')}>
            <span className="truncate">{String(v)}</span>
            <button type="button" aria-label={`Remove ${v}`} className="rounded hover:text-bad cursor-pointer" onClick={() => onChange(value.filter((_, j) => j !== i))}>×</button>
          </span>
        )
      })}
      <input id={id} value={draft} placeholder={value.length ? '' : placeholder} onChange={(e) => setDraft(e.target.value)}
        onKeyDown={(e) => {
          if (['Enter', ',', 'Tab'].includes(e.key) && draft.trim()) { e.preventDefault(); add(draft) }
          if (e.key === 'Backspace' && !draft && value.length) onChange(value.slice(0, -1))
        }}
        onPaste={(e) => { const t = e.clipboardData.getData('text'); if (/[,;\n]/.test(t)) { e.preventDefault(); add(t) } }}
        onBlur={() => draft.trim() && add(draft)}
        className="min-w-[120px] flex-1 bg-transparent text-[13.5px] outline-none placeholder:text-ink-3" />
    </div>
  )
}

/** Comma-separated email string <-> chips (framework stores "a@x,b@y"). */
export function EmailField({ value, onChange, id }: { value: string; onChange: (v: string) => void; id?: string }) {
  const list = String(value || '').split(',').map((s) => s.trim()).filter(Boolean)
  const bad = list.filter((e) => !EMAIL_RE.test(e)).length
  return (
    <div>
      <TokenInput id={id} value={list} onChange={(v) => onChange(v.join(','))} validate={(s) => EMAIL_RE.test(s)} placeholder="Type or paste addresses" />
      <div className="mt-1 flex justify-between text-[12px] text-ink-3">
        <span>{list.length} recipient{list.length === 1 ? '' : 's'}</span>
        {bad > 0 && <span className="font-semibold text-bad">{bad} invalid</span>}
      </div>
    </div>
  )
}

export function SchemaPicker({ value, onChange, id }: { value: string; onChange: (v: string) => void; id?: string }) {
  const { data, isFetching } = useMetaSchemas()
  return <Combobox id={id} value={value || ''} onChange={(v) => onChange(v.toUpperCase())} loading={isFetching} mono options={(data?.schemas || []).map((s) => ({ value: s }))} placeholder="SCHEMA" />
}

export function TablePicker({ schema, value, onChange, id }: { schema?: string; value: string; onChange: (v: string) => void; id?: string }) {
  const { data, isFetching } = useMetaTables(schema)
  return <Combobox id={id} value={value || ''} onChange={(v) => onChange(v.toUpperCase())} loading={isFetching} mono options={(data?.tables || []).map((t) => ({ value: t }))} placeholder="TABLE_NAME" />
}

export function FqTablePicker({ value, onChange, id }: { value: string; onChange: (v: string) => void; id?: string }) {
  const [schema, table] = String(value || '').includes('.') ? String(value).split('.') : ['CHARTER', String(value || '')]
  return (
    <div className="grid grid-cols-[minmax(110px,0.6fr)_1fr] gap-2">
      <SchemaPicker value={schema} onChange={(s) => onChange(`${s}.${table}`)} />
      <TablePicker id={id} schema={schema} value={table} onChange={(t) => onChange(`${schema}.${t}`)} />
    </div>
  )
}

export function ColumnPicker({ schema, table, value, onChange, id }: { schema?: string; table?: string; value: string; onChange: (v: string) => void; id?: string }) {
  const { data, isFetching } = useMetaColumns(schema, table)
  return <Combobox id={id} value={value || ''} onChange={(v) => onChange(v.toUpperCase())} loading={isFetching} mono
    options={(data?.columns || []).map((c) => ({ value: c.column_name, hint: c.data_type }))} placeholder="COLUMN_NAME" />
}

export function ObjectListEditor({ value, onChange, items, derivedKeys, addTemplates, compact }: {
  value: any[]; onChange: (v: any[], change?: ListChange) => void; items: ItemField[]; derivedKeys?: Set<string>; addTemplates?: { label: string; item: any }[]; compact?: boolean
}) {
  const list = Array.isArray(value) ? value : []
  // `change` tells the parent what happened so it can pin an item value the person typed (see listPins)
  const set = (i: number, k: string, v: any) => onChange(list.map((it, j) => (j === i ? { ...it, [k]: v } : it)), { kind: 'edit', index: i, key: k, value: v })
  const move = (i: number, d: number) => { const n = [...list]; const [x] = n.splice(i, 1); n.splice(i + d, 0, x); onChange(n, { kind: 'move', from: i, to: i + d }) }
  const blank = () => Object.fromEntries(items.filter((f) => f.default !== undefined).map((f) => [f.key, f.default]))
  return (
    <div className="space-y-2">
      {list.map((it, i) => (
        <div key={i} className="rounded-xl border border-line bg-sunken/40 p-3">
          <div className="mb-2 flex items-center justify-between">
            <span className="text-[12px] font-semibold text-ink-3">#{i + 1}{it?.name ? ` ${it.name}` : ''}</span>
            <div className="flex gap-0.5">
              <button type="button" aria-label="Move up" disabled={i === 0} onClick={() => move(i, -1)} className="rounded p-1 text-ink-3 hover:bg-surface disabled:opacity-30 cursor-pointer"><ArrowUp className="h-3.5 w-3.5" /></button>
              <button type="button" aria-label="Move down" disabled={i === list.length - 1} onClick={() => move(i, 1)} className="rounded p-1 text-ink-3 hover:bg-surface disabled:opacity-30 cursor-pointer"><ArrowDown className="h-3.5 w-3.5" /></button>
              <button type="button" aria-label="Remove" onClick={() => onChange(list.filter((_, j) => j !== i), { kind: 'remove', index: i })} className="rounded p-1 text-ink-3 hover:bg-bad/10 hover:text-bad cursor-pointer"><Trash2 className="h-3.5 w-3.5" /></button>
            </div>
          </div>
          <div className={cn('grid gap-2', compact ? 'grid-cols-1 sm:grid-cols-3' : 'grid-cols-1 sm:grid-cols-2')}>
            {items.map((f) => {
              const v = it?.[f.key]
              const auto = derivedKeys?.has(`${i}.${f.key}`)
              return (
                <label key={f.key} className="block">
                  <span className="mb-1 flex items-center gap-1 text-[12px] font-semibold text-ink-3">{f.label}{f.required && <span className="text-bad">*</span>}{auto && <Sparkles className="h-3 w-3 text-brand-500" aria-label="auto-filled" />}</span>
                  {f.type === 'boolean' ? <Switch checked={!!v} onChange={(b) => set(i, f.key, b)} />
                    : f.enum ? (
                      <Select value={v ?? ''} onChange={(e) => set(i, f.key, e.target.value)} className="h-9 text-[13px]">
                        <option value="">-</option>{enumOptions(f.enum).map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
                      </Select>)
                    : f.type === 'string_list' ? <TokenInput value={Array.isArray(v) ? v : []} onChange={(x) => set(i, f.key, x)} mono />
                    : f.type === 'integer' || f.type === 'number' ? <Input type="number" value={v ?? ''} onChange={(e) => set(i, f.key, e.target.value === '' ? undefined : Number(e.target.value))} className="h-9 text-[13px]" />
                    : <Input value={v ?? ''} onChange={(e) => set(i, f.key, e.target.value)} className="h-9 font-mono text-[12.5px]"
                        list={f.suggest?.length ? `ol-${f.key}-${i}` : undefined} data-testid={`ol-${i}-${f.key}`} />}
                  {f.suggest?.length ? <datalist id={`ol-${f.key}-${i}`}>{f.suggest.map((o) => <option key={o} value={o} />)}</datalist> : null}
                </label>
              )
            })}
          </div>
        </div>
      ))}
      <div className="flex flex-wrap gap-2">
        <Button type="button" size="sm" icon={<Plus className="h-3.5 w-3.5" />} onClick={() => onChange([...list, blank()])}>Add</Button>
        {addTemplates?.map((t) => <Button key={t.label} type="button" size="sm" variant="subtle" icon={<Plus className="h-3.5 w-3.5" />} onClick={() => onChange([...list, t.item])}>{t.label}</Button>)}
      </div>
    </div>
  )
}

export function SelectListEditor({ value, onChange, sourceTable, watermark }: { value: any[]; onChange: (v: any[]) => void; sourceTable?: string; watermark?: string }) {
  const [busy, setBusy] = useState(false)
  const list = Array.isArray(value) ? value : []
  const infer = async () => {
    if (!sourceTable) return toast.error('Pick the source table first')
    setBusy(true)
    try {
      const r = await api<{ columns: { expr: string; alias: string; data_type?: string }[] }>('/s3-configs/infer-select', { query: { source_table: sourceTable } })
      onChange(r.columns.map((c) => ({ expr: c.expr, alias: c.alias })))
      toast.success(`Loaded ${r.columns.length} columns - dates wrapped in TO_CHAR`)
    } catch (e) { toast.error((e as Error).message) } finally { setBusy(false) }
  }
  const aliases = list.map((c) => String(c?.alias || '').toUpperCase())
  const dupes = new Set(aliases.filter((a, i) => a && aliases.indexOf(a) !== i))
  const hasWm = !watermark || aliases.includes(watermark.toUpperCase())
  return (
    <div>
      <div className="mb-2 flex flex-wrap items-center gap-2">
        <Button type="button" size="sm" variant="subtle" icon={<Wand className="h-3.5 w-3.5" />} loading={busy} onClick={infer}>Infer from table</Button>
        <span className="text-[12px] text-ink-3">{list.length} column{list.length === 1 ? '' : 's'}</span>
        {!hasWm && <Badge tone="warn">Watermark {watermark} is not exported</Badge>}
        {dupes.size > 0 && <Badge tone="bad">Duplicate alias: {[...dupes].join(', ')}</Badge>}
      </div>
      <div className="max-h-[340px] overflow-y-auto rounded-xl border border-line scroll-thin">
        <table className="w-full text-[12.5px]">
          <thead className="sticky top-0 bg-sunken text-left text-[12px] text-ink-3"><tr><th className="px-2 py-1.5 w-8">#</th><th className="px-2 py-1.5">Expression</th><th className="px-2 py-1.5">Alias (file header)</th><th className="w-16" /></tr></thead>
          <tbody>
            {list.map((c, i) => (
              <tr key={i} className="border-t border-line">
                <td className="px-2 text-ink-3 tabular">{i + 1}</td>
                <td className="px-1 py-1"><input aria-label={`Expression ${i + 1}`} value={c?.expr ?? ''} onChange={(e) => onChange(list.map((x, j) => (j === i ? { ...x, expr: e.target.value } : x)))} className="w-full rounded-md bg-transparent px-1.5 py-1 font-mono outline-none focus:bg-surface focus:ring-1 focus:ring-brand-500" /></td>
                <td className="px-1 py-1"><input aria-label={`Alias ${i + 1}`} value={c?.alias ?? ''} onChange={(e) => onChange(list.map((x, j) => (j === i ? { ...x, alias: e.target.value.toUpperCase() } : x)))} className={cn('w-full rounded-md bg-transparent px-1.5 py-1 font-mono outline-none focus:bg-surface focus:ring-1 focus:ring-brand-500', dupes.has(String(c?.alias).toUpperCase()) && 'text-bad')} /></td>
                <td className="px-1 text-right">
                  <button type="button" aria-label="Remove column" onClick={() => onChange(list.filter((_, j) => j !== i))} className="rounded p-1 text-ink-3 hover:text-bad cursor-pointer"><Trash2 className="h-3.5 w-3.5" /></button>
                </td>
              </tr>
            ))}
            {!list.length && <tr><td colSpan={4} className="px-3 py-6 text-center text-ink-3">No columns yet - infer them from the source table.</td></tr>}
          </tbody>
        </table>
      </div>
      <Button type="button" size="sm" className="mt-2" icon={<Plus className="h-3.5 w-3.5" />} onClick={() => onChange([...list, { expr: '', alias: '' }])}>Add column</Button>
    </div>
  )
}

export type FieldState = { derived: boolean; pinned: boolean; derivable: boolean }

/** `mark`: 'ai' = this value was filled by the AI draft and not changed since; 'unsure' = the model said it was not sure about it. */
export function FieldLabel({ field, state, onUnlink, onRelink, htmlFor, issue, mark }: { field: Field; state: FieldState; onUnlink: () => void; onRelink: () => void; htmlFor: string; issue?: { severity: string; message: string }; mark?: 'ai' | 'unsure' | null }) {
  return (
    <div className="mb-1.5 flex items-center justify-between gap-2">
      <label htmlFor={htmlFor} className="flex min-w-0 items-center gap-1.5 text-[12.5px] font-semibold text-ink-2">
        <span className="truncate">{field.label}</span>
        {field.required && <span className="text-bad" aria-hidden>*</span>}
        {field.help && <Tip text={field.help}><Info className="h-3.5 w-3.5 text-ink-3" aria-label={field.help} /></Tip>}
        {field.status === 'available' && <Badge tone="info" className="!px-1.5 !py-0 text-[12px]">supported, unused</Badge>}
        {field.status === 'deprecated' && <Badge tone="warn" className="!px-1.5 !py-0 text-[12px]">deprecated</Badge>}
        {field.origin === 'scanner' && <Badge tone="brand" className="!px-1.5 !py-0 text-[12px]">new</Badge>}
        {mark === 'ai' && <span title="Filled by the AI draft. Check it; the mark goes away when you change the value."><Badge tone="brand" className="!px-1.5 !py-0 text-[12px]">AI</Badge></span>}
        {mark === 'unsure' && <span title="The AI was not sure about this value. Check it before you save."><Badge tone="warn" className="!px-1.5 !py-0 text-[12px]">AI unsure</Badge></span>}
        {issue && <span className={cn('h-1.5 w-1.5 rounded-full', issue.severity === 'error' ? 'bg-bad' : 'bg-warn')} title={issue.message} />}
      </label>
      {state.derivable && (state.pinned ? (
        <button type="button" onClick={onRelink} className="inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-[12px] font-semibold text-ink-3 hover:bg-sunken hover:text-brand-600 cursor-pointer" title="Go back to the convention value">
          <RotateCcw className="h-3 w-3" />Re-link
        </button>
      ) : state.derived ? (
        <button type="button" onClick={onUnlink} className="inline-flex items-center gap-1 rounded-md bg-brand-50 px-1.5 py-0.5 text-[12px] font-semibold text-brand-700 hover:bg-brand-100 cursor-pointer" title="Filled from other fields. Click to edit it yourself.">
          <Link2 className="h-3 w-3" />Auto
        </button>
      ) : (
        <span className="inline-flex items-center gap-1 text-[12px] text-ink-3" title="Fills in once its inputs are set"><Link2Off className="h-3 w-3" />waiting</span>
      ))}
    </div>
  )
}

export function FieldInput({ field, value, onChange, id, ctx, fallback }: {
  field: Field; value: any; onChange: (v: any) => void; id: string; ctx: { schema?: string; table?: string; sourceTable?: string; watermark?: string }
  /** the field's default (e.g. the team's From address): offered when the value is empty */
  fallback?: string
}): ReactNode {
  const t = field.type
  const w = field.widget
  const opts = enumOptions(field.enum)
  if (w === 'segmented' || (opts.length > 0 && opts.length <= 3 && t !== 'boolean')) {
    return <Segmented ariaLabel={field.label} value={String(value ?? '')} onChange={(v) => onChange(typeof field.default === 'number' ? Number(v) : v)} options={opts.map((o) => ({ value: o.value, label: o.label }))} />
  }
  if (opts.length) {
    return (
      <Select id={id} value={value === undefined || value === null ? '' : String(value)} onChange={(e) => onChange(e.target.value === '' ? undefined : e.target.value)}>
        <option value="">- not set -</option>
        {opts.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
        {value !== undefined && value !== '' && !opts.some((o) => o.value === String(value)) && <option value={String(value)}>{String(value)} (custom)</option>}
      </Select>
    )
  }
  if (t === 'boolean') return <Switch id={id} checked={value === true || value === 'true'} onChange={onChange} label={value === undefined ? 'not set' : value ? 'Enabled' : 'Disabled'} />
  if (t === 'yn') return <Segmented ariaLabel={field.label} value={String(value ?? '')} onChange={onChange} options={[{ value: 'Y', label: 'Yes' }, { value: 'N', label: 'No' }]} />
  if (t === 'integer' || t === 'number') return <Input id={id} type="number" value={value ?? ''} onChange={(e) => onChange(e.target.value === '' ? undefined : Number(e.target.value))} className="tabular" />
  if (t === 'date') return <Input id={id} type="date" value={value ?? ''} onChange={(e) => onChange(e.target.value || undefined)} />
  if (t === 'email' && !String(value || '').includes(',')) {
    const input = <Input id={id} type="email" value={value ?? ''} onChange={(e) => onChange(e.target.value)} invalid={!!value && !EMAIL_RE.test(value)} placeholder={fallback || undefined} />
    if (value || !fallback) return input
    return (
      <div className="space-y-1">{input}
        <button type="button" className="text-[12px] font-semibold text-brand-600 hover:underline cursor-pointer" onClick={() => onChange(fallback)} data-testid={`use-default-${field.path}`}>Use the default: {fallback}</button>
      </div>
    )
  }
  if (t === 'email_csv' || t === 'email') return <EmailField id={id} value={value ?? ''} onChange={onChange} />
  if (t === 'string_list') return <TokenInput id={id} value={Array.isArray(value) ? value : []} onChange={onChange} mono />
  if (t === 'int_list') return <TokenInput id={id} value={Array.isArray(value) ? value : []} onChange={onChange} numeric mono />
  if (t === 'sql' || t === 'sql_short') return <CodeEditor value={String(value ?? '')} onChange={onChange} lang="sql" height={t === 'sql' ? '220px' : '90px'} label={field.path} />
  if (t === 'json' || t === 'object_list' && !field.item_fields?.length) {
    return <JsonFieldEditor value={value} onChange={onChange} label={field.path} />
  }
  if (w === 'schema') return <SchemaPicker id={id} value={value ?? ''} onChange={onChange} />
  if (w === 'table') return <TablePicker id={id} schema={ctx.schema} value={value ?? ''} onChange={onChange} />
  if (w === 'fq_table') return <FqTablePicker id={id} value={value ?? ''} onChange={onChange} />
  if (w === 'column') return <ColumnPicker id={id} schema={ctx.schema} table={ctx.table} value={value ?? ''} onChange={onChange} />
  const mono = ['path', 's3', 'string'].includes(t) && /dir|path|template|table|schema|recipient|key|glob|column|alias|expr|name_template/.test(field.path)
  return <Input id={id} value={value ?? ''} onChange={(e) => onChange(e.target.value)} className={cn(mono && 'font-mono text-[13px]')} placeholder={field.examples?.[0] != null ? String(field.examples[0]) : undefined} />
}

function JsonFieldEditor({ value, onChange, label }: { value: any; onChange: (v: any) => void; label: string }) {
  const [text, setText] = useState(() => JSON.stringify(value ?? null, null, 2))
  const [err, setErr] = useState<string | null>(null)
  return (
    <div>
      <CodeEditor value={text} lang="json" height="140px" label={label} onChange={(t) => {
        setText(t)
        try { onChange(t.trim() ? JSON.parse(t) : undefined); setErr(null) } catch (e) { setErr((e as Error).message) }
      }} />
      {err && <p className="mt-1 text-[12px] text-bad">{err}</p>}
    </div>
  )
}
