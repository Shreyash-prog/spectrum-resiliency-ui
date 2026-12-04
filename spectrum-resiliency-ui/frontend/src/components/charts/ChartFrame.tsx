// ChartFrame: the wrapper every chart in the app sits in. It adds, without touching the chart itself:
//   * Expand: the same mounted chart grows to a full-screen focus layer (FLIP move, instant with reduced motion), with the options that
//     matter while studying a chart: chart type, legend, data labels, zoom, normalise, data table, palette, reset, download
//   * Download: PNG, CSV and a report as HTML / PowerPoint / Excel / PDF / Word (built on the server, streamed, never kept here)
//   * Dashboard feel for Recharts charts: hover fades the other series, the tooltip glides, the focused series glows (see chartFrame.css)
// Charts that want the palette and the focus options read them with useChartFrame().
import { createContext, useCallback, useContext, useEffect, useLayoutEffect, useMemo, useReducer, useRef, useState, type ReactNode } from 'react'
import { Check, ChevronDown, Download, FileText, Loader2, Maximize2, Minimize2, RotateCcw, Table2, Tag, TrendingUp, ZoomIn } from 'lucide-react'
import { toast } from 'sonner'
import { cn, downloadBlob } from '@/lib/utils'
import { PALETTES, seriesColors, useChartPalette, type Palette, type PaletteId } from '@/lib/chartPalettes'
import { csvOf, normaliseSpec, safeName, type ChartSpecOut } from '@/lib/chartSpec'
import { exportCharts, exportOptions, FORMATS, sizeLabel, type ExportFormat, type ExportOptions } from '@/lib/chartExport'
import { dataUrlToBlob, svgToPngBlob } from '@/lib/chartPng'
import type { ChartType } from '@/lib/dashboardStyle'
import { escapeShouldClose, focusReducer, INITIAL, trapTarget, typesFor } from './focusState'
import './chartFrame.css'
import { useMotionOff } from '@/lib/motionPref'

export type ChartCtx = { palette: Palette; paletteId: PaletteId; dark: boolean; colors: string[]; focus: boolean; legend: boolean; labels: boolean; zoom: boolean; normalize: boolean; type: ChartType; reduce: boolean; lite: boolean; resetKey: number; hidden: ReadonlySet<number>; isolate: number | null; toggleSeries: (i: number) => void; isolateSeries: (i: number, n: number) => void }
const Ctx = createContext<ChartCtx | null>(null)
/** The frame's settings (palette colours, focus options) for the chart inside it; null when the chart is not in a frame. */
export const useChartFrame = () => useContext(Ctx)

const html = () => document.documentElement
function useHtmlClass(name: string) {
  const [on, set] = useState(() => typeof document !== 'undefined' && html().classList.contains(name))
  useEffect(() => { const mo = new MutationObserver(() => set(html().classList.contains(name))); mo.observe(html(), { attributes: true, attributeFilter: ['class'] }); return () => mo.disconnect() }, [name])
  return on
}
export const useIsDark = () => useHtmlClass('dark')
const useReduce = useMotionOff

type Spec = ChartSpecOut | null | (() => ChartSpecOut | null)
export type ChartFrameProps = {
  title: string; subtitle?: ReactNode; showTitle?: boolean; children: ReactNode | ((c: ChartCtx) => ReactNode); spec?: Spec
  types?: ChartType[]; canLabels?: boolean; canZoom?: boolean; canNormalize?: boolean; paletteAware?: boolean
  getPng?: () => string | null; note?: ReactNode; className?: string; testId?: string; attrs?: Record<string, string>
  /** Fill the parent's height (a parent that has a fixed height and puts the chart straight inside it). */
  fill?: boolean
  /** The chart is drawn for a dark navy card (light axis text): its focus layer stays dark so the text stays readable in the light theme. */
  darkSurface?: boolean
}
const TYPE_LABEL: Record<ChartType, string> = { auto: 'Original', line: 'Line', area: 'Area', bar: 'Bars', stacked: 'Stacked bars', horizontal: 'Horizontal bars', scatter: 'Scatter' }

