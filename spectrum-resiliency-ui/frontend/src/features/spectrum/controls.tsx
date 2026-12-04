// Header controls shared by the card page and the area pages: light/dark switch and sound switch.
// The theme uses the app's existing setting ("rs_theme" + the `dark` class on <html>), so every page agrees.
import { useEffect, useState } from 'react'
import { Activity, Volume2, VolumeX } from 'lucide-react'
import { setSfx, sfxEnabled } from './sfx'
import { motionOff, setMotionMode, useMotionOff } from '@/lib/motionPref'

export function useDarkTheme() {
  const [dark, setDark] = useState(() => document.documentElement.classList.contains('dark'))
  useEffect(() => {
    const o = new MutationObserver(() => setDark(document.documentElement.classList.contains('dark')))
    o.observe(document.documentElement, { attributes: true, attributeFilter: ['class'] })
    return () => o.disconnect()
  }, [])
  /** Switch theme. With an origin point, the new theme spreads out as a circle from it (View Transitions);
   *  otherwise (or under reduced motion / older browsers) colours cross-fade. */
  const set = (next: boolean, origin?: { x: number; y: number }) => {
    const r = document.documentElement
    const apply = () => { r.classList.toggle('dark', next); try { localStorage.setItem('rs_theme', next ? 'dark' : 'light') } catch { /* private mode */ } }
    const vt = (document as Document & { startViewTransition?: (cb: () => void) => unknown }).startViewTransition
    if (origin && vt && !motionOff()) {
      const far = Math.hypot(Math.max(origin.x, innerWidth - origin.x), Math.max(origin.y, innerHeight - origin.y))
      r.style.setProperty('--vt-x', `${origin.x}px`); r.style.setProperty('--vt-y', `${origin.y}px`); r.style.setProperty('--vt-r', `${Math.ceil(far)}px`)
      r.classList.add('vt-theme'); setTimeout(() => r.classList.remove('vt-theme'), 900)
      vt.call(document, apply)
      return
    }
    r.classList.add('theme-anim'); setTimeout(() => r.classList.remove('theme-anim'), 500)
    apply()
  }
  return { dark, set }
}

export function ThemeSwitch() {
  const { dark, set } = useDarkTheme()
  return (
    <button type="button" className="sp-thm" data-testid="theme-switch" aria-label={dark ? 'Dark mode. Switch to light mode' : 'Light mode. Switch to dark mode'}
      title={dark ? 'Switch to light mode' : 'Switch to dark mode'}
      onClick={(e) => { const b = e.currentTarget.getBoundingClientRect(); set(!dark, { x: b.left + b.width / 2, y: b.top + b.height / 2 }) }}>
      <span className="knob" data-dark={dark}>
        {dark
          ? <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round"><path d="M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5z" /></svg>
          : <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round"><circle cx="12" cy="12" r="4" /><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4" /></svg>}
      </span>
    </button>
  )
}

export function SoundSwitch() {
  const [on, setOn] = useState(sfxEnabled)
  return (
    <button type="button" className="sp-snd" data-testid="sound-switch" data-sfx-off aria-pressed={on} aria-label={on ? 'Sound on. Turn sound off' : 'Sound off. Turn sound on'} title={on ? 'Sound on' : 'Sound off'}
      onClick={() => { setSfx(!on); setOn(!on) }}>
      {on ? <Volume2 className="h-[18px] w-[18px]" /> : <VolumeX className="h-[18px] w-[18px]" />}
    </button>
  )
}

/** Motion: On (the default, whatever the operating system reports) or Off (a still background, no drift, short fades). Remembered in this browser.
 *  Switching reloads the page, so every animation that decided once at start-up decides again. */
export function MotionSwitch() {
  const off = useMotionOff()
  return (
    <button type="button" role="switch" aria-checked={!off} className="sp-snd sp-motion" data-testid="motion-switch" data-sfx-off
      aria-label={`Motion: ${off ? 'Off' : 'On'}. Turn motion ${off ? 'on' : 'off'}`} title={off ? 'Motion is off. Turn it on to play the background and animations.' : 'Motion is on. Turn it off for a still background and no animation.'}
      onClick={() => { setMotionMode(off ? 'on' : 'off'); window.location.reload() }}>
      <Activity className="h-[16px] w-[16px]" aria-hidden /><span>Motion {off ? 'Off' : 'On'}</span>
    </button>
  )
}

// ---------------------------------------------------------------- colour palette
// Palettes are built into the product, not offered as a choice: each workspace has its own, so you can tell where you are.
export const AREA_PALETTE: Record<string, string> = { health: 'blue', dq: 'teal', agent: 'terra', rel: 'sage', ctrl: 'slate', config: 'ocean' }
export const DEFAULT_PALETTE = 'blue'
/** Sets the palette for the workspace being shown (or the default on the home, sign-in and plain pages). */
export function usePaletteFor(areaId?: string) {
  useEffect(() => {
    const next = (areaId && AREA_PALETTE[areaId]) || DEFAULT_PALETTE
    const r = document.documentElement
    if (r.getAttribute('data-palette') === next) return
    r.classList.add('theme-anim'); const t = setTimeout(() => r.classList.remove('theme-anim'), 500)
    r.setAttribute('data-palette', next)
    return () => clearTimeout(t)
  }, [areaId])
}
