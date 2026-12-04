// Answer-level downloads: the PDF / Excel / Word / PowerPoint / HTML of THE ANSWER ITSELF (its text, tables, charts and the queries behind it),
// built by the export service. It does not send a new question to the agent, so it works the same with or without Claude and never says
// "I couldn't find a table". The file is also kept for 2 days (same registry as every generated file) so a download card stays in the chat.
import { useEffect, useRef, useState } from 'react'
import { ChevronDown, FileText, Loader2 } from 'lucide-react'
import { toast } from 'sonner'
import { ApiError, apiFile } from '@/lib/api'
import { downloadBlob } from '@/lib/utils'
import { useChartPalette } from '@/lib/chartPalettes'

export type ExportCard = { report_id: string; title: string; url: string; format: string }
type Tbl = { title?: string; query_id?: string; columns: string[]; rows: unknown[][] }
export type ExportSource = {
  text: string
  tables: Tbl[]
  charts: unknown[]
  answer?: { tables?: Tbl[]; charts?: unknown[]; provenance?: { query_id: string; purpose: string; sql: string; env: string; source: string; rows: number; elapsed_ms: number }[]; env?: string } | null
}

export const EXPORT_FORMATS = [
  { id: 'pdf', label: 'PDF report', ext: 'pdf' },
  { id: 'xlsx', label: 'Excel', ext: 'xlsx' },
  { id: 'docx', label: 'Word', ext: 'docx' },
  { id: 'pptx', label: 'PowerPoint', ext: 'pptx' },
  { id: 'html', label: 'HTML page', ext: 'html' },
] as const
export type ExportFormat = (typeof EXPORT_FORMATS)[number]['id']

/** The format a person asked for in words ("send me an Excel", "as slides", "the html"); a PDF when they only said document or report. */
export function guessFormat(question: string): ExportFormat {
  const q = (question || '').toLowerCase()
  if (/\b(excel|xlsx|spreadsheet|workbook)\b/.test(q)) return 'xlsx'
  if (/\b(word|docx)\b/.test(q)) return 'docx'
  if (/\b(powerpoint|pptx|slides?|deck)\b/.test(q)) return 'pptx'
  if (/\bhtml\b/.test(q)) return 'html'
  return 'pdf'
}

