// One CSV writer for every download. Rules: RFC 4180 quoting (comma, quote, CR and LF), a UTF-8 BOM so Excel reads accents, CRLF between rows,
// and no cell that a spreadsheet could run as a formula: text that starts with = + - @ TAB or CR gets a leading apostrophe. Real numbers stay numbers
// (a negative amount is not a formula), whether they arrive as numbers or as numeric strings.
export const CSV_BOM = '﻿'
const NUMBER = /^[+-]?\d+(\.\d+)?([eE][+-]?\d+)?$/
/** True when the text could be taken for a formula by a spreadsheet. */
export const formulaRisk = (s: string): boolean => /^[=+\-@\t\r]/.test(s) && !NUMBER.test(s)

export function csvCell(v: unknown, quoteAll = false): string {
  let s = v == null ? '' : typeof v === 'object' ? JSON.stringify(v) : String(v)
  if (typeof v !== 'number' && formulaRisk(s)) s = `'${s}`
  return quoteAll || /[",\n\r]/.test(s) || /^\s|\s$/.test(s) ? `"${s.replace(/"/g, '""')}"` : s
}
/** Rows of cells -> CSV text (no BOM; add CSV_BOM when writing a file). */
export const csvRows = (rows: unknown[][], quoteAll = false): string => rows.map((r) => r.map((c) => csvCell(c, quoteAll)).join(',')).join('\r\n')
