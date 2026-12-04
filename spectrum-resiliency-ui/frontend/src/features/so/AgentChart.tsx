// Charts the agent asks for: multi-series line / area / bar, stacked and horizontal bars, pie and doughnut, scatter, a
// heatmap and bars with a line (mixed). They sit in a ChartFrame: the active palette, gradient fills, smooth hover, a clickable legend
// (click hides a series, double-click isolates it), expand to full screen with chart type / labels / zoom / compare, and downloads.
// A spec is plain data: { kind, title, x, series: [{ name, data, line? }], stacked?, unit?, x_label?, y_label?, note? } and,
// for a heatmap, { x, y_labels, matrix }.
import { Component, useId, type ReactNode } from 'react'
import { Area, Bar, Brush, CartesianGrid, Cell, ComposedChart, LabelList, Line, Pie, PieChart, ResponsiveContainer, Scatter, ScatterChart, Tooltip, XAxis, YAxis, ZAxis } from 'recharts'
import '@/lib/chartMotion'
import { ChartFrame, type ChartCtx } from '@/components/charts/ChartFrame'
import { normaliseSpec } from '@/lib/chartSpec'
import { rgbOf } from '@/lib/chartPalettes'
import type { ChartType } from '@/lib/dashboardStyle'
import { cn } from '@/lib/utils'

export type AgentChartSpec = {
  kind: string; title: string; x: string[]; series: { name: string; data: (number | null)[]; line?: boolean }[]
  stacked?: boolean; unit?: string | null; x_label?: string | null; y_label?: string | null; note?: string | null
  y_labels?: string[]; matrix?: (number | null)[][]
}

export const AGENT_KINDS = ['area', 'stacked_bar', 'horizontal_bar', 'pie', 'doughnut', 'scatter', 'heatmap', 'mixed']
/** True when the plain evidence chart cannot draw this spec (more than one series, or a kind it does not know). */
export const needsAgentChart = (s: AgentChartSpec & { band?: unknown }) => !Array.isArray(s.series) || AGENT_KINDS.includes(s.kind) || s.kind === 'bar' && (s.series?.length || 0) > 1 || (s.kind === 'line' && (s.series?.length || 0) > 1) || s.kind === 'line' && !!s.band
const k = (n: number) => (Math.abs(n) >= 1e9 ? `${(n / 1e9).toFixed(1)}B` : Math.abs(n) >= 1e6 ? `${(n / 1e6).toFixed(1)}M` : Math.abs(n) >= 1e3 ? `${Math.round(n / 1e3)}k` : String(Math.round(n * 100) / 100))
const tip = { fontSize: 12.5, borderRadius: 14, background: 'rgb(var(--surface) / .94)', border: '1px solid rgb(var(--line))', color: 'rgb(var(--ink))', boxShadow: '0 18px 40px -18px rgb(0 0 0 / .45)', fontVariantNumeric: 'tabular-nums' } as const
const axis = { fontSize: 12, fill: 'rgb(var(--ink-3))' } as const
const CARTESIAN: ChartType[] = ['line', 'area', 'bar', 'stacked', 'horizontal']
const OWN_KIND: Record<string, ChartType> = { line: 'line', area: 'area', bar: 'bar', stacked_bar: 'stacked', horizontal_bar: 'horizontal', mixed: 'bar' }

function Heat({ spec, colour }: { spec: AgentChartSpec; colour: string }) {
  const vals = (spec.matrix || []).flat().filter((v): v is number => v != null)
  const lo = Math.min(...vals), hi = Math.max(...vals), [r, g, b] = rgbOf(colour)
  const shade = (v: number | null) => (v == null ? 'transparent' : `rgb(${r} ${g} ${b} / ${hi === lo ? 0.5 : 0.1 + 0.8 * ((v - lo) / (hi - lo))})`)
  return (
    <div className="overflow-auto" role="table" aria-label={spec.title}>
      <table data-plain className="w-full border-separate border-spacing-0.5 text-[11.5px]">
        <thead><tr><th />{spec.x.map((x) => <th key={x} scope="col" className="px-1 py-0.5 text-left font-semibold text-ink-3">{x}</th>)}</tr></thead>
        <tbody>{(spec.matrix || []).map((row, i) => (
          <tr key={i}><th scope="row" className="whitespace-nowrap pr-2 text-left font-semibold text-ink-3">{spec.y_labels?.[i]}</th>
            {row.map((v, j) => <td key={j} title={v == null ? '' : String(v)} className="rounded px-1.5 py-1 text-center tabular text-ink" style={{ background: shade(v) }}>{v == null ? '' : k(v)}</td>)}</tr>))}</tbody>
      </table>
    </div>
  )
}

