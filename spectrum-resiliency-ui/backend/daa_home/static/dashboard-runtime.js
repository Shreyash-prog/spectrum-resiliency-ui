/* Spectrum Data Analysis Agent -- dashboard runtime (v5.9)
   Runs inside the generated dashboard page (offline, sandboxed). Reads window.__DAA_DASHBOARD__ (the build manifest),
   draws the KPI tiles and panels with ECharts (daaChartOption from echarts-spec.js), and keeps everything live:
   global filters, cross-filtering by clicking a category, drill tables, light/dark, PNG/CSV export, print. */
(function () {
  "use strict";
  var M = window.__DAA_DASHBOARD__ || {};
  var D = M.dashboard || {};
  var inter = D.interactivity || {};
  var STATIC = inter.mode === "static";
  var state = { filters: {}, cross: null, dark: (D.theme || {}).preset === "dark", charts: {}, maximized: null, drill: {} };
  var $ = function (s, r) { return (r || document).querySelector(s); };
  var $$ = function (s, r) { return Array.prototype.slice.call((r || document).querySelectorAll(s)); };
  var el = function (tag, cls, text) { var e = document.createElement(tag); if (cls) e.className = cls; if (text !== undefined && text !== null) e.textContent = text; return e; };
  var esc = function (s) { return String(s === null || s === undefined ? "" : s).replace(/[&<>"']/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]; }); };

  // ------------------------------------------------------------------ formatting
  function fmtNum(v, kind, decimals) {
    if (v === null || v === undefined || v === "" || (typeof v === "number" && isNaN(v))) return "–";
    if (typeof v !== "number") { var n = Number(v); if (isNaN(n)) return String(v); v = n; }
    kind = kind || "number";
    var d = decimals === null || decimals === undefined ? null : decimals;
    if (kind === "percent") return (v * (Math.abs(v) <= 1.5 && Math.abs(v) > 0 && Math.abs(v) < 1 ? 100 : 1)).toLocaleString(undefined, { maximumFractionDigits: d === null ? 1 : d }) + "%";
    if (kind === "currency") return "$" + (Math.abs(v) >= 1e6 ? compact(v, d) : v.toLocaleString(undefined, { minimumFractionDigits: d === null ? 0 : d, maximumFractionDigits: d === null ? 2 : d }));
    if (kind === "compact") return compact(v, d);
    if (kind === "decimal") { var dd = d === null ? (Math.abs(v) > 0 && Math.abs(v) < 0.01 ? 4 : 2) : d; return v.toLocaleString(undefined, { minimumFractionDigits: dd, maximumFractionDigits: dd }); }
    if (kind === "duration") return v >= 3600 ? (v / 3600).toFixed(1) + " h" : v >= 60 ? (v / 60).toFixed(1) + " min" : v.toFixed(0) + " s";
    if (Number.isInteger(v)) return v.toLocaleString();
    return v.toLocaleString(undefined, { maximumFractionDigits: d === null ? 2 : d });
  }
  function compact(v, d) {
    var a = Math.abs(v), s = v < 0 ? "-" : "";
    if (a >= 1e9) return s + (a / 1e9).toFixed(d === null ? 2 : d) + "B";
    if (a >= 1e6) return s + (a / 1e6).toFixed(d === null ? 2 : d) + "M";
    if (a >= 1e3) return s + (a / 1e3).toFixed(d === null ? 1 : d) + "K";
    return s + (Number.isInteger(a) ? a.toLocaleString() : a.toFixed(d === null ? 1 : d));
  }
  function isNum(v) { return typeof v === "number" && !isNaN(v); }

  // ------------------------------------------------------------------ data: filter + aggregate a cube
  function passes(row, cols, panelDims, skipCross) {
    var fs = state.filters, k;
    for (k in fs) {
      if (!fs.hasOwnProperty(k)) continue;
      var ci = cols.indexOf(k); if (ci < 0 || panelDims.indexOf(k) < 0) continue;
      var f = fs[k], v = row[ci];
      if (f.type === "set") { if (!f.set.size) continue; if (!f.set.has(String(v))) return false; }
      else if (f.type === "range") { if (v === null || v === undefined) return false; if (f.min !== null && v < f.min) return false; if (f.max !== null && v > f.max) return false; }
      else if (f.type === "daterange") { if (v === null || v === undefined) return false; var sv = String(v).slice(0, 10); if (f.min && sv < f.min) return false; if (f.max && sv > f.max) return false; }
      else if (f.type === "text") { if (f.text && String(v === null ? "" : v).toLowerCase().indexOf(f.text) < 0) return false; }
    }
    if (!skipCross && state.cross) { var xi = cols.indexOf(state.cross.dim); if (xi >= 0 && panelDims.indexOf(state.cross.dim) >= 0 && String(row[xi]) !== String(state.cross.value)) return false; }
    return true;
  }
  function filteredRows(cube, skipCross, p, keepPrev) {
    var dims = (cube.dims || []).slice();
    var rows = (cube.rows || []).filter(function (r) { return passes(r, cube.columns, dims, skipCross); });
    // rows of the previous window are only there for the comparison overlay
    if (p && p.window && p.window.compare && p.window.start && !keepPrev) {
      var ti = cube.columns.indexOf(p.window.column); if (ti >= 0) rows = rows.filter(function (r) { return String(r[ti]).slice(0, 10) >= p.window.start; });
    }
    // drill-through: rows narrowed by the levels already clicked
    var dr = p && state.drill[p.id];
    if (dr && dr.path.length) rows = rows.filter(function (r) { return dr.path.every(function (lv) { var i = cube.columns.indexOf(lv.dim); return i < 0 || String(r[i]) === String(lv.value); }); });
    return rows;
  }
  function effectiveX(p) {
    var dr = state.drill[p.id];
    if (dr && p.drill_path && p.drill_path.length) { var lvl = Math.min(dr.path.length, p.drill_path.length - 1); return dr.path.length ? p.drill_path[lvl] : (p.cube.x || p.drill_path[0]); }
    return p.cube.x;
  }
  // group rows by key columns, combining measures per agg (sum for sum/count/count_distinct, min/max, avg = mean of parts)
  function aggregate(cube, keys, rows) {
    var cols = cube.columns, ki = keys.map(function (k) { return cols.indexOf(k); }), mi = (cube.measures || []).map(function (m) { return cols.indexOf(m); });
    var aggs = cube.aggs || {}, groups = new Map(), order = [];
    rows.forEach(function (r) {
      var key = ki.map(function (i) { return r[i]; }).join("\u0001");
      var g = groups.get(key);
      if (!g) { g = { key: ki.map(function (i) { return r[i]; }), vals: mi.map(function () { return null; }), n: mi.map(function () { return 0; }) }; groups.set(key, g); order.push(g); }
      mi.forEach(function (i, j) {
        var v = r[i]; if (!isNum(v)) return;
        var a = aggs[cube.measures[j]] || "sum";
        if (g.vals[j] === null) { g.vals[j] = v; g.n[j] = 1; return; }
        if (a === "min") g.vals[j] = Math.min(g.vals[j], v); else if (a === "max") g.vals[j] = Math.max(g.vals[j], v);
        else if (a === "avg") { g.vals[j] = (g.vals[j] * g.n[j] + v) / (g.n[j] + 1); g.n[j] += 1; }
        else g.vals[j] += v;
      });
    });
    return order;
  }
  function sortGroups(groups, sort, isTime) {
    if (sort === "x" || isTime) groups.sort(function (a, b) { var x = a.key[0], y = b.key[0]; return (isNum(x) && isNum(y)) ? x - y : String(x).localeCompare(String(y), undefined, { numeric: true }); });
    else if (sort === "value_desc") groups.sort(function (a, b) { return (b.vals[0] || 0) - (a.vals[0] || 0); });
    else if (sort === "value_asc") groups.sort(function (a, b) { return (a.vals[0] || 0) - (b.vals[0] || 0); });
    return groups;
  }
  function labelOf(v) { if (v === null || v === undefined) return "(null)"; return String(v); }

  // ------------------------------------------------------------------ chart spec from a cube
  function chartSpec(p) {
    var cube0 = p.cube, t = p.type, look = p.chart || {}, rows = filteredRows(cube0, state.cross && state.cross.source === p.id, p);
    var cube = (state.drill[p.id] && state.drill[p.id].path.length) ? Object.assign({}, cube0, { x: effectiveX(p), time: null }) : cube0;
    var style = (look.style || []).slice(); if (state.dark && style.indexOf("dark") < 0) style.push("dark");
    var base = Object.assign({}, look, { title: "", style: style, note: "" });
    var colors = look.colors || ((D.theme || {}).palette && Array.isArray(D.theme.palette) ? D.theme.palette : undefined);
    if (colors) base.colors = colors; else if (typeof (D.theme || {}).palette === "string" && D.theme.palette && !look.palette) base.palette = D.theme.palette;
    var isTime = !!(cube.time);
    if (t === "scatter") {
      var sb = cube.series_by, xi = cube.columns.indexOf(cube.x), yi = cube.columns.indexOf(cube.y[0]), si = sb ? cube.columns.indexOf(sb) : -1, groups = {};
      rows.forEach(function (r) { var k = si >= 0 ? labelOf(r[si]) : (cube.y[0]); (groups[k] = groups[k] || []).push([r[xi], r[yi]]); });
      return Object.assign(base, { type: "scatter", series: Object.keys(groups).map(function (k) { return { name: k, values: groups[k] }; }), x_label: look.x_label || cube.x, y_label: look.y_label || cube.y[0] });
    }
    if (t === "histogram") { var vi = cube.columns.indexOf(cube.y[0]); return Object.assign(base, { type: "histogram", series: [{ name: cube.y[0], values: rows.map(function (r) { return r[vi]; }).filter(isNum) }], bins: look.bins || 20, x_label: look.x_label || cube.y[0] }); }
    if (t === "boxplot") {
      var bvi = cube.columns.indexOf(cube.y[0]), bxi = cube.x ? cube.columns.indexOf(cube.x) : -1, bg = {}, order = [];
      rows.forEach(function (r) { var k = bxi >= 0 ? labelOf(r[bxi]) : cube.y[0]; if (!bg[k]) { bg[k] = []; order.push(k); } if (isNum(r[bvi])) bg[k].push(r[bvi]); });
      return Object.assign(base, { type: "boxplot", labels: order, series: [{ name: cube.y[0], values: order.map(function (k) { return bg[k]; }) }] });
    }
    if (t === "heatmap") {
      var g = aggregate(cube, [cube.x, cube.y_dim], rows), xs = [], ys = [], cell = {};
      g.forEach(function (gr) { var x = labelOf(gr.key[0]), y = labelOf(gr.key[1]); if (xs.indexOf(x) < 0) xs.push(x); if (ys.indexOf(y) < 0) ys.push(y); cell[x + "\u0001" + y] = gr.vals[0]; });
      if (isTime) xs.sort(); else xs.sort(function (a, b) { return a.localeCompare(b, undefined, { numeric: true }); });
      ys.sort(function (a, b) { return a.localeCompare(b, undefined, { numeric: true }); });
      return Object.assign(base, { type: "heatmap", labels: xs, y_labels: ys, series: [{ name: cube.measures[0], values: ys.map(function (y) { return xs.map(function (x) { var v = cell[x + "\u0001" + y]; return v === undefined ? null : v; }); }) }] });
    }
    if (t === "treemap") {
      var keys = [cube.x].concat(cube.series_by ? [cube.series_by] : []), tg = aggregate(cube, keys, rows), data = [], byParent = {};
      tg.forEach(function (gr) {
        if (keys.length === 1) data.push({ name: labelOf(gr.key[0]), value: gr.vals[0] });
        else { var par = labelOf(gr.key[0]); if (!byParent[par]) { byParent[par] = { name: par, children: [] }; data.push(byParent[par]); } byParent[par].children.push({ name: labelOf(gr.key[1]), value: gr.vals[0] }); }
      });
      data.sort(function (a, b) { return (b.value || (b.children || []).reduce(function (s, c) { return s + (c.value || 0); }, 0)) - (a.value || (a.children || []).reduce(function (s, c) { return s + (c.value || 0); }, 0)); });
      if (p.limit) data = data.slice(0, p.limit);
      return Object.assign(base, { type: "treemap", data: data });
    }
    if (t === "gauge") { var gg = aggregate(cube, [], rows); var v = gg.length ? gg[0].vals[0] : null; return Object.assign(base, { type: "gauge", value: v, min: look.min || 0, max: look.max || (v ? Math.ceil(v * 1.25) : 100), unit: look.unit || "" }); }
    // bar / line / area / pie / doughnut / funnel / stacked / horizontal
    var sb2 = cube.series_by, keys2 = [cube.x].concat(sb2 ? [sb2] : []), g2 = sortGroups(aggregate(cube, keys2, rows), p.sort || "value_desc", isTime);
    var labels = [], series = {}, serOrder = [];
    if (sb2) {
      var totals = {};
      g2.forEach(function (gr) { var x = labelOf(gr.key[0]); totals[x] = (totals[x] || 0) + (gr.vals[0] || 0); });
      labels = Object.keys(totals); if (!isTime && (p.sort === "value_desc" || !p.sort)) labels.sort(function (a, b) { return totals[b] - totals[a]; }); else if (isTime || p.sort === "x") labels.sort(function (a, b) { return a.localeCompare(b, undefined, { numeric: true }); }); else if (p.sort === "value_asc") labels.sort(function (a, b) { return totals[a] - totals[b]; });
      if (p.limit) labels = labels.slice(0, p.limit);
      g2.forEach(function (gr) { var s = labelOf(gr.key[1]); if (!series[s]) { series[s] = {}; serOrder.push(s); } series[s][labelOf(gr.key[0])] = gr.vals[0]; });
      if (serOrder.length > 12) { serOrder = serOrder.slice(0, 12); }
      var out = Object.assign(base, { type: t, labels: labels, series: serOrder.map(function (s) { return { name: s, values: labels.map(function (l) { var v = series[s][l]; return v === undefined ? null : v; }) }; }) });
      if (t === "stacked_bar") { out.type = "bar"; out.stacked = true; }
      return out;
    }
    if (p.limit) g2 = g2.slice(0, p.limit);
    labels = g2.map(function (gr) { return labelOf(gr.key[0]); });
    var ser = cube.measures.map(function (m, j) { return { name: m, values: g2.map(function (gr) { return gr.vals[j]; }) }; });
    if ((t === "pie" || t === "doughnut" || t === "funnel") && ser.length > 1) ser = ser.slice(0, 1);
    var o2 = Object.assign(base, { type: t === "stacked_bar" ? "bar" : t, labels: labels, series: ser });
    if (ser.length === 1 && t !== "pie" && t !== "doughnut" && t !== "funnel" && !(look.style || []).some(function (w) { return w === "no_legend"; })) o2.style = o2.style.concat(["no_legend"]);
    if (t === "stacked_bar") o2.stacked = true;
    if (p.y2 && ser.length > 1) { o2.type = "mixed"; o2.series = ser.map(function (s, j) { return Object.assign({}, s, { type: j === ser.length - 1 ? "line" : "bar", axis: j === ser.length - 1 ? "right" : "left" }); }); }
    if (look.x_label === undefined && cube.x) o2.x_label = cube.time ? cube.x + " (" + cube.time.grain + ")" : "";
    // previous-period overlay: the same measure over the previous window (or the first half of the data), dashed
    if (p.compare === "previous_period" && cube.time && p.window && p.window.compare && ser.length >= 1 && (t === "line" || t === "area" || t === "bar")) {
      var all = filteredRows(cube0, state.cross && state.cross.source === p.id, p, true), ti = cube.columns.indexOf(p.window.column);
      var prevRows = p.window.start ? all.filter(function (r) { return String(r[ti]).slice(0, 10) < p.window.start; }) : null;
      var curGroups = g2, prevGroups;
      if (prevRows) prevGroups = sortGroups(aggregate(cube, [cube.x], prevRows), "x", true);
      else { var half = Math.floor(g2.length / 2); prevGroups = g2.slice(0, half); curGroups = g2.slice(half); labels = curGroups.map(function (gr) { return labelOf(gr.key[0]); }); o2.labels = labels; o2.series = cube.measures.map(function (m, j) { return { name: m, values: curGroups.map(function (gr) { return gr.vals[j]; }) }; }); }
      if (prevGroups && prevGroups.length) {
        var pv = labels.map(function (l, i) { var gr = prevGroups[i]; return gr ? gr.vals[0] : null; });
        o2.series = o2.series.slice(0, 1).concat([{ name: "previous period", values: pv, type: "line" }]);
        o2.type = t === "bar" ? "mixed" : "line"; o2.style = (o2.style || []).filter(function (w) { return w !== "no_legend"; });
        var ss = o2.series_style; if (ss && !Array.isArray(ss)) ss = Object.keys(ss).map(function (k) { return Object.assign({ name: k }, ss[k]); });
        o2.series_style = (ss || []).concat([{ name: "previous period", dashed: true, color: "#9FB0C6", width: 1.6, marker: "none" }]);
        if (t === "bar") { o2.series[0].type = "bar"; }
      }
    }
    return o2;
  }

  // ------------------------------------------------------------------ KPIs
  function kpiValue(k) {
    if (!k.cube) return { value: k.value };
    var rows = filteredRows({ columns: k.cube.columns, rows: k.cube.rows, dims: k.cube.dims }, false), vi = k.cube.columns.indexOf("v"), agg = k.cube.agg, acc = null;
    rows.forEach(function (r) { var v = r[vi]; if (!isNum(v)) return; if (acc === null) acc = v; else if (agg === "min") acc = Math.min(acc, v); else if (agg === "max") acc = Math.max(acc, v); else acc += v; });
    return { value: acc, filtered: Object.keys(state.filters).length > 0 || !!state.cross };
  }
  function kpiTile(k) {
    var tile = el("div", "kpi"), head = el("div", "kpi-label", k.label);
    if (k.note) { var i = el("span", "info", "i"); i.title = k.note; head.appendChild(i); }
    tile.appendChild(head);
    var val = el("div", "kpi-value"); tile.appendChild(val);
    var delta = el("div", "kpi-delta"); tile.appendChild(delta);
    var spark = el("div", "kpi-spark"); tile.appendChild(spark);
    tile.__render = function () {
      var kv = kpiValue(k), v = kv.value;
      val.innerHTML = (k.prefix ? '<span class="pre">' + esc(k.prefix) + "</span>" : "") + esc(fmtNum(v, k.format, k.decimals)) + (k.suffix ? '<span class="suf">' + esc(k.suffix) + "</span>" : "");
      tile.classList.remove("tone-bad", "tone-warn", "tone-good"); var oldFlag = head.querySelector(".kpi-flag"); if (oldFlag) oldFlag.remove();
      var th = k.thresholds || {};
      if (isNum(v) && (th.bad_below !== undefined || th.warn_below !== undefined || th.warn_above !== undefined || th.bad_above !== undefined)) {
        var tone = "good";
        if ((th.bad_below !== undefined && v < th.bad_below) || (th.bad_above !== undefined && v > th.bad_above)) tone = "bad";
        else if ((th.warn_below !== undefined && v < th.warn_below) || (th.warn_above !== undefined && v > th.warn_above)) tone = "warn";
        tile.classList.add("tone-" + tone);
        var flag = el("span", "kpi-flag " + tone, tone === "bad" ? "alert" : tone === "warn" ? "watch" : "on track"); head.appendChild(flag);
      }
      delta.innerHTML = "";
      if (!kv.filtered && isNum(k.delta) && k.compare !== "none") {
        var up = k.delta > 0, good = k.good_when === "none" ? null : ((up && k.good_when === "up") || (!up && k.good_when === "down"));
        var chip = el("span", "chip " + (good === null ? "neutral" : good ? "good" : "bad"), (up ? "▲ " : k.delta < 0 ? "▼ " : "") + (isNum(k.delta_pct) ? Math.abs(k.delta_pct).toFixed(1) + "%" : fmtNum(Math.abs(k.delta), k.format, k.decimals)));
        delta.appendChild(chip); delta.appendChild(el("span", "muted", " " + (k.compare_note || "")));
      } else if (kv.filtered) delta.appendChild(el("span", "muted", "filtered view"));
      else if (k.value_note) delta.appendChild(el("span", "muted", k.value_note));
      spark.innerHTML = "";
      if (k.sparkline && k.spark && k.spark.length > 1 && !kv.filtered) spark.appendChild(sparkline(k.spark, k.good_when));
    };
    return tile;
  }
  function sparkline(values, goodWhen) {
    var w = 160, h = 36, vals = values.map(function (v) { return isNum(v) ? v : null; }), nums = vals.filter(isNum);
    var mn = Math.min.apply(null, nums), mx = Math.max.apply(null, nums), span = mx - mn || 1;
    var pts = vals.map(function (v, i) { return v === null ? null : [(i / (vals.length - 1)) * (w - 4) + 2, h - 3 - ((v - mn) / span) * (h - 8)]; }).filter(Boolean);
    var d = pts.map(function (p, i) { return (i ? "L" : "M") + p[0].toFixed(1) + "," + p[1].toFixed(1); }).join(" ");
    var last = pts[pts.length - 1], first = pts[0];
    var third = Math.max(1, Math.floor(nums.length / 3)), head = nums.slice(0, third), tail = nums.slice(-third);
    var rising = (tail.reduce(function (a, b) { return a + b; }, 0) / tail.length) >= (head.reduce(function (a, b) { return a + b; }, 0) / head.length);   // trend, not the last wiggle
    var color = goodWhen === "none" ? "var(--accent)" : ((rising && goodWhen === "up") || (!rising && goodWhen === "down")) ? "var(--good)" : "var(--bad)";
    var svg = document.createElementNS("http://www.w3.org/2000/svg", "svg"); svg.setAttribute("viewBox", "0 0 " + w + " " + h); svg.setAttribute("class", "spark");
    var area = document.createElementNS("http://www.w3.org/2000/svg", "path"); area.setAttribute("d", d + " L" + last[0].toFixed(1) + "," + (h - 1) + " L" + first[0].toFixed(1) + "," + (h - 1) + " Z"); area.setAttribute("fill", color); area.setAttribute("opacity", "0.12"); svg.appendChild(area);
    var path = document.createElementNS("http://www.w3.org/2000/svg", "path"); path.setAttribute("d", d); path.setAttribute("fill", "none"); path.setAttribute("stroke", color); path.setAttribute("stroke-width", "1.8"); path.setAttribute("stroke-linejoin", "round"); svg.appendChild(path);
    var dot = document.createElementNS("http://www.w3.org/2000/svg", "circle"); dot.setAttribute("cx", last[0]); dot.setAttribute("cy", last[1]); dot.setAttribute("r", "2.6"); dot.setAttribute("fill", color); svg.appendChild(dot);
    return svg;
  }

  // ------------------------------------------------------------------ panels
  var panelCounter = 0;
  function panelCard(p) {
    var card = el("section", "panel panel-" + p.type); card.id = "panel-" + p.id; card.dataset.id = p.id;
    if (p.type === "text" && p.divider) { card.classList.add("divider"); p.w = 12; }
    if (p.type === "text" && p.highlights) card.classList.add("highlights");
    card.style.gridColumn = "span " + Math.min(12, Math.max(2, p.w || 6)); card.style.setProperty("--h", String(p.h || 1));
    var head = el("header", "panel-head"), tt = el("div", "panel-titles");
    var h3 = el("h3", null, "");
    if ((D.layout || {}).panel_numbers && p.type !== "text") { panelCounter += 1; h3.appendChild(el("span", "panel-num", String(panelCounter))); }
    h3.appendChild(document.createTextNode(p.title || "")); tt.appendChild(h3);
    if (p.subtitle) tt.appendChild(el("p", "panel-sub", p.subtitle)); head.appendChild(tt);
    var acts = el("div", "panel-actions");
    if (p.note) { var n = el("button", "ib", "i"); n.type = "button"; n.title = p.note; n.setAttribute("aria-label", "About this panel"); acts.appendChild(n); }
    if (!STATIC || inter.export !== false) {
      if (p.type !== "text") { var csv = el("button", "ib", "CSV"); csv.type = "button"; csv.title = "Download the data behind this panel"; csv.addEventListener("click", function () { downloadCsv(p); }); acts.appendChild(csv); }
      if (p.type !== "text" && p.type !== "table") { var png = el("button", "ib", "PNG"); png.type = "button"; png.title = "Save as image"; png.addEventListener("click", function () { var ch = state.charts[p.id]; if (!ch) return; var a = el("a"); a.href = ch.getDataURL({ pixelRatio: 2, backgroundColor: state.dark ? "#0F1B2D" : "#fff" }); a.download = (p.title || p.id).replace(/[^\w-]+/g, "_") + ".png"; a.click(); }); acts.appendChild(png); }
    }
    var mx = el("button", "ib", "⤢"); mx.type = "button"; mx.title = "Maximise"; mx.addEventListener("click", function () { toggleMax(p.id); }); acts.appendChild(mx);
    head.appendChild(acts); card.appendChild(head);
    var body = el("div", "panel-body"); card.appendChild(body);
    if (p.type === "text") { body.classList.add("text"); body.innerHTML = miniMarkdown(p.text || ""); return card; }
    if (p.type === "table") { body.classList.add("table"); card.__render = function () { renderTable(body, p); }; return card; }
    var crumb = el("div", "breadcrumb hidden"); body.appendChild(crumb);
    var box = el("div", "chart"); body.appendChild(box);
    var foot = el("div", "panel-foot"); card.appendChild(foot);
    card.__render = function () {
      var spec = chartSpec(p), ch = state.charts[p.id];
      if (!ch) { ch = echarts.init(box, null, { renderer: "canvas" }); state.charts[p.id] = ch; ch.on("click", function (ev) { onChartClick(p, ev); }); }
      var opt = daaChartOption(spec); opt.animationDuration = 400; opt.backgroundColor = "transparent"; opt.toolbox = undefined;
      if (opt.grid && !Array.isArray(opt.grid)) opt.grid = Object.assign({}, opt.grid, { top: Math.max(10, (opt.legend && opt.legend.show !== false && (spec.series || []).length > 1) ? 34 : 14) });
      decorate(opt, spec, p);
      ch.setOption(opt, true);
      renderCrumb(crumb, p);
      var n = (spec.labels || []).length || (spec.series && spec.series[0] && spec.series[0].values ? spec.series[0].values.length : 0);
      foot.textContent = (p.window && p.window.partial_last ? "Last " + (p.cube.time ? p.cube.time.grain : "period") + " is partial · " : "") + (p.cube && p.cube.capped ? "Top categories shown · " : "") + (state.cross && state.cross.source !== p.id && (p.cross || []).concat(p.dims_filter || []).indexOf(state.cross.dim) >= 0 ? "Filtered by " + state.cross.dim + " = " + state.cross.value + " · " : "") + (n ? n.toLocaleString() + (p.type === "scatter" || p.type === "histogram" ? " points" : " categories") : "");
    };
    return card;
  }
  // annotations (reference lines / bands / point marks), number formats and sign colours applied to the ECharts option
  function decorate(opt, spec, p) {
    var series = Array.isArray(opt.series) ? opt.series : (opt.series ? [opt.series] : []);
    var horizontal = (spec.style || []).indexOf("horizontal") >= 0 || spec.type === "horizontal_bar";
    var fmtK = p.format || (D.theme || {}).number_format || "", dec = p.decimals;
    if (fmtK && (p.type === "bar" || p.type === "horizontal_bar" || p.type === "stacked_bar" || p.type === "line" || p.type === "area" || p.type === "scatter")) {
      var axes = horizontal ? opt.xAxis : opt.yAxis; (Array.isArray(axes) ? axes : [axes]).forEach(function (ax) { if (ax && ax.type !== "category") ax.axisLabel = Object.assign({}, ax.axisLabel || {}, { formatter: function (v) { return fmtNum(v, fmtK, dec); } }); });
      var lf = function (q) { var v = Array.isArray(q.value) ? q.value[q.value.length - 1] : q.value; return fmtNum(v, fmtK, dec); };
      series.forEach(function (s) { if (s.label && s.label.show) s.label.formatter = lf; if (Array.isArray(s.data)) s.data.forEach(function (d) { if (d && typeof d === "object" && d.label && d.label.show) d.label.formatter = lf; }); });
      if (opt.tooltip) { var orig = opt.tooltip.formatter; opt.tooltip.formatter = function (ps) { if (!Array.isArray(ps)) ps = [ps]; return "<b>" + esc(ps[0].axisValueLabel || ps[0].name || "") + "</b><br>" + ps.map(function (q) { var v = Array.isArray(q.value) ? q.value[q.value.length - 1] : q.value; return q.marker + " " + esc(q.seriesName) + ": <b>" + fmtNum(v, fmtK, dec) + "</b>"; }).join("<br>"); }; }
    }
    if (p.color_by_sign && (p.type === "bar" || p.type === "horizontal_bar")) {
      series.forEach(function (s) { if (s.type !== "bar" || !Array.isArray(s.data)) return; s.data = s.data.map(function (d) { var v = d && typeof d === "object" && "value" in d ? d.value : d; var vv = Array.isArray(v) ? v[v.length - 1] : v; if (!isNum(vv)) return d; var o = d && typeof d === "object" && "value" in d ? Object.assign({}, d) : { value: d }; o.itemStyle = Object.assign({}, o.itemStyle || {}, { color: vv < 0 ? "#D94444" : "#1B7F4F" }); return o; }); });
    }
    var anns = (p.annotations || []).filter(function (a) { return a && a.type; });
    if (!anns.length || !series.length || ["pie", "doughnut", "treemap", "gauge", "funnel", "heatmap"].indexOf(p.type) >= 0) return;
    var s0 = series.find(function (s) { return s.type === "bar" || s.type === "line" || s.type === "scatter"; }) || series[0];
    var lineData = [], areaData = [], pointData = [];
    var vals = (spec.series && spec.series[0] ? spec.series[0].values : []).filter(isNum);
    anns.forEach(function (a) {
      var col = a.color || (a.type === "band" ? "#E6A100" : "#D94444");
      if (a.type === "line") {
        var v = a.value;
        if (a.stat && vals.length) { var sorted = vals.slice().sort(function (x, y) { return x - y; }); v = a.stat === "median" ? sorted[Math.floor(sorted.length / 2)] : a.stat === "max" ? sorted[sorted.length - 1] : a.stat === "min" ? sorted[0] : vals.reduce(function (x, y) { return x + y; }, 0) / vals.length; }
        if (!isNum(v)) return;
        var item = { name: a.label || "", lineStyle: { color: col, type: a.style || "dashed", width: 1.5 }, label: { show: true, formatter: (a.label ? a.label + " " : "") + fmtNum(v, fmtK || "compact", dec), position: horizontal ? "end" : "insideEndTop", color: col, fontSize: 11 } };
        if (a.axis === "x" && !horizontal) item.xAxis = a.label || String(v); else if (horizontal) item.xAxis = v; else item.yAxis = v;
        lineData.push(item);
      } else if (a.type === "band") {
        var lo = isNum(a.from) ? a.from : -Infinity, hi = isNum(a.to) ? a.to : Infinity;
        var seg = horizontal ? [{ xAxis: lo === -Infinity ? "min" : lo, name: a.label || "" }, { xAxis: hi === Infinity ? "max" : hi }] : [{ yAxis: lo === -Infinity ? "min" : lo, name: a.label || "" }, { yAxis: hi === Infinity ? "max" : hi }];
        seg[0].itemStyle = { color: col, opacity: 0.12 }; seg[0].label = { show: !!a.label, position: "insideTopLeft", color: col, fontSize: 11 };
        areaData.push(seg);
      } else if (a.type === "point") {
        var xi = (spec.labels || []).indexOf(a.x); if (xi < 0) return;
        var raw = Array.isArray(s0.data) ? s0.data[xi] : null, yv = raw && typeof raw === "object" && "value" in raw ? raw.value : raw;
        pointData.push({ name: a.label || a.x, coord: horizontal ? [yv, xi] : [xi, yv], value: a.label || "", itemStyle: { color: col }, label: { color: "#fff", fontSize: 10 } });
      }
    });
    if (lineData.length) s0.markLine = { symbol: "none", silent: true, data: (s0.markLine && s0.markLine.data || []).concat(lineData), z: 6 };
    if (areaData.length) s0.markArea = { silent: true, data: (s0.markArea && s0.markArea.data || []).concat(areaData) };
    if (pointData.length) s0.markPoint = { symbol: "pin", symbolSize: 30, data: (s0.markPoint && s0.markPoint.data || []).concat(pointData), z: 6 };
  }
  function renderCrumb(crumb, p) {
    var dr = state.drill[p.id];
    if (!p.drill_path || !p.drill_path.length) { crumb.classList.add("hidden"); return; }
    crumb.innerHTML = ""; crumb.classList.remove("hidden");
    var root = el("button", null, "All " + (p.cube.x || p.drill_path[0]).replace(/_/g, " ").toLowerCase()); root.type = "button"; root.addEventListener("click", function () { state.drill[p.id] = { path: [] }; renderAll(); }); crumb.appendChild(root);
    (dr ? dr.path : []).forEach(function (lv, i) { crumb.appendChild(el("span", "muted", "›")); var b = el("button", null, lv.dim.replace(/_/g, " ") + " = " + lv.value); b.type = "button"; b.addEventListener("click", function () { state.drill[p.id] = { path: dr.path.slice(0, i + 1) }; renderAll(); }); crumb.appendChild(b); });
    var next = nextDrillDim(p); if (next) crumb.appendChild(el("span", "muted", "› click a bar to see " + next.replace(/_/g, " ").toLowerCase()));
  }
  function nextDrillDim(p) {
    var dr = state.drill[p.id] || { path: [] }, cur = effectiveX(p), path = p.drill_path || [];
    var i = path.indexOf(cur);
    if (dr.path.length === 0) return path[0] === cur ? path[1] : path[0];
    return i >= 0 && i + 1 < path.length ? path[i + 1] : null;
  }
  function onChartClick(p, ev) {
    if (STATIC) return;
    var cube = p.cube; if (!cube) return;
    // drill-through hierarchy: a click narrows to the clicked value and regroups by the next level
    if (p.drill_path && p.drill_path.length && ev.componentType === "series" && ev.name !== undefined) {
      var nxt = nextDrillDim(p);
      if (nxt) { var dr = state.drill[p.id] || { path: [] }; dr.path = dr.path.concat([{ dim: effectiveX(p), value: ev.name }]); state.drill[p.id] = dr; renderAll(); return; }
    }
    var dim = null, value = null;
    if (ev.componentType === "series") {
      if (p.type === "heatmap" && Array.isArray(ev.value)) { dim = cube.x; value = ev.name || ev.value[0]; }
      else if (p.type === "treemap") { dim = cube.series_by && ev.treePathInfo && ev.treePathInfo.length > 2 ? cube.series_by : cube.x; value = ev.name; }
      else if (cube.series_by && ev.seriesName && (cube.dims || []).indexOf(cube.series_by) >= 0 && ev.seriesName !== ev.name && (p.cross || []).indexOf(cube.series_by) >= 0 && (p.cross || []).indexOf(cube.x) < 0) { dim = cube.series_by; value = ev.seriesName; }
      else { dim = cube.x; value = ev.name; }
    }
    if (!dim || value === null || value === undefined) return;
    if (inter.cross_filter && (p.cross || []).indexOf(dim) >= 0) {
      if (state.cross && state.cross.dim === dim && String(state.cross.value) === String(value)) state.cross = null; else state.cross = { dim: dim, value: value, source: p.id };
      renderAll(); return;
    }
    if (inter.drill) drill(p, dim, value);
  }
  function drill(p, dim, value) {
    var cube = p.cube, di = cube.columns.indexOf(dim), rows = filteredRows(cube, state.cross && state.cross.source === p.id, p).filter(function (r) { return String(r[di]) === String(value); });
    var modal = $("#modal"), body = $("#modal-body"); $("#modal-title").textContent = p.title + " — " + dim + " = " + value;
    body.innerHTML = ""; body.appendChild(tableOf(cube.columns, rows.slice(0, 500), cube.types || []));
    body.appendChild(el("p", "muted", rows.length.toLocaleString() + " row" + (rows.length === 1 ? "" : "s") + " in the panel data" + (rows.length > 500 ? " (first 500 shown)" : "")));
    modal.classList.remove("hidden");
  }
  function tableOf(cols, rows, types, opts) {
    opts = opts || {};
    var t = el("table", "data"), th = el("thead"), tr = el("tr");
    cols.forEach(function (c, i) { var h = el("th", /INT|DOUBLE|DECIMAL|FLOAT|HUGEINT|REAL/.test(types[i] || "") ? "num" : "", c); tr.appendChild(h); }); th.appendChild(tr); t.appendChild(th);
    var heat = {}; (opts.heat || []).forEach(function (c) { var i = cols.indexOf(c); if (i < 0) return; var vs = (opts.allRows || rows).map(function (r) { return r[i]; }).filter(isNum); if (vs.length) heat[i] = { mn: Math.min.apply(null, vs), mx: Math.max.apply(null, vs) }; });
    var tb = el("tbody");
    rows.forEach(function (r) { var trr = el("tr"); r.forEach(function (v, i) {
      var td = el("td", isNum(v) ? "num" : "", isNum(v) ? fmtNum(v, opts.format, opts.decimals) : (v === null ? "" : String(v)));
      if (heat[i] && isNum(v)) { var h = heat[i], k = h.mx > h.mn ? (v - h.mn) / (h.mx - h.mn) : 0.5; td.classList.add("heat"); td.style.background = state.dark ? "rgba(63,169,245," + (0.08 + k * 0.5).toFixed(2) + ")" : "rgba(0,118,188," + (0.06 + k * 0.42).toFixed(2) + ")"; if (k > 0.65 && !state.dark) td.style.color = "#fff"; }
      if (opts.sign && isNum(v) && v !== 0) td.classList.add(v < 0 ? "neg" : "pos");
      trr.appendChild(td); }); tb.appendChild(trr); });
    if (opts.totals && rows.length) { var tot = el("tr", "totals"); cols.forEach(function (c, i) { var vs = (opts.allRows || rows).map(function (r) { return r[i]; }).filter(isNum); var td = el("td", vs.length ? "num" : "", i === 0 && !vs.length ? "Total" : (vs.length ? fmtNum(vs.reduce(function (a, b) { return a + b; }, 0), opts.format, opts.decimals) : "")); tot.appendChild(td); }); tb.appendChild(tot); }
    t.appendChild(tb); return t;
  }
  function renderTable(body, p) {
    var cube = p.cube, rows = filteredRows(cube, false, p), show = cube.show || cube.columns, idx = show.map(function (c) { return cube.columns.indexOf(c); });
    body.innerHTML = "";
    var bar = el("div", "tbl-bar"), inp = el("input"); inp.type = "search"; inp.placeholder = "Filter rows…"; bar.appendChild(inp);
    var info = el("span", "muted"); bar.appendChild(info); body.appendChild(bar);
    var wrap = el("div", "tbl-scroll"); body.appendChild(wrap);
    var sortCol = -1, dir = 1, page = 0, size = 50, view = rows;
    function draw() {
      var slice = view.slice(page * size, page * size + size).map(function (r) { return idx.map(function (i) { return r[i]; }); });
      wrap.innerHTML = ""; var t = tableOf(show, slice, idx.map(function (i) { return (cube.types || [])[i] || ""; }), { heat: p.heat || [], totals: !!p.totals, sign: !!p.color_by_sign, format: p.format, decimals: p.decimals, allRows: view.map(function (r) { return idx.map(function (i) { return r[i]; }); }) }); wrap.appendChild(t);
      $$("th", t).forEach(function (h, ci) { h.addEventListener("click", function () { dir = sortCol === ci ? -dir : 1; sortCol = ci; var i = idx[ci]; view = view.slice().sort(function (a, b) { var x = a[i], y = b[i]; if (x === null) return 1; if (y === null) return -1; return (isNum(x) && isNum(y) ? x - y : String(x).localeCompare(String(y))) * dir; }); page = 0; draw(); }); });
      info.textContent = view.length.toLocaleString() + " rows · page " + (page + 1) + "/" + Math.max(1, Math.ceil(view.length / size));
      pager.style.display = view.length > size ? "" : "none";
    }
    var pager = el("div", "pager"), prev = el("button", "ib", "‹"), next = el("button", "ib", "›"); prev.type = next.type = "button";
    prev.addEventListener("click", function () { if (page > 0) { page--; draw(); } }); next.addEventListener("click", function () { if ((page + 1) * size < view.length) { page++; draw(); } });
    pager.appendChild(prev); pager.appendChild(next); body.appendChild(pager);
    inp.addEventListener("input", function () { var q = inp.value.toLowerCase(); view = q ? rows.filter(function (r) { return r.some(function (v) { return v !== null && String(v).toLowerCase().indexOf(q) >= 0; }); }) : rows; page = 0; draw(); });
    draw();
  }
  function downloadCsv(p) {
    var cube = p.cube; if (!cube) return;
    var cols, rows;
    if (p.type === "table" || cube.raw) { cols = cube.show || cube.columns; var idx = cols.map(function (c) { return cube.columns.indexOf(c); }); rows = filteredRows(cube, false, p).map(function (r) { return idx.map(function (i) { return r[i]; }); }); }
    else { var keys = [effectiveX(p)].concat(cube.series_by ? [cube.series_by] : []).concat(cube.y_dim ? [cube.y_dim] : []).filter(Boolean); var g = aggregate(cube, keys, filteredRows(cube, false, p)); cols = keys.concat(cube.measures); rows = g.map(function (gr) { return gr.key.concat(gr.vals); }); }
    var lines = [cols.join(",")].concat(rows.map(function (r) { return r.map(function (v) { v = v === null || v === undefined ? "" : String(v); return /[",\n]/.test(v) ? '"' + v.replace(/"/g, '""') + '"' : v; }).join(","); }));
    var a = el("a"); a.href = URL.createObjectURL(new Blob([lines.join("\n")], { type: "text/csv" })); a.download = (p.title || p.id).replace(/[^\w-]+/g, "_") + ".csv"; a.click();
  }
  function miniMarkdown(text) {
    var out = [], lines = String(text).split("\n"), list = null;
    function inl(s) { return esc(s).replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>").replace(/`([^`]+)`/g, "<code>$1</code>").replace(/\*([^*]+)\*/g, "<em>$1</em>"); }
    lines.forEach(function (l) {
      var m;
      if ((m = l.match(/^(#{1,4})\s+(.*)$/))) { if (list) { out.push("</" + list + ">"); list = null; } out.push("<h" + (m[1].length + 2) + ">" + inl(m[2]) + "</h" + (m[1].length + 2) + ">"); }
      else if ((m = l.match(/^\s*[-*]\s+(.*)$/))) { if (list !== "ul") { if (list) out.push("</" + list + ">"); out.push("<ul>"); list = "ul"; } out.push("<li>" + inl(m[1]) + "</li>"); }
      else if ((m = l.match(/^\s*\d+[.)]\s+(.*)$/))) { if (list !== "ol") { if (list) out.push("</" + list + ">"); out.push("<ol>"); list = "ol"; } out.push("<li>" + inl(m[1]) + "</li>"); }
      else if (!l.trim()) { if (list) { out.push("</" + list + ">"); list = null; } }
      else { if (list) { out.push("</" + list + ">"); list = null; } out.push("<p>" + inl(l) + "</p>"); }
    });
    if (list) out.push("</" + list + ">");
    return out.join("");
  }

  // ------------------------------------------------------------------ filters bar
  function filtersBar() {
    var bar = $("#filters"); if (!bar) return;
    bar.innerHTML = "";
    (M.filters || []).forEach(function (f) {
      var wrap = el("label", "filter"), lab = el("span", "flabel", f.label); wrap.appendChild(lab);
      if (f.type === "select" || f.type === "multiselect") {
        var sel = el("select"); if (f.type === "multiselect") { sel.multiple = true; sel.size = Math.min(4, (f.options || []).length || 1); }
        if (f.type === "select") { var o0 = el("option", null, "All"); o0.value = ""; sel.appendChild(o0); }
        (f.options || []).forEach(function (v) { var o = el("option", null, String(v)); o.value = String(v); sel.appendChild(o); });
        if (f.default !== null && f.default !== undefined && !state.filters[f.column]) { sel.value = String(f.default); applySet(f.column, [String(f.default)]); }
        if (state.filters[f.column] && state.filters[f.column].type === "set") { var want = state.filters[f.column].set; Array.prototype.slice.call(sel.options).forEach(function (o) { o.selected = want.has(o.value); }); }
        sel.addEventListener("change", function () { var vals = Array.prototype.slice.call(sel.selectedOptions).map(function (o) { return o.value; }).filter(function (v) { return v !== ""; }); applySet(f.column, vals); renderAll(); });
        wrap.appendChild(sel);
      } else if (f.type === "search") {
        var inp = el("input"); inp.type = "search"; inp.placeholder = "contains…"; inp.addEventListener("input", function () { var t = inp.value.trim().toLowerCase(); if (t) state.filters[f.column] = { type: "text", text: t }; else delete state.filters[f.column]; renderAll(); }); wrap.appendChild(inp);
      } else if (f.type === "daterange") {
        var a = el("input"), b = el("input"); a.type = b.type = "date"; a.value = (f.min || "").slice(0, 10); b.value = (f.max || "").slice(0, 10); a.min = b.min = (f.min || "").slice(0, 10); a.max = b.max = (f.max || "").slice(0, 10);
        var upd = function () { var mn = a.value, mx = b.value; if ((mn && mn !== (f.min || "").slice(0, 10)) || (mx && mx !== (f.max || "").slice(0, 10))) state.filters[f.column] = { type: "daterange", min: mn || null, max: mx || null }; else delete state.filters[f.column]; renderAll(); };
        a.addEventListener("change", upd); b.addEventListener("change", upd); var fr = el("div", "frow"); fr.appendChild(a); fr.appendChild(el("span", "muted", "–")); fr.appendChild(b); wrap.appendChild(fr);
      } else if (f.type === "range") {
        var ra = el("input"), rb = el("input"); ra.type = rb.type = "number"; ra.placeholder = String(f.min); rb.placeholder = String(f.max);
        var upd2 = function () { var mn = ra.value === "" ? null : Number(ra.value), mx = rb.value === "" ? null : Number(rb.value); if (mn !== null || mx !== null) state.filters[f.column] = { type: "range", min: mn, max: mx }; else delete state.filters[f.column]; renderAll(); };
        ra.addEventListener("change", upd2); rb.addEventListener("change", upd2); var fr2 = el("div", "frow"); fr2.appendChild(ra); fr2.appendChild(el("span", "muted", "–")); fr2.appendChild(rb); wrap.appendChild(fr2);
      }
      bar.appendChild(wrap);
    });
    var reset = el("button", "btn ghost", "Reset"); reset.type = "button"; reset.addEventListener("click", function () { state.filters = {}; state.cross = null; filtersBar(); renderAll(); }); bar.appendChild(reset);
  }
  function applySet(col, vals) { if (vals.length) state.filters[col] = { type: "set", set: new Set(vals) }; else delete state.filters[col]; }

  // ------------------------------------------------------------------ layout / theme / render
  function pageVisible(elm) { var pg = elm.closest(".page"); return !pg || pg.classList.contains("active") || document.body.classList.contains("printing"); }
  function saveHash() {
    if (STATIC) return;
    try {
      var f = {}; Object.keys(state.filters).forEach(function (k) { var v = state.filters[k]; f[k] = v.type === "set" ? { type: "set", values: Array.from(v.set) } : v; });
      var payload = { f: f, c: state.cross, d: state.drill };
      var page = ($(".page.active") || {}).dataset ? $(".page.active").dataset.page : "";
      var enc = (Object.keys(f).length || state.cross || Object.keys(state.drill).some(function (k) { return state.drill[k].path.length; })) ? "&s=" + encodeURIComponent(btoa(unescape(encodeURIComponent(JSON.stringify(payload))))) : "";
      history.replaceState(null, "", "#" + (page && $$(".page").length > 1 ? "page-" + page + (enc ? "&" : "") : "") + enc.replace(/^&/, ""));
    } catch (e) { /* ignore */ }
  }
  function loadHash() {
    try {
      var m = /[#&]s=([^&]+)/.exec(location.hash); if (!m) return;
      var payload = JSON.parse(decodeURIComponent(escape(atob(decodeURIComponent(m[1])))));
      Object.keys(payload.f || {}).forEach(function (k) { var v = payload.f[k]; state.filters[k] = v.type === "set" ? { type: "set", set: new Set(v.values || []) } : v; });
      if (payload.c) state.cross = payload.c; if (payload.d) state.drill = payload.d;
    } catch (e) { /* ignore */ }
  }
  function renderAll() {
    $$(".kpi").forEach(function (t) { if (t.__render) t.__render(); });
    $$(".panel").forEach(function (c) { if (!c.__render) return; if (pageVisible(c)) { c.__render(); c.__stale = false; } else c.__stale = true; });
    var chip = $("#cross-chip");
    if (chip) { if (state.cross) { chip.classList.remove("hidden"); chip.textContent = state.cross.dim + " = " + state.cross.value + "  ×"; } else chip.classList.add("hidden"); }
    var nf = Object.keys(state.filters).length; var fc = $("#filter-count"); if (fc) fc.textContent = nf ? nf + " filter" + (nf === 1 ? "" : "s") + " on" : "";
    saveHash();
  }
  function showPage(id, silent) {
    $$(".page").forEach(function (p) { p.classList.toggle("active", p.dataset.page === id); });
    $$("#page-nav .tab").forEach(function (t) { t.classList.toggle("on", t.dataset.page === id); });
    if (!silent) saveHash();
    $$(".page.active .panel").forEach(function (c) { if (c.__render && (c.__stale || !state.charts[c.dataset.id])) { c.__render(); c.__stale = false; } });
    setTimeout(function () { $$(".page.active .panel").forEach(function (c) { var ch = state.charts[c.dataset.id]; if (ch) ch.resize(); }); }, 30);
  }
  function setDark(on) {
    state.dark = on; document.documentElement.classList.toggle("dark", on);
    var b = $("#theme-toggle"); if (b) b.textContent = on ? "Light" : "Dark";
    try { localStorage.setItem("daa.dash.dark", on ? "1" : "0"); } catch (e) { /* ignore */ }
    Object.keys(state.charts).forEach(function (k) { state.charts[k].dispose(); }); state.charts = {};
    $$(".panel .chart").forEach(function (b) { b.innerHTML = ""; });
    renderAll();
  }
  function toggleMax(id) {
    var card = $("#panel-" + id); if (!card) return;
    var on = !card.classList.contains("max");
    $$(".panel.max").forEach(function (c) { c.classList.remove("max"); });
    document.body.classList.toggle("has-max", on); if (on) card.classList.add("max");
    setTimeout(function () { Object.keys(state.charts).forEach(function (k) { state.charts[k].resize(); }); }, 60);
  }
  function build() {
    var th = D.theme || {};
    document.documentElement.style.setProperty("--accent", th.accent || "#0076BC");
    if (th.brand && th.brand.heading && !(th.preset === "dark")) document.documentElement.style.setProperty("--navy", th.brand.heading);
    if (th.brand && th.brand.surface_tint) document.documentElement.style.setProperty("--chip", th.brand.surface_tint);
    if (th.font) document.documentElement.style.setProperty("--font", '"' + th.font + '", "Segoe UI", system-ui, sans-serif');
    document.documentElement.classList.add("theme-" + (th.preset || "spectrum"), "density-" + (th.density || "comfortable"), "corners-" + (th.corners || "rounded"), "kpi-" + (th.kpi_style || "cards"));
    if (STATIC) document.documentElement.classList.add("static");
    loadHash();
    // pages (tabs): each page has its own KPI strip and grid; charts on hidden pages are drawn when the page opens
    var pages = (M.pages && M.pages.length) ? M.pages : [{ id: "pg1", title: "Overview", panels: (M.panels || []).map(function (p) { return p.id; }), kpis: (M.kpis || []).map(function (k) { return k.id; }) }];
    var byPanel = {}; (M.panels || []).forEach(function (p) { byPanel[p.id] = p; });
    var byKpi = {}; (M.kpis || []).forEach(function (k) { byKpi[k.id] = k; });
    var host = $("#pages"), nav = $("#page-nav");
    pages.forEach(function (pg, i) {
      var sec = el("section", "page" + (i === 0 ? " active" : "")); sec.id = "page-" + pg.id; sec.dataset.page = pg.id;
      if (pages.length > 1) { var h = el("h2", "page-title", pg.title); sec.appendChild(h); if (pg.note) sec.appendChild(el("p", "page-note", pg.note)); }
      var kpis = el("div", "kpis"); if ((D.layout || {}).kpi_columns) kpis.classList.add("cols-" + Math.min(6, Math.max(2, D.layout.kpi_columns)));
      (pg.kpis || []).forEach(function (id) { if (byKpi[id]) kpis.appendChild(kpiTile(byKpi[id])); }); if (!(pg.kpis || []).length) kpis.classList.add("hidden"); sec.appendChild(kpis);
      var grid = el("div", "grid"); sec.appendChild(grid);
      (pg.panels || []).forEach(function (id) {
        var pp = byPanel[id]; if (!pp) return;
        if (pp.type === "text" && (pp.divider || pp.highlights)) {       // full-width blocks between grids, sized by their content
          var block = panelCard(pp); block.classList.add("standalone"); sec.appendChild(block);
          grid = el("div", "grid"); sec.appendChild(grid);
        } else grid.appendChild(panelCard(pp));
      });
      if (!grid.children.length) grid.remove();
      host.appendChild(sec);
      if (pages.length > 1) { var tab = el("button", "tab" + (i === 0 ? " on" : ""), pg.title); tab.type = "button"; tab.dataset.page = pg.id; tab.addEventListener("click", function () { showPage(pg.id); }); nav.appendChild(tab); }
    });
    if (pages.length <= 1) nav.classList.add("hidden");
    var grid = host;
    if (location.hash && location.hash.indexOf("#page-") === 0 && pages.length > 1) showPage(location.hash.slice(6), true);
    filtersBar();
    var tog = $("#theme-toggle"); if (tog) { if (!inter.theme_toggle || STATIC) tog.classList.add("hidden"); tog.addEventListener("click", function () { setDark(!state.dark); }); }
    var pr = $("#print"); if (pr) pr.addEventListener("click", function () { window.print(); });
    var chip = $("#cross-chip"); if (chip) chip.addEventListener("click", function () { state.cross = null; renderAll(); });
    $$("[data-close]").forEach(function (b) { b.addEventListener("click", function () { $("#modal").classList.add("hidden"); }); });
    document.addEventListener("keydown", function (e) { if (e.key === "Escape") { $("#modal").classList.add("hidden"); if (document.body.classList.contains("has-max")) toggleMax($(".panel.max").dataset.id); } });
    var dark = state.dark; try { var s = localStorage.getItem("daa.dash.dark"); if (s !== null && inter.theme_toggle) dark = s === "1"; } catch (e) { /* ignore */ }
    document.documentElement.classList.toggle("dark", dark); state.dark = dark; var b = $("#theme-toggle"); if (b) b.textContent = dark ? "Light" : "Dark";
    renderAll();
    if (window.ResizeObserver) { var ro = new ResizeObserver(function () { Object.keys(state.charts).forEach(function (k) { state.charts[k].resize(); }); }); ro.observe(grid); }
    window.addEventListener("resize", function () { Object.keys(state.charts).forEach(function (k) { state.charts[k].resize(); }); });
    window.addEventListener("beforeprint", function () { document.body.classList.add("printing"); renderAll(); Object.keys(state.charts).forEach(function (k) { state.charts[k].resize(); }); });
    window.addEventListener("afterprint", function () { document.body.classList.remove("printing"); Object.keys(state.charts).forEach(function (k) { state.charts[k].resize(); }); });
    window.__daaDashboardReady = true;
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", build); else build();
})();
