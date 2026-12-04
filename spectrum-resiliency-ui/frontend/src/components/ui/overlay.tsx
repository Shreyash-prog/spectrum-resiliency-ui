// Modal, Drawer, ConfirmDialog (with type-to-confirm), Popover hook.
import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { createPortal } from 'react-dom'
import { X } from 'lucide-react'
import { AnimatePresence, motion } from 'framer-motion'
import { EASE_OUT } from './motion'
import { cn } from '@/lib/utils'
import { Button, Input } from './core'

function useEscape(open: boolean, onClose: () => void) {
  useEffect(() => {
    if (!open) return
    const h = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose() }
    window.addEventListener('keydown', h)
    return () => window.removeEventListener('keydown', h)
  }, [open, onClose])
}

function useFocusFirst(open: boolean) {
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!open) return
    const prev = document.activeElement as HTMLElement | null
    const t = setTimeout(() => {
      const el = ref.current?.querySelector<HTMLElement>('[data-autofocus], input:not([type=hidden]), textarea, select, button:not([data-close])')
      el?.focus()
    }, 30)
    return () => { clearTimeout(t); prev?.focus?.() }
  }, [open])
  return ref
}

const SIZES = { sm: 'max-w-md', md: 'max-w-xl', lg: 'max-w-3xl', xl: 'max-w-5xl', full: 'max-w-[min(1400px,96vw)]' }

export function Modal({ open, onClose, title, description, children, footer, size = 'md' }: {
  open: boolean; onClose: () => void; title: ReactNode; description?: ReactNode; children: ReactNode; footer?: ReactNode; size?: keyof typeof SIZES
}) {
  useEscape(open, onClose)
  const ref = useFocusFirst(open)
  return createPortal(
    <AnimatePresence>{open && (
    <div className="fixed inset-0 z-[80] flex items-start justify-center overflow-y-auto p-4 sm:p-8">
      <motion.div className="fixed inset-0 bg-navy-950/45 backdrop-blur-[2px]" onClick={onClose} aria-hidden
        initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0, transition: { duration: 0.16 } }} transition={{ duration: 0.24 }} />
      <motion.div ref={ref} role="dialog" aria-modal="true" aria-label={typeof title === 'string' ? title : undefined}
        initial={{ opacity: 0, scale: 0.96, y: 8 }} animate={{ opacity: 1, scale: 1, y: 0 }} exit={{ opacity: 0, scale: 0.98, transition: { duration: 0.16 } }} transition={{ duration: 0.26, ease: EASE_OUT }}
        className={cn('relative w-full rounded-2xl border border-line bg-surface shadow-lift my-auto', SIZES[size])}>
        <div className="flex items-start justify-between gap-4 border-b border-line px-6 py-4">
          <div>
            <h2 className="text-[17px] font-bold">{title}</h2>
            {description && <p className="mt-0.5 text-[13px] text-ink-3">{description}</p>}
          </div>
          <Button data-close variant="ghost" size="icon" onClick={onClose} aria-label="Close"><X className="h-4 w-4" /></Button>
        </div>
        <div className="px-6 py-5">{children}</div>
        {footer && <div className="flex flex-wrap items-center justify-end gap-2 border-t border-line bg-sunken/50 px-6 py-3.5 rounded-b-2xl">{footer}</div>}
      </motion.div>
    </div>
    )}</AnimatePresence>,
    document.body,
  )
}

export function Drawer({ open, onClose, title, description, children, footer, width = 'max-w-2xl' }: {
  open: boolean; onClose: () => void; title: ReactNode; description?: ReactNode; children: ReactNode; footer?: ReactNode; width?: string
}) {
  useEscape(open, onClose)
  const ref = useFocusFirst(open)
  return createPortal(
    <AnimatePresence>{open && (
    <div className="fixed inset-0 z-[70]">
      <motion.div className="absolute inset-0 bg-navy-950/35" onClick={onClose} aria-hidden
        initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0, transition: { duration: 0.18 } }} transition={{ duration: 0.26 }} />
      <motion.div ref={ref} role="dialog" aria-modal="true" className={cn('absolute right-0 top-0 flex h-full w-full flex-col border-l border-line bg-surface shadow-lift', width)}
        initial={{ x: '100%' }} animate={{ x: 0 }} exit={{ x: '100%', transition: { duration: 0.2, ease: [0.4, 0, 1, 1] } }} transition={{ duration: 0.3, ease: EASE_OUT }}>
        <div className="flex items-start justify-between gap-4 border-b border-line px-6 py-4">
          <div className="min-w-0">
            <h2 className="truncate text-[17px] font-bold">{title}</h2>
            {description && <p className="mt-0.5 text-[13px] text-ink-3">{description}</p>}
          </div>
          <Button data-close variant="ghost" size="icon" onClick={onClose} aria-label="Close"><X className="h-4 w-4" /></Button>
        </div>
        <div className="flex-1 overflow-y-auto px-6 py-5 scroll-thin">{children}</div>
        {footer && <div className="flex items-center justify-end gap-2 border-t border-line px-6 py-3.5">{footer}</div>}
      </motion.div>
    </div>
    )}</AnimatePresence>,
    document.body,
  )
}

