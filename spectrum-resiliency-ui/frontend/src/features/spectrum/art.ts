// @ts-nocheck -- drawing code ported from the design prototype (SVG string builders)
// Workspace illustrations: white "glass" objects with depth, tinted by the card colour `d` (rgb triplet).
// Each one shows what the workspace does; small parts move (class names are animated in home.html).
const glass = (id) => `<linearGradient id="${id}" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#fff" stop-opacity=".98"/><stop offset="1" stop-color="#e9f1fb" stop-opacity=".92"/></linearGradient>`
const shadow = (id) => `<filter id="${id}" x="-30%" y="-30%" width="160%" height="170%"><feDropShadow dx="0" dy="10" stdDeviation="9" flood-color="#001a40" flood-opacity=".28"/></filter>`


// motion on the white panels: a soft light sheen sweeping across, and "live" pulse dots
let _n = 0
const sheen = (x, y, w, h, rx, delay = 0) => ''
const _unusedSheen = (x, y, w, h, rx, delay = 0) => { const id = 'sh' + (++_n)
  return `<defs><clipPath id="${id}c"><rect x="${x}" y="${y}" width="${w}" height="${h}" rx="${rx}"/></clipPath>
    <linearGradient id="${id}g" x1="0" y1="0" x2="1" y2="0.35"><stop offset="0" stop-color="#fff" stop-opacity="0"/><stop offset=".45" stop-color="#cfe6ff" stop-opacity="0"/><stop offset=".5" stop-color="#bfe0ff" stop-opacity=".75"/><stop offset=".55" stop-color="#cfe6ff" stop-opacity="0"/><stop offset="1" stop-color="#fff" stop-opacity="0"/>
    <animateTransform attributeName="gradientTransform" type="translate" values="-1.2 0; 1.2 0; 1.2 0" keyTimes="0; .45; 1" dur="4.2s" begin="${delay}s" repeatCount="indefinite"/></linearGradient></defs>
    <rect class="sheen" x="${x}" y="${y}" width="${w}" height="${h}" rx="${rx}" fill="url(#${id}g)" clip-path="url(#${id}c)" style="mix-blend-mode:multiply"/>` }
const live = (x, y, col, delay = 0) => `<g class="live"><circle cx="${x}" cy="${y}" r="3" fill="${col}"><animate attributeName="opacity" values="1;.55;1" dur="1.6s" begin="${delay}s" repeatCount="indefinite"/></circle>
    <circle cx="${x}" cy="${y}" r="3" fill="none" stroke="${col}" stroke-width="1.5"><animate attributeName="r" values="3;11" dur="1.6s" begin="${delay}s" repeatCount="indefinite"/><animate attributeName="opacity" values=".9;0" dur="1.6s" begin="${delay}s" repeatCount="indefinite"/></circle></g>`
const pulseLine = (d, col, len = 260, delay = 0) => `<path d="${d}" fill="none" stroke="${col}" stroke-width="2" stroke-linecap="round" stroke-dasharray="10 ${len}" opacity=".85"><animate attributeName="stroke-dashoffset" values="${len + 10};0" dur="2.6s" begin="${delay}s" repeatCount="indefinite"/></path>`

