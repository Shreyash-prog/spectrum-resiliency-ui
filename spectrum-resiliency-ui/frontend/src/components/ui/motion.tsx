// Motion presets shared by the whole app: short (150-350 ms), eased, and collapsed to
// plain fades for people who prefer reduced motion.
import { useEffect, useRef, type ReactNode } from 'react'
import { animate, motion, useReducedMotion } from 'framer-motion'

export const EASE = [0.22, 1, 0.36, 1] as const          // ease-out smooth
export const EASE_OUT = [0.16, 1, 0.3, 1] as const   // the demand portal's curve: starts promptly, settles slowly (was 0.05,0.7,0.1,1, which front-loaded every move)

export function useRise(i = 0) {
  const reduce = useReducedMotion()
  return reduce
    ? { initial: { opacity: 0 }, animate: { opacity: 1 }, transition: { duration: 0.15 } }
    : { initial: { opacity: 0, y: 10 }, animate: { opacity: 1, y: 0 }, transition: { duration: 0.3, ease: EASE_OUT, delay: Math.min(i * 0.04, 0.2) } }
}

/** Fades and lifts its content in once, staggered by i. */
export function Rise({ i = 0, children, className }: { i?: number; children: ReactNode; className?: string }) {
  const p = useRise(i)
  return <motion.div {...p} className={className}>{children}</motion.div>
}

const NUMERIC = /^-?[\d,]+(\.\d+)?$/

/** A number (or a formatted "129,292") that counts up when it appears and glides when it changes. */
export function CountUp({ value, duration = 0.7 }: { value: number | string; duration?: number }) {
  const ref = useRef<HTMLSpanElement>(null)
  const prev = useRef(0)
  const reduce = useReducedMotion()
  const text = String(value)
  const target = typeof value === 'number' ? value : NUMERIC.test(text) ? Number(text.replace(/,/g, '')) : NaN
  const decimals = (text.split('.')[1] || '').length
  const fmt = (v: number) => (typeof value === 'string' && !text.includes(',') ? v.toFixed(decimals) : v.toLocaleString(undefined, { minimumFractionDigits: decimals, maximumFractionDigits: decimals }))
  useEffect(() => {
    const el = ref.current
    if (!el || Number.isNaN(target)) return
    if (reduce) { el.textContent = fmt(target); prev.current = target; return }
    const c = animate(prev.current, target, { duration, ease: EASE_OUT, onUpdate: (v) => { el.textContent = fmt(decimals ? v : Math.round(v)) } })
    prev.current = target
    return () => c.stop()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [target, reduce, duration])
  if (Number.isNaN(target)) return <>{text}</>
  // the final value is the server-rendered text, so screen readers and tests never see a half-counted number
  return <span ref={ref} aria-label={text} data-self-count="">{text}</span>
}
