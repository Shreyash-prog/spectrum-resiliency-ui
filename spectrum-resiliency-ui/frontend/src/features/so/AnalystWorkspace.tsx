// Insight Agent workspace pieces, brought over from the Data Analysis Agent's own UI and restyled:
// chat history rail, the live run flow ("how the agents work together"), memory switch, and reports in reach.
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Brain, Download, FileSpreadsheet, FileText, X } from 'lucide-react'
import { toast } from 'sonner'
import { api } from '@/lib/api'
import { useEnv } from '@/lib/env'
import { cn } from '@/lib/utils'
import { flowPlacement, followScroll, wrapLabel } from './runFlowLayout'
import { flowNodes, flowStatus, type FlowStatus, type FlowTurn, type FNode } from './runFlowState'

// ------------------------------------------------------------------ memory

export type MemoryMode = 'off' | 'use' | 'learn'
const MEM_KEY = 'so_memory'
/** The person's own choice, else Learn (the office default: remembers tables, answers and corrections, which is what keeps later answers cheap). */
export function readMemory(): MemoryMode {
  try { const v = localStorage.getItem(MEM_KEY); return v === 'off' || v === 'use' || v === 'learn' ? v : 'learn' } catch { return 'learn' }
}
/** What is really sent: Learn needs the live analysis engine, so without it the setting reads (and acts) as On. */
export const effectiveMemory = (m: MemoryMode, learnAvailable: boolean): MemoryMode => (m === 'learn' && !learnAvailable ? 'use' : m)
/** What the answer settings can really do for this person now, as the server reports it (GET /copilot/budget `capabilities`). */
export type EngineCapabilities = { engine_path?: string; memory_learn?: boolean; documents?: boolean; datasets?: boolean; dashboards?: boolean; critique?: boolean; skills_learn?: boolean; reason?: string | null }
type EngineState = { capabilities?: EngineCapabilities; claude_available?: boolean; insight_engine?: string } | null | undefined
/** Can Learn be chosen? The server's flag decides when it sends one (Kiro on the full analysis engine: yes; Kiro on the lighter agent: no);
 *  a server that sends none keeps the earlier rule (Claude is available). */
export const canLearn = (b: EngineState): boolean => (typeof b?.capabilities?.memory_learn === 'boolean' ? b.capabilities.memory_learn : !!b?.claude_available)
/** Why Learn is greyed out, in the person's terms. */
export const learnOffReason = (b: EngineState): string => (b?.insight_engine === 'kiro' && b?.capabilities?.engine_path === 'light'
  ? 'Learning across chats needs the full analysis engine. Kiro runs on the lighter agent here, so memory is this chat only.'
  : 'Learning across chats needs the live analysis engine; not available in DEMO.')
export function MemorySwitch({ value, onChange, learnAvailable, offReason }: { value: MemoryMode; onChange: (m: MemoryMode) => void; learnAvailable: boolean; offReason?: string }) {
  const opts: { v: MemoryMode; label: string; tip: string; off?: boolean }[] = [
    { v: 'off', label: 'Off', tip: 'Each question stands alone: nothing from earlier is used and nothing is remembered.' },
    { v: 'use', label: 'On', tip: 'Follow-ups use this conversation and what is already known about the tables. Nothing new is stored.' },
    { v: 'learn', label: 'Learn', tip: learnAvailable ? 'Learn: remembers tables, answers and corrections, so later answers use fewer tokens. What it learns about a database is shared with others who can use that database; your own preferences stay private to you. Stored on this server only.' : (offReason || 'Learning across chats needs the live analysis engine; not available in DEMO.'), off: !learnAvailable },
  ]
  const shown = effectiveMemory(value, learnAvailable)
  return (
    <div className="flex items-center gap-1.5 text-[12px] text-ink-2" data-testid="memory-switch" title="Memory. Learn remembers tables, answers and corrections and uses fewer tokens; On uses this chat only; Off remembers nothing.">
      <Brain className="h-3.5 w-3.5 text-ink-3" aria-hidden /><span className="sr-only">Memory</span>
      <div role="radiogroup" aria-label="Memory" className="flex rounded-full border border-line bg-sunken p-0.5">
        {opts.map((o) => (
          <button key={o.v} type="button" role="radio" aria-checked={shown === o.v} disabled={o.off} title={o.tip} data-testid={`memory-${o.v}`}
            onClick={() => { onChange(o.v); try { localStorage.setItem(MEM_KEY, o.v) } catch { /* private mode */ } }}
            className={cn('rounded-full px-2.5 py-0.5 text-[12px] font-semibold transition-colors duration-200 cursor-pointer disabled:cursor-not-allowed disabled:opacity-40',
              shown === o.v ? 'bg-[rgb(var(--fill))] text-white shadow-[0_4px_10px_-6px_rgb(var(--fill)/.45)]' : 'text-ink-2 hover:text-ink')}>{o.label}</button>))}
      </div>
    </div>
  )
}

