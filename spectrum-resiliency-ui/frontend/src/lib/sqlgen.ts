// Oracle DML generator for INFA_PROCESS_METADATA_CFG rows.
//
// CONFIG_JSON is a CLOB. A SQL string literal is limited to 4000 bytes, so
// longer documents are written as TO_CLOB('chunk') || TO_CLOB('chunk') ...
// with each chunk at most `chunkSize` characters (default 3999) *and* bytes,
// never splitting an escaped quote ('') or a surrogate pair.
/* eslint-disable @typescript-eslint/no-explicit-any */

export type SqlRow = {
  workflow_nm: string
  mapping_nm: string
  job_nm: string
  subject_area?: string | null
  is_active?: string | null
  start_time?: string | null
  end_time?: string | null
  config: any
  table?: string
}
export type SqlKind = 'insert' | 'update' | 'delete' | 'merge'
export type SqlOptions = {
  table: string
  chunkSize?: number
  commit?: boolean
  defineOff?: boolean
  header?: string
  rollbackScript?: boolean
}

const enc = new TextEncoder()
const bytes = (s: string) => enc.encode(s).length

/** Serialise like the backend (Python json.dumps indent=2, ensure_ascii). */
export function configText(cfg: any): string {
  return JSON.stringify(cfg, null, 2).replace(/[\u007f-￿]/g, (c) => '\\u' + c.charCodeAt(0).toString(16).padStart(4, '0'))
}

export const q = (s: string) => `'${s.replace(/'/g, "''")}'`

/** Split text into escaped literal bodies of at most `limit` chars/bytes. */
export function chunkLiteral(text: string, limit = 3999): string[] {
  if (limit < 2) throw new Error('chunk size must be >= 2')
  const chunks: string[] = []
  let cur = ''
  let curBytes = 0
  const chars = Array.from(text)                       // code points: no surrogate splits
  for (const ch of chars) {
    const piece = ch === "'" ? "''" : ch
    const pb = bytes(piece)
    if (cur.length + piece.length > limit || curBytes + pb > limit) {
      chunks.push(cur)
      cur = ''
      curBytes = 0
    }
    cur += piece
    curBytes += pb
  }
  if (cur || !chunks.length) chunks.push(cur)
  return chunks
}

export function clobExpr(text: string, limit = 3999, indent = '    '): string {
  const chunks = chunkLiteral(text, limit)
  if (chunks.length === 1) return `TO_CLOB('${chunks[0]}')`
  return chunks.map((c, i) => `${i ? indent + '|| ' : ''}TO_CLOB('${c}')`).join('\n')
}

export function dateExpr(v?: string | null): string {
  if (!v) return 'NULL'
  const s = String(v).replace('T', ' ').slice(0, 19)
  const full = s.length === 10 ? `${s} 00:00:00` : s.length === 16 ? `${s}:00` : s
  return `TO_DATE('${full}', 'YYYY-MM-DD HH24:MI:SS')`
}

// "= NULL" never matches in Oracle, so an empty key part becomes IS NULL
const eqKey = (col: string, v?: string | null) => (v == null || v === '' ? `${col} IS NULL` : `${col} = ${q(v)}`)
const where = (r: SqlRow) =>
  `${eqKey('WORKFLOW_NM', r.workflow_nm)} AND ${eqKey('MAPPING_NM', r.mapping_nm)} AND ${eqKey('JOB_NM', r.job_nm)}`

