import { describe, expect, it } from 'vitest'
import { parseGleanResponse, parseScenarios, reportToCsv, reportToHtml, scenarioToTest, testToScenario, type ReliabilityReportData } from './glean'

const UNIFORM = `Sure.
\`\`\`json
{
  "summary": "Key risks.",
  "tests": [
    {"id": "T01", "category": "uniqueness", "title": "One row per key", "rationale": "PK", "sql": "SELECT A, COUNT(*) AS DUP_CNT FROM S.T GROUP BY A HAVING COUNT(*) > 1;", "expected": "0 rows", "severity": "Critical", "columns": ["A"], "mapping_ref": null, "verifies": ["D01"]},
    {"id": "T02", "category": "Validity", "title": "Bad", "sql": "DELETE FROM S.T", "severity": "low"},
    {"id": "T03", "title": "Empty", "sql": ""},
  ],
  "discrepancies": [{"id": "D01", "type": "key mismatch", "target": "S.T.A", "evidence": "e", "impact": "i", "recommendation": "r", "severity": "HIGH"}],
  "assumptions": ["insufficient evidence: x"],
  "coverage": {"columns_total": 3}
}
\`\`\`
===MAPPING_VALIDATION_SUMMARY_END===`

describe('parseGleanResponse', () => {
  it('reads the uniform JSON object', () => {
    const r = parseGleanResponse(UNIFORM)
    expect(r.format).toBe('uniform')
    expect(r.tests.map((t) => t.id)).toEqual(['T01', 'T02'])
    expect(r.tests[0]).toMatchObject({ category: 'uniqueness', severity: 'critical', verifies: ['D01'] })
    expect(r.tests[0].sql.endsWith(';')).toBe(false)
    expect(r.tests[1].blocked).toMatch(/Only SELECT/)
    expect(r.discrepancies[0]).toMatchObject({ type: 'key_mismatch', severity: 'high' })
    expect(r.warnings.length).toBe(2)
    expect(r.assumptions).toHaveLength(1)
  })

  it('keeps the legacy JSON array working', () => {
    const s = parseScenarios('```json\n[{"name":"Snapshot date present","type":"NOT_NULL","columns":["SNAPSHOT_DT"],"sql":"SELECT * FROM CHARTER.LABOR_SNAPSHOT_INT WHERE SNAPSHOT_DT IS NULL","severity":"CRITICAL","confidence":0.9}]\n```')
    expect(s).toHaveLength(1)
    expect(s[0]).toMatchObject({ name: 'Snapshot date present', severity: 'CRITICAL', status: 'PENDING', expected_result: '0 rows' })
    expect(s[0]._meta?.category).toBe('completeness')
  })

  it('keeps the legacy block format working', () => {
    const r = parseGleanResponse('---START---\nRule_ID: R1\nSheet: Cust\nTarget: CHARTER.CUSTOMER_DIM\nValidation_Type: Direct Mapping\nValidates: CUST_ID\nBusiness_Logic: copy\nSQL: SELECT 1 FROM DUAL;\n---END---')
    expect(r.format).toBe('legacy_blocks')
    expect(r.tests[0]).toMatchObject({ category: 's2t_mapping', target: 'CHARTER.CUSTOMER_DIM', mapping_ref: 'Cust / R1', sql: 'SELECT 1 FROM DUAL' })
  })

  it('returns none for prose', () => {
    expect(parseGleanResponse('no idea').format).toBe('none')
  })

  it('round-trips a test through the saved scenario shape', () => {
    const t = parseGleanResponse(UNIFORM).tests[0]
    const sc = testToScenario(t)
    expect(sc).toMatchObject({ type: 'UNIQUENESS', severity: 'CRITICAL' })
    expect(scenarioToTest({ ...sc, name: 'Renamed' }, 0)).toMatchObject({ id: 'T01', title: 'Renamed', verifies: ['D01'] })
  })
})

describe('report exporters', () => {
  const report: ReliabilityReportData = {
    prompt_version: '2.0.0', generated_at: '2026-10-23 09:00:00', scope: { env: 'DEV', schema: 'S', table: 'T', run_id: 7 },
    summary: { total: 1, passed: 0, failed: 1, errored: 0, unknown: 0, pass_rate: 0, score: 0, verdict: 'failing', headline: '0 of 1 tests passed', runtime_ms: 5, discrepancies: 1, confirmed_discrepancies: 1 },
    by_severity: {}, by_category: [],
    tests: [{ id: 'T01', title: 'Key, "unique"', category: 'uniqueness', severity: 'critical', status: 'fail', expected: '0 rows', observed: '3 duplicate key groups', runtime_ms: 5, reasoning: 'Expected none; found 3 <dups>', rationale: '', sql: 'SELECT 1 FROM DUAL', columns: ['A'], verifies: [], sample: { columns: ['A'], rows: [{ A: 1 }], truncated: false } }],
    discrepancies: [{ id: 'X-T01', type: 'key_mismatch', evidence: 'e', impact: 'i', recommendation: 'r', severity: 'critical', origin: 'execution', confirmed: true, verification: 'confirmed', verification_note: 'Found by T01', test_ids: ['T01'] }],
    glean_summary: '', assumptions: [], coverage: {},
  }
  it('writes CSV with quoting', () => {
    const csv = reportToCsv(report)
    expect(csv).toContain('"Key, ""unique"""')
    expect(csv).toContain('discrepancy_id')
  })
  it('writes escaped HTML', () => {
    const html = reportToHtml(report)
    expect(html).toContain('&lt;dups&gt;')
    expect(html).toContain('prefers-color-scheme:dark')
    expect(html).toContain('run #7')
  })
})
