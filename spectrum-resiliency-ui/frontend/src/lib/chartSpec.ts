// The plain-data chart shape the agent emits and the backend exports (HTML, PowerPoint, Excel, PDF, Word) read, and the adapters that
// turn what a chart is drawn from (ECharts options, table rows) into it.

import { csvRows } from './csv'
export type ChartSpecOut = {
  kind: string; title: string; x: string[]; series: { name: string; data: (number | null)[]; line?: boolean }[]
  stacked?: boolean; unit?: string | null; x_label?: string | null; y_label?: string | null; note?: string | null
  y_labels?: string[]; matrix?: (number | null)[][]
}
type Any = any // eslint-disable-line @typescript-eslint/no-explicit-any

const num = (v: unknown): number | null => { const n = typeof v === 'number' ? v : Number(v); return v == null || v === '' || !Number.isFinite(n) ? null : n }
/** The y value of one point: 12, {value: 12} or [x, 12]. */
const yOf = (p: Any): number | null => (Array.isArray(p) ? num(p[p.length - 1]) : p && typeof p === 'object' && 'value' in p ? yOf(p.value) : num(p))
const first = <T,>(v: T | T[] | undefined): T | undefined => (Array.isArray(v) ? v[0] : v)

/** An ECharts option -> a spec; null for the kinds a spec cannot hold (treemap, sankey, funnel, gauge, ...). */
export function specFromEchartsOption(opt: Any, title: string): ChartSpecOut | null {
  const series: Any[] = (Array.isArray(opt?.series) ? opt.series : opt?.series ? [opt.series] : []).filter((s: Any) => s && s.type)
  if (!series.length) return null
  const types = new Set(series.map((s) => s.type))
  const base = { title, unit: null as string | null, note: null as string | null }
  if (types.has('pie')) {
    const s = series.find((x) => x.type === 'pie'), d: Any[] = s.data || []
    return { ...base, kind: Array.isArray(s.radius) ? 'doughnut' : 'pie', x: d.map((p) => String(p?.name ?? '')), series: [{ name: String(s.name || title), data: d.map((p) => num(p?.value)) }] }
  }
  if (types.has('heatmap')) {
    const s = series.find((x) => x.type === 'heatmap'), xs: string[] = (first(opt.xAxis)?.data || []).map(String), ys: string[] = (first(opt.yAxis)?.data || []).map(String)
    const m: (number | null)[][] = ys.map(() => xs.map(() => null)); for (const p of s.data || []) { const [xi, yi, v] = Array.isArray(p) ? p : p?.value || []; if (m[yi]) m[yi][xi] = num(v) }
    return { ...base, kind: 'heatmap', x: xs, y_labels: ys, matrix: m, series: [] }
  }
  const supported = ['line', 'bar', 'scatter', 'effectScatter']
  if (!series.every((s) => supported.includes(s.type))) return null
  const real = series.filter((s) => s.type !== 'effectScatter')
  const xa = first(opt.xAxis), ya = first(opt.yAxis), horizontal = ya?.type === 'category' && xa?.type !== 'category'
  const cats = (horizontal ? ya : xa)?.data
  if (real.every((s) => s.type === 'scatter')) {
    const pts: Any[] = real[0].data || []
    return { ...base, kind: 'scatter', x: pts.map((p) => String(Array.isArray(p) ? p[0] : p?.value?.[0] ?? '')), series: [{ name: String(real[0].name || title), data: pts.map(yOf) }], x_label: xa?.name || null, y_label: ya?.name || null }
  }
  const x = Array.isArray(cats) ? cats.map(String) : (real[0].data || []).map((p: Any, i: number) => String(Array.isArray(p) ? p[0] : i))
  const allBar = real.every((s) => s.type === 'bar'), allLine = real.every((s) => s.type === 'line'), stacked = real.some((s) => s.stack)
  const area = allLine && real.some((s) => s.areaStyle)
  const kind = allBar ? (horizontal ? 'horizontal_bar' : stacked ? 'stacked_bar' : 'bar') : allLine ? (area ? 'area' : 'line') : 'mixed'
  return { ...base, kind, stacked: stacked || undefined, x, x_label: (horizontal ? ya : xa)?.name || null, y_label: (horizontal ? xa : ya)?.name || null,
    series: real.map((s, i) => ({ name: String(s.name ?? `Series ${i + 1}`), data: (s.data || []).map(yOf), ...(kind === 'mixed' && s.type === 'line' ? { line: true } : {}) })) }
}

/** Table rows (what a Recharts chart is drawn from) -> a spec. */
export function specFromRows(title: string, rows: Record<string, unknown>[], xKey: string, series: { key: string; name: string; line?: boolean }[], kind = 'line', extra: Partial<ChartSpecOut> = {}): ChartSpecOut {
  return { title, kind, x: rows.map((r) => String(r[xKey] ?? '')), series: series.map((s) => ({ name: s.name, data: rows.map((r) => num(r[s.key])), ...(s.line ? { line: true } : {}) })), ...extra }
}

export function csvOf(spec: ChartSpecOut): string {
  const head = spec.kind === 'heatmap' ? ['', ...spec.x] : ['x', ...spec.series.map((s) => s.name)]
  const rows = spec.kind === 'heatmap' ? (spec.matrix || []).map((r, i) => [spec.y_labels?.[i] ?? i, ...r.map((v) => v ?? '')]) : spec.x.map((x, i) => [x, ...spec.series.map((s) => s.data[i] ?? '')])
  // every cell is quoted; text a spreadsheet could run as a formula gets a leading apostrophe (lib/csv.ts), real numbers stay numbers
  return csvRows([head, ...rows], true)
}

/** Index every series to 100 at its first value, so series of different sizes can be compared by shape. */
export function normaliseSpec(spec: ChartSpecOut): ChartSpecOut {
  return { ...spec, unit: '%', series: spec.series.map((s) => { const b = s.data.find((v) => v != null && v !== 0); return { ...s, data: s.data.map((v) => (v == null || !b ? v : Math.round((v / b) * 1000) / 10)) } }) }
}
export const safeName = (t: string) => (t || 'chart').replace(/[^\w-]+/g, '_').replace(/^_+|_+$/g, '').slice(0, 60) || 'chart'
