// Downloadable reports for config test runs (one config, or a batch).
import type { Report, Section, Tone } from '@/lib/report'
import type { TestResult } from './TestRun'

const VERDICT: Record<TestResult['verdict'], { tone: Tone; label: string }> = {
  ready: { tone: 'ok', label: 'Ready to insert' }, at_risk: { tone: 'warn', label: 'Review before inserting' }, blocked: { tone: 'bad', label: 'Blocked' },
}
const fmtMs = (ms: number) => (ms >= 1000 ? `${(ms / 1000).toFixed(1)} s` : `${ms} ms`)
const outStr = (o: Record<string, unknown>) => Object.entries(o).filter(([k, v]) => k !== 'by_code' && !Array.isArray(v)).map(([k, v]) => `${k.replace(/_/g, ' ')}: ${typeof v === 'number' ? v.toLocaleString('en-US') : v}`).join(' · ')

function sectionsFor(r: TestResult, prefix = ''): Section[] {
  const groups = new Map<string, TestResult['checks']>()
  r.checks.forEach((c) => groups.set(c.group, [...(groups.get(c.group) || []), c]))
  const prev = r.preview || {}
  const out: Section[] = [
    {
      title: `${prefix}What the job would do`,
      intro: `${r.run_mode === 'live' ? 'Mock run plus read-only database checks' : 'Mock run - nothing was executed or written'}. Window ${r.window.start} to ${r.window.end} (${r.window.days} day${r.window.days === 1 ? '' : 's'}). ${r.window.how}.`,
      blocks: [{
        type: 'steps', items: r.steps.map((s) => {
          const files = Object.entries(s.outputs).find(([k, v]) => k !== 'by_code' && Array.isArray(v))?.[1] as unknown[] | undefined
          const codes = (s.outputs.by_code as { error_code: string; rows: number }[] | undefined)?.map((b) => `${b.error_code}: ${b.rows.toLocaleString('en-US')}`).join(' · ')
          return { title: s.title, status: s.status, detail: [s.detail, outStr(s.outputs), files?.length ? files.slice(0, 3).map(String).join('  |  ') : '', codes ? `By error code - ${codes}` : ''].filter(Boolean).join('\n'), note: s.reason || undefined, meta: s.duration_ms ? fmtMs(s.duration_ms) : undefined }
        }),
      }],
    },
    {
      title: `${prefix}Checks and reasons`,
      blocks: [...groups.entries()].map(([g, cs]) => ({
        type: 'table' as const, caption: g, columns: ['Result', 'Check', 'Why'],
        rows: cs.map((c) => [{ text: { pass: 'Passed', warn: 'Warning', fail: 'Failed', skip: 'Not run' }[c.status], tone: ({ pass: 'ok', warn: 'warn', fail: 'bad', skip: 'neutral' } as const)[c.status] }, c.path ? `${c.title} (${c.path})` : c.title, c.reason || '']),
      })),
    },
  ]
  const sample: Section = { title: `${prefix}Sample output (simulated)`, blocks: [] }
  if (prev.summary) sample.blocks.push({ type: 'kpis', items: Object.entries(prev.summary).map(([k, v]) => ({ label: k.replace(/_/g, ' '), value: typeof v === 'number' ? v : String(v), tone: k === 'rows_failed' && Number(v) > 0 ? 'bad' : 'brand' })) })
  if (prev.error_rows?.length) sample.blocks.push({ type: 'table', caption: 'Rows that would land in the error table', columns: ['ERROR_CODE', 'ERROR_MSG', 'Rows'], numeric: [2], rows: prev.error_rows.map((e: { ERROR_CODE: string; ERROR_MSG: string; ROWS: number }) => [{ text: e.ERROR_CODE, tone: 'bad', mono: true }, e.ERROR_MSG, e.ROWS]) })
  if (prev.sql) sample.blocks.push({ type: 'code', text: prev.sql })
  if (sample.blocks.length) out.push(sample)
  return out
}

export function testRunReport(r: TestResult, name: string, env?: string, author?: string): Report {
  const v = VERDICT[r.verdict]
  return {
    title: `Test run: ${name}`, kind: 'Config test run report', env, author,
    subtitle: `${r.framework === 'eh' ? 'Exception handling' : `Files export (${r.mode.replace('_config', '').toUpperCase()})`} config`,
    verdict: { tone: v.tone, label: v.label, headline: r.headline, score: r.score, detail: `Simulated duration ${fmtMs(r.simulated_ms)}` },
    kpis: [
      { label: 'Checks passed', value: r.counts.pass, tone: 'ok' },
      { label: 'Warnings', value: r.counts.warn, tone: r.counts.warn ? 'warn' : 'neutral' },
      { label: 'Failures', value: r.counts.fail, tone: r.counts.fail ? 'bad' : 'neutral' },
      { label: 'Steps', value: r.steps.length, hint: `${r.steps.filter((s) => s.status === 'fail').length} would stop the run` },
    ],
    sections: sectionsFor(r),
  }
}

export type BatchItem = { name: string; framework: string; result: TestResult }

export function batchTestReport(items: BatchItem[], title: string, env?: string, author?: string): Report {
  const n = (v: TestResult['verdict']) => items.filter((i) => i.result.verdict === v).length
  const blocked = n('blocked'), risk = n('at_risk'), ready = n('ready')
  const avg = items.length ? Math.round(items.reduce((a, i) => a + i.result.score, 0) / items.length) : 0
  const tone: Tone = blocked ? 'bad' : risk ? 'warn' : 'ok'
  return {
    title, kind: 'Batch test run report', env, author,
    subtitle: `${items.length} config${items.length === 1 ? '' : 's'} tested`,
    verdict: { tone, label: blocked ? 'Some configs are blocked' : risk ? 'Ready, with items to review' : 'Everything is ready', score: avg, headline: blocked ? `${blocked} of ${items.length} can't be inserted until their errors are fixed` : risk ? `${risk} config(s) need a look before inserting` : `All ${items.length} configs passed every check` },
    kpis: [
      { label: 'Ready', value: ready, tone: 'ok' }, { label: 'Review', value: risk, tone: risk ? 'warn' : 'neutral' },
      { label: 'Blocked', value: blocked, tone: blocked ? 'bad' : 'neutral' }, { label: 'Average score', value: avg },
    ],
    sections: [
      {
        title: 'Summary', blocks: [{
          type: 'table', columns: ['Config', 'Framework', 'Verdict', 'Score', 'Failures', 'Warnings', 'Headline'], numeric: [3, 4, 5],
          rows: items.map((i) => [{ text: i.name, mono: true }, i.framework, { text: VERDICT[i.result.verdict].label, tone: VERDICT[i.result.verdict].tone }, i.result.score, i.result.counts.fail, i.result.counts.warn, i.result.headline]),
        }],
      },
      ...items.flatMap((i) => sectionsFor(i.result, `${i.name} · `).slice(0, 2)),
    ],
  }
}

export const testRunCsv = (items: BatchItem[]) => ({
  columns: ['config', 'framework', 'verdict', 'score', 'check_group', 'check', 'status', 'reason'],
  rows: items.flatMap((i) => i.result.checks.map((c) => [i.name, i.framework, i.result.verdict, i.result.score, c.group, c.title, c.status, c.reason || ''])),
})
