// Quick switcher (Ctrl/Cmd+K): the last chats, running ones first, so a chat is always findable. Arrow keys move, Enter opens, Escape closes.
import { useEffect, useMemo, useRef, useState } from 'react'
import { MessageSquare, PencilLine, Search } from 'lucide-react'
import { cn } from '@/lib/utils'
import { chatTitle, recentChats, type Conv } from './chatList'

export const isSwitcherShortcut = (e: { key: string; ctrlKey: boolean; metaKey: boolean; shiftKey: boolean; altKey: boolean }) => (e.ctrlKey || e.metaKey) && !e.shiftKey && !e.altKey && e.key.toLowerCase() === 'k'

export function ChatSwitcher({ open, onClose, items, current, drafts, unread, onPick, onNew }: { open: boolean; onClose: () => void; items: Conv[]; current: number | null; drafts: ReadonlySet<string>; unread: ReadonlySet<number>; onPick: (id: number) => void; onNew: () => void }) {
  const [q, setQ] = useState('')
  const [i, setI] = useState(0)
  const box = useRef<HTMLDivElement>(null), back = useRef<Element | null>(null)
  const list = useMemo(() => {
    const base = recentChats(items, current, drafts, unread, q ? 50 : 8)
    const n = q.trim().toLowerCase()
    return n ? base.filter((r) => r.title.toLowerCase().includes(n)) : base
  }, [items, current, drafts, unread, q])
  useEffect(() => { if (open) { back.current = document.activeElement; setQ(''); setI(0) } else if (back.current instanceof HTMLElement) { back.current.focus(); back.current = null } }, [open])
  useEffect(() => { setI(0) }, [q])
  if (!open) return null
  const pick = (k: number) => { const r = list[k]; if (!r) return; onClose(); if (r.id == null) onNew(); else onPick(r.id) }
  return (
    <div className="fixed inset-0 z-[90] grid place-items-start justify-items-center bg-[rgb(7_13_32/.45)] px-4 pt-[12vh]" onPointerDown={(e) => { if (e.target === e.currentTarget) onClose() }} data-testid="chat-switcher-backdrop">
      <div ref={box} role="dialog" aria-modal="true" aria-label="Switch chat" data-testid="chat-switcher" className="w-full max-w-[520px] overflow-hidden rounded-2xl border border-line bg-surface shadow-2xl"
        onKeyDown={(e) => {
          if (e.key === 'Escape') { e.stopPropagation(); onClose() }
          else if (e.key === 'ArrowDown') { e.preventDefault(); setI((x) => Math.min(list.length - 1, x + 1)) }
          else if (e.key === 'ArrowUp') { e.preventDefault(); setI((x) => Math.max(0, x - 1)) }
          else if (e.key === 'Enter') { e.preventDefault(); pick(i) }
        }}>
        <label className="flex items-center gap-2 border-b border-line px-4 py-3 text-[14px]">
          <Search className="h-4 w-4 text-ink-3" aria-hidden />
          <input autoFocus value={q} onChange={(e) => setQ(e.target.value)} placeholder="Switch to a chat" aria-label="Find a chat" role="combobox" aria-expanded="true" aria-controls="chat-switcher-list" aria-activedescendant={list[i] ? `sw-${list[i].key}` : undefined} className="min-w-0 flex-1 bg-transparent outline-none placeholder:text-ink-3" />
          <kbd className="rounded border border-line px-1.5 text-[11px] text-ink-3">Esc</kbd>
        </label>
        <ul id="chat-switcher-list" role="listbox" aria-label="Recent chats" className="max-h-[50vh] overflow-y-auto p-1.5">
          {!list.length && <li className="px-3 py-6 text-center text-[13px] text-ink-3">No other chats{q ? ` match “${q}”` : ''}.</li>}
          {list.map((r, k) => (
            <li key={r.key} id={`sw-${r.key}`} role="option" aria-selected={k === i}>
              <button type="button" tabIndex={-1} onClick={() => pick(k)} onMouseMove={() => setI(k)} data-testid="switcher-item"
                className={cn('flex min-h-[44px] w-full items-center gap-2.5 rounded-xl px-3 py-2 text-left text-[13.5px] cursor-pointer', k === i ? 'bg-brand-50 text-ink' : 'text-ink-2 hover:bg-hover')}>
                {r.id == null ? <PencilLine className="h-4 w-4 shrink-0 text-ink-3" aria-hidden /> : <MessageSquare className="h-4 w-4 shrink-0 text-ink-3" aria-hidden />}
                <span className="min-w-0 flex-1 truncate">{chatTitle({ title: r.title })}</span>
                {r.running && <span className="shrink-0 rounded-full bg-ok/15 px-2 py-0.5 text-[11px] font-semibold text-ok">Running</span>}
                {!r.running && r.unread && <span className="shrink-0 rounded-full bg-brand-50 px-2 py-0.5 text-[11px] font-semibold text-ink">New answer</span>}
                {r.draft && <span className="shrink-0 rounded-full bg-sunken px-2 py-0.5 text-[11px] font-semibold text-ink-2">Draft</span>}
              </button>
            </li>))}
        </ul>
      </div>
    </div>
  )
}
