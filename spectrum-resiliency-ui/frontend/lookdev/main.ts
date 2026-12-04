import '@fontsource-variable/geist'
import './style.css'
import { mount } from './common'
import { aurora } from './aurora'
import { glass } from './glass'
import { horizon } from './horizon'

const q = new URLSearchParams(location.search)
const d = q.get('d') || 'a'
const w = Number(q.get('w') || 1600), h = Number(q.get('h') || 900)
document.documentElement.style.setProperty('--w', `${w}px`); document.documentElement.style.setProperty('--h', `${h}px`)
if (q.get('ui') === '0') document.getElementById('ui')!.style.display = 'none'
document.body.dataset.d = d === 'e' ? 'd' : d
const make = d === 'b' ? glass : d === 'c' ? () => horizon() : d === 'd' ? () => horizon({ word: 'SPECTRUM' }) : d === 'e' ? () => horizon({ word: 'SPECTRUM', dark: true }) : aurora
await document.fonts.load("560 100px 'Geist Variable'")
const { renderAt } = mount(document.getElementById('stage')!, make, { w, h })
;(window as unknown as { renderAt: typeof renderAt }).renderAt = renderAt
renderAt(Number(q.get('t') || 0))
;(window as unknown as { ready: boolean }).ready = true
if (q.get('live') === '1') { const t0 = performance.now(); const loop = () => { renderAt((performance.now() - t0) / 1000); requestAnimationFrame(loop) }; loop() }
