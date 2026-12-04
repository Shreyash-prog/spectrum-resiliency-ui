// MultiSelect (searchable, select-all, chips) and Combobox (searchable,
// optionally creatable). Keyboard: arrows move, Enter toggles, Esc closes.
import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { Check, ChevronDown, Search, X } from 'lucide-react'
import { cn } from '@/lib/utils'
import { usePopover } from './overlay'

export type Opt = { value: string; label?: ReactNode; hint?: string; group?: string; short?: string }   // short: shown in the closed trigger instead of label (the label stays in the list and as a tooltip)

function matches(o: Opt, q: string) {
  if (!q) return true
  const s = q.toLowerCase()
  return o.value.toLowerCase().includes(s) || String(typeof o.label === 'string' ? o.label : '').toLowerCase().includes(s) || (o.hint || '').toLowerCase().includes(s)
}

export function MultiSelect({ options, value, onChange, placeholder = 'Any', label, className, maxChips = 2, testId }: {
  options: Opt[]; value: string[]; onChange: (v: string[]) => void; placeholder?: string; label?: string; className?: string; maxChips?: number; testId?: string
}) {
  const { open, setOpen, ref } = usePopover()
  const [q, setQ] = useState('')
  const [hi, setHi] = useState(0)
  const filtered = useMemo(() => options.filter((o) => matches(o, q)), [options, q])
  const set = new Set(value)
  const toggle = (v: string) => onChange(set.has(v) ? value.filter((x) => x !== v) : [...value, v])
  const allFilteredSelected = filtered.length > 0 && filtered.every((o) => set.has(o.value))
  useEffect(() => { if (!open) setQ('') ; setHi(0) }, [open])

  return (
    <div ref={ref} className={cn('relative', className)} data-testid={testId}>
      <button type="button" aria-haspopup="listbox" aria-expanded={open} aria-label={label}
        onClick={() => setOpen(!open)}
        className={cn('input flex items-center gap-1.5 text-left cursor-pointer', value.length ? 'pr-14' : 'pr-9')}>
        {label && <span className="shrink-0 text-ink-3 text-[13px]">{label}:</span>}
        {value.length === 0 && <span className="truncate text-ink-3">{placeholder}</span>}
        {value.slice(0, maxChips).map((v) => (
          <span key={v} className="chip bg-brand-50 text-brand-700 max-w-[140px]"><span className="truncate">{options.find((o) => o.value === v)?.label || v}</span></span>
        ))}
        {value.length > maxChips && <span className="chip bg-sunken text-ink-2">+{value.length - maxChips}</span>}
      </button>
      {value.length > 0 && (
        <button type="button" aria-label={`Clear ${label || 'selection'}`} onClick={() => onChange([])}
          className="absolute right-8 top-1/2 -translate-y-1/2 rounded p-0.5 text-ink-3 hover:bg-sunken hover:text-ink cursor-pointer"><X className="h-3.5 w-3.5" /></button>
      )}
      <ChevronDown className="pointer-events-none absolute right-3 top-1/2 h-4 w-4 -translate-y-1/2 text-ink-3" aria-hidden />
      {open && (
        <div className="absolute z-50 mt-1.5 w-full min-w-[260px] rounded-xl border border-line bg-raised shadow-lift animate-pop origin-top">
          <div className="flex items-center gap-2 border-b border-line px-3">
            <Search className="h-4 w-4 text-ink-3" aria-hidden />
            <input autoFocus value={q} onChange={(e) => { setQ(e.target.value); setHi(0) }} placeholder="Search…" aria-label="Search options"
              onKeyDown={(e) => {
                if (e.key === 'ArrowDown') { e.preventDefault(); setHi((h) => Math.min(h + 1, filtered.length - 1)) }
                if (e.key === 'ArrowUp') { e.preventDefault(); setHi((h) => Math.max(h - 1, 0)) }
                if (e.key === 'Enter' && filtered[hi]) { e.preventDefault(); toggle(filtered[hi].value) }
              }}
              className="h-10 w-full bg-transparent text-[13.5px] outline-none placeholder:text-ink-3" />
          </div>
          <div className="flex items-center justify-between border-b border-line px-3 py-1.5 text-[12px]">
            <button type="button" className="link cursor-pointer" onClick={() => onChange(allFilteredSelected ? value.filter((v) => !filtered.some((o) => o.value === v)) : [...new Set([...value, ...filtered.map((o) => o.value)])])}>
              {allFilteredSelected ? 'Unselect shown' : `Select ${q ? 'shown' : 'all'} (${filtered.length})`}
            </button>
            <span className="flex items-center gap-2 text-ink-3">{value.length} selected{value.length > 0 && <button type="button" className="link cursor-pointer" onClick={() => onChange([])}>Clear</button>}</span>
          </div>
          <ul role="listbox" aria-multiselectable className="max-h-64 overflow-y-auto py-1 scroll-thin">
            {filtered.length === 0 && <li className="px-3 py-6 text-center text-[13px] text-ink-3">No matches</li>}
            {filtered.map((o, i) => (
              <li key={o.value} role="option" aria-selected={set.has(o.value)} onMouseEnter={() => setHi(i)} onClick={() => toggle(o.value)}
                className={cn('mx-1 flex cursor-pointer items-center gap-2.5 rounded-lg px-2.5 py-1.5 text-[13.5px]', i === hi && 'bg-sunken')}>
                <span className={cn('grid h-4 w-4 shrink-0 place-items-center rounded border transition-colors duration-150', set.has(o.value) ? 'border-brand-600 bg-brand-600 text-white' : 'border-line-strong')}>
                  {set.has(o.value) && <Check className="h-3 w-3 animate-pop" strokeWidth={3} />}
                </span>
                <span className="min-w-0 flex-1 truncate">{o.label || o.value}</span>
                {o.hint && <span className="text-[12px] text-ink-3">{o.hint}</span>}
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  )
}

export function Combobox({ options, value, onChange, placeholder, creatable = true, loading, mono, id, invalid, onOpen }: {
  options: Opt[]; value: string; onChange: (v: string) => void; placeholder?: string; creatable?: boolean; loading?: boolean; mono?: boolean; id?: string; invalid?: boolean; onOpen?: () => void
}) {
  const { open, setOpen, ref } = usePopover()
  const [q, setQ] = useState(value || '')
  const [hi, setHi] = useState(0)
  const [typed, setTyped] = useState(false)     // filter only after the user types
  const [moved, setMoved] = useState(false)     // arrow keys chose an option
  const inputRef = useRef<HTMLInputElement>(null)
  useEffect(() => { if (!open) { setQ(value || ''); setTyped(false); setMoved(false) } }, [value, open])
  const filtered = useMemo(() => options.filter((o) => matches(o, typed ? q : '')).slice(0, 200), [options, q, typed])
  const commit = (v: string) => { onChange(v); setQ(v); setOpen(false) }
  return (
    <div ref={ref} className="relative">
      <input ref={inputRef} id={id} role="combobox" aria-expanded={open} aria-autocomplete="list" value={q} placeholder={placeholder}
        className={cn('input pr-9', mono && 'font-mono text-[13px]', invalid && 'border-bad')}
        onFocus={() => { setOpen(true); onOpen?.() }}
        onChange={(e) => { setQ(e.target.value); setTyped(true); setMoved(false); setOpen(true); setHi(0); if (creatable) onChange(e.target.value) }}
        onKeyDown={(e) => {
          if (e.key === 'ArrowDown') { e.preventDefault(); setOpen(true); setMoved(true); setHi((h) => Math.min(h + 1, filtered.length - 1)) }
          if (e.key === 'ArrowUp') { e.preventDefault(); setMoved(true); setHi((h) => Math.max(h - 1, 0)) }
          if (e.key === 'Enter') {
            e.preventDefault()
            const exact = filtered.find((o) => o.value.toLowerCase() === q.trim().toLowerCase())
            if (open && moved && filtered[hi]) commit(filtered[hi].value)
            else if (exact) commit(exact.value)
            else if (creatable) commit(q.trim())
            else if (filtered[hi]) commit(filtered[hi].value)
          }
          if (e.key === 'Escape') setOpen(false)
          if (e.key === 'Tab') setOpen(false)
        }} />
      <ChevronDown className="pointer-events-none absolute right-3 top-1/2 h-4 w-4 -translate-y-1/2 text-ink-3" aria-hidden />
      {open && (filtered.length > 0 || loading) && (
        <ul role="listbox" className="absolute z-50 mt-1.5 max-h-64 w-full overflow-y-auto rounded-xl border border-line bg-raised py-1 shadow-lift scroll-thin animate-pop origin-top">
          {loading && <li className="px-3 py-2 text-[13px] text-ink-3">Loading…</li>}
          {filtered.map((o, i) => (
            <li key={o.value} role="option" aria-selected={o.value === value} onMouseEnter={() => setHi(i)} onMouseDown={(e) => { e.preventDefault(); commit(o.value) }}
              className={cn('mx-1 flex cursor-pointer items-center gap-2 rounded-lg px-2.5 py-1.5 text-[13.5px]', i === hi && 'bg-sunken', mono && 'font-mono text-[12.5px]')}>
              <span className="min-w-0 flex-1 truncate">{o.label || o.value}</span>
              {o.hint && <span className="text-[12px] text-ink-3 font-sans">{o.hint}</span>}
              {o.value === value && <Check className="h-3.5 w-3.5 text-brand-600" />}
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}

// SearchSelect: a single-choice dropdown with a search box (shown once the list is longer than `searchFrom`).
// Keyboard: Enter/Space/ArrowDown open; type to filter; arrows move; Enter picks; Esc closes and returns focus.
export function SearchSelect({ options, value, onChange, label, placeholder = 'Select…', className, triggerClassName, testId, searchFrom = 6, align = 'left', icon }: {
  options: Opt[]; value: string; onChange: (v: string) => void; label: string; placeholder?: string; className?: string; triggerClassName?: string
  testId?: string; searchFrom?: number; align?: 'left' | 'right'; icon?: ReactNode
}) {
  const { open, setOpen, ref } = usePopover()
  const [q, setQ] = useState('')
  const [hi, setHi] = useState(0)
  const btn = useRef<HTMLButtonElement>(null)
  const list = useRef<HTMLUListElement>(null)
  const filtered = useMemo(() => options.filter((o) => matches(o, q)), [options, q])
  const current = options.find((o) => o.value === value)
  const searchable = options.length > searchFrom
  useEffect(() => {
    if (open) { setQ(''); setHi(Math.max(0, options.findIndex((o) => o.value === value))) }
  }, [open]) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { list.current?.querySelector<HTMLElement>(`[data-i="${hi}"]`)?.scrollIntoView({ block: 'nearest' }) }, [hi, open])
  useEffect(() => { if (open && options.length <= searchFrom) list.current?.focus() }, [open]) // eslint-disable-line react-hooks/exhaustive-deps
  const pick = (v: string) => { onChange(v); setOpen(false); requestAnimationFrame(() => btn.current?.focus()) }
  const keys = (e: React.KeyboardEvent) => {
    if (e.key === 'ArrowDown') { e.preventDefault(); setHi((h) => Math.min(h + 1, filtered.length - 1)) }
    else if (e.key === 'ArrowUp') { e.preventDefault(); setHi((h) => Math.max(h - 1, 0)) }
    else if (e.key === 'Home') { e.preventDefault(); setHi(0) }
    else if (e.key === 'End') { e.preventDefault(); setHi(filtered.length - 1) }
    else if (e.key === 'Enter' && filtered[hi]) { e.preventDefault(); pick(filtered[hi].value) }
    else if (e.key === 'Escape') { e.preventDefault(); setOpen(false); btn.current?.focus() }
  }
  const lid = `${testId || 'ss'}-list`
  return (
    <div ref={ref} className={cn('relative min-w-0', className)} data-testid={testId}>
      <button ref={btn} type="button" aria-haspopup="listbox" aria-expanded={open} aria-controls={open ? lid : undefined} aria-label={`${label}: ${current ? (typeof current.label === 'string' ? current.label : current.value) : placeholder}`}
        data-testid={testId ? `${testId}-trigger` : undefined}
        onClick={() => setOpen(!open)} onKeyDown={(e) => { if (!open && (e.key === 'ArrowDown' || e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); setOpen(true) } else if (open) keys(e) }}
        className={cn('input flex w-full items-center gap-2 pr-8 text-left cursor-pointer', triggerClassName)}>
        {icon}
        <span className={cn('min-w-0 flex-1 truncate', !current && 'text-ink-3')} title={current?.short && typeof current.label === 'string' ? current.label : undefined}>{current ? (current.short || current.label || current.value) : placeholder}</span>
        <ChevronDown className={cn('pointer-events-none absolute right-2.5 top-1/2 h-4 w-4 -translate-y-1/2 text-ink-3 transition-transform duration-200', open && 'rotate-180')} aria-hidden />
      </button>
      {open && (
        <div className={cn('absolute z-50 mt-1.5 w-full min-w-[260px] max-w-[min(92vw,440px)] rounded-xl border border-line bg-raised shadow-lift animate-pop origin-top', align === 'right' && 'right-0')}>
          {searchable && (
            <div className="flex items-center gap-2 border-b border-line px-3">
              <Search className="h-4 w-4 shrink-0 text-ink-3" aria-hidden />
              <input autoFocus value={q} onChange={(e) => { setQ(e.target.value); setHi(0) }} onKeyDown={keys} placeholder={`Search ${label.toLowerCase()}…`} aria-label={`Search ${label.toLowerCase()}`}
                aria-controls={lid} aria-activedescendant={filtered[hi] ? `${lid}-${hi}` : undefined} data-testid={testId ? `${testId}-search` : undefined}
                className="h-10 w-full bg-transparent text-[13.5px] outline-none placeholder:text-ink-3" />
            </div>)}
          <ul ref={list} id={lid} role="listbox" aria-label={label} tabIndex={searchable ? -1 : 0} onKeyDown={searchable ? undefined : keys}
            aria-activedescendant={!searchable && filtered[hi] ? `${lid}-${hi}` : undefined} className="max-h-72 overflow-y-auto py-1 scroll-thin outline-none">
            {filtered.length === 0 && <li className="px-3 py-6 text-center text-[13px] text-ink-3">No matches for “{q}”</li>}
            {filtered.map((o, i) => (
              <li key={o.value} id={`${lid}-${i}`} data-i={i} role="option" aria-selected={o.value === value} onMouseEnter={() => setHi(i)} onMouseDown={(e) => { e.preventDefault(); pick(o.value) }}
                data-testid={testId ? `${testId}-opt-${o.value}` : undefined}
                className={cn('mx-1 flex cursor-pointer items-center gap-2 rounded-lg px-2.5 py-1.5 text-[13.5px] transition-colors duration-100', i === hi && 'bg-sunken')}>
                <Check className={cn('h-3.5 w-3.5 shrink-0 text-brand-600', o.value !== value && 'invisible')} strokeWidth={3} aria-hidden />
                <span className="min-w-0 flex-1 truncate">{o.label || o.value}</span>
                {o.hint && <span className="shrink-0 text-[12px] text-ink-3">{o.hint}</span>}
              </li>))}
          </ul>
        </div>)}
    </div>
  )
}
