// glean-uniform-v2: colourful, reasoned report for executed reliability tests.
// Colour always travels with an icon and a text label.
import { useMemo, useState, type ReactNode } from 'react'
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import '@/lib/chartMotion'
import { AlertOctagon, AlertTriangle, BadgeCheck, CheckCircle2, ChevronRight, CircleDot, CircleSlash, FileCode2, FileJson, FileText, HelpCircle, Info, Lightbulb, ListChecks, Search, Target, XCircle } from 'lucide-react'
import { cn, downloadText, fmtNum } from '@/lib/utils'
import { Badge, Button, Input } from '@/components/ui/core'
import { CodeEditor } from '@/components/ui/extras'
import { MultiSelect } from '@/components/ui/select'
import { axis, ChartTooltip, fmtCell } from '@/features/dq/common'
import { CATEGORY_LABEL, DISCREPANCY_LABEL, reportToCsv, reportToHtml, SEVERITIES, STATUS_LABEL, VERDICT_LABEL, VERIFICATION_LABEL, type ReliabilityReportData, type ReportDiscrepancy, type ReportTest, type Severity, type TestStatus } from './glean'
import { ChartFrame } from '@/components/charts/ChartFrame'
import { specFromRows } from '@/lib/chartSpec'
import { aiName } from '@/lib/gleanBridge'

// ------------------------------------------------------------------ tokens
type Tone = 'ok' | 'warn' | 'bad' | 'info' | 'neutral'
const TONE_TEXT: Record<Tone, string> = { ok: 'text-ok', warn: 'text-warn', bad: 'text-bad', info: 'text-info', neutral: 'text-ink-3' }
const TONE_BG: Record<Tone, string> = { ok: 'bg-ok/10', warn: 'bg-warn/10', bad: 'bg-bad/10', info: 'bg-info/10', neutral: 'bg-sunken' }
const TONE_RING: Record<Tone, string> = { ok: 'ring-ok/25', warn: 'ring-warn/25', bad: 'ring-bad/25', info: 'ring-info/25', neutral: 'ring-line' }
const TONE_BAR: Record<Tone, string> = { ok: 'bg-ok', warn: 'bg-warn', bad: 'bg-bad', info: 'bg-info', neutral: 'bg-line-strong' }

const STATUS_META: Record<TestStatus, { tone: Tone; icon: typeof CheckCircle2 }> = {
  pass: { tone: 'ok', icon: CheckCircle2 }, fail: { tone: 'bad', icon: XCircle }, error: { tone: 'warn', icon: AlertTriangle }, unknown: { tone: 'neutral', icon: HelpCircle },
}
const SEV_META: Record<Severity, { tone: Tone; icon: typeof CheckCircle2; label: string }> = {
  critical: { tone: 'bad', icon: AlertOctagon, label: 'Critical' }, high: { tone: 'warn', icon: AlertTriangle, label: 'High' },
  medium: { tone: 'info', icon: Info, label: 'Medium' }, low: { tone: 'neutral', icon: CircleDot, label: 'Low' },
}
const VERIF_META: Record<string, { tone: Tone; icon: typeof CheckCircle2 }> = {
  confirmed: { tone: 'bad', icon: BadgeCheck }, not_reproduced: { tone: 'ok', icon: CircleSlash }, unverified: { tone: 'neutral', icon: HelpCircle },
}

export function StatusPill({ status }: { status: TestStatus }) {
  const m = STATUS_META[status] || STATUS_META.unknown
  const Icon = m.icon
  return <span className={cn('chip ring-1 ring-inset whitespace-nowrap font-semibold', TONE_RING[m.tone], TONE_TEXT[m.tone], TONE_BG[m.tone])}><Icon className="h-3.5 w-3.5" aria-hidden />{STATUS_LABEL[status]}</span>
}
export function SeverityPill({ severity }: { severity: Severity }) {
  const m = SEV_META[severity] || SEV_META.medium
  const Icon = m.icon
  return <span className={cn('chip ring-1 ring-inset whitespace-nowrap', TONE_RING[m.tone], TONE_TEXT[m.tone], TONE_BG[m.tone])}><Icon className="h-3 w-3" aria-hidden />{m.label}</span>
}

