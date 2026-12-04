// Numbers count up to their value (ease-out, ~0.9 s), then stay put. Non-numeric text renders as is.
// Reduced motion: the final value appears at once. Screen readers get the final value only.
import { useEffect, useRef, useState } from 'react'
import { motionOff } from '@/lib/motionPref'

export function CountUp({ value, ms = 900 }: { value: string; ms?: number }) {
  const m = /^(\D*?)(-?[\d,]+(?:\.\d+)?)(.*)$/.exec(value)
  const target = m ? Number(m[2].replace(/,/g, '')) : NaN
  const decimals = m && m[2].includes('.') ? m[2].split('.')[1].length : 0
  const grouped = !!m && m[2].includes(',')
  const [shown, setShown] = useState(Number.isFinite(target) ? 0 : target)
  const from = useRef(0)
  useEffect(() => {
    if (!Number.isFinite(target)) return
    if (motionOff()) { setShown(target); return }
    const start = performance.now(), a = from.current
    let raf = 0
    const tick = (t: number) => {
      const k = Math.min(1, (t - start) / ms), e = 1 - Math.pow(1 - k, 3)
      setShown(a + (target - a) * e)
      if (k < 1) raf = requestAnimationFrame(tick); else from.current = target
    }
    raf = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(raf)
  }, [target, ms])
  if (!m || !Number.isFinite(target)) return <>{value}</>
  const n = decimals ? shown.toFixed(decimals) : String(Math.round(shown))
  const txt = grouped ? Number(n).toLocaleString(undefined, { minimumFractionDigits: decimals, maximumFractionDigits: decimals }) : n
  return <><span aria-hidden="true" data-self-count="">{m[1]}{txt}{m[3]}</span><span className="sr-only">{value}</span></>
}