/** The legend: one chip per series; click hides or shows it, double-click isolates it, hover lights it up in the chart. */
function Chips({ spec, ctx }: { spec: AgentChartSpec; ctx: ChartCtx }) {
  if (spec.series.length < 2 || !ctx.legend) return null
  return (
    <div className="mb-1 flex flex-wrap gap-1.5" role="group" aria-label="Series (click to hide or show, double-click to show only one)">
      {spec.series.map((s, j) => {
        const off = ctx.hidden.has(j)
        return (
          <button key={j} type="button" aria-pressed={!off} data-off={off ? '' : undefined} onClick={() => ctx.toggleSeries(j)} onDoubleClick={() => ctx.isolateSeries(j, spec.series.length)}
            className={cn('recharts-legend-item inline-flex min-h-[28px] items-center gap-1.5 rounded-full border px-2.5 text-[12px] font-semibold cursor-pointer transition-opacity', off ? 'border-line text-ink-3 opacity-55' : 'border-line bg-sunken text-ink')}>
            <span className="h-2.5 w-2.5 rounded-full" style={{ background: ctx.colors[j % ctx.colors.length], boxShadow: off ? 'none' : `0 0 8px ${ctx.colors[j % ctx.colors.length]}88` }} aria-hidden />{s.name}
          </button>)
      })}
    </div>)
}

