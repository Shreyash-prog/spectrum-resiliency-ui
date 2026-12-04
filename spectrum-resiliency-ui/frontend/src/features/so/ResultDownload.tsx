// Download what a query returned: a well-formatted, coloured Excel file, a CSV, a self-contained HTML page, a PDF, a PowerPoint or a Word file.
// Excel, HTML, PDF, PowerPoint and Word are built on request by the export service and streamed back (nothing is kept on the server unless asked);
// CSV is made in the browser. Cells that start with = + - @ are written as text so a spreadsheet never runs them.
import { useEffect, useRef, useState } from 'react'
import { Download, FileSpreadsheet, FileText, Loader2, Presentation, Table2 } from 'lucide-react'
import { toast } from 'sonner'
import { apiBlob } from '@/lib/api'
import { downloadBlob } from '@/lib/utils'
import { useChartPalette } from '@/lib/chartPalettes'
import { CSV_BOM, csvRows } from '@/lib/csv'

export type QueryResult = { query_id: string; columns: string[]; rows: unknown[][]; row_count: number; truncated: boolean; elapsed_ms: number; source: string; tables: string[] }

export const resultCsv = (r: Pick<QueryResult, 'columns' | 'rows'>) => csvRows([r.columns, ...r.rows])
export const resultFileStem = (r: Pick<QueryResult, 'query_id'>) => `query_${String(r.query_id).replace(/[^A-Za-z0-9_-]/g, '')}`

/** The request the export service takes: one table with the rows, and the query behind it. */
export function exportBody(r: QueryResult, sql: string, o: { palette: string; dark: boolean; env?: string }) {
  return {
    title: `Query result ${r.query_id}`,
    subtitle: `${r.row_count} rows${r.truncated ? ' (row cap reached)' : ''} · ${r.elapsed_ms} ms · ${r.source}`,
    tables: [{ name: 'Result', columns: r.columns, rows: r.rows, caption: r.tables.join(', ') }],
    kpis: [{ label: 'Rows', value: String(r.row_count) }, { label: 'Time', value: `${r.elapsed_ms} ms` }, { label: 'Columns', value: String(r.columns.length) }],
    queries: [{ query_id: r.query_id, purpose: 'SQL analysis', sql, env: o.env || '', db: r.source, row_count: r.row_count }],
    palette: o.palette, theme: o.dark ? 'dark' : 'light', filename: resultFileStem(r),
  }
}

const FORMATS = [
  { id: 'xlsx', label: 'Excel', hint: 'Coloured header, banded rows, filters, the query on its own sheet', Icon: FileSpreadsheet, ext: 'xlsx' },
  { id: 'csv', label: 'CSV', hint: 'Plain values, opens anywhere', Icon: Table2, ext: 'csv' },
  { id: 'html', label: 'HTML page', hint: 'Sortable table, light and dark, works offline', Icon: FileText, ext: 'html' },
  { id: 'pdf', label: 'PDF', hint: 'Print-ready', Icon: FileText, ext: 'pdf' },
  { id: 'pptx', label: 'PowerPoint', hint: 'The table on slides', Icon: Presentation, ext: 'pptx' },
  { id: 'docx', label: 'Word', hint: 'An editable report', Icon: FileText, ext: 'docx' },
] as const

export function ResultDownload({ result, sql }: { result: QueryResult; sql: string }) {
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState<string>('')
  const box = useRef<HTMLDivElement>(null)
  const { palette } = useChartPalette()
  useEffect(() => {
    if (!open) return
    const off = (e: MouseEvent) => { if (!box.current?.contains(e.target as Node)) setOpen(false) }
    const esc = (e: KeyboardEvent) => { if (e.key === 'Escape') setOpen(false) }
    document.addEventListener('mousedown', off); document.addEventListener('keydown', esc)
    return () => { document.removeEventListener('mousedown', off); document.removeEventListener('keydown', esc) }
  }, [open])
  const go = async (f: (typeof FORMATS)[number]) => {
    setBusy(f.id)
    try {
      const stem = resultFileStem(result)
      if (f.id === 'csv') downloadBlob(`${stem}.csv`, new Blob([CSV_BOM + resultCsv(result)], { type: 'text/csv;charset=utf-8' }))
      else {
        const dark = document.documentElement.classList.contains('dark')
        const blob = await apiBlob(`/copilot/export/${f.id}`, { body: exportBody(result, sql, { palette: palette.id, dark }) })
        downloadBlob(`${stem}.${f.ext}`, blob)
      }
      toast.success(`${f.label} downloaded`, { description: result.truncated ? `The ${result.row_count} rows shown (the row cap was reached).` : `${result.row_count} rows.` })
      setOpen(false)
    } catch (e) { toast.error((e as Error).message || 'The download failed') } finally { setBusy('') }
  }
  return (
    <div className="relative" ref={box}>
      <button type="button" onClick={() => setOpen(!open)} aria-expanded={open} aria-haspopup="menu" data-testid="result-download"
        className="inline-flex min-h-[44px] items-center gap-2 rounded-full border border-line bg-surface px-3.5 text-[12.5px] font-semibold text-ink-2 hover:text-ink cursor-pointer">
        <Download className="h-4 w-4" aria-hidden />Download
      </button>
      {open && (
        <div role="menu" aria-label="Download the result" className="absolute right-0 z-30 mt-2 w-72 rounded-2xl border border-line bg-surface p-1.5 shadow-lg">
          {FORMATS.map((f) => (
            <button key={f.id} type="button" role="menuitem" onClick={() => void go(f)} disabled={!!busy} data-testid={`download-${f.id}`}
              className="flex min-h-[44px] w-full items-start gap-2.5 rounded-xl px-2.5 py-2 text-left hover:bg-hover disabled:opacity-60 cursor-pointer">
              {busy === f.id ? <Loader2 className="mt-0.5 h-4 w-4 animate-spin text-ink-3" aria-hidden /> : <f.Icon className="mt-0.5 h-4 w-4 text-brand-600" aria-hidden />}
              <span className="min-w-0"><span className="block text-[13px] font-semibold text-ink">{f.label}</span><span className="block text-[11.5px] text-ink-3">{f.hint}</span></span>
            </button>))}
          {result.truncated && <p className="px-2.5 pb-1.5 pt-1 text-[11.5px] text-ink-3">The row cap was reached, so the file holds the {result.row_count} rows shown.</p>}
        </div>)}
    </div>
  )
}
