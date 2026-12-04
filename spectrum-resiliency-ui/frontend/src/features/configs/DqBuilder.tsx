/* eslint-disable @typescript-eslint/no-explicit-any */
import { useEffect, useMemo, useRef, useState } from 'react'
import { AlertTriangle, CheckCircle2, Code2, FlaskConical, ListChecks, Pencil, Plus, ScanLine, Sparkles, Trash2, Wand2 } from 'lucide-react'
import { toast } from 'sonner'
import { api } from '@/lib/api'
import type { Rule } from '@/lib/registry'
import { cn, todayIso } from '@/lib/utils'
import { Badge, Button, Field, Input, Segmented, Spinner } from '@/components/ui/core'
import { Modal } from '@/components/ui/overlay'
import { MultiSelect } from '@/components/ui/select'
import { DataTable, type Column } from '@/components/ui/table'
import { CodeEditor } from '@/components/ui/extras'
import { TokenInput } from './fields'
import { useMetaColumns, type DqParse, type DqRule } from './hooks'

type Structure = DqParse['structure']
const CATEGORY_TONE: Record<string, 'brand' | 'ok' | 'warn' | 'bad' | 'info' | 'neutral'> = {
  completeness: 'brand', uniqueness: 'info', domain: 'ok', format: 'warn', temporal: 'neutral', referential: 'info', datatype: 'neutral', exclusion: 'bad', custom: 'neutral',
}

function ruleParams(r: DqRule): string {
  const bits: string[] = []
  if (r.columns?.length) bits.push(r.columns.join(', '))
  else if (r.column) bits.push(r.column + (r.column_b ? ` ≤ ${r.column_b}` : ''))
  if (r.values?.length) bits.push(`in (${r.values.join(', ')})`)
  if (r.min !== undefined || r.max !== undefined) bits.push(`[${r.min ?? ''}, ${r.max ?? ''}]`)
  if (r.length !== undefined) bits.push(`len ${r.length}`)
  if (r.regex) bits.push(`/${r.regex}/`)
  if (r.ref_table) bits.push(`→ ${r.ref_schema}.${r.ref_table}.${r.ref_column}`)
  if (r.rule_id === 'CUSTOM_EXPRESSION' && r.expression) bits.push(r.expression)
  return bits.join(' ')
}

