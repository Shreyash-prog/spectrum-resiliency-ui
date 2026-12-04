/* Lineage viewer. Reads the JSON in #lineage-data, lays the objects out left to right in the direction data flows, and draws them as SVG.
   No libraries, no network. Everything a host page may call is on window.LineageView (see the end of this file). */
(function () {
  'use strict';

  var SVGNS = 'http' + '://www.w3.org/2000/svg';
  var W = 200, H = 74, GAP_X = 96, GAP_Y = 20, BIG = 260;        // W is set per graph from its longest object name
  var FONT = 'system-ui,-apple-system,"Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif';
  var ORIGIN = {
    inf: { label: 'Informatica repository', line: 'solid line', rank: 0 },
    sql: { label: 'SQL/catalog lineage', line: 'thick line', rank: 1 },
    sup: { label: 'Supplied', line: 'dotted line', rank: 2 },
    oth: { label: 'Other origin', line: 'dashed line', rank: 3 }
  };
  var VARS = ['--bg', '--surface', '--surface-2', '--ink', '--muted', '--line', '--flow', '--flow-ink', '--accent', '--accent-ink', '--grey', '--good', '--good-ink', '--dim-ink', '--clay-hi', '--clay-lo', '--clay-drop', '--clay-tint', '--up', '--down', '--up-tint', '--down-tint', '--root-tint'];
  var S = null;                                                      // the mounted view
  var F = null;                                                      // a large lineage: every object and link of the file, of which S draws a slice
  var WIRED = false, DOC_CLICK = false;
  var SLICE_MIN = 150, GROUP_MAX = 25, START_LEVELS = 2, PATH_MAX = 400, EVERYTHING_MAX = 600;

  /* ------------------------------------------------------------------ small helpers */
  function own(o, k) { return Object.prototype.hasOwnProperty.call(o, k); }
  function fill(el, attrs, kids) {
    var k, e, i;
    if (attrs) {
      for (k in attrs) {
        if (!own(attrs, k) || attrs[k] === null || attrs[k] === undefined || attrs[k] === false) { continue; }
        if (k === 'text') { el.textContent = String(attrs[k]); }
        else if (k === 'on') { for (e in attrs.on) { if (own(attrs.on, e)) { el.addEventListener(e, attrs.on[e]); } } }
        else { el.setAttribute(k, attrs[k] === true ? '' : String(attrs[k])); }
      }
    }
    if (kids) {
      for (i = 0; i < kids.length; i++) {
        if (kids[i] === null || kids[i] === undefined || kids[i] === false) { continue; }
        el.appendChild(typeof kids[i] === 'string' ? document.createTextNode(kids[i]) : kids[i]);
      }
    }
    return el;
  }
  function h(tag, attrs, kids) { return fill(document.createElement(tag), attrs, kids); }
  function sv(tag, attrs, kids) { return fill(document.createElementNS(SVGNS, tag), attrs, kids); }
  function str(v) { return v === null || v === undefined ? '' : String(v); }
  function r1(v) { return Math.round(v * 10) / 10; }
  function plural(n, one, many) { return n + ' ' + (n === 1 ? one : many); }
  function store(key, val) {
    try {
      if (val === undefined) { return window.localStorage.getItem(key); }
      window.localStorage.setItem(key, val);
    } catch (e) { /* private mode or a file page without storage: the choice simply is not remembered */ }
    return null;
  }
  function media(q) { try { return !!(window.matchMedia && window.matchMedia(q).matches); } catch (e) { return false; } }
  function originKey(o) {
    var t = str(o).toLowerCase();
    if (t.indexOf('informatica') >= 0) { return 'inf'; }
    if (t.indexOf('sql') >= 0 || t.indexOf('catalog') >= 0) { return 'sql'; }
    if (t.indexOf('supplied') >= 0) { return 'sup'; }
    return 'oth';
  }
  var measure = (function () {
    var ctx = null, tried = false;
    return function (text, font) {
      if (!tried) { tried = true; try { ctx = document.createElement('canvas').getContext('2d'); } catch (e) { ctx = null; } }
      if (!ctx) { return text.length * 7.6; }
      ctx.font = font;
      return ctx.measureText(text).width;
    };
  })();
  function clip(text, font, max) {
    if (measure(text, font) <= max) { return text; }
    var lo = 1, hi = text.length, mid;
    while (lo < hi) {
      mid = (lo + hi + 1) >> 1;
      if (measure(text.slice(0, mid) + '\u2026', font) <= max) { lo = mid; } else { hi = mid - 1; }
    }
    return text.slice(0, lo) + '\u2026';
  }

  /* ------------------------------------------------------------------ the model */
  function buildModel(data) {
    var M = { nodes: [], pairs: [], edges: [], byId: {}, data: data, meta: data.meta && typeof data.meta === 'object' ? data.meta : {} };
    var roots = {}, rl = data.root, i, n, e, p, key, pk = {};
    if (typeof rl === 'string') { rl = [rl]; }
    if (rl && rl.length) { for (i = 0; i < rl.length; i++) { roots[str(rl[i])] = true; } }

    function addNode(raw, implied) {
      var id = str(raw.id);
      if (!id || own(M.byId, id)) { return; }
      n = {
        id: id, idx: M.nodes.length, name: str(raw.name) || id, schema: str(raw.schema), kind: str(raw.kind) || 'table',
        level: typeof raw.level === 'number' && isFinite(raw.level) ? raw.level : null,
        origins: raw.origins && raw.origins.length ? raw.origins : [], comment: str(raw.comment),
        columns: raw.columns && typeof raw.columns.length === 'number' ? raw.columns : null,
        logic: Array.isArray(raw.logic) ? raw.logic : null,
        ext: raw.can_extend && typeof raw.can_extend === 'object' ? raw.can_extend : {},
        hidUp: +raw.hidden_up || 0, hidDown: +raw.hidden_down || 0, members: Array.isArray(raw.members) ? raw.members : null,
        upAll: typeof raw.up_total === 'number' ? raw.up_total : null, downAll: typeof raw.down_total === 'number' ? raw.down_total : null,
        implied: !!implied, isRoot: !!roots[id], ins: [], outs: [], inJobs: [], outJobs: [], up: 0, down: 0, x: 0, y: 0, layer: 0, el: null, side: 'none', role: 'none'
      };
      M.byId[id] = n;
      M.nodes.push(n);
    }
    var rawNodes = data.nodes && data.nodes.length ? data.nodes : [];
    for (i = 0; i < rawNodes.length; i++) { if (rawNodes[i] && typeof rawNodes[i] === 'object') { addNode(rawNodes[i], false); } }
    var rawEdges = data.edges && data.edges.length ? data.edges : [];
    for (i = 0; i < rawEdges.length; i++) {
      e = rawEdges[i];
      if (!e || typeof e !== 'object' || !str(e.source) || !str(e.target)) { continue; }
      if (!own(M.byId, str(e.source))) { addNode({ id: e.source, kind: 'external' }, true); }
      if (!own(M.byId, str(e.target))) { addNode({ id: e.target, kind: 'external' }, true); }
      e = { raw: e, s: M.byId[str(e.source)].idx, t: M.byId[str(e.target)].idx, okey: originKey(e.origin), origin: str(e.origin) || 'Not stated' };
      M.edges.push(e);
      M.nodes[e.s].outJobs.push(e);
      M.nodes[e.t].inJobs.push(e);
      if (e.s === e.t) { continue; }                                 // an object that loads itself is listed in the details, not drawn
      key = e.s + '>' + e.t;
      if (!own(pk, key)) {
        p = { idx: M.pairs.length, s: e.s, t: e.t, jobs: [], okey: e.okey, rev: false, el: null, d: '' };
        pk[key] = p;
        M.pairs.push(p);
        M.nodes[e.s].outs.push(p);
        M.nodes[e.t].ins.push(p);
      }
      p = pk[key];
      p.jobs.push(e);
      if (ORIGIN[e.okey].rank < ORIGIN[p.okey].rank) { p.okey = e.okey; }
    }
    var widest = 0;
    for (i = 0; i < M.nodes.length; i++) {
      n = M.nodes[i];
      n.up = reach(M, i, -1).list.length;
      n.down = reach(M, i, 1).list.length;
      n.upDrawn = n.up; n.downDrawn = n.down;
      if (n.upAll !== null) { n.up = n.upAll; }                      // a slice of a large lineage: the figures are for the whole lineage, not for what is drawn
      if (n.downAll !== null) { n.down = n.downAll; }
      n.badge = n.members ? 'collapsed \u00b7 select to open' : n.up + ' up \u00b7 ' + n.down + ' down';
      widest = Math.max(widest, measure(n.name, '650 14px ' + FONT), measure(n.badge, '600 11px ' + FONT));
    }
    W = Math.round(Math.min(320, Math.max(164, widest + 36)));      // a card as wide as the longest name needs, within reason
    setRoles(M);
    return M;
  }

  /* The part each object plays, which is what the colours mean: 'up' feeds the root, 'down' is fed by it, 'root', or 'none' when it is on neither side.
     The given level decides (negative = upstream, positive = downstream); without one, what can be reached from the root does.
     An external object keeps its side for its links and is drawn grey (role 'ext'). A link is on the side of the root it sits on. */
  function setRoles(M) {
    var up = {}, down = {}, i, k, n, r, p, a, b;
    for (i = 0; i < M.nodes.length; i++) {
      if (!M.nodes[i].isRoot) { continue; }
      r = reach(M, i, -1).set; for (k in r) { if (own(r, k)) { up[k] = true; } }
      r = reach(M, i, 1).set; for (k in r) { if (own(r, k)) { down[k] = true; } }
    }
    for (i = 0; i < M.nodes.length; i++) {
      n = M.nodes[i];
      if (n.isRoot) { n.side = 'root'; }
      else if (n.level !== null && n.level < 0) { n.side = 'up'; }
      else if (n.level !== null && n.level > 0) { n.side = 'down'; }
      else if (up[i] && !down[i]) { n.side = 'up'; }
      else if (down[i] && !up[i]) { n.side = 'down'; }
      else { n.side = 'none'; }
      n.role = n.kind === 'external' && !n.isRoot ? 'ext' : n.side;
    }
    for (i = 0; i < M.pairs.length; i++) {
      p = M.pairs[i]; a = M.nodes[p.s].side; b = M.nodes[p.t].side;
      p.side = (b === 'root' || b === 'up') ? 'up' : ((a === 'root' || a === 'down') ? 'down' : (a === 'up' ? 'up' : (b === 'down' ? 'down' : 'none')));
    }
  }

  /* everything reachable from one object, following the links one way (dir 1 = where its data goes, -1 = where its data comes from) */
  function reach(M, start, dir) {
    var seen = {}, list = [], q = [start], v, ps, i, w;
    while (q.length) {
      v = q.pop();
      ps = dir > 0 ? M.nodes[v].outs : M.nodes[v].ins;
      for (i = 0; i < ps.length; i++) {
        w = dir > 0 ? ps[i].t : ps[i].s;
        if (w !== start && !seen[w]) { seen[w] = true; list.push(w); q.push(w); }
      }
    }
    return { set: seen, list: list };
  }

  /* ------------------------------------------------------------------ layout: layers left to right, then order, then height */
  function layout(M) {
    var n = M.nodes.length, pairs = M.pairs, i, j, v, p, a, b;
    var L = new Array(n), state = new Array(n), effIn = new Array(n), effOut = new Array(n);
    for (i = 0; i < n; i++) { L[i] = 0; state[i] = 0; effIn[i] = []; effOut[i] = []; }

    // 1. cycles: a depth-first walk marks the links that close a loop; those are laid out backwards and still drawn the way data flows
    function walk(start) {
      var stack = [[start, 0]], top, ps, q;
      state[start] = 1;
      while (stack.length) {
        top = stack[stack.length - 1];
        ps = M.nodes[top[0]].outs;
        if (top[1] < ps.length) {
          q = ps[top[1]++];
          if (q.back) { continue; }                                  // a read-back the data names itself: it is the link drawn backwards, whatever order the walk takes
          if (state[q.t] === 0) { state[q.t] = 1; stack.push([q.t, 0]); }
          else if (state[q.t] === 1) { q.rev = true; }
        } else { state[top[0]] = 2; stack.pop(); }
      }
    }
    for (i = 0; i < pairs.length; i++) {                              // {back: true} on every job of a link: the root being read back by a step that feeds it
      p = pairs[i]; p.back = p.jobs.length > 0;
      for (j = 0; j < p.jobs.length; j++) { if (!(p.jobs[j].raw && p.jobs[j].raw.back === true)) { p.back = false; break; } }
      if (p.back) { p.rev = true; }
    }
    for (i = 0; i < n; i++) { if (state[i] === 0 && M.nodes[i].ins.length === 0) { walk(i); } }
    for (i = 0; i < n; i++) { if (state[i] === 0) { walk(i); } }
    for (i = 0; i < pairs.length; i++) {
      p = pairs[i];
      p.a = p.rev ? p.t : p.s;
      p.b = p.rev ? p.s : p.t;
      effOut[p.a].push(p);
      effIn[p.b].push(p);
    }

    // 2. longest path: an object sits one layer to the right of the furthest thing that feeds it
    var deg = new Array(n), topo = [], head = 0;
    for (i = 0; i < n; i++) { deg[i] = effIn[i].length; if (deg[i] === 0) { topo.push(i); } }
    while (head < topo.length) {
      v = topo[head++];
      for (i = 0; i < effOut[v].length; i++) {
        b = effOut[v][i].b;
        if (L[v] + 1 > L[b]) { L[b] = L[v] + 1; }
        if (--deg[b] === 0) { topo.push(b); }
      }
    }
    // 3. shorten: pull an object right, next to what it feeds, when that makes its links shorter overall
    for (j = topo.length - 1; j >= 0; j--) {
      v = topo[j];
      if (effOut[v].length > effIn[v].length) {
        a = Infinity;
        for (i = 0; i < effOut[v].length; i++) { a = Math.min(a, L[effOut[v][i].b]); }
        if (a - 1 > L[v]) { L[v] = a - 1; }
      }
    }
    // 4. objects with no links take the level they were given, measured from the root object
    var rootLayer = 0, minL = 0;
    for (i = 0; i < n; i++) { if (M.nodes[i].isRoot) { rootLayer = L[i]; break; } }
    for (i = 0; i < n; i++) {
      if (!effIn[i].length && !effOut[i].length && M.nodes[i].level !== null) { L[i] = rootLayer + Math.round(M.nodes[i].level); }
      if (L[i] < minL) { minL = L[i]; }
    }
    for (i = 0; i < n; i++) { L[i] -= minL; M.nodes[i].layer = L[i]; }

    // 5. a link that crosses several layers gets a waypoint in each, so it is routed between the cards instead of through them
    var items = [], layers = [], it, prev, l, chain, budget = 30000;
    function item(layer, real) {
      it = { layer: layer, real: real, up: [], down: [], pos: 0, y: 0, hh: real >= 0 ? H : 6, bc: 0, seen: false };
      items.push(it);
      while (layers.length <= layer) { layers.push([]); }
      return it;
    }
    for (i = 0; i < n; i++) { item(L[i], i); }
    for (i = 0; i < pairs.length; i++) {
      p = pairs[i];
      prev = items[p.a];
      chain = [prev];
      if (L[p.b] - L[p.a] - 1 <= budget) {
        for (l = L[p.a] + 1; l < L[p.b]; l++) {
          it = item(l, -1);
          prev.down.push(it); it.up.push(prev);
          chain.push(it);
          prev = it;
          budget--;
        }
      }
      it = items[p.b];
      prev.down.push(it); it.up.push(prev);
      chain.push(it);
      p.chain = chain;
    }
    // first order: a depth-first walk keeps each chain of objects together
    var stack, kids;
    for (i = 0; i < items.length; i++) {
      if (items[i].seen) { continue; }
      stack = [items[i]];
      items[i].seen = true;
      while (stack.length) {
        it = stack.pop();
        it.pos = layers[it.layer].length;
        layers[it.layer].push(it);
        kids = it.down;
        for (j = kids.length - 1; j >= 0; j--) { if (!kids[j].seen) { kids[j].seen = true; stack.push(kids[j]); } }
      }
    }
    // 6. fewer crossings: sort each layer by the average position of its neighbours, sweeping right then left
    function byBc(x, y) { return x.bc - y.bc || x.pos - y.pos; }
    function sweep(down) {
      var li, k, m, row, nb, sum;
      for (li = down ? 1 : layers.length - 2; down ? li < layers.length : li >= 0; li += down ? 1 : -1) {
        row = layers[li];
        for (k = 0; k < row.length; k++) {
          nb = down ? row[k].up : row[k].down;
          if (nb.length) { sum = 0; for (m = 0; m < nb.length; m++) { sum += nb[m].pos; } row[k].bc = sum / nb.length; }
          else { row[k].bc = row[k].pos; }
        }
        row.sort(byBc);
        for (k = 0; k < row.length; k++) { row[k].pos = k; }
      }
    }
    var rounds = items.length > 3000 ? 4 : 10;
    for (i = 0; i < rounds; i++) { sweep(true); sweep(false); }
    sweep(true);

    // 7. heights: every object moves toward its neighbours while the order and the gaps in its layer are kept
    function gap(x, y) { return (x.hh + y.hh) / 2 + (x.real < 0 && y.real < 0 ? 9 : (x.real < 0 || y.real < 0 ? 15 : GAP_Y)); }
    function settle(row, want) {
      var c = [0], blocks = [], k, m, blk, last;
      for (k = 1; k < row.length; k++) { c.push(c[k - 1] + gap(row[k - 1], row[k])); }
      for (k = 0; k < row.length; k++) {
        blk = { sum: want[k] - c[k], cnt: 1, start: k };
        while (blocks.length) {
          last = blocks[blocks.length - 1];
          if (last.sum / last.cnt <= blk.sum / blk.cnt) { break; }
          blocks.pop();
          blk.sum += last.sum; blk.cnt += last.cnt; blk.start = last.start;
        }
        blocks.push(blk);
      }
      for (k = 0; k < blocks.length; k++) {
        blk = blocks[k];
        for (m = blk.start; m < blk.start + blk.cnt; m++) { row[m].y = blk.sum / blk.cnt + c[m]; }
      }
    }
    function relax(li, mode) {
      var row = layers[li], want = [], k, m, nb, sum;
      for (k = 0; k < row.length; k++) {
        nb = mode === 0 ? row[k].up : (mode === 1 ? row[k].down : row[k].up.concat(row[k].down));
        if (!nb.length) { nb = row[k].up.length ? row[k].up : row[k].down; }
        if (nb.length) { sum = 0; for (m = 0; m < nb.length; m++) { sum += nb[m].y; } want.push(sum / nb.length); }
        else { want.push(row[k].y); }
      }
      settle(row, want);
    }
    for (l = 0; l < layers.length; l++) {
      var first = [];
      for (i = 0; i < layers[l].length; i++) { first.push(0); }
      settle(layers[l], first);
      var mid = layers[l].length ? (layers[l][0].y + layers[l][layers[l].length - 1].y) / 2 : 0;
      for (i = 0; i < layers[l].length; i++) { layers[l][i].y -= mid; }
    }
    rounds = items.length > 3000 ? 6 : 12;
    for (i = 0; i < rounds; i++) {
      for (l = 1; l < layers.length; l++) { relax(l, 0); }
      for (l = layers.length - 2; l >= 0; l--) { relax(l, 1); }
      for (l = 0; l < layers.length; l++) { relax(l, 2); }
    }

    // 8. coordinates and link paths
    var minY = Infinity, maxY = -Infinity, step = W + GAP_X;
    for (i = 0; i < items.length; i++) {
      if (items[i].y - items[i].hh / 2 < minY) { minY = items[i].y - items[i].hh / 2; }
      if (items[i].y + items[i].hh / 2 > maxY) { maxY = items[i].y + items[i].hh / 2; }
    }
    if (!items.length) { minY = 0; maxY = 0; }
    for (i = 0; i < n; i++) { M.nodes[i].x = L[i] * step; M.nodes[i].y = items[i].y - minY - H / 2; }
    for (i = 0; i < pairs.length; i++) {
      p = pairs[i];
      var pts = [], off = p.rev ? 13 : 0, c = p.chain, q, d, mx;
      pts.push([c[0].layer * step + W, c[0].y - minY + off]);
      for (j = 1; j < c.length; j++) {
        pts.push([c[j].layer * step, c[j].y - minY + (j === c.length - 1 ? off : 0)]);
        if (j < c.length - 1) { pts.push([c[j].layer * step + W, c[j].y - minY]); }
      }
      if (p.rev) { pts.reverse(); }
      // every pair is written x,y: a long run of digits and spaces in a stored SVG is taken for a card number by the credential scan and blanked
      d = 'M' + r1(pts[0][0]) + ',' + r1(pts[0][1]);
      for (j = 1; j < pts.length; j++) {
        q = pts[j];
        if (j % 2 === 1) {
          mx = r1((pts[j - 1][0] + q[0]) / 2);
          d += 'C' + mx + ',' + r1(pts[j - 1][1]) + ' ' + mx + ',' + r1(q[1]) + ' ' + r1(q[0]) + ',' + r1(q[1]);
        } else { d += 'L' + r1(q[0]) + ',' + r1(q[1]); }
      }
      p.d = d;
      q = pts[pts.length - 1];
      var sgn = p.rev ? -1 : 1;
      p.arrow = 'M' + r1(q[0] - 1.5 * sgn) + ',' + r1(q[1]) + 'l' + (-8 * sgn) + ',-4.5v9z';
      p.mid = pts[pts.length >> 1];
    }
    M.bounds = { x: 0, y: 0, w: Math.max(W, (layers.length ? layers.length - 1 : 0) * step + W), h: Math.max(H, maxY - minY) };
    M.layerCount = layers.length;
  }

  /* ------------------------------------------------------------------ drawing */
  /* '+12' on the edge of a card: that many direct neighbours on that side are in the lineage and not drawn. Selecting it draws them. */
  function morePill(n, dir) {
    var c = dir === 'up' ? n.hidUp : n.hidDown, t = '+' + c, w = Math.max(30, measure(t, '700 11px ' + FONT) + 16), x = dir === 'up' ? -w + 8 : W - 8;
    return sv('g', { 'class': 'lv-more', 'data-more': dir, transform: 'translate(' + r1(x) + ',' + (H - 12) + ')' }, [
      sv('title', { text: c + ' more ' + (dir === 'up' ? 'upstream' : 'downstream') + ' of ' + n.name + ' not drawn. Select to draw them.' }),
      sv('rect', { x: 0, y: 0, width: w, height: 20, rx: 10 }), sv('text', { x: w / 2, y: 14, 'text-anchor': 'middle', text: t })]);
  }

  function drawGraph() {
    var M = S.model, i, p, n, g, kids, schema, order;
    var links = sv('g', { 'class': 'lv-links' }), nodes = sv('g', { 'class': 'lv-nodes' });
    for (i = 0; i < M.pairs.length; i++) {
      p = M.pairs[i];
      g = sv('g', { 'class': 'lv-link lv-o-' + p.okey + ' lv-s-' + p.side, 'data-link': i, 'data-s': M.nodes[p.s].id, 'data-t': M.nodes[p.t].id }, [
        sv('path', { 'class': 'lv-glow', d: p.d }), sv('path', { 'class': 'lv-base', d: p.d }),
        sv('path', { 'class': 'lv-flow', d: p.d, style: 'animation-delay:-' + ((i * 37) % 150) / 100 + 's' }), sv('path', { 'class': 'lv-arrow', d: p.arrow })
      ]);
      p.el = g;
      links.appendChild(g);
    }
    order = M.nodes.slice().sort(function (x, y) { return x.layer - y.layer || x.y - y.y; });
    for (i = 0; i < order.length; i++) {
      n = order[i];
      schema = n.schema || (n.kind === 'external' ? 'EXTERNAL' : '');
      kids = [
        sv('title', { text: (n.schema ? n.schema + '.' : '') + n.name + ' (' + n.up + ' upstream, ' + n.down + ' downstream)' }),
        sv('rect', { 'class': 'lv-halo', x: -3, y: -3, width: W + 6, height: H + 6, rx: 23 }),
        sv('rect', { 'class': 'lv-drop', x: 3, y: 7, width: W - 6, height: H - 4, rx: 20 }),
        sv('rect', { 'class': 'lv-card', x: 0, y: 0, width: W, height: H, rx: 20 }),
        sv('rect', { 'class': 'lv-bevel', x: 2.2, y: 2.2, width: W - 4.4, height: H - 4.4, rx: 18 }),
        sv('rect', { 'class': 'lv-stripe', x: 5, y: 14, width: 5, height: H - 28, rx: 2.5 }),
        sv('rect', { 'class': 'lv-focus', x: -6, y: -6, width: W + 12, height: H + 12, rx: 25 }),
        schema ? sv('text', { 'class': 'lv-n-schema', x: 16, y: 22, text: clip(schema, '650 11px ' + FONT, (W - 32 - (n.isRoot ? 60 : 0)) / 1.12) }) : null,
        sv('text', { 'class': 'lv-n-name', x: 16, y: 43, text: clip(n.name, '650 14px ' + FONT, W - 30) }),
        sv('text', { 'class': 'lv-n-badge', x: 16, y: 62, text: n.badge }),
        n.ins.length ? sv('circle', { 'class': 'lv-port', cx: 0, cy: H / 2, r: 3.8 }) : null,
        n.outs.length ? sv('circle', { 'class': 'lv-port', cx: W, cy: H / 2, r: 3.8 }) : null,
        n.isRoot ? sv('rect', { 'class': 'lv-root-tag', x: W - 66, y: -10, width: 54, height: 20, rx: 10 }) : null,
        n.isRoot ? sv('text', { 'class': 'lv-root-txt', x: W - 39, y: 4, 'text-anchor': 'middle', text: 'ROOT' }) : null,
        n.hidUp ? morePill(n, 'up') : null,
        n.hidDown ? morePill(n, 'down') : null
      ];
      g = sv('g', {
        'class': 'lv-node lv-r-' + n.role + (n.isRoot ? ' is-root' : '') + (n.kind === 'external' ? ' is-ext' : '') + (n.members ? ' is-group' : ''), 'data-id': n.id, 'data-node': n.idx, tabindex: 0, role: 'button',
        transform: 'translate(' + r1(n.x) + ',' + r1(n.y) + ')',
        'aria-label': (n.isRoot ? 'Root object ' : 'Object ') + (n.schema ? n.schema + '.' : '') + n.name + ', ' + n.up + ' upstream, ' + n.down + ' downstream'
      }, kids);
      n.el = g;
      nodes.appendChild(g);
    }
    S.viewport.appendChild(links);
    S.viewport.appendChild(nodes);
  }

  function setView(v) {
    if (S.big && S.ready) {                                          // a large graph drops its dotted strokes while it moves: they are the slow part to paint
      S.svg.classList.add('is-moving');
      window.clearTimeout(S.still);
      S.still = window.setTimeout(function () { S.svg.classList.remove('is-moving'); }, 180);
    }
    S.view = v;
    S.viewport.setAttribute('transform', 'translate(' + r1(v.x) + ',' + r1(v.y) + ') scale(' + Math.round(v.k * 10000) / 10000 + ')');
    updateMinimap();
  }

  /* ------------------------------------------------------------------ mini-map: the whole graph small, with a frame around the part in view */
  function buildMinimap() {
    var M = S.model, b = M.bounds, pad = Math.max(b.w, b.h) * 0.04 + 4, kids = [], i, n;
    if (M.nodes.length < 6) { return null; }                         // a graph this small is all in view anyway
    S.mmBox = { x: b.x - pad, y: b.y - pad, w: b.w + pad * 2, h: b.h + pad * 2 };
    for (i = 0; i < M.nodes.length; i++) {
      n = M.nodes[i];
      kids.push(sv('rect', { 'class': 'lv-mm-node lv-mm-' + n.role, x: r1(n.x), y: r1(n.y), width: W, height: H, rx: 14 }));
    }
    S.mmView = sv('rect', { 'class': 'lv-mm-view', x: 0, y: 0, width: 0, height: 0 });
    kids.push(S.mmView);
    S.mmSvg = sv('svg', { viewBox: r1(S.mmBox.x) + ' ' + r1(S.mmBox.y) + ' ' + r1(S.mmBox.w) + ' ' + r1(S.mmBox.h), preserveAspectRatio: 'xMidYMid meet', focusable: 'false' }, kids);
    var box = h('div', { 'class': 'lv-minimap', id: 'lv-minimap', 'aria-hidden': 'true' }, [S.mmSvg]), held = null;
    function go(ev) {
      var r = S.mmSvg.getBoundingClientRect(), vb = S.mmBox, s = Math.min(r.width / vb.w, r.height / vb.h), z = stageSize(), k = S.view.k;
      if (!(s > 0)) { return; }
      var gx = vb.x + (ev.clientX - r.left - (r.width - vb.w * s) / 2) / s, gy = vb.y + (ev.clientY - r.top - (r.height - vb.h * s) / 2) / s;
      if (S.tween) { window.cancelAnimationFrame(S.tween); S.tween = 0; }
      S.moved = true;
      setView({ k: k, x: z.w / 2 - gx * k, y: z.h / 2 - gy * k });
    }
    box.addEventListener('pointerdown', function (ev) {
      if (ev.button > 0) { return; }
      ev.preventDefault();
      held = ev.pointerId;
      try { box.setPointerCapture(ev.pointerId); } catch (e) { /* not capturable */ }
      go(ev);
    });
    box.addEventListener('pointermove', function (ev) { if (held === ev.pointerId) { go(ev); } });
    function drop(ev) { if (held === ev.pointerId) { held = null; } }
    box.addEventListener('pointerup', drop);
    box.addEventListener('pointercancel', drop);
    return box;
  }
  function updateMinimap() {
    if (!S.mm || !S.stage) { return; }
    var z = stageSize(), v = S.view, small = z.w < 520 || z.h < 300;  // no room beside the legend: the map would cover the graph it describes
    if (small !== S.mm.hasAttribute('hidden')) { if (small) { S.mm.setAttribute('hidden', ''); } else { S.mm.removeAttribute('hidden'); } }
    S.mmView.setAttribute('x', r1(-v.x / v.k));
    S.mmView.setAttribute('y', r1(-v.y / v.k));
    S.mmView.setAttribute('width', r1(z.w / v.k));
    S.mmView.setAttribute('height', r1(z.h / v.k));
  }
  function minimapShown() {
    try { return !!S.mm && window.getComputedStyle(S.mm).display !== 'none'; } catch (e) { return false; }
  }
  function glide(to) {
    if (S.tween) { window.cancelAnimationFrame(S.tween); S.tween = 0; }
    if (!S.motion || !window.requestAnimationFrame || !window.performance) { setView(to); return; }
    var from = S.view, t0 = window.performance.now();
    function frame(now) {
      var t = Math.min(1, (now - t0) / 280), e = 1 - Math.pow(1 - t, 3);
      setView({ x: from.x + (to.x - from.x) * e, y: from.y + (to.y - from.y) * e, k: from.k + (to.k - from.k) * e });
      S.tween = t < 1 ? window.requestAnimationFrame(frame) : 0;
    }
    S.tween = window.requestAnimationFrame(frame);
  }
  function stageSize() {
    var r = S.stage.getBoundingClientRect();
    return { w: Math.max(r.width, 50), h: Math.max(r.height, 50) };
  }
  function fitView() {
    var b = S.model.bounds, z = stageSize(), top = 56, side = 30, bottom = 26;
    if (z.h > 460 && S.legend) { bottom = S.legend.getBoundingClientRect().height + 30; }
    if (z.h > 460 && minimapShown()) { bottom = Math.max(bottom, S.mm.getBoundingClientRect().height + 30); }
    var k = Math.min((z.w - side * 2) / b.w, (z.h - top - bottom) / b.h, 1.6);
    k = Math.max(k, 0.04);
    return { k: k, x: (z.w - b.w * k) / 2, y: top + (z.h - top - bottom - b.h * k) / 2 };
  }
  function fit(animated) { var v = fitView(); if (animated) { glide(v); } else { setView(v); } S.moved = false; }
  function zoomAt(factor, cx, cy, animated) {
    var v = S.view, k = Math.min(3, Math.max(0.04, v.k * factor)), z;
    if (cx === undefined) { z = stageSize(); cx = z.w / 2; cy = z.h / 2; }
    var to = { k: k, x: cx - (cx - v.x) * (k / v.k), y: cy - (cy - v.y) * (k / v.k) };
    S.moved = true;
    if (animated) { glide(to); } else { setView(to); }
  }
  function centreOn(x, y, minK) {
    var z = stageSize(), k = Math.max(S.view.k, minK || 0);
    S.moved = true;
    glide({ k: k, x: z.w / 2 - x * k, y: z.h / 2 - y * k });
  }

  /* ------------------------------------------------------------------ selection */
  function applySelection() {
    var M = S.model, sel = S.sel, i, n, p, on, up, down, activeN = {}, activeP = {}, pickedN = -1, pickedP = -1;
    if (sel && sel.type === 'node') {
      pickedN = sel.idx;
      up = reach(M, sel.idx, -1).set;
      down = reach(M, sel.idx, 1).set;
      activeN[sel.idx] = true;
      for (i = 0; i < M.nodes.length; i++) { if (up[i] || down[i]) { activeN[i] = true; } }
      for (i = 0; i < M.pairs.length; i++) {
        p = M.pairs[i];
        if ((up[p.s] && (up[p.t] || p.t === sel.idx)) || (down[p.t] && (down[p.s] || p.s === sel.idx))) { activeP[i] = true; }
      }
    } else if (sel && sel.type === 'link') {
      pickedP = sel.idx;
      activeP[sel.idx] = true;
      activeN[M.pairs[sel.idx].s] = true;
      activeN[M.pairs[sel.idx].t] = true;
    }
    if (!S.big && S.ready) {                                         // the change of emphasis eases in; nothing else on the page is animated by it
      S.svg.classList.add('lv-ease');
      window.clearTimeout(S.easing);
      S.easing = window.setTimeout(function () { S.svg.classList.remove('lv-ease'); }, 420);
    }
    var lit = 0;
    for (i = 0; i < M.pairs.length; i++) { if (activeP[i]) { lit++; } }
    S.svg.classList.toggle('lv-heavy', lit > 160);                   // too many moving links at once would stutter: they get arrows instead
    S.svg.classList.toggle('lv-has-sel', !!sel);
    for (i = 0; i < M.nodes.length; i++) {
      n = M.nodes[i];
      on = !!activeN[i];
      n.el.classList.toggle('is-active', on);
      n.el.classList.toggle('is-dim', !!sel && !on);
      n.el.classList.toggle('is-picked', i === pickedN);
      n.el.setAttribute('aria-pressed', i === pickedN ? 'true' : 'false');
    }
    for (i = 0; i < M.pairs.length; i++) {
      p = M.pairs[i];
      p.el.classList.toggle('is-active', !!activeP[i]);
      p.el.classList.toggle('is-picked', i === pickedP);
    }
    if (pickedP >= 0) { M.pairs[pickedP].el.parentNode.appendChild(M.pairs[pickedP].el); }
  }
  function select(sel, opts) {
    S.sel = sel;
    if (!(opts && opts.hist === false)) { remember(sel); }
    syncNav();
    applySelection();
    renderDetails();
    if (sel && !S.panelClosedByUser) { showPanel(true); }
    if (sel && opts && opts.centre) {
      var n, p;
      if (sel.type === 'node') { n = S.model.nodes[sel.idx]; centreOn(n.x + W / 2, n.y + H / 2, opts.minK || 0); }
      else { p = S.model.pairs[sel.idx]; centreOn(p.mid[0], p.mid[1], 0); }
    }
    if (sel && opts && opts.focus && sel.type === 'node') { try { S.model.nodes[sel.idx].el.focus({ preventScroll: true }); } catch (e) { /* older browsers */ } }
  }
  function selectId(id, opts) {
    var n = own(S.model.byId, str(id)) ? S.model.byId[str(id)] : null;
    if (!n) { return false; }
    select({ type: 'node', idx: n.idx }, opts || { centre: true });
    return true;
  }

  /* ------------------------------------------------------------------ details panel */
  function slug(v, max) { return str(v).toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_+|_+$/g, '').slice(0, max || 60); }
  function selName() {
    var s = S.sel, p;
    if (!s) { return ''; }
    if (s.type === 'node') { return S.model.nodes[s.idx].name; }
    p = S.model.pairs[s.idx];
    return S.model.nodes[p.s].name + ' to ' + S.model.nodes[p.t].name;
  }
  function numBtn(text, label, onClick) { return h('button', { type: 'button', 'class': 'lv-num', text: text, 'aria-label': label, title: label, on: { click: onClick } }); }
  function mini(text, label, onClick) { return h('button', { type: 'button', 'class': 'lv-mini', text: text, 'aria-label': label, on: { click: onClick } }); }
  /* One section of the details: a heading row (title, count, Enlarge, Download) and its content.
     make() builds the content afresh each time, so the same section can be shown in the panel and, enlarged, in the dialog. */
  function section(title, make, o) {
    o = o || {};
    var spec = { title: title, count: o.count || 0, ctx: selName(), make: make, file: o.file || null };
    function open(ev) { openZoom(spec, ev.currentTarget); }
    return h('section', { 'class': 'lv-sec' }, [
      h('h3', null, [title, spec.count ? ' ' : null, spec.count ? numBtn('(' + spec.count + ')', spec.count + ' in ' + title + ', enlarge this section', open) : null]),
      h('div', { 'class': 'lv-sec-tools' }, [
        mini('Enlarge', 'Enlarge ' + title, open),
        spec.file ? mini('Download', 'Download ' + title + ' as a file', function () { saveFile(spec.file()); }) : null])
    ].concat(make()));
  }
  function chip(okey, label) { return h('span', { 'class': 'lv-chip lv-c-' + okey, text: label }); }
  function jump(idx) {
    var n = S.model.nodes[idx];
    return h('button', { type: 'button', 'class': 'lv-jump', text: (n.schema ? n.schema + '.' : '') + n.name, title: 'Show ' + n.name,
      on: { click: function () { var z = !!S.zoom; closeZoom(false); select({ type: 'node', idx: idx }, { centre: true, focus: z }); } } });
  }

  /* ------------------------------------------------------------------ lists behind the numbers */
  var SIDES = { up: ['Upstream', 'upstream', 0], root: ['Root', 'root', 1], down: ['Downstream', 'downstream', 2], none: ['On neither side', 'neither', 3] };
  function byName(a, b) { var x = S.model.nodes[a.idx].name, y = S.model.nodes[b.idx].name; return x < y ? -1 : (x > y ? 1 : 0); }
  /* the whole chain on one side of an object, with how many steps away each object is (the same set reach() gives) */
  function chainEntries(start, dir) {
    var M = S.model, seen = {}, d = {}, q = [start], head = 0, out = [], v, ps, i, w;
    d[start] = 0;
    while (head < q.length) {
      v = q[head++];
      ps = dir > 0 ? M.nodes[v].outs : M.nodes[v].ins;
      for (i = 0; i < ps.length; i++) {
        w = dir > 0 ? ps[i].t : ps[i].s;
        if (w !== start && !seen[w]) { seen[w] = true; d[w] = d[v] + 1; q.push(w); out.push({ idx: w, level: d[w], label: 'Level ' + d[w] }); }
      }
    }
    return out.sort(function (a, b) { return a.level - b.level || byName(a, b); });
  }
  /* every object (or one side of the root), in the order data flows: upstream, root, downstream, then the rest; by level within a side */
  function allEntries(side) {
    var M = S.model, out = [], i, n, lv;
    for (i = 0; i < M.nodes.length; i++) {
      n = M.nodes[i];
      if (side && n.side !== side) { continue; }
      lv = n.level === null ? '' : Math.abs(n.level);
      out.push({ idx: i, level: lv, label: SIDES[n.side][0] + (lv && n.side !== 'root' ? ' · Level ' + lv : ''), key: SIDES[n.side][2] * 1e6 + (n.level === null ? 5e5 : n.level) });
    }
    return out.sort(function (a, b) { return a.key - b.key || byName(a, b); });
  }
  function objectList(entries) {
    var out = [], ul = null, cur = null, i, e, n;
    for (i = 0; i < entries.length; i++) {
      e = entries[i]; n = S.model.nodes[e.idx];
      if (!ul || e.label !== cur) {
        cur = e.label;
        ul = h('ul', { 'class': 'lv-olist' });
        out.push(h('div', { 'class': 'lv-ogroup' }, [cur ? h('h3', { text: cur }) : null, ul]));
      }
      ul.appendChild(h('li', { 'data-q': ((n.schema ? n.schema + '.' : '') + n.name).toLowerCase(), 'data-id': n.id }, [jump(e.idx), h('span', { text: n.badge })]));
    }
    return out;
  }
  function linkList() {
    var M = S.model, ul = h('ul', { 'class': 'lv-olist' }), i;
    function row(p) {
      var a = M.nodes[p.s], b = M.nodes[p.t];
      return h('li', { 'data-q': (a.name + ' ' + b.name).toLowerCase(), 'data-s': a.id, 'data-t': b.id }, [
        h('button', { type: 'button', 'class': 'lv-jump', text: a.name + ' feeds ' + b.name, title: 'Show this link',
          on: { click: function () { closeZoom(false); select({ type: 'link', idx: p.idx }, { centre: true }); } } }),
        h('span', { text: plural(p.jobs.length, 'job', 'jobs') })]);
    }
    for (i = 0; i < M.pairs.length; i++) { ul.appendChild(row(M.pairs[i])); }
    return [h('div', { 'class': 'lv-ogroup' }, [ul])];
  }
  function listSpec(title, entries, obj, sec) {
    return { title: title, count: entries.length, ctx: '', filter: true, noun: ['object', 'objects'],
      make: function () { return objectList(entries); },
      file: function () { return fileOf(obj, sec, 'csv', objectsCsv(entries)); } };
  }
  function allSpec() { return listSpec('All objects', allEntries(), '', 'objects'); }
  function linksSpec() {
    return { title: 'All links', count: S.model.pairs.length, ctx: '', filter: true, noun: ['link', 'links'], make: linkList,
      file: function () { return fileOf('', 'links', 'csv', jobsCsv(S.model.edges)); } };
  }
  /* a number with its label; when it counts something, it is a button that opens the list it counts */
  function statTile(count, label, specFn) {
    var kids = [h('b', { text: count }), h('span', { text: label })];
    if (!count) { return h('div', { 'class': 'lv-stat' }, kids); }
    return h('button', { type: 'button', 'class': 'lv-stat', 'aria-label': count + ' ' + label + ', open the list', title: 'Open the list of these objects',
      on: { click: function (ev) { openZoom(specFn(), ev.currentTarget); } } }, kids);
  }

  /* ------------------------------------------------------------------ the enlarged view: one dialog for any section and any list */
  function closeZoom(refocus) {
    var Z = S && S.zoom;
    if (!Z) { return; }
    S.zoom = null;
    S.root.inert = false;
    S.root.removeAttribute('aria-hidden');
    if (Z.back.parentNode) { Z.back.parentNode.removeChild(Z.back); }
    if (refocus) { try { if (Z.opener && document.documentElement.contains(Z.opener)) { Z.opener.focus(); } } catch (e) { /* the opener is gone */ } }
  }
  function filterZoom(Z) {
    var q = str(Z.input.value).toLowerCase().replace(/^\s+|\s+$/g, ''), items = Z.dialog.querySelectorAll('li[data-q]'), groups = Z.dialog.querySelectorAll('.lv-ogroup'), shown = 0, i, hit;
    for (i = 0; i < items.length; i++) {
      hit = !q || items[i].getAttribute('data-q').indexOf(q) >= 0;
      if (hit) { shown++; items[i].removeAttribute('hidden'); } else { items[i].setAttribute('hidden', ''); }
    }
    for (i = 0; i < groups.length; i++) {
      if (groups[i].querySelector('li[data-q]:not([hidden])')) { groups[i].removeAttribute('hidden'); } else { groups[i].setAttribute('hidden', ''); }
    }
    Z.count.textContent = q ? shown + ' of ' + items.length : plural(items.length, Z.spec.noun[0], Z.spec.noun[1]);
    if (shown) { Z.none.setAttribute('hidden', ''); } else { Z.none.removeAttribute('hidden'); }
  }
  function openZoom(spec, opener) {
    var keep = S.zoom ? S.zoom.opener : null;
    closeZoom(false);
    var Z = { spec: spec, opener: keep || opener || document.activeElement }, kids = spec.make(), i;
    var body = h('div', { 'class': 'lv-zoom-body', id: 'lv-zoom-body', tabindex: 0, role: 'group', 'aria-label': spec.title });
    for (i = 0; i < kids.length; i++) { if (kids[i]) { body.appendChild(kids[i]); } }
    if (spec.filter) {
      Z.input = h('input', { type: 'search', 'class': 'lv-zoom-filter', id: 'lv-zoom-filter', placeholder: 'Filter this list', 'aria-label': 'Filter this list', autocomplete: 'off', spellcheck: 'false',
        on: { input: function () { filterZoom(Z); } } });
      Z.count = h('span', { 'class': 'lv-zoom-count', id: 'lv-zoom-count', role: 'status', text: plural(spec.count, spec.noun[0], spec.noun[1]) });
      Z.none = h('p', { 'class': 'lv-plain', hidden: true, text: 'Nothing in this list has that name.' });
      body.appendChild(Z.none);
      if (!spec.count) { Z.none.removeAttribute('hidden'); Z.none.textContent = 'This list is empty.'; }
    }
    Z.close = h('button', { type: 'button', 'class': 'lv-btn', id: 'lv-zoom-close', text: 'Close', 'aria-label': 'Close the enlarged view', title: 'Close (Escape)', on: { click: function () { closeZoom(true); } } });
    Z.dialog = h('div', { 'class': 'lv-zoom', id: 'lv-zoom', role: 'dialog', 'aria-modal': 'true', 'aria-labelledby': 'lv-zoom-title', tabindex: -1 }, [
      h('div', { 'class': 'lv-zoom-bar' }, [
        h('h2', { id: 'lv-zoom-title', text: spec.title + (spec.count ? ' (' + spec.count + ')' : '') + (spec.ctx ? ' · ' + spec.ctx : '') }),
        Z.input, Z.count,
        spec.file ? h('button', { type: 'button', 'class': 'lv-btn', id: 'lv-zoom-download', text: 'Download', 'aria-label': 'Download ' + spec.title + ' as a file', on: { click: function () { saveFile(spec.file()); } } }) : null,
        Z.close]),
      body]);
    Z.back = h('div', { 'class': 'lv-zoom-back', on: {
      click: function (ev) { if (ev.target === Z.back) { closeZoom(true); } },
      keydown: function (ev) {                                       // Tab stays inside the dialog
        if (ev.key !== 'Tab') { return; }
        var all = Z.dialog.querySelectorAll('button:not([disabled]),input,[tabindex="0"]'), f = [], j, a = document.activeElement;
        for (j = 0; j < all.length; j++) { if (all[j].getClientRects().length) { f.push(all[j]); } }
        if (!f.length) { ev.preventDefault(); Z.dialog.focus(); return; }
        if (ev.shiftKey && (a === f[0] || !Z.dialog.contains(a) || a === Z.dialog)) { ev.preventDefault(); f[f.length - 1].focus(); }
        else if (!ev.shiftKey && (a === f[f.length - 1] || !Z.dialog.contains(a))) { ev.preventDefault(); f[0].focus(); }
      } } }, [Z.dialog]);
    document.body.appendChild(Z.back);
    S.root.inert = true;                                             // the page behind cannot be reached while the dialog is open
    S.root.setAttribute('aria-hidden', 'true');
    S.zoom = Z;
    (Z.input || Z.close).focus();
  }

  /* ------------------------------------------------------------------ the files a section downloads as */
  function fileOf(obj, sec, ext, text) {
    return { name: fileStem() + '_' + (obj === '' ? 'all' : (slug(obj) || 'object')) + '_' + slug(sec) + '.' + ext, type: ext === 'csv' ? 'text/csv;charset=utf-8' : 'text/plain;charset=utf-8', text: text };
  }
  function saveFile(f) { if (f) { save(new window.Blob([(/\.csv$/.test(f.name) ? '﻿' : '') + f.text], { type: f.type }), f.name); } }
  function csvCell(v) {
    v = str(v);
    if (/^[=+\-@\t\r]/.test(v)) { v = "'" + v; }                     // a spreadsheet must not run a cell as a formula
    return /[",\r\n]/.test(v) ? '"' + v.replace(/"/g, '""') + '"' : v;
  }
  function csvOut(cols, rows) {
    var lines = [cols.join(',')], i, j, r;
    for (i = 0; i < rows.length; i++) {
      r = [];
      for (j = 0; j < cols.length; j++) { r.push(csvCell(rows[i][j])); }
      lines.push(r.join(','));
    }
    return lines.join('\r\n') + '\r\n';
  }
  function jobsCsv(jobs) {
    var COLS = ['source', 'target', 'origin', 'folder', 'workflow', 'worklet', 'session', 'mapping', 'instance', 'how'], rows = [], i, j, r;
    for (i = 0; i < jobs.length; i++) {
      r = [];
      for (j = 0; j < COLS.length; j++) { r.push(jobs[i].raw[COLS[j]]); }
      rows.push(r);
    }
    return csvOut(COLS, rows);
  }
  function objectsCsv(entries) {
    var rows = [], i, n;
    for (i = 0; i < entries.length; i++) { n = S.model.nodes[entries[i].idx]; rows.push([n.name, n.schema, SIDES[n.side][1], entries[i].level, n.up, n.down]); }
    return csvOut(['name', 'schema', 'side', 'level', 'upstream_count', 'downstream_count'], rows);
  }
  function cleanLogic(n) {
    var out = [], i;
    for (i = 0; n.logic && i < n.logic.length; i++) { if (n.logic[i] && typeof n.logic[i] === 'object') { out.push(n.logic[i]); } }
    return out;
  }
  function logicSql(items) {
    var out = '', i, it;
    function one(v) { return str(v).replace(/[\r\n]+/g, ' '); }
    for (i = 0; i < items.length; i++) {
      it = items[i];
      out += '-- ' + (one(it.kind) || 'Logic') + ' | mapping ' + one(it.mapping) + ' | instance ' + one(it.instance) + ' | folder ' + one(it.folder) + '\n' + str(it.sql).replace(/\s+$/, '') + '\n\n';
    }
    return out;
  }
  function textFile(obj, title, lines) { return fileOf(obj, title, 'txt', title + '\n\n' + lines.join('\n') + '\n'); }
  function nodeFile(n, kind) {
    var rows = [], i, c, items;
    if (kind === 'columns') {
      if (!n.columns || !n.columns.length) { return null; }
      for (i = 0; i < n.columns.length; i++) {
        c = n.columns[i] || {};
        rows.push([c.name, c.type, c.nullable === true ? 'Yes' : (c.nullable === false ? 'No' : ''), c.comment, c.fed_by && typeof c.fed_by.join === 'function' ? c.fed_by.join(' | ') : str(c.fed_by)]);
      }
      return fileOf(n.name, 'columns', 'csv', csvOut(['name', 'type', 'nullable', 'definition', 'fed_by'], rows));
    }
    if (kind === 'loaded') { return fileOf(n.name, 'loaded by', 'csv', jobsCsv(n.inJobs)); }
    if (kind === 'read') { return fileOf(n.name, 'read by', 'csv', jobsCsv(n.outJobs)); }
    if (kind === 'logic') { items = cleanLogic(n); return items.length ? fileOf(n.name, 'load logic', 'sql', logicSql(items)) : null; }
    if (kind === 'upstream') { return fileOf(n.name, 'upstream', 'csv', objectsCsv(chainEntries(n.idx, -1))); }
    if (kind === 'downstream') { return fileOf(n.name, 'downstream', 'csv', objectsCsv(chainEntries(n.idx, 1))); }
    return null;
  }
  /* the file one section would download: for the selected object ('columns', 'loaded', 'read', 'logic', 'upstream', 'downstream') or for the whole lineage ('objects', 'links') */
  function sectionFile(kind) {
    if (kind === 'objects') { return fileOf('', 'objects', 'csv', objectsCsv(allEntries())); }
    if (kind === 'links') { return fileOf('', 'links', 'csv', jobsCsv(S.model.edges)); }
    return S.sel && S.sel.type === 'node' ? nodeFile(S.model.nodes[S.sel.idx], kind) : null;
  }

  /* ------------------------------------------------------------------ history: back, forward, home, reset */
  function sameSel(a, b) { return (!a && !b) || (!!a && !!b && a.type === b.type && a.idx === b.idx); }
  function remember(sel) {
    var H = S.hist;
    if (sameSel(H.list[H.i], sel)) { return; }
    H.list.length = H.i + 1;
    H.list.push(sel ? { type: sel.type, idx: sel.idx } : null);
    if (H.list.length > 50) { H.list.shift(); }
    H.i = H.list.length - 1;
  }
  function syncNav() {
    if (!S.btnBack) { return; }
    var H = S.hist, noBack = H.i <= 0, noFwd = H.i >= H.list.length - 1, a = document.activeElement;
    S.btnBack.disabled = noBack; S.btnBack.setAttribute('aria-disabled', noBack ? 'true' : 'false');
    S.btnFwd.disabled = noFwd; S.btnFwd.setAttribute('aria-disabled', noFwd ? 'true' : 'false');
    if (a === S.btnBack && noBack) { (noFwd ? S.btnHome : S.btnFwd).focus(); }       // a button that switched off must not swallow the focus
    else if (a === S.btnFwd && noFwd) { (noBack ? S.btnHome : S.btnBack).focus(); }
  }
  function go(step) {
    var H = S.hist, j = H.i + step;
    if (j < 0 || j >= H.list.length) { return false; }
    H.i = j;
    select(H.list[j], { centre: true, hist: false });
    return true;
  }
  function goHome() {
    var M = S.model, i;
    for (i = 0; i < M.nodes.length; i++) {
      if (M.nodes[i].isRoot) { select({ type: 'node', idx: i }, { centre: true, minK: 0.9 }); return true; }
    }
    fit(true);                                                       // a lineage without a root: the whole graph is home
    return false;
  }
  function resetAll() {
    closeZoom(false);
    S.input.value = '';
    showResults('');
    select(null);
    if (document.documentElement.getAttribute('data-embed') !== '1') { S.panelClosedByUser = false; showPanel(true); }
    if (S.tween) { window.cancelAnimationFrame(S.tween); S.tween = 0; }
    fit(false);
  }
  function originNote(label) {
    var m = S.model.meta, k = originKey(label), bits = [];
    if (k === 'inf') {
      if (m.repository) { bits.push('repository ' + m.repository); }
      if (m.source) { bits.push(str(m.source)); }
      return 'Read from the Informatica repository' + (bits.length ? ' (' + bits.join(', ') + ')' : '') + ': sources and targets of the mappings that sessions run.';
    }
    if (k === 'sql') {
      return 'Worked out from SQL and the database catalog' + (m.connection ? ' on connection ' + m.connection : '') + (m.env ? ' (' + m.env + ')' : '') + ': views, procedures and statements that read or write the object.';
    }
    if (k === 'sup') { return 'Supplied by a person for this lineage. It was not checked against a repository or a catalog.'; }
    return 'Reported by the source named above.';
  }
  function jobList(jobs, otherKey, word) {
    var FIELDS = [['folder', 'Folder'], ['workflow', 'Workflow'], ['worklet', 'Worklet'], ['session', 'Session'], ['mapping', 'Mapping'], ['instance', 'Instance'], ['how', 'How']];
    var items = [], i, j, e, dl, v;
    for (i = 0; i < jobs.length; i++) {
      e = jobs[i];
      dl = [];
      for (j = 0; j < FIELDS.length; j++) {
        v = str(e.raw[FIELDS[j][0]]);
        if (v) { dl.push(h('dt', { text: FIELDS[j][1] })); dl.push(h('dd', { text: v })); }
      }
      items.push(h('li', { 'class': 'lv-job' }, [
        h('div', { 'class': 'lv-job-top' }, [h('span', { 'class': 'lv-dir', text: word }), jump(e[otherKey]), chip(e.okey, e.origin)]),
        dl.length ? h('dl', null, dl) : h('p', { 'class': 'lv-plain', text: 'No job details were recorded for this link.' })
      ]));
    }
    return h('ul', { 'class': 'lv-jobs' }, items);
  }
  function columnTable(cols) {
    var rows = [], i, c, fed = false, cells, heads;
    for (i = 0; i < cols.length; i++) { if (cols[i] && cols[i].fed_by && cols[i].fed_by.length) { fed = true; break; } }
    for (i = 0; i < cols.length; i++) {
      c = cols[i] || {};
      cells = [h('td', { text: str(c.name) }), h('td', { text: str(c.type) }),
        h('td', { text: c.nullable === true ? 'Yes' : (c.nullable === false ? 'No' : '') }), h('td', { text: str(c.comment) })];
      rows.push(h('tr', fed && c.fed_by && c.fed_by.length ? { 'class': 'lv-hasfed' } : null, cells));
      if (fed && c.fed_by && c.fed_by.length) {
        rows.push(h('tr', { 'class': 'lv-fedrow' }, [h('td', { colspan: 4 }, [h('span', { 'class': 'lv-fedlabel', text: 'Fed by' }), h('span', { 'class': 'lv-fed', text: c.fed_by.join('\n') })])]));
      }
    }
    heads = [h('th', { scope: 'col', text: 'Name' }), h('th', { scope: 'col', text: 'Type' }), h('th', { scope: 'col', text: 'Nullable' }), h('th', { scope: 'col', text: 'Definition' })];

    return h('div', { 'class': 'lv-cols-wrap', tabindex: 0, role: 'group', 'aria-label': 'Columns' }, [h('table', { 'class': 'lv-cols' }, [
      h('thead', null, [h('tr', null, heads)]),
      h('tbody', null, rows)])]);
  }
  function copyText(text, done) {
    function byHand() {
      var ta = h('textarea', { style: 'position:fixed;left:-999px;top:0;opacity:0', 'aria-hidden': 'true', tabindex: -1, readonly: true }), ok = false;
      ta.value = text;
      document.body.appendChild(ta);
      ta.select();
      try { ok = document.execCommand('copy'); } catch (e) { ok = false; }
      document.body.removeChild(ta);
      done(ok);
    }
    try {
      if (window.navigator.clipboard && window.navigator.clipboard.writeText) { window.navigator.clipboard.writeText(text).then(function () { done(true); }, byHand); return; }
    } catch (e) { /* no clipboard on this page: copy by hand */ }
    byHand();
  }
  /* the SQL and expressions that load an object, as text: it is shown, never run and never read as markup */
  function logicList(items) {
    var out = [], i, it, head, pre, b;
    function copier(text) {
      var el = h('button', { type: 'button', 'class': 'lv-btn lv-copy', text: 'Copy', 'aria-label': 'Copy this text', on: { click: function () {
        copyText(text, function (ok) {
          el.textContent = ok ? 'Copied' : 'Not copied';
          window.clearTimeout(el.back);
          el.back = window.setTimeout(function () { el.textContent = 'Copy'; }, 1500);
        });
      } } });
      return el;
    }
    for (i = 0; i < items.length; i++) {
      it = items[i];
      head = [str(it.kind) || 'Logic'];
      if (str(it.mapping)) { head.push(str(it.mapping)); }
      if (str(it.instance)) { head.push(str(it.instance)); }
      pre = h('pre', { 'class': 'lv-code', tabindex: 0, role: 'group', 'aria-label': head.join(', '), text: str(it.sql) });
      b = copier(str(it.sql));
      out.push(h('li', { 'class': 'lv-logic-item' }, [
        h('div', { 'class': 'lv-logic-top' }, [
          h('p', { 'class': 'lv-logic-head' }, [h('b', { text: head[0] }), head.length > 1 ? ' \u00b7 ' + head.slice(1).join(' \u00b7 ') : null,
            str(it.folder) ? h('span', { 'class': 'lv-logic-folder', text: 'Folder ' + str(it.folder) }) : null]),
          b]),
        pre]));
    }
    return h('ul', { 'class': 'lv-logic' }, out);
  }
  function nodeDetails(n) {
    var out = [], i, further = [];
    if (n.members) { return groupDetails(n); }
    out.push(h('p', { 'class': 'lv-kicker' }, [n.kind === 'external' ? 'External object' : (n.kind.charAt(0).toUpperCase() + n.kind.slice(1)), n.isRoot ? chip('root', 'Root of this lineage') : null]));
    out.push(h('h2', { 'class': 'lv-name', id: 'lv-sel-name', text: n.name }));
    out.push(h('p', { 'class': 'lv-sub', text: n.schema ? 'Schema ' + n.schema : (n.kind === 'external' ? 'Outside the schemas that were read' : 'Schema not stated') }));
    if (n.comment) { out.push(h('p', { 'class': 'lv-comment', text: n.comment })); }
    out.push(h('div', { 'class': 'lv-stats' }, [
      statTile(n.up, 'upstream ' + (n.up === 1 ? 'object' : 'objects') + ', whole chain', function () { return listSpec('Upstream of ' + n.name, chainEntries(n.idx, -1), n.name, 'upstream'); }),
      statTile(n.down, 'downstream ' + (n.down === 1 ? 'object' : 'objects') + ', whole chain', function () { return listSpec('Downstream of ' + n.name, chainEntries(n.idx, 1), n.name, 'downstream'); })
    ]));
    if (F) { out.push(sliceActions(n)); }
    var came = [];
    for (i = 0; i < n.origins.length; i++) { came.push(str(n.origins[i]) + ': ' + originNote(n.origins[i])); }
    if (!came.length) { came.push(n.implied ? 'This object is only named by a link; nothing else is known about it.' : 'The origin of this object was not recorded.'); }
    out.push(section('Where this came from', function () {
      var kids = [], j;
      for (j = 0; j < n.origins.length; j++) { kids.push(h('p', null, [chip(originKey(n.origins[j]), str(n.origins[j])), ' ', originNote(n.origins[j])])); }
      if (!kids.length) { kids.push(h('p', { 'class': 'lv-plain', text: came[0] })); }
      return kids;
    }, { file: function () { return textFile(n.name, 'Where this came from', came); } }));
    var hasCols = !!(n.columns && n.columns.length);
    out.push(section('Columns', function () {
      return [hasCols ? columnTable(n.columns) : h('p', { 'class': 'lv-plain', text: n.columns ? 'This object has no columns in the catalog that was read.' : 'Column details were not collected for this object.' })];
    }, { count: hasCols ? n.columns.length : 0, file: hasCols ? function () { return nodeFile(n, 'columns'); } : null }));
    var logic = cleanLogic(n);
    if (logic.length) { out.push(fill(section('Load logic', function () { return [logicList(logic)]; }, { count: logic.length, file: function () { return nodeFile(n, 'logic'); } }), { id: 'lv-logic' })); }
    out.push(section('Loaded by', function () {
      return [n.inJobs.length ? jobList(n.inJobs, 's', 'from') : h('p', { 'class': 'lv-plain', text: 'Nothing in this lineage loads this object.' })];
    }, { count: n.inJobs.length, file: n.inJobs.length ? function () { return nodeFile(n, 'loaded'); } : null }));
    out.push(section('Read by', function () {
      return [n.outJobs.length ? jobList(n.outJobs, 't', 'into') : h('p', { 'class': 'lv-plain', text: 'Nothing in this lineage reads this object.' })];
    }, { count: n.outJobs.length, file: n.outJobs.length ? function () { return nodeFile(n, 'read'); } : null }));
    if (n.ext.upstream === true) { further.push('Upstream: more objects feed ' + n.name + ' than are drawn here. Ask for the lineage of ' + n.name + ' going upstream to see them.'); }
    if (n.ext.downstream === true) { further.push('Downstream: more objects read ' + n.name + ' than are drawn here. Ask for the lineage of ' + n.name + ' going downstream to see them.'); }
    if (further.length) {
      out.push(section('Go further', function () { return [h('div', { 'class': 'lv-further' }, further.map(function (t) { return h('p', { text: t }); }))]; },
        { file: function () { return textFile(n.name, 'Go further', further); } }));
    }
    return out;
  }
  function linkDetails(p) {
    var seen = {}, names = [], keys = [], i, obj = selName();
    for (i = 0; i < p.jobs.length; i++) { if (!seen[p.jobs[i].origin]) { seen[p.jobs[i].origin] = true; names.push(p.jobs[i].origin); keys.push(p.jobs[i].okey); } }
    return [
      h('p', { 'class': 'lv-kicker', text: 'Link' }),
      h('h2', { 'class': 'lv-name', id: 'lv-sel-name' }, [jump(p.s), ' feeds ', jump(p.t)]),
      h('p', { 'class': 'lv-sub', text: plural(p.jobs.length, 'job moves', 'jobs move') + ' data along this link.' }),
      section('Origin', function () {
        var chips = [], j;
        for (j = 0; j < names.length; j++) { chips.push(chip(keys[j], names[j])); chips.push(' '); }
        return [h('p', null, chips)];
      }, { file: function () { return textFile(obj, 'Origin', names); } }),
      section('Jobs', function () { return [jobList(p.jobs, 't', 'into')]; }, { count: p.jobs.length, file: function () { return fileOf(obj, 'jobs', 'csv', jobsCsv(p.jobs)); } })
    ];
  }
  function listSection(title, items) {
    var lines = [], i;
    for (i = 0; i < items.length; i++) { lines.push(str(items[i])); }
    return section(title, function () { return [h('ul', { 'class': 'lv-list' }, lines.map(function (t) { return h('li', { text: t }); }))]; },
      { file: function () { return textFile('', title, lines.map(function (t) { return '- ' + t; })); } });
  }
  function countButtons() {
    var M = S.model, a = plural(M.nodes.length, 'object', 'objects') + (F ? ' drawn' : ''), b = plural(M.pairs.length, 'link', 'links') + (F ? ' drawn' : '');
    return [M.nodes.length ? numBtn(a, a + ', open the list', function (ev) { openZoom(allSpec(), ev.currentTarget); }) : a, ', ',
      M.pairs.length ? numBtn(b, b + ', open the list', function (ev) { openZoom(linksSpec(), ev.currentTarget); }) : b];
  }
  function overview() {
    var M = S.model, m = M.meta, d = M.data, facts = [], lines = [], out = [], i, side = { up: 0, down: 0, root: 0, none: 0 };
    function fact(label, v) { if (str(v)) { facts.push([label, str(v)]); lines.push(label + ': ' + str(v)); } }
    for (i = 0; i < M.nodes.length; i++) { side[M.nodes[i].side]++; }
    out.push(h('p', { 'class': 'lv-kicker', text: 'About this lineage' }));
    out.push(h('h2', { 'class': 'lv-name' }, countButtons()));
    out.push(h('p', { 'class': 'lv-sub', text: 'Select an object to light up everything that feeds it and everything it feeds. Select a link to see the jobs behind it.' }));
    if (side.root) {
      out.push(h('div', { 'class': 'lv-stats' }, [
        statTile(side.up, (side.up === 1 ? 'object' : 'objects') + ' upstream of the root', function () { return listSpec('Upstream of the root', allEntries('up'), '', 'upstream'); }),
        statTile(side.down, (side.down === 1 ? 'object' : 'objects') + ' downstream of the root', function () { return listSpec('Downstream of the root', allEntries('down'), '', 'downstream'); })
      ]));
    }
    fact('Repository', m.repository); fact('Source', m.source); fact('Environment', m.env); fact('Connection', m.connection);
    fact('Direction', m.direction); fact('Depth', m.depth); fact('Generated', d.generated_at);
    if (facts.length) {
      out.push(section('Where it was read', function () {
        var kids = [], j;
        for (j = 0; j < facts.length; j++) { kids.push(h('dt', { text: facts[j][0] })); kids.push(h('dd', { text: facts[j][1] })); }
        return [h('dl', { 'class': 'lv-facts' }, kids)];
      }, { file: function () { return textFile('', 'Where it was read', lines); } }));
    }
    if (m.notes && m.notes.length) { out.push(listSection('Notes', m.notes)); }
    if (d.cannot_tell && d.cannot_tell.length) { out.push(listSection('What this lineage cannot tell', d.cannot_tell)); }
    return out;
  }
  function renderDetails() {
    var body = S.panelBody, sel = S.sel, kids, i;
    while (body.firstChild) { body.removeChild(body.firstChild); }
    kids = !sel ? overview() : (sel.type === 'node' ? nodeDetails(S.model.nodes[sel.idx]) : linkDetails(S.model.pairs[sel.idx]));
    for (i = 0; i < kids.length; i++) { if (kids[i]) { body.appendChild(kids[i]); } }
    body.scrollTop = 0;
  }
  function showPanel(open) {
    if (open) { S.panel.removeAttribute('hidden'); } else { S.panel.setAttribute('hidden', ''); }
    S.btnPanel.setAttribute('aria-expanded', open ? 'true' : 'false');
    S.btnPanel.textContent = open ? 'Hide details' : 'Show details';
  }

  /* ------------------------------------------------------------------ theme and motion */
  function setTheme(mode, remember) {
    S.theme = mode === 'dark' ? 'dark' : 'light';
    document.documentElement.setAttribute('data-theme', S.theme);
    S.btnTheme.textContent = S.theme === 'dark' ? 'Light mode' : 'Dark mode';
    S.btnTheme.setAttribute('aria-label', S.theme === 'dark' ? 'Switch to light mode' : 'Switch to dark mode');
    if (remember) { store('lineage-view-theme', S.theme); }
  }
  function setMotion(on, byUser) {
    S.motion = !!on;
    S.root.classList.toggle('lv-motion', S.motion);
    S.svg.classList.toggle('lv-motion', S.motion);
    if (byUser) { S.root.classList.toggle('lv-forced', S.motion); store('lineage-view-motion', S.motion ? 'on' : 'off'); }
    S.btnMotion.textContent = S.motion ? 'Motion: on' : 'Motion: off';
    S.btnMotion.setAttribute('aria-pressed', S.motion ? 'true' : 'false');
  }

  /* ------------------------------------------------------------------ downloads (all in the browser) */
  function fileStem() {
    var t = str(S.model.data.title || 'lineage').toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_+|_+$/g, '');
    return (t || 'lineage').slice(0, 80);
  }
  function save(blob, name) {
    var url = window.URL.createObjectURL(blob), a = h('a', { href: url, download: name, style: 'display:none' });
    document.body.appendChild(a);
    a.click();
    window.setTimeout(function () { document.body.removeChild(a); window.URL.revokeObjectURL(url); }, 1500);
  }
  function graphCss() {
    var css = '', cs = window.getComputedStyle(document.documentElement), i, j, rules, r, vars = '';
    for (i = 0; i < VARS.length; i++) { vars += VARS[i] + ':' + cs.getPropertyValue(VARS[i]).replace(/^\s+|\s+$/g, '') + ';'; }
    css += '.lv-svg{' + vars + '}';
    for (i = 0; i < document.styleSheets.length; i++) {
      try { rules = document.styleSheets[i].cssRules; } catch (e) { rules = null; }
      for (j = 0; rules && j < rules.length; j++) {
        r = rules[j];
        if (r.type === 1 && r.selectorText && r.selectorText.indexOf('.lv-svg') === 0) { css += r.cssText; }
        else if (r.type === 7 && str(r.name).indexOf('lv-run') === 0) { css += r.cssText; }
      }
    }
    // a reader who asked for less motion gets the same drawing standing still, with arrows for the direction
    css += '@media (prefers-reduced-motion:reduce){.lv-svg .lv-link .lv-flow{animation:none!important;opacity:0!important}.lv-svg .lv-link .lv-arrow{display:block!important}' +
      '.lv-svg:not(.lv-has-sel) .lv-link .lv-base,.lv-svg.lv-has-sel .lv-link.is-active .lv-base{stroke-opacity:.85!important}}';
    return css;
  }
  /* The picture that is downloaded: title, where it was read, the graph as it is on screen now (theme, selection, glow, moving flow) and the legend.
     still = true is the variant a PNG is made from: the flow is frozen, so arrows are added to keep the direction. */
  function exportSvg(still) {
    var M = S.model, b = M.bounds, m = M.meta, pad = 40, i, t, x, y, row, wItem;
    var title = str(M.data.title || 'Data lineage'), bg = window.getComputedStyle(document.body).backgroundColor;
    var bits = [plural(M.nodes.length, 'object', 'objects') + ', ' + plural(M.pairs.length, 'link', 'links')];
    if (str(m.repository)) { bits.push('Repository ' + m.repository); }
    if (str(m.source)) { bits.push('Source ' + m.source); }
    if (str(m.env)) { bits.push('Environment ' + m.env); }
    if (str(m.connection)) { bits.push('Connection ' + m.connection); }
    var inner = Math.ceil(Math.max(b.w + 24, Math.min(measure(title, '700 24px ' + FONT) + 8, 1500), 700)), lines = [], cur = '', SEP = '   ·   ';
    for (i = 0; i < bits.length; i++) {
      t = cur ? cur + SEP + bits[i] : bits[i];
      if (cur && measure(t, '500 13px ' + FONT) > inner) { lines.push(cur); cur = bits[i]; } else { cur = t; }
    }
    lines.push(cur);
    var kids = [], headBottom = pad + 44 + lines.length * 20 + 12, gx = pad + (inner - b.w) / 2, gy = headBottom + 30;
    kids.push(sv('title', { text: title }));
    kids.push(sv('style', { text: graphCss() }));
    kids.push(S.svg.querySelector('defs').cloneNode(true));
    kids.push(sv('rect', { 'class': 'lv-x-bg', x: 0, y: 0, width: '100%', height: '100%', fill: bg }));
    kids.push(sv('text', { 'class': 'lv-x-eyebrow', x: pad, y: pad + 11, text: 'DATA LINEAGE' }));
    kids.push(sv('text', { 'class': 'lv-x-title', x: pad, y: pad + 42, text: clip(title, '700 24px ' + FONT, inner) }));
    for (i = 0; i < lines.length; i++) { kids.push(sv('text', { 'class': 'lv-x-meta', x: pad, y: pad + 66 + i * 20, text: lines[i] })); }
    kids.push(sv('line', { 'class': 'lv-x-rule', x1: pad, y1: headBottom, x2: pad + inner, y2: headBottom }));

    var vp = S.viewport.cloneNode(true), loose = vp.querySelectorAll('[tabindex]');
    for (i = 0; i < loose.length; i++) { loose[i].removeAttribute('tabindex'); loose[i].removeAttribute('role'); loose[i].removeAttribute('aria-pressed'); }
    vp.setAttribute('transform', 'translate(' + r1(gx) + ',' + r1(gy) + ')');
    kids.push(vp);

    // legend: one row of samples, wrapped when the picture is narrow
    var legend = [], ly = gy + b.h + 40;
    legend.push(sv('line', { 'class': 'lv-x-rule', x1: pad, y1: ly - 18, x2: pad + inner, y2: ly - 18 }));
    legend.push(sv('text', { 'class': 'lv-x-legh', x: pad, y: ly + 4, text: 'WHERE A LINK CAME FROM' }));
    x = pad; y = ly + 30; row = 0;
    for (i = 0; i < S.legendItems.length; i++) {
      t = S.legendItems[i][1] + (S.legendItems[i][2] ? ' (' + S.legendItems[i][2] + ' line)' : '');
      wItem = 50 + measure(t, '550 12.5px ' + FONT) + 30;
      if (x > pad && x + wItem > pad + inner + 20) { x = pad; y += 26; row++; }
      legend.push(S.legendItems[i][3] === 'box' ? sv('rect', { 'class': 'lv-x-k-' + S.legendItems[i][0], x: x + 4, y: y - 10, width: 30, height: 12, rx: 5 })
        : sv('line', { 'class': 'lv-x-k-' + S.legendItems[i][0], x1: x + 2, y1: y - 4, x2: x + 38, y2: y - 4 }));
      legend.push(sv('text', { 'class': 'lv-x-leg', x: x + 50, y: y, text: t }));
      x += wItem;
    }
    legend.push(sv('text', { 'class': 'lv-x-meta', x: pad, y: y + 28, text: 'Data flows from left to right.' + (S.sel ? ' The selected chain is lit; everything else is dimmed.' : '') }));
    kids.push(sv('g', { 'class': 'lv-x-legend' }, legend));

    var w = inner + pad * 2, ht = Math.ceil(y + 28 + pad - 8), cls = 'lv-svg lv-export lv-motion' + (still ? ' lv-shot' : '') + (S.big ? ' lv-big' : '') +
      (S.sel ? ' lv-has-sel' : '') + (S.svg.classList.contains('lv-heavy') ? ' lv-heavy' : '');
    var root = sv('svg', { 'class': cls, width: w, height: ht, viewBox: '0 0 ' + w + ' ' + ht, role: 'img', 'aria-label': str(S.svg.getAttribute('aria-label')).replace(' A table after the graph lists every link.', '') }, kids);
    return { text: new window.XMLSerializer().serializeToString(root), w: w, h: ht, bg: bg };
  }
  function pageHtml() {
    var doc = document.documentElement.cloneNode(true), app = doc.querySelector('#lineage-app');
    if (app) { while (app.firstChild) { app.removeChild(app.firstChild); } app.removeAttribute('class'); }
    var z = doc.querySelector('.lv-zoom-back');
    if (z && z.parentNode) { z.parentNode.removeChild(z); }
    doc.removeAttribute('data-lv-ready');
    doc.removeAttribute('data-lv-ms');
    return '<!DOCTYPE html>\n' + doc.outerHTML + '\n';
  }
  /* the PNG: the still picture drawn at 3x on the theme's background (less only when the graph is too large for a canvas) */
  function renderPng(cb) {
    var out = exportSvg(true), scale = 3, limit = 60e6, url, img;
    if (out.w * out.h * scale * scale > limit) { scale = Math.sqrt(limit / (out.w * out.h)); }
    if (Math.max(out.w, out.h) * scale > 16000) { scale = 16000 / Math.max(out.w, out.h); }
    url = window.URL.createObjectURL(new window.Blob([out.text], { type: 'image/svg+xml;charset=utf-8' }));
    img = new window.Image();
    img.onload = function () {
      var c = document.createElement('canvas'), ctx;
      c.width = Math.round(out.w * scale);
      c.height = Math.round(out.h * scale);
      try {
        ctx = c.getContext('2d');
        ctx.fillStyle = out.bg;
        ctx.fillRect(0, 0, c.width, c.height);
        ctx.drawImage(img, 0, 0, c.width, c.height);
      } catch (e) { c = null; }
      window.URL.revokeObjectURL(url);
      cb(c, scale);
    };
    img.onerror = function () { window.URL.revokeObjectURL(url); cb(null, scale); };
    img.src = url;
  }
  function linksCsv() {
    var COLS = ['source', 'target', 'origin', 'how', 'folder', 'workflow', 'session', 'mapping'], rows = [], i, j, r;
    for (i = 0; i < S.model.edges.length; i++) {
      r = [];
      for (j = 0; j < COLS.length; j++) { r.push(S.model.edges[i].raw[COLS[j]]); }
      rows.push(r);
    }
    return csvOut(COLS, rows);
  }
  function download(kind, done) {
    if (kind === 'csv') { save(new window.Blob(['﻿' + linksCsv()], { type: 'text/csv;charset=utf-8' }), fileStem() + '_links.csv'); return; }
    if (kind === 'objects') { saveFile(sectionFile('objects')); return; }
    if (kind === 'print') { window.print(); return; }
    if (kind === 'page') { save(new window.Blob([pageHtml()], { type: 'text/html;charset=utf-8' }), fileStem() + '.html'); return; }
    if (kind === 'svg') { save(new window.Blob([exportSvg(false).text], { type: 'image/svg+xml;charset=utf-8' }), fileStem() + '.svg'); return; }
    renderPng(function (c) {
      if (!c) { if (done) { done(false, 0, 0); } return; }
      try { c.toBlob(function (blob) { if (blob) { save(blob, fileStem() + '.png'); } if (done) { done(!!blob, c.width, c.height); } }, 'image/png'); }
      catch (e) { if (done) { done(false, 0, 0); } }
    });
  }

  /* ------------------------------------------------------------------ search */
  function findMatches(text) {
    var q = str(text).toLowerCase().replace(/^\s+|\s+$/g, ''), M = S.model, exact = [], starts = [], has = [], i, n, name, full;
    if (!q) { return []; }
    for (i = 0; i < M.nodes.length; i++) {
      n = M.nodes[i];
      name = n.name.toLowerCase();
      full = (n.schema ? n.schema + '.' : '').toLowerCase() + name;
      if (name === q || full === q || n.id.toLowerCase() === q) { exact.push(n); }
      else if (name.indexOf(q) === 0 || full.indexOf(q) === 0) { starts.push(n); }
      else if (full.indexOf(q) >= 0 || n.id.toLowerCase().indexOf(q) >= 0) { has.push(n); }
    }
    return exact.concat(starts, has);
  }
  function search(text) {
    var m = findMatches(text);
    if (!m.length) { return null; }
    select({ type: 'node', idx: m[0].idx }, { centre: true, minK: 0.7, focus: true });
    return m[0].id;
  }
  function showResults(text) {
    var box = S.results, m = findMatches(text), i;
    while (box.firstChild) { box.removeChild(box.firstChild); }
    if (!str(text).replace(/\s+/g, '')) { box.classList.remove('is-open'); return; }
    if (!m.length) { box.appendChild(h('p', { text: 'No object has that name.' })); }
    for (i = 0; i < m.length && i < 8; i++) {
      box.appendChild(h('button', { type: 'button', 'data-idx': m[i].idx }, [m[i].name, h('span', { text: m[i].schema })]));
    }
    if (m.length > 8) { box.appendChild(h('p', { text: (m.length - 8) + ' more. Keep typing to narrow it down.' })); }
    box.classList.add('is-open');
  }

  /* ------------------------------------------------------------------ pointer, wheel and keys */
  function wireStage() {
    var svg = S.svg, pts = {}, count = 0, drag = null, dragged = false, pinch = 0;
    function local(ev) { var r = svg.getBoundingClientRect(); return [ev.clientX - r.left, ev.clientY - r.top]; }
    function spread() { var k = [], id; for (id in pts) { if (own(pts, id)) { k.push(pts[id]); } } return k.length < 2 ? 0 : Math.sqrt(Math.pow(k[0][0] - k[1][0], 2) + Math.pow(k[0][1] - k[1][1], 2)); }
    svg.addEventListener('pointerdown', function (ev) {
      if (ev.button > 0) { return; }
      pts[ev.pointerId] = local(ev);
      count++;
      dragged = count > 1;
      drag = { x: ev.clientX, y: ev.clientY, vx: S.view.x, vy: S.view.y, id: ev.pointerId, live: false };
      pinch = spread();
      if (S.tween) { window.cancelAnimationFrame(S.tween); S.tween = 0; }
    });
    svg.addEventListener('pointermove', function (ev) {
      if (!own(pts, ev.pointerId)) { return; }
      pts[ev.pointerId] = local(ev);
      if (count >= 2) {
        var now = spread(), id, cx = 0, cy = 0;
        for (id in pts) { if (own(pts, id)) { cx += pts[id][0] / count; cy += pts[id][1] / count; } }
        if (pinch > 0 && now > 0) { zoomAt(now / pinch, cx, cy, false); }
        pinch = now;
        drag = null;
        return;
      }
      if (!drag || drag.id !== ev.pointerId) { return; }
      var dx = ev.clientX - drag.x, dy = ev.clientY - drag.y;
      if (!drag.live && Math.abs(dx) + Math.abs(dy) < 5) { return; }
      if (!drag.live) {
        drag.live = true;
        dragged = true;
        svg.classList.add('is-dragging');
        try { svg.setPointerCapture(ev.pointerId); } catch (e) { /* not capturable */ }
      }
      S.moved = true;
      setView({ k: S.view.k, x: drag.vx + dx, y: drag.vy + dy });
    });
    function up(ev) {
      if (!own(pts, ev.pointerId)) { return; }
      delete pts[ev.pointerId];
      count = Math.max(0, count - 1);
      drag = null;
      svg.classList.remove('is-dragging');
    }
    svg.addEventListener('pointerup', up);
    svg.addEventListener('pointercancel', up);
    svg.addEventListener('click', function (ev) {
      if (dragged) { dragged = false; return; }
      var t = ev.target, node = t.closest ? t.closest('.lv-node') : null, link = !node && t.closest ? t.closest('.lv-link') : null;
      var more = F && t.closest ? t.closest('.lv-more') : null;
      if (more && node) { expandNode(node.getAttribute('data-id'), more.getAttribute('data-more')); return; }
      if (node) { select({ type: 'node', idx: +node.getAttribute('data-node') }); }
      else if (link) { select({ type: 'link', idx: +link.getAttribute('data-link') }); }
      else { select(null); }
    });
    svg.addEventListener('wheel', function (ev) {
      ev.preventDefault();
      var p = local(ev), unit = ev.deltaMode === 1 ? 32 : 1;
      zoomAt(Math.exp(-ev.deltaY * unit * (ev.ctrlKey ? 0.012 : 0.0016)), p[0], p[1], false);
    }, { passive: false });
    svg.addEventListener('keydown', function (ev) {
      var node = ev.target.closest ? ev.target.closest('.lv-node') : null;
      if (node && (ev.key === 'Enter' || ev.key === ' ' || ev.key === 'Spacebar')) {
        ev.preventDefault();
        select({ type: 'node', idx: +node.getAttribute('data-node') });
      }
    });
    if (WIRED) { if (window.ResizeObserver) { new window.ResizeObserver(function () { if (!S.moved && !S.printing) { fit(false); } updateMinimap(); }).observe(S.stage); } return; }
    WIRED = true;                                                    // a large lineage is drawn again on every expand: the page-wide listeners are added once
    document.addEventListener('keydown', function (ev) {
      var k = ev.key, t = ev.target, typing = !!t && (/^(INPUT|TEXTAREA|SELECT)$/.test(str(t.tagName)) || t.isContentEditable === true);
      if (k === 'Escape' || k === 'Esc') {
        if (S.zoom) { closeZoom(true); return; }
        if (S.results.classList.contains('is-open')) { S.results.classList.remove('is-open'); return; }
        select(null);
        return;
      }
      if (S.zoom || ev.ctrlKey || ev.metaKey || typing) { return; }
      if (ev.altKey && (k === 'ArrowLeft' || k === 'Left')) { ev.preventDefault(); go(-1); }
      else if (ev.altKey && (k === 'ArrowRight' || k === 'Right')) { ev.preventDefault(); go(1); }
      else if (k === 'Home' && !ev.altKey && !ev.shiftKey) { ev.preventDefault(); goHome(); }
    });
    if (window.ResizeObserver) { new window.ResizeObserver(function () { if (!S.moved && !S.printing) { fit(false); } updateMinimap(); }).observe(S.stage); }
    else { window.addEventListener('resize', function () { if (!S.moved && !S.printing) { fit(false); } updateMinimap(); }); }
    var saved = null;
    window.addEventListener('beforeprint', function () {
      var b = S.model.bounds;
      saved = S.view;
      S.printing = true;
      S.viewport.removeAttribute('transform');
      svg.setAttribute('viewBox', '-20 -20 ' + Math.ceil(b.w + 40) + ' ' + Math.ceil(b.h + 40));
    });
    window.addEventListener('afterprint', function () { svg.removeAttribute('viewBox'); S.printing = false; if (saved) { setView(saved); } });
  }

  /* ------------------------------------------------------------------ the page around the graph */
  function btn(label, onClick, attrs) {
    var a = { type: 'button', 'class': 'lv-btn', text: label, on: { click: onClick } }, k;
    if (attrs) { for (k in attrs) { if (own(attrs, k)) { a[k] = attrs[k]; } } }
    return h('button', a);
  }
  function legendRow(cls, label, note, shape) {
    var pic = shape === 'box' ? sv('rect', { 'class': cls, x: 6, y: 1, width: 26, height: 10, rx: 4 }) : sv('line', { 'class': cls, x1: 2, y1: 6, x2: 36, y2: 6 });
    return h('li', null, [sv('svg', { viewBox: '0 0 38 12', 'aria-hidden': 'true', focusable: 'false' }, [pic]), h('span', null, [label, ' ', h('small', { text: note })])]);
  }
  function linkTable() {
    var M = S.model, rows = [], i, e, r, COLS = ['origin', 'how', 'folder', 'workflow', 'session', 'mapping'], cells, j;
    for (i = 0; i < M.edges.length; i++) {
      e = M.edges[i];
      r = e.raw;
      cells = [h('td', { text: M.nodes[e.s].name }), h('td', { text: M.nodes[e.t].name })];
      for (j = 0; j < COLS.length; j++) { cells.push(h('td', { text: str(r[COLS[j]]) })); }
      rows.push(h('tr', null, cells));
    }
    return h('div', { 'class': 'lv-sr lv-all-links' }, [h('table', { id: 'lv-link-table' }, [
      h('caption', { text: 'Every link in this lineage, one row per job. Data flows from the source to the target.' }),
      h('thead', null, [h('tr', null, ['Source', 'Target', 'Origin', 'How', 'Folder', 'Workflow', 'Session', 'Mapping'].map(function (t) { return h('th', { scope: 'col', text: t }); }))]),
      h('tbody', null, rows)
    ])]);
  }

  function roleFill(role) {
    return sv('linearGradient', { id: 'lv-clay-fill-' + role, x1: '0', y1: '0', x2: '1', y2: '1' }, [
      sv('stop', { 'class': 'lv-cf0', offset: '0' }), sv('stop', { 'class': 'lv-cf0', offset: '.45' }), sv('stop', { 'class': 'lv-cf1-' + role, offset: '1' })]);
  }
  /* ------------------------------------------------------------------ large lineages: the file holds everything, the page draws a slice
     Over SLICE_MIN objects nobody can read one picture of all of them. The page then opens on the root and START_LEVELS levels each way and draws more
     on request: '+N' on a card draws its hidden neighbours, a level with more than GROUP_MAX objects is one collapsed card until it is opened, 'Path'
     draws only what lies between two objects, and the finder and the two downloads always work on the whole lineage. Nothing is fetched: it is all in the file. */
  function fullIndex(data) {
    var X = { data: data, raw: {}, ids: [], up: {}, down: {}, level: {}, parent: {}, roots: [], reachMemo: {}, st: { depth: START_LEVELS, shown: {}, pins: {}, open: {}, path: null, note: '', all: false } };
    var i, n, e, a, b, seen = {}, rl = typeof data.root === 'string' ? [data.root] : (data.root || []), q, v, k, list, w, dir, lv;
    for (i = 0; i < data.nodes.length; i++) { n = data.nodes[i]; if (n && str(n.id) && !own(X.raw, str(n.id))) { X.raw[str(n.id)] = n; X.ids.push(str(n.id)); X.up[str(n.id)] = []; X.down[str(n.id)] = []; } }
    for (i = 0; i < (data.edges || []).length; i++) {
      e = data.edges[i]; a = str(e && e.source); b = str(e && e.target);
      if (!a || !b || a === b) { continue; }
      if (!own(X.raw, a)) { X.raw[a] = { id: a, kind: 'external' }; X.ids.push(a); X.up[a] = []; X.down[a] = []; }
      if (!own(X.raw, b)) { X.raw[b] = { id: b, kind: 'external' }; X.ids.push(b); X.up[b] = []; X.down[b] = []; }
      if (!seen[a + '>' + b]) { seen[a + '>' + b] = true; X.down[a].push(b); X.up[b].push(a); }
    }
    for (i = 0; i < rl.length; i++) { if (own(X.raw, str(rl[i]))) { X.roots.push(str(rl[i])); } }
    for (dir = -1; dir <= 1; dir += 2) {                             // the first way found from a root to each object: what is drawn when the object is picked in the finder
      q = X.roots.slice(); k = 0; lv = {};
      for (i = 0; i < q.length; i++) { lv[q[i]] = 0; }
      while (k < q.length) {
        v = q[k++]; list = dir < 0 ? X.up[v] : X.down[v];
        for (i = 0; i < list.length; i++) { w = list[i]; if (!own(lv, w)) { lv[w] = lv[v] + dir; if (!own(X.parent, w)) { X.parent[w] = v; } q.push(w); } }
      }
      for (v in lv) { if (own(lv, v) && lv[v] !== 0 && !own(X.level, v)) { X.level[v] = lv[v]; } }
    }
    for (i = 0; i < X.ids.length; i++) {
      v = X.ids[i]; n = X.raw[v];
      if (X.roots.indexOf(v) >= 0) { X.level[v] = 0; }
      else if (typeof n.level === 'number' && isFinite(n.level) && n.level !== 0) { X.level[v] = n.level; }
      else if (!own(X.level, v)) { X.level[v] = null; }
    }
    return X;
  }
  function fullReach(id, dir) {
    var key = id + (dir < 0 ? '<' : '>'), seen, q, v, list, i, c = 0;
    if (own(F.reachMemo, key)) { return F.reachMemo[key]; }
    seen = {}; seen[id] = true; q = [id];
    while (q.length) { v = q.pop(); list = dir < 0 ? F.up[v] : F.down[v]; for (i = 0; i < list.length; i++) { if (!seen[list[i]]) { seen[list[i]] = true; c++; q.push(list[i]); } } }
    F.reachMemo[key] = { n: c, set: seen };
    return F.reachMemo[key];
  }
  function sliceVisible() {
    var st = F.st, vis = {}, i, id, lv, a, b, k;
    if (st.path) {
      a = fullReach(st.path.a, 1).set; b = fullReach(st.path.b, -1).set;
      for (k in a) { if (own(a, k) && b[k]) { vis[k] = true; } }
      vis[st.path.a] = true; vis[st.path.b] = true;
      return vis;
    }
    for (i = 0; i < F.ids.length; i++) {
      id = F.ids[i]; lv = F.level[id];
      if (st.all || lv === 0 || (lv !== null && Math.abs(lv) <= st.depth) || st.shown[id] || st.pins[id]) { vis[id] = true; }
    }
    return vis;
  }
  function groupId(lv) { return '§ level ' + lv; }
  function sliceData() {
    var st = F.st, vis = sliceVisible(), per = {}, grp = {}, nodes = [], edges = [], i, id, lv, raw, c, list, j, e, a, b, key, cnt = {}, drawn = 0, inGroups = 0, groups = 0, total = F.ids.length;
    var groupable = !st.path || Object.keys(vis).length > PATH_MAX;
    for (id in vis) { if (own(vis, id)) { lv = F.level[id]; if (groupable && lv !== null && lv !== 0 && !st.pins[id] && !(st.path && (id === st.path.a || id === st.path.b))) { (per[lv] = per[lv] || []).push(id); } } }
    for (lv in per) { if (own(per, lv) && per[lv].length > GROUP_MAX && !st.open[lv]) { for (i = 0; i < per[lv].length; i++) { grp[per[lv][i]] = groupId(lv); } } }
    function hidden(v, dir) { var l = dir < 0 ? F.up[v] : F.down[v], x, h0 = 0; for (x = 0; x < l.length; x++) { if (!vis[l[x]]) { h0++; } } return h0; }
    for (i = 0; i < F.ids.length; i++) {
      id = F.ids[i];
      if (!vis[id] || grp[id]) { continue; }
      raw = F.raw[id]; c = {};
      for (key in raw) { if (own(raw, key)) { c[key] = raw[key]; } }
      c.level = F.level[id]; c.hidden_up = hidden(id, -1); c.hidden_down = hidden(id, 1); c.up_total = fullReach(id, -1).n; c.down_total = fullReach(id, 1).n;
      nodes.push(c); drawn++;
    }
    for (lv in per) {
      if (!own(per, lv) || !grp[per[lv][0]]) { continue; }
      list = per[lv].filter(function (x) { return !!grp[x]; }).sort();
      var beyond = {}, far = +lv < 0 ? F.up : F.down, m0, x0;         // what lies past a collapsed level and is not drawn: its '+N'
      for (m0 = 0; m0 < list.length; m0++) { for (x0 = 0; x0 < far[list[m0]].length; x0++) { if (!vis[far[list[m0]][x0]]) { beyond[far[list[m0]][x0]] = true; } } }
      beyond = Object.keys(beyond).length;
      nodes.push({ id: groupId(lv), name: list.length + ' objects', schema: 'LEVEL ' + Math.abs(lv) + (+lv < 0 ? ' UPSTREAM' : ' DOWNSTREAM'), kind: 'group', level: +lv, members: list, up_total: 0, down_total: 0,
        hidden_up: +lv < 0 ? beyond : 0, hidden_down: +lv > 0 ? beyond : 0 });
      groups++; inGroups += list.length;
    }
    for (i = 0; i < (F.data.edges || []).length; i++) {
      e = F.data.edges[i]; a = str(e && e.source); b = str(e && e.target);
      if (!vis[a] || !vis[b]) { continue; }
      a = grp[a] || a; b = grp[b] || b;
      if (a === b) { continue; }
      if (a !== str(e.source) || b !== str(e.target)) {              // a link into a collapsed level: a few of its jobs stand for the rest
        key = a + '>' + b; cnt[key] = (cnt[key] || 0) + 1;
        if (cnt[key] > 40) { continue; }
        c = {}; for (j in e) { if (own(e, j)) { c[j] = e[j]; } }
        c.source = a; c.target = b; edges.push(c);
      } else { edges.push(e); }
    }
    var meta = {}, d = {};
    for (key in (F.data.meta || {})) { if (own(F.data.meta, key)) { meta[key] = F.data.meta[key]; } }
    for (key in F.data) { if (own(F.data, key)) { d[key] = F.data[key]; } }
    meta.slice = { total: total, drawn: drawn, groups: groups, in_groups: inGroups, not_drawn: total - drawn - inGroups, links: (F.data.edges || []).length };
    d.meta = meta; d.nodes = nodes; d.edges = edges;
    return d;
  }
  function redraw(focusId) {
    var root = S.root, view = S.view, keepPanel = S.panelClosedByUser;
    mountRaw(root, sliceData());
    S.panelClosedByUser = keepPanel;
    if (keepPanel) { showPanel(false); }
    if (focusId && own(S.model.byId, focusId)) { selectId(focusId, { centre: true, minK: Math.min(1, Math.max(0.55, view.k)) }); }
  }
  function expandNode(id, dir) {
    var g = S.model.byId[id], from = g && g.members ? g.members : [id], side = dir === 'up' ? F.up : F.down, i, j, list;
    for (j = 0; j < from.length; j++) {
      list = side[from[j]] || [];
      for (i = 0; i < list.length; i++) { F.st.shown[list[i]] = true; }
    }
    redraw(id);
  }
  function pinChain(id) {                                            // the object and the way to it from the root, so it is never drawn floating on its own
    var v = id, guard = 0;
    while (v && guard++ < 200) { F.st.pins[v] = true; v = F.parent[v]; }
  }
  function showObject(id) { F.st.path = null; F.st.note = ''; pinChain(id); redraw(id); }
  function setPath(a, b) {
    if (!fullReach(a, 1).set[b] && fullReach(b, 1).set[a]) { var t = a; a = b; b = t; }
    if (!fullReach(a, 1).set[b]) { F.st.note = 'No path: nothing in this lineage flows between ' + nameOf(a) + ' and ' + nameOf(b) + ' in either direction.'; F.st.path = null; F.st.from = null; redraw(a); return; }
    F.st.path = { a: a, b: b }; F.st.from = null; F.st.note = '';
    redraw(a);
  }
  function nameOf(id) { return str(F.raw[id] && F.raw[id].name) || id; }
  function sideWord(lv) { return lv === 0 ? 'root' : (lv === null ? 'neither side' : (lv < 0 ? 'upstream' : 'downstream')); }
  function fullObjectsCsv() {
    var rows = [], by = {}, i, e, id, t;
    for (i = 0; i < (F.data.edges || []).length; i++) { e = F.data.edges[i]; t = str(e.target); if (e.mapping && (by[t] = by[t] || []).indexOf(str(e.mapping)) < 0 && by[t].length < 6) { by[t].push(str(e.mapping)); } }
    for (i = 0; i < F.ids.length; i++) {
      id = F.ids[i];
      rows.push([nameOf(id), str(F.raw[id].schema), sideWord(F.level[id]), F.level[id] === null ? '' : Math.abs(F.level[id]), F.up[id].length, F.down[id].length, fullReach(id, -1).n, fullReach(id, 1).n, (by[id] || []).join('; ')]);
    }
    var ORDER = { upstream: 0, root: 1, downstream: 2 };
    rows.sort(function (x, y) { return (own(ORDER, x[2]) ? ORDER[x[2]] : 3) - (own(ORDER, y[2]) ? ORDER[y[2]] : 3) || (x[3] === '' ? 999 : x[3]) - (y[3] === '' ? 999 : y[3]) || (x[0] < y[0] ? -1 : 1); });
    return csvOut(['name', 'schema', 'side', 'levels_from_root', 'direct_upstream', 'direct_downstream', 'all_upstream', 'all_downstream', 'loaded_by_mapping'], rows);
  }
  function fullLinksCsv() {
    var COLS = ['source', 'target', 'origin', 'folder', 'workflow', 'worklet', 'session', 'mapping', 'instance', 'how'], rows = [], i, j, r, e;
    for (i = 0; i < (F.data.edges || []).length; i++) { e = F.data.edges[i]; r = []; for (j = 0; j < COLS.length; j++) { r.push(j < 2 ? nameOf(str(e[COLS[j]])) : e[COLS[j]]); } rows.push(r); }
    return csvOut(COLS, rows);
  }
  function sliceBar() {
    var st = F.st, sl = S.model.meta.slice || {}, kids = [], find, results, shown = Object.keys(st.shown).length + Object.keys(st.pins).length;
    kids.push(h('p', { 'class': 'lv-slice-count', id: 'lv-slice-count' }, [
      h('b', { text: sl.total + ' objects' }), ' in this lineage: ', h('b', { text: sl.drawn + ' drawn' }),
      sl.groups ? ', ' + sl.in_groups + ' in ' + plural(sl.groups, 'collapsed level', 'collapsed levels') : '', ', ', h('b', { text: sl.not_drawn + ' not drawn' }), '. ',
      st.path ? 'Showing only what lies between ' + nameOf(st.path.a) + ' and ' + nameOf(st.path.b) + '.' : 'Select +N on a card to draw more.']));
    if (st.note) { kids.push(h('p', { 'class': 'lv-slice-note', role: 'status', text: st.note })); }
    if (st.from) { kids.push(h('p', { 'class': 'lv-slice-note', role: 'status', text: 'Path: starting at ' + nameOf(st.from) + '. Select the other object and choose "Path to here", or find it below.' })); }
    find = h('input', { type: 'search', id: 'lv-find-all', placeholder: 'Find in all ' + sl.total + ' objects', 'aria-label': 'Find an object in the whole lineage, drawn or not', autocomplete: 'off', spellcheck: 'false' });
    results = h('div', { 'class': 'lv-results', id: 'lv-find-results' });
    find.addEventListener('input', function () {
      var q = find.value.trim().toUpperCase(), hits = [], i, id;
      while (results.firstChild) { results.removeChild(results.firstChild); }
      if (q.length < 2) { results.classList.remove('is-open'); return; }
      for (i = 0; i < F.ids.length && hits.length < 40; i++) { id = F.ids[i]; if (nameOf(id).toUpperCase().indexOf(q) >= 0) { hits.push(id); } }
      hits.forEach(function (x) {
        results.appendChild(h('button', { type: 'button', 'data-id': x, on: { click: function () { if (F.st.from && F.st.from !== x) { setPath(F.st.from, x); } else { showObject(x); } } } },
          [nameOf(x), h('small', { text: ' ' + sideWord(F.level[x]) + (F.level[x] ? ', level ' + Math.abs(F.level[x]) : '') })]));
      });
      if (!hits.length) { results.appendChild(h('p', { 'class': 'lv-plain', text: 'No object with that in its name.' })); }
      results.classList.add('is-open');
    });
    kids.push(h('div', { 'class': 'lv-slice-tools' }, [
      h('div', { 'class': 'lv-search' }, [find, results]),
      h('div', { 'class': 'lv-group', role: 'group', 'aria-label': 'Levels drawn' }, [
        h('span', { 'class': 'lv-group-label', 'aria-hidden': 'true', text: 'Levels ' + (st.path || st.all ? 'all' : st.depth) }),
        btn('−', function () { F.st.depth = Math.max(1, F.st.depth - 1); F.st.all = false; redraw(); }, { id: 'lv-levels-less', 'aria-label': 'Draw one level less each way', disabled: !!st.path || st.depth <= 1 }),
        btn('+', function () { F.st.depth = F.st.depth + 1; redraw(); }, { id: 'lv-levels-more', 'aria-label': 'Draw one level more each way', disabled: !!st.path || st.all })
      ]),
      sl.total <= EVERYTHING_MAX && !st.all && !st.path ? btn('Draw everything', function () { F.st.all = true; F.st.open = {}; redraw(); }, { id: 'lv-draw-all', title: 'Draw all ' + sl.total + ' objects; wide levels stay collapsed until opened' }) : null,
      st.path ? btn('Leave path', function () { F.st.path = null; F.st.note = ''; redraw(); }, { id: 'lv-path-clear' }) : null,
      (shown || st.all || st.depth !== START_LEVELS || Object.keys(st.open).length || st.from) ? btn('Start again', function () { F.st = { depth: START_LEVELS, shown: {}, pins: {}, open: {}, path: null, note: '', all: false }; redraw(); }, { id: 'lv-slice-reset', title: 'Back to the root and ' + START_LEVELS + ' levels each way' }) : null,
      h('div', { 'class': 'lv-group', role: 'group', 'aria-label': 'Download the whole lineage' }, [
        h('span', { 'class': 'lv-group-label', 'aria-hidden': 'true', text: 'Whole lineage' }),
        btn('All objects', function () { saveFile(fileOf('', 'all_objects', 'csv', fullObjectsCsv())); }, { id: 'lv-dl-all-objects', 'aria-label': 'Download all ' + sl.total + ' objects as CSV, drawn or not' }),
        btn('All links', function () { saveFile(fileOf('', 'all_links', 'csv', fullLinksCsv())); }, { id: 'lv-dl-all-links', 'aria-label': 'Download all ' + sl.links + ' links as CSV, drawn or not' })
      ])
    ]));
    return h('section', { 'class': 'lv-slice', id: 'lv-slice', 'aria-label': 'Large lineage: what is drawn' }, kids);
  }
  function sliceActions(n) {
    var kids = [], st = F.st;
    if (n.hidUp) { kids.push(mini('Draw ' + n.hidUp + ' more upstream', 'Draw the ' + n.hidUp + ' upstream objects of ' + n.name + ' that are not drawn', function () { expandNode(n.id, 'up'); })); }
    if (n.hidDown) { kids.push(mini('Draw ' + n.hidDown + ' more downstream', 'Draw the ' + n.hidDown + ' downstream objects of ' + n.name + ' that are not drawn', function () { expandNode(n.id, 'down'); })); }
    if (st.from && st.from !== n.id) { kids.push(mini('Path to here', 'Draw only what lies between ' + nameOf(st.from) + ' and ' + n.name, function () { setPath(F.st.from, n.id); })); }
    kids.push(mini(st.from === n.id ? 'Path starts here' : 'Path from here', 'Start a path at ' + n.name + ', then pick the other end', function () { F.st.from = n.id; F.st.note = ''; redraw(n.id); }));
    return h('div', { 'class': 'lv-slice-actions' }, [
      h('p', { 'class': 'lv-plain', text: 'The figures above count the whole lineage. Drawn now: ' + n.upDrawn + ' upstream and ' + n.downDrawn + ' downstream; the lists show those.' }),
      h('div', { 'class': 'lv-slice-btns' }, kids)]);
  }
  function groupDetails(n) {
    var lv = n.level, box = h('div', { 'class': 'lv-members' }), filter = h('input', { type: 'search', placeholder: 'Filter these ' + n.members.length, 'aria-label': 'Filter the collapsed objects by name', autocomplete: 'off' });
    function paint() {
      var q = filter.value.trim().toUpperCase(), c = 0, i, id;
      while (box.firstChild) { box.removeChild(box.firstChild); }
      for (i = 0; i < n.members.length && c < 200; i++) {
        id = n.members[i];
        if (q && nameOf(id).toUpperCase().indexOf(q) < 0) { continue; }
        c++;
        box.appendChild(h('button', { type: 'button', 'class': 'lv-member', 'data-id': id, text: nameOf(id), title: 'Draw ' + nameOf(id) + ' on its own', on: { click: (function (x) { return function () { F.st.pins[x] = true; redraw(x); }; })(id) } }));
      }
      if (!c) { box.appendChild(h('p', { 'class': 'lv-plain', text: 'None of them has that in its name.' })); }
      else if (c === 200 && n.members.length > 200) { box.appendChild(h('p', { 'class': 'lv-plain', text: 'The first 200 are listed. Filter to find the others.' })); }
    }
    filter.addEventListener('input', paint);
    paint();
    return [
      h('p', { 'class': 'lv-kicker', text: 'Collapsed level' }),
      h('h2', { 'class': 'lv-name', id: 'lv-sel-name', text: n.members.length + ' objects, ' + Math.abs(lv) + (Math.abs(lv) === 1 ? ' level ' : ' levels ') + (lv < 0 ? 'upstream' : 'downstream') }),
      h('p', { 'class': 'lv-sub', text: 'A level with more than ' + GROUP_MAX + ' objects is drawn as one card so the picture stays readable. Pick one to draw it on its own, or open the whole level.' }),
      h('div', { 'class': 'lv-slice-btns' }, [mini('Open all ' + n.members.length, 'Draw every object of this level', function () { F.st.open[lv] = true; redraw(); }),
        (n.hidUp || n.hidDown) ? mini('Draw the next level (' + (n.hidUp || n.hidDown) + ')', 'Draw the ' + (n.hidUp || n.hidDown) + ' objects one level further ' + (lv < 0 ? 'upstream' : 'downstream'), function () { expandNode(n.id, lv < 0 ? 'up' : 'down'); }) : null]),
      filter, box];
  }

  /* mount(element, data): a large lineage is kept whole and drawn as a slice; anything else is drawn as it always was */
  function mount(root, data) {
    data = data && typeof data === 'object' ? data : {};
    F = null;
    if (data.nodes && data.nodes.length > SLICE_MIN && !(data.meta && data.meta.draw_all)) { F = fullIndex(data); return mountRaw(root, sliceData()); }
    return mountRaw(root, data);
  }

  function mountRaw(root, data) {
    var t0 = window.performance && window.performance.now ? window.performance.now() : 0;
    data = data && typeof data === 'object' ? data : {};
    var M = buildModel(data), m = M.meta, i, used = {}, metaKids = [], legendKids = [], rootNames = [], summary;
    layout(M);
    while (root.firstChild) { root.removeChild(root.firstChild); }
    root.classList.add('lv-app');
    S = { root: root, model: M, view: { x: 0, y: 0, k: 1 }, sel: null, moved: false, tween: 0, motion: false, theme: 'light', panelClosedByUser: false, big: M.pairs.length > BIG, ready: false, still: 0, easing: 0, legendItems: [], zoom: null, hist: { list: [null], i: 0 } };

    for (i = 0; i < M.pairs.length; i++) { used[M.pairs[i].okey] = true; }
    for (i = 0; i < M.nodes.length; i++) { if (M.nodes[i].isRoot) { rootNames.push(M.nodes[i].name); } }
    function metaBit(label, v) { if (str(v)) { metaKids.push(h('span', null, [label + ' ', h('b', { text: str(v) })])); } }
    metaKids.push(h('span', { 'class': 'lv-count', id: 'lv-counts' }, countButtons()));
    metaBit('Repository', m.repository); metaBit('Source', m.source); metaBit('Environment', m.env); metaBit('Connection', m.connection);

    // toolbar
    S.input = h('input', { type: 'search', id: 'lv-search', placeholder: 'Find an object', 'aria-label': 'Find an object by name', autocomplete: 'off', spellcheck: 'false' });
    S.results = h('div', { 'class': 'lv-results', id: 'lv-results' });
    S.btnMotion = btn('Motion: on', function () { setMotion(!S.motion, true); }, { id: 'lv-motion', 'aria-pressed': 'true', title: 'Turn the moving flow on or off' });
    S.btnTheme = btn('Dark mode', function () { setTheme(S.theme === 'dark' ? 'light' : 'dark', true); }, { id: 'lv-theme' });
    S.btnPanel = btn('Hide details', function () {
      var open = S.panel.hasAttribute('hidden');
      S.panelClosedByUser = !open;
      showPanel(open);
    }, { id: 'lv-panel-toggle', 'aria-controls': 'lv-panel', 'aria-expanded': 'true' });
    S.btnBack = btn('Back', function () { go(-1); }, { id: 'lv-nav-back', 'aria-label': 'Back to the previous selection', title: 'Back to the previous selection (Alt+Left)', disabled: true, 'aria-disabled': 'true' });
    S.btnFwd = btn('Forward', function () { go(1); }, { id: 'lv-nav-forward', 'aria-label': 'Forward to the next selection', title: 'Forward to the next selection (Alt+Right)', disabled: true, 'aria-disabled': 'true' });
    S.btnHome = btn('Home', goHome, { id: 'lv-nav-home', 'aria-label': 'Home: show the root object', title: 'Show the root object (Home). Escape clears the selection.' });
    var tools = h('div', { 'class': 'lv-tools', role: 'toolbar', 'aria-label': 'Lineage controls' }, [
      h('div', { 'class': 'lv-search' }, [S.input, S.results]),
      h('div', { 'class': 'lv-actions' }, [h('div', { 'class': 'lv-group', role: 'group', 'aria-label': 'Go' }, [
        h('span', { 'class': 'lv-group-label', 'aria-hidden': 'true', text: 'Go' }),
        S.btnBack, S.btnFwd, S.btnHome,
        btn('Reset', resetAll, { id: 'lv-nav-reset', 'aria-label': 'Reset: clear the selection and the search, and fit the whole graph', title: 'Clear the selection and the search, and fit the whole graph' })
      ]),
      h('div', { 'class': 'lv-group', role: 'group', 'aria-label': 'Zoom' }, [
        btn('\u2212', function () { zoomAt(1 / 1.3, undefined, undefined, true); }, { id: 'lv-zoom-out', 'aria-label': 'Zoom out', title: 'Zoom out' }),
        btn('+', function () { zoomAt(1.3, undefined, undefined, true); }, { id: 'lv-zoom-in', 'aria-label': 'Zoom in', title: 'Zoom in' }),
        btn('Fit', function () { fit(true); }, { id: 'lv-fit', 'aria-label': 'Fit the whole graph in view', title: 'Fit the whole graph in view' })
      ]),
      S.btnMotion, S.btnTheme,
      h('div', { 'class': 'lv-group', role: 'group', 'aria-label': 'Download' }, [
        h('span', { 'class': 'lv-group-label', 'aria-hidden': 'true', text: 'Save' }),
        btn('SVG', function () { download('svg'); }, { id: 'lv-dl-svg', 'aria-label': 'Download the graph as SVG' }),
        btn('PNG', function () { download('png'); }, { id: 'lv-dl-png', 'aria-label': 'Download the graph as PNG' }),
        btn('CSV', function () { download('csv'); }, { id: 'lv-dl-csv', 'aria-label': 'Download the links as CSV' }),
        btn('Objects', function () { download('objects'); }, { id: 'lv-dl-objects', 'aria-label': 'Download every object as CSV' }),
        btn('Print', function () { download('print'); }, { id: 'lv-print', 'aria-label': 'Print this page' }),
        btn('This page', function () { download('page'); }, { id: 'lv-dl-page', 'aria-label': 'Download this page as one HTML file' })
      ]),
      S.btnPanel])
    ]);

    // graph
    summary = str(data.title || 'Data lineage') + ': ' + plural(M.nodes.length, 'object', 'objects') + ' and ' + plural(M.pairs.length, 'link', 'links') + ' in ' +
      plural(M.layerCount, 'step', 'steps') + '. Data flows from left to right.' + (rootNames.length ? ' Root: ' + rootNames.join(', ') + '.' : '') + ' A table after the graph lists every link.';
    S.viewport = sv('g', { 'class': 'lv-viewport' });
    S.svg = sv('svg', { 'class': 'lv-svg' + (M.pairs.length > BIG ? ' lv-big' : ''), role: 'img', 'aria-label': summary, id: 'lv-graph' }, [
      sv('defs', null, [
        sv('filter', { id: 'lv-soft', x: '-20%', y: '-45%', width: '140%', height: '190%' }, [sv('feGaussianBlur', { stdDeviation: 5 })]),
        sv('filter', { id: 'lv-clay-blur', x: '-15%', y: '-30%', width: '130%', height: '170%' }, [sv('feGaussianBlur', { stdDeviation: 4.5 })]),
        sv('linearGradient', { id: 'lv-clay-fill', x1: '0', y1: '0', x2: '1', y2: '1' }, [
          sv('stop', { 'class': 'lv-cf0', offset: '0' }), sv('stop', { 'class': 'lv-cf0', offset: '.55' }), sv('stop', { 'class': 'lv-cf1', offset: '1' })]),
        roleFill('up'), roleFill('down'), roleFill('root'),
        sv('linearGradient', { id: 'lv-clay-edge', x1: '0', y1: '0', x2: '1', y2: '1' }, [
          sv('stop', { 'class': 'lv-ce0', offset: '0' }), sv('stop', { 'class': 'lv-ce0', offset: '.38' }), sv('stop', { 'class': 'lv-ce1', offset: '.62' }), sv('stop', { 'class': 'lv-ce1', offset: '1' })])
      ]),
      S.viewport]);
    if (used.inf || !M.pairs.length) { S.legendItems.push(['inf', 'Informatica repository', 'solid', 'line']); }
    if (used.sql || !M.pairs.length) { S.legendItems.push(['sql', 'SQL/catalog lineage', 'thick', 'line']); }
    if (used.sup || !M.pairs.length) { S.legendItems.push(['sup', 'Supplied', 'dotted', 'line']); }
    if (used.oth) { S.legendItems.push(['oth', 'Other origin', 'dashed', 'line']); }
    var roles = {};
    for (i = 0; i < M.nodes.length; i++) { roles[M.nodes[i].role] = true; }
    if (roles.up) { S.legendItems.push(['up', 'Upstream of the root', '', 'box']); }
    S.legendItems.push(['root', 'Root object', '', 'box']);
    if (roles.down) { S.legendItems.push(['down', 'Downstream of the root', '', 'box']); }
    if (roles.none && (roles.up || roles.down || roles.root)) { S.legendItems.push(['none', 'On neither side of the root', '', 'box']); }
    if (roles.ext) { S.legendItems.push(['ext', 'External object', '', 'box']); }
    for (i = 0; i < S.legendItems.length; i++) { legendKids.push(legendRow('lv-k-' + S.legendItems[i][0], S.legendItems[i][1], S.legendItems[i][2], S.legendItems[i][3])); }
    S.legend = h('details', { 'class': 'lv-legend', id: 'lv-legend', open: !media('(max-width: 799px)') }, [h('summary', { text: 'Legend: line is origin, colour is role' }), h('ul', null, legendKids)]);
    S.stage = h('div', { 'class': 'lv-stage' }, [
      S.svg,
      h('div', { 'class': 'lv-hint', id: 'lv-hint' }, [
        sv('svg', { viewBox: '0 0 46 10', 'aria-hidden': 'true', focusable: 'false' }, [sv('line', { x1: 1, y1: 5, x2: 36, y2: 5 }), sv('path', { d: 'M46 5l-9 -4.5v9z' })]),
        h('span', { text: 'Data flows left to right' })
      ]),
      S.legend,
      (S.mm = buildMinimap()),
      !M.nodes.length ? h('p', { 'class': 'lv-empty', id: 'lv-empty', role: 'status', text: 'There are no objects in this lineage, so there is nothing to draw.' })
        : (!M.pairs.length ? h('p', { 'class': 'lv-empty is-low', id: 'lv-empty', role: 'status', text: 'No links were found between these objects, so there is no flow to draw.' }) : null)
    ]);

    // details
    S.panelBody = h('div', { 'class': 'lv-panel-body', id: 'lv-details', 'aria-live': 'polite' });
    S.panel = h('aside', { 'class': 'lv-panel', id: 'lv-panel', 'aria-label': 'Details' }, [
      h('div', { 'class': 'lv-panel-bar' }, [h('h2', { text: 'Details' }),
        btn('Hide', function () { S.panelClosedByUser = true; showPanel(false); S.btnPanel.focus(); }, { id: 'lv-panel-hide', 'aria-label': 'Hide the details panel' })]),
      S.panelBody
    ]);

    root.appendChild(h('header', { 'class': 'lv-head' }, [
      h('div', { 'class': 'lv-id' }, [h('p', { 'class': 'lv-eyebrow', text: 'Data lineage' }), h('h1', { 'class': 'lv-title', text: str(data.title || 'Data lineage') }), h('p', { 'class': 'lv-meta', id: 'lv-meta' }, metaKids)]),
      tools
    ]));
    if (F) { root.appendChild(sliceBar()); }
    root.appendChild(h('main', { 'class': 'lv-main' }, [S.stage, S.panel]));
    root.appendChild(linkTable());

    drawGraph();
    var storedTheme = store('lineage-view-theme'), storedMotion = store('lineage-view-motion');
    setTheme(storedTheme === 'dark' || storedTheme === 'light' ? storedTheme : (media('(prefers-color-scheme: dark)') ? 'dark' : 'light'), false);
    if (storedMotion === 'on') { S.root.classList.add('lv-forced'); }
    setMotion(storedMotion ? storedMotion === 'on' : !media('(prefers-reduced-motion: reduce)'), false);
    // Embedded in a chat column ("#embed"): the graph gets the room. Details stay closed until the person asks for them (Show details) or goes full screen.
    var embedded = /(^|[#&])embed\b/.test(String(location.hash || '')) && media('(max-width: 1099px)');
    if (embedded) { S.panelClosedByUser = true; document.documentElement.setAttribute('data-embed', '1'); }
    showPanel(!embedded && !media('(max-width: 799px)'));
    renderDetails();
    fit(false);
    S.ready = true;
    wireStage();

    S.input.addEventListener('input', function () { showResults(S.input.value); });
    S.input.addEventListener('keydown', function (ev) {
      if (ev.key === 'Enter') { ev.preventDefault(); if (search(S.input.value)) { S.results.classList.remove('is-open'); } else { showResults(S.input.value); } }
    });
    S.results.addEventListener('click', function (ev) {
      var b = ev.target.closest ? ev.target.closest('button') : null;
      if (!b) { return; }
      S.results.classList.remove('is-open');
      select({ type: 'node', idx: +b.getAttribute('data-idx') }, { centre: true, minK: 0.7, focus: true });
    });
    if (!DOC_CLICK) { DOC_CLICK = true; document.addEventListener('click', function (ev) { if (!S.input.parentNode.contains(ev.target)) { S.results.classList.remove('is-open'); } }); }

    var ms = window.performance && window.performance.now ? Math.round(window.performance.now() - t0) : 0;
    document.documentElement.setAttribute('data-lv-ms', ms);
    document.documentElement.setAttribute('data-lv-ready', '1');
    return api;
  }

  /* ------------------------------------------------------------------ what a host page may call */
  var api = {
    mount: mount,                                                    // mount(element, data): draw a lineage into an element
    select: function (id) { return S ? selectId(id, { centre: true }) : false; },
    clear: function () { if (S) { select(null); } },
    search: function (text) { return S ? search(text) : null; },
    fit: function () { if (S) { fit(false); } },
    zoomBy: function (factor) { if (S) { zoomAt(factor, undefined, undefined, false); } },
    setTheme: function (mode) { if (S) { setTheme(mode, true); } },
    setMotion: function (on) { if (S) { setMotion(on, true); } },
    showDetails: function (open) { if (S) { showPanel(open !== false); } },
    download: function (kind, done) { if (S) { download(kind, done); } },
    svgText: function () { return S ? exportSvg(false).text : ''; },   // the animated, self-contained SVG that the SVG button saves
    pngDataUrl: function (done) {                                    // done(dataUrl or null, width, height, scale): the picture the PNG button saves
      if (!S) { done(null, 0, 0, 0); return; }
      renderPng(function (c, scale) { var u = null; try { u = c ? c.toDataURL('image/png') : null; } catch (e) { u = null; } done(u, c ? c.width : 0, c ? c.height : 0, scale); });
    },
    pageHtml: function () { return S ? pageHtml() : ''; },
    csvText: function () { return S ? linksCsv() : ''; },
    back: function () { return S ? go(-1) : false; },                // the selection before this one
    forward: function () { return S ? go(1) : false; },
    home: function () { return S ? goHome() : false; },              // the root object
    reset: function () { if (S) { resetAll(); } },                   // nothing selected, no search, the whole graph in view
    sectionCsv: function (kind) { var f = S ? sectionFile(kind) : null; return f ? f.text : ''; },      // the text a section's Download saves
    sectionFile: function (kind) { return S ? sectionFile(kind) : null; },                              // the same with its file name: {name, type, text}
    closeEnlarged: function () { if (S) { closeZoom(true); } },
    expand: function (id, dir) { if (S && F && own(F.raw, str(id))) { expandNode(str(id), dir === 'up' ? 'up' : 'down'); return true; } return false; },   // large lineage: draw the hidden neighbours of an object
    show: function (id) { if (S && F && own(F.raw, str(id))) { showObject(str(id)); return true; } return false; },                              // ...draw one object and the way to it from the root
    path: function (a, b) { if (S && F && own(F.raw, str(a)) && own(F.raw, str(b))) { setPath(str(a), str(b)); return !!F.st.path; } return false; },
    levels: function (n) { if (S && F) { F.st.depth = Math.max(1, +n || START_LEVELS); F.st.all = false; redraw(); } },
    openLevel: function (lv) { if (S && F) { F.st.open[lv] = true; redraw(); } },
    allObjectsCsv: function () { return S && F ? fullObjectsCsv() : ''; },
    allLinksCsv: function () { return S && F ? fullLinksCsv() : ''; },
    state: function () {
      if (!S) { return null; }
      var act = [], i;
      for (i = 0; i < S.model.nodes.length; i++) { if (S.model.nodes[i].el.classList.contains('is-active')) { act.push(S.model.nodes[i].id); } }
      return { slice: F ? S.model.meta.slice : null, nodes: S.model.nodes.length, links: S.model.pairs.length, theme: S.theme, motion: S.motion, zoom: S.view.k, view: { x: S.view.x, y: S.view.y, k: S.view.k }, minimap: minimapShown(), active: act, history: { index: S.hist.i, length: S.hist.list.length }, enlarged: S.zoom ? S.zoom.spec.title : null,
        selected: !S.sel ? null : (S.sel.type === 'node' ? { type: 'node', id: S.model.nodes[S.sel.idx].id }
          : { type: 'link', source: S.model.nodes[S.model.pairs[S.sel.idx].s].id, target: S.model.nodes[S.model.pairs[S.sel.idx].t].id }) };
    }
  };
  window.LineageView = api;

  function boot() {
    var holder = document.getElementById('lineage-data'), root = document.getElementById('lineage-app'), data;
    if (!holder) { return; }
    if (!root) { root = document.createElement('div'); root.id = 'lineage-app'; document.body.appendChild(root); }
    try { data = JSON.parse(holder.textContent || '{}'); }
    catch (e) {
      root.appendChild(h('p', { style: 'padding:20px', role: 'alert', text: 'The lineage data in this file could not be read, so the graph cannot be drawn.' }));
      document.documentElement.setAttribute('data-lv-ready', '0');
      return;
    }
    mount(root, data);
  }
  if (document.readyState === 'loading') { document.addEventListener('DOMContentLoaded', boot); } else { boot(); }
})();
