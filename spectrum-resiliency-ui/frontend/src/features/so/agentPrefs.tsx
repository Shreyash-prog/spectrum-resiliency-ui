// How the Insight Agent answers (mode, depth, memory): one shared store, so the controls can live in the left sidebar while the chat reads them.
import { useEffect, useRef, useState, useSyncExternalStore } from 'react'
import { SlidersHorizontal } from 'lucide-react'
import { canLearn, learnOffReason, MemorySwitch, readMemory, type MemoryMode } from './AnalystWorkspace'
import { DepthSwitch, readDepth, type Depth } from './agentSpace'
import { ModeSwitch, readMode, saveMode, type Mode } from './composerControls'
import { useClaudeBudget } from './analysisSources'

export type AgentPrefs = { mode: Mode; depth: Depth; memory: MemoryMode; picked: { mode: string; why?: string } | null }
let state: AgentPrefs = { mode: readMode(), depth: readDepth(), memory: readMemory(), picked: null }
const subs = new Set<() => void>()
export const getPrefs = () => state
const keep = (k: string, v: string) => { try { localStorage.setItem(k, v) } catch { /* private mode */ } }
/** Change the shared answer settings and remember them: every setter persists, so a slash command or a sidebar click both survive a reload. */
export function setPrefs(p: Partial<AgentPrefs>) {
  state = { ...state, ...p }
  if (p.mode) saveMode(p.mode)
  if (p.depth) keep('so_depth', p.depth)
  if (p.memory) keep('so_memory', p.memory)
  subs.forEach((f) => f())
}
const subscribe = (f: () => void) => { subs.add(f); return () => { subs.delete(f) } }

export function useAgentPrefs() {
  const s = useSyncExternalStore(subscribe, getPrefs, getPrefs)
  return { ...s, setMode: (mode: Mode) => setPrefs({ mode }), setDepth: (depth: Depth) => setPrefs({ depth }), setMemory: (memory: MemoryMode) => setPrefs({ memory }) }
}

/** The three answer settings, labelled, for the left sidebar. Wide screens show them inline; narrow screens fold them behind one labelled button. */
export function AgentModeControls() {
  const p = useAgentPrefs()
  const claude = useClaudeBudget()
  const [open, setOpen] = useState(false)
  const ref = useRef<HTMLDivElement>(null)
  const btn = useRef<HTMLButtonElement>(null)
  useEffect(() => {
    if (!open) return
    const h = (e: PointerEvent) => { if (!ref.current?.contains(e.target as Node)) setOpen(false) }
    const k = (e: KeyboardEvent) => { if (e.key === 'Escape') { setOpen(false); btn.current?.focus() } }       // focus goes back to the button that opened it
    addEventListener('pointerdown', h); addEventListener('keydown', k)
    return () => { removeEventListener('pointerdown', h); removeEventListener('keydown', k) }
  }, [open])
  return (
    <div ref={ref} className="ar-agent-ctl" data-testid="agent-mode-controls" data-open={open}>
      <button ref={btn} type="button" className="ar-ctl-btn" aria-expanded={open} aria-controls="ar-ctl-panel" aria-label="Answer settings" title="Answer settings: mode, length, memory" onClick={() => setOpen(!open)}>
        <SlidersHorizontal className="h-[18px] w-[18px]" aria-hidden /><span className="ar-ctl-btn-lbl">Answer settings</span>
      </button>
      <div id="ar-ctl-panel" role="group" aria-label="Answer settings" className="ar-ctl-panel">
        <p className="ar-ctl-h">Answer settings</p>
        <div className="ar-ctl-row"><span className="ar-ctl-l">How much work</span><ModeSwitch value={p.mode} onChange={p.setMode} picked={p.picked} /></div>
        <div className="ar-ctl-row"><span className="ar-ctl-l">Answer length</span><DepthSwitch value={p.depth} onChange={p.setDepth} /></div>
        <div className="ar-ctl-row"><span className="ar-ctl-l">Memory</span><MemorySwitch value={p.memory} onChange={p.setMemory} learnAvailable={canLearn(claude.data)} offReason={learnOffReason(claude.data)} /></div>
      </div>
    </div>
  )
}
