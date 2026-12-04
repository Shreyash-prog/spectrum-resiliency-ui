// Focus mode for the Insight Agent chat: the same mounted chat becomes a full-screen layer (see focusMode.ts for the rules).
// This file holds the parts that touch the page: the toggle, the slim command bar, the settings, and the layer behaviour
// (page behind made inert, scroll locked, Escape and Tab handled, focus sent in and returned, an announcement for screen readers).
import { useEffect, useRef, useState, type RefObject } from 'react'
import { ArrowDownToLine, Copy, Download, FileText, History, ListTree, Maximize2, MessageSquarePlus, Minimize2, PanelRight, Paperclip, SquareSlash, Bookmark } from 'lucide-react'
import { cn } from '@/lib/utils'
import { enterFocus, escapeAction, exitFocus, FOCUS_KEYS, isShortcut, keyFor, readFlag, setDrawer, shortcutLabel, toggleFocus, useFocusMode, wantsFocusFromUrl, withFocusParam, writeFlag } from './focusMode'
import './focusMode.css'

const mac = () => typeof navigator !== 'undefined' && /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent || '')
const TOGGLE_ID = 'fm-toggle'

/** The labelled button in the chat header that enters or leaves focus mode. */
export function FocusToggle() {
  const { phase } = useFocusMode()
  const on = phase === 'on'
  const tip = `${on ? 'Leave' : 'Enter'} focus mode (${shortcutLabel(mac())})`
  return (
    <button type="button" id={TOGGLE_ID} onClick={toggleFocus} aria-pressed={on} title={tip} aria-label={on ? 'Leave focus mode' : 'Focus mode'} data-testid="focus-toggle"
      className="fm-toggle clay-btn inline-flex min-h-[44px] items-center gap-2 px-3.5 text-[12.5px] font-semibold text-ink-2 hover:text-ink cursor-pointer">
      {on ? <Minimize2 className="h-4 w-4" aria-hidden /> : <Maximize2 className="h-4 w-4" aria-hidden />}<span>{on ? 'Leave focus' : 'Focus mode'}</span>
    </button>
  )
}

type Cmd = { key: string; label: string; icon: typeof Copy; onClick: () => void; disabled?: boolean; title?: string; href?: string; primary?: boolean }
const btn = 'fm-cmd clay-btn inline-flex min-h-[44px] items-center gap-2 px-3 text-[12.5px] font-semibold text-ink-2 hover:text-ink disabled:opacity-45 cursor-pointer'

