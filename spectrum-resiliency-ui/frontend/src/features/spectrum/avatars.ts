// @ts-nocheck -- drawing code ported from the design prototype (SVG string builders)
// Twenty professional guides drawn by one shared, shaded SVG rig: soft skin shading, irises that follow,
// eyelids that blink, layered hair, tailored clothing. Reactions (cover eyes, thumbs up, thumbs down) and
// expressions (smile, grin, sad, "o") are switched by classes on an ancestor (.st-pass / .st-ok / .st-err).
import { motionOff } from '@/lib/motionPref'

/* ---------------- the cast ---------------- */
// skin, hair, iris and lip colours; hair = style; wear = clothing; extras = accessories
export const AVATARS = [
  { id: 'maya', name: 'Maya', role: 'Data engineer', skin: '#8d5a3b', hairC: '#1c1412', hair: 'puff', iris: '#3b2416', lip: '#7a3b33', wear: { t: 'blazer', c: '#1b3a6b', shirt: '#f4f8ff' }, earrings: 'gold', necklace: true },
  { id: 'ethan', name: 'Ethan', role: 'Platform lead', skin: '#f1c7a8', hairC: '#5a3a22', hair: 'side', iris: '#4a6f9c', lip: '#c4776d', wear: { t: 'blazer', c: '#2b3442', shirt: '#ffffff', tie: '#168BFF' }, glasses: '#1b2333', beard: 'stubble' },
  { id: 'hana', name: 'Hana', role: 'Reliability analyst', skin: '#f3d2b3', hairC: '#1a1613', hair: 'bob', iris: '#2a1d16', lip: '#c86a6a', wear: { t: 'blazer', c: '#6f7f99', shirt: '#c9e9ff' }, lanyard: true },
  { id: 'arjun', name: 'Arjun', role: 'Site reliability', skin: '#b5835a', hairC: '#120e0c', hair: 'wavy', iris: '#2a1a10', lip: '#8a4b3e', wear: { t: 'blazer', c: '#0f2a4a', shirt: '#dceaf7', collar: true }, beard: 'full' },
  { id: 'amira', name: 'Amira', role: 'Product owner', skin: '#d9a77f', hair: 'hijab', hairC: '#2f4a73', iris: '#3a2618', lip: '#a65a50', wear: { t: 'blazer', c: '#d8cbb8', shirt: '#f4f8ff' } },
  { id: 'david', name: 'David', role: 'Head of data', skin: '#efc3a2', hairC: '#b9bcc2', hair: 'side', iris: '#5d7a8f', lip: '#b8746a', wear: { t: 'blazer', c: '#3a3f4a', shirt: '#ffffff', tie: '#7a1f35' }, glasses: '#6b5a44', age: true },
  { id: 'sofia', name: 'Sofia', role: 'Analytics engineer', skin: '#d7a27a', hairC: '#3b2214', hair: 'longwavy', iris: '#4a2e1a', lip: '#b0524e', wear: { t: 'blouse', c: '#1f6f5c' }, earrings: 'gold' },
  { id: 'kwame', name: 'Kwame', role: 'Integration lead', skin: '#6b4027', hairC: '#120c09', hair: 'fade', iris: '#24150c', lip: '#5a2d25', wear: { t: 'blazer', c: '#33363d', shirt: '#ffffff' }, beard: 'full' },
  { id: 'mei', name: 'Mei', role: 'QA lead', skin: '#f2d0b0', hairC: '#1a1414', hair: 'bun', iris: '#2b1d15', lip: '#c56b6b', wear: { t: 'blazer', c: '#0e7c86', shirt: '#ffffff' }, glasses: '#2b2b33' },
  { id: 'liam', name: 'Liam', role: 'Data steward', skin: '#f3cdb0', hairC: '#a2502a', hair: 'side', iris: '#4f7a4a', lip: '#c47a6e', wear: { t: 'sweater', c: '#3d5a80', shirt: '#ffffff' }, beard: 'stubble', freckles: true },
  { id: 'priya', name: 'Priya', role: 'ETL developer', skin: '#c08b62', hairC: '#140f0d', hair: 'braid', iris: '#2b1a10', lip: '#94493f', wear: { t: 'blazer', c: '#6e2340', shirt: '#f7e9ee' }, earrings: 'gold' },
  { id: 'jamal', name: 'Jamal', role: 'Solutions architect', skin: '#5e3721', hair: 'bald', hairC: '#120c09', iris: '#21140c', lip: '#55291f', wear: { t: 'blazer', c: '#13294b', shirt: '#ffffff', tie: '#2c7be5' }, glasses: '#111', beard: 'goatee' },
  { id: 'elena', name: 'Elena', role: 'Compliance manager', skin: '#f6d5bd', hairC: '#c9a25a', hair: 'shoulder', iris: '#5b86a8', lip: '#c9706f', wear: { t: 'blazer', c: '#9aa3ae', shirt: '#ffffff' }, earrings: 'pearl' },
  { id: 'hiroshi', name: 'Hiroshi', role: 'Database administrator', skin: '#ecc9a6', hairC: '#14110f', hair: 'neat', iris: '#251a14', lip: '#b56e62', wear: { t: 'blazer', c: '#1d1f24', shirt: '#ffffff', tie: '#3a4250' } },
  { id: 'fatima', name: 'Fatima', role: 'Business analyst', skin: '#8f5d3e', hair: 'hijab', hairC: '#7a2e3a', iris: '#2b1a10', lip: '#6e3a32', wear: { t: 'blazer', c: '#1a2d4f', shirt: '#f4f8ff' } },
  { id: 'carlos', name: 'Carlos', role: 'Release manager', skin: '#c9946a', hairC: '#17110d', hair: 'slick', iris: '#33200f', lip: '#8f5146', wear: { t: 'blazer', c: '#8a6a45', shirt: '#eef3f8', collar: true }, beard: 'moustache' },
  { id: 'grace', name: 'Grace', role: 'Programme director', skin: '#6f4430', hairC: '#c9c9cc', hair: 'natural', iris: '#24160d', lip: '#6b3530', wear: { t: 'blazer', c: '#35506e', shirt: '#f4f1fa' }, glasses: '#8a6a3a', age: true, earrings: 'pearl' },
  { id: 'noah', name: 'Noah', role: 'Data scientist', skin: '#f0c9a8', hairC: '#4a2c1a', hair: 'curly', iris: '#6a4a2a', lip: '#c27b70', wear: { t: 'turtleneck', c: '#22303f' } },
  { id: 'aisha', name: 'Aisha', role: 'Support lead', skin: '#a8714b', hairC: '#1a1210', hair: 'ponytail', iris: '#2a190f', lip: '#8a463c', wear: { t: 'blazer', c: '#0B1F3A', shirt: '#dff1ff' }, headset: true },
  { id: 'gurpreet', name: 'Gurpreet', role: 'Infrastructure lead', skin: '#c48f65', hair: 'turban', hairC: '#1b1715', turban: '#0b4a8a', iris: '#2b1a10', lip: '#8c4c40', wear: { t: 'blazer', c: '#2a2e36', shirt: '#ffffff' }, beard: 'full' },
]

