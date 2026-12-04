import { describe, expect, it } from 'vitest'
import { PALETTES, paletteById } from './chartPalettes'
import { clone, ENTRANCE_MS, STAGGER_MS, withDashboardStyle } from './dashboardStyle'

const line = () => ({ xAxis: { type: 'category', data: ['a', 'b', 'c', 'd'] }, yAxis: { type: 'value' }, series: [{ type: 'line', name: 'rows', areaStyle: {}, data: [10, 20, 15, 30] }, { type: 'line', name: 'rejects', data: [1, 2, 3, 4] }] })
const base = { palette: paletteById('spectrum'), dark: false }

describe('withDashboardStyle', () => {
  it('takes colours from the active palette, light and dark', () => {
    for (const p of PALETTES) {
      expect(withDashboardStyle(line(), { palette: p, dark: false }).color).toEqual(p.light)
      expect(withDashboardStyle(line(), { palette: p, dark: true }).color).toEqual(p.dark)
    }
    const o = withDashboardStyle(line(), base)
    expect(o.series[1].lineStyle.color).toBe(base.palette.light[1])
  })
  it('does not change the option it is given', () => {
    const src = line(); const before = JSON.stringify(src); withDashboardStyle(src, { ...base, type: 'bar', normalize: true }); expect(JSON.stringify(src)).toBe(before)
  })
  it('animates with a short staggered entrance, never longer than half a second', () => {
    const o = withDashboardStyle(line(), base)
    expect(o.animation).toBe(true); expect(o.animationDuration).toBe(ENTRANCE_MS)
    expect(ENTRANCE_MS + Math.max(...[0, 1, 5, 50, 500].map(STAGGER_MS))).toBeLessThanOrEqual(500)
    expect(o.animationDelay(3)).toBe(36)
  })
  it('has no animation, no ripple and an instant tooltip under reduced motion or lite mode', () => {
    for (const k of ['reduce', 'lite'] as const) {
      const o = withDashboardStyle(line(), { ...base, [k]: true })
      expect(o.animation).toBe(false); expect(o.animationDuration).toBeUndefined(); expect(o.tooltip.transitionDuration).toBe(0)
      expect(o.series.some((s: { type: string }) => s.type === 'effectScatter')).toBe(false)
    }
  })
  it('adds one ripple on the latest point of a plain line chart', () => {
    const o = withDashboardStyle(line(), base); const r = o.series.find((s: { type: string }) => s.type === 'effectScatter')
    expect(r.data).toEqual([['d', 30]]); expect(r.silent).toBe(true)
  })
  it('gives areas a gradient, bars rounded caps and hover that fades the others', () => {
    const o = withDashboardStyle(line(), base)
    expect(o.series[0].areaStyle.color.type).toBe('linear'); expect(o.series[0].emphasis.focus).toBe('series'); expect(o.series[0].blur.lineStyle.opacity).toBe(0.35)
    const b = withDashboardStyle(line(), { ...base, type: 'bar' }); expect(b.series[0].type).toBe('bar'); expect(b.series[0].itemStyle.borderRadius).toEqual([7, 7, 0, 0])
  })
  it('switches type: stacked, horizontal, area and scatter', () => {
    expect(withDashboardStyle(line(), { ...base, type: 'stacked' }).series[0].stack).toBe('total')
    const h = withDashboardStyle(line(), { ...base, type: 'horizontal' }); expect(h.yAxis.type).toBe('category'); expect(h.series[0].itemStyle.borderRadius).toEqual([0, 7, 7, 0])
    expect(withDashboardStyle({ ...line(), series: [{ type: 'line', data: [1, 2] }] }, { ...base, type: 'area' }).series[0].areaStyle).toBeTruthy()
    expect(withDashboardStyle(line(), { ...base, type: 'scatter' }).series[0].type).toBe('scatter')
    const pie = { series: [{ type: 'pie', data: [{ name: 'a', value: 1 }] }] }; expect(withDashboardStyle(pie, { ...base, type: 'bar' }).series[0].type).toBe('pie')
  })
  it('normalises to 100, toggles labels, legend and zoom', () => {
    const n = withDashboardStyle(line(), { ...base, normalize: true }); expect(n.series[0].data).toEqual([100, 200, 150, 300])
    expect(withDashboardStyle(line(), { ...base, labels: true }).series[0].label.show).toBe(true)
    expect(withDashboardStyle(line(), { ...base, legend: false }).legend).toBeUndefined()
    const z = withDashboardStyle(line(), { ...base, zoom: true }); expect(z.dataZoom).toHaveLength(2); expect(z.toolbox.feature.restore).toBeTruthy()
  })
  it('the greyscale palette adds markers and dashes so colour is not the only cue', () => {
    const o = withDashboardStyle(line(), { palette: paletteById('greyscale'), dark: false })
    expect(o.series[0].symbol).not.toBe(o.series[1].symbol); expect(o.series[1].lineStyle.type).toBeTruthy()
  })
  it('clone keeps functions by reference', () => { const f = () => 1; expect(clone({ a: { f }, b: [1] }).a.f).toBe(f) })
})
