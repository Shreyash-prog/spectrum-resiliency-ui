/* eslint-disable @typescript-eslint/no-explicit-any */
// Test run (pre-flight checks + a simulated framework run) and the insert gate
// that stops INSERT scripts and saves while a config has errors.
import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { motion, useReducedMotion } from 'framer-motion'
import {
  AlertTriangle, CheckCircle2, CircleDashed, Database, FlaskConical, MinusCircle, Play, RotateCcw, ShieldAlert, ShieldCheck, XCircle,
} from 'lucide-react'
import { toast } from 'sonner'
import { api } from '@/lib/api'
import { cn, downloadText, stamp } from '@/lib/utils'
import { Badge, Button, Segmented } from '@/components/ui/core'
import { Drawer } from '@/components/ui/overlay'
import { useAuth } from '@/lib/auth'
import { useEnv } from '@/lib/env'
import { downloadCsv, downloadReport, slug } from '@/lib/report'
import { DownloadMenu } from '@/components/ui/download-menu'
import { DataTable, type Column } from '@/components/ui/table'
import type { LintResult } from './hooks'
import { batchTestReport, testRunCsv, testRunReport, type BatchItem } from './testReport'

export type CheckStatus = 'pass' | 'warn' | 'fail' | 'skip'
export type TestCheck = { id: string; group: string; title: string; status: CheckStatus; reason?: string; path?: string }
export type TestStep = { id: string; title: string; detail: string; status: CheckStatus; duration_ms: number; outputs: Record<string, any>; reason?: string | null }
export type TestResult = {
  framework: 'eh' | 's3'; mode: string; run_mode: 'mock' | 'live'; verdict: 'ready' | 'at_risk' | 'blocked'; headline: string
  score: number; insertable: boolean; window: { start: string; end: string; days: number; how: string }
  checks: TestCheck[]; steps: TestStep[]; preview: Record<string, any>; counts: Record<CheckStatus, number>; simulated_ms: number; generated_at: string
}

export const STATUS_META: Record<CheckStatus, { label: string; icon: ReactNode; text: string; bg: string; ring: string }> = {
  pass: { label: 'Passed', icon: <CheckCircle2 className="h-4 w-4" />, text: 'text-ok', bg: 'bg-ok/10', ring: 'ring-ok/30' },
  warn: { label: 'Warning', icon: <AlertTriangle className="h-4 w-4" />, text: 'text-warn', bg: 'bg-warn/10', ring: 'ring-warn/30' },
  fail: { label: 'Failed', icon: <XCircle className="h-4 w-4" />, text: 'text-bad', bg: 'bg-bad/10', ring: 'ring-bad/30' },
  skip: { label: 'Not run', icon: <MinusCircle className="h-4 w-4" />, text: 'text-ink-3', bg: 'bg-sunken', ring: 'ring-line' },
}

const VERDICT = {
  ready: { tone: 'ok', icon: <ShieldCheck className="h-5 w-5" />, label: 'Ready', bar: 'from-ok/20 via-ok/5 ring-ok/25', text: 'text-ok' },
  at_risk: { tone: 'warn', icon: <ShieldAlert className="h-5 w-5" />, label: 'Review', bar: 'from-warn/20 via-warn/5 ring-warn/25', text: 'text-warn' },
  blocked: { tone: 'bad', icon: <XCircle className="h-5 w-5" />, label: 'Blocked', bar: 'from-bad/20 via-bad/5 ring-bad/25', text: 'text-bad' },
} as const

// --------------------------------------------------------------------------- insert gate

type GateItem = { key: string; config: any; row?: Record<string, any>; framework?: 'eh' | 's3' }