// ------------------------------------------------------------------ score ring
function ScoreRing({ score, verdict }: { score: number; verdict: string }) {
  const tone: Tone = verdict === 'no_data' ? 'neutral' : score >= 90 ? 'ok' : score >= 60 ? 'warn' : 'bad'
  const r = 46
  const c = 2 * Math.PI * r
  return (
    <div className="relative grid h-[124px] w-[124px] shrink-0 place-items-center" role="img" aria-label={`Reliability score ${score} out of 100, ${VERDICT_LABEL[verdict] || verdict}`}>
      <svg viewBox="0 0 110 110" className="absolute inset-0 -rotate-90">
        <circle cx="55" cy="55" r={r} fill="none" strokeWidth="10" className="stroke-sunken" />
        <circle cx="55" cy="55" r={r} fill="none" strokeWidth="10" strokeLinecap="round" stroke="currentColor"
          className={cn(TONE_TEXT[tone], 'transition-[stroke-dashoffset] duration-700 ease-out')} strokeDasharray={c} strokeDashoffset={c * (1 - Math.max(0, Math.min(100, score)) / 100)} />
      </svg>
      <div className="text-center">
        <div className="text-[30px] font-extrabold leading-none tabular text-ink">{score}</div>
        <div className="mt-1 text-[12px] font-semibold text-ink-3">score</div>
      </div>
    </div>
  )
}

function Kpi({ label, value, hint, tone, icon }: { label: string; value: ReactNode; hint?: ReactNode; tone: Tone; icon: ReactNode }) {
  return (
    <div className={cn('rounded-xl border border-line bg-surface p-3.5 border-l-4', tone === 'ok' ? 'border-l-ok' : tone === 'bad' ? 'border-l-bad' : tone === 'warn' ? 'border-l-warn' : tone === 'info' ? 'border-l-info' : 'border-l-line-strong')}>
      <div className="flex items-center justify-between text-[12.5px] font-semibold text-ink-3"><span>{label}</span><span className={cn('grid h-6 w-6 place-items-center rounded-md', TONE_BG[tone], TONE_TEXT[tone])}>{icon}</span></div>
      <div className="mt-1.5 text-[24px] font-extrabold leading-none tabular text-ink">{value}</div>
      {hint && <div className="mt-1 text-[12px] text-ink-3">{hint}</div>}
    </div>
  )
}