/** The slim bar across the top of focus mode: where you are, and the things you reach for during an analysis. */
export function FocusBar(p: {
  title: string; busy: boolean; showJump: boolean; hasAnswer: boolean; reportUrl?: string; reportTitle?: string
  onNew: () => void; onAttach: () => void; onSlash: () => void; onEvidence: () => void; onCopy: () => void; onReports: () => void; onSaved: () => void; onJump: () => void
}) {
  const f = useFocusMode()
  const cmds: Cmd[] = [
    { key: 'new', label: 'New chat', icon: MessageSquarePlus, onClick: p.onNew },
    { key: 'attach', label: 'Attach file', icon: Paperclip, onClick: p.onAttach },
    { key: 'slash', label: 'Intents', icon: SquareSlash, onClick: p.onSlash, title: 'Show the / intents (lineage, why, compare, report and more)' },
    { key: 'evidence', label: 'Evidence trail', icon: ListTree, onClick: p.onEvidence, disabled: !p.hasAnswer, title: p.hasAnswer ? 'Open or close how the latest answer was determined' : 'Ask something first' },
    { key: 'copy', label: 'Copy answer', icon: Copy, onClick: p.onCopy, disabled: !p.hasAnswer, title: p.hasAnswer ? 'Copy the latest answer as text' : 'Ask something first' },
    { key: 'report', label: 'Download report', icon: Download, onClick: () => undefined, href: p.reportUrl, disabled: !p.reportUrl, title: p.reportUrl ? `Download ${p.reportTitle || 'the report'}` : 'The latest answer has no report' },
    { key: 'reports', label: 'Reports library', icon: FileText, onClick: p.onReports },
    { key: 'saved', label: 'Saved queries', icon: Bookmark, onClick: p.onSaved },
  ]
  return (
    <div className="fm-bar" data-testid="focus-bar" role="toolbar" aria-label="Focus mode tools">
      <button type="button" onClick={exitFocus} data-testid="focus-exit" className={cn(btn, 'clay-btn-primary text-ink')} title={`Leave focus mode (Esc, or ${shortcutLabel(mac())})`}>
        <Minimize2 className="h-4 w-4" aria-hidden /><span>Exit focus</span>
      </button>
      <p className="fm-title" title={p.title}>{p.title}{p.busy && <span className="fm-busy" aria-hidden />}</p>
      <div className="fm-cmds">
        {cmds.map((c) => c.href && !c.disabled
          ? <a key={c.key} href={c.href} download className={btn} title={c.title} data-testid={`focus-${c.key}`}><c.icon className="h-4 w-4" aria-hidden /><span className="fm-lbl">{c.label}</span></a>
          : <button key={c.key} type="button" onClick={c.onClick} disabled={c.disabled} title={c.title || c.label} aria-label={c.label} data-testid={`focus-${c.key}`} className={btn}><c.icon className="h-4 w-4" aria-hidden /><span className="fm-lbl">{c.label}</span></button>)}
        {p.showJump && <button type="button" onClick={p.onJump} className={btn} data-testid="focus-jump" title="Scroll to the latest message"><ArrowDownToLine className="h-4 w-4" aria-hidden /><span className="fm-lbl">Jump to latest</span></button>}
      </div>
      <div className="fm-drawers">
        <button type="button" onClick={() => setDrawer('left', !f.left)} aria-pressed={f.left} aria-controls="fm-left" className={btn} data-testid="focus-left" title="Chats, reports and saved queries"><History className="h-4 w-4" aria-hidden /><span className="fm-lbl">Chats and library</span></button>
        <button type="button" onClick={() => setDrawer('right', !f.right)} aria-pressed={f.right} aria-controls="fm-right" className={btn} data-testid="focus-right" title="Scope, run log, meters, connectors and open items"><PanelRight className="h-4 w-4" aria-hidden /><span className="fm-lbl">Details</span></button>
      </div>
    </div>
  )
}

/** A checkbox at the top of the left drawer: open the agent in focus mode by default (remembered per person). */
export function FocusSettings({ who }: { who?: string | null }) {
  const key = keyFor(FOCUS_KEYS.def, who)
  const [on, setOn] = useState(() => readFlag(typeof localStorage === 'undefined' ? null : localStorage, key))
  return (
    <label className="fm-setting" data-testid="focus-default">
      <input type="checkbox" checked={on} onChange={(e) => { setOn(e.target.checked); writeFlag(localStorage, key, e.target.checked) }} />
      <span>Open the agent in focus mode by default</span>
    </label>
  )
}

/** On first mount of the agent workspace: open in focus mode when the person asked for it (setting or ?focus=1). Keeps ?focus=1 in step. */
export function useFocusBoot(who: string | null | undefined, enabled: boolean) {
  const { phase } = useFocusMode()
  const booted = useRef(false)
  useEffect(() => {
    if (!enabled || booted.current) return
    booted.current = true
    const deep = wantsFocusFromUrl(location.search, location.hash)
    if (deep || readFlag(localStorage, keyFor(FOCUS_KEYS.def, who))) enterFocus()
  }, [enabled, who])
  useEffect(() => {
    if (!enabled || !booted.current) return
    const next = withFocusParam(location.search, phase === 'on')
    if (next !== location.search) history.replaceState(history.state, '', location.pathname + next + (location.hash === '#focus' ? '' : location.hash))
  }, [phase, enabled])
  useEffect(() => () => { if (enabled) exitFocus() }, [enabled])     // leaving the page leaves focus mode
}

const FOCUSABLE = 'a[href],button:not([disabled]),textarea:not([disabled]),input:not([disabled]):not([type=hidden]),select:not([disabled]),[tabindex]:not([tabindex="-1"])'

