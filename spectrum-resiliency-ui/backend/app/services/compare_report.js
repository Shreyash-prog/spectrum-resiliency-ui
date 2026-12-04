(function () {
'use strict';
const P = JSON.parse(document.getElementById('payload').textContent);
const $ = (s, r) => (r || document).querySelector(s);
const SVGNS = 'http://www.w3.org/2000/svg';
const reduce = matchMedia('(prefers-reduced-motion: reduce)').matches;
const cmp = P.mode === 'compare';
const NS = P.sides.length;
const SIDE_VAR = ['--s0', '--s1', '--s2', '--s3'];
function el(tag, attrs, kids) {
  const e = document.createElement(tag);
  fill(e, attrs, kids);
  return e;
}
function sv(tag, attrs, kids) {
  const e = document.createElementNS(SVGNS, tag);
  fill(e, attrs, kids);
  return e;
}
function fill(e, attrs, kids) {
  if (attrs) for (const k in attrs) {
    const v = attrs[k];
    if (v == null || v === false) continue;
    if (k === 'text') e.textContent = v;
    else if (k === 'style') e.setAttribute('style', v);
    else e.setAttribute(k, v === true ? '' : String(v));
  }
  if (kids) for (const c of kids) if (c) e.appendChild(typeof c === 'string' ? document.createTextNode(c) : c);
}
const fmtPct = v => (v == null || !isFinite(v)) ? '-' : (v === 0 ? '0%' : (+v.toFixed(2)) + '%');
const fmtInt = n => (n == null || !isFinite(n)) ? '-' : Math.round(n).toLocaleString('en-US');
const fmtPP = d => (d == null || !isFinite(d)) ? '-' : (d > 0 ? '+' : '') + (+d.toFixed(2)) + ' pp';
const ease = t => 1 - Math.pow(1 - t, 3);
const clamp = (v, a, b) => Math.min(b, Math.max(a, v));
const trunc = (s, n) => s.length > n ? s.slice(0, Math.max(1, n - 1)) + '…' : s;
const METRICS = P.metrics;
const sideCss = i => 'var(' + SIDE_VAR[i % 4] + ')';

const S = { metric: METRICS[0][0], view: P.rows.length > 40 ? 'bars' : 'curve', off: new Set(), q: '', chip: 'all',
  sort: cmp ? 'diff' : 'table', col: null, sel: null, act: -1, hov: -1, all: false, prev: null, pinDay: null };
let VIS = [];
const val = (r, si, m) => (r.c[si] ? r.c[si][m] : null);
const isMissing = r => r.st === 'only_a' || r.st === 'only_b';
const flagged = r => cmp ? (r.st === 'differs' || isMissing(r)) : false;
function passChip(r) {
  const c = S.chip;
  if (c === 'all') return true;
  if (cmp) return c === 'diff' ? flagged(r) : c === 'missing' ? isMissing(r) : c === 'match' ? r.st === 'match' : true;
  if (c === 'nulls') return r.c.some(x => x && (x.null_pct || 0) > 0);
  if (c === 'neg') return r.c.some(x => x && (x.neg_pct || 0) > 0);
  if (c === 'zero') return r.c.some(x => x && (x.zero_pct || 0) >= 50);
  return true;
}
function computeVis() {
  const q = S.q.trim().toLowerCase();
  let L = P.rows.filter(r => (!q || r.n.toLowerCase().includes(q)) && passChip(r));
  if (S.sort === 'diff') L.sort((a, b) => (b.mx == null ? (isMissing(b) ? 999 : 0) : b.mx) - (a.mx == null ? (isMissing(a) ? 999 : 0) : a.mx) || a.i - b.i);
  else if (S.sort === 'az') L.sort((a, b) => a.n.localeCompare(b.n));
  else if (S.sort === 'col' && S.col) {
    const { si, k, dir } = S.col;
    L.sort((a, b) => { const x = k === 'name' ? a.n : k === 'res' ? (a.mx == null ? (isMissing(a) ? 999 : 0) : a.mx) : k === 'total' ? (a.c[si] ? a.c[si].t : -1) : (val(a, si, k) == null ? -1 : val(a, si, k));
      const y = k === 'name' ? b.n : k === 'res' ? (b.mx == null ? (isMissing(b) ? 999 : 0) : b.mx) : k === 'total' ? (b.c[si] ? b.c[si].t : -1) : (val(b, si, k) == null ? -1 : val(b, si, k));
      return (typeof x === 'string' ? x.localeCompare(y) : x - y) * dir || a.i - b.i; });
  } else L.sort((a, b) => a.i - b.i);
  VIS = L;
  if (S.sel && !VIS.some(r => r.n === S.sel)) S.sel = null;
  if (S.act >= VIS.length) S.act = VIS.length - 1;
}
const selIndex = () => S.sel ? VIS.findIndex(r => r.n === S.sel) : -1;

/* ---------------- animation ---------------- */
const tokens = {};
function animate(key, dur, fn) {
  const t = (tokens[key] || 0) + 1; tokens[key] = t;
  if (reduce || dur <= 0) { fn(1); return; }
  const t0 = performance.now();
  const f = now => { if (tokens[key] !== t) return; const p = clamp((now - t0) / dur, 0, 1); fn(p); if (p < 1) requestAnimationFrame(f); };
  requestAnimationFrame(f);
}
function countUp() {
  document.querySelectorAll('[data-n]').forEach(e => {
    const n = Number(e.dataset.n);
    if (reduce || !isFinite(n)) { e.textContent = fmtInt(n); return; }
    const t0 = performance.now();
    const f = now => { const p = clamp((now - t0) / 900, 0, 1); e.textContent = fmtInt(n * ease(p)); if (p < 1) requestAnimationFrame(f); };
    requestAnimationFrame(f);
  });
}

/* ---------------- tooltip ---------------- */
function showTip(box, tip, r, ev, extra) {
  tip.replaceChildren();
  tip.appendChild(el('div', { class: 'tt-h', text: r.n }));
  tip.appendChild(el('div', { class: 'tt-k', text: r.k + (flagged(r) ? (isMissing(r) ? ' · missing from a side' : ' · differs') : '') }));
  P.sides.forEach((s, i) => {
    if (S.off.has(i)) return;
    const c = r.c[i];
    const row = el('div', { class: 'tt-r' }, [el('i', { style: 'background:' + sideCss(i) }), el('b', { text: s.label }),
      el('span', { text: c ? fmtPct(c[S.metric]) + '  ·  ' + fmtInt(c.t) + ' rows' : 'Not in ' + s.label })]);
    tip.appendChild(row);
  });
  if (cmp && r.c[0] && r.c[1] && r.c[0][S.metric] != null && r.c[1][S.metric] != null)
    tip.appendChild(el('div', { class: 'tt-d', text: 'Difference ' + fmtPP(r.c[0][S.metric] - r.c[1][S.metric]) + ' (' + P.sides[0].label + ' minus ' + P.sides[1].label + ')' }));
  if (extra) tip.appendChild(el('div', { class: 'tt-k', text: extra }));
  tip.style.display = 'block';
  const bx = box.getBoundingClientRect();
  let l = ev.clientX - bx.left + 14, t = ev.clientY - bx.top + 14;
  const tw = tip.offsetWidth, th = tip.offsetHeight;
  if (l + tw > bx.width - 6) l = Math.max(6, ev.clientX - bx.left - tw - 14);
  if (t + th > bx.height - 6) t = Math.max(6, ev.clientY - bx.top - th - 14);
  tip.style.left = l + 'px'; tip.style.top = t + 'px';
}
const hideTip = tip => { tip.style.display = 'none'; };
function announce(r) {
  const live = $('#live');
  if (!r) { live.textContent = ''; return; }
  live.textContent = r.n + ': ' + P.sides.map((s, i) => s.label + ' ' + (r.c[i] ? fmtPct(r.c[i][S.metric]) : 'not present')).join(', ') +
    (cmp && r.c[0] && r.c[1] && r.c[0][S.metric] != null && r.c[1][S.metric] != null ? ', difference ' + fmtPP(r.c[0][S.metric] - r.c[1][S.metric]) : '') + (S.sel === r.n ? ', selected' : '');
}

/* ---------------- selection ---------------- */
function select(name, fromTable) {
  S.sel = (S.sel === name) ? null : name;
  const i = selIndex();
  if (i >= 0) S.act = i;
  renderFilterBar(); drawChart(1); renderTable(!!S.sel);
  if (S.sel && S.view === 'bars') scrollBarsTo(i);
  announce(S.sel ? VIS[i] : null);
}
function clearSel() { if (S.sel) { S.sel = null; renderFilterBar(); drawChart(1); renderTable(false); } }

/* ---------------- chart shell ---------------- */
const chartBox = $('#chartbox');
let cw, tip, axisSvg, scrollEl, mainSvg, hint;
function buildChartShell() {
  chartBox.replaceChildren();
  const seg = el('div', { class: 'seg', role: 'group', 'aria-label': 'Metric' }, METRICS.map(([k, lbl]) => {
    const b = el('button', { type: 'button', 'data-m': k, 'aria-pressed': k === S.metric ? 'true' : 'false', text: lbl });
    b.addEventListener('click', () => { if (S.metric === k) return; S.prev = S.metric; S.metric = k; seg.querySelectorAll('button').forEach(x => x.setAttribute('aria-pressed', x.dataset.m === k ? 'true' : 'false')); drawChart(0, 'metric'); animate('chart', 650, p => drawChart(p, 'metric')); });
    return b;
  }));
  const view = el('div', { class: 'seg', role: 'group', 'aria-label': 'Chart view' }, [['bars', 'Bars'], ['curve', 'Curve']].map(([k, lbl]) => {
    const b = el('button', { type: 'button', 'data-v': k, 'aria-pressed': k === S.view ? 'true' : 'false', text: lbl });
    b.addEventListener('click', () => { S.view = k; view.querySelectorAll('button').forEach(x => x.setAttribute('aria-pressed', x.dataset.v === k ? 'true' : 'false')); buildPlot(); animate('chart', 800, p => drawChart(p, 'enter')); });
    return b;
  }));
  const legend = el('div', { class: 'lgd', id: 'legend' }, P.sides.map((s, i) => {
    const b = el('button', { type: 'button', class: 'lg', 'aria-pressed': 'true', title: 'Show or hide ' + s.label }, [el('i', { style: 'background:' + sideCss(i) }), s.label]);
    b.addEventListener('click', () => { S.off.has(i) ? S.off.delete(i) : S.off.add(i); b.setAttribute('aria-pressed', S.off.has(i) ? 'false' : 'true'); drawChart(1); drawVolume(1); });
    return b;
  }));
  const bar = el('div', { class: 'ctools noprint' }, [seg, view, legend]);
  cw = el('div', { class: 'cw', tabindex: '0', role: 'application', 'aria-label': 'Column profile chart. Arrow keys move between columns, Enter selects a column, Escape clears.' });
  tip = el('div', { class: 'tip', role: 'presentation' });
  hint = el('div', { class: 'hint noprint' });
  chartBox.append(bar, cw, hint, el('div', { class: 'sr', id: 'live', 'aria-live': 'polite' }));
  buildPlot();
}
function buildPlot() {
  cw.replaceChildren(); hideTip(tip);
  axisSvg = scrollEl = mainSvg = null;
  if (S.view === 'bars') {
    axisSvg = sv('svg', { class: 'axis', height: '26' });
    scrollEl = el('div', { class: 'bscroll' });
    mainSvg = sv('svg', { class: 'plot' });
    scrollEl.appendChild(mainSvg);
    cw.append(axisSvg, scrollEl, tip);
    scrollEl.addEventListener('scroll', () => { if (!S.all) drawBars(1); }, { passive: true });
    wirePointer(mainSvg, evToRowBars);
  } else {
    mainSvg = sv('svg', { class: 'plot curve' });
    cw.append(mainSvg, tip);
    wirePointer(mainSvg, evToRowCurve);
  }
  hint.textContent = S.view === 'bars'
    ? 'Hover a bar for the numbers, click it to show only that column in the table below. Flagged columns carry a ▲ marker.'
    : 'Hover the curve for the numbers, click it to show only that column in the table below. Shaded bands mark flagged columns; hover a point to read the column name.';
}
function wirePointer(svg, toRow) {
  const move = ev => { const i = toRow(ev); if (i < 0) { hideTip(tip); S.hov = -1; drawChart(1); return; } if (i !== S.hov) { S.hov = i; drawChart(1); } showTip(cw, tip, VIS[i], ev); };
  svg.addEventListener('pointermove', move);
  svg.addEventListener('pointerdown', move);
  svg.addEventListener('pointerleave', () => { hideTip(tip); if (S.hov !== -1) { S.hov = -1; drawChart(1); } });
  svg.addEventListener('click', ev => { const i = toRow(ev); if (i >= 0) select(VIS[i].n); });
  cw.onkeydown = ev => {
    if (!VIS.length) return;
    let a = S.act < 0 ? (selIndex() >= 0 ? selIndex() : 0) : S.act, used = true;
    if (ev.key === 'ArrowRight' || ev.key === 'ArrowDown') a = Math.min(VIS.length - 1, a + (S.act < 0 ? 0 : 1));
    else if (ev.key === 'ArrowLeft' || ev.key === 'ArrowUp') a = Math.max(0, a - 1);
    else if (ev.key === 'Home') a = 0;
    else if (ev.key === 'End') a = VIS.length - 1;
    else if (ev.key === 'PageDown') a = Math.min(VIS.length - 1, a + 10);
    else if (ev.key === 'PageUp') a = Math.max(0, a - 10);
    else if (ev.key === 'Enter' || ev.key === ' ') { S.act = a; select(VIS[a].n); ev.preventDefault(); return; }
    else if (ev.key === 'Escape') { clearSel(); announce(null); return; }
    else used = false;
    if (!used) return;
    ev.preventDefault();
    S.act = a; S.hov = a; drawChart(1);
    if (S.view === 'bars') scrollBarsTo(a);
    announce(VIS[a]);
  };
  cw.onfocus = () => { if (!cw.matches(':focus-visible')) return; if (S.act < 0 && VIS.length) { S.act = selIndex() >= 0 ? selIndex() : 0; S.hov = S.act; drawChart(1); announce(VIS[S.act]); } };
  cw.onblur = () => { S.hov = -1; S.act = -1; drawChart(1); };
}
let TW = null; // tween: {mode, prev}
function valAt(r, si, p) {
  const b = val(r, si, S.metric);
  if (b == null) return null;
  if (!TW || p >= 1) return b;
  let a = TW.mode === 'enter' ? 0 : val(r, si, TW.prev);
  if (a == null) a = 0;
  return a + (b - a) * ease(p);
}
function drawChart(p, mode) {
  if (mode) TW = { mode, prev: S.prev };
  if (p >= 1) TW = null;
  if (!mainSvg) return;
  if (!VIS.length) { mainSvg.replaceChildren(); if (axisSvg) axisSvg.replaceChildren(); mainSvg.setAttribute('height', '120'); mainSvg.appendChild(sv('text', { x: 20, y: 60, class: 'ax', text: 'No columns match the filters.' })); return; }
  if (S.view === 'bars') drawBars(p); else drawCurve(p);
}
/* ---- bars ---- */
const barRH = () => Math.max(32, NS * 17 + 10);
function bw() { return Math.max(320, (scrollEl && scrollEl.clientWidth) || cw.clientWidth || 900); }
function scrollBarsTo(i) {
  if (!scrollEl || i < 0) return;
  const RH = barRH(), top = i * RH, vh = scrollEl.clientHeight;
  if (top < scrollEl.scrollTop) scrollEl.scrollTop = Math.max(0, top - RH);
  else if (top + RH > scrollEl.scrollTop + vh) scrollEl.scrollTop = top + RH - vh + RH;
  drawBars(1);
}
function barGeom() { const W = bw(), lbl = Math.round(clamp(W * 0.27, 130, 260)); return { W, lbl, x0: lbl + 10, x1: W - 96 }; }
function drawBars(p) {
  const RH = barRH(), n = VIS.length, G = barGeom();
  const H = n * RH + 4;
  scrollEl.style.maxHeight = Math.min(H, S.all ? H : 560) + 'px';
  mainSvg.setAttribute('width', G.W); mainSvg.setAttribute('height', H);
  const vh = Math.max(scrollEl.clientHeight, 580), st = scrollEl.scrollTop;
  const first = S.all ? 0 : Math.max(0, Math.floor(st / RH) - 6), last = S.all ? n - 1 : Math.min(n - 1, Math.ceil((st + vh) / RH) + 6);
  // fixed 0-100 scale unless every value is small: use a round maximum so differences are visible
  let mx = 0;
  VIS.forEach(r => P.sides.forEach((s, i) => { const v = val(r, i, S.metric); if (v != null && !S.off.has(i)) mx = Math.max(mx, v); }));
  const top = mx <= 5 ? 5 : mx <= 10 ? 10 : mx <= 25 ? 25 : mx <= 50 ? 50 : 100;
  const X = v => G.x0 + (G.x1 - G.x0) * clamp(v, 0, top) / top;
  const kids = [];
  const sel = selIndex();
  const BH = Math.max(14, Math.floor((RH - 8) / Math.max(1, NS)));
  for (let i = first; i <= last; i++) {
    const r = VIS[i], y = i * RH;
    const g = sv('g', { transform: 'translate(0,' + y + ')' });
    const hot = (i === S.hov || i === S.act);
    g.appendChild(sv('rect', { x: 0, y: 0, width: G.W, height: RH, class: 'band' + (flagged(r) ? ' flag' : '') + (i === sel ? ' sel' : '') + (hot ? ' hot' : '') }));
    const nm = sv('text', { x: 8, y: RH / 2 + 4, class: 'bl' + (flagged(r) ? ' b' : '') + (i === sel ? ' b' : '') }, [trunc(r.n, Math.floor((G.lbl - 8) / 6.6))]);
    nm.appendChild(sv('title', { text: r.n }));
    g.appendChild(nm);
    P.sides.forEach((s, si) => {
      if (S.off.has(si)) return;
      const by = 4 + si * BH, v = valAt(r, si, p);
      if (!r.c[si]) {
        g.appendChild(sv('rect', { x: G.x0, y: by, width: G.x1 - G.x0, height: BH - 2, class: 'hatch' }));
        g.appendChild(sv('text', { x: G.x0 + 6, y: by + BH - 4, class: 'mt' , text: trunc('Not in ' + s.label, Math.floor((G.x1 - G.x0) / 6.2)) }));
        return;
      }
      if (v == null) { g.appendChild(sv('text', { x: G.x0, y: by + BH - 3, class: 'mt', text: r.c[si].t === 0 ? 'no rows' : 'n/a' })); return; }
      const w = v > 0 ? Math.max(2, X(v) - G.x0) : 0;
      g.appendChild(sv('rect', { x: G.x0, y: by, width: w, height: BH - 2, rx: 2, style: 'fill:' + sideCss(si) }));
      if (p >= 1 || !TW) g.appendChild(sv('text', { x: G.x0 + w + 5, y: by + BH - 3, class: 'vt', text: fmtPct(val(r, si, S.metric)) }));
    });
    if (flagged(r) && p >= 1) g.appendChild(sv('text', { x: G.W - 6, y: RH / 2 + 4, class: 'fl', 'text-anchor': 'end', text: isMissing(r) ? '▲ missing' : '▲ ' + (+(r.mx == null ? 0 : r.mx).toFixed(2)) + ' pp' }));
    kids.push(g);
  }
  kids.unshift(sv('defs', null, [sv('pattern', { id: 'hatchp', width: '8', height: '8', patternUnits: 'userSpaceOnUse', patternTransform: 'rotate(45)' }, [sv('rect', { width: '8', height: '8', class: 'hp0' }), sv('line', { x1: '0', y1: '0', x2: '0', y2: '8', class: 'hp1' })])]));
  mainSvg.replaceChildren(...kids);
  // axis
  axisSvg.setAttribute('width', G.W);
  const ax = [];
  const ticks = 5;
  for (let t = 0; t <= ticks; t++) { const v = top * t / ticks, x = X(v); ax.push(sv('line', { x1: x, x2: x, y1: 18, y2: 26, class: 'tick' })); ax.push(sv('text', { x: x, y: 13, class: 'ax', 'text-anchor': 'middle', text: (+v.toFixed(2)) + '%' })); }
  axisSvg.replaceChildren(...ax);
  // gridlines drawn behind rows: cheap overlay
  mainSvg._geom = { RH, G };
}
function evToRowBars(ev) {
  const r = mainSvg.getBoundingClientRect();
  const i = Math.floor((ev.clientY - r.top) / barRH());
  return i >= 0 && i < VIS.length ? i : -1;
}
/* ---- curve ---- */
function drawCurve(p) {
  const W = Math.max(320, cw.clientWidth || 900), H = 340, L = 48, R = 16, T = 14, B = 40, n = VIS.length;
  mainSvg.setAttribute('width', W); mainSvg.setAttribute('height', H);
  let mx = 0;
  VIS.forEach(r => P.sides.forEach((s, i) => { const v = val(r, i, S.metric); if (v != null && !S.off.has(i)) mx = Math.max(mx, v); }));
  const top = mx <= 5 ? 5 : mx <= 10 ? 10 : mx <= 25 ? 25 : mx <= 50 ? 50 : 100;
  const X = i => n === 1 ? (L + (W - L - R) / 2) : L + (W - L - R) * i / (n - 1);
  const Y = v => T + (H - T - B) * (1 - clamp(v, 0, top) / top);
  const kids = [];
  const defs = sv('defs', null, [sv('clipPath', { id: 'rev' }, [sv('rect', { x: 0, y: 0, width: Math.max(1, W * (p >= 1 ? 1 : ease(p))), height: H })])]);
  kids.push(defs);
  for (let t = 0; t <= 5; t++) { const v = top * t / 5; kids.push(sv('line', { x1: L, x2: W - R, y1: Y(v), y2: Y(v), class: 'grid' })); kids.push(sv('text', { x: L - 6, y: Y(v) + 4, class: 'ax', 'text-anchor': 'end', text: (+v.toFixed(2)) + '%' })); }
  const step = n > 1 ? (W - L - R) / (n - 1) : 20;
  VIS.forEach((r, i) => { if (flagged(r)) kids.push(sv('rect', { x: X(i) - Math.max(2, step / 2), y: T, width: Math.max(4, step), height: H - T - B, class: 'fbandc' })); });
  // x ticks: column numbers (names appear on hover; they are never rotated or cropped)
  const tcount = Math.min(n, 8);
  for (let k = 0; k < tcount; k++) { const i = tcount === 1 ? 0 : Math.round((n - 1) * k / (tcount - 1)); kids.push(sv('text', { x: X(i), y: H - B + 16, class: 'ax', 'text-anchor': 'middle', text: String(i + 1) })); }
  kids.push(sv('text', { x: (L + W - R) / 2, y: H - 6, class: 'ax', 'text-anchor': 'middle', text: 'column ' + (n ? '1 to ' + n : '') + (S.sort === 'diff' ? ' (largest difference first)' : ' (table order)') }));
  const g = sv('g', { 'clip-path': 'url(#rev)' });
  P.sides.forEach((s, si) => {
    if (S.off.has(si)) return;
    const segs = []; let cur = [];
    VIS.forEach((r, i) => { const v = valAt(r, si, p); if (v == null) { if (cur.length) { segs.push(cur); cur = []; } } else cur.push([X(i), Y(v)]); });
    if (cur.length) segs.push(cur);
    segs.forEach(sg => {
      if (sg.length > 1) g.appendChild(sv('polyline', { points: sg.map(a => a[0].toFixed(1) + ',' + a[1].toFixed(1)).join(' '), fill: 'none', class: 'ln', style: 'stroke:' + sideCss(si) + (si % 2 ? ';stroke-dasharray:7 5' : '') }));
      if (n <= 120) sg.forEach(a => g.appendChild(sv('circle', { cx: a[0].toFixed(1), cy: a[1].toFixed(1), r: 3, class: 'pt', style: 'stroke:' + sideCss(si) })));
      else if (sg.length === 1) g.appendChild(sv('circle', { cx: sg[0][0], cy: sg[0][1], r: 3, class: 'pt', style: 'stroke:' + sideCss(si) }));
    });
  });
  kids.push(g);
  const mark = i => {
    if (i < 0 || i >= n) return;
    const r = VIS[i];
    kids.push(sv('line', { x1: X(i), x2: X(i), y1: T, y2: H - B, class: 'xh' + (i === selIndex() ? ' sel' : '') }));
    P.sides.forEach((s, si) => { const v = val(r, si, S.metric); if (S.off.has(si)) return; if (v == null) kids.push(sv('text', { x: X(i), y: H - B - 6, class: 'mt', 'text-anchor': 'middle', text: 'Not in ' + s.label })); else kids.push(sv('circle', { cx: X(i), cy: Y(v), r: 5.5, class: 'pt on', style: 'stroke:' + sideCss(si) })); });
    kids.push(sv('text', { x: clamp(X(i), 60, W - 60), y: T + 10, class: 'xl', 'text-anchor': 'middle', text: trunc(r.n, 34) }));
  };
  const si = selIndex();
  if (si >= 0) mark(si);
  const hv = S.hov >= 0 ? S.hov : S.act;
  if (hv >= 0 && hv !== si) mark(hv);
  mainSvg.replaceChildren(...kids);
  mainSvg._geom = { W, L, R, n, X };
}
function evToRowCurve(ev) {
  const r = mainSvg.getBoundingClientRect(), g = mainSvg._geom; if (!g || !g.n) return -1;
  const x = ev.clientX - r.left;
  if (x < g.L - 8 || x > g.W - g.R + 8) return -1;
  if (g.n === 1) return 0;
  return clamp(Math.round((x - g.L) / ((g.W - g.L - g.R) / (g.n - 1))), 0, g.n - 1);
}

/* ---------------- filter bar ---------------- */
let FB = null;
function buildFilterBar() {
  const fb = $('#fbar'); fb.replaceChildren();
  const q = el('input', { type: 'search', id: 'q', placeholder: 'Search column', 'aria-label': 'Search columns', value: S.q });
  q.addEventListener('input', e => { S.q = e.target.value; refresh(false, false); });
  const chips = cmp ? [['all', 'All'], ['diff', 'Only differences'], ['missing', 'Missing'], ['match', 'Match']] : [['all', 'All'], ['nulls', 'With nulls'], ['neg', 'With negatives'], ['zero', '50%+ zero']];
  const chipEls = chips.map(([k, lbl]) => {
    const n = el('span', { class: 'n', text: '' });
    const b = el('button', { type: 'button', class: 'chip2', 'data-k': k, 'aria-pressed': 'false', id: k === 'diff' ? 'only' : null }, [lbl + ' ', n]);
    b.addEventListener('click', () => { S.chip = (S.chip === k && k !== 'all') ? 'all' : k; refresh(false, false); });   // a second click on an active chip switches it off
    b._n = n;
    return b;
  });
  const sortSel = el('select', { id: 'sortsel', 'aria-label': 'Sort columns' }, (cmp ? [['diff', 'Largest difference first'], ['table', 'Table order'], ['az', 'A to Z']] : [['table', 'Table order'], ['az', 'A to Z']]).map(([k, l]) => el('option', { value: k, text: l })));
  sortSel.appendChild(el('option', { value: 'col', text: 'Sorted by column header', hidden: true }));
  sortSel.addEventListener('change', e => { S.sort = e.target.value; S.col = null; refresh(false, false); });
  const cnt = el('span', { class: 'cnt', id: 'cnt', 'aria-live': 'polite' });
  const selWrap = el('span', { class: 'selwrap' });
  fb.append(q, ...chipEls, sortSel, cnt, selWrap);
  FB = { q, chips, chipEls, sortSel, cnt, selWrap };
}
function renderFilterBar() {
  if (!FB) buildFilterBar();
  const save = S.chip;
  FB.chips.forEach(([k], i) => { S.chip = k; FB.chipEls[i]._n.textContent = String(P.rows.filter(passChip).length); });
  S.chip = save;
  FB.chipEls.forEach(b => b.setAttribute('aria-pressed', b.dataset.k === S.chip ? 'true' : 'false'));
  FB.sortSel.value = S.sort === 'col' ? 'col' : S.sort;
  FB.cnt.textContent = VIS.length + ' of ' + P.rows.length + ' columns shown';
  FB.selWrap.replaceChildren();
  if (S.sel) {
    const c = el('button', { type: 'button', class: 'selchip', id: 'selchip', title: 'Show all columns again' }, ['Showing 1 of ' + VIS.length + ' columns: ', el('b', { text: S.sel }), '  \u2715 clear']);
    c.addEventListener('click', clearSel);
    FB.selWrap.appendChild(c);
  }
}

/* ---------------- table ---------------- */
const ROWH = 50;
let tw, tbody, theadRows;
function sideHead(i) { return P.sides[i].label; }
function buildTable() {
  const box = $('#tablebox'); box.replaceChildren();
  tw = el('div', { class: 'tw', tabindex: '0', 'aria-label': 'Column statistics table' });
  const table = el('table'); const thead = el('thead');
  const r1 = el('tr'); const r2 = el('tr');
  const sortBtn = (label, key, si, extra) => {
    const b = el('button', { type: 'button', class: 'sb', text: label });
    b.addEventListener('click', () => { const dir = (S.sort === 'col' && S.col && S.col.k === key && S.col.si === si) ? -S.col.dir : (key === 'name' ? 1 : -1); S.sort = 'col'; S.col = { k: key, si, dir }; refresh(false, true); });
    return b;
  };
  r1.appendChild(el('th', { rowspan: '2', class: 'nm', 'data-key': 'name' }, [sortBtn('COLUMN_NAME', 'name', 0)]));
  P.sides.forEach((s, i) => r1.appendChild(el('th', { colspan: '4', class: 'sidehead', style: 'border-top-color:' + sideCss(i) }, [s.label + (cmp && i === NS - 1 ? ' ' : ''), cmp && i === NS - 1 ? el('span', { class: 'ref', text: 'REF' }) : null, el('div', { class: 'sub', text: s.filters })])));
  if (cmp) r1.appendChild(el('th', { rowspan: '2', 'data-key': 'res' }, [sortBtn('RESULT', 'res', 0)]));
  P.sides.forEach((s, i) => [['total', 'TOTAL_ROWS'], ['neg_pct', 'NEG_PCT'], ['null_pct', 'NULL_PCT'], ['zero_pct', 'ZERO_PCT']].forEach(([k, l]) => r2.appendChild(el('th', { 'data-key': k + i }, [sortBtn(l, k, i)]))));
  thead.append(r1, r2); tbody = el('tbody');
  table.append(thead, tbody); tw.appendChild(table); box.appendChild(tw);
  tw.addEventListener('scroll', () => { if (!S.all) paintRows(); }, { passive: true });
}
function renderTable(scrollSel) {
  if (S.sel) { tw.scrollTop = 0; }
  paintRows();
  // aria-sort on headers
  tw.querySelectorAll('th').forEach(th => th.removeAttribute('aria-sort'));
  if (S.sort === 'col' && S.col) { const key = S.col.k === 'name' || S.col.k === 'res' ? S.col.k : S.col.k + S.col.si; const th = tw.querySelector('th[data-key="' + key + '"]'); if (th) th.setAttribute('aria-sort', S.col.dir > 0 ? 'ascending' : 'descending'); }
}
function rowCells(r) {
  const cells = [];
  P.sides.forEach((s, i) => {
    const c = r.c[i];
    if (!c) { cells.push(el('td', { colspan: '4', class: 'missing' }, ['Not in ' + s.label])); return; }
    cells.push(el('td', { class: 'num', text: fmtInt(c.t) }));
    ['neg_pct', 'null_pct', 'zero_pct'].forEach(k => {
      const d = cmp && i === 0 && r.d ? r.d[k] : null;
      const hot = d != null && P.threshold != null && Math.abs(d) >= P.threshold;
      cells.push(el('td', { class: 'num' + (hot ? ' hot' : '') + (S.metric === k ? ' cur' : '') }, [fmtPct(c[k]), hot ? el('div', { class: 'dl', text: fmtPP(d) }) : null]));
    });
  });
  if (cmp) {
    if (r.st === 'match') cells.push(el('td', { class: 'res' }, [el('b', { class: 'okc', text: 'Match' }), el('div', { class: 'sub', text: r.w ? 'within ' + P.threshold + ' pp' : 'identical' })]));
    else if (r.st === 'differs') {
      let worst = null, wv = -1; METRICS.forEach(([k, l]) => { const d = r.d && r.d[k] != null ? Math.abs(r.d[k]) : -1; if (d > wv) { wv = d; worst = l; } });
      cells.push(el('td', { class: 'res' }, [el('b', { class: 'badc', text: (+(r.mx == null ? 0 : r.mx).toFixed(2)) + ' pp' }), el('div', { class: 'sub', text: worst || '' })]));
    } else cells.push(el('td', { class: 'res' }, [el('b', { class: 'badc', text: 'Missing' }), el('div', { class: 'sub', text: 'not in ' + P.sides[r.st === 'only_a' ? 1 : 0].label })]));
  }
  return cells;
}
function paintRows() {
  const list = S.sel ? VIS.filter(r => r.n === S.sel) : VIS;
  const ncols = 1 + NS * 4 + (cmp ? 1 : 0);
  const vh = Math.max(tw.clientHeight, 640), st = tw.scrollTop;   // the box grows as rows are added: never window against its first, empty height
  const first = S.all ? 0 : Math.max(0, Math.floor(st / ROWH) - 8), last = S.all ? list.length - 1 : Math.min(list.length - 1, Math.ceil((st + vh) / ROWH) + 8);
  const kids = [];
  if (first > 0) kids.push(el('tr', { class: 'sp' }, [el('td', { colspan: String(ncols), style: 'height:' + (first * ROWH) + 'px;padding:0;border:0' })]));
  for (let i = first; i <= last; i++) {
    const r = list[i];
    const tr = el('tr', { class: 'r' + (S.sel === r.n ? ' sel' : '') + (flagged(r) ? ' flg' : ''), 'data-name': r.n });
    const btn = el('button', { type: 'button', class: 'rowbtn', title: 'Click to show only this column and highlight it in the chart', 'aria-pressed': S.sel === r.n ? 'true' : 'false', text: r.n });
    btn.addEventListener('click', () => select(r.n, true));
    tr.appendChild(el('td', { class: 'nm' }, [btn, el('div', { class: 'sub', text: r.k })]));
    rowCells(r).forEach(c => tr.appendChild(c));
    tr.addEventListener('pointerenter', () => { const k = VIS.indexOf(r); if (k >= 0 && k !== S.hov) { S.hov = k; drawChart(1); } });
    tr.addEventListener('pointerleave', () => { if (S.hov !== -1) { S.hov = -1; drawChart(1); } });
    kids.push(tr);
  }
  if (last < list.length - 1) kids.push(el('tr', { class: 'sp' }, [el('td', { colspan: String(ncols), style: 'height:' + ((list.length - 1 - last) * ROWH) + 'px;padding:0;border:0' })]));
  if (!list.length) kids.push(el('tr', null, [el('td', { colspan: String(ncols), class: 'empty', text: 'No columns match the filters.' })]));
  tbody.replaceChildren(...kids);
}

/* ---------------- volume chart ---------------- */
const days = Array.from(new Set(P.sides.flatMap(s => (s.vol || []).map(v => v[0])))).sort();
function buildVolume() {
  const box = $('#vol'); if (!box || days.length < 2) return;
  box.replaceChildren();
  const wrap = el('div', { class: 'cw vw', tabindex: '0', role: 'application', 'aria-label': 'Row volume by day. Arrow keys move between days.' });
  const svg = sv('svg', { class: 'plot curve' }); const tp = el('div', { class: 'tip' });
  const pin = el('div', { class: 'pin', id: 'pin', 'aria-live': 'polite' });
  wrap.append(svg, tp); box.append(wrap, pin);
  const idx = new Map(days.map((d, i) => [d, i]));
  const rowsOf = d => P.sides.map(s => { const v = (s.vol || []).find(x => x[0] === d); return v ? v[1] : null; });
  let hov = -1;
  function geom() { return { W: Math.max(320, wrap.clientWidth || 900), H: 240, L: 62, R: 16, T: 12, B: 30 }; }
  function draw(p) {
    const { W, H, L, R, T, B } = geom();
    svg.setAttribute('width', W); svg.setAttribute('height', H);
    let mx = 1; P.sides.forEach((s, i) => (s.vol || []).forEach(v => { if (!S.off.has(i)) mx = Math.max(mx, v[1]); }));
    const X = i => L + (W - L - R) * i / (days.length - 1), Y = v => T + (H - T - B) * (1 - v / mx);
    const kids = [sv('defs', null, [sv('clipPath', { id: 'vrev' }, [sv('rect', { x: 0, y: 0, width: Math.max(1, W * (p >= 1 ? 1 : ease(p))), height: H })])])];
    [0, .25, .5, .75, 1].forEach(t => { kids.push(sv('line', { x1: L, x2: W - R, y1: Y(t * mx), y2: Y(t * mx), class: 'grid' })); kids.push(sv('text', { x: L - 6, y: Y(t * mx) + 4, class: 'ax', 'text-anchor': 'end', text: fmtInt(t * mx) })); });
    const every = Math.max(1, Math.ceil(days.length / 9));
    days.forEach((d, i) => { if (i % every === 0) kids.push(sv('text', { x: X(i), y: H - 8, class: 'ax', 'text-anchor': 'middle', text: d.slice(5) })); });
    const g = sv('g', { 'clip-path': 'url(#vrev)' });
    P.sides.forEach((s, si) => {
      if (S.off.has(si)) return;
      const pts = (s.vol || []).map(v => [X(idx.get(v[0])), Y(v[1])]);
      if (pts.length > 1) g.appendChild(sv('polyline', { points: pts.map(a => a[0].toFixed(1) + ',' + a[1].toFixed(1)).join(' '), fill: 'none', class: 'ln', style: 'stroke:' + sideCss(si) + (si % 2 ? ';stroke-dasharray:7 5' : '') }));
      pts.forEach(a => g.appendChild(sv('circle', { cx: a[0].toFixed(1), cy: a[1].toFixed(1), r: 3, class: 'pt', style: 'stroke:' + sideCss(si) })));
    });
    kids.push(g);
    const mark = (i, cls) => { kids.push(sv('line', { x1: X(i), x2: X(i), y1: T, y2: H - B, class: 'xh' + (cls || '') })); rowsOf(days[i]).forEach((v, si) => { if (v != null && !S.off.has(si)) kids.push(sv('circle', { cx: X(i), cy: Y(v), r: 5.5, class: 'pt on', style: 'stroke:' + sideCss(si) })); }); };
    if (S.pinDay != null) mark(S.pinDay, ' sel');
    if (hov >= 0 && hov !== S.pinDay) mark(hov);
    svg.replaceChildren(...kids);
    svg._g = { W, L, R };
  }
  const toIdx = ev => { const r = svg.getBoundingClientRect(), g = svg._g; if (!g) return -1; const x = ev.clientX - r.left; if (x < g.L - 8 || x > g.W - g.R + 8) return -1; return clamp(Math.round((x - g.L) / ((g.W - g.L - g.R) / (days.length - 1))), 0, days.length - 1); };
  const tipFor = (i, ev) => {
    tp.replaceChildren(el('div', { class: 'tt-h', text: days[i] }));
    const v = rowsOf(days[i]);
    P.sides.forEach((s, si) => { if (S.off.has(si)) return; tp.appendChild(el('div', { class: 'tt-r' }, [el('i', { style: 'background:' + sideCss(si) }), el('b', { text: s.label }), el('span', { text: v[si] == null ? 'no rows' : fmtInt(v[si]) + ' rows' })])); });
    if (NS >= 2 && v[0] != null && v[1] != null) tp.appendChild(el('div', { class: 'tt-d', text: 'Difference ' + (v[0] - v[1] > 0 ? '+' : '') + fmtInt(v[0] - v[1]) + ' rows' + (v[1] > 0 ? ' (' + fmtPP((v[0] - v[1]) * 100 / v[1]).replace(' pp', '%') + ')' : '') }));
    tp.style.display = 'block';
    const bx = wrap.getBoundingClientRect(); let l = ev.clientX - bx.left + 14, t = ev.clientY - bx.top + 14;
    if (l + tp.offsetWidth > bx.width - 6) l = Math.max(6, ev.clientX - bx.left - tp.offsetWidth - 14);
    tp.style.left = l + 'px'; tp.style.top = t + 'px';
  };
  const move = ev => { const i = toIdx(ev); if (i < 0) { tp.style.display = 'none'; if (hov !== -1) { hov = -1; draw(1); } return; } if (i !== hov) { hov = i; draw(1); } tipFor(i, ev); };
  svg.addEventListener('pointermove', move); svg.addEventListener('pointerdown', move);
  svg.addEventListener('pointerleave', () => { tp.style.display = 'none'; if (hov !== -1) { hov = -1; draw(1); } });
  const pinTo = i => {
    S.pinDay = S.pinDay === i ? null : i;
    pin.replaceChildren();
    if (S.pinDay != null) { const v = rowsOf(days[S.pinDay]); pin.appendChild(el('span', { class: 'selchip' }, ['Day ', el('b', { text: days[S.pinDay] }), ': ' + P.sides.map((s, si) => s.label + ' ' + (v[si] == null ? 'no rows' : fmtInt(v[si]))).join(' · ') + '  (click the day again to clear)'])); }
    draw(1);
  };
  svg.addEventListener('click', ev => { const i = toIdx(ev); if (i >= 0) pinTo(i); });
  wrap.addEventListener('keydown', ev => {
    let i = hov < 0 ? (S.pinDay != null ? S.pinDay : 0) : hov;
    if (ev.key === 'ArrowRight' || ev.key === 'ArrowDown') i = Math.min(days.length - 1, i + 1); else if (ev.key === 'ArrowLeft' || ev.key === 'ArrowUp') i = Math.max(0, i - 1);
    else if (ev.key === 'Enter' || ev.key === ' ') { pinTo(hov >= 0 ? hov : i); ev.preventDefault(); return; } else if (ev.key === 'Escape') { S.pinDay = null; pin.replaceChildren(); draw(1); return; } else return;
    ev.preventDefault(); hov = i; draw(1);
    const v = rowsOf(days[i]); $('#live').textContent = days[i] + ': ' + P.sides.map((s, si) => s.label + ' ' + (v[si] == null ? 'no rows' : fmtInt(v[si]) + ' rows')).join(', ');
  });
  wrap.addEventListener('blur', () => { hov = -1; draw(1); });
  drawVolume = p => draw(p);
  animate('vol', 900, draw);
}
let drawVolume = () => {};

/* ---------------- orchestration ---------------- */
function refresh(entering, keepScroll) {
  computeVis();
  renderFilterBar();
  if (scrollEl && !keepScroll) scrollEl.scrollTop = 0;
  if (scrollEl && keepScroll) scrollEl.scrollTop = Math.min(scrollEl.scrollTop, Math.max(0, VIS.length * barRH() - scrollEl.clientHeight));
  if (entering) animate('chart', 850, p => drawChart(p, 'enter')); else drawChart(1);
  if (tw && !keepScroll) tw.scrollTop = 0;
  renderTable(false);
}
function theme() {
  const root = document.documentElement; let t = null;
  try { t = localStorage.getItem('spectrum-compare-theme'); } catch (e) { /* file:// may block storage */ }
  if (t !== 'dark' && t !== 'light') t = matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
  root.setAttribute('data-theme', t);
  const b = $('#theme');
  const set = v => { root.setAttribute('data-theme', v); b.setAttribute('aria-pressed', v === 'dark' ? 'true' : 'false'); b.textContent = v === 'dark' ? 'Light theme' : 'Dark theme'; try { localStorage.setItem('spectrum-compare-theme', v); } catch (e) { /* ignore */ } };
  b.setAttribute('aria-pressed', t === 'dark' ? 'true' : 'false'); b.textContent = t === 'dark' ? 'Light theme' : 'Dark theme';
  b.addEventListener('click', () => set(root.getAttribute('data-theme') === 'dark' ? 'light' : 'dark'));
}
function init() {
  theme(); countUp();
  P.rows.forEach((r, i) => { r.i = i; });
  buildChartShell(); buildTable(); buildVolume();
  refresh(true);
  let rt = 0;
  addEventListener('resize', () => { clearTimeout(rt); rt = setTimeout(() => { drawChart(1); drawVolume(1); }, 120); });
  addEventListener('beforeprint', () => { S.all = true; drawChart(1); paintRows(); drawVolume(1); });
  addEventListener('afterprint', () => { S.all = false; drawChart(1); paintRows(); });
  document.documentElement.setAttribute('data-ready', '1');
}
init();
})();