/** Lints a set of configs (debounced) and says which ones must not be inserted. */
export function useInsertGate(items: GateItem[]) {
  const [results, setResults] = useState<Record<string, LintResult>>({})
  const [loading, setLoading] = useState(false)
  const sig = useMemo(() => JSON.stringify(items.map((i) => [i.key, i.config, i.row?.workflow_nm, i.row?.mapping_nm, i.row?.job_nm])), [items])
  useEffect(() => {
    if (!items.length) { setResults({}); return }
    let live = true
    setLoading(true)
    const t = setTimeout(() => {
      api<{ results: LintResult[] }>('/studio/lint', { body: { items: items.map((i) => ({ config: i.config, row: i.row, framework: i.framework })) } })
        .then((r) => { if (live) setResults(Object.fromEntries(items.map((i, n) => [i.key, r.results[n]]))) })
        .catch(() => undefined)
        .finally(() => live && setLoading(false))
    }, 350)
    return () => { live = false; clearTimeout(t) }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sig])
  const blocked = items.filter((i) => results[i.key]?.counts.error)
  return { results, loading, blocked, ok: !loading && blocked.length === 0 && Object.keys(results).length >= items.length }
}

export function InsertGateBanner({ blocked, results, names, onFix, onRemove }: {
  blocked: { key: string }[]; results: Record<string, LintResult>; names: (key: string) => string
  onFix?: (key: string) => void; onRemove?: (key: string) => void
}) {
  if (!blocked.length) return null
  return (
    <div role="alert" data-testid="insert-gate" className="rounded-xl border border-bad/30 bg-bad/[0.06] p-4">
      <div className="flex items-center gap-2 text-[14px] font-bold text-bad"><ShieldAlert className="h-4 w-4" />
        {blocked.length === 1 ? 'One config has errors, so it can’t be inserted' : `${blocked.length} configs have errors, so they can’t be inserted`}
      </div>
      <p className="mt-1 text-[12.5px] text-ink-2">INSERT and MERGE scripts stay locked until every config passes. Fix the config, or take it out of the script.</p>
      <ul className="mt-3 space-y-2">
        {blocked.slice(0, 6).map((b) => (
          <li key={b.key} className="rounded-lg bg-surface px-3 py-2 ring-1 ring-inset ring-line">
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-mono text-[12.5px] font-semibold">{names(b.key)}</span>
              <span className="ml-auto flex gap-1">
                {onFix && <Button size="sm" variant="ghost" onClick={() => onFix(b.key)}>Fix</Button>}
                {onRemove && <Button size="sm" variant="ghost" onClick={() => onRemove(b.key)}>Remove</Button>}
              </span>
            </div>
            <ul className="mt-1 space-y-0.5">
              {results[b.key]?.issues.filter((i) => i.severity === 'error').slice(0, 3).map((i) => (
                <li key={i.path + i.message} className="text-[12px] text-ink-2"><span className="font-mono text-bad">{i.path}</span> {i.message}</li>
              ))}
            </ul>
          </li>
        ))}
      </ul>
    </div>
  )
}

// --------------------------------------------------------------------------- report pieces

export function ScoreRing({ value, tone, size = 76 }: { value: number; tone: 'ok' | 'warn' | 'bad' | 'brand'; size?: number }) {
  const r = size / 2 - 6, c = 2 * Math.PI * r
  const reduce = useReducedMotion()
  return (
    <div className="relative shrink-0" style={{ width: size, height: size }} aria-label={`Score ${value} out of 100`} role="img">
      <svg width={size} height={size} className="-rotate-90">
        <circle cx={size / 2} cy={size / 2} r={r} fill="none" strokeWidth="7" className="stroke-line" />
        <motion.circle cx={size / 2} cy={size / 2} r={r} fill="none" strokeWidth="7" strokeLinecap="round"
          className={{ ok: 'stroke-ok', warn: 'stroke-warn', bad: 'stroke-bad', brand: 'stroke-brand-500' }[tone]}
          strokeDasharray={c} initial={{ strokeDashoffset: c }} animate={{ strokeDashoffset: c * (1 - value / 100) }}
          transition={{ duration: reduce ? 0 : 0.9, ease: [0.2, 0.8, 0.2, 1] }} />
      </svg>
      <span className="absolute inset-0 grid place-items-center text-[18px] font-extrabold tabular">{value}</span>
    </div>
  )
}

