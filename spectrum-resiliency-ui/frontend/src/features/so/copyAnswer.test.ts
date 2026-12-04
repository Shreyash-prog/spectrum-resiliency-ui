import { describe, expect, it } from 'vitest'
import { answerMarkdown, markdownTables, plainText, tablesCSV, tablesTSV } from './copyAnswer'
import { findSaved, normSql, suggestTitle, unsaved } from './savedQueries'

const ans = '**Answer** August is overstated by $618K {verified} (Q-12)\n\n- Customers kept {inferred}\n- SBPP4 not visible {open}\n\n| Day | Rows | Note |\n|---|---|---|\n| 11-06 | 247,262 | **late** |\n| 11-07 | 0 | =SUM(A1) |\n\n```sql\nSELECT 1 FROM DUAL\n```\n'

describe('copy an answer', () => {
  it('markdown keeps tables and citations and turns trust marks into text', () => {
    const md = answerMarkdown(ans)
    expect(md).toContain('[verified] (Q-12)')
    expect(md).toContain('[inferred]'); expect(md).toContain('[open]')
    expect(md).not.toContain('{verified}')
    expect(md).toContain('| Day | Rows | Note |')
    expect(md).toContain('```sql')
  })
  it('plain text drops marks, makes tables tab-separated, keeps code content', () => {
    const t = plainText(ans)
    expect(t).not.toContain('**'); expect(t).not.toContain('```')
    expect(t).toContain('Day\tRows\tNote'); expect(t).toContain('11-06\t247,262\tlate')
    expect(t).toContain('SELECT 1 FROM DUAL')
  })
  it('tables to TSV and CSV, formula-safe, code fences skipped', () => {
    expect(markdownTables(ans)).toHaveLength(1)
    const tsv = tablesTSV(ans)
    expect(tsv.split('\n')[0]).toBe('Day\tRows\tNote')
    expect(tsv).toContain("'=SUM(A1)")
    expect(tablesCSV('| a | b |\n|---|---|\n| x,y | "q" |')).toBe('a,b\n"x,y","""q"""')
    expect(markdownTables('```\n| a |\n|---|\n| 1 |\n```')).toHaveLength(0)
  })
  it('two tables are separated by a blank line; no table gives an empty string', () => {
    expect(tablesTSV('| a |\n|--|\n| 1 |\n\ntext\n\n| b |\n|--|\n| 2 |')).toBe('a\n1\n\nb\n2')
    expect(tablesTSV('no tables here')).toBe('')
  })
})

describe('saved queries', () => {
  const items = [{ query_id: 1, title: 'Loads', sql_text: 'SELECT  a\nFROM t;' }]
  it('the same statement compares equal however it is formatted', () => {
    expect(normSql('select a from t')).toBe(normSql('SELECT  a\nFROM t;'))
    expect(findSaved('select a from t', items)?.query_id).toBe(1)
    expect(findSaved('select b from t', items)).toBeUndefined()
  })
  it('names a query from its purpose, else its id', () => { expect(suggestTitle('Rows per day')).toBe('Rows per day'); expect(suggestTitle('', 'Q-9')).toBe('Query Q-9') })
  it('save-all skips saved and duplicate statements', () => {
    const qs = [{ sql: 'select a from t' }, { sql: 'select b from t' }, { sql: 'SELECT b FROM t;' }]
    expect(unsaved(qs, items)).toEqual([{ sql: 'select b from t' }])
  })
})