// (the chat list lives in ChatRail.tsx)

// ------------------------------------------------------------------ run flow: how the agents work together

export type { FlowTurn } from './runFlowState'

/** The circuit: chips on a board in a snake layout; traces fill with the workspace colour as each stage completes and a
 *  packet travels along the trace into the active stage. */
function Circuit({ nodes }: { nodes: FNode[] }) {
  const COLS = 4, W = 420, cw = W / COLS, rh = 128       // rows are tall enough for a two-line title and a two-line note
  const pos = (i: number) => { const r = Math.floor(i / COLS), c = r % 2 === 0 ? i % COLS : COLS - 1 - (i % COLS); return { x: cw * c + cw / 2, y: 44 + r * rh } }
  const H = 44 + Math.ceil(nodes.length / COLS) * rh - 24
  const edges = nodes.slice(1).map((n, i) => {
    const a = pos(i), b = pos(i + 1)
    // same row: straight; next row: round the outside edge of the board so labels stay clear
    const side = a.x > W / 2 ? 1 : -1, out = a.x + side * 42
    const d = a.y === b.y ? `M${a.x + (b.x > a.x ? 24 : -24)} ${a.y} H${b.x + (b.x > a.x ? -24 : 24)}` : `M${a.x + side * 24} ${a.y} H${out} V${b.y} H${b.x + side * 24}`
    const len = a.y === b.y ? Math.abs(b.x - a.x) - 48 : 2 * 18 + (b.y - a.y)
    return { d, len, to: n }
  })
  return (
    <svg viewBox={`0 0 ${W} ${H}`} className="fc-svg" role="img" aria-label={nodes.map((n) => `${n.title}: ${n.state}`).join(', ')}>
      <defs><filter id="fc-glow" x="-50%" y="-50%" width="200%" height="200%"><feGaussianBlur stdDeviation="2.4" result="b" /><feMerge><feMergeNode in="b" /><feMergeNode in="SourceGraphic" /></feMerge></filter></defs>
      {edges.map((e, i) => (
        <g key={`e${i}`}>
          <path d={e.d} className="fc-trace" />
          <path d={e.d} className={cn('fc-fill', e.to.state === 'fail' && 'fc-fill-fail')} style={{ strokeDasharray: e.len, strokeDashoffset: e.to.state === 'wait' ? e.len : 0 }} />
          {e.to.state === 'active' && <circle r="3.6" className="fc-packet" filter="url(#fc-glow)"><animateMotion dur="1.1s" repeatCount="indefinite" path={e.d} /></circle>}
        </g>))}
      {nodes.map((n, i) => { const { x, y } = pos(i); return (
        <g key={n.key} className={cn('fc-chip', `fc-${n.state}`)} transform={`translate(${x} ${y})`} data-testid="flow-chip" data-state={n.state}>
          <title>{`${i + 1}. ${n.title} · ${n.sub}: ${n.tip}${n.meta ? ` (${n.meta})` : ''}`}</title>
          {[-12, 0, 12].map((p) => <g key={p}><line x1={p} y1={-28} x2={p} y2={-23} className="fc-pin" /><line x1={p} y1={23} x2={p} y2={28} className="fc-pin" /></g>)}
          <rect x={-23} y={-23} width={46} height={46} rx={13} className="fc-body" />
          {n.state === 'done' ? <path d="M-7 0 L-2 5 L8 -6" className="fc-tick" /> : n.state === 'fail' ? <path d="M-6 -6 L6 6 M6 -6 L-6 6" className="fc-tick" /> : <text y={5} textAnchor="middle" className="fc-num">{i + 1}</text>}
          {(() => { const tl = wrapLabel(n.title, 15), sl = wrapLabel(n.sub, 19); return <>
            <text y={44} textAnchor="middle" className="fc-label">{tl.map((l, k) => <tspan key={k} x={0} dy={k ? 14 : 0}>{l}</tspan>)}</text>
            <text y={44 + tl.length * 14} textAnchor="middle" className="fc-sub">{sl.map((l, k) => <tspan key={k} x={0} dy={k ? 12.5 : 0}>{l}</tspan>)}</text></> })()}
        </g>) })}
    </svg>
  )
}

