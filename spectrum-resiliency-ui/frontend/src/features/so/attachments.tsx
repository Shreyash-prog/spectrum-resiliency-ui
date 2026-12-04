// Attachments for the Analyst: any file, pasted screenshots, drag and drop. Each file shows its state while it is handled:
// uploading (real progress), parsing (the server is reading it), ready (with what the agent can do with it), or error (with the reason).
import { useCallback, useRef, useState } from 'react'
import { AlertCircle, CheckCircle2, File as FileIcon, FileSpreadsheet, FileText, Image as ImageIcon, Loader2, Paperclip, Presentation, X } from 'lucide-react'
import { csrfToken, store } from '@/lib/api'
import { cn } from '@/lib/utils'

export type Att = { doc_id: number; name: string; kind: string; size: number; chars: number; status: string; status_text: string; image: boolean; readable: boolean }
export type Pending = { key: string; name: string; state: 'uploading' | 'parsing' | 'ready' | 'error'; pct: number; doc?: Att; error?: string; thumb?: string }

const bytes = (n: number) => (n >= 1048576 ? `${(n / 1048576).toFixed(1)} MB` : n >= 1024 ? `${Math.round(n / 1024)} KB` : `${n} B`)
export const attachmentUrl = (id: number) => `/api/v1/copilot/attachments/${id}`

export function KindIcon({ kind, className }: { kind: string; className?: string }) {
  const c = cn('h-4 w-4', className)
  return kind === 'Image' ? <ImageIcon className={c} aria-hidden /> : kind === 'Excel' || kind === 'CSV' ? <FileSpreadsheet className={c} aria-hidden /> : kind === 'PowerPoint' ? <Presentation className={c} aria-hidden />
    : ['PDF', 'Word', 'Text', 'E-mail', 'RTF', 'OpenDocument', 'SQL', 'JSON', 'XML', 'HTML', 'YAML'].includes(kind) ? <FileText className={c} aria-hidden /> : <FileIcon className={c} aria-hidden />
}

/** Upload state for the composer. `cid` is the chat the files belong to (null = the server starts a draft chat and returns its id). */
export function useAttachments(cid: number | null, onChat: (id: number) => void) {
  const [items, setItems] = useState<Pending[]>([])
  const [demo, setDemo] = useState(false)
  const seq = useRef(0)

  const upload = useCallback((files: File[]) => {
    if (!files.length) return
    const keys = files.map((f) => `${Date.now()}-${seq.current++}-${f.name}`)
    setItems((cur) => [...cur, ...files.map((f, i): Pending => ({ key: keys[i], name: f.name, state: 'uploading', pct: 0, thumb: f.type.startsWith('image/') ? URL.createObjectURL(f) : undefined }))])
    const fd = new FormData()
    files.forEach((f) => fd.append('files', f, f.name))
    if (cid) fd.append('conversation_id', String(cid))
    const x = new XMLHttpRequest()
    x.open('POST', '/api/v1/copilot/attachments')
    x.setRequestHeader('X-SO-Client', 'web'); x.setRequestHeader('X-CSRF-Token', csrfToken()); x.setRequestHeader('X-EH-Env', store.env() || 'DEV')
    const mark = (fn: (p: Pending) => Pending) => setItems((cur) => cur.map((p) => (keys.includes(p.key) ? fn(p) : p)))
    x.upload.onprogress = (e) => { if (e.lengthComputable) mark((p) => ({ ...p, pct: Math.round((100 * e.loaded) / e.total) })) }
    x.upload.onload = () => mark((p) => ({ ...p, pct: 100, state: 'parsing' }))
    x.onerror = () => mark((p) => ({ ...p, state: 'error', error: 'The upload did not reach the server. Try again.' }))
    x.onload = () => {
      let body: { detail?: string; conversation_id?: number; documents?: Att[]; warnings?: string[] } = {}
      try { body = JSON.parse(x.responseText) } catch { /* not json */ }
      if (x.status !== 200 || !body.documents) {
        const why = typeof body.detail === 'string' ? body.detail : x.status === 413 ? 'The file is too large.' : `The server refused the upload (${x.status}).`
        mark((p) => ({ ...p, state: 'error', error: why })); return
      }
      if (body.conversation_id) onChat(body.conversation_id)
      setDemo(!!(body as { demo?: boolean }).demo)
      const docs = body.documents
      // the batch is replaced by what the server stored (a zip becomes one entry per member)
      setItems((cur) => [...cur.filter((p) => !keys.includes(p.key)), ...docs.map((d, i): Pending => ({ key: `doc-${d.doc_id}`, name: d.name, state: 'ready', pct: 100, doc: d, thumb: d.image ? attachmentUrl(d.doc_id) : undefined, error: i < 0 ? '' : undefined }))])
    }
    x.send(fd)
  }, [cid, onChat])

  const remove = useCallback((p: Pending) => {
    setItems((cur) => cur.filter((x) => x.key !== p.key))
    if (p.doc) void fetch(attachmentUrl(p.doc.doc_id), { method: 'DELETE', headers: { 'X-SO-Client': 'web', 'X-CSRF-Token': csrfToken(), 'X-EH-Env': store.env() || 'DEV' } }).catch(() => undefined)
  }, [])

  const clear = useCallback(() => setItems((cur) => cur.filter((p) => p.state === 'uploading' || p.state === 'parsing')), [])
  const ready = items.filter((p) => p.state === 'ready' && p.doc).map((p) => p.doc as Att)
  const working = items.some((p) => p.state === 'uploading' || p.state === 'parsing')
  return { items, upload, remove, clear, ready, working, demo }
}

