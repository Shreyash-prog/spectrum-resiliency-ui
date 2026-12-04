// S2TM circuit: the six review steps as chips on a printed-circuit trace.
// While a step works, current runs along the trace into the next chip; a
// finished trace draws itself in and stays lit with a slow flow. When the run
// finishes, the return trace closes the loop and one surge travels round it.
import { useEffect, useId, useState } from 'react'
import { BadgeCheck, Bot, Database, FileSearch, Play, Upload } from 'lucide-react'
import { cn } from '@/lib/utils'
import { motionOff } from '@/lib/motionPref'

export type CircuitStat = { label: string; detail?: string }
const ICONS = [Upload, FileSearch, Bot, Database, BadgeCheck, Play]
const NAMES = ['Upload', 'Discrepancies', 'AI review', 'Reconciliation SQL', 'Approve', 'Run and report']
const X = [70, 242, 414, 586, 758, 930]
const Y = 56
// leaves the last chip on its right, runs under the labels and comes back into the first chip on its left
const RET = 'M958 56 L978 56 L992 70 L992 130 L978 144 L22 144 L8 130 L8 70 L22 56 L42 56'
// alternate the dog-leg up and down so the trace reads like copper on a board
const seg = (i: number) => {
  const a = X[i] + 28
  const b = X[i + 1] - 28
  const dy = i % 2 ? 18 : -18
  return `M${a} ${Y} L${a + 22} ${Y} L${a + 40} ${Y + dy} L${b - 40} ${Y + dy} L${b - 22} ${Y} L${b} ${Y}`
}
const SEGS = [0, 1, 2, 3, 4].map(seg)
const reduced = () => typeof window !== 'undefined' && motionOff()

/** A trace that draws itself in when it becomes lit (pathLength normalises the dash, no measuring). */
function Trace({ d, lit, color, glow, delay = 0 }: { d: string; lit: boolean; color: string; glow: string; delay?: number }) {
  return (
    <path d={d} pathLength={100} fill="none" stroke={color} strokeWidth="3" strokeLinecap={lit ? "round" : "butt"} strokeOpacity={lit ? 1 : 0} strokeLinejoin="round" filter={glow}
      strokeDasharray="100 100" strokeDashoffset={lit ? 0 : 101}
      style={{ transition: reduced() ? 'none' : `stroke-dashoffset 900ms cubic-bezier(.6,0,.2,1) ${delay}ms, stroke 400ms` }} />
  )
}