/* ---------------- helpers ---------------- */
const hx = (h) => { const n = parseInt(h.slice(1), 16); return [n >> 16 & 255, n >> 8 & 255, n & 255] }
const toHex = (r) => '#' + r.map((v) => Math.round(Math.max(0, Math.min(255, v))).toString(16).padStart(2, '0')).join('')
const shade = (h, a) => { const c = hx(h); return toHex(c.map((v) => a >= 0 ? v + (255 - v) * a : v * (1 + a))) } // a>0 lighter, a<0 darker

const FACE = 'M100 44 C124 44 138 60 139 84 C140 104 135 119 123 130 C115 137.5 108 141 100 141 C92 141 85 137.5 77 130 C65 119 60 104 61 84 C62 60 76 44 100 44Z'

const HAIR = {
  side: { front: 'M57 94 C51 58 76 38 102 39 C130 40 149 60 143 94 C141 79 134 70 126 66 C112 74 90 72 74 62 C66 70 60 80 57 94Z', lines: 'M84 44 Q82 54 74 62 M90 46 Q110 42 128 52 M96 50 Q114 48 132 60' },
  neat: { front: 'M58 92 C53 58 77 40 101 40 C128 40 147 58 142 92 C140 78 133 70 125 67 C112 72 92 70 76 63 C68 70 62 80 58 92Z', lines: 'M80 47 Q78 56 76 63 M88 46 Q108 43 126 51' },
  wavy: { front: 'M56 92 C49 56 78 36 104 38 C134 40 151 62 144 93 C142 78 134 70 126 66 Q117 75 105 68 Q93 77 81 68 Q67 75 56 92Z', lines: 'M74 52 q10 -8 20 0 q10 -8 20 0 q10 -8 18 2' },
  fade: { front: 'M61 86 C59 56 78 42 100 42 C122 42 141 56 139 86 C136 72 128 66 120 64 C108 66 92 66 80 64 C72 66 64 72 61 86Z', lines: '', soft: true },
  slick: { front: 'M58 86 C56 54 80 38 102 38 C128 38 146 56 142 86 C134 70 118 60 100 60 C84 60 68 70 58 86Z', lines: 'M70 60 Q100 44 132 58 M68 66 Q100 50 136 66 M74 54 Q100 40 126 50' },
  bob: { back: 'M52 96 C48 52 76 34 100 34 C124 34 152 52 148 96 L150 134 Q140 142 128 134 L72 134 Q60 142 50 134Z', front: 'M58 90 C57 56 80 42 100 42 C121 42 143 56 142 90 C132 74 118 66 104 67 C94 76 78 80 58 90Z', lines: 'M82 50 Q100 44 122 50' },
  shoulder: { back: 'M52 92 C48 52 76 34 100 34 C124 34 152 52 148 92 C150 116 152 136 156 150 Q142 158 130 148 L70 148 Q58 158 44 150 C48 136 50 116 52 92Z', front: 'M58 96 C56 56 80 40 100 40 C120 40 144 56 142 96 C136 74 118 58 100 56 C82 58 64 74 58 96Z', lines: 'M100 42 Q90 50 82 62 M100 42 Q112 50 120 62' },
  longwavy: { back: 'M50 92 C44 50 76 32 100 32 C126 32 156 50 150 92 C156 120 158 150 164 176 Q150 186 134 172 L66 172 Q50 186 36 176 C42 150 44 120 50 92Z', front: 'M58 96 C54 56 80 40 104 40 C130 40 148 58 142 96 C138 74 124 62 108 60 C96 72 76 82 58 96Z', lines: 'M44 120 q6 12 0 24 q-6 12 0 24 M156 120 q-6 12 0 24 q6 12 0 24 M88 52 Q104 46 124 56' },
  bun: { back: 'M54 92 C50 54 76 38 100 38 C124 38 150 54 146 92Z', bun: true, front: 'M58 90 C57 58 80 44 100 44 C120 44 143 58 142 90 C134 72 118 62 100 62 C82 62 66 72 58 90Z', lines: 'M100 46 Q84 52 72 66 M100 46 Q116 52 128 66' },
  ponytail: { back: 'M54 92 C50 54 76 38 100 38 C124 38 150 54 146 92Z', tail: true, front: 'M58 90 C57 58 80 44 100 44 C120 44 143 58 142 90 C134 72 118 62 100 62 C82 62 66 72 58 90Z', lines: 'M100 46 Q84 52 72 66 M100 46 Q116 52 128 66' },
  braid: { back: 'M54 92 C50 54 76 38 100 38 C124 38 150 54 146 92Z', braid: true, front: 'M58 92 C56 58 80 42 96 42 C122 42 144 58 142 92 C136 72 120 60 92 58 C80 62 66 74 58 92Z', lines: 'M92 44 Q84 50 76 62 M96 44 Q118 48 130 64' },
  puff: { puff: true, front: 'M62 76 Q62 46 100 40 Q138 46 138 76 Q130 62 116 64 Q108 54 100 60 Q92 54 84 64 Q70 62 62 76Z', lines: '' },
  curly: { curly: true, front: 'M58 86 C56 58 78 42 100 42 C122 42 144 58 142 86 C136 72 126 66 116 66 C106 70 94 70 84 66 C74 66 64 72 58 86Z', lines: '' },
  natural: { natural: true, front: 'M60 84 C58 56 78 42 100 42 C122 42 142 56 140 84 C134 70 124 64 112 64 C104 66 96 66 88 64 C76 64 66 70 60 84Z', lines: '' },
  bald: { front: '', lines: '' },
}

