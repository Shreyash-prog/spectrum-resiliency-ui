/* eslint-disable @typescript-eslint/no-explicit-any */
// Every table the workbook names: its role, rows, mapped columns, whether this connection can read it and how, and what is wrong with it.
// The person can type a database link for any table, type a schema for one that has none, rename a table, retry a check, or take a table out of the test.
import { useEffect, useMemo, useRef, useState } from 'react'
import { AlertTriangle, CheckCircle2, ChevronDown, ChevronRight, Link2, Loader2, RotateCcw, Search, Trash2, Undo2, XCircle } from 'lucide-react'
import { api } from '@/lib/api'
import { Button, Card, CardHeader, Select } from '@/components/ui/core'
import { clock, useJob } from './useJob'
import { forgetKey, usePersistentState } from '@/lib/persistentState'
import { markJobSeen } from '@/lib/activeJobs'
import { NEXT_LABEL, blockReason, counts, filterRows, headline, normalizeIdent, normalizeLink, removalWarning, renameKeys, rowState, schemaSuggestions,
  type Access, type Counts, type Filter, type Inv, type Reach, type RowState } from './inventoryLogic'

type Defect = { kind: string; table: string; schema: string; name: string; message: string; where: string; fix: { action: string; options: string[] } }

export type InventoryState = {
  unresolved: number; headline: string; blockWhy: string; counts: Counts
  resolved: Record<string, { status: string; via: string | null; forced?: boolean; typed?: boolean }>
  skipped: string[]; removed: string[]; tables: { name: string; schema: string; table: string }[]; inTest: { name: string; schema: string; table: string }[]
  states: Record<string, RowState>; access: Access
}

const TONE = { ok: 'text-ok', warn: 'text-warn', bad: 'text-bad', mute: 'text-ink-3' } as const
const touch = 'min-h-[44px] md:min-h-[32px]'

