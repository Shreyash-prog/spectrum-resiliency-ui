// The agent's face: the same guide the person picked on the sign-in page (stored as so_guide), alive in the chat.
// Idle: breathing, sway, blinks and small glances never stop. Thinking: eyes and head turn up to the side and three dots pulse.
// Arrived: a nod, a thumbs-up and a ring. Error: a head shake and a thumbs-down. Transforms only; static under reduced motion.
import { useEffect, useId, useMemo, useRef } from 'react'
import { AVATARS, avatarSVG, makeGaze, startBlinking } from '@/features/spectrum/avatars'
import { STATUS_LINE, type AvatarState } from './agentAvatarState'
import './agentAvatar.css'
import { motionOff } from '@/lib/motionPref'

type Guide = { id: string; name: string; role: string }
export function readGuide(): Guide {
  let id: string | null = null
  try { id = localStorage.getItem('so_guide') } catch { /* private mode */ }
  return ((AVATARS as Guide[]).find((a) => a.id === id) || AVATARS[0]) as Guide
}

let pointer = { x: -1, y: -1, at: 0 }
if (typeof window !== 'undefined') addEventListener('pointermove', (e) => { pointer = { x: e.clientX, y: e.clientY, at: performance.now() } }, { passive: true })

export function AgentAvatar({ state, size = 72, showStatus = true }: { state: AvatarState; size?: number; showStatus?: boolean }) {
  const uid = useId().replace(/:/g, '')
  const guide = useMemo(readGuide, [])
  const html = useMemo(() => avatarSVG(guide, `ag${uid}`), [guide, uid])
  const root = useRef<HTMLDivElement>(null)
  const st = useRef<AvatarState>(state)
  st.current = state

  useEffect(() => {
    const el = root.current
    if (!el || motionOff()) return
    const stopBlink = startBlinking(el as unknown as Document)
    const gaze = makeGaze(() => el.querySelector('svg'))
    let raf = 0, last = performance.now()
    const tick = (now: number) => {
      raf = requestAnimationFrame(tick)
      if (document.hidden) { last = now; return }
      const dt = Math.min(6, (now - last) / 16.7); last = now
      const r = el.getBoundingClientRect(), cx = r.left + r.width / 2, cy = r.top + r.height * 0.45
      const s = st.current
      if (s === 'thinking') gaze(cx + 280, cy - 170, dt, true)                       // look up and away, as people do when they work something out
      else if (s === 'arrived' || s === 'error') gaze(cx, cy + 40, dt, false)       // look at the person
      else if (now - pointer.at < 4000 && pointer.x >= 0) gaze(pointer.x, pointer.y, dt, true)
      else gaze(cx + 40, cy + 20, dt, false)
    }
    raf = requestAnimationFrame(tick)
    return () => { cancelAnimationFrame(raf); stopBlink() }
  }, [])

  const cls = `ag-av ${state === 'arrived' ? 'st-ok' : state === 'error' ? 'st-err' : state === 'thinking' ? 'thinking' : ''}`
  return (
    <div className="ag-wrap" data-testid="agent-avatar" data-state={state}>
      <div ref={root} className={cls} style={{ ['--s' as string]: `${size}px` }} aria-hidden="true" dangerouslySetInnerHTML={{ __html: html }} />
      {state === 'thinking' && <span className="ag-dots" aria-hidden="true"><i /><i /><i /></span>}
      {showStatus && <span className="ag-status" role="status" aria-live="polite">{STATUS_LINE[state]}</span>}
    </div>
  )
}
