// Verity Loop tab: Claude plans, writes and critiques read-only tests; the
// Studio sizes the data, fact-checks Claude, repairs and guards the SQL, runs
// it, forecasts with Python models and writes the report.
import { Fragment, useEffect, useMemo, useState } from 'react'
import { Area, CartesianGrid, ComposedChart, Line, LineChart, ResponsiveContainer, Scatter, Tooltip, XAxis, YAxis } from 'recharts'
import '@/lib/chartMotion'
import { AlertTriangle, ArrowRight, CalendarRange, ChevronDown, ClipboardCopy, Download, FileJson, FileSpreadsheet, FileText, Play, Presentation, RotateCcw, ShieldCheck, Sparkles, Square, ListChecks } from 'lucide-react'
import { toast } from 'sonner'
import { api, apiBlob } from '@/lib/api'
import { useAuth } from '@/lib/auth'
import { useEnv } from '@/lib/env'
import { useBridge, aiName } from '@/lib/gleanBridge'
import { cn, copyText, downloadBlob, downloadText } from '@/lib/utils'
import { Badge, Button, Card, CardHeader, Field, Input, Segmented, Select } from '@/components/ui/core'
import { SchemaPicker, TablePicker } from '@/features/configs/fields'
import { axis } from '@/features/dq/common'
import { showBridgeSetup } from '../bridge/BridgeStatus'
import { ProfileButton, ProfileCard, ProfileProgress, useTableProfile } from './TableProfile'
import { LoopProgress } from './LoopProgress'
import { PulseBoard } from './PulseBoard'
import { restoreVerity, provideWindow, reportPayload, resetVerity, startVerity, STATIONS, stopVerity, useVerity, type Doc, type Entry, type RunState, type StationId } from './verityRun'
import { ChartFrame } from '@/components/charts/ChartFrame'
import { specFromRows } from '@/lib/chartSpec'
import { usePersistentState } from '@/lib/persistentState'

const STATUS_TONE: Record<string, 'ok' | 'bad' | 'warn' | 'neutral'> = { pass: 'ok', fail: 'bad', error: 'warn', unknown: 'neutral' }
const VERDICT_TONE: Record<string, 'ok' | 'warn' | 'bad'> = { keep: 'ok', fix: 'warn', drop: 'bad' }
const DOC_TONE: Record<Doc['status'], 'ok' | 'brand' | 'warn' | 'bad'> = { ok: 'ok', corrected: 'brand', repair: 'warn', blocked: 'bad' }
const DOC_LABEL: Record<Doc['status'], string> = { ok: 'clean', corrected: 'corrected', repair: 'sent back', blocked: 'blocked' }

