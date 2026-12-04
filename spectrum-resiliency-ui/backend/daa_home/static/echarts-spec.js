/* Spectrum Data Analysis Agent: chart spec -> Apache ECharts option.
   Used by the chat UI, by generated HTML files and by the server (headless Chromium), so a chart looks the same
   everywhere. Spec format: see app/filegen.py validate_chart().

   Visual rules (one system for every chart, after Apple's Human Interface Guidelines for charts, v6.1):
     * the data is the content: flat fills, no decoration, no gradients unless asked ("gradient")
     * categorical palette: Spectrum blue first, then Apple's system hues (orange, green, purple, pink, teal, indigo,
       yellow, brown, mint, red, grey) in fixed order, never cycled; brighter variants in the dark appearance;
       "colorblind" switches to the Okabe-Ito palette, spec.colors always wins
     * appearance: follows the app (window.daaChartTheme = "light" | "dark") unless the spec says "dark" or "light"
     * value axis on the trailing (right) edge for vertical charts, 4 hairline gridlines, no axis lines except the
       category baseline (bars start at zero); axis text in secondary label colour, compact numbers
     * bars <= 24px with a 4px rounded data end; lines 2px, markers only on short series (hover shows the point)
     * one headline (spec.title) and optional spec.subtitle; legend only with two or more series; labels are
       selective (largest bar, every bar when few, the last point of a single line)
     * one quiet glass tooltip, 600ms ease-out animation, emphasis blurs the other series
   Text and numbers (v1.31.28): the model supplies titles, labels and values only; everything else is decided here.
     * the chart is laid out for the width it is drawn in: daaChartOption(spec, {width, height}); without it the window width is the guess
     * titles wrap (three lines at most), a horizontal chart's label gutter follows the longest label up to 40% of the width and wraps to
       two lines before anything is cut; the tooltip and the data table always carry the full label
     * axis titles sit on the axis they name (a horizontal chart's category title is on the left, the measure under the value axis);
       percentages are written with %, a share axis stops at 100, counts use thousands separators or one K / M / B scale per chart
     * the same rules are in daa/render/normalise.py (validate_chart); a spec that never went through it is normalised here
   The person's request always wins: spec.colors, style words, legend/title_style/x_axis/y_axis/series_style/options
   are applied after the defaults. */
