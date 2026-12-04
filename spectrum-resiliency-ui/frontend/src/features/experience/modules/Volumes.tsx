// Volume trending: precise 2D charts (3D adds nothing here). Daily rows with the anomaly engine's expected
// band, prior-period overlay, a user threshold, anomaly markers, zoom (brush) and a click-through drill-down.
import { useMemo, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { Area, Bar, Brush, CartesianGrid, Cell, ComposedChart, Line, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import '@/lib/chartMotion'
import { api } from '@/lib/api'
import { useEnv } from '@/lib/env'
import { DemoBadge, fmtN, StatusChip } from '@/features/so/common'
import { cn } from '@/lib/utils'
import { ModuleHeader, useProducts, EvidenceNotice } from './shared'
import { SearchSelect } from '@/components/ui/select'
import { Busy, QueryClock, QueryLoading, RunButton, RunPrompt, useRunGate } from '@/features/dq/common'
import { ChartFrame } from '@/components/charts/ChartFrame'
import { specFromRows } from '@/lib/chartSpec'
import { motionOff } from '@/lib/motionPref'

type Detail = { series: { date: string; rows: number | null; rejects: number | null; end?: string; rerun?: boolean; expected_zero?: boolean }[]; dq: { date: string; code: string; n: number }[]; source: string }
type Anoms = { points: number; methods: string[]; band: { expected: number[]; lower: number[]; upper: number[] } | null
  anomalies: { label: string; value: number; expected: number; deviation_pct: number; severity: string; methods: string[]; calendar: string[] }[]; change_points: unknown[]; engine: string }

export function VolumesPage() {
  const { env } = useEnv()
  const prods = useProducts()
  const [sp, setSp] = useSearchParams()
  const tables = (prods.data?.items || []).filter((p) => p.kind !== 'export' && p.schedule.calendar !== 'month_end')
  const pid = sp.get('product') || 'contact-dictionary'
  const days = Number(sp.get('days') || 60)
  const compare = sp.get('compare') === '1'
  const [threshold, setThreshold] = useState<string>('')
  const [pick, setPick] = useState<string | null>(null)
  const [shape, setShape] = useState<'curve' | 'bars'>('curve')
  const set = (k: string, v: string) => { const n = new URLSearchParams(sp); n.set(k, v); setSp(n, { replace: true }) }
  const gate = useRunGate({ pid, days })          // read when Run is pressed, not while the product or window is being chosen
  const rid = gate.applied?.pid ?? pid, rdays = gate.applied?.days ?? days
  const det = useQuery({ queryKey: ['so-product', env, rid, rdays * 2], queryFn: () => api<Detail>(`/so/products/${rid}`, { query: { days: Math.min(120, rdays * 2) } }), enabled: gate.ready })
  const an = useQuery({ queryKey: ['so-anoms', env, rid, rdays], queryFn: () => api<Anoms>(`/so/products/${rid}/anomalies`, { query: { days: rdays } }), enabled: gate.ready })
  const data = useMemo(() => {
    const s = (det.data?.series || []).filter((x) => x.rows != null)
    const recent = s.slice(-rdays)
    const prior = s.slice(-rdays * 2, -rdays)
    const bandIdx: Record<string, number> = {}
    // the engine's band is aligned to the non-expected-zero points it analysed
    const analysed = s.filter((x) => !x.expected_zero).slice(-(an.data?.points || 0))
    analysed.forEach((x, i) => { bandIdx[x.date] = i })
    const amap = Object.fromEntries((an.data?.anomalies || []).map((a) => [a.label, a]))
    return recent.map((x, i) => {
      const bi = bandIdx[x.date]
      const b = an.data?.band && bi != null ? { lo: an.data.band.lower[bi], hi: an.data.band.upper[bi] } : null
      return { date: x.date, rows: x.expected_zero ? null : x.rows, zero: x.expected_zero, prior: compare ? prior[i]?.rows ?? null : null,
        band: b ? [Math.max(0, b.lo), b.hi] : null, anomaly: amap[x.date] ? x.rows : null, a: amap[x.date] || null, rejects: x.rejects, end: x.end, rerun: x.rerun }
    })
  }, [det.data, an.data, rdays, compare])
  const product = tables.find((t) => t.id === pid)
  const sel = data.find((d) => d.date === pick)
  const th = Number(threshold) || null
  return (
    <div className="space-y-5">
      <ModuleHeader n="M3" title="Volume trending" line="Rows loaded per business date against the expected band."
        aside={det.data?.source.startsWith('DEMO') ? <DemoBadge /> : undefined} />
      <EvidenceNotice q={prods} />
      <section className="so-panel p-4">
        <div className="mb-3 flex flex-wrap items-center gap-2">
          <SearchSelect label="Data product" testId="product-picker" className="w-64" triggerClassName="h-9" value={pid} onChange={(v) => { set('product', v); setPick(null) }} options={tables.map((t) => ({ value: t.id, label: t.name }))} />
          <div role="group" aria-label="Window" className="flex gap-1">{[30, 60, 90].map((d) => <button key={d} aria-pressed={days === d} onClick={() => set('days', String(d))} className={cn('rounded-full px-3 py-1.5 text-[12.5px] font-semibold cursor-pointer transition-colors duration-200', days === d ? 'bg-[rgb(var(--ink))] text-[rgb(var(--surface))] shadow-[0_6px_14px_-8px_rgb(0_0_0/.5)]' : 'text-ink-2 hover:bg-sunken')}>{d} days</button>)}</div>
          <div role="radiogroup" aria-label="Chart shape" className="flex rounded-full border border-line bg-sunken p-0.5">{(['curve', 'bars'] as const).map((k) => <button key={k} type="button" role="radio" aria-checked={shape === k} onClick={() => setShape(k)} data-testid={`vol-shape-${k}`} className={cn('rounded-full px-3 py-1 text-[12.5px] font-semibold cursor-pointer transition-colors duration-200', shape === k ? 'bg-[rgb(var(--ink))] text-[rgb(var(--surface))]' : 'text-ink-2 hover:text-ink')}>{k === 'curve' ? 'Curve' : 'Bars'}</button>)}</div>
          <label className="flex items-center gap-2 text-[12.5px] text-ink-2"><input type="checkbox" checked={compare} onChange={(e) => set('compare', e.target.checked ? '1' : '0')} />Compare with previous {days} days</label>
          <label className="flex items-center gap-2 text-[12.5px] text-ink-2">Threshold<input value={threshold} onChange={(e) => setThreshold(e.target.value.replace(/[^\d]/g, ''))} inputMode="numeric" placeholder="rows" aria-label="Threshold rows" className="input h-9 w-28" /></label>
          <span className="ml-auto flex items-center gap-3">{product && <StatusChip status={product.status} size="sm" />}<QueryClock fetching={det.isFetching || an.isFetching} /><RunButton gate={gate} busy={det.isFetching || an.isFetching} /></span>
        </div>
        <div className="h-[380px]" data-testid="volume-chart">
          {!gate.ready ? <RunPrompt what="the data product and window" /> : !det.data ? <QueryLoading fetching={det.isFetching} height="h-full" note="Reading the load history and the expected band. Large products can take a minute." /> : (
            <Busy busy={det.isFetching || an.isFetching} note="Refreshing the chart" className="h-full">
            <ChartFrame fill title="Rows loaded by day" spec={specFromRows('Rows loaded by day', data, 'date', [{ key: 'rows', name: 'Rows loaded' }, ...(compare ? [{ key: 'prior', name: `Previous ${rdays} days` }] : [])], 'line')}>
            <ResponsiveContainer>
              <ComposedChart data={data} margin={{ top: 10, right: 16, left: 4, bottom: 0 }} onClick={(s: { activeLabel?: string }) => s?.activeLabel && setPick(s.activeLabel)}>
                <defs><linearGradient id="vol" x1="0" x2="0" y1="0" y2="1"><stop offset="0" style={{ stopColor: 'rgb(var(--brand-500))' }} stopOpacity=".38" /><stop offset=".7" style={{ stopColor: 'rgb(var(--brand-500))' }} stopOpacity=".06" /><stop offset="1" style={{ stopColor: 'rgb(var(--brand-500))' }} stopOpacity="0" /></linearGradient></defs>
                <CartesianGrid className="chart-grid" stroke="rgb(var(--line))" vertical={false} />
                <XAxis dataKey="date" tick={{ fontSize: 12, fill: 'rgb(var(--ink-3))' }} axisLine={false} tickLine={false} tickFormatter={(v: string) => v.slice(5)} minTickGap={22} />
                <YAxis tick={{ fontSize: 12, fill: 'rgb(var(--ink-3))' }} axisLine={false} tickLine={false} width={56} tickFormatter={(v: number) => (v >= 1e6 ? `${(v / 1e6).toFixed(1)}M` : v >= 1e3 ? `${Math.round(v / 1e3)}k` : String(v))} />
                <Tooltip cursor={{ stroke: 'rgb(var(--brand-500))', strokeOpacity: 0.35, strokeWidth: 1.5 }} contentStyle={{ fontSize: 12.5, borderRadius: 14, background: 'rgb(var(--surface) / .94)', border: '1px solid rgb(var(--line))', color: 'rgb(var(--ink))', boxShadow: '0 18px 40px -18px rgb(0 0 0 / .45)', backdropFilter: 'blur(12px)' }}
                  formatter={(v: unknown, n: string) => (n === 'Expected band' && Array.isArray(v) ? [`${fmtN(v[0])} – ${fmtN(v[1])}`, n] : [fmtN(v as number), n])} />
                <Area className="chart-band" type="monotone" dataKey="band" name="Expected band" stroke="none" fill="#168BFF" fillOpacity={0.1} connectNulls isAnimationActive={false} />
                {shape === 'bars'
                  ? <Bar dataKey="rows" name="Rows loaded" radius={[8, 8, 3, 3]} maxBarSize={14} className="chart-bars" isAnimationActive={!motionOff()} animationDuration={900} animationEasing="ease-out">
                      {data.map((d) => <Cell key={d.date} fill={d.anomaly != null ? '#ff5c6c' : 'rgb(var(--bar-base, var(--brand-500)))'} />)}
                    </Bar>
                  : <Area className="chart-main" type="monotone" dataKey="rows" name="Rows loaded" stroke="#00D9FF" strokeWidth={2.6} fill="url(#vol)" connectNulls isAnimationActive={!motionOff()} animationDuration={1200} animationEasing="ease-out" dot={false} activeDot={{ r: 5.5, strokeWidth: 3, className: 'chart-dot' }} />}
                {compare && <Line className="chart-prior" type="monotone" dataKey="prior" name={`Previous ${rdays} days`} stroke="#0E9AA7" strokeDasharray="5 5" strokeWidth={1.8} dot={false} isAnimationActive={false} />}
                {shape === 'curve' && <Line dataKey="anomaly" name="Anomaly" stroke="none" dot={{ r: 5, fill: '#ff5c6c', stroke: 'rgb(var(--surface))', strokeWidth: 2, className: 'chart-anomaly' }} activeDot={false} isAnimationActive={false} legendType="none" />}
                {th && <ReferenceLine y={th} stroke="#ffb547" strokeDasharray="4 4" label={{ value: `threshold ${fmtN(th)}`, position: 'insideTopRight', fill: '#ffb547', fontSize: 11 }} />}
                {pick && <ReferenceLine x={pick} stroke="rgb(var(--ink))" strokeOpacity={0.35} strokeDasharray="3 4" />}
                <Brush className="chart-brush" dataKey="date" height={22} stroke="#168BFF" fill="transparent" travellerWidth={8} tickFormatter={(v: string) => v.slice(5)} />
              </ComposedChart>
            </ResponsiveContainer>
            </ChartFrame>
            </Busy>)}
        </div>
        <p className="mt-2 text-[11.5px] text-ink-3">{an.data ? <>Band and anomalies: {an.data.engine}{an.data.methods?.length ? ` (${an.data.methods.slice(0, 4).join(', ')})` : ''} over {an.data.points ?? '…'} points.</> : 'Band and anomalies: calculating…'} Days when no rows are expected are bridged on the curve and left empty in bars. {th ? `${data.filter((d) => d.rows != null && d.rows < th).length} days below the threshold.` : ''}</p>
      </section>
      <div className="grid gap-5 lg:grid-cols-[1fr_1fr]">
        <section className="so-panel p-4" aria-labelledby="drill">
          <h2 id="drill" className="text-[14.5px] font-bold">{sel ? `Business date ${sel.date}` : 'Select a day on the chart'}</h2>
          {sel && <div className="mt-3 space-y-3 text-[13px]">
            <dl className="grid grid-cols-3 gap-2"><div><dt className="text-ink-3">Rows</dt><dd className="text-[17px] font-bold tabular">{fmtN(sel.rows)}</dd></div><div><dt className="text-ink-3">Rejected</dt><dd className="text-[17px] font-bold tabular">{fmtN(sel.rejects)}</dd></div><div><dt className="text-ink-3">Completed (UTC)</dt><dd className="text-[17px] font-bold">{sel.end?.slice(11, 16) || '–'}{sel.rerun ? ' re-run' : ''}</dd></div></dl>
            {sel.a && <p className="rounded-lg border border-[#ff6374]/40 bg-[#ff6374]/10 p-2.5"><b>{sel.a.severity}</b> anomaly: {fmtN(sel.a.value)} vs expected {fmtN(sel.a.expected)} ({sel.a.deviation_pct}%) by {sel.a.methods.join(', ')}{sel.a.calendar.length ? `; calendar: ${sel.a.calendar.join(', ')}` : ''}.</p>}
            {(det.data?.dq || []).filter((x) => x.date === sel.date).length > 0 && <ul>{(det.data?.dq || []).filter((x) => x.date === sel.date).map((x) => <li key={x.code} className="flex justify-between border-b border-line/60 py-1"><span className="font-mono text-[12px]">{x.code}</span><span className="tabular">{fmtN(x.n)}</span></li>)}</ul>}
          </div>}
        </section>
        <section className="so-panel p-4" aria-labelledby="anlist">
          <h2 id="anlist" className="text-[14.5px] font-bold">Anomalies found ({an.data?.anomalies.length ?? 0})</h2>
          <ul className="mt-2 max-h-56 space-y-1 overflow-y-auto text-[12.5px] scroll-thin">{(an.data?.anomalies || []).map((a) => (
            <li key={a.label}><button onClick={() => setPick(a.label)} className="flex w-full items-center justify-between rounded-md px-2 py-1.5 text-left hover:bg-sunken cursor-pointer">
              <span><b>{a.label}</b> <span className="text-ink-3">{a.severity}</span></span><span className="tabular">{fmtN(a.value)} <span className="text-ink-3">vs {fmtN(a.expected)}</span></span></button></li>))}</ul>
        </section>
      </div>
    </div>
  )
}