function Outputs({ o }: { o: Record<string, any> }) {
  const entries = Object.entries(o).filter(([k]) => k !== 'by_code')
  if (!entries.length && !o.by_code?.length) return null
  return (
    <div className="mt-2 space-y-1.5">
      {entries.length > 0 && (
        <div className="flex flex-wrap gap-1.5">
          {entries.map(([k, v]) => Array.isArray(v) ? null : (
            <span key={k} className="rounded-md bg-sunken px-2 py-0.5 text-[12px]"><span className="text-ink-3">{k.replace(/_/g, ' ')}</span> <span className="font-semibold tabular">{typeof v === 'number' ? v.toLocaleString() : String(v)}</span></span>
          ))}
        </div>
      )}
      {entries.filter(([, v]) => Array.isArray(v)).map(([k, v]) => (
        <div key={k} className="space-y-0.5">{(v as any[]).slice(0, 4).map((x, i) => <div key={i} className="truncate font-mono text-[12px] text-ink-2" title={String(x)}>{String(x)}</div>)}</div>
      ))}
      {o.by_code?.length > 0 && (
        <div className="flex flex-wrap gap-1.5">{o.by_code.map((b: any) => <span key={b.error_code} className="rounded-md bg-bad/10 px-2 py-0.5 font-mono text-[12px] text-bad" title={b.error_msg}>{b.error_code} · {b.rows.toLocaleString()}</span>)}</div>
      )}
    </div>
  )
}

/** Steps appear one by one, paced by their simulated durations (about 3 s in total). */
function Timeline({ steps, runKey }: { steps: TestStep[]; runKey: number }) {
  const reduce = useReducedMotion()
  const [shown, setShown] = useState(reduce ? steps.length : 0)
  const timers = useRef<number[]>([])
  useEffect(() => {
    timers.current.forEach(clearTimeout)
    if (reduce) { setShown(steps.length); return }
    setShown(0)
    const total = steps.reduce((a, s) => a + Math.max(s.duration_ms, 50), 0) || 1
    let at = 120
    steps.forEach((s, i) => {
      timers.current.push(window.setTimeout(() => setShown(i + 1), at))
      at += Math.max(140, (Math.max(s.duration_ms, 50) / total) * 2800)
    })
    return () => timers.current.forEach(clearTimeout)
  }, [steps, runKey, reduce])
  return (
    <ol className="relative space-y-1" data-testid="testrun-steps">
      {steps.map((s, i) => {
        const m = STATUS_META[s.status]
        const done = i < shown, running = i === shown
        return (
          <li key={s.id} className="relative flex gap-3 pb-3">
            {i < steps.length - 1 && <span className={cn('absolute left-[15px] top-8 h-[calc(100%-24px)] w-0.5 transition-colors duration-300', done ? (s.status === 'fail' ? 'bg-bad/40' : 'bg-ok/40') : 'bg-line')} />}
            <span className={cn('relative z-10 grid h-8 w-8 shrink-0 place-items-center rounded-full ring-1 ring-inset transition-colors duration-300',
              done ? cn(m.bg, m.text, m.ring) : running ? 'bg-brand-50 text-brand-600 ring-brand-500/40' : 'bg-sunken text-ink-3 ring-line')}>
              {done ? m.icon : running ? <CircleDashed className="h-4 w-4 animate-spin" /> : <span className="text-[12px] font-bold">{i + 1}</span>}
            </span>
            <div className={cn('min-w-0 flex-1 pt-1 transition-opacity duration-300', done || running ? 'opacity-100' : 'opacity-45')}>
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-[13.5px] font-semibold">{s.title}</span>
                {done && s.status !== 'pass' && <Badge tone={s.status === 'fail' ? 'bad' : s.status === 'warn' ? 'warn' : 'neutral'}>{m.label}</Badge>}
                {done && s.duration_ms > 0 && <span className="ml-auto text-[12px] text-ink-3 tabular">{s.duration_ms >= 1000 ? `${(s.duration_ms / 1000).toFixed(1)} s` : `${s.duration_ms} ms`}</span>}
              </div>
              <p className="mt-0.5 break-words text-[12.5px] text-ink-2 [overflow-wrap:anywhere]">{s.detail}</p>
              {done && s.reason && <p className={cn('mt-1 rounded-md px-2 py-1 text-[12px]', m.bg, m.text)}>{s.reason}</p>}
              {done && <Outputs o={s.outputs} />}
            </div>
          </li>
        )
      })}
    </ol>
  )
}

