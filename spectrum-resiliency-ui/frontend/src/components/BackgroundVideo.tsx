// A looping background video that picks its framing from the window (see lib/backgrounds.ts), starts with a poster taken from its own first frame (no jump),
// plays for everyone unless the person turned Motion off (lib/motionPref.ts; then only the poster is shown and the video is never fetched), pauses in a hidden tab,
// and re-picks the framing when the window is resized or turned, without a reload.
import { useEffect, useRef, useState } from 'react'
import { useMotionOff } from '@/lib/motionPref'
import { bgAsset, pickFraming, type BgName, type Framing } from '@/lib/backgrounds'

const nowFraming = (): Framing => pickFraming(window.innerWidth, window.innerHeight)

export function useFraming(): Framing {
  const [fr, setFr] = useState<Framing>(nowFraming)
  useEffect(() => {
    let t = 0
    const check = () => { window.clearTimeout(t); t = window.setTimeout(() => setFr((cur) => { const n = nowFraming(); return n === cur ? cur : n }), 200) }
    window.addEventListener('resize', check); window.addEventListener('orientationchange', check)
    return () => { window.clearTimeout(t); window.removeEventListener('resize', check); window.removeEventListener('orientationchange', check) }
  }, [])
  return fr
}

export function BackgroundVideo({ name, id, className, testId }: { name: BgName; id?: string; className?: string; testId?: string }) {
  const off = useMotionOff()
  const framing = useFraming()
  const a = bgAsset(name, framing)
  const ref = useRef<HTMLVideoElement>(null)
  useEffect(() => {
    const v = ref.current
    if (!v) return
    if (off) { v.pause(); return }
    v.play().catch(() => undefined)
    const vis = () => { if (document.hidden) v.pause(); else v.play().catch(() => undefined) }
    document.addEventListener('visibilitychange', vis)
    return () => document.removeEventListener('visibilitychange', vis)
  }, [off, a.src])
  return (
    <video key={off ? `still-${a.poster}` : a.src} ref={ref} id={id} className={className} data-testid={testId} data-framing={framing}
      muted loop playsInline autoPlay={!off} preload={off ? 'none' : 'auto'} poster={a.poster} style={{ objectPosition: a.position }} aria-hidden="true" tabIndex={-1}>
      {!off && <source src={a.src} type="video/mp4" />}
    </video>
  )
}
