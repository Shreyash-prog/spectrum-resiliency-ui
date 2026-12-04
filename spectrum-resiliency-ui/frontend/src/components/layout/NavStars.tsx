// Twinkling stars behind the navigation, with the odd shooting star. Canvas, ~60 dots,
// pauses when the tab is hidden, and stays still for people who prefer reduced motion.
import { useEffect, useRef } from 'react'
import { motionOff } from '@/lib/motionPref'

type Star = { x: number; y: number; r: number; base: number; speed: number; phase: number; drift: number }
type Shot = { x: number; y: number; vx: number; vy: number; life: number }

export function NavStars({ className }: { className?: string }) {
  const ref = useRef<HTMLCanvasElement>(null)
  useEffect(() => {
    const cv = ref.current
    if (!cv) return
    const ctx = cv.getContext('2d')
    if (!ctx) return
    const still = motionOff()
    let w = 0, h = 0, raf = 0, last = performance.now(), nextShot = last + 4000 + Math.random() * 5000
    let stars: Star[] = []
    const shots: Shot[] = []
    const dpr = Math.min(2, window.devicePixelRatio || 1)
    const size = () => {
      const r = cv.getBoundingClientRect()
      w = r.width; h = r.height
      cv.width = Math.round(w * dpr); cv.height = Math.round(h * dpr)
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
      const n = Math.round((w * h) / 4200)
      stars = Array.from({ length: Math.min(110, Math.max(30, n)) }, () => ({
        x: Math.random() * w, y: Math.random() * h, r: Math.random() < 0.12 ? 1.4 + Math.random() * 0.6 : 0.5 + Math.random() * 0.7,
        base: 0.25 + Math.random() * 0.5, speed: 0.6 + Math.random() * 1.6, phase: Math.random() * Math.PI * 2, drift: 2 + Math.random() * 5,
      }))
    }
    const draw = (t: number) => {
      const dt = Math.min(64, t - last) / 1000
      last = t
      ctx.clearRect(0, 0, w, h)
      for (const s of stars) {
        if (!still) { s.y += s.drift * dt; if (s.y > h + 2) { s.y = -2; s.x = Math.random() * w } }
        const a = still ? s.base : s.base + Math.sin(t / 1000 * s.speed + s.phase) * 0.3
        ctx.globalAlpha = Math.max(0.05, Math.min(1, a))
        ctx.fillStyle = s.r > 1.3 ? '#C7D2FE' : '#FFFFFF'
        ctx.beginPath(); ctx.arc(s.x, s.y, s.r, 0, Math.PI * 2); ctx.fill()
        if (s.r > 1.3) {                                   // a soft cross on the brightest stars
          ctx.globalAlpha *= 0.35
          ctx.fillRect(s.x - s.r * 3, s.y - 0.3, s.r * 6, 0.6); ctx.fillRect(s.x - 0.3, s.y - s.r * 3, 0.6, s.r * 6)
        }
      }
      if (!still && t > nextShot) {
        shots.push({ x: Math.random() * w * 0.8 + w * 0.1, y: Math.random() * h * 0.5, vx: -(120 + Math.random() * 80), vy: 160 + Math.random() * 80, life: 1 })
        nextShot = t + 7000 + Math.random() * 9000
      }
      for (let i = shots.length - 1; i >= 0; i--) {
        const sh = shots[i]
        sh.x += sh.vx * dt; sh.y += sh.vy * dt; sh.life -= dt * 0.9
        if (sh.life <= 0) { shots.splice(i, 1); continue }
        const g = ctx.createLinearGradient(sh.x, sh.y, sh.x - sh.vx * 0.25, sh.y - sh.vy * 0.25)
        g.addColorStop(0, `rgba(255,255,255,${0.9 * sh.life})`); g.addColorStop(1, 'rgba(147,197,253,0)')
        ctx.globalAlpha = 1; ctx.strokeStyle = g; ctx.lineWidth = 1.4
        ctx.beginPath(); ctx.moveTo(sh.x, sh.y); ctx.lineTo(sh.x - sh.vx * 0.25, sh.y - sh.vy * 0.25); ctx.stroke()
      }
      ctx.globalAlpha = 1
      if (!still) raf = requestAnimationFrame(draw)
    }
    const start = () => { cancelAnimationFrame(raf); last = performance.now(); raf = requestAnimationFrame(draw) }
    const vis = () => (document.hidden ? cancelAnimationFrame(raf) : start())
    size(); start()
    const ro = new ResizeObserver(() => { size(); if (still) draw(performance.now()) })
    ro.observe(cv)
    document.addEventListener('visibilitychange', vis)
    return () => { cancelAnimationFrame(raf); ro.disconnect(); document.removeEventListener('visibilitychange', vis) }
  }, [])
  return <canvas ref={ref} aria-hidden className={className} data-testid="nav-stars" />
}
