/* Spectrum Data Analysis Agent — presentation engine, client side (v7).
   Its one job: whatever the engines put in the chat window is shown whole and comfortably — no half-cut charts,
   no squashed tables, no walls of questions. It owns:
     sizing     every chart canvas takes the height the server's layout contract computed for its data
                (spec.layout.height), and is resized whenever its container changes (ResizeObserver: the sidebar
                opens, the viewer opens, the window shrinks, the "How it works" panel overlaps) — not only on
                window resize;
     tables     wide tables scroll inside their card instead of stretching the thread; numeric columns align right;
     media      images, iframes and code blocks never exceed the card;
     questions  the clarification panel shows ONE question at a time with Previous / Next, a progress line,
                arrow-key navigation, and marks the ones already answered;
     anchoring  a chart that mounts above the reader does not push what they are reading.
   Exposes window.DAA_PRESENT: applyChartLayout(fig, spec), observe(el), carousel(panel), fitTable(table). */
(function () {
  "use strict";
  const $ = (s, r) => (r || document).querySelector(s), $$ = (s, r) => Array.from((r || document).querySelectorAll(s));
  const P = {};
  const MIN_H = 240, MAX_H = 720;

  // ----------------------------------------------------------- chart sizing --
  P.chartHeight = (spec) => {
    const l = (spec && spec.layout) || {};
    let h = Number(l.height) || 340;
    if (l.aspect) return null;                                      // square: CSS padding-bottom keeps the ratio
    return Math.max(MIN_H, Math.min(MAX_H, h));
  };
  P.applyChartLayout = (fig, spec) => {
    const canvas = fig.querySelector(".chart-canvas"); if (!canvas) return;
    const st = Array.isArray(spec.style) ? spec.style : [];
    if (st.includes("square")) return;                              // .chart-square handles it
    const h = P.chartHeight(spec);
    if (h) { canvas.style.height = `${h}px`; fig.dataset.layout = ((spec.layout || {}).reason || ""); }
    if (spec.layout && spec.layout.suggest && spec.layout.suggest.horizontal) fig.dataset.suggest = "horizontal";
  };

  // --------------------------------------------------- resize observation --
  const listeners = new Set();
  P.onResize = (fn) => { listeners.add(fn); return () => listeners.delete(fn); };
  let pending = null;
  function fire() { clearTimeout(pending); pending = setTimeout(() => listeners.forEach(fn => { try { fn(); } catch (_) { /* one listener must not stop the others */ } }), 80); }
  const ro = window.ResizeObserver ? new ResizeObserver(fire) : null;
  P.observe = (el) => { if (ro && el) ro.observe(el); };
  function initObservers() {
    ["#messages", "#viewer-body", "#page-chat", ".thread"].forEach(sel => { const el = $(sel); if (el) P.observe(el); });
    // charts added later: observe their canvases as they appear
    const mo = new MutationObserver(muts => muts.forEach(m => m.addedNodes.forEach(n => {
      if (!(n instanceof Element)) return;
      $$(".chart-canvas, .echart-wrap", n).forEach(P.observe);
      if (n.matches && n.matches(".chart-canvas, .echart-wrap")) P.observe(n);
      $$(".answer table", n).forEach(P.fitTable);
    })));
    const box = $("#messages"); if (box) mo.observe(box, { childList: true, subtree: true });
    const vb = $("#viewer-body"); if (vb) mo.observe(vb, { childList: true, subtree: true });
  }

  // ------------------------------------------------------------- tables --
  P.fitTable = (table) => {
    if (!table || table.closest(".md-table")) return;
    const wrap = document.createElement("div"); wrap.className = "md-table";
    table.parentNode.insertBefore(wrap, table); wrap.appendChild(table);
    // numeric columns right-aligned (tabular figures come from the stylesheet)
    const rows = Array.from(table.tBodies[0] ? table.tBodies[0].rows : []).slice(0, 40);
    const ncols = table.rows[0] ? table.rows[0].cells.length : 0;
    for (let i = 0; i < ncols; i++) {
      const vals = rows.map(r => r.cells[i] && r.cells[i].textContent.trim()).filter(v => v);
      if (vals.length && vals.every(v => /^[-+]?[\d.,]+%?$|^[-+]?\$?[\d.,]+[KMB]?$/.test(v))) {
        Array.from(table.rows).forEach(r => { if (r.cells[i]) r.cells[i].classList.add("num"); });
      }
    }
    if (ncols > 6) wrap.classList.add("wide");
  };

  // ------------------------------------------------------- the carousel --
  // One question at a time inside .clarify-body; Previous / Next / progress; Send stays in the footer.
  P.carousel = (panel) => {
    const body = panel.querySelector(".clarify-body"); if (!body) return;
    const qs = $$(".clarify-q", body); if (!qs.length) return;
    let nav = panel.querySelector(".clarify-nav");
    if (!nav) {
      nav = document.createElement("div"); nav.className = "clarify-nav";
      nav.innerHTML = '<button type="button" class="btn small prev" aria-label="Previous question"><svg class="ic sm" aria-hidden="true"><use href="#i-chevron-left"/></svg>Previous</button>' +
                      '<span class="clarify-dots" role="tablist"></span><span class="clarify-pos"></span>' +
                      '<button type="button" class="btn small next" aria-label="Next question">Next<svg class="ic sm" aria-hidden="true"><use href="#i-chevron-right"/></svg></button>';
      body.parentNode.insertBefore(nav, body.nextSibling);
    }
    if (qs.length === 1) { nav.classList.add("hidden"); qs[0].classList.add("current"); return; }
    nav.classList.remove("hidden");
    const dots = nav.querySelector(".clarify-dots"); dots.innerHTML = "";
    qs.forEach((q, i) => { const d = document.createElement("button"); d.type = "button"; d.className = "dot"; d.setAttribute("role", "tab"); d.setAttribute("aria-label", `Question ${i + 1}`); d.addEventListener("click", () => show(i)); dots.appendChild(d); });
    let cur = 0;
    const answered = (q) => $$("input:checked", q).length > 0 || $$('input[type="text"]', q).some(i => i.value.trim());
    function paint() {
      qs.forEach((q, i) => { q.classList.toggle("current", i === cur); });
      Array.from(dots.children).forEach((d, i) => { d.classList.toggle("on", i === cur); d.classList.toggle("done", answered(qs[i])); });
      nav.querySelector(".clarify-pos").textContent = `${cur + 1} of ${qs.length}`;
      nav.querySelector(".prev").disabled = cur === 0;
      const nxt = nav.querySelector(".next"); nxt.disabled = cur === qs.length - 1;
      const left = qs.filter((q, i) => i !== cur && !answered(q)).length;
      const send = panel.querySelector(".clarify-send"); if (send) send.title = left ? `${left} question${left === 1 ? "" : "s"} still use the recommended option` : "";
    }
    function show(i) { cur = Math.max(0, Math.min(qs.length - 1, i)); paint(); const f = qs[cur].querySelector("input"); if (f && document.activeElement && panel.contains(document.activeElement)) f.focus({ preventScroll: true }); }
    nav.querySelector(".prev").onclick = () => show(cur - 1);
    nav.querySelector(".next").onclick = () => show(cur + 1);
    body.addEventListener("change", paint);
    body.addEventListener("input", paint);
    panel.onkeydown = (e) => {
      // arrows inside a text field edit it; on a radio / checkbox they are the native way to move between options
      if (e.target && e.target.tagName === "INPUT" && (e.target.type === "text" || e.target.type === "radio" || e.target.type === "checkbox") && (e.key === "ArrowLeft" || e.key === "ArrowRight")) return;
      if (e.key === "ArrowRight") { e.preventDefault(); show(cur + 1); } else if (e.key === "ArrowLeft") { e.preventDefault(); show(cur - 1); }
    };
    // answering a single-choice question moves on to the next one after a beat (the person can still go back)
    qs.forEach((q, i) => $$('input[type="radio"]', q).forEach(r => r.addEventListener("click", () => { if (i === cur && i < qs.length - 1) setTimeout(() => { if (cur === i && !panel.querySelector(".clarify-send:disabled")) show(i + 1); }, 320); })));
    show(0);
  };

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", initObservers); else initObservers();
  window.DAA_PRESENT = P;
})();
