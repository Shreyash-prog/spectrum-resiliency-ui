// Download a chart (or a set of them) as a report: HTML, PowerPoint, Excel, PDF or Word. The file is built on the server on request and
// streamed straight to the browser: nothing is stored here, and the server keeps its copy for the 2-day retention window at most.
import { apiBlob, api } from './api'
import { paletteById, type PaletteId } from './chartPalettes'
import { safeName, type ChartSpecOut } from './chartSpec'

export type ExportFormat = 'html' | 'pptx' | 'xlsx' | 'pdf' | 'docx'
export const FORMATS: { id: ExportFormat; label: string; hint: string; ext: string }[] = [
  { id: 'html', label: 'HTML page', hint: 'Interactive, light and dark, palette picker; one file, works offline', ext: 'html' },
  { id: 'pptx', label: 'PowerPoint', hint: 'One slide per chart, in your palette', ext: 'pptx' },
  { id: 'xlsx', label: 'Excel', hint: 'The data, with a native chart on each sheet', ext: 'xlsx' },
  { id: 'pdf', label: 'PDF', hint: 'Print-ready report with the charts and the data tables', ext: 'pdf' },
  { id: 'docx', label: 'Word', hint: 'An editable report with the charts and the data', ext: 'docx' },
]
export type ExportOptions = { available: boolean; formats: ExportFormat[] }
let cached: Promise<ExportOptions> | null = null
/** Asks the server which formats it can build; a server without the export endpoint answers 404 and the menu says so instead of failing. */
export function exportOptions(force = false): Promise<ExportOptions> {
  if (force) cached = null
  cached ||= api<{ formats?: unknown }>('/copilot/export/options').then((r) => {
    const ids = Array.isArray(r?.formats) ? (r.formats as unknown[]).map((f) => (typeof f === 'string' ? f : (f as { id?: string })?.id)).filter((f): f is ExportFormat => FORMATS.some((x) => x.id === f)) : FORMATS.map((f) => f.id)
    return { available: true, formats: ids.length ? ids : FORMATS.map((f) => f.id) }
  }).catch((e: { status?: number }) => { cached = null; if (e?.status === 404 || e?.status === 405) return { available: false, formats: [] }; throw e })
  return cached
}
export const requestBody = (specs: ChartSpecOut[], o: { title?: string; palette: PaletteId; dark: boolean }) =>
  ({ charts: specs, title: o.title || specs[0]?.title || 'Charts', palette: o.palette, theme: o.dark ? 'dark' : 'light', palette_colors: paletteById(o.palette)[o.dark ? 'dark' : 'light'] })

export async function exportCharts(fmt: ExportFormat, specs: ChartSpecOut[], o: { title?: string; palette: PaletteId; dark: boolean }): Promise<{ blob: Blob; filename: string }> {
  const blob = await apiBlob(`/copilot/export/${fmt}`, { body: requestBody(specs, o) })
  return { blob, filename: `${safeName(o.title || specs[0]?.title || 'chart')}.${FORMATS.find((f) => f.id === fmt)!.ext}` }
}
export const sizeLabel = (n: number) => (n >= 1e6 ? `${(n / 1e6).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1e3))} kB`)