export function ConfirmDialog({ open, onClose, onConfirm, title, body, confirmLabel, tone = 'danger', typeToConfirm, loading }: {
  open: boolean; onClose: () => void; onConfirm: () => void; title: string; body: ReactNode; confirmLabel: string
  tone?: 'danger' | 'primary'; typeToConfirm?: string; loading?: boolean
}) {
  const [text, setText] = useState('')
  useEffect(() => { if (open) setText('') }, [open])
  const ok = !typeToConfirm || text.trim().toUpperCase() === typeToConfirm.toUpperCase()
  return (
    <Modal open={open} onClose={onClose} title={title} size="sm"
      footer={<>
        <Button onClick={onClose}>Cancel</Button>
        <Button variant={tone === 'danger' ? 'danger' : 'primary'} disabled={!ok} loading={loading} onClick={onConfirm}>{confirmLabel}</Button>
      </>}>
      <div className="space-y-4 text-[14px] text-ink-2">
        {body}
        {typeToConfirm && (
          <div>
            <label className="label" htmlFor="confirm-text">Type <span className="font-mono font-bold text-ink">{typeToConfirm}</span> to confirm</label>
            <Input id="confirm-text" data-autofocus value={text} onChange={(e) => setText(e.target.value)} autoComplete="off"
              onKeyDown={(e) => { if (e.key === 'Enter' && ok) onConfirm() }} />
          </div>
        )}
      </div>
    </Modal>
  )
}

export function usePopover() {
  const [open, setOpen] = useState(false)
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!open) return
    // a menu drawn outside its row (see PortalMenu) still belongs to this popover: a press inside it is not "outside"
    const onDown = (e: MouseEvent) => { const t = e.target as Element; if (ref.current && !ref.current.contains(t) && !t.closest?.('[data-popover-portal]')) setOpen(false) }
    // Escape closes only the innermost popover, not the dialog it sits in
    // (document listeners run before the dialog's window listener).
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') { e.stopPropagation(); setOpen(false) } }
    document.addEventListener('mousedown', onDown)
    document.addEventListener('keydown', onKey)
    return () => { document.removeEventListener('mousedown', onDown); document.removeEventListener('keydown', onKey) }
  }, [open])
  return { open, setOpen, ref }
}


/** A menu anchored to a button but drawn on top of the page (fixed, in the document body), so a table or card with clipped overflow can never hide it
 *  or put it under the next card. It opens upward when there is no room below, and closes when the page scrolls or resizes. */
export function PortalMenu({ anchor, onClose, width = 192, children }: { anchor: HTMLElement | null; onClose: () => void; width?: number; children: ReactNode }) {
  const box = useRef<HTMLDivElement>(null)
  const [pos, setPos] = useState<{ left: number; top: number } | null>(null)
  useLayoutEffect(() => {
    if (!anchor) return
    const r = anchor.getBoundingClientRect()
    const h = box.current?.offsetHeight || 180
    const below = window.innerHeight - r.bottom
    const top = below < h + 12 && r.top > h + 12 ? r.top - h - 4 : r.bottom + 4
    setPos({ left: Math.max(8, Math.min(r.right - width, window.innerWidth - width - 8)), top: Math.max(8, top) })
  }, [anchor, width])
  useEffect(() => {
    const close = (e: Event) => { if (box.current && e.target instanceof Node && box.current.contains(e.target)) return; onClose() }
    window.addEventListener('scroll', close, true); window.addEventListener('resize', close)
    return () => { window.removeEventListener('scroll', close, true); window.removeEventListener('resize', close) }
  }, [onClose])
  if (!anchor) return null
  return createPortal(
    <div ref={box} data-popover-portal role="menu" onClick={(e) => e.stopPropagation()}
      className="fixed z-[90] rounded-xl border border-line bg-raised p-1 shadow-lift" style={{ width, left: pos?.left ?? -9999, top: pos?.top ?? -9999, visibility: pos ? 'visible' : 'hidden' }}>
      {children}
    </div>, document.body)
}