export function VerityPanel() {
  const { env, connections } = useEnv()
  const { can, user } = useAuth()
  const b = useBridge()
  const s = useVerity()
  const idle = s.status === 'idle' && !s.entries.length
  useEffect(() => { restoreVerity() }, [])           // a finished run from earlier (before a reload or a closed tab) is put back until the person starts over
  const [connection, setConnection] = usePersistentState('verity.form.connection', '')
  const [schema, setSchema] = usePersistentState('verity.form.schema', s.opts?.schema || '')
  const [table, setTable] = usePersistentState('verity.form.table', s.opts?.table || '')
  const [dateCol, setDateCol] = useState('')
  const [from, setFrom] = usePersistentState('verity.form.from', '')
  const [to, setTo] = usePersistentState('verity.form.to', '')
  const [focus, setFocus] = usePersistentState('verity.form.focus', '')
  const [fixRounds, setFixRounds] = usePersistentState('verity.form.fixRounds', '1')
  const [dateCols, setDateCols] = useState<string[]>([])
  useEffect(() => { if (!connection && connections.length) setConnection(connections.find((c) => !c.is_metadata)?.name || connections[0].name) }, [connections, connection])
  useEffect(() => {
    setDateCols([]); setDateCol('')
    if (!schema || !table) return
    api<any>('/load-trending/describe', { query: { schema, table, connection } }).then((d) => { setDateCols((d.date_columns || []).map((c: any) => c.column_name || c.name)); setDateCol(d.suggested_column || '') }).catch(() => undefined)
  }, [schema, table, connection])
  const profile = useTableProfile({ env, connection, schema, table, dateColumn: dateCol, from, to })
  // a different table than the one profiled drops the old profile; an empty form (just came back to the page) takes the profiled table instead
  useEffect(() => {
    const t = profile.target
    if (!t) return
    if (!schema && !table) { setSchema(t.schema); setTable(t.table); if (t.connection) setConnection(t.connection); return }
    if (schema && table && (t.schema !== schema || t.table !== table || (connection && t.connection && t.connection !== connection))) profile.clear()
  }, [schema, table, connection, profile.target])   // eslint-disable-line react-hooks/exhaustive-deps
  const editor = can('create', env)
  const ready = b.state === 'connected' || b.state === 'demo'
  const busy = s.status === 'running' || s.status === 'waiting'
  const go = () => startVerity({ env, connection, schema, table, focus, fixRounds: Number(fixRounds), dateColumn: dateCol,
    window: dateCol && from && to ? { column: dateCol, from, to } : null })

  return (
    <div className={cn('grid gap-5 xl:grid-cols-[minmax(0,1fr)_420px]', idle && 'xl:items-stretch')}>
      <div className={cn('min-w-0 space-y-5', idle && 'xl:flex xl:flex-col')}>
        <Card className={cn(idle && 'xl:flex xl:min-h-[700px] xl:flex-1 xl:flex-col')}>
          <CardHeader icon={<Sparkles className="h-4 w-4" />} title="Verity Loop"
            description={`${aiName()} plans the checks, writes the SQL and critiques the results. The Studio sizes the data, fact-checks every claim, repairs and guards the SQL, runs it read-only, forecasts with Python models and writes the report.`} />
          <div className={cn('grid gap-4 px-5 pb-5 md:grid-cols-4', idle && 'xl:flex-1 xl:content-start')}>
            <Field label="Connection"><Select value={connection} onChange={(e) => setConnection(e.target.value)} disabled={busy}>{connections.map((c) => <option key={c.name}>{c.name}</option>)}</Select></Field>
            <Field label="Schema"><SchemaPicker value={schema} onChange={(v) => { setSchema(v); setTable('') }} /></Field>
            <Field label="Table" className="md:col-span-2"><TablePicker schema={schema} value={table} onChange={setTable} /></Field>
            <Field label="Date column" hint="For the date window and the forecast"><Select value={dateCol} onChange={(e) => setDateCol(e.target.value)} disabled={busy} data-testid="verity-datecol"><option value="">None</option>{dateCols.map((c) => <option key={c}>{c}</option>)}</Select></Field>
            <Field label="From (optional)"><Input type="date" value={from} onChange={(e) => setFrom(e.target.value)} disabled={!dateCol || busy} max={to || undefined} /></Field>
            <Field label="To (optional)" hint="Leave empty: the Studio asks if the table is big"><Input type="date" value={to} onChange={(e) => setTo(e.target.value)} disabled={!dateCol || busy} min={from || undefined} /></Field>
            <Field label="Focus (optional)"><Input value={focus} onChange={(e) => setFocus(e.target.value)} placeholder="e.g. site keys, overtime" disabled={busy} /></Field>
            <Field label="Tests" hint={`The Studio lists what must be covered; ${aiName()} decides how many tests that takes`}><div className="flex h-10 items-center rounded-xl border border-dashed border-line px-3 text-[12.5px] text-ink-2" data-testid="verity-tests-auto">Decided by coverage</div></Field>
            <Field label="Fix rounds"><Segmented ariaLabel="Fix rounds" value={fixRounds} onChange={setFixRounds} options={[{ value: '0', label: 'None' }, { value: '1', label: '1' }, { value: '2', label: '2' }]} /></Field>
            <div className={cn('flex flex-wrap items-center gap-3 md:col-span-2', idle && 'xl:self-end')}>
              <span className="inline-flex items-center gap-1.5 text-[12.5px] text-ink-3"><ShieldCheck className="h-4 w-4 text-ok" />Only checked, single SELECT statements run - timeout and 200-row cap.</span>
              <div className="ml-auto flex gap-2">
                <ProfileButton busy={profile.busy} elapsed={profile.elapsed} disabled={!schema || !table || busy} onClick={profile.run} />
                {s.status !== 'idle' && !busy && <Button variant="ghost" icon={<RotateCcw className="h-4 w-4" />} onClick={resetVerity}>Clear</Button>}
                {busy ? <Button variant="danger" icon={<Square className="h-4 w-4" />} onClick={stopVerity} data-testid="verity-stop">Stop</Button>
                  : !ready ? <Button variant="primary" onClick={() => showBridgeSetup()}>Connect {aiName()}</Button>
                  : <Button variant="primary" icon={<Play className="h-4 w-4" />} disabled={!schema || !table || !editor} onClick={go} data-testid="verity-start">Start the loop</Button>}
              </div>
              {!ready && !busy && b.info?.reason && <p className="mt-2 text-right text-[12px] text-ink-2" data-testid="claude-reason">Why {aiName()} is not available: {b.info.reason}</p>}
            </div>
            {!editor && <p className="text-right text-[12px] text-warn md:col-span-4">Running tests needs editor access in {env}.</p>}
          </div>
        </Card>
        {(profile.busy || profile.job?.state === 'failed' || profile.job?.state === 'cancelled' || profile.lost) && <ProfileProgress profile={profile} />}
        {profile.meta && !profile.busy && <ProfileCard meta={profile.meta} onClose={profile.clear} />}
        {busy && <LoopProgress s={s} />}
        {s.status === 'waiting' && s.scope && <WindowAsk s={s} />}
        {s.status !== 'idle' && <Feed s={s} />}
        {(s.status === 'done' || s.entries.length > 0) && <Results s={s} author={user?.email} />}
        {s.areas.length > 0 && <CoverageCard s={s} />}
        {s.validation.length > 0 && <ValidatorCard docs={s.validation} />}
        {s.forecast && <ForecastCard f={s.forecast} />}
      </div>
      {/* before a run both panels share one height (the board's diagram scales to fit); during a run the board stays
          in view beside the growing results */}
      <div className={idle ? 'xl:h-0 xl:min-h-full' : 'xl:sticky xl:top-20 xl:self-start'}><PulseBoard fit={idle} className={idle ? 'xl:h-full' : undefined} /></div>
    </div>
  )
}

