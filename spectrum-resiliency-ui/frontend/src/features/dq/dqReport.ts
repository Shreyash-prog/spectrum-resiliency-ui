// Downloadable reports for DQ trending and Load trending.
/* eslint-disable @typescript-eslint/no-explicit-any */
import type { Block, Report, Tone } from '@/lib/report'

const n = (v: any) => (typeof v !== 'number' ? v : Math.abs(v) >= 100 ? Math.round(v).toLocaleString('en-US') : String(Math.round(v * 100) / 100))

export function dqTrendReport(s: any, table: string, env?: string, author?: string): Report {
  const a = s.analysis || {}
  const sum = a.summary || {}
  const pct = a.metric === 'err_pct'
  const value = (p: any) => (pct ? p.err_pct : p.errors) ?? 0
  const tone = (p: any): Tone => (p.flag === 'rise' ? 'bad' : p.flag === 'fall' ? 'ok' : p.flag ? 'warn' : 'brand')
  const flagged = (s.series || []).filter((p: any) => p.flag)
  const verdictTone: Tone = sum.latest?.flag === 'rise' ? 'bad' : (sum.rises || 0) > 0 ? 'warn' : 'ok'
  const legend: Block = {
    type: 'legend', items: [
      { tone: 'bad', glyph: '▲', label: 'Rise: more rejected rows than expected (worse)' },
      { tone: 'ok', glyph: '▼', label: 'Fall: fewer rejected rows than expected (better)' },
      { tone: 'brand', label: 'Inside the expected band' },
      { tone: 'brand', band: true, label: 'Expected band' },
      { tone: 'neutral', dash: true, label: 'Expected value' },
    ],
  }
  return {
    title: `DQ trend: ${table}`, kind: 'DQ trending report', env, author,
    subtitle: `${s.window_start} to ${s.window_end} · ${a.method_label || 'Robust z-score'} on ${a.metric_label || 'rejected rows'} · date column ${s.date_column}`,
    verdict: { tone: verdictTone, label: sum.latest?.flag === 'rise' ? 'The latest day is worse than expected' : (sum.rises || 0) > 0 ? 'Earlier rises to explain' : 'Within the expected range', headline: sum.headline || '', detail: sum.trend?.text },
    kpis: [
      { label: 'Rejected rows', value: s.stats?.total_errors ?? 0, hint: `${s.window_start} to ${s.window_end}` },
      { label: 'Average per day', value: Math.round(s.stats?.avg_errors ?? 0) },
      { label: 'Rises (worse)', value: sum.rises ?? 0, tone: sum.rises ? 'bad' : 'neutral' },
      { label: 'Falls (better)', value: sum.falls ?? 0, tone: sum.falls ? 'ok' : 'neutral' },
      { label: 'Days inside band', value: (sum.scored_days ?? 0) - (sum.flagged ?? 0) },
      { label: 'Current status', value: String(s.stats?.current_status || '-'), tone: s.stats?.current_status === 'critical' ? 'bad' : s.stats?.current_status === 'warning' ? 'warn' : 'ok', hint: `${s.stats?.threshold_pct ?? 5}% reject threshold` },
    ],
    sections: [
      {
        title: 'Rejected rows per day', intro: a.method_summary,
        blocks: [
          { type: 'chart', unit: pct ? '%' : ' rows', points: (s.series || []).map((p: any) => ({ label: p.day, value: value(p), tone: tone(p), glyph: p.flag === 'rise' ? '▲' : p.flag === 'fall' ? '▼' : undefined, upper: p.upper, lower: p.lower, expected: p.expected, muted: p.flag && p.severity !== 'high' })) },
          legend,
          { type: 'callout', tone: 'brand', title: 'How to read this', body: a.how_to_read },
        ],
      },
      {
        title: 'What the method found',
        blocks: [
          ...(sum.strongest ? [{ type: 'callout' as const, tone: (sum.strongest.flag === 'fall' ? 'ok' : 'bad') as Tone, title: `Strongest finding · ${sum.strongest.day}`, body: sum.strongest.reason }] : []),
          { type: 'grid', blocks: [
            { type: 'bullets', items: sum.reasoning || [] },
            { type: 'callout', tone: 'brand', title: 'What to do', body: (sum.what_to_do || []).join(' ') },
          ] },
        ],
      },
      {
        title: `Flagged days (${flagged.length})`, intro: a.basis ? `Basis: ${a.basis}.` : undefined,
        blocks: [{
          type: 'table', columns: ['Day', 'Direction', 'Value', 'Expected', 'Band', 'Why'], numeric: [2, 3],
          rows: flagged.slice().reverse().map((p: any) => [p.day, { text: `${p.flag === 'rise' ? '▲ Rise' : p.flag === 'fall' ? '▼ Fall' : p.flag}${p.severity === 'high' ? ' (strong)' : ''}`, tone: tone(p) }, n(value(p)), n(p.expected), p.lower != null ? `${n(p.lower)} – ${n(p.upper)}` : '', p.reason + (p.rule ? ` Rule: ${p.rule}.` : '')]),
        }],
      },
      {
        title: 'Top error codes',
        blocks: [{ type: 'bars', items: (s.error_code_stats || []).slice(0, 12).map((c: any) => ({ label: c.code, value: c.count, display: c.count.toLocaleString('en-US'), note: `${c.pct}%`, tone: 'bad' as Tone })) }],
      },
      ...(s.insights?.length ? [{ title: 'Threshold checks', blocks: [{ type: 'bullets' as const, items: s.insights }] }] : []),
    ],
  }
}

