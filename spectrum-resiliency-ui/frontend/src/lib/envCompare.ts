// Cross-environment config compare: types and the pure helpers behind the page (visible rows, CSV, HTML).
// The diff itself is computed by the backend (POST /studio/configs/compare-env, SELECT-only reads).
import { csvRows, CSV_BOM } from './csv'

export type EnvSideInfo = { env: string; key: { workflow_nm: string; mapping_nm: string; job_nm: string }; connection?: string | null; last_upd?: string }
export type DiffStatus = 'added' | 'removed' | 'changed' | 'same'
export type DiffRow = { path: string; status: DiffStatus; left: unknown; right: unknown; env_expected: boolean }
export type EnvCompareResult = {
  left: EnvSideInfo; right: EnvSideInfo; rows: DiffRow[]
  summary: { total: number; same: number; added: number; removed: number; changed: number; differ: number; env_expected: number; differ_excluding_env: number }
}
export type ViewOpts = { ignoreEnv: boolean; onlyDiff: boolean }

export const show = (v: unknown): string => (v === undefined || v === null ? '' : typeof v === 'string' ? v : JSON.stringify(v))

/** Rows to display / export. "Ignore expected environment differences" hides bucket, keyring and recipient differences. */
export function visibleRows(r: EnvCompareResult, o: ViewOpts): DiffRow[] {
  return r.rows.filter((x) => !(o.onlyDiff && x.status === 'same') && !(o.ignoreEnv && x.env_expected))
}

/** Counts for the current view of the same result (so the toggle changes the numbers without a new request). */
export function viewSummary(r: EnvCompareResult, o: ViewOpts) {
  const rows = r.rows.filter((x) => !(o.ignoreEnv && x.env_expected))
  const n = (s: DiffStatus) => rows.filter((x) => x.status === s).length
  return { added: n('added'), removed: n('removed'), changed: n('changed'), same: n('same'), differ: rows.length - n('same') }
}

export function toCsv(r: EnvCompareResult, o: ViewOpts): string {
  const head = ['Key', 'Status', r.left.env, r.right.env, 'Expected environment difference']
  const body = visibleRows(r, o).map((x) => [x.path, x.status, show(x.left), show(x.right), x.env_expected ? 'yes' : ''])
  return CSV_BOM + csvRows([head, ...body])
}

const esc = (s: string) => s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;')

export function toHtml(r: EnvCompareResult, o: ViewOpts): string {
  const s = viewSummary(r, o)
  const name = (x: EnvSideInfo) => `${esc(x.env)}: ${esc(x.key.mapping_nm)}`
  const rows = visibleRows(r, o).map((x) =>
    `<tr class="${x.status}"><td>${esc(x.path)}</td><td>${x.status}</td><td>${esc(show(x.left))}</td><td>${esc(show(x.right))}</td></tr>`).join('')
  return `<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Config compare ${esc(r.left.env)} vs ${esc(r.right.env)}</title>
<style>body{font:14px system-ui,sans-serif;margin:24px;color:#14202b}table{border-collapse:collapse;width:100%}
td,th{border:1px solid #cfd8e0;padding:4px 8px;text-align:left;vertical-align:top;overflow-wrap:anywhere}th{background:#eef3f7}
tr.added td{background:#e6f6ec}tr.removed td{background:#fdecec}tr.changed td{background:#fff6dd}td:first-child{font-family:ui-monospace,monospace}</style></head><body>
<h2>${name(r.left)} &rarr; ${name(r.right)}</h2>
<p>${s.added} added, ${s.removed} removed, ${s.changed} changed, ${s.same} identical${o.ignoreEnv ? ' (expected environment differences hidden)' : ''}.</p>
<table><thead><tr><th>Key</th><th>Status</th><th>${esc(r.left.env)}</th><th>${esc(r.right.env)}</th></tr></thead><tbody>${rows}</tbody></table></body></html>`
}