/** Files from a paste event (a screenshot from the clipboard arrives as an image file with no name). */
export function filesFromPaste(e: React.ClipboardEvent): File[] {
  const out: File[] = []
  for (const it of Array.from(e.clipboardData?.items || [])) {
    if (it.kind !== 'file') continue
    const f = it.getAsFile()
    if (!f) continue
    const stamp = new Date().toISOString().slice(11, 19).replace(/:/g, '')
    out.push(f.name && f.name !== 'image.png' ? f : new File([f], `screenshot-${stamp}.${(f.type.split('/')[1] || 'png').replace('jpeg', 'jpg')}`, { type: f.type }))
  }
  return out
}

/** The composer's row of attachments with their states. */
export function PendingRow({ items, onRemove, demo }: { items: Pending[]; onRemove: (p: Pending) => void; demo?: boolean }) {
  if (!items.length) return null
  return (
    <>
    {demo && <p className="meta px-2 pb-1" data-testid="attach-demo-note">Demo mode keeps your files but can't read them. The live engine can.</p>}
    <ul className="flex max-h-[124px] flex-wrap gap-2 overflow-y-auto px-1 pb-2 scroll-thin" data-testid="attachments" aria-label="Attached files">
      {items.map((p) => (
        <li key={p.key} data-testid="attachment" data-state={p.state} className={cn('clay-chip relative flex max-w-[260px] items-center gap-2 py-1.5 pl-2 pr-8 text-[12px]', p.state === 'error' && 'clay-chip-bad')}>
          {p.thumb ? <img src={p.thumb} alt="" className="h-9 w-9 shrink-0 rounded-xl object-cover" /> : <span className="grid h-9 w-9 shrink-0 place-items-center rounded-xl bg-[rgb(var(--brand-50))] text-brand-600"><KindIcon kind={p.doc?.kind || 'File'} /></span>}
          <span className="min-w-0">
            <span className="block truncate font-semibold text-ink" title={p.name}>{p.name}</span>
            <span className="flex items-center gap-1 text-[11px] text-ink-3" role="status">
              {p.state === 'uploading' && <><Loader2 className="h-3 w-3 animate-spin" aria-hidden />Uploading {p.pct}%</>}
              {p.state === 'parsing' && <><Loader2 className="h-3 w-3 animate-spin" aria-hidden />Reading…</>}
              {p.state === 'ready' && p.doc && <>{p.doc.readable ? <CheckCircle2 className="h-3 w-3 text-ok" aria-hidden /> : <AlertCircle className="h-3 w-3 text-warn" aria-hidden />}<span className="truncate" title={p.doc.status_text}>{p.doc.kind} · {bytes(p.doc.size)}{p.doc.readable ? '' : ` · ${p.doc.status_text.toLowerCase()}`}</span></>}
              {p.state === 'error' && <><AlertCircle className="h-3 w-3 text-bad" aria-hidden /><span className="truncate" title={p.error}>{p.error}</span></>}
            </span>
            {p.state === 'uploading' && <span className="mt-1 block h-1 overflow-hidden rounded-full bg-sunken" role="progressbar" aria-valuenow={p.pct} aria-valuemin={0} aria-valuemax={100}><span className="block h-full rounded-full bg-[rgb(var(--fill))] transition-[width]" style={{ width: `${p.pct}%` }} /></span>}
          </span>
          <button type="button" onClick={() => onRemove(p)} aria-label={`Remove ${p.name}`} data-testid="attachment-remove" className="absolute right-1.5 top-1.5 grid h-6 w-6 place-items-center rounded-full text-ink-3 hover:bg-hover hover:text-ink cursor-pointer"><X className="h-3.5 w-3.5" /></button>
        </li>))}
    </ul>
    </>
  )
}

/** The attachments of a question already sent, shown with it. */
export function SentAttachments({ items }: { items: Att[] }) {
  if (!items.length) return null
  return (
    <ul className="mt-2 flex flex-wrap justify-end gap-1.5" data-testid="sent-attachments">
      {items.map((a) => (
        <li key={a.doc_id}><a href={attachmentUrl(a.doc_id)} target="_blank" rel="noreferrer" className="clay-chip flex items-center gap-1.5 px-2 py-1 text-[11.5px] text-ink hover:text-ink" title={`${a.name} · ${a.status_text}`}>
          {a.image ? <img src={attachmentUrl(a.doc_id)} alt="" className="h-6 w-6 rounded-lg object-cover" /> : <KindIcon kind={a.kind} className="h-3.5 w-3.5 text-brand-600" />}<span className="max-w-[160px] truncate">{a.name}</span></a></li>))}
    </ul>
  )
}

export function AttachButton({ onFiles, disabled }: { onFiles: (f: File[]) => void; disabled?: boolean }) {
  const input = useRef<HTMLInputElement>(null)
  return (
    <>
      <input ref={input} type="file" multiple hidden data-testid="attach-input" onChange={(e) => { onFiles(Array.from(e.target.files || [])); e.target.value = '' }} />
      <button type="button" onClick={() => input.current?.click()} disabled={disabled} aria-label="Attach files" title="Attach files, or drop them here, or paste a screenshot. Attached documents are kept for 2 days, then deleted." data-testid="attach-button"
        className="clay-btn grid h-10 w-10 shrink-0 place-items-center text-ink-2 hover:text-ink disabled:opacity-50 cursor-pointer"><Paperclip className="h-[18px] w-[18px]" aria-hidden /></button>
    </>
  )
}