function RuleEditor({ open, onClose, onSave, library, initial, columns }: {
  open: boolean; onClose: () => void; onSave: (r: DqRule) => void; library: Rule[]; initial?: DqRule | null; columns: string[]
}) {
  const [r, setR] = useState<DqRule>({ rule_id: '' })
  const [q, setQ] = useState('')
  const [cat, setCat] = useState('all')
  useEffect(() => { if (open) { setR(initial || { rule_id: '' }); setQ(''); setCat('all') } }, [open, initial])
  const def = library.find((x) => x.id === r.rule_id)
  const cats = ['all', ...new Set(library.map((x) => x.category))]
  const shown = library.filter((x) => (cat === 'all' || x.category === cat) && (!q || `${x.label} ${x.description} ${x.id}`.toLowerCase().includes(q.toLowerCase())))
  const req = def?.requires || []
  const multiCol = req.includes('columns_multi') || def?.expand_columns
  const colOpts = columns.map((c) => ({ value: c }))
  const valid = !!def && req.every((k) => {
    if (k === 'column') return multiCol ? !!(r.columns?.length || r.column) : !!r.column
    if (k === 'columns_multi') return !!r.columns?.length
    if (k === 'values') return !!r.values?.length
    return (r as any)[k] !== undefined && (r as any)[k] !== ''
  })
  const num = (k: keyof DqRule) => (
    <Field label={String(k).replace('_', ' ')} key={k}><Input type="number" value={(r as any)[k] ?? ''} onChange={(e) => setR({ ...r, [k]: e.target.value === '' ? undefined : Number(e.target.value) })} /></Field>
  )
  return (
    <Modal open={open} onClose={onClose} size="lg" title={initial ? 'Edit check' : 'Add a check'} description={def ? def.description : 'Pick what to validate. Rules come from validation_rules.yaml - new rules there show up here automatically.'}
      footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" disabled={!valid} onClick={() => { onSave(r); onClose() }}>{initial ? 'Save check' : 'Add check'}</Button></>}>
      {!def ? (
        <div>
          <div className="mb-3 flex flex-wrap items-center gap-2">
            <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search checks (null, duplicate, date, regex…)" className="max-w-xs" data-autofocus />
            <div className="flex flex-wrap gap-1">{cats.map((c) => <button key={c} onClick={() => setCat(c)} className={cn('rounded-full px-2.5 py-1 text-[12px] font-semibold capitalize cursor-pointer', cat === c ? 'bg-brand-600 text-white' : 'bg-sunken text-ink-2 hover:text-ink')}>{c}</button>)}</div>
          </div>
          <div className="grid max-h-[52vh] grid-cols-1 gap-2 overflow-y-auto pr-1 sm:grid-cols-2 scroll-thin">
            {shown.map((x) => (
              <button key={x.id} onClick={() => setR({ rule_id: x.id })} className="rounded-xl border border-line p-3 text-left hover:border-brand-500 hover:bg-brand-50/40 cursor-pointer">
                <div className="flex items-center justify-between gap-2"><span className="text-[13.5px] font-bold">{x.label}</span><Badge tone={CATEGORY_TONE[x.category] || 'neutral'}>{x.category}</Badge></div>
                <p className="mt-1 text-[12.5px] text-ink-3 line-clamp-2">{x.description}</p>
              </button>
            ))}
          </div>
        </div>
      ) : (
        <div className="space-y-4">
          <div className="flex items-center gap-2"><Badge tone={CATEGORY_TONE[def.category] || 'neutral'}>{def.category}</Badge><span className="font-bold">{def.label}</span>
            {!initial && <button className="link ml-auto text-[12.5px] cursor-pointer" onClick={() => setR({ rule_id: '' })}>Change type</button>}</div>
          <div className="grid gap-4 sm:grid-cols-2">
            {req.includes('column') && !multiCol && <Field label="Column" className="sm:col-span-2"><MultiSelect options={colOpts} value={r.column ? [r.column] : []} onChange={(v) => setR({ ...r, column: v[v.length - 1] })} placeholder="Pick a column" /></Field>}
            {multiCol && <Field label={def.expand_columns ? 'Columns (one check per column)' : 'Columns (checked together)'} className="sm:col-span-2" hint={columns.length ? undefined : 'Column list unavailable - type names below'}>
              {columns.length ? <MultiSelect options={colOpts} value={r.columns || (r.column ? [r.column] : [])} onChange={(v) => setR({ ...r, columns: v, column: undefined })} placeholder="Pick columns" maxChips={4} />
                : <TokenInput value={r.columns || []} onChange={(v) => setR({ ...r, columns: v.map((x) => String(x).toUpperCase()) })} mono />}
            </Field>}
            {req.includes('column_b') && <Field label="Must be on or before"><MultiSelect options={colOpts} value={r.column_b ? [r.column_b] : []} onChange={(v) => setR({ ...r, column_b: v[v.length - 1] })} /></Field>}
            {req.includes('values') && <Field label="Values" className="sm:col-span-2" hint="Numbers stay unquoted; text is quoted"><TokenInput value={r.values || []} onChange={(v) => setR({ ...r, values: v.map((x) => (/^-?\d+(\.\d+)?$/.test(String(x)) ? Number(x) : x)) })} mono /></Field>}
            {req.includes('min') && num('min')}
            {req.includes('max') && num('max')}
            {req.includes('length') && num('length')}
            {req.includes('precision') && num('precision')}
            {req.includes('scale') && num('scale')}
            {req.includes('regex') && <Field label="Regular expression" className="sm:col-span-2"><Input className="font-mono" value={r.regex || ''} onChange={(e) => setR({ ...r, regex: e.target.value })} /></Field>}
            {req.includes('min_date') && <Field label="From date"><Input type="date" value={r.min_date || ''} onChange={(e) => setR({ ...r, min_date: e.target.value })} /></Field>}
            {req.includes('max_date') && <Field label="To date"><Input type="date" value={r.max_date || ''} onChange={(e) => setR({ ...r, max_date: e.target.value })} /></Field>}
            {req.includes('ref_schema') && <Field label="Reference schema"><Input className="font-mono" value={r.ref_schema || ''} onChange={(e) => setR({ ...r, ref_schema: e.target.value.toUpperCase() })} /></Field>}
            {req.includes('ref_table') && <Field label="Reference table"><Input className="font-mono" value={r.ref_table || ''} onChange={(e) => setR({ ...r, ref_table: e.target.value.toUpperCase() })} /></Field>}
            {req.includes('ref_column') && <Field label="Reference column"><Input className="font-mono" value={r.ref_column || ''} onChange={(e) => setR({ ...r, ref_column: e.target.value.toUpperCase() })} /></Field>}
            {req.includes('expression') && <Field label="Fails when (Oracle predicate)" className="sm:col-span-2"><CodeEditor value={r.expression || ''} onChange={(v) => setR({ ...r, expression: v })} lang="sql" height="90px" /></Field>}
            <Field label="Error code" hint={req.includes('error_code') ? undefined : `Default: ${def.error_code}`}><Input className="font-mono" value={r.error_code || ''} onChange={(e) => setR({ ...r, error_code: e.target.value.toUpperCase().replace(/\s+/g, '_') })} placeholder={def.error_code} /></Field>
            <Field label="Error message" hint={req.includes('error_msg') ? undefined : `Default: ${def.error_msg}`}><Input value={r.error_msg || ''} onChange={(e) => setR({ ...r, error_msg: e.target.value })} placeholder={def.error_msg} /></Field>
          </div>
          {multiCol && def.expand_columns && (r.columns?.length || 0) > 1 && (r.error_code || r.error_msg) && <p className="text-[12px] text-warn">Custom code and message apply only when a single column is selected.</p>}
          <div className="rounded-xl bg-sunken p-3"><div className="mb-1 text-[12px] font-semibold text-ink-3">Fails when</div><code className="mono break-all text-ink-2">{def.sql_check}</code></div>
        </div>
      )}
    </Modal>
  )
}