let installed = false
function installStyles() {
  if (installed || typeof document === 'undefined') return; installed = true
  const st = document.createElement('style'); st.dataset.avatars = ''
  st.textContent = `
  .av { overflow: hidden; }
  .av .sway { transform-box: view-box; transform-origin: 100px 150px; animation: av-sway 7.5s ease-in-out infinite; }
  .av .torso { transform-box: view-box; transform-origin: 100px 214px; animation: av-breathe 4.4s ease-in-out infinite; }
  .av .head-g { transform-box: view-box; transform-origin: 100px 140px; }
  .av .lid { transform-box: fill-box; transform-origin: 50% 0%; transform: scaleY(.16); }
  .av .iris { transition: none; }
  .av .m { opacity: 0; transform-box: fill-box; transform-origin: center; transform: scale(.9); transition: opacity .28s ease, transform .4s cubic-bezier(.3,1.5,.5,1); }
  .av .m-smile { opacity: 1; transform: scale(1); }
  .av .brow { transform-box: fill-box; transform-origin: center; transition: transform .45s cubic-bezier(.3,1.4,.5,1); }
  .av .hands-cover, .av .thumb-up, .av .thumb-down { transform: translateY(130px); transition: transform .65s cubic-bezier(.22,1.25,.36,1); }
  .st-pass .av .hands-cover { transform: translateY(0); }
  .st-pass .av .m-smile { opacity: 0; } .st-pass .av .m-o { opacity: 1; transform: scale(1); }
  .st-ok .av .thumb-up { transform: translateY(0); }
  .st-ok .av .m-smile { opacity: 0; } .st-ok .av .m-grin { opacity: 1; transform: scale(1); }
  .st-ok .av .brow { transform: translateY(-2px); }
  .st-err .av .thumb-down { transform: translateY(0); }
  .st-err .av .m-smile { opacity: 0; } .st-err .av .m-sad { opacity: 1; transform: scale(1); }
  .st-err .av .brow-l { transform: rotate(-12deg) translateY(1.5px); } .st-err .av .brow-r { transform: rotate(12deg) translateY(1.5px); }
  @keyframes av-sway { 0%, 100% { transform: rotate(-1deg); } 50% { transform: rotate(1.1deg); } }
  @keyframes av-breathe { 0%, 100% { transform: scale(1, 1); } 45% { transform: scale(1.012, 1.022); } }
  html[data-motion='off'] .av .sway, html[data-motion='off'] .av .torso { animation: none; } html[data-motion='off'] .av .m, html[data-motion='off'] .av .hands-cover, html[data-motion='off'] .av .thumb-up, html[data-motion='off'] .av .thumb-down, html[data-motion='off'] .av .brow { transition: none; }`
  document.head.appendChild(st)
}

