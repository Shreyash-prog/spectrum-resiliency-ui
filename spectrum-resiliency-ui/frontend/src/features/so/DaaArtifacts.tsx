// What the Data Analysis Agent engine puts in a chat besides text: its charts (drawn with the DAA's own ECharts renderer, so all
// 19 chart types look as they did in the DAA), Mermaid diagrams, HTML visuals and dashboards in a sandboxed frame, and dataset cards.
import { useEffect, useRef, useState } from 'react'
import { Database, Download, ExternalLink, Maximize2, X } from 'lucide-react'
import { api } from '@/lib/api'
import { ChartFrame, type ChartCtx } from '@/components/charts/ChartFrame'
import { specFromEchartsOption } from '@/lib/chartSpec'
import { withDashboardStyle, type ChartType } from '@/lib/dashboardStyle'

declare global { interface Window { echarts?: { init: (el: HTMLElement, theme: unknown, o: unknown) => EChartsInst }; daaChartOption?: (spec: unknown) => Record<string, unknown>; daaChartTheme?: string; mermaid?: MermaidApi } }
type EChartsInst = { setOption: (o: unknown, notMerge?: boolean) => void; resize: () => void; dispose: () => void; getDataURL: (o: unknown) => string }
type MermaidApi = { initialize: (o: unknown) => void; render: (id: string, code: string) => Promise<{ svg: string }> }

const loaded: Record<string, Promise<void>> = {}
function script(src: string): Promise<void> {
  loaded[src] ||= new Promise((resolve, reject) => {
    const s = document.createElement('script'); s.src = src; s.async = true
    s.onload = () => resolve(); s.onerror = () => { delete loaded[src]; reject(new Error(`Could not load ${src}`)) }
    document.head.appendChild(s)
  })
  return loaded[src]
}
const isDark = () => document.documentElement.classList.contains('dark')
export const loadCharts = () => script('/daa-static/vendor/echarts.min.js').then(() => script('/daa-static/echarts-spec.js'))

export type DaaChartSpec = Record<string, unknown> & { type: string; title?: string; note?: string; style?: string[]; layout?: { height?: number; aspect?: number } }
export const isDaaChart = (s: unknown): s is DaaChartSpec => !!s && typeof s === 'object' && typeof (s as DaaChartSpec).type === 'string' && (s as { engine?: string }).engine === 'daa'

function option(spec: DaaChartSpec) {
  const opt = (window.daaChartOption as (s: unknown) => Record<string, unknown>)(spec) as Record<string, any> // eslint-disable-line @typescript-eslint/no-explicit-any
  const shift = opt.title ? 26 : 0                       // the caption shows the title; the DAA UI made the same room
  opt.title = undefined; opt.toolbox = undefined
  if (shift) {
    if (opt.grid && typeof opt.grid.top === 'number') opt.grid.top -= shift
    if (opt.legend && typeof opt.legend.top === 'number') opt.legend.top -= shift
    ;(Array.isArray(opt.series) ? opt.series : []).forEach((sr: any) => { if (typeof sr.top === 'number' && ['treemap', 'sankey', 'funnel'].includes(sr.type)) sr.top -= shift }) // eslint-disable-line @typescript-eslint/no-explicit-any
  }
  return opt
}

/** The ECharts canvas for one DAA chart: built once per mount, restyled (palette, type, labels, zoom, compare) whenever the frame's settings change. */
function EChart({ spec, ctx, height, inst, last }: { spec: DaaChartSpec; ctx: ChartCtx; height: number; inst: React.MutableRefObject<EChartsInst | null>; last: React.MutableRefObject<Record<string, unknown> | null> }) {
  const box = useRef<HTMLDivElement>(null)
  const [err, setErr] = useState('')
  const [ready, setReady] = useState(false)
  useEffect(() => {
    let dead = false
    loadCharts().then(() => {
      if (dead || !box.current || !window.echarts) return
      inst.current?.dispose()
      inst.current = window.echarts.init(box.current, null, { renderer: 'canvas' })
      const ro = new ResizeObserver(() => inst.current?.resize()); ro.observe(box.current)
      ;(inst.current as unknown as { __ro: ResizeObserver }).__ro = ro
      setReady(true)
    }).catch((e: Error) => setErr(e.message))
    return () => { dead = true; const c = inst.current as (EChartsInst & { __ro?: ResizeObserver }) | null; c?.__ro?.disconnect(); c?.dispose(); inst.current = null; setReady(false) }
  }, [inst])
  useEffect(() => {
    const c = inst.current
    if (!ready || !c) return
    try {
      window.daaChartTheme = ctx.dark ? 'dark' : 'light'
      const styled = withDashboardStyle(option(spec), { palette: ctx.palette, dark: ctx.dark, reduce: ctx.reduce, lite: ctx.lite, legend: ctx.legend, labels: ctx.labels || undefined, zoom: ctx.zoom, normalize: ctx.normalize, type: ctx.type, focus: ctx.focus })
      last.current = styled
      c.setOption(styled, true); setErr('')
    } catch (e) { setErr(`Could not draw this chart: ${(e as Error).message}`) }
  }, [ready, spec, ctx.palette, ctx.dark, ctx.reduce, ctx.lite, ctx.legend, ctx.labels, ctx.zoom, ctx.normalize, ctx.type, ctx.focus, inst, last])
  return err ? <p className="text-[12.5px] text-ink-3">{err} The data is in the answer.</p> : <div ref={box} style={{ height, width: '100%' }} />
}

