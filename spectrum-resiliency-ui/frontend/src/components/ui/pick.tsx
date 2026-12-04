// Select: looks and moves like the rest of the app, behaves like a native <select>.
// The real <select> stays in the page (transparent, on top of the field) so forms,
// labels, keyboard arrows and screen readers work exactly as before; a pointer click
// or Enter / Space / Alt+Down opens an animated list instead of the browser's menu.
import { Children, forwardRef, Fragment, isValidElement, useCallback, useEffect, useLayoutEffect, useRef, useState,
  type ReactElement, type ReactNode, type SelectHTMLAttributes } from 'react'
import { createPortal } from 'react-dom'
import { AnimatePresence, motion } from 'framer-motion'
import { Check, ChevronDown, Search } from 'lucide-react'
import { cn } from '@/lib/utils'
import { EASE } from './motion'

type Opt = { value: string; label: string; disabled?: boolean; group?: string }

function text(node: ReactNode): string {
  if (node == null || typeof node === 'boolean') return ''
  if (typeof node === 'string' || typeof node === 'number') return String(node)
  if (Array.isArray(node)) return node.map(text).join('')
  if (isValidElement(node)) return text((node.props as { children?: ReactNode }).children)
  return ''
}

function flatten(children: ReactNode, group?: string, out: Opt[] = []): Opt[] {
  Children.forEach(children, (c) => {
    if (!isValidElement(c)) return
    const el = c as ReactElement<{ children?: ReactNode; value?: unknown; disabled?: boolean; label?: string }>
    if (el.type === Fragment) flatten(el.props.children, group, out)
    else if (el.type === 'optgroup') flatten(el.props.children, el.props.label, out)
    else if (el.type === 'option') {
      const label = text(el.props.children)
      out.push({ value: el.props.value !== undefined ? String(el.props.value) : label, label, disabled: el.props.disabled, group })
    }
  })
  return out
}

const setNative = (el: HTMLSelectElement, v: string) => {
  Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value')!.set!.call(el, v)
  el.dispatchEvent(new Event('change', { bubbles: true }))
}

