// Copy an answer: as Markdown (trust labels and citations kept as text), as plain text, or its tables as TSV/CSV for pasting into Excel.
// One helper for the answer's Copy button, the focus-mode bar and every table or code block, so they all copy the same thing.
import { copyText } from '@/lib/utils'

export type CopyFormat = 'markdown' | 'plain' | 'tsv' | 'csv'

const TAG = /\{(verified|inferred|open)\}/gi
/** The answer as Markdown: the {verified} {inferred} {open} marks become [verified] etc. so they survive pasting anywhere; tables and citations are unchanged. */
export const answerMarkdown = (text: string): string => (text || '').replace(TAG, (_m, k: string) => `[${k.toLowerCase()}]`).replace(/[ \t]+$/gm, '').trim()

const isRow = (l: string) => /^\s*\|.*\|\s*$/.test(l)
const isSep = (l: string) => /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/.test(l)
const cells = (r: string) => r.trim().replace(/^\||\|$/g, '').split('|').map((c) => c.trim())
const stripInline = (s: string) => s.replace(/\*\*([^*]+)\*\*/g, '$1').replace(/\*([^*\s][^*]*)\*/g, '$1').replace(/`([^`]+)`/g, '$1')

/** Every Markdown table in the text, as rows (header first). Code fences are skipped. */
export function markdownTables(md: string): string[][][] {
  const lines = (md || '').split('\n'), out: string[][][] = []
  let fence = false
  for (let i = 0; i < lines.length; i++) {
    if (/^\s*```/.test(lines[i])) { fence = !fence; continue }
    if (fence || !isRow(lines[i]) || !isSep(lines[i + 1] || '')) continue
    const rows = [cells(lines[i]).map(stripInline)]
    i += 2
    while (i < lines.length && isRow(lines[i])) rows.push(cells(lines[i++]).map(stripInline))
    i--
    out.push(rows)
  }
  return out
}

const tsvCell = (c: string) => c.replace(/[\t\r\n]+/g, ' ')
const csvCell = (c: string) => (/[",\n\r]/.test(c) ? `"${c.replace(/"/g, '""')}"` : c)
const guard = (c: string) => (/^[=+\-@]/.test(c) && !/^[-+]?\d+(\.\d+)?%?$/.test(c) ? `'${c}` : c)       // a pasted cell starting with = + - @ must not run as a formula
export const tablesTSV = (md: string): string => markdownTables(md).map((t) => t.map((r) => r.map((c) => tsvCell(guard(c))).join('\t')).join('\n')).join('\n\n')
export const tablesCSV = (md: string): string => markdownTables(md).map((t) => t.map((r) => r.map((c) => csvCell(guard(c))).join(',')).join('\n')).join('\n\n')

/** The answer without Markdown marks: bold and code marks dropped, tables as tab-separated rows, fences removed (their content kept). */
export function plainText(md: string): string {
  const lines = answerMarkdown(md).split('\n'), out: string[] = []
  let fence = false
  for (let i = 0; i < lines.length; i++) {
    const l = lines[i]
    if (/^\s*```/.test(l)) { fence = !fence; continue }
    if (fence) { out.push(l); continue }
    if (isRow(l) && isSep(lines[i + 1] || '')) {
      out.push(cells(l).map(stripInline).join('\t')); i++
      while (i + 1 < lines.length && isRow(lines[i + 1])) out.push(cells(lines[++i]).map(stripInline).join('\t'))
      continue
    }
    out.push(stripInline(l.replace(/^\s*#{1,6}\s+/, '')))
  }
  return out.join('\n').replace(/\n{3,}/g, '\n\n')
}

export function copyBody(text: string, format: CopyFormat): string {
  if (format === 'plain') return plainText(text)
  if (format === 'tsv') return tablesTSV(text)
  if (format === 'csv') return tablesCSV(text)
  return answerMarkdown(text)
}

/** Copy an answer in the chosen format. Works on plain http too (copyText falls back to a hidden textarea). `ok` is false when there was nothing to copy. */
export async function copyAnswer(turn: { text: string }, format: CopyFormat = 'markdown'): Promise<{ ok: boolean; text: string; empty: boolean }> {
  const text = copyBody(turn?.text || '', format)
  if (!text.trim()) return { ok: false, text, empty: true }
  return { ok: await copyText(text), text, empty: false }
}