function WindowAsk({ s }: { s: RunState }) {
  const sc = s.scope!
  const [col, setCol] = useState(sc.auto?.column || sc.suggested_column || sc.date_columns[0] || '')
  const [from, setFrom] = useState(sc.auto?.from || '')
  const [to, setTo] = useState(sc.auto?.to || '')
  return (
    <Card className="border-amber-300/60 bg-amber-50/60 dark:bg-amber-500/[0.06]" data-testid="window-ask">
      <div className="flex items-start gap-3 p-5">
        <CalendarRange className="mt-0.5 h-5 w-5 text-warn" />
        <div className="min-w-0 flex-1">
          <div className="font-bold">This table is too big to test whole</div>
          <p className="mt-1 text-[13.5px] text-ink-2">About <b>{Math.round((sc.rows || 0) / 1e6).toLocaleString()} million rows</b>; the limit is {Math.round(sc.scan_limit / 1e6)} million per scan. Choose a date window, or let the Studio pick one.
            {sc.auto && <> The Studio suggests <b>{sc.auto.from} to {sc.auto.to}</b> on {sc.auto.column}: {sc.auto.reason}.</>}</p>
          {sc.date_columns.length ? (
            <div className="mt-3 flex flex-wrap items-end gap-2">
              <Field label="Date column"><Select value={col} onChange={(e) => setCol(e.target.value)}>{sc.date_columns.map((c) => <option key={c}>{c}</option>)}</Select></Field>
              <Field label="From"><Input type="date" value={from} onChange={(e) => setFrom(e.target.value)} max={to || undefined} data-testid="window-from" /></Field>
              <Field label="To"><Input type="date" value={to} onChange={(e) => setTo(e.target.value)} min={from || undefined} data-testid="window-to" /></Field>
              <Button variant="primary" disabled={!col || !from || !to} onClick={() => provideWindow({ column: col, from, to })} data-testid="window-use">Use these dates</Button>
              {sc.auto && <Button onClick={() => provideWindow({ ...sc.auto!, auto: true })} data-testid="window-auto">Let the Studio choose</Button>}
            </div>
          ) : <p className="mt-2 text-[13px] text-bad">No date column found, so the table cannot be narrowed. Stop and pick a smaller table.</p>}
        </div>
      </div>
    </Card>
  )
}

function Who({ id }: { id: StationId }) {
  return <span className="font-bold" style={{ color: STATIONS[id].color }}>{STATIONS[id].name}</span>
}

