import { describe, expect, it } from 'vitest'
import { renderReport, toCsv } from './report'

describe('report kit', () => {
  it('escapes everything it renders', () => {
    const html = renderReport({ title: '<script>x</script>', kind: 'Test', sections: [{ title: 'A & B', blocks: [{ type: 'table', columns: ['c'], rows: [['"><img src=x onerror=alert(1)>']] }] }] })
    expect(html).not.toContain('<script>x')
    expect(html).not.toContain('<img src=x')
    expect(html).toContain('&lt;script&gt;')
    expect(html).toContain('A &amp; B')
  })
  it('renders verdict, KPIs, chart and table of contents', () => {
    const html = renderReport({
      title: 'T', kind: 'K', verdict: { tone: 'bad', label: 'Blocked', headline: 'h', score: 40 }, kpis: [{ label: 'Rows', value: 1234 }],
      sections: [1, 2, 3].map((i) => ({ title: `S${i}`, blocks: [{ type: 'chart' as const, points: [{ label: '2026-10-01', value: 5, tone: 'bad' as const, glyph: '▲', upper: 4, lower: 0, expected: 2 }] }] })),
    })
    expect(html).toContain('Score 40 of 100')
    expect(html).toContain('1,234')
    expect(html).toContain('<nav class="toc">')
    expect(html).toContain('<svg class="chart"')
  })
  it('CSV quotes and neutralises spreadsheet formulas but keeps negative numbers', () => {
    const csv = toCsv(['a', 'b', 'c'], [['=SUM(A1)', 'x,"y"', -5]])
    expect(csv).toBe('a,b,c\r\n\'=SUM(A1),"x,""y""",-5')
  })
})