/* ---------------- rendering ---------------- */
export function avatarSVG(a, uid = a.id, { thumb = false } = {}) {
  installStyles()
  const g = (n) => `${uid}-${n}`
  const skin = a.skin, sL = shade(skin, 0.22), sD = shade(skin, -0.22), sDD = shade(skin, -0.38)
  const hairC = a.hairC || '#222', hL = shade(hairC, 0.28), hD = shade(hairC, -0.3)
  const H = HAIR[a.hair] || {}
  const headwear = a.hair === 'hijab' || a.hair === 'turban'
  const lip = a.lip || shade(skin, -0.3), lipL = shade(lip, 0.18), lipD = shade(lip, -0.25)
  const w = a.wear || { t: 'blazer', c: '#1b3a6b', shirt: '#fff' }, wC = w.c, wL = shade(wC, 0.18), wD = shade(wC, -0.3)
  const iris = a.iris || '#3a2a1e', irisL = shade(iris, 0.35)

  const defs = `
    <radialGradient id="${g('sk')}" cx="42%" cy="34%" r="72%"><stop offset="0" stop-color="${sL}"/><stop offset=".55" stop-color="${skin}"/><stop offset="1" stop-color="${sD}"/></radialGradient>
    <linearGradient id="${g('jaw')}" x1="0" y1="0" x2="0" y2="1"><stop offset=".55" stop-color="${sDD}" stop-opacity="0"/><stop offset="1" stop-color="${sDD}" stop-opacity=".45"/></linearGradient>
    <linearGradient id="${g('side')}" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="${sDD}" stop-opacity=".22"/><stop offset=".3" stop-color="${sDD}" stop-opacity="0"/><stop offset=".72" stop-color="${sDD}" stop-opacity="0"/><stop offset="1" stop-color="${sDD}" stop-opacity=".32"/></linearGradient>
    <linearGradient id="${g('neck')}" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="${sDD}"/><stop offset=".5" stop-color="${sD}"/><stop offset="1" stop-color="${skin}"/></linearGradient>
    <linearGradient id="${g('hair')}" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="${hL}"/><stop offset=".45" stop-color="${hairC}"/><stop offset="1" stop-color="${hD}"/></linearGradient>
    <linearGradient id="${g('wear')}" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="${wL}"/><stop offset=".6" stop-color="${wC}"/><stop offset="1" stop-color="${wD}"/></linearGradient>
    <radialGradient id="${g('ir')}" cx="50%" cy="45%" r="55%"><stop offset="0" stop-color="${irisL}"/><stop offset=".7" stop-color="${iris}"/><stop offset="1" stop-color="${shade(iris, -0.5)}"/></radialGradient>
    <linearGradient id="${g('lip')}" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="${lipD}"/><stop offset="1" stop-color="${lip}"/></linearGradient>
    <linearGradient id="${g('lipL')}" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="${lip}"/><stop offset="1" stop-color="${lipL}"/></linearGradient>
    <clipPath id="${g('fc')}"><path d="${FACE}"/></clipPath>
    <filter id="${g('soft')}" x="-30%" y="-30%" width="160%" height="160%"><feGaussianBlur stdDeviation="2.6"/></filter>
    <filter id="${g('soft2')}" x="-30%" y="-30%" width="160%" height="160%"><feGaussianBlur stdDeviation="1.1"/></filter>
    <filter id="${g('tex')}" x="0" y="0" width="100%" height="100%"><feTurbulence type="fractalNoise" baseFrequency="2.4" numOctaves="1" seed="${(uid.length * 7) % 97}"/><feColorMatrix values="0 0 0 0 0  0 0 0 0 0  0 0 0 0 0  0.55 0 0 0 -0.22"/></filter>
    <filter id="${g('fab')}" x="0" y="0" width="100%" height="100%"><feTurbulence type="fractalNoise" baseFrequency="0.9 2.4" numOctaves="2" seed="5"/><feColorMatrix values="0 0 0 0 0  0 0 0 0 0  0 0 0 0 0  0.5 0 0 0 -0.2"/></filter>
    ${H.front ? `<clipPath id="${g('hc')}"><path d="${H.front}"/></clipPath>` : ''}${H.back ? `<clipPath id="${g('hb')}"><path d="${H.back}"/></clipPath>` : ''}
    <clipPath id="${g('el')}"><path d="M75.5 95 Q84 88 92.5 95 Q84 100.5 75.5 95Z"/></clipPath>
    <clipPath id="${g('er')}"><path d="M107.5 95 Q116 88 124.5 95 Q116 100.5 107.5 95Z"/></clipPath>
    ${headwear ? `<linearGradient id="${g('hw')}" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="${shade(a.turban || hairC, 0.25)}"/><stop offset=".5" stop-color="${a.turban || hairC}"/><stop offset="1" stop-color="${shade(a.turban || hairC, -0.35)}"/></linearGradient>` : ''}`

  /* torso and clothing */
  let wear = ''
  const shoulders = 'M12 214 C16 174 44 154 78 147 L122 147 C156 154 184 174 188 214Z'
  if (w.t === 'blazer') {
    wear = `<path fill="url(#${g('wear')})" d="${shoulders}"/>
      <path fill="${w.shirt}" d="M80 147 L100 198 L120 147Z"/><path fill="${shade(w.shirt, -0.08)}" d="M100 160 L100 198 L120 147 L113 147Z" opacity=".5"/>
      ${w.tie ? `<path fill="${shade(w.tie, -0.15)}" d="M95 154 L105 154 L103.5 161 L96.5 161Z"/><path fill="${w.tie}" d="M96.5 161 L103.5 161 L107 192 L100 201 L93 192Z"/><path d="M100 163 L100 198" stroke="${shade(w.tie, 0.25)}" stroke-width=".8" opacity=".6"/>` : ''}
      <path fill="${shade(w.shirt, -0.04)}" d="M82 145 L93 166 L100 151Z"/><path fill="${shade(w.shirt, -0.12)}" d="M118 145 L107 166 L100 151Z"/>
      ${w.collar ? `<path fill="${shade(w.shirt, -0.06)}" d="M84 145 L100 160 L116 145 L112 139 L100 151 L88 139Z"/>` : ''}
      <path fill="${wD}" d="M79 148 L100 200 L94 214 L68 214 L64 172 L72 158Z"/><path fill="${shade(wC, -0.38)}" d="M121 148 L100 200 L106 214 L132 214 L136 172 L128 158Z"/>
      <path d="M79 148 L72 158 L64 172 M79 148 L100 200" fill="none" stroke="${shade(wC, 0.32)}" stroke-width="1" opacity=".55"/>
      <circle cx="103" cy="206" r="2" fill="${shade(wC, -0.5)}"/><path d="M40 188 Q46 200 44 214 M160 188 Q154 200 156 214" stroke="${shade(wC, -0.4)}" stroke-width="1.2" fill="none" opacity=".5"/>`
  } else if (w.t === 'sweater') {
    wear = `<path fill="url(#${g('wear')})" d="${shoulders}"/><path fill="${w.shirt}" d="M84 146 L100 168 L116 146 L112 140 L100 154 L88 140Z"/>
      <path d="M80 147 Q100 176 120 147" fill="none" stroke="${shade(wC, -0.25)}" stroke-width="5" stroke-linecap="round"/><path d="M30 196 Q100 186 170 196" stroke="${shade(wC, -0.2)}" stroke-width="1" fill="none" opacity=".4"/>`
  } else if (w.t === 'turtleneck') {
    wear = `<path fill="url(#${g('wear')})" d="${shoulders}"/><path fill="${shade(wC, 0.08)}" d="M84 128 Q100 132 116 128 L118 152 Q100 160 82 152Z"/>
      <path d="M84 136 Q100 140 116 136 M84 144 Q100 148 117 144" stroke="${shade(wC, -0.25)}" stroke-width="1" fill="none"/>`
  } else if (w.t === 'blouse') {
    wear = `<path fill="url(#${g('wear')})" d="${shoulders}"/><path fill="${shade(wC, -0.3)}" d="M84 147 Q100 172 116 147 L112 146 Q100 166 88 146Z"/>
      <path d="M60 160 Q70 186 64 214 M140 160 Q130 186 136 214" stroke="${shade(wC, 0.2)}" stroke-width="1.2" fill="none" opacity=".5"/>`
  }
  wear += `<path d="${shoulders}" fill="#000" filter="url(#${g('fab')})" opacity=".5" style="mix-blend-mode:multiply"/>`
  const neck = w.t === 'turtleneck' ? `<path fill="url(#${g('neck')})" d="M88 116 L112 116 L113 132 Q100 138 87 132Z"/>` : `<path fill="url(#${g('neck')})" d="M87 116 L113 116 L114 150 Q100 160 86 150Z"/>`
  const lanyard = a.lanyard ? `<path d="M84 148 L96 196 M116 148 L104 196" stroke="#007BFF" stroke-width="3"/><rect x="89" y="190" width="22" height="18" rx="3" fill="#f4f8ff" stroke="#c9d6e6"/><rect x="92" y="194" width="16" height="3" rx="1.5" fill="#007BFF"/><rect x="92" y="200" width="10" height="2" rx="1" fill="#9aa9bd"/>` : ''
  const necklace = a.necklace ? `<path d="M88 150 Q100 162 112 150" fill="none" stroke="#e8c27a" stroke-width="1.5"/><circle cx="100" cy="158" r="2.6" fill="#f0cf86"/>` : ''
  const braid = H.braid ? `<g fill="url(#${g('hair')})">${Array.from({ length: 7 }, (_, i) => `<ellipse cx="${66 + i * 0.8}" cy="${120 + i * 11}" rx="7.5" ry="7" transform="rotate(${i % 2 ? 18 : -18} ${66 + i * 0.8} ${120 + i * 11})"/>`).join('')}</g><path d="M70 196 l-4 8 h8z" fill="${hD}"/>` : ''
  const hijabFront = a.hair === 'hijab' ? `<path fill="url(#${g('hw')})" d="M64 132 Q100 172 136 132 L142 166 Q100 190 58 166Z"/><path d="M70 150 Q100 170 130 150" stroke="${shade(hairC, 0.3)}" stroke-width="1" fill="none" opacity=".5"/>` : ''

  /* face */
  const ears = headwear ? '' : `<g><path d="M62 86 C52 82 50 102 60 108 C63 109 64 104 63 98Z" fill="${skin}"/><path d="M60 92 C56 92 56 100 60 103" stroke="${sDD}" stroke-width="1.4" fill="none" opacity=".5"/>
      <path d="M138 86 C148 82 150 102 140 108 C137 109 136 104 137 98Z" fill="${sD}"/><path d="M140 92 C144 92 144 100 140 103" stroke="${sDD}" stroke-width="1.4" fill="none" opacity=".5"/></g>`
  const earrings = a.earrings && !headwear ? `<circle cx="59" cy="111" r="${a.earrings === 'pearl' ? 3 : 2.4}" fill="${a.earrings === 'pearl' ? '#f6f2ea' : '#e8c27a'}"/><circle cx="141" cy="111" r="${a.earrings === 'pearl' ? 3 : 2.4}" fill="${a.earrings === 'pearl' ? '#f6f2ea' : '#e8c27a'}"/>` : ''
  const shading = `<g clip-path="url(#${g('fc')})"><rect x="55" y="40" width="90" height="105" fill="url(#${g('side')})"/><rect x="55" y="40" width="90" height="105" fill="url(#${g('jaw')})"/>
      <ellipse cx="86" cy="62" rx="20" ry="9" fill="#fff" opacity=".12"/>
      <ellipse cx="77" cy="109" rx="8" ry="4.5" fill="#ff6f7d" opacity=".14"/><ellipse cx="123" cy="109" rx="8" ry="4.5" fill="#ff6f7d" opacity=".12"/>
      <ellipse cx="84" cy="93" rx="12" ry="7" fill="${sDD}" opacity=".12"/><ellipse cx="116" cy="93" rx="12" ry="7" fill="${sDD}" opacity=".12"/>
      <g filter="url(#${g('soft')})">
        <ellipse cx="68" cy="112" rx="7" ry="14" fill="${sDD}" opacity=".28"/><ellipse cx="132" cy="112" rx="7" ry="14" fill="${sDD}" opacity=".34"/>
        <ellipse cx="66" cy="76" rx="5" ry="12" fill="${sDD}" opacity=".22"/><ellipse cx="134" cy="76" rx="5" ry="12" fill="${sDD}" opacity=".26"/>
        <ellipse cx="95.2" cy="101" rx="2.6" ry="8" fill="${sDD}" opacity=".32"/><ellipse cx="105" cy="101" rx="2.2" ry="7" fill="${sDD}" opacity=".18"/>
        <ellipse cx="100" cy="100" rx="1.6" ry="9" fill="#fff" opacity=".22"/>
        <ellipse cx="100" cy="127" rx="9" ry="2.8" fill="${sDD}" opacity=".35"/><ellipse cx="100" cy="133.5" rx="8" ry="3.2" fill="#fff" opacity=".14"/>
        <ellipse cx="78" cy="104" rx="9" ry="5" fill="#fff" opacity=".12"/><ellipse cx="122" cy="104" rx="8" ry="5" fill="#fff" opacity=".07"/>
        <ellipse cx="84" cy="100.5" rx="7" ry="2.4" fill="${sDD}" opacity=".18"/><ellipse cx="116" cy="100.5" rx="7" ry="2.4" fill="${sDD}" opacity=".18"/>
        <ellipse cx="100" cy="60" rx="16" ry="7" fill="#fff" opacity=".12"/></g>
      <rect x="55" y="40" width="90" height="105" fill="#000" filter="url(#${g('tex')})" opacity=".16" style="mix-blend-mode:multiply"/></g>`
  const age = a.age ? `<path d="M83 112 Q80 118 83 123 M117 112 Q120 118 117 123 M74 99 l-3 1.5 M126 99 l3 1.5 M88 72 Q100 69 112 72" stroke="${sDD}" stroke-width=".9" fill="none" opacity=".45"/>` : ''
  const freckles = a.freckles ? `<g fill="${shade(skin, -0.28)}" opacity=".5">${[[80, 104], [84, 106], [76, 107], [88, 103], [116, 103], [120, 106], [124, 104], [112, 106]].map(([x, y]) => `<circle cx="${x}" cy="${y}" r=".9"/>`).join('')}</g>` : ''
  const beard = a.beard === 'full' ? `<path fill="url(#${g('hair')})" d="M60 96 Q60 142 100 147 Q140 142 140 96 Q137 122 122 127 Q100 119 78 127 Q63 122 60 96Z"/><path fill="${hairC}" d="M85 113 Q100 106 115 113 Q100 111 85 113Z"/>`
    : a.beard === 'stubble' ? `<path fill="${hairC}" opacity=".16" d="M62 102 Q63 140 100 144 Q137 140 138 102 Q134 124 120 128 Q100 122 80 128 Q66 124 62 102Z"/>`
    : a.beard === 'moustache' ? `<path fill="${hairC}" d="M84 114 Q92 107 100 110 Q108 107 116 114 Q108 112 100 113 Q92 112 84 114Z"/>`
    : a.beard === 'goatee' ? `<path fill="${hairC}" d="M88 112 Q100 107 112 112 Q100 110 88 112Z M91 126 Q100 122 109 126 Q107 137 100 139 Q93 137 91 126Z"/>` : ''
  const nose = `<path d="M98 113 Q98.5 110.5 98.6 110.8 M102 113 Q101.5 110.5 101.4 110.8" stroke="${sDD}" stroke-width=".8" fill="none" opacity=".35"/>
      <path d="M94.6 106.5 Q93 109.5 95.6 110.6 Q98 111.8 100 110.9 Q102 111.8 104.4 110.6 Q107 109.5 105.4 106.5" fill="${sD}" opacity=".35" filter="url(#${g('soft2')})"/>
      <path d="M94 108.6 Q95.6 110.4 97.4 109.6 M106 108.6 Q104.4 110.4 102.6 109.6" stroke="${sDD}" stroke-width="1.5" fill="none" stroke-linecap="round" opacity=".75"/>
      <ellipse cx="100" cy="106" rx="3.2" ry="2.2" fill="#fff" opacity=".18"/>`
  const eye = (cx, side) => `<g class="eye-w">
      <path d="M${cx - 8.5} 95 Q${cx} 88 ${cx + 8.5} 95 Q${cx} 100.5 ${cx - 8.5} 95Z" fill="#efe9e2"/>
      <path d="M${cx - 9} 89.4 Q${cx} 84.2 ${cx + 9} 89.6" stroke="${sDD}" stroke-width="1.1" fill="none" opacity=".45" filter="url(#${g('soft2')})"/>
      <g clip-path="url(#${g(side)})"><g class="iris"><circle cx="${cx}" cy="95" r="4.4" fill="url(#${g('ir')})" stroke="${shade(iris, -0.55)}" stroke-width=".7"/><circle cx="${cx}" cy="95" r="2.1" fill="#0b0705"/>
        <circle cx="${cx + 1.6}" cy="93.2" r="1.25" fill="#fff"/><circle cx="${cx - 1.4}" cy="96.6" r=".6" fill="#fff" opacity=".7"/></g>
        <path d="M${cx - 9} 92 Q${cx} 88 ${cx + 9} 92 L${cx + 9} 94 Q${cx} 90 ${cx - 9} 94Z" fill="#000" opacity=".12"/></g>
      <path class="lid" d="M${cx - 9.5} 94.6 Q${cx} 86.6 ${cx + 9.5} 94.6 Q${cx} 101.5 ${cx - 9.5} 94.6Z" fill="${shade(skin, -0.06)}"/>
      <path d="M${cx - 9} 95 Q${cx} 87.6 ${cx + 9} 94.6" stroke="#20140e" stroke-width="1.5" fill="none" stroke-linecap="round"/>
      <path d="M${side === 'el' ? cx - 9 : cx + 9} 95 l${side === 'el' ? -2.2 : 2.2} -1.8" stroke="#20140e" stroke-width="1" stroke-linecap="round"/>
      <path d="M${cx - 6.5} 98.4 Q${cx} 100.6 ${cx + 6.5} 98.4" stroke="${sDD}" stroke-width=".8" fill="none" opacity=".4"/></g>`
  const browC = headwear && a.hair === 'hijab' ? '#2a1d17' : (a.hair === 'natural' || a.age) ? shade(hairC, -0.35) : hairC
  const brows = `<path class="brow brow-l" d="M74 85.5 Q82 79.5 92.5 82.6 Q83 82.4 74.6 87.4Z" fill="${browC}" stroke="${browC}" stroke-width="1.2" stroke-linejoin="round"/>
      <path class="brow brow-r" d="M126 85.5 Q118 79.5 107.5 82.6 Q117 82.4 125.4 87.4Z" fill="${browC}" stroke="${browC}" stroke-width="1.2" stroke-linejoin="round"/>`
  const glasses = a.glasses ? `<g fill="rgb(220 238 255 / .14)" stroke="${a.glasses}" stroke-width="2"><rect x="72.5" y="86.5" width="23" height="17" rx="7"/><rect x="104.5" y="86.5" width="23" height="17" rx="7"/></g>
      <path d="M95.5 93 Q100 90 104.5 93 M72.5 92 L63 90 M127.5 92 L137 90" stroke="${a.glasses}" stroke-width="1.8" fill="none"/><path d="M76 89 l5 -1" stroke="#fff" stroke-width="1.2" opacity=".55" stroke-linecap="round"/>` : ''
  const mouths = `
      <g class="m m-smile"><path d="M86 115.5 Q93 111.6 100 113.6 Q107 111.6 114 115.5 Q100 118.8 86 115.5Z" fill="url(#${g('lip')})"/><path d="M87.5 116 Q100 119.6 112.5 116 Q100 124.6 87.5 116Z" fill="url(#${g('lipL')})"/>
        <path d="M86 115.5 Q100 119.2 114 115.5" stroke="${lipD}" stroke-width="1" fill="none"/><ellipse cx="100" cy="120" rx="4.5" ry="1.2" fill="#fff" opacity=".28" filter="url(#${g('soft2')})"/></g>
      <g class="m m-grin"><path d="M84 113 Q100 111 116 113 Q114 129 100 130 Q86 129 84 113Z" fill="#4a1a1a"/><path d="M86.5 114 Q100 112.6 113.5 114 Q112.5 119.4 100 120 Q87.5 119.4 86.5 114Z" fill="#fbfbf8"/>
        <path d="M92 125 Q100 129 108 125 Q100 122 92 125Z" fill="#d86a78"/><path d="M84 113 Q100 111 116 113" stroke="${lip}" stroke-width="2.2" fill="none" stroke-linecap="round"/><path d="M86 120 Q100 133 114 120" stroke="${lipL}" stroke-width="2" fill="none" opacity=".8"/></g>
      <g class="m m-sad"><path d="M88 120.5 Q94 116.5 100 117.4 Q106 116.5 112 120.5 Q100 119.4 88 120.5Z" fill="url(#${g('lip')})"/><path d="M89 120.8 Q100 120 111 120.8 Q100 125 89 120.8Z" fill="url(#${g('lipL')})"/></g>
      <g class="m m-o"><ellipse cx="100" cy="119" rx="5.2" ry="6.2" fill="#3a1414"/><ellipse cx="100" cy="119" rx="5.2" ry="6.2" fill="none" stroke="${lip}" stroke-width="2.4"/></g>`
  const strands = (clip, n, y0, y1) => `<g clip-path="url(#${g(clip)})" fill="none" stroke-linecap="round">${Array.from({ length: n }, (_, i) => { const x = 40 + (i / n) * 120, bend = (x - 100) * 0.35
      return `<path d="M${(x - bend * 0.2).toFixed(1)} ${y0} Q${(x + bend * 0.15).toFixed(1)} ${(y0 + y1) / 2} ${(x + bend).toFixed(1)} ${y1}" stroke="${i % 3 ? hL : hD}" stroke-width="${i % 4 ? 0.6 : 1}" opacity="${i % 3 ? 0.35 : 0.5}"/>` }).join('')}</g>`
  /* back hair (behind head) */
  let back = ''
  if (a.hair === 'hijab') back = `<path fill="url(#${g('hw')})" d="M48 98 C46 46 76 30 100 30 C124 30 154 46 152 98 C154 132 144 156 132 166 L68 166 C56 156 46 132 48 98Z"/>`
  if (H.back) back += `<path fill="url(#${g('hair')})" d="${H.back}"/>${strands('hb', 40, 30, 190)}`
  if (H.bun) back += `<circle cx="100" cy="34" r="17" fill="url(#${g('hair')})"/><path d="M88 30 q12 -8 24 0" stroke="${hL}" stroke-width="1.6" fill="none" opacity=".6"/>`
  if (H.tail) back += `<path fill="url(#${g('hair')})" d="M128 58 C152 64 162 100 154 142 Q148 152 141 140 C147 110 141 82 126 72Z"/>`
  if (H.puff) back += `<g fill="url(#${g('hair')})"><circle cx="100" cy="64" r="49"/><circle cx="57" cy="90" r="22"/><circle cx="143" cy="90" r="22"/><circle cx="62" cy="116" r="16"/><circle cx="138" cy="116" r="16"/><circle cx="72" cy="42" r="22"/><circle cx="128" cy="42" r="22"/><circle cx="100" cy="28" r="20"/></g>`
  if (H.curly) back += `<g fill="url(#${g('hair')})">${[[66, 62, 14], [80, 46, 15], [100, 40, 16], [120, 46, 15], [134, 62, 14], [60, 80, 11], [140, 80, 11]].map(([x, y, r]) => `<circle cx="${x}" cy="${y}" r="${r}"/>`).join('')}</g>`
  if (H.natural) back += `<g fill="url(#${g('hair')})">${Array.from({ length: 16 }, (_, i) => { const t = Math.PI * (1.05 + i * 0.9 / 15); return `<circle cx="${(100 + Math.cos(t) * 41).toFixed(1)}" cy="${(80 + Math.sin(t) * 38).toFixed(1)}" r="8.5"/>` }).join('')}</g>`

  const hairFront = H.front ? `<path fill="url(#${g('hair')})" d="${H.front}"/>${strands('hc', 46, 30, 100)}${H.lines ? `<path d="${H.lines}" stroke="${hL}" stroke-width="1.3" fill="none" stroke-linecap="round" opacity="${H.soft ? 0.2 : 0.35}" filter="url(#${g('soft2')})"/>` : ''}<path d="${H.front}" fill="none" stroke="${hD}" stroke-width="1" opacity=".4"/>` : ''
  const puffFront = H.puff ? `<g fill="none" stroke="${hL}" stroke-width="1.8" stroke-linecap="round" opacity=".35"><path d="M74 38 q6 -6 12 0"/><path d="M112 34 q6 -6 12 0"/><path d="M92 26 q6 -6 12 0"/><path d="M54 84 q5 -5 10 0"/><path d="M136 84 q5 -5 10 0"/></g>` : ''
  const curlFront = H.curly ? `<g fill="url(#${g('hair')})">${[[70, 64, 8], [82, 58, 8], [94, 56, 8], [106, 56, 8], [118, 58, 8], [130, 64, 8]].map(([x, y, r]) => `<circle cx="${x}" cy="${y}" r="${r}"/>`).join('')}</g><g stroke="${hL}" stroke-width="1.4" fill="none" opacity=".4">${[[70, 64], [94, 56], [118, 58]].map(([x, y]) => `<path d="M${x - 4} ${y} q4 -4 8 0"/>`).join('')}</g>` : ''
  const bald = a.hair === 'bald' ? `<ellipse cx="92" cy="56" rx="16" ry="7" fill="#fff" opacity=".16"/><path d="M62 88 C61 76 64 70 66 68 M138 88 C139 76 136 70 134 68" stroke="${hairC}" stroke-width="5" opacity=".25" stroke-linecap="round"/>` : ''
  const turban = a.hair === 'turban' ? `<path fill="url(#${g('hw')})" d="M56 82 C50 46 78 26 100 26 C124 26 152 44 146 82 C138 72 120 66 100 66 C80 66 64 72 56 82Z"/>
      <path d="M60 74 Q96 44 142 66 M64 62 Q100 36 136 50 M58 80 Q100 58 146 76" stroke="${shade(a.turban, 0.3)}" stroke-width="2" fill="none" opacity=".45"/><path d="M92 66 L100 48 L108 66" fill="${shade(a.turban, -0.2)}" opacity=".5"/>` : ''
  const hijabTop = a.hair === 'hijab' ? `<path fill="url(#${g('hw')})" d="M57 92 C57 52 80 40 100 40 C120 40 143 52 143 92 C137 66 120 55 100 55 C80 55 63 66 57 92Z"/>
      <path fill="url(#${g('hw')})" d="M56 92 Q57 126 74 141 L65 147 Q48 128 51 96Z"/><path fill="url(#${g('hw')})" d="M144 92 Q143 126 126 141 L135 147 Q152 128 149 96Z"/>
      <path d="M70 52 Q100 40 130 52" stroke="${shade(hairC, 0.3)}" stroke-width="1.2" fill="none" opacity=".5"/>` : ''
  const headset = a.headset ? `<path d="M60 90 C58 48 142 48 140 90" stroke="#1d2433" stroke-width="4" fill="none"/><rect x="54" y="86" width="10" height="18" rx="4" fill="#1d2433"/><rect x="136" y="86" width="10" height="18" rx="4" fill="#1d2433"/>
      <path d="M58 102 Q62 122 84 124" stroke="#1d2433" stroke-width="2.4" fill="none"/><circle cx="86" cy="124" r="3" fill="#007BFF"/>` : ''

  /* reaction hands (sleeve + cuff + hand) */
  const skinHand = `url(#${g('sk')})`
  const handsCover = `<g class="hands-cover">
      <path fill="url(#${g('wear')})" d="M56 222 L60 134 Q66 120 82 122 L100 222Z"/><path d="M61 131 Q67 124 78 124" stroke="${shade(w.shirt || '#ffffff', -0.1)}" stroke-width="3" fill="none" stroke-linecap="round" opacity=".9"/>
      <path fill="${skinHand}" d="M66 104 C64 92 74 86 84 87 C93 88 98 94 97 102 C96 110 88 116 80 115 C72 114 67 110 66 104Z"/>
      <path d="M71 92 q10 -5 21 0 M70 99 q11 -4 24 0 M71 106 q10 -3 22 0" stroke="${sDD}" stroke-width="1.1" fill="none" opacity=".55" stroke-linecap="round"/>
      <path fill="url(#${g('wear')})" d="M144 222 L140 134 Q134 120 118 122 L100 222Z"/><path d="M139 131 Q133 124 122 124" stroke="${shade(w.shirt || '#ffffff', -0.1)}" stroke-width="3" fill="none" stroke-linecap="round" opacity=".9"/>
      <path fill="${skinHand}" d="M134 104 C136 92 126 86 116 87 C107 88 102 94 103 102 C104 110 112 116 120 115 C128 114 133 110 134 104Z"/>
      <path d="M108 92 q11 -5 21 0 M106 99 q12 -4 24 0 M107 106 q11 -3 22 0" stroke="${sDD}" stroke-width="1.1" fill="none" opacity=".55" stroke-linecap="round"/></g>`
  const thumbG = (up) => { const x = up ? 168 : 32, f = up ? 1 : -1
    return `<g class="${up ? 'thumb-up' : 'thumb-down'}"><path fill="url(#${g('wear')})" d="M${x - 22 * f} 222 L${x - 16 * f} 158 Q${x - 12 * f} 146 ${x + 2 * f} 148 L${x + 20 * f} 222Z"/>
      <path d="M${x - 15 * f} 155 Q${x - 11 * f} 150 ${x - 2 * f} 150" stroke="${shade(w.shirt || '#ffffff', -0.1)}" stroke-width="3" fill="none" stroke-linecap="round" opacity=".9"/>
      <rect x="${x - 14}" y="${up ? 118 : 116}" width="28" height="31" rx="11" fill="${skinHand}"/>
      <rect x="${x - 6}" y="${up ? 92 : 142}" width="11" height="29" rx="5.5" fill="${skinHand}"/>
      <path d="M${x - 10} ${up ? 128 : 124} h20 M${x - 10} ${up ? 135 : 131} h20 M${x - 10} ${up ? 142 : 138} h18" stroke="${sDD}" stroke-width="1.1" stroke-linecap="round" opacity=".55"/>
      <ellipse cx="${x - 0.5}" cy="${up ? 96 : 166}" rx="3.2" ry="2.4" fill="#fff" opacity=".35"/></g>` }

  const vb = thumb ? '50 24 100 104' : '0 0 200 214'
  return `<svg class="av" viewBox="${vb}" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="${a.name}, ${a.role}"><defs>${defs}</defs>
  <g class="sway">
    <g class="body-g">${back}<g class="torso">${wear}${lanyard}</g>${neck}${necklace}${hijabFront}${braid}</g>
    <g class="head-g">${ears}${earrings}<path d="${FACE}" fill="url(#${g('sk')})"/>${shading}${age}${freckles}${beard}${nose}${eye(84, 'el')}${eye(116, 'er')}${brows}${glasses}${mouths}${hairFront}${puffFront}${curlFront}${bald}${turban}${hijabTop}${headset}</g>
  </g>
  ${thumb ? '' : handsCover + thumbG(true) + thumbG(false)}
</svg>`
}

