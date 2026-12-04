/* Spectrum Data Analysis Agent — memory panel (v7.1).
   What the tool remembers for the open conversation, and the person's control over it:
     resume       the stopped run it will pick up (asks done / partial / not started) — "continue" in the chat bar does it
     decisions    what this conversation settled (from answers, "remember ...", corrections); ✕ forgets one
     your usual   defaults learned from this person's own requests (3+ uses in 2+ conversations); ✕ mutes one
     datasets     recipes: each dataset's SQL is kept; pin keeps the rows 7 days; expired ones re-extract on demand
     corrected    tables the person said were the wrong ones on this database (ranked down); ✕ restores
     summary      the structured rolling summary that seeds a fresh agent session after a rollover
   Everything lives in DAA_* tables; nothing here is typed in. Exposes window.DAA_MEMORY: open/close/toggle/refresh/setConversation/onBrief. */
(function () {
  "use strict";
  const $ = (s, r) => (r || document).querySelector(s);
  const UI = window.DAA_UI;
  const M = {};
  const state = { open: false, built: false, convId: null, data: null, loading: false, dirty: true };
  const els = {};

  function el(tag, cls, text) { const n = document.createElement(tag); if (cls) n.className = cls; if (text !== undefined && text !== null) n.textContent = text; return n; }
  function icon(name, cls) { if (UI && UI.icon) return UI.icon(name, cls); const NS = "http://www.w3.org/2000/svg"; const s = document.createElementNS(NS, "svg"); s.setAttribute("class", "ic" + (cls ? " " + cls : "")); const u = document.createElementNS(NS, "use"); u.setAttribute("href", `#i-${name}`); s.appendChild(u); return s; }
  async function api(path, opts = {}) {
    const res = await fetch(path, { method: opts.method || "GET", headers: { "Content-Type": "application/json" }, body: opts.body ? JSON.stringify(opts.body) : undefined, credentials: "same-origin" });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error((typeof data.detail === "string" && data.detail) || `Request failed (${res.status})`);
    return data;
  }
  const toast = (t) => { if (UI && UI.toast) UI.toast(t); };

  // ---------------------------------------------------------------- build --
  function build() {
    if (state.built) return;
    const host = $("#page-chat"); if (!host) return;
    const pop = el("aside", "memory hidden"); pop.id = "memory-pop"; pop.setAttribute("role", "region"); pop.setAttribute("aria-label", "What the agent remembers");
    const head = el("header", "flow-head");
    head.appendChild(el("h3", null, "Memory"));
    const meta = el("span", "flow-meta"); head.appendChild(meta);
    const refresh = el("button", "icon-btn small"); refresh.type = "button"; refresh.title = "Refresh"; refresh.setAttribute("aria-label", "Refresh"); refresh.appendChild(icon("refresh-cw"));
    refresh.addEventListener("click", () => load(true)); head.appendChild(refresh);
    const close = el("button", "icon-btn"); close.type = "button"; close.setAttribute("aria-label", "Close"); close.title = "Close (Esc)"; close.appendChild(icon("x")); close.addEventListener("click", () => setOpen(false)); head.appendChild(close);
    pop.appendChild(head);
    const body = el("div", "memory-body"); pop.appendChild(body);
    host.appendChild(pop);
    els.pop = pop; els.body = body; els.meta = meta;
    state.built = true;
  }

  function section(title, hint) {
    const s = el("section", "mem-sec");
    const h = el("h4", null, title); s.appendChild(h);
    if (hint) s.appendChild(el("p", "mem-hint", hint));
    return s;
  }
  function row(label, value, onX, xTitle) {
    const r = el("div", "mem-row");
    const k = el("span", "mem-k", label); r.appendChild(k);
    const v = el("span", "mem-v"); if (typeof value === "string") v.textContent = value; else if (value) v.appendChild(value); r.appendChild(v);
    if (onX) { const b = el("button", "icon-btn tiny"); b.type = "button"; b.title = xTitle || "Forget"; b.setAttribute("aria-label", xTitle || "Forget"); b.appendChild(icon("x", "sm")); b.addEventListener("click", onX); r.appendChild(b); }
    return r;
  }
  function tag(text, kind) { const t = el("span", "mem-tag" + (kind ? " " + kind : ""), text); return t; }

  // --------------------------------------------------------------- render --
  function render() {
    const d = state.data, body = els.body; body.innerHTML = "";
    if (!state.convId) { body.appendChild(el("p", "mem-empty", "Open or start a conversation to see what the agent remembers for it.")); els.meta.textContent = ""; return; }
    if (!d) { body.appendChild(el("p", "mem-empty", state.loading ? "Loading…" : "Nothing loaded yet.")); return; }
    if (d.enabled === false) body.appendChild(el("p", "mem-hint", "Memory is switched off in settings.yaml (memory_enabled: false); nothing new is remembered."));
    // v7.4: the Memory switch for this chat (the same control as the chat bar's run options)
    if (d.modes && d.enabled !== false) {
      const sec = el("section", "mem-sec mem-modes");
      const lead = el("div", "mem-lead"); lead.appendChild(icon("sliders-horizontal", "sm")); lead.appendChild(el("span", null, "Memory for this chat")); sec.appendChild(lead);
      const seg = el("div", "seg mode-seg"); seg.setAttribute("role", "radiogroup"); seg.setAttribute("aria-label", "Memory mode");
      const cur = d.modes.memory;
      [["off", "Off"], ["use", "Use"], ["learn", "Learn"]].forEach(([v, l]) => { const b = el("button", null, l); b.type = "button"; b.setAttribute("role", "radio"); b.setAttribute("aria-checked", String(cur === v)); b.addEventListener("click", async () => { if (cur === v) return; try { await api(`/api/conversations/${state.convId}/modes`, { method: "PUT", body: { memory: v } }); toast(`Memory: ${l} for this chat`); load(true); if (window.DAA_APP && window.DAA_APP.modesChanged) window.DAA_APP.modesChanged(); } catch (err) { toast(err.message); } }); seg.appendChild(b); });
      sec.appendChild(seg);
      const why = { off: "Off: nothing below reaches the agent and nothing new is written while it stays off.", use: "Use: what is below is applied; this chat keeps its own state (decisions here, checkpoint, summary) but nothing reaches your other chats or your usual. Which tables answered is still learned for the database.", learn: "Learn: applied and learned." }[cur] || "";
      const src = d.modes.sources && d.modes.sources.memory; const srcWord = { question: "this question", conversation: "this chat", user: "your default", learned: "learned from your picks", admin: "the office default", master: "settings.yaml" }[src] || "";
      sec.appendChild(el("p", "mem-hint", why + (srcWord ? ` (${srcWord})` : "")));
      body.appendChild(sec);
    }
    const counts = [];
    if (d.decisions && d.decisions.length) counts.push(`${d.decisions.length} decision${d.decisions.length === 1 ? "" : "s"}`);
    const defs = (d.defaults || []).filter(x => x.default); if (defs.length) counts.push(`${defs.length} usual`);
    if (d.rollovers) counts.push(`${d.rollovers} session rollover${d.rollovers === 1 ? "" : "s"}`);
    els.meta.textContent = counts.join(" · ");

    // resume
    const cp = d.checkpoint;
    const s1 = section("Where it stopped", cp ? "The next message picks this up: type “continue”, or “continue but use UAT”, or “also add …”." : "Nothing to resume: the last run finished every ask.");
    if (cp) {
      const lead = el("p", "mem-lead");
      lead.appendChild(icon("history", "sm"));
      lead.appendChild(document.createTextNode(` ${cp.stopped_by ? "Stopped: " + cp.stopped_by : "Left work undone"} after ${cp.elapsed_sec || 0} s${cp.last_tool ? " · last tool " + cp.last_tool : ""}`));
      s1.appendChild(lead);
      const ul = el("ul", "mem-asks");
      (cp.asks || []).forEach(a => {
        const li = el("li", "mem-ask " + a.status);
        li.appendChild(tag({ done: "done", partial: "partial", not_started: "not started" }[a.status] || a.status, a.status));
        li.appendChild(el("span", "mem-ask-text", `${a.n}. ${a.text || a.kind}`));
        ul.appendChild(li);
      });
      s1.appendChild(ul);
    }
    body.appendChild(s1);

    // decisions
    const s2 = section("Decisions in force", "Settled by your answers, by “remember …”, or by a correction. The agent applies them and never asks again; ✕ forgets one.");
    if (!d.decisions || !d.decisions.length) s2.appendChild(el("p", "mem-empty", "None yet."));
    (d.decisions || []).forEach(x => {
      const v = el("span"); v.textContent = x.v; if (x.stale) { v.appendChild(document.createTextNode(" ")); v.appendChild(tag("stale: " + x.stale, "stale")); }
      v.appendChild(document.createTextNode(" ")); v.appendChild(tag(x.scope === "conversation" ? "this chat" : x.scope === "user" ? "all your chats" : "this database", "scope"));
      s2.appendChild(row(x.k, v, async () => { try { await api(`/api/conversations/${state.convId}/memory/decisions/${x.decision_id}`, { method: "DELETE" });
        // v7.5: forgetting is undoable -- the row is only deactivated
        UI.toast("Forgotten", "circle-check", 6000, { label: "Undo", run: async () => { await api(`/api/conversations/${state.convId}/memory/decisions/${x.decision_id}/restore`, { method: "POST" }); toast("Restored"); load(true); } });
        load(true); } catch (e) { toast(e.message); } }, "Forget this decision"));
    });
    body.appendChild(s2);

    // your usual
    const s3 = section("Your usual", "Learned from your own requests: a default after 3 uses in 2 conversations. The agent applies it unless you say otherwise and labels it “(your usual)”. ✕ mutes one.");
    const all = d.defaults || [];
    if (!all.length) s3.appendChild(el("p", "mem-empty", "Nothing learned yet."));
    all.filter(x => x.default || x.muted).forEach(x => {
      const words = { format: "also produce", style: "visual style", colour: "colour", questions: "question policy", sort: "sort", window: "time window", files: "files" };
      const v = el("span"); v.textContent = `${x.k.replace(/_/g, " ")} · ${x.uses}× in ${x.conversations} chat${x.conversations === 1 ? "" : "s"}`;
      if (x.muted) { v.appendChild(document.createTextNode(" ")); v.appendChild(tag("muted", "stale")); }
      s3.appendChild(row(words[x.kind] || x.kind, v, async () => { try { await api(`/api/me/memory/${encodeURIComponent(x.kind)}/${encodeURIComponent(x.k)}${x.muted ? "?restore=true" : ""}`, { method: "DELETE" }); toast(x.muted ? "Restored" : "Muted"); load(true); } catch (e) { toast(e.message); } }, x.muted ? "Use it again" : "Stop assuming this"));
    });
    const learning = all.filter(x => !x.default && !x.muted);
    if (learning.length) s3.appendChild(el("p", "mem-hint", "Still counting: " + learning.slice(0, 6).map(x => `${x.k.replace(/_/g, " ")} (${x.uses}× in ${x.conversations})`).join(", ") + (learning.length > 6 ? ` +${learning.length - 6}` : "")));
    body.appendChild(s3);

    // datasets
    const st = d.settings || {};
    const s4 = section("Datasets", `Each dataset’s SQL is kept as a recipe: an expired one is re-extracted when asked for. Rows live ${st.dataset_ttl_hours || 24} h; pin keeps them ${st.pin_days || 7} days.`);
    if (!d.datasets || !d.datasets.length) s4.appendChild(el("p", "mem-empty", "No datasets in this conversation."));
    (d.datasets || []).forEach(x => {
      const r = el("div", "mem-row");
      r.appendChild(el("span", "mem-k mono", x.name));
      const v = el("span", "mem-v"); v.textContent = x.expired ? "rows expired · recipe kept" : (x.rows != null ? `${Number(x.rows).toLocaleString()} rows` : "");
      if (x.pinned) { v.appendChild(document.createTextNode(" ")); v.appendChild(tag("pinned", "pin")); }
      r.appendChild(v);
      if (x.has_recipe) {
        const b = el("button", "icon-btn tiny" + (x.pinned ? " on" : "")); b.type = "button"; b.title = x.pinned ? "Unpin" : `Pin for ${st.pin_days || 7} days`; b.setAttribute("aria-label", b.title); b.appendChild(icon(x.pinned ? "pin-off" : "pin", "sm"));
        b.addEventListener("click", async () => { try { await api(`/api/conversations/${state.convId}/memory/datasets/${encodeURIComponent(x.name)}/pin${x.pinned ? "?unpin=true" : ""}`, { method: "POST" }); toast(x.pinned ? "Unpinned" : "Pinned"); load(true); } catch (e) { toast(e.message); } });
        r.appendChild(b);
      }
      s4.appendChild(r);
    });
    body.appendChild(s4);

    // corrected tables
    if (d.avoided && d.avoided.length) {
      const s5 = section("Corrected tables", "You said these were the wrong tables on this database; the discovery engine ranks them down and says why. ✕ restores one.");
      d.avoided.forEach(x => s5.appendChild(row(x.table, `${x.reason} · ${x.times}×`, async () => { try { await api(`/api/conversations/${state.convId}/memory/avoid/${encodeURIComponent(x.table)}`, { method: "DELETE" }); toast("Restored"); load(true); } catch (e) { toast(e.message); } }, "Rank it normally again")));
      body.appendChild(s5);
    }

    // summary
    const sm = d.summary;
    const s6 = section("Conversation summary", `Built from what is stored, never invented. After ${st.rollover_messages || 40} messages (or a large transcript) a fresh agent session starts from it instead of re-reading everything${d.rollovers ? ` — ${d.rollovers} time${d.rollovers === 1 ? "" : "s"} so far` : ""}.`);
    if (!sm) s6.appendChild(el("p", "mem-empty", "Written after the first answer."));
    else {
      const dl = el("dl", "mem-dl");
      const add = (k, v) => { if (!v) return; dl.appendChild(el("dt", null, k)); dl.appendChild(el("dd", null, v)); };
      add("Tables", (sm.objects && sm.objects.tables || []).join(", "));
      add("Date columns", (sm.objects && sm.objects.date_columns || []).join(", "));
      add("Work", (sm.task_types || []).join(", "));
      Object.entries(sm.artifacts || {}).forEach(([k, v]) => add(k.charAt(0).toUpperCase() + k.slice(1) + "s", v.join(", ")));
      add("Open", (sm.open || []).join(" · "));
      add("Last question", sm.last && sm.last.question);
      s6.appendChild(dl);
    }
    body.appendChild(s6);

    // forget all
    const foot = el("div", "mem-foot");
    const fb = el("button", "btn small danger", "Forget this conversation’s memory"); fb.type = "button";
    fb.addEventListener("click", async () => {
      const ok = UI && UI.confirm ? await UI.confirm({ title: "Forget This Conversation’s Memory?", message: "Its decisions, the stopped-run checkpoint and the summary are cleared. Messages, files and datasets stay. Your usual defaults are not affected.", ok: "Forget", destructive: true }) : window.confirm("Forget?");
      if (!ok) return;
      try { await api(`/api/conversations/${state.convId}/memory`, { method: "DELETE" }); toast("Forgotten"); load(true); } catch (e) { toast(e.message); }
    });
    foot.appendChild(fb); body.appendChild(foot);
  }

  // ------------------------------------------------------------------ load --
  async function load(force) {
    if (!state.convId || (!force && !state.dirty && state.data)) { render(); return; }
    state.loading = true; render();
    try { state.data = await api(`/api/conversations/${state.convId}/memory`); state.dirty = false; }
    catch (e) { state.data = null; els.body.innerHTML = ""; els.body.appendChild(el("p", "mem-empty", e.message)); state.loading = false; return; }
    state.loading = false; render();
  }

  function setOpen(on) {
    build(); if (!state.built) return;
    state.open = on;
    els.pop.classList.toggle("hidden", !on);
    const b = $("#btn-memory"); if (b) { b.classList.toggle("on", on); b.setAttribute("aria-expanded", String(on)); }
    if (on) { load(false); if (!window.matchMedia("(prefers-reduced-motion: reduce)").matches) { els.pop.classList.remove("in"); void els.pop.offsetWidth; els.pop.classList.add("in"); } }
  }
  M.open = () => setOpen(true); M.close = () => setOpen(false); M.toggle = () => setOpen(!state.open); M.isOpen = () => state.open;
  M.refresh = () => { state.dirty = true; if (state.open) load(true); };
  M.setConversation = (id) => { if (id !== state.convId) { state.convId = id || null; state.data = null; state.dirty = true; if (state.open) load(true); } };
  // the brief event tells whether this message resumes a stopped run / applies decisions: a small badge on the button
  M.onBrief = (mem) => { const b = $("#btn-memory"); if (!b) return; const n = ((mem && mem.decisions) || 0) + ((mem && mem.defaults) || 0) + (mem && mem.resuming ? 1 : 0); b.classList.toggle("has", n > 0); b.title = mem && mem.resuming ? "Memory: resuming the stopped run" : "What the agent remembers for this conversation (Alt+M)"; };

  function init() {
    const b = $("#btn-memory"); if (!b) return;
    b.addEventListener("click", M.toggle);
    document.addEventListener("keydown", (e) => {
      if (e.altKey && !e.ctrlKey && !e.metaKey && (e.key === "m" || e.key === "M")) { const app = $("#view-app"); if (app && !app.classList.contains("hidden")) { e.preventDefault(); M.toggle(); } }
      else if (e.key === "Escape" && state.open && !$(".alert-scrim")) setOpen(false);
    });
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init); else init();
  window.DAA_MEMORY = M;
})();