export function S2tmInventory({ rows, env, connection, removed, setRemoved, onFixRows, onState, title = '1. Tables in this workbook', ns = 'review' }: {
  title?: string
  ns?: string                                   // which page owns this list (review or builder): its typed links and check results are kept under it
  rows: any[]; env: string; connection: string; removed: string[]; setRemoved: (next: string[]) => void
  onFixRows: (next: any[]) => void; onState: (s: InventoryState) => void
}) {
  const [inv, setInv] = useState<{ inventory: Inv[]; defects: Defect[] } | null>(null)
  const [access, setAccess] = useState<Access>({ schema_default: {}, tables: {}, forced: [] })
  const [links, setLinks] = usePersistentState<string[]>(`s2tm.${ns}.inv.links`, [])
  const [reachMap, setReachMap] = usePersistentState<Record<string, Reach>>(`s2tm.${ns}.inv.reachMap`, {})
  const [filter, setFilter] = usePersistentState<Filter>(`s2tm.${ns}.inv.filter`, 'all')
  const [query, setQuery] = usePersistentState(`s2tm.${ns}.inv.query`, '')
  const [picked, setPicked] = useState<Set<string>>(new Set())
  const [open, setOpen] = useState<Set<string>>(new Set())
  const [draft, setDraft] = usePersistentState<Record<string, string>>(`s2tm.${ns}.inv.draft`, {}) // a typed link per table, before Enter
  const [bad, setBad] = useState<Record<string, string>>({})
  const [sch, setSch] = usePersistentState<Record<string, string>>(`s2tm.${ns}.inv.sch`, {}) // a typed schema per table
  const [ren, setRen] = usePersistentState<Record<string, string>>(`s2tm.${ns}.inv.ren`, {}) // a typed table name per table
  const [rename, setRename] = useState<Set<string>>(new Set())
  const j = useJob()
  const [jobId, setJobId] = usePersistentState(`s2tm.${ns}.inv.jobId`, '')          // the running check, so coming back to this page picks it up
  const [sig, setSig] = usePersistentState(`s2tm.${ns}.inv.sig`, '')               // the table list the saved results belong to
  const wasPartial = useRef(false)
  const removedSet = useMemo(() => new Set(removed), [removed])

  useEffect(() => { let off = false; api<any>('/s2tm/inventory', { body: { rows } }).then((r) => { if (!off) setInv(r) }).catch(() => undefined); return () => { off = true } }, [rows])
  useEffect(() => { api<any>('/s2tm/access', { query: { env, connection } }).then((a) => setAccess({ forced: [], ...a })).catch(() => undefined) }, [env, connection])

  const names = (inv?.inventory || []).map((t) => t.name)
  const check = (only?: string[]) => {
    if (!inv) return
    const list = inv.inventory.filter((t) => !removedSet.has(t.name) && (!only || only.includes(t.name)))
    wasPartial.current = !!only
    void j.start('/s2tm/reach', { env, connection: connection || null, tables: list.map((t) => ({ schema: t.schema, table: t.table })), partial: !!only, removed }).then((r) => setJobId(r.id)).catch(() => undefined)
  }
  // the first check, and a re-check of just the tables whose name changed after an edit
  const known = useRef<string>('')
  useEffect(() => {
    if (!inv) return
    const sigNow = names.join('|')
    if (!known.current) {
      known.current = sigNow; setSig(sigNow)
      if (sig === sigNow && Object.keys(reachMap).length > 0) return                      // same tables, results already known: nothing to redo
      if (jobId) { j.attach(jobId); return }                                              // a check was running when the person left: follow it
      check(); return
    }
    if (sigNow !== known.current) {
      const before = new Set(known.current.split('|'))
      known.current = sigNow; setSig(sigNow)
      const fresh = names.filter((n) => !before.has(n))
      if (fresh.length) check(fresh)
    }
  }, [names.join('|')]) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (j.job?.state !== 'done') return
    const got: Reach[] = j.job.result?.tables || []
    setReachMap((cur) => {
      const next = wasPartial.current ? { ...cur } : {}
      for (const r of got) next[r.name] = r
      return Object.fromEntries(Object.entries(next).filter(([k]) => names.includes(k)))
    })
    if (j.job.result?.links) setLinks(j.job.result.links)
    markJobSeen(j.job.id); setJobId(''); forgetKey(`s2tm.${ns}.inv.jobId`)
  }, [j.job?.state, j.job?.id]) // eslint-disable-line react-hooks/exhaustive-deps

  const inventory = inv?.inventory || []
  const states = useMemo(() => Object.fromEntries(inventory.map((t) => [t.name, rowState(t, reachMap[t.name], removedSet)])), [inventory, reachMap, removedSet])
  const c = useMemo(() => counts(inventory, states), [inventory, states])
  const running = j.job?.state === 'running'
  const checking = running || (!!inv && Object.keys(reachMap).length === 0 && j.job?.state !== 'failed' && j.job?.state !== 'cancelled')
  const text = headline(c, checking)
  const why = blockReason(c, checking)

  useEffect(() => {
    if (!inv || checking) return
    const skipped = [...new Set([...Object.entries(access.tables).filter(([, v]) => v === 'SKIP').map(([k]) => k), ...removed])]
    onState({
      unresolved: c.attention, headline: text, blockWhy: why, counts: c, states, access, removed, skipped,
      tables: inventory.map((t) => ({ name: t.name, schema: t.schema, table: t.table })),
      inTest: inventory.filter((t) => !removedSet.has(t.name)).map((t) => ({ name: t.name, schema: t.schema, table: t.table })),
      resolved: Object.fromEntries(Object.entries(reachMap).map(([k, r]) => [k, { status: removedSet.has(k) ? 'removed' : r.status, via: r.via, ...(r.forced ? { forced: true } : {}), ...(r.typed ? { typed: true } : {}) }])),
    })
  }, [text, why, removed.join('|'), JSON.stringify(access), reachMap, checking]) // eslint-disable-line react-hooks/exhaustive-deps

  const save = async (next: Access) => { setAccess(next); await api('/s2tm/access', { method: 'PUT', body: { env, connection: connection || null, ...next } }).catch(() => undefined) }
  const setVia = async (name: string, v: string, forced?: boolean) => {
    const tables = { ...access.tables }
    if (v) tables[name] = v; else delete tables[name]
    const f = new Set(access.forced || [])
    if (forced) f.add(name); else f.delete(name)
    await save({ ...access, tables, forced: [...f] })
    check([name])
  }
  const commitLink = (name: string) => {
    const raw = (draft[name] || '').trim()
    if (!raw) return
    const v = normalizeLink(raw)
    if (!v) { setBad({ ...bad, [name]: 'A link name starts with a letter and holds letters, digits and _ $ # . only' }); return }
    setBad({ ...bad, [name]: '' }); setDraft({ ...draft, [name]: '' })
    void setVia(name, v)
  }
  const setDefault = async (schema: string, v: string) => { await save({ ...access, schema_default: { ...access.schema_default, [schema]: v } }); check() }

  const remove = (ns: string[]) => {
    const w = removalWarning(inventory, removedSet, ns)
    if (w && !window.confirm(`${w}\n\nRemove it from the test anyway?`)) return
    setRemoved([...new Set([...removed, ...ns])]); setPicked(new Set())
  }
  const addBack = (ns: string[]) => { const gone = new Set(ns); setRemoved(removed.filter((r) => !gone.has(r))); setPicked(new Set()); check(ns) }

  const applyName = (t: Inv, schema: string, table: string) => {
    const s = normalizeIdent(schema || t.schema), tb = normalizeIdent(table || t.table)
    if (!s || !tb) { setBad({ ...bad, [t.name]: 'Type a real schema and table name (letters, digits, _ $ #; not NA)' }); return }
    const to = `${s}.${tb}`
    const same = (r: any, side: 'target' | 'source') => `${r[`${side}_schema`]}.${r[`${side}_table`]}` === t.name
    const next = rows.map((r) => ({ ...r, ...(same(r, 'target') ? { target_schema: s, target_table: tb } : {}), ...(same(r, 'source') ? { source_schema: s, source_table: tb } : {}) }))
    const moved = renameKeys(access, removed, t.name, to)
    setBad({ ...bad, [t.name]: '' }); setSch({ ...sch, [t.name]: '' }); setRen({ ...ren, [t.name]: '' })
    if (moved.removed.join('|') !== removed.join('|')) setRemoved(moved.removed)
    void save(moved.access)
    onFixRows(next)
  }
  const applyDefect = (d: Defect, value: string) => {
    const same = (r: any, side: 'target' | 'source') => `${r[`${side}_schema`]}.${r[`${side}_table`]}` === d.table
    let next = rows
    if (d.fix.action === 'set_schema') next = rows.map((r) => ({ ...r, ...(same(r, 'target') ? { target_schema: value } : {}), ...(same(r, 'source') ? { source_schema: value } : {}) }))
    if (d.fix.action === 'split_table') next = rows.map((r) => ({ ...r, ...(same(r, 'target') ? { target_table: value } : {}), ...(same(r, 'source') ? { source_table: value } : {}) }))
    onFixRows(next)
  }

  if (!inv) return null
  const schemas = [...new Set(inventory.map((t) => t.schema).filter((s) => normalizeIdent(s)))]
  const sugg = schemaSuggestions(inventory, [])
  const shown = filterRows(inventory, states, filter, query)
  const failed = inventory.filter((t) => states[t.name]?.kind === 'attention' && (states[t.name].next.includes('retry') || reachMap[t.name]?.status === 'error')).map((t) => t.name)
  const FILTERS: [Filter, string, number][] = [['all', 'All', c.total], ['attention', 'Needs attention', c.attention], ['reachable', 'Reachable', c.reachable], ['removed', 'Removed', c.removed]]
  const allShown = shown.length > 0 && shown.every((t) => picked.has(t.name))
  const doAction = (t: Inv, a: string, st: RowState) => {
    if (a === 'retry') check([t.name])
    else if (a === 'remove') remove([t.name])
    else if (a === 'add_back') addBack([t.name])
    else if (a === 'type_link') document.getElementById(`link-${t.name}`)?.focus()
    else if (a === 'schema') { setRename(new Set([...rename, t.name])); window.setTimeout(() => document.getElementById(`schema-${t.name}`)?.focus(), 30) }
    void st
  }

  return (
    <Card id="s2tm-inventory" data-testid="s2tm-inventory">
      <CardHeader title={title} description={text} action={running
        ? <span className="inline-flex items-center gap-2 text-[12.5px] text-ink-2" role="status"><Loader2 className="h-4 w-4 animate-spin" aria-hidden />Running · <span className="tabular" data-testid="job-clock">{clock(j.elapsed)}</span></span>
        : <Button size="sm" onClick={() => check()}>Check again</Button>} />
      <div className="space-y-3 px-4 pb-4">
        <div aria-live="polite" className="sr-only">{text}</div>
        {running && (
          <div className="space-y-1 text-[12.5px] text-ink-2" data-testid="job-phases">
            {j.job!.phases.map((p) => <div key={p.name} className="flex justify-between"><span>{p.name}</span><span className="tabular">{p.total ? `${p.done}/${p.total}` : p.state === 'done' ? 'done' : ''}</span></div>)}
            <div className={j.stall === 'ok' ? 'text-ink-3' : j.stall === 'slow' ? 'text-warn' : 'text-bad'} data-testid="job-heartbeat">
              Last update {Math.floor(j.idle)} s ago{j.stall !== 'ok' && ' · this is taking longer than usual'}
            </div>
            <Button size="sm" onClick={j.cancel}>Cancel</Button>
          </div>)}
        {j.lost && <p role="alert" className="text-[12.5px] text-bad" data-testid="job-lost">Lost contact with the server. <button className="link cursor-pointer" onClick={j.retry}>Retry</button> or <button className="link cursor-pointer" onClick={() => check()}>check again</button>.</p>}
        {j.job?.state === 'cancelled' && <p className="text-[12.5px] text-warn">Cancelled. The database statement was stopped; nothing was changed.</p>}
        {j.job?.state === 'failed' && <p className="text-[12.5px] text-bad">The check failed: {j.job.error}. <button className="link cursor-pointer" onClick={() => check()}>Retry</button></p>}

        {inv.defects.filter((d) => d.kind === 'concatenated' || d.kind === 'no_columns').length > 0 && (
          <ul className="space-y-2" data-testid="inventory-defects">
            {inv.defects.filter((d) => d.kind === 'concatenated' || d.kind === 'no_columns').map((d, i) => (
              <li key={i} className="flex flex-wrap items-center gap-2 rounded-xl bg-warn/10 px-3 py-2 text-[12.5px] text-ink ring-1 ring-warn/30">
                <AlertTriangle className="h-4 w-4 shrink-0 text-warn" aria-hidden /><span className="min-w-0 flex-1">{d.message} <span className="text-ink-3">{d.where}</span></span>
                {d.fix.options.length > 0 && d.fix.action === 'split_table' && (
                  <Select aria-label={`Fix for ${d.table}`} value="" onChange={(e: any) => e.target.value && applyDefect(d, e.target.value)}>
                    <option value="">Use one table…</option>{d.fix.options.map((o) => <option key={o} value={o}>{o}</option>)}</Select>)}
                {d.fix.action === 'skip_table' && <Button size="sm" className={touch} onClick={() => remove([d.table])}>Remove from test</Button>}
              </li>))}
          </ul>)}

        <div className="flex flex-wrap items-center gap-3 text-[12.5px]">
          {schemas.map((s) => (
            <label key={s} className="inline-flex items-center gap-2"><Link2 className="h-4 w-4 text-ink-3" aria-hidden />All {s} tables via
              <Select aria-label={`How ${s} tables are reached`} value={access.schema_default[s] || ''} onChange={(e: any) => void setDefault(s, e.target.value)}>
                <option value="">Direct (or best guess)</option>{[...new Set([...links, ...Object.values(access.schema_default)])].filter(Boolean).map((l) => <option key={l} value={l}>{l}</option>)}
              </Select></label>))}
        </div>

        <div className="flex flex-wrap items-center gap-2" data-testid="inventory-tools">
          <div role="group" aria-label="Show tables" className="flex flex-wrap gap-1.5">
            {FILTERS.map(([id, label, n]) => (
              <button key={id} type="button" aria-pressed={filter === id} onClick={() => setFilter(id)} data-testid={`filter-${id}`}
                className={`inline-flex ${touch} items-center gap-1.5 rounded-full px-3 text-[12.5px] font-semibold ring-1 ring-inset cursor-pointer ${filter === id ? 'bg-brand-50 text-ink ring-brand-500/50' : 'text-ink-2 ring-line hover:bg-hover'}`}>
                {label}<span className="tabular text-ink-3">{n}</span></button>))}
          </div>
          <label className="relative ml-auto inline-flex items-center"><Search className="pointer-events-none absolute left-2.5 h-4 w-4 text-ink-3" aria-hidden />
            <input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search tables" aria-label="Search tables" data-testid="inventory-search"
              className={`${touch} w-48 rounded-lg border border-line bg-surface pl-8 pr-2 text-[12.5px]`} /></label>
          {failed.length > 0 && <Button size="sm" className={touch} icon={<RotateCcw className="h-3.5 w-3.5" />} onClick={() => check(failed)} data-testid="retry-failed">Retry all failed ({failed.length})</Button>}
        </div>

        {picked.size > 0 && (
          <div role="region" aria-label="Selected tables" className="flex flex-wrap items-center gap-2 rounded-xl bg-brand-50 px-3 py-2 text-[12.5px] dark:bg-brand-500/10" data-testid="inventory-bulk">
            <b>{picked.size} selected</b>
            <Button size="sm" className={touch} icon={<Trash2 className="h-3.5 w-3.5" />} onClick={() => remove([...picked].filter((n) => !removedSet.has(n)))}>Remove selected</Button>
            <Button size="sm" className={touch} icon={<Undo2 className="h-3.5 w-3.5" />} onClick={() => addBack([...picked].filter((n) => removedSet.has(n)))}>Add selected back</Button>
            <Button size="sm" variant="ghost" className={touch} onClick={() => check([...picked].filter((n) => !removedSet.has(n)))}>Retry selected</Button>
            <button className="link ml-auto cursor-pointer" onClick={() => setPicked(new Set())}>Clear selection</button>
          </div>)}

        <div className="max-h-[68vh] overflow-auto rounded-xl border border-line/70">
          <table className="w-full min-w-[860px] text-left text-[12.5px]">
            <thead className="sticky top-0 z-10 bg-surface text-ink-3 shadow-[0_1px_0_rgb(var(--line))]">
              <tr><th className="w-10 py-1.5 pl-3"><input type="checkbox" className="h-5 w-5" aria-label="Select all shown tables" checked={allShown} onChange={(e) => setPicked(e.target.checked ? new Set(shown.map((t) => t.name)) : new Set())} /></th>
                <th className="py-1.5 pr-3 font-semibold">Table</th><th className="pr-3 text-right font-semibold">Rows</th><th className="pr-3 text-right font-semibold">Mapped</th>
                <th className="pr-3 font-semibold">Status</th><th className="pr-3 font-semibold">Access via</th><th className="pr-3 font-semibold">Actions</th></tr>
            </thead>
            <tbody>
              {shown.length === 0 && <tr><td colSpan={7} className="px-3 py-6 text-center text-ink-3">No tables match.</td></tr>}
              {shown.map((t) => {
                const st = states[t.name]; const r = reachMap[t.name]
                const gone = st.kind === 'removed'
                const isOpen = open.has(t.name)
                const needsSchema = r?.status === 'invalid' || !normalizeIdent(t.schema)
                const showRename = rename.has(t.name) || needsSchema
                const mine = access.tables[t.name] || ''
                return (
                  <tr key={t.name} className={`border-t border-line/70 align-top ${gone ? 'opacity-60' : ''}`} data-testid="inventory-row" data-state={st.kind}>
                    <td className="py-2 pl-3"><input type="checkbox" className="h-5 w-5" aria-label={`Select ${t.name}`} checked={picked.has(t.name)} onChange={(e) => { const n = new Set(picked); if (e.target.checked) n.add(t.name); else n.delete(t.name); setPicked(n) }} /></td>
                    <td className="py-2 pr-3"><div className="font-mono text-[12px]">{t.name}</div><div className="text-[11.5px] text-ink-3">{t.roles.join(' + ')}</div></td>
                    <td className="pr-3 pt-2 text-right tabular">{t.rows}</td><td className="pr-3 pt-2 text-right tabular">{t.mapped_columns}</td>
                    <td className="pr-3 py-2" data-testid="row-status">
                      <div className={`inline-flex items-center gap-1 font-semibold ${TONE[st.tone]}`}>
                        {st.kind === 'ok' ? <CheckCircle2 className="h-3.5 w-3.5" aria-hidden /> : st.kind === 'attention' ? <XCircle className="h-3.5 w-3.5" aria-hidden /> : null}
                        {st.label}{st.via ? `: ${st.via}` : ''}</div>
                      {st.reason && <div className="text-[12px] text-ink-2" data-testid="row-reason">{st.reason}{st.code ? ` (${st.code})` : ''}</div>}
                      {st.note && <div className="text-[12px] text-ink-3">{st.note}</div>}
                      {st.kind === 'attention' && st.next.length > 0 && (
                        <div className="mt-1 flex flex-wrap gap-1.5" data-testid="row-next">
                          {st.next.filter((a) => a !== 'remove').map((a) => <button key={a} type="button" onClick={() => doAction(t, a, st)} className={`${touch} rounded-full px-2.5 text-[12px] font-semibold text-brand-700 ring-1 ring-inset ring-brand-500/40 hover:bg-brand-50 cursor-pointer dark:text-brand-200`}>{NEXT_LABEL[a] || a}</button>)}
                        </div>)}
                      {(r?.attempts?.length || 0) > 0 && (
                        <button type="button" onClick={() => { const n = new Set(open); if (n.has(t.name)) n.delete(t.name); else n.add(t.name); setOpen(n) }} aria-expanded={isOpen}
                          className="mt-1 inline-flex items-center gap-1 text-[12px] text-ink-3 hover:text-ink cursor-pointer">{isOpen ? <ChevronDown className="h-3.5 w-3.5" aria-hidden /> : <ChevronRight className="h-3.5 w-3.5" aria-hidden />}Details</button>)}
                      {isOpen && r?.attempts && (
                        <ul className="mt-1 space-y-0.5 text-[12px] text-ink-2" data-testid="row-details">
                          {r.attempts.map((a, i) => <li key={i}><span className="mono">{a.link}</span>: {a.ok ? 'worked' : (r.reason_code === a.why && r.reason) || a.why.replace('_', ' ')}{a.code ? ` (${a.code})` : ''}</li>)}
                        </ul>)}
                    </td>
                    <td className="pr-3 py-2">
                      {gone ? <span className="text-ink-3">Not in this test</span> : (<div className="space-y-1.5">
                        <Select aria-label={`Access for ${t.name}`} value={links.includes(mine) ? mine : ''} onChange={(e: any) => void setVia(t.name, e.target.value)}>
                          <option value="">Schema default</option>{links.map((l) => <option key={l} value={l}>{l}</option>)}</Select>
                        <div className="flex items-center gap-1">
                          <input id={`link-${t.name}`} list="s2tm-links" value={draft[t.name] ?? (links.includes(mine) ? '' : mine)} placeholder="DB link, e.g. PEDW_READ_ONLY.WORLD" aria-label={`DB link for ${t.name}`} data-testid="link-input"
                            onChange={(e) => setDraft({ ...draft, [t.name]: e.target.value })} onKeyDown={(e) => { if (e.key === 'Enter') commitLink(t.name) }} onBlur={() => commitLink(t.name)}
                            className={`${touch} w-52 rounded-lg border border-line bg-surface px-2 font-mono text-[12px]`} />
                          {mine && <button type="button" aria-label={`Clear the DB link for ${t.name}`} onClick={() => { setDraft({ ...draft, [t.name]: '' }); void setVia(t.name, '') }} className="grid h-11 w-9 place-items-center rounded-lg text-ink-3 hover:bg-hover hover:text-ink cursor-pointer md:h-8">×</button>}
                        </div>
                        {bad[t.name] && <p role="alert" className="text-[11.5px] text-bad">{bad[t.name]}</p>}
                        {mine && st.kind === 'attention' && !(access.forced || []).includes(t.name) && (
                          <button type="button" onClick={() => void setVia(t.name, mine, true)} className={`${touch} text-[12px] font-semibold text-warn underline cursor-pointer`} data-testid="use-anyway">Use this link anyway (stays unverified)</button>)}
                        {showRename && (
                          <div className="flex flex-wrap items-center gap-1" data-testid="name-edit">
                            <input id={`schema-${t.name}`} list="s2tm-schemas" value={sch[t.name] ?? ''} placeholder="Schema" aria-label={`Schema for ${t.name}`} onChange={(e) => setSch({ ...sch, [t.name]: e.target.value })}
                              onKeyDown={(e) => { if (e.key === 'Enter') applyName(t, sch[t.name] || '', ren[t.name] || '') }} className={`${touch} w-28 rounded-lg border border-line bg-surface px-2 font-mono text-[12px]`} />
                            <input value={ren[t.name] ?? ''} placeholder={t.table} aria-label={`Table name for ${t.name}`} onChange={(e) => setRen({ ...ren, [t.name]: e.target.value })}
                              onKeyDown={(e) => { if (e.key === 'Enter') applyName(t, sch[t.name] || '', ren[t.name] || '') }} className={`${touch} w-36 rounded-lg border border-line bg-surface px-2 font-mono text-[12px]`} />
                            <Button size="sm" className={touch} onClick={() => applyName(t, sch[t.name] || '', ren[t.name] || '')}>Apply</Button>
                          </div>)}
                        {!showRename && <button type="button" onClick={() => setRename(new Set([...rename, t.name]))} className="text-[12px] text-ink-3 underline hover:text-ink cursor-pointer">Rename or change schema</button>}
                      </div>)}
                    </td>
                    <td className="pr-3 py-2">
                      <div className="flex flex-wrap gap-1.5">
                        {gone
                          ? <Button size="sm" className={touch} icon={<Undo2 className="h-3.5 w-3.5" />} onClick={() => addBack([t.name])} data-testid="add-back">Add back</Button>
                          : (<>
                            <Button size="sm" variant="ghost" className={touch} icon={<RotateCcw className="h-3.5 w-3.5" />} onClick={() => check([t.name])} aria-label={`Retry the check of ${t.name}`} data-testid="retry-row">Retry</Button>
                            <Button size="sm" variant="ghost" className={touch} icon={<Trash2 className="h-3.5 w-3.5" />} onClick={() => remove([t.name])} aria-label={`Remove ${t.name} from the test`} data-testid="remove-row">Remove from test</Button>
                          </>)}
                      </div>
                    </td>
                  </tr>)
              })}
            </tbody>
          </table>
        </div>
        <datalist id="s2tm-links">{links.map((l) => <option key={l} value={l} />)}</datalist>
        <datalist id="s2tm-schemas">{sugg.map((s) => <option key={s} value={s} />)}</datalist>
        {why && <p className="text-[12.5px] text-warn" data-testid="inventory-why">{why}</p>}
      </div>
    </Card>
  )
}