export const ART = {
  // Configurator: a configuration panel with toggles and sliders, a gear turning behind it
  config: (d) => `<svg viewBox="0 0 200 210" class="art art-config" aria-hidden="true"><defs>${glass('cg')}${shadow('cs')}</defs>
    <g class="gear" style="transform-origin:150px 58px"><path fill="rgb(255 255 255 / .28)" d="M150 30l6 1 2 9 7 3 8-5 8 8-5 8 3 7 9 2v12l-9 2-3 7 5 8-8 8-8-5-7 3-2 9h-12l-2-9-7-3-8 5-8-8 5-8-3-7-9-2V64l9-2 3-7-5-8 8-8 8 5 7-3 2-9z"/><circle cx="150" cy="58" r="11" fill="rgb(${d})" opacity=".6"/></g>
    <g filter="url(#cs)"><rect x="26" y="62" width="132" height="118" rx="16" fill="url(#cg)"/></g>${sheen(26, 62, 132, 118, 16, 0)}${live(146, 75, "#19b98a", 0)}${pulseLine("M40 117 H142", `rgb(${d} / .5)`, 110, .4)}
    <rect x="26" y="62" width="132" height="26" rx="16" fill="rgb(${d} / .12)"/><rect x="26" y="80" width="132" height="8" fill="rgb(${d} / .12)"/>
    <circle cx="42" cy="75" r="4" fill="rgb(${d} / .5)"/><circle cx="54" cy="75" r="4" fill="rgb(${d} / .3)"/><rect x="104" y="71" width="40" height="8" rx="4" fill="rgb(${d} / .25)"/>
    <g font-family="Geist, sans-serif" font-size="8" fill="#5a6b85"><text x="40" y="106">load_window</text><text x="40" y="131">retry_policy</text><text x="40" y="156">threshold</text></g>
    <rect x="112" y="99" width="30" height="13" rx="6.5" fill="rgb(${d})"/><circle class="knob1" cx="135" cy="105.5" r="5" fill="#fff"/>
    <rect x="112" y="124" width="30" height="13" rx="6.5" fill="#d5dfec"/><circle cx="119" cy="130.5" r="5" fill="#fff"/>
    <rect x="40" y="163" width="102" height="4" rx="2" fill="#d5dfec"/><rect class="fillbar" x="40" y="163" width="64" height="4" rx="2" fill="rgb(${d})"/><circle class="knob2" cx="104" cy="165" r="6" fill="#fff" stroke="rgb(${d})" stroke-width="2.5"/>
    <g filter="url(#cs)"><rect x="128" y="150" width="50" height="22" rx="11" fill="rgb(${d})"/></g><text x="153" y="164.5" text-anchor="middle" font-family="Geist, sans-serif" font-size="9" font-weight="600" fill="#fff">Dry-run</text>
  </svg>`,

  // Data Quality: a trend chart with an anomaly, inspected by a magnifier
  dq: (d) => `<svg viewBox="0 0 200 210" class="art art-dq" aria-hidden="true"><defs>${glass('qg')}${shadow('qs')}<linearGradient id="qa" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="rgb(${d})" stop-opacity=".35"/><stop offset="1" stop-color="rgb(${d})" stop-opacity="0"/></linearGradient></defs>
    <g filter="url(#qs)"><rect x="20" y="58" width="150" height="112" rx="16" fill="url(#qg)"/></g>${sheen(20, 58, 150, 112, 16, .7)}${live(156, 72, "#ff4d61", .3)}
    <g fill="rgb(${d} / .22)"><rect x="34" y="128" width="12" height="28" rx="3"/><rect x="52" y="118" width="12" height="38" rx="3"/><rect x="70" y="122" width="12" height="34" rx="3"/><rect x="88" y="110" width="12" height="46" rx="3"/><rect x="106" y="138" width="12" height="18" rx="3" fill="#ff4d61" fill-opacity=".35"/><rect x="124" y="104" width="12" height="52" rx="3"/><rect x="142" y="112" width="12" height="44" rx="3"/></g>
    <path d="M34 108 L58 96 L76 100 L94 86 L112 120 L130 80 L150 88 L150 156 L34 156Z" fill="url(#qa)"/>
    <path class="trend" d="M34 108 L58 96 L76 100 L94 86 L112 120 L130 80 L150 88" fill="none" stroke="rgb(${d})" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/>
    <rect x="34" y="70" width="44" height="7" rx="3.5" fill="rgb(${d} / .3)"/><rect x="34" y="81" width="26" height="5" rx="2.5" fill="#d5dfec"/>
    <circle class="ping" cx="112" cy="120" r="5" fill="#ff4d61"/><circle cx="112" cy="120" r="5" fill="#ff4d61"/>
    <g class="lens" filter="url(#qs)"><circle cx="128" cy="134" r="26" fill="rgb(255 255 255 / .35)" stroke="#fff" stroke-width="7"/><path d="M147 154 L170 178" stroke="#fff" stroke-width="11" stroke-linecap="round"/><path d="M147 154 L170 178" stroke="rgb(${d})" stroke-width="5" stroke-linecap="round" opacity=".6"/></g>
  </svg>`,

  // Insight Agent: a glowing AI core in conversation, with an answer that cites its query
  agent: (d) => `<svg viewBox="0 0 200 210" class="art art-agent" aria-hidden="true"><defs>${glass('ag')}${shadow('as')}
    <radialGradient id="orb" cx="38%" cy="32%" r="70%"><stop offset="0" stop-color="#fff"/><stop offset=".35" stop-color="#cfe9ff"/><stop offset=".75" stop-color="#3aa6ff"/><stop offset="1" stop-color="#0a4fb0"/></radialGradient></defs>
    <g class="orbit-ring"><ellipse cx="100" cy="118" rx="62" ry="18" fill="none" stroke="rgb(255 255 255 / .55)" stroke-width="1.5" stroke-dasharray="2 6"/></g>
    <g class="orb"><circle cx="100" cy="118" r="36" fill="url(#orb)" filter="url(#as)"/><circle cx="100" cy="118" r="44" fill="none" stroke="rgb(255 255 255 / .35)" stroke-width="1"/>
      <path d="M100 98 l4 11 11 4 -11 4 -4 11 -4 -11 -11 -4 11 -4z" fill="#fff"/></g>
    <g class="bub1" filter="url(#as)"><rect x="14" y="58" width="78" height="30" rx="12" fill="url(#ag)"/><path d="M40 88 l-6 9 14-9z" fill="#f2f6fc"/></g>
    ${sheen(14, 58, 78, 30, 12, 1.4)}<rect x="24" y="67" width="52" height="5" rx="2.5" fill="rgb(${d} / .45)"/><rect x="24" y="76" width="34" height="5" rx="2.5" fill="#d5dfec"/>
    <g class="bub2" filter="url(#as)"><rect x="106" y="150" width="82" height="40" rx="12" fill="url(#ag)"/><path d="M128 150 l4 -9 8 9z" fill="#fff"/></g>
    ${sheen(106, 150, 82, 40, 12, 2.1)}<g><rect x="116" y="160" width="58" height="5" rx="2.5" fill="#d5dfec"><animate attributeName="width" values="0;58;58" keyTimes="0;.4;1" dur="3.4s" repeatCount="indefinite"/></rect></g><rect x="116" y="169" width="40" height="5" rx="2.5" fill="#d5dfec"/>
    <rect x="116" y="178" width="34" height="8" rx="4" fill="rgb(${d})"/><text x="133" y="184.2" text-anchor="middle" font-family="Geist, sans-serif" font-size="6" font-weight="600" fill="#fff">SQL ›</text>
  </svg>`,

  // Data Reliability: source and target tables checked against each other, sealed by a shield
  rel: (d) => `<svg viewBox="0 0 200 210" class="art art-rel" aria-hidden="true"><defs>${glass('rg')}${shadow('rs')}<linearGradient id="sh" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#fff"/><stop offset="1" stop-color="#dff7ee"/></linearGradient></defs>
    ${[[18, 'SOURCE'], [130, 'TARGET']].map(([x, l]) => `<g filter="url(#rs)"><ellipse cx="${x + 26}" cy="${150}" rx="26" ry="8" fill="#dfe8f3"/><rect x="${x}" y="98" width="52" height="52" fill="url(#rg)"/><ellipse cx="${x + 26}" cy="98" rx="26" ry="8" fill="#fff"/></g>
      <path d="M${x} 116 q26 8 52 0 M${x} 132 q26 8 52 0" fill="none" stroke="#d5dfec" stroke-width="1.5"/><text x="${x + 26}" y="172" text-anchor="middle" font-family="Geist, sans-serif" font-size="7.5" font-weight="600" letter-spacing=".08em" fill="rgb(255 255 255 / .9)">${l}</text>`).join('')}
    ${sheen(18, 90, 52, 68, 6, 1)}${sheen(130, 90, 52, 68, 6, 2.2)}<path d="M72 124 H128" stroke="rgb(255 255 255 / .7)" stroke-width="2" stroke-dasharray="3 5"/>
    <circle class="flow" cx="72" cy="124" r="3.5" fill="#fff"/><circle class="flow f2" cx="72" cy="124" r="3.5" fill="#fff"/>
    <g class="shield" filter="url(#rs)"><path d="M100 46 l34 12 v26 c0 22 -15 37 -34 44 c-19 -7 -34 -22 -34 -44 v-26z" fill="url(#sh)"/>
      <path d="M100 56 l24 8.5 v19 c0 16 -10.5 26.5 -24 32 c-13.5 -5.5 -24 -16 -24 -32 v-19z" fill="rgb(${d})"/>
      <path class="tick" d="M89 86 l8 8 15 -16" fill="none" stroke="#fff" stroke-width="5" stroke-linecap="round" stroke-linejoin="round"/></g>
  </svg>`,

  // Control Room: an audit trail and the people with access, behind a key
  ctrl: (d) => `<svg viewBox="0 0 200 210" class="art art-ctrl" aria-hidden="true"><defs>${glass('kg')}${shadow('ks')}<linearGradient id="gold" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#ffe7a3"/><stop offset="1" stop-color="#d9a640"/></linearGradient></defs>
    <g filter="url(#ks)"><rect x="22" y="56" width="132" height="124" rx="16" fill="url(#kg)"/></g>${sheen(22, 56, 132, 124, 16, 2.8)}${live(140, 71, "#19b98a", .8)}
    <rect x="34" y="68" width="40" height="7" rx="3.5" fill="rgb(${d} / .35)"/>
    ${[0, 1, 2, 3].map((i) => `<g class="row r${i}"><circle cx="44" cy="${96 + i * 22}" r="8" fill="${['#9ec5ff', '#ffc4a8', '#b7f0d8', '#ffe0a3'][i]}"/><rect x="58" y="${91 + i * 22}" width="${[54, 44, 60, 38][i]}" height="5" rx="2.5" fill="#c9d5e5"/><rect x="58" y="${99 + i * 22}" width="30" height="4" rx="2" fill="#e1e8f2"/><rect x="${126}" y="${91 + i * 22}" width="18" height="9" rx="4.5" fill="${i === 1 ? '#ffe1e5' : '#dcf5ec'}"/></g>`).join('')}
    <g transform="translate(14 -58) scale(.85)"><g class="key" filter="url(#ks)" transform="rotate(-30 150 160)"><circle cx="150" cy="160" r="20" fill="url(#gold)"/><circle cx="150" cy="160" r="8" fill="rgb(${d})"/><rect x="166" y="155" width="34" height="10" rx="3" fill="url(#gold)"/><rect x="186" y="165" width="6" height="9" rx="1.5" fill="url(#gold)"/><rect x="176" y="165" width="5" height="7" rx="1.5" fill="url(#gold)"/></g></g>
  </svg>`,

  // Pipeline Health: files travelling through the pipeline into a delivery, with a live heartbeat
  health: (d) => `<svg viewBox="0 0 200 210" class="art art-health" aria-hidden="true"><defs>${glass('hg')}${shadow('hs')}</defs>
    <g filter="url(#hs)"><rect x="20" y="52" width="160" height="62" rx="16" fill="url(#hg)"/></g>${sheen(20, 52, 160, 62, 16, 3.5)}${live(168, 63, "#19b98a", 1.2)}
    <path d="M30 86 H62 L70 70 L80 102 L90 78 L98 90 H170" fill="none" stroke="rgb(${d} / .25)" stroke-width="3" stroke-linejoin="round"/>
    <path class="beat" d="M30 86 H62 L70 70 L80 102 L90 78 L98 90 H170" fill="none" stroke="rgb(${d})" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/>
    <path d="M30 150 H170" stroke="rgb(255 255 255 / .55)" stroke-width="14" stroke-linecap="round"/><path d="M30 150 H170" stroke="rgb(255 255 255 / .85)" stroke-width="2" stroke-dasharray="2 8"/>
    <g class="file f1" filter="url(#hs)"><path d="M0 -14 h14 l8 8 v20 h-22z" fill="#fff"/><path d="M14 -14 v8 h8" fill="#e1e8f2"/><rect x="4" y="0" width="12" height="3" rx="1.5" fill="rgb(${d} / .5)"/></g>
    <g class="file f2" filter="url(#hs)"><path d="M0 -14 h14 l8 8 v20 h-22z" fill="#fff"/><path d="M14 -14 v8 h8" fill="#e1e8f2"/><rect x="4" y="0" width="12" height="3" rx="1.5" fill="rgb(${d} / .5)"/></g>
    <g filter="url(#hs)"><path d="M150 132 h14 l5 6 h20 v32 h-39z" fill="#fff"/><rect x="150" y="142" width="39" height="28" rx="3" fill="#f2f6fc"/></g>
    <circle cx="178" cy="166" r="8" fill="#19b98a"/><path d="M174 166 l3 3 6 -6" fill="none" stroke="#fff" stroke-width="2" stroke-linecap="round"/>
  </svg>`,
}
