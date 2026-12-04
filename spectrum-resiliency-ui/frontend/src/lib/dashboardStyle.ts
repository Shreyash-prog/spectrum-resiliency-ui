// withDashboardStyle: one place that gives every ECharts chart the dashboard look: colours from the active palette, gradient areas and
// bars with rounded caps, a staggered entrance (400 ms + at most 100 ms of stagger), smooth value transitions, hover that fades the
// other series to 35 %, a tooltip that glides, a dashed crosshair, and one slow ripple on the latest point. No animation at all under
// prefers-reduced-motion or the html.motion-lite mode.
import { seriesColors, mix, type Palette } from './chartPalettes'

type Any = any // eslint-disable-line @typescript-eslint/no-explicit-any
export type ChartType = 'auto' | 'line' | 'area' | 'bar' | 'stacked' | 'horizontal' | 'scatter'
export type StyleCtx = { palette: Palette; dark: boolean; reduce?: boolean; lite?: boolean; legend?: boolean; labels?: boolean; zoom?: boolean; normalize?: boolean; type?: ChartType; focus?: boolean }

export const ENTRANCE_MS = 400
export const STAGGER_MS = (i: number) => Math.min(i * 12, 100)

/** Copies plain objects and arrays, keeps functions and other values by reference (an ECharts option can hold formatters). */
export function clone<T>(v: T): T {
  if (Array.isArray(v)) return v.map(clone) as unknown as T
  if (v && typeof v === 'object' && Object.getPrototypeOf(v) === Object.prototype) return Object.fromEntries(Object.entries(v as object).map(([k, x]) => [k, clone(x)])) as T
  return v
}
const arr = (v: Any) => (Array.isArray(v) ? v : v ? [v] : [])
const grad = (top: string, bottom: string) => ({ type: 'linear', x: 0, y: 0, x2: 0, y2: 1, colorStops: [{ offset: 0, color: top }, { offset: 1, color: bottom }] })
const gradX = (left: string, right: string) => ({ type: 'linear', x: 0, y: 0, x2: 1, y2: 0, colorStops: [{ offset: 0, color: left }, { offset: 1, color: right }] })
const alpha = (hex: string, a: number) => { const h = hex.replace('#', ''); return `rgba(${parseInt(h.slice(0, 2), 16)},${parseInt(h.slice(2, 4), 16)},${parseInt(h.slice(4, 6), 16)},${a})` }

const isCartesian = (o: Any) => !!(o.xAxis && o.yAxis) && arr(o.series).every((s: Any) => ['line', 'bar', 'scatter', 'effectScatter'].includes(s.type))
const yVal = (p: Any): number | null => (Array.isArray(p) ? yVal(p[p.length - 1]) : p && typeof p === 'object' && 'value' in p ? yVal(p.value) : typeof p === 'number' && Number.isFinite(p) ? p : null)
const setY = (p: Any, v: number | null): Any => (Array.isArray(p) ? [...p.slice(0, -1), v] : p && typeof p === 'object' && 'value' in p ? { ...p, value: setY(p.value, v) } : v)

function normalise(o: Any) {
  for (const s of arr(o.series)) {
    if (!Array.isArray(s.data) || !['line', 'bar'].includes(s.type)) continue
    const base = s.data.map(yVal).find((v: number | null) => v != null && v !== 0)
    if (!base) continue
    s.data = s.data.map((p: Any) => { const v = yVal(p); return v == null ? p : setY(p, Math.round((v / base) * 1000) / 10) })
  }
}

/** Switch a cartesian chart between line, area, bars, stacked bars, horizontal bars and scatter. Charts that are not cartesian stay as they are. */
function switchType(o: Any, type: ChartType) {
  if (type === 'auto' || !isCartesian(o)) return
  const swap = () => { const x = o.xAxis; o.xAxis = o.yAxis; o.yAxis = x }
  const horizontalNow = arr(o.yAxis)[0]?.type === 'category' && arr(o.xAxis)[0]?.type !== 'category'
  if (type === 'horizontal' && !horizontalNow) swap()
  if (type !== 'horizontal' && horizontalNow) swap()
  for (const s of arr(o.series)) {
    if (s.type === 'effectScatter') continue
    if (type === 'line' || type === 'area') { s.type = 'line'; s.stack = undefined; s.areaStyle = type === 'area' ? s.areaStyle || {} : undefined }
    else if (type === 'bar' || type === 'horizontal') { s.type = 'bar'; s.stack = undefined; s.areaStyle = undefined }
    else if (type === 'stacked') { s.type = 'bar'; s.stack = 'total'; s.areaStyle = undefined }
    else if (type === 'scatter') { s.type = 'scatter'; s.stack = undefined; s.areaStyle = undefined }
  }
}

