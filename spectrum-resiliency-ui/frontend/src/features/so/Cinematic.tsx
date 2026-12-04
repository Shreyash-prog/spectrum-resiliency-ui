// Cinematic building blocks: extruded 3D type, vertical edge words, scroll-driven chapters.
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { motion, useReducedMotion, useScroll, useSpring, useTransform } from 'framer-motion'
import { cn } from '@/lib/utils'

/** Letters extruded in real 3D: stacked layers in a preserve-3d box that tilts toward the pointer. */
export function DepthWord({ text, className, depth = 14, tone = 'stone', label }: { text: string; className?: string; depth?: number; tone?: 'stone' | 'ember'; label?: string }) {
  const box = useRef<HTMLDivElement>(null)
  const reduce = useReducedMotion()
  const [tilt, setTilt] = useState({ x: -8, y: 14 })
  useEffect(() => {
    if (reduce) return
    const on = (e: PointerEvent) => {
      const w = window.innerWidth, h = window.innerHeight
      setTilt({ x: -8 + ((e.clientY / h) - 0.5) * -14, y: 14 + ((e.clientX / w) - 0.5) * 26 })
    }
    window.addEventListener('pointermove', on, { passive: true })
    return () => window.removeEventListener('pointermove', on)
  }, [reduce])
  const side = tone === 'ember' ? ['#5a0f16', '#2a070b'] : ['#3b4558', '#141a26']
  const face = tone === 'ember' ? 'linear-gradient(180deg,#ffd0d4 0%,#ff6a78 45%,#c41f33 100%)' : 'linear-gradient(180deg,#ffffff 0%,#e9eef6 42%,#9aa7bd 100%)'
  return (
    <div className={cn('select-none [perspective:1100px]', className)} role="img" aria-label={label || text}>
      <div ref={box} className="relative inline-block transition-transform duration-300 ease-out [transform-style:preserve-3d]"
        style={{ transform: `rotateX(${tilt.x}deg) rotateY(${tilt.y}deg)` }}>
        {Array.from({ length: depth }, (_, i) => depth - i).map((i) => (
          <span key={i} aria-hidden className="absolute inset-0 whitespace-nowrap"
            style={{ transform: `translateZ(${-i * 2.2}px)`, color: i > depth * 0.5 ? side[1] : side[0] }}>{text}</span>
        ))}
        <span aria-hidden className="relative block whitespace-nowrap bg-clip-text text-transparent [filter:drop-shadow(0_0_24px_rgb(255_255_255/.12))]"
          style={{ backgroundImage: face, WebkitBackgroundClip: 'text' }}>{text}</span>
      </div>
    </div>
  )
}

/** A large vertical word on the page edge (the chapter's name), outlined. */
export function EdgeWord({ text, className }: { text: string; className?: string }) {
  return (
    <div aria-hidden className={cn('pointer-events-none select-none font-extrabold uppercase leading-none tracking-[0.08em] [writing-mode:vertical-rl]', className)}
      style={{ WebkitTextStroke: '1px rgb(255 255 255 / .2)', color: 'transparent' }}>{text}</div>
  )
}

/** A chapter: number + title + one line, sliding in with a little parallax as it scrolls through. */
export function Chapter({ n, title, line, children, id, aside }: { n: string; title: string; line?: string; children: ReactNode; id: string; aside?: ReactNode }) {
  const ref = useRef<HTMLElement>(null)
  const reduce = useReducedMotion()
  const { scrollYProgress } = useScroll({ target: ref, offset: ['start end', 'start 35%'] })
  const y = useSpring(useTransform(scrollYProgress, [0, 1], [reduce ? 0 : 46, 0]), { stiffness: 120, damping: 22 })
  const o = useTransform(scrollYProgress, [0, 1], [reduce ? 1 : 0.35, 1])
  return (
    <section ref={ref} id={id} aria-labelledby={`${id}-t`} className="relative scroll-mt-24">
      <motion.div style={{ y, opacity: o }} className="mb-4 flex flex-wrap items-end justify-between gap-3">
        <div>
          <div className="flex items-baseline gap-3">
            <span className="font-mono text-[12px] font-semibold text-[rgb(var(--ember))]">{n}</span>
            <h2 id={`${id}-t`} className="text-[28px] font-extrabold leading-none tracking-[-0.03em] text-ink sm:text-[34px]">{title}</h2>
          </div>
          {line && <p className="mt-2 max-w-2xl text-[14px] text-ink-2">{line}</p>}
        </div>
        {aside}
      </motion.div>
      <motion.div style={{ y }}>{children}</motion.div>
    </section>
  )
}

/** 0..1 progress of the page scroll through the first viewport (drives hero parallax). */
export function useHeroProgress() {
  const { scrollY } = useScroll()
  const [p, setP] = useState(0)
  useEffect(() => scrollY.on('change', (v) => setP(Math.min(1, Math.max(0, v / Math.max(1, window.innerHeight * 0.8))))), [scrollY])
  return p
}
