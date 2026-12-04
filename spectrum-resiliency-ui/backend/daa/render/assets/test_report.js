/* Test report page behaviour: charts that filter, search, chips, theme and palette, copy SQL. No network calls. */
(function () {
  'use strict';
  var D = window.__TR_DATA__ || {counts: {}, scenarios: [], cats: [], tables: []};
  var PAL = window.__TR_PALETTES__ || [];
  var root = document.documentElement;
  var ST = ['passed', 'failed', 'error', 'sent_back'];
  var LBL = {passed: 'Passed', failed: 'Failed', error: 'Errors', sent_back: 'Sent back'};
  var SEC = {passed: 'passed', failed: 'failed', error: 'errors', sent_back: 'errors'};
  var F = {status: null, cat: null, sev: null, table: null, q: ''};
  var charts = {};
  var theme = 'light', palId = window.__TR_PALETTE__ || 'spectrum';

  function $(s, r) { return (r || document).querySelector(s); }
  function $$(s, r) { return Array.prototype.slice.call((r || document).querySelectorAll(s)); }
  function store(k, v) { try { if (v === undefined) return localStorage.getItem(k); localStorage.setItem(k, v); } catch (e) { return null; } return null; }
  function pal() { for (var i = 0; i < PAL.length; i++) if (PAL[i].id === palId) return PAL[i]; return PAL[0]; }
  function mix(hex, to, t) {
    var a = parseInt(hex.slice(1), 16), b = parseInt(to.slice(1), 16), o = 0;
    for (var s = 16; s >= 0; s -= 8) { var x = (a >> s) & 255, y = (b >> s) & 255; o = o * 256 + Math.round(x + (y - x) * t); }
    return '#' + ('000000' + o.toString(16)).slice(-6);
  }
  function css(name) { return getComputedStyle(root).getPropertyValue(name).trim(); }

  /* colours: status colours come from the palette; in dark mode the text/chart tone is lightened, the fill behind white text is not */
  function stColors() {
    var s = pal().status, dark = theme === 'dark';
    var base = {passed: s.good, failed: s.bad, error: s.warn, sent_back: s.info};
    var out = {};
    ST.forEach(function (k) { out[k] = dark ? mix(base[k], '#FFFFFF', 0.38) : base[k]; });
    return {fill: base, tone: out};
  }
  function applyPalette() {
    var p = pal(), t = p[theme], c = stColors(), st = root.style;
    st.setProperty('--c1h', p.light.cat[0]); st.setProperty('--c4h', p.light.cat[3]); st.setProperty('--c1', t.cat[0]); st.setProperty('--c2', t.cat[1]); st.setProperty('--c3', t.cat[2]); st.setProperty('--c4', t.cat[3]);
    st.setProperty('--st-good', c.fill.passed); st.setProperty('--st-bad', c.fill.failed); st.setProperty('--st-warn', c.fill.error); st.setProperty('--st-info', c.fill.sent_back);
    st.setProperty('--st-good-t', c.tone.passed); st.setProperty('--st-bad-t', c.tone.failed); st.setProperty('--st-warn-t', c.tone.error); st.setProperty('--st-info-t', c.tone.sent_back);
    drawCharts();
  }
  function grad(c, horiz) {
    return new echarts.graphic.LinearGradient(horiz ? 0 : 0, horiz ? 0 : 0, horiz ? 1 : 0, horiz ? 0 : 1,
      [{offset: 0, color: mix(c, '#FFFFFF', 0.25)}, {offset: 1, color: c}]);
  }

  /* ---------- filtering */
  function apply() {
    var vis = 0, tot = 0, q = F.q.toLowerCase();
    $$('details.sc').forEach(function (d) {
      var ok = (!F.status || d.dataset.status === F.status) && (!F.cat || d.dataset.cat === F.cat) && (!F.sev || d.dataset.sev === F.sev) &&
        (!F.table || d.dataset.table === F.table) && (!q || d.dataset.q.indexOf(q) > -1);
      d.classList.toggle('hide', !ok);
      tot++; if (ok) vis++;
    });
    $$('.grp-wrap').forEach(function (g) {
      var n = $$('details.sc:not(.hide)', g).length;
      g.classList.toggle('hide', n === 0);
      var gn = $('.gn', g); if (gn) gn.textContent = n;
    });
    ['passed', 'failed', 'errors'].forEach(function (id) {
      var sec = document.getElementById(id); if (!sec) return;
      var any = $$('details.sc:not(.hide)', sec).length > 0, has = $$('details.sc', sec).length > 0;
      var none = $('[data-none]', sec); if (none) none.classList.toggle('hide', any || !has);
    });
    $$('.kpi[data-k]').forEach(function (b) { b.setAttribute('aria-pressed', String(F.status === b.dataset.k)); });
    $$('#chips button').forEach(function (b) { b.setAttribute('aria-pressed', String(F[b.dataset.f] === b.dataset.v)); });
    var active = F.status || F.cat || F.sev || F.table || F.q;
    var el = $('#showing');
    if (el) {
      el.innerHTML = '';
      if (active) {
        el.appendChild(document.createTextNode('Showing ' + vis + ' of ' + tot + ' scenarios. '));
        var b = document.createElement('button'); b.type = 'button'; b.textContent = 'Clear filters'; b.className = 'clr';
        b.style.cssText = 'font:inherit;cursor:pointer;border:1px solid var(--line);background:var(--panel);color:var(--ink);border-radius:999px;padding:2px 12px';
        b.onclick = function () { F = {status: null, cat: null, sev: null, table: null, q: ''}; var q = $('#q'); if (q) q.value = ''; apply(); };
        el.appendChild(b);
      }
    }
    drawCharts(true);
  }
  function setF(k, v, scroll) {
    F[k] = F[k] === v ? null : v;
    apply();
    if (scroll && F[k]) {
      var s = (k === 'status') ? document.getElementById(SEC[v]) : document.getElementById('failed');
      if (s) s.scrollIntoView({behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth', block: 'start'});
    }
  }

  function buildChips() {
    var host = $('#chips'); if (!host) return;
    function group(label, f, items, text) {
      if (items.length < 2) return;
      var l = document.createElement('span'); l.className = 'lbl'; l.textContent = label; host.appendChild(l);
      items.forEach(function (it) {
        var b = document.createElement('button'); b.type = 'button'; b.dataset.f = f; b.dataset.v = it; b.setAttribute('aria-pressed', 'false'); b.textContent = text(it);
        b.onclick = function () { setF(f, it); }; host.appendChild(b);
      });
    }
    var cats = {}, sevs = {}, tabs = {};
    D.scenarios.forEach(function (s) { cats[s.cat] = s.catLabel; sevs[s.sev] = 1; if (s.table) tabs[s.table] = 1; });
    group('Category', 'cat', Object.keys(cats), function (k) { return cats[k]; });
    var order = ['critical', 'high', 'medium', 'low', 'info'];
    group('Severity', 'sev', order.filter(function (k) { return sevs[k]; }), function (k) { return k.charAt(0).toUpperCase() + k.slice(1); });
    group('Table', 'table', Object.keys(tabs).slice(0, 12), function (k) { return k; });
  }

  /* ---------- charts */
  function ink() { return css('--ink') || '#14213A'; }
  function mutedc() { return css('--muted') || '#566680'; }
  function ensure(id) {
    var el = document.getElementById(id); if (!el) return null;
    if (!charts[id]) { charts[id] = echarts.init(el, null, {renderer: 'canvas'}); }
    return charts[id];
  }
  function tip() { return {backgroundColor: css('--panel') || '#fff', borderColor: css('--line') || '#ddd', textStyle: {color: ink()}, extraCssText: 'border-radius:10px;box-shadow:0 8px 24px rgba(0,0,0,.18)'}; }
  function drawCharts(refresh) {
    if (typeof echarts === 'undefined') return;
    var col = stColors(), c = D.counts, reduce = matchMedia('(prefers-reduced-motion: reduce)').matches;
    var anim = {animation: !reduce, animationDuration: 600, animationEasing: 'cubicOut'};
    var o = ensure('cv-out');
    if (o) {
      var data = ST.filter(function (k) { return c[k] > 0; }).map(function (k) {
        return {name: LBL[k], value: c[k], key: k, itemStyle: {color: grad(col.tone[k]), borderColor: css('--panel'), borderWidth: 3, borderRadius: 8, opacity: (!F.status || F.status === k) ? 1 : 0.3}};
      });
      o.setOption(Object.assign({
        tooltip: Object.assign(tip(), {trigger: 'item', formatter: function (p) { return p.name + ': <b>' + p.value + '</b> (' + p.percent + '%)'; }}),
        legend: {bottom: 0, textStyle: {color: ink()}, selectedMode: true, icon: 'circle'},
        series: [{type: 'pie', radius: ['52%', '76%'], center: ['50%', '45%'], avoidLabelOverlap: true, data: data, label: {show: false},
          emphasis: {scale: true, scaleSize: 8, itemStyle: {shadowBlur: 18, shadowColor: 'rgba(0,0,0,.25)'}}}],
        graphic: [{type: 'text', left: 'center', top: '36%', style: {text: (c.rate || 0) + '%', font: '700 30px system-ui,sans-serif', fill: ink(), textAlign: 'center'}},
          {type: 'text', left: 'center', top: '48%', style: {text: 'pass rate', font: '13px system-ui,sans-serif', fill: mutedc(), textAlign: 'center'}}]
      }, anim), true);
      if (!o.__wired) { o.__wired = true; o.on('click', function (p) { if (p.data && p.data.key) setF('status', p.data.key, true); }); }
    }
    var cats = (D.cats || []).slice(0, 14), k = ensure('cv-cat');
    if (k) {
      var h = Math.max(280, cats.length * 34 + 90); k.getDom().style.height = h + 'px'; k.resize();
      k.setOption(Object.assign({
        tooltip: Object.assign(tip(), {trigger: 'axis', axisPointer: {type: 'shadow'}}),
        legend: {bottom: 0, textStyle: {color: ink()}, icon: 'circle'},
        grid: {left: 8, right: 24, top: 8, bottom: 40, containLabel: true},
        xAxis: {type: 'value', minInterval: 1, axisLabel: {color: mutedc()}, splitLine: {lineStyle: {color: css('--line')}}},
        yAxis: {type: 'category', inverse: true, data: cats.map(function (b) { return b.label; }), axisLabel: {color: ink(), width: 150, overflow: 'truncate'}},
        series: ST.map(function (s) {
          return {name: LBL[s], type: 'bar', stack: 'a', data: cats.map(function (b) { return {value: b[s], cat: b.name, st: s}; }), emphasis: {focus: 'series'},
            itemStyle: {color: grad(col.tone[s], true), borderRadius: 3}, barMaxWidth: 22};
        })
      }, anim), true);
      if (!k.__wired) { k.__wired = true; k.on('click', function (p) { if (p.data && p.data.cat) { F.cat = p.data.cat; F.status = p.data.st; apply(); var s = document.getElementById(SEC[p.data.st]); if (s) s.scrollIntoView({block: 'start'}); } }); }
    }
    var cv = D.coverage, cc = ensure('cv-cov');
    if (cc && cv) {
      var kc = {passed: col.tone.passed, failed: col.tone.failed, sent_back: col.tone.sent_back};
      cc.setOption(Object.assign({
        tooltip: Object.assign(tip(), {trigger: 'item'}), grid: {left: 8, right: 16, top: 16, bottom: 28, containLabel: true},
        xAxis: {type: 'category', data: cv.buckets.map(function (b) { return b.name; }), axisLabel: {color: ink()}},
        yAxis: {type: 'value', minInterval: 1, axisLabel: {color: mutedc()}, splitLine: {lineStyle: {color: css('--line')}}},
        series: [{type: 'bar', barMaxWidth: 54, data: cv.buckets.map(function (b) { return {value: b.value, itemStyle: {color: grad(kc[b.kind]), borderRadius: [6, 6, 0, 0]}}; }), emphasis: {itemStyle: {shadowBlur: 14, shadowColor: 'rgba(0,0,0,.25)'}}}]
      }, anim), true);
    }
    var tb = (D.tables || []).slice(0, 14), ct = ensure('cv-tab');
    if (ct) {
      var th = Math.max(260, tb.length * 34 + 70); ct.getDom().style.height = th + 'px'; ct.resize();
      ct.setOption(Object.assign({
        tooltip: Object.assign(tip(), {trigger: 'item', formatter: function (p) { return p.name + ': <b>' + p.value + '%</b> passed'; }}),
        grid: {left: 8, right: 36, top: 8, bottom: 8, containLabel: true},
        xAxis: {type: 'value', max: 100, axisLabel: {color: mutedc(), formatter: '{value}%'}, splitLine: {lineStyle: {color: css('--line')}}},
        yAxis: {type: 'category', inverse: true, data: tb.map(function (b) { return b.name; }), axisLabel: {color: ink(), width: 170, overflow: 'truncate'}},
        series: [{type: 'bar', barMaxWidth: 20, label: {show: true, position: 'right', color: ink(), formatter: '{c}%'},
          data: tb.map(function (b) { var n = b.passed + b.failed + b.error + b.sent_back; var v = n ? Math.round(1000 * b.passed / n) / 10 : 0; return {value: v, tab: b.name, itemStyle: {color: grad(v >= 100 ? col.tone.passed : v >= 80 ? col.tone.sent_back : col.tone.failed, true), borderRadius: 3, opacity: (!F.table || F.table === b.name) ? 1 : 0.35}}; })}]
      }, anim), true);
      if (!ct.__wired) { ct.__wired = true; ct.on('click', function (p) { if (p.data && p.data.tab) setF('table', p.data.tab); }); }
    }
    var dr = (D.drift || []).slice(0, 8), cd = ensure('cv-drift');
    if (cd && dr.length) {
      cd.setOption(Object.assign({
        tooltip: Object.assign(tip(), {trigger: 'axis', axisPointer: {type: 'shadow'}}), legend: {bottom: 0, textStyle: {color: ink()}, icon: 'circle'},
        grid: {left: 8, right: 16, top: 12, bottom: 44, containLabel: true},
        xAxis: {type: 'category', data: dr.map(function (d) { return d.column; }), axisLabel: {color: ink(), interval: 0, rotate: dr.length > 4 ? 30 : 0}},
        yAxis: {type: 'value', axisLabel: {color: mutedc(), formatter: '{value}%'}, splitLine: {lineStyle: {color: css('--line')}}},
        series: [{name: 'Now', type: 'bar', data: dr.map(function (d) { return d.current; }), itemStyle: {color: grad(col.tone.sent_back), borderRadius: [4, 4, 0, 0]}},
          {name: 'Limit', type: 'bar', data: dr.map(function (d) { return d.threshold; }), itemStyle: {color: grad(col.tone.error), borderRadius: [4, 4, 0, 0]}}]
      }, anim), true);
    }
  }

  /* ---------- theme, palette, controls */
  function setTheme(t, save) {
    theme = t; root.setAttribute('data-theme', t);
    var b = $('#theme'); if (b) { b.setAttribute('aria-pressed', String(t === 'dark')); b.textContent = t === 'dark' ? 'Light mode' : 'Dark mode'; }
    if (save) store('daa-theme', t);
    applyPalette();
  }
  function init() {
    theme = root.getAttribute('data-theme') === 'dark' ? 'dark' : 'light';
    var sp = store('daa-palette'); if (sp) for (var i = 0; i < PAL.length; i++) if (PAL[i].id === sp) palId = sp;
    var sel = $('#pal');
    if (sel) {
      PAL.forEach(function (p) { var o = document.createElement('option'); o.value = p.id; o.textContent = p.name; if (p.id === palId) o.selected = true; sel.appendChild(o); });
      sel.onchange = function () { palId = sel.value; store('daa-palette', palId); applyPalette(); };
    }
    var tb = $('#theme'); if (tb) tb.onclick = function () { setTheme(theme === 'dark' ? 'light' : 'dark', true); };
    var q = $('#q'); if (q) q.oninput = function () { F.q = q.value.trim(); apply(); };
    var ex = $('#expand'), co = $('#collapse');
    if (ex) ex.onclick = function () { $$('details.sc:not(.hide)').forEach(function (d) { d.open = true; }); };
    if (co) co.onclick = function () { $$('details.sc').forEach(function (d) { d.open = false; }); };
    $$('.kpi[data-k]').forEach(function (b) { if (ST.indexOf(b.dataset.k) > -1) b.onclick = function () { setF('status', b.dataset.k, true); }; });
    document.addEventListener('click', function (e) {
      var b = e.target.closest ? e.target.closest('[data-copy]') : null; if (!b) return;
      var pre = b.parentNode.parentNode.querySelector('pre'); var txt = pre ? pre.textContent : '';
      function done() { var o = b.textContent; b.textContent = 'Copied'; setTimeout(function () { b.textContent = o; }, 1400); }
      try { navigator.clipboard.writeText(txt).then(done, fallback); } catch (er) { fallback(); }
      function fallback() { var t = document.createElement('textarea'); t.value = txt; document.body.appendChild(t); t.select(); try { document.execCommand('copy'); done(); } catch (x) { /* ignore */ } document.body.removeChild(t); }
    });
    var tt = $('#toTop'); if (tt) tt.onclick = function () { window.scrollTo({top: 0, behavior: 'smooth'}); };
    var links = $$('nav.bar .links a');
    if ('IntersectionObserver' in window) {
      var io = new IntersectionObserver(function (es) {
        es.forEach(function (en) { if (en.isIntersecting) links.forEach(function (a) { a.classList.toggle('on', a.getAttribute('href') === '#' + en.target.id); }); });
      }, {rootMargin: '-30% 0px -60% 0px'});
      $$('section.blk').forEach(function (s) { io.observe(s); });
    }
    var opened = [];
    window.addEventListener('beforeprint', function () { $$('details').forEach(function (d) { if (!d.open) { d.open = true; opened.push(d); } }); Object.keys(charts).forEach(function (k) { charts[k].resize(); }); });
    window.addEventListener('afterprint', function () { opened.forEach(function (d) { d.open = false; }); opened = []; });
    var rt; window.addEventListener('resize', function () { clearTimeout(rt); rt = setTimeout(function () { Object.keys(charts).forEach(function (k) { charts[k].resize(); }); }, 120); });
    if (location.hash) { var t = document.getElementById(location.hash.slice(1)); if (t && t.tagName === 'DETAILS') t.open = true; }
    window.addEventListener('hashchange', function () { var t = document.getElementById(location.hash.slice(1)); if (t && t.tagName === 'DETAILS') t.open = true; });
    buildChips();
    setTheme(theme, false);
    apply();
    root.setAttribute('data-ready', '1');
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init); else init();
})();