export function withDashboardStyle(input: Any, ctx: StyleCtx): Any {
  const o: Any = clone(input || {})
  const colors = seriesColors(ctx.palette, ctx.dark)
  const still = !!(ctx.reduce || ctx.lite)
  const txt = ctx.dark ? '#E6EBF7' : '#1B2438', sub = ctx.dark ? '#A9B3CC' : '#5A667F', grid = ctx.dark ? 'rgba(180,195,230,.14)' : 'rgba(40,60,100,.12)'
  const surface = ctx.dark ? '#262A40' : '#FFFFFF'

  if (ctx.normalize) normalise(o)
  if (ctx.type && ctx.type !== 'auto') switchType(o, ctx.type)

  o.color = colors
  o.backgroundColor = 'transparent'
  o.textStyle = { ...(o.textStyle || {}), color: txt, fontFamily: 'inherit' }
  o.animation = !still
  if (!still) {
    o.animationDuration = ENTRANCE_MS; o.animationEasing = 'cubicOut'
    o.animationDelay = (i: number) => STAGGER_MS(i)
    o.animationDurationUpdate = 350; o.animationEasingUpdate = 'cubicInOut'
  }
  o.grid = { containLabel: true, left: 8, right: 14, top: ctx.legend === false ? 12 : 36, bottom: ctx.zoom ? 44 : 6, ...(o.grid || {}) }
  for (const k of ['xAxis', 'yAxis'] as const) {
    if (!o[k]) continue
    o[k] = arr(o[k]).map((a: Any) => ({ ...a, axisLine: { ...(a.axisLine || {}), lineStyle: { color: grid } }, axisLabel: { ...(a.axisLabel || {}), color: sub, hideOverlap: true }, splitLine: { ...(a.splitLine || {}), lineStyle: { color: grid, type: 'dashed' } }, axisTick: { show: false }, nameTextStyle: { color: sub } }))
    if (o[k].length === 1) o[k] = o[k][0]
  }

  // legend: on by default when the chart has more than one series; hover on a legend item highlights that series (ECharts legendHoverLink)
  const series: Any[] = arr(o.series)
  const named = series.filter((s) => s.name)
  if (ctx.legend === false) o.legend = undefined
  else if (o.legend || named.length > 1) o.legend = { type: 'scroll', top: 0, icon: 'roundRect', itemWidth: 14, itemHeight: 8, itemGap: 16, textStyle: { color: txt }, pageIconColor: txt, ...(o.legend || {}) }

  o.tooltip = { ...(o.tooltip || {}), confine: true, transitionDuration: still ? 0 : 0.14, backgroundColor: surface, borderColor: grid, borderWidth: 1, padding: [8, 12],
    textStyle: { color: txt, fontSize: 12.5 }, extraCssText: 'border-radius:14px;box-shadow:0 18px 40px -18px rgba(0,0,0,.45);font-variant-numeric:tabular-nums;',
    axisPointer: { ...(o.tooltip?.axisPointer || {}), type: o.tooltip?.axisPointer?.type || 'line', animation: !still, lineStyle: { color: sub, type: 'dashed', width: 1 }, crossStyle: { color: sub } } }
  if (!o.tooltip.trigger && isCartesian(o)) o.tooltip.trigger = 'axis'

  const horizontal = arr(o.yAxis)[0]?.type === 'category' && arr(o.xAxis)[0]?.type !== 'category'
  const blur = { itemStyle: { opacity: 0.35 }, lineStyle: { opacity: 0.35 }, areaStyle: { opacity: 0.15 }, label: { opacity: 0.35 } }
  series.forEach((s, i) => {
    const c = colors[i % colors.length]
    s.emphasis = { focus: 'series', scale: s.type !== 'bar', ...(s.emphasis || {}) }
    s.blur = { ...blur, ...(s.blur || {}) }
    if (s.type === 'line') {
      s.smooth = s.smooth ?? true; s.showSymbol = s.showSymbol ?? ((s.data || []).length < 25)
      s.symbol = ctx.palette.dashes ? ['circle', 'rect', 'triangle', 'diamond'][i % 4] : 'circle'; s.symbolSize = 6
      s.lineStyle = { width: 2.6, cap: 'round', join: 'round', ...(s.lineStyle || {}), color: c, ...(ctx.palette.dashes && i ? { type: [[], [6, 4], [2, 3], [10, 3, 2, 3]][i % 4] } : {}) }
      s.itemStyle = { ...(s.itemStyle || {}), color: c }
      s.emphasis = { ...s.emphasis, lineStyle: { width: 3.6 }, itemStyle: { shadowBlur: 10, shadowColor: alpha(c, 0.55) } }
      if (s.areaStyle) s.areaStyle = { ...s.areaStyle, color: grad(alpha(c, ctx.dark ? 0.42 : 0.32), alpha(c, 0.02)) }
    } else if (s.type === 'bar') {
      const r = s.stack ? 0 : 7
      s.itemStyle = { ...(s.itemStyle || {}), borderRadius: horizontal ? [0, r, r, 0] : [r, r, 0, 0], color: horizontal ? gradX(alpha(c, 0.78), c) : grad(c, mix(c, ctx.dark ? '#1E2030' : '#FFFFFF', 0.28)) }
      s.barMaxWidth = s.barMaxWidth ?? 34
      s.emphasis = { ...s.emphasis, itemStyle: { shadowBlur: 12, shadowColor: alpha(c, 0.45) } }
    } else if (s.type === 'scatter') {
      s.itemStyle = { ...(s.itemStyle || {}), color: alpha(c, 0.82), borderColor: c }; s.symbolSize = s.symbolSize ?? 10
    } else if (s.type === 'pie') {
      s.itemStyle = { ...(s.itemStyle || {}), borderRadius: 8, borderColor: surface, borderWidth: 2 }
      s.emphasis = { focus: 'self', scaleSize: 7, ...(s.emphasis || {}) }
      s.label = { color: txt, ...(s.label || {}) }
    }
    if (ctx.labels != null && ['line', 'bar', 'scatter'].includes(s.type)) s.label = { ...(s.label || {}), show: ctx.labels, color: txt, fontSize: 11, position: s.type === 'bar' ? (horizontal ? 'right' : 'top') : 'top' }
  })

  // one slow ripple on the latest point of the first line (not with reduced motion, and only on a plain category line chart)
  const l0 = series[0]
  if (!still && l0?.type === 'line' && isCartesian(o) && Array.isArray(l0.data) && l0.data.length > 1 && l0.data.length < 800 && arr(o.xAxis)[0]?.type === 'category' && !horizontal) {
    const cats: Any[] = arr(o.xAxis)[0].data || []
    const last = l0.data.length - 1, y = yVal(l0.data[last]), x = cats[last]
    if (y != null && x != null) series.push({ type: 'effectScatter', coordinateSystem: 'cartesian2d', data: [[x, y]], silent: true, z: 6, legendHoverLink: false, tooltip: { show: false },
      symbolSize: 7, itemStyle: { color: colors[0] }, rippleEffect: { period: 4.5, scale: 2.6, brushType: 'stroke' }, showEffectOn: 'render', animation: false })
  }
  o.series = series

  if (ctx.zoom && isCartesian(o)) {
    o.dataZoom = [{ type: 'inside', zoomOnMouseWheel: true, moveOnMouseMove: true }, { type: 'slider', height: 18, bottom: 6, borderColor: grid, fillerColor: alpha(colors[0], 0.18), handleStyle: { color: colors[0] }, textStyle: { color: sub } }]
    o.toolbox = { right: 6, top: 0, itemSize: 15, iconStyle: { borderColor: sub }, feature: { dataZoom: { yAxisIndex: 'none', title: { zoom: 'Box zoom', back: 'Undo zoom' } }, restore: { title: 'Reset zoom' } } }
  }
  return o
}
