/* eslint-disable @typescript-eslint/no-explicit-any */
import { PeriodBar, usePeriod } from '@/features/so/period'
import { useCallback, useEffect, useMemo, useState } from 'react'
import { Area, Bar, CartesianGrid, Cell, ComposedChart, LabelList, Line, ReferenceArea, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import '@/lib/chartMotion'
import { Activity, AlertOctagon, BarChart3, Columns3, Download, Gauge, Rows3, Sigma, TrendingUp } from 'lucide-react'
import { toast } from 'sonner'
import { api, apiBlob } from '@/lib/api'
import { useEnv } from '@/lib/env'
import { useAuth } from '@/lib/auth'
import { downloadCsv, downloadReport, slug } from '@/lib/report'
import { DownloadMenu } from '@/components/ui/download-menu'
import { fetchColumnSeries, PerColumnTrend, type ColumnSeries } from './PerColumnTrend'
import { dqTrendCsv, dqTrendReport, loadTrendCsv, loadTrendReport, runsReport } from './dqReport'
import { downloadBlob, fmtNum, compactNum } from '@/lib/utils'
import { Badge, Button, Card, CardHeader, EmptyState, Field, Input, Segmented, Select, Skeleton, Switch, Tabs } from '@/components/ui/core'
import { Stat } from '@/components/ui/extras'
import { Drawer } from '@/components/ui/overlay'
import { Combobox } from '@/components/ui/select'
import { DataTable, type Column } from '@/components/ui/table'
import { PageHeader } from '@/components/layout/Shell'
import { axis, Busy, ConnectionSelect, fmtCell, humanKey, Insight, QueryClock, QueryLoading, RunButton, RunPrompt, useApi, useRunGate } from './common'
import { dqBarStyle, GLYPH, loadBarStyle, noPlottableValues, TOKENS } from './trendColors'

const ANIM = typeof window === 'undefined' || !motionOff()

/** Spike / dip days get a ring that pulses a few times when the curve has drawn in. */
function FlowDot(props: any) {
  const { cx, cy, payload } = props
  if (cx == null || cy == null || !payload?.glyph) return <g />
  const c = payload.fill || '#DC2626'
  return (
    <g>
      <circle cx={cx} cy={cy} r={4} fill={c} stroke="#fff" strokeWidth={1.5} />
      {ANIM && <circle cx={cx} cy={cy} r={4} fill="none" stroke={c} strokeWidth={2}>
        <animate attributeName="r" values="4;13" dur="1.4s" begin="1.5s" repeatCount="3" />
        <animate attributeName="opacity" values="0.9;0" dur="1.4s" begin="1.5s" repeatCount="3" />
      </circle>}
    </g>
  )
}
import { ChartLegend, DqTrendTooltip, FALLBACK_METHODS, FlaggedDays, glyphLabel, MethodControls, NumberSetting, TrendSummary, dqLegend, type LegendItem, type Method, type MethodState } from './trendKit'
import { ChartFrame } from '@/components/charts/ChartFrame'
import { specFromRows } from '@/lib/chartSpec'
import { motionOff } from '@/lib/motionPref'
import { CSV_BOM, csvRows } from '@/lib/csv'

function SampleDrawer({ open, onClose, title, rows, columns, loading }: { open: boolean; onClose: () => void; title: string; rows: any[]; columns: string[]; loading?: boolean }) {
  const cols: Column<any>[] = columns.slice(0, 14).map((c) => ({ key: c, header: c, cell: (r: any) => <span className="mono whitespace-nowrap">{fmtCell(r[c])}</span> }))
  return (
    <Drawer open={open} onClose={onClose} title={title} description={`${rows.length} sample row(s)`} width="max-w-5xl">
      {loading ? <Skeleton className="h-64 w-full" /> : <div className="overflow-hidden rounded-xl border border-line"><DataTable rows={rows} columns={cols} rowKey={(r) => JSON.stringify(r).slice(0, 200) + Math.random()} label="Rows" dense /></div>}
    </Drawer>
  )
}

// =========================================================================== DQ trending

export function DqTrendingPage() {
  const { env } = useEnv()
  const { user } = useAuth()
  const [conn, setConn] = useState('')
  const [table, setTable] = useState('')
  const [days, setDays] = useState('30')
  const [dateCol, setDateCol] = useState('')
  const [code, setCode] = useState('')
  const [ms, setMs] = useState<MethodState>({ method: 'robust_z', k: '', pct: '50', compare: 'baseline', metric: 'errors' })
  const [sample, setSample] = useState<{ day: string; rows: any[]; columns: string[]; loading: boolean } | null>(null)
  const tables = useApi<{ items: { schema: string; table: string; fqdn: string }[] }>(['err', conn], '/dq-trending/err-tables', { connection: conn })
  const [schema, tbl] = table.split('.')
  const describe = useApi<any>(['desc', table, conn], '/dq-trending/describe', { schema, table: tbl, connection: conn }, !!tbl)
  useEffect(() => { setDateCol(''); setCode('') }, [table])
  const [alert, setAlert] = useState('')
  const [serverAlert, setServerAlert] = useState(5)
  const methodQ = { method: ms.method, metric: ms.metric, k: ms.k || undefined, baseline_days: ms.baseline || undefined, lam: ms.method === 'ewma' ? ms.lam || undefined : undefined,
    ...(ms.method === 'pct_change' ? { pct: ms.pct, compare: ms.compare } : {}) }
  const seriesQ = { schema, table: tbl, days, error_code: code, date_column: dateCol, connection: conn, alert_pct: alert || undefined, ...methodQ }
  const gate = useRunGate(seriesQ)          // the trend is read when Run is pressed, not while the options are being chosen
  const series = useApi<any>(['series'], '/dq-trending/series', gate.applied || seriesQ, !!tbl && gate.ready, { keep: true })
  const codes = useApi<{ items: { code: string; count: number }[] }>(['codes', table, conn], '/dq-trending/error-codes', { schema, table: tbl, connection: conn }, !!tbl)
  const rules = useApi<any>(['rules', table, conn], '/dq-trending/rules', { schema, table: tbl, connection: conn }, !!tbl)
  const methodsQ = useApi<{ items: Method[] }>(['methods'], '/dq-trending/methods', {})
  const methods = methodsQ.data?.items?.length ? methodsQ.data.items : FALLBACK_METHODS
  useEffect(() => { if (!table && tables.data?.items.length) setTable(tables.data.items[0].fqdn) }, [tables.data, table])
  const s = series.data
  useEffect(() => { if (s?.stats && s.stats.threshold_source !== 'page') setServerAlert(s.stats.threshold_pct) }, [s])
  const a = s?.analysis
  const metric = a?.metric || ms.metric
  const hasTotals = !!s?.series?.some((p: any) => p.total != null)
  const rows = useMemo(() => (s?.series || []).map((p: any) => {
    const st = dqBarStyle(p)
    return { ...p, value: metric === 'err_pct' ? p.err_pct : p.errors, band: p.lower != null && p.upper != null ? [p.lower, p.upper] : null, fill: st.fill, fillOpacity: st.opacity, glyph: st.glyph, glyphColor: st.fill }
  }), [s, metric])
  const fmtV = (v: number) => (metric === 'err_pct' ? `${v}%` : compactNum(v))
  const openDay = async (day: string) => {
    setSample({ day, rows: [], columns: [], loading: true })
    try {
      const r = await api<any>('/dq-trending/sample', { query: { schema, table: tbl, day, limit: 200, connection: conn, date_column: s?.date_column } })
      setSample({ day, rows: r.items, columns: r.columns, loading: false })
    } catch (e) { toast.error((e as Error).message); setSample(null) }
  }
  const sum = a?.summary

  return (
    <div>
      <PageHeader title="DQ trending" description={`Daily rejected rows per error table in ${env}, flagged against the table's own history.`}
        actions={s?.series?.length ? <DownloadMenu label="Download report" testId="dq-download" items={[
          { kind: 'report', label: 'HTML report', hint: 'Chart with band and legend, findings, reasoning, flagged days, top codes', run: () => downloadReport(dqTrendReport(s, table, env, user?.email), `dq_trend_${slug(table)}`, { keep: 'DQ trending' }) },
          { kind: 'csv', label: 'Daily series as CSV', hint: 'Every day with expected, band, flag and reason', run: () => { const c = dqTrendCsv(s); downloadCsv(`dq_trend_${slug(table)}`, c.columns, c.rows) } },
        ]} /> : undefined} />
      <Card className="mb-5 p-4">
        <div className="flex flex-wrap items-end gap-3">
          <ConnectionSelect value={conn} onChange={(v) => { setConn(v); setTable('') }} />
          <label className="block min-w-[280px] flex-1"><span className="label">Error table</span>
            <Combobox value={table} onChange={setTable} creatable={false} mono loading={tables.isFetching} options={(tables.data?.items || []).map((t) => ({ value: t.fqdn }))} placeholder="Pick an ERR_ table" /></label>
          <label className="block"><span className="label">Date column</span>
            <Select value={dateCol} onChange={(e) => setDateCol(e.target.value)} className="min-w-[180px]"><option value="">Auto ({describe.data?.date_column || '…'})</option>{(describe.data?.date_columns || []).map((c: string) => <option key={c}>{c}</option>)}</Select></label>
          <label className="block"><span className="label">Error code</span>
            <Select value={code} onChange={(e) => setCode(e.target.value)} className="min-w-[200px]"><option value="">All codes</option>{(codes.data?.items || []).map((c) => <option key={c.code} value={c.code}>{c.code} ({c.count})</option>)}</Select></label>
          <Field label="Window"><Segmented ariaLabel="Window" value={days} onChange={setDays} options={[{ value: '7', label: '7d' }, { value: '30', label: '30d' }, { value: '90', label: '90d' }, { value: '180', label: '180d' }]} /></Field>
          <div className="ml-auto flex items-end gap-3"><div className="pb-1"><QueryClock fetching={series.isFetching} /></div><RunButton gate={gate} busy={series.isFetching} disabled={!tbl} /></div>
        </div>
        <div className="mt-4 border-t border-line pt-4">
          <MethodControls methods={methods} state={ms} onChange={setMs} hasTotals={hasTotals || !s} />
        </div>
        <div className="mt-4 flex flex-wrap items-end gap-6 border-t border-line pt-4">
          <NumberSetting label="Critical when reject % is above" testId="dq-alert" value={alert} def={serverAlert} onChange={setAlert}
            presets={[1, 5, 10]} min={0} max={100} step={0.5} unit="%" hint={alert ? `Server default ${serverAlert}%` : 'Days with rejects at or under this are warnings'} />
          <p className="max-w-xl pb-5 text-[12.5px] text-ink-3">Sets the status colour of each day (healthy, warning, critical) from the share of rows rejected. It needs source totals for the table; it only changes this page, not the server setting.</p>
        </div>
      </Card>

      {!tbl ? <EmptyState icon={<BarChart3 />} title="Pick an error table" body="Error tables (ERR_*) are where the framework writes rows that failed DQ." />
        : !gate.ready ? <RunPrompt what="the error table, window and detection method" />
        : series.isLoading ? <QueryLoading fetching={series.isFetching} />
        : series.error ? <EmptyState icon={<AlertOctagon />} title="Couldn't load the trend" body={(series.error as Error).message} />
        : s && (
          <Busy busy={series.isFetching && !series.isLoading} note={`Reading ${table}`}><div className="space-y-5">
            <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
              <Stat label="Rejected rows" value={fmtNum(s.stats.total_errors)} hint={`${s.window_start} to ${s.window_end}`} icon={<Rows3 className="h-4 w-4" />} />
              <Stat label="Average per day" value={fmtNum(Math.round(s.stats.avg_errors))} hint={`σ ${fmtNum(Math.round(s.stats.stddev))}`} icon={<Sigma className="h-4 w-4" />} />
              <Stat label="Rises and falls" value={<span><span className="text-bad">{GLYPH.up} {sum?.rises ?? 0}</span><span className="px-1.5 text-ink-3">/</span><span className="text-ok">{GLYPH.down} {sum?.falls ?? 0}</span></span>}
                hint={a ? `by ${methods.find((m) => m.id === a.method)?.short || a.method_label}` : undefined} icon={<TrendingUp className="h-4 w-4" />} tone={sum?.rises ? 'bad' : sum?.falls ? 'ok' : 'brand'} />
              <Stat label="Today" value={<span className="capitalize">{s.stats.current_status}</span>} hint={`${s.stats.critical_days} critical · ${s.stats.warning_days} warning days (${s.stats.threshold_pct}% reject threshold)`} icon={<Activity className="h-4 w-4" />} tone={s.stats.current_status === 'critical' ? 'bad' : s.stats.current_status === 'warning' ? 'warn' : 'ok'} />
            </div>
            <Card>
              <CardHeader title="Rejected rows per day" description={`${s.date_column} · ${metric === 'err_pct' ? 'reject % per day' : 'rows per day'} · ${a?.method_label || 'method'}; click a bar to see sample rows`} />
              <ChartFrame title="Rejected rows per day" spec={specFromRows('Rejected rows per day', rows, 'day', [{ key: 'value', name: 'Rejected rows' }, { key: 'expected', name: 'Expected', line: true }], 'mixed')}>
              {noPlottableValues(rows) ? (
                <div className="px-6 py-14 text-center text-[13px] text-ink-3" data-testid="dq-trend-no-values">
                  {metric === 'err_pct' ? 'No reject % can be drawn: this table has no source totals for these days. Switch the measure to Rejected rows to see the counts.' : 'No values to draw for this window.'}
                </div>
              ) : (
              <div className="h-[340px] px-2 pb-2" data-testid="dq-trend-chart">
                <ResponsiveContainer>
                  <ComposedChart data={rows} margin={{ top: 14, right: 16, left: 4, bottom: 0 }} onClick={(e: any) => e?.activeLabel && openDay(e.activeLabel)}>
                    <CartesianGrid className="chart-grid" stroke="rgb(var(--line))" vertical={false} />
                    <XAxis dataKey="day" {...axis} minTickGap={24} />
                    <YAxis yAxisId="l" {...axis} width={56} tickFormatter={fmtV} />
                    <Tooltip content={<DqTrendTooltip metric={metric} />} cursor={{ fill: 'rgb(var(--sunken))' }} />
                    <Area yAxisId="l" dataKey="band" name="Expected band" stroke="none" fill={TOKENS.band} fillOpacity={0.12} isAnimationActive={false} connectNulls={false} activeDot={false} />
                    {(a?.control?.lines || []).map((l: any) => <ReferenceLine key={l.label} yAxisId="l" y={l.y} stroke={TOKENS.pending} strokeDasharray="2 4" label={{ value: l.label, position: 'insideRight', fill: TOKENS.pending, fontSize: 12 }} />)}
                    <Bar yAxisId="l" dataKey="value" name={metric === 'err_pct' ? 'Reject %' : 'Rejected'} radius={[9, 9, 3, 3]} maxBarSize={16} className="chart-bars" animationDuration={900} animationEasing="ease-out" cursor="pointer">
                      {rows.map((p: any) => <Cell key={p.day} fill={p.fill} fillOpacity={p.fillOpacity} />)}
                      <LabelList dataKey="glyph" content={glyphLabel(rows)} />
                    </Bar>
                    <Line yAxisId="l" key={`flow-${table}-${days}-${code}`} className="chart-main" type="monotone" dataKey="value" name="Trend" stroke="#0E7490" strokeOpacity={0.9} strokeWidth={2.6} dot={<FlowDot />} activeDot={false} legendType="none"
                      isAnimationActive={ANIM} animationDuration={1500} animationEasing="ease-out" />
                    <Line yAxisId="l" className="chart-expected" type="monotone" dataKey="expected" name="Expected" stroke={TOKENS.expected} strokeWidth={1.5} strokeDasharray="5 4" dot={false} isAnimationActive={ANIM} animationDuration={1500} />
                    {a?.has_stat_line && <Line yAxisId="l" className="chart-stat" type="monotone" dataKey="stat" name="Smoothed" stroke={TOKENS.stat} strokeWidth={2} dot={false} isAnimationActive={ANIM} animationDuration={1500} />}
                  </ComposedChart>
                </ResponsiveContainer>
              </div>
              )}
              </ChartFrame>
              <ChartLegend items={dqLegend(a?.method || ms.method, metric === 'err_pct' ? 'rejects' : 'rejected rows')} testId="dq-trend-legend" />
            </Card>
            {a && (
              <div className="grid gap-5 lg:grid-cols-[1.1fr_1fr]">
                <TrendSummary analysis={a} onPickDay={openDay} />
                <FlaggedDays points={a.points || []} metric={metric} onPickDay={openDay} />
              </div>
            )}
            <div className="grid gap-5 lg:grid-cols-[1fr_1fr]">
              <Card>
                <CardHeader title="Top error codes" description="Share of rejected rows in the window; click a code to trend just that code" />
                <div className="space-y-2.5 px-5 pb-5">
                  {(s.error_code_stats || []).slice(0, 10).map((e: any) => (
                    <button key={e.code} onClick={() => setCode(e.code)} className="block w-full text-left cursor-pointer">
                      <div className="flex justify-between text-[12.5px]"><span className="font-mono font-semibold">{e.code}</span><span className="tabular text-ink-3">{fmtNum(e.count)} · {e.pct}%</span></div>
                      <div className="mt-1 h-2 overflow-hidden rounded-full bg-sunken"><div className="h-full rounded-full bg-brand-500" style={{ width: `${Math.min(100, e.pct)}%` }} /></div>
                    </button>
                  ))}
                  {!s.error_code_stats?.length && <p className="text-[13px] text-ink-3">No error codes in this window.</p>}
                </div>
              </Card>
              <Card>
                <CardHeader title="What stands out" description={rules.data ? `${rules.data.summary?.total || 0} DQ rules on ${rules.data.target_table || 'this table'}` : undefined} />
                <div className="space-y-2 px-5 pb-5">
                  {(s.insights || []).map((t: string, i: number) => <Insight key={i}>{t}</Insight>)}
                  {rules.data?.summary?.by_type && <div className="flex flex-wrap gap-1.5 pt-1">{Object.entries(rules.data.summary.by_type).map(([k, v]) => <Badge key={k} tone="brand">{k.replace('_', ' ').toLowerCase()}: {String(v)}</Badge>)}</div>}
                </div>
              </Card>
            </div>
          </div></Busy>
        )}
      <SampleDrawer open={!!sample} onClose={() => setSample(null)} title={`Rejected rows on ${sample?.day}`} rows={sample?.rows || []} columns={sample?.columns || []} loading={sample?.loading} />
    </div>
  )
}

// =========================================================================== Load trending

const LOAD_LEGEND: LegendItem[] = [
  { label: 'Inside the expected range', kind: 'bar', color: TOKENS.inside, opacity: 0.85 },
  { label: 'Drop: fewer rows than expected', kind: 'bar', color: TOKENS.drop, glyph: GLYPH.down, hint: 'Missing or partial data' },
  { label: 'Spike: more rows than expected', kind: 'bar', color: TOKENS.spike, glyph: GLYPH.up, hint: 'Duplicates, backfill or a re-run' },
  { label: 'Lighter shade: slightly off, still inside the band', kind: 'bar', color: TOKENS.spike, opacity: 0.55 },
  { label: 'In progress (not scored)', kind: 'bar', color: TOKENS.partial, opacity: 0.8 },
  { label: 'Expected range', kind: 'band', color: TOKENS.band },
  { label: 'Expected', kind: 'dash', color: TOKENS.expected },
]

function LoadTooltip({ active, payload, label }: { active?: boolean; payload?: any[]; label?: string }) {
  if (!active || !payload?.length) return null
  const p = payload[0]?.payload
  if (!p) return null
  const st = loadBarStyle(p)
  return (
    <div className="max-w-xs rounded-xl border border-line bg-raised px-3 py-2 text-[12.5px] shadow-lift">
      <div className="mb-1 flex items-center gap-2 font-semibold text-ink">{label}<Badge tone={st.tone}>{st.glyph ? `${st.glyph} ` : ''}{st.label}</Badge></div>
      <div className="flex justify-between gap-4 text-ink-2"><span>Rows</span><span className="font-semibold tabular text-ink">{Number(p.count).toLocaleString()}</span></div>
      {p.deviation_pct != null && !p.partial && <div className="flex justify-between gap-4 text-ink-2"><span>vs expected</span><span className="tabular">{p.deviation_pct > 0 ? '+' : ''}{p.deviation_pct}%</span></div>}
      {p.status_reason && <p className="mt-1.5 border-t border-line pt-1.5 text-[12px] text-ink-2">{p.status_reason}</p>}
    </div>
  )
}

const EXCLUDED: Record<string, string> = {
  failed_or_no_load: 'no rows - a failed or skipped load',
  backfill_or_rerun: 'over 5× the median - looks like a backfill or re-run',
  partial_load: 'under 20% of the median - looks like a partial load',
  statistical_outlier_high: 'more than 3 standard deviations above the rest',
  statistical_outlier_low: 'more than 3 standard deviations below the rest',
}

/** Says exactly which periods the baseline was learned from and how the expected range is made. */
function BaselineExplainer({ b, current, unit, setting }: { b: any; current: any; unit: string; setting: string }) {
  if (!b || b.window_size == null) return null
  const n = (x: number) => fmtNum(Math.round(x || 0))
  const pl = (k: number) => `${k} ${unit}${k === 1 ? '' : 's'}`
  const excluded: any[] = b.excluded || []
  return (
    <div className="mx-5 mb-4 rounded-xl border border-line bg-sunken/50 p-4 text-[13px] text-ink-2" data-testid="baseline-explainer">
      <div className="mb-1.5 font-bold text-ink">What the baseline is</div>
      <ul className="list-disc space-y-1 pl-5">
        <li>Learned from <b>{pl(b.window_size)}</b>{b.from_day ? <> - <b>{b.from_day}</b> to <b>{b.to_day}</b></> : null} ({setting === 'auto' ? `every complete ${unit} before the latest one` : `the last ${setting} complete ${unit}s before the latest one`}). The {unit} still loading is never used.</li>
        <li>{excluded.length ? <>{pl(excluded.length)} set aside as not normal: {excluded.map((e, i) => <span key={i}>{i ? '; ' : ''}<b>{e.day || '?'}</b> ({fmtNum(e.value)} rows, {EXCLUDED[e.reason] || e.reason})</span>)}. The baseline uses the other {b.cleaned_count}.</> : <>No {unit}s were set aside - all {b.cleaned_count} looked like normal loads.</>}</li>
        <li><b>Expected {n(b.expected)}</b> rows: the average after trimming the highest and lowest 10%. <b>Normal range {n(b.lower_bound)} – {n(b.upper_bound)}</b>: expected ± {b.band_k ?? 2} standard deviations ({n(b.stddev)} each). Outside it is a drop (red) or a spike (amber).</li>
        {current?.day && <li>Latest complete {unit} <b>{current.day}</b>: {fmtNum(current.count)} rows, {current.deviation_pct > 0 ? '+' : ''}{current.deviation_pct}% vs expected.</li>}
      </ul>
      <p className="mt-2 text-[12px] text-ink-3">Change what it learns from with “Baseline learns from” above.</p>
    </div>
  )
}

export function LoadTrendingPage() {
  const { env } = useEnv()
  const { user } = useAuth()
  const [conn, setConn] = useState('')
  const [schema, setSchema] = useState('')
  const [table, setTable] = useState('')
  const [dateCol, setDateCol] = useState('')
  const [mode, setMode] = useState<'daily' | 'hourly' | 'monthly'>('daily')
  const [days, setDays] = useState('30')
  const [baseline, setBaseline] = useState(true)
  const [range, setRange] = useState<'preset' | 'custom' | 'dates'>('preset')
  const [from, setFrom] = useState(() => new Date(Date.now() - 13 * 86400000).toISOString().slice(0, 10))
  const [to, setTo] = useState(() => new Date().toISOString().slice(0, 10))
  const [pick, setPick] = useState('')
  const [dates, setDates] = useState<string[]>([])
  const [view, setView] = useState<'total' | 'columns'>('total')
  const [bw, setBw] = useState('auto')
  const [bandK, setBandK] = useState('')
  const [colData, setColData] = useState<ColumnSeries | null>(null)
  const onColData = useCallback((d: ColumnSeries | null) => setColData(d), [])
  const schemas = useApi<{ items: { schema: string; table_count: number }[] }>(['lt-s', conn], '/load-trending/schemas', { connection: conn })
  const tables = useApi<{ items: { table: string }[] }>(['lt-t', conn, schema], '/load-trending/tables', { connection: conn, schema }, !!schema)
  const describe = useApi<any>(['lt-d', schema, table, conn], '/load-trending/describe', { schema, table, connection: conn }, !!table)
  useEffect(() => { if (describe.data?.suggested_column) setDateCol(describe.data.suggested_column) }, [describe.data])
  useEffect(() => { if (!schema && schemas.data?.items.length) setSchema(schemas.data.items[0].schema) }, [schemas.data, schema])
  const windowQ: Record<string, any> = range === 'custom' ? { mode: 'custom', from_date: from, to_date: to, granularity: 'daily' }
    : range === 'dates' ? { mode: 'specific_dates', dates: [...dates].sort().join(',') }
    : { mode, ...(mode === 'hourly' ? { hours: Math.min(720, Number(days) * 24) } : mode === 'monthly' ? { months: Math.max(3, Math.round(Number(days) / 30)) } : { days }) }
  const windowLabel = range === 'custom' ? `${from} to ${to}` : range === 'dates' ? `${dates.length} chosen date${dates.length === 1 ? '' : 's'}` : `last ${days} days, ${mode}`
  const windowReady = range !== 'dates' || dates.length > 0
  const seriesQ = { schema, table, date_column: dateCol, ...windowQ, with_baseline: baseline, baseline_window: bw, band_k: baseline ? bandK || undefined : undefined, connection: conn }
  const gate = useRunGate({ q: seriesQ, view })   // read when Run is pressed, with the options as they were then
  const series = useApi<any>(['lt-series'], '/load-trending/series', gate.applied?.q || seriesQ, !!(table && dateCol && windowReady) && gate.ready, { keep: true })
  const s = series.data
  const b = s?.baseline || {}
  const loadRows = useMemo(() => (s?.series || []).map((p: any) => {
    const st = loadBarStyle(p)
    return { ...p, fill: st.fill, fillOpacity: st.opacity, glyph: st.glyph, glyphColor: st.fill, styleLabel: st.label }
  }), [s])
  const loadCounts = useMemo(() => ({
    up: loadRows.filter((p: any) => !p.partial && (p.direction ?? (p.is_spike ? 'up' : null)) === 'up').length,
    down: loadRows.filter((p: any) => !p.partial && (p.direction ?? (p.is_drop ? 'down' : null)) === 'down').length,
  }), [loadRows])
  // The workbook always carries every column's nulls, negatives and zeros
  // (count and %): the per-column view's data when it is open, otherwise
  // fetched here for all value columns.
  const exportXlsx = async () => {
    const t = toast.loading('Building the Excel workbook…')
    try {
      let col = view === 'columns' ? colData : null
      if (!col) {
        const vc = await api<any>('/load-trending/value-columns', { query: { schema, table, connection: conn } })
        const names = (vc.columns || []).map((c: any) => c.name).filter((n: string) => n !== dateCol)
        toast.loading(`Profiling ${names.length} columns for the workbook…`, { id: t })
        col = names.length ? await fetchColumnSeries({ schema, table, date_column: dateCol, connection: conn, ...windowQ }, names) : null
      }
      const blob = await apiBlob('/load-trending/export', { body: { env, connection: conn, schema_name: schema, table, date_column: dateCol, mode: windowQ.mode, days: Number(days), series: s, col_series: col ? { series: col.series } : null, columns_meta: col?.columns || null, metric: 'nulls', ai_insights: (s?.insights || []).map((i: any) => `[${i.severity}] ${i.title} - ${i.description}`) } })
      downloadBlob(`load_trend_${table}.xlsx`, blob)
      toast.success('Excel workbook downloaded', { id: t })
    } catch (e) { toast.error((e as Error).message, { id: t }) }
  }

  return (
    <div>
      <PageHeader title="Load trending" description={`Rows loaded per ${mode === 'hourly' ? 'hour' : mode === 'monthly' ? 'month' : 'day'} against a cleaned baseline.`}
        actions={s && <DownloadMenu label="Download report" testId="load-download" items={[
          { kind: 'report', label: 'HTML report', hint: 'Chart with baseline band, insights and every day off the range', run: () => downloadReport(loadTrendReport(s, `${schema}.${table}`, env, user?.email), `load_trend_${slug(table)}`, { keep: 'Load trending' }) },
          { kind: 'xlsx', label: 'Excel workbook', hint: 'The detailed export with per-column profiles', run: exportXlsx },
          { kind: 'csv', label: 'Series as CSV', run: () => { const c = loadTrendCsv(s); downloadCsv(`load_trend_${slug(table)}`, c.columns, c.rows) } },
        ]} />} />
      <Card className="mb-5 p-4">
        <div className="flex flex-wrap items-start gap-3">
          <ConnectionSelect value={conn} onChange={(v) => { setConn(v); setSchema(''); setTable('') }} />
          <label className="block"><span className="label">Schema</span><Select value={schema} onChange={(e) => { setSchema(e.target.value); setTable('') }} className="min-w-[160px]">{(schemas.data?.items || []).map((x) => <option key={x.schema} value={x.schema}>{x.schema} ({x.table_count})</option>)}</Select></label>
          <label className="block min-w-[260px] flex-1"><span className="label">Table</span><Combobox value={table} onChange={setTable} creatable={false} mono loading={tables.isFetching} options={(tables.data?.items || []).map((t) => ({ value: t.table }))} placeholder="Pick a table" /></label>
          <label className="block"><span className="label">Date column</span><Select value={dateCol} onChange={(e) => setDateCol(e.target.value)} className="min-w-[170px]"><option value="">-</option>{(describe.data?.date_columns || []).map((c: any) => <option key={c.column_name} value={c.column_name}>{c.column_name}</option>)}</Select></label>
          <div className="pt-8"><Switch checked={baseline} onChange={setBaseline} label="Baseline" /></div>
          {baseline && <Field label="Baseline learns from"><Segmented ariaLabel="Baseline learns from" value={bw} onChange={setBw} options={[{ value: 'auto', label: 'All earlier' }, { value: '7', label: 'Last 7' }, { value: '14', label: '14' }, { value: '30', label: '30' }, { value: '60', label: '60' }, { value: '90', label: '90' }]} /></Field>}
          {baseline && <NumberSetting label="Band width" testId="lt-band" value={bandK} def={2} onChange={setBandK} presets={[1.5, 2, 3]} min={1} max={6} step={0.25} unit="σ" fmt={(k) => `±${k}σ`} hint="Wider flags fewer periods" />}
        </div>
        <div className="mt-3 flex flex-wrap items-end gap-3 border-t border-line pt-3">
          <Field label="Dates"><Segmented ariaLabel="Date range" value={range} onChange={setRange} options={[{ value: 'preset', label: 'Recent' }, { value: 'custom', label: 'Custom range' }, { value: 'dates', label: 'Specific dates' }]} /></Field>
          {range === 'preset' && <>
            <Field label="Grain"><Segmented ariaLabel="Grain" value={mode} onChange={setMode} options={[{ value: 'hourly', label: 'Hourly' }, { value: 'daily', label: 'Daily' }, { value: 'monthly', label: 'Monthly' }]} /></Field>
            <Field label="Window"><Segmented ariaLabel="Window" value={days} onChange={setDays} options={[{ value: '7', label: '7d' }, { value: '14', label: '14d' }, { value: '30', label: '30d' }, { value: '60', label: '60d' }, { value: '90', label: '90d' }, { value: '365', label: '1y' }]} /></Field>
          </>}
          {range === 'custom' && <>
            <Field label="From"><Input type="date" value={from} max={to} onChange={(e) => setFrom(e.target.value)} data-testid="lt-from" /></Field>
            <Field label="To"><Input type="date" value={to} min={from} onChange={(e) => setTo(e.target.value)} data-testid="lt-to" /></Field>
          </>}
          {range === 'dates' && (
            <div className="flex flex-wrap items-end gap-2">
              <Field label="Add a date"><Input type="date" value={pick} onChange={(e) => setPick(e.target.value)} data-testid="lt-pick" /></Field>
              <Button onClick={() => { if (pick && !dates.includes(pick)) setDates([...dates, pick].sort()); setPick('') }} disabled={!pick} data-testid="lt-add-date">Add</Button>
              <div className="flex flex-wrap gap-1.5 pb-1.5">{dates.map((d) => (
                <span key={d} className="inline-flex items-center gap-1 rounded-full bg-brand-50 px-2.5 py-1 text-[12px] font-semibold text-brand-700">{d}<button aria-label={`Remove ${d}`} className="cursor-pointer text-brand-700/70 hover:text-bad" onClick={() => setDates(dates.filter((x) => x !== d))}>×</button></span>
              ))}{!dates.length && <span className="text-[12.5px] text-ink-3">Add the days you want to compare, e.g. month-ends or the days around an incident.</span>}</div>
            </div>
          )}
          <div className="ml-auto flex items-end gap-3"><div className="pb-1"><QueryClock fetching={series.isFetching} /></div><RunButton gate={gate} busy={series.isFetching} disabled={!table || !dateCol || !windowReady} /><Field label="View"><Segmented ariaLabel="View" value={view} onChange={setView} options={[{ value: 'total', label: 'Total rows' }, { value: 'columns', label: 'Per column' }]} /></Field></div>
        </div>
      </Card>
      {!table || !dateCol ? <EmptyState icon={<Gauge />} title="Pick a table and its load-date column" body="The Studio suggests the most likely date column." />
        : !windowReady ? <EmptyState icon={<Gauge />} title="Add at least one date" body="Pick the specific dates to compare above." />
        : !gate.ready ? <RunPrompt what="the table, date column and window" />
        : view === 'columns' ? <PerColumnTrend schema={gate.applied!.q.schema} table={gate.applied!.q.table} dateCol={gate.applied!.q.date_column} conn={gate.applied!.q.connection} windowQ={Object.fromEntries(Object.keys(windowQ).map((k) => [k, (gate.applied!.q as Record<string, unknown>)[k]]))} windowLabel={windowLabel} onData={onColData} onExcel={exportXlsx} totalRows={(s?.series || []).reduce((a: number, p: any) => a + (p.count || 0), 0)} />
        : series.isLoading ? <QueryLoading fetching={series.isFetching} />
        : series.error ? <EmptyState icon={<AlertOctagon />} title="Couldn't load the trend" body={(series.error as Error).message} />
        : s && (
          <Busy busy={series.isFetching && !series.isLoading} note={`Counting rows in ${schema}.${table}`}><div className="space-y-5">
            <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
              <Stat label="Latest complete load" value={fmtNum(s.current_load?.count)} delta={b.expected ? ((Number(s.current_load?.count) - b.expected) / b.expected) * 100 : null} hint={s.current_load?.day} tone={s.current_load?.status === 'critical' ? 'bad' : s.current_load?.status === 'warning' ? 'warn' : 'ok'} icon={<Activity className="h-4 w-4" />} />
              <Stat label="Expected" value={fmtNum(Math.round(b.expected || 0))} hint={b.lower_bound != null ? `${fmtNum(Math.round(b.lower_bound))} – ${fmtNum(Math.round(b.upper_bound))}` : 'baseline off'} icon={<Sigma className="h-4 w-4" />} />
              <Stat label="Trend" value={<span className="capitalize">{b.trend_direction || '-'}</span>} delta={b.trend_pct != null ? Number(b.trend_pct) : null} hint={b.trend_pct != null ? `${b.trend_pct > 0 ? '+' : ''}${b.trend_pct}% over window` : undefined} icon={<TrendingUp className="h-4 w-4" />} />
              <Stat label="Anomalies" value={<span><span className="text-warn">{GLYPH.up} {loadCounts.up}</span><span className="px-1.5 text-ink-3">/</span><span className="text-bad">{GLYPH.down} {loadCounts.down}</span></span>} hint={`${loadCounts.up} above · ${loadCounts.down} below the expected range`} tone={loadCounts.down ? 'bad' : loadCounts.up ? 'warn' : 'ok'} icon={<AlertOctagon className="h-4 w-4" />} />
            </div>
            <Card>
              <CardHeader title="Rows loaded" description={`${s.window_start} → ${s.window_end}${s.current_load?.partial_day ? ` · ${s.current_load.partial_day} in progress (${fmtNum(s.current_load.partial_count)} so far)` : ''}`} />
              <ChartFrame title="Rows loaded" spec={specFromRows('Rows loaded', loadRows, 'day', [{ key: 'count', name: 'Rows loaded' }], 'bar')}>
              <div className="h-[340px] px-2 pb-4">
                <ResponsiveContainer>
                  <ComposedChart data={loadRows} margin={{ top: 14, right: 16, left: 4, bottom: 0 }}>
                    <CartesianGrid className="chart-grid" stroke="rgb(var(--line))" vertical={false} />
                    <XAxis dataKey="day" {...axis} minTickGap={24} />
                    <YAxis {...axis} width={56} tickFormatter={compactNum} />
                    <Tooltip content={<LoadTooltip />} cursor={{ fill: 'rgb(var(--sunken))' }} />
                    {b.lower_bound != null && <ReferenceArea y1={b.lower_bound} y2={b.upper_bound} fill={TOKENS.band} fillOpacity={0.12} />}
                    {b.expected != null && <ReferenceLine y={b.expected} stroke={TOKENS.expected} strokeDasharray="5 4" label={{ value: 'expected', position: 'insideTopLeft', fill: TOKENS.expected, fontSize: 12 }} />}
                    <Bar dataKey="count" name="Rows" radius={[9, 9, 3, 3]} maxBarSize={16} className="chart-bars" animationDuration={900} animationEasing="ease-out">
                      {loadRows.map((p: any) => <Cell key={p.day} fill={p.fill} fillOpacity={p.fillOpacity} />)}
                      <LabelList dataKey="glyph" content={glyphLabel(loadRows)} />
                    </Bar>
                    <Line key={`flow-${table}-${windowLabel}`} className="chart-main" type="monotone" dataKey="count" name="Trend" stroke="#0E7490" strokeOpacity={0.9} strokeWidth={2.6} dot={<FlowDot />} activeDot={false} legendType="none"
                      isAnimationActive={ANIM} animationDuration={1500} animationEasing="ease-out" />
                  </ComposedChart>
                </ResponsiveContainer>
              </div>
              </ChartFrame>
              <ChartLegend items={LOAD_LEGEND} testId="load-trend-legend" />
              {baseline && <BaselineExplainer b={b} current={s.current_load} unit={s.bucket === 'HH' || windowQ.mode === 'hourly' ? 'hour' : windowQ.mode === 'monthly' ? 'month' : 'day'} setting={bw} />}
              <p className="-mt-2 px-5 pb-4 text-[12px] text-ink-3">Unlike error counts, both directions matter for load volume: a drop usually means missing or partial data, so it is red; a spike is often duplicates, a backfill or a re-run, so it is amber.</p>
            </Card>
            <Card><CardHeader title="What stands out" action={<Button size="sm" icon={<Columns3 className="h-3.5 w-3.5" />} onClick={() => setView('columns')} data-testid="open-per-column">See every column</Button>} />
              <div className="space-y-2 px-5 pb-5">{(s.insights || []).map((i: any, n: number) => <Insight key={n} severity={i.severity} title={i.title}>{i.description}</Insight>)}{!s.insights?.length && <p className="text-[13px] text-ink-3">Turn on the baseline for insights.</p>}</div>
            </Card>
          </div></Busy>
        )}
    </div>
  )
}

// =========================================================================== Audit insights

const TABS = [
  { value: 'job-detail', label: 'Jobs' }, { value: 'dataset-throughput', label: 'Throughput' }, { value: 'top-rejects', label: 'Top rejects' },
  { value: 'compute-budget', label: 'Compute' }, { value: 'duration-percentiles', label: 'Durations' }, { value: 'volume-percentiles', label: 'Volumes' },
  { value: 'reruns', label: 'Reruns' }, { value: 'charter-file-transfers', label: 'File transfers' },
] as const

function AutoTable({ items, label }: { items: any[]; label: string }) {
  const keys = items[0] ? Object.keys(items[0]) : []
  const cols: Column<any>[] = keys.map((k) => ({
    key: k, header: humanKey(k), sort: (r: any) => r[k],
    cell: (r: any) => /STATUS/.test(k) ? <Badge tone={/SUCC/.test(String(r[k])) ? 'ok' : /FAIL|ABORT/.test(String(r[k])) ? 'bad' : 'neutral'}>{fmtCell(r[k])}</Badge>
      : <span className={/(_NM|NAME|TARGETNAME|PROGRESSION)$/.test(k) ? 'mono whitespace-nowrap' : 'tabular whitespace-nowrap'}>{fmtCell(r[k])}</span>,
  }))
  return <DataTable rows={items} columns={cols} rowKey={(r) => keys.map((k) => r[k]).join('|')} label={label} dense />
}

export function AuditInsightsPage() {
  const { env } = useEnv()
  const [conn, setConn] = useState('')
  const { period } = usePeriod()
  const hours = String(period.hours)          // the shared Pipeline Health period (24 hours unless changed)
  const [tab, setTab] = useState<(typeof TABS)[number]['value']>('job-detail')
  const { user } = useAuth()
  const [drill, setDrill] = useState<{ period: string; filter: string } | null>(null)
  const gate = useRunGate({ conn, hours })   // the audit tables are read when Run is pressed
  const ac = gate.applied?.conn ?? conn, ah = gate.applied?.hours ?? hours
  const ov = useApi<any>(['ov', ac, ah], '/audit-insights/overview', { connection: ac, hours: ah }, gate.ready)
  const sc = useApi<{ items: any[] }>(['sc', ac], '/audit-insights/scorecard', { connection: ac }, gate.ready)
  const detail = useApi<{ items: any[] }>(['tab', tab, ac, ah], `/audit-insights/${tab}`, { connection: ac, hours: ah }, gate.ready)
  const dd = useApi<{ items: any[] }>(['dd', drill?.period, drill?.filter, ac], '/audit-insights/scorecard-drilldown', { connection: ac, period: drill?.period, filter: drill?.filter }, !!drill)
  const o = ov.data
  const periodKey: Record<string, string> = { 'Last 24 hours': '24h', 'Last 48 hours': '48h', 'Last 7 days': '7d', 'Last 30 days': '30d', Lifetime: 'lifetime' }
  return (
    <div>
      <PageHeader title="Audit insights" description={`Run audit in ${env}: success, rejects, throughput and compute.`}
        actions={<div className="flex flex-wrap items-center gap-2"><DownloadMenu label="Download report" testId="runs-download" disabled={!o} items={[
            { kind: 'report', label: 'HTML report', hint: 'KPIs, scorecard and every tab (jobs, rejects, reruns, durations…)', run: async () => {
              const tabs = await Promise.all(TABS.map(async (t) => ({ label: t.label, items: (await api<{ items: any[] }>(`/audit-insights/${t.value}`, { query: { connection: conn, hours } }).catch(() => ({ items: [] }))).items || [] })))
              downloadReport(runsReport(o, sc.data?.items || [], tabs, period.label, env, user?.email), 'dq_runs', { keep: 'Run history' })
            } },
            { kind: 'csv', label: `${TABS.find((t) => t.value === tab)?.label} tab as CSV`, run: () => { const items = detail.data?.items || []; const keys = items[0] ? Object.keys(items[0]) : []; downloadCsv(`audit_${tab}_${hours}h`, keys, items.map((r) => keys.map((k) => r[k]))) } },
          ]} /></div>} />
      <PeriodBar className="mb-4" />
      <div className="mb-4 flex flex-wrap items-end gap-3"><div className="max-w-xs"><ConnectionSelect value={conn} onChange={setConn} /></div><RunButton gate={gate} busy={ov.isFetching} /></div>
      {!gate.ready ? <div className="so-panel"><RunPrompt what="the connection and period" /></div> : ov.error ? <EmptyState icon={<AlertOctagon />} title="Couldn't load audit data" body={(ov.error as Error).message} /> : (
        <div className="space-y-5">
          <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
            {ov.isLoading ? Array.from({ length: 4 }).map((_, i) => <Skeleton key={i} className="h-28" />) : o && <>
              <Stat label="Workflow runs" value={fmtNum(o.WORKFLOW_RUNS)} hint={`${fmtNum(o.FAILED_RUNS)} failed · ${fmtNum(o.ABORTED_RUNS)} aborted`} icon={<Activity className="h-4 w-4" />} />
              <Stat label="Success rate" value={`${fmtCell(o.SUCCESS_RATE_PCT)}%`} tone={o.SUCCESS_RATE_PCT >= 98 ? 'ok' : o.SUCCESS_RATE_PCT >= 90 ? 'warn' : 'bad'} icon={<Gauge className="h-4 w-4" />} />
              <Stat label="Rows loaded" value={fmtNum(o.TOTAL_TARGET_RECORDS)} hint={`${fmtNum(o.DISTINCT_DATASETS)} datasets`} icon={<Rows3 className="h-4 w-4" />} />
              <Stat label="Reject rate" value={`${fmtCell(o.OVERALL_REJECT_PCT)}%`} hint={`${fmtNum(o.TOTAL_REJECT_RECORDS)} rows rejected`} tone={o.OVERALL_REJECT_PCT > 5 ? 'bad' : o.OVERALL_REJECT_PCT > 1 ? 'warn' : 'ok'} icon={<AlertOctagon className="h-4 w-4" />} />
            </>}
          </div>
          <Card>
            <CardHeader title="Scorecard" description="Click a number to see the runs behind it" />
            <div className="overflow-x-auto px-5 pb-5 scroll-thin">
              <table className="w-full text-[13px]">
                <thead><tr className="border-b border-line text-left text-[12px] text-ink-3">{['Period', 'Runs', 'Rows loaded', 'Rejected', 'Reject %', 'Not successful'].map((h) => <th key={h} className="py-2 pr-4 font-semibold">{h}</th>)}</tr></thead>
                <tbody>{(sc.data?.items || []).map((r) => (
                  <tr key={r.PERIOD} className="border-b border-line last:border-0">
                    <td className="py-2.5 pr-4 font-semibold">{r.PERIOD}</td>
                    <td className="pr-4"><button className="link tabular cursor-pointer" onClick={() => setDrill({ period: periodKey[r.PERIOD], filter: 'workflow_runs' })}>{fmtNum(r.WORKFLOW_RUNS)}</button></td>
                    <td className="pr-4 tabular">{fmtNum(r.TARGETS)}</td>
                    <td className="pr-4"><button className="link tabular cursor-pointer" onClick={() => setDrill({ period: periodKey[r.PERIOD], filter: 'rejects' })}>{fmtNum(r.REJECTS)}</button></td>
                    <td className="pr-4 tabular">{fmtCell(r.REJECT_PCT)}%</td>
                    <td className="pr-4"><button className={`tabular cursor-pointer ${r.NON_SUCCESS ? 'font-semibold text-bad hover:underline' : 'text-ink-3'}`} onClick={() => setDrill({ period: periodKey[r.PERIOD], filter: 'failures' })}>{fmtNum(r.NON_SUCCESS)}</button></td>
                  </tr>
                ))}</tbody>
              </table>
            </div>
          </Card>
          <Card>
            <Tabs value={tab} onChange={setTab} tabs={TABS.map((t) => ({ value: t.value, label: t.label }))} />
            {detail.isLoading ? <div className="p-5"><Skeleton className="h-64 w-full" /></div> : detail.error ? <p className="p-5 text-bad">{(detail.error as Error).message}</p>
              : <AutoTable items={detail.data?.items || []} label={TABS.find((t) => t.value === tab)!.label} />}
            {detail.data?.items?.length ? <div className="flex justify-end px-5 pb-4"><Button size="sm" variant="ghost" icon={<Download className="h-3.5 w-3.5" />} onClick={() => {
              const items = detail.data!.items; const keys = Object.keys(items[0])
              const csv = csvRows([keys, ...items.map((r) => keys.map((k) => r[k] ?? ''))])
              downloadBlob(`audit_${tab}_${hours}h.csv`, new Blob([CSV_BOM + csv], { type: 'text/csv;charset=utf-8' }))
            }}>Download CSV</Button></div> : null}
          </Card>
        </div>
      )}
      <Drawer open={!!drill} onClose={() => setDrill(null)} title={`Runs - ${drill?.filter.replace('_', ' ')}`} description={drill?.period} width="max-w-6xl">
        {dd.isLoading ? <Skeleton className="h-64 w-full" /> : <div className="overflow-hidden rounded-xl border border-line"><AutoTable items={dd.data?.items || []} label="Runs" /></div>}
      </Drawer>
    </div>
  )
}