// ------------------------------------------------------------------ discrepancy card
function DiscrepancyCard({ d, onJump }: { d: ReportDiscrepancy; onJump: (id: string) => void }) {
  const sev = SEV_META[d.severity] || SEV_META.medium
  const v = VERIF_META[d.verification] || VERIF_META.unverified
  const VIcon = v.icon
  return (
    <article className="relative overflow-hidden rounded-xl border border-line bg-surface p-4 pl-5" aria-label={`Discrepancy ${d.id}`}>
      <span className={cn('absolute inset-y-0 left-0 w-1.5', TONE_BAR[sev.tone])} aria-hidden />
      <div className="flex flex-wrap items-center gap-2">
        <SeverityPill severity={d.severity} />
        <span className="font-bold text-ink">{DISCREPANCY_LABEL[d.type] || d.type}</span>
        <span className={cn('chip ring-1 ring-inset font-semibold', TONE_RING[v.tone], TONE_TEXT[v.tone], TONE_BG[v.tone])}><VIcon className="h-3.5 w-3.5" aria-hidden />{VERIFICATION_LABEL[d.verification]}</span>
        <span className="ml-auto text-[12px] text-ink-3">{d.id} · {d.origin === 'glean' ? `reported by ${aiName()}` : 'found by execution'}</span>
      </div>
      {(d.source || d.target) && (
        <div className="mt-2 grid gap-1 text-[12.5px] sm:grid-cols-2">
          <div><span className="text-ink-3">Source </span><span className="mono break-all text-ink-2">{d.source || '-'}</span></div>
          <div><span className="text-ink-3">Target </span><span className="mono break-all text-ink-2">{d.target || '-'}</span></div>
        </div>
      )}
      <dl className="mt-3 space-y-2 text-[13px]">
        {d.evidence && <div><dt className="text-[12px] font-semibold text-ink-3">Evidence</dt><dd className="text-ink">{d.evidence}</dd></div>}
        {d.impact && <div><dt className="text-[12px] font-semibold text-ink-3">Impact</dt><dd className="text-ink-2">{d.impact}</dd></div>}
        {d.recommendation && (
          <div className="flex gap-2 rounded-lg bg-brand-50 p-2.5 text-brand-700">
            <Lightbulb className="mt-0.5 h-4 w-4 shrink-0" aria-hidden />
            <div><dt className="sr-only">Recommendation</dt><dd>{d.recommendation}</dd></div>
          </div>
        )}
      </dl>
      <div className="mt-2.5 flex flex-wrap items-center gap-1.5 text-[12px] text-ink-3">
        <span>{d.verification_note}</span>
        {d.test_ids.map((id, i) => <button key={`${id}-${i}`} type="button" onClick={() => onJump(id)} className="chip cursor-pointer bg-sunken text-ink-2 ring-1 ring-inset ring-line hover:text-brand-600">{id}</button>)}
      </div>
    </article>
  )
}

// ------------------------------------------------------------------ test row
function TestRow({ t, open, onToggle }: { t: ReportTest; open: boolean; onToggle: () => void }) {
  const m = STATUS_META[t.status] || STATUS_META.unknown
  return (
    <li id={`test-${t.id}`} className={cn('border-b border-line last:border-0', open && 'bg-sunken/40')}>
      <button type="button" onClick={onToggle} aria-expanded={open} className="grid w-full cursor-pointer grid-cols-[18px_96px_1fr] items-center gap-3 px-4 py-3 text-left hover:bg-sunken/60 md:grid-cols-[18px_96px_1fr_150px_92px_200px]">
        <ChevronRight className={cn('h-4 w-4 text-ink-3 transition-transform', open && 'rotate-90')} aria-hidden />
        <StatusPill status={t.status} />
        <div className="min-w-0">
          <div className="truncate font-semibold text-ink">{t.title}</div>
          <div className={cn('truncate text-[12.5px]', t.status === 'pass' ? 'text-ink-3' : TONE_TEXT[m.tone])}>{t.reasoning}</div>
        </div>
        <span className="hidden text-[12.5px] text-ink-2 md:block">{CATEGORY_LABEL[t.category] || t.category}</span>
        <span className="hidden md:block"><SeverityPill severity={t.severity} /></span>
        <span className="hidden text-right text-[12.5px] md:block"><span className="text-ink-3">observed </span><span className="font-semibold tabular text-ink">{t.observed}</span></span>
      </button>
      {open && (
        <div className="space-y-3 px-4 pb-4 pl-11">
          <div className={cn('flex gap-2 rounded-xl p-3 text-[13.5px] font-medium', TONE_BG[m.tone])}>
            <m.icon className={cn('mt-0.5 h-4 w-4 shrink-0', TONE_TEXT[m.tone])} aria-hidden />
            <p className="text-ink">{t.reasoning}</p>
          </div>
          <div className="grid gap-2 text-[12.5px] sm:grid-cols-4">
            <div><span className="block text-ink-3">Expected</span><span className="font-semibold text-ink">{t.expected}</span></div>
            <div><span className="block text-ink-3">Observed</span><span className="font-semibold tabular text-ink">{t.observed}</span></div>
            <div><span className="block text-ink-3">Rows returned</span><span className="tabular text-ink">{fmtNum(t.rows_returned)}{t.rows_capped && '+'}</span></div>
            <div><span className="block text-ink-3">Runtime</span><span className="tabular text-ink">{fmtNum(t.runtime_ms)} ms</span></div>
          </div>
          {t.rationale && <p className="text-[13px] text-ink-2"><span className="font-semibold text-ink-3">Why this test </span>{t.rationale}</p>}
          <div className="flex flex-wrap gap-1.5 text-[12px]">
            <Badge tone="brand">{CATEGORY_LABEL[t.category] || t.category}</Badge>
            {t.columns.map((c, i) => <Badge key={`${c}-${i}`} tone="neutral" className="mono">{c}</Badge>)}
            {t.mapping_ref && <Badge tone="info"><Target className="h-3 w-3" />mapping {t.mapping_ref}</Badge>}
            {t.verifies.map((v, i) => <Badge key={`${v}-${i}`} tone="neutral">verifies {v}</Badge>)}
          </div>
          {t.sql && <CodeEditor value={t.sql} lang="sql" readOnly height="auto" className="max-h-56 overflow-auto" />}
          {t.sample.rows.length > 0 && (
            <div>
              <span className="label">Sample rows ({Math.min(10, t.sample.rows.length)} of {fmtNum(t.rows_returned ?? t.sample.rows.length)})</span>
              <div className="overflow-x-auto rounded-xl border border-line scroll-thin">
                <table className="text-[12px]">
                  <thead className="bg-sunken"><tr>{t.sample.columns.map((c, i) => <th key={`${c}-${i}`} scope="col" className="whitespace-nowrap px-2.5 py-1.5 text-left font-semibold text-ink-3">{c}</th>)}</tr></thead>
                  <tbody>{t.sample.rows.slice(0, 10).map((r, i) => <tr key={i} className="border-t border-line">{t.sample.columns.map((c, j) => <td key={`${c}-${j}`} className="mono whitespace-nowrap px-2.5 py-1">{fmtCell(r[c])}</td>)}</tr>)}</tbody>
                </table>
              </div>
            </div>
          )}
        </div>
      )}
    </li>
  )
}