export function DaaChart({ spec }: { spec: DaaChartSpec }) {
  const inst = useRef<EChartsInst | null>(null)
  const last = useRef<Record<string, unknown> | null>(null)
  const h = Math.max(240, Math.min(720, Number(spec.layout?.height) || 340))
  const title = spec.title || 'Chart'
  const types: ChartType[] = ['line', 'area', 'bar', 'stacked', 'horizontal']
  return (
    <ChartFrame title={title} showTitle paletteAware canLabels canZoom canNormalize types={types} testId="daa-chart" attrs={{ 'data-type': spec.type }} note={spec.note ? String(spec.note) : undefined}
      className="rounded-2xl border border-line bg-surface p-3" spec={() => specFromEchartsOption(last.current, title)}
      getPng={() => inst.current?.getDataURL({ type: 'png', pixelRatio: 2, backgroundColor: isDark() ? '#262A40' : '#FFFFFF' }) || null}>
      {(ctx) => <EChart spec={spec} ctx={ctx} height={h} inst={inst} last={last} />}
    </ChartFrame>
  )
}

let mermaidReady: Promise<MermaidApi> | null = null
function loadMermaid(): Promise<MermaidApi> {
  mermaidReady ||= script('/daa-static/vendor/mermaid.min.js').then(() => {
    const m = window.mermaid as MermaidApi
    const dark = isDark()
    const tok = (n: string) => `rgb(${getComputedStyle(document.documentElement).getPropertyValue('--' + n).trim().replace(/ /g, ',')})`   // the active palette
    m.initialize({ startOnLoad: false, securityLevel: 'strict', theme: 'base', fontFamily: 'Inter, system-ui, sans-serif',
      themeVariables: { darkMode: dark, background: tok('surface'), primaryColor: tok('sunken'), primaryBorderColor: tok('brand-500'), primaryTextColor: tok('ink'), lineColor: tok('ink-3'), textColor: tok('ink'), fontSize: '13px' } })
    return m
  })
  return mermaidReady
}
let seq = 0

export function DaaDiagram({ diagram }: { diagram: { code: string; title?: string } }) {
  const box = useRef<HTMLDivElement>(null)
  const [err, setErr] = useState('')
  useEffect(() => {
    let dead = false
    loadMermaid().then((m) => m.render(`daa-dg-${++seq}`, diagram.code)).then(({ svg }) => { if (!dead && box.current) box.current.innerHTML = svg })
      .catch((e: Error) => setErr(String(e.message || e).slice(0, 200)))
    return () => { dead = true }
  }, [diagram.code])
  return (
    <figure className="rounded-2xl border border-line bg-surface p-3" data-testid="daa-diagram">
      {diagram.title && <figcaption className="mb-1.5 text-[13px] font-semibold text-ink">{diagram.title}</figcaption>}
      {err ? <><p className="text-[12.5px] text-ink-3">Could not draw the diagram ({err}). Its source:</p><pre className="mt-1 overflow-x-auto rounded bg-sunken p-2 font-mono text-[11px]">{diagram.code}</pre></>
        : <div ref={box} className="overflow-x-auto" />}
    </figure>
  )
}

export type DaaVisual = { kind: string; title: string; height: number; file_id: number; preview_url: string; download_url: string; route?: string; template?: string; version?: number }