export function TestRunReport({ result, runKey = 0 }: { result: TestResult; runKey?: number }) {
  const v = VERDICT[result.verdict]
  const groups = useMemo(() => {
    const g = new Map<string, TestCheck[]>()
    const order: Record<CheckStatus, number> = { fail: 0, warn: 1, pass: 2, skip: 3 }
    ;[...result.checks].sort((a, b) => order[a.status] - order[b.status]).forEach((c) => g.set(c.group, [...(g.get(c.group) || []), c]))
    return [...g.entries()]
  }, [result])
  const prev = result.preview || {}
  return (
    <div className="space-y-5" data-testid="testrun-report" data-verdict={result.verdict}>
      <div className={cn('flex flex-wrap items-center gap-4 rounded-2xl bg-gradient-to-r to-transparent p-4 ring-1 ring-inset', v.bar)}>
        <ScoreRing value={result.score} tone={v.tone} />
        <div className="min-w-0 flex-1">
          <div className={cn('flex items-center gap-2 text-[15px] font-bold', v.text)}>{v.icon}{v.label}</div>
          <p className="mt-0.5 text-[14px] font-semibold text-ink">{result.headline}</p>
          <p className="mt-1 text-[12.5px] text-ink-3">{result.run_mode === 'live' ? 'Live checks against the database (read-only)' : 'Mock run - no database or files touched'} · window {result.window.start} to {result.window.end} ({result.window.days} day{result.window.days === 1 ? '' : 's'})</p>
        </div>
        <div className="flex flex-wrap gap-1.5">
          {(['pass', 'warn', 'fail', 'skip'] as CheckStatus[]).map((s) => result.counts[s] ? (
            <span key={s} className={cn('inline-flex items-center gap-1 rounded-full px-2.5 py-1 text-[12px] font-semibold ring-1 ring-inset', STATUS_META[s].bg, STATUS_META[s].text, STATUS_META[s].ring)}>{STATUS_META[s].icon}{result.counts[s]} {STATUS_META[s].label.toLowerCase()}</span>
          ) : null)}
        </div>
      </div>

      <div className="grid gap-5 lg:grid-cols-2">
        <section>
          <h3 className="mb-3 flex items-center gap-2 text-[14px] font-bold"><Play className="h-4 w-4 text-brand-600" />What the job would do</h3>
          <Timeline steps={result.steps} runKey={runKey} />
        </section>
        <section>
          <h3 className="mb-3 flex items-center gap-2 text-[14px] font-bold"><ShieldCheck className="h-4 w-4 text-brand-600" />Checks and why</h3>
          <div className="space-y-3">
            {groups.map(([g, cs]) => (
              <div key={g} className="rounded-xl border border-line">
                <div className="flex items-center justify-between border-b border-line px-3 py-2 text-[12.5px] font-semibold text-ink-2">{g}
                  <span className="flex gap-1">{cs.some((c) => c.status === 'fail') ? <Badge tone="bad">{cs.filter((c) => c.status === 'fail').length} failed</Badge> : cs.some((c) => c.status === 'warn') ? <Badge tone="warn">review</Badge> : cs.every((c) => c.status === 'skip') ? <Badge>not run</Badge> : <Badge tone="ok">ok</Badge>}</span>
                </div>
                <ul className="divide-y divide-line">
                  {cs.map((c) => (
                    <li key={c.id} className="flex gap-2.5 px-3 py-2.5">
                      <span className={cn('mt-0.5', STATUS_META[c.status].text)}>{STATUS_META[c.status].icon}</span>
                      <div className="min-w-0">
                        <div className="text-[13px] font-medium">{c.title}</div>
                        {c.path && <div className="font-mono text-[12px] text-ink-3">{c.path}</div>}
                        {c.reason && <div className="mt-0.5 text-[12px] text-ink-2">{c.reason}</div>}
                      </div>
                    </li>
                  ))}
                </ul>
              </div>
            ))}
          </div>
        </section>
      </div>

      {(prev.error_rows?.length > 0 || prev.sql || prev.summary) && (
        <section>
          <h3 className="mb-3 flex items-center gap-2 text-[14px] font-bold"><Database className="h-4 w-4 text-brand-600" />Sample output (simulated)</h3>
          {prev.summary && <div className="mb-3 flex flex-wrap gap-2">{Object.entries(prev.summary).map(([k, val]) => <span key={k} className="rounded-lg bg-sunken px-3 py-1.5 text-[12.5px]"><span className="text-ink-3">{k.replace(/_/g, ' ')}</span> <b className="tabular">{typeof val === 'number' ? val.toLocaleString() : String(val)}</b></span>)}</div>}
          {prev.error_rows?.length > 0 && (
            <div className="overflow-x-auto rounded-xl border border-line">
              <table className="w-full text-left text-[12.5px]"><thead className="bg-sunken text-ink-3"><tr><th className="px-3 py-2">ERROR_CODE</th><th className="px-3 py-2">ERROR_MSG</th><th className="px-3 py-2 text-right">Rows</th></tr></thead>
                <tbody className="divide-y divide-line">{prev.error_rows.map((r: any) => <tr key={r.ERROR_CODE}><td className="px-3 py-1.5 font-mono font-semibold text-bad">{r.ERROR_CODE}</td><td className="px-3 py-1.5 text-ink-2">{r.ERROR_MSG}</td><td className="px-3 py-1.5 text-right tabular">{r.ROWS.toLocaleString()}</td></tr>)}</tbody></table>
            </div>
          )}
          {prev.sql && <pre className="mt-2 overflow-x-auto rounded-xl bg-sunken p-3 font-mono text-[12px] text-ink-2 whitespace-pre-wrap [overflow-wrap:anywhere]">{prev.sql}</pre>}
        </section>
      )}
    </div>
  )
}