/** Corner chip with a progress ring; hover or click opens the circuit popup (click pins it). */
export function FlowDock({ turn }: { turn?: FlowTurn }) {
  const [open, setOpen] = useState(false)
  const [pinned, setPinned] = useState(false)
  const btn = useRef<HTMLButtonElement>(null)
  if (!turn) return null
  const nodes = flowNodes(turn)
  const status = flowStatus(turn, nodes)                        // after any end: the final count and Done / Failed / Stopped, never a stale position
  const current = nodes.find((n) => n.key === status.currentKey) || nodes[nodes.length - 1]
  const idx = status.currentIndex
  const pct = status.pct, R = 13, C = 2 * Math.PI * R
  const show = open || pinned
  return <FlowDockView turn={turn} nodes={nodes} current={current} idx={idx} pct={pct} R={R} C={C} show={show} pinned={pinned} setOpen={setOpen} setPinned={setPinned} btn={btn} status={status} />
}

function FlowDockView({ turn, nodes, current, idx, pct, R, C, show, pinned, setOpen, setPinned, btn, status }: {
  turn: FlowTurn; nodes: FNode[]; current: FNode; idx: number; pct: number; R: number; C: number; show: boolean; pinned: boolean
  setOpen: (v: boolean) => void; setPinned: (v: boolean) => void; btn: React.RefObject<HTMLButtonElement>; status: FlowStatus
}) {
  const dock = useRef<HTMLDivElement>(null)
  const scroller = useRef<HTMLDivElement>(null)
  const follow = useRef(true)                                   // the list follows the running step until the person scrolls away from it
  const [place, setPlace] = useState<{ left: number; width: number; maxHeight: number } | null>(null)
  const fit = useCallback(() => {
    const r = dock.current?.getBoundingClientRect()
    if (r) setPlace((p) => { const n = flowPlacement(r, { width: window.innerWidth, height: window.innerHeight }); return p && p.left === n.left && p.width === n.width && p.maxHeight === n.maxHeight ? p : n })
  }, [])
  useLayoutEffect(() => {                                       // the panel stays inside the window: placed under the button, as tall as the room below it
    if (!show) return
    fit()
    window.addEventListener('resize', fit)
    window.addEventListener('scroll', fit, true)
    return () => { window.removeEventListener('resize', fit); window.removeEventListener('scroll', fit, true) }
  }, [show, fit])
  useEffect(() => { if (show) follow.current = true }, [show])
  const activeKey = current.key, live = !!turn.streaming, count = nodes.length
  useEffect(() => {                                             // bring the running (or latest) step into view inside the panel; the page never moves
    const sc = scroller.current
    if (!show || !sc || !follow.current || !place) return
    const chips = sc.querySelectorAll<SVGGElement>('[data-testid="flow-chip"]')
    const chip = Array.from(chips).find((c) => c.dataset.state === 'active' || c.dataset.state === 'fail') || (live ? chips[chips.length - 1] : null)
    if (!chip) return
    const cr = chip.getBoundingClientRect(), sr = sc.getBoundingClientRect()
    const top = followScroll({ top: cr.top - sr.top + sc.scrollTop, bottom: cr.bottom - sr.top + sc.scrollTop + 40 }, { scrollTop: sc.scrollTop, height: sc.clientHeight, scrollHeight: sc.scrollHeight })
    if (top != null) sc.scrollTop = top
  }, [show, activeKey, live, count, place])
  const away = () => { follow.current = false }
  const failed = nodes.map((n, i) => ({ n, i })).filter((x) => x.n.state === 'fail')
  return (
    <div ref={dock} className="fc-dock" onMouseEnter={() => setOpen(true)} onMouseLeave={() => setOpen(false)} data-testid="flow-dock"
      onKeyDown={(e) => { if (e.key === 'Escape' && show) { e.stopPropagation(); setOpen(false); setPinned(false); btn.current?.focus() } }}>
      <button ref={btn} type="button" className={cn('fc-chipbtn', status.live && 'is-live')} aria-expanded={show} data-state={status.state} aria-label={status.live ? `Run flow: step ${idx} of ${nodes.length}, ${current.title}. ${pinned ? 'Unpin' : 'Pin'} the circuit` : `Run flow: ${status.label}, ${status.done} of ${status.total} steps finished. ${pinned ? 'Unpin' : 'Pin'} the circuit`} onClick={() => setPinned(!pinned)} data-testid="flow-dock-btn">
        <svg viewBox="0 0 32 32" className="fc-ring" aria-hidden><circle cx="16" cy="16" r={R} className="fc-ring-bg" /><circle cx="16" cy="16" r={R} className="fc-ring-fg" style={{ strokeDasharray: C, strokeDashoffset: C * (1 - pct) }} /></svg>
        <span className="min-w-0 text-left"><span className="block text-[11.5px] font-semibold uppercase tracking-[.06em] text-ink-3">Run flow · {status.count}</span><span className={cn('fc-sub block truncate text-[12.5px] font-semibold', status.state === 'failed' ? 'text-bad' : 'text-ink')} data-testid="flow-dock-state">{status.label}</span></span>
      </button>
      {show && (
        <div className="fc-pop fc-pop-fit" role="group" aria-label="How this answer was produced" data-testid="run-flow"
          style={place ? { left: place.left, right: 'auto', width: place.width, maxHeight: place.maxHeight } : { visibility: 'hidden' }}>
          <div className="fc-pop-head" data-testid="run-flow-head">
            <div className="mb-1 flex items-center gap-2"><span className="text-[13.5px] font-semibold text-ink">How this answer was produced</span><span className="text-[11.5px] tabular text-ink-3">{status.count}{status.live ? '' : ` · ${status.label}`}</span>{pinned && <button type="button" className="ml-auto rounded-full p-1 text-ink-3 hover:bg-hover hover:text-ink cursor-pointer" aria-label="Close" onClick={() => setPinned(false)}><X className="h-3.5 w-3.5" /></button>}</div>
            <p className="truncate text-[12px] text-ink-3" title={turn.question}>{turn.question}</p>
          </div>
          <div ref={scroller} className="fc-pop-scroll scroll-thin" tabIndex={0} role="region" aria-label={`Steps of this answer, ${nodes.length} in all. Scroll with the arrow keys.`} data-testid="run-flow-scroll"
            onWheel={away} onTouchMove={away} onKeyDown={(e) => { if (['ArrowUp', 'ArrowDown', 'PageUp', 'PageDown', 'Home', 'End', ' '].includes(e.key)) away() }} onPointerDown={away}>
            <Circuit nodes={nodes} />
            {failed.length > 0 && <ul className="mt-2 space-y-1.5" data-testid="run-flow-failed">
              {failed.map(({ n, i }) => <li key={n.key} className="rounded-xl bg-bad/10 px-3 py-2 text-[12px] leading-snug text-ink ring-1 ring-bad/35"><span className="font-semibold text-bad">Step {i + 1} · {n.title}: {n.sub}.</span> <span className="break-words">{n.tip}</span></li>)}
            </ul>}
            <p className="mt-2 text-[11.5px] text-ink-3">Hover a chip for what it does. Every tool is read-only.</p>
          </div>
        </div>)}
    </div>
  )
}