export function DaaVisualFrame({ v }: { v: DaaVisual }) {
  const [url, setUrl] = useState('')
  const [err, setErr] = useState('')
  const [big, setBig] = useState(false)
  useEffect(() => {
    let dead = false
    api<{ url: string }>(v.preview_url.replace(/^\/api\/v1/, '')).then((r) => { if (!dead) setUrl(r.url) }).catch((e: Error) => setErr(e.message))
    return () => { dead = true }
  }, [v.preview_url])
  const frame = (h: number) => url
    ? <iframe title={v.title} src={url} sandbox="allow-scripts" className="w-full rounded-lg border border-line bg-white" style={{ height: h }} data-testid="daa-visual-frame" />
    : <div className="grid place-items-center text-[12.5px] text-ink-3" style={{ height: Math.min(h, 160) }}>{err || 'Loading…'}</div>
  const tools = (
    <div className="flex items-center gap-1">
      {url && <a href={url} target="_blank" rel="noreferrer" aria-label="Open in a new tab" title="Open in a new tab" className="rounded-full p-1.5 text-ink-3 hover:bg-hover hover:text-ink"><ExternalLink className="h-3.5 w-3.5" /></a>}
      <a href={v.download_url} aria-label="Download" title="Download" className="rounded-full p-1.5 text-ink-3 hover:bg-hover hover:text-ink" download><Download className="h-3.5 w-3.5" /></a>
      <button type="button" aria-label={big ? 'Close' : 'Expand'} title={big ? 'Close' : 'Expand'} onClick={() => setBig(!big)} className="rounded-full p-1.5 text-ink-3 hover:bg-hover hover:text-ink cursor-pointer">{big ? <X className="h-3.5 w-3.5" /> : <Maximize2 className="h-3.5 w-3.5" />}</button>
    </div>)
  return (
    <figure className="rounded-2xl border border-line bg-surface p-3" data-testid="daa-visual" data-kind={v.kind}>
      <figcaption className="mb-1.5 flex items-center gap-2"><span className="min-w-0 flex-1 truncate text-[13px] font-semibold text-ink">{v.title}</span>
        <span className="rounded-full bg-sunken px-2 py-0.5 text-[11px] text-ink-3">{v.kind === 'dashboard' ? 'Dashboard' : 'Visual'}{v.version ? ` v${v.version}` : ''}</span>{tools}</figcaption>
      {frame(Math.min(Math.max(v.height || 480, 240), 760))}
      {big && (
        <div className="fixed inset-0 z-[80] grid place-items-center bg-[rgb(30_32_48/.55)] p-4 backdrop-blur-sm" role="dialog" aria-modal="true" aria-label={v.title} onClick={(e) => { if (e.target === e.currentTarget) setBig(false) }}>
          <div className="w-full max-w-6xl rounded-3xl border border-line bg-surface p-4 shadow-2xl">
            <div className="mb-2 flex items-center gap-2"><span className="flex-1 text-[15px] font-semibold text-ink">{v.title}</span>{tools}</div>
            {frame(Math.round(window.innerHeight * 0.78))}
          </div>
        </div>)}
    </figure>
  )
}

export type DaaDataset = { name: string; kind?: string; row_count?: number; columns?: string[]; sample?: unknown[][]; purpose?: string; truncated?: boolean; sql?: string }

export function DatasetCard({ d }: { d: DaaDataset }) {
  const [open, setOpen] = useState(false)
  return (
    <div className="rounded-md border border-line/80 text-[12px]" data-testid="daa-dataset">
      <button onClick={() => setOpen(!open)} aria-expanded={open} className="flex w-full items-center gap-2 px-2.5 py-1.5 text-left cursor-pointer">
        <Database className="h-3.5 w-3.5 text-ink-3" />
        <span className="rounded-full bg-sunken px-2 py-0.5 text-[11px] text-ink-2">{d.kind === 'analyze' ? 'Analysed' : d.kind === 'document' ? 'Loaded' : 'Extracted'}</span>
        <span className="font-mono text-[11.5px] text-ink-2">{d.name}</span><span className="truncate text-ink-3">{d.purpose}</span>
        <span className="ml-auto shrink-0 font-mono text-[11px] text-ink-3">{(d.row_count ?? 0).toLocaleString()} rows × {d.columns?.length ?? 0} cols{d.truncated ? ' · cut off' : ''}</span>
      </button>
      {open && <div className="border-t border-line p-2">
        {d.sql && <pre className="mb-2 overflow-x-auto rounded bg-sunken p-2 font-mono text-[11px] leading-snug">{d.sql}</pre>}
        {d.columns && d.sample && <div className="overflow-x-auto"><table data-plain className="w-full text-[11.5px]"><thead><tr>{d.columns.map((c) => <th key={c} className="px-2 py-1 text-left font-semibold text-ink-3">{c}</th>)}</tr></thead>
          <tbody>{d.sample.slice(0, 8).map((r, i) => <tr key={i} className="border-t border-line/70">{r.map((v, j) => <td key={j} className="whitespace-nowrap px-2 py-1 tabular">{v == null ? '' : String(v)}</td>)}</tr>)}</tbody></table></div>}
      </div>}
    </div>
  )
}

