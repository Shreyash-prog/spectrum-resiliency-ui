// Downloadable usage, per-person (requests) and audit-trail reports.
/* eslint-disable @typescript-eslint/no-explicit-any */
import type { Report, Tone } from '@/lib/report'

const min = (m?: number) => (m == null ? '-' : m >= 60 ? `${Math.floor(m / 60)}h ${String(Math.round(m % 60)).padStart(2, '0')}m` : `${Math.round(m)}m`)
const sevTone = (s: string): Tone => (s === 'critical' ? 'bad' : s === 'warning' ? 'warn' : s === 'healthy' ? 'ok' : 'brand')
const presence: Record<string, { text: string; tone: Tone }> = { now: { text: 'Active now', tone: 'ok' }, today: { text: 'Today', tone: 'brand' }, week: { text: 'This week', tone: 'neutral' }, idle: { text: 'Idle', tone: 'warn' }, never: { text: 'Never', tone: 'neutral' } }
const ts = (v?: string) => (v ? new Date(v).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' }) : '-')
const chg = (p?: number | null) => (p == null ? '' : `${p > 0 ? '+' : ''}${Math.round(p)}% vs previous`)

export function usageReport(o: any, users: any[], days: string, env?: string, author?: string): Report {
  const k = o.kpis
  const fail = k.failure_rate?.value ?? 0
  return {
    title: `Studio usage: last ${days} days`, kind: 'Usage report', env, author,
    subtitle: 'Measured from what people actually do (requests and working sessions), not just sign-ins.',
    verdict: { tone: fail >= 8 ? 'bad' : fail >= 4 ? 'warn' : 'ok', label: `${k.weekly_active?.value ?? 0} of ${k.weekly_active?.of ?? 0} accounts active this week`, headline: `${k.active_hours?.value ?? 0} active hours across ${k.active_hours?.sessions ?? 0} sessions; ${k.writes?.value ?? 0} changes`, detail: `Failure rate ${fail}% (${k.failure_rate?.failures ?? 0} of ${k.failure_rate?.requests ?? 0} requests)` },
    kpis: [
      { label: 'Active now', value: k.active_now?.value ?? 0, tone: 'ok' },
      { label: 'Active today', value: k.active_today?.value ?? 0 },
      { label: 'Active hours', value: k.active_hours?.value ?? 0, hint: chg(k.active_hours?.change_pct) },
      { label: 'Average session', value: min(k.active_hours?.avg_session_minutes) },
      { label: 'Changes', value: k.writes?.value ?? 0, hint: chg(k.writes?.change_pct) },
      { label: 'Failure rate', value: `${fail}%`, tone: fail >= 8 ? 'bad' : fail >= 4 ? 'warn' : 'ok', hint: `${k.failure_rate?.failed_sign_ins ?? 0} failed sign-ins` },
    ],
    sections: [
      { title: 'What the numbers say', intro: `Last ${days} days compared with the ${days} days before.`, blocks: (o.insights || []).map((i: any) => ({ type: 'callout' as const, tone: sevTone(i.severity), title: i.title, body: i.body })) },
      {
        title: 'Daily activity',
        blocks: [
          { type: 'chart', unit: ' people', points: (o.daily || []).map((d: any) => ({ label: d.date, value: d.users, tone: d.failures > d.requests * 0.08 ? 'warn' : 'brand' })), caption: 'Distinct people who did something each day. Amber days had more than 8% failed requests.' },
          { type: 'table', columns: ['Day', 'People', 'Active time', 'Sessions', 'Requests', 'Changes', 'Failures'], numeric: [1, 3, 4, 5, 6], rows: (o.daily || []).slice().reverse().filter((d: any) => d.requests).slice(0, 14).map((d: any) => [d.date, d.users, min(d.active_minutes), d.sessions, d.requests, d.writes, d.failures ? { text: d.failures, tone: 'bad' } : 0]) },
        ],
      },
      { title: 'When people work', blocks: [{ type: 'heatmap', rows: o.heatmap?.days || [], cols: Array.from({ length: 24 }, (_, h) => String(h).padStart(2, '0')), matrix: o.heatmap?.matrix || [], caption: o.heatmap?.peak ? `Busiest: ${o.heatmap.peak.day} ${String(o.heatmap.peak.hour).padStart(2, '0')}:00 (viewer's time).` : undefined }] },
      {
        title: 'Features and environments',
        blocks: [{ type: 'grid', blocks: [
          { type: 'bars', items: (o.features || []).map((f: any) => ({ label: f.feature, value: f.active_minutes, display: min(f.active_minutes), note: `${f.users} people · ${f.writes} changes${f.failures ? ` · ${f.failures} failed` : ''}`, tone: f.failures > f.requests * 0.1 ? 'warn' : 'brand' })) },
          { type: 'table', columns: ['Environment', 'Share', 'People', 'Changes', 'Failed'], numeric: [1, 2, 3, 4], rows: (o.envs || []).map((e: any) => [{ text: e.env, tone: e.env === 'PROD' ? 'bad' : e.env === 'QA' ? 'warn' : 'ok' }, `${e.share}%`, e.users, e.writes, e.failures]) },
        ] }],
      },
      {
        title: `People (${users.length})`,
        blocks: [{ type: 'table', columns: ['Person', 'Status', 'Last seen', 'Active 7d', `Active ${days}d`, 'Sessions', 'Changes', 'Error rate', 'Top feature'], numeric: [5, 6],
          rows: users.map((u) => [`${u.name} (${u.email})`, presence[u.presence] || u.presence, ts(u.last_seen), min(u.active_minutes_7d), min(u.active_minutes_30d), u.sessions_30d, u.writes_30d, { text: `${u.error_rate}%`, tone: u.error_rate >= 8 ? 'bad' : u.error_rate >= 4 ? 'warn' : 'ok' }, u.top_feature || '-']) }],
      },
    ],
  }
}

export function personReport(d: any, days: string, env?: string, author?: string): Report {
  const u = d.user
  const tl = d.timeline || []
  const failed = tl.filter((t: any) => t.failed)
  return {
    title: `Activity: ${u.name}`, kind: 'Person activity and requests report', env, author,
    subtitle: `${u.email} · ${u.role} · last ${days} days`,
    verdict: { tone: u.error_rate >= 8 ? 'bad' : u.error_rate >= 4 ? 'warn' : 'ok', label: (presence[u.presence] || { text: u.presence }).text, headline: `${min(u.active_minutes_30d)} active over ${u.sessions_30d} sessions on ${u.days_active_30d} days`, detail: `Last seen ${ts(u.last_seen)} in ${u.last_feature || '-'} (${u.last_env || '-'})` },
    kpis: [
      { label: 'Active time', value: min(u.active_minutes_30d), hint: `${min(u.active_minutes_7d)} in the last 7 days` },
      { label: 'Sessions', value: u.sessions_30d }, { label: 'Requests', value: u.requests_30d },
      { label: 'Changes', value: u.writes_30d }, { label: 'Failures', value: u.failures_30d, tone: u.failures_30d ? 'warn' : 'ok', hint: `${u.error_rate}% of requests` },
    ],
    sections: [
      { title: 'Active time per day', blocks: [{ type: 'chart', unit: ' min', points: (d.daily || []).map((x: any) => ({ label: x.date, value: x.active_minutes, tone: x.writes ? 'brand' : 'neutral' })), caption: 'Blue days include changes; grey days were read-only.' }] },
      { title: 'Where the time goes', blocks: [{ type: 'bars', items: (d.features || []).map((f: any) => ({ label: f.feature, value: f.active_minutes, display: min(f.active_minutes), note: `${f.share}%` })) }] },
      { title: `Sessions (${(d.sessions || []).length})`, intro: 'A session ends after more than 30 idle minutes.', blocks: [{ type: 'table', columns: ['Start', 'Length', 'Active', 'Requests', 'Changes', 'Failures', 'Features', 'Env', 'Browser'], numeric: [3, 4, 5], rows: (d.sessions || []).slice(0, 40).map((s: any) => [ts(s.start), min(s.minutes), min(s.active_minutes), s.requests, s.writes, s.failures ? { text: s.failures, tone: 'bad' } : 0, (s.features || []).join(', '), (s.envs || []).join(', '), s.browser || '']) }] },
      ...(failed.length ? [{ title: `Failed requests (${failed.length})`, blocks: [{ type: 'table' as const, columns: ['When', 'Request', 'Page', 'Env', 'Status'], numeric: [4], rows: failed.slice(0, 50).map((t: any) => [ts(t.ts), { text: `${t.method} ${t.route}`, mono: true }, t.feature, t.env || '', { text: t.status, tone: 'bad' as Tone }]) }] }] : []),
      { title: `Recent requests (${tl.length})`, blocks: [{ type: 'table', columns: ['When', 'Request', 'Feature', 'Env', 'Status', 'Time'], numeric: [4, 5], rows: tl.slice(0, 100).map((t: any) => [ts(t.ts), { text: `${t.method} ${t.route}`, mono: true }, t.feature, t.env || '', { text: t.status, tone: t.failed ? 'bad' : t.write ? 'brand' : 'ok' }, `${t.ms} ms`]) }] },
      { title: 'Their audit entries', blocks: [{ type: 'table', columns: ['When', 'What', 'Category', 'Target', 'Outcome'], rows: (d.audit || []).map((a: any) => [ts(a.ts), a.label, a.category, { text: a.target_text || '-', mono: true }, { text: a.outcome, tone: a.outcome === 'failure' ? 'bad' : 'ok' }]) }] },
    ],
  }
}

export const personRequestsCsv = (d: any) => ({
  columns: ['timestamp', 'method', 'route', 'page', 'feature', 'env', 'status', 'ms', 'write', 'failed'],
  rows: (d.timeline || []).map((t: any) => [t.ts, t.method, t.route, t.page, t.feature, t.env, t.status, t.ms, t.write, t.failed]),
})

export function auditTrailReport(items: any[], total: number, filters: string, env?: string, author?: string): Report {
  const count = (k: string) => { const m = new Map<string, number>(); items.forEach((i) => m.set(i[k] || '-', (m.get(i[k] || '-') || 0) + 1)); return [...m.entries()].sort((a, b) => b[1] - a[1]) }
  const failures = items.filter((i) => i.outcome === 'failure')
  return {
    title: 'Audit trail', kind: 'Audit trail report', env, author,
    subtitle: `${filters || 'No filters'} · ${items.length < total ? `first ${items.length} of ${total}` : `${total}`} entries`,
    verdict: { tone: failures.length ? 'warn' : 'ok', label: failures.length ? `${failures.length} failed action${failures.length === 1 ? '' : 's'}` : 'No failures', headline: `${items.length} entries by ${new Set(items.map((i) => i.user)).size} people` },
    kpis: [
      { label: 'Entries', value: total }, { label: 'People', value: new Set(items.map((i) => i.user)).size },
      { label: 'Config changes', value: items.filter((i) => i.category === 'Config change' || i.category === 'Bulk operation').length },
      { label: 'Failures', value: failures.length, tone: failures.length ? 'bad' : 'ok' },
    ],
    sections: [
      { title: 'At a glance', blocks: [{ type: 'grid', blocks: [
        { type: 'bars', items: count('category').map(([c, n]) => ({ label: c, value: n, tone: /fail/i.test(c) ? 'bad' : 'brand' })) },
        { type: 'bars', items: count('user').slice(0, 10).map(([c, n]) => ({ label: c, value: n })) },
      ] }] },
      ...(failures.length ? [{ title: 'Failures', blocks: [{ type: 'table' as const, columns: ['When', 'Who', 'What', 'Target', 'Details'], rows: failures.slice(0, 50).map((i) => [ts(i.ts), i.user, i.label, { text: i.target_text || '-', mono: true }, i.details || '']) }] }] : []),
      { title: 'Entries', blocks: [{ type: 'table', columns: ['When', 'Who', 'What', 'Category', 'Target', 'Env', 'Outcome'], rows: items.map((i) => [ts(i.ts), i.user, i.label, i.category, { text: i.target_text || '-', mono: true }, i.env || '-', { text: i.outcome === 'failure' ? 'Failed' : 'Succeeded', tone: i.outcome === 'failure' ? 'bad' : 'ok' }]) }] },
    ],
  }
}