export function statement(kind: SqlKind, r: SqlRow, o: SqlOptions): string {
  const t = r.table || o.table
  const limit = o.chunkSize || 3999
  const cj = () => clobExpr(configText(r.config), limit, '      ')
  const sa = r.subject_area ? q(r.subject_area) : 'NULL'
  const ia = q(r.is_active || 'Y')
  const tag = `-- ${r.workflow_nm} | ${r.mapping_nm} | ${r.job_nm}`
  if (kind === 'delete') return `${tag}\nDELETE FROM ${t}\n WHERE ${where(r)};`
  if (kind === 'insert') {
    return `${tag}\nINSERT INTO ${t}\n  (WORKFLOW_NM, MAPPING_NM, JOB_NM, SUBJECT_AREA, IS_ACTIVE, START_TIME, END_TIME, RUN_ID, CONFIG_JSON, CREATE_DTTM, LAST_UPD_DTTM)\nVALUES\n  (${q(r.workflow_nm)}, ${q(r.mapping_nm)}, ${q(r.job_nm)}, ${sa}, ${ia}, ${dateExpr(r.start_time)}, ${dateExpr(r.end_time)}, NULL,\n      ${cj()},\n   SYSTIMESTAMP, SYSTIMESTAMP);`
  }
  if (kind === 'update') {
    return `${tag}\nUPDATE ${t}\n   SET SUBJECT_AREA = ${sa},\n       IS_ACTIVE = ${ia},\n       START_TIME = ${dateExpr(r.start_time)},\n       END_TIME = ${dateExpr(r.end_time)},\n       CONFIG_JSON =\n      ${cj()},\n       LAST_UPD_DTTM = SYSTIMESTAMP\n WHERE ${where(r)};`
  }
  // merge (upsert)
  return `${tag}\nMERGE INTO ${t} T\nUSING (SELECT ${q(r.workflow_nm)} AS WORKFLOW_NM, ${q(r.mapping_nm)} AS MAPPING_NM, ${q(r.job_nm)} AS JOB_NM FROM DUAL) S\n   ON (T.WORKFLOW_NM = S.WORKFLOW_NM AND (T.MAPPING_NM = S.MAPPING_NM OR (T.MAPPING_NM IS NULL AND S.MAPPING_NM IS NULL)) AND (T.JOB_NM = S.JOB_NM OR (T.JOB_NM IS NULL AND S.JOB_NM IS NULL)))\n WHEN MATCHED THEN UPDATE SET\n       T.SUBJECT_AREA = ${sa}, T.IS_ACTIVE = ${ia},\n       T.START_TIME = ${dateExpr(r.start_time)}, T.END_TIME = ${dateExpr(r.end_time)},\n       T.CONFIG_JSON =\n      ${cj()},\n       T.LAST_UPD_DTTM = SYSTIMESTAMP\n WHEN NOT MATCHED THEN INSERT\n  (WORKFLOW_NM, MAPPING_NM, JOB_NM, SUBJECT_AREA, IS_ACTIVE, START_TIME, END_TIME, RUN_ID, CONFIG_JSON, CREATE_DTTM, LAST_UPD_DTTM)\n VALUES\n  (S.WORKFLOW_NM, S.MAPPING_NM, S.JOB_NM, ${sa}, ${ia}, ${dateExpr(r.start_time)}, ${dateExpr(r.end_time)}, NULL,\n      ${cj()},\n   SYSTIMESTAMP, SYSTIMESTAMP);`
}

export function script(kind: SqlKind, rows: SqlRow[], o: SqlOptions): string {
  const lines: string[] = []
  const now = new Date().toISOString().replace('T', ' ').slice(0, 19)
  lines.push('-- ============================================================')
  lines.push(`-- Spectrum Resiliency Studio - ${kind.toUpperCase()} script`)
  lines.push(`-- Generated ${now}  |  ${rows.length} row(s)  |  CLOB chunk ${o.chunkSize || 3999} chars`)
  if (o.header) for (const h of o.header.split('\n')) lines.push(`-- ${h}`)
  lines.push('-- ============================================================')
  if (o.defineOff !== false) lines.push('SET DEFINE OFF;')
  lines.push('')
  for (const r of rows) {
    lines.push(statement(kind, r, o))
    lines.push('')
  }
  if (o.commit !== false) lines.push('COMMIT;')
  return lines.join('\n') + '\n'
}

export function longestLine(sql: string): number {
  return sql.split('\n').reduce((m, l) => Math.max(m, l.length), 0)
}
