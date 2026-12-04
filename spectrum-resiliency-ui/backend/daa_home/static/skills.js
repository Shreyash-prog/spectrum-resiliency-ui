/* Spectrum Data Analysis Agent — skills (v7.3, sheet v7.3.1), client side.
   A skill is a saved way of answering a kind of question. This module owns:
     the Skills page      library of cards (own · team · standard), search, New skill (from a description, dry run first),
                          New stack (pick skills, order them, see the wiring), the detail view (inputs, steps in plain
                          English, "tell me what to change", decisions, versions, runs, share / fork / archive)
     the run dialog       the small input form built from the skill's typed inputs, the estimate, Run -> a chat question
     the composer         "/" opens the skill list; picking one opens the run dialog
     under an answer      "Save as skill" (one click: draft -> editor -> saved) and the proposals the tool makes after a run
                          ("you've asked this three times — save it?", "patch step 2?")
   Exposes window.DAA_SKILLS: loadPage, setTarget, onEvent(ev, node), saveFromMessage(messageId), openRun(skill),
   candidates(), showProposals(node, proposals), proposalsFor(messageId, node). */
(function () {
  "use strict";
  const $ = (s, r) => (r || document).querySelector(s), $$ = (s, r) => Array.from((r || document).querySelectorAll(s));
  const UI = window.DAA_UI;
  const S = {};
  const state = { env: null, db: null, skills: [], loaded: false, view: "list", current: null, kind: "skill", filter: "", cands: [], candsAt: 0 };

  function el(tag, cls, text) { const n = document.createElement(tag); if (cls) n.className = cls; if (text !== undefined && text !== null) n.textContent = text; return n; }
  function icon(name, cls) { return UI.icon(name, cls); }
  function esc(s) { return String(s === null || s === undefined ? "" : s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])); }
  async function api(path, opts = {}) {
    const res = await fetch(path, { method: opts.method || "GET", headers: { "Content-Type": "application/json" }, body: opts.body ? JSON.stringify(opts.body) : undefined, credentials: "same-origin" });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) { const d = data.detail; throw new Error(typeof d === "string" ? d : (Array.isArray(d) ? d.map(x => x.msg || JSON.stringify(x)).join("; ") : `Request failed (${res.status})`)); }
    return data;
  }
  const toast = (t) => UI.toast && UI.toast(t);
  const app = () => window.DAA_APP || {};
  const target = () => (state.env && state.db ? { env: state.env, db: state.db } : null);
  const TYPE_WORD = { date: "date", month: "month", number: "number", text: "text", choice: "choice", table: "table", window: "window" };
  const KIND_WORD = { profile: "data quality", analysis: "analysis", lookup: "lookup", visualize: "chart", dashboard: "dashboard", report: "document", file: "file", qa_sql: "QA SQL", etl_build: "load build", sql_review: "SQL review", change_impact: "change impact", compare: "comparison", lineage: "lineage", sql_write: "query", explain: "explanation" };

  // ------------------------------------------------------------------ modal --
  function modal({ title, subtitle, width, build, actions }) {
    return new Promise(resolve => {
      const prior = document.activeElement;
      const scrim = el("div", "sk-scrim"); const box = el("div", "sk-modal"); if (width) box.style.width = width;
      box.setAttribute("role", "dialog"); box.setAttribute("aria-modal", "true");
      const head = el("header", "sk-modal-head"); const ttl = el("div", "sk-modal-title"); const h = el("h3", null, title); h.id = `skm-${Date.now()}`; box.setAttribute("aria-labelledby", h.id); ttl.appendChild(h);
      if (subtitle) ttl.appendChild(el("p", "sk-modal-sub", subtitle)); head.appendChild(ttl);
      const x = el("button", "icon-btn"); x.type = "button"; x.setAttribute("aria-label", "Close"); x.appendChild(icon("x")); head.appendChild(x); box.appendChild(head);
      const errBox = el("div", "sheet-error hidden"); errBox.setAttribute("role", "alert"); box.appendChild(errBox);
      const body = el("div", "sk-modal-body"); box.appendChild(body);
      const foot = el("footer", "sk-modal-foot"); box.appendChild(foot);
      const close = (v) => { scrim.remove(); document.removeEventListener("keydown", onKey, true); resolve(v); if (prior && prior.focus) { try { prior.focus(); } catch (_) { /* gone */ } } };
      const showError = (msg) => { errBox.textContent = msg ? msg.charAt(0).toUpperCase() + msg.slice(1) + (/[.!?]$/.test(msg) ? "" : ".") : ""; errBox.classList.toggle("hidden", !msg); };
      const ctx = { body, close, foot, error: showError };
      let primary = null;
      (actions || []).forEach(a => {
        const b = el("button", "btn small" + (a.primary ? " primary" : a.danger ? " danger" : " ghost"), a.label); b.type = "button"; if (a.primary) primary = b;
        b.addEventListener("click", async () => {
          if (box.classList.contains("busy")) return;
          showError(null); box.classList.add("busy"); b.disabled = true;
          try { const v = await a.onClick(ctx); if (v !== false) close(v === undefined ? true : v); }
          catch (err) { showError(err.message || String(err)); }
          finally { box.classList.remove("busy"); b.disabled = false; }
        });
        foot.appendChild(b);
      });
      const onKey = (e) => {
        if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); close(null); }
        else if (e.key === "Enter" && (e.metaKey || e.ctrlKey) && primary) { e.preventDefault(); primary.click(); }
      };
      x.addEventListener("click", () => close(null)); scrim.addEventListener("click", e => { if (e.target === scrim) close(null); });
      document.addEventListener("keydown", onKey, true);
      build(ctx);
      scrim.appendChild(box); document.body.appendChild(scrim);
      const f = body.querySelector("input, textarea, select"); if (f) f.focus();
    });
  }
  function field(label, input, hint) { const w = el("label", "sk-field"); w.appendChild(el("span", "sk-label", label)); w.appendChild(input); if (hint) w.appendChild(el("span", "sk-hint", hint)); return w; }
  function textInput(value, placeholder) { const i = el("input"); i.type = "text"; i.value = value || ""; i.placeholder = placeholder || ""; return i; }
  function textarea(value, rows) { const t = el("textarea"); t.value = value || ""; t.rows = rows || 3; return t; }

  // ------------------------------------------------------------ run dialog --
  function paintPreview(box, pv) {
    box.innerHTML = ""; box.classList.remove("hidden");
    const vals = el("div", "sk-preview-vals");
    Object.entries(pv.values || {}).forEach(([k, v]) => vals.appendChild(el("span", null, `${k} = ${v}`)));
    (pv.missing || []).forEach(k => vals.appendChild(el("span", "missing", `${k}: missing — the skill will ask`)));
    if (vals.childNodes.length) box.appendChild(vals);
    (pv.errors || []).forEach(e => box.appendChild(el("p", "sk-hint stale", e)));
    const ol = el("ol");
    (pv.steps || []).forEach(st => {
      const li = el("li"); li.appendChild(el("b", null, st.title || `Step ${st.n}`)); li.appendChild(document.createTextNode(` — ${st.text}` + (st.condition === "if_previous_produced" ? " (only if the previous step produced something)" : "")));
      (st.recipes || []).forEach(r => { const pre = el("pre", r.stale ? "stale" : null, r.sql); li.appendChild(pre); if (r.has_placeholders) li.appendChild(el("p", "sk-hint stale", "an input is still unresolved in this recipe")); });
      ol.appendChild(li);
    });
    box.appendChild(ol);
    if (pv.stale && pv.stale.length) box.appendChild(el("p", "sk-hint stale", "Stale: " + pv.stale.join("; ")));
    const b = pv.budget || {}, e = pv.estimate || {};
    box.appendChild(el("p", "sk-preview-budget", `Budget: up to ${b.max_turns || "?"} tool calls, ${Math.round((b.time_budget_sec || 0) / 60)} min` + (e.runs ? ` · typical: $${Number(e.cost_usd || 0).toFixed(2)}, ${Math.round((e.elapsed_sec || 0) / 60)} min` : "") + (pv.quality && pv.quality.min_grade ? ` · quality bar ${pv.quality.min_grade}` : "")));
  }

  const tgtLabel = (env, db) => `${env} · ${db}`;
  S.openRun = async (skillOrId) => {
    let sk = skillOrId;
    if (typeof skillOrId === "number") sk = await api(`/api/skills/${skillOrId}`);
    if (!sk.form) sk = await api(`/api/skills/${sk.skill_id}`);
    const t = target();
    if (!t) { toast("Pick an environment and a database in the sidebar first"); return; }
    if (sk.status === "archived") { toast(`${sk.name} is archived; restore it first`); return; }
    const same = t.env === sk.env_code && t.db === sk.db_code;
    const privateElsewhere = sk.scope === "private" && !same;              // a private skill never crosses databases
    const form = sk.form || [], est = sk.estimate || {}, inputs = {};
    const kindWord = sk.kind === "stack" ? "stack" : "skill";
    const res = await modal({ title: `Run ${sk.name}`, subtitle: sk.description || "", width: "520px", build: ({ body }) => {
      const gw = group("run-where", "Where it runs");
      const where = el("p", "sk-run-where");
      where.appendChild(icon("database", "sm"));
      if (privateElsewhere) where.appendChild(document.createTextNode(` This ${kindWord} is private to ${tgtLabel(sk.env_code, sk.db_code)}; the sidebar is on ${tgtLabel(t.env, t.db)}. Switch and run it there, or make a copy for ${tgtLabel(t.env, t.db)}.`));
      else where.appendChild(document.createTextNode(` ${tgtLabel(t.env, t.db)}, in a new chat` + (same ? "" : ` (saved from ${tgtLabel(sk.env_code, sk.db_code)}; its tables are checked against this database's catalog)`)));
      if (privateElsewhere) where.classList.add("warn");
      gw._body.appendChild(where);
      const steps = (sk.definition && sk.definition.steps) || [];
      gw._body.appendChild(el("p", "sheet-note", sk.kind === "stack" ? `${(sk.definition.items || []).length} skills in sequence` : steps.map((s, i) => `${i + 1}. ${s.title}`).join(" · ")));
      body.appendChild(gw);
      const gi = group("run-inputs", "Inputs");
      if (!form.length) gi._body.appendChild(el("p", "sheet-note", "No inputs: it runs as saved."));
      form.forEach(f => {
        let inp;
        if (f.type === "choice") { inp = el("select", "sk-select"); (f.options || []).forEach(o => { const op = el("option", null, o); op.value = o; inp.appendChild(op); }); if (f.default) inp.value = f.default; }
        else { inp = textInput(f.default !== null && f.default !== undefined ? String(f.default) : "", f.example ? `e.g. ${f.example}` : (f.hint || "")); if (f.type === "date") inp.type = "date"; if (f.type === "month") { inp.placeholder = f.example ? `e.g. ${f.example} or last month` : "YYYY-MM or last month"; inp.autocomplete = "off"; } if (f.type === "number") inp.type = "number"; }
        inp.name = f.name; inputs[f.name] = inp; inp.setAttribute("aria-label", f.label);
        inp.addEventListener("input", () => inp.closest(".sk-field").classList.remove("flag"));
        gi._body.appendChild(field(`${f.label}${f.required ? "" : " (optional)"}`, inp, f.description || (f.type === "window" ? "e.g. 90 days, 6 months" : f.type === "month" ? "YYYY-MM, or last month" : TYPE_WORD[f.type])));
      });
      body.appendChild(gi);
      const gb = group("run-before", "Before you run");
      if (est.runs) gb._body.appendChild(el("p", "sheet-note", `Last ${est.runs} run${est.runs === 1 ? "" : "s"}: about $${Number(est.cost_usd || 0).toFixed(2)} and ${Math.round((est.elapsed_sec || 0) / 60)} min each; ${Math.round((est.good_rate || 0) * 100)}% graded A or B.`));
      gb._body.appendChild(el("p", "sheet-note", "Preview shows the steps and the SQL with these inputs filled in; nothing runs until Run. Every statement still goes through the SQL guard."));
      body._preview = el("div", "sk-preview hidden"); gb._body.appendChild(body._preview);
      body.appendChild(gb);
    }, actions: [{ label: "Cancel", onClick: () => null },
      { label: "Preview", onClick: async ({ body }) => {               // v7.6: the plan as the agent will read it, with these inputs -- nothing runs
        const params = {}; for (const k in inputs) { const v = inputs[k].value.trim(); if (v) params[k] = v; }
        const where = privateElsewhere ? { env: sk.env_code, db: sk.db_code } : t;
        const pv = await api(`/api/skills/${sk.skill_id}/preview`, { method: "POST", body: { params, env: where.env, db: where.db } });
        paintPreview(body._preview, pv); return false; } }]
      .concat(privateElsewhere ? [
        { label: `Copy to ${tgtLabel(t.env, t.db)}`, onClick: async () => { const r = await api(`/api/skills/${sk.skill_id}/fork`, { method: "POST", body: { env: t.env, db: t.db } }); return { forked: r.skill }; } },
        { label: `Switch to ${tgtLabel(sk.env_code, sk.db_code)} and Run`, primary: true, onClick: ({ body }) => collectRun(body, true) }]
        : [{ label: "Run", primary: true, onClick: ({ body }) => collectRun(body, false) }]) });
    function collectRun(body, switchTarget) {
      const params = {}; for (const k in inputs) { const v = inputs[k].value.trim(); if (v) params[k] = v; }
      const miss = form.filter(f => f.required && !params[f.name] && (f.default === null || f.default === undefined));
      if (miss.length) { miss.forEach(m => inputs[m.name].closest(".sk-field").classList.add("flag")); inputs[miss[0].name].focus(); throw new Error(`give ${miss.map(m => m.label).join(", ")}`); }
      return { params, switchTarget };
    }
    if (!res) return;
    if (res.forked) { toast(`Copied as /${res.forked.slug} on ${tgtLabel(t.env, t.db)}`); state.loaded = false; location.hash = `#/${res.forked.kind === "stack" ? "stacks" : "skills"}/${res.forked.skill_id}`; return; }
    if (!res.params) return;
    if (res.switchTarget && app().setTarget && !app().setTarget(sk.env_code, sk.db_code)) { toast(`${tgtLabel(sk.env_code, sk.db_code)} is not available to you`); return; }
    if (app().runSkill) app().runSkill(sk, res.params);
  };

  // --------------------------------------------------------- the sheet: Save as Skill --
  // One sheet, grouped like a settings pane, read top to bottom in the order a person thinks about it: what to call it,
  // what it is learned from (scope), what it asks for (inputs), what it does (steps, each with the SQL that worked and
  // the values still hard-coded in it, one click from becoming an input), what it takes as settled (decisions), and
  // the bar it has to clear. One tinted action (Save Skill). Every removal is an untinted control next to the thing it
  // removes; every change is reflected at once in the footer line. Esc cancels, ⌘/Ctrl+Enter saves, focus stays inside.
  function slugOf(name) { return (String(name || "").trim().toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "") || "skill").slice(0, 60); }
  function autosize(ta) { ta.style.height = "auto"; ta.style.height = Math.min(220, Math.max(34, ta.scrollHeight)) + "px"; }
  function group(id, title, trailing) {
    const g = el("section", "sheet-group"); g.id = id;
    const head = el("header", "sheet-group-head"); head.appendChild(el("h4", null, title)); if (trailing) head.appendChild(trailing); g.appendChild(head);
    const body = el("div", "sheet-group-body"); g.appendChild(body); g._body = body; g._head = head;
    return g;
  }
  function iconBtn(name, label, cls) { const b = el("button", "icon-btn " + (cls || "tiny")); b.type = "button"; b.setAttribute("aria-label", label); b.title = label; b.appendChild(icon(name, "sm")); return b; }
  function textBtn(label, cls) { const b = el("button", "btn " + (cls || "tiny ghost"), label); b.type = "button"; return b; }
  function selectOf(options, value) { const sel = el("select", "sheet-select"); options.forEach(([v, l]) => { const o = el("option", null, l); o.value = v; sel.appendChild(o); }); if (value !== undefined && value !== null) sel.value = value; return sel; }

  async function editDraft(draft, { title, sourceMessageId, dryRun, meta, subtitle }) {
    meta = meta || {};
    const t = (meta.target && meta.target.env && meta.target.db) ? { env: meta.target.env, db: meta.target.db } : (draft.env ? { env: draft.env, db: draft.db } : target());
    const st = { draft: JSON.parse(JSON.stringify(draft)), meta, turns: null, include: new Set(meta.turns || []), dirty: { name: false, description: false, triggers: false }, busy: false, error: null, openLiteral: null };
    return new Promise(resolve => {
      const prior = document.activeElement;
      const scrim = el("div", "sk-scrim"); const sheet = el("div", "sheet"); sheet.setAttribute("role", "dialog"); sheet.setAttribute("aria-modal", "true");
      // ---- head
      const head = el("header", "sheet-head");
      const ttl = el("div", "sheet-title"); const h = el("h3", null, title || "Save as Skill"); h.id = `sheet-t-${Date.now()}`; sheet.setAttribute("aria-labelledby", h.id);
      ttl.appendChild(h); const sub = el("p", "sheet-sub", subtitle || (sourceMessageId ? "Learned from this answer; change what it covers below." : "Check the draft; it runs as a question first, then you keep it."));
      ttl.appendChild(sub); head.appendChild(ttl);
      const x = iconBtn("x", "Close", ""); head.appendChild(x); sheet.appendChild(head);
      const errBox = el("div", "sheet-error hidden"); errBox.setAttribute("role", "alert"); sheet.appendChild(errBox);
      const warnBox = el("div", "sheet-warnings hidden"); warnBox.setAttribute("role", "status"); sheet.appendChild(warnBox);
      const showWarnings = (list, problems) => {
        warnBox.innerHTML = ""; const all = (problems || []).map(x => ({ t: x, bad: true })).concat((list || []).map(x => ({ t: x, bad: false })));
        warnBox.classList.toggle("hidden", !all.length); if (!all.length) return;
        const ul = el("ul"); all.slice(0, 8).forEach(w => { const li = el("li", w.bad ? "bad" : null); li.appendChild(icon(w.bad ? "shield-alert" : "alert-triangle", "sm")); li.appendChild(document.createTextNode(" " + w.t.charAt(0).toUpperCase() + w.t.slice(1))); ul.appendChild(li); });
        warnBox.appendChild(ul);
      };
      const body = el("div", "sheet-body"); sheet.appendChild(body);
      // ---- foot
      const foot = el("footer", "sheet-foot"); const summary = el("span", "sheet-summary"); foot.appendChild(summary);
      const bCancel = textBtn("Cancel", "small"); let bDry = null; if (dryRun) { bDry = textBtn("Run It Once First", "small ghost"); }
      const bSave = textBtn("Save Skill", "small primary"); const acts = el("div", "sheet-actions"); acts.appendChild(bCancel); if (bDry) acts.appendChild(bDry); acts.appendChild(bSave); foot.appendChild(acts); sheet.appendChild(foot);
      const edge = () => { head.classList.toggle("scrolled", body.scrollTop > 2); foot.classList.toggle("scrolled", body.scrollHeight - body.scrollTop - body.clientHeight > 2); };
      body.addEventListener("scroll", edge, { passive: true });

      const close = (v) => { scrim.remove(); document.removeEventListener("keydown", onKey, true); resolve(v); if (prior && prior.focus) { try { prior.focus(); } catch (_) { /* gone */ } } };
      const showError = (msg) => {
        st.error = msg; errBox.textContent = msg ? msg.charAt(0).toUpperCase() + msg.slice(1) + (/[.!?]$/.test(msg) ? "" : ".") : ""; errBox.classList.toggle("hidden", !msg); $$(".flag", body).forEach(z => z.classList.remove("flag"));
        if (!msg) return;
        errBox.scrollIntoView({ block: "nearest" });
        let m = /step (\d+)/i.exec(msg);
        if (m) { const li = $(`.sheet-step[data-n="${m[1]}"]`, body); if (li) { li.classList.add("flag"); const ta = $("textarea", li); if (ta) ta.focus(); } return; }
        m = /input (?:named )?(\w+)/i.exec(msg);
        if (m) { const r = refs.params.find(z => z.n.value.trim() === m[1]); if (r) { r.n.closest(".sheet-row").classList.add("flag"); r.n.focus(); } return; }
        if (/\bname\b/i.test(msg) && refs.name) { refs.name.classList.add("flag"); refs.name.focus(); }
      };
      const setBusy = (b) => { st.busy = b; sheet.classList.toggle("busy", b); bSave.disabled = b; if (bDry) bDry.disabled = b; };

      // ---- collect the definition from the controls (the single source of truth before any server call)
      const refs = { name: null, desc: null, trig: [], params: [], steps: [] };
      function collect() {
        const d = st.draft;
        const out = { ...d, name: refs.name.value.trim(), description: refs.desc.value.trim(), triggers: refs.trig.slice(),
          params: refs.params.map(r => ({ ...(r.p || {}), name: r.n.value.trim(), type: r.ty.value, default: r.df.value.trim() || null, required: !r.opt.checked, label: r.n.value.trim().replace(/_/g, " ") })).filter(p => p.name),
          steps: refs.steps.map(r => ({ ...r.s, text: r.ta.value.trim(), kind: r.kind.value, recipes: r.s.recipes || [], produces: r.s.produces, needs: r.s.needs, condition: r.s.condition })).filter(s => s.text),
          decisions: (d.decisions || []).slice(), quality: { min_grade: (d.quality && d.quality.min_grade) || null }, contract: { ...(d.contract || {}) } };
        delete out.meta; return out;
      }
      function paintSummary() {
        const d = collect(); const nrec = d.steps.reduce((a, s) => a + ((s.recipes || []).length), 0);
        const parts = [`${d.steps.length} step${d.steps.length === 1 ? "" : "s"}`, `${d.params.length} input${d.params.length === 1 ? "" : "s"}`];
        if (nrec) parts.push(`${nrec} SQL recipe${nrec === 1 ? "" : "s"}`); if (d.decisions.length) parts.push(`${d.decisions.length} decision${d.decisions.length === 1 ? "" : "s"}`);
        summary.textContent = parts.join(" · "); if (refs.slug) refs.slug.textContent = "/" + slugOf(d.name);
      }
      async function refine(payload) {
        if (st.busy) return; setBusy(true); showError(null);
        try { const r = await api("/api/skills/draft/refine", { method: "POST", body: { definition: collect(), ...(t || {}), ...payload } }); st.draft = r.draft; st.meta = { ...st.meta, literals: r.literals || [], warnings: r.warnings || [], problems: r.problems || [] }; render(); showWarnings(r.warnings, r.problems); }
        catch (err) { showError(err.message); } finally { setBusy(false); }
      }
      async function rescope() {
        if (st.busy) return; setBusy(true); showError(null);
        try {
          const keep = collect();
          const r = await api("/api/skills/draft", { method: "POST", body: { message_id: sourceMessageId, include: Array.from(st.include) } });
          const d = r.draft; st.meta = r.meta || {};
          if (st.dirty.name) d.name = keep.name; if (st.dirty.description) d.description = keep.description; if (st.dirty.triggers) d.triggers = keep.triggers;
          d.quality = keep.quality; st.draft = d; render();
        } catch (err) { showError(err.message); } finally { setBusy(false); }
      }

      // ---- the groups
      function render() {
        body.innerHTML = ""; refs.params = []; refs.steps = []; const d = st.draft; const meta = st.meta || {};
        // identity
        const id = el("div", "sheet-identity");
        const name = textInput(d.name, "Name"); name.className = "sheet-name"; name.setAttribute("aria-label", "Name"); name.addEventListener("input", () => { st.dirty.name = true; paintSummary(); }); refs.name = name;
        const slug = el("span", "sheet-slug mono"); refs.slug = slug;
        const nameRow = el("div", "sheet-name-row"); nameRow.append(name, slug); id.appendChild(nameRow);
        const desc = textarea(d.description, 2); desc.placeholder = "What it does, in a sentence"; desc.className = "sheet-desc"; desc.setAttribute("aria-label", "What it does"); desc.addEventListener("input", () => { st.dirty.description = true; autosize(desc); }); refs.desc = desc; id.appendChild(desc);
        // triggers as chips
        refs.trig = (d.triggers || []).slice();
        const trigRow = el("div", "sheet-chips"); const trigLab = el("span", "sheet-inline-label", "Also runs when a message starts with"); trigRow.appendChild(trigLab);
        const paintChips = () => { $$(".sheet-chip, .sheet-chip-add", trigRow).forEach(n => n.remove()); refs.trig.forEach((tg, i) => { const c = el("span", "sheet-chip"); c.appendChild(document.createTextNode(tg)); const rm = iconBtn("x", `Remove “${tg}”`); rm.addEventListener("click", () => { refs.trig.splice(i, 1); st.dirty.triggers = true; paintChips(); }); c.appendChild(rm); trigRow.appendChild(c); });
          const add = el("input", "sheet-chip-add"); add.type = "text"; add.placeholder = refs.trig.length ? "Add phrase" : "e.g. dq pack"; add.setAttribute("aria-label", "Add a trigger phrase");
          const commit = () => { const v = add.value.trim().toLowerCase(); if (v && !refs.trig.includes(v) && refs.trig.length < 6) { refs.trig.push(v); st.dirty.triggers = true; paintChips(); $(".sheet-chip-add", trigRow).focus(); } else add.value = ""; };
          add.addEventListener("keydown", e => { if (e.key === "Enter" || e.key === ",") { e.preventDefault(); commit(); } else if (e.key === "Backspace" && !add.value && refs.trig.length) { refs.trig.pop(); st.dirty.triggers = true; paintChips(); $(".sheet-chip-add", trigRow).focus(); } });
          add.addEventListener("blur", commit); trigRow.appendChild(add); };
        paintChips(); id.appendChild(trigRow); id.appendChild(el("p", "sheet-foot-note", "The name and /" + slugOf(d.name) + " always run it."));
        body.appendChild(id);

        // scope (only when learned from an answer)
        if (sourceMessageId) {
          const turns = st.turns; const n = st.include.size || 1;
          const trailing = el("div", "sheet-group-trailing");
          const count = el("span", "sheet-count", turns ? `${n} of ${turns.turns.length} turn${turns.turns.length === 1 ? "" : "s"}` : "this answer");
          const toggle = textBtn(turns && st.scopeOpen ? "Done" : "Change", "tiny ghost"); trailing.append(count, toggle);
          const g = group("sheet-scope", "Learned from", trailing);
          if (!turns || !st.scopeOpen) {
            const line = el("p", "sheet-note", turns && n > 1 ? `${n} turns of this conversation, in order. Each turn's SQL stays with its own steps.` : "This answer and the decisions the conversation had made by then.");
            g._body.appendChild(line);
          } else {
            const list = el("ol", "sheet-turns");
            turns.turns.forEach((tu, i) => {
              const li = el("li", "sheet-turn" + (tu.anchor ? " anchor" : "")); const lab = el("label");
              const cb = el("input"); cb.type = "checkbox"; cb.checked = tu.anchor || st.include.has(tu.message_id); cb.disabled = !!tu.anchor; cb.setAttribute("aria-label", `Include turn ${i + 1}`);
              cb.addEventListener("change", () => { if (cb.checked) st.include.add(tu.message_id); else st.include.delete(tu.message_id); rescope(); });
              const txt = el("div", "sheet-turn-text"); const q = el("div", "sheet-turn-q", tu.question); q.title = tu.question;
              const facts = []; if (tu.sql) facts.push(`${tu.sql} SQL`); facts.push(...(tu.produced || [])); (tu.decisions || []).forEach(dd => facts.push(`${dd.k} = ${dd.v}`));
              const f = el("div", "sheet-turn-facts", facts.join(" · ") || "no SQL kept"); txt.append(q, f);
              lab.append(cb, el("span", "sheet-turn-n", String(i + 1)), txt); if (tu.anchor) lab.appendChild(el("span", "sheet-tag", "This answer")); li.appendChild(lab); list.appendChild(li);
            });
            g._body.appendChild(list);
            const quick = el("div", "sheet-quick");
            const bAll = textBtn("Everything Up to Here", "tiny"); bAll.addEventListener("click", () => { turns.turns.forEach(tu => st.include.add(tu.message_id)); rescope(); });
            const bOne = textBtn("This Answer Only", "tiny"); bOne.addEventListener("click", () => { st.include = new Set([sourceMessageId]); rescope(); });
            quick.append(bAll, bOne); g._body.appendChild(quick);
            if (turns.more) g._body.appendChild(el("p", "sheet-note", "Only the last 12 answers are offered."));
            if (meta.dropped_steps) g._body.appendChild(el("p", "sheet-note warn", `${meta.dropped_steps} step${meta.dropped_steps === 1 ? "" : "s"} did not fit: a skill has at most 8. Fewer turns, or edit the steps below.`));
          }
          toggle.addEventListener("click", async () => { if (!st.turns) { try { st.turns = await api(`/api/skills/turns?message_id=${sourceMessageId}`); } catch (err) { showError(err.message); return; } } st.scopeOpen = !st.scopeOpen; st.draft = collect(); render(); });
          body.appendChild(g);
        }

        // inputs
        const addP = textBtn("Add Input"); addP.prepend(icon("plus", "sm"));
        const gi = group("sheet-inputs", "Inputs", addP);
        const plist = el("div", "sheet-rows");
        const addParam = (p, focus) => {
          const row = el("div", "sheet-row sheet-param");
          const n = textInput(p.name, "name"); n.className = "sheet-pname mono"; n.setAttribute("aria-label", "Input name");
          const ty = selectOf(Object.keys(TYPE_WORD).map(k => [k, TYPE_WORD[k]]), p.type || "text"); ty.setAttribute("aria-label", "Type");
          const df = textInput(p.default !== null && p.default !== undefined ? String(p.default) : "", p.example ? `e.g. ${p.example}` : "default"); df.setAttribute("aria-label", "Default"); if (p.example && (p.default === null || p.default === undefined)) df.title = `This answer used ${p.example}; with no default the skill asks (or resolves "last month") each run`;
          const optLab = el("label", "sheet-check"); const opt = el("input"); opt.type = "checkbox"; opt.checked = p.required === false; optLab.append(opt, el("span", null, "Optional"));
          const rm = iconBtn("x", `Remove input ${p.name || ""}`); rm.addEventListener("click", () => { row.remove(); refs.params.splice(refs.params.indexOf(r), 1); paintSummary(); if (!refs.params.length) plist.appendChild(emptyP); });
          row.append(n, ty, df, optLab, rm); const r = { n, ty, df, opt, p }; refs.params.push(r); plist.appendChild(row); [n, df].forEach(i => i.addEventListener("input", paintSummary)); if (focus) n.focus();
        };
        const emptyP = el("p", "sheet-note", "No inputs: it runs the same way every time. Turn a value in a step's SQL into an input, or add one here.");
        (d.params || []).forEach(p => addParam(p)); if (!(d.params || []).length) plist.appendChild(emptyP);
        addP.addEventListener("click", () => { if (refs.params.length >= 8) { showError("A skill has at most 8 inputs."); return; } emptyP.remove(); addParam({ name: "", type: "text" }, true); paintSummary(); });
        gi._body.appendChild(plist); gi._body.appendChild(el("p", "sheet-note", "Asked when the skill runs. Numbers and windows keep this answer's value as the default; months, dates, tables and names keep it as an example only, so the skill asks (or a default like \"last month\" resolves) each run. Write {{name}} in a step to use one."));
        body.appendChild(gi);

        // steps
        const addS = textBtn("Add Step"); addS.prepend(icon("plus", "sm"));
        const gs = group("sheet-steps", "Steps, in order", addS);
        const slist = el("ol", "sheet-steplist");
        const literals = (meta.literals || []);
        const litIndex = {}; literals.forEach(l => { const w = (l.where && l.where[0]) || { step: l.step }; (litIndex[w.step] = litIndex[w.step] || []).push(l); });
        const turnOf = (mid) => { if (!st.turns || !mid) return null; const i = st.turns.turns.findIndex(tu => tu.message_id === mid); return i >= 0 ? i + 1 : null; };
        const paintSteps = () => {
          slist.innerHTML = ""; refs.steps = [];
          (d.steps || []).forEach((s, i) => {
            const li = el("li", "sheet-step"); li.dataset.n = i + 1;
            const top = el("div", "sheet-step-top");
            const num = el("span", "sheet-step-n", String(i + 1)); const ta = textarea(s.text, 1); ta.setAttribute("aria-label", `Step ${i + 1}`); ta.addEventListener("input", () => { autosize(ta); paintSummary(); }); ta.className = "sheet-step-text";
            const kind = selectOf(Object.keys(KIND_WORD).map(k => [k, KIND_WORD[k]]), s.kind || "analysis"); kind.setAttribute("aria-label", "Kind of step"); kind.className = "sheet-select sheet-kind";
            const ctl = el("div", "sheet-step-ctl");
            const up = iconBtn("chevron-up", `Move step ${i + 1} up`); up.disabled = i === 0; up.addEventListener("click", () => { syncSteps(); const arr = d.steps; [arr[i - 1], arr[i]] = [arr[i], arr[i - 1]]; paintSteps(); $$(".sheet-step", slist)[i - 1].querySelector("textarea").focus(); });
            const down = iconBtn("chevron-down", `Move step ${i + 1} down`); down.disabled = i === d.steps.length - 1; down.addEventListener("click", () => { syncSteps(); const arr = d.steps; [arr[i + 1], arr[i]] = [arr[i], arr[i + 1]]; paintSteps(); $$(".sheet-step", slist)[i + 1].querySelector("textarea").focus(); });
            const rm = iconBtn("x", `Remove step ${i + 1}`); rm.addEventListener("click", () => { syncSteps(); d.steps.splice(i, 1); paintSteps(); paintSummary(); });
            ctl.append(kind, up, down, rm); top.append(num, ta, ctl); li.appendChild(top);
            const from = turnOf(meta.step_from && meta.step_from[i]); if (from && st.include.size > 1) li.appendChild(el("div", "sheet-step-from", `From turn ${from}`));
            // recipes + literals
            const recs = s.recipes || []; const lits = litIndex[i + 1] || [];
            if (recs.length || lits.length) {
              const det = el("details", "sheet-recipes"); const sm = el("summary"); sm.appendChild(icon("database", "sm"));
              const parts = []; if (recs.length) parts.push(`${recs.length} SQL recipe${recs.length === 1 ? "" : "s"}`); if (lits.length) parts.push(`${lits.length} value${lits.length === 1 ? "" : "s"} still hard-coded`);
              sm.appendChild(el("span", null, parts.join(" · "))); det.appendChild(sm);
              recs.forEach((r, ri) => { const rw = el("div", "sheet-recipe"); const pre = el("pre", "mono", r.sql); rw.appendChild(pre); const meta2 = el("div", "sheet-recipe-meta"); meta2.appendChild(el("span", null, (r.tables || []).join(", ") || r.purpose || "")); const drop = textBtn("Remove"); drop.addEventListener("click", () => refine({ action: "drop_recipe", step: i + 1, index: ri })); meta2.appendChild(drop); rw.appendChild(meta2); det.appendChild(rw); });
              if (lits.length) {
                const lrow = el("div", "sheet-literals"); lrow.appendChild(el("span", "sheet-inline-label", "Make an input from"));
                lits.forEach(l => {
                  const chip = el("button", "sheet-literal"); chip.type = "button"; chip.appendChild(icon("variable", "sm")); chip.appendChild(el("span", "mono", l.shown || l.value)); if ((l.where || []).length > 1) chip.appendChild(el("span", "sheet-literal-n", `×${l.where.length}`)); chip.title = `${l.kind}: ${l.value}`;
                  chip.addEventListener("click", () => {
                    const form = el("div", "sheet-literal-form"); const nm = textInput(l.name, "input name"); nm.className = "mono"; nm.setAttribute("aria-label", "Input name");
                    const ty = selectOf(Object.keys(TYPE_WORD).map(k => [k, TYPE_WORD[k]]), l.kind); ty.setAttribute("aria-label", "Type"); const ok = textBtn("Add", "tiny"); const no = textBtn("Cancel");
                    form.append(el("span", "sheet-inline-label", `${l.shown || l.value} becomes`), nm, ty, ok, no); lrow.replaceWith(form); nm.focus(); nm.select();
                    const go = () => refine({ action: "make_input", literal: l, name: nm.value.trim(), type: ty.value });
                    ok.addEventListener("click", go); nm.addEventListener("keydown", e => { if (e.key === "Enter") { e.preventDefault(); go(); } if (e.key === "Escape") { e.stopPropagation(); form.replaceWith(lrow); } }); no.addEventListener("click", () => form.replaceWith(lrow));
                  });
                  lrow.appendChild(chip);
                });
                det.appendChild(lrow);
              }
              li.appendChild(det);
            }
            refs.steps.push({ ta, kind, s }); slist.appendChild(li); autosize(ta);
          });
        };
        const syncSteps = () => { refs.steps.forEach((r, i) => { if (d.steps[i]) { d.steps[i].text = r.ta.value; d.steps[i].kind = r.kind.value; } }); };
        paintSteps(); gs._body.appendChild(slist);
        addS.addEventListener("click", () => { if ((d.steps || []).length >= 8) { showError("A skill has at most 8 steps."); return; } syncSteps(); d.steps.push({ text: "", kind: "analysis", recipes: [] }); paintSteps(); $$(".sheet-step textarea", slist).pop().focus(); paintSummary(); });
        gs._body.appendChild(el("p", "sheet-note", "Plain sentences; the SQL under a step is what worked last time and is reused when it still fits. Only SELECTs are kept, and every statement still goes through the guard."));
        body.appendChild(gs);

        // decisions
        const decs = d.decisions || [];
        const gd = group("sheet-decisions", "Takes as settled", el("span", "sheet-count", decs.length ? `${decs.length}` : ""));
        if (!decs.length) gd._body.appendChild(el("p", "sheet-note", "Nothing: the skill decides afresh each run. Say “use LOAD_DT as the date column” on its page later to add one."));
        else {
          const dl = el("div", "sheet-rows");
          decs.forEach((dd, i) => { const row = el("div", "sheet-row sheet-decision"); row.appendChild(el("span", "sheet-dk", dd.k)); row.appendChild(el("span", "sheet-dv", dd.v)); const from = turnOf(meta.decision_from && meta.decision_from[i]); const dm = meta.decision_from && meta.decision_from[i]; row.appendChild(el("span", "sheet-dfrom", from ? `turn ${from}` : (dm === sourceMessageId ? "this answer" : (dm ? "an earlier turn" : (meta.decision_from && meta.decision_from.length ? "the conversation" : ""))))); const rm = iconBtn("x", `Forget ${dd.k}`); rm.addEventListener("click", () => refine({ action: "drop_decision", key: dd.k })); row.appendChild(rm); dl.appendChild(row); });
          gd._body.appendChild(dl); gd._body.appendChild(el("p", "sheet-note", "Carried into every run, so the skill never asks about them again."));
        }
        body.appendChild(gd);

        // quality
        const gq = group("sheet-quality", "Quality bar");
        const qrow = el("div", "sheet-row sheet-quality-row"); qrow.appendChild(el("span", "sheet-inline-label", "Require grade"));
        const seg = el("div", "seg sheet-seg"); seg.setAttribute("role", "radiogroup"); [["", "None"], ["A", "A"], ["B", "B"], ["C", "C"]].forEach(([val, lab]) => { const b = el("button", null, lab); b.type = "button"; b.setAttribute("role", "radio"); b.setAttribute("aria-checked", String(((d.quality || {}).min_grade || "") === val)); b.addEventListener("click", () => { d.quality = { min_grade: val || null }; $$("button", seg).forEach(z => z.setAttribute("aria-checked", String(z === b))); qnote.textContent = val ? "Below the grade, the critique's repair runs once before the answer is shown; Thinking is raised to at least \"check\" for this skill." : "No bar: the run keeps your Thinking mode as it is; the critique still grades it."; }); seg.appendChild(b); });
        qrow.appendChild(seg);
        const fmt = textInput((d.contract || {}).format || "", "any"); fmt.className = "sheet-fmt"; fmt.setAttribute("aria-label", "Output format"); fmt.addEventListener("input", () => { d.contract = { ...(d.contract || {}), format: fmt.value.trim() }; if (!fmt.value.trim()) delete d.contract.format; });
        qrow.appendChild(el("span", "sheet-inline-label", "Output")); qrow.appendChild(fmt); gq._body.appendChild(qrow);
        const qnote = el("p", "sheet-note", (d.quality || {}).min_grade ? "Below the grade, the critique's repair runs once before the answer is shown; Thinking is raised to at least \"check\" for this skill." : "No bar: the run keeps your Thinking mode as it is; the critique still grades it.");
        gq._body.appendChild(qnote);
        body.appendChild(gq);
        // v7.6: what the draft is missing (inputs no step uses, literals left in recipes, steps without SQL) -- and any recipe the guard would refuse
        if ((meta.warnings && meta.warnings.length) || (meta.problems && meta.problems.length) || (meta.no_recipes && meta.no_recipes.length)) {
          const ws = (meta.warnings || []).slice(); if (meta.no_recipes && meta.no_recipes.length) ws.unshift(`${meta.no_recipes.length === 1 ? "one turn has" : meta.no_recipes.length + " turns have"} no SQL linked to the answer; those steps carry no recipe (the agent writes the query from the description)`);
          showWarnings(ws, meta.problems);
        }
        autosize(desc); paintSummary();
      }

      // ---- actions
      bCancel.addEventListener("click", () => close(null)); x.addEventListener("click", () => close(null));
      scrim.addEventListener("click", e => { if (e.target === scrim) close(null); });
      const save = async () => {
        if (st.busy) return; if (!t) { showError("Pick an environment and a database first."); return; }
        const dd = collect(); setBusy(true); showError(null);
        try { const r = await api("/api/skills", { method: "POST", body: { env: t.env, db: t.db, definition: dd, source_message_id: sourceMessageId || null, note: st.include.size > 1 ? `from ${st.include.size} turns` : null } }); if (r.warnings && r.warnings.length) toast(`Saved with ${r.warnings.length} note${r.warnings.length === 1 ? "" : "s"}: ${r.warnings[0]}`); close({ saved: r.skill }); }
        catch (err) { showError(err.message); } finally { setBusy(false); }
      };
      bSave.addEventListener("click", save);
      if (bDry) bDry.addEventListener("click", () => close({ draft: collect(), dry: true }));
      const onKey = (e) => {
        if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); close(null); }
        else if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) { e.preventDefault(); save(); }
        else if (e.key === "Tab") { const f = $$("button, input, textarea, select, summary", sheet).filter(z => !z.disabled && z.offsetParent !== null); if (!f.length) return; const i = f.indexOf(document.activeElement); const n = e.shiftKey ? (i <= 0 ? f.length - 1 : i - 1) : (i === f.length - 1 ? 0 : i + 1); if (i === -1 || (e.shiftKey && i === 0) || (!e.shiftKey && i === f.length - 1)) { e.preventDefault(); f[n].focus(); } }
      };
      document.addEventListener("keydown", onKey, true);
      render(); scrim.appendChild(sheet); document.body.appendChild(scrim); $$("textarea", body).forEach(autosize); edge(); refs.name.focus(); refs.name.select();
    }).then(async (res) => {
      if (!res) return null;
      if (res.saved) { toast(`Skill saved: ${res.saved.name} — /${res.saved.slug}`); state.loaded = false; return res.saved; }
      if (res.dry && app().askText) {
        // the dry run: a draft is not saved, so it cannot run as a skill yet; run the description as a question, then save from the answer
        // v7.6: the steps run as a plain numbered question (not "create a skill", which the agent cannot do); the answer's wand saves it with real SQL
        const q = (res.draft.steps || []).map((s, i) => `${i + 1}. ${s.text.replace(/\{\{(\w+)(?:\.\w+)?\}\}/g, (m0, nm) => { const p = (res.draft.params || []).find(z => z.name === nm); return (p && (p.default || p.example)) ? String(p.default || p.example) : `<${nm}>`; })}`).join(" ");
        toast(`Running "${res.draft.name}" once as a question; use the wand under the answer to keep it with its SQL`);
        app().askText(q);
      }
      return null;
    });
  }

  S.saveFromMessage = async (messageId) => {
    try {
      const r = await api("/api/skills/draft", { method: "POST", body: { message_id: messageId } });
      return await editDraft(r.draft, { title: "Save as Skill", sourceMessageId: messageId, meta: r.meta || {} });
    } catch (err) { UI.error ? UI.error(err, "Couldn't Draft the Skill") : toast(err.message); return null; }
  };

  // ------------------------------------------------------------ proposals --
  S.showProposals = (node, proposals) => {
    if (!node || !proposals || !proposals.length) return;
    let box = $(".sk-proposals", node); if (!box) { box = el("div", "sk-proposals"); const foot = $(".turn-foot", node); (foot ? foot.parentNode : node).insertBefore(box, foot ? foot.nextSibling : null); }
    proposals.forEach(p => {
      if ($(`[data-pid="${p.proposal_id}"]`, box)) return;
      const row = el("div", "sk-proposal"); row.dataset.pid = p.proposal_id;
      row.appendChild(icon("wand-sparkles", "sm"));
      const text = p.kind === "save" ? `${p.why || "This looks reusable"} — save it as a skill “${p.name || ""}” (${p.steps || "?"} steps)?`
        : p.code === "recipe_rewritten" ? `Skill step ${p.step}: ${p.why}. Replace the saved recipe with the query this run used?`
        : `Skill step ${p.step}: ${p.add} — because ${p.why}. Patch the skill?`;
      row.appendChild(el("span", "sk-proposal-text", text));
      const yes = el("button", "btn tiny primary", p.kind === "save" ? "Save skill" : "Patch"); yes.type = "button";
      const no = el("button", "btn tiny ghost", "Dismiss"); no.type = "button";
      yes.addEventListener("click", async () => { try { let name = null; if (p.kind === "save") { name = await UI.prompt({ title: "Name the Skill", message: "You can rename it later.", ok: "Save", value: p.name || "" }); if (name === null) return; } const r = await api(`/api/skills/proposals/${p.proposal_id}/accept`, { method: "POST", body: { name: name || null } }); toast(p.kind === "save" ? `Skill saved: /${r.skill.slug}` : `Skill patched (v${r.skill.version})`); row.remove(); state.loaded = false; } catch (err) { toast(err.message); } });
      no.addEventListener("click", async () => { try { await api(`/api/skills/proposals/${p.proposal_id}/dismiss`, { method: "POST" }); } catch (_) { /* ignore */ } row.remove(); });
      row.append(yes, no); box.appendChild(row);
    });
  };
  S.proposalsFor = async (messageId, node) => { try { const r = await api(`/api/skills/proposals?message_id=${messageId}`); S.showProposals(node, (r.proposals || []).map(p => ({ proposal_id: p.proposal_id, kind: p.kind, ...(p.payload || {}) }))); } catch (_) { /* ignore */ } };
  S.onEvent = (ev, node) => {
    if (ev.type !== "skills") return;
    if (ev.fidelity_text && node && !$(".sk-fidelity", node)) {    // v7.6: did the run use the saved recipes?
      const f = ev.fidelity || {}; const p = el("p", "sk-fidelity" + ((f.recipes_rewritten || f.recipes_skipped) ? " warn" : "")); p.appendChild(icon("wand-sparkles", "sm")); p.appendChild(document.createTextNode(` ${ev.skill ? ev.skill.name + ": " : ""}${ev.fidelity_text}`));
      const foot = $(".turn-foot", node); (foot ? foot.parentNode : node).insertBefore(p, foot ? foot.nextSibling : null);
    }
    if (ev.proposals && ev.proposals.length) S.showProposals(node, ev.proposals);
  };

  // ------------------------------------------------------- the "/" picker --
  S.candidates = async (force) => {
    if (!force && state.cands.length && Date.now() - state.candsAt < 60000) return state.cands;
    const t = target(); if (!t) return [];
    try { const r = await api(`/api/skills?env=${encodeURIComponent(t.env)}&db=${encodeURIComponent(t.db)}`); state.cands = r.skills || []; state.candsAt = Date.now(); } catch (_) { state.cands = []; }
    return state.cands;
  };
  function installPicker() {
    const q = $("#question"); if (!q) return;
    let pop = null;
    const hide = () => { if (pop) { pop.remove(); pop = null; } };
    q.addEventListener("input", async () => {
      const v = q.value;
      if (!v.startsWith("/") || v.includes("\n")) { hide(); return; }
      const needle = v.slice(1).split(" ")[0].toLowerCase();
      const list = (await S.candidates()).filter(s => !needle || s.slug.includes(needle) || s.name.toLowerCase().includes(needle)).slice(0, 8);
      hide();
      if (!list.length) return;
      pop = el("div", "sk-pop"); pop.setAttribute("role", "listbox");
      list.forEach(s => { const b = el("button", "sk-pop-item"); b.type = "button"; b.appendChild(icon(s.kind === "stack" ? "layers" : "wand-sparkles", "sm")); const txt = el("span"); txt.innerHTML = `<b>/${esc(s.slug)}</b> ${esc(s.name)}<span class="muted"> · ${esc((s.summary && s.summary.params || []).map(p => p.name).join(", ") || "no inputs")}</span>`; b.appendChild(txt); b.addEventListener("click", () => { hide(); q.value = ""; S.openRun(s.skill_id); }); pop.appendChild(b); });
      q.closest(".composer").insertBefore(pop, q.closest(".composer").firstChild);
    });
    q.addEventListener("keydown", (e) => { if (pop && e.key === "Enter" && !e.shiftKey && q.value.startsWith("/") && !q.value.includes(" ")) { const first = $(".sk-pop-item", pop); if (first) { e.preventDefault(); first.click(); } } else if (e.key === "Escape") hide(); });
    document.addEventListener("click", (e) => { if (pop && !pop.contains(e.target) && e.target !== q) hide(); });
  }

  // ----------------------------------------------------------- the pages --
  // Two pages share this module: #/skills (kind "skill") and #/stacks (kind "stack"); #/skills/12 and #/stacks/5 open
  // one item. The hash is the state, so Back, reload and links all land on the same view.
  const PAGE = { skill: { host: "#skills-body", list: "#/skills", word: "skill", plural: "Skills", icon: "wand-sparkles" }, stack: { host: "#stacks-body", list: "#/stacks", word: "stack", plural: "Stacks", icon: "layers" } };
  S.setTarget = (env, db) => { if (env !== state.env || db !== state.db) { state.env = env; state.db = db; state.loaded = false; state.cands = []; } };
  S.loadPage = async (kind, id) => { kind = PAGE[kind] ? kind : "skill"; state.kind = kind; if (id) return renderDetail(id, kind); return renderList(kind); };
  const hostOf = (kind) => $(PAGE[kind].host);
  const openDetail = (s) => { location.hash = `${PAGE[s.kind === "stack" ? "stack" : "skill"].list}/${s.skill_id}`; };

  function emptyState(host, kind, hasSkills) {
    const box = el("div", "sk-empty-state");
    box.appendChild(icon(PAGE[kind].icon, "lg"));
    if (kind === "skill") {
      box.appendChild(el("h4", null, "No skills yet"));
      box.appendChild(el("p", null, "Save one from any good answer with the wand under it, or write one from a description. Run a skill by name or with / in the chat."));
      const b = el("button", "btn small primary"); b.appendChild(icon("wand-sparkles", "sm")); b.appendChild(document.createTextNode(" New Skill")); b.addEventListener("click", () => newSkill()); box.appendChild(b);
    } else {
      box.appendChild(el("h4", null, "No stacks yet"));
      box.appendChild(el("p", null, hasSkills ? "A stack runs several skills one after another, each feeding the next. Pick the skills and their order." : "A stack runs several skills in sequence. Save a few skills first, then come back to stack them."));
      const b = el("button", "btn small primary"); b.appendChild(icon(hasSkills ? "layers" : "wand-sparkles", "sm")); b.appendChild(document.createTextNode(hasSkills ? " New Stack" : " Go to Skills"));
      b.addEventListener("click", () => { if (hasSkills) newStack(null); else location.hash = "#/skills"; }); box.appendChild(b);
    }
    host.appendChild(box);
  }

  async function renderList(kind) {
    const host = hostOf(kind); if (!host) return; host.innerHTML = "";
    state.view = "list"; state.current = null;
    const t = target();
    const bar = el("div", "sk-bar");
    const search = el("input", "filter"); search.type = "search"; search.placeholder = kind === "stack" ? "Filter stacks by name or words" : "Filter by name, words or trigger"; search.value = state.filter; search.setAttribute("aria-label", "Filter");
    search.addEventListener("input", () => { state.filter = search.value; paint(); });
    const bNew = el("button", "btn small primary"); bNew.appendChild(icon(PAGE[kind].icon, "sm")); bNew.appendChild(document.createTextNode(kind === "stack" ? " New Stack" : " New Skill"));
    bNew.addEventListener("click", () => (kind === "stack" ? newStack(null) : newSkill()));
    bar.append(search, bNew); host.appendChild(bar);
    if (!t) { host.appendChild(el("p", "muted", `Pick an environment and a database in the sidebar: ${PAGE[kind].word}s belong to a database.`)); return; }
    let all = [];
    try { all = (await api(`/api/skills?env=${encodeURIComponent(t.env)}&db=${encodeURIComponent(t.db)}`)).skills || []; state.skills = all; state.loaded = true; } catch (err) { host.appendChild(el("p", "muted", err.message)); return; }
    const items = all.filter(s => (s.kind === "stack") === (kind === "stack"));
    if (!items.length) { bar.classList.add("hidden"); emptyState(host, kind, all.some(s => s.kind !== "stack")); return; }
    const groups = el("div", "sk-groups"); host.appendChild(groups);
    const nothing = el("p", "muted sk-nothing hidden", "Nothing matches."); host.appendChild(nothing);
    function paint() {
      groups.innerHTML = ""; const f = state.filter.trim().toLowerCase();
      const shown = items.filter(s => !f || `${s.name} ${s.description || ""} ${(s.summary && s.summary.triggers || []).join(" ")} ${s.slug} ${(s.summary && s.summary.items || []).map(x => x.name || "").join(" ")}`.toLowerCase().includes(f));
      nothing.classList.toggle("hidden", shown.length > 0);
      // mine first, then the team's and the standard ones -- each group with a plain heading
      const buckets = [["Mine", shown.filter(s => s.mine)], ["Shared with the team", shown.filter(s => !s.mine && s.scope === "team")], ["Standard", shown.filter(s => !s.mine && s.scope === "standard")]];
      buckets.forEach(([title, list]) => {
        if (!list.length) return;
        const sec = el("section", "sk-group");
        const head = el("div", "section-head"); head.appendChild(el("h3", null, title)); head.appendChild(el("span", "muted small", `${list.length}`)); sec.appendChild(head);
        const grid = el("div", "sk-grid"); list.forEach(s => grid.appendChild(card(s))); sec.appendChild(grid);
        groups.appendChild(sec);
      });
    }
    paint();
  }

  function gradeChip(mean, last) { if (!last) return el("span", "muted small", "Not run yet"); const g = el("span", `grade g-${last}`, last); g.title = mean ? `mean ${mean} (A=4 … D=1)` : ""; return g; }
  function card(s) {
    const c = el("article", "sk-card"); c.tabIndex = 0; c.setAttribute("role", "link"); c.setAttribute("aria-label", `${s.name}, open`);
    const head = el("div", "sk-card-head"); head.appendChild(icon(s.kind === "stack" ? "layers" : "wand-sparkles")); head.appendChild(el("h4", null, s.name));
    head.appendChild(el("span", `sk-scope ${s.scope}`, s.scope === "standard" ? "Standard" : s.scope === "team" ? "Team" : "Private")); c.appendChild(head);
    c.appendChild(el("p", "sk-card-desc", s.description || (s.kind === "stack" ? "Skills in sequence." : "No description yet.")));
    const sum = s.summary || {};
    const meta = el("div", "sk-card-meta");
    if (s.kind === "stack") {
      const its = sum.items || [];
      meta.appendChild(el("span", null, `${its.length} skill${its.length === 1 ? "" : "s"}`));
      if (its.length) meta.appendChild(el("span", "sk-card-seq", its.map(x => x.name || `skill ${x.skill_id}`).join(" → ")));
    } else meta.appendChild(el("span", null, `${(sum.steps || []).length} step${(sum.steps || []).length === 1 ? "" : "s"}`));
    if ((sum.params || []).length) meta.appendChild(el("span", null, "Inputs: " + sum.params.map(p => p.name).join(", ")));
    meta.appendChild(el("span", "mono", "/" + s.slug)); if (!s.mine && s.owner_name) meta.appendChild(el("span", null, "by " + s.owner_name));
    c.appendChild(meta);
    const foot = el("div", "sk-card-foot"); foot.appendChild(gradeChip(s.mean_grade, s.last_grade)); foot.appendChild(el("span", "muted small", s.runs ? `${s.runs} run${s.runs === 1 ? "" : "s"}` : ""));
    const run = el("button", "btn tiny ghost"); run.appendChild(icon("play", "sm")); run.appendChild(document.createTextNode(" Run")); run.setAttribute("aria-label", `Run ${s.name}`); run.addEventListener("click", (e) => { e.stopPropagation(); S.openRun(s.skill_id); }); foot.appendChild(run);
    c.appendChild(foot);
    c.addEventListener("click", () => openDetail(s)); c.addEventListener("keydown", e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); openDetail(s); } });
    return c;
  }

  async function newSkill() {
    const t = target(); if (!t) { toast("Pick an environment and a database first"); return; }
    const res = await modal({ title: "New skill", subtitle: "Describe it in plain words. The tool drafts the steps and the inputs; you check them before keeping it.", width: "600px", build: ({ body, error }) => {
      const gn = group("skm-name", "Name");
      const name = textInput("", "e.g. Monthly DQ pack"); name.className = "sheet-name"; name.setAttribute("aria-label", "Name"); name.maxLength = 120;
      const slug = el("span", "sheet-slug mono", "/skill");
      const row = el("div", "sheet-name-row"); row.append(name, slug); gn._body.appendChild(row);
      gn._body.appendChild(el("p", "sheet-note", "The name and its / form always run it from the chat."));
      name.addEventListener("input", () => { slug.textContent = "/" + slugOf(name.value); name.classList.remove("flag"); error(null); });
      body.appendChild(gn);
      const gw = group("skm-what", "What it does, step by step");
      const txt = textarea("", 4); txt.className = "sheet-desc"; txt.setAttribute("aria-label", "What it does");
      txt.placeholder = "e.g. Profile FACT_SALES for a month, then find anomalies in the daily load counts, then chart the null-rate trend, then export everything to Excel";
      txt.addEventListener("input", () => { autosize(txt); txt.classList.remove("flag"); error(null); }); gw._body.appendChild(txt);
      gw._body.appendChild(el("p", "sheet-note", "One sentence per step, in order. Months, windows, tables and top-N values become inputs the skill asks for."));
      body.appendChild(gw);
      const gt = group("skm-then", "Then");
      const ol = el("ol", "sk-then");
      [["Check the draft", "steps, inputs and triggers, in the review sheet"], ["Run it once first (optional)", "the steps run as a question; the wand under that answer saves the skill with the SQL that worked"], ["Save", "it appears here and runs by name or / in the chat"]]
        .forEach(([a, b2]) => { const li = el("li"); li.appendChild(el("b", null, a)); li.appendChild(document.createTextNode(" — " + b2)); ol.appendChild(li); });
      gt._body.appendChild(ol); gt._body.appendChild(el("p", "sheet-note", "Tip: the easier way is the wand under any good answer — the tool writes the skill from what actually worked."));
      body.appendChild(gt);
      name.addEventListener("keydown", e => { if (e.key === "Enter") { e.preventDefault(); txt.focus(); } });
      body._get = () => ({ name: name.value.trim(), text: txt.value.trim() });
      body._flag = (which) => { name.classList.toggle("flag", which === "name"); txt.classList.toggle("flag", which === "text"); (which === "name" ? name : txt).focus(); };
      autosize(txt);
    }, actions: [{ label: "Cancel", onClick: () => null }, { label: "Draft It", primary: true, onClick: async ({ body }) => {
      const v = body._get();
      if (v.text.length < 10) { body._flag("text"); throw new Error("describe what it should do, step by step (at least a sentence)"); }
      return await api("/api/skills/draft", { method: "POST", body: { text: v.text, name: v.name || null } });
    } }] });
    if (!res || !res.draft) return;
    const saved = await editDraft({ ...res.draft, env: t.env, db: t.db }, { title: "New Skill", dryRun: true, subtitle: "Written from your description. It has no SQL yet: run it once, then save from that answer, or keep this draft as is." });
    if (saved) location.hash = `#/skills/${saved.skill_id}`;
  }

  async function newStack(existing) {
    existing = existing && existing.skill_id ? existing : null;             // never a click event
    const t = target(); if (!t) { toast("Pick an environment and a database first"); return; }
    let all;
    try { all = (await S.candidates(true)).filter(s => s.kind === "skill"); } catch (err) { toast(err.message); return; }
    if (!all.length) { toast("Save a few skills first; a stack runs them in sequence"); return; }
    let items = existing ? (existing.definition.items || []).map(i => ({ ...i })) : [];
    const res = await modal({ title: existing ? `Edit stack ${existing.name}` : "New stack", subtitle: "Skills that run one after another as one question; each one's outputs feed the next.", width: "640px", build: ({ body, error }) => {
      const gn = group("skm-sname", "Name");
      const name = textInput(existing ? existing.name : "", "e.g. Release readiness"); name.className = "sheet-name"; name.setAttribute("aria-label", "Name"); name.maxLength = 120;
      const slug = el("span", "sheet-slug mono", "/" + slugOf(existing ? existing.name : "stack")); name.addEventListener("input", () => { slug.textContent = "/" + slugOf(name.value || "stack"); name.classList.remove("flag"); error(null); });
      const row = el("div", "sheet-name-row"); row.append(name, slug); gn._body.appendChild(row);
      const desc = textarea(existing ? existing.description : "", 1); desc.className = "sheet-desc"; desc.placeholder = "What it is for (optional)"; desc.setAttribute("aria-label", "What it is for"); desc.addEventListener("input", () => autosize(desc));
      gn._body.appendChild(desc); body.appendChild(gn);

      const count = el("span", "sheet-count", "0 of 6"); const gs = group("skm-items", "Skills, in the order they run", count);
      const pickRow = el("div", "sk-pick-row");
      const pick = el("select", "sk-select"); pick.setAttribute("aria-label", "Add a skill");
      const paintPick = () => { pick.innerHTML = ""; const o0 = el("option", null, items.length ? "Add another skill…" : "Add a skill…"); o0.value = ""; pick.appendChild(o0); all.forEach(sk => { const o = el("option", null, `${sk.name}  ·  /${sk.slug}` + (sk.mine ? "" : `  (${sk.scope})`)); o.value = sk.skill_id; pick.appendChild(o); }); };
      pickRow.appendChild(pick); gs._body.appendChild(pickRow);
      const list = el("ol", "sheet-steps sk-stack-items"); gs._body.appendChild(list);
      const empty = el("p", "sheet-note", "Pick the first skill. A stack holds up to 6; the same skill can appear more than once."); gs._body.appendChild(empty);
      body.appendChild(gs);
      const gw = group("skm-wiring", "How outputs feed inputs"); const wiring = el("p", "sheet-note", ""); gw._body.appendChild(wiring); body.appendChild(gw);
      async function paint() {
        list.innerHTML = ""; count.textContent = `${items.length} of 6`; empty.classList.toggle("hidden", items.length > 0); paintPick();
        items.forEach((it, i) => {
          const sk = all.find(x => x.skill_id === it.skill_id) || { name: `skill ${it.skill_id}`, slug: "", summary: {} };
          const li = el("li", "sheet-step sk-stack-item"); li.dataset.n = String(i + 1);
          li.appendChild(el("span", "sheet-step-n", String(i + 1)));
          const main = el("div", "sk-stack-main"); const ttl = el("div", "sk-stack-name"); ttl.appendChild(el("b", null, sk.name)); if (sk.slug) ttl.appendChild(el("span", "mono muted", ` /${sk.slug}`)); main.appendChild(ttl);
          const sub = el("div", "sheet-note"); const steps = (sk.summary && sk.summary.steps || []).map(x => x.title).filter(Boolean); const prm = (sk.summary && sk.summary.params || []).map(x => x.name);
          sub.textContent = (steps.length ? `${steps.length} step${steps.length === 1 ? "" : "s"}: ${steps.slice(0, 4).join(" · ")}${steps.length > 4 ? " …" : ""}` : "") + (prm.length ? `${steps.length ? " · " : ""}inputs: ${prm.join(", ")}` : "");
          if (sub.textContent) main.appendChild(sub); li.appendChild(main);
          const cond = el("select", "sk-select sk-cond"); [["always", "runs always"], ["if_previous_produced", "only if the previous one produced output"]].forEach(([v, l]) => { const o = el("option", null, l); o.value = v; cond.appendChild(o); });
          cond.value = it.condition || "always"; cond.disabled = i === 0; cond.title = i === 0 ? "The first skill always runs" : "When this skill runs"; cond.setAttribute("aria-label", "Condition"); cond.addEventListener("change", () => { it.condition = cond.value; });
          const ctl = el("div", "sheet-step-ctl");
          const up = iconBtn("chevron-up", "Earlier"); up.disabled = i === 0; up.addEventListener("click", () => { items.splice(i - 1, 0, items.splice(i, 1)[0]); paint(); });
          const down = iconBtn("chevron-down", "Later"); down.disabled = i === items.length - 1; down.addEventListener("click", () => { items.splice(i + 1, 0, items.splice(i, 1)[0]); paint(); });
          const rm = iconBtn("x", "Remove"); rm.addEventListener("click", () => { items.splice(i, 1); paint(); });
          ctl.append(cond, up, down, rm); li.appendChild(ctl); list.appendChild(li);
        });
        if (items.length >= 2) {
          wiring.textContent = "Checking…";
          try { const w = await api("/api/skills/stack/wire", { method: "POST", body: { env: t.env, db: t.db, name: name.value || "x", items } });
            wiring.innerHTML = ""; w.items.forEach((x, k) => { const line = el("div"); line.appendChild(el("b", null, `${k + 1}. ${x.name}`)); const parts = []; if (Object.keys(x.wiring || {}).length) parts.push(`takes ${Object.entries(x.wiring).map(([a, b2]) => `${a} from ${b2}`).join(", ")}`); if (x.unmet && x.unmet.length) parts.push(`needs ${x.unmet.join(", ")} that nothing earlier produces`); if (x.archived) parts.push("archived — restore it or remove it"); line.appendChild(document.createTextNode(parts.length ? " — " + parts.join("; ") : " — runs on its own inputs")); if (x.unmet && x.unmet.length || x.archived) line.className = "warn"; wiring.appendChild(line); });
          } catch (err) { wiring.textContent = err.message; }
        } else wiring.textContent = items.length ? "Add a second skill to see how its inputs are fed by the first." : "Shown once two skills are in the stack.";
      }
      pick.addEventListener("change", () => { if (!pick.value) return; if (items.length >= 6) { toast("A stack has at most 6 skills"); pick.value = ""; return; } items.push({ skill_id: Number(pick.value), condition: "always" }); pick.value = ""; paint(); });
      paint();
      body._get = () => ({ name: name.value.trim(), description: desc.value.trim() });
      body._flag = () => { name.classList.add("flag"); name.focus(); };
      autosize(desc);
    }, actions: [{ label: "Cancel", onClick: () => null }, { label: existing ? "Save Stack" : "Create Stack", primary: true, onClick: async ({ body }) => {
      const v = body._get();
      if (v.name.length < 2) { body._flag(); throw new Error("give the stack a name"); }
      if (items.length < 1) throw new Error("add at least one skill");
      if (existing) { const d = { ...existing.definition, name: v.name, description: v.description, items }; return await api(`/api/skills/${existing.skill_id}`, { method: "PUT", body: { definition: d } }); }
      return await api("/api/skills/stack", { method: "POST", body: { env: t.env, db: t.db, name: v.name, description: v.description, items } });
    } }] });
    if (res && res.skill) { toast(existing ? "Stack saved" : `Stack created: /${res.skill.slug}`); state.loaded = false; if (location.hash === `#/stacks/${res.skill.skill_id}`) renderDetail(res.skill.skill_id, "stack"); else location.hash = `#/stacks/${res.skill.skill_id}`; }
  }

  async function sharePreview(sk, scope) {
    // v7.6: what the team (or everyone, for standard) will see, what stays yours, and what is worth a look first
    const pv = await api(`/api/skills/${sk.skill_id}/share-preview`);
    return await modal({ title: scope === "standard" ? `Make ${sk.name} standard` : `Share ${sk.name} with the team`, width: "520px", build: ({ body }) => {
      const w = el("div", "sk-share");
      const a = el("div"); a.appendChild(el("h4", null, "They will see")); const ua = el("ul"); (pv.visible || []).forEach(x => ua.appendChild(el("li", null, x))); a.appendChild(ua); w.appendChild(a);
      const b = el("div"); b.appendChild(el("h4", null, "Stays yours")); const ub = el("ul"); (pv.hidden || []).forEach(x => ub.appendChild(el("li", null, x))); b.appendChild(ub); w.appendChild(b);
      if (pv.look && pv.look.length) { const c = el("div", "look"); c.appendChild(el("h4", null, "Worth a look first")); const uc = el("ul"); pv.look.forEach(x => uc.appendChild(el("li", null, x))); c.appendChild(uc); w.appendChild(c); }
      w.appendChild(el("p", "sk-hint", scope === "standard" ? "A standard skill runs by name for everyone on this database; it keeps your name as its author." : "Team members run it by /slug or by its name; triggers stay yours. They can fork it, not edit it."));
      body.appendChild(w);
    }, actions: [{ label: "Cancel", onClick: () => null }, { label: scope === "standard" ? "Make Standard" : "Share", primary: true, onClick: () => true }] });
  }

  async function versionView(sk, v) {
    // v7.6: one past version -- what differs from the current one, and its steps; restore from here
    const r = await api(`/api/skills/${sk.skill_id}/versions/${v.version}`);
    const res = await modal({ title: `${sk.name} · v${v.version}`, width: "560px", build: ({ body }) => {
      const w = el("div", "sk-version-view");
      w.appendChild(el("p", "sk-hint", `${v.change_kind}${v.note ? " · " + v.note : ""} · ${v.created_at}`));
      if (v.version === sk.version) w.appendChild(el("p", "sk-hint", "This is the current version."));
      else { w.appendChild(el("h4", null, "Compared with the current version")); const ul = el("ul", "diff"); (r.diff && r.diff.length ? r.diff : ["no difference in the definition"]).forEach(x => ul.appendChild(el("li", null, x))); w.appendChild(ul); }
      const d = r.definition || {}; w.appendChild(el("h4", null, "Steps in this version")); const ol = el("ol", "sk-step-list"); (d.steps || []).forEach(st => ol.appendChild(el("li", null, `${st.title || ""} — ${st.text}` + ((st.recipes || []).length ? ` (${st.recipes.length} recipe${st.recipes.length === 1 ? "" : "s"})` : "")))); w.appendChild(ol);
      if ((d.params || []).length) w.appendChild(el("p", "sk-hint", "Inputs: " + d.params.map(p => `${p.name} (${p.type})`).join(", ")));
      body.appendChild(w);
    }, actions: [{ label: "Close", onClick: () => null }].concat(sk.mine && v.version !== sk.version ? [{ label: `Restore v${v.version}`, primary: true, onClick: () => "restore" }] : []) });
    if (res === "restore") { try { await api(`/api/skills/${sk.skill_id}/restore/${v.version}`, { method: "POST" }); state.loaded = false; renderDetail(sk.skill_id, sk.kind === "stack" ? "stack" : "skill"); } catch (err) { toast(err.message); } }
  }

  function section(title, trailing) { const sec = el("section", "sk-sec"); const head = el("div", "section-head"); head.appendChild(el("h3", null, title)); if (trailing) head.appendChild(trailing); sec.appendChild(head); return sec; }

  async function renderDetail(skillId, kindHint) {
    let host = hostOf(kindHint || state.kind || "skill"); if (!host) return; host.innerHTML = "";
    let sk; try { sk = await api(`/api/skills/${skillId}`); } catch (err) { host.appendChild(el("p", "muted", err.message)); const back = el("a", "btn ghost small", `All ${PAGE[kindHint || "skill"].plural}`); back.href = PAGE[kindHint || "skill"].list; host.appendChild(back); return; }
    const kind = sk.kind === "stack" ? "stack" : "skill";
    if (kind !== (kindHint || kind)) { location.hash = `${PAGE[kind].list}/${sk.skill_id}`; return; }       // a stack opened under #/skills: send it to its own page
    state.view = "detail"; state.current = sk; state.kind = kind;
    const d = sk.definition || {}; const t = target();
    const back = el("a", "btn ghost small sk-back"); back.href = PAGE[kind].list; back.appendChild(icon("chevron-left", "sm")); back.appendChild(document.createTextNode(` All ${PAGE[kind].plural}`)); host.appendChild(back);
    const head = el("div", "sk-detail-head");
    const h = el("h3"); h.appendChild(icon(PAGE[kind].icon)); h.appendChild(document.createTextNode(" " + sk.name)); head.appendChild(h);
    head.appendChild(el("span", `sk-scope ${sk.scope}`, sk.scope === "standard" ? "Standard" : sk.scope === "team" ? "Team" : "Private"));
    if (sk.status === "archived") head.appendChild(el("span", "sk-scope archived", "Archived"));
    head.appendChild(el("span", "mono muted", `/${sk.slug} · v${sk.version}`));
    const acts = el("div", "sk-actions");
    const run = el("button", "btn small primary"); run.appendChild(icon("play", "sm")); run.appendChild(document.createTextNode(" Run")); run.disabled = sk.status === "archived"; run.addEventListener("click", () => S.openRun(sk)); acts.appendChild(run);
    const reload = () => { state.loaded = false; renderDetail(sk.skill_id, kind); };
    if (sk.mine) {
      if (kind === "stack") { const ed = el("button", "btn small ghost"); ed.appendChild(icon("pencil", "sm")); ed.appendChild(document.createTextNode(" Edit Stack")); ed.addEventListener("click", () => newStack(sk)); acts.appendChild(ed); }
      const share = el("button", "btn small ghost"); share.appendChild(icon("share-2", "sm")); share.appendChild(document.createTextNode(sk.scope === "private" ? " Share with Team" : " Make Private"));
      share.addEventListener("click", async () => { try { if (sk.scope === "private" && !(await sharePreview(sk, "team"))) return; await api(`/api/skills/${sk.skill_id}/scope`, { method: "POST", body: { scope: sk.scope === "private" ? "team" : "private" } }); reload(); } catch (err) { toast(err.message); } }); acts.appendChild(share);
      if (app().isAdmin && app().isAdmin() && sk.scope !== "standard") { const std = el("button", "btn small ghost", "Make Standard"); std.addEventListener("click", async () => { try { if (!(await sharePreview(sk, "standard"))) return; await api(`/api/skills/${sk.skill_id}/scope`, { method: "POST", body: { scope: "standard" } }); reload(); } catch (err) { toast(err.message); } }); acts.appendChild(std); }
      const arch = el("button", "btn small ghost"); arch.appendChild(icon("archive", "sm")); arch.appendChild(document.createTextNode(sk.status === "archived" ? " Restore" : " Archive"));
      arch.addEventListener("click", async () => {
        try {
          if (sk.status !== "archived" && !(await UI.confirm({ title: `Archive ${sk.name}?`, message: `It leaves the library and stops running by name or /. ${kind === "skill" ? "Stacks that use it stop until it is restored. " : ""}You can restore it from the archived list.`, ok: "Archive" }))) return;
          await api(`/api/skills/${sk.skill_id}/archive${sk.status === "archived" ? "?restore=true" : ""}`, { method: "POST" }); state.loaded = false; toast(sk.status === "archived" ? `${sk.name} restored` : `${sk.name} archived`); location.hash = PAGE[kind].list;
        } catch (err) { toast(err.message); } }); acts.appendChild(arch);
    } else {
      const fk = el("button", "btn small ghost"); fk.appendChild(icon("git-fork", "sm")); fk.appendChild(document.createTextNode(" Make a Copy"));
      fk.addEventListener("click", async () => { try { const r = await api(`/api/skills/${sk.skill_id}/fork`, { method: "POST", body: t ? { env: t.env, db: t.db } : {} }); state.loaded = false; toast(`Copied as /${r.skill.slug}`); location.hash = `${PAGE[kind].list}/${r.skill.skill_id}`; } catch (err) { toast(err.message); } }); acts.appendChild(fk);
    }
    head.appendChild(acts); host.appendChild(head);
    if (sk.description) host.appendChild(el("p", "sk-desc", sk.description));
    const where = el("p", "sk-where"); where.appendChild(icon("database", "sm"));
    where.appendChild(document.createTextNode(` ${tgtLabel(sk.env_code, sk.db_code)}` + (t && (t.env !== sk.env_code || t.db !== sk.db_code) ? (sk.scope === "private" ? ` — private to that database; the sidebar is on ${tgtLabel(t.env, t.db)}` : ` — runs on ${tgtLabel(t.env, t.db)} too (shared)`) : "") + (d.triggers && d.triggers.length ? ` · also runs when a message starts with: ${d.triggers.join(", ")}` : "")));
    host.appendChild(where);

    const grid = el("div", "sk-detail-grid"); host.appendChild(grid);
    const main = el("div", "sk-main"), side = el("div", "sk-side"); grid.append(main, side);

    // inputs
    const inputs = section("Inputs");
    if ((d.params || []).length) {
      const tb = el("table", "data small sk-table"); tb.innerHTML = "<thead><tr><th>Name</th><th>Type</th><th>Default</th><th>Example</th><th>Required</th></tr></thead>"; const body = el("tbody");
      d.params.forEach(p => { const tr = el("tr"); tr.innerHTML = `<td><code>${esc(p.name)}</code></td><td>${esc(TYPE_WORD[p.type] || p.type)}</td><td>${esc(p.default === null || p.default === undefined ? "—" : String(p.default))}</td><td class="muted">${esc(p.example || "—")}</td><td>${p.required === false ? "Optional" : "Yes"}</td>`; body.appendChild(tr); });
      tb.appendChild(body); const wrap = el("div", "table-wrap"); wrap.appendChild(tb); inputs.appendChild(wrap);
      inputs.appendChild(el("p", "sheet-note", "An input with no default is asked for at run time; write {{name}} in a step or recipe to use it."));
    } else inputs.appendChild(el("p", "muted small", "No inputs: it runs the same way each time."));
    main.appendChild(inputs);

    // steps or the skills in sequence
    if (kind === "stack") {
      const steps = section("Skills in Sequence");
      const ol = el("ol", "sk-steplist");
      (sk.wiring || d.items || []).forEach((it, i) => {
        const li = el("li"); const nm = el("a", "sk-item-link"); nm.href = `#/skills/${it.skill_id}`; nm.appendChild(el("b", null, it.name || ("skill " + it.skill_id))); li.appendChild(nm);
        if (it.slug) li.appendChild(el("span", "mono muted", ` /${it.slug}`));
        if (it.condition === "if_previous_produced") li.appendChild(el("span", "sk-tag", "only if the previous one produced output"));
        if (it.version) li.appendChild(el("span", "sk-tag", `pinned v${it.version}`));
        if (it.archived) li.appendChild(el("span", "sk-tag bad", "archived — restore it or remove it"));
        if (Object.keys(it.wiring || {}).length) li.appendChild(el("div", "muted small", "takes " + Object.entries(it.wiring).map(([k, v]) => `${k} from ${v}`).join(", ")));
        if (it.unmet && it.unmet.length) li.appendChild(el("div", "sk-warn small", `needs ${it.unmet.join(", ")} that no earlier skill produces`));
        ol.appendChild(li);
      });
      steps.appendChild(ol);
      if (sk.wiring_error) steps.appendChild(el("p", "sk-warn small", sk.wiring_error));
      main.appendChild(steps);
    } else {
      const steps = section("Steps");
      const ol = el("ol", "sk-steplist");
      (d.steps || []).forEach(s => {
        const li = el("li"); li.appendChild(el("span", "sk-tag", KIND_WORD[s.kind] || s.kind)); li.appendChild(document.createTextNode(" " + s.text));
        if (s.condition === "if_previous_produced") li.appendChild(el("span", "sk-tag", "only if the previous step produced output"));
        if ((s.recipes || []).length) { const det = el("details", "sk-recipe"); const sum = el("summary", null, `${s.recipes.length} SQL recipe${s.recipes.length === 1 ? "" : "s"}`); det.appendChild(sum); s.recipes.forEach(r => { const pre = el("pre", null, r.sql); det.appendChild(pre); }); li.appendChild(det); }
        ol.appendChild(li);
      });
      steps.appendChild(ol); main.appendChild(steps);
    }

    if ((d.decisions || []).length) {
      const dec = section("Decisions Baked In");
      const dl = el("dl", "sk-decisions"); d.decisions.forEach(x => { dl.appendChild(el("dt", null, x.k)); dl.appendChild(el("dd", null, x.v)); }); dec.appendChild(dl);
      dec.appendChild(el("p", "sheet-note", "Carried into every run, so it never asks about these again."));
      main.appendChild(dec);
    }
    if (sk.mine) {
      const edit = section("Change It in Plain Words");
      const inp = textInput("", kind === "stack" ? "e.g. rename to Monthly readiness" : "e.g. change step 2 to use LOAD_DT as the date column · add a step that exports to Excel · set default of month to last month");
      inp.setAttribute("aria-label", "What to change"); inp.className = "sk-edit-input";
      const go = el("button", "btn small", "Apply"); const row = el("div", "sk-editrow"); row.append(inp, go); edit.appendChild(row);
      edit.appendChild(el("p", "sheet-note", "Each change is a new version; earlier versions can be opened and restored on the right."));
      go.addEventListener("click", async () => { const v = inp.value.trim(); if (!v) { inp.focus(); return; } go.disabled = true; try { const r = await api(`/api/skills/${sk.skill_id}/edit`, { method: "POST", body: { instruction: v } }); toast(r.changed); reload(); } catch (err) { toast(err.message); go.disabled = false; } });
      inp.addEventListener("keydown", e => { if (e.key === "Enter") { e.preventDefault(); go.click(); } });
      main.appendChild(edit);
    }
    // runs (main column: the table needs the width)
    const runs = section("Runs");
    const rl = Array.isArray(sk.run_history) ? sk.run_history : [];
    if (!rl.length) runs.appendChild(el("p", "muted small", "Not run yet."));
    else {
      const tb = el("table", "data small sk-table"); tb.innerHTML = "<thead><tr><th>When</th><th>Inputs</th><th>Grade</th><th class='num'>Cost</th><th class='num'>Steps</th><th>Recipes</th><th></th></tr></thead>"; const body = el("tbody");
      rl.forEach(r => {
        const tr = el("tr"); const prm = r.params || {}; const rec = prm._recipes; const vals = Object.entries(prm).filter(([k]) => !k.startsWith("_")).map(([k, v]) => `${k}=${v}`).join(" ");
        tr.innerHTML = `<td>${esc(String(r.created_at).slice(0, 16))}</td><td class="sk-ellipsis" title="${esc(vals)}">${esc(vals || "—")}</td><td>${r.grade ? `<span class="grade g-${esc(r.grade)}">${esc(r.grade)}</span>` : "—"}</td><td class="num">${r.cost_usd !== null && r.cost_usd !== undefined ? "$" + Number(r.cost_usd).toFixed(2) : (r.stack_id ? "in stack" : "—")}</td><td class="num">${esc(String(r.steps_done))}/${esc(String(r.steps))}</td><td>${rec ? esc(`${rec.used}/${rec.total} as saved${rec.rewritten ? `, ${rec.rewritten} rewritten` : ""}`) : "—"}${prm._stopped ? ' <span class="sk-tag">stopped</span>' : ""}</td><td></td>`;
        if (r.conversation_id) { const open = el("button", "btn tiny ghost", "Open Chat"); open.addEventListener("click", () => { if (app().openConversation) app().openConversation(r.conversation_id); }); tr.lastElementChild.appendChild(open); }
        body.appendChild(tr);
      });
      tb.appendChild(body); const wrap = el("div", "table-wrap"); wrap.appendChild(tb); runs.appendChild(wrap);
      if (!sk.mine) runs.appendChild(el("p", "sheet-note", "Your own runs of this shared " + kind + "."));
    }
    main.appendChild(runs);

    // side: about, versions
    const about = section("About");
    const est = sk.estimate || {};
    const facts = el("dl", "sk-facts");
    const fact = (k, v) => { if (v === null || v === undefined || v === "") return; facts.appendChild(el("dt", null, k)); facts.appendChild(el("dd", null, String(v))); };
    fact("Runs", `${sk.runs || 0}${sk.last_grade ? ` · last grade ${sk.last_grade}` : ""}${sk.mean_grade ? ` · mean ${sk.mean_grade}` : ""}`);
    if (est.runs) fact("Typical run", `about $${Number(est.cost_usd || 0).toFixed(2)} and ${Math.round((est.elapsed_sec || 0) / 60)} min`);
    fact("Made by", sk.mine ? "you" : (sk.owner_name || "a teammate"));
    fact("From", sk.source_message_id ? "an answer that worked" : sk.forked_from ? "a copy of another " + kind : "a description");
    fact("Quality bar", d.quality && d.quality.min_grade ? `grade ${d.quality.min_grade} or better` : "none");
    if (sk.last_run_at) fact("Last run", String(sk.last_run_at).slice(0, 16));
    about.appendChild(facts);
    if (sk.warnings && sk.warnings.length) { const wl = el("ul", "sk-notes"); sk.warnings.slice(0, 5).forEach(w => { const li = el("li", "small"); li.appendChild(icon("alert-triangle", "sm")); li.appendChild(document.createTextNode(" " + w)); wl.appendChild(li); }); about.appendChild(wl); }
    side.appendChild(about);
    const vers = section("Versions");
    const vl = el("ul", "sk-versions");
    (sk.versions || []).forEach(v => {
      const li = el("li"); const lk = el("button", "sk-vlink"); lk.type = "button"; lk.title = "What this version looked like";
      lk.appendChild(el("b", null, `v${v.version}`)); lk.appendChild(document.createTextNode(` ${v.change_kind}${v.note ? " · " + v.note : ""}`)); lk.addEventListener("click", () => versionView(sk, v)); li.appendChild(lk);
      if (sk.mine && v.version !== sk.version) { const b = el("button", "btn tiny ghost", "Restore"); b.addEventListener("click", async () => { try { await api(`/api/skills/${sk.skill_id}/restore/${v.version}`, { method: "POST" }); reload(); } catch (err) { toast(err.message); } }); li.appendChild(b); }
      vl.appendChild(li);
    });
    vers.appendChild(vl); side.appendChild(vers);
  }

  function init() { installPicker(); }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init); else init();
  window.DAA_SKILLS = S;
})();