/** While focus mode is open: the page behind is inert and hidden from screen readers, scrolling is locked, Escape and Tab are handled, and focus goes in and comes back. */
export function useFocusLayer(layer: RefObject<HTMLElement | null>, active: boolean, enabled: boolean) {
  const f = useFocusMode()
  const [msg, setMsg] = useState('')
  const was = useRef(false)
  const fl = useRef(f); fl.current = f
  useEffect(() => {
    if (active === was.current) return
    setMsg(active ? 'Entered focus mode' : 'Exited focus mode')
    if (!active && was.current) requestAnimationFrame(() => document.getElementById(TOGGLE_ID)?.focus())
    was.current = active
  }, [active])
  useEffect(() => {
    const el = layer.current
    if (!active || !el) return
    document.documentElement.classList.add('fm-lock')
    const touched: HTMLElement[] = []
    const lifted: HTMLElement[] = []      // a hover lift (transform) on a card around the chat would make the layer relative to that card, not the screen
    for (let a = el.parentElement; a && a !== document.body; a = a.parentElement) { a.classList.add('fm-ancestor'); lifted.push(a) }
    for (let n: HTMLElement | null = el; n && n !== document.body; n = n.parentElement) {
      const parent: HTMLElement | null = n.parentElement
      if (!parent) break
      for (const sib of Array.from(parent.children) as Element[]) {
        if (sib === n || !(sib instanceof HTMLElement) || sib.hasAttribute('inert') || sib.matches('[data-sonner-toaster],section[aria-label^="Notifications"],script,style,link')) continue
        sib.setAttribute('inert', ''); sib.setAttribute('aria-hidden', 'true'); touched.push(sib)
      }
    }
    requestAnimationFrame(() => el.querySelector<HTMLElement>('textarea[aria-label="Ask the agent"]')?.focus())
    const onKey = (e: KeyboardEvent) => {
      if (isShortcut(e)) { e.preventDefault(); exitFocus(); return }
      if (e.key === 'Escape') {
        const t = e.target as HTMLElement | null
        const popoverOpen = !!el.querySelector('[role="menu"],[role="listbox"],[role="dialog"]') || !!document.querySelector('[aria-haspopup][aria-expanded="true"]')
        const a = escapeAction({ defaultPrevented: e.defaultPrevented, targetIsEditBox: t?.getAttribute?.('aria-label') === 'Edit your question', popoverOpen, leftOpen: fl.current.left, rightOpen: fl.current.right })
        if (a === 'exit') { e.preventDefault(); exitFocus() } else if (a === 'close-left') { e.preventDefault(); setDrawer('left', false) } else if (a === 'close-right') { e.preventDefault(); setDrawer('right', false) }
        return
      }
      if (e.key === 'Tab') {                               // keep Tab inside the layer
        const items = Array.from(el.querySelectorAll<HTMLElement>(FOCUSABLE)).filter((x) => !x.closest('[inert]') && getComputedStyle(x).visibility !== 'hidden' && x.getClientRects().length > 0)
        if (!items.length) return
        const first = items[0], last = items[items.length - 1], cur = document.activeElement
        if (e.shiftKey && (cur === first || !el.contains(cur))) { e.preventDefault(); last.focus() } else if (!e.shiftKey && (cur === last || !el.contains(cur))) { e.preventDefault(); first.focus() }
      }
    }
    addEventListener('keydown', onKey)
    return () => {
      removeEventListener('keydown', onKey)
      document.documentElement.classList.remove('fm-lock')
      touched.forEach((s) => { s.removeAttribute('inert'); s.removeAttribute('aria-hidden') })
      lifted.forEach((a) => a.classList.remove('fm-ancestor'))
    }
  }, [active, layer])
  // the shortcut also opens it (when not already open) anywhere on the agent page
  useEffect(() => {
    if (!enabled) return
    const h = (e: KeyboardEvent) => { if (!fl.current.phase || fl.current.phase === 'off') { if (isShortcut(e)) { e.preventDefault(); enterFocus() } } }
    addEventListener('keydown', h)
    return () => removeEventListener('keydown', h)
  }, [enabled])
  return msg
}
