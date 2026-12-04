import { describe, expect, it } from 'vitest'
import { CSV_BOM, csvCell, csvRows, formulaRisk } from './csv'
import { csvOf } from './chartSpec'
import { toCsv } from './report'
import { reportToCsv } from '@/features/ai/glean'
import { resultCsv } from '@/features/so/ResultDownload'

const HOSTILE = ['=SUM(1,2)', '+cmd|calc', '-2+3', '@A1', '\t=1+1', '\r=1+1', '=HYPERLINK("http://x","y")']

describe('csv writer', () => {
  it('neutralises every formula starter, with a leading apostrophe', () => {
    for (const h of HOSTILE) { const c = csvCell(h); expect(c.replace(/^"/, '').startsWith("'"), h).toBe(true); expect(formulaRisk(h)).toBe(true) }
  })
  it('keeps real numbers as numbers, negatives and decimals included', () => {
    expect(csvCell(-5)).toBe('-5'); expect(csvCell('-5')).toBe('-5'); expect(csvCell('-0.25')).toBe('-0.25'); expect(csvCell('+1.5e3')).toBe('+1.5e3'); expect(csvCell(0)).toBe('0')
    expect(formulaRisk('-5')).toBe(false)
  })
  it('quotes commas, quotes, new lines and edge spaces (RFC 4180) and writes null as empty', () => {
    expect(csvCell('a,b')).toBe('"a,b"'); expect(csvCell('say "hi"')).toBe('"say ""hi"""'); expect(csvCell('l1\nl2')).toBe('"l1\nl2"'); expect(csvCell(' pad')).toBe('" pad"'); expect(csvCell(null)).toBe(''); expect(csvCell(undefined)).toBe('')
  })
  it('writes objects as JSON and rows with CRLF', () => {
    expect(csvCell({ a: 1 })).toBe('"{""a"":1}"'); expect(csvRows([['a', 'b'], [1, 2]])).toBe('a,b\r\n1,2')
  })
  it('quote-all mode quotes every cell but still guards formulas', () => {
    expect(csvCell('=1+1', true)).toBe(`"'=1+1"`); expect(csvCell(3, true)).toBe('"3"')
  })
  it('BOM is the UTF-8 byte order mark', () => { expect(CSV_BOM).toBe('\uFEFF') })
})

describe('every download path uses it', () => {
  it('chart csv, report csv, test report csv and query result csv all guard hostile cells', () => {
    const chart = csvOf({ kind: 'line', title: 't', x: HOSTILE, series: [{ name: '=evil', data: [1, -2, 3, 4, 5, 6, 7] }] })
    for (const line of chart.split('\r\n')) for (const cell of line.split('","')) expect(/^"?[=+@\t\r]/.test(cell.replace(/^"/, '')), cell).toBe(false)
    const rep = toCsv(['=h'], [[HOSTILE[0]], [-3]]).split('\r\n')
    expect(rep[0]).toBe("'=h"); expect(rep[1]).toContain("'=SUM"); expect(rep[2]).toBe('-3')
    const res = resultCsv({ columns: ['=c'], rows: [[HOSTILE[2]], ['-7']] }).split('\r\n')
    expect(res[0]).toBe("'=c"); expect(res[1]).toBe("'-2+3"); expect(res[2]).toBe('-7')
    const text = reportToCsv({ tests: [{ id: '=1', title: '@t', category: 'validity', severity: 'high', status: 'fail', expected: '+x', observed: '-y', rows_returned: -1, runtime_ms: 1, reasoning: '', columns: [], mapping_ref: '', error: '', sql: '' }], discrepancies: [] } as never)
    expect(text.startsWith(CSV_BOM)).toBe(true); expect(text).toContain("'=1"); expect(text).toContain("'@t")
  })
})