// --------------------------------------------------------------------------- drawer

export function TestRunDrawer({ open, onClose, config, row, framework, connection, title }: {
  open: boolean; onClose: () => void; config: any; row?: Record<string, any>; framework?: 'eh' | 's3'; connection?: string; title?: ReactNode
}) {
  const [mode, setMode] = useState<'mock' | 'live'>('mock')
  const { env } = useEnv()
  const { user } = useAuth()
  const [result, setResult] = useState<TestResult | null>(null)
  const [busy, setBusy] = useState(false)
  const [runKey, setRunKey] = useState(0)
  useEffect(() => { if (!open) { setResult(null); setMode('mock') } }, [open])
  const run = async (m = mode) => {
    setBusy(true)
    try {
      const r = await api<TestResult>('/studio/configs/test', { body: { config, row: row || {}, framework, mode: m, connection } })
      setResult(r); setRunKey((k) => k + 1)
    } catch (e) { toast.error((e as Error).message) } finally { setBusy(false) }
  }
  return (
    <Drawer open={open} onClose={onClose} width="max-w-5xl" title={title || 'Test run'}
      description="See what this config would do before it goes anywhere. Running it is up to you - nothing is inserted or executed."
      footer={<>
        {result && <Button icon={<RotateCcw className="h-4 w-4" />} onClick={() => setRunKey((k) => k + 1)}>Replay</Button>}
        {result && <DownloadMenu label="Download report" testId="testrun-download" items={[
          { kind: 'report', label: 'HTML report', hint: 'Branded, printable - verdict, steps, checks and reasons', run: () => downloadReport(testRunReport(result, row?.mapping_nm || 'config', env, user?.email), `test_run_${slug(row?.mapping_nm || 'config')}`) },
          { kind: 'csv', label: 'Checks as CSV', hint: 'One row per check with its reason', run: () => { const c = testRunCsv([{ name: row?.mapping_nm || 'config', framework: framework || result.framework, result }]); downloadCsv(`test_run_${slug(row?.mapping_nm || 'config')}`, c.columns, c.rows) } },
          { kind: 'json', label: 'Raw JSON', run: () => downloadText(`test_run_${row?.mapping_nm || 'config'}_${stamp()}.json`, JSON.stringify(result, null, 2), 'application/json') },
        ]} />}
        <Button variant="primary" loading={busy} icon={<FlaskConical className="h-4 w-4" />} onClick={() => run()} data-testid="testrun-start">{result ? 'Run again' : mode === 'live' ? 'Run live checks' : 'Run mock test'}</Button>
      </>}>
      <div className="mb-5 flex flex-wrap items-center gap-3 rounded-xl bg-sunken p-3">
        <Segmented ariaLabel="Test mode" value={mode} onChange={(m) => setMode(m)} options={[{ value: 'mock', label: 'Mock run' }, { value: 'live', label: 'Mock + live checks' }]} />
        <p className="text-[12.5px] text-ink-2">{mode === 'mock' ? 'Simulates every step with made-up volumes. No connection needed.' : 'Also checks tables, columns and the partition key on the database. Read-only queries.'}</p>
      </div>
      {result ? <TestRunReport result={result} runKey={runKey} /> : (
        <div className="grid place-items-center rounded-2xl border border-dashed border-line py-16 text-center">
          <FlaskConical className="h-8 w-8 text-brand-500" />
          <p className="mt-3 text-[14px] font-semibold">Nothing has run yet</p>
          <p className="mt-1 max-w-sm text-[13px] text-ink-3">Choose a mode and start the test when you’re ready. You’ll see each step the job takes, every check with its reason, and sample output.</p>
        </div>
      )}
    </Drawer>
  )
}