function Plot({ spec: base, ctx, height }: { spec: AgentChartSpec; ctx: ChartCtx; height: number }) {
  const uid = useId().replace(/:/g, '')
  const spec = ctx.normalize ? normaliseSpec(base) as AgentChartSpec : base
  const want = ctx.type !== 'auto' && CARTESIAN.includes(ctx.type) && !['pie', 'doughnut', 'scatter', 'heatmap'].includes(spec.kind) ? ctx.type : OWN_KIND[spec.kind]
  const horizontal = want === 'horizontal', stack = want === 'stacked' || (!!spec.stacked && !ctx.type) || (ctx.type === 'auto' && (spec.stacked || spec.kind === 'stacked_bar'))
  const rows = spec.x.map((x, i) => ({ x, ...Object.fromEntries(spec.series.map((s, j) => [`s${j}`, s.data[i]])) }))
  const C = ctx.colors, still = ctx.reduce || ctx.lite
  const unit = spec.unit ? ` ${spec.unit}` : ''
  if (spec.kind === 'heatmap') return <div style={{ height }}><Heat spec={spec} colour={C[0]} /></div>
  if (spec.kind === 'pie' || spec.kind === 'doughnut') {
    const data = spec.x.map((x, i) => ({ name: x, value: spec.series[0]?.data[i] ?? 0 })).filter((d) => d.value > 0)
    return (
      <div style={{ height }}><ResponsiveContainer width="100%" height="100%"><PieChart>
        <Pie data={data} dataKey="value" nameKey="name" innerRadius={spec.kind === 'doughnut' ? '55%' : 0} outerRadius="82%" paddingAngle={2} cornerRadius={6} stroke="rgb(var(--surface))" strokeWidth={2} isAnimationActive={!still} animationDuration={450}
          label={ctx.legend ? (d: { name: string; percent: number }) => `${String(d.name).slice(0, 14)} ${Math.round(d.percent * 100)}%` : false} labelLine={false}>
          {data.map((_, i) => <Cell key={i} fill={C[i % C.length]} />)}</Pie>
        <Tooltip formatter={(v: number) => k(v)} contentStyle={tip} /></PieChart></ResponsiveContainer></div>)
  }
  if (spec.kind === 'scatter') {
    const pts = spec.x.map((x, i) => ({ x: Number(x), y: spec.series[0]?.data[i] ?? 0 })).filter((p) => Number.isFinite(p.x))
    return (
      <div style={{ height }}><ResponsiveContainer width="100%" height="100%"><ScatterChart margin={{ top: 8, right: 10, bottom: 14, left: 0 }}>
        <CartesianGrid stroke="rgb(var(--line))" strokeDasharray="3 4" /><XAxis dataKey="x" type="number" name={spec.x_label || 'x'} tick={axis} tickFormatter={k} axisLine={false} tickLine={false} label={spec.x_label ? { value: spec.x_label, position: 'insideBottom', offset: -8, fontSize: 11, fill: 'rgb(var(--ink-3))' } : undefined} />
        <YAxis dataKey="y" type="number" name={spec.y_label || spec.series[0]?.name} tick={axis} tickFormatter={k} width={48} axisLine={false} tickLine={false} /><ZAxis range={[48, 48]} />
        <Tooltip cursor={{ strokeDasharray: '3 3' }} formatter={(v: number) => k(v)} contentStyle={tip} /><Scatter data={pts} fill={C[0]} fillOpacity={0.85} stroke={C[0]} isAnimationActive={!still} /></ScatterChart></ResponsiveContainer></div>)
  }
  const gid = (j: number) => `ag${uid}${j}`
  const n = spec.x.length
  const h = horizontal ? Math.max(height, 28 * n + 40) : height
  return (
    <div className="flex flex-col" style={{ height: h }}>
      <Chips spec={spec} ctx={ctx} />
      <div className="min-h-0 flex-1">
        <ResponsiveContainer width="100%" height="100%">
          <ComposedChart data={rows} layout={horizontal ? 'vertical' : 'horizontal'} margin={{ top: 8, right: 14, bottom: spec.x_label ? 16 : 0, left: horizontal ? 8 : 0 }}>
            <defs>{spec.series.map((_, j) => (
              <linearGradient key={j} id={gid(j)} x1="0" y1="0" x2={horizontal ? '1' : '0'} y2={horizontal ? '0' : '1'}>
                <stop offset="0" stopColor={C[j % C.length]} stopOpacity={want === 'area' ? 0.5 : horizontal ? 0.75 : 1} /><stop offset="1" stopColor={C[j % C.length]} stopOpacity={want === 'area' ? 0.03 : horizontal ? 1 : 0.7} />
              </linearGradient>))}</defs>
            <CartesianGrid stroke="rgb(var(--line))" strokeDasharray="3 4" vertical={horizontal} horizontal={!horizontal} />
            {horizontal
              ? <><XAxis type="number" tick={axis} tickFormatter={k} axisLine={false} tickLine={false} /><YAxis type="category" dataKey="x" tick={axis} width={130} tickFormatter={(v: string) => String(v).slice(0, 22)} axisLine={false} tickLine={false} /></>
              : <><XAxis dataKey="x" tick={axis} axisLine={false} tickLine={false} minTickGap={14} tickFormatter={(v: string) => (/^\d{4}-\d\d-\d\d/.test(String(v)) ? String(v).slice(5, 10) : String(v).slice(0, 14))} label={spec.x_label ? { value: spec.x_label, position: 'insideBottom', offset: -8, fontSize: 11, fill: 'rgb(var(--ink-3))' } : undefined} />
                <YAxis tick={axis} tickFormatter={k} width={48} axisLine={false} tickLine={false} label={spec.y_label ? { value: spec.y_label, angle: -90, position: 'insideLeft', fontSize: 11, fill: 'rgb(var(--ink-3))' } : undefined} /></>}
            <Tooltip formatter={(v: number, nm: string) => [k(v) + unit, nm]} contentStyle={tip} cursor={want === 'bar' || want === 'stacked' || want === 'horizontal' ? { fill: 'rgb(var(--brand-500) / .07)' } : { stroke: 'rgb(var(--ink-3))', strokeDasharray: '4 4' }} animationDuration={still ? 0 : 140} />
            {spec.series.map((s, j) => {
              const color = C[j % C.length], common = { key: j, dataKey: `s${j}`, name: s.name, hide: ctx.hidden.has(j), isAnimationActive: !still }
              const asLine = want === 'line' || (spec.kind === 'mixed' && s.line && !ctx.type) || (ctx.type === 'auto' && (s.line || spec.kind === 'line'))
              const dash = ctx.palette.dashes && j ? ['0', '6 4', '2 3', '10 3 2 3'][j % 4] : undefined
              const label = ctx.labels ? { position: 'top' as const, fontSize: 11, formatter: k, fill: 'rgb(var(--ink))' } : false
              if (want === 'area' || (spec.kind === 'area' && ctx.type === 'auto')) return <Area {...common} type="monotone" stroke={color} fill={`url(#${gid(j)})`} strokeWidth={2.4} strokeDasharray={dash} stackId={stack ? 'a' : undefined} connectNulls dot={false} activeDot={{ r: 5.5, strokeWidth: 2, stroke: 'rgb(var(--surface))' }} label={label} />
              if (asLine) return <Line {...common} type="monotone" stroke={color} strokeWidth={2.6} strokeLinecap="round" strokeDasharray={dash} dot={n < 25 ? { r: 2.8, strokeWidth: 0, fill: color } : false} activeDot={{ r: 6, strokeWidth: 2, stroke: 'rgb(var(--surface))' }} connectNulls label={label} />
              return (
                <Bar {...common} fill={`url(#${gid(j)})`} stackId={stack ? 'a' : undefined} radius={stack ? 0 : horizontal ? [0, 8, 8, 0] : [8, 8, 2, 2]} maxBarSize={horizontal ? 18 : 32}>
                  {ctx.labels && <LabelList dataKey={`s${j}`} position={horizontal ? 'right' : 'top'} formatter={(v: number) => k(v)} fontSize={11} fill="rgb(var(--ink))" />}
                </Bar>)
            })}
            {ctx.zoom && !horizontal && <Brush dataKey="x" height={22} travellerWidth={9} stroke={C[0]} fill="rgb(var(--sunken))" tickFormatter={(v: string) => String(v).slice(0, 8)} />}
          </ComposedChart>
        </ResponsiveContainer>
      </div>
    </div>)
}