function SampleRun({ open, onClose, config }: { open: boolean; onClose: () => void; config: any }) {
  const [start, setStart] = useState(todayIso())
  const [end, setEnd] = useState(todayIso())
  const [size, setSize] = useState(1000)
  const [state, setState] = useState<{ status: string; result?: any; error?: string; message?: string } | null>(null)
  const timer = useRef<number>()
  useEffect(() => () => window.clearTimeout(timer.current), [])
  const run = async () => {
    setState({ status: 'queued' })
    try {
      const { job_id } = await api<{ job_id: string }>('/dq-sample/start', { body: { payload: config, window_start: start, window_end: end, sample_size: size } })
      const poll = async () => {
        const s = await api<any>(`/dq-sample/status/${job_id}`)
        setState(s)
        if (s.status === 'queued' || s.status === 'running') timer.current = window.setTimeout(poll, 2000)
      }
      poll()
    } catch (e) { setState({ status: 'failed', error: (e as Error).message }) }
  }
  const res = state?.result
  return (
    <Modal open={open} onClose={onClose} size="lg" title="Test the DQ SQL on sample data" description="Runs the current SQL against a capped sample of the source table. Nothing is written.">
      <div className="flex flex-wrap items-end gap-3">
        <Field label="Window start"><Input type="date" value={start} onChange={(e) => setStart(e.target.value)} /></Field>
        <Field label="Window end (exclusive)"><Input type="date" value={end} onChange={(e) => setEnd(e.target.value)} /></Field>
        <Field label="Sample rows"><Input type="number" min={100} max={50000} value={size} onChange={(e) => setSize(Number(e.target.value))} className="w-28" /></Field>
        <Button variant="primary" icon={<FlaskConical className="h-4 w-4" />} loading={state?.status === 'queued' || state?.status === 'running'} onClick={run}>Run sample</Button>
      </div>
      {state && !res && state.status !== 'failed' && <div className="mt-5 flex items-center gap-2 text-[13px] text-ink-3"><Spinner />{state.message || 'Queued…'}</div>}
      {state?.status === 'failed' && <p className="mt-5 rounded-lg bg-bad/10 px-3 py-2 text-[13px] text-bad">{state.error}</p>}
      {res && (
        <div className="mt-5 space-y-4">
          <div className="grid grid-cols-3 gap-3">
            {[['Rows checked', res.rows_returned], ['Failing', res.failing], ['Fail rate', `${res.fail_rate_pct}%`]].map(([l, v]) => (
              <div key={l as string} className="rounded-xl bg-sunken p-3"><div className="text-[12px] text-ink-3">{l}</div><div className="text-[22px] font-extrabold tabular">{v}</div></div>
            ))}
          </div>
          <div>
            <div className="mb-2 text-[13px] font-bold">Failures by error code</div>
            {(res.errors_by_code || []).map((e: any) => {
              const pct = res.failing ? (e.count / res.failing) * 100 : 0
              return (
                <div key={e.code} className="mb-1.5">
                  <div className="flex justify-between text-[12.5px]"><span className="font-mono font-semibold">{e.code}</span><span className="tabular text-ink-3">{e.count}</span></div>
                  <div className="h-1.5 overflow-hidden rounded-full bg-sunken"><div className="h-full rounded-full bg-bad/70" style={{ width: `${pct}%` }} /></div>
                </div>
              )
            })}
            {!res.errors_by_code?.length && <p className="text-[13px] text-ok">Every sampled row passed.</p>}
          </div>
        </div>
      )}
    </Modal>
  )
}

