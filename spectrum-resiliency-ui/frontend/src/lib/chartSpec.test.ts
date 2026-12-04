import { describe, expect, it } from 'vitest'
import { csvOf, normaliseSpec, specFromEchartsOption, specFromRows } from './chartSpec'

describe('option -> spec adapter', () => {
  it('line chart with category axis', () => {
    const s = specFromEchartsOption({ xAxis: { type: 'category', data: ['a', 'b', 'c'], name: 'day' }, yAxis: { type: 'value', name: 'rows' }, series: [{ type: 'line', name: 'rows', data: [1, 2, null] }] }, 'Rows')!
    expect(s).toMatchObject({ kind: 'line', title: 'Rows', x: ['a', 'b', 'c'], x_label: 'day', y_label: 'rows' })
    expect(s.series[0].data).toEqual([1, 2, null])
  })
  it('stacked bars, area and mixed are recognised', () => {
    const ax = { xAxis: { type: 'category', data: ['a', 'b'] }, yAxis: { type: 'value' } }
    expect(specFromEchartsOption({ ...ax, series: [{ type: 'bar', stack: 's', data: [1, 2] }, { type: 'bar', stack: 's', data: [2, 1] }] }, 't')).toMatchObject({ kind: 'stacked_bar', stacked: true })
    expect(specFromEchartsOption({ ...ax, series: [{ type: 'line', areaStyle: {}, data: [1, 2] }] }, 't')!.kind).toBe('area')
    const mixed = specFromEchartsOption({ ...ax, series: [{ type: 'bar', data: [1, 2] }, { type: 'line', data: [2, 1] }] }, 't')!
    expect(mixed.kind).toBe('mixed'); expect(mixed.series[1].line).toBe(true)
  })
  it('horizontal bars read the categories from the y axis', () => {
    const s = specFromEchartsOption({ xAxis: { type: 'value' }, yAxis: { type: 'category', data: ['x', 'y'] }, series: [{ type: 'bar', data: [3, 4] }] }, 't')!
    expect(s.kind).toBe('horizontal_bar'); expect(s.x).toEqual(['x', 'y'])
  })
  it('pie, doughnut, scatter and heatmap', () => {
    expect(specFromEchartsOption({ series: [{ type: 'pie', radius: ['40%', '70%'], data: [{ name: 'a', value: 1 }, { name: 'b', value: 3 }] }] }, 't')).toMatchObject({ kind: 'doughnut', x: ['a', 'b'] })
    expect(specFromEchartsOption({ xAxis: { type: 'value' }, yAxis: { type: 'value' }, series: [{ type: 'scatter', data: [[1, 2], [3, 4]] }] }, 't')).toMatchObject({ kind: 'scatter', x: ['1', '3'] })
    const h = specFromEchartsOption({ xAxis: { data: ['m', 't'] }, yAxis: { data: ['am', 'pm'] }, series: [{ type: 'heatmap', data: [[0, 0, 5], [1, 1, 7]] }] }, 't')!
    expect(h.matrix).toEqual([[5, null], [null, 7]])
  })
  it('kinds a spec cannot hold give null, an empty option too', () => {
    expect(specFromEchartsOption({ series: [{ type: 'sankey', data: [] }] }, 't')).toBeNull()
    expect(specFromEchartsOption({}, 't')).toBeNull()
  })
})

describe('rows -> spec, csv and normalise', () => {
  it('builds series from keys', () => {
    const s = specFromRows('T', [{ d: 'a', v: '5', w: 2 }, { d: 'b', v: 6, w: null }], 'd', [{ key: 'v', name: 'Rows' }, { key: 'w', name: 'Rejects', line: true }], 'mixed')
    expect(s.x).toEqual(['a', 'b']); expect(s.series[0].data).toEqual([5, 6]); expect(s.series[1]).toMatchObject({ data: [2, null], line: true })
  })
  it('csv escapes quotes and neutralises formulas', () => {
    const csv = csvOf({ kind: 'line', title: 't', x: ['=SUM(A1)', 'b"q'], series: [{ name: 'n', data: [1, -2] }] })
    expect(csv.split('\r\n')[1]).toBe(`"'=SUM(A1)","1"`); expect(csv.split('\r\n')[2]).toBe(`"b""q","-2"`)
  })
  it('normalise indexes each series to 100', () => {
    const n = normaliseSpec({ kind: 'line', title: 't', x: ['a', 'b', 'c'], series: [{ name: 's', data: [null, 50, 100] }] })
    expect(n.series[0].data).toEqual([null, 100, 200]); expect(n.unit).toBe('%')
  })
})