// ------------------------------------------------------------------ main
const CHART = { ok: 'rgb(var(--ok))', bad: 'rgb(var(--bad))', warn: 'rgb(var(--warn))' }

export function ReliabilityReport({ report, fileStem = 'reliability_report' }: { report: ReliabilityReportData; fileStem?: string }) {
  const s = report.summary
  const [status, setStatus] = useState<string[]>([])
  const [sev, setSev] = useState<string[]>([])
  const [cat, setCat] = useState<string[]>([])
  const [q, setQ] = useState('')
  const [open, setOpen] = useState<Set<string>>(() => new Set(report.tests.filter((t) => t.status === 'fail').slice(0, 1).map((t) => t.id)))
  const toggle = (id: string) => setOpen((o) => { const n = new Set(o); if (n.has(id)) n.delete(id); else n.add(id); return n })
  const jump = (id: string) => {
    setStatus([]); setSev([]); setCat([]); setQ('')
    setOpen((o) => new Set(o).add(id))
    setTimeout(() => document.getElementById(`test-${id}`)?.scrollIntoView({ behavior: 'smooth', block: 'center' }), 30)
  }
  const tests = useMemo(() => report.tests.filter((t) =>
    (!status.length || status.includes(t.status)) && (!sev.length || sev.includes(t.severity)) && (!cat.length || cat.includes(t.category))
    && (!q || `${t.title} ${t.reasoning} ${t.columns.join(' ')} ${t.id}`.toLowerCase().includes(q.toLowerCase()))), [report.tests, status, sev, cat, q])
  const chartData = report.by_category.map((c) => ({ name: c.label, passed: c.passed, failed: c.failed, errored: c.errored }))
  const verdictTone: Tone = s.verdict === 'healthy' ? 'ok' : s.verdict === 'at_risk' ? 'warn' : s.verdict === 'failing' ? 'bad' : 'neutral'
  const VerdictIcon = s.verdict === 'healthy' ? CheckCircle2 : s.verdict === 'failing' ? XCircle : s.verdict === 'at_risk' ? AlertTriangle : HelpCircle
  const sc = report.scope
  const cats = Array.from(new Set(report.tests.map((t) => t.category)))

  return (
    <div className="space-y-5 px-5 pb-5" data-testid="reliability-report">
      {/* summary */}
      <section className="flex flex-col gap-5 rounded-2xl border border-line bg-gradient-to-br from-brand-50 via-surface to-surface p-5 md:flex-row md:items-center">
        <ScoreRing score={s.score} verdict={s.verdict} />
        <div className="min-w-0 flex-1 space-y-2">
          <div className="flex flex-wrap items-center gap-2">
            <span className={cn('chip ring-1 ring-inset text-[13px] font-bold', TONE_RING[verdictTone], TONE_TEXT[verdictTone], TONE_BG[verdictTone])}><VerdictIcon className="h-4 w-4" aria-hidden />{VERDICT_LABEL[s.verdict]}</span>
            <span className="text-[13px] text-ink-3">{s.pass_rate}% pass rate · {fmtNum(s.runtime_ms)} ms total</span>
          </div>
          <p className="text-[15px] font-semibold text-ink">{s.headline}</p>
          {report.glean_summary && <p className="text-[13px] text-ink-2"><span className="font-semibold text-ink-3">{aiName()} summary </span>{report.glean_summary}</p>}
          <p className="text-[12px] text-ink-3">
            {[sc.env, sc.schema && sc.table ? `${sc.schema}.${sc.table}` : sc.schema, sc.source === 'run' ? 'saved tests' : 'unsaved tests', `prompt v${report.prompt_version}`, `generated ${report.generated_at}`].filter(Boolean).join(' · ')}
          </p>
        </div>
        <div className="flex shrink-0 flex-wrap gap-2 md:flex-col">
          <Button size="sm" variant="secondary" icon={<FileText className="h-3.5 w-3.5" />} onClick={() => downloadText(`${fileStem}.html`, reportToHtml(report, `Reliability report${sc.table ? ` - ${sc.schema}.${sc.table}` : ''}`), 'text/html')}>Export HTML</Button>
          <Button size="sm" variant="ghost" icon={<FileCode2 className="h-3.5 w-3.5" />} onClick={() => downloadText(`${fileStem}.csv`, reportToCsv(report), 'text/csv')}>Export CSV</Button>
          <Button size="sm" variant="ghost" icon={<FileJson className="h-3.5 w-3.5" />} onClick={() => downloadText(`${fileStem}.json`, JSON.stringify(report, null, 2), 'application/json')}>Export JSON</Button>
        </div>
      </section>

      {/* KPIs */}
      <div className="grid grid-cols-2 gap-3 md:grid-cols-5">
        <Kpi label="Tests" value={s.total} tone="info" icon={<ListChecks className="h-3.5 w-3.5" />} hint={s.unknown ? `${s.unknown} unclassified` : undefined} />
        <Kpi label="Passed" value={s.passed} tone="ok" icon={<CheckCircle2 className="h-3.5 w-3.5" />} />
        <Kpi label="Failed" value={s.failed} tone="bad" icon={<XCircle className="h-3.5 w-3.5" />} />
        <Kpi label="Errors" value={s.errored} tone="warn" icon={<AlertTriangle className="h-3.5 w-3.5" />} hint={s.errored ? 'could not run' : undefined} />
        <Kpi label="Discrepancies" value={s.discrepancies} tone={s.confirmed_discrepancies ? 'bad' : 'neutral'} icon={<BadgeCheck className="h-3.5 w-3.5" />} hint={`${s.confirmed_discrepancies} confirmed`} />
      </div>

      {/* severity + category */}
      <div className="grid gap-4 lg:grid-cols-[minmax(0,5fr)_minmax(0,7fr)]">
        <section className="rounded-xl border border-line p-4" aria-label="Results by severity">
          <h3 className="mb-3 text-[13.5px] font-bold text-ink">By severity</h3>
          <ul className="space-y-2.5">
            {SEVERITIES.map((k) => {
              const b = report.by_severity[k] || { total: 0, passed: 0, failed: 0, errored: 0 }
              const w = (n: number) => `${b.total ? (100 * n) / b.total : 0}%`
              return (
                <li key={k} className="grid grid-cols-[96px_1fr_92px] items-center gap-3 text-[12.5px]">
                  <SeverityPill severity={k} />
                  <div className="flex h-2.5 overflow-hidden rounded-full bg-sunken" aria-hidden>
                    <span className="bg-ok" style={{ width: w(b.passed) }} /><span className="bg-bad" style={{ width: w(b.failed) }} /><span className="bg-warn" style={{ width: w(b.errored) }} />
                  </div>
                  <span className="text-right tabular text-ink-2">{b.failed ? <b className="text-bad">{b.failed} failed</b> : `${b.passed}/${b.total} passed`}</span>
                </li>
              )
            })}
          </ul>
          <p className="mt-3 flex flex-wrap gap-3 text-[12px] text-ink-3">
            <span className="inline-flex items-center gap-1"><span className="h-2 w-2 rounded-full bg-ok" />passed</span>
            <span className="inline-flex items-center gap-1"><span className="h-2 w-2 rounded-full bg-bad" />failed</span>
            <span className="inline-flex items-center gap-1"><span className="h-2 w-2 rounded-full bg-warn" />error</span>
          </p>
        </section>
        <section className="rounded-xl border border-line p-4" aria-label="Results by category">
          <h3 className="mb-2 text-[13.5px] font-bold text-ink">By category</h3>
          {chartData.length ? (
            <ChartFrame title="Results by category" spec={specFromRows('Results by category', chartData, 'name', [{ key: 'passed', name: 'Passed' }, { key: 'failed', name: 'Failed' }, { key: 'errored', name: 'Error' }], 'horizontal_bar', { stacked: true })}>
            <div style={{ height: Math.max(140, chartData.length * 34 + 30) }}>
              <ResponsiveContainer>
                <BarChart data={chartData} layout="vertical" margin={{ left: 8, right: 16, top: 4, bottom: 4 }} barSize={16}>
                  <CartesianGrid stroke="rgb(var(--line))" horizontal={false} />
                  <XAxis type="number" allowDecimals={false} {...axis} />
                  <YAxis type="category" dataKey="name" width={150} {...axis} />
                  <Tooltip content={<ChartTooltip />} cursor={{ fill: 'rgb(var(--sunken))' }} />
                  <Bar dataKey="passed" name="Passed" stackId="a" fill={CHART.ok} />
                  <Bar dataKey="failed" name="Failed" stackId="a" fill={CHART.bad} />
                  <Bar dataKey="errored" name="Error" stackId="a" fill={CHART.warn} radius={[0, 4, 4, 0]} />
                </BarChart>
              </ResponsiveContainer>
            </div>
            </ChartFrame>
          ) : <p className="text-[13px] text-ink-3">No tests.</p>}
        </section>
      </div>

      {/* discrepancies */}
      <section aria-label="Discrepancies">
        <h3 className="mb-2 flex items-center gap-2 text-[14px] font-bold text-ink">Discrepancies <Badge tone="neutral">{report.discrepancies.length}</Badge></h3>
        {report.discrepancies.length ? (
          <div className="grid gap-3 lg:grid-cols-2">{report.discrepancies.map((d) => <DiscrepancyCard key={d.id} d={d} onJump={jump} />)}</div>
        ) : <p className="rounded-xl border border-dashed border-line p-4 text-[13px] text-ink-3">No discrepancies: {aiName()} reported none and every executed test passed.</p>}
      </section>

      {/* tests */}
      <section aria-label="Test results">
        <div className="mb-2 flex flex-wrap items-end gap-3">
          <h3 className="mr-auto text-[14px] font-bold text-ink">Tests <span className="font-normal text-ink-3">({tests.length} of {report.tests.length})</span></h3>
          <label className="relative block">
            <span className="sr-only">Search tests</span>
            <Search className="pointer-events-none absolute left-2.5 top-1/2 h-4 w-4 -translate-y-1/2 text-ink-3" aria-hidden />
            <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search tests" className="w-52 pl-8" />
          </label>
          <div className="w-40"><MultiSelect label="Status" options={(['fail', 'error', 'pass', 'unknown'] as TestStatus[]).filter((x) => report.tests.some((t) => t.status === x)).map((x) => ({ value: x, label: STATUS_LABEL[x] }))} value={status} onChange={setStatus} placeholder="Any" testId="filter-status" /></div>
          <div className="w-40"><MultiSelect label="Severity" options={SEVERITIES.map((x) => ({ value: x, label: SEV_META[x].label }))} value={sev} onChange={setSev} placeholder="Any" testId="filter-severity" /></div>
          <div className="w-48"><MultiSelect label="Category" options={cats.map((x) => ({ value: x, label: CATEGORY_LABEL[x] || x }))} value={cat} onChange={setCat} placeholder="Any" testId="filter-category" /></div>
          <Button size="sm" variant="ghost" onClick={() => setOpen(open.size ? new Set() : new Set(tests.map((t) => t.id)))}>{open.size ? 'Collapse all' : 'Expand all'}</Button>
        </div>
        <ul className="overflow-hidden rounded-xl border border-line bg-surface" aria-label="Test results list">
          {tests.map((t) => <TestRow key={t.id} t={t} open={open.has(t.id)} onToggle={() => toggle(t.id)} />)}
          {!tests.length && <li className="p-5 text-center text-[13px] text-ink-3">No tests match the filters.</li>}
        </ul>
      </section>

      {(report.assumptions.length > 0 || Object.keys(report.coverage || {}).length > 0) && (
        <section className="grid gap-4 md:grid-cols-2" aria-label="Assumptions and coverage">
          {report.assumptions.length > 0 && (
            <div className="rounded-xl border border-line p-4">
              <h3 className="mb-2 text-[13.5px] font-bold text-ink">Assumptions and gaps</h3>
              <ul className="list-disc space-y-1 pl-5 text-[13px] text-ink-2">{report.assumptions.map((a, i) => <li key={i}>{a}</li>)}</ul>
            </div>
          )}
          {Object.keys(report.coverage || {}).length > 0 && <Coverage c={report.coverage} />}
        </section>
      )}
    </div>
  )
}