export const Select = forwardRef<HTMLSelectElement, SelectHTMLAttributes<HTMLSelectElement>>(function Select(
  { className, children, onChange, ...rest }, fwd,
) {
  const sel = useRef<HTMLSelectElement | null>(null)
  const btn = useRef<HTMLButtonElement>(null)
  const list = useRef<HTMLDivElement>(null)
  const [open, setOpen] = useState(false)
  const [cur, setCur] = useState('')
  const [hi, setHi] = useState(0)
  const [q, setQ] = useState('')
  const [pos, setPos] = useState<{ left: number; top: number; width: number; up: boolean; max: number } | null>(null)
  const opts = flatten(children)
  const setRef = (el: HTMLSelectElement | null) => {
    sel.current = el
    if (typeof fwd === 'function') fwd(el)
    else if (fwd) fwd.current = el
  }
  // keep the shown label in step with the real control (controlled or not)
  useLayoutEffect(() => { if (sel.current && sel.current.value !== cur) setCur(sel.current.value) })
  const shown = q ? opts.filter((o) => o.label.toLowerCase().includes(q.toLowerCase())) : opts
  const current = opts.find((o) => o.value === cur)

  const place = useCallback(() => {
    const r = btn.current?.getBoundingClientRect()
    if (!r) return
    const below = window.innerHeight - r.bottom - 12, above = r.top - 12
    const up = below < 220 && above > below
    setPos({ left: Math.min(r.left, window.innerWidth - Math.max(r.width, 220) - 8), top: up ? r.top - 6 : r.bottom + 6, width: Math.max(r.width, 220), up, max: Math.min(320, Math.max(160, up ? above : below)) })
  }, [])
  const show = () => {
    if (rest.disabled) return
    place(); setQ('')
    setHi(Math.max(0, opts.findIndex((o) => o.value === cur)))
    setOpen(true)
  }
  const close = (focus = true) => { setOpen(false); if (focus) sel.current?.focus({ preventScroll: true }) }
  const choose = (o: Opt) => {
    if (o.disabled) return
    if (sel.current && o.value !== sel.current.value) setNative(sel.current, o.value)
    close()
  }
  useEffect(() => {
    if (!open) return
    const out = (e: MouseEvent) => { if (!list.current?.contains(e.target as Node) && !btn.current?.contains(e.target as Node)) close(false) }
    const move = (e: Event) => { if (!list.current?.contains(e.target as Node)) place() }
    document.addEventListener('mousedown', out)
    window.addEventListener('resize', place)
    window.addEventListener('scroll', move, true)
    return () => { document.removeEventListener('mousedown', out); window.removeEventListener('resize', place); window.removeEventListener('scroll', move, true) }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, place])
  useEffect(() => { if (open) list.current?.querySelector<HTMLElement>(`[data-i="${hi}"]`)?.scrollIntoView({ block: 'nearest' }) }, [hi, open])

  const keys = (e: React.KeyboardEvent) => {
    if (!open) {
      if (e.key === 'Enter' || e.key === ' ' || (e.altKey && e.key === 'ArrowDown')) { e.preventDefault(); show() }
      return
    }
    if (e.key === 'Escape' || e.key === 'Tab') { e.preventDefault(); close() }
    else if (e.key === 'ArrowDown') { e.preventDefault(); setHi((h) => Math.min(h + 1, shown.length - 1)) }
    else if (e.key === 'ArrowUp') { e.preventDefault(); setHi((h) => Math.max(h - 1, 0)) }
    else if (e.key === 'Home') { e.preventDefault(); setHi(0) }
    else if (e.key === 'End') { e.preventDefault(); setHi(shown.length - 1) }
    else if (e.key === 'Enter') { e.preventDefault(); if (shown[hi]) choose(shown[hi]) }
  }

  if (rest.multiple || rest.size) {
    return <select ref={setRef} className={cn('input', className)} onChange={onChange} {...rest}>{children}</select>
  }
  return (
    <div className={cn('relative w-full', className)} data-select>
      <select ref={setRef} {...rest} onChange={(e) => { setCur(e.target.value); onChange?.(e) }} onKeyDown={(e) => { rest.onKeyDown?.(e); keys(e) }}
        className="peer absolute inset-0 h-full w-full cursor-pointer opacity-0 pointer-events-none" tabIndex={rest.tabIndex}>
        {children}
      </select>
      <button ref={btn} type="button" tabIndex={-1} aria-hidden disabled={rest.disabled} onClick={() => (open ? close() : show())}
        className={cn('input flex items-center gap-2 pr-9 text-left cursor-pointer peer-focus-visible:border-brand-500 peer-focus-visible:shadow-glow', open && 'border-brand-500 shadow-glow', className)}>
        <span className={cn('min-w-0 flex-1 truncate', !current?.label && 'text-ink-3')}>{current?.label || ' '}</span>
      </button>
      <ChevronDown aria-hidden className={cn('pointer-events-none absolute right-3 top-1/2 h-4 w-4 -translate-y-1/2 text-ink-3 transition-transform duration-200', open && 'rotate-180 text-brand-600')} />
      {createPortal(
        <AnimatePresence>
          {open && pos && (
            <motion.div ref={list} role="listbox" aria-label={rest['aria-label'] || 'Options'} tabIndex={-1} onKeyDown={keys}
              initial={{ opacity: 0, y: pos.up ? 6 : -6, scale: 0.98 }} animate={{ opacity: 1, y: 0, scale: 1 }} exit={{ opacity: 0, y: pos.up ? 4 : -4, scale: 0.98, transition: { duration: 0.1 } }}
              transition={{ duration: 0.18, ease: EASE }}
              style={{ position: 'fixed', left: pos.left, width: pos.width, ...(pos.up ? { bottom: window.innerHeight - pos.top } : { top: pos.top }), transformOrigin: pos.up ? 'bottom' : 'top' }}
              className="z-[90] overflow-hidden rounded-xl border border-line bg-raised p-1 shadow-lift" data-select-list>
              {opts.length > 10 && (
                <div className="mb-1 flex items-center gap-2 border-b border-line px-2">
                  <Search className="h-3.5 w-3.5 text-ink-3" aria-hidden />
                  <input autoFocus value={q} onChange={(e) => { setQ(e.target.value); setHi(0) }} onKeyDown={keys} placeholder="Search…" aria-label="Search options"
                    className="h-9 w-full bg-transparent text-[13px] outline-none placeholder:text-ink-3" />
                </div>
              )}
              <div className="overflow-y-auto scroll-thin" style={{ maxHeight: pos.max }} ref={(el) => { if (el && opts.length <= 10) list.current?.focus({ preventScroll: true }) }}>
                {shown.map((o, i) => (
                  <Fragment key={o.value + i}>
                    {o.group && o.group !== shown[i - 1]?.group && <div className="px-2.5 pb-1 pt-2 text-[12px] font-semibold text-ink-3">{o.group}</div>}
                    <div role="option" aria-selected={o.value === cur} aria-disabled={o.disabled || undefined} data-i={i}
                      onMouseEnter={() => setHi(i)} onClick={() => choose(o)}
                      className={cn('relative flex cursor-pointer items-center gap-2 rounded-lg px-2.5 py-1.5 text-[13.5px]', o.disabled && 'cursor-not-allowed opacity-45', o.value === cur ? 'font-semibold text-brand-700' : 'text-ink')}>
                      {i === hi && <motion.span layoutId={`hi-${pos.left}-${pos.top}`} className="absolute inset-0 rounded-lg bg-sunken" transition={{ duration: 0.14, ease: EASE }} />}
                      <span className="relative min-w-0 flex-1 truncate" title={o.label}>{o.label || ' '}</span>
                      {o.value === cur && <Check className="relative h-3.5 w-3.5 shrink-0 text-brand-600" aria-hidden />}
                    </div>
                  </Fragment>
                ))}
                {!shown.length && <div className="px-3 py-4 text-center text-[12.5px] text-ink-3">No matches</div>}
              </div>
            </motion.div>
          )}
        </AnimatePresence>,
        document.body,
      )}
    </div>
  )
})