export const dqTrendCsv = (s: any) => ({
  columns: ['day', 'errors', 'total', 'err_pct', 'status', 'expected', 'lower', 'upper', 'flag', 'severity', 'score', 'rule', 'reason'],
  rows: (s.series || []).map((p: any) => [p.day, p.errors, p.total, p.err_pct, p.status, p.expected, p.lower, p.upper, p.flag, p.severity, p.score, p.rule, p.reason]),
})

export function loadTrendReport(s: any, table: string, env?: string, author?: string): Report {
  const pts = (s.series || []) as any[]
  const b = s.baseline || {}, st = s.stats || {}, cur = s.current_load || {}
  const tone = (p: any): Tone => (p.partial ? 'neutral' : p.direction === 'down' ? 'bad' : p.direction === 'up' ? 'warn' : 'brand')
  const anomalies = pts.filter((p) => p.direction || p.status === 'critical' || p.status === 'warning')
  const down = pts.filter((p) => p.direction === 'down').length, up = pts.filter((p) => p.direction === 'up').length
  const sevTone = (x: string): Tone => (x === 'critical' ? 'bad' : x === 'warning' ? 'warn' : x === 'healthy' ? 'ok' : 'brand')
  return {
    title: `Load trend: ${table}`, kind: 'Load trending report', env, author,
    subtitle: `${s.window_start} to ${s.window_end} · ${s.meta?.mode || 'daily'} · date column ${s.date_column}`,
    verdict: { tone: cur.status === 'critical' ? 'bad' : cur.status === 'warning' ? 'warn' : down ? 'warn' : 'ok', label: `Latest complete load is ${cur.status || 'unknown'}${down || up ? ` · ${down + up} earlier day${down + up === 1 ? '' : 's'} off the range` : ''}`, headline: `${(cur.count ?? 0).toLocaleString('en-US')} rows on ${cur.day || '-'} (${cur.deviation_pct >= 0 ? '+' : ''}${cur.deviation_pct ?? 0}% vs expected)`, detail: cur.reason },
    kpis: [
      { label: 'Latest complete load', value: cur.count ?? 0, hint: cur.day },
      { label: 'Expected', value: Math.round(b.expected ?? 0), hint: b.lower_bound != null ? `${Math.round(b.lower_bound).toLocaleString('en-US')} – ${Math.round(b.upper_bound).toLocaleString('en-US')}` : undefined },
      { label: 'Trend', value: b.trend_direction || '-', hint: b.trend_pct != null ? `${b.trend_pct > 0 ? '+' : ''}${b.trend_pct}% over the window` : undefined },
      { label: 'Drops', value: down, tone: down ? 'bad' : 'neutral' },
      { label: 'Spikes', value: up, tone: up ? 'warn' : 'neutral' },
      { label: 'Rows in window', value: st.total ?? 0 },
    ],
    sections: [
      {
        title: 'Rows loaded', intro: `Baseline from ${b.n_baseline ?? '-'} clean days (${b.excluded_count ?? 0} excluded). The current open period is shown in grey and never scored.`,
        blocks: [
          { type: 'chart', unit: ' rows', points: pts.map((p) => ({ label: p.day, value: p.count ?? 0, tone: tone(p), glyph: p.direction === 'down' ? '▼' : p.direction === 'up' ? '▲' : undefined, upper: b.upper_bound ?? null, lower: b.lower_bound ?? null, expected: b.expected ?? null, muted: !p.direction && p.status === 'warning' })) },
          { type: 'legend', items: [{ tone: 'bad', glyph: '▼', label: 'Drop - fewer rows than expected (missing data)' }, { tone: 'warn', glyph: '▲', label: 'Spike - more rows than expected (duplicates or replay)' }, { tone: 'brand', label: 'Inside the expected range' }, { tone: 'neutral', label: 'In progress, not scored' }, { tone: 'brand', band: true, label: 'Expected band' }] },
        ],
      },
      { title: 'What stands out', blocks: (s.insights || []).map((x: any) => ({ type: 'callout' as const, tone: sevTone(x.severity), title: x.title, body: x.description })) },
      {
        title: `Days off the expected range (${anomalies.length})`,
        blocks: [{ type: 'table', columns: ['Day', 'Status', 'Rows', 'vs expected', 'Why'], numeric: [2, 3], rows: anomalies.map((p) => [p.day, { text: p.direction === 'down' ? '▼ Drop' : p.direction === 'up' ? '▲ Spike' : p.status, tone: p.direction ? tone(p) : sevTone(p.status) }, p.count, `${p.deviation_pct > 0 ? '+' : ''}${p.deviation_pct}%`, p.status_reason]) }],
      },
      ...(b.excluded?.length ? [{ title: 'Left out of the baseline', blocks: [{ type: 'table' as const, columns: ['Day', 'Rows', 'Reason'], numeric: [1], rows: b.excluded.map((e: any) => [e.day, e.value, String(e.reason).replace(/_/g, ' ')]) }] }] : []),
    ],
  }
}