/** Everything outside the layer becomes inert, so keyboard and screen readers stay in the chart while it is expanded. */
function inertOutside(el: HTMLElement) {
  const done: HTMLElement[] = []
  for (let n: HTMLElement | null = el; n && n !== document.body; n = n.parentElement) {
    for (const sib of Array.from(n.parentElement?.children || []) as HTMLElement[]) if (sib !== n && !sib.hasAttribute('inert') && sib.tagName !== 'SCRIPT') { sib.setAttribute('inert', ''); done.push(sib) }
  }
  return () => done.forEach((s) => s.removeAttribute('inert'))
}
/** The focus layer lives in the browser's top layer (Popover API), so no transformed or clipped ancestor can trap it; older browsers fall back to position: fixed. */
const TOP_LAYER = typeof HTMLElement !== 'undefined' && 'showPopover' in HTMLElement.prototype
const FOCUSABLE = 'a[href],button:not([disabled]),input:not([disabled]),select:not([disabled]),textarea:not([disabled]),[tabindex]:not([tabindex="-1"])'

export function ChartFrame({ title, subtitle, showTitle, children, spec, types, canLabels, canZoom, canNormalize, paletteAware, getPng, note, className, testId, attrs, fill, darkSurface }: ChartFrameProps) {
  const [s, dispatch] = useReducer(focusReducer, INITIAL)
  const { palette, setPalette } = useChartPalette()
  const dark = useIsDark(), lite = useHtmlClass('motion-lite'), reduce = useReduce()
  const [hidden, setHidden] = useState<ReadonlySet<number>>(new Set())
  const [isolate, setIsolate] = useState<number | null>(null)
  const frame = useRef<HTMLElement>(null), body = useRef<HTMLDivElement>(null), openBtn = useRef<HTMLButtonElement>(null), closeBtn = useRef<HTMLButtonElement>(null)
  const firstRect = useRef<DOMRect | null>(null), slotH = useRef(0), menuOpen = useRef(false), announce = useRef('')
  const [tick, bump] = useReducer((n: number) => n + 1, 0)

  const toggleSeries = useCallback((i: number) => { setHidden((h) => { const n = new Set(h); if (n.has(i)) n.delete(i); else n.add(i); return n }); setIsolate(null) }, [])
  const isolateSeries = useCallback((i: number, n: number) => { setIsolate((cur) => { const next = cur === i ? null : i; setHidden(next == null ? new Set() : new Set(Array.from({ length: n }, (_, k) => k).filter((k) => k !== i))); return next }) }, [])
  const ctx: ChartCtx = useMemo(() => ({ palette, paletteId: palette.id, dark, colors: seriesColors(palette, dark), focus: s.open, legend: s.legend, labels: s.labels, zoom: s.zoom, normalize: s.normalize, type: s.type, reduce, lite, resetKey: s.resetKey, hidden, isolate, toggleSeries, isolateSeries }), [palette, dark, s, reduce, lite, hidden, isolate, toggleSeries, isolateSeries])

  const getSpec = useCallback((): ChartSpecOut | null => { const v = typeof spec === 'function' ? spec() : spec; return v ? (s.normalize ? normaliseSpec(v) : v) : null }, [spec, s.normalize])

  // ---- open and close: the same element moves between its place and the full-screen layer (FLIP)
  const open = () => { firstRect.current = frame.current?.getBoundingClientRect() || null; slotH.current = firstRect.current?.height || 0; announce.current = `Expanded: ${title}`; dispatch({ t: 'open' }) }
  const close = useCallback(() => { firstRect.current = frame.current?.getBoundingClientRect() || null; announce.current = `Closed: ${title}`; dispatch({ t: 'close' }); }, [title])
  const wasOpen = useRef(false)
  useLayoutEffect(() => {
    const el = frame.current
    if (!el || wasOpen.current === s.open) return
    wasOpen.current = s.open
    if (TOP_LAYER) {
      if (s.open) { el.setAttribute('popover', 'manual'); try { (el as HTMLElement & { showPopover: () => void }).showPopover() } catch { /* already shown */ } }
      else { try { (el as HTMLElement & { hidePopover: () => void }).hidePopover() } catch { /* not shown */ } el.removeAttribute('popover') }
    }
    const a = firstRect.current, b = el.getBoundingClientRect()
    if (a && !reduce && !lite && a.width && b.width && el.animate) {
      el.animate([{ transformOrigin: '0 0', transform: `translate(${a.left - b.left}px, ${a.top - b.top}px) scale(${a.width / b.width}, ${a.height / b.height})`, opacity: 0.6 }, { transformOrigin: '0 0', transform: 'none', opacity: 1 }], { duration: 300, easing: 'cubic-bezier(.2,0,0,1)' })
    }
    bump()
  }, [s.open, reduce, lite])
  useEffect(() => {
    const el = frame.current
    if (!s.open || !el) { if (wasOpen.current === false && announce.current.startsWith('Closed')) openBtn.current?.focus({ preventScroll: true }); return }
    const restore = inertOutside(el), prevOverflow = html().style.overflow; html().style.overflow = 'hidden'
    closeBtn.current?.focus({ preventScroll: true })
    const key = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement)?.tagName
      if (escapeShouldClose(e.key, { menuOpen: menuOpen.current, typing: tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' })) { e.preventDefault(); close(); return }
      if (e.key === 'Tab') {
        const list = Array.from(el.querySelectorAll<HTMLElement>(FOCUSABLE)).filter((n) => n.offsetParent !== null), at = list.indexOf(document.activeElement as HTMLElement), to = trapTarget(at, list.length, e.shiftKey)
        if (to != null) { e.preventDefault(); list[to].focus() }
      }
    }
    window.addEventListener('keydown', key)
    return () => { window.removeEventListener('keydown', key); restore(); html().style.overflow = prevOverflow }
  }, [s.open, close])

  // ---- hover: the series under the pointer (or its legend entry) stays bright, the others fade; CSS does the fading
  const hot = useRef<Element | null>(null)
  const layersOf = () => Array.from(frame.current?.querySelectorAll('.recharts-line, .recharts-area, .recharts-bar') || [])
  const setHot = (el: Element | null) => { if (hot.current === el) return; hot.current?.classList.remove('cf-hot'); hot.current = el; el?.classList.add('cf-hot'); if (el) frame.current?.setAttribute('data-hover', '1'); else frame.current?.removeAttribute('data-hover') }
  const onOver = (e: React.PointerEvent) => {
    const t = e.target as Element
    const item = t.closest?.('.recharts-legend-item')
    if (item) { const i = Array.from(item.parentElement?.children || []).filter((c) => !c.hasAttribute('data-off')).indexOf(item); setHot(item.hasAttribute('data-off') ? null : layersOf()[i] || null); return }
    const layer = t.closest?.('.recharts-line, .recharts-area, .recharts-bar')
    setHot(layer && layersOf().length > 1 ? layer : null)
  }

  // ---- download
  const [menu, setMenu] = useState(false), [busy, setBusy] = useState<string | null>(null), [opts, setOpts] = useState<ExportOptions | null>(null), [optErr, setOptErr] = useState('')
  useEffect(() => { menuOpen.current = menu }, [menu])
  useEffect(() => { if (menu && !opts) exportOptions().then(setOpts).catch((e: Error) => setOptErr(e.message)) }, [menu, opts])
  useEffect(() => {
    if (!menu) return
    const away = (e: PointerEvent) => { if (!(e.target as Element)?.closest?.('.cf-menu-wrap')) setMenu(false) }
    const esc = (e: KeyboardEvent) => { if (e.key === 'Escape') { setMenu(false); e.stopPropagation() } }
    window.addEventListener('pointerdown', away); window.addEventListener('keydown', esc, true)
    return () => { window.removeEventListener('pointerdown', away); window.removeEventListener('keydown', esc, true) }
  }, [menu])
  const bg = () => (dark ? '#262A40' : '#FFFFFF')
  const png = async () => {
    const url = getPng?.(); let blob: Blob
    if (url) blob = dataUrlToBlob(url)
    else { const svg = body.current?.querySelector<SVGSVGElement>('svg.recharts-surface'); if (!svg) throw new Error('This chart cannot be saved as a picture; use CSV or a report.'); blob = await svgToPngBlob(svg, bg()) }
    downloadBlob(`${safeName(title)}.png`, blob); toast.success(`Saved ${safeName(title)}.png (${sizeLabel(blob.size)})`)
  }
  const csv = () => { const sp = getSpec(); if (!sp) throw new Error('No data is available to export for this chart.'); const b = new Blob([csvOf(sp)], { type: 'text/csv' }); downloadBlob(`${safeName(title)}.csv`, b); toast.success(`Saved ${safeName(title)}.csv (${sizeLabel(b.size)})`) }
  const report = async (f: ExportFormat) => { const sp = getSpec(); if (!sp) throw new Error('No data is available to export for this chart.'); const r = await exportCharts(f, [sp], { title, palette: palette.id, dark }); downloadBlob(r.filename, r.blob); toast.success(`Saved ${r.filename} (${sizeLabel(r.blob.size)})`) }
  const run = async (id: string, f: () => Promise<void> | void) => { setBusy(id); try { await f() } catch (e) { toast.error((e as Error).message || 'The download failed') } finally { setBusy(null); setMenu(false) } }
  const hasSpec = !!getSpec() || typeof spec === 'function'

  const dl = (
    <div className="cf-menu-wrap relative">
      <button type="button" className="cf-btn" aria-haspopup="menu" aria-expanded={menu} aria-label={`Download ${title}`} title="Download" onClick={() => setMenu((m) => !m)} data-testid="chart-download">
        {busy ? <Loader2 className="h-4 w-4 animate-spin" aria-hidden /> : <Download className="h-4 w-4" aria-hidden />}{s.open && <span className="cf-btn-t">Download</span>}{s.open && <ChevronDown className="h-3.5 w-3.5 opacity-60" aria-hidden />}
      </button>
      {menu && (
        <div role="menu" aria-label="Download options" className="cf-menu">
          <button role="menuitem" className="cf-item" onClick={() => run('png', png)}><FileText className="h-4 w-4" aria-hidden /><span><b>Picture (PNG)</b><i>Just this chart, sized for slides</i></span></button>
          <button role="menuitem" className="cf-item" disabled={!hasSpec} onClick={() => run('csv', csv)}><Table2 className="h-4 w-4" aria-hidden /><span><b>Data (CSV)</b><i>The numbers behind the chart</i></span></button>
          <div className="cf-sep" role="separator">Report as</div>
          {opts && !opts.available && <p className="cf-note">Report downloads are not available on this server yet. PNG and CSV still work.</p>}
          {optErr && <p className="cf-note">Could not check the report formats: {optErr}</p>}
          {!opts && !optErr && <p className="cf-note"><Loader2 className="mr-1 inline h-3.5 w-3.5 animate-spin" aria-hidden />Checking formats…</p>}
          {FORMATS.map((f) => (
            <button key={f.id} role="menuitem" className="cf-item" disabled={!hasSpec || !opts?.available || !opts.formats.includes(f.id) || !!busy} onClick={() => run(f.id, () => report(f.id))}>
              {busy === f.id ? <Loader2 className="h-4 w-4 animate-spin" aria-hidden /> : <FileText className="h-4 w-4" aria-hidden />}<span><b>{f.label}</b><i>{f.hint}</i></span>
            </button>))}
        </div>)}
    </div>)

  const offered = typesFor(types, s.open)
  const sp = s.open && s.table ? getSpec() : null
  const toggle = (k: 'legend' | 'labels' | 'zoom' | 'normalize' | 'table', label: string, icon: ReactNode, on: boolean) => (
    <button type="button" className="cf-btn" aria-pressed={on} onClick={() => dispatch({ t: 'toggle', k })} data-testid={`chart-${k}`}>{icon}<span className="cf-btn-t">{label}</span></button>)
  const bodyContent = typeof children === 'function' ? children(ctx) : children

  return (
    <div className={cn('cf-slot', fill && 'cf-fill')} style={s.open ? { height: slotH.current } : undefined}>
      {s.open && !TOP_LAYER && <div className="cf-scrim" onClick={close} aria-hidden />}
      <figure ref={frame} className={cn('cf', s.open ? cn('cf-focus', darkSurface && 'cf-dark') : className, !s.open && !reduce && !lite && 'cf-live')} data-testid={testId || 'chart-frame'} data-legend={s.legend ? 'on' : 'off'} data-labels={s.labels ? 'on' : 'off'}
        onPointerOver={onOver} onPointerLeave={() => setHot(null)} onClick={(e) => { if (!s.open) return; const r = e.currentTarget.getBoundingClientRect(); if (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom) close() }} role={s.open ? 'dialog' : undefined} aria-modal={s.open || undefined} aria-label={s.open ? `${title}, expanded` : undefined} {...attrs}>
        <header className="cf-head">
          {(showTitle || s.open) && <div className="cf-title"><span className="cf-title-t">{title}</span>{subtitle && <span className="cf-sub">{subtitle}</span>}</div>}
          <div className={cn('cf-tools', !(showTitle || s.open) && 'cf-float')}>
            {!s.open && dl}
            {!s.open
              ? <button ref={openBtn} type="button" className="cf-btn" aria-pressed={false} aria-label={`Expand ${title}`} title="Expand to full screen" onClick={open} data-testid="chart-expand"><Maximize2 className="h-4 w-4" aria-hidden /></button>
              : <button ref={closeBtn} type="button" className="cf-btn cf-close" aria-pressed aria-label={`Back from ${title}`} title="Back (Esc)" onClick={close} data-testid="chart-close"><Minimize2 className="h-4 w-4" aria-hidden /><span className="cf-btn-t">Back</span></button>}
          </div>
        </header>
        {s.open && (
          <div className="cf-bar" role="toolbar" aria-label="Chart options" data-testid="chart-toolbar">
            {offered.length > 1 && (
              <div role="group" aria-label="Chart type" className="cf-seg">
                {offered.map((t) => <button key={t} type="button" aria-pressed={s.type === t} onClick={() => dispatch({ t: 'type', v: t })} className="cf-seg-b">{TYPE_LABEL[t]}</button>)}
              </div>)}
            {toggle('legend', 'Legend', <Check className="h-4 w-4" aria-hidden />, s.legend)}
            {canLabels && toggle('labels', 'Data labels', <Tag className="h-4 w-4" aria-hidden />, s.labels)}
            {canZoom && toggle('zoom', 'Zoom', <ZoomIn className="h-4 w-4" aria-hidden />, s.zoom)}
            {canNormalize && toggle('normalize', 'Compare (index 100)', <TrendingUp className="h-4 w-4" aria-hidden />, s.normalize)}
            {toggle('table', 'Data table', <Table2 className="h-4 w-4" aria-hidden />, s.table)}
            {paletteAware && (
              <label className="cf-pal"><span className="cf-btn-t">Palette</span>
                <span className="cf-sw" aria-hidden>{seriesColors(palette, dark).slice(0, 5).map((c) => <i key={c} style={{ background: c }} />)}</span>
                <select aria-label="Colour palette" value={palette.id} onChange={(e) => setPalette(e.target.value as PaletteId)} data-testid="chart-palette">
                  {PALETTES.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
                </select>
              </label>)}
            <button type="button" className="cf-btn" onClick={() => dispatch({ t: 'reset' })} data-testid="chart-reset"><RotateCcw className="h-4 w-4" aria-hidden /><span className="cf-btn-t">Reset view</span></button>
            {dl}
          </div>)}
        <Ctx.Provider value={ctx}>
          <div ref={body} className="cf-body" key={s.resetKey} data-tick={tick}>{bodyContent}</div>
        </Ctx.Provider>
        {sp && (
          <div className="cf-table" data-testid="chart-table" role="region" aria-label="Chart data" tabIndex={0}>
            <table><thead><tr><th scope="col">{sp.kind === 'heatmap' ? '' : sp.x_label || 'x'}</th>{(sp.kind === 'heatmap' ? sp.x : sp.series.map((x) => x.name)).map((h) => <th key={h} scope="col">{h}</th>)}</tr></thead>
              <tbody>{sp.kind === 'heatmap' ? (sp.matrix || []).map((r, i) => <tr key={i}><th scope="row">{sp.y_labels?.[i]}</th>{r.map((v, j) => <td key={j}>{v ?? ''}</td>)}</tr>) : sp.x.map((x, i) => <tr key={i}><th scope="row">{x}</th>{sp.series.map((z, j) => <td key={j}>{z.data[i] ?? ''}</td>)}</tr>)}</tbody></table>
          </div>)}
        {note && <p className="cf-note-line">{note}</p>}
        <span className="sr-only" role="status" aria-live="polite">{announce.current}</span>
      </figure>
    </div>
  )
}