function Feed({ s }: { s: RunState }) {
  const [open, setOpen] = useState<number | null>(null)
  return (
    <Card>
      <CardHeader title="How the stations worked it out" description={`${s.events.length} messages · ${s.turns.length} ${aiName()} answers${s.rounds ? ` · ${s.rounds} round${s.rounds === 1 ? '' : 's'}` : ''}${s.caught ? ` · ${s.caught} ${aiName()} mistake${s.caught === 1 ? '' : 's'} caught` : ''}`} />
      <ol className="max-h-[520px] space-y-1.5 overflow-y-auto px-5 pb-4 scroll-thin" data-testid="verity-feed" aria-live="polite">
        {s.events.map((e, i) => (
          <li key={i} className={cn('flex gap-3 rounded-xl px-3 py-2 text-[13px]', e.kind === 'error' ? 'bg-bad/[0.06]' : e.kind === 'done' ? 'bg-ok/[0.07]' : e.kind === 'catch' ? 'bg-amber-400/[0.12]' : e.kind === 'handoff' ? 'bg-sunken/60' : '')}>
            <span className="mt-1.5 h-2.5 w-2.5 shrink-0 rounded-full" style={{ background: STATIONS[e.from].color, boxShadow: `0 0 8px ${STATIONS[e.from].color}` }} />
            <div className="min-w-0 flex-1">
              <div className="flex flex-wrap items-center gap-1.5 text-[12px]"><Who id={e.from} />{e.to && <><ArrowRight className="h-3 w-3 text-ink-3" /><Who id={e.to} /></>}{e.kind === 'catch' && <Badge tone="warn">caught</Badge>}<span className="text-ink-3">{new Date(e.t).toLocaleTimeString()}</span></div>
              <div className="text-ink-2">{e.text}</div>
            </div>
          </li>
        ))}
        {s.status === 'running' && <li className="px-3"><span className="inline-flex gap-1">{[0, 1, 2].map((k) => <span key={k} className="h-1.5 w-1.5 rounded-full bg-cyan-500 motion-safe:animate-bounce" style={{ animationDelay: `${k * 120}ms` }} />)}</span></li>}
      </ol>
      {s.turns.length > 0 && (
        <div className="border-t border-line px-5 py-3">
          <div className="mb-1.5 text-[12.5px] font-semibold text-ink-2">Exact prompts and answers</div>
          {s.turns.map((t, i) => (
            <div key={i} className="border-b border-line/60 last:border-0">
              <button className="flex w-full items-center gap-2 py-1.5 text-left text-[12.5px] cursor-pointer" onClick={() => setOpen(open === i ? null : i)}>
                <ChevronDown className={cn('h-3.5 w-3.5 transition-transform', open !== i && '-rotate-90')} /><Who id={t.station} /><span className="text-ink-3">round {t.round} · {t.via === 'demo' ? 'sample answer' : aiName()}{t.ms ? ` · ${(t.ms / 1000).toFixed(1)} s` : ''}</span>
              </button>
              {open === i && <div className="grid gap-2 pb-3 lg:grid-cols-2"><pre className="mono max-h-72 overflow-auto rounded-lg bg-sunken p-2 text-[12px]">{t.prompt}</pre><pre className="mono max-h-72 overflow-auto rounded-lg bg-sunken p-2 text-[12px]">{t.answer}</pre></div>}
            </div>
          ))}
        </div>
      )}
    </Card>
  )
}