// --------------------------------------------------------------------------- batch

export type BatchInput = { key: string; name: string; config: any; row?: Record<string, any>; framework: 'eh' | 's3'; connection?: string }

/** Test several configs one after another and offer one combined report. */
export function BatchTestDrawer({ open, onClose, items, title }: { open: boolean; onClose: () => void; items: BatchInput[]; title: string }) {
  const { env } = useEnv()
  const { user } = useAuth()
  const [mode, setMode] = useState<'mock' | 'live'>('mock')
  const [done, setDone] = useState<(BatchItem & { key: string })[]>([])
  const [busy, setBusy] = useState(false)
  const [detail, setDetail] = useState<(BatchItem & { key: string }) | null>(null)
  useEffect(() => { if (!open) { setDone([]); setDetail(null) } }, [open])
  const run = async () => {
    setBusy(true); setDone([])
    const out: (BatchItem & { key: string })[] = []
    for (const it of items) {
      try {
        const result = await api<TestResult>('/studio/configs/test', { body: { config: it.config, row: it.row || {}, framework: it.framework, mode, connection: it.connection } })
        out.push({ key: it.key, name: it.name, framework: it.framework === 'eh' ? 'EH' : 'Files export', result })
        setDone([...out])
      } catch (e) { toast.error(`${it.name}: ${(e as Error).message}`) }
    }
    setBusy(false)
  }
  const counts = { ready: done.filter((d) => d.result.verdict === 'ready').length, at_risk: done.filter((d) => d.result.verdict === 'at_risk').length, blocked: done.filter((d) => d.result.verdict === 'blocked').length }
  const cols: Column<BatchItem & { key: string }>[] = [
    { key: 'n', header: 'Config', sort: (r) => r.name, cell: (r) => <span className="font-mono text-[12.5px] font-semibold">{r.name}</span> },
    { key: 'f', header: 'Framework', cell: (r) => <Badge tone={r.framework === 'EH' ? 'brand' : 'info'}>{r.framework}</Badge> },
    { key: 'v', header: 'Verdict', sort: (r) => r.result.verdict, cell: (r) => <Badge dot tone={r.result.verdict === 'ready' ? 'ok' : r.result.verdict === 'blocked' ? 'bad' : 'warn'}>{{ ready: 'Ready', at_risk: 'Review', blocked: 'Blocked' }[r.result.verdict]}</Badge> },
    { key: 's', header: 'Score', sort: (r) => r.result.score, cell: (r) => <span className="tabular font-semibold">{r.result.score}</span> },
    { key: 'h', header: 'Why', cell: (r) => <span className="text-[12.5px] text-ink-2">{r.result.headline}</span> },
    { key: 'a', header: <span className="sr-only">Open</span>, cell: (r) => <Button size="sm" variant="ghost" onClick={() => setDetail(r)}>Details</Button> },
  ]
  return (
    <Drawer open={open} onClose={onClose} width="max-w-5xl" title={title} description="Each config gets a simulated run and its checks. Nothing is inserted or executed."
      footer={<>
        {done.length > 0 && !busy && <DownloadMenu label="Download report" testId="batch-download" items={[
          { kind: 'report', label: 'HTML report', hint: 'Summary table plus every config’s steps and checks', run: () => downloadReport(batchTestReport(done, title, env, user?.email), 'batch_test_run') },
          { kind: 'csv', label: 'All checks as CSV', run: () => { const c = testRunCsv(done); downloadCsv('batch_test_run', c.columns, c.rows) } },
          { kind: 'json', label: 'Raw JSON', run: () => downloadText(`batch_test_run_${stamp()}.json`, JSON.stringify(done, null, 2), 'application/json') },
        ]} />}
        <Button variant="primary" loading={busy} icon={<FlaskConical className="h-4 w-4" />} onClick={run} disabled={!items.length} data-testid="batch-start">{done.length ? 'Run again' : `Test ${items.length} config${items.length === 1 ? '' : 's'}`}</Button>
      </>}>
      <div className="mb-4 flex flex-wrap items-center gap-3 rounded-xl bg-sunken p-3">
        <Segmented ariaLabel="Test mode" value={mode} onChange={setMode} options={[{ value: 'mock', label: 'Mock run' }, { value: 'live', label: 'Mock + live checks' }]} />
        {busy && <span className="text-[12.5px] text-ink-2">Testing {done.length + 1} of {items.length}…</span>}
      </div>
      {done.length > 0 && (
        <div className="mb-4 grid grid-cols-3 gap-3" data-testid="batch-summary">
          {(['ready', 'at_risk', 'blocked'] as const).map((k) => (
            <div key={k} className={cn('rounded-xl p-3 ring-1 ring-inset', k === 'ready' ? 'bg-ok/10 ring-ok/25' : k === 'blocked' ? 'bg-bad/10 ring-bad/25' : 'bg-warn/10 ring-warn/25')}>
              <div className={cn('text-[22px] font-extrabold tabular', k === 'ready' ? 'text-ok' : k === 'blocked' ? 'text-bad' : 'text-warn')}>{counts[k]}</div>
              <div className="text-[12.5px] text-ink-2">{{ ready: 'Ready to insert', at_risk: 'Review first', blocked: 'Blocked by errors' }[k]}</div>
            </div>
          ))}
        </div>
      )}
      {done.length ? <DataTable rows={done} columns={cols} rowKey={(r) => r.key} label="Test results" dense /> : (
        <div className="grid place-items-center rounded-2xl border border-dashed border-line py-14 text-center"><FlaskConical className="h-8 w-8 text-brand-500" /><p className="mt-3 text-[14px] font-semibold">{items.length} config{items.length === 1 ? '' : 's'} ready to test</p><p className="mt-1 text-[13px] text-ink-3">Start when you’re ready; you can download the combined report afterwards.</p></div>
      )}
      {detail && <div className="mt-6 border-t border-line pt-5"><h3 className="mb-3 font-mono text-[14px] font-bold">{detail.name}</h3><TestRunReport result={detail.result} /></div>}
    </Drawer>
  )
}
