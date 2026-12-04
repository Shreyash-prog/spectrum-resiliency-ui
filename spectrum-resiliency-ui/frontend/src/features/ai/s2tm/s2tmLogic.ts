// Pure logic for the S2TM screen: the findings work queue and the step summaries. No React, so it is unit-tested.
export type Finding = { id: string; severity: string; type: string; where: string; target: string; message: string; evidence: string; recommendation: string; source: string; verified?: boolean; why_unverified?: string }
export type FState = { status: 'open' | 'fixed' | 'dismissed'; reason?: string; fix?: string; ticket?: string }
export type FMap = Record<string, FState>
export const SEVERITIES = ['critical', 'high', 'medium', 'low'] as const
export const fid = (f: Finding) => `${f.source}:${f.id}`
export const stateOf = (m: FMap, f: Finding): FState => m[fid(f)] || { status: 'open' }
export const isResolved = (m: FMap, f: Finding) => stateOf(m, f).status !== 'open'

export type Filter = { severity: string[]; status: 'all' | 'open' | 'resolved'; unverified: boolean }
export const NO_FILTER: Filter = { severity: [], status: 'all', unverified: false }

export function filterFindings(fs: Finding[], m: FMap, f: Filter): Finding[] {
  return fs.filter((x) => (!f.severity.length || f.severity.includes(x.severity))
    && (f.status === 'all' || (f.status === 'open') === !isResolved(m, x))
    && (!f.unverified || x.verified === false))
}

export function counts(fs: Finding[], m: FMap) {
  const resolved = fs.filter((f) => isResolved(m, f)).length
  const by = Object.fromEntries(SEVERITIES.map((s) => [s, fs.filter((f) => f.severity === s).length])) as Record<string, number>
  return { total: fs.length, resolved, open: fs.length - resolved, by, unverified: fs.filter((f) => f.verified === false).length, text: `${resolved} of ${fs.length} resolved` }
}

export type Group = { key: string; label: string; items: Finding[] }
export function groupFindings(fs: Finding[], by: 'none' | 'table' | 'type'): Group[] {
  if (by === 'none') return [{ key: 'all', label: '', items: fs }]
  const g = new Map<string, Finding[]>()
  for (const f of fs) {
    const k = by === 'table' ? (f.target || '').split('.').slice(0, 2).join('.') || 'Document-wide' : f.type.replace(/_/g, ' ')
    g.set(k, [...(g.get(k) || []), f])
  }
  return [...g.entries()].sort((a, b) => b[1].length - a[1].length).map(([key, items]) => ({ key, label: key, items }))
}

/** Bulk actions: returns the next map. Dismissing needs a reason; the reason is what the audit trail shows. */
export function bulk(m: FMap, ids: string[], action: 'fixed' | 'dismissed' | 'open', extra: { reason?: string; ticket?: string } = {}): FMap {
  if (action === 'dismissed' && !(extra.reason || '').trim()) throw new Error('A reason is needed to dismiss a finding.')
  const next = { ...m }
  for (const id of ids) next[id] = action === 'open' ? { status: 'open' } : { ...(m[id] || {}), status: action, ...extra }
  return next
}

/** Findings the person chose to fix become the checklist of workbook improvements. */
export const improvements = (fs: Finding[], m: FMap) => fs.filter((f) => stateOf(m, f).status === 'fixed').map((f) => ({ id: fid(f), where: f.where, target: f.target, change: stateOf(m, f).fix || f.recommendation }))

export type Cond = { column: string; kind: string; op: string; values: string[]; use_period?: boolean; align?: string; fmt?: string }
export const OP_LABEL: Record<string, string> = { between: 'is between', eq: 'is', gte: 'is on or after', lte: 'is on or before', in_list: 'is one of', last_days: 'is within the last … days' }
export const needs = (op: string) => (op === 'between' ? 2 : op === 'in_list' ? 0 : 1)
export function newCond(col: { name: string; kind: string }, used = false): Cond {
  return { column: col.name, kind: col.kind, op: used ? 'between' : 'between', values: ['', ''], use_period: false, align: 'none' }
}
/** A condition is ready when every value it needs is a date (or digits for a number column), or the period supplies them. */
export function condReady(c: Cond): boolean {
  if (c.use_period) return true
  const ok = (v: string) => /^\d{4}-\d{2}-\d{2}$/.test(v) || (c.kind.startsWith('number') && /^\d{4,8}$/.test(v))
  if (c.op === 'last_days') return /^\d+$/.test(c.values[0] || '') && +c.values[0] > 0 && +c.values[0] <= 3660
  if (c.op === 'in_list') return c.values.filter(Boolean).length > 0 && c.values.filter(Boolean).every(ok)
  return c.values.slice(0, needs(c.op)).every(ok)
}

export type StepId = 0 | 1 | 2 | 3
export const STEPS = ['Upload and connect', 'Review findings', 'Review SQL and approve', 'Run and report'] as const
export function stepSummary(i: StepId, s: { file?: string; rows: number; coverage?: string; counts?: ReturnType<typeof counts>; statements: number; valid: boolean; approvedBy?: string; pass: number; fail: number }): string {
  if (i === 0) return s.file ? `${s.file} · ${s.rows} mapping rows${s.coverage ? ` · ${s.coverage}` : ''}` : ''
  if (i === 1) return s.counts ? `${s.counts.text}${s.counts.unverified ? ` · ${s.counts.unverified} unverified` : ''}` : ''
  if (i === 2) return s.statements ? `${s.statements} statements${s.valid ? ' · all valid' : ''}${s.approvedBy ? ` · approved by ${s.approvedBy}` : ''}` : ''
  return s.pass + s.fail ? `${s.pass} passed · ${s.fail} failed` : ''
}


/** "Apply the same filter to the source table": only conditions whose column the source table is known to have are copied. */
export function copyToSource<T extends { column?: string }>(conds: T[], sourceColumns: string[] | undefined): { copied: T[]; skipped: string[] } {
  const have = new Set((sourceColumns || []).map((c) => c.toUpperCase()))
  const copied = conds.filter((c) => have.has(String(c.column || '').toUpperCase()))
  return { copied, skipped: conds.filter((c) => !copied.includes(c)).map((c) => String(c.column || '')) }
}
