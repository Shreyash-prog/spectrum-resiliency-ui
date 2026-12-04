import { describe, expect, it } from 'vitest'
import { snapshotOf, sourceLabel, topLevel } from './evidence'

describe('evidence helpers', () => {
  it('reads an ISO snapshot date from the outermost predicate', () => {
    expect(snapshotOf("SELECT * FROM t WHERE snapshot_dt = DATE '2026-11-03'")).toBe('2026-11-03')
    expect(snapshotOf("select 1 from t where as_of_dt = '2026-10-01'")).toBe('2026-10-01')
  })
  it('reads a numeric time_key as a date', () => {
    expect(snapshotOf('SELECT * FROM f WHERE time_key = 20261103')).toBe('2026-11-03')
    expect(snapshotOf("SELECT * FROM f WHERE time_key = '20261103'")).toBe('2026-11-03')
  })
  it('ignores a predicate that only appears inside a subquery', () => {
    const sql = "SELECT a FROM x WHERE id IN (SELECT id FROM y WHERE snapshot_dt = DATE '2026-01-01')"
    expect(topLevel(sql)).not.toMatch(/2026-01-01/)
    expect(snapshotOf(sql)).toBeNull()
  })
  it('names the environment the query really read, not PROD by default', () => {
    expect(sourceLabel({ env: 'dev', source: 'Oracle (live) CHARTER_DEDW' })).toBe('DEV · CHARTER_DEDW')
    expect(sourceLabel({ env: 'QA' })).toBe('QA')
    expect(sourceLabel({ source: 'DEMO warehouse' })).toBe('DEMO warehouse')
    expect(sourceLabel({})).toBe('live')
  })
})


describe('readable step labels', async () => {
  const { stepLabel, onlyDocumentSteps } = await import('./evidence')
  it('never shows JSON, HTML or code as a label', () => {
    expect(stepLabel('update document: 8, [{"op":"set_theme","accent":"#0B5CAD","font":{"family":"Inte', 'update_document')).toBe('Update document')
    expect(stepLabel('create file: html, PREMISES_HUB_blank_RCA_2026-11-08.html, CHARTER.PREMISES – HUB blank spike RCA, <!DOCTYPE html> <html lang="en"><head><meta charset="utf-8">', 'create_file')).toBe('Create file')
    expect(stepLabel('render chart: {"type":"line","title":"HUB_NM / HUB_CLLI blank % jumped fro', 'render_chart')).toBe('Render chart')
    expect(stepLabel('[{"op":"x"}]', 'update_document')).toBe('Update document')
  })
  it('keeps a good label and caps a long one', () => {
    expect(stepLabel('Built the report (HTML): PREMISES_HUB_blank_RCA_2026-11-08', 'build_document')).toBe('Built the report (HTML): PREMISES_HUB_blank_RCA_2026-11-08')
    expect(stepLabel('x'.repeat(130), 'run_query').length).toBeLessThanOrEqual(110)
  })
  it('knows a turn that only built a document', () => {
    expect(onlyDocumentSteps([{ id: '1', name: 'update_document', purpose: 'Updated the report: theme' }, { id: '2', name: 'build_document', purpose: 'Built the report' }])).toBe(true)
    expect(onlyDocumentSteps([{ id: '1', name: 'run_query', purpose: 'Rows per day' }])).toBe(false)
    expect(onlyDocumentSteps([])).toBe(false)
  })
})