(function (root) {
  "use strict";
  var PALETTE = ["#0076BC", "#E8730C", "#2E9E5B", "#8A94A6", "#30B0C7", "#E6A100", "#A2845E", "#00A39B", "#D94444", "#5B6B82", "#6FA8DC", "#C98A4B"];
  var PALETTE_DARK = ["#2E9BE6", "#FF9F0A", "#30D158", "#FF6482", "#40C8E0", "#FFD60A", "#AC8E68", "#63E6E2", "#8FB8DE", "#FF453A", "#98989D", "#E0A872"];
  var SEQ = ["#EAF3FA", "#C2DDF2", "#8FC0E6", "#5AA2D8", "#0076BC", "#005A9C", "#032A50"];
  var BRAND = "#0076BC";
  var INK = "#1D1D1F", MUTED = "#6E6E73", GRID = "#E5E5EA", AXIS = "#D1D1D6", SURFACE = "#FFFFFF", NAVY = "#1D1D1F";   // reassigned by setTheme()
  var FONT = '-apple-system, BlinkMacSystemFont, "SF Pro Text", Inter, "Segoe UI Variable Text", "Segoe UI", system-ui, "Helvetica Neue", Helvetica, Arial, sans-serif';

  // ---- one number format per chart: {kind: percent|number, decimals, unit, axis_max}; every label, tick and tooltip of a chart uses it.
  // Formatters run when the chart draws (long after option() returned), so each one captures the FMT of its own chart.
  function makeFmt(vf) {
    vf = vf || {};
    var pct = vf.kind === "percent", dec = vf.decimals === undefined ? 1 : vf.decimals, unit = vf.unit || 0;
    function num(v, d) { return Number.isInteger(v) ? v.toLocaleString("en-US") : Number(v).toLocaleString("en-US", { maximumFractionDigits: d }); }
    function f(v) {
      if (v === null || v === undefined || isNaN(v)) return "";
      if (pct) return num(Number(Number(v).toFixed(dec)), dec) + "%";
      var a = Math.abs(v);
      if (unit > 1) return v === 0 ? "0" : trim((v / unit).toFixed(unit === 1e3 ? 1 : 2)) + (unit === 1e3 ? "K" : unit === 1e6 ? "M" : "B");
      if (unit === 1) return num(v, Math.max(dec, 1));
      if (a >= 1e9) return trim((v / 1e9).toFixed(2)) + "B";
      if (a >= 1e6) return trim((v / 1e6).toFixed(2)) + "M";
      if (a >= 1e4) return trim((v / 1e3).toFixed(1)) + "K";
      return num(v, 2);
    }
    return { pct: pct, vf: vf, fmt: f,
             tick: function (v) { return pct ? (v === null || v === undefined || isNaN(v) ? "" : num(v, 2) + "%") : f(v); },
             full: function (v) { return v === null || v === undefined ? "–" : num(v, 4) + (pct ? "%" : ""); } };
  }
  var FMT = makeFmt({ unit: 0 });
  function fmt(v) { return FMT.fmt(v); }
  // ---- the drawing size this option is built for (set per chart in option())
  var W = 720, H = 420, TITLE = [], SUB = [];
  var _mctx = null;
  function textW(s, px, weight) {
    s = String(s === null || s === undefined ? "" : s);
    try { if (_mctx === null) _mctx = root.document && root.document.createElement ? root.document.createElement("canvas").getContext("2d") : false; } catch (e) { _mctx = false; }
    if (_mctx) { _mctx.font = (weight || 400) + " " + px + "px " + FONT; return _mctx.measureText(s).width; }
    var w = 0; for (var i = 0; i < s.length; i++) { var c = s.charAt(i); w += /[ilj.,:;|!' ]/.test(c) ? 0.3 : /[mwMW@%]/.test(c) ? 0.9 : /[A-Z0-9]/.test(c) ? 0.66 : 0.55; }
    return w * px;
  }
  function fit(s, maxPx, px, weight) {           // one line that fits: the tail becomes an ellipsis
    s = String(s);
    if (textW(s, px, weight) <= maxPx) return s;
    var lo = 1, hi = s.length;
    while (lo < hi) { var mid = (lo + hi + 1) >> 1; if (textW(s.slice(0, mid) + "…", px, weight) <= maxPx) lo = mid; else hi = mid - 1; }
    return s.slice(0, lo).replace(/[\s.,;:/-]+$/, "") + "…";
  }
  function wrap(s, maxPx, px, weight, maxLines) {    // word wrap to maxLines; only the last line may be cut
    var words = String(s).split(/\s+/), lines = [], cur = "";
    words.forEach(function (w) { var t = cur ? cur + " " + w : w; if (!cur || textW(t, px, weight) <= maxPx) cur = t; else { lines.push(cur); cur = w; } });
    if (cur) lines.push(cur);
    if (lines.length > maxLines) lines = lines.slice(0, maxLines - 1).concat([lines.slice(maxLines - 1).join(" ")]);
    return lines.map(function (l) { return fit(l, maxPx, px, weight); });
  }
  function titleH() { return TITLE.length ? 6 + TITLE.length * 20 + (SUB.length ? 3 + SUB.length * 16 : 0) : 0; }
  function extraTop() { return Math.max(0, titleH() - 26); }      // what a wrapped title adds to layouts written for a one-line title

  // ---- the same rules as daa/render/normalise.py, for a spec that did not come through validate_chart
  var RX_PS = /%|\bpct\b|\bpercent(?:age)?s?\b/i, RX_PW = /%|\bpct\b|\bpercent(?:age)?s?\b|\bshare\b|\brate\b|\bratio\b|\bproportion\b/i;
  var RX_GENERIC = /^(?:value|values|series ?\d*|data|count|y|total)?$/i;
  var RX_MEASURE = /%|\$|\b(?:pct|percent(?:age)?|share|rate|ratio|count|counts|total|totals|number|amount|volume|sum|avg|average|mean|median|value|values|score|hours|minutes|seconds|days|ms|usd|revenue|cost|price|spend|qty|quantity|rows|records|failing|failed|failures|errors)\b/i;
  var AXES_T = { bar: 1, horizontal_bar: 1, stacked_bar: 1, line: 1, area: 1, mixed: 1, histogram: 1, boxplot: 1, candlestick: 1 };
  var NO_PCT = { scatter: 1, heatmap: 1, treemap: 1, sunburst: 1, sankey: 1, funnel: 1, pie: 1, doughnut: 1, gauge: 1, candlestick: 1, boxplot: 1, histogram: 1, custom: 1 };
  function key(v) { return String(v === null || v === undefined ? "" : v).toLowerCase().replace(/[^a-z0-9]+/g, ""); }
  function sameText(a, b) { var ka = key(a), kb = key(b); if (!ka || !kb) return false; if (ka === kb) return true; var sh = ka.length <= kb.length ? ka : kb, lg = sh === ka ? kb : ka; return sh.length >= 12 && lg.indexOf(sh) >= 0; }
  function nums(spec) {
    var out = [];
    (spec.series || []).forEach(function (x) { ((x && x.values) || []).forEach(function (v) {
      if (typeof v === "number" && isFinite(v)) out.push(v); else if (Array.isArray(v)) v.forEach(function (y) { if (typeof y === "number" && isFinite(y)) out.push(y); }); }); });
    return out;
  }
  function detectPercent(spec) {
    if (NO_PCT[spec.type]) return false;
    if (spec.__percent || spec._percent) return true;
    if (RX_PS.test((spec.number_format || "") + " " + (spec.unit || ""))) return true;
    var vals = nums(spec); if (!vals.length) return false;
    var names = (spec.series || []).map(function (x) { return String((x && x.name) || ""); }), vt = String(spec.y_label || "");
    var mn = Math.min.apply(null, vals), mx = Math.max.apply(null, vals), inRange = mn >= 0 && mx <= 100;
    var all = function (rx) { return names.length > 0 && names.every(function (n) { return rx.test(n); }); };
    if (RX_PS.test(vt) || all(RX_PS)) return true;
    if (!inRange) return false;
    if (RX_PW.test(vt) || all(RX_PW)) return mx > 1 || RX_PS.test(vt + " " + names.join(" "));
    return RX_PW.test(String(spec.title || "")) && mx > 1 && names.length <= 1;
  }
  function valueFormat(spec) {
    var vals = nums(spec), pct = detectPercent(spec), top = 0, mn = vals.length ? Math.min.apply(null, vals) : 0;
    vals.forEach(function (v) { if (Math.abs(v) > top) top = Math.abs(v); });
    var whole = vals.every(function (v) { return Math.abs(v - Math.round(v)) < 1e-9; });
    var vf = { kind: pct ? "percent" : "number", decimals: !vals.length || whole ? 0 : (top < 1 ? 2 : 1) };
    if (spec.stacked || spec.type === "stacked_bar") {          // the stack total is what the axis shows
      var n = (spec.labels || []).length;
      for (var i = 0; i < n; i++) { var c = 0; (spec.series || []).forEach(function (x) { var v = x.values && x.values[i]; if (typeof v === "number") c += Math.max(0, v); }); if (c > top) top = c; }
    }
    if (pct) { if (top > 50 && top <= 100.5 && mn >= 0) vf.axis_max = 100; }
    else vf.unit = !vals.length || spec.type === "scatter" || spec.type === "treemap" || spec.type === "sunburst" || spec.type === "sankey" ? 0 : top >= 1e9 ? 1e9 : top >= 1e6 ? 1e6 : top >= 1e4 ? 1e3 : 1;
    return vf;
  }
  function measureLike(label, spec) {
    if (!label) return false;
    if (RX_MEASURE.test(label)) return true;
    if ((spec.series || []).some(function (x) { return x && sameText(label, x.name); })) return true;
    var m = /^(.*?)\s+by\s+(.*)$/i.exec(String(spec.title || ""));
    return !!(m && key(label).length >= 3 && key(m[1]).indexOf(key(label)) >= 0 && key(m[2]).indexOf(key(label)) < 0);
  }
  function normalise(spec) {
    if (!spec || spec.axis_norm || !AXES_T[spec.type]) return spec;
    var sp = Object.assign({}, spec), x = String(sp.x_label || "").trim(), y = String(sp.y_label || "").trim();
    if (sp.type === "horizontal_bar") sp.horizontal = true;
    if (sp.type === "stacked_bar") sp.stacked = true;
    if (sp.horizontal) {
      var mx = measureLike(x, sp), my = measureLike(y, sp), cat = x, val = y;
      if (x && y) { if (!(my && !mx)) { cat = y; val = x; } }
      else if (y) { if (!my) { cat = y; val = ""; } }
      else if (x) { if (mx) { cat = ""; val = x; } }
      sp.x_label = cat; sp.y_label = val;
    }
    var names = (sp.series || []).map(function (s) { return String((s && s.name) || ""); });
    if (!sp.y_label && names.length === 1 && !RX_GENERIC.test(names[0]) && sp.type !== "boxplot" && sp.type !== "candlestick" && sp.type !== "histogram") sp.y_label = names[0];
    var unit = String(sp.unit || "").trim();
    if (unit && unit !== "%") sp.y_label = sp.y_label ? (sp.y_label.toLowerCase().indexOf(unit.toLowerCase()) >= 0 ? sp.y_label : sp.y_label + " (" + unit + ")") : unit;
    sp.axis_norm = 1;
    return sp;
  }
  function trim(s) { return String(s).replace(/\.0+$/, "").replace(/(\.\d*[1-9])0+$/, "$1"); }
  function esc(s) { return String(s).replace(/[&<>"']/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]; }); }
  function full(v) { return FMT.full(v); }
  function alpha(hex, a) { var n = parseInt(hex.slice(1), 16); return "rgba(" + ((n >> 16) & 255) + "," + ((n >> 8) & 255) + "," + (n & 255) + "," + a + ")"; }
  function vgrad(hex, top, bottom, horizontal) {
    return { type: "linear", x: horizontal ? 1 : 0, y: 0, x2: 0, y2: horizontal ? 0 : 1, colorStops: [{ offset: 0, color: alpha(hex, top) }, { offset: 1, color: alpha(hex, bottom) }] };
  }
  function color(i) { return ACTIVE[i % ACTIVE.length]; }

  var TOOLTIP = null;   // rebuilt per chart from the active theme (see option())
  function tooltipBase() {
    // a popover: translucent material, hairline edge, soft shadow (the host page's backdrop blur applies where supported)
    return { backgroundColor: alpha(SURFACE, 0.88), borderColor: alpha(NAVY, 0.1), borderWidth: 1, padding: [8, 12], confine: true, transitionDuration: 0.15,
             textStyle: { color: INK, fontSize: 12.5, fontFamily: FONT },
             extraCssText: "box-shadow:0 10px 30px rgba(0,0,0,.16);border-radius:10px;backdrop-filter:saturate(180%) blur(20px);-webkit-backdrop-filter:saturate(180%) blur(20px);" };
  }
  // semantic colours: label / secondary label / separator / fill / background; NAVY = the emphasis (headline) colour
  var LIGHT = { INK: "#1D1D1F", MUTED: "#6E6E73", GRID: "#E5E5EA", AXIS: "#D1D1D6", SURFACE: "#FFFFFF", NAVY: "#1D1D1F", PALETTE: PALETTE };
  var DARK = { INK: "#F5F5F7", MUTED: "#98989D", GRID: "#3A3A3C", AXIS: "#48484A", SURFACE: "#1C1C1E", NAVY: "#F5F5F7", PALETTE: PALETTE_DARK };
  function themeFor(spec) { return has(spec, "dark") ? DARK : has(spec, "light") ? LIGHT : (root.daaChartTheme === "dark" ? DARK : LIGHT); }
  var PASTEL = PALETTE.map(function (c) { return mix(c, "#FFFFFF", 0.45); });
  var VIVID = ["#0066FF", "#FF5A1F", "#00B36B", "#FFB300", "#E6007E", "#00A3A3", "#8C5A00", "#E60000", "#003F8A", "#00B8D9", "#9C6B00", "#6B7A90"];
  var CVD = ["#0072B2", "#E69F00", "#009E73", "#CC79A7", "#56B4E9", "#D55E00", "#F0E442", "#8A94A6"];
  var MONO = ["#032A50", "#004F86", "#0076BC", "#3F93CE", "#7DB6DF", "#B9D8EE"];
  function mix(hex, hex2, t) {
    var a = parseInt(hex.slice(1), 16), b = parseInt(hex2.slice(1), 16);
    var r = Math.round(((a >> 16) & 255) * (1 - t) + ((b >> 16) & 255) * t), g = Math.round(((a >> 8) & 255) * (1 - t) + ((b >> 8) & 255) * t), bl = Math.round((a & 255) * (1 - t) + (b & 255) * t);
    return "#" + ((1 << 24) + (r << 16) + (g << 8) + bl).toString(16).slice(1).toUpperCase();
  }
  var THEME = null;
  function setTheme(th) { THEME = th; INK = th.INK; MUTED = th.MUTED; GRID = th.GRID; AXIS = th.AXIS; SURFACE = th.SURFACE; NAVY = th.NAVY; TOOLTIP = tooltipBase(); }
  function has(spec, k) { return Array.isArray(spec.style) && spec.style.indexOf(k) >= 0; }
  setTheme(LIGHT);
  function marker(c) { return '<span style="display:inline-block;width:9px;height:9px;border-radius:50%;background:' + c + ';margin-right:6px;vertical-align:-1px"></span>'; }
  function axisTooltip(labelsAreX) {
    var F = FMT, full = F.full;
    return Object.assign({}, TOOLTIP, { trigger: "axis", axisPointer: { type: "line", lineStyle: { color: alpha(NAVY, 0.35), width: 1 }, label: { show: false } },
      formatter: function (ps) {
        if (!ps || !ps.length) return "";
        var h = '<div style="font-weight:600;color:' + NAVY + ';margin-bottom:4px;max-width:320px;white-space:normal">' + esc(ps[0].axisValueLabel) + "</div>";
        ps.forEach(function (p) { if ((p.seriesName && p.seriesName.indexOf("__") === 0) || (p.seriesName && p.seriesName.indexOf("expected range") === 0)) return; var v = Array.isArray(p.value) ? p.value[labelsAreX ? 1 : 0] : p.value;
          h += '<div style="display:flex;justify-content:space-between;gap:16px">' + "<span>" + marker(p.color && p.color.colorStops ? p.color.colorStops[0].color : p.color) + esc(p.seriesName) + "</span><span style=\"font-variant-numeric:tabular-nums;font-weight:600\">" + full(v) + "</span></div>"; });
        return h;
      } });
  }

  function calm() { try { return !!(root.matchMedia && root.matchMedia("(prefers-reduced-motion: reduce)").matches); } catch (e) { return false; } }
  function base(spec, extra) {
    var o = {
      color: ACTIVE,
      textStyle: { fontFamily: FONT, color: INK },
      title: spec.title ? { text: TITLE.join("\n"), subtext: SUB.length ? SUB.join("\n") : undefined, left: 8, top: 6, itemGap: 3, textStyle: { fontSize: 15, lineHeight: 20, fontWeight: 600, color: NAVY, fontFamily: FONT },
                            subtextStyle: { fontSize: 12, lineHeight: 16, color: MUTED, fontFamily: FONT } } : undefined,
      tooltip: Object.assign({ trigger: "item" }, TOOLTIP),
      animationDuration: calm() ? 0 : 600, animationEasing: "cubicOut", animationDurationUpdate: calm() ? 0 : 400,
      toolbox: { right: 10, top: 4, iconStyle: { borderColor: MUTED }, emphasis: { iconStyle: { borderColor: NAVY } },
                 feature: { saveAsImage: { title: "Save PNG", pixelRatio: 2, backgroundColor: SURFACE, name: (spec.title || "chart").replace(/[^\w-]+/g, "_") } } },
    };
    for (var k in extra) o[k] = extra[k];
    return o;
  }

  function legend(spec, series, pos) {
    if (!series || series.length < 2) return undefined;
    return Object.assign({ top: titleH() + 8, left: 10, right: 44, type: "scroll", icon: "roundRect", itemWidth: 10, itemHeight: 10, itemGap: 14,
                           textStyle: { fontSize: 11.5, color: MUTED }, pageIconColor: NAVY, pageTextStyle: { color: MUTED } }, pos || {});
  }

  // The plot area. containLabel keeps the tick labels inside; the margins here are only for what it does not see: axis titles,
  // value labels beside horizontal bars and the zoom slider. A is what axes() returned (null for a chart with two value axes).
  function grid(spec, hasLegend, A, slider) {
    var top = (spec.title ? titleH() + 22 : 18) + (hasLegend ? 26 : 0);
    var g = { left: 12, right: 14, top: top, bottom: 10, containLabel: true };
    if (!A) { if (spec.x_label) g.bottom += 20; if (spec.y_label) g.right += 22; return g; }
    if (A.horizontal) {
      if (A.cat.name) g.left += 24;
      if (A.val.name) g.bottom += 20;
      g.right = Math.max(18, 12 + (A.labelW || 0)) + (slider ? 24 : 0);
    } else {
      if (A.cat.name) g.bottom += 20;
      if (A.val.name) g.right += 22;
      if (slider) g.bottom += 28;
      if (!A.cat.__rotate && A.cat.__first) g.left = Math.max(g.left, Math.ceil(A.cat.__first / 2 - A.cat.__slot / 2) + 8);      // the first upright label is centred on its tick: keep it on the canvas
    }
    return g;
  }

  // Dates and datetimes as category labels: strip midnight times, keep the year only when it changes, so a
  // 90-day axis reads "Jul 14" rather than "2026-07-14T00:00:00" rotated into the axis title.
  var MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  function compactLabels(labels) {
    var iso = /^(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2})(?::\d{2})?(?:\.\d+)?)?$/;
    var ym = /^(\d{4})-(\d{2})$/;
    if (!labels.length) return null;
    var allDates = labels.every(function (l) { return iso.test(String(l)) || ym.test(String(l)); });
    if (!allDates) return null;
    var lastYear = null;
    return labels.map(function (l, i) {
      var s = String(l), m = s.match(iso), y, mo, d, hh, mm;
      if (m) { y = m[1]; mo = +m[2]; d = +m[3]; hh = m[4]; mm = m[5]; } else { var k = s.match(ym); y = k[1]; mo = +k[2]; d = null; }
      var hasTime = hh !== undefined && !(hh === "00" && mm === "00");
      var text = d === null ? MONTHS[mo - 1] : MONTHS[mo - 1] + " " + d;
      if (hasTime) text += " " + hh + ":" + mm;
      if (y !== lastYear || i === 0) { text = (d === null ? MONTHS[mo - 1] + " " + y : text + " '" + y.slice(2)); lastYear = y; }
      return text;
    });
  }
  function isDates(labels) { return compactLabels(labels) !== null || labels.every(function (l) { return /^-?\d+(\.\d+)?$|^(Q[1-4]|[A-Z][a-z]{2})[ '-]?\d{2,4}$/.test(String(l)); }); }
  function catAxis(spec, labels, horizontal) {
    var shown = compactLabels(labels), disp = (shown || labels).map(String), n = disp.length, px = 11;
    var longestPx = disp.reduce(function (m, l) { return Math.max(m, textW(l, px)); }, 0);
    var full = {};
    if (shown) labels.forEach(function (l, i) { full[shown[i]] = l; });
    var ax = { type: "category", data: shown || labels, name: spec.x_label || undefined, nameLocation: "middle", nameTextStyle: { color: MUTED, fontSize: 11 },
               axisLine: { lineStyle: { color: AXIS } }, axisTick: { show: false }, inverse: !!horizontal,
               axisLabel: { fontSize: px, lineHeight: 13, color: MUTED, hideOverlap: true, interval: "auto" } };
    var rotate = 0, lines = 1;
    if (horizontal) {
      // rows: the gutter is as wide as the longest label, up to 40% of the chart; a longer label wraps to two lines, then ends in an ellipsis
      var plotH = H - (spec.title ? titleH() + 22 : 18) - 56, rowH = plotH / Math.max(1, n);
      var cap = Math.max(84, Math.min(W * 0.4, 300)), gutter = Math.min(cap, Math.ceil(longestPx) + 2);
      lines = longestPx > cap && rowH >= 30 ? 2 : 1;
      ax.axisLabel.interval = rowH >= 15 ? 0 : "auto";
      ax.axisLabel.margin = 10;
      if (longestPx > cap) ax.axisLabel.formatter = function (v) { return wrap(v, gutter, px, 400, lines).join("\n"); };
      ax.nameGap = Math.min(gutter, Math.ceil(longestPx)) + 16; ax.nameRotate = 90;
      ax.__gutter = gutter; ax.__rows = Math.max(4, Math.floor(plotH / 22));
    } else {
      var slot = (W - 76) / Math.max(1, n);
      var twoLine = !shown && n <= 12 && disp.every(function (l) { var w = wrap(l, slot - 8, px, 400, 2); return w.join(" ") === l.replace(/\s+/g, " ").trim(); });
      if (longestPx <= slot - 8) ax.axisLabel.interval = 0;                               // every label fits under its own bar
      else if (twoLine) { lines = 2; ax.axisLabel.interval = 0; ax.axisLabel.formatter = function (v) { return wrap(v, slot - 8, px, 400, 2).join("\n"); }; }
      else if (longestPx <= 70) { /* short labels on a long axis (dates): upright, the engine thins them */ }
      else { rotate = longestPx > 96 ? 45 : 35; ax.axisLabel.rotate = rotate; ax.axisLabel.formatter = function (v) { return fit(v, 132, px, 400); }; }
      ax.__first = textW(ax.axisLabel.formatter ? ax.axisLabel.formatter(disp[0] || "").split("\n")[0] : (disp[0] || ""), px); ax.__slot = slot;
      var labelH = rotate ? Math.round(Math.sin(rotate * Math.PI / 180) * Math.min(longestPx, 132) + 10) : lines * 13;
      ax.nameGap = labelH + 16;
    }
    ax.__rotate = rotate; ax.__lines = lines; ax.__longest = longestPx; ax.__full = shown ? full : null;
    return ax;
  }
  function valAxis(spec, name, horizontal) {
    // vertical charts read their values on the trailing edge (as in Health, Stocks, Screen Time); the axis itself is not drawn
    var F = FMT, top = 0;
    nums(spec).forEach(function (v) { if (Math.abs(v) > top) top = Math.abs(v); });
    var tickW = Math.ceil(Math.max(textW(F.tick(top), 11), textW(F.tick(top * 1.2), 11)));
    var ax = { type: "value", name: name || undefined, nameLocation: "middle", nameGap: horizontal ? 28 : tickW + 16, nameTextStyle: { color: MUTED, fontSize: 11 },
               position: horizontal ? undefined : "right",
               axisLine: { show: false }, axisTick: { show: false }, axisLabel: { fontSize: 11, color: MUTED, hideOverlap: true, formatter: function (v) { return F.tick(v); } },
               splitLine: { lineStyle: { color: GRID, width: 1 } }, splitNumber: horizontal && W < 520 ? 3 : 4 };
    if (F.vf.axis_max) { ax.max = F.vf.axis_max; ax.min = 0; ax.interval = F.vf.axis_max / (horizontal && W < 520 ? 2 : 4); }      // a share stops at 100
    return ax;
  }
  function axes(spec, labels) {
    var h = !!spec.horizontal;
    var cat = catAxis(spec, labels, h), val = valAxis(spec, spec.y_label, h);
    var F = FMT, labelW = 0;
    if (h) nums(spec).forEach(function (v) { labelW = Math.max(labelW, textW(F.fmt(v), 11) + 8); });
    return { xAxis: h ? val : cat, yAxis: h ? cat : val, cat: cat, val: val, horizontal: h, labelW: Math.ceil(labelW) };
  }
  function zoom(labels, A) {
    var style = { borderColor: AXIS, fillerColor: alpha(BRAND, 0.12), handleSize: 14, handleStyle: { color: SURFACE, borderColor: NAVY },
                  dataBackground: { lineStyle: { color: AXIS }, areaStyle: { color: GRID } }, selectedDataBackground: { lineStyle: { color: BRAND }, areaStyle: { color: alpha(BRAND, 0.15) } },
                  textStyle: { color: MUTED, fontSize: 10 }, brushSelect: false };
    if (A && A.horizontal) {           // more rows than fit: the category axis scrolls (it never zooms the values)
      var rows = A.cat.__rows || 12;
      if (!labels || labels.length <= rows) return undefined;
      return [{ type: "inside", yAxisIndex: 0, zoomOnMouseWheel: "ctrl", moveOnMouseWheel: true, startValue: 0, endValue: rows - 1 },
              Object.assign({ type: "slider", yAxisIndex: 0, width: 14, right: 6, startValue: 0, endValue: rows - 1, showDetail: false }, style)];
    }
    if (!labels || labels.length <= 30) return undefined;
    return [{ type: "inside", xAxisIndex: 0, zoomOnMouseWheel: "ctrl", moveOnMouseWheel: false },
            Object.assign({ type: "slider", xAxisIndex: 0, height: 16, bottom: 8, showDetail: false }, style)];
  }
  function maxIndex(values) { var m = -Infinity, mi = -1; values.forEach(function (v, i) { if (v !== null && v !== undefined && v > m) { m = v; mi = i; } }); return mi; }

  var ACTIVE = PALETTE;
  var ACRO = { psu: 1, qoq: 1, yoy: 1, mom: 1, id: 1, kpi: 1, mrr: 1, sla: 1, etl: 1, sql: 1, dq: 1, api: 1, csv: 1, ytd: 1, mtd: 1, arpu: 1, ui: 1, uat: 1, edw: 1, cpu: 1 };
  var SMALL = { per: 1, of: 1, by: 1, and: 1, in: 1, to: 1, vs: 1, the: 1, a: 1, an: 1, for: 1, on: 1, at: 1, or: 1 };
  function humanName(n) {          // q2_psu_per_day -> "Q2 PSU per day"; a name that already reads as text stays as it is
    n = String(n == null ? "" : n);
    if (!/^[a-z0-9]+(_[a-z0-9]+)+$/.test(n)) return n;
    return n.split("_").map(function (w, i) { return ACRO[w] || /^q[1-4]$/.test(w) ? w.toUpperCase() : (SMALL[w] && i ? w : (i ? w : w.charAt(0).toUpperCase() + w.slice(1))); }).join(" ");
  }
  function humanSeries(spec) {
    if (!spec || !Array.isArray(spec.series) || !spec.series.some(function (x) { return x && humanName(x.name) !== x.name; })) return spec;
    var sp = Object.assign({}, spec);
    sp.series = spec.series.map(function (x) { return x && humanName(x.name) !== x.name ? Object.assign({}, x, { name: humanName(x.name) }) : x; });
    return sp;
  }
  function textOn(hex) {            // label colour on a filled segment: the one with the better contrast
    var n = parseInt(String(hex).slice(1), 16);
    function ch(v) { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); }
    var L = 0.2126 * ch((n >> 16) & 255) + 0.7152 * ch((n >> 8) & 255) + 0.0722 * ch(n & 255);
    return (1.05 / (L + 0.05)) >= ((L + 0.05) / 0.062) ? "#FFFFFF" : "#1D1D1F";
  }
  function option(spec, env) {
    if (spec && spec.type === "custom" && spec.option) return customOption(spec);
    env = env || {};
    spec = prepare(normalise(humanSeries(spec)));
    W = env.width > 0 ? env.width : Math.max(280, Math.min((root.innerWidth || 760) - 48, 760));
    H = env.height > 0 ? env.height : (spec.layout && spec.layout.height) || 420;
    if (W < 520 && (spec.type === "bar" || spec.type === "stacked_bar") && !spec.horizontal && !spec.band && !spec.marks && spec.labels && spec.labels.length >= 3 && spec.labels.length <= 14 &&
        ((spec.series || []).length <= 2 || spec.stacked || spec.type === "stacked_bar") && !isDates(spec.labels) && catAxis(spec, spec.labels, false).__rotate) {
      spec = Object.assign({}, spec, { horizontal: true });       // a phone has no room for rotated category labels: the bars become rows
    }
    FMT = makeFmt(spec.__percent || !spec.value_format ? valueFormat(spec) : spec.value_format);
    var tw = Math.max(120, W - 16 - 40);
    TITLE = spec.title ? wrap(spec.title, tw, 15, 600, 3) : [];
    SUB = spec.title && spec.subtitle ? wrap(spec.subtitle, tw, 12, 400, 2) : [];
    setTheme(themeFor(spec));
    // explicit colours from the spec ("shades of purple", hex lists) replace the default palette for this chart
    var pal = THEME.PALETTE;
    if (has(spec, "colorblind")) pal = CVD; else if (has(spec, "vivid")) pal = VIVID; else if (has(spec, "pastel")) pal = PASTEL; else if (has(spec, "monochrome")) pal = MONO;
    ACTIVE = Array.isArray(spec.colors) && spec.colors.length ? spec.colors.concat(pal.filter(function (c) { return spec.colors.indexOf(c) < 0; })) : pal;
    if (has(spec, "pastel") && Array.isArray(spec.colors) && spec.colors.length) ACTIVE = ACTIVE.map(function (c) { return /^#[0-9a-f]{6}$/i.test(c) ? mix(c, "#FFFFFF", 0.4) : c; });
    var custom = Array.isArray(spec.colors) && spec.colors.length > 0;
    var o;
    try { o = buildOption(spec); } finally { ACTIVE = ACTIVE; }
    if (custom && spec.type === "heatmap" && o.visualMap) o.visualMap.inRange = { color: [alpha(ACTIVE[0], 0.12), ACTIVE[Math.min(ACTIVE.length - 1, Math.floor(ACTIVE.length / 2))], ACTIVE[ACTIVE.length - 1]] };
    applyStyle(o, spec);
    applyControls(o, spec);
    setTheme(LIGHT); ACTIVE = PALETTE; FMT = makeFmt({ unit: 0 }); TITLE = []; SUB = [];
    return repair(o);
  }

  // ---- type "custom": the model wrote a full ECharts option; we only add the house defaults underneath ----
  function customOption(spec) {
    setTheme(themeFor(spec));
    var base_ = { color: THEME.PALETTE, textStyle: { fontFamily: FONT, color: INK }, animationDuration: 600, tooltip: Object.assign({ trigger: "item" }, tooltipBase()) };
    var o = deepMerge(base_, spec.option);
    if (spec.title && !(o.title && o.title.text)) o.title = Object.assign({}, o.title || {}, { text: spec.title, subtext: spec.subtitle || undefined, left: 8, top: 6, textStyle: { fontSize: 15, fontWeight: 600, color: NAVY }, subtextStyle: { fontSize: 12, color: MUTED } });
    if (!o.toolbox) o.toolbox = { right: 10, top: 4, iconStyle: { borderColor: MUTED }, feature: { saveAsImage: { title: "Save PNG", pixelRatio: 2, backgroundColor: SURFACE, name: (spec.title || "chart").replace(/[^\w-]+/g, "_") } } };
    if (has(spec, "dark")) o.backgroundColor = DARK.SURFACE;
    setTheme(LIGHT);
    return repair(o);
  }

  // ---- last step for every chart: an option the chart library would refuse (and draw nothing for) is made drawable ----
  // A series that names a second axis ("yAxisIndex": 1) when only one axis exists made ECharts throw, and the chart area stayed blank.
  var CARTESIAN = { line: 1, bar: 1, scatter: 1, effectScatter: 1, candlestick: 1, boxplot: 1, pictorialBar: 1, heatmap: 1 };
  function repair(o) {
    if (!o || typeof o !== "object") return o;
    if (isObj(o.series)) o.series = [o.series];
    if (!Array.isArray(o.series)) return o;
    o.series = o.series.filter(isObj);
    var other = o.polar || o.geo || o.calendar || o.singleAxis || o.parallel || o.radar;
    var cart = o.series.filter(function (s) { return CARTESIAN[s.type] && !s.coordinateSystem || s.coordinateSystem === "cartesian2d"; });
    if (!cart.length || (other && !o.xAxis && !o.yAxis)) return o;
    function fit(key, idx, make) {
      var axes = o[key] === undefined || o[key] === null ? [] : Array.isArray(o[key]) ? o[key].filter(isObj) : [o[key]];
      var need = 1;
      cart.forEach(function (s) { var i = Number(s[idx]); if (!(i >= 0) || i !== Math.floor(i)) { if (s[idx] !== undefined) delete s[idx]; i = 0; } if (i > 3) { s[idx] = 0; i = 0; } need = Math.max(need, i + 1); });
      if (axes.length >= need) return;
      var wasArray = Array.isArray(o[key]);
      while (axes.length < need) axes.push(make(axes.length, axes[0]));
      o[key] = wasArray || axes.length > 1 ? axes : axes[0];
    }
    var numericX = !o.dataset && cart.some(function (s) { return Array.isArray(s.data) && s.data.length && Array.isArray(s.data[0]) && typeof s.data[0][0] === "number"; });
    fit("xAxis", "xAxisIndex", function (n, first) { return first ? Object.assign({}, first, { show: n === 0 }) : { type: numericX ? "value" : "category" }; });
    fit("yAxis", "yAxisIndex", function (n, first) {
      return first ? Object.assign({}, first, { name: undefined, min: undefined, max: undefined, splitLine: { show: false }, position: n % 2 ? (first.position === "right" ? "left" : "right") : first.position, offset: n > 1 ? 56 * (n - 1) : 0 }) : { type: "value" };
    });
    return o;
  }

  function isObj(v) { return v && typeof v === "object" && !Array.isArray(v); }
  function deepMerge(a, b) {
    if (!isObj(a) || !isObj(b)) return b === undefined ? a : b;
    var out = {};
    Object.keys(a).forEach(function (k) { out[k] = a[k]; });
    Object.keys(b).forEach(function (k) {
      if (isObj(out[k]) && isObj(b[k])) out[k] = deepMerge(out[k], b[k]);
      else if (Array.isArray(out[k]) && out[k].length && isObj(out[k][0]) && isObj(b[k])) out[k] = out[k].map(function (item) { return deepMerge(item, b[k]); });   // {"series": {...}} styles every series; it never replaces them
      else if (Array.isArray(out[k]) && Array.isArray(b[k]) && out[k].length && isObj(out[k][0])) {
        // arrays of objects (series, axes): merge item by item, keep extra items from either side
        var merged = out[k].map(function (item, i) { return isObj(b[k][i]) ? deepMerge(item, b[k][i]) : item; });
        for (var i = out[k].length; i < b[k].length; i++) merged.push(b[k][i]);
        out[k] = merged;
      } else out[k] = b[k];
    });
    return out;
  }
  function pos(p, fallback) {
    var m = { "top-left": { left: 10, top: 8 }, "top-right": { right: 10, top: 8 }, "bottom-left": { left: 10, bottom: 8 }, "bottom-right": { right: 10, bottom: 8 },
              "top": { left: "center", top: 8 }, "bottom": { left: "center", bottom: 8 }, "left": { left: 10, top: "middle" }, "right": { right: 10, top: "middle" }, "center": { left: "center", top: "middle" } };
    return m[String(p || fallback).toLowerCase()] || m[fallback];
  }

  // ---- presentation controls: legend / title / axes / fonts / per-series styling / logo / raw overlay ----
  function applyControls(o, spec) {
    var F = FMT, fmt = F.fmt;
    var ser = Array.isArray(o.series) ? o.series : [];
    var real = ser.filter(function (s) { return s.name !== "__band_lower" && s.name !== (spec.band && spec.band.name || "expected range") && s.name !== "expected"; });
    if (spec.legend) {
      var lg = spec.legend;
      if (lg.show === false) o.legend = undefined;
      else {
        o.legend = o.legend || { type: "scroll", icon: "circle", itemWidth: 9, itemHeight: 9, itemGap: 14, textStyle: { fontSize: 11.5, color: MUTED }, data: real.map(function (s) { return s.name; }) };
        var p = lg.position || lg.pos;
        if (p) {
          var pm = pos(p, "top");
          ["left", "right", "top", "bottom"].forEach(function (k) { delete o.legend[k]; });
          Object.assign(o.legend, pm);
          o.legend.orient = (p === "left" || p === "right") ? "vertical" : "horizontal";
          if (o.grid && !Array.isArray(o.grid)) { if (p === "right") o.grid.right = 140; if (p === "left") o.grid.left = 140; if (p === "bottom") o.grid.bottom = (typeof o.grid.bottom === "number" ? o.grid.bottom : 30) + 28; if (p === "top") o.grid.top = (spec.title ? titleH() + 22 : 18) + 26; }
        }
        o.legend.textStyle = Object.assign({}, o.legend.textStyle, lg.bold ? { fontWeight: "bold" } : {}, lg.font_size ? { fontSize: lg.font_size } : {}, lg.color ? { color: lg.color } : {});
        if (lg.icon) o.legend.icon = lg.icon;
      }
    }
    if (spec.title_style && o.title) {
      var ts = spec.title_style;
      o.title.textStyle = Object.assign({}, o.title.textStyle, ts.font_size ? { fontSize: ts.font_size } : {}, ts.color ? { color: ts.color } : {}, ts.bold === false ? { fontWeight: 400 } : {}, ts.italic ? { fontStyle: "italic" } : {});
      if (ts.align === "center") { o.title.left = "center"; } if (ts.align === "right") { o.title.left = undefined; o.title.right = 10; }
      if (ts.subtitle) o.title.subtext = ts.subtitle;
    }
    function axisApply(ax, cfg) {
      if (!ax || !cfg) return;
      (Array.isArray(ax) ? ax : [ax]).forEach(function (a) {
        a.axisLabel = Object.assign({}, a.axisLabel, cfg.font_size ? { fontSize: cfg.font_size } : {}, cfg.rotate !== undefined ? { rotate: cfg.rotate } : {}, cfg.color ? { color: cfg.color } : {}, cfg.bold ? { fontWeight: "bold" } : {});
        if (cfg.format && typeof cfg.format === "string") { var f = cfg.format; a.axisLabel.formatter = function (v) { return f.replace("{value}", typeof v === "number" ? fmt(v) : v); }; }
        if (cfg.title !== undefined) { a.name = cfg.title; }
        if (cfg.min !== undefined) a.min = cfg.min; if (cfg.max !== undefined) a.max = cfg.max;
        if (cfg.log) a.type = "log";
        if (cfg.gridlines === false) a.splitLine = { show: false };
        if (cfg.interval !== undefined) a.axisLabel.interval = cfg.interval;
      });
    }
    axisApply(o.xAxis, spec.x_axis); axisApply(o.yAxis, spec.y_axis);
    if (spec.font) {
      var fs = spec.font;
      if (fs.family) o.textStyle = Object.assign({}, o.textStyle, { fontFamily: fs.family });
      if (fs.size) scaleFonts(o, Number(fs.size) / 12);
    }
    if (spec.background && spec.background.color) o.backgroundColor = spec.background.color;
    (spec.series_style || []).forEach(function (st) {
      var targets = real.filter(function (s, i) { return (st.name !== undefined && String(s.name) === String(st.name)) || (st.index !== undefined && i === st.index); });
      targets.forEach(function (s) {
        if (st.type && (st.type === "line" || st.type === "bar")) { s.type = st.type; if (st.type === "line") { s.itemStyle = { color: color(real.indexOf(s)) }; s.symbol = "circle"; s.symbolSize = 7; s.barMaxWidth = undefined; } }
        var c = st.color;
        if (c) { s.itemStyle = Object.assign({}, s.itemStyle, { color: c }); if (s.type === "line") { s.lineStyle = Object.assign({}, s.lineStyle, { color: c }); if (s.areaStyle) s.areaStyle = Object.assign({}, s.areaStyle, { color: alpha(c, 0.18) }); } if (Array.isArray(s.data)) s.data = s.data.map(function (d) { return d && typeof d === "object" && "value" in d && d.itemStyle ? Object.assign({}, d, { itemStyle: Object.assign({}, d.itemStyle, { color: c }) }) : d; }); }
        if (s.type === "line") {
          var ls = {};
          if (st.dashed || st.line_type) ls.type = st.line_type || "dashed";
          if (st.width) ls.width = Number(st.width);
          s.lineStyle = Object.assign({}, s.lineStyle, ls);
          if (st.smooth !== undefined) s.smooth = st.smooth ? 0.5 : false;
          if (st.marker === false || st.marker === "none") { s.showSymbol = false; s.symbol = "none"; } else if (typeof st.marker === "string") s.symbol = st.marker;
          if (st.area) s.areaStyle = s.areaStyle || { color: alpha(st.color || color(real.indexOf(s)), 0.18) };
        }
        if (s.type === "bar" && st.bar_width) s.barMaxWidth = Number(st.bar_width);
        if (st.opacity !== undefined) s.itemStyle = Object.assign({}, s.itemStyle, { opacity: Number(st.opacity) });
        if (st.label !== undefined) s.label = Object.assign({}, s.label, { show: !!st.label, position: s.type === "bar" && spec.horizontal ? "right" : "top", fontSize: 10.5, color: INK, formatter: function (p) { var v = Array.isArray(p.value) ? p.value[p.value.length - 1] : p.value; return fmt(v); } });
        if (st.y_axis === 2 || st.y_axis === "right") {
          if (!Array.isArray(o.yAxis)) o.yAxis = [o.yAxis, Object.assign({}, o.yAxis, { name: undefined, splitLine: { show: false }, position: o.yAxis.position === "right" ? "left" : "right" })];
          s.yAxisIndex = 1;
        }
      });
    });
    if (spec.image && spec.image.data_url) {
      var im = spec.image, pm2 = pos(im.position, "top-right");
      o.graphic = (o.graphic || []).concat([Object.assign({ type: "image", z: 10, silent: true, style: { image: im.data_url, width: im.width || 90, opacity: im.opacity === undefined ? 1 : im.opacity } },
        Object.keys(pm2).reduce(function (acc, k) { acc[k] = typeof pm2[k] === "number" ? pm2[k] + (im.margin || 0) : pm2[k]; return acc; }, {}))]);
    }
    if (spec.options && isObj(spec.options)) {
      var merged = deepMerge(o, spec.options);
      Object.keys(merged).forEach(function (k) { o[k] = merged[k]; });
    }
  }

  // ---- style requests ("dark", "no gridlines", "labels", ...): data-side changes before building ----
  function prepare(spec) {
    if (!Array.isArray(spec.style) || !spec.style.length) return spec;
    var sp = JSON.parse(JSON.stringify(spec));
    var t = sp.type, barish = t === "bar" || t === "horizontal_bar" || t === "stacked_bar" || t === "line" || t === "area" || t === "mixed";
    if (has(sp, "horizontal") && (t === "bar" || t === "stacked_bar")) sp.horizontal = true;
    if (has(sp, "stacked") && (t === "bar" || t === "horizontal_bar")) sp.stacked = true;
    if (has(sp, "sorted") && (t === "bar" || t === "horizontal_bar" || t === "stacked_bar") && sp.labels && sp.series && sp.series.length) {
      var tot = sp.labels.map(function (_, i) { return sp.series.reduce(function (a, sr) { return a + (Number(sr.values[i]) || 0); }, 0); });
      var idx = sp.labels.map(function (_, i) { return i; }).sort(function (a, b) { return tot[b] - tot[a]; });
      sp.labels = idx.map(function (i) { return spec.labels[i]; });
      sp.series = sp.series.map(function (sr, k) { return Object.assign({}, sr, { values: idx.map(function (i) { return spec.series[k].values[i]; }) }); });
    }
    if (has(sp, "percent") && barish && sp.series && sp.series.length) {
      if (sp.stacked || t === "stacked_bar") {          // share of each column
        var colTot = sp.labels.map(function (_, i) { return sp.series.reduce(function (a, sr) { return a + (Number(sr.values[i]) || 0); }, 0); });
        sp.series = sp.series.map(function (sr) { return Object.assign({}, sr, { values: sr.values.map(function (v, i) { return colTot[i] ? Math.round((Number(v) || 0) / colTot[i] * 1000) / 10 : 0; }) }); });
      } else {                                           // share of the series total
        sp.series = sp.series.map(function (sr) { var st = sr.values.reduce(function (a, v) { return a + (Number(v) || 0); }, 0);
          return Object.assign({}, sr, { values: sr.values.map(function (v) { return st ? Math.round((Number(v) || 0) / st * 1000) / 10 : 0; }) }); });
      }
      sp.y_label = (sp.y_label ? sp.y_label + " " : "") + "(% of total)";
      sp.__percent = true;
    }
    return sp;
  }

  // ---- style requests: presentation changes on the built option ----
  function applyStyle(o, spec) {
    if (!Array.isArray(spec.style) || !spec.style.length) return;
    var F = FMT, fmt = F.fmt;
    var ser = Array.isArray(o.series) ? o.series : (o.series ? [o.series] : []);
    var axesOf = function () { var a = []; [o.xAxis, o.yAxis].forEach(function (x) { if (!x) return; (Array.isArray(x) ? x : [x]).forEach(function (ax) { a.push(ax); }); }); return a; };
    if (has(spec, "dark")) o.backgroundColor = DARK.SURFACE;
    if (has(spec, "light")) o.backgroundColor = LIGHT.SURFACE;
    if (has(spec, "transparent")) o.backgroundColor = "transparent";
    if (has(spec, "no_gridlines") || has(spec, "minimal")) axesOf().forEach(function (ax) { if (ax.type === "value") ax.splitLine = { show: false }; if (has(spec, "minimal")) ax.axisLine = { show: false }; });
    if (has(spec, "no_legend") || (has(spec, "minimal") && spec.type !== "pie" && spec.type !== "doughnut")) o.legend = undefined;
    if (has(spec, "minimal")) { o.toolbox = undefined; ser.forEach(function (s) { if (s.type === "bar" && Array.isArray(s.data)) s.data = s.data.map(function (d) { return d && typeof d === "object" && "value" in d ? d.value : d; }); if (s.type === "line") { s.endLabel = undefined; s.showSymbol = false; if (Array.isArray(s.data)) s.data = s.data.map(function (d) { return d && typeof d === "object" && "value" in d ? d.value : d; }); } }); }
    if (has(spec, "labels")) ser.forEach(function (s) {
      if (s.type === "bar" || s.type === "line" || s.type === "scatter") {
        s.label = { show: true, position: s.type === "bar" && spec.horizontal ? "right" : "top", fontSize: 10.5, color: INK, formatter: function (p) { var v = Array.isArray(p.value) ? p.value[p.value.length - 1] : p.value; return fmt(v); } };
        if (Array.isArray(s.data)) s.data = s.data.map(function (d) { return d && typeof d === "object" && "value" in d ? d.value : d; });
        if (s.type === "line") s.endLabel = undefined;
      }
    });
    if (has(spec, "smooth")) ser.forEach(function (s) { if (s.type === "line") s.smooth = 0.5; });
    if (has(spec, "thin_lines")) ser.forEach(function (s) { if (s.type === "line") { s.lineStyle = Object.assign({}, s.lineStyle, { width: 1.25 }); s.symbolSize = 5; } });
    if (has(spec, "thick_lines")) ser.forEach(function (s) { if (s.type === "line") { s.lineStyle = Object.assign({}, s.lineStyle, { width: 3.5 }); s.symbolSize = 9; } });
    if (has(spec, "no_markers")) ser.forEach(function (s) { if (s.type === "line") { s.showSymbol = false; s.symbol = "none"; } });
    if (has(spec, "gradient")) ser.forEach(function (s, i) {
      var c = color(i);
      if (s.type === "bar") { s.itemStyle = Object.assign({}, s.itemStyle, { color: spec.horizontal ? vgrad(c, 0.45, 1, true) : vgrad(c, 1, 0.35) }); if (Array.isArray(s.data)) s.data = s.data.map(function (d) { return d && typeof d === "object" && "value" in d ? d.value : d; }); }
      if (s.type === "line") s.areaStyle = { color: vgrad(c, 0.45, 0.02) };
    });
    if (has(spec, "vivid")) ser.forEach(function (s, i) { if (s.type === "bar") { s.itemStyle = Object.assign({}, s.itemStyle, { color: color(i) }); } });
    if (spec.__percent) { axesOf().forEach(function (ax) { if (ax.type === "value" && (spec.stacked || spec.type === "stacked_bar")) { ax.max = 100; ax.min = 0; ax.interval = 25; } }); }
    if (has(spec, "large_fonts")) scaleFonts(o, 1.35);
  }
  function scaleFonts(node, k) {
    if (!node || typeof node !== "object") return;
    if (Array.isArray(node)) { node.forEach(function (n) { scaleFonts(n, k); }); return; }
    for (var key in node) {
      if (key === "fontSize" && typeof node[key] === "number") node[key] = Math.round(node[key] * k * 10) / 10;
      else if (key === "font" && typeof node[key] === "string") node[key] = node[key].replace(/(\d+(?:\.\d+)?)px/, function (_, n) { return Math.round(Number(n) * k) + "px"; });
      else if (typeof node[key] === "object") scaleFonts(node[key], k);
    }
  }
  function buildOption(spec) {
    var F = FMT, fmt = F.fmt, full = F.full, XT = extraTop(), narrow = W < 560;
    var t = spec.type, series = spec.series || [], labels = spec.labels || [];
    var multi = series.length > 1;

    if (t === "pie" || t === "doughnut") {
      var data = labels.map(function (l, i) { return { name: l, value: series[0].values[i], itemStyle: { color: color(i) }, label: narrow ? { color: textOn(/^#[0-9a-f]{6}$/i.test(color(i)) ? color(i) : "#0076BC") } : undefined }; });
      var total = data.reduce(function (s, d) { return s + (d.value || 0); }, 0);
      // the legend names the slices, so a slice label is the share alone unless there are few slices and room for the name;
      // on a narrow chart the legend goes underneath and the share sits inside the slice: nothing can run into anything else
      var named = !narrow && labels.length <= 6 && W >= 760, cx = narrow ? "50%" : "32%", cy = narrow ? "46%" : "54%";
      var s = { type: "pie", data: data, radius: t === "doughnut" ? ["46%", narrow ? "74%" : "68%"] : ["0%", narrow ? "74%" : "68%"], center: [cx, cy], padAngle: 1.5, top: XT, bottom: narrow ? 40 : 0,
                itemStyle: { borderColor: SURFACE, borderWidth: 2, borderRadius: 5 }, avoidLabelOverlap: true, labelLayout: { hideOverlap: true },
                label: narrow ? { position: "inside", fontSize: 10.5, fontWeight: 600, formatter: function (p) { return p.percent >= 6 ? trim(p.percent.toFixed(0)) + "%" : ""; } }
                              : { fontSize: 11, color: INK, width: named ? 150 : 60, overflow: "truncate", formatter: function (p) { return p.percent >= 3 ? (named ? p.name + "  " : "") + trim(p.percent.toFixed(1)) + "%" : ""; } },
                labelLine: { show: !narrow, length: 8, length2: 8, lineStyle: { color: AXIS } }, emphasis: { scale: true, scaleSize: 4, itemStyle: { shadowBlur: 12, shadowColor: "rgba(0,0,0,.18)" } } };
      var legW = Math.max(90, Math.min(240, W * 0.34 - 34));
      var lgd = narrow ? { orient: "horizontal", left: 8, right: 8, bottom: 6, type: "scroll", icon: "circle", itemWidth: 9, itemHeight: 9, itemGap: 12, textStyle: { fontSize: 11.5, color: MUTED }, pageIconColor: NAVY, pageTextStyle: { color: MUTED },
                           formatter: function (n) { return fit(n, 150, 11.5, 400); } }
                       : { orient: "vertical", right: 12, top: "middle", type: "scroll", icon: "circle", itemWidth: 9, itemHeight: 9, textStyle: { fontSize: 11.5, color: MUTED }, pageIconColor: NAVY, pageTextStyle: { color: MUTED },
                           formatter: function (n) { return fit(n, legW, 11.5, 400); } };
      var o = base(spec, { legend: lgd,
        tooltip: Object.assign({}, TOOLTIP, { formatter: function (p) { return marker(p.color) + "<b>" + esc(p.name) + "</b><br>" + full(p.value) + " · " + trim(p.percent.toFixed(1)) + "%"; } }), series: [s] });
      if (t === "doughnut") {
        var gy = Math.round(XT + (H - XT - (narrow ? 40 : 0)) * (narrow ? 0.46 : 0.54));
        o.graphic = [{ type: "group", left: cx, top: gy, bounding: "raw", children: [
          { type: "text", style: { text: fmt(total), font: "600 20px " + FONT, fill: NAVY, textAlign: "center", y: -16 } },
          { type: "text", style: { text: "total", font: "11px " + FONT, fill: MUTED, textAlign: "center", y: 8 } }] }];
      }
      return o;
    }
    if (t === "funnel") {
      var fd = labels.map(function (l, i) { return { name: l, value: series[0].values[i], itemStyle: { color: color(i) } }; });
      return base(spec, { legend: undefined, series: [{ type: "funnel", data: fd, left: "8%", width: "84%", top: spec.title ? 52 + XT : 20, bottom: 20, gap: 3, minSize: "12%", sort: "descending",
        itemStyle: { borderColor: SURFACE, borderWidth: 1 }, label: { color: INK, fontSize: 11.5, width: Math.max(80, W * 0.6), overflow: "truncate", formatter: function (p) { return p.name + "  " + fmt(p.value); } }, labelLine: { lineStyle: { color: AXIS } },
        emphasis: { label: { fontSize: 12.5 } } }] });
    }
    if (t === "radar") {
      var maxv = 0; series.forEach(function (sr) { sr.values.forEach(function (v) { if (v > maxv) maxv = v; }); });
      return base(spec, { legend: legend(spec, series), radar: { indicator: labels.map(function (l) { return { name: l, max: maxv || 1 }; }), radius: narrow ? "52%" : "60%", center: ["50%", Math.round(XT / 2 + H * 0.58)],
          axisName: { color: MUTED, fontSize: 11, lineHeight: 13, formatter: function (n) { return wrap(n, narrow ? 76 : 120, 11, 400, 2).join("\n"); } }, splitLine: { lineStyle: { color: AXIS } }, splitArea: { areaStyle: { color: [SURFACE, alpha(GRID, 0.35)] } }, axisLine: { lineStyle: { color: AXIS } } },
        series: [{ type: "radar", symbol: "circle", symbolSize: 7, lineStyle: { width: 2 }, emphasis: { focus: "series" },
                   data: series.map(function (sr, i) { return { name: sr.name, value: sr.values, areaStyle: { color: alpha(color(i), 0.12) }, lineStyle: { color: color(i) }, itemStyle: { color: color(i), borderColor: SURFACE, borderWidth: 2 } }; }) }] });
    }
    if (t === "gauge") {
      var pct = (spec.value - spec.min) / ((spec.max - spec.min) || 1);
      var gc = pct < 0.5 ? "#FF3B30" : pct < 0.8 ? "#FF9500" : "#34C759";
      return base(spec, { tooltip: { show: false }, series: [{ type: "gauge", min: spec.min, max: spec.max, startAngle: 205, endAngle: -25, radius: narrow ? "86%" : "92%", center: ["50%", Math.round(XT / 2 + H * 0.62)],
        progress: { show: true, width: 16, roundCap: true, itemStyle: { color: { type: "linear", x: 0, y: 0, x2: 1, y2: 0, colorStops: [{ offset: 0, color: alpha(gc, 0.75) }, { offset: 1, color: gc }] } } },
        axisLine: { roundCap: true, lineStyle: { width: 16, color: [[1, GRID]] } }, axisTick: { show: false }, splitLine: { show: false },
        axisLabel: { color: MUTED, distance: 24, fontSize: 10, formatter: function (v) { return fmt(v); } }, pointer: { show: false }, anchor: { show: false },
        title: { show: true, offsetCenter: [0, "22%"], color: MUTED, fontSize: 11 },
        detail: { valueAnimation: true, formatter: function (v) { return fmt(v) + (spec.unit || ""); }, color: NAVY, fontSize: 28, fontWeight: 600, offsetCenter: [0, "-6%"] },
        data: [{ value: spec.value, name: spec.note ? "" : (spec.min + " – " + spec.max + (spec.unit || "")) }] }] });
    }
    if (t === "treemap") {
      return base(spec, { tooltip: Object.assign({}, TOOLTIP, { formatter: function (p) { return "<b>" + esc(p.name) + "</b><br>" + full(p.value); } }),
        series: [{ type: "treemap", data: spec.data, roam: false, nodeClick: "zoomToNode", top: spec.title ? titleH() + 18 : 10, bottom: 34, left: 4, right: 4,
        breadcrumb: { show: true, bottom: 6, left: 4, itemStyle: { color: GRID, borderColor: AXIS, textStyle: { color: NAVY, fontSize: 11 } }, emphasis: { itemStyle: { color: AXIS } } },
        label: { formatter: function (p) { return p.name + "\n" + fmt(p.value); }, fontSize: 11.5, color: "#FFFFFF", lineHeight: 15, overflow: "truncate" },
        upperLabel: { show: true, height: 22, color: "#FFFFFF", fontSize: 11, overflow: "truncate", formatter: function (p) { return p.name + "  " + fmt(p.value); } },
        itemStyle: { borderColor: SURFACE, borderWidth: 2, gapWidth: 2, borderRadius: 3 },
        levels: [{ itemStyle: { borderWidth: 0, gapWidth: 3 }, color: ACTIVE }, { colorSaturation: [0.35, 0.65], itemStyle: { gapWidth: 2, borderColorSaturation: 0.4 } }, { colorSaturation: [0.3, 0.55] }],
        emphasis: { itemStyle: { shadowBlur: 10, shadowColor: "rgba(0,0,0,.22)" } } }] });
    }
    if (t === "sunburst") {
      return base(spec, { tooltip: Object.assign({}, TOOLTIP, { formatter: function (p) { return "<b>" + p.name + "</b><br>" + full(p.value); } }),
        series: [{ type: "sunburst", data: spec.data, radius: ["14%", "90%"], center: ["50%", Math.round(XT / 2 + H * 0.55)], sort: undefined,
        label: { rotate: "radial", fontSize: 10.5, minAngle: 8, color: SURFACE }, itemStyle: { borderColor: SURFACE, borderWidth: 2, borderRadius: 3 },
        levels: [{}, { r0: "14%", r: "46%", label: { fontSize: 11.5 } }, { r0: "46%", r: "72%" }, { r0: "72%", r: "90%", label: { position: "outside", color: INK, padding: 3 } }],
        emphasis: { focus: "ancestor" } }] });
    }
    if (t === "sankey") {
      return base(spec, { tooltip: Object.assign({}, TOOLTIP, { trigger: "item", triggerOn: "mousemove", formatter: function (p) { return p.dataType === "edge" ? p.data.source + " → " + p.data.target + "<br><b>" + full(p.data.value) + "</b>" : "<b>" + p.name + "</b><br>" + full(p.value); } }),
        series: [{ type: "sankey", data: spec.nodes.map(function (n, i) { return { name: n, itemStyle: { color: color(i), borderColor: SURFACE } }; }), links: spec.links,
        emphasis: { focus: "adjacency" }, lineStyle: { color: "gradient", curveness: 0.5, opacity: 0.4 }, label: { fontSize: 11.5, color: INK, width: Math.round(Math.max(60, Math.min(140, W * 0.24)) - 8), overflow: "truncate" },
        top: spec.title ? titleH() + 24 : 20, left: 16, right: Math.round(Math.max(70, Math.min(150, W * 0.24))), bottom: 20, nodeWidth: 14, nodeGap: 12, nodeAlign: "justify" }] });
    }
    if (t === "heatmap") {
      var pts = [], mn = Infinity, mx = -Infinity;
      spec.series[0].values.forEach(function (row, yi) { row.forEach(function (v, xi) { if (v !== null && v !== undefined) { pts.push([xi, yi, v]); if (v < mn) mn = v; if (v > mx) mx = v; } }); });
      var yl = (spec.y_labels || []).map(String), yCap = Math.max(70, Math.min(W * 0.34, 240));
      var yW = Math.min(yCap, yl.reduce(function (m, l) { return Math.max(m, textW(l, 10.5)); }, 0) + 2);
      var mapW = narrow ? 0 : 82, cellW = (W - yW - mapW - 40) / Math.max(1, labels.length);
      var xLong = labels.reduce(function (m, l) { return Math.max(m, textW(l, 10.5)); }, 0), xRot = xLong > cellW - 4 ? 40 : 0;
      var dense = pts.length > 400 || cellW < 30, cut = mn + 0.55 * ((mx - mn) || 1);
      pts = pts.map(function (p) { return { value: p, label: { color: p[2] >= cut ? SURFACE : INK } }; });
      return base(spec, { tooltip: Object.assign({}, TOOLTIP, { position: "top", formatter: function (p) { return "<b>" + esc(labels[p.value[0]]) + "</b> · " + esc(spec.y_labels[p.value[1]]) + "<br>" + full(p.value[2]); } }),
        grid: { left: 12, right: narrow ? 14 : 96, top: spec.title ? titleH() + 24 : 20, bottom: narrow ? 58 : 14, containLabel: true },
        xAxis: { type: "category", data: labels, splitArea: { show: false }, axisLine: { show: false }, axisTick: { show: false },
                 axisLabel: { rotate: xRot, fontSize: 10.5, color: MUTED, hideOverlap: true, interval: xRot || xLong <= cellW - 4 ? 0 : "auto", formatter: function (v) { return fit(v, 120, 10.5, 400); } } },
        yAxis: { type: "category", data: spec.y_labels, splitArea: { show: false }, axisLine: { show: false }, axisTick: { show: false },
                 axisLabel: { fontSize: 10.5, lineHeight: 12, color: MUTED, formatter: function (v) { return wrap(v, yCap, 10.5, 400, (H - 110) / Math.max(1, yl.length) >= 27 ? 2 : 1).join("\n"); } } },
        visualMap: narrow ? { min: isFinite(mn) ? mn : 0, max: isFinite(mx) ? mx : 1, calculable: true, orient: "horizontal", left: "center", bottom: 6, itemWidth: 12, itemHeight: Math.min(160, W - 150),
                              textStyle: { color: MUTED, fontSize: 10 }, formatter: function (v) { return fmt(v); }, inRange: { color: SEQ } }
                          : { min: isFinite(mn) ? mn : 0, max: isFinite(mx) ? mx : 1, calculable: true, orient: "vertical", right: 12, top: "middle", itemWidth: 12, itemHeight: 120,
                              textStyle: { color: MUTED, fontSize: 10 }, formatter: function (v) { return fmt(v); }, inRange: { color: SEQ } },
        series: [{ type: "heatmap", data: pts, itemStyle: { borderColor: SURFACE, borderWidth: 2, borderRadius: 3 },
                   label: { show: !dense, fontSize: 10, formatter: function (p) { return fmt(p.value[2]); }, color: INK },
                   emphasis: { itemStyle: { shadowBlur: 8, shadowColor: "rgba(0,0,0,.25)" } } }] });
    }
    if (t === "scatter") {
      return base(spec, { legend: legend(spec, series), grid: grid(spec, multi, null),
        tooltip: Object.assign({}, TOOLTIP, { formatter: function (p) { return marker(p.color) + (p.seriesName ? "<b>" + esc(p.seriesName) + "</b><br>" : "") + esc(spec.x_label || "x") + ": " + full(p.value[0]) + "<br>" + esc(spec.y_label || "y") + ": " + full(p.value[1]); } }),
        xAxis: Object.assign(valAxis(spec, spec.x_label, true), { nameGap: 28, splitLine: { lineStyle: { color: GRID } }, axisLine: { show: true, lineStyle: { color: AXIS } } }),
        yAxis: (function () { var ya = valAxis(spec, spec.y_label, false), top = 0; series.forEach(function (sr) { sr.values.forEach(function (p) { if (Math.abs(p.y) > top) top = Math.abs(p.y); }); }); ya.nameGap = Math.ceil(textW(fmt(top * 1.2), 11)) + 16; return ya; })(),
        dataZoom: [{ type: "inside", zoomOnMouseWheel: "ctrl" }],
        series: series.map(function (sr, i) { return { name: sr.name, type: "scatter", symbolSize: 9, emphasis: { focus: "series", scale: 1.4 },
          itemStyle: { color: alpha(color(i), 0.85), borderColor: SURFACE, borderWidth: 1.5 }, data: sr.values.map(function (p) { return [p.x, p.y]; }) }; }) });
    }
    if (t === "boxplot") {
      var groups = series[0].values;
      var stats = groups.map(function (g) {
        var a = g.slice().sort(function (x, y) { return x - y; }); if (!a.length) return [0, 0, 0, 0, 0];
        var q = function (p) { var i = (a.length - 1) * p, lo = Math.floor(i), hi = Math.ceil(i); return a[lo] + (a[hi] - a[lo]) * (i - lo); };
        return [a[0], q(0.25), q(0.5), q(0.75), a[a.length - 1]];
      });
      var ax = axes(spec, labels);
      return base(spec, { grid: grid(spec, false, ax), xAxis: ax.xAxis, yAxis: ax.yAxis,
        tooltip: Object.assign({}, TOOLTIP, { formatter: function (p) { var d = p.data; return "<b>" + esc(p.name) + "</b><br>min " + full(d[1]) + " · Q1 " + full(d[2]) + " · median <b>" + full(d[3]) + "</b> · Q3 " + full(d[4]) + " · max " + full(d[5]); } }),
        series: [{ type: "boxplot", data: stats, boxWidth: [8, 24], itemStyle: { color: alpha(color(0), 0.22), borderColor: color(0), borderWidth: 1.5 }, emphasis: { itemStyle: { color: alpha(color(0), 0.4) } } }] });
    }
    if (t === "candlestick") {
      var ax2 = axes(spec, labels); ax2.yAxis.scale = true;
      return base(spec, { grid: grid(spec, false, ax2, labels.length > 30), xAxis: ax2.xAxis, yAxis: ax2.yAxis, dataZoom: zoom(labels, ax2) || [{ type: "inside" }],
        tooltip: Object.assign({}, TOOLTIP, { trigger: "axis", axisPointer: { type: "cross", lineStyle: { color: alpha(NAVY, 0.35) }, label: { backgroundColor: NAVY } },
                 formatter: function (ps) { var p = ps[0], v = p.data; return "<b>" + esc(p.name) + "</b><br>open " + full(v[1]) + " · close <b>" + full(v[2]) + "</b><br>low " + full(v[3]) + " · high " + full(v[4]); } }),
        series: [{ type: "candlestick", data: series[0].values, barMaxWidth: 18, itemStyle: { color: "#34C759", color0: "#FF3B30", borderColor: "#34C759", borderColor0: "#FF3B30", borderWidth: 1.5 } }] });
    }

    // bar / horizontal_bar / stacked_bar / line / area / mixed / histogram
    var horizontal = !!spec.horizontal, stacked = !!spec.stacked;
    var ax3 = axes(spec, labels);
    var lineCount = 0;
    var ser = series.map(function (sr, i) {
      var isLine = t === "line" || t === "area" || (t === "mixed" && sr.type === "line");
      var c = color(i);
      var s = { name: sr.name, data: sr.values, type: isLine ? "line" : "bar", emphasis: { focus: multi ? "series" : "none" }, animationDelay: function (idx) { return idx * 12; } };
      if (isLine) {
        lineCount += 1;
        s.z = 3;                                                                                       // a line is never hidden behind the bars of a mixed chart
        s.smooth = 0.15; s.symbol = "circle"; s.symbolSize = 7; s.showSymbol = labels.length <= 12;    // markers only on short series; hover shows the point
        s.lineStyle = { width: 2, color: c, cap: "round", join: "round" };
        s.itemStyle = { color: c, borderColor: SURFACE, borderWidth: 2 };
        s.emphasis = { focus: multi ? "series" : "none", lineStyle: { width: 3 }, scale: 1.3 };
        if (t === "area") s.areaStyle = { color: vgrad(c, 0.18, 0.02) };
        if (!multi && labels.length <= 60 && labels.length > 1) {
          // the latest value is the one people look for: label the last point (the value axis is on that edge already)
          var last = sr.values.length - 1;
          s.label = { show: false }; s.markPoint = undefined;
          s.data = sr.values.map(function (v, idx) { return idx === last && v !== null && v !== undefined ? { value: v, symbol: "circle", symbolSize: 8, label: { show: true, position: "top", fontSize: 11, fontWeight: 600, color: INK, formatter: function (p) { return fmt(p.value); } } } : v; });
        }
      } else {
        var nCat = labels.length;
        s.barMinWidth = t === "histogram" || nCat > 12 ? undefined : 24;     // a bar never thins to a sliver, however wide the plot
        s.barMaxWidth = horizontal ? (nCat <= 6 ? 44 : 28) : (nCat <= 6 ? 80 : nCat <= 12 ? 48 : 28);
        s.barCategoryGap = t === "histogram" ? "4%" : "40%";
        s.labelLayout = { hideOverlap: true };
        s.itemStyle = { color: c, borderRadius: stacked ? 0 : (horizontal ? [0, 4, 4, 0] : [4, 4, 0, 0]) };     // flat fill: the colour means the series, nothing else
        if (stacked) {
          s.stack = "total"; s.itemStyle.borderColor = SURFACE; s.itemStyle.borderWidth = 1;
          // a value inside the segment only when the segment is tall enough to hold it (about 6% of the tallest stack)
          var stackMax = 0; labels.forEach(function (_, ci) { var tt_ = 0; series.forEach(function (x) { tt_ += Math.max(0, Number(x.values[ci]) || 0); }); if (tt_ > stackMax) stackMax = tt_; });
          var segW = horizontal ? 1e9 : Math.max(8, Math.min(nCat <= 6 ? 80 : nCat <= 12 ? 48 : 28, (W - 76) / Math.max(1, nCat) * 0.6));
          s.data = sr.values.map(function (v) { var big = stackMax > 0 && Number(v) / stackMax >= 0.06 && textW(fmt(v), 10.5, 600) <= segW - 4; return big ? { value: v, label: { show: true, position: "inside", fontSize: 10.5, fontWeight: 600, color: textOn(c), formatter: function (p) { return fmt(p.value); } } } : v; });
        }
        if (t === "histogram") { s.itemStyle.borderColor = SURFACE; s.itemStyle.borderWidth = 1; s.itemStyle.borderRadius = [3, 3, 0, 0]; s.barMaxWidth = undefined; }
        if (!multi && !stacked && labels.length <= 24) {
          // selective labels: every bar tip when there are few bars, otherwise only the largest
          var mi = maxIndex(sr.values), few = labels.length <= 12;
          if (!horizontal && labels.length > 1 && sr.values.some(function (v) { return textW(fmt(v), 10.5) > (W - 76) / labels.length - 2; })) few = false;      // value labels wider than their bars would collide
          s.data = sr.values.map(function (v, idx) { return (few || idx === mi) && v !== null && v !== undefined ? { value: v, label: { show: true, position: horizontal ? (v < 0 ? "left" : "right") : (v < 0 ? "bottom" : "top"), fontSize: 10.5, color: INK, formatter: function (p) { return fmt(p.value); } } } : v; });
        }
      }
      return s;
    });
    if (stacked && ser.length) {   // rounded data-end on the topmost segment only
      var top = ser[ser.length - 1]; top.itemStyle.borderRadius = horizontal ? [0, 4, 4, 0] : [4, 4, 0, 0];
      // the total above (or beside) each stack: an invisible zero-length bar on top of the stack whose label is the sum
      var totals = labels.map(function (_, ci) { var tt_ = 0; series.forEach(function (x) { tt_ += Number(x.values[ci]) || 0; }); return tt_; });
      if (ser.every(function (x) { return x.type === "bar"; }) && !(F.pct && totals.every(function (v) { return Math.abs(v - 100) < 0.6; }))) {
        ser.push({ name: "__total", type: "bar", stack: "total", data: totals.map(function () { return 0; }), silent: true, tooltip: { show: false }, itemStyle: { color: "transparent" }, emphasis: { disabled: true },
                   label: { show: true, position: horizontal ? "right" : "top", fontSize: 11, fontWeight: 700, color: INK, formatter: function (p) { return fmt(totals[p.dataIndex]); } }, labelLayout: { hideOverlap: true }, z: 3 });
      }
    }
    // annotations: expected band (two stacked transparent areas) and point marks (anomalies / change points)
    if (multi && !stacked && horizontal && ax3.cat.__rows && labels.length * series.length * 9 > (H - 120)) ser.forEach(function (x) { if (x.type === "bar") { x.barMinWidth = undefined; x.barCategoryGap = "22%"; x.barGap = "8%"; } });
    if (spec.band && Array.isArray(spec.band.lower) && Array.isArray(spec.band.upper) && !horizontal) {
      var lower = spec.band.lower.map(function (v) { return v === null || v === undefined ? null : v; });
      var width = spec.band.upper.map(function (v, i) { return v === null || v === undefined || lower[i] === null ? null : Math.max(0, v - lower[i]); });
      ser.unshift({ name: spec.band.name || "expected range", type: "line", data: width, stack: "__band", symbol: "none", lineStyle: { opacity: 0 },
                    areaStyle: { color: alpha(NAVY, 0.09) }, emphasis: { disabled: true }, tooltip: { show: false }, silent: true, z: 1 });
      ser.unshift({ name: "__band_lower", type: "line", data: lower, stack: "__band", symbol: "none", lineStyle: { opacity: 0 }, areaStyle: { opacity: 0 },
                    emphasis: { disabled: true }, tooltip: { show: false }, silent: true, z: 1 });
      if (Array.isArray(spec.band.expected)) {
        ser.push({ name: "expected", type: "line", data: spec.band.expected, symbol: "none", lineStyle: { color: alpha(NAVY, 0.55), width: 1.2, type: "dashed" },
                   emphasis: { disabled: true }, z: 2 });
      }
    }
    if (Array.isArray(spec.marks) && spec.marks.length) {
      var target = ser.filter(function (s) { return s.name !== "__band_lower" && s.name !== (spec.band && spec.band.name || "expected range") && s.name !== "expected"; });
      spec.marks.forEach(function (m) {
        var s = target[Math.min(m.series || 0, target.length - 1)]; if (!s) return;
        var xi = labels.indexOf(m.x); if (xi < 0) return;
        var raw = Array.isArray(s.data) ? s.data[xi] : null;
        var yv = raw && typeof raw === "object" && "value" in raw ? raw.value : raw;
        var colr = m.kind === "anomaly" ? "#FF3B30" : m.kind === "change" ? "#FF9500" : MUTED;
        s.markPoint = s.markPoint || { data: [], symbol: "pin", symbolSize: 34, label: { color: SURFACE, fontSize: 10, fontWeight: 600 }, z: 5 };
        s.markPoint.data.push({ name: m.text || m.kind, coord: [xi, yv], value: m.kind === "anomaly" ? "!" : m.kind === "change" ? "Δ" : "·", itemStyle: { color: colr },
                               tooltip: { formatter: function () { return "<b>" + esc(m.text || m.kind) + "</b><br>" + esc(m.x) + " · " + full(yv); } } });
        if (m.kind === "change") { s.markLine = s.markLine || { symbol: "none", lineStyle: { color: colr, type: "dashed", width: 1 }, label: { show: false }, data: [] }; s.markLine.data.push({ xAxis: xi }); }
      });
    }
    var lg = legend(spec, series);
    if (lg && (spec.band || stacked)) lg.data = series.map(function (sr) { return sr.name; });
    var tt = axisTooltip(false);
    if (stacked && series.length > 1) {       // the tooltip lists every segment and then the stack total
      tt.formatter = (function (orig) { return function (ps) {
        var h = orig(ps), sum = 0, n = 0;
        (ps || []).forEach(function (p) { if (p.seriesName && p.seriesName.indexOf("__") !== 0 && typeof p.value === "number") { sum += p.value; n += 1; } });
        return n > 1 ? h + '<div style="display:flex;justify-content:space-between;gap:16px;margin-top:4px;padding-top:4px;border-top:1px solid ' + GRID + '"><span style="font-weight:600">Total</span><span style="font-variant-numeric:tabular-nums;font-weight:700">' + full(sum) + "</span></div>" : h;
      }; })(tt.formatter);
    }
    tt.axisPointer = ser.some(function (s) { return s.type === "bar"; }) ? { type: "shadow", shadowStyle: { color: alpha(NAVY, 0.06) } } : tt.axisPointer;
    var dz = zoom(labels, ax3);
    var g = grid(spec, !!lg, ax3, !!dz);
    if (horizontal && series.some(function (sr) { return sr.values.some(function (v) { return v < 0; }); })) g.left += Math.min(ax3.labelW, 40);
    if (ax3.cat.__full) { var fullMap = ax3.cat.__full; tt.formatter = (function (orig) { return function (ps) { if (ps && ps.length) ps = ps.map(function (p) { return Object.assign({}, p, { axisValueLabel: fullMap[p.axisValueLabel] || p.axisValueLabel }); }); return orig(ps); }; })(tt.formatter); }
    var extraBar = { legend: lg, grid: g, xAxis: ax3.xAxis, yAxis: ax3.yAxis, tooltip: tt, dataZoom: dz, series: ser };
    if (series.length >= 4 && ser.some(function (x) { return x.type === "bar"; })) extraBar.aria = { enabled: true, decal: { show: true, decals: [{ symbol: "none" }, { symbol: "rect", dashArrayX: [1, 0], dashArrayY: [2, 5], rotation: 0.6, color: "rgba(255,255,255,.55)" }, { symbol: "circle", symbolSize: 0.9, dashArrayX: [[6, 6], [0]], dashArrayY: [5, 3], color: "rgba(255,255,255,.6)" }, { symbol: "rect", dashArrayX: [[8, 6], [0]], dashArrayY: [1, 6], rotation: -0.6, color: "rgba(255,255,255,.55)" }] } };
    return base(spec, extraBar);
  }

  root.daaChartOption = option;
  root.daaChartPalette = PALETTE;
  root.daaChartPaletteDark = PALETTE_DARK;
  root.daaChartSequential = SEQ;
  root.daaChartThemes = { light: LIGHT, dark: DARK };
})(typeof window !== "undefined" ? window : this);
