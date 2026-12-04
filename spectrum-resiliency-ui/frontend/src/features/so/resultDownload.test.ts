import { describe, expect, it } from 'vitest'
import { exportBody, resultCsv, resultFileStem, type QueryResult } from './ResultDownload'

const r: QueryResult = {
  query_id: 'Q-261108-75E962', columns: ['A', 'B'],
  rows: [['x', '=SUM(1,2)'], ['has,comma', null], ['he said "hi"', '-5'], ['y', '-1+cmd']],
  row_count: 4, truncated: true, elapsed_ms: 219, source: 'Oracle (live)', tables: ['ETL_AUDIT.LOAD_RUN_AUDIT'],
}

describe('query result download', () => {
  it('writes csv with quoting, and never lets a cell start a formula', () => {
    const csv = resultCsv(r).split('\r\n')
    expect(csv[0]).toBe('A,B')
    expect(csv[1]).toBe('x,"\'=SUM(1,2)"')   // kept as text, and quoted because it holds a comma
    expect(csv[2]).toBe('"has,comma",')
    expect(csv[3]).toBe('"he said ""hi""",-5')   // a real negative number stays a number
    expect(csv[4]).toBe("y,'-1+cmd")             // text that could run as a formula is kept as text
  })
  it('names the file from the query id and nothing else', () => { expect(resultFileStem({ query_id: '../Q 1!' })).toBe('query_Q1') })
  it('builds the export request: the table, the query behind it, the palette and theme', () => {
    const b = exportBody(r, 'SELECT 1', { palette: 'ocean', dark: true, env: 'PROD' })
    expect(b.tables[0].columns).toEqual(['A', 'B'])
    expect(b.queries[0]).toMatchObject({ query_id: 'Q-261108-75E962', sql: 'SELECT 1', env: 'PROD' })
    expect(b.palette).toBe('ocean')
    expect(b.theme).toBe('dark')
    expect(b.subtitle).toContain('row cap reached')
  })
})