export function AgentChart({ spec: raw, height = 260 }: { spec: AgentChartSpec; height?: number }) {
  // a heatmap has no series, and any spec may omit a list: never let a missing field blank the page
  const spec: AgentChartSpec = { ...raw, x: raw.x ?? [], series: raw.series ?? [] }
  const cartesian = !['pie', 'doughnut', 'scatter', 'heatmap'].includes(spec.kind)
  return (
    <ChartFrame title={spec.title} showTitle spec={spec} paletteAware testId="agent-chart" attrs={{ 'data-kind': spec.kind }} note={spec.note} className="rounded-2xl border border-line bg-surface p-3"
      types={cartesian ? CARTESIAN : undefined} canLabels={cartesian || spec.kind === 'pie' || spec.kind === 'doughnut'} canZoom={cartesian} canNormalize={cartesian && spec.series.length > 0}>
      {(ctx) => <Plot spec={spec} ctx={ctx} height={height} />}
    </ChartFrame>
  )
}

/** One chart that cannot draw must not take the answer (or the page) down with it. */
export class ChartBoundary extends Component<{ title?: string; children: ReactNode }, { failed: boolean }> {
  state = { failed: false }
  static getDerivedStateFromError() { return { failed: true } }
  render() {
    return this.state.failed
      ? <figure className="rounded-2xl border border-line bg-surface p-3 text-[12.5px] text-ink-3" data-testid="chart-failed">The chart{this.props.title ? ` “${this.props.title}”` : ''} could not be drawn; its data is in the answer.</figure>
      : this.props.children
  }
}