function Coverage({ c }: { c: Record<string, any> }) {
  const pct = (a?: number, b?: number) => (a != null && b ? Math.round((100 * a) / b) : null)
  const colPct = pct(c.columns_tested, c.columns_total)
  const mapPct = pct(c.mapping_rows_tested, c.mapping_rows_total)
  return (
    <div className="rounded-xl border border-line p-4">
      <h3 className="mb-2 text-[13.5px] font-bold text-ink">Coverage reported by {aiName()}</h3>
      <div className="space-y-2 text-[12.5px]">
        {colPct != null && <Meter label={`Columns ${c.columns_tested} of ${c.columns_total}`} pct={colPct} />}
        {mapPct != null && <Meter label={`Mapping rows ${c.mapping_rows_tested} of ${c.mapping_rows_total}`} pct={mapPct} />}
        {Array.isArray(c.not_covered) && c.not_covered.length > 0 && <p className="text-ink-3">Not covered: {c.not_covered.slice(0, 8).join('; ')}</p>}
      </div>
    </div>
  )
}
function Meter({ label, pct }: { label: string; pct: number }) {
  return (
    <div>
      <div className="flex justify-between text-ink-2"><span>{label}</span><span className="tabular font-semibold">{pct}%</span></div>
      <div className="mt-1 h-2 overflow-hidden rounded-full bg-sunken"><div className={cn('h-full', pct >= 80 ? 'bg-ok' : pct >= 50 ? 'bg-warn' : 'bg-bad')} style={{ width: `${pct}%` }} /></div>
    </div>
  )
}
