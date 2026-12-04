// Interface sound, synthesised with the Web Audio API (no audio files, nothing to license).
// OFF by default. The AudioContext is created only after the person turns sound on (a user gesture), so
// browser autoplay rules are respected. Preference persists per browser. No continuous/background audio.
export type Cue = 'hover' | 'click' | 'nav' | 'success' | 'warning' | 'error' | 'transition'

// v1.9: one engine and one switch for the whole app (features/spectrum/sfx). This module keeps its API for older callers.
import { installSfx, setSfx, sfx, sfxEnabled } from '@/features/spectrum/sfx'

export function soundEnabled() { return sfxEnabled() }
export function initSound() { installSfx(); return sfxEnabled() }
export function setSound(on: boolean) { setSfx(on); window.dispatchEvent(new CustomEvent('so-sound', { detail: on })) }
export function play(cue: Cue) {
  switch (cue) {
    case 'hover': return sfx.hover()
    case 'click': return sfx.click()
    case 'nav': return sfx.section()
    case 'success': return sfx.success()
    case 'warning': case 'error': return sfx.error()
    case 'transition': return sfx.open()
  }
}
