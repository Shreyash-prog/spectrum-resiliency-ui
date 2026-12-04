// Pulse Board: the Verity Loop as a live circuit. The wire being used crackles
// like an electric arc (redrawn several times a second) with a spark running
// along it; finished wires stay lit; repair and fix loops show how often they
// fired; every station shows its state, time and count.
import './pulseBoard.css'
import { useEffect, useMemo, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { BarChart3, Bot, Brain, FileCheck2, FileStack, Play, Ruler, SearchCheck, ShieldCheck, ListChecks } from 'lucide-react'
import { cn } from '@/lib/utils'
import { ORDER, STATIONS, useVerity, type RunState, type StationId } from './verityRun'
import { motionOff } from '@/lib/motionPref'
import { BOARD, LABEL_GAP, NAME_SIZE, POS, SHORT, TIME_SIZE, WIRES, fmtTime, type WirePath } from './pulseLayout'
import { aiName } from '@/lib/gleanBridge'

const ICON: Record<StationId, typeof Bot> = { scope: Ruler, planner: Brain, factcheck: SearchCheck, author: FileStack, validator: ListChecks, guard: ShieldCheck, runner: Play, critic: FileCheck2, forecaster: BarChart3, reporter: Bot }
type Wire = WirePath

const fmtMs = (ms: number) => (ms < 1000 ? `${ms} ms` : ms < 60_000 ? `${(ms / 1000).toFixed(1)} s` : `${Math.floor(ms / 60_000)} m ${Math.round((ms % 60_000) / 1000)} s`)
const reduced = () => typeof window !== 'undefined' && motionOff()

/** A crackling arc that follows a path: points sampled along it, jittered sideways, redrawn ~14 times a second. */
function Arc({ d, color, id }: { d: string; color: string; id: string }) {
  const ref = useRef<SVGPathElement>(null)
  const [pts, setPts] = useState('')
  useEffect(() => {
    const p = ref.current
    if (!p) return
    const len = p.getTotalLength()
    const n = Math.max(10, Math.round(len / 9))
    const base = Array.from({ length: n + 1 }, (_, i) => { const a = p.getPointAtLength((len * i) / n); const b = p.getPointAtLength(Math.min(len, (len * i) / n + 0.5)); return { x: a.x, y: a.y, nx: -(b.y - a.y), ny: b.x - a.x } })
    const draw = () => setPts(base.map((q, i) => {
      const edge = i === 0 || i === n ? 0 : 1
      const m = Math.hypot(q.nx, q.ny) || 1
      const j = (Math.random() - 0.5) * 7 * edge
      return `${(q.x + (q.nx / m) * j).toFixed(1)},${(q.y + (q.ny / m) * j).toFixed(1)}`
    }).join(' '))
    draw()
    if (reduced()) return
    const t = setInterval(draw, 70)
    return () => clearInterval(t)
  }, [d])
  return (
    <g>
      <path ref={ref} d={d} fill="none" stroke="none" />
      <polyline points={pts} fill="none" stroke={color} strokeWidth="7" strokeOpacity=".35" filter={`url(#${id}-blur)`} strokeLinejoin="round" />
      <polyline points={pts} fill="none" stroke={color} strokeWidth="2.6" strokeLinejoin="round" filter={`url(#${id}-glow)`} />
      <polyline points={pts} fill="none" stroke="#fff" strokeWidth="1.1" strokeLinejoin="round" />
      {!reduced() && [0, 0.5].map((b) => (
        <circle key={b} r="4.2" fill="#fff" filter={`url(#${id}-glow)`}><animateMotion dur="0.9s" begin={`${b}s`} repeatCount="indefinite" path={d} /></circle>
      ))}
    </g>
  )
}

function hex(cx: number, cy: number, r: number) {
  return Array.from({ length: 6 }, (_, i) => { const a = (Math.PI / 3) * i + Math.PI / 6; return `${(cx + r * Math.cos(a)).toFixed(1)},${(cy + r * Math.sin(a)).toFixed(1)}` }).join(' ')
}

function useNow(on: boolean) {
  const [now, setNow] = useState(Date.now())
  useEffect(() => { if (!on) return; const t = setInterval(() => setNow(Date.now()), 250); return () => clearInterval(t) }, [on])
  return now
}

export function PulseBoard({ className, fit }: { className?: string; fit?: boolean }) {
  const s = useVerity()
  const live = s.status === 'running' || s.status === 'waiting'
  const now = useNow(live)
  const id = 'pb'
  const reached = useMemo(() => {
    const idx = ORDER.filter((k) => s.st[k].state !== 'off').map((k) => ORDER.indexOf(k))
    return idx.length ? Math.max(...idx) : -1
  }, [s.st])
  const used = (w: Wire) => s.events.some((e) => e.kind === 'handoff' && e.from === w.from && e.to === w.to)
  const activeWire = (w: Wire) => !!s.wire && s.wire[0] === w.from && s.wire[1] === w.to && live
  const elapsed = (s.finishedAt || now) - (s.startedAt || now)
  const gleanCalls = ORDER.filter((k) => STATIONS[k].by === 'Claude').reduce((a, k) => a + s.st[k].calls, 0)
  const cur = s.active || (reached >= 0 ? ORDER[reached] : null)
  return (
    <div className={cn('pb-root overflow-hidden rounded-3xl', fit && 'xl:flex xl:flex-col', 'bg-[radial-gradient(120%_80%_at_50%_0%,#10224A_0%,#0B1222_55%,#050914_100%)] text-white ring-1 ring-white/10', className)} data-testid="pulse-board">
      <div className="flex items-start justify-between gap-3 px-4 pt-4">
        <div>
          <div className="flex items-center gap-2 text-[15px] font-extrabold tracking-[-0.01em]"><span className={cn('h-2 w-2 rounded-full', live ? 'bg-cyan-300 shadow-[0_0_10px_#67E8F9] motion-safe:animate-pulse' : s.status === 'done' ? 'bg-emerald-400' : 'bg-white/30')} />Pulse Board</div>
          <div className="mt-0.5 text-[12px] text-white/80" data-testid="pulse-step">
            {s.status === 'idle' ? 'Waiting to start' : `Step ${Math.max(1, reached + 1)} of ${ORDER.length}${cur ? ` · ${STATIONS[cur].name}` : ''}${s.status === 'waiting' ? ' · needs your answer' : ''}`}
          </div>
        </div>
        <div className="text-right text-[12px] leading-tight text-white/80">
          <div className="text-[15px] font-bold tabular text-white">{s.startedAt ? fmtMs(Math.max(0, elapsed)) : '-'}</div>
          <div>{gleanCalls} {aiName()} call{gleanCalls === 1 ? '' : 's'}{s.caught ? ` · ${s.caught} caught` : ''}</div>
        </div>
      </div>
      {/* step tracker: how far the loop has got */}
      <div className="mt-3 flex gap-1 px-4" aria-hidden>
        {ORDER.map((k) => {
          const st = s.st[k].state
          return <span key={k} title={STATIONS[k].name} className={cn('h-1.5 flex-1 rounded-full transition-colors', st === 'off' && 'bg-white/10', st === 'waiting' && 'bg-amber-400 motion-safe:animate-pulse', st === 'rejected' && 'bg-rose-500')}
            style={st === 'done' ? { background: STATIONS[k].color, boxShadow: `0 0 8px ${STATIONS[k].color}` } : st === 'working' ? { background: `linear-gradient(90deg, ${STATIONS[k].color}, #fff, ${STATIONS[k].color})`, backgroundSize: '200% 100%', animation: reduced() ? undefined : 'pb-sweep 1s linear infinite' } : undefined} />
        })}
      </div>
      <svg viewBox={`0 0 ${BOARD.W} ${BOARD.H}`} className={cn('w-full', fit && 'xl:min-h-0 xl:flex-1')} role="img" aria-label={`Pulse Board: ${s.status}${cur ? `, at ${STATIONS[cur].name}` : ''}`}>
        <defs>
          <filter id={`${id}-glow`} x="-60%" y="-60%" width="220%" height="220%"><feGaussianBlur stdDeviation="2.4" result="b" /><feMerge><feMergeNode in="b" /><feMergeNode in="SourceGraphic" /></feMerge></filter>
          <filter id={`${id}-blur`} x="-60%" y="-60%" width="220%" height="220%"><feGaussianBlur stdDeviation="4" /></filter>
          <pattern id={`${id}-dots`} width="14" height="14" patternUnits="userSpaceOnUse"><circle cx="1" cy="1" r=".7" fill="#7DD3FC" opacity=".16" /></pattern>
          <radialGradient id={`${id}-core`}><stop offset="0" stopColor="#fff" stopOpacity=".9" /><stop offset="1" stopColor="#fff" stopOpacity="0" /></radialGradient>
        </defs>
        <rect width={BOARD.W} height={BOARD.H} fill={`url(#${id}-dots)`} />
        <g transform={`translate(${BOARD.dx} ${BOARD.dy})`} data-testid="pulse-drawing">
        <rect className="pb-lane" x="18" y="86" width="184" height="442" rx="22" fill="#2563EB" fillOpacity=".07" stroke="#60A5FA" strokeOpacity=".22" strokeDasharray="4 6" />
        <rect className="pb-lane" x="206" y="26" width="178" height="548" rx="22" fill="#06B6D4" fillOpacity=".05" stroke="#22D3EE" strokeOpacity=".2" strokeDasharray="4 6" />
        <text x="110" y="-10" fontSize="12.5" fill="#93C5FD" fontWeight="800" textAnchor="middle" data-testid="lane-claude">{aiName()} thinks</text>
        <text x="290" y="-10" fontSize="12.5" fill="#67E8F9" fontWeight="800" textAnchor="middle" data-testid="lane-studio">Studio checks and runs</text>

        {WIRES.map((w) => {
          const on = activeWire(w)
          const was = used(w)
          const c = STATIONS[w.to].color
          return (
            <g key={w.from + w.to}>
              <path className={was ? 'pb-wire-used' : 'pb-wire'} style={{ ['--pb-c' as string]: c }} d={w.d} fill="none" stroke={was ? c : '#475569'} strokeOpacity={was ? 0.55 : 0.28} strokeWidth={was ? 2.4 : 1.6} strokeDasharray={w.link || w.loop ? '5 5' : undefined} strokeLinecap="round" filter={was ? `url(#${id}-glow)` : undefined} />
              {was && !on && !reduced() && <path d={w.d} fill="none" stroke="#fff" strokeOpacity=".35" strokeWidth="1" strokeDasharray="2 22" className="motion-safe:animate-[dash-flow_2.4s_linear_infinite]" />}
              {on && <Arc d={w.d} color={c} id={id} />}
            </g>
          )
        })}
        {/* loop counters */}
        {s.loops.repair > 0 && <g><rect x="186" y="262" width="58" height="17" rx="8.5" fill="#0B1222" stroke="#34D399" strokeOpacity=".7" /><text x="215" y="274" fontSize="11" textAnchor="middle" fill="#6EE7B7" fontWeight="700">repair ×{s.loops.repair}</text></g>}
        {s.loops.fix > 0 && <g><rect x="22" y="350" width="44" height="17" rx="8.5" fill="#0B1222" stroke="#FB923C" strokeOpacity=".7" /><text x="44" y="362" fontSize="11" textAnchor="middle" fill="#FED7AA" fontWeight="700">fix ×{s.loops.fix}</text></g>}

        {ORDER.map((k) => {
          const [x, y] = POS[k]
          const m = STATIONS[k]
          const st = s.st[k]
          const Icon = ICON[k]
          const ms = st.state === 'working' ? st.ms + (now - st.since) : st.ms
          const count = m.by === 'Claude' ? st.calls : st.items
          const stroke = st.state === 'rejected' ? '#F43F5E' : st.state === 'waiting' ? '#FBBF24' : st.state === 'off' ? '#475569' : m.color
          const labelLeft = x < 200
          return (
            <g key={k} data-testid={`station-${k}`} data-state={st.state}>
              <title>{`${m.name} (${m.by === 'Claude' ? aiName() : m.by}): ${m.what}`}</title>
              {(st.state === 'working' || st.state === 'waiting') && <circle cx={x} cy={y} r="34" fill={stroke} opacity=".18" filter={`url(#${id}-blur)`} className="motion-safe:animate-pulse" />}
              {st.state === 'working' && <circle cx={x} cy={y} r="29" fill="none" stroke={m.color} strokeWidth="2" strokeDasharray="10 8" strokeLinecap="round" style={{ transformOrigin: `${x}px ${y}px`, animation: reduced() ? undefined : 'pb-spin 1.6s linear infinite' }} />}
              {st.state === 'done' && <circle cx={x} cy={y} r="27" fill="none" stroke={m.color} strokeOpacity=".35" strokeWidth="5" filter={`url(#${id}-blur)`} />}
              <polygon className="pb-hex" style={{ ['--pb-c' as string]: m.color }} points={hex(x, y, 22)} fill={st.state === 'off' ? '#0F172A' : m.by === 'Claude' ? '#0E2A5C' : '#042F2E'} stroke={stroke} strokeWidth={st.state === 'off' ? 1.4 : 2.4} filter={st.state !== 'off' ? `url(#${id}-glow)` : undefined} />
              {st.state === 'working' && <circle cx={x} cy={y} r="13" fill={`url(#${id}-core)`} opacity=".35" />}
              <svg x={x - 9} y={y - 9} width="18" height="18" viewBox="0 0 24 24" opacity={st.state === 'off' ? 0.45 : 1}><Icon color={st.state === 'off' ? '#94A3B8' : '#fff'} width={24} height={24} strokeWidth={2} /></svg>
              {count > 0 && <g><circle cx={x + 17} cy={y - 17} r="8.5" fill="#0B1222" stroke={m.color} strokeWidth="1.4" /><text x={x + 17} y={y - 14} fontSize="11" textAnchor="middle" fill="#fff" fontWeight="800">{count}</text></g>}
              {st.state === 'done' && <g><circle cx={x - 17} cy={y + 17} r="7" fill="#10B981" /><path d={`M${x - 20.5} ${y + 17} l2.4 2.4 l4.3 -4.6`} stroke="#fff" strokeWidth="1.8" fill="none" strokeLinecap="round" /></g>}
              {st.state === 'rejected' && <g><circle cx={x - 17} cy={y + 17} r="7" fill="#F43F5E" /><path d={`M${x - 19.6} ${y + 14.4} l5.2 5.2 M${x - 14.4} ${y + 14.4} l-5.2 5.2`} stroke="#fff" strokeWidth="1.8" strokeLinecap="round" /></g>}
              {st.state === 'waiting' && <g><circle cx={x - 17} cy={y + 17} r="7" fill="#F59E0B" /><text x={x - 17} y={y + 20.5} fontSize="12" textAnchor="middle" fill="#fff" fontWeight="800">?</text></g>}
              <text x={labelLeft ? x - LABEL_GAP : x + LABEL_GAP} y={y - 6} fontSize={NAME_SIZE} fontWeight="800" textAnchor={labelLeft ? 'end' : 'start'} fill={st.state === 'off' ? '#94A3B8' : '#fff'} data-testid={`label-${k}`}>{SHORT[k]}</text>
              <text x={labelLeft ? x - LABEL_GAP : x + LABEL_GAP} y={y + 13} fontSize={TIME_SIZE} textAnchor={labelLeft ? 'end' : 'start'} fill={m.by === 'Claude' ? '#93C5FD' : '#67E8F9'} data-testid={`time-${k}`}>{ms > 0 ? fmtTime(ms) : m.by === 'Claude' ? aiName() : m.by}</text>
            </g>
          )
        })}
        </g>
      </svg>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 border-t border-white/10 px-4 py-2.5 text-[12px] text-white/80">
        {[['#22D3EE', 'working'], ['#10B981', 'done'], ['#F59E0B', 'waiting for you'], ['#F43F5E', 'sent back / stopped'], ['#475569', 'not reached']].map(([c, l]) => (
          <span key={l} className="inline-flex items-center gap-1.5"><span className="h-2 w-2 rounded-full" style={{ background: c, boxShadow: `0 0 6px ${c}` }} />{l}</span>
        ))}
        <span className="ml-auto">read-only · every step logged</span>
      </div>
    </div>
  )
}

/** Sidebar: the loop as a single pulse line, visible on every page while it runs. */
export function SidebarPulse({ collapsed }: { collapsed: boolean }) {
  const s = useVerity()
  if (s.status === 'idle') return null
  const live = s.status === 'running' || s.status === 'waiting'
  const idx = (k: StationId) => ORDER.indexOf(k)
  const w = s.wire
  const label = s.status === 'waiting' ? 'Needs your date window' : live ? (s.active ? `${STATIONS[s.active].name} working` : 'Working…') : s.status === 'done' ? 'Verity report ready' : s.status === 'stopped' ? 'Stopped' : 'Run failed'
  const X = (i: number) => 8 + i * (184 / (ORDER.length - 1))
  return (
    <Link to="/ai/reliability" data-testid="sidebar-pulse" title="Verity Loop"
      className={cn('mx-3 mb-2 block rounded-xl bg-white/[0.05] p-2 ring-1 ring-inset ring-white/10 hover:bg-white/[0.08]', live && 'shadow-[0_0_22px_-6px_rgb(34_211_238/.75)]')}>
      <svg viewBox="0 0 200 26" className="w-full">
        <defs><filter id="sp-glow" x="-50%" y="-200%" width="200%" height="500%"><feGaussianBlur stdDeviation="1.6" result="b" /><feMerge><feMergeNode in="b" /><feMergeNode in="SourceGraphic" /></feMerge></filter></defs>
        <line x1="8" y1="13" x2="192" y2="13" stroke="#334155" strokeWidth="2" />
        {ORDER.map((k, i) => i < ORDER.length - 1 && s.st[k].state === 'done' && s.st[ORDER[i + 1]].state !== 'off' ? <line key={k} x1={X(i)} y1="13" x2={X(i + 1)} y2="13" stroke={STATIONS[ORDER[i + 1]].color} strokeWidth="2.4" filter="url(#sp-glow)" /> : null)}
        {w && live && <SparkLine x1={X(idx(w[0]))} x2={X(idx(w[1]))} color={STATIONS[w[1]].color} />}
        {ORDER.map((k, i) => {
          const st = s.st[k].state
          return <circle key={k} cx={X(i)} cy="13" r={st === 'working' ? 4.4 : 3.2} fill={st === 'off' ? '#1E293B' : st === 'rejected' ? '#F43F5E' : st === 'waiting' ? '#F59E0B' : STATIONS[k].color}
            stroke={st === 'off' ? '#475569' : '#fff'} strokeWidth={st === 'working' ? 1.4 : 0.6} filter={st !== 'off' ? 'url(#sp-glow)' : undefined} className={st === 'working' ? 'motion-safe:animate-pulse' : undefined} />
        })}
      </svg>
      {!collapsed && <div className="mt-1 flex items-center gap-2 px-1 text-[12px] text-white/90"><span className="truncate font-semibold">{label}</span></div>}
    </Link>
  )
}

function SparkLine({ x1, x2, color }: { x1: number; x2: number; color: string }) {
  const [pts, setPts] = useState('')
  useEffect(() => {
    const draw = () => {
      const n = 8
      setPts(Array.from({ length: n + 1 }, (_, i) => `${(x1 + ((x2 - x1) * i) / n).toFixed(1)},${(13 + (i === 0 || i === n ? 0 : (Math.random() - 0.5) * 7)).toFixed(1)}`).join(' '))
    }
    draw()
    if (reduced()) return
    const t = setInterval(draw, 80)
    return () => clearInterval(t)
  }, [x1, x2])
  return <g><polyline points={pts} fill="none" stroke={color} strokeWidth="2.4" filter="url(#sp-glow)" /><polyline points={pts} fill="none" stroke="#fff" strokeWidth=".8" /></g>
}

export type { RunState }