function Results({ s, author }: { s: RunState; author?: string }) {
  const [openId, setOpenId] = useState<string | null>(null)
  const [dl, setDl] = useState('')
  const o = s.opts!
  const n = (st: string) => s.entries.filter((e) => e.status === st).length
  const order: Record<string, number> = { fail: 0, error: 1, unknown: 2, pass: 3 }
  const sorted = [...s.entries].sort((a, z) => (order[a.status] ?? 9) - (order[z.status] ?? 9))
  const doc = (id: string) => s.validation.find((d) => d.id === id)
  const download = async (fmt: 'html' | 'pdf' | 'xlsx' | 'pptx') => {
    setDl(fmt)
    try { downloadBlob(`verity_${o.schema}_${o.table}.${fmt}`.toLowerCase(), await apiBlob('/verity/report', { query: { fmt }, body: { ...reportPayload(s), author } })) }
    catch (e) { toast.error((e as Error).message) } finally { setDl('') }
  }
  const share = () => [`Verity Loop: ${o.schema}.${o.table} (${o.env})`, `${n('pass')} passed, ${n('fail')} failed, ${n('error')} could not run; ${s.caught} ${aiName()} mistakes caught.`, s.overall && `Critic: ${s.overall}`,
    ...s.findings.map((f) => `- ${f}`), s.forecast?.outlook && `Outlook ${s.forecast.outlook.score}/100 (${s.forecast.outlook.band}).`].filter(Boolean).join('\n')
  return (
    <Card data-testid="verity-results">
      <CardHeader title="Verity report" description={`${o.schema}.${o.table} in ${o.env}${s.window ? ` · ${s.window.column} ${s.window.from} to ${s.window.to}` : ''} · ${s.entries.length} tests after ${s.rounds} round${s.rounds === 1 ? '' : 's'}`} />
      <div className="space-y-4 px-5 pb-5">
        <div className="flex flex-wrap gap-2" data-testid="verity-downloads">
          <Button size="sm" variant="primary" icon={<FileText className="h-3.5 w-3.5" />} loading={dl === 'html'} onClick={() => download('html')} data-testid="dl-html">HTML</Button>
          <Button size="sm" icon={<Download className="h-3.5 w-3.5" />} loading={dl === 'pdf'} onClick={() => download('pdf')} data-testid="dl-pdf">PDF</Button>
          <Button size="sm" icon={<FileSpreadsheet className="h-3.5 w-3.5" />} loading={dl === 'xlsx'} onClick={() => download('xlsx')} data-testid="dl-xlsx">Excel</Button>
          <Button size="sm" icon={<Presentation className="h-3.5 w-3.5" />} loading={dl === 'pptx'} onClick={() => download('pptx')} data-testid="dl-pptx">PowerPoint</Button>
          <Button size="sm" variant="ghost" icon={<FileJson className="h-3.5 w-3.5" />} onClick={() => downloadText(`verity_${o.table}.json`.toLowerCase(), JSON.stringify(s, null, 2), 'application/json')}>JSON</Button>
          <Button size="sm" variant="ghost" icon={<ClipboardCopy className="h-3.5 w-3.5" />} onClick={async () => (await copyText(share())) ? toast.success('Summary copied') : toast.error('Your browser blocked copying. Use JSON or the HTML report instead.')}>Copy summary</Button>
        </div>
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-5">
          {([['Passed', n('pass'), 'text-ok'], ['Failed', n('fail'), 'text-bad'], ['Could not run', n('error'), 'text-warn'], ['Dropped', s.dropped.length, 'text-ink-3'], [`${aiName()} mistakes caught`, s.caught, 'text-amber-600']] as const).map(([l, v, c]) => (
            <div key={l} className="rounded-xl border border-line p-3"><div className="text-[12px] text-ink-3">{l}</div><div className={cn('text-[24px] font-extrabold tabular', c)}>{v}</div></div>
          ))}
        </div>
        {s.issues.length > 0 && <div className="flex gap-2 rounded-xl border border-warn/30 bg-warn/[0.07] p-3 text-[13px]" data-testid="verity-issues"><AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-warn" /><div><b>Some steps did not finish, but every test that ran is reported.</b><ul className="list-disc pl-5 text-ink-2">{s.issues.map((x) => <li key={x}>{x}</li>)}</ul></div></div>}
        {s.overall && <p className="rounded-xl bg-sunken/60 p-3 text-[13.5px] text-ink-2"><b className="text-ink">Critic:</b> {s.overall}</p>}
        {s.findings.length > 0 && <div><div className="mb-1 text-[13px] font-bold">Real data problems, each proven by a failing test</div><ul className="list-disc space-y-0.5 pl-5 text-[13px] text-bad" data-testid="verified-findings">{s.findings.map((f) => <li key={f}>{f}</li>)}</ul></div>}
        {s.unverified.length > 0 && <div className="rounded-xl border border-dashed border-line p-3 text-[12.5px] text-ink-3"><b>Claims no test proved</b> (kept aside, not counted): {s.unverified.join('; ')}</div>}
        <div className="overflow-hidden rounded-xl border border-line">
          {/* three columns that wrap: nothing is cut off, however narrow the page */}
          <table className="w-full table-fixed text-[13px]" aria-label="Verity tests">
            <colgroup><col className="w-[78px]" /><col /><col className="w-[32%]" /></colgroup>
            <thead><tr className="bg-sunken text-left text-[12px] text-ink-3"><th className="px-3 py-2">Result</th><th className="px-3 py-2">Test (click for what it checks, SQL and rows)</th><th className="px-3 py-2">Observed</th></tr></thead>
            <tbody>{sorted.map((e: Entry) => (
              <Fragment key={e.id}>
                <tr className="cursor-pointer border-t border-line" onClick={() => setOpenId(openId === e.id ? null : e.id)}>
                  <td className="px-3 py-2"><Badge tone={STATUS_TONE[e.status] || 'neutral'} dot>{e.status}</Badge></td>
                  <td className="px-3 py-2 break-words"><div className="font-semibold">{e.title}</div><div className="text-[12px] text-ink-3">{e.id} · {e.about?.kind || e.category} · {e.severity}{(s.history[e.id]?.length || 0) > 1 && <span className="ml-1 text-teal-700">· fixed in round {s.history[e.id].length}</span>}</div>
                    <div className="mt-1 flex flex-wrap items-center gap-1.5 text-[12px]">
                      {doc(e.id) && <Badge tone={DOC_TONE[doc(e.id)!.status]}>SQL {DOC_LABEL[doc(e.id)!.status]}</Badge>}
                      {s.verdicts[e.id] && <><Badge tone={VERDICT_TONE[s.verdicts[e.id].verdict]}>Critic: {s.verdicts[e.id].verdict}</Badge><span className="min-w-0 text-ink-3 line-clamp-1">{s.verdicts[e.id].reason}</span></>}
                    </div></td>
                  <td className="px-3 py-2 text-[12.5px] text-ink-2 break-words"><span className="line-clamp-3" title={e.error || e.observed}>{e.error || e.observed}</span></td>
                </tr>
                {openId === e.id && <tr className="bg-sunken/40"><td colSpan={3} className="px-3 py-3"><TestDetail e={e} d={doc(e.id)} areas={s.areas.filter((a) => (a.covered_by || []).includes(e.id))} /></td></tr>}
              </Fragment>
            ))}</tbody>
          </table>
        </div>
        {s.rejected.length > 0 && <div className="rounded-xl border border-bad/25 bg-bad/[0.05] p-3 text-[12.5px]"><b className="text-bad">Blocked by the Guard (never ran):</b> {s.rejected.map((r) => `${r.id} - ${r.reason}`).join('; ')}</div>}
        {s.missing.length > 0 && <div><div className="mb-1 text-[13px] font-bold">Checks the Critic says are still missing</div><ul className="list-disc space-y-0.5 pl-5 text-[13px] text-ink-2">{s.missing.map((m) => <li key={m}>{m}</li>)}</ul></div>}
      </div>
    </Card>
  )
}

const cell = (v: unknown) => (v == null ? '' : typeof v === 'object' ? JSON.stringify(v) : String(v))

/** Everything about one test: what it checks, why, how to read the result, what it covers, the SQL and sample rows. */
function TestDetail({ e, d, areas }: { e: Entry; d?: Doc; areas: RunState['areas'] }) {
  const a = e.about || {}
  const cols: string[] = e.sample?.columns || []
  const rows: any[] = (e.sample?.rows || []).slice(0, 10)
  return (
    <div className="space-y-3" data-testid={`detail-${e.id}`}>
      <div className="grid gap-3 text-[12.5px] sm:grid-cols-3">
        <div><div className="mb-0.5 font-bold text-ink">What it checks{a.kind ? ` · ${a.kind}` : ''}</div><p className="text-ink-2">{a.checks || e.title}</p></div>
        <div><div className="mb-0.5 font-bold text-ink">Why it matters</div><p className="text-ink-2">{a.matters || e.rationale || '-'}</p></div>
        <div><div className="mb-0.5 font-bold text-ink">How to read the result</div><p className="text-ink-2">{a.read || `Expected ${e.expected}.`}</p></div>
      </div>
      <div className="flex flex-wrap gap-x-6 gap-y-1 rounded-lg bg-surface px-3 py-2 text-[12.5px]">
        <span><span className="text-ink-3">Expected</span> <b>{e.expected || '-'}</b></span>
        <span><span className="text-ink-3">Observed</span> <b className={e.status === 'fail' ? 'text-bad' : e.status === 'error' ? 'text-warn' : 'text-ok'}>{e.error || e.observed || '-'}</b></span>
        {e.runtime_ms != null && <span><span className="text-ink-3">Ran in</span> <b>{e.runtime_ms} ms</b></span>}
        {areas.length > 0 && <span><span className="text-ink-3">Covers</span> <b>{areas.map((x) => x.title).join('; ')}</b></span>}
      </div>
      {e.reasoning && <p className="text-[12.5px] text-ink-2">{e.reasoning}</p>}
      <SqlDiff d={d} sql={e.sql} />
      {rows.length > 0 && (
        <div>
          <div className="mb-1 text-[12px] font-semibold text-ink-3">Sample rows ({rows.length} of {e.rows_returned ?? rows.length})</div>
          <div className="max-h-64 overflow-auto rounded-lg border border-line bg-surface">
            <table className="text-[12px]"><thead className="sticky top-0 bg-sunken"><tr>{cols.map((c) => <th key={c} className="whitespace-nowrap px-2 py-1 text-left font-semibold text-ink-3">{c}</th>)}</tr></thead>
              <tbody>{rows.map((r, i) => <tr key={i} className="border-t border-line">{cols.map((c, j) => <td key={c} className="mono whitespace-nowrap px-2 py-0.5">{cell(Array.isArray(r) ? r[j] : r?.[c])}</td>)}</tr>)}</tbody></table>
          </div>
        </div>
      )}
    </div>
  )
}

function CoverageCard({ s }: { s: RunState }) {
  const req = s.areas.filter((a) => a.required)
  const tested = s.areas.filter((a) => (a.covered_by || []).length)
  const status = (id: string) => s.entries.find((e) => e.id === id)?.status
  return (
    <Card data-testid="coverage-card">
      <CardHeader icon={<ListChecks className="h-4 w-4" />} title="Coverage" description={`The Studio listed ${s.areas.length} areas from the table profile (${req.length} required); ${aiName()} planned the tests to cover them. ${tested.length} of ${s.areas.length} areas are covered by tests that ran.`} />
      <div className="overflow-x-auto px-5 pb-5">
        <table className="w-full min-w-[640px] text-[12.5px]" aria-label="Coverage">
          <thead><tr className="text-left text-[12px] text-ink-3"><th className="py-1.5 pr-3">Area</th><th className="py-1.5 pr-3">Columns</th><th className="py-1.5 pr-3">Tests</th></tr></thead>
          <tbody>{s.areas.map((a) => {
            const by = a.covered_by || []
            return (
              <tr key={a.id} className="border-t border-line align-top">
                <td className="py-1.5 pr-3"><div className="font-semibold">{a.title}</div><div className="text-[12px] text-ink-3">{a.id} · {a.category}{a.required ? ' · required' : ' · optional'}</div></td>
                <td className="py-1.5 pr-3 mono text-[12px] text-ink-2 break-words">{a.columns.slice(0, 12).join(', ')}{a.columns.length > 12 ? ` +${a.columns.length - 12}` : ''}{!a.columns.length && '-'}</td>
                <td className="py-1.5 pr-3">{by.length ? <div className="flex flex-wrap gap-1">{by.map((id) => <Badge key={id} tone={STATUS_TONE[status(id) || 'unknown'] || 'neutral'}>{id}</Badge>)}</div> : <Badge tone={a.required ? 'bad' : 'neutral'}>{a.required ? 'not tested' : 'not tested (optional)'}</Badge>}</td>
              </tr>
            )
          })}</tbody>
        </table>
        {s.skipped.length > 0 && <p className="mt-2 text-[12px] text-ink-3"><b>Skipped by {aiName()}:</b> {s.skipped.map((x) => `${x.item}${x.why ? ` (${x.why})` : ''}`).join('; ')}</p>}
      </div>
    </Card>
  )
}

function SqlDiff({ d, sql }: { d?: Doc; sql: string }) {
  if (!d || d.status === 'ok') return <pre className="mono whitespace-pre-wrap break-words rounded-lg bg-surface p-2 text-[12px]">{sql}</pre>
  return (
    <div className="grid gap-2">
      <div><div className="mb-1 text-[12px] font-semibold text-ink-3">{aiName()} wrote</div><pre className="mono whitespace-pre-wrap break-words rounded-lg bg-bad/[0.05] p-2 text-[12px]">{d.original}</pre></div>
      <div><div className="mb-1 text-[12px] font-semibold text-ink-3">SQL Validator ran</div><pre className="mono whitespace-pre-wrap break-words rounded-lg bg-ok/[0.06] p-2 text-[12px]">{sql}</pre></div>
      {d.fixes.length > 0 && <ul className="list-disc pl-5 text-[12px] text-ink-2">{d.fixes.map((f) => <li key={f}>{f}</li>)}</ul>}
    </div>
  )
}

function ValidatorCard({ docs }: { docs: Doc[] }) {
  const n = (k: Doc['status']) => docs.filter((d) => d.status === k).length
  return (
    <Card data-testid="validator-card">
      <CardHeader icon={<ListChecks className="h-4 w-4" />} title="SQL Validator" description={`${docs.length} statements checked · ${n('ok')} clean · ${n('corrected')} corrected · ${n('repair')} sent back · ${n('blocked')} blocked`} />
      <div className="space-y-2 px-5 pb-5">
        {docs.filter((d) => d.status !== 'ok' || d.earlier?.length).map((d) => (
          <div key={d.id} className="rounded-xl border border-line p-3 text-[12.5px]">
            <div className="flex flex-wrap items-center gap-2"><b className="mono">{d.id}</b><Badge tone={DOC_TONE[d.status]}>{d.status !== 'repair' && d.earlier?.some((x) => x.status === 'repair') ? 'repaired' : d.earlier?.length && d.status !== 'repair' ? 'rewritten' : DOC_LABEL[d.status]}</Badge>
              {[...new Set([...(d.earlier || []).flatMap((x) => x.hallucinated), ...d.hallucinated])].map((h) => <Badge key={h} tone="bad"><AlertTriangle className="h-3 w-3" />invented: {h}</Badge>)}</div>
            {d.earlier?.map((x, i) => <div key={i} className="mt-1 text-ink-3">Round {i + 1}: {DOC_LABEL[x.status as Doc['status']] || x.status} - {x.issues.join('; ')}</div>)}
            {d.fixes.length > 0 && <ul className="mt-1 list-disc pl-5 text-ink-2">{d.fixes.map((f) => <li key={f}>{f}</li>)}</ul>}
            {d.issues.length > 0 && <ul className="mt-1 list-disc pl-5 text-warn">{d.issues.map((f) => <li key={f}>{f}</li>)}</ul>}
          </div>
        ))}
        {!docs.some((d) => d.status !== 'ok' || d.earlier?.length) && <p className="text-[13px] text-ok">Every statement was clean as written.</p>}
      </div>
    </Card>
  )
}

function ForecastCard({ f }: { f: any }) {
  const v = f.volume
  const data = useMemo(() => v?.ok ? [
    ...v.history.map((h: any) => ({ day: h.day, value: h.value, fitted: h.fitted, anomaly: h.anomaly ? h.value : null })),
    ...v.forecast.map((p: any) => ({ day: p.day, yhat: p.yhat, band: [p.lo80, p.hi80], band95: [p.lo95, p.hi95] })),
  ] : [], [v])
  const score = f.outlook?.score ?? 0
  const ring = score >= 80 ? '#059669' : score >= 55 ? '#D97706' : '#DC2626'
  const k = (x: number) => (x >= 1e6 ? `${(x / 1e6).toFixed(1)}M` : x >= 1e3 ? `${Math.round(x / 1e3)}k` : String(x))
  return (
    <Card data-testid="forecast-card">
      <CardHeader icon={<Sparkles className="h-4 w-4" />} title="Forecast and outlook" description={v?.ok ? `${v.model} on ${v.days} days${v.mape != null ? ` · backtest error ${v.mape}%` : ''} · unusual days need two detectors to agree (robust z-score and IsolationForest)` : (v?.reason || '')} />
      <div className="space-y-4 px-5 pb-5">
        <div className="flex flex-wrap items-center gap-5">
          <div className="relative grid h-24 w-24 place-items-center rounded-full" style={{ background: `conic-gradient(${ring} ${score * 3.6}deg, rgb(var(--sunken)) 0)` }}>
            <div className="grid h-[74px] w-[74px] place-items-center rounded-full bg-surface"><div className="text-center"><div className="text-[24px] font-extrabold tabular" style={{ color: ring }}>{score}</div><div className="text-[12px] text-ink-3">{f.outlook?.band}</div></div></div>
          </div>
          <ul className="min-w-0 flex-1 list-disc space-y-0.5 pl-5 text-[13px] text-ink-2">{(f.outlook?.lines || []).map((l: string) => <li key={l}>{l}</li>)}</ul>
        </div>
        {v?.ok && (
          <ChartFrame title="Rows loaded with forecast" spec={specFromRows('Rows loaded with forecast', data, 'day', [{ key: 'value', name: 'Rows loaded' }, { key: 'yhat', name: 'Forecast', line: true }, { key: 'fitted', name: 'Model', line: true }], 'mixed', { y_label: 'rows' })}>
          <div className="h-[280px]">
            <ResponsiveContainer>
              <ComposedChart data={data} margin={{ top: 8, right: 12, left: 0, bottom: 0 }}>
                <CartesianGrid stroke="rgb(var(--line))" vertical={false} />
                <XAxis dataKey="day" {...axis} minTickGap={28} tickFormatter={(d) => String(d).slice(5)} />
                <YAxis {...axis} width={52} tickFormatter={k} />
                <Tooltip formatter={(val: any, name: any) => [Array.isArray(val) ? `${k(val[0])} – ${k(val[1])}` : Number(val).toLocaleString(), name]} contentStyle={{ borderRadius: 12, border: '1px solid rgb(var(--line))', fontSize: 12 }} />
                <Area dataKey="band95" name="95% range" stroke="none" fill="#BAE6FD" fillOpacity={0.6} isAnimationActive={false} />
                <Area dataKey="band" name="80% range" stroke="none" fill="#38BDF8" fillOpacity={0.45} isAnimationActive={false} />
                <Line dataKey="value" name="Rows loaded" stroke="#0B66C3" strokeWidth={2} dot={false} isAnimationActive={false} />
                <Line dataKey="fitted" name="Model" stroke="#C27400" strokeDasharray="4 3" strokeWidth={1} dot={false} isAnimationActive={false} />
                <Line dataKey="yhat" name="Forecast" stroke="#C27400" strokeWidth={2.4} dot={false} isAnimationActive={false} />
                <Scatter dataKey="anomaly" name="Unusual day" fill="#DC2626" isAnimationActive={false} />
              </ComposedChart>
            </ResponsiveContainer>
          </div>
          </ChartFrame>
        )}
        {f.drift?.length > 0 && (
          <div className="overflow-hidden rounded-xl border border-line">
            <table className="w-full text-[12.5px]" aria-label="Column drift">
              <thead><tr className="bg-sunken text-left text-[12px] text-ink-3"><th className="px-3 py-2">Column</th><th className="px-3 py-2">Last {f.drift[0].series.length} days</th><th className="px-3 py-2 text-right">Now</th><th className="px-3 py-2 text-right">Trend / day</th><th className="px-3 py-2 text-right">Crosses {''}threshold in</th><th className="px-3 py-2">Risk</th></tr></thead>
              <tbody>{f.drift.slice(0, 12).map((d: any) => (
                <tr key={d.column + d.metric} className="border-t border-line">
                  <td className="px-3 py-1.5"><span className="mono font-semibold">{d.column}</span> <span className="text-ink-3">{({ nulls: 'NULL', negs: 'negative', zeros: 'zero' } as Record<string, string>)[d.metric]} %</span></td>
                  <td className="w-40 px-3 py-1"><div className="h-7 w-36"><ResponsiveContainer><LineChart data={d.series}><Line dataKey="pct" stroke={d.risk === 'high' ? '#DC2626' : d.risk === 'medium' ? '#D97706' : '#059669'} strokeWidth={1.6} dot={false} isAnimationActive={false} /></LineChart></ResponsiveContainer></div></td>
                  <td className="px-3 py-1.5 text-right tabular">{d.current_pct}%</td>
                  <td className="px-3 py-1.5 text-right tabular">{d.slope_pct_per_day > 0 ? '+' : ''}{d.slope_pct_per_day}</td>
                  <td className="px-3 py-1.5 text-right tabular">{d.days_to_threshold != null ? `${d.days_to_threshold} d (${d.threshold_pct}%)` : '-'}</td>
                  <td className="px-3 py-1.5"><Badge tone={d.risk === 'high' ? 'bad' : d.risk === 'medium' ? 'warn' : 'ok'}>{d.risk}</Badge></td>
                </tr>
              ))}</tbody>
            </table>
          </div>
        )}
      </div>
    </Card>
  )
}