export const loadTrendCsv = (s: any) => ({
  columns: ['day', 'rows', 'status', 'direction', 'deviation_pct', 'partial', 'reason'],
  rows: (s.series || []).map((p: any) => [p.day, p.count, p.status, p.direction, p.deviation_pct, p.partial, p.status_reason]),
})

// ---------------------------------------------------------------- audit insights (framework runs)

const human = (k: string) => { const s = k.toLowerCase().replace(/_/g, ' ').replace(/\bpct\b/, '%').replace(/\bcnt\b/, 'count').replace(/\bnm\b/, 'name'); return s.charAt(0).toUpperCase() + s.slice(1) }
const cellOf = (k: string, v: any) => {
  if (v == null || v === '') return ''
  if (/status/i.test(k) && typeof v === 'string') return { text: v, tone: (/fail|abort|error/i.test(v) ? 'bad' : /success|ok|complete/i.test(v) ? 'ok' : 'warn') as Tone }
  if (typeof v === 'number') return Math.round(v * 100) / 100
  return /^\d{4}-\d\d-\d\dT\d\d:\d\d/.test(String(v)) ? String(v).slice(0, 16).replace('T', ' ') : String(v)
}

export function runsReport(o: any, scorecard: any[], tabs: { label: string; items: any[] }[], period: string, env?: string, author?: string): Report {
  const rate = o?.SUCCESS_RATE_PCT ?? 0
  const tone: Tone = rate >= 98 ? 'ok' : rate >= 90 ? 'warn' : 'bad'
  return {
    title: `Framework runs: ${period}`, kind: 'DQ runs report', env, author,
    subtitle: o?.FIRST_RUN_AT ? `Runs from ${String(o.FIRST_RUN_AT).slice(0, 16).replace('T', ' ')} to ${String(o.LATEST_RUN_AT).slice(0, 16).replace('T', ' ')} · ${o.DISTINCT_JOBS ?? '-'} of ${o.TOTAL_CONFIGURED_JOBS ?? '-'} configured jobs ran` : undefined,
    verdict: { tone, label: rate >= 98 ? 'Healthy' : rate >= 90 ? 'Some runs failed' : 'Many runs failed', score: Math.round(rate), headline: `${Math.round(rate * 10) / 10}% of ${o?.WORKFLOW_RUNS ?? 0} runs succeeded; ${o?.FAILED_RUNS ?? 0} failed and ${o?.ABORTED_RUNS ?? 0} aborted`, detail: `Reject rate ${Math.round((o?.OVERALL_REJECT_PCT ?? 0) * 1000) / 1000}% (${(o?.TOTAL_REJECT_RECORDS ?? 0).toLocaleString('en-US')} rows)` },
    kpis: [
      { label: 'Workflow runs', value: o?.WORKFLOW_RUNS ?? 0 },
      { label: 'Success rate', value: `${Math.round(rate * 10) / 10}%`, tone },
      { label: 'Rows loaded', value: o?.TOTAL_TARGET_RECORDS ?? 0 },
      { label: 'Rows rejected', value: o?.TOTAL_REJECT_RECORDS ?? 0, tone: (o?.OVERALL_REJECT_PCT ?? 0) > 1 ? 'warn' : 'ok' },
    ],
    sections: [
      {
        title: 'Scorecard', blocks: [{
          type: 'table', columns: ['Period', 'Runs', 'Rows loaded', 'Rejected', 'Reject %', 'Not successful'], numeric: [1, 2, 3, 4, 5],
          rows: scorecard.map((r) => [r.PERIOD, r.WORKFLOW_RUNS, r.TARGETS, r.REJECTS, Math.round((r.REJECT_PCT ?? 0) * 1000) / 1000, r.NON_SUCCESS ? { text: r.NON_SUCCESS, tone: 'bad' as Tone } : 0]),
        }],
      },
      ...tabs.filter((t) => t.items.length).map((t) => {
        const keys = Object.keys(t.items[0]).slice(0, 8)
        const numeric = keys.map((k, i) => (t.items.every((r) => r[k] == null || typeof r[k] === 'number') ? i : -1)).filter((i) => i >= 0)
        return { title: t.label, intro: t.items.length > 25 ? `Top 25 of ${t.items.length} rows.` : undefined, blocks: [{ type: 'table' as const, columns: keys.map(human), numeric, rows: t.items.slice(0, 25).map((r) => keys.map((k) => cellOf(k, r[k]))) }] }
      }),
    ],
  }
}