export function DqBuilder({ config, onSql, initialParse, library, readOnly }: {
  config: any; onSql: (sql: string) => void; initialParse?: DqParse | null; library: Rule[]; readOnly?: boolean
}) {
  const src = config?.source || {}
  const sql: string = config?.dq_sql || ''
  const [parse, setParse] = useState<DqParse | null>(initialParse || null)
  const [rules, setRules] = useState<DqRule[]>(initialParse?.rules || [])
  const [mode, setMode] = useState<'rules' | 'sql'>(initialParse && !initialParse.canonical && sql ? 'sql' : 'rules')
  const [editing, setEditing] = useState<{ idx: number | null; rule: DqRule | null } | null>(null)
  const [building, setBuilding] = useState(false)
  const [suggest, setSuggest] = useState<{ open: boolean; items: any[]; picked: Set<number>; loading: boolean }>({ open: false, items: [], picked: new Set(), loading: false })
  const [sample, setSample] = useState(false)
  const [dirty, setDirty] = useState(false)
  const { data: colMeta } = useMetaColumns(src.schema, src.table)
  const columns = useMemo(() => (colMeta?.columns || []).map((c) => c.column_name), [colMeta])
  const lockedSql = !!parse && !parse.canonical && !!sql

  // Parse existing SQL once if the caller didn't pass a parse.
  useEffect(() => {
    if (initialParse || !sql) return
    api<DqParse>('/studio/dq/parse', { body: { dq_sql: sql } }).then((p) => { setParse(p); setRules(p.rules); if (!p.canonical) setMode('sql') }).catch(() => undefined)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const structure: Structure = useMemo(() => ({
    outer_alias: parse?.structure.outer_alias,
    src_alias: parse?.structure.src_alias || (config?.sp_load?.src_alias || 'A').toUpperCase(),
    source_schema: src.schema || parse?.structure.source_schema,
    source_table: src.table || parse?.structure.source_table,
    window_column: (config?.target?.partition_key || parse?.structure.window_column || 'SNAPSHOT_DT').toUpperCase(),
    extra_where: parse?.structure.extra_where,
  }), [parse, src.schema, src.table, config?.target?.partition_key, config?.sp_load?.src_alias])

  // Regenerate SQL only after the user changed rules (or the structure of a rules-built query).
  const rebuild = async (next: DqRule[]) => {
    if (!structure.source_table) { toast.error('Set the source table first'); return }
    setBuilding(true)
    try {
      const r = await api<{ dq_sql: string; parse: DqParse }>('/studio/dq/build', { body: { structure, rules: next } })
      onSql(r.dq_sql)
      setParse({ ...r.parse, roundtrip: 'semantic', rules: next, structure: { ...r.parse.structure } })
    } catch (e) { toast.error((e as Error).message) } finally { setBuilding(false) }
  }
  const update = (next: DqRule[]) => { setRules(next); setDirty(true); rebuild(next) }
  const sKey = `${structure.source_schema}|${structure.source_table}|${structure.window_column}|${structure.src_alias}`
  const lastKey = useRef(sKey)
  useEffect(() => {
    if (lastKey.current !== sKey && rules.length && mode === 'rules' && !lockedSql) rebuild(rules)
    lastKey.current = sKey
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sKey])

  const parseSql = async () => {
    try {
      const p = await api<DqParse>('/studio/dq/parse', { body: { dq_sql: sql } })
      setParse(p); setRules(p.rules); setDirty(false)
      toast.success(`Parsed ${p.stats.checks} checks (${p.stats.typed} library, ${p.stats.custom} custom)`)
      if (p.canonical) setMode('rules')
    } catch (e) { toast.error((e as Error).message) }
  }

  const openSuggest = async () => {
    if (!src.schema || !src.table) return toast.error('Set the source table first')
    setSuggest({ open: true, items: [], picked: new Set(), loading: true })
    try {
      const r = await api<{ suggestions: any[] }>('/metadata/recommendations', { query: { schema: src.schema, table: src.table, target_schema: config?.target?.schema, target_table: config?.target?.table } })
      setSuggest({ open: true, items: r.suggestions, picked: new Set(r.suggestions.map((_, i) => i).filter((i) => r.suggestions[i].confidence >= 0.7)), loading: false })
    } catch (e) { setSuggest((s) => ({ ...s, loading: false })); toast.error((e as Error).message) }
  }

  const cols: Column<DqRule & { _i: number }>[] = [
    { key: 'n', header: '#', className: 'w-10 text-ink-3 tabular', cell: (r) => r._i + 1 },
    {
      key: 'check', header: 'Check', sort: (r) => r.rule_id, cell: (r) => {
        const def = library.find((x) => x.id === r.rule_id)
        return <div className="flex flex-col gap-0.5"><span className="font-semibold">{def?.label || r.rule_id}</span>{r._match === 'custom' ? <Badge tone="neutral" className="w-fit">custom SQL</Badge> : def && <Badge tone={CATEGORY_TONE[def.category] || 'neutral'} className="w-fit">{def.category}</Badge>}</div>
      },
    },
    { key: 'p', header: 'Applies to', cell: (r) => <span className="mono block min-w-[180px] text-ink-2 line-clamp-2 [overflow-wrap:anywhere]" title={ruleParams(r)}>{ruleParams(r) || '-'}</span> },
    { key: 'code', header: 'Error code', sort: (r) => r.error_code || '', cell: (r) => <span className="mono font-semibold">{r.error_code || <span className="text-ink-3">default</span>}</span> },
    { key: 'msg', header: 'Message', cell: (r) => <span className="text-[12.5px] text-ink-2 line-clamp-2">{r.error_msg || '-'}</span> },
    {
      key: 'a', header: <span className="sr-only">Actions</span>, cell: (r) => !readOnly && !lockedSql && (
        <div className="flex justify-end gap-0.5">
          <button aria-label="Edit check" onClick={() => setEditing({ idx: r._i, rule: r })} className="rounded p-1.5 text-ink-3 hover:bg-sunken hover:text-ink cursor-pointer"><Pencil className="h-3.5 w-3.5" /></button>
          <button aria-label="Delete check" onClick={() => update(rules.filter((_, j) => j !== r._i))} className="rounded p-1.5 text-ink-3 hover:bg-bad/10 hover:text-bad cursor-pointer"><Trash2 className="h-3.5 w-3.5" /></button>
        </div>
      ),
    },
  ]

  return (
    <div className="space-y-3" data-testid="dq-builder">
      <div className="flex flex-wrap items-center gap-2">
        <Segmented ariaLabel="DQ editor mode" value={mode} onChange={setMode} size="sm"
          options={[{ value: 'rules', label: 'Rules', icon: <ListChecks className="h-3.5 w-3.5" /> }, { value: 'sql', label: 'SQL', icon: <Code2 className="h-3.5 w-3.5" /> }]} />
        {parse && sql && (
          <div className="flex flex-wrap items-center gap-1.5 text-[12.5px]" data-testid="dq-parse-summary">
            <Badge tone="brand">{parse.stats.checks} checks</Badge>
            <Badge tone="ok">{parse.stats.typed} library</Badge>
            {parse.stats.custom > 0 && <Badge tone="neutral">{parse.stats.custom} custom</Badge>}
            {parse.canonical
              ? <Badge tone="ok"><CheckCircle2 className="h-3 w-3" />round-trip safe</Badge>
              : <Badge tone="warn"><AlertTriangle className="h-3 w-3" />custom shape - edit as SQL</Badge>}
          </div>
        )}
        {building && <Spinner />}
        <div className="ml-auto flex flex-wrap gap-2">
          <Button size="sm" variant="ghost" icon={<FlaskConical className="h-3.5 w-3.5" />} onClick={() => setSample(true)} disabled={!sql}>Test on sample</Button>
          {!readOnly && mode === 'sql' && <Button size="sm" icon={<ScanLine className="h-3.5 w-3.5" />} onClick={parseSql} disabled={!sql}>Parse into rules</Button>}
          {!readOnly && mode === 'rules' && !lockedSql && <>
            <Button size="sm" variant="ghost" icon={<Sparkles className="h-3.5 w-3.5" />} onClick={openSuggest}>Suggest checks</Button>
            <Button size="sm" variant="subtle" icon={<Plus className="h-3.5 w-3.5" />} onClick={() => setEditing({ idx: null, rule: null })} data-testid="add-check">Add check</Button>
          </>}
        </div>
      </div>
      {parse?.warnings?.filter((w) => !w.startsWith('SQL uses')).map((w) => <p key={w} className="rounded-lg bg-warn/10 px-3 py-1.5 text-[12.5px] text-warn">{w}</p>)}
      {lockedSql && <p className="rounded-lg bg-info/10 px-3 py-2 text-[12.5px] text-info">This SQL uses a shape the rule builder can't regenerate (for example a WITH clause). Its {parse?.stats.checks} checks are listed below for reference; edit the SQL directly.</p>}
      {dirty && mode === 'rules' && <p className="text-[12px] text-ink-3"><Wand2 className="mr-1 inline h-3 w-3" />SQL is regenerated from these rules. Original error codes and messages are kept.</p>}

      {mode === 'rules' ? (
        <div className="overflow-hidden rounded-xl border border-line">
          <DataTable rows={rules.map((r, i) => ({ ...r, _i: i }))} columns={cols} rowKey={(r) => `${r._i}`} label="Checks" dense
            empty={<div className="py-10 text-center text-[13px] text-ink-3">No checks yet. Add one, or let the Studio suggest checks from the table's metadata.</div>} />
        </div>
      ) : (
        <CodeEditor value={sql} onChange={readOnly ? undefined : (v) => { onSql(v); setDirty(false) }} readOnly={readOnly} lang="sql" height="340px" label="dq_sql" />
      )}

      <RuleEditor open={!!editing} onClose={() => setEditing(null)} library={library.filter((x) => x.id !== 'DATATYPE_AUTO' || columns.length > 0)} initial={editing?.rule} columns={columns}
        onSave={(r) => {
          const clean: DqRule = { ...r }
          delete (clean as any)._i
          if (editing?.idx === null || editing?.idx === undefined) update([...rules, clean])
          else update(rules.map((x, j) => (j === editing.idx ? { ...clean, _match: 'typed' } : x)))
        }} />

      <Modal open={suggest.open} onClose={() => setSuggest((s) => ({ ...s, open: false }))} size="lg" title="Suggested checks" description={`From ${src.schema}.${src.table}'s Oracle metadata: keys, NOT NULL constraints, indicator and amount columns.`}
        footer={<><Button onClick={() => setSuggest((s) => ({ ...s, open: false }))}>Cancel</Button>
          <Button variant="primary" disabled={!suggest.picked.size} onClick={() => {
            const add = [...suggest.picked].map((i) => { const s = suggest.items[i]; const r: DqRule = { rule_id: s.rule_id }; if (s.columns) r.columns = s.columns; if (s.column) r.column = s.column; if (s.values) r.values = s.values; return r })
            update([...rules, ...add]); setSuggest((s) => ({ ...s, open: false })); toast.success(`Added ${add.length} checks`)
          }}>Add {suggest.picked.size} checks</Button></>}>
        {suggest.loading ? <div className="flex items-center gap-2 text-ink-3"><Spinner />Reading table metadata…</div> : (
          <ul className="max-h-[50vh] space-y-1 overflow-y-auto scroll-thin">
            {suggest.items.map((s, i) => (
              <li key={i}>
                <label className="flex cursor-pointer items-start gap-3 rounded-lg px-2 py-2 hover:bg-sunken">
                  <input type="checkbox" className="mt-1 h-4 w-4 accent-[rgb(var(--brand-600))]" checked={suggest.picked.has(i)} onChange={() => setSuggest((st) => { const p = new Set(st.picked); if (p.has(i)) p.delete(i); else p.add(i); return { ...st, picked: p } })} />
                  <span className="flex-1"><span className="font-semibold">{library.find((x) => x.id === s.rule_id)?.label || s.rule_id}</span> <span className="mono text-ink-2">{s.columns?.join(', ') || s.column}</span><span className="block text-[12px] text-ink-3">{s.reason}</span></span>
                  <Badge tone={s.confidence >= 0.8 ? 'ok' : s.confidence >= 0.6 ? 'brand' : 'neutral'}>{Math.round(s.confidence * 100)}%</Badge>
                </label>
              </li>
            ))}
            {!suggest.items.length && <li className="py-6 text-center text-ink-3">No suggestions for this table.</li>}
          </ul>
        )}
      </Modal>
      <SampleRun open={sample} onClose={() => setSample(false)} config={config} />
    </div>
  )
}