// ------------------------------------------------------------------ reports, in reach

type Rep = { report_id: string; title: string; kind: string; created_at: number; url: string }
export function ReportsPanel() {
  const { env } = useEnv()
  const qc = useQueryClient()
  const list = useQuery({ queryKey: ['so-reports', env], queryFn: () => api<{ items: Rep[] }>('/so/reports') })
  const gen = useMutation({ mutationFn: (fmt: string) => api<{ title: string; url: string }>(`/so/reports?fmt=${fmt}`, { method: 'POST' }),
    onSuccess: (r) => { qc.invalidateQueries({ queryKey: ['so-reports', env] }); toast.success(`${r.title} is ready`, { action: { label: 'Download', onClick: () => { const a = document.createElement('a'); a.href = r.url; a.download = ''; a.click() } } }) },
    onError: (e: Error) => toast.error(e.message) })
  return (
    <div className="space-y-3 p-3" data-testid="reports-panel">
      <div className="grid grid-cols-2 gap-2">
        <button type="button" onClick={() => gen.mutate('pdf')} disabled={gen.isPending} data-testid="panel-gen-pdf" className="flex items-center justify-center gap-1.5 rounded-full clay-btn px-3 py-2 text-[12.5px] font-semibold disabled:opacity-60 cursor-pointer">
          <FileText className="h-3.5 w-3.5" />{gen.isPending && gen.variables === 'pdf' ? 'Building…' : 'PDF report'}</button>
        <button type="button" onClick={() => gen.mutate('xlsx')} disabled={gen.isPending} className="flex items-center justify-center gap-1.5 rounded-full border border-line bg-surface px-3 py-2 text-[12.5px] font-semibold text-ink disabled:opacity-60 cursor-pointer">
          <FileSpreadsheet className="h-3.5 w-3.5" />{gen.isPending && gen.variables === 'xlsx' ? 'Building…' : 'Excel'}</button>
      </div>
      <p className="text-[12px] text-ink-3">Built from the current evidence; private to you. Ask “Create an executive report” in the chat for the same.</p>
      <ul className="space-y-1.5">
        {!list.data?.items.length && <li className="py-3 text-center text-[12.5px] text-ink-3">No reports yet.</li>}
        {(list.data?.items || []).slice(0, 8).map((r) => (
          <li key={r.report_id} className="flex items-center gap-2.5 rounded-xl border border-line bg-surface px-3 py-2">
            <span className="grid h-8 w-8 shrink-0 place-items-center rounded-lg bg-[rgb(var(--c,0_123_255)/.12)] text-brand-600">{r.kind === 'xlsx' ? <FileSpreadsheet className="h-4 w-4" /> : <FileText className="h-4 w-4" />}</span>
            <span className="min-w-0 flex-1"><span className="block truncate text-[12.5px] font-semibold text-ink">{r.title}</span><span className="text-[11.5px] text-ink-3">{r.kind.toUpperCase()} · {new Date(r.created_at * 1000).toLocaleString([], { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' })}</span></span>
            <a href={r.url} download aria-label={`Download ${r.title}`} data-testid="panel-report-download" className="rounded-full p-2 text-ink-2 transition-colors hover:bg-hover hover:text-ink"><Download className="h-4 w-4" /></a>
          </li>))}
      </ul>
    </div>
  )
}
