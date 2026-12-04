/* Spectrum Data Analysis Agent — UI foundation (v6.1).
   Small, dependency-free pieces that give the app its platform behaviour, following Apple's Human Interface Guidelines:
     icons      one SVG sprite (Lucide, ISC licence) injected once; <svg class="ic"><use href="#i-name"/></svg> everywhere
     theme      the app follows the system appearance (no in-app switch); charts and diagrams re-render when it changes
     dialogs    alerts with a specific title, a short message and verbs on the buttons; Cancel leads, the default trails,
                destructive actions are red; Esc cancels, Enter confirms; focus is trapped and restored
     progress   the hairline under the toolbar: determinate when the plan's time budget is known, indeterminate otherwise
     tables     any .q-table / .data sorts on heading click (again = reverse), with aria-sort
     activity   the "Working…" line above an answer: last step + count while running, a disclosure afterwards
     scroll     the toolbar gets its edge (border + shadow) only once content scrolls underneath it
     shortcuts  Alt+N new chat, Alt+S sidebar, / focus the composer
     toast      transient confirmation; never for anything the person must act on
   Loaded before echarts-spec.js and app.js; exposes window.DAA_UI and window.daaChartTheme. */
(function () {
  "use strict";
  const $ = (s, r) => (r || document).querySelector(s), $$ = (s, r) => Array.from((r || document).querySelectorAll(s));
  const UI = {};

  // ---------------------------------------------------------------- icons --
  (function injectSprite() {
    if (document.getElementById("daa-icons")) return;
    fetch("/static/vendor/icons.svg", { credentials: "same-origin" }).then(r => r.ok ? r.text() : "").then(svg => {
      if (!svg) return;
      const holder = document.createElement("div"); holder.id = "daa-icons"; holder.setAttribute("aria-hidden", "true"); holder.style.display = "none";
      holder.innerHTML = svg; document.body.insertBefore(holder, document.body.firstChild);
    }).catch(() => { /* icons are decorative; labels carry the meaning */ });
  })();
  UI.icon = (name, cls) => { const s = document.createElementNS("http://www.w3.org/2000/svg", "svg"); s.setAttribute("class", "ic" + (cls ? " " + cls : "")); s.setAttribute("aria-hidden", "true"); const u = document.createElementNS("http://www.w3.org/2000/svg", "use"); u.setAttribute("href", `#i-${name}`); s.appendChild(u); return s; };

  // ---------------------------------------------------------------- theme --
  const darkMq = window.matchMedia ? window.matchMedia("(prefers-color-scheme: dark)") : null;
  const motionMq = window.matchMedia ? window.matchMedia("(prefers-reduced-motion: reduce)") : null;
  const themeListeners = [];
  function current() { return darkMq && darkMq.matches ? "dark" : "light"; }
  window.daaChartTheme = current();
  UI.theme = {
    current,
    reducedMotion: () => !!(motionMq && motionMq.matches),
    onChange(fn) { themeListeners.push(fn); return () => { const i = themeListeners.indexOf(fn); if (i >= 0) themeListeners.splice(i, 1); }; },
  };
  if (darkMq) {
    const handler = () => { window.daaChartTheme = current(); themeListeners.forEach(fn => { try { fn(window.daaChartTheme); } catch (_) { /* one listener must not stop the others */ } }); };
    if (darkMq.addEventListener) darkMq.addEventListener("change", handler); else if (darkMq.addListener) darkMq.addListener(handler);
  }

  // -------------------------------------------------------------- dialogs --
  // One alert at a time. Buttons: Cancel (leading, plain) and the default action (trailing, prominent; red when destructive).
  function dialog({ title, message, ok = "OK", cancel = null, destructive = false, input = null }) {
    return new Promise(resolve => {
      const prior = document.activeElement;
      const scrim = document.createElement("div"); scrim.className = "alert-scrim";
      const box = document.createElement("div"); box.className = "alert" + (destructive ? " destructive" : ""); box.setAttribute("role", cancel ? "dialog" : "alertdialog"); box.setAttribute("aria-modal", "true");
      const h = document.createElement("h3"); h.textContent = title || ""; h.id = `alert-t-${Date.now()}`; box.setAttribute("aria-labelledby", h.id); box.appendChild(h);
      if (message) { const p = document.createElement("p"); p.textContent = message; box.appendChild(p); }
      let field = null;
      if (input) {
        const lab = document.createElement("label"); lab.className = "field";
        if (input.label) { const sp = document.createElement("span"); sp.textContent = input.label; lab.appendChild(sp); }
        field = document.createElement(input.multiline ? "textarea" : "input"); if (!input.multiline) field.type = "text";
        field.placeholder = input.placeholder || ""; field.value = input.value || ""; if (input.multiline) field.rows = 3;
        lab.appendChild(field); box.appendChild(lab);
      }
      const actions = document.createElement("div"); actions.className = "alert-actions";
      let cancelBtn = null;
      if (cancel) { cancelBtn = document.createElement("button"); cancelBtn.type = "button"; cancelBtn.className = "btn"; cancelBtn.textContent = cancel; actions.appendChild(cancelBtn); }
      const okBtn = document.createElement("button"); okBtn.type = "button"; okBtn.className = "btn primary" + (destructive ? " destructive" : ""); okBtn.textContent = ok; actions.appendChild(okBtn);
      box.appendChild(actions); scrim.appendChild(box); document.body.appendChild(scrim);
      const finish = (val) => { scrim.remove(); document.removeEventListener("keydown", onKey, true); resolve(val); if (prior && prior.focus) { try { prior.focus(); } catch (_) { /* gone */ } } };
      const accept = () => finish(input ? (field.value || "").trim() : true);
      const onKey = (e) => {
        if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); finish(input ? null : false); }
        else if (e.key === "Enter" && !(input && input.multiline && !(e.metaKey || e.ctrlKey))) { if (document.activeElement !== cancelBtn) { e.preventDefault(); e.stopPropagation(); accept(); } }
        else if (e.key === "Tab") {                       // keep focus inside the alert
          const f = $$("button, input, textarea", box).filter(x => !x.disabled); if (!f.length) return;
          const i = f.indexOf(document.activeElement); const n = e.shiftKey ? (i <= 0 ? f.length - 1 : i - 1) : (i === f.length - 1 ? 0 : i + 1);
          e.preventDefault(); f[n].focus();
        }
      };
      document.addEventListener("keydown", onKey, true);
      scrim.addEventListener("click", (e) => { if (e.target === scrim && cancel) finish(input ? null : false); });
      okBtn.addEventListener("click", accept);
      if (cancelBtn) cancelBtn.addEventListener("click", () => finish(input ? null : false));
      (field || (destructive && cancelBtn) || okBtn).focus();
    });
  }
  // alert(title, message) → Promise<void>; confirm({title, message, ok, cancel, destructive}) → Promise<boolean>; prompt({...}) → Promise<string|null>
  UI.alert = (title, message, ok) => dialog({ title: title || "Something Went Wrong", message, ok: ok || "OK" }).then(() => undefined);
  UI.confirm = (o) => dialog({ cancel: "Cancel", ...o });
  UI.prompt = (o) => dialog({ cancel: "Cancel", ok: "Done", ...o, input: o.input || { placeholder: o.placeholder || "", multiline: !!o.multiline, label: o.label || null, value: o.value || "" } });
  // errors from the API: the message is already a sentence
  UI.error = (err, title) => UI.alert(title || "That Didn't Work", err && err.message ? err.message : String(err || "Unknown error"));

  // ------------------------------------------------------------- progress --
  // #signal: `on` while a run is live; --progress is the share of the plan's time budget already used (never shown as 100%
  // before the run ends — the agent may still be wrapping up); `indeterminate` when the budget is unknown.
  const progress = { el: null, timer: null, started: 0, budgetMs: 0 };
  function sig() { return progress.el || (progress.el = $("#signal")); }
  function tick() {
    const s = sig(); if (!s || !progress.budgetMs) return;
    const frac = Math.min(.96, (Date.now() - progress.started) / progress.budgetMs);
    s.style.setProperty("--progress", `${Math.max(3, Math.round(frac * 100))}%`);
  }
  UI.progress = {
    start() { const s = sig(); if (!s) return; progress.started = Date.now(); progress.budgetMs = 0; s.classList.add("on", "indeterminate"); s.style.setProperty("--progress", "3%"); clearInterval(progress.timer); progress.timer = null; },
    plan(minutes) {                                    // called when the brief arrives with "~N min"
      const s = sig(); if (!s) return; const m = Number(minutes);
      if (!m || !isFinite(m) || m <= 0) return;
      progress.budgetMs = m * 60000; if (!progress.started) progress.started = Date.now();
      s.classList.remove("indeterminate"); tick(); clearInterval(progress.timer); progress.timer = setInterval(tick, 1000);
    },
    stop() {                                           // the run ended: fill, then fade
      const s = sig(); clearInterval(progress.timer); progress.timer = null; progress.budgetMs = 0; progress.started = 0;
      if (!s) return;
      s.classList.remove("indeterminate"); s.style.setProperty("--progress", "100%");
      setTimeout(() => { if (!progress.started) { s.classList.remove("on"); s.style.setProperty("--progress", "3%"); } }, UI.theme.reducedMotion() ? 0 : 420);
    },
  };

  // --------------------------------------------------------------- tables --
  // Click a heading to sort by that column (numbers as numbers, blanks last); click again to reverse. Headings marked
  // data-nosort (action columns) are skipped. Works for tables rendered later too (delegated).
  function cellValue(td) {
    const t = (td.textContent || "").trim();
    if (td.classList.contains("null") || t === "") return { n: null, s: "" };
    const num = Number(t.replace(/[,\s%$€£]/g, ""));
    return { n: t !== "" && !isNaN(num) && /^[-+]?[\d.,\s%$€£]+$/.test(t) ? num : null, s: t.toLowerCase() };
  }
  document.addEventListener("click", (e) => {
    const th = e.target.closest && e.target.closest("table.q-table th, table.data th"); if (!th || th.hasAttribute("data-nosort")) return;
    if (e.target.closest("button, a, input, select")) return;
    const table = th.closest("table"), tbody = table && table.tBodies[0]; if (!tbody) return;
    const idx = Array.prototype.indexOf.call(th.parentNode.children, th);
    const dir = th.getAttribute("aria-sort") === "ascending" ? "descending" : "ascending";
    $$("th", th.parentNode).forEach(x => x.removeAttribute("aria-sort")); th.setAttribute("aria-sort", dir);
    const rows = Array.from(tbody.rows);
    if (!rows.length || rows.length > 5000) return;
    const keyed = rows.map((r, i) => ({ r, i, v: r.cells[idx] ? cellValue(r.cells[idx]) : { n: null, s: "" } }));
    const numeric = keyed.filter(k => k.v.s !== "").every(k => k.v.n !== null) && keyed.some(k => k.v.n !== null);
    keyed.sort((a, b) => {
      const ea = a.v.s === "", eb = b.v.s === ""; if (ea || eb) return ea && eb ? a.i - b.i : ea ? 1 : -1;      // blanks last, either way
      const c = numeric ? a.v.n - b.v.n : a.v.s.localeCompare(b.v.s, undefined, { numeric: true, sensitivity: "base" });
      return (dir === "ascending" ? c : -c) || a.i - b.i;
    });
    keyed.forEach(k => tbody.appendChild(k.r));
  });

  // ------------------------------------------------------------- activity --
  // <details class="activity"><summary>spin · label · count · chevron</summary><ol class="steps">…</ol></details>
  function refreshActivity(act) {
    const steps = $(".steps", act); if (!steps) return;
    const items = steps.children, n = items.length;
    act.classList.toggle("empty", n === 0);
    const label = $(".label", act), count = $(".count", act), running = act.classList.contains("running");
    if (!n) return;
    const last = items[n - 1].textContent || "";
    if (label) label.textContent = running ? (last.length > 140 ? last.slice(0, 137) + "…" : last) : (act.dataset.doneLabel || `What the agent did`);
    if (count) count.textContent = running ? (n > 1 ? `· ${n}` : "") : `· ${n} step${n === 1 ? "" : "s"}` + (steps.querySelector(".bad") ? ", some notes" : "");
  }
  const actObserver = new MutationObserver(muts => { const seen = new Set(); muts.forEach(m => { const act = m.target.closest && m.target.closest(".activity"); if (act && !seen.has(act)) { seen.add(act); refreshActivity(act); } }); });
  UI.activity = {
    watch(turnNode) {                                  // call for a live turn; returns a stop() that marks the run as finished
      const act = $(".activity", turnNode), steps = $(".steps", turnNode); if (!act || !steps) return () => {};
      act.classList.add("running"); act.removeAttribute("open"); refreshActivity(act);
      actObserver.observe(steps, { childList: true, characterData: true, subtree: true });
      return (doneLabel) => { act.classList.remove("running"); if (doneLabel) act.dataset.doneLabel = doneLabel; refreshActivity(act); };
    },
    refresh: refreshActivity,
  };

  // ----------------------------------------------------------- scroll edge --
  function watchScroll(scroller, head) { if (!scroller || !head) return; const upd = () => head.classList.toggle("scrolled", scroller.scrollTop > 2); scroller.addEventListener("scroll", upd, { passive: true }); upd(); }
  function initScrollEdges() {
    watchScroll($("#messages"), $("#page-chat .stage-head"));
    $$(".page").forEach(p => { const body = $(".page-body", p); if (body) watchScroll(body, $(".stage-head", p)); });
  }

  // ------------------------------------------------------------ shortcuts --
  function inEditable(el) { return el && (el.tagName === "INPUT" || el.tagName === "TEXTAREA" || el.tagName === "SELECT" || el.isContentEditable); }
  document.addEventListener("keydown", (e) => {
    if ($(".alert-scrim")) return;                      // dialogs own the keyboard
    const app = $("#view-app"); if (!app || app.classList.contains("hidden")) return;
    if (e.altKey && !e.ctrlKey && !e.metaKey && (e.key === "n" || e.key === "N")) { const b = $("#btn-new"); if (b && !b.disabled) { e.preventDefault(); b.click(); } }
    else if (e.altKey && !e.ctrlKey && !e.metaKey && (e.key === "s" || e.key === "S")) { const open = !app.classList.contains("rail-collapsed"); const b = $(open ? "#btn-rail" : "#btn-rail-open"); if (b) { e.preventDefault(); b.click(); } }
    else if (e.key === "/" && !e.altKey && !e.ctrlKey && !e.metaKey && !inEditable(document.activeElement)) { const q = $("#question"); if (q && !$("#page-chat").classList.contains("hidden")) { e.preventDefault(); q.focus(); } }
  });

  // ---------------------------------------------------------------- toast --
  let toastTimer = null;
  UI.toast = (text, icon = "circle-check", ms = 2200, action = null) => {
    $$(".toast").forEach(t => t.remove()); clearTimeout(toastTimer);
    const t = document.createElement("div"); t.className = "toast"; t.setAttribute("role", "status");
    t.appendChild(UI.icon(icon)); t.appendChild(document.createTextNode(text));
    if (action && action.label && action.run) {                               // v7.5: a toast can carry one action ("Undo")
      const b = document.createElement("button"); b.type = "button"; b.className = "toast-action"; b.textContent = action.label;
      b.addEventListener("click", async () => { clearTimeout(toastTimer); t.remove(); try { await action.run(); } catch (_) { /* the action reports itself */ } });
      t.appendChild(b); ms = Math.max(ms, 6000);
    }
    document.body.appendChild(t);
    toastTimer = setTimeout(() => t.remove(), ms);
  };

  // ------------------------------------------------------------- utilities --
  UI.setLabel = (el, text) => { if (!el) return; const l = $(".label", el); if (l) l.textContent = text; else el.textContent = text; };   // keeps an icon inside a control
  UI.minutesFromPlan = (plan) => { const m = /~\s*(\d+)\s*min/.exec(String(plan || "")); return m ? Number(m[1]) : 0; };

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", initScrollEdges); else initScrollEdges();
  window.DAA_UI = UI;
})();
