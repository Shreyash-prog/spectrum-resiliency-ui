/* Spectrum Data Analysis Agent - scripted visual templates (D3 v7), v5.8.
 * DAA_VISUALS.mount(stageEl, {template, data, options, theme, title}) draws one template into the stage and redraws on
 * resize. Data shapes (prepared server side by app/visuals/handoff.py):
 *   category_value  [{category, group, value}]      time_value  same, category is a date / period string
 *   ranges          [{category, start, end, group}]  pairs       [{source, target, value}]
 *   distribution    [{group, values: [..]}]          multi       [{facet, category, value}]
 *   bullet          [{category, value, target, ranges: [lo, mid, hi]}]
 * Everything is plain SVG; no network, no globals besides DAA_VISUALS. */
(function (root) {
  'use strict';
  var T = {};

  // ------------------------------------------------------------------ helpers
  function fmt(v, kind) {
    if (v === null || v === undefined || isNaN(v)) return '';
    if (kind === 'percent') return (v * 100).toFixed(Math.abs(v) < 0.1 ? 2 : 1) + '%';
    if (kind === 'number') return d3.format(',.2~f')(v);
    if (kind === 'currency') return '$' + d3.format(',.0f')(v);
    var a = Math.abs(v);
    if (a >= 1e9) return d3.format(',.2~f')(v / 1e9) + 'B';
    if (a >= 1e6) return d3.format(',.2~f')(v / 1e6) + 'M';
    if (a >= 1e4) return d3.format(',.1~f')(v / 1e3) + 'k';
    return d3.format(',.2~f')(v);
  }
  var PARSERS = [d3.utcParse('%Y-%m-%d'), d3.utcParse('%Y-%m-%dT%H:%M:%S'), d3.utcParse('%Y-%m-%d %H:%M:%S'), d3.utcParse('%Y-%m'), d3.utcParse('%Y%m'), d3.utcParse('%Y'), d3.utcParse('%d-%b-%Y'), d3.utcParse('%d/%m/%Y'), d3.utcParse('%m/%d/%Y'), d3.utcParse('%b %Y'), d3.utcParse('%Y-W%W'), d3.utcParse('%YQ%q')];
  function parseTime(s) {
    if (s instanceof Date) return s;
    if (s === null || s === undefined) return null;
    var t = String(s).trim();
    for (var i = 0; i < PARSERS.length; i++) { var d = PARSERS[i](t.slice(0, 19)); if (d) return d; }
    var q = /^(\d{4})[- ]?Q([1-4])$/i.exec(t); if (q) return new Date(Date.UTC(+q[1], (+q[2] - 1) * 3, 1));
    var n = Date.parse(t); return isNaN(n) ? null : new Date(n);
  }
  function timeFmt(dates) {
    var span = (d3.max(dates) - d3.min(dates)) / 864e5;
    return span > 800 ? d3.utcFormat('%Y') : span > 120 ? d3.utcFormat('%b %Y') : d3.utcFormat('%d %b');
  }
  function tip(stage) {
    var el = stage.querySelector('.daa-tip');
    if (!el) { el = document.createElement('div'); el.className = 'daa-tip'; stage.appendChild(el); }
    return {
      show: function (ev, html) { el.innerHTML = html; el.style.opacity = 1; var r = stage.getBoundingClientRect(); var x = ev.clientX - r.left + 12, y = ev.clientY - r.top + 12; if (x + 290 > r.width) x -= 300; if (y + 90 > r.height) y -= 70; el.style.left = x + 'px'; el.style.top = y + 'px'; },
      hide: function () { el.style.opacity = 0; }
    };
  }
  function legend(stage, keys, color) {
    var old = stage.parentNode.querySelector('.daa-legend'); if (old) old.remove();
    if (!keys || keys.length < 2 || keys.length > 30) return 0;
    var div = document.createElement('div'); div.className = 'daa-legend';
    keys.forEach(function (k) { var s = document.createElement('span'); var i = document.createElement('i'); i.style.background = color(k); s.appendChild(i); s.appendChild(document.createTextNode(k)); div.appendChild(s); });
    stage.parentNode.insertBefore(div, stage.nextSibling);
    return div.getBoundingClientRect().height;
  }
  function wrapText(sel, width) {
    sel.each(function () { var t = d3.select(this), s = t.text(); if (!s) return; var n = Math.max(3, Math.floor(width / 6.5)); if (s.length > n) t.text(s.slice(0, n - 1) + '…'); });
  }
  function ctxFor(stage, payload, W, H) {
    var theme = payload.theme || {};
    var colors = (theme.colors && theme.colors.length) ? theme.colors : ['#0076BC', '#E8730C', '#2E9E5B', '#8A94A6', '#30B0C7', '#E6A100', '#A2845E', '#00A39B'];
    var o = payload.options || {};
    var style = theme.style || [];
    var font = style.indexOf('large_fonts') >= 0 ? 14 : 11.5;
    d3.select(stage).selectAll('svg').remove();
    var svg = d3.select(stage).append('svg').attr('width', W).attr('height', H).attr('viewBox', '0 0 ' + W + ' ' + H).style('font-size', font + 'px');
    var m = { top: 14, right: 18, bottom: 34, left: 54 };
    var cs = d3.scaleOrdinal().range(colors);
    return { svg: svg, W: W, H: H, m: m, data: payload.data || [], o: o, theme: theme, colors: colors, accent: theme.accent || colors[0], color: function (k) { return cs(k); },
             tip: tip(stage), stage: stage, fmt: function (v) { return fmt(v, o.format || 'compact'); }, font: font, labels: style.indexOf('labels') >= 0, grid: style.indexOf('no_gridlines') < 0,
             good: '#1B7F4F', bad: '#D94444', legend: function (keys) { return legend(stage, keys, cs); } };
  }
  function axes(c, g, x, y, w, h, opts) {
    opts = opts || {};
    if (c.grid && y && !opts.noGridY) g.append('g').attr('class', 'daa-grid').call(d3.axisLeft(y).ticks(5).tickSize(-w).tickFormat('')).call(function (s) { s.select('.domain').remove(); });
    if (x) { var gx = g.append('g').attr('class', 'daa-axis').attr('transform', 'translate(0,' + h + ')').call(opts.xAxis || d3.axisBottom(x).ticks(Math.max(2, Math.floor(w / 80)))); if (opts.rotate) gx.selectAll('text').attr('transform', 'rotate(-35)').style('text-anchor', 'end'); }
    if (y) g.append('g').attr('class', 'daa-axis').call(opts.yAxis || d3.axisLeft(y).ticks(5).tickFormat(c.fmt));
  }
  function uniq(a) { var s = [], seen = {}; a.forEach(function (v) { if (!seen[v]) { seen[v] = 1; s.push(v); } }); return s; }
  function kde(values, bandwidth, ticks) {
    var kern = function (k) { return function (v) { return Math.abs(v /= k) <= 1 ? 0.75 * (1 - v * v) / k : 0; }; };
    var f = kern(bandwidth);
    return ticks.map(function (t) { return [t, d3.mean(values, function (v) { return f(t - v); }) || 0]; });
  }
  function groupBy(data, key) { var m = new Map(); data.forEach(function (d) { var k = d[key] || ''; if (!m.has(k)) m.set(k, []); m.get(k).push(d); }); return m; }

  // ------------------------------------------------------------------ templates
  T.waterfall = function (c) {
    var d = c.data, o = c.o, m = { top: 18, right: 16, bottom: 56, left: 60 }, w = c.W - m.left - m.right, h = c.H - m.top - m.bottom;
    var run = 0, bars = [];
    d.forEach(function (p, i) {
      var isTotal = /^(total|start|end|opening|closing|begin|final)/i.test(p.category) || (o.totals_at && o.totals_at.indexOf(p.category) >= 0);
      if (isTotal && i > 0 && !o.values_are_totals) { bars.push({ c: p.category, y0: 0, y1: run, v: run, total: true }); return; }
      if (isTotal) { run = p.value; bars.push({ c: p.category, y0: 0, y1: p.value, v: p.value, total: true }); return; }
      var y0 = run, y1 = run + p.value; run = y1;
      bars.push({ c: p.category, y0: Math.min(y0, y1), y1: Math.max(y0, y1), v: p.value, up: p.value >= 0, link: y1 });
    });
    if (o.show_totals !== false && !bars[bars.length - 1].total) bars.push({ c: o.total_label || 'Total', y0: Math.min(0, run), y1: Math.max(0, run), v: run, total: true });
    var g = c.svg.append('g').attr('transform', 'translate(' + m.left + ',' + m.top + ')');
    var x = d3.scaleBand().domain(bars.map(function (b) { return b.c; })).range([0, w]).padding(0.3);
    var lo = d3.min(bars, function (b) { return b.y0; }), hi = d3.max(bars, function (b) { return b.y1; });
    var y = d3.scaleLinear().domain([Math.min(0, lo), hi * 1.05]).nice().range([h, 0]);
    axes(c, g, x, y, w, h, { rotate: bars.length > 6 });
    g.selectAll('.daa-axis').selectAll('text').call(wrapText, x.bandwidth() + 30);
    g.selectAll('rect.b').data(bars).enter().append('rect').attr('class', 'b').attr('x', function (b) { return x(b.c); }).attr('width', x.bandwidth())
      .attr('y', function (b) { return y(b.y1); }).attr('height', function (b) { return Math.max(1, y(b.y0) - y(b.y1)); }).attr('rx', 2)
      .attr('fill', function (b) { return b.total ? c.accent : (b.up ? c.good : c.bad); })
      .on('mousemove', function (ev, b) { c.tip.show(ev, '<b>' + b.c + '</b><br>' + (b.total ? 'total ' : 'change ') + c.fmt(b.v)); }).on('mouseleave', c.tip.hide);
    g.selectAll('line.l').data(bars.slice(0, -1)).enter().append('line').attr('class', 'l').attr('x1', function (b) { return x(b.c) + x.bandwidth(); }).attr('x2', function (b, i) { return x(bars[i + 1].c); })
      .attr('y1', function (b) { return y(b.total ? b.y1 : b.link); }).attr('y2', function (b) { return y(b.total ? b.y1 : b.link); }).attr('stroke', 'var(--muted)').attr('stroke-dasharray', '3 3');
    g.selectAll('text.v').data(bars).enter().append('text').attr('class', 'v').attr('x', function (b) { return x(b.c) + x.bandwidth() / 2; }).attr('y', function (b) { return y(b.y1) - 4; }).attr('text-anchor', 'middle').style('font-size', (c.font - 1) + 'px').attr('fill', 'var(--ink)')
      .text(function (b) { return (b.total ? '' : (b.v >= 0 ? '+' : '')) + c.fmt(b.v); });
  };

  T.bullet = function (c) {
    var d = c.data, rowH = Math.max(34, Math.min(64, (c.H - 20) / Math.max(1, d.length))), m = { top: 8, right: 24, bottom: 8, left: Math.min(180, c.W * 0.3) }, w = c.W - m.left - m.right;
    var g = c.svg.append('g').attr('transform', 'translate(' + m.left + ',' + m.top + ')');
    var row = g.selectAll('g.r').data(d).enter().append('g').attr('class', 'r').attr('transform', function (p, i) { return 'translate(0,' + i * rowH + ')'; });
    row.each(function (p) {
      var r = d3.select(this), hi = Math.max(p.ranges[2], p.value * 1.05, (p.target || 0) * 1.1), x = d3.scaleLinear().domain([0, hi]).range([0, w]), bh = rowH * 0.58, y0 = (rowH - bh) / 2;
      var shades = ['#E3EBF3', '#CBD9E8', '#B3C7DC']; if (c.theme.dark) shades = ['#1E2E47', '#26395A', '#2F456C'];
      [p.ranges[2], p.ranges[1], p.ranges[0]].forEach(function (v, i) { r.append('rect').attr('x', 0).attr('y', y0).attr('height', bh).attr('width', x(v)).attr('fill', shades[2 - i]); });
      r.append('rect').attr('x', 0).attr('y', y0 + bh * 0.3).attr('height', bh * 0.4).attr('width', x(p.value)).attr('fill', p.target && p.value < p.target * 0.9 ? c.bad : c.accent);
      if (p.target != null) r.append('line').attr('x1', x(p.target)).attr('x2', x(p.target)).attr('y1', y0 - 2).attr('y2', y0 + bh + 2).attr('stroke', 'var(--ink)').attr('stroke-width', 2.5);
      r.append('text').attr('x', -8).attr('y', rowH / 2).attr('dy', '0.35em').attr('text-anchor', 'end').attr('fill', 'var(--ink)').style('font-weight', 600).text(p.category).call(wrapText, m.left - 10);
      r.append('text').attr('x', x(p.value) + 5).attr('y', rowH / 2).attr('dy', '0.35em').attr('fill', 'var(--muted)').style('font-size', (c.font - 1) + 'px').text(c.fmt(p.value) + (p.target != null ? ' / ' + c.fmt(p.target) : ''));
      r.append('rect').attr('x', 0).attr('y', 0).attr('width', w).attr('height', rowH).attr('fill', 'transparent').on('mousemove', function (ev) { c.tip.show(ev, '<b>' + p.category + '</b><br>actual ' + c.fmt(p.value) + (p.target != null ? '<br>target ' + c.fmt(p.target) + ' (' + Math.round(p.value / p.target * 100) + '%)' : '')); }).on('mouseleave', c.tip.hide);
    });
  };

  T.calendar_heatmap = function (c) {
    var pts = c.data.map(function (p) { return { d: parseTime(p.category), v: p.value, c: p.category }; }).filter(function (p) { return p.d; });
    if (!pts.length) throw new Error('calendar heatmap needs date values in x');
    var byDay = new Map(); pts.forEach(function (p) { var k = d3.utcFormat('%Y-%m-%d')(p.d); byDay.set(k, (byDay.get(k) || 0) + p.v); });
    var years = uniq(pts.map(function (p) { return p.d.getUTCFullYear(); })).sort();
    var cell = Math.max(8, Math.min(18, Math.floor((c.W - 60) / 54))), yearH = cell * 7 + 30, m = { top: 20, left: 42 };
    var vals = Array.from(byDay.values()), color = d3.scaleSequential(c.theme.dark ? d3.interpolateViridis : d3.interpolateBlues).domain([0, d3.max(vals) || 1]);
    var g = c.svg.append('g').attr('transform', 'translate(' + m.left + ',' + m.top + ')');
    var days = ['Mon', 'Wed', 'Fri'];
    years.forEach(function (yr, yi) {
      var gy = g.append('g').attr('transform', 'translate(0,' + yi * yearH + ')');
      gy.append('text').attr('x', -34).attr('y', -6).attr('fill', 'var(--ink)').style('font-weight', 700).text(yr);
      days.forEach(function (dn, i) { gy.append('text').attr('x', -6).attr('y', (i * 2 + 1) * cell + cell * 0.75).attr('text-anchor', 'end').attr('fill', 'var(--muted)').style('font-size', '10px').text(dn); });
      var start = new Date(Date.UTC(yr, 0, 1)), end = new Date(Date.UTC(yr + 1, 0, 1));
      var all = d3.utcDays(start, end);
      gy.selectAll('rect').data(all).enter().append('rect').attr('width', cell - 1.5).attr('height', cell - 1.5).attr('rx', 2)
        .attr('x', function (dd) { return d3.utcMonday.count(d3.utcYear(dd), dd) * cell; }).attr('y', function (dd) { return ((dd.getUTCDay() + 6) % 7) * cell; })
        .attr('fill', function (dd) { var k = d3.utcFormat('%Y-%m-%d')(dd); return byDay.has(k) ? color(byDay.get(k)) : (c.theme.dark ? '#1A2940' : '#EEF3F8'); })
        .on('mousemove', function (ev, dd) { var k = d3.utcFormat('%Y-%m-%d')(dd); c.tip.show(ev, '<b>' + d3.utcFormat('%a %d %b %Y')(dd) + '</b><br>' + (byDay.has(k) ? c.fmt(byDay.get(k)) : 'no data')); }).on('mouseleave', c.tip.hide);
      d3.utcMonths(start, end).forEach(function (mo) { gy.append('text').attr('x', d3.utcMonday.count(d3.utcYear(mo), d3.utcMonday.ceil(mo)) * cell).attr('y', 7 * cell + 12).attr('fill', 'var(--muted)').style('font-size', '10px').text(d3.utcFormat('%b')(mo)); });
    });
    c.svg.attr('height', Math.max(c.H, m.top + years.length * yearH + 10));
  };

  T.bump = function (c) {
    var periods = uniq(c.data.map(function (p) { return p.category; })), groups = uniq(c.data.map(function (p) { return p.group; }));
    var pd = periods.map(function (p) { var t = parseTime(p); return { k: p, t: t }; }); if (pd.every(function (x) { return x.t; })) pd.sort(function (a, b) { return a.t - b.t; }); periods = pd.map(function (x) { return x.k; });
    var ranks = new Map(); periods.forEach(function (p) { var rows = c.data.filter(function (d) { return d.category === p; }).sort(function (a, b) { return b.value - a.value; }); rows.forEach(function (r, i) { ranks.set(p + '\u0001' + r.group, { rank: i + 1, v: r.value }); }); });
    var top = c.o.top || 10; var keep = groups.filter(function (g) { return periods.some(function (p) { var r = ranks.get(p + '\u0001' + g); return r && r.rank <= top; }); });
    var m = { top: 16, right: Math.min(160, c.W * 0.25), bottom: 36, left: 40 }, w = c.W - m.left - m.right, h = c.H - m.top - m.bottom;
    var g = c.svg.append('g').attr('transform', 'translate(' + m.left + ',' + m.top + ')');
    var x = d3.scalePoint().domain(periods).range([0, w]).padding(0.3), y = d3.scaleLinear().domain([1, Math.min(top, groups.length) + 0.5]).range([0, h]);
    var timed = pd.every(function (q) { return q.t; }), tf = timed ? timeFmt(pd.map(function (q) { return q.t; })) : null;
    axes(c, g, x, null, w, h, { rotate: periods.length > 8, xAxis: d3.axisBottom(x).tickValues(periods.filter(function (k, i) { return i % Math.ceil(periods.length / Math.max(2, Math.floor(w / 70))) === 0; })).tickFormat(function (k) { return tf ? tf(parseTime(k)) : k; }) });
    g.append('g').attr('class', 'daa-axis').call(d3.axisLeft(y).ticks(Math.min(top, 10)).tickFormat(function (v) { return Number.isInteger(v) ? '#' + v : ''; }));
    var line = d3.line().x(function (p) { return x(p.p); }).y(function (p) { return y(p.r); }).curve(d3.curveMonotoneX).defined(function (p) { return p.r != null; });
    keep.forEach(function (gname) {
      var pts = periods.map(function (p) { var r = ranks.get(p + '\u0001' + gname); return { p: p, r: r && r.rank <= top ? r.rank : null, v: r && r.v }; });
      g.append('path').datum(pts).attr('d', line).attr('fill', 'none').attr('stroke', c.color(gname)).attr('stroke-width', 2.5).attr('opacity', 0.9);
      g.selectAll('circle.' + 'p').data(pts.filter(function (p) { return p.r; })).enter().append('circle').attr('cx', function (p) { return x(p.p); }).attr('cy', function (p) { return y(p.r); }).attr('r', 5).attr('fill', c.color(gname)).attr('stroke', 'var(--bg)').attr('stroke-width', 1.5)
        .on('mousemove', function (ev, p) { c.tip.show(ev, '<b>' + gname + '</b><br>' + p.p + ': #' + p.r + ' (' + c.fmt(p.v) + ')'); }).on('mouseleave', c.tip.hide);
      var last = pts.slice().reverse().find(function (p) { return p.r; }); if (last) g.append('text').attr('x', x(last.p) + 9).attr('y', y(last.r)).attr('dy', '0.35em').attr('fill', c.color(gname)).style('font-size', (c.font - 1) + 'px').text(gname).call(wrapText, m.right - 12);
    });
  };

  T.slope = function (c) {
    var periods = uniq(c.data.map(function (p) { return p.category; })); if (periods.length < 2) throw new Error('slope chart needs two periods in x (found ' + periods.length + ')');
    var pA = periods[0], pB = periods[periods.length - 1], groups = uniq(c.data.map(function (p) { return p.group; }));
    var m = { top: 24, right: Math.min(170, c.W * 0.28), bottom: 30, left: Math.min(170, c.W * 0.28) }, w = c.W - m.left - m.right, h = c.H - m.top - m.bottom;
    var g = c.svg.append('g').attr('transform', 'translate(' + m.left + ',' + m.top + ')');
    var rows = groups.map(function (gr) { var a = c.data.find(function (d) { return d.category === pA && d.group === gr; }), b = c.data.find(function (d) { return d.category === pB && d.group === gr; }); return { g: gr, a: a ? a.value : null, b: b ? b.value : null }; }).filter(function (r) { return r.a != null && r.b != null; });
    var y = d3.scaleLinear().domain(d3.extent(rows.flatMap(function (r) { return [r.a, r.b]; }))).nice().range([h, 0]);
    [[0, pA], [w, pB]].forEach(function (s) { g.append('line').attr('x1', s[0]).attr('x2', s[0]).attr('y1', 0).attr('y2', h).attr('stroke', 'var(--line)'); g.append('text').attr('x', s[0]).attr('y', -8).attr('text-anchor', 'middle').attr('fill', 'var(--ink)').style('font-weight', 700).text(s[1]); });
    rows.forEach(function (r) {
      var up = r.b >= r.a, col = rows.length > 8 ? (up ? c.good : c.bad) : c.color(r.g);
      g.append('line').attr('x1', 0).attr('x2', w).attr('y1', y(r.a)).attr('y2', y(r.b)).attr('stroke', col).attr('stroke-width', 2).attr('opacity', 0.85)
        .on('mousemove', function (ev) { c.tip.show(ev, '<b>' + r.g + '</b><br>' + pA + ': ' + c.fmt(r.a) + '<br>' + pB + ': ' + c.fmt(r.b) + ' (' + (up ? '+' : '') + fmt((r.b - r.a) / (Math.abs(r.a) || 1), 'percent') + ')'); }).on('mouseleave', c.tip.hide);
      g.append('circle').attr('cx', 0).attr('cy', y(r.a)).attr('r', 4).attr('fill', col); g.append('circle').attr('cx', w).attr('cy', y(r.b)).attr('r', 4).attr('fill', col);
      g.append('text').attr('x', -8).attr('y', y(r.a)).attr('dy', '0.35em').attr('text-anchor', 'end').attr('fill', 'var(--ink)').style('font-size', (c.font - 1) + 'px').text(r.g + ' ' + c.fmt(r.a)).call(wrapText, m.left - 10);
      g.append('text').attr('x', w + 8).attr('y', y(r.b)).attr('dy', '0.35em').attr('fill', 'var(--ink)').style('font-size', (c.font - 1) + 'px').text(c.fmt(r.b) + ' ' + r.g).call(wrapText, m.right - 10);
    });
  };

  T.dumbbell = function (c) {
    var d = c.data.map(function (p) { return { c: p.category, a: +p.start, b: +p.end, g: p.group }; }).filter(function (p) { return !isNaN(p.a) && !isNaN(p.b); });
    var srt = c.o.sort || 'end_desc'; if (srt === 'end_desc') d.sort(function (x, y) { return y.b - x.b; }); else if (srt === 'gap_desc') d.sort(function (x, y) { return Math.abs(y.b - y.a) - Math.abs(x.b - x.a); });
    var m = { top: 10, right: 30, bottom: 34, left: Math.min(200, c.W * 0.32) }, w = c.W - m.left - m.right, h = c.H - m.top - m.bottom;
    var g = c.svg.append('g').attr('transform', 'translate(' + m.left + ',' + m.top + ')');
    var y = d3.scaleBand().domain(d.map(function (p) { return p.c; })).range([0, h]).padding(0.4), x = d3.scaleLinear().domain(d3.extent(d.flatMap(function (p) { return [p.a, p.b]; }))).nice().range([0, w]);
    g.append('g').attr('class', 'daa-grid').call(d3.axisBottom(x).ticks(6).tickSize(h).tickFormat('')).call(function (s) { s.select('.domain').remove(); });
    g.append('g').attr('class', 'daa-axis').attr('transform', 'translate(0,' + h + ')').call(d3.axisBottom(x).ticks(6).tickFormat(c.fmt));
    g.append('g').attr('class', 'daa-axis').call(d3.axisLeft(y)).selectAll('text').call(wrapText, m.left - 12);
    var row = g.selectAll('g.r').data(d).enter().append('g');
    row.append('line').attr('x1', function (p) { return x(p.a); }).attr('x2', function (p) { return x(p.b); }).attr('y1', function (p) { return y(p.c) + y.bandwidth() / 2; }).attr('y2', function (p) { return y(p.c) + y.bandwidth() / 2; }).attr('stroke', 'var(--line)').attr('stroke-width', 3);
    row.append('circle').attr('cx', function (p) { return x(p.a); }).attr('cy', function (p) { return y(p.c) + y.bandwidth() / 2; }).attr('r', 6).attr('fill', c.colors[1] || '#E8622A');
    row.append('circle').attr('cx', function (p) { return x(p.b); }).attr('cy', function (p) { return y(p.c) + y.bandwidth() / 2; }).attr('r', 6).attr('fill', c.accent);
    row.append('rect').attr('x', 0).attr('y', function (p) { return y(p.c); }).attr('width', w).attr('height', y.bandwidth()).attr('fill', 'transparent').on('mousemove', function (ev, p) { c.tip.show(ev, '<b>' + p.c + '</b><br>' + (c.o.start_label || 'start') + ' ' + c.fmt(p.a) + ' → ' + (c.o.end_label || 'end') + ' ' + c.fmt(p.b) + '<br>change ' + (p.b - p.a >= 0 ? '+' : '') + c.fmt(p.b - p.a)); }).on('mouseleave', c.tip.hide);
    c.legend([c.o.start_label || 'start', c.o.end_label || 'end'].map(String));
    var lg = c.stage.parentNode.querySelector('.daa-legend'); if (lg) { var sp = lg.querySelectorAll('span i'); if (sp[0]) sp[0].style.background = c.colors[1] || '#E8622A'; if (sp[1]) sp[1].style.background = c.accent; }
  };

  T.lollipop = function (c) {
    var d = c.data.slice().sort(function (a, b) { return b.value - a.value; }).slice(0, c.o.top || 30);
    var m = { top: 8, right: 50, bottom: 30, left: Math.min(220, c.W * 0.34) }, w = c.W - m.left - m.right, h = c.H - m.top - m.bottom;
    var g = c.svg.append('g').attr('transform', 'translate(' + m.left + ',' + m.top + ')');
    var y = d3.scaleBand().domain(d.map(function (p) { return p.category; })).range([0, h]).padding(0.35), x = d3.scaleLinear().domain([Math.min(0, d3.min(d, function (p) { return p.value; })), d3.max(d, function (p) { return p.value; }) || 1]).nice().range([0, w]);
    g.append('g').attr('class', 'daa-grid').call(d3.axisBottom(x).ticks(5).tickSize(h).tickFormat('')).call(function (s) { s.select('.domain').remove(); });
    g.append('g').attr('class', 'daa-axis').attr('transform', 'translate(0,' + h + ')').call(d3.axisBottom(x).ticks(5).tickFormat(c.fmt));
    g.append('g').attr('class', 'daa-axis').call(d3.axisLeft(y)).selectAll('text').call(wrapText, m.left - 12);
    var groups = uniq(d.map(function (p) { return p.group; })).filter(Boolean);
    g.selectAll('line.s').data(d).enter().append('line').attr('x1', x(0)).attr('x2', function (p) { return x(p.value); }).attr('y1', function (p) { return y(p.category) + y.bandwidth() / 2; }).attr('y2', function (p) { return y(p.category) + y.bandwidth() / 2; }).attr('stroke', function (p) { return groups.length ? c.color(p.group) : c.accent; }).attr('stroke-width', 2).attr('opacity', 0.7);
    g.selectAll('circle').data(d).enter().append('circle').attr('cx', function (p) { return x(p.value); }).attr('cy', function (p) { return y(p.category) + y.bandwidth() / 2; }).attr('r', Math.min(7, y.bandwidth() / 2 + 1)).attr('fill', function (p) { return groups.length ? c.color(p.group) : c.accent; })
      .on('mousemove', function (ev, p) { c.tip.show(ev, '<b>' + p.category + '</b>' + (p.group ? ' · ' + p.group : '') + '<br>' + c.fmt(p.value)); }).on('mouseleave', c.tip.hide);
    g.selectAll('text.v').data(d).enter().append('text').attr('x', function (p) { return x(p.value) + 10; }).attr('y', function (p) { return y(p.category) + y.bandwidth() / 2; }).attr('dy', '0.35em').attr('fill', 'var(--muted)').style('font-size', (c.font - 1) + 'px').text(function (p) { return c.fmt(p.value); });
    if (groups.length > 1) c.legend(groups);
  };

  T.small_multiples = function (c) {
    var facets = uniq(c.data.map(function (p) { return p.facet; })), cols = Math.max(1, Math.min(c.o.columns || 4, facets.length)), rows = Math.ceil(facets.length / cols);
    var cats = uniq(c.data.map(function (p) { return p.category; })); var timed = cats.every(function (k) { return parseTime(k); }); if (timed) cats.sort(function (a, b) { return parseTime(a) - parseTime(b); });
    var pw = c.W / cols, ph = Math.max(110, (c.H - 10) / rows), m = { top: 22, right: 10, bottom: 22, left: 40 }, w = pw - m.left - m.right, h = ph - m.top - m.bottom;
    var shared = c.o.shared_y !== false, ymax = d3.max(c.data, function (p) { return p.value; }) || 1, ymin = Math.min(0, d3.min(c.data, function (p) { return p.value; }));
    var kind = c.o.kind || (timed ? 'line' : 'bar');
    facets.forEach(function (f, i) {
      var fd = c.data.filter(function (p) { return p.facet === f; }), byCat = new Map(fd.map(function (p) { return [p.category, p.value]; }));
      var g = c.svg.append('g').attr('transform', 'translate(' + ((i % cols) * pw + m.left) + ',' + (Math.floor(i / cols) * ph + m.top) + ')');
      g.append('text').attr('x', 0).attr('y', -8).attr('fill', 'var(--ink)').style('font-weight', 700).style('font-size', (c.font) + 'px').text(f).call(wrapText, w);
      var y = d3.scaleLinear().domain([ymin, shared ? ymax : (d3.max(fd, function (p) { return p.value; }) || 1)]).nice().range([h, 0]);
      g.append('g').attr('class', 'daa-axis').call(d3.axisLeft(y).ticks(3).tickFormat(c.fmt)).selectAll('text').style('font-size', '9.5px');
      if (kind === 'bar') {
        var x = d3.scaleBand().domain(cats).range([0, w]).padding(0.2);
        g.selectAll('rect').data(cats).enter().append('rect').attr('x', function (k) { return x(k); }).attr('width', x.bandwidth()).attr('y', function (k) { return y(Math.max(0, byCat.get(k) || 0)); }).attr('height', function (k) { return Math.abs(y(byCat.get(k) || 0) - y(0)); }).attr('fill', c.color(f))
          .on('mousemove', function (ev, k) { c.tip.show(ev, '<b>' + f + '</b><br>' + k + ': ' + c.fmt(byCat.get(k))); }).on('mouseleave', c.tip.hide);
        g.append('g').attr('class', 'daa-axis').attr('transform', 'translate(0,' + h + ')').call(d3.axisBottom(x).tickValues(cats.filter(function (k, j) { return j % Math.ceil(cats.length / 4) === 0; }))).selectAll('text').style('font-size', '9.5px');
      } else {
        var xs = d3.scalePoint().domain(cats).range([0, w]);
        var pts = cats.map(function (k) { return { k: k, v: byCat.has(k) ? byCat.get(k) : null }; });
        var line = d3.line().defined(function (p) { return p.v != null; }).x(function (p) { return xs(p.k); }).y(function (p) { return y(p.v); }).curve(d3.curveMonotoneX);
        var area = d3.area().defined(function (p) { return p.v != null; }).x(function (p) { return xs(p.k); }).y0(y(0)).y1(function (p) { return y(p.v); }).curve(d3.curveMonotoneX);
        g.append('path').datum(pts).attr('d', area).attr('fill', c.color(f)).attr('opacity', 0.12);
        g.append('path').datum(pts).attr('d', line).attr('fill', 'none').attr('stroke', c.color(f)).attr('stroke-width', 2);
        g.append('g').attr('class', 'daa-axis').attr('transform', 'translate(0,' + h + ')').call(d3.axisBottom(xs).tickValues([cats[0], cats[Math.floor(cats.length / 2)], cats[cats.length - 1]]).tickFormat(function (k) { var t = parseTime(k); return t ? timeFmt(cats.map(parseTime))(t) : k; })).selectAll('text').style('font-size', '9.5px');
        g.append('rect').attr('width', w).attr('height', h).attr('fill', 'transparent').on('mousemove', function (ev) { var mx = d3.pointer(ev)[0], k = cats[Math.max(0, Math.min(cats.length - 1, Math.round(mx / (w / Math.max(1, cats.length - 1)))))]; c.tip.show(ev, '<b>' + f + '</b><br>' + k + ': ' + c.fmt(byCat.get(k))); }).on('mouseleave', c.tip.hide);
      }
    });
    c.svg.attr('height', Math.max(c.H, rows * ph + 10));
  };

  T.network = function (c) {
    var links = c.data.map(function (p) { return { source: p.source, target: p.target, value: +p.value || 1 }; }), ids = uniq(links.flatMap(function (l) { return [l.source, l.target]; }));
    var deg = {}; links.forEach(function (l) { deg[l.source] = (deg[l.source] || 0) + l.value; deg[l.target] = (deg[l.target] || 0) + l.value; });
    var nodes = ids.map(function (id) { return { id: id, w: deg[id] || 1, grp: c.o.group_by_prefix ? String(id).split(/[._:/]/)[0] : '' }; });
    var r = d3.scaleSqrt().domain([1, d3.max(nodes, function (n) { return n.w; }) || 1]).range([4, 18]), lw = d3.scaleLinear().domain([0, d3.max(links, function (l) { return l.value; }) || 1]).range([0.8, 5]);
    var g = c.svg.append('g');
    var defs = c.svg.append('defs'); defs.append('marker').attr('id', 'arr').attr('viewBox', '0 -5 10 10').attr('refX', 16).attr('markerWidth', 9).attr('markerHeight', 9).attr('markerUnits', 'userSpaceOnUse').attr('orient', 'auto').append('path').attr('d', 'M0,-5L10,0L0,5').attr('fill', 'var(--muted)');
    var link = g.append('g').selectAll('line').data(links).enter().append('line').attr('stroke', 'var(--muted)').attr('stroke-opacity', 0.5).attr('stroke-width', function (l) { return lw(l.value); }).attr('marker-end', c.o.directed !== false ? 'url(#arr)' : null);
    var node = g.append('g').selectAll('g').data(nodes).enter().append('g').style('cursor', 'grab');
    node.append('circle').attr('r', function (n) { return r(n.w); }).attr('fill', function (n) { return n.grp ? c.color(n.grp) : c.accent; }).attr('stroke', 'var(--bg)').attr('stroke-width', 1.5);
    node.append('text').attr('x', function (n) { return r(n.w) + 3; }).attr('y', 4).style('font-size', (c.font - 1.5) + 'px').attr('fill', 'var(--ink)').text(function (n) { return nodes.length > 60 && n.w < (d3.quantile(nodes.map(function (x) { return x.w; }).sort(d3.ascending), 0.7) || 0) ? '' : n.id; });
    node.on('mousemove', function (ev, n) { c.tip.show(ev, '<b>' + n.id + '</b><br>links: ' + links.filter(function (l) { return l.source.id === n.id || l.target.id === n.id; }).length + ', weight ' + c.fmt(n.w)); }).on('mouseleave', c.tip.hide);
    var dist0 = Math.max(70, Math.min(220, Math.min(c.W, c.H) / (Math.sqrt(nodes.length) * 1.6)));
    var sim = d3.forceSimulation(nodes).force('link', d3.forceLink(links).id(function (n) { return n.id; }).distance(function (l) { return dist0 + 30 / Math.sqrt(l.value); })).force('charge', d3.forceManyBody().strength(nodes.length < 30 ? -420 : -160)).force('center', d3.forceCenter(c.W / 2, c.H / 2)).force('collide', d3.forceCollide(function (n) { return r(n.w) + 6; }));
    sim.stop(); for (var k = 0; k < 160; k++) sim.tick();
    sim.on('tick', function () { link.attr('x1', function (l) { return l.source.x; }).attr('y1', function (l) { return l.source.y; }).attr('x2', function (l) { return l.target.x; }).attr('y2', function (l) { return l.target.y; }); node.attr('transform', function (n) { n.x = Math.max(12, Math.min(c.W - 12, n.x)); n.y = Math.max(12, Math.min(c.H - 12, n.y)); return 'translate(' + n.x + ',' + n.y + ')'; }); });
    sim.alpha(0.05).restart();
    node.call(d3.drag().on('start', function (ev, n) { if (!ev.active) sim.alphaTarget(0.3).restart(); n.fx = n.x; n.fy = n.y; }).on('drag', function (ev, n) { n.fx = ev.x; n.fy = ev.y; }).on('end', function (ev, n) { if (!ev.active) sim.alphaTarget(0); n.fx = null; n.fy = null; }));
    node.on('click', function (ev, n) { var nb = new Set([n.id]); links.forEach(function (l) { if (l.source.id === n.id) nb.add(l.target.id); if (l.target.id === n.id) nb.add(l.source.id); }); node.attr('opacity', function (x) { return nb.has(x.id) ? 1 : 0.15; }); link.attr('stroke-opacity', function (l) { return l.source.id === n.id || l.target.id === n.id ? 0.9 : 0.08; }); });
    c.svg.on('dblclick', function () { node.attr('opacity', 1); link.attr('stroke-opacity', 0.5); });
    var grps = uniq(nodes.map(function (n) { return n.grp; })).filter(Boolean); if (grps.length > 1) c.legend(grps);
  };

  T.chord = function (c) {
    var names = uniq(c.data.flatMap(function (p) { return [p.source, p.target]; })).slice(0, 40), idx = new Map(names.map(function (n, i) { return [n, i]; }));
    var mat = names.map(function () { return names.map(function () { return 0; }); });
    c.data.forEach(function (p) { if (idx.has(p.source) && idx.has(p.target)) mat[idx.get(p.source)][idx.get(p.target)] += +p.value || 0; });
    var R = Math.min(c.W, c.H) / 2 - 60, inner = R - 16, g = c.svg.append('g').attr('transform', 'translate(' + c.W / 2 + ',' + c.H / 2 + ')');
    var chord = d3.chordDirected().padAngle(0.04).sortSubgroups(d3.descending)(mat), arc = d3.arc().innerRadius(inner).outerRadius(R), ribbon = d3.ribbonArrow().radius(inner - 2).padAngle(0.01);
    var grp = g.append('g').selectAll('g').data(chord.groups).enter().append('g');
    grp.append('path').attr('d', arc).attr('fill', function (d) { return c.color(names[d.index]); }).attr('stroke', 'var(--bg)');
    grp.append('text').each(function (d) { d.angle = (d.startAngle + d.endAngle) / 2; }).attr('dy', '0.35em').attr('transform', function (d) { return 'rotate(' + (d.angle * 180 / Math.PI - 90) + ') translate(' + (R + 6) + ') ' + (d.angle > Math.PI ? 'rotate(180)' : ''); }).attr('text-anchor', function (d) { return d.angle > Math.PI ? 'end' : null; }).style('font-size', (c.font - 1) + 'px').attr('fill', 'var(--ink)').text(function (d) { return names[d.index]; });
    g.append('g').attr('fill-opacity', 0.65).selectAll('path').data(chord).enter().append('path').attr('d', ribbon).attr('fill', function (d) { return c.color(names[d.source.index]); }).attr('stroke', 'var(--bg)').attr('stroke-width', 0.5)
      .on('mousemove', function (ev, d) { c.tip.show(ev, '<b>' + names[d.source.index] + '</b> → ' + names[d.target.index] + '<br>' + c.fmt(d.source.value)); d3.select(this).attr('fill-opacity', 1); }).on('mouseleave', function () { c.tip.hide(); d3.select(this).attr('fill-opacity', null); });
  };

  T.gantt = function (c) {
    var d = c.data.map(function (p) { return { c: p.category, a: parseTime(p.start), b: parseTime(p.end), g: p.group, ra: p.start, rb: p.end }; }).filter(function (p) { return p.a && p.b; });
    if (!d.length) throw new Error('gantt needs date/time values in start and end');
    var groupField = c.o.group ? true : d.some(function (p) { return p.g; });
    d.sort(function (x, y) { return x.a - y.a; });
    var m = { top: 10, right: 20, bottom: 34, left: Math.min(220, c.W * 0.32) }, w = c.W - m.left - m.right, rowH = Math.max(16, Math.min(32, (c.H - m.top - m.bottom) / d.length)), h = rowH * d.length;
    var g = c.svg.append('g').attr('transform', 'translate(' + m.left + ',' + m.top + ')');
    var x = d3.scaleUtc().domain([d3.min(d, function (p) { return p.a; }), d3.max(d, function (p) { return p.b; })]).range([0, w]), y = d3.scaleBand().domain(d.map(function (p, i) { return p.c + '#' + i; })).range([0, h]).padding(0.25);
    g.append('g').attr('class', 'daa-grid').call(d3.axisBottom(x).ticks(6).tickSize(h).tickFormat('')).call(function (s) { s.select('.domain').remove(); });
    g.append('g').attr('class', 'daa-axis').attr('transform', 'translate(0,' + h + ')').call(d3.axisBottom(x).ticks(Math.max(3, Math.floor(w / 90))));
    g.append('g').attr('class', 'daa-axis').call(d3.axisLeft(y).tickFormat(function (k) { return k.replace(/#\d+$/, ''); })).selectAll('text').call(wrapText, m.left - 12);
    g.selectAll('rect.bar').data(d).enter().append('rect').attr('x', function (p) { return x(p.a); }).attr('width', function (p) { return Math.max(2, x(p.b) - x(p.a)); }).attr('y', function (p, i) { return y(p.c + '#' + i); }).attr('height', y.bandwidth()).attr('rx', 3)
      .attr('fill', function (p) { return groupField && p.g ? c.color(p.g) : c.accent; }).attr('opacity', 0.9)
      .on('mousemove', function (ev, p) { var ms = p.b - p.a, dur = ms >= 864e5 * 2 ? (ms / 864e5).toFixed(1) + ' days' : ms >= 36e5 ? (ms / 36e5).toFixed(1) + ' h' : (ms / 6e4).toFixed(0) + ' min'; c.tip.show(ev, '<b>' + p.c + '</b>' + (p.g ? ' · ' + p.g : '') + '<br>' + p.ra + ' → ' + p.rb + '<br>' + dur); }).on('mouseleave', c.tip.hide);
    var now = new Date(); if (now > x.domain()[0] && now < x.domain()[1]) g.append('line').attr('x1', x(now)).attr('x2', x(now)).attr('y1', 0).attr('y2', h).attr('stroke', c.bad).attr('stroke-dasharray', '4 3');
    var groups = uniq(d.map(function (p) { return p.g; })).filter(Boolean); if (groups.length > 1) c.legend(groups);
    c.svg.attr('height', Math.max(c.H, h + m.top + m.bottom));
  };

  T.radial_bar = function (c) {
    var d = c.data.slice().sort(function (a, b) { return b.value - a.value; }).slice(0, c.o.top || 24);
    var R = Math.min(c.W, c.H) / 2 - 36, inner = R * 0.3, g = c.svg.append('g').attr('transform', 'translate(' + c.W / 2 + ',' + c.H / 2 + ')');
    var x = d3.scaleBand().domain(d.map(function (p) { return p.category; })).range([0, 2 * Math.PI]).padding(0.1), y = d3.scaleRadial().domain([0, d3.max(d, function (p) { return p.value; }) || 1]).range([inner, R]);
    var groups = uniq(d.map(function (p) { return p.group; })).filter(Boolean);
    g.selectAll('path').data(d).enter().append('path').attr('fill', function (p) { return groups.length ? c.color(p.group) : c.accent; }).attr('opacity', 0.9)
      .attr('d', d3.arc().innerRadius(inner).outerRadius(function (p) { return y(p.value); }).startAngle(function (p) { return x(p.category); }).endAngle(function (p) { return x(p.category) + x.bandwidth(); }).padAngle(0.02).padRadius(inner))
      .on('mousemove', function (ev, p) { c.tip.show(ev, '<b>' + p.category + '</b><br>' + c.fmt(p.value)); }).on('mouseleave', c.tip.hide);
    g.selectAll('g.lbl').data(d).enter().append('g').attr('text-anchor', function (p) { return (x(p.category) + x.bandwidth() / 2 + Math.PI) % (2 * Math.PI) < Math.PI ? 'end' : 'start'; })
      .attr('transform', function (p) { return 'rotate(' + ((x(p.category) + x.bandwidth() / 2) * 180 / Math.PI - 90) + ') translate(' + (y(p.value) + 6) + ',0)'; })
      .append('text').attr('transform', function (p) { return (x(p.category) + x.bandwidth() / 2 + Math.PI) % (2 * Math.PI) < Math.PI ? 'rotate(180)' : 'rotate(0)'; }).attr('dy', '0.35em').style('font-size', (c.font - 1.5) + 'px').attr('fill', 'var(--ink)').text(function (p) { return p.category; }).call(wrapText, 70);
    [0.33, 0.66, 1].forEach(function (f) { var v = y.domain()[1] * f; g.append('circle').attr('r', y(v)).attr('fill', 'none').attr('stroke', 'var(--line)').attr('stroke-dasharray', '2 3'); g.append('text').attr('y', -y(v) - 2).attr('text-anchor', 'middle').style('font-size', '9.5px').attr('fill', 'var(--muted)').text(c.fmt(v)); });
    if (groups.length > 1) c.legend(groups);
  };

  T.beeswarm = function (c) {
    var groups = c.data, m = { top: 10, right: 20, bottom: 34, left: Math.min(160, c.W * 0.26) }, w = c.W - m.left - m.right, h = c.H - m.top - m.bottom;
    var all = groups.flatMap(function (g) { return g.values; }), x = d3.scaleLinear().domain(d3.extent(all)).nice().range([0, w]), y = d3.scaleBand().domain(groups.map(function (g) { return g.group; })).range([0, h]).padding(0.1);
    var g = c.svg.append('g').attr('transform', 'translate(' + m.left + ',' + m.top + ')');
    g.append('g').attr('class', 'daa-grid').call(d3.axisBottom(x).ticks(6).tickSize(h).tickFormat('')).call(function (s) { s.select('.domain').remove(); });
    g.append('g').attr('class', 'daa-axis').attr('transform', 'translate(0,' + h + ')').call(d3.axisBottom(x).ticks(6).tickFormat(c.fmt));
    g.append('g').attr('class', 'daa-axis').call(d3.axisLeft(y)).selectAll('text').call(wrapText, m.left - 12);
    var r = all.length > 2000 ? 2 : all.length > 600 ? 3 : 4.5;
    groups.forEach(function (gr) {
      var vals = gr.values.length > 3000 ? gr.values.filter(function (v, i) { return i % Math.ceil(gr.values.length / 3000) === 0; }) : gr.values;
      var pts = vals.map(function (v) { return { v: v, x: x(v), y: y(gr.group) + y.bandwidth() / 2 }; });
      var sim = d3.forceSimulation(pts).force('x', d3.forceX(function (p) { return x(p.v); }).strength(1)).force('y', d3.forceY(y(gr.group) + y.bandwidth() / 2).strength(0.08)).force('collide', d3.forceCollide(r + 0.6)).stop();
      for (var i = 0; i < 80; i++) sim.tick();
      var lo = y(gr.group) + r, hi = y(gr.group) + y.bandwidth() - r;
      g.append('g').selectAll('circle').data(pts).enter().append('circle').attr('cx', function (p) { return p.x; }).attr('cy', function (p) { return Math.max(lo, Math.min(hi, p.y)); }).attr('r', r).attr('fill', c.color(gr.group)).attr('opacity', 0.75)
        .on('mousemove', function (ev, p) { c.tip.show(ev, '<b>' + gr.group + '</b><br>' + c.fmt(p.v)); }).on('mouseleave', c.tip.hide);
      var med = d3.median(gr.values); g.append('line').attr('x1', x(med)).attr('x2', x(med)).attr('y1', y(gr.group)).attr('y2', y(gr.group) + y.bandwidth()).attr('stroke', 'var(--ink)').attr('stroke-width', 1.5).attr('stroke-dasharray', '3 2');
    });
  };

  T.streamgraph = function (c) {
    var cats = uniq(c.data.map(function (p) { return p.category; })), groups = uniq(c.data.map(function (p) { return p.group; }));
    var timed = cats.every(function (k) { return parseTime(k); }); if (timed) cats.sort(function (a, b) { return parseTime(a) - parseTime(b); });
    var byKey = new Map(c.data.map(function (p) { return [p.category + '\u0001' + p.group, p.value]; }));
    var rows = cats.map(function (k) { var o = { k: k }; groups.forEach(function (g) { o[g] = byKey.get(k + '\u0001' + g) || 0; }); return o; });
    var series = d3.stack().keys(groups).offset(c.o.offset === 'wiggle' ? d3.stackOffsetWiggle : c.o.offset === 'expand' ? d3.stackOffsetExpand : d3.stackOffsetSilhouette).order(d3.stackOrderInsideOut)(rows);
    var m = { top: 10, right: 20, bottom: 34, left: 50 }, w = c.W - m.left - m.right, h = c.H - m.top - m.bottom, g = c.svg.append('g').attr('transform', 'translate(' + m.left + ',' + m.top + ')');
    var x = d3.scalePoint().domain(cats).range([0, w]), y = d3.scaleLinear().domain([d3.min(series, function (s) { return d3.min(s, function (p) { return p[0]; }); }), d3.max(series, function (s) { return d3.max(s, function (p) { return p[1]; }); })]).range([h, 0]);
    var area = d3.area().x(function (p) { return x(p.data.k); }).y0(function (p) { return y(p[0]); }).y1(function (p) { return y(p[1]); }).curve(d3.curveBasis);
    g.selectAll('path').data(series).enter().append('path').attr('d', area).attr('fill', function (s) { return c.color(s.key); }).attr('opacity', 0.9)
      .on('mousemove', function (ev, s) { var mx = d3.pointer(ev)[0], i = Math.max(0, Math.min(cats.length - 1, Math.round(mx / (w / Math.max(1, cats.length - 1))))); c.tip.show(ev, '<b>' + s.key + '</b><br>' + cats[i] + ': ' + c.fmt(rows[i][s.key])); d3.select(this).attr('opacity', 1); }).on('mouseleave', function () { c.tip.hide(); d3.select(this).attr('opacity', 0.9); });
    var ticks = cats.filter(function (k, i) { return i % Math.ceil(cats.length / Math.max(2, Math.floor(w / 90))) === 0; });
    g.append('g').attr('class', 'daa-axis').attr('transform', 'translate(0,' + h + ')').call(d3.axisBottom(x).tickValues(ticks).tickFormat(function (k) { var t = parseTime(k); return timed && t ? timeFmt(cats.map(parseTime))(t) : k; }));
    c.legend(groups);
  };

  function densities(c, groups) {
    var all = groups.flatMap(function (g) { return g.values; }), ext = d3.extent(all), ticks = d3.range(ext[0], ext[1] + (ext[1] - ext[0]) / 60, (ext[1] - ext[0]) / 60 || 1);
    var bw = +c.o.bandwidth || ((ext[1] - ext[0]) / 25) || 1;
    return { ext: ext, ticks: ticks, dens: groups.map(function (g) { return { group: g.group, n: g.values.length, med: d3.median(g.values), d: kde(g.values, bw, ticks) }; }) };
  }

  T.violin = function (c) {
    var D = densities(c, c.data), m = { top: 10, right: 20, bottom: 34, left: 54 }, w = c.W - m.left - m.right, h = c.H - m.top - m.bottom, g = c.svg.append('g').attr('transform', 'translate(' + m.left + ',' + m.top + ')');
    var x = d3.scaleBand().domain(D.dens.map(function (d) { return d.group; })).range([0, w]).padding(0.15), y = d3.scaleLinear().domain(D.ext).nice().range([h, 0]);
    var maxD = d3.max(D.dens, function (d) { return d3.max(d.d, function (p) { return p[1]; }); }) || 1, xn = d3.scaleLinear().domain([-maxD, maxD]).range([0, x.bandwidth()]);
    axes(c, g, x, y, w, h, { rotate: D.dens.length > 6 });
    var area = d3.area().x0(function (p) { return xn(-p[1]); }).x1(function (p) { return xn(p[1]); }).y(function (p) { return y(p[0]); }).curve(d3.curveCatmullRom);
    D.dens.forEach(function (d) {
      var gg = g.append('g').attr('transform', 'translate(' + x(d.group) + ',0)');
      gg.append('path').datum(d.d).attr('d', area).attr('fill', c.color(d.group)).attr('opacity', 0.75).attr('stroke', c.color(d.group))
        .on('mousemove', function (ev) { c.tip.show(ev, '<b>' + d.group + '</b><br>n = ' + d.n + ', median ' + c.fmt(d.med)); }).on('mouseleave', c.tip.hide);
      gg.append('line').attr('x1', xn(-maxD * 0.25)).attr('x2', xn(maxD * 0.25)).attr('y1', y(d.med)).attr('y2', y(d.med)).attr('stroke', 'var(--ink)').attr('stroke-width', 2);
    });
  };

  T.ridgeline = function (c) {
    var D = densities(c, c.data), n = D.dens.length, overlap = c.o.overlap || 0.7, m = { top: 20, right: 20, bottom: 34, left: Math.min(160, c.W * 0.26) }, w = c.W - m.left - m.right, h = c.H - m.top - m.bottom;
    var g = c.svg.append('g').attr('transform', 'translate(' + m.left + ',' + m.top + ')');
    var x = d3.scaleLinear().domain(D.ext).nice().range([0, w]), y = d3.scaleBand().domain(D.dens.map(function (d) { return d.group; })).range([0, h]), maxD = d3.max(D.dens, function (d) { return d3.max(d.d, function (p) { return p[1]; }); }) || 1;
    var yk = d3.scaleLinear().domain([0, maxD]).range([0, -y.bandwidth() * (1 + overlap)]);
    g.append('g').attr('class', 'daa-axis').attr('transform', 'translate(0,' + h + ')').call(d3.axisBottom(x).ticks(6).tickFormat(c.fmt));
    g.append('g').attr('class', 'daa-axis').call(d3.axisLeft(y).tickSize(0)).selectAll('text').call(wrapText, m.left - 12);
    var area = d3.area().x(function (p) { return x(p[0]); }).y0(0).y1(function (p) { return yk(p[1]); }).curve(d3.curveBasis);
    D.dens.forEach(function (d) {
      g.append('path').datum(d.d).attr('transform', 'translate(0,' + (y(d.group) + y.bandwidth()) + ')').attr('d', area).attr('fill', c.color(d.group)).attr('opacity', 0.8).attr('stroke', 'var(--bg)').attr('stroke-width', 1)
        .on('mousemove', function (ev) { c.tip.show(ev, '<b>' + d.group + '</b><br>n = ' + d.n + ', median ' + c.fmt(d.med)); }).on('mouseleave', c.tip.hide);
    });
  };

  T.arc = function (c) {
    var links = c.data, nodes = uniq(links.flatMap(function (p) { return [p.source, p.target]; }));
    var m = { top: 10, right: 20, bottom: 70, left: 20 }, w = c.W - m.left - m.right, base = c.H - m.bottom, g = c.svg.append('g').attr('transform', 'translate(' + m.left + ',' + m.top + ')');
    var x = d3.scalePoint().domain(nodes).range([0, w]).padding(0.5), lw = d3.scaleLinear().domain([0, d3.max(links, function (l) { return +l.value || 1; }) || 1]).range([1, 6]);
    g.selectAll('path').data(links).enter().append('path').attr('d', function (l) { var a = x(l.source), b = x(l.target), r = Math.abs(b - a) / 2; return 'M' + a + ',' + base + ' A' + r + ',' + Math.min(r, base * 0.9) + ' 0 0,' + (a < b ? 1 : 0) + ' ' + b + ',' + base; })
      .attr('fill', 'none').attr('stroke', c.accent).attr('stroke-opacity', 0.45).attr('stroke-width', function (l) { return lw(+l.value || 1); })
      .on('mousemove', function (ev, l) { c.tip.show(ev, '<b>' + l.source + '</b> → ' + l.target + '<br>' + c.fmt(+l.value || 1)); d3.select(this).attr('stroke-opacity', 1); }).on('mouseleave', function () { c.tip.hide(); d3.select(this).attr('stroke-opacity', 0.45); });
    g.selectAll('circle').data(nodes).enter().append('circle').attr('cx', function (n) { return x(n); }).attr('cy', base).attr('r', 5).attr('fill', c.accent);
    g.selectAll('text').data(nodes).enter().append('text').attr('transform', function (n) { return 'translate(' + x(n) + ',' + (base + 10) + ') rotate(45)'; }).attr('fill', 'var(--ink)').style('font-size', (c.font - 1.5) + 'px').text(function (n) { return n; }).call(wrapText, 80);
  };

  T.marimekko = function (c) {
    var cols = uniq(c.data.map(function (p) { return p.facet; })), rows = uniq(c.data.map(function (p) { return p.category; }));
    var colTot = new Map(cols.map(function (f) { return [f, d3.sum(c.data.filter(function (p) { return p.facet === f; }), function (p) { return p.value; })]; })), total = d3.sum(Array.from(colTot.values())) || 1;
    var m = { top: 26, right: 16, bottom: 30, left: 44 }, w = c.W - m.left - m.right, h = c.H - m.top - m.bottom, g = c.svg.append('g').attr('transform', 'translate(' + m.left + ',' + m.top + ')');
    var x0 = 0;
    cols.forEach(function (f) {
      var cw = w * (colTot.get(f) / total), y0 = 0, ct = colTot.get(f) || 1;
      rows.forEach(function (r) {
        var p = c.data.find(function (q) { return q.facet === f && q.category === r; }); if (!p || !p.value) return;
        var ch = h * p.value / ct;
        g.append('rect').attr('x', x0 + 1).attr('y', y0).attr('width', Math.max(0, cw - 2)).attr('height', Math.max(0, ch - 1)).attr('fill', c.color(r)).attr('opacity', 0.9)
          .on('mousemove', function (ev) { c.tip.show(ev, '<b>' + f + '</b> · ' + r + '<br>' + c.fmt(p.value) + ' (' + fmt(p.value / ct, 'percent') + ' of ' + f + ', ' + fmt(p.value / total, 'percent') + ' of all)'); }).on('mouseleave', c.tip.hide);
        if (ch > 14 && cw > 36) g.append('text').attr('x', x0 + cw / 2).attr('y', y0 + ch / 2).attr('dy', '0.35em').attr('text-anchor', 'middle').style('font-size', '10px').attr('fill', '#fff').text(fmt(p.value / ct, 'percent'));
        y0 += ch;
      });
      g.append('text').attr('x', x0 + cw / 2).attr('y', -8).attr('text-anchor', 'middle').style('font-size', (c.font - 1) + 'px').attr('fill', 'var(--ink)').text(f + ' (' + fmt(colTot.get(f) / total, 'percent') + ')').call(wrapText, cw + 20);
      x0 += cw;
    });
    g.append('g').attr('class', 'daa-axis').call(d3.axisLeft(d3.scaleLinear().domain([0, 1]).range([0, h])).ticks(5).tickFormat(d3.format('.0%')));
    c.legend(rows);
  };

  // ------------------------------------------------------------------ mount
  var api = {
    templates: T,
    list: function () { return Object.keys(T); },
    draw: function (stage, payload) {
      var tpl = T[payload.template];
      if (!tpl) throw new Error('unknown template ' + payload.template + '; known: ' + Object.keys(T).join(', '));
      var W = Math.max(280, stage.clientWidth || 800), H = Math.max(220, stage.clientHeight || 420);
      var old = stage.parentNode.querySelector('.daa-legend'); if (old) old.remove();
      var c = ctxFor(stage, payload, W, H);
      tpl(c);
      api.toolbar(stage);
    },
    mount: function (stage, payload) {
      api.draw(stage, payload);
      var t = null, last = stage.clientWidth;
      if (typeof ResizeObserver !== 'undefined') new ResizeObserver(function () { if (Math.abs(stage.clientWidth - last) < 4) return; last = stage.clientWidth; clearTimeout(t); t = setTimeout(function () { try { api.draw(stage, payload); } catch (e) { console.error(e); } }, 120); }).observe(stage);
      else window.addEventListener('resize', function () { clearTimeout(t); t = setTimeout(function () { api.draw(stage, payload); }, 150); });
    },
    toolbar: function (stage) {
      var old = stage.querySelector('.daa-toolbar'); if (old) old.remove();
      var bar = document.createElement('div'); bar.className = 'daa-toolbar';
      var b = document.createElement('button'); b.type = 'button'; b.textContent = 'PNG'; b.title = 'Download as PNG';
      b.addEventListener('click', function () { api.png(stage); });
      bar.appendChild(b); stage.appendChild(bar);
    },
    png: function (stage) {
      var svg = stage.querySelector('svg'); if (!svg) return;
      var clone = svg.cloneNode(true), cs = getComputedStyle(document.body);
      clone.querySelectorAll('*').forEach(function (el) { var st = getComputedStyle(el); if (st.fill && st.fill !== 'none') el.setAttribute('fill', st.fill); if (st.stroke && st.stroke !== 'none') el.setAttribute('stroke', st.stroke); el.style.fontFamily = st.fontFamily; el.style.fontSize = st.fontSize; });
      clone.setAttribute('xmlns', 'http://www.w3.org/2000/svg');
      var w = +svg.getAttribute('width'), h = +svg.getAttribute('height'), data = new XMLSerializer().serializeToString(clone);
      var img = new Image(); img.onload = function () { var cv = document.createElement('canvas'); cv.width = w * 2; cv.height = h * 2; var ctx = cv.getContext('2d'); ctx.scale(2, 2); ctx.fillStyle = cs.backgroundColor || '#fff'; ctx.fillRect(0, 0, w, h); ctx.drawImage(img, 0, 0); var a = document.createElement('a'); a.href = cv.toDataURL('image/png'); a.download = (document.title || 'visual') + '.png'; a.click(); };
      img.src = 'data:image/svg+xml;base64,' + btoa(unescape(encodeURIComponent(data)));
    }
  };
  root.DAA_VISUALS = api;
})(typeof window !== 'undefined' ? window : this);