/** A title from the answer: its first markdown heading, else its first sentence, else the question. */
export function answerTitle(text: string, question = ''): string {
  const h = /^\s{0,3}#{1,3}\s+(.+?)\s*#*\s*$/m.exec(text || '')
  const first = (text || '').replace(/[#*_`>|]/g, ' ').split(/(?<=[.!?])\s|\n/).map((s) => s.trim()).find((s) => s.length > 3)
  const raw = (h?.[1] || first || question || 'Analysis').replace(/\s+/g, ' ').trim()
  return raw.length > 90 ? `${raw.slice(0, 87)}...` : raw
}

const uniqTables = (tables: Tbl[]) => {
  const seen = new Set<string>()
  return tables.filter((t) => { const k = `${t.title}|${t.columns.join(',')}|${t.rows.length}`; if (seen.has(k)) return false; seen.add(k); return true })
}

/** The request body of POST /copilot/export/{format} for this answer. Charts are optional: the caller drops them if the service refuses a shape. */
export function answerExportBody(src: ExportSource, o: { palette: string; dark: boolean; question?: string; env?: string; withCharts?: boolean }) {
  const a = src.answer
  const tables = uniqTables([...(a?.tables || []), ...src.tables]).filter((t) => Array.isArray(t.columns) && Array.isArray(t.rows) && t.columns.length)
  const title = answerTitle(src.text, o.question)
  return {
    title,
    subtitle: [o.env || a?.env, new Date().toISOString().slice(0, 10)].filter(Boolean).join(' · '),
    markdown: src.text || '',
    tables: tables.map((t, i) => ({ name: t.title || `Table ${i + 1}`, caption: t.query_id ? `Query ${t.query_id}` : '', columns: t.columns, rows: t.rows })),
    charts: o.withCharts === false ? [] : [...(a?.charts || []), ...src.charts],
    queries: (a?.provenance || []).map((p) => ({ query_id: p.query_id, purpose: p.purpose, sql: p.sql, env: p.env, db: p.source, row_count: p.rows, elapsed_ms: p.elapsed_ms })),
    palette: o.palette, theme: o.dark ? 'dark' : 'light', filename: title.replace(/[^A-Za-z0-9]+/g, '_').replace(/^_+|_+$/g, '').slice(0, 60) || 'analysis', persist: true,
  }
}

export const hasExportable = (src: ExportSource) => !!(src.text || '').trim() || src.tables.length > 0 || !!src.answer?.tables?.length

/** Build the file (and keep it for 2 days). `download: false` only returns the card (used when a file was asked for in words and the page makes it by itself). */
export async function exportAnswer(src: ExportSource, fmt: ExportFormat, o: { palette: string; dark: boolean; question?: string; env?: string; download?: boolean }): Promise<ExportCard> {
  const ext = EXPORT_FORMATS.find((f) => f.id === fmt)!.ext
  const call = (withCharts: boolean) => apiFile(`/copilot/export/${fmt}`, { body: answerExportBody(src, { ...o, withCharts }) })
  let res
  try { res = await call(true) } catch (e) {
    // a chart shape the service cannot draw must not cost the person the whole file: the text and tables still go
    if (e instanceof ApiError && e.status === 422 && /chart/i.test(e.message)) res = await call(false)
    else throw e
  }
  const body = answerExportBody(src, { ...o, withCharts: false })
  if (o.download !== false) downloadBlob(`${body.filename}.${ext}`, res.blob)
  return { report_id: res.headers.get('X-Report-Id') || `local-${Date.now()}`, title: body.title, url: res.headers.get('X-Report-Url') || '', format: fmt }
}

export function ExportCards({ cards }: { cards: ExportCard[] }) {
  return <>{cards.filter((c) => c.url).map((f) => (
    <a key={f.report_id} href={f.url} className="flex items-center gap-3 rounded-lg border border-line p-3 hover:bg-sunken" download data-testid="export-card">
      <FileText className="h-5 w-5 text-brand-600" aria-hidden />
      <span className="flex-1"><span className="block text-[13px] font-semibold">{f.title}</span>
        <span className="text-[12px] text-ink-3">{f.format.toUpperCase()} · made from this answer · Kept for 2 days, then deleted. Download it before then.</span></span>
    </a>))}</>
}

export function AnswerExport({ src, question, env, onCard, onDesigned }: { src: ExportSource; question?: string; env?: string; onCard: (c: ExportCard) => void; onDesigned?: () => void }) {
  const { palette } = useChartPalette()
  const [busy, setBusy] = useState<ExportFormat | ''>('')
  const [open, setOpen] = useState(false)
  const box = useRef<HTMLSpanElement>(null)
  useEffect(() => {
    if (!open) return
    const off = (e: MouseEvent) => { if (!box.current?.contains(e.target as Node)) setOpen(false) }
    const esc = (e: KeyboardEvent) => { if (e.key === 'Escape') setOpen(false) }
    document.addEventListener('mousedown', off); document.addEventListener('keydown', esc)
    return () => { document.removeEventListener('mousedown', off); document.removeEventListener('keydown', esc) }
  }, [open])
  const go = async (fmt: ExportFormat) => {
    if (busy) return
    setBusy(fmt); setOpen(false)
    try {
      const card = await exportAnswer(src, fmt, { palette: palette.id, dark: document.documentElement.classList.contains('dark'), question, env })
      onCard(card)
      toast.success(`${EXPORT_FORMATS.find((f) => f.id === fmt)!.label} downloaded`, { description: 'Built from this answer: its text, tables, charts and the queries behind it.' })
    } catch (e) { toast.error((e as Error).message || 'The file could not be built') } finally { setBusy('') }
  }
  const chip = 'clay-btn inline-flex items-center gap-1 px-3 py-1 text-[12px] font-semibold text-ink cursor-pointer disabled:opacity-60'
  const ok = hasExportable(src)
  return (
    <>
      <button type="button" disabled={!ok || !!busy} onClick={() => void go('pdf')} data-testid="report-pdf" className={chip}>
        {busy === 'pdf' ? <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden /> : <FileText className="h-3.5 w-3.5" aria-hidden />}PDF report</button>
      <button type="button" disabled={!ok || !!busy} onClick={() => void go('xlsx')} data-testid="report-xlsx" className={chip}>
        {busy === 'xlsx' ? <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden /> : <FileText className="h-3.5 w-3.5" aria-hidden />}Excel</button>
      <span className="relative" ref={box}>
        <button type="button" disabled={!ok || !!busy} onClick={() => setOpen(!open)} aria-expanded={open} aria-haspopup="menu" data-testid="report-more" className={chip} title="Word, PowerPoint, HTML">
          More<ChevronDown className="h-3.5 w-3.5" aria-hidden /></button>
        {open && (
          <div role="menu" aria-label="More formats" className="absolute bottom-full left-0 z-30 mb-1 w-60 rounded-xl border border-line bg-surface p-1.5 shadow-lg">
            {EXPORT_FORMATS.filter((f) => f.id !== 'pdf' && f.id !== 'xlsx').map((f) => (
              <button key={f.id} type="button" role="menuitem" onClick={() => void go(f.id)} data-testid={`report-${f.id}`}
                className="flex min-h-[40px] w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-left text-[13px] font-semibold text-ink hover:bg-hover cursor-pointer"><FileText className="h-4 w-4 text-brand-600" aria-hidden />{f.label}</button>))}
            {onDesigned && <button type="button" role="menuitem" onClick={() => { setOpen(false); onDesigned() }} data-testid="report-designed"
              className="mt-1 flex min-h-[40px] w-full items-start gap-2 rounded-lg border-t border-line px-2.5 py-2 text-left text-[12.5px] text-ink-2 hover:bg-hover cursor-pointer">
              <span><b className="block text-[13px] text-ink">Designed report with the agent</b>Asks the agent to write and lay out a new document.</span></button>}
          </div>)}
      </span>
    </>
  )
}