export function S2tmCircuit({ done, reached = done, active, working, stats, failed, onJump }: {
  /** steps finished, 0-6 */ done: number
  /** chips the work has got to (a step can be started but not finished), at least `done` */ reached?: number
  /** index of the step working right now (an action is running), or -1 */ active: number
  /** what is happening right now, in words */ working?: string
  stats: CircuitStat[]
  /** failed tests after the run: tints the closed loop */ failed?: number
  onJump?: (i: number) => void
}) {
  const id = useId().replace(/:/g, '')
  const closed = done >= 6
  const ring = '#34D399'
  const [surge, setSurge] = useState(0)
  useEffect(() => { if (closed) setSurge((n) => n + 1) }, [closed])
  const glow = `url(#${id}-g)`
  const litPath = SEGS.slice(0, Math.max(0, Math.min(5, reached - 1))).join(' ')
  const status = closed ? (failed ? `Circuit complete · ${failed} test${failed === 1 ? '' : 's'} failed` : 'Circuit complete · every test passed')
    : active >= 0 ? `${working || NAMES[active + 1]}…` : `Next: ${NAMES[Math.min(done, 5)]}`

  return (
    <div className="overflow-hidden rounded-2xl bg-[linear-gradient(135deg,#071a2b_0%,#0a2540_45%,#0b1530_100%)] text-white ring-1 ring-white/10" data-testid="s2tm-circuit" data-done={done} data-closed={closed || undefined}>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 px-4 pt-3 text-[12px]">
        <span className={cn('h-2 w-2 rounded-full', closed ? (failed ? 'bg-rose-400' : 'bg-emerald-400') : active >= 0 ? 'bg-cyan-300 shadow-[0_0_10px_#67E8F9] motion-safe:animate-pulse' : 'bg-white/40')} />
        <b className="text-[13.5px]">S2TM circuit</b>
        <span className="text-white/85" data-testid="s2tm-circuit-status" aria-live="polite">{status}</span>
        <span className="ml-auto tabular text-white/80">{Math.min(done, 6)} of 6 steps</span>
      </div>
      <div className="overflow-x-auto scroll-thin">
        <svg viewBox="0 0 1000 152" className="min-w-[720px] w-full" role="img" aria-label={`S2TM circuit: ${status}`}>
          <defs>
            <filter id={`${id}-g`} x="-20%" y="-60%" width="140%" height="220%"><feGaussianBlur stdDeviation="2.2" result="b" /><feMerge><feMergeNode in="b" /><feMergeNode in="SourceGraphic" /></feMerge></filter>
            <pattern id={`${id}-dots`} width="16" height="16" patternUnits="userSpaceOnUse"><circle cx="1" cy="1" r="0.8" fill="#fff" opacity=".07" /></pattern>
          </defs>
          <rect width="1000" height="152" fill={`url(#${id}-dots)`} />

          {/* copper underneath: every trace, unlit */}
          {SEGS.map((d) => <path key={d} d={d} fill="none" stroke="#1d3a57" strokeWidth="3" strokeLinejoin="round" />)}
          <path d={RET} fill="none" stroke="#1d3a57" strokeWidth="3" strokeDasharray="6 6" strokeLinejoin="round" />

          {/* lit traces */}
          {SEGS.map((d, i) => <Trace key={d} d={d} lit={reached > i + 1 || (closed && i === 4)} color={closed ? ring : '#22D3EE'} glow={glow} delay={closed ? i * 120 : 0} />)}
          <Trace d={RET} lit={closed} color={ring} glow={glow} delay={closed ? 650 : 0} />

          {/* steady flow along everything already lit */}
          {litPath && !reduced() && <path d={litPath} fill="none" stroke="#fff" strokeOpacity=".55" strokeWidth="1.2" strokeDasharray="2 18" className="motion-safe:animate-[dash-flow_1.8s_linear_infinite]" />}

          {/* the step at work: current racing into the next chip */}
          {active >= 0 && active < 5 && (
            <g data-testid="s2tm-current">
              <path d={SEGS[active]} fill="none" stroke="#22D3EE" strokeOpacity=".35" strokeWidth="3" strokeDasharray="10 10" className="motion-safe:animate-[dash-flow_0.6s_linear_infinite]" />
              {!reduced() && [0, 0.33, 0.66].map((b) => (
                <circle key={b} r="4" fill="#E0FBFF" filter={glow}><animateMotion dur="1s" begin={`${b}s`} repeatCount="indefinite" path={SEGS[active]} /></circle>
              ))}
            </g>
          )}

          {/* one surge round the closed loop */}
          {closed && !reduced() && (
            <g key={surge}>
              {[...SEGS, RET].map((d, i) => (
                <circle key={i} r="5" fill="#fff" filter={glow} opacity="0">
                  <animate attributeName="opacity" values="0;1;1;0" dur="0.45s" begin={`${0.9 + i * 0.32}s`} fill="freeze" />
                  <animateMotion dur="0.45s" begin={`${0.9 + i * 0.32}s`} fill="freeze" path={d} />
                </circle>
              ))}
            </g>
          )}

          {/* chips */}
          {X.map((x, i) => {
            const Icon = ICONS[i]
            const isDone = done > i
            const isActive = active === i || (active >= 0 && active + 1 === i)
            const isStarted = !isDone && !isActive && reached > i
            const isNext = !isDone && !isActive && !isStarted && reached === i
            const col = isDone ? (closed && i === 5 && failed ? '#FB7185' : '#34D399') : isActive || isStarted ? '#22D3EE' : isNext ? '#FBBF24' : '#3b5878'
            return (
              <g key={i} onClick={() => onJump?.(i)} className={cn(onJump && 'cursor-pointer')} data-testid={`s2tm-chip-${i}`} data-state={isDone ? 'done' : isActive ? 'active' : isStarted ? 'started' : isNext ? 'next' : 'off'}>
                <title>{NAMES[i]}{stats[i]?.label ? ` - ${stats[i].label}` : ''}</title>
                {/* pins */}
                {[-16, -6, 4, 14].map((dx) => <g key={dx}><line x1={x + dx + 1} y1={Y - 34} x2={x + dx + 1} y2={Y - 28} stroke={col} strokeOpacity=".7" strokeWidth="2" /><line x1={x + dx + 1} y1={Y + 28} x2={x + dx + 1} y2={Y + 34} stroke={col} strokeOpacity=".7" strokeWidth="2" /></g>)}
                {isActive && <rect x={x - 34} y={Y - 34} width="68" height="68" rx="14" fill="#22D3EE" opacity=".16" className="motion-safe:animate-pulse" />}
                <rect x={x - 28} y={Y - 28} width="56" height="56" rx="10" fill="#0b2036" stroke={col} strokeWidth={isDone || isActive || isStarted ? 2.4 : 1.4} filter={isDone || isActive || isStarted ? glow : undefined}
                  style={{ transition: 'stroke 400ms' }} />
                <Icon x={x - 11} y={Y - 15} width={22} height={22} color={col} strokeWidth={2} />
                <text x={x} y={Y + 19} textAnchor="middle" fontSize="11" fontWeight="700" fill={col === '#3b5878' ? '#9db4d0' : col}>{isDone ? '✓' : i + 1}</text>
                <text x={x} y={Y + 50} textAnchor="middle" fontSize="12" fontWeight="700" fill="#fff" fillOpacity={isDone || isActive || isStarted || isNext ? 1 : 0.55}>{NAMES[i]}</text>
                <text x={x} y={Y + 64} textAnchor="middle" fontSize="12" fill="#fff" fillOpacity=".6">{stats[i]?.label || ''}</text>
              </g>
            )
          })}
        </svg>
      </div>
    </div>
  )
}
