// One motion setting for every Recharts chart: data morphs from the previous values to the new ones (Recharts
// animates point-to-point on data change, it does not replay from zero), over ~0.5 s with a gentle ease-out; tooltips
// glide. Reduced motion: no chart animation.
import { Area, Bar, Line, Pie, Scatter, Tooltip } from 'recharts'
import { motionOff } from '@/lib/motionPref'

type WithDefaults = { defaultProps?: Record<string, unknown> }
const reduce = typeof window !== 'undefined' && motionOff()
const set = (c: unknown, v: Record<string, unknown>) => { const k = c as WithDefaults; k.defaultProps = { ...(k.defaultProps || {}), ...v } }

if (reduce) {
  for (const c of [Line, Area, Bar, Pie, Scatter]) set(c, { isAnimationActive: false })
  set(Tooltip, { isAnimationActive: false })
} else {
  set(Line, { animationDuration: 520, animationEasing: 'ease-out' })
  set(Area, { animationDuration: 520, animationEasing: 'ease-out' })
  set(Bar, { animationDuration: 420, animationEasing: 'ease-out' })
  set(Pie, { animationDuration: 480, animationEasing: 'ease-out' })
  set(Tooltip, { animationDuration: 140, animationEasing: 'ease-out' })
  // a hovered point grows and rings, smoothly (the frame's CSS animates the radius)
  set(Line, { activeDot: { r: 5.5, strokeWidth: 2 } })
  set(Area, { activeDot: { r: 5.5, strokeWidth: 2 } })
}
