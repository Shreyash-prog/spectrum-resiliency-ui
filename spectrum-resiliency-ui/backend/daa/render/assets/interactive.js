/* Interactive layer for exported HTML reports and charts: light/dark mode, colour palettes, per-chart tools, table heat.
   Everything runs from this one file; nothing is fetched. Preferences are kept in localStorage when the browser allows it
   (a sandboxed or private window simply starts from the defaults each time). */
(function () {
  "use strict";
  var PALS = window.__DAA_PALETTES__ || [];
  if (!PALS.length) PALS = [{ id: "spectrum", name: "Spectrum", note: "", light: { cat: ["#0076BC", "#D9620A", "#6B7686", "#1E8E53"], seq: ["#E5F1FD", "#0076BC"] }, dark: { cat: ["#4DA8EA", "#F08A3C", "#9AA6B6", "#4CC38A"], seq: ["#1F2937", "#4DA8EA"] }, status: { good: "#1B7F4F", warn: "#9A5200", bad: "#C0302F", info: "#2C5896" } }];
  var DEFAULT = window.__DAA_DEFAULT_PALETTE__ || (PALS[0] && PALS[0].id);
  var CHARTS = window.__DAA_CHARTS__ || [];
  var KT = "daa-theme", KP = "daa-palette";
  var live = null;

  function get(k) { try { return localStorage.getItem(k); } catch (e) { return null; } }
  function put(k, v) { try { localStorage.setItem(k, v); } catch (e) { /* not available here */ } }
  function palById(id) { for (var i = 0; i < PALS.length; i++) if (PALS[i].id === id) return PALS[i]; return PALS[0]; }
  function systemTheme() { return window.matchMedia && matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light"; }

  var state = { theme: get(KT) === "dark" || get(KT) === "light" ? get(KT) : (window.__DAA_DEFAULT_THEME__ === "dark" || window.__DAA_DEFAULT_THEME__ === "light" ? window.__DAA_DEFAULT_THEME__ : systemTheme()), pal: palById(get(KP) || DEFAULT).id, printing: false, labels: {} };

  function pal() { return palById(state.pal); }
  function tone() { return pal()[state.theme]; }
  function say(msg) { if (live) { live.textContent = ""; setTimeout(function () { live.textContent = msg; }, 30); } }

  /* ---------- theme and palette on the page ---------- */
  function applyPage() {
    var root = document.documentElement, t = tone(), p = pal();
    root.setAttribute("data-theme", state.theme);
    root.setAttribute("data-palette", p.id);
    if (p.id !== DEFAULT) root.setAttribute("data-pal-user", "1"); else root.removeAttribute("data-pal-user");   // a colour set was picked: the cover, headers, links and accents follow it
    for (var i = 0; i < 4; i++) root.style.setProperty("--c" + (i + 1), t.cat[i]);
    root.style.setProperty("--st-good", p.status.good); root.style.setProperty("--st-warn", p.status.warn);
    root.style.setProperty("--st-bad", p.status.bad); root.style.setProperty("--st-info", p.status.info);
    root.style.setProperty("--seq-lo", t.seq[0]); root.style.setProperty("--seq-hi", t.seq[t.seq.length - 1]);
    window.daaChartTheme = state.theme;
    var tb = document.getElementById("dx-theme");
    if (tb) tb.setAttribute("aria-pressed", state.theme === "dark" ? "true" : "false");
    var sel = document.getElementById("dx-palette");
    if (sel && sel.value !== p.id) sel.value = p.id;
    var sw = document.getElementById("dx-swatches");
    if (sw) sw.innerHTML = t.cat.slice(0, 6).map(function (c) { return '<i style="background:' + c + '"></i>'; }).join("");
    var note = document.getElementById("dx-note");
    if (note) note.textContent = p.note || "";
  }

  /* ---------- charts ---------- */
  function mixHex(a, b, t) {
    function ch(h, i) { return parseInt(h.slice(1 + i * 2, 3 + i * 2), 16); }
    var o = "#"; for (var i = 0; i < 3; i++) { var v = Math.round(ch(a, i) * (1 - t) + ch(b, i) * t); o += (v < 16 ? "0" : "") + v.toString(16); } return o;
  }
  function paletteColors() {
    // the palette twice over: a chart with more series than colours repeats instead of falling back to the engine's own (unvetted) list
    var c = tone().cat; return c.concat(c.map(function (x) { return mixHex(x, state.theme === "dark" ? "#FFFFFF" : "#000000", 0.18); }));
  }
  function cleanStyle(spec) {
    if (Array.isArray(spec.style)) spec.style = spec.style.filter(function (w) { return !/^(dark|light|vivid|pastel|colorblind|monochrome)$/i.test(String(w)); });
    return spec;
  }
  var SYMBOLS = ["circle", "rect", "triangle", "diamond", "roundRect", "pin", "arrow"];
  var DASHES = ["solid", "dashed", "dotted"];
  function build(entry, size, withTitle) {
    var spec = JSON.parse(JSON.stringify(entry.spec)), p = pal(), t = tone(), o;
    if (spec.type === "custom" && spec.option) { o = daaChartOption(spec, size); o.color = t.cat; }   // through the shared builder, which makes a raw option drawable (missing axes)
    else {
      cleanStyle(spec); spec.colors = paletteColors();
      if (entry.hide_title && !withTitle) spec.title = "";                    // the page headline already carries this chart's title
      if (state.labels[entry.id] && /^(bar|horizontal_bar|line|area|mixed|scatter)$/.test(spec.type) && !spec.stacked) {
        spec.style = (spec.style || []).concat(["labels"]);                   // formatted like every other number of the chart (%, K, M)
      }
      o = window.daaChartOption(spec, size);
    }
    if (entry.hide_title && !withTitle) o.toolbox = undefined;                  // no title row to sit in; the Download PNG button is right above
    o.backgroundColor = "rgba(0,0,0,0)";
    var vm = o.visualMap; if (vm) (Array.isArray(vm) ? vm : [vm]).forEach(function (v) { v.inRange = { color: t.seq }; });
    if (o.legend) (Array.isArray(o.legend) ? o.legend : [o.legend]).forEach(function (l) { l.selectedMode = true; });
    var series = Array.isArray(o.series) ? o.series : o.series ? [o.series] : [];
    if (p.patterns) {
      o.aria = { enabled: true, decal: { show: true } };                       // hatch fills so print and greyscale never depend on colour
      series.forEach(function (s, i) {
        if (s.type === "line") { s.lineStyle = Object.assign({}, s.lineStyle, { type: DASHES[i % DASHES.length], width: 2.5 }); s.symbol = SYMBOLS[i % SYMBOLS.length]; s.showSymbol = true; s.symbolSize = 8; }
        if (s.type === "scatter") { s.symbol = SYMBOLS[i % SYMBOLS.length]; s.symbolSize = 11; }
      });
    }
    if (state.labels[entry.id]) series.forEach(function (s) { if (!(s.label && s.label.show && s.label.formatter)) s.label = Object.assign({}, s.label, { show: true }); });
    return o;
  }
  /* ---------- a chart that cannot be shown says why, in its own place: never an empty box ---------- */
  var lastError = "";
  window.addEventListener("error", function (e) { lastError = String((e && e.message) || lastError).slice(0, 200); });
  function about(entry) {
    var sp = entry.spec || {}, se = Array.isArray(sp.series) ? sp.series : (sp.option && Array.isArray(sp.option.series) ? sp.option.series : []);
    return "type " + (sp.type || "?") + ", " + (Array.isArray(sp.labels) ? sp.labels.length : 0) + " labels, " + se.length + " series" +
      (se.length ? " (" + se.slice(0, 3).map(function (x) { var v = x && (x.values || x.data); return (Array.isArray(v) ? v.length : 0) + " values"; }).join(", ") + ")" : "");
  }
  function explain(el, entry, why) {
    var old = typeof echarts !== "undefined" && echarts.getInstanceByDom(el); if (old) old.dispose();
    el.__chart = null;
    el.innerHTML = '<p class="dx-err"></p><p class="dx-err" style="font-size:12px;opacity:.8"></p>';
    el.firstChild.textContent = "This chart could not be drawn: " + why + " Use View data for its numbers.";
    el.lastChild.textContent = "Details for support: " + about(entry) + (lastError ? "; browser error: " + lastError : "") + "; report build " + (window.__DAA_BUILD__ || "unknown") + ".";
  }
  function drawn(el) {
    var cs = el.querySelectorAll("canvas"), i, j, c, d;
    for (i = 0; i < cs.length; i++) {
      c = cs[i]; if (!c.width || !c.height) continue;
      try { d = c.getContext("2d").getImageData(0, 0, c.width, c.height).data; } catch (e) { return true; }     // cannot look: assume it drew
      for (j = 3; j < d.length; j += 28) if (d[j] > 0) return true;
    }
    return false;
  }
  function check(entry) {
    var el = document.getElementById(entry.id);
    if (!el || el.querySelector(".dx-err") || !el.clientWidth) return;
    if (!el.__chart || !drawn(el)) explain(el, entry, !el.__chart ? "it was never started." : "nothing was painted (the chart has no drawable points, or the browser stopped it).");
  }
  function render(entry) {
    var el = document.getElementById(entry.id);
    if (!el) return;
    if (typeof echarts === "undefined" || typeof daaChartOption !== "function") {
      explain(el, entry, (typeof echarts === "undefined" ? "the chart library" : "the chart builder") + " did not load in this file."); return;
    }
    var old = echarts.getInstanceByDom(el); if (old) old.dispose();
    el.innerHTML = "";
    var ch = echarts.init(el, null, { renderer: "canvas" });
    try { ch.setOption(build(entry, { width: el.clientWidth, height: el.clientHeight }), true); } catch (e) { explain(el, entry, String((e && e.message) || e).slice(0, 200) + "."); return; }
    el.__chart = ch; el.__w = el.clientWidth;
    el.setAttribute("role", "img");
    el.setAttribute("aria-label", (entry.spec && entry.spec.title ? entry.spec.title + ". " : "") + "Chart. Use the Data button below it to read the numbers as a table.");
    clearTimeout(el.__chk); el.__chk = setTimeout(function () { check(entry); }, 1800);       // after the opening animation
  }
  function renderAll() { CHARTS.forEach(render); }

  /* ---------- the data behind a chart (CSV and the accessible table) ---------- */
  function flatten(nodes, path, out) {
    (nodes || []).forEach(function (n) { var p = path.concat([n.name]); out.push([p.join(" > "), n.value === undefined ? "" : n.value]); if (n.children) flatten(n.children, p, out); });
  }
  function rowsOf(spec) {
    var t = spec.type, s = spec.series || [], L = spec.labels || [], r = [], i, j;
    if (t === "heatmap") { var ys = spec.y_labels || []; r = (s[0] ? s[0].values : []).map(function (row, k) { return [ys[k] === undefined ? k + 1 : ys[k]].concat(row); }); return { cols: [""].concat(L), rows: r }; }
    if (t === "scatter") { s.forEach(function (x) { (x.values || []).forEach(function (pt) { r.push(Array.isArray(pt) ? [x.name, pt[0], pt[1]] : [x.name, pt.x, pt.y]); }); }); return { cols: ["series", spec.x_label || "x", spec.y_label || "y"], rows: r }; }
    if (t === "treemap" || t === "sunburst") { flatten(spec.data, [], r); return { cols: ["path", "value"], rows: r }; }
    if (t === "sankey") return { cols: ["source", "target", "value"], rows: (spec.links || []).map(function (l) { return [l.source, l.target, l.value]; }) };
    if (t === "gauge") return { cols: ["name", "value"], rows: [[spec.title || "value", spec.value]] };
    if (t === "candlestick" || t === "boxplot") { for (i = 0; i < L.length; i++) r.push([L[i], JSON.stringify(s[0] && s[0].values[i])]); return { cols: ["label", t], rows: r }; }
    if (t === "histogram") return { cols: ["value"], rows: ((s[0] && s[0].values) || []).map(function (v) { return [v]; }) };
    if (L.length && s.length) { for (i = 0; i < L.length; i++) { var row = [L[i]]; for (j = 0; j < s.length; j++) row.push(s[j].values[i] === undefined ? "" : s[j].values[i]); r.push(row); } return { cols: [(spec.horizontal && !spec.axis_norm ? spec.y_label || spec.x_label : spec.x_label) || "label"].concat(s.map(function (x) { return x.name; })), rows: r }; }
    return { cols: ["data"], rows: [[JSON.stringify(spec.option ? "custom chart" : spec.data || "")]] };
  }
  function numCol(d, ci) { return d.rows.length > 0 && d.rows.every(function (r) { return typeof r[ci] === "number" || r[ci] === "" || r[ci] === null; }) && d.rows.some(function (r) { return typeof r[ci] === "number"; }); }
  function csvCell(v) { v = v === null || v === undefined ? "" : String(v); return /[",\n]/.test(v) ? '"' + v.replace(/"/g, '""') + '"' : v; }
  function download(name, href) { var a = document.createElement("a"); a.href = href; a.download = name; document.body.appendChild(a); a.click(); a.remove(); }
  function fileName(entry, ext) { return String((entry.spec && entry.spec.title) || entry.id).replace(/[^\w.-]+/g, "_").slice(0, 60) + "." + ext; }

  function tools(entry) {
    var el = document.getElementById(entry.id); if (!el || el.__tools) return; el.__tools = true;
    var bar = document.createElement("div"); bar.className = "dx-ctools"; bar.setAttribute("role", "toolbar"); bar.setAttribute("aria-label", "Chart tools");
    bar.innerHTML = '<button type="button" data-a="png">Download PNG</button><button type="button" data-a="csv">Download CSV</button>' +
                    '<button type="button" data-a="labels" aria-pressed="false">Data labels</button><button type="button" data-a="data" aria-expanded="false">View data</button>';
    el.parentNode.insertBefore(bar, el);
    var box = document.createElement("div"); box.className = "dx-data"; box.hidden = true; el.parentNode.insertBefore(box, el.nextSibling);
    bar.addEventListener("click", function (ev) {
      var b = ev.target.closest("button"); if (!b) return; var a = b.getAttribute("data-a");
      if (a === "png" && el.__chart) download(fileName(entry, "png"), pngOf(entry, el));
      if (a === "csv") { var d = rowsOf(entry.spec); var lines = [d.cols.map(csvCell).join(",")].concat(d.rows.map(function (r) { return r.map(csvCell).join(","); }));
        download(fileName(entry, "csv"), URL.createObjectURL(new Blob(["﻿" + lines.join("\n")], { type: "text/csv" }))); }
      if (a === "labels") { var on = b.getAttribute("aria-pressed") !== "true"; b.setAttribute("aria-pressed", on ? "true" : "false"); state.labels[entry.id] = on; render(entry); }
      if (a === "data") {
        var open = box.hidden; box.hidden = !open; b.setAttribute("aria-expanded", open ? "true" : "false");
        if (open && !box.firstChild) { var d2 = rowsOf(entry.spec), h = "<table class='data'><caption class='sr-only'>Data behind the chart</caption><thead><tr>" + d2.cols.map(function (c, ci) { return "<th" + (numCol(d2, ci) ? ' class="num"' : "") + ">" + esc(c) + "</th>"; }).join("") + "</tr></thead><tbody>";
          d2.rows.slice(0, 2000).forEach(function (r) { h += "<tr>" + r.map(function (v, ci) { return "<td" + (typeof v === "number" ? ' class="num"' : "") + ">" + esc(cellText(v)) + "</td>"; }).join("") + "</tr>"; }); box.innerHTML = h + "</tbody></table>"; }
      }
    });
  }
  // The picture a person downloads always carries the chart's title, also when the page shows it only as the headline.
  function pngOf(entry, el) {
    var bg = state.theme === "dark" ? "#1C1C1E" : "#FFFFFF", opts = { type: "png", pixelRatio: 2, backgroundColor: bg };
    if (!entry.hide_title) return el.__chart.getDataURL(opts);
    var w = Math.max(640, el.clientWidth), h = el.clientHeight + 40, box = document.createElement("div"), url;
    box.style.cssText = "position:absolute;left:-10000px;top:0;width:" + w + "px;height:" + h + "px";
    document.body.appendChild(box);
    try { var ch = echarts.init(box, null, { renderer: "canvas" }), o = build(entry, { width: w, height: h }, true); o.animation = false; o.toolbox = undefined; ch.setOption(o, true); url = ch.getDataURL(opts); ch.dispose(); }
    catch (e) { url = el.__chart.getDataURL(opts); }
    box.remove();
    return url;
  }
  function cellText(v) { return typeof v === "number" && isFinite(v) ? (Number.isInteger(v) ? v.toLocaleString("en-US") : v.toLocaleString("en-US", { maximumFractionDigits: 4 })) : (v === null || v === undefined ? "" : String(v)); }
  function esc(s) { return String(s === null || s === undefined ? "" : s).replace(/[&<>"']/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]; }); }

  /* ---------- table heat: shade numbers with the palette's sequential ramp ---------- */
  function hexRgb(h) { return [parseInt(h.slice(1, 3), 16), parseInt(h.slice(3, 5), 16), parseInt(h.slice(5, 7), 16)]; }
  function rampAt(ramp, f) {
    var x = Math.max(0, Math.min(1, f)) * (ramp.length - 1), i = Math.min(ramp.length - 2, Math.floor(x)), u = x - i, a = hexRgb(ramp[i]), b = hexRgb(ramp[i + 1]);
    return [0, 1, 2].map(function (k) { return Math.round(a[k] + (b[k] - a[k]) * u); });
  }
  function lumOf(c) { var l = c.map(function (v) { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); }); return 0.2126 * l[0] + 0.7152 * l[1] + 0.0722 * l[2]; }
  function heat(w) {
    var tb = w.querySelector("tbody"), on = w.getAttribute("data-heat") === "1", data;
    try { data = JSON.parse(w.querySelector('script[type="application/json"]').textContent); } catch (e) { return; }
    var cells = tb.querySelectorAll("td");
    if (!on) { for (var z = 0; z < cells.length; z++) { cells[z].style.background = ""; cells[z].style.color = ""; } return; }
    var mins = [], maxs = [], ramp = tone().seq;
    data.numeric.forEach(function (isNum, ci) { if (!isNum) return; var lo = Infinity, hi = -Infinity; data.rows.forEach(function (r) { var v = r[ci]; if (typeof v === "number") { if (v < lo) lo = v; if (v > hi) hi = v; } }); mins[ci] = lo; maxs[ci] = hi; });
    tb.querySelectorAll("tr").forEach(function (tr) {
      tr.querySelectorAll("td").forEach(function (td, ci) {
        if (!data.numeric[ci]) return;
        var v = parseFloat(String(td.getAttribute("title") || td.textContent).replace(/,/g, "")); if (isNaN(v) || maxs[ci] === mins[ci]) return;
        var c = rampAt(ramp, (v - mins[ci]) / (maxs[ci] - mins[ci]));
        td.style.background = "rgb(" + c.join(",") + ")"; td.style.color = lumOf(c) > 0.32 ? "#111827" : "#FFFFFF";
      });
    });
  }
  function tables() {
    document.querySelectorAll(".tbl-wrap").forEach(function (w) {
      var bar = w.querySelector(".tbl-bar"); if (!bar || w.__heat) return; w.__heat = true;
      var b = document.createElement("button"); b.type = "button"; b.className = "heatbtn"; b.textContent = "Heat"; b.setAttribute("aria-pressed", "false"); b.title = "Shade the numbers with the colour scale";
      bar.appendChild(b);
      b.addEventListener("click", function () { var on = w.getAttribute("data-heat") !== "1"; w.setAttribute("data-heat", on ? "1" : "0"); b.setAttribute("aria-pressed", on ? "true" : "false"); heat(w); });
      new MutationObserver(function () { if (w.getAttribute("data-heat") === "1") heat(w); }).observe(w.querySelector("tbody"), { childList: true });
    });
  }
  function reheat() { document.querySelectorAll('.tbl-wrap[data-heat="1"]').forEach(heat); }

  /* ---------- the bar at the top ---------- */
  function wire() {
    live = document.getElementById("dx-live");
    var sel = document.getElementById("dx-palette");
    if (sel) {
      sel.innerHTML = PALS.map(function (p) { return '<option value="' + p.id + '">' + esc(p.name) + "</option>"; }).join("");
      sel.value = state.pal;
      sel.addEventListener("change", function () { state.pal = sel.value; put(KP, state.pal); update("Colours: " + pal().name); });
    }
    var tb = document.getElementById("dx-theme");
    if (tb) tb.addEventListener("click", function () { state.theme = state.theme === "dark" ? "light" : "dark"; put(KT, state.theme); update((state.theme === "dark" ? "Dark" : "Light") + " mode"); });
    if (window.matchMedia) {
      var mq = matchMedia("(prefers-color-scheme: dark)"), onSys = function () { if (!get(KT) && !window.__DAA_DEFAULT_THEME__) { state.theme = systemTheme(); update(); } };
      if (mq.addEventListener) mq.addEventListener("change", onSys); else if (mq.addListener) mq.addListener(onSys);
    }
  }
  function update(msg) { applyPage(); renderAll(); reheat(); if (msg) say(msg); }

  // a new width means new wrapping (title lines, label gutter, legend place): the chart is laid out again, not only stretched
  var rz = null;
  window.addEventListener("resize", function () {
    CHARTS.forEach(function (c) { var el = document.getElementById(c.id); if (el && el.__chart) el.__chart.resize(); });
    clearTimeout(rz);
    rz = setTimeout(function () { CHARTS.forEach(function (c) { var el = document.getElementById(c.id); if (el && el.__chart && Math.abs((el.__w || 0) - el.clientWidth) > 8) render(c); }); }, 140);
  });
  // printing always uses the light page; the chosen palette stays
  window.addEventListener("beforeprint", function () { if (state.theme === "dark") { state.printing = true; state.theme = "light"; applyPage(); renderAll(); } });
  window.addEventListener("afterprint", function () { if (state.printing) { state.printing = false; state.theme = get(KT) === "light" ? "light" : (get(KT) === "dark" ? "dark" : (window.__DAA_DEFAULT_THEME__ || systemTheme())); applyPage(); renderAll(); } });

  function start() {
    wire(); applyPage(); renderAll(); CHARTS.forEach(tools); tables(); reheat();
    // a small handle for tests and for people who want to script the file
    window.daaExport = {
      state: state, palettes: PALS,
      set: function (theme, paletteId) { if (theme) state.theme = theme; if (paletteId) state.pal = palById(paletteId).id; update(); },
      seriesColors: function (id) {
        var el = document.getElementById(id), ch = el && el.__chart; if (!ch) return [];
        var out = [];
        try {
          ch.getModel().eachSeries(function (s) {
            var d = s.getData(), type = s.subType || s.type;
            if (/pie|funnel|sunburst|treemap|sankey/.test(type)) { for (var i = 0; i < d.count(); i++) out.push(String((d.getItemVisual(i, "style") || {}).fill || "").toLowerCase()); }
            else out.push(String((d.getVisual("style") || {}).fill || (d.getVisual("style") || {}).stroke || "").toLowerCase());
          });
        } catch (e) { /* older engines: fall back to the option's colour list */ }
        return out;
      }
    };
    document.documentElement.setAttribute("data-dx-ready", "1");
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start); else start();
})();