/* ---------------- motion ---------------- */
// natural blinking (random 2.5–6 s, sometimes a double blink) for every avatar inside `root`
export function startBlinking(root = document) {
  if (motionOff()) return () => {}
  let alive = true
  const blink = () => {
    if (!alive) return
    root.querySelectorAll('.av .lid').forEach((lid) => lid.animate([{ transform: 'scaleY(.16)' }, { transform: 'scaleY(1)', offset: 0.45 }, { transform: 'scaleY(1)', offset: 0.55 }, { transform: 'scaleY(.16)' }], { duration: 170, easing: 'ease-in-out' }))
    if (Math.random() < 0.18) setTimeout(blink, 260)
    else setTimeout(blink, 2500 + Math.random() * 3500)
  }
  setTimeout(blink, 1200)
  return () => { alive = false }
}

// smooth gaze and head turn with a spring; call every frame with a target point in screen coordinates
// Gaze + idle life on critically damped springs (Apple: damping 1.0 by default, so nothing overshoots or snaps).
// Eyes follow the target with a soft lag; small glances drift on their own (eased, never jumped); the head turns a
// little toward the target; the body breathes and sways on layered slow sines, so the avatar is never frozen and
// never repeats exactly. dt is in 60 fps frames (1 = 16.7 ms), as the caller passes it.
export function makeGaze(getSvg) {
  const s = { ex: 0, vex: 0, ey: 0, vey: 0, hr: 0, vhr: 0, gx: 0, vgx: 0, gy: 0, vgy: 0, gt: 0, vgt: 0, gn: 0, vgn: 0 }   // v<key> holds each spring's velocity
  const glance = { x: 0, y: 0, t: 0 }
  const gesture = { on: false, tilt: 0, nod: 0, t: 3 + Math.random() * 3 }
  let rect = null, rectAt = 0, t = 0
  const spring = (k, target, omega, dt) => { const v = 'v' + k; s[v] += (omega * omega * (target - s[k]) - 2 * omega * s[v]) * dt; s[k] += s[v] * dt }
  return (tx, ty, dtFrames = 1, allowHead = true) => {
    const svg = getSvg(); if (!svg) return
    const dt = Math.min(0.1, dtFrames / 60); t += dt
    const now = performance.now(); if (!rect || now - rectAt > 300) { rect = svg.getBoundingClientRect(); rectAt = now }
    const cx = rect.left + rect.width / 2, cy = rect.top + rect.height * 0.45
    const dx = tx - cx, dy = ty - cy, d = Math.hypot(dx, dy) || 1
    // a new glance every 1.5-4 s, reached on its own spring: the eyes wander, they don't jump
    glance.t -= dt; if (glance.t <= 0) { glance.x = (Math.random() - 0.5) * 0.9; glance.y = (Math.random() - 0.5) * 0.5; glance.t = 1.5 + Math.random() * 2.5 }
    spring('gx', glance.x, 3.2, dt); spring('gy', glance.y, 3.2, dt)
    const ex = (dx / d) * Math.min(2.6, d / 50) + s.gx, ey = (dy / d) * Math.min(1.8, d / 60) + s.gy
    spring('ex', ex, 9, dt); spring('ey', ey, 9, dt)
    spring('hr', allowHead ? Math.max(-6, Math.min(6, dx / 55)) : 0, 3.6, dt)
    // idle life: breathing (~0.23 Hz), a slow sway made of two sines (never loops visibly), and every 4-9 s a small
    // gesture - a nod, a head tilt or a glance aside - reached on a spring and released again
    const breath = Math.sin(t * 1.45) * 1.4, sway = Math.sin(t * 0.61) * 1.6 + Math.sin(t * 0.37 + 1.3) * 1.0
    gesture.t -= dt
    if (gesture.t <= 0) {
      if (gesture.on) { gesture.on = false; gesture.tilt = 0; gesture.nod = 0; gesture.t = 4 + Math.random() * 5 }
      else { gesture.on = true; const k = Math.random(); gesture.tilt = k < 0.45 ? (Math.random() < 0.5 ? -4.5 : 4.5) : 0; gesture.nod = k >= 0.45 && k < 0.8 ? 2.2 : 0; if (k >= 0.8) { glance.x = (Math.random() < 0.5 ? -1 : 1) * 2.2; glance.t = 1.2 }; gesture.t = 0.9 + Math.random() * 0.8 }
    }
    spring('gt', gesture.tilt, 4.2, dt); spring('gn', gesture.nod, 5, dt)
    svg.querySelectorAll('.iris').forEach((el) => { el.style.transform = `translate(${s.ex.toFixed(2)}px, ${s.ey.toFixed(2)}px)` })
    const head = svg.querySelector('.head-g'); if (head) head.style.transform = `rotate(${(s.hr + sway * 0.7 + s.gt).toFixed(2)}deg) translateY(${(-s.ey * 0.25 + breath * 0.5 + s.gn).toFixed(2)}px)`
    const body = svg.querySelector('.body-g'); if (body) body.style.transform = `translateY(${(breath * 0.8).toFixed(2)}px) scaleY(${(1 + breath * 0.006).toFixed(4)})`
    const sw = svg.querySelector('.sway'); if (sw && !sw.closest('.st-err')) sw.style.transform = `rotate(${(sway * 0.5).toFixed(2)}deg)`
  }
}
