// The Copy button that sits with each answer (next to thumbs and the report chips), with a small menu: Markdown, plain text, tables as TSV or CSV.
import { useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { Check, ChevronDown, Copy } from 'lucide-react'
import { cn } from '@/lib/utils'
import { copyAnswer, markdownTables, type CopyFormat } from './copyAnswer'

const ITEMS: { f: CopyFormat; label: string; hint: string }[] = [
  { f: 'markdown', label: 'Copy as Markdown', hint: 'Tables, citations and [verified] marks kept' },
  { f: 'plain', label: 'Copy as plain text', hint: 'No Markdown marks' },
  { f: 'tsv', label: 'Copy tables (TSV)', hint: 'Paste straight into Excel' },
  { f: 'csv', label: 'Copy tables (CSV)', hint: 'Comma separated' },
]

export function AnswerCopy({ text, className }: { text: string; className?: string }) {
  const [open, setOpen] = useState(false)
  const [state, setState] = useState<'idle' | 'copied' | 'failed' | 'empty'>('idle')
  const root = useRef<HTMLSpanElement>(null)
  const menu = useRef<HTMLDivElement>(null)
  const [pos, setPos] = useState<{ left: number; top?: number; bottom?: number }>({ left: 0 })
  // the menu is drawn in the page body at viewport coordinates, so no scrolling or clipped panel around the answer can cut it off
  const place = () => { const r = root.current?.getBoundingClientRect(); if (!r) return; const room = r.top, w = 240; const left = Math.max(8, Math.min(r.left, window.innerWidth - w - 8)); setPos(room > 250 ? { left, bottom: window.innerHeight - r.top + 6 } : { left, top: r.bottom + 6 }) }
  const timer = useRef<number | null>(null)
  const hasTable = markdownTables(text).length > 0
  useEffect(() => () => { if (timer.current) window.clearTimeout(timer.current) }, [])
  useEffect(() => {
    if (!open) return
    place()
    const out = (e: PointerEvent) => { const n = e.target as Node; if (!root.current?.contains(n) && !menu.current?.contains(n)) setOpen(false) }
    const esc = (e: KeyboardEvent) => { if (e.key === 'Escape') { e.stopPropagation(); setOpen(false) } }
    const move = () => setOpen(false)
    document.addEventListener('pointerdown', out); document.addEventListener('keydown', esc, true); window.addEventListener('resize', move); window.addEventListener('scroll', move, true)
    return () => { document.removeEventListener('pointerdown', out); document.removeEventListener('keydown', esc, true); window.removeEventListener('resize', move); window.removeEventListener('scroll', move, true) }
  }, [open])
  const run = async (f: CopyFormat) => {
    setOpen(false)
    const r = await copyAnswer({ text }, f)
    setState(r.empty ? 'empty' : r.ok ? 'copied' : 'failed')
    if (timer.current) window.clearTimeout(timer.current)
    timer.current = window.setTimeout(() => setState('idle'), 1500)
  }
  const shown = state === 'copied'
  return (
    <span ref={root} className={cn('relative inline-flex items-center', className)} data-testid="answer-copy">
      <button type="button" onClick={() => void run('markdown')} data-testid="copy-answer" aria-label="Copy this answer as Markdown" title="Copy this answer"
        className="clay-btn inline-flex min-h-[44px] items-center gap-1.5 rounded-r-none px-3 text-[12px] font-semibold text-ink cursor-pointer md:min-h-[32px]">
        {shown ? <Check className="h-3.5 w-3.5 text-ok" aria-hidden /> : <Copy className="h-3.5 w-3.5" aria-hidden />}{shown ? 'Copied' : 'Copy'}
      </button>
      <button type="button" onClick={() => setOpen(!open)} aria-haspopup="menu" aria-expanded={open} aria-label="More ways to copy" title="More ways to copy" data-testid="copy-menu"
        className="clay-btn -ml-px inline-flex min-h-[44px] w-9 items-center justify-center rounded-l-none px-1.5 text-ink cursor-pointer md:min-h-[32px]"><ChevronDown className="h-3.5 w-3.5" aria-hidden /></button>
      {open && createPortal(
        <div ref={menu} role="menu" aria-label="Copy as" style={{ position: 'fixed', left: pos.left, top: pos.top, bottom: pos.bottom, width: 240 }} className="z-[90] rounded-xl border border-line bg-surface p-1 shadow-lg">
          {ITEMS.map((it) => {
            const off = (it.f === 'tsv' || it.f === 'csv') && !hasTable
            return (
              <button key={it.f} type="button" role="menuitem" disabled={off} onClick={() => void run(it.f)} data-testid={`copy-${it.f}`}
                className="flex min-h-[44px] w-full flex-col items-start justify-center rounded-lg px-3 py-1.5 text-left text-[12.5px] text-ink hover:bg-hover disabled:cursor-not-allowed disabled:opacity-50 cursor-pointer md:min-h-[40px]">
                <span className="font-semibold">{it.label}</span><span className="text-[11.5px] text-ink-3">{off ? 'This answer has no table' : it.hint}</span>
              </button>)
          })}
        </div>, (root.current?.closest('[aria-modal="true"]') as HTMLElement | null) || document.body)}
      <span role="status" aria-live="polite" className="sr-only">{state === 'copied' ? 'Copied' : state === 'failed' ? 'Could not copy' : state === 'empty' ? 'Nothing to copy' : ''}</span>
    </span>
  )
}
