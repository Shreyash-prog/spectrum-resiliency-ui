/* Spectrum Data Analysis Agent — front end. Plain JS, no build step. Apache ECharts and Mermaid are vendored in static/vendor;
   static/echarts-spec.js turns a chart spec into an ECharts option (shared with the server-side renderers). */
(() => {
  "use strict";

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
  const el = (tag, cls, text) => { const n = document.createElement(tag); if (cls) n.className = cls; if (text !== undefined) n.textContent = text; return n; };
  const REDUCED = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  // UI foundation (static/ui.js): dialogs, progress, activity, theme. Falls back to the browser dialogs if it did not load.
  const FLOW = window.DAA_FLOW || { start() {}, event() {}, end() {}, reset() {} };
  const MEMORY = window.DAA_MEMORY || { setConversation() {}, refresh() {}, onBrief() {} };
  const SKILLS = window.DAA_SKILLS || { loadPage() {}, setTarget() {}, onEvent() {}, saveFromMessage() {}, proposalsFor() {}, openRun() {} };
  const PRESENT = window.DAA_PRESENT || { applyChartLayout() {}, onResize() {}, carousel() {}, fitTable() {}, observe() {} };
  const UI = window.DAA_UI || { alert: (t, m) => Promise.resolve(window.alert(m ? `${t}\n\n${m}` : t)), error: (e) => Promise.resolve(window.alert(e && e.message || String(e))),
    confirm: (o) => Promise.resolve(window.confirm(o.message ? `${o.title}\n\n${o.message}` : o.title)), prompt: (o) => Promise.resolve(window.prompt(o.title)),
    progress: { start() {}, plan() {}, stop() {} }, activity: { watch: () => () => {} }, theme: { onChange() {}, current: () => "light" }, setLabel: (el, t) => { if (el) el.textContent = t; }, minutesFromPlan: () => 0, toast() {} };

  const state = {
    user: null, targets: [], env: null, db: null,
    conversations: [], convCount: 0, convLimit: 500,
    current: null,                 // {conversation_id, env_code, db_code, title}
    lastTargetInThread: null,      // "ENV/DB" of the last message shown, for switch markers
    busy: false,
    pendingDocs: [],               // [{doc_id, file_name, size_bytes, extract_status}] uploaded, not yet sent
    pendingContext: [],            // [{conversation_id, title}]
    admin: { users: [] },
    lastPage: null,
  };

  // ------------------------------------------------------------------ api --
  async function api(path, opts = {}) {
    const res = await fetch(path, {
      method: opts.method || "GET",
      headers: opts.form ? undefined : { "Content-Type": "application/json" },
      body: opts.form ? opts.form : (opts.body ? JSON.stringify(opts.body) : undefined),
      credentials: "same-origin",
    });
    if (res.status === 401) { showAuth(); throw new Error("Your session has ended. Sign in again."); }
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(detailText(data.detail) || `Request failed (${res.status})`);
    return data;
  }

  // FastAPI error details: a string, or a list of {loc, msg} validation items -> one readable sentence
  function detailText(d) {
    if (!d) return "";
    if (typeof d === "string") return d;
    if (Array.isArray(d)) return d.map(x => x && typeof x === "object" ? `${(x.loc || []).filter(l => l !== "body").join(".")}${x.loc ? ": " : ""}${x.msg || JSON.stringify(x)}` : String(x)).join("; ");
    if (typeof d === "object") return d.message || d.msg || d.detail || JSON.stringify(d);
    return String(d);
  }

  // --------------------------------------------------------------- views --
  function showAuth() { $("#view-app").classList.add("hidden"); $("#view-auth").classList.remove("hidden"); }
  function showApp() { $("#view-auth").classList.add("hidden"); $("#view-app").classList.remove("hidden"); }

  // -------------------------------------------------------------- router --
  const PAGES = { "": "chat", "/": "chat", "/admin": "admin", "/password": "password", "/help": "help", "/reports": "reports", "/skills": "skills", "/stacks": "stacks" };
  function route() {
    if (!state.user) return;
    const hash = location.hash.replace(/^#/, "");
    const parts = hash.split("/");                                     // "/skills/12" -> ["", "skills", "12"]
    const base = (hash.startsWith("/help") || hash.startsWith("/skills") || hash.startsWith("/stacks")) ? "/" + parts[1] : hash;
    let page = PAGES[base] || "chat";
    if (page === "admin" && !state.user.is_admin) page = "chat";
    // v7.8 continuity: leaving the chat remembers where it was scrolled and which database its picker showed; the
    // other pages share the sidebar picker (to browse another database's skills) without touching the open chat
    const wasChat = state.lastPage === "chat" || state.lastPage === undefined;
    if (wasChat && page !== "chat") {
      const box = $("#messages");
      state.chatScroll = { top: box.scrollTop, atBottom: box.scrollHeight - box.scrollTop - box.clientHeight < 40 };
      state.chatTarget = { env: state.env, db: state.db };
    }
    $$(".page").forEach(p => p.classList.toggle("hidden", p.id !== `page-${page}`));
    if (page === "chat" && !wasChat) {
      if (state.chatTarget && (state.chatTarget.env !== state.env || state.chatTarget.db !== state.db)) { state.env = state.chatTarget.env; state.db = state.chatTarget.db; renderPickers(); }
      const box = $("#messages"), sc = state.chatScroll;
      // a hidden scroll container forgets its position: put it back (or follow the live answer when it was at the end)
      requestAnimationFrame(() => { box.scrollTop = (!sc || sc.atBottom || state.busy) ? box.scrollHeight : sc.top; resizeChartsSoon(); });
    }
    $("#view-app").dataset.page = page;
    $$(".rail-link").forEach(a => a.classList.toggle("active", a.getAttribute("href") === `#${base}`));
    if (page === "admin") loadAdmin();
    if (page === "reports") loadReports();
    if (page === "skills" || page === "stacks") {
      SKILLS.setTarget(state.env, state.db);
      const chip = $(`#${page}-target`); if (chip) { chip.textContent = state.env && state.db ? `${state.env} · ${state.db}` : ""; chip.dataset.env = state.env || ""; }
      SKILLS.loadPage(page === "stacks" ? "stack" : "skill", parts[2] ? Number(parts[2]) : null);
    }
    if (page !== "chat" && page !== "reports") closeViewer();
    if (page !== state.lastPage) closeViewer();
    state.lastPage = page;
    if (page === "help") {
      const anchor = hash.split("/")[2];
      if (anchor) { const t = $(`#help-${anchor}`); if (t) t.scrollIntoView({ block: "start" }); }
    }
    if (page === "chat") $("#question").focus();
  }
  window.addEventListener("hashchange", route);
  // what the skills module needs from the app: run a skill as a question, ask a text, open a conversation, admin flag
  window.DAA_APP = {
    isAdmin: () => !!(state.user && state.user.is_admin),
    openConversation: (id) => { location.hash = "#/"; openConversation(id).catch(() => {}); },
    modesChanged: () => { MODES.pending = {}; loadModes(true); },
    askText: async (text) => { location.hash = "#/"; if (!state.current) { const c = await newConversation(); if (!c) return; } await ask(text); },
    target: () => ({ env: state.env, db: state.db }),
    setTarget: (env, db) => { if (!state.targets.some(t => t.env === env && t.databases.some(d => d.db === db))) return false; state.env = env; state.db = db; renderPickers(); return true; },
    // v7.7: a skill or stack run ALWAYS starts a new chat on the database selected in the sidebar (the run dialog has
    // already checked that the skill may run there). A run in progress elsewhere keeps going on the server.
    runSkill: async (sk, params) => {
      if (!state.user.claude.connected) { openSettings(); return; }
      if (state.pendingDocs.some(d => d.uploading)) { UI.alert("Upload in Progress", "Wait for the upload to finish, then run the skill."); return; }
      if (state.busy) {
        const ok = await UI.confirm({ title: "Start a New Chat?", message: "A question is still running in the current chat. The skill starts in a new chat; the running question continues on the server and you can come back to it from the sidebar.", ok: "Start New Chat" });
        if (!ok) return;
        detachRun();
      }
      const c = await newConversation(); if (!c) return;
      if (Object.keys(MODES.pending).length) { try { await setModes(MODES.pending); } catch (_) { /* modes stay as they were */ } }
      const text = `/${sk.slug}` + Object.entries(params || {}).map(([k, v]) => ` ${k}=${/\s/.test(String(v)) ? JSON.stringify(String(v)) : v}`).join("");
      await ask(text, { skill: { skill_id: sk.skill_id, params, name: sk.name, kind: sk.kind } });
    },
  };

  // ---------------------------------------------------------------- auth --
  $("#link-register").addEventListener("click", (e) => { e.preventDefault(); $("#form-login").classList.add("hidden"); $("#form-register").classList.remove("hidden"); $("#form-register input").focus(); });
  $("#link-login").addEventListener("click", (e) => { e.preventDefault(); $("#form-register").classList.add("hidden"); $("#form-login").classList.remove("hidden"); $("#form-login input").focus(); });

  $("#form-login").addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = e.target, btn = $("button[type=submit]", f);
    $("#login-error").textContent = ""; btn.disabled = true;
    try {
      await api("/api/auth/login", { method: "POST", body: { email: f.email.value.trim(), password: f.password.value } });
      f.reset(); await boot();
    } catch (err) { $("#login-error").textContent = err.message; }
    finally { btn.disabled = false; }
  });

  $("#form-register").addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = e.target;
    $("#register-error").textContent = ""; $("#register-ok").textContent = "";
    try {
      const data = await api("/api/auth/register", { method: "POST", body: { email: f.email.value.trim(), password: f.password.value, display_name: f.display_name.value.trim() } });
      $("#register-ok").textContent = data.message || "Request sent. An administrator will approve it.";
      f.reset();
    } catch (err) { $("#register-error").textContent = err.message; }
  });

  $("#btn-logout").addEventListener("click", async () => {
    try { await api("/api/auth/logout", { method: "POST" }); } catch (_) { /* already signed out */ }
    state.user = null; state.current = null; state.conversations = []; state.pendingDocs = []; state.pendingContext = [];
    $("#messages").innerHTML = ""; location.hash = "";
    showAuth();
  });

  // ---------------------------------------------------------------- boot --
  async function boot() {
    try { state.user = await api("/api/me"); } catch (_) { showAuth(); return; }
    showApp();
    $("#user-name").textContent = state.user.display_name;
    $("#avatar").textContent = initials(state.user.display_name);
    $("#nav-admin").classList.toggle("hidden", !state.user.is_admin);
    $("#admin-badge").textContent = state.user.pending_signups ? String(state.user.pending_signups) : "";
    const lim = state.user.limits || {};
    $$("[data-limit]").forEach(n => { if (lim[n.dataset.limit] !== undefined) n.textContent = lim[n.dataset.limit]; });
    renderClaudeStatus();
    state.targets = await api("/api/targets");
    state.env = state.env || (state.targets[0] && state.targets[0].env);
    const first = state.targets.find(t => t.env === state.env);
    state.db = (first && first.databases.find(d => d.db === state.db)) ? state.db : (first && first.databases[0] && first.databases[0].db);
    renderPickers();
    await loadConversations();
    renderEmpty();
    try { if (localStorage.getItem("daa.rail") === "collapsed") setRail(false); } catch (_) { /* storage unavailable */ }
    route();
    // a question still running from before the reload (or from another device): open it and attach
    const running = state.running ? [...state.running] : [];
    if (running.length && (location.hash === "" || location.hash === "#/" || location.hash === "#")) {
      const latest = state.conversations.find(c => running.includes(c.conversation_id)) || { conversation_id: running[0] };
      openConversation(latest.conversation_id).catch(() => {});
    }
    if (!state.user.claude.connected) openSettings();
  }

  function initials(name) { return String(name || "?").split(/\s+/).filter(Boolean).slice(0, 2).map(w => w[0].toUpperCase()).join("") || "?"; }

  // ---------------------------------------------------------------- rail --
  function setRail(open) {
    setTimeout(() => { if (typeof resizeChartsSoon === "function") resizeChartsSoon(); }, 0);
    $("#view-app").classList.toggle("rail-collapsed", !open);
    $("#btn-rail-open").classList.toggle("hidden", open);
    try { localStorage.setItem("daa.rail", open ? "open" : "collapsed"); } catch (_) { /* ignore */ }
  }
  $("#btn-rail").addEventListener("click", () => setRail(false));
  $("#btn-rail-open").addEventListener("click", () => setRail(true));

  // ------------------------------------------------------------- pickers --
  function renderPickers() {
    const envSeg = $("#env-seg"), dbSeg = $("#db-seg");
    envSeg.innerHTML = ""; dbSeg.innerHTML = "";
    for (const t of state.targets) {
      const b = el("button", null, t.env); b.type = "button"; b.setAttribute("role", "radio"); b.dataset.env = t.env;
      b.setAttribute("aria-checked", String(t.env === state.env));
      b.addEventListener("click", () => { state.env = t.env; const d = t.databases.find(x => x.db === state.db); state.db = d ? d.db : (t.databases[0] && t.databases[0].db); renderPickers(); bumpChip(); pickerChanged(); });
      envSeg.appendChild(b);
    }
    const cur = state.targets.find(t => t.env === state.env);
    for (const d of (cur ? cur.databases : [])) {
      const b = el("button", null, d.db); b.type = "button"; b.setAttribute("role", "radio"); b.dataset.db = d.db;
      b.setAttribute("aria-checked", String(d.db === state.db));
      b.addEventListener("click", () => { state.db = d.db; renderPickers(); bumpChip(); pickerChanged(); });
      dbSeg.appendChild(b);
    }
    const d = currentTargetInfo();
    $("#target-note").textContent = d ? `${d.display_name} — schema ${d.allowed_schemas.join(", ")}, up to ${d.row_cap.toLocaleString()} rows per query` : "";
    renderHeader();
    if (!state.current) renderWelcome();
  }
  function pickerChanged() {
    // on the chat page the picker is the chat's next target (kept when coming back from another page); on the
    // Skills / Stacks pages it selects which database's library to show
    if (state.lastPage === "chat" || !state.lastPage) state.chatTarget = { env: state.env, db: state.db };
    else if (state.lastPage === "skills" || state.lastPage === "stacks") route();
  }
  function bumpChip() { const c = $("#conv-target"); c.classList.remove("bump"); void c.offsetWidth; c.classList.add("bump"); }
  function currentTargetInfo(env = state.env, db = state.db) { const t = state.targets.find(x => x.env === env); return t && t.databases.find(x => x.db === db); }

  // ------------------------------------------------------- claude status --
  function renderClaudeStatus() {
    const c = state.user.claude, elS = $("#claude-status"), banner = $("#token-banner");
    if (!c.connected) { elS.textContent = "Claude not connected"; elS.className = "who-claude off"; banner.classList.remove("hidden"); }
    else if (c.needs_renewal) { elS.textContent = `Claude token expires in ${c.days_left} days`; elS.className = "who-claude warn"; banner.classList.add("hidden"); }
    else { elS.textContent = "Claude connected"; elS.className = "who-claude ok"; banner.classList.add("hidden"); }
  }

  // ------------------------------------------------------------ settings --
  function openSettings() {
    renderTokenState();
    $("#token-input").value = ""; $("#token-error").textContent = ""; $("#token-ok").textContent = "";
    $("#panel-settings").classList.remove("hidden"); $("#settings-scrim").classList.remove("hidden");
    $("#token-input").focus();
  }
  function closeSettings() { $("#panel-settings").classList.add("hidden"); $("#settings-scrim").classList.add("hidden"); }
  $("#btn-settings").addEventListener("click", openSettings);
  $("#btn-banner-settings").addEventListener("click", openSettings);
  $("#btn-close-settings").addEventListener("click", closeSettings);
  $("#settings-scrim").addEventListener("click", closeSettings);
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeSettings(); });

  function renderTokenState() {
    const c = state.user.claude, box = $("#token-state"), removeBtn = $("#btn-token-remove");
    if (!c.connected) {
      box.className = "token-state"; box.textContent = "No token on file yet. Paste one below to connect your seat.";
      removeBtn.classList.add("hidden"); $("#token-help").open = true;
    } else {
      box.className = "token-state " + (c.needs_renewal ? "warn" : "ok");
      box.textContent = (c.needs_renewal ? "Renew soon. " : "Connected. ") + `Added ${day(c.added_at)}, expires ${day(c.expires_at)} (${c.days_left} days left)` + (c.last_ok_at ? `, last used ${c.last_ok_at.slice(0, 16)}` : "") + ".";
      removeBtn.classList.remove("hidden"); $("#token-help").open = false;
    }
  }
  const day = (s) => (s ? String(s).slice(0, 10) : "");

  $("#form-token").addEventListener("submit", async (e) => {
    e.preventDefault();
    const input = $("#token-input"), btn = $("#btn-token-save");
    $("#token-error").textContent = ""; $("#token-ok").textContent = "";
    const token = input.value.trim();
    if (!token) { $("#token-error").textContent = "Paste the token first."; return; }
    btn.disabled = true; btn.textContent = "Checking with Claude…";
    try {
      const data = await api("/api/me/claude-token", { method: "PUT", body: { token } });
      state.user.claude = data.claude; input.value = "";
      $("#token-ok").textContent = "Token verified and saved. You can ask questions now.";
      renderTokenState(); renderClaudeStatus();
    } catch (err) { $("#token-error").textContent = err.message; }
    finally { btn.disabled = false; btn.textContent = "Save and Verify"; }
  });

  $("#btn-token-remove").addEventListener("click", async () => {
    if (!await UI.confirm({ title: "Remove Your Claude Token?", message: "Questions cannot run until you paste a new token from claude setup-token.", ok: "Remove Token", destructive: true })) return;
    await api("/api/me/claude-token", { method: "DELETE" });
    state.user = await api("/api/me"); renderTokenState(); renderClaudeStatus();
  });

  // ------------------------------------------------------------ password --
  $("#form-password").addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = e.target;
    $("#password-error").textContent = ""; $("#password-ok").textContent = "";
    if (f.new_password.value !== f.again.value) { $("#password-error").textContent = "The two new passwords don't match."; return; }
    try {
      await api("/api/auth/change-password", { method: "POST", body: { current_password: f.current_password.value, new_password: f.new_password.value } });
      $("#password-ok").textContent = "Password changed. Your other sessions were signed out.";
      f.reset();
    } catch (err) { $("#password-error").textContent = err.message; }
  });

  // ------------------------------------------------------- conversations --
  async function loadConversations() {
    const data = await api("/api/conversations");
    state.conversations = data.conversations || data; state.convCount = data.count ?? state.conversations.length; state.convLimit = data.limit || state.convLimit;
    try { const r = await api("/api/runs"); state.running = new Set((r.running || []).map(x => x.conversation_id)); } catch (_) { state.running = state.running || new Set(); }
    renderConversationList(); renderMeter();
  }

  function renderMeter() {
    const m = $("#history-meter"), pct = Math.min(100, Math.round(100 * state.convCount / state.convLimit));
    m.className = "history-meter" + (pct >= 100 ? " full" : pct >= 80 ? " warn" : "");
    m.innerHTML = "";
    m.appendChild(el("span", null, `${state.convCount} / ${state.convLimit}`));
    const bar = el("div", "bar"); const fill = el("i"); fill.style.width = pct + "%"; bar.appendChild(fill); m.appendChild(bar);
    if (state.convCount > 0) {
      const b = el("button", null, "Clear All"); b.type = "button";
      b.addEventListener("click", async () => {
        if (!await UI.confirm({ title: `Delete All ${state.convCount} Conversations?`, message: "Their documents, generated files, dashboards and reports are deleted with them. This cannot be undone.", ok: "Delete All", destructive: true })) return;
        await api("/api/conversations/clear", { method: "POST" });
        state.current = null; await loadConversations(); renderEmpty();
      });
      m.appendChild(b);
    }
  }

  function renderConversationList() {
    const nav = $("#conv-list"); nav.innerHTML = "";
    if (!state.conversations.length) { nav.appendChild(el("p", "history-empty", "Your conversations will appear here.")); return; }
    const groups = new Map();
    for (const c of state.conversations) { const key = `${c.env_code} / ${c.db_code}`; if (!groups.has(key)) groups.set(key, []); groups.get(key).push(c); }
    for (const [key, items] of groups) {
      const g = el("div", "history-group"); g.appendChild(el("h4", null, key));
      for (const c of items) {
        const row = el("div", "conv" + (state.current && state.current.conversation_id === c.conversation_id ? " active" : ""));
        row.setAttribute("role", "button"); row.tabIndex = 0;
        row.appendChild(el("span", "conv-title", c.title || "Untitled conversation"));
        if (state.running && state.running.has(c.conversation_id)) { const live = el("span", "conv-live", ""); live.title = "A question is running here"; row.appendChild(live); }
        const del = el("button", "conv-del", "×"); del.type = "button"; del.title = "Delete conversation"; del.setAttribute("aria-label", "Delete conversation");
        row.appendChild(del);
        row.addEventListener("click", () => { location.hash = "#/"; openConversation(c.conversation_id); });
        row.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); openConversation(c.conversation_id); } });
        del.addEventListener("click", async (e) => {
          e.stopPropagation();
          if (!await UI.confirm({ title: `Delete "${(c.title || "Untitled conversation").slice(0, 60)}"?`, message: "Its documents and generated files are deleted with it. This cannot be undone.", ok: "Delete", destructive: true })) return;
          await api(`/api/conversations/${c.conversation_id}`, { method: "DELETE" });
          if (state.current && state.current.conversation_id === c.conversation_id) { state.current = null; renderEmpty(); }
          await loadConversations();
        });
        g.appendChild(row);
      }
      nav.appendChild(g);
    }
  }

  async function newConversation() {
    if (!state.env || !state.db) { UI.alert("Choose Where to Look First", "Pick an environment and a database in the sidebar, then start the chat."); return null; }
    let c;
    try { c = await api("/api/conversations", { method: "POST", body: { env: state.env, db: state.db } }); }
    catch (err) { UI.error(err, "Couldn't Start the Chat"); return null; }
    state.current = c; state.lastTargetInThread = `${c.env_code}/${c.db_code}`;
    FLOW.reset(); closeModes(); loadModes(true);
    state.pendingDocs = []; state.pendingContext = []; renderExtras();
    await loadConversations(); renderHeader(); renderWelcome();
    location.hash = "#/"; $("#question").focus();
    return c;
  }
  $("#btn-new").addEventListener("click", newConversation);

  async function openConversation(id) {
    // v7.8: the chat that is streaming right now is already on screen -- re-opening it (sidebar row, a skill's run
    // list, the boot auto-open) must not wipe the live answer; just show the chat page
    if (state.busy && state.activeRun && state.current && state.current.conversation_id === id) { location.hash = "#/"; return; }
    const data = await api(`/api/conversations/${id}`);
    // v7.7: leaving a chat that is still streaming detaches the stream (the run goes on on the server; reopening the
    // chat picks it up again) instead of leaving the composer locked on a run the person can no longer see
    if (state.busy && state.activeRun && !(state.current && state.current.conversation_id === id)) detachRun();
    if (!state.busy) FLOW.reset();
    state.current = { conversation_id: data.conversation_id, env_code: data.env_code, db_code: data.db_code, title: data.title };
    state.env = data.env_code; state.db = data.db_code;
    closeModes(); MODES.pending = {}; loadModes(true);
    state.pendingDocs = []; state.pendingContext = []; renderExtras();
    renderPickers(); renderConversationList(); renderHeader();
    const box = $("#messages"); box.innerHTML = "";
    const docsById = new Map((data.documents || []).map(d => [d.doc_id, d]));
    const docsByMessage = new Map();
    for (const d of (data.documents || [])) { if (d.message_id) { if (!docsByMessage.has(d.message_id)) docsByMessage.set(d.message_id, []); docsByMessage.get(d.message_id).push(d); } }
    let pending = [...(data.queries || [])];
    let lastPendingQuestions = null;
    hideClarify();
    state.lastTargetInThread = null;
    const availability = new Map((data.files || []).map(f => [Number(f.file_id), f.available]));   // false = file gone from the server
    const withAvail = f => (f && availability.has(Number(f.file_id)) ? { ...f, available: availability.get(Number(f.file_id)) } : f);
    for (const m of (data.messages || [])) {
      const tgt = m.env_code && m.db_code ? `${m.env_code}/${m.db_code}` : null;
      if (m.role === "user") {
        addSwitchMarker(box, tgt);
        box.appendChild(userTurn(m.text, docsByMessage.get(m.message_id) || [], m.context_refs || []));
      } else if (m.role === "assistant" && (m.text || (m.charts && m.charts.length) || (m.files && m.files.length) || (m.diagrams && m.diagrams.length) || (m.visuals && m.visuals.length) || (m.dashboards && m.dashboards.length))) {
        const node = assistantTurn();
        box.appendChild(node);                       // charts need their container in the document
        $(".answer", node).innerHTML = renderMarkdown(m.text || "");
        (m.charts || []).forEach(spec => addChart(node, spec));
        (m.diagrams || []).forEach(d => addDiagram(node, d));
        (m.visuals || []).forEach(v => addVisual(node, withAvail(v)));
        (m.dashboards || []).forEach(d => addVisual(node, withAvail(d), "dashboard"));
        (m.reports || []).forEach(r => addReportCard(node, r));
        const shownVisuals = new Set((m.visuals || []).map(v => Number(v.file_id)).concat((m.dashboards || []).map(d => Number(d.file_id))));
        (m.files || []).forEach(f => { if (!shownVisuals.has(Number(f.file_id))) addFileCard(node, withAvail(f)); });
        (m.questions || []).forEach(q => { if (q.status === "pending") lastPendingQuestions = q; else lastPendingQuestions = (lastPendingQuestions && lastPendingQuestions.set_id === q.set_id) ? null : lastPendingQuestions; });
        const qs = pending.filter(q => q.executed_at <= m.created_at);
        pending = pending.filter(q => !qs.includes(q));
        qs.forEach((q, i) => addQueryCard(node, { sql: q.sql_text, status: q.status, error: q.error_text, purpose: q.purpose || `Query ${i + 1}`, row_count: q.row_count, truncated: q.truncated === "Y", elapsed_ms: q.elapsed_ms, columns: q.columns || null, rows: q.rows || null }));
        finishAssistant(node, m.message_id, m.cost_usd !== null && m.cost_usd !== undefined ? { cost_usd: m.cost_usd } : null, m.rating);
        if (m.eval) renderCritique(node, m.eval, m.message_id); else if (m.message_id) renderCritique(node, { findings: [] }, m.message_id);
        if (m.eval && m.eval.modes) { const ut = node.previousElementSibling; if (ut && ut.classList.contains("user")) addModeChips(ut, m.eval.modes); }
        if (m.message_id && m === data.messages[data.messages.length - 1]) SKILLS.proposalsFor(m.message_id, node);
      }
    }
    if (!(data.messages || []).length) renderWelcome();
    renderFileStrip(box, data.files, data.messages);
    box.scrollTop = box.scrollHeight;
    void docsById;
    $("#question").focus();
    state.chatTarget = { env: state.env, db: state.db }; state.chatScroll = null;
    if (!state.busy) attachIfRunning(id, data).then(async live => {
      if (!live && clarify.queued && clarify.queued.conversationId === id) { await flushQueuedAnswers(); return; }
      if (!live && lastPendingQuestions && !(clarify.queued && clarify.queued.set_id === lastPendingQuestions.set_id)) showClarify({ ...lastPendingQuestions, live: false }, id);
    }).catch(() => {});
  }

  function addSwitchMarker(box, tgt) {
    if (!tgt) return;
    if (state.lastTargetInThread && state.lastTargetInThread !== tgt) box.appendChild(el("div", "switch-marker", `Switched to ${tgt.replace("/", " · ")}`));
    state.lastTargetInThread = tgt;
  }

  function renderHeader() {
    const chip = $("#conv-target"), env = state.env, db = state.db;
    chip.textContent = env && db ? `${env} · ${db}` : ""; chip.dataset.env = env || "";
    $("#conv-title").textContent = state.current ? (state.current.title || "New Chat") : "Choose where to look, then ask";
    MEMORY.setConversation(state.current ? state.current.conversation_id : null);
    $("#btn-memory").disabled = !state.current;
    const info = currentTargetInfo(env, db);
    $("#guard-note").hidden = env !== "PROD";
    if (info && env === "PROD") UI.setLabel($("#guard-note"), `Production: ${info.row_cap.toLocaleString()}-row cap, everything logged`);
    $("#question").placeholder = env && db ? `Ask about ${env} ${db}…` : "Ask a question about this database…";
  }

  function renderEmpty() { state.current = null; renderHeader(); renderConversationList(); renderWelcome(); FLOW.reset(); }

  function renderWelcome() {
    const info = currentTargetInfo(), schema = info ? info.allowed_schemas[0] : "the schema", box = $("#messages");
    box.innerHTML = "";
    const w = el("div", "welcome");
    w.appendChild(el("h3", null, state.env && state.db ? `What do you want to know about ${state.env} ${state.db}?` : "What do you want to know?"));
    w.appendChild(el("p", null, `The agent reads the ${schema} schema, writes read-only SQL, runs it and shows the query, the rows and any chart with the answer. Attach documents with the paperclip, or start from one of these.`));
    const starters = el("div", "starters");
    const ideas = [
      [`Which tables in ${schema} hold the most rows? Show a bar chart of the top ten.`, "First look, with a chart"],
      [`Describe the columns of the largest table in ${schema}.`, "Schema exploration"],
      ["Which tables were loaded or updated most recently? Export the list as Excel.", "Freshness check, with a file"],
      [`Build a short PDF report on the ${schema} schema: a KPI summary, a treemap of rows by table, an ERD of the three largest tables and the queries you used.`, "A full report with charts and a diagram"],
      ["Give me a row count per table for anything with ACCOUNT in the name.", "Pattern search"],
    ];
    for (const [q, hint] of ideas) {
      const b = el("button", "starter"); b.type = "button";
      b.appendChild(document.createTextNode(q)); b.appendChild(el("small", null, hint));
      b.addEventListener("click", () => { $("#question").value = q; autosize(); $("#form-ask").requestSubmit(); });
      starters.appendChild(b);
    }
    w.appendChild(starters); box.appendChild(w);
  }

  // ------------------------------------------------------- attachments --
  $("#btn-attach").addEventListener("click", () => $("#file-input").click());
  $("#file-input").addEventListener("change", async (e) => { await addFiles(Array.from(e.target.files || [])); e.target.value = ""; });
  const composerBox = $(".composer-box");
  ["dragenter", "dragover"].forEach(ev => composerBox.addEventListener(ev, (e) => { e.preventDefault(); composerBox.classList.add("drag"); }));
  ["dragleave", "drop"].forEach(ev => composerBox.addEventListener(ev, (e) => { e.preventDefault(); composerBox.classList.remove("drag"); }));
  composerBox.addEventListener("drop", async (e) => { await addFiles(Array.from(e.dataTransfer.files || [])); });

  async function addFiles(files) {
    if (!files.length) return;
    const lim = state.user.limits || {};
    const maxPer = lim.max_docs_per_message || 10, maxMb = lim.upload_max_mb || 20;
    if (state.pendingDocs.length + files.length > maxPer) { UI.alert("Too Many Documents", `Attach at most ${maxPer} documents per message.`); return; }
    const tooBig = files.find(f => f.size > maxMb * 1024 * 1024);
    if (tooBig) { UI.alert("File Too Large", `${tooBig.name} is larger than ${maxMb} MB.`); return; }
    if (!state.current) { const c = await newConversation(); if (!c) return; }
    const placeholder = files.map(f => ({ doc_id: null, file_name: f.name, size_bytes: f.size, uploading: true }));
    state.pendingDocs.push(...placeholder); renderExtras();
    const form = new FormData();
    files.forEach(f => form.append("files", f, f.name));
    try {
      const data = await api(`/api/conversations/${state.current.conversation_id}/documents`, { method: "POST", form });
      state.pendingDocs = state.pendingDocs.filter(d => !d.uploading).concat(data.documents);
      if (data.warnings && data.warnings.length) UI.alert(data.warnings.some(w => /INCOMPLETE ARCHIVE/.test(w)) ? "The Archive Is Incomplete" : "About the Attachment", data.warnings.join("\n\n"));
    } catch (err) {
      state.pendingDocs = state.pendingDocs.filter(d => !d.uploading);
      UI.error(err, "Couldn't Upload");
    }
    renderExtras();
  }

  function renderExtras() {
    const box = $("#composer-extras"); box.innerHTML = "";
    for (const d of state.pendingDocs) {
      const p = el("span", "pill" + (d.uploading ? " uploading" : ""));
      const name = d.from_archive ? `${String(d.file_name).replace(/__/g, "/")} (from ${d.from_archive})` : d.file_name;
      const note = d.extract_status === "IMAGE" ? " — image" : (d.extract_status && d.extract_status !== "READY" ? " — not readable as text" : "");
      p.appendChild(el("span", null, (d.uploading ? "Uploading " : "") + name + (d.size_bytes ? ` (${fmtBytes(d.size_bytes)})` : "") + note));
      if (!d.uploading) {
        const x = el("button", "x", "×"); x.type = "button"; x.title = "Remove";
        x.addEventListener("click", async () => { try { await api(`/api/documents/${d.doc_id}`, { method: "DELETE" }); } catch (_) { /* ignore */ } state.pendingDocs = state.pendingDocs.filter(z => z !== d); renderExtras(); });
        p.appendChild(x);
      }
      box.appendChild(p);
    }
    for (const c of state.pendingContext) {
      const p = el("span", "pill ctx"); p.appendChild(el("span", null, "Context: " + (c.title || "Untitled")));
      const x = el("button", "x", "×"); x.type = "button"; x.title = "Remove";
      x.addEventListener("click", () => { state.pendingContext = state.pendingContext.filter(z => z !== c); renderExtras(); });
      p.appendChild(x); box.appendChild(p);
    }
    $("#btn-attach").classList.toggle("on", state.pendingDocs.length > 0);
  }

  // (the context picker was removed in v6.4; state.pendingContext stays an empty list so the ask payload is unchanged)

  // ------------------------------------------------------------- run modes (v7.4) --
  // The two switches the person holds over a run: Thinking (what the critique layer does after an answer) and Memory
  // (whether the memory engine reads and writes). The sliders button in the chat bar opens a small panel with one
  // segmented control per switch; a pick applies to the open chat at once (two decision rows of that chat), "Make
  // These My Defaults" keeps it for every new chat, and the chips on a question say when it ran with anything but
  // the office default. The server resolves question > chat > your default > office default and the admin ceiling.
  const MODES = { data: null, pending: {}, office: { thinking: "off", memory: "off" }, open: false, pop: null, loading: null };
  const MODE_LABEL = { thinking: { off: "Off", check: "Check", deep: "Thinking" }, memory: { off: "Off", use: "Use", learn: "Learn" } };
  const MODE_CHIP = { thinking: { off: "Not checked", check: "Check", deep: "Thinking" }, memory: { off: "Memory off", use: "Memory: use only", learn: "Memory: learn" } };
  async function loadModes(force) {
    if (MODES.loading) return MODES.loading;
    const q = state.current ? `?conversation_id=${state.current.conversation_id}` : (state.env && state.db ? `?env=${encodeURIComponent(state.env)}&db=${encodeURIComponent(state.db)}` : "");
    MODES.loading = api("/api/me/modes" + q).then(d => { MODES.data = d; (d.families || []).forEach(f => { MODES.office[f.family] = f.office; }); MODES.loading = null; paintModesButton(); return d; })
      .catch(err => { MODES.loading = null; MODES.data = null; return null; });
    return MODES.loading;
  }
  function currentModes() {
    const out = {};
    (MODES.data && MODES.data.families || []).forEach(f => { out[f.family] = f.current; });
    for (const k in MODES.pending) if (MODES.pending[k]) out[k] = MODES.pending[k];
    return out;
  }
  function paintModesButton() {
    const b = $("#btn-modes"); if (!b) return;
    const cur = currentModes();
    const diff = Object.keys(cur).filter(k => cur[k] !== MODES.office[k]);
    b.classList.toggle("on", diff.length > 0);
    b.title = "Run options: " + (diff.length ? diff.map(k => MODE_CHIP[k][cur[k]]).join(" · ") : `Thinking: ${MODE_LABEL.thinking[MODES.office.thinking]} · Memory: ${MODE_LABEL.memory[MODES.office.memory]} (the office defaults)`);
  }
  function modeChips(modesRec) {
    const out = [];
    if (!modesRec) return out;
    if (modesRec.chips) return modesRec.chips;                       // the server already decided what differs
    for (const k of ["thinking", "memory"]) if (modesRec[k] && modesRec[k] !== MODES.office[k]) out.push({ family: k, value: modesRec[k], label: MODE_CHIP[k][modesRec[k]] });
    return out;
  }
  function addModeChips(uturn, modesRec) {
    if (!uturn || !modesRec) return;
    const host = $(".context-used", uturn); if (!host) return;
    $$(".pill.mode", host).forEach(n => n.remove());
    modeChips(modesRec).forEach(c => { const p = el("span", `pill mode ${c.family}-${c.value}`); p.appendChild(UI.icon(c.family === "thinking" ? "badge-check" : "brain", "sm")); p.appendChild(el("span", null, c.label)); if (c.why) p.title = c.why; host.appendChild(p); });
  }
  async function setModes(patch, forChat) {
    if (state.current && forChat !== false) {
      try { const r = await api(`/api/conversations/${state.current.conversation_id}/modes`, { method: "PUT", body: patch }); MODES.pending = {}; await loadModes(true); if (MODES.pop) renderModes(); return r; }
      catch (err) { UI.error(err, "Couldn't Change the Run Options"); return null; }
    }
    MODES.pending = { ...MODES.pending, ...patch }; paintModesButton(); if (MODES.pop) renderModes(); return { pending: true };
  }
  function closeModes() { if (MODES.pop) { MODES.pop.remove(); MODES.pop = null; } MODES.open = false; $("#btn-modes").setAttribute("aria-expanded", "false"); document.removeEventListener("keydown", onModesKey, true); }
  function onModesKey(e) { if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); closeModes(); $("#btn-modes").focus(); } }
  function renderModes() {
    const d = MODES.data; if (!d) return;
    let pop = MODES.pop;
    if (!pop) { pop = el("div", "modes-pop"); pop.setAttribute("role", "dialog"); pop.setAttribute("aria-label", "Run options"); MODES.pop = pop; $(".composer").insertBefore(pop, $(".composer").firstChild); }
    pop.innerHTML = "";
    const head = el("header", "modes-head"); head.appendChild(el("h4", null, "Run Options"));
    head.appendChild(el("span", "modes-scope", state.current ? "for this chat" : "for the next chat"));
    pop.appendChild(head);
    const cur = currentModes();
    (d.families || []).forEach(f => {
      const row = el("div", "modes-row");
      const lab = el("div", "modes-label"); lab.appendChild(el("b", null, f.title));
      const src = MODES.pending[f.family] ? "your pick for the next chat" : f.source_word;
      lab.appendChild(el("span", "muted small", src ? `now: ${MODE_LABEL[f.family][cur[f.family]]} (${src})` : "")); row.appendChild(lab);
      const seg = el("div", "seg mode-seg"); seg.setAttribute("role", "radiogroup"); seg.setAttribute("aria-label", f.title);
      f.options.forEach(o => {
        const b = el("button", null, o.label); b.type = "button"; b.setAttribute("role", "radio"); b.setAttribute("aria-checked", String(cur[f.family] === o.value)); b.disabled = !o.allowed; b.title = o.allowed ? o.hint : `${o.hint} — ${o.why}`;
        b.addEventListener("click", () => { if (cur[f.family] === o.value) return; setModes({ [f.family]: o.value }); });
        seg.appendChild(b);
      });
      row.appendChild(seg);
      const hint = el("p", "modes-hint", (f.options.find(o => o.value === cur[f.family]) || {}).hint || ""); row.appendChild(hint);
      pop.appendChild(row);
    });
    const notes = el("div", "modes-notes");
    (d.notes || []).forEach(n => notes.appendChild(el("p", "modes-note warn", n)));
    const est = d.estimate || {}; const ex = est.deep_extra;
    notes.appendChild(el("p", "modes-note", ex ? `Thinking has added about ${Math.round(ex.elapsed_sec / 60)} min and $${Number(ex.cost_usd).toFixed(2)} per answer here in the last ${est.days || 30} days.` : "Thinking adds the critic's minute or two and, when something is blocking, one repair run; typically a third more cost."));
    const defs = d.defaults || {}; const mine = Object.keys(defs).map(k => `${k === "thinking" ? "Thinking" : "Memory"} ${MODE_LABEL[k][defs[k].value]}${defs[k].source === "learned" ? " (learned)" : ""}`);
    notes.appendChild(el("p", "modes-note", mine.length ? `Your defaults: ${mine.join(" · ")}.` : `Your defaults are the office's: Thinking ${MODE_LABEL.thinking[MODES.office.thinking]} · Memory ${MODE_LABEL.memory[MODES.office.memory]}.` + (d.learning ? " A mode you pick three times in two chats becomes your default." : "")));
    pop.appendChild(notes);
    const foot = el("footer", "modes-foot");
    const bDef = el("button", "btn tiny", "Make These My Defaults"); bDef.type = "button";
    bDef.addEventListener("click", async () => { try { await api("/api/me/modes", { method: "PUT", body: { thinking: cur.thinking, memory: cur.memory } }); UI.toast("Saved as your defaults"); await loadModes(true); renderModes(); } catch (err) { UI.error(err); } });
    const bReset = el("button", "btn tiny ghost", "Use Office Defaults"); bReset.type = "button";
    bReset.addEventListener("click", async () => { try { await api("/api/me/modes", { method: "PUT", body: { clear: true } }); if (state.current) await api(`/api/conversations/${state.current.conversation_id}/modes`, { method: "PUT", body: { clear: true } }); MODES.pending = {}; await loadModes(true); renderModes(); } catch (err) { UI.error(err); } });
    const bClose = el("button", "btn tiny ghost", "Done"); bClose.type = "button"; bClose.addEventListener("click", closeModes);
    foot.append(bDef, bReset, bClose); pop.appendChild(foot);
    paintModesButton();
  }
  $("#btn-modes").addEventListener("click", async () => {
    if (MODES.open) { closeModes(); return; }
    MODES.open = true; $("#btn-modes").setAttribute("aria-expanded", "true");
    await loadModes(true); if (!MODES.data) { MODES.open = false; UI.toast("Run options are not available right now"); return; }
    renderModes(); document.addEventListener("keydown", onModesKey, true);
    const first = $(".mode-seg button[aria-checked='true']", MODES.pop); if (first) first.focus();
  });
  document.addEventListener("click", (e) => { if (MODES.open && MODES.pop && !MODES.pop.contains(e.target) && !$("#btn-modes").contains(e.target)) closeModes(); });

  // ----------------------------------------------------------------- ask --
  const qInput = $("#question");
  function autosize() { qInput.style.height = "auto"; qInput.style.height = Math.min(qInput.scrollHeight, 180) + "px"; }
  qInput.addEventListener("input", autosize);
  qInput.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); $("#form-ask").requestSubmit(); } });
  // v7.7: Up in an empty composer (or while stepping through) recalls the previous questions of this chat; Down goes
  // forward again and ends on the empty composer. Typing anything leaves the history.
  const recall = { idx: -1, draft: "" };
  qInput.addEventListener("input", () => { recall.idx = -1; });
  qInput.addEventListener("keydown", (e) => {
    if (e.key !== "ArrowUp" && e.key !== "ArrowDown") return;
    if (e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) return;
    const asks = $$("#messages .turn.user .ask").map(n => n.textContent).filter(Boolean);
    if (!asks.length) return;
    const atStart = qInput.selectionStart === 0 && qInput.selectionEnd === 0, atEnd = qInput.selectionStart === qInput.value.length;
    if (e.key === "ArrowUp") {
      if (recall.idx === -1 && !(qInput.value === "" || (atStart && !qInput.value.includes("\n")))) return;
      if (recall.idx === -1) recall.draft = qInput.value;
      if (recall.idx + 1 >= asks.length) { e.preventDefault(); return; }
      recall.idx += 1;
    } else {
      if (recall.idx === -1 || !atEnd) return;
      recall.idx -= 1;
    }
    e.preventDefault();
    qInput.value = recall.idx === -1 ? recall.draft : asks[asks.length - 1 - recall.idx];
    autosize(); qInput.setSelectionRange(qInput.value.length, qInput.value.length);
  });

  $("#form-ask").addEventListener("submit", async (e) => {
    e.preventDefault();
    const question = qInput.value.trim();
    if (!question || state.busy) return;
    if (!state.user.claude.connected) { openSettings(); return; }
    if (state.pendingDocs.some(d => d.uploading)) { UI.alert("Upload in Progress", "Wait for the upload to finish, then send."); return; }
    if (!state.current) { const c = await newConversation(); if (!c) return; if (Object.keys(MODES.pending).length) { await setModes(MODES.pending); } }
    qInput.value = ""; autosize();
    await ask(question);
  });

  async function ask(question, opts = {}) {
    const box = $("#messages");
    if ($(".welcome", box)) box.innerHTML = "";
    const target = `${state.env}/${state.db}`;
    const docs = state.pendingDocs.filter(d => d.doc_id), ctx = state.pendingContext.slice();
    state.pendingDocs = []; state.pendingContext = []; renderExtras();
    addSwitchMarker(box, target);
    const uturn = userTurn(question, docs, ctx.map(c => c.conversation_id));
    if (opts.skill) { const p = el("span", "pill skill"); p.appendChild(UI.icon(opts.skill.kind === "stack" ? "layers" : "wand-sparkles", "sm")); p.appendChild(el("span", null, `${opts.skill.kind === "stack" ? "Stack" : "Skill"}: ${opts.skill.name}`)); $(".context-used", uturn).appendChild(p); }
    box.appendChild(uturn);
    FLOW.start({ question, target, docs: docs.length, context: ctx.length });
    const answersFor = opts.answersFor || state.answersFor || null;
    state.answersFor = null;
    $("#composer-hint").textContent = "Enter sends, Shift+Enter adds a line. Switch environment or database on the left at any time; the next question uses it.";
    hideClarify();
    const body = { conversation_id: state.current.conversation_id, question, env: state.env, db: state.db,
                   document_ids: docs.map(d => d.doc_id), context_conversation_ids: ctx.map(c => c.conversation_id), answers_for: answersFor,
                   skill: opts.skill ? { skill_id: opts.skill.skill_id, params: opts.skill.params || {} } : (opts.noSkill ? { skill_id: 0, none: true } : null) };
    await runTurn(state.current.conversation_id, () => fetch("/api/ask", { method: "POST", headers: { "Content-Type": "application/json" }, credentials: "same-origin", body: JSON.stringify(body) }));
  }

  // A live turn: renders the event stream of a run. The run lives on the server; this only attaches to it,
  // and re-attaches (replaying from the last sequence number) after a network drop or a page reload.
  async function runTurn(conversationId, startFetch, fromSeq = 0, opts = {}) {
    const box = $("#messages");
    const node = assistantTurn(); box.appendChild(node);
    box.scrollTop = box.scrollHeight;
    setBusy(true);
    if (state.running) { state.running.add(conversationId); renderConversationList(); }      // the sidebar dot, at once
    const answerEl = $(".answer", node), stepsEl = $(".steps", node), clockEl = $(".clock", node);
    const activityDone = UI.activity.watch(node);
    let text = "", liveStep = null, queryCount = 0, doneInfo = null, lastSeq = fromSeq, startedAt = opts.startedAtMs || Date.now(), ended = false, budget = null;
    const queryCards = {};
    // v7.7: a run can be detached (the person started a skill in a new chat while this one streams): the stream stops
    // here, the run itself continues on the server, and this turn does no more bookkeeping
    const run = { detached: false, reader: null, conversationId };
    state.activeRun = run;
    if (state.detachedRuns) state.detachedRuns.delete(conversationId);
    const budgetText = () => {                                       // v7.5: the live budget -- tool calls used of the cap, minutes of the budget
      if (!budget || !budget.max_calls) return "";
      const mins = budget.budget_sec ? ` · ${Math.floor((Date.now() - startedAt) / 60000)}/${Math.round(budget.budget_sec / 60)} min` : "";
      return ` · ${budget.calls}/${budget.max_calls} calls${mins}`;
    };
    const tick = () => { clockEl.textContent = `Working for ${fmtDuration((Date.now() - startedAt) / 1000)}` + budgetText() + ((Date.now() - startedAt) > 90000 ? " — long analyses keep running on the server even if you close this tab; reopen the conversation to pick them up, or press Stop to keep what has been found so far" : ""); };
    const clock = setInterval(tick, 1000); tick();
    clockEl.classList.remove("hidden");
    const setStep = (s, bad = false) => { if (liveStep) liveStep.classList.remove("live"); liveStep = el("li", bad ? "bad" : "live", s); stepsEl.appendChild(liveStep); box.scrollTop = box.scrollHeight; };

    async function consume(res) {
      const reader = res.body.getReader(), decoder = new TextDecoder();
      run.reader = reader;
      let buffer = "";
      while (true) {
        const { value, done } = await reader.read();
        if (done || run.detached) break;
        buffer += decoder.decode(value, { stream: true });
        let idx;
        while ((idx = buffer.indexOf("\n\n")) >= 0) {
          const chunk = buffer.slice(0, idx); buffer = buffer.slice(idx + 2);
          const line = chunk.split("\n").find(l => l.startsWith("data: "));
          if (line) { const ev = JSON.parse(line.slice(6)); if (ev.seq) lastSeq = Math.max(lastSeq, ev.seq); handleEvent(ev); if (ev.type === "end") ended = true; }
        }
      }
    }

    let attempt = 0;
    let fetcher = startFetch;
    while (!ended) {
      try {
        const res = await fetcher();
        if (res.status === 401) { showAuth(); break; }
        if (res.status === 404 && (attempt > 0 || opts.resumed)) { ended = true; break; }      // run finished and was swept: messages are in the history
        if (!res.ok) { const d = await res.json().catch(() => ({})); throw Object.assign(new Error(detailText(d.detail) || `Request failed (${res.status})`), { fatal: res.status < 500 && res.status !== 408 && res.status !== 429 }); }
        attempt = 0;
        await consume(res);
        if (run.detached) break;
        if (!ended) throw new Error("stream closed");
      } catch (err) {
        if (run.detached) break;
        if (err.fatal) { answerEl.insertAdjacentHTML("beforeend", `<div class="sys-error">${esc(err.message)}</div>`); break; }
        attempt += 1;
        if (attempt > 40) { answerEl.insertAdjacentHTML("beforeend", `<div class="sys-error">Lost the connection to the server. The analysis continues there; reopen this conversation to see the result.</div>`); break; }
        setStep(`Connection interrupted — reconnecting (${attempt})…`, true);
        await new Promise(r => setTimeout(r, Math.min(15000, 1500 * attempt)));
        // is the run still there?
        try {
          const st = await api(`/api/conversations/${conversationId}/run`);
          if (!st.running && (st.seq || 0) <= lastSeq) { ended = true; break; }
        } catch (_) { /* server unreachable: keep trying */ }
        fetcher = () => fetch(`/api/conversations/${conversationId}/run/stream?from_seq=${lastSeq}`, { credentials: "same-origin" });
      }
    }
    clearInterval(clock); clockEl.classList.add("hidden");
    if (run.detached) return;                                        // the newer chat owns the busy state now
    if (state.activeRun === run) state.activeRun = null;
    if (state.running) state.running.delete(conversationId);
    if (liveStep) liveStep.classList.remove("live");
    activityDone(doneInfo && doneInfo.partial ? "Stopped early — what the agent did" : `Worked for ${fmtDuration((Date.now() - startedAt) / 1000)}`);
    FLOW.end(doneInfo || { partial: !ended });
    MEMORY.refresh();
    if (!doneInfo && ended) {
      // the run ended while we were disconnected: reload the conversation so the stored answer shows
      try { await openConversation(conversationId); } catch (_) { /* ignore */ }
      setBusy(false); await flushQueuedAnswers(); return;
    }
    finishAssistant(node, doneInfo && doneInfo.message_id, doneInfo, null);
    setBusy(false);
    if (state.current) { state.current.env_code = state.env; state.current.db_code = state.db; }
    await loadConversations();
    const c = state.conversations.find(x => state.current && x.conversation_id === state.current.conversation_id);
    if (c) { state.current.title = c.title; renderHeader(); }
    qInput.focus();
    if (clarify.queued && !(doneInfo && doneInfo.hard_stop)) { await flushQueuedAnswers(); return; }

    function handleEvent(ev) {
      FLOW.event(ev);
      switch (ev.type) {
        case "run": break;
        case "status": setStep(ev.text); break;
        case "brief": {
          const u = ev.understanding || {};
          const modeWord = { explicit: "specific request", inferred: "generic request, inferred", ambiguous: "generic request, two readings", unclear: "generic request, best guess", follow_up: "follow-up of the previous question" }[u.mode] || "";
          const bits = [u.intent ? `Read as: ${u.intent}${modeWord ? ` (${modeWord})` : ""}` : `Understood as: ${(ev.task_types || []).join(", ")}`, ev.specificity === "precise" ? "with explicit constraints" : "open brief"];
          if (u.deliverables && u.deliverables.length) bits.push(`${u.deliverables.length} action item${u.deliverables.length === 1 ? "" : "s"}`);
          if (u.search_terms && u.search_terms.length) bits.push(`will look for: ${u.search_terms.slice(0, 3).join(", ")}`);
          if (ev.documents) bits.push(`${ev.documents} document${ev.documents === 1 ? "" : "s"}`);
          if (ev.subjects && ev.subjects.length) bits.push(`subject: ${ev.subjects.slice(0, 3).join(", ")}`);
          if (ev.plan) { bits.push(`plan: ${ev.plan}`); UI.progress.plan(UI.minutesFromPlan(ev.plan)); }
          if (ev.no_questions) bits.push("no questions, as asked");
          setStep(bits.join(" · "));
          const rq = ev.request || {};
          if (rq.multi && rq.asks && rq.asks.length) {
            setStep(`${rq.asks.length} asks in this message: ` + rq.asks.map(a => `${a.n}. ${a.edit ? "change to " + a.edit.split(" (")[0] : (a.kind || "").replace("_", " ")}${a.subjects && a.subjects.length && !a.edit ? " for " + a.subjects.slice(0, 2).join(", ") : ""}`).join(" · "));
            if (rq.order && rq.order.length) setStep(`Order of work: ${rq.order.join(" → ")}`);
          } else if (rq.asks && rq.asks.length && rq.asks[0].edit) {
            setStep(`Change to ${rq.asks[0].edit}`);
          }
          if (rq.questions) setStep(`${rq.questions} open reference${rq.questions === 1 ? "" : "s"} to settle with you`);
          (ev.discrepancies || []).forEach(d => setStep(`Noticed: ${d.text}`, d.severity === "stop"));
          if (ev.modes) { const ut = node.previousElementSibling; if (ut && ut.classList.contains("user")) addModeChips(ut, ev.modes); if (ev.modes.notes && ev.modes.notes.length) ev.modes.notes.forEach(n => setStep("Modes: " + n, true)); }
          const mem = ev.memory || {};
          if (mem.off) setStep("Memory off: nothing from earlier turns or chats is loaded, nothing is remembered");
          MEMORY.onBrief(mem);
          if (mem.resuming) setStep(`Memory: resuming the stopped run${mem.left ? ` — ${mem.left} ask${mem.left === 1 ? "" : "s"} left` : ""}${mem.mode === "continue_with" ? " with your change" : mem.mode === "additional" ? " plus the new request" : ""}`);
          if (mem.decisions) setStep(`Memory: ${mem.decisions} decision${mem.decisions === 1 ? "" : "s"} in force${mem.defaults ? `, ${mem.defaults} of your usual defaults` : ""}`);
          else if (mem.defaults) setStep(`Memory: ${mem.defaults} of your usual defaults applied`);
          if (mem.recall && mem.recall.length) setStep(`Memory: matched earlier conversation${mem.recall.length === 1 ? "" : "s"} — ${mem.recall.map(r => r.title || "#" + r.conversation_id).join(", ")}`);
          if (mem.rollover) setStep(`Memory: fresh agent session seeded with the conversation summary (${mem.rollover})`);
          if (ev.skill) setStep(`Skill ${ev.skill.name}${ev.skill.kind === "stack" ? " (stack)" : ""} v${ev.skill.version}: ${ev.skill.steps} step${ev.skill.steps === 1 ? "" : "s"}${Object.keys(ev.skill.values || {}).length ? " · " + Object.entries(ev.skill.values).map(([k, v]) => `${k} = ${v}`).join(", ") : ""}${(ev.skill.missing || []).length ? " · missing: " + ev.skill.missing.join(", ") : ""}${ev.skill.stale ? ` · ${ev.skill.stale} stale recipe(s)` : ""}`, !!(ev.skill.missing || []).length || !!ev.skill.stale);
          break;
        }
        case "coverage": {
          const miss = (ev.missing || []).concat(ev.partial || []);
          if (ev.total > 1 || miss.length) setStep(miss.length ? `Coverage: ${ev.covered}/${ev.total} asks delivered${ev.continued ? " after one continuation" : ""} — not delivered: ${miss.map(m => `ask ${m.ask} (${(m.kind || "").replace("_", " ")})`).join(", ")}` : `Coverage: every ask delivered (${ev.covered}/${ev.total})${ev.continued ? " after one continuation" : ""}`, miss.length > 0);
          break;
        }
        case "text": text += ev.delta; answerEl.innerHTML = renderMarkdown(text); box.scrollTop = box.scrollHeight; break;
        case "tool_call":
          if (ev.name === "run_query") { queryCount += 1; queryCards[ev.id] = addQueryCard(node, { sql: ev.input.sql, purpose: ev.input.purpose || `Query ${queryCount}`, status: "RUNNING" }); setStep(ev.input.purpose ? `Running query ${queryCount}: ${ev.input.purpose}` : `Running query ${queryCount}`); }
          break;
        case "tool_result":
          if (ev.query && queryCards[ev.id]) {
            fillQueryCard(queryCards[ev.id], ev.query);
            if (ev.query.status !== "OK") setStep(`Query ${queryCount} ${ev.query.status === "GUARD_BLOCKED" ? "was blocked by the guard" : ev.query.status === "TIMEOUT" ? "timed out" : "failed"}`, true);
          } else if (ev.query) { queryCount += 1; fillQueryCard(addQueryCard(node, { sql: ev.query.sql, purpose: ev.query.purpose || `Query ${queryCount}`, status: "RUNNING" }), ev.query); }
          else if (ev.dataset) { addDatasetCard(node, ev.dataset); box.scrollTop = box.scrollHeight; }
          else if (ev.chart) { addChart(node, ev.chart); box.scrollTop = box.scrollHeight; }
          else if (ev.diagram) { addDiagram(node, ev.diagram); box.scrollTop = box.scrollHeight; }
          else if (ev.visual) { addVisual(node, ev.visual); box.scrollTop = box.scrollHeight; }
          else if (ev.dashboard) { addVisual(node, ev.dashboard, "dashboard"); (ev.files || []).slice(1).forEach(f => addFileCard(node, f)); box.scrollTop = box.scrollHeight; if (ev.warnings && ev.warnings.length) setStep(`Dashboard built with ${ev.warnings.length} note${ev.warnings.length === 1 ? "" : "s"}`); }
          else if (ev.report) { addReportCard(node, ev.report); (ev.files || []).forEach(f => addFileCard(node, f)); box.scrollTop = box.scrollHeight; if (ev.report.warnings && ev.report.warnings.length) setStep(`Report built with ${ev.report.warnings.length} warning${ev.report.warnings.length === 1 ? "" : "s"}`); }
          else if (ev.file) { addFileCard(node, ev.file); box.scrollTop = box.scrollHeight; }
          else if (ev.questions_answered || ev.questions_skipped) { clarifyResolved((ev.questions_answered || ev.questions_skipped).set_id, !!ev.questions_answered); }
          else if (ev.profile) { addProfileCard(node, ev.profile); box.scrollTop = box.scrollHeight; }
          else if (ev.coverage) { setStep(`Curation: ${ev.summary || "coverage checked"}`, (ev.coverage.missing || []).length > 0); }
          else if (ev.critique) { setStep(`${ev.summary || "Critique of the draft"}`, (ev.critique.blocking || 0) > 0); }
          else if (!ev.ok && ev.error) setStep(`${ev.name}: ${ev.error}`, true);
          if (ev.interrupted) setStep(`${ev.name}: ${ev.error}`, true);
          break;
        case "questions": showClarify({ ...ev, live: true }, conversationId); break;
        case "replace_answer": text = ev.text || ""; answerEl.innerHTML = renderMarkdown(text); setStep("Critique: the repaired answer replaced the draft" + (ev.changes && ev.changes.fixed && ev.changes.fixed.length ? ` — fixed: ${ev.changes.fixed.slice(0, 3).join("; ")}` : "")); box.scrollTop = box.scrollHeight; break;
        case "critique": renderCritique(node, ev, ev.message_id); if (ev.modes && ev.modes.thinking === "off") setStep("Not checked: Thinking is off for this run"); else setStep(`${ev.summary || "Critique done"}${ev.grade ? ` · grade ${ev.grade}` : ""}${ev.repaired ? " · repaired" : ""}`, (ev.findings || []).some(f => f.severity === "block")); break;
        case "skills": SKILLS.onEvent(ev, node); if (ev.runs && ev.runs.length && ev.skill) setStep(`Skill ${ev.skill.name}: ${ev.runs.map(r => `${r.done}/${r.steps} steps`).join(", ")} recorded${(ev.proposals || []).length ? ` · ${ev.proposals.length} proposal${ev.proposals.length === 1 ? "" : "s"}` : ""}`); else if ((ev.proposals || []).length) setStep(`Skills: ${ev.proposals[0].kind === "save" ? "this looks worth saving as a skill" : "a step could be patched"} — see below the answer`); break;
        case "done":
          doneInfo = ev;
          sweepRunningCards(node, ev.partial ? "The run stopped before this query returned." : "The run ended before this query returned a result.");
          if (ev.pending_questions && !(clarify.queued && clarify.queued.set_id === ev.pending_questions)) clarifyDeferred(ev.pending_questions); else if (!ev.hard_stop && !clarify.queued) hideClarify();
          break;
        case "budget": budget = ev; break;
        case "ping": break;
        case "end": break;
        case "error":
          answerEl.insertAdjacentHTML("beforeend", `<div class="sys-error">${esc(ev.text)}</div>`);
          if (ev.code === "NO_TOKEN" || ev.code === "TOKEN_INVALID") api("/api/me").then(u => { state.user = u; renderClaudeStatus(); openSettings(); }).catch(() => {});
          break;
        default: break;
      }
    }
  }

  // Re-attach to a run that is still going when a conversation is opened (page reload, other device).
  function detachRun() {
    const r = state.activeRun; if (!r) { setBusy(false); return; }
    r.detached = true; state.activeRun = null;
    try { if (r.reader) r.reader.cancel(); } catch (_) { /* already closed */ }
    setBusy(false);
    // the run goes on on the server: keep its sidebar dot honest while the person is elsewhere (polling stops when
    // no detached run is left; nothing is asked of the server otherwise)
    if (r.conversationId) { state.detachedRuns = state.detachedRuns || new Set(); state.detachedRuns.add(r.conversationId); watchDetached(); }
  }
  function watchDetached() {
    if (state.detachedTimer || !state.detachedRuns || !state.detachedRuns.size) return;
    state.detachedTimer = setTimeout(async () => {
      state.detachedTimer = null;
      if (!state.detachedRuns || !state.detachedRuns.size) return;
      try {
        const r = await api("/api/runs"); const live = new Set((r.running || []).map(x => x.conversation_id));
        state.running = live;
        [...state.detachedRuns].forEach(id => { if (!live.has(id)) state.detachedRuns.delete(id); });
        renderConversationList();
        if (!state.detachedRuns.size) loadConversations().catch(() => {});     // titles and order may have changed
      } catch (_) { /* server unreachable: try again */ }
      watchDetached();
    }, 8000);
  }

  async function attachIfRunning(conversationId, data) {
    let st;
    try { st = await api(`/api/conversations/${conversationId}/run`); } catch (_) { return false; }
    if (!st.running) {
      // a run that stopped without finishing (server restart, killed process) and left no answer: say so, once
      const msgs = (data && data.messages) || [];
      const last = msgs[msgs.length - 1];
      if (st.error && last && last.role === "user" && !$(".run-died", $("#messages"))) {
        const n = el("div", "sys-error run-died", `The last question did not finish: ${st.error}. Ask it again to retry.`); $("#messages").appendChild(n);
      }
      return false;
    }
    if (state.current && state.current.conversation_id !== conversationId) return false;     // the person moved on meanwhile
    // the question of the live run is normally the last saved message; when the history does not have it yet (the run
    // started a moment ago on another device or tab), show it so the answer is not floating under nothing
    const msgs = (data && data.messages) || []; const last = msgs[msgs.length - 1];
    if (st.question && !(last && last.role === "user" && String(last.text || "").startsWith(String(st.question).slice(0, 60)))) { const box = $("#messages"); if ($(".welcome", box)) box.innerHTML = ""; box.appendChild(userTurn(st.question, [], [])); }
    FLOW.start({ resumed: true });
    await runTurn(conversationId, () => fetch(`/api/conversations/${conversationId}/run/stream?from_seq=0`, { credentials: "same-origin" }), 0, { startedAtMs: Date.now() - Math.max(0, Number(st.elapsed_sec || 0)) * 1000, resumed: true });
    return true;
  }

  function setBusy(b) {
    if (b !== state.busy) { if (b) UI.progress.start(); else UI.progress.stop(); }
    state.busy = b; $("#btn-new").disabled = b;
    const send = $("#btn-send"), stop = $("#btn-stop");
    send.classList.toggle("hidden", b); stop.classList.toggle("hidden", !b);
    if (!b) { stop.disabled = false; UI.setLabel(stop, "Stop"); }
  }
  $("#btn-stop").addEventListener("click", async () => {
    if (!state.current || !state.busy) return;
    const stop = $("#btn-stop"); stop.disabled = true; UI.setLabel(stop, "Stopping…");
    try { await api(`/api/conversations/${state.current.conversation_id}/cancel`, { method: "POST" }); } catch (err) { UI.error(err, "Couldn't Stop the Run"); stop.disabled = false; UI.setLabel(stop, "Stop"); }
  });
  function fmtDuration(sec) { sec = Math.max(0, Math.round(sec)); const m = Math.floor(sec / 60), s2 = sec % 60; return m ? `${m} min ${s2.toString().padStart(2, "0")} s` : `${s2} s`; }

  // --------------------------------------------------------------- turns --
  // v7.7: every question can be copied or put back in the composer (edit, then send again)
  async function copyText(text) {
    try { await navigator.clipboard.writeText(text); return true; }
    catch (_) {
      try { const ta = el("textarea"); ta.value = text; ta.setAttribute("readonly", ""); ta.style.position = "fixed"; ta.style.opacity = "0"; document.body.appendChild(ta); ta.select(); const ok = document.execCommand("copy"); ta.remove(); return ok; }
      catch (_2) { return false; }
    }
  }
  function reuseQuestion(text) {
    location.hash = "#/";
    qInput.value = text; autosize(); qInput.focus();
    qInput.setSelectionRange(qInput.value.length, qInput.value.length);
    qInput.dispatchEvent(new Event("input", { bubbles: true }));     // the / picker and any listeners see the new text
    qInput.scrollIntoView({ block: "nearest" });
  }
  function userTurn(text, docs, contextIds) {
    const n = $("#tpl-user-msg").content.firstElementChild.cloneNode(true);
    $(".ask", n).textContent = text;
    const bCopy = $(".act-copy", n), bReuse = $(".act-reuse", n);
    if (bCopy) bCopy.addEventListener("click", async (e) => { e.stopPropagation(); const ok = await copyText(text); bCopy.classList.toggle("done", ok); bCopy.title = ok ? "Copied" : "Couldn't copy — select the text instead"; setTimeout(() => { bCopy.classList.remove("done"); bCopy.title = "Copy question"; }, 1500); });
    if (bReuse) bReuse.addEventListener("click", (e) => { e.stopPropagation(); reuseQuestion(text); });
    const att = $(".attachments", n);
    for (const d of docs || []) {
      const src = String(d.mime_type || ""); const nm = src.startsWith("zip:") ? `${String(d.file_name).replace(/__/g, "/")} (from ${src.slice(4).split(":")[0]})` : d.file_name;
      const a = el("a", "pill"); a.href = `/api/documents/${d.doc_id}`; a.title = "Download"; a.appendChild(el("span", null, `📎 ${nm}`)); att.appendChild(a);
    }
    const ctx = $(".context-used", n);
    for (const id of contextIds || []) {
      const c = state.conversations.find(x => x.conversation_id === id);
      const p = el("span", "pill ctx"); p.appendChild(el("span", null, "Context: " + (c ? (c.title || "Untitled") : `conversation ${id}`))); ctx.appendChild(p);
    }
    return n;
  }
  function assistantTurn() { return $("#tpl-assistant-msg").content.firstElementChild.cloneNode(true); }

  function finishAssistant(node, messageId, doneInfo, rating) {
    const footer = $(".turn-foot", node); footer.classList.remove("hidden");
    if (doneInfo) {
      const u = doneInfo.usage || {}, parts = [];
      if (doneInfo.tool_calls !== undefined) parts.push(`${doneInfo.tool_calls} tool call${doneInfo.tool_calls === 1 ? "" : "s"}`);
      if (doneInfo.elapsed_sec !== undefined) parts.push(`${doneInfo.elapsed_sec} s`);
      if (u.input_tokens !== undefined) parts.push(`${fmt((u.input_tokens || 0) + (u.cache_read_input_tokens || 0))} tokens in, ${fmt(u.output_tokens || 0)} out`);
      if (doneInfo.cost_usd !== undefined && doneInfo.cost_usd !== null) parts.push(`about $${Number(doneInfo.cost_usd).toFixed(3)}`);
      if (doneInfo.partial) parts.push("stopped early, partial answer");
      $(".usage", footer).textContent = parts.join(", ");
    }
    const fbs = $$(".fb", footer);
    if (!messageId) { fbs.forEach(b => b.disabled = true); return; }
    fbs.forEach(b => {
      if (rating !== null && rating !== undefined && Number(b.dataset.rating) === Number(rating)) b.classList.add("on");
      b.addEventListener("click", async () => {
        let comment = null;
        if (b.dataset.rating === "-1") { comment = await UI.prompt({ title: "What Was Wrong?", message: "Optional. Your note is stored with this answer and helps improve the agent's instructions.", ok: "Send", placeholder: "Wrong table, missing filter, unclear…", multiline: true }); if (comment === null) return; comment = comment || null; }
        try { const r = await api("/api/feedback", { method: "POST", body: { message_id: messageId, rating: Number(b.dataset.rating), comment } }); fbs.forEach(x => x.classList.remove("on")); b.classList.add("on"); UI.toast("Thanks for the feedback"); if (r && r.skill_proposal) SKILLS.showProposals(node, [r.skill_proposal]);
          if (r && r.grade) { const g = $(".critique .grade", footer); if (g) { g.textContent = r.grade; g.className = `grade g-${r.grade}`; } } }   // v7.5: the grade follows the thumbs
        catch (err) { UI.error(err, "Couldn't Save the Feedback"); }
      });
    });
  }

  // ----------------------------------------------------------- critique --
  // The critique layer's verdict under an answer: a grade chip, "n findings" that unfolds the list (critic · severity ·
  // text), "repaired" when a blocking finding was fixed by the repair run; admins get a one-click "golden case" star.
  const SEV_WORD = { block: "blocking", warn: "warning", info: "note" };
  const CRITIC_WORD = { sql: "SQL critic", numbers: "number critic", contract: "contract critic", visual: "visual critic", model: "model critic" };
  function renderCritique(node, ev, messageId) {
    const footer = $(".turn-foot", node); if (!footer) return;
    let box = $(".critique", footer);
    if (!box) { box = el("div", "critique"); footer.insertBefore(box, $(".feedback", footer)); }
    box.innerHTML = "";
    const findings = (ev.findings || []).filter(f => !f.fixed);
    const blocking = findings.filter(f => f.severity === "block").length, warns = findings.filter(f => f.severity === "warn").length, notes = findings.length - blocking - warns;
    if (ev.grade) {
      const g = el("button", `grade g-${ev.grade}`, ev.grade); g.type = "button"; g.title = "Why this grade? Click for the points";
      g.addEventListener("click", async () => {                              // v7.5: the grade explained from its terms
        let ex = $(".grade-why", box);
        if (ex) { ex.remove(); return; }
        if (!messageId) return;
        try {
          const r = await api(`/api/messages/${messageId}/eval`);
          const e = (r && r.explain) || {};
          ex = el("div", "grade-why");
          ex.appendChild(el("div", "small", e.grade ? `Score ${e.score} / 100 → grade ${e.grade} (${e.scale})` : (e.note || "No grade")));
          const ul = el("ul");
          (e.terms || []).forEach(t => { const li = el("li", t.points > 0 ? "plus" : "minus"); li.appendChild(el("b", null, `${t.points > 0 ? "+" : ""}${t.points}`)); li.appendChild(document.createTextNode(` ${t.term}: ${t.why}`)); ul.appendChild(li); });
          if (!(e.terms || []).length && e.grade) ul.appendChild(el("li", "plus", "nothing was deducted"));
          ex.appendChild(ul); box.appendChild(ex);
        } catch (err) { UI.error(err, "Couldn't Load the Grade"); }
      });
      box.appendChild(g);
    }
    const parts = [];
    if (blocking) parts.push(`${blocking} blocking`); if (warns) parts.push(`${warns} warning${warns === 1 ? "" : "s"}`); if (notes) parts.push(`${notes} note${notes === 1 ? "" : "s"}`);
    const off = ev.modes && ev.modes.thinking === "off";
    const label = el("button", "crit-toggle" + (off ? " crit-off" : blocking ? " bad" : warns ? " warn" : ""), off ? "Not checked" : (parts.length ? `Critique: ${parts.join(", ")}` : "Critique: clean")); label.type = "button";
    if (off) label.title = "Thinking was off for this answer: no critic read it and it has no grade. The sliders button in the chat bar turns it on.";
    if (blocking && !off && ev.modes && ev.modes.thinking === "check") label.title = "Found by the deterministic critics; nothing was re-run (Check). Thinking would have run a repair.";
    if (ev.repaired) label.textContent += " · repaired"; if (ev.fixed) label.title = `${ev.fixed} finding${ev.fixed === 1 ? "" : "s"} fixed by the repair run`;
    box.appendChild(label);
    if (ev.critic_score !== null && ev.critic_score !== undefined) { const m = el("span", "muted small", `model critic ${Math.round(Number(ev.critic_score) * 100)}%`); box.appendChild(m); }
    if (findings.length) {
      const list = el("ul", "crit-list hidden");
      findings.forEach(f => {
        const li = el("li", `crit-${f.severity}` + (f.disputed ? " disputed" : "")); li.appendChild(el("span", "crit-tag", SEV_WORD[f.severity] || f.severity)); li.appendChild(el("span", "crit-who", CRITIC_WORD[f.critic] || f.critic)); li.appendChild(document.createTextNode(" " + f.text));
        if (messageId && f.severity !== "info" && !f.disputed) {                 // v7.5: "this finding is wrong"
          const btn = el("button", "link tiny dispute", "wrong?"); btn.type = "button"; btn.title = "Tell the critics this finding is wrong: it stops counting for the grade and the admin sees which critics are noisy";
          btn.addEventListener("click", async () => {
            try {
              const r = await api(`/api/messages/${messageId}/findings/dispute`, { method: "POST", body: { code: f.code, text: f.text || "" } });
              li.classList.add("disputed"); btn.remove(); f.disputed = true;
              if (r && r.grade) { const g = $(".grade", box); if (g) { g.textContent = r.grade; g.className = `grade g-${r.grade}`; } }
              UI.toast("Noted: this finding no longer counts");
            } catch (err) { UI.error(err, "Couldn't Record That"); }
          });
          li.appendChild(btn);
        }
        list.appendChild(li);
      });
      if (ev.changes && ((ev.changes.fixed || []).length || (ev.changes.new || []).length)) {
        const ch = el("li", "crit-changes"); ch.appendChild(el("span", "crit-tag", "repair"));
        ch.appendChild(document.createTextNode(` fixed: ${(ev.changes.fixed || []).join("; ") || "—"}${(ev.changes.new || []).length ? ` · new: ${ev.changes.new.join("; ")}` : ""} · ${ev.changes.draft_chars} → ${ev.changes.repaired_chars} characters`));
        list.appendChild(ch);
      }
      if (ev.repair_rejected) { const rj = el("li", "crit-warn"); rj.appendChild(el("span", "crit-tag", "repair")); rj.appendChild(document.createTextNode(` the repair was not taken: ${ev.repair_rejected}`)); list.appendChild(rj); }
      box.appendChild(list);
      label.addEventListener("click", () => { list.classList.toggle("hidden"); label.classList.toggle("on"); });
    } else label.disabled = true;
    if (messageId && !$(".skill-save", box)) {
      const wand = el("button", "icon-btn tiny skill-save"); wand.type = "button"; wand.title = "Save this answer as a skill"; wand.setAttribute("aria-label", wand.title); wand.appendChild(UI.icon("wand-sparkles", "sm"));
      wand.addEventListener("click", () => SKILLS.saveFromMessage(messageId)); box.appendChild(wand);
    }
    if (state.user && state.user.is_admin && messageId) {
      const star = el("button", "icon-btn tiny promote"); star.type = "button"; star.title = "Make this answer a golden regression case (admin)"; star.setAttribute("aria-label", star.title); star.appendChild(UI.icon("star", "sm"));
      star.addEventListener("click", async () => { try { const r = await api("/api/admin/eval/promote", { method: "POST", body: { message_id: messageId } }); star.classList.add("on"); UI.toast(`Golden case #${r.case_id}`); } catch (err) { UI.error(err, "Couldn't Promote"); } });
      box.appendChild(star);
    }
  }

  // ------------------------------------------------------------- charts --
  const liveCharts = new Set(), chartSpecs = new WeakMap();
  window.addEventListener("resize", () => liveCharts.forEach(c => { try { c.resize(); } catch (_) { /* disposed */ } }));
  // the app follows the system appearance: when it changes, every live chart and diagram is drawn again in the new theme
  UI.theme.onChange(() => {
    liveCharts.forEach(c => { const spec = chartSpecs.get(c); if (!spec) return; try { c.setOption(chartOption(spec), true); } catch (_) { /* disposed */ } });
    mermaidReady = null;
    $$(".chart.diagram .mermaid-out, .viewer-body .mermaid-out").forEach(out => { const code = out.dataset.code; if (code) renderMermaid(out, code); });
  });

  function chartOption(spec) {
    // The figure caption already shows the title and our buttons replace the toolbox.
    const opt = window.daaChartOption(spec);
    if (REDUCED) opt.animation = false;
    const shift = opt.title ? 26 : 0;
    opt.title = undefined; opt.toolbox = undefined;
    if (shift) {
      if (opt.grid && typeof opt.grid.top === "number") opt.grid.top -= shift;
      if (opt.legend && typeof opt.legend.top === "number") opt.legend.top -= shift;
      (Array.isArray(opt.series) ? opt.series : []).forEach(sr => { if (typeof sr.top === "number" && ["treemap", "sankey", "funnel"].includes(sr.type)) sr.top -= shift; });
    }
    return opt;
  }
  function mountChart(container, spec) {
    if (typeof echarts === "undefined" || typeof window.daaChartOption !== "function") return null;
    const ch = echarts.init(container, null, { renderer: "canvas" });
    try { ch.setOption(chartOption(spec)); } catch (err) { container.textContent = `Could not draw this chart: ${err.message}`; return null; }
    liveCharts.add(ch); chartSpecs.set(ch, spec);
    return ch;
  }
  function resizeChartsSoon() {
    const go = () => liveCharts.forEach(c => { try { c.resize(); } catch (_) { /* disposed */ } });
    requestAnimationFrame(go); setTimeout(go, 260); setTimeout(go, 600);
  }
  PRESENT.onResize(() => liveCharts.forEach(c => { try { c.resize(); } catch (_) { /* disposed */ } }));   // containers, not only the window
  function chartPngUrl(ch, spec) {
    const st = spec && Array.isArray(spec.style) ? spec.style : [];
    const dark = st.includes("dark") || (!st.includes("light") && window.daaChartTheme === "dark");
    const bg = st.includes("transparent") ? "rgba(0,0,0,0)" : dark ? "#1C1C1E" : "#FFFFFF";
    return ch.getDataURL({ type: "png", pixelRatio: 2, backgroundColor: bg });
  }
  function fileSlug(t) { return String(t || "chart").replace(/[^\w-]+/g, "_").slice(0, 60); }

  function addChart(node, spec) {
    const fig = $("#tpl-chart").content.firstElementChild.cloneNode(true);
    $(".chart-title", fig).textContent = spec.title || "Chart";
    $(".chart-note", fig).textContent = spec.note || "";
    $(".charts", node).appendChild(fig);
    const box = $(".echart", fig);
    const st = Array.isArray(spec.style) ? spec.style : [];
    if (st.includes("square")) fig.classList.add("chart-square");
    if (st.includes("wide")) fig.classList.add("chart-wide");
    if (st.includes("dark")) fig.classList.add("chart-dark");
    if (st.includes("light")) fig.classList.add("chart-light");
    PRESENT.applyChartLayout(fig, spec);                           // the height this chart needs (server layout contract)
    const ch = mountChart(box, spec);
    if (!ch) { $(".chart-note", fig).textContent = "Chart library not loaded; the data is in the answer."; return; }
    $(".png", fig).addEventListener("click", () => { const a = el("a"); a.href = chartPngUrl(ch, spec); a.download = `${fileSlug(spec.title)}.png`; a.click(); });
    $(".expand", fig).addEventListener("click", () => openViewer({ kind: "chart", title: spec.title || "Chart", spec }));
  }

  // ------------------------------------------------------ profile summary --
  function addProfileCard(node, p) {
    const card = el("details", "query profile-card");
    const fc = p.finding_counts || {};
    const sev = fc.critical ? "bad" : fc.high ? "warn" : "ok";
    const sum = el("summary"); sum.innerHTML = `<span class="q-status ds">Profiled</span><span class="q-purpose">${esc(p.table || "table")}</span>` +
      `<span class="q-meta">${fc.critical || 0} critical · ${fc.high || 0} high · ${fc.medium || 0} medium</span>`;
    sum.querySelector(".q-status").classList.add(sev === "bad" ? "bad" : sev === "warn" ? "warn" : "ds");
    card.appendChild(sum);
    const body = el("div", "q-body");
    const ul = el("ul", "profile-top");
    (p.top || []).forEach(f => { const li = el("li"); li.innerHTML = `<span class="sev sev-${esc(f.severity)}">${esc(f.severity)}</span> ${esc(f.what || "")}`; ul.appendChild(li); });
    body.appendChild(ul);
    if (p.datasets && Object.keys(p.datasets).length) body.appendChild(el("p", "q-note", "Datasets: " + Object.values(p.datasets).join(", ")));
    card.appendChild(body);
    $(".queries", node).appendChild(card);
  }

  // ------------------------------------------- query cards left "Running" --
  function sweepRunningCards(node, why) {
    $$(".q-status.run", node).forEach(st => {
      const card = st.closest("details") || st.parentElement;
      st.textContent = "No result"; st.className = "q-status warn2";
      const meta = card && $(".q-meta", card); if (meta) meta.textContent = why;
    });
  }

  // ------------------------------------------------- clarification panel --
  // A question set is shown above the composer. live=true: the run is waiting inside ask_user (bounded); answers
  // posted now continue the same run. live=false (run over, page reloaded, or the wait expired): answers are sent
  // as the next message and the session resumes.
  const clarify = { set: null, live: false, conversationId: null, timer: null, deadline: 0 };
  const cpanel = $("#clarify");
  function showClarify(ev, conversationId) {
    // the same set shown again (a replayed stream, a corrected set id): keep what the person already picked
    const keep = (clarify.set && clarify.set.set_id === ev.set_id && !cpanel.classList.contains("hidden") ? collectAnswers() : null) || (clarify.drafts && clarify.drafts[ev.set_id]) || null;
    clarify.set = { set_id: ev.set_id, source: ev.source || "claude", questions: ev.questions || [], origin: ev.origin || null, intro: ev.intro || "" };
    // v7.9: the deadline is the server's (the tool's own clock), so a replayed or late-shown set counts down correctly
    const serverDeadline = ev.deadline ? Number(ev.deadline) * 1000 : 0;
    clarify.deadline = ev.live ? (serverDeadline || (ev.wait_sec ? Date.now() + ev.wait_sec * 1000 : 0)) : 0;
    clarify.live = !!ev.live && clarify.deadline > Date.now();
    clarify.conversationId = conversationId;
    clarify.sending = false;
    renderClarify(keep);
    cpanel.classList.remove("hidden", "sent");
    clearInterval(clarify.timer);
    if (clarify.live) {
      clarify.timer = setInterval(() => {
        const left = Math.max(0, Math.round((clarify.deadline - Date.now()) / 1000));
        $(".clarify-wait", cpanel).textContent = left > 0 ? `answer within ${fmtDuration(left)} to continue this run` : "the run moved on; your answers go into the next message";
        if (left <= 0) { clarify.live = false; clearInterval(clarify.timer); }
      }, 1000);
    }
    $(".clarify-wait", cpanel).textContent = clarify.live ? `answer within ${fmtDuration(Math.round((clarify.deadline - Date.now()) / 1000))} to continue this run` : "";
    if (!keep) cpanel.scrollIntoView({ block: "nearest" });
  }
  function hideClarify() { cpanel.classList.add("hidden"); clearInterval(clarify.timer); clarify.set = null; }
  function clarifyDeferred(setId) {
    // Claude finished the turn with the questions still open: keep the panel, answers go into the next message
    if (clarify.set && clarify.set.set_id === setId) { clarify.live = false; clearInterval(clarify.timer); $(".clarify-wait", cpanel).textContent = "your answers will be sent as the next message"; }
  }
  function clarifyResolved(setId, answered) {
    if (clarify.drafts) delete clarify.drafts[setId];
    if (clarify.set && clarify.set.set_id === setId) {
      clearInterval(clarify.timer);
      cpanel.classList.add("sent"); $(".clarify-wait", cpanel).textContent = answered ? "answers received — continuing" : "skipped — continuing with the recommendations";
      setTimeout(() => { if (clarify.set && clarify.set.set_id === setId) hideClarify(); }, 2500);
    }
  }
  function renderClarify(keep) {
    const set = clarify.set; if (!set) return;
    $(".clarify-title", cpanel).textContent = set.source === "intake" ? "Before I start" : "A question before I continue";
    // a fresh body each time: the carousel hangs its listeners on it, and they must not pile up set after set
    const oldBody = $(".clarify-body", cpanel); const body = el("div", "clarify-body"); oldBody.replaceWith(body);
    const oldNav = $(".clarify-nav", cpanel); if (oldNav) oldNav.remove();
    const kept = new Map((keep || []).map(a => [a.id, a]));
    set.questions.forEach((q, qi) => {
      const wrap = el("div", "clarify-q"); wrap.dataset.qid = q.id;
      wrap.appendChild(el("p", "q-text", `${qi + 1}. ${q.question}`));
      if (q.why) wrap.appendChild(el("p", "q-why", q.why));
      const opts = el("div", "clarify-opts");
      const k = kept.get(q.id);
      q.options.forEach(o => {
        const lab = el("label", "clarify-opt");
        const inp = el("input"); inp.type = q.multi ? "checkbox" : "radio"; inp.name = `cq-${q.id}`; inp.value = o.key; inp.checked = k ? (k.choice || []).includes(o.key) : !!o.recommended;
        if (inp.checked) lab.classList.add("on");
        inp.addEventListener("change", () => { $$(`input[name="cq-${q.id}"]`, wrap).forEach(i => i.closest("label").classList.toggle("on", i.checked)); });
        lab.appendChild(inp); lab.appendChild(el("span", "key", o.key + ".")); lab.appendChild(el("span", null, o.text));
        if (o.recommended) lab.appendChild(el("span", "rec", "recommended"));
        opts.appendChild(lab);
      });
      wrap.appendChild(opts);
      if (q.allow_other !== false) {
        const other = el("div", "clarify-other"); const oi = el("input"); oi.type = "text"; oi.placeholder = "Other / add a note…"; oi.maxLength = 1000; oi.dataset.other = q.id; if (k && k.other) oi.value = k.other;
        // a note goes with the pick (the agent reads "B. time_key — other: …"); typing no longer clears the option
        other.appendChild(oi); wrap.appendChild(other);
      }
      if (q.recommendation) wrap.appendChild(el("p", "clarify-rec", `If unanswered: ${q.recommendation}`));
      body.appendChild(wrap);
    });
    $(".clarify-note", cpanel).textContent = set.source === "intake" ? "Nothing has been run yet." : (clarify.live ? "Answers sent now continue the running analysis." : "You can also just type a reply below.");
    // what is picked so far survives the set being shown again (a chat re-opened while the tool waits, a replayed stream)
    clarify.drafts = clarify.drafts || {};
    const remember = () => { clarify.drafts[set.set_id] = collectAnswers(); };
    body.addEventListener("change", remember); body.addEventListener("input", remember);
    PRESENT.carousel(cpanel);                                      // one question at a time
  }
  function collectAnswers() {
    const set = clarify.set; if (!set) return [];
    return set.questions.map(q => {
      const wrap = $(`.clarify-q[data-qid="${CSS.escape(q.id)}"]`, cpanel);
      const choice = $$(`input[name="cq-${q.id}"]:checked`, wrap).map(i => i.value);
      const otherEl = $(`input[data-other="${CSS.escape(q.id)}"]`, wrap);
      return { id: q.id, choice, other: otherEl ? otherEl.value.trim() : "" };
    }).filter(a => a.choice.length || a.other);
  }
  async function submitClarify(mode) {
    const set = clarify.set; if (!set || clarify.sending) return;
    const cid = clarify.conversationId || (state.current && state.current.conversation_id);
    let answers = mode === "skip" ? [] : collectAnswers();
    if (mode === "recommend") answers = set.questions.map(q => ({ id: q.id, choice: q.options.filter(o => o.recommended).map(o => o.key).slice(0, 1), other: "" })).filter(a => a.choice.length);
    if (mode === "send" && !answers.length) { $(".clarify-note", cpanel).textContent = "Pick an option (or type in Other) first."; return; }
    const btns = $$("button", cpanel); btns.forEach(b => b.disabled = true); clarify.sending = true;
    const sendBtn = $(".clarify-send", cpanel); UI.setLabel(sendBtn, mode === "skip" ? "Skipping…" : "Sending…");
    let res;
    try {
      res = await api(`/api/conversations/${cid}/questions/${set.set_id}/answers`, { method: "POST", body: { answers, skipped: mode === "skip" } });
    } catch (err) {
      btns.forEach(b => b.disabled = false); clarify.sending = false; UI.setLabel(sendBtn, "Send Answers");
      $(".clarify-note", cpanel).textContent = /no longer open/i.test(err.message) ? "These questions are no longer open (the agent moved on). Type your answer below instead." : err.message;
      return;
    }
    btns.forEach(b => b.disabled = false); clarify.sending = false; UI.setLabel(sendBtn, "Send Answers");
    if (clarify.drafts) delete clarify.drafts[set.set_id];
    // an intake question carries an action: attach, resend (possibly on another environment), cancel
    const chosen = (res.set && res.set.answers || []).map(a => ({ q: set.questions.find(x => x.id === a.id), key: (a.choice || [])[0] })).filter(x => x.q && x.key);
    const actions = chosen.map(x => (x.q.options.find(o => o.key === x.key) || {}).action).filter(Boolean);
    if (set.source === "intake" || actions.length) { await runIntakeActions(set, actions, mode === "skip"); return; }
    if (res.picked_up) { clarifyResolved(set.set_id, mode !== "skip"); return; }          // the waiting tool reads them: the run continues
    if (mode === "skip") { hideClarify(); return; }                                          // the run moved on with its recommendations
    // the run has moved on: the answers go in as the next message -- now, or as soon as the run ends
    const text = `Answers to your questions:\n${res.answers_text}`;
    const sameChat = state.current && state.current.conversation_id === cid;
    if (res.run_running && (state.busy || !sameChat)) {
      clarify.queued = { conversationId: cid, set_id: set.set_id, text };
      clearInterval(clarify.timer); cpanel.classList.add("sent"); btns.forEach(b => b.disabled = true); UI.setLabel(sendBtn, "Saved");
      $(".clarify-wait", cpanel).textContent = "saved — sent to the agent as soon as it finishes this step";
      $(".clarify-note", cpanel).textContent = "The agent had already moved on; it wraps up what it has and then continues with your answers.";
      setTimeout(() => { if (clarify.set && clarify.set.set_id === set.set_id) hideClarify(); }, 4000);
      return;
    }
    hideClarify();
    if (!state.busy && sameChat) await ask(text, { answersFor: set.set_id });
    else clarify.queued = { conversationId: cid, set_id: set.set_id, text };
  }
  // v7.9: answers that waited for the run to end (or for the chat to be open again) are sent as the next message
  async function flushQueuedAnswers() {
    const q = clarify.queued; if (!q || state.busy || !state.current || state.current.conversation_id !== q.conversationId) return;
    clarify.queued = null; hideClarify();
    await ask(q.text, { answersFor: q.set_id });
  }
  async function runIntakeActions(set, actions, skipped) {
    const origin = set.origin || {};
    const act = actions[0] || (skipped ? { type: "cancel" } : { type: "resend" });
    if (act.type === "cancel") { hideClarify(); return; }
    if (act.type === "attach") {
      hideClarify();
      state.answersFor = set.set_id;
      if (origin.question) { qInput.value = origin.question; autosize(); }
      $("#composer-hint").textContent = "Attach the file, then press Enter to run the question with it.";
      $("#file-input").click();
      return;
    }
    if (act.type === "resend") {
      if (act.env && act.db) { state.env = act.env; state.db = act.db; renderPickers(); }
      hideClarify();
      const q = (origin.question || "").trim();
      const text = q + (act.note ? `\n\n(${act.note})` : "");
      if (!state.busy && text) await ask(text, { answersFor: set.set_id });
    }
    // v7.6: a guessed skill match -- run it explicitly, or ask the same question with skill matching off
    if (act.type === "run_skill") {
      hideClarify();
      const q = (origin.question || "").trim();
      if (!state.busy && q) await ask(q, { answersFor: set.set_id, skill: { skill_id: act.skill_id, params: act.params || {}, name: act.name || "skill", kind: act.kind || "skill" } });
    }
    if (act.type === "plain") {
      hideClarify();
      const q = (origin.question || "").trim();
      if (!state.busy && q) await ask(q, { answersFor: set.set_id, noSkill: true });
    }
  }
  $(".clarify-send", cpanel).addEventListener("click", () => submitClarify("send"));
  $(".clarify-recommend", cpanel).addEventListener("click", () => submitClarify("recommend"));
  $(".clarify-skip", cpanel).addEventListener("click", () => submitClarify("skip"));

  // ----------------------------------------------------------- diagrams --
  let mermaidReady = null;
  function loadMermaid() {
    if (mermaidReady) return mermaidReady;
    mermaidReady = new Promise((resolve, reject) => {
      if (window.mermaid) { resolve(window.mermaid); return; }
      const sc = document.createElement("script"); sc.src = "/static/vendor/mermaid.min.js";
      sc.onload = () => resolve(window.mermaid); sc.onerror = () => reject(new Error("Diagram library not loaded"));
      document.head.appendChild(sc);
    }).then(m => {
      const dark = window.daaChartTheme === "dark";
      m.initialize({ startOnLoad: false, securityLevel: "strict", theme: "base", fontFamily: "-apple-system, BlinkMacSystemFont, 'SF Pro Text', Inter, 'Segoe UI', system-ui, Helvetica, Arial, sans-serif",
        themeVariables: dark
          ? { darkMode: true, background: "#1C1C1E", primaryColor: "#1D3557", primaryBorderColor: "#0A84FF", primaryTextColor: "#F5F5F7", lineColor: "#98989D", secondaryColor: "#2C2C2E", secondaryBorderColor: "#48484A", secondaryTextColor: "#F5F5F7", tertiaryColor: "#1C1C1E", tertiaryBorderColor: "#3A3A3C", tertiaryTextColor: "#F5F5F7", textColor: "#F5F5F7", noteBkgColor: "#3A3A3C", noteTextColor: "#F5F5F7", noteBorderColor: "#48484A", fontSize: "13px" }
          : { background: "#FFFFFF", primaryColor: "#E5F1FD", primaryBorderColor: "#0071E3", primaryTextColor: "#1D1D1F", lineColor: "#8E8E93", secondaryColor: "#F2F2F7", secondaryBorderColor: "#D1D1D6", secondaryTextColor: "#1D1D1F", tertiaryColor: "#FFFFFF", tertiaryBorderColor: "#E5E5EA", tertiaryTextColor: "#1D1D1F", textColor: "#1D1D1F", noteBkgColor: "#FFF8E1", noteTextColor: "#1D1D1F", noteBorderColor: "#FFCC00", fontSize: "13px" } });
      return m;
    });
    return mermaidReady;
  }
  let diagramSeq = 0;
  async function renderMermaid(target, code) {
    target.innerHTML = ""; target.dataset.code = code;
    try {
      const m = await loadMermaid();
      const { svg } = await m.render(`daa-dg-${++diagramSeq}`, code);
      target.innerHTML = svg;                    // mermaid strict mode sanitises the SVG
      return target.querySelector("svg");
    } catch (err) {
      target.innerHTML = ""; const e = el("div", "diagram-error", `Could not draw the diagram: ${String(err.message || err).slice(0, 200)}`); target.appendChild(e);
      return null;
    }
  }
  function svgBlob(svgEl) {
    const clone = svgEl.cloneNode(true);
    if (!clone.getAttribute("xmlns")) clone.setAttribute("xmlns", "http://www.w3.org/2000/svg");
    return new Blob(['<?xml version="1.0" encoding="UTF-8"?>\n' + clone.outerHTML], { type: "image/svg+xml;charset=utf-8" });
  }
  function downloadBlob(blob, name) { const a = el("a"); a.href = URL.createObjectURL(blob); a.download = name; a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 2000); }
  function svgToPng(svgEl, name) {
    const box = svgEl.getBoundingClientRect(); const scale = 2;
    const w = Math.max(200, Math.ceil(box.width)), h = Math.max(120, Math.ceil(box.height));
    const img = new Image(); const url = URL.createObjectURL(svgBlob(svgEl));
    img.onload = () => {
      const c = document.createElement("canvas"); c.width = w * scale; c.height = h * scale;
      const ctx = c.getContext("2d"); ctx.fillStyle = window.daaChartTheme === "dark" ? "#1C1C1E" : "#FFFFFF"; ctx.fillRect(0, 0, c.width, c.height); ctx.drawImage(img, 0, 0, c.width, c.height);
      URL.revokeObjectURL(url); c.toBlob(b => downloadBlob(b, name), "image/png");
    };
    img.src = url;
  }

  function addDiagram(node, d) {
    const fig = $("#tpl-diagram").content.firstElementChild.cloneNode(true);
    $(".chart-title", fig).textContent = d.title || "Diagram";
    $(".q-sql", fig).textContent = d.code || "";
    $(".charts", node).appendChild(fig);
    const out = $(".mermaid-out", fig);
    renderMermaid(out, d.code || "").then(svg => {
      if (!svg) { $(".svg", fig).disabled = true; $(".png", fig).disabled = true; return; }
      $(".svg", fig).addEventListener("click", () => { const cur = out.querySelector("svg"); if (cur) downloadBlob(svgBlob(cur), `${fileSlug(d.title || "diagram")}.svg`); });
      $(".png", fig).addEventListener("click", () => { const cur = out.querySelector("svg"); if (cur) svgToPng(cur, `${fileSlug(d.title || "diagram")}.png`); });
    });
    $(".expand", fig).addEventListener("click", () => openViewer({ kind: "diagram", title: d.title || "Diagram", code: d.code }));
  }

  // -------------------------------------------------------------- viewer --
  let viewerChart = null;
  function openViewer(item) {
    const v = $("#viewer"), body = $("#viewer-body"), dl = $("#viewer-download"), nt = $("#viewer-newtab");
    if (viewerChart) { liveCharts.delete(viewerChart); viewerChart.dispose(); viewerChart = null; }
    body.innerHTML = ""; dl.classList.add("hidden"); dl.removeAttribute("href"); nt.classList.add("hidden"); nt.removeAttribute("href");
    $("#viewer-title").textContent = item.title || "";
    $("#view-app").classList.add("viewer-open"); v.classList.remove("hidden");
    if (item.kind === "chart") {
      const wrap = el("div", "echart-wrap"), box = el("div", "echart"); wrap.appendChild(box); body.appendChild(wrap);
      requestAnimationFrame(() => { viewerChart = mountChart(box, item.spec); if (viewerChart) { dl.classList.remove("hidden"); dl.textContent = "Download PNG"; dl.href = "#"; dl.download = `${fileSlug(item.spec.title)}.png`; dl.onclick = (e) => { e.preventDefault(); const a = el("a"); a.href = chartPngUrl(viewerChart, item.spec); a.download = dl.download; a.click(); }; } });
    } else if (item.kind === "diagram") {
      const out = el("div", "mermaid-out"); body.appendChild(out);
      renderMermaid(out, item.code || "").then(svg => { if (svg) { dl.classList.remove("hidden"); dl.textContent = "Download SVG"; dl.href = "#"; dl.onclick = (e) => { e.preventDefault(); const cur = out.querySelector("svg"); if (cur) downloadBlob(svgBlob(cur), `${fileSlug(item.title)}.svg`); }; } });
    } else if (item.kind === "file") {
      const f = item.file;
      dl.classList.remove("hidden"); dl.textContent = "Download"; dl.href = f.download_url || `/api/files/${f.file_id}`; dl.download = f.file_name; dl.onclick = null;
      if (NEWTAB_KINDS.includes(f.kind)) { nt.classList.remove("hidden"); nt.href = inlineUrl(f); }
      const note = el("p", "muted", "Loading preview…"); body.appendChild(note);
      api(`/api/files/${f.file_id}/preview-url`).then(p => {
        body.innerHTML = "";
        if (p.mode === "image") { const img = el("img"); img.src = p.url; img.alt = f.file_name; img.onerror = () => img.replaceWith(el("p", "muted", "Preview not available: the image is no longer on the server.")); body.appendChild(img); return; }
        const fr = el("iframe"); fr.setAttribute("referrerpolicy", "no-referrer"); fr.title = f.file_name;
        if (f.kind === "html") fr.classList.add("visual-frame");
        if (p.mode === "native") {
          // Our own PDF in the browser's viewer: the viewer plugin refuses to run inside a sandboxed frame.
          fr.src = p.url;
        } else {
          // Generated HTML/SVG runs in an opaque origin (no allow-same-origin) plus the server's sandbox CSP.
          // The session cookie is not sent from an opaque origin, so the URL carries a short-lived preview token.
          fr.setAttribute("sandbox", "allow-scripts allow-downloads"); fr.src = p.url;
        }
        body.appendChild(fr);
      }).catch(err => { note.textContent = `Preview not available: ${err.message}`; });
    }
    resizeChartsSoon();
  }
  function closeViewer() {
    if ($("#viewer").classList.contains("hidden")) return;
    if (viewerChart) { liveCharts.delete(viewerChart); viewerChart.dispose(); viewerChart = null; }
    $("#viewer-body").innerHTML = ""; $("#viewer").classList.add("hidden"); $("#view-app").classList.remove("viewer-open");
    resizeChartsSoon();
  }
  $("#viewer-close").addEventListener("click", closeViewer);
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeViewer(); });

  // ---- viewer sizing: drag the left edge, step buttons, full screen (v5.5) ----
  const VIEWER_MIN = 360, VIEWER_EDGE = 48;        // narrower than MIN closes nothing; within EDGE of the window's left = full screen
  const viewerSize = {
    app: $("#view-app"), width: 0, full: false,
    load() { try { const w = Number(localStorage.getItem("daa.viewer.w")); if (w >= VIEWER_MIN) this.width = w; this.full = localStorage.getItem("daa.viewer.full") === "1"; } catch (_) { /* storage blocked */ } this.apply(false); },
    save() { try { if (this.width) localStorage.setItem("daa.viewer.w", String(Math.round(this.width))); localStorage.setItem("daa.viewer.full", this.full ? "1" : "0"); } catch (_) { /* ignore */ } },
    max() { return Math.max(VIEWER_MIN, window.innerWidth - 40); },
    apply(animate = true) {
      const app = this.app;
      if (this.width) { app.style.setProperty("--viewer-w", `${Math.min(this.width, this.max())}px`); app.classList.add("viewer-sized"); }
      app.classList.toggle("viewer-full", this.full);
      const fb = $("#viewer-full"); if (fb) { fb.textContent = this.full ? "Restore" : "Full Screen"; fb.title = this.full ? "Back to the side panel (Alt+Enter)" : "Fill the whole window (Alt+Enter)"; }
      $("#viewer-grip").setAttribute("aria-valuenow", String(Math.round(this.full ? window.innerWidth : (this.width || 0))));
      if (animate) resizeChartsSoon();
    },
    set(w, persist = true) {
      this.full = w >= window.innerWidth - VIEWER_EDGE;
      if (!this.full) this.width = Math.max(VIEWER_MIN, Math.min(w, this.max()));   // full screen keeps the last panel width for Restore
      else if (!this.width) this.width = Math.min(720, this.max());
      this.apply(); if (persist) this.save();
    },
    toggleFull() { this.full = !this.full; if (!this.width) this.width = Math.min(720, this.max()); this.apply(); this.save(); },
    step(delta) {    // delta > 0 widens (the panel grows leftwards), delta < 0 narrows
      if (this.full) { if (delta < 0) { this.full = false; this.apply(); this.save(); } return; }
      this.set((this.width || $("#viewer").getBoundingClientRect().width) + delta);
    },
  };
  (function wireViewerSizing() {
    const grip = $("#viewer-grip"); let drag = null, raf = 0;
    grip.addEventListener("pointerdown", (e) => {
      if (e.button !== 0) return;
      drag = { startX: e.clientX, startW: $("#viewer").getBoundingClientRect().width };
      viewerSize.app.classList.add("viewer-resizing"); grip.setPointerCapture(e.pointerId); e.preventDefault();
    });
    grip.addEventListener("pointermove", (e) => {
      if (!drag) return;
      const w = drag.startW + (drag.startX - e.clientX);          // moving left (smaller clientX) widens
      if (raf) cancelAnimationFrame(raf);
      raf = requestAnimationFrame(() => { viewerSize.set(w, false); raf = 0; });
    });
    const end = (e) => { if (!drag) return; if (viewerSize.full && drag.startW < window.innerWidth - VIEWER_EDGE) viewerSize.width = Math.max(VIEWER_MIN, drag.startW); drag = null; viewerSize.app.classList.remove("viewer-resizing"); try { grip.releasePointerCapture(e.pointerId); } catch (_) { /* already released */ } viewerSize.save(); resizeChartsSoon(); };
    grip.addEventListener("pointerup", end); grip.addEventListener("pointercancel", end);
    grip.addEventListener("dblclick", () => viewerSize.toggleFull());
    grip.addEventListener("keydown", (e) => { if (e.key === "ArrowLeft") { viewerSize.step(60); e.preventDefault(); } else if (e.key === "ArrowRight") { viewerSize.step(-60); e.preventDefault(); } else if (e.key === "Enter") { viewerSize.toggleFull(); e.preventDefault(); } });
    $("#viewer-full").addEventListener("click", () => viewerSize.toggleFull());
    $("#viewer-widen").addEventListener("click", () => viewerSize.step(120));
    $("#viewer-narrow").addEventListener("click", () => viewerSize.step(-120));
    document.addEventListener("keydown", (e) => {
      if (!e.altKey || $("#viewer").classList.contains("hidden")) return;
      if (e.key === "ArrowLeft") { viewerSize.step(120); e.preventDefault(); } else if (e.key === "ArrowRight") { viewerSize.step(-120); e.preventDefault(); } else if (e.key === "Enter") { viewerSize.toggleFull(); e.preventDefault(); }
    });
    window.addEventListener("resize", () => { if (viewerSize.width) viewerSize.apply(false); });
    viewerSize.load();
  })();

  // ----------------------------------------------------------- datasets --
  function addDatasetCard(node, ds) {
    const card = $("#tpl-query").content.firstElementChild.cloneNode(true);
    card.classList.add("dataset");
    $(".q-status", card).textContent = ds.kind === "analyze" ? "Analysed" : ds.kind === "document" ? "From document" : "Extracted"; $(".q-status", card).className = "q-status ds";
    $(".q-purpose", card).textContent = `${ds.name}` + (ds.purpose ? ` — ${ds.purpose}` : "");
    $(".q-meta", card).textContent = `${fmt(ds.row_count || 0)} row${ds.row_count === 1 ? "" : "s"}${ds.truncated ? " (capped)" : ""} × ${(ds.columns || []).length} columns` + (ds.elapsed_ms ? `, ${fmt(ds.elapsed_ms)} ms` : "");
    $(".q-sql-label", card).textContent = ds.kind === "analyze" ? "DuckDB SQL (working data, kept on the server for this conversation only)" : ds.kind === "document" ? "Source (working data, kept on the server for this conversation only)" : "SQL (working data, kept on the server for this conversation only)";
    $(".q-sql", card).textContent = ds.sql || ds.source || (ds.purpose || "");
    $(".copy", card).addEventListener("click", (e) => { const btn = e.currentTarget; navigator.clipboard.writeText(ds.sql || "").then(() => { UI.setLabel(btn, "Copied"); setTimeout(() => UI.setLabel(btn, "Copy SQL"), 1500); }); });
    $(".queries", node).appendChild(card);
    return card;
  }

  function renderFileStrip(box, files, messages) {
    if (!files || !files.length) return;
    const shown = new Set((messages || []).flatMap(m => (m.files || []).map(f => Number(f.file_id))));
    const orphans = files.filter(f => !shown.has(Number(f.file_id)));
    if (!orphans.length) return;
    const d = el("details", "dataset-strip"); d.open = true;
    d.appendChild(el("summary", null, `${orphans.length} requested file${orphans.length === 1 ? "" : "s"} from an interrupted answer`));
    const wrap = el("div", "files"); wrap.style.marginTop = "8px";
    for (const f of orphans) wrap.appendChild(fileCard(f, `${fmtBytes(f.size_bytes || 0)}${f.created_at ? " · " + String(f.created_at).slice(0, 16) : ""} · download`));
    d.appendChild(wrap); box.appendChild(d);
  }

  // -------------------------------------------------------------- files --
  const PREVIEW_KINDS = ["html", "png", "jpeg", "jpg", "svg", "pdf", "xlsx", "docx", "csv", "txt", "md", "sql", "json"];
  const NEWTAB_KINDS = ["html", "pdf", "svg", "png", "jpeg", "jpg", "webp", "gif"];   // the browser shows these natively in a tab
  function inlineUrl(f) { return `/api/files/${f.file_id}?inline=1`; }
  function fileCard(f, meta) {
    const card = $("#tpl-file").content.firstElementChild.cloneNode(true);
    const a = $(".file-main", card);
    a.href = f.download_url || `/api/files/${f.file_id}`;
    $(".file-kind", card).textContent = (f.kind || "file").toUpperCase(); $(".file-kind", card).dataset.kind = f.kind || "";
    $(".file-name", card).textContent = f.file_name; $(".file-meta", card).textContent = meta || `${fmtBytes(f.size_bytes || 0)} · ${f.kind === "docx" ? "Word document · download" : "download"}`;
    if (f.available === false) {                        // the row exists, the file does not (data folder lost / moved)
      $(".file-meta", card).textContent = "no longer on the server — ask for it to be generated again";
      card.classList.add("file-missing"); a.removeAttribute("href"); a.title = "The file is missing on the server";
      return card;
    }
    const pv = $(".preview", card);
    if (PREVIEW_KINDS.includes(f.kind)) { pv.classList.remove("hidden"); pv.addEventListener("click", () => openViewer({ kind: "file", title: f.file_name, file: f })); }
    const nt = $(".newtab", card);
    if (NEWTAB_KINDS.includes(f.kind)) { nt.classList.remove("hidden"); nt.href = inlineUrl(f); }
    return card;
  }

  // A custom HTML visual (render_html_visual) or a dashboard (build_dashboard): a sandboxed frame in the answer, same file as the html card.
  function addVisual(node, v, kind) {
    if (!v || !v.file_id) return;
    const fig = $("#tpl-visual").content.firstElementChild.cloneNode(true);
    if (v.available === false) {
      $(".chart-title", fig).textContent = `${v.title || (kind === "dashboard" ? "Dashboard" : "Visual")} · no longer on the server`;
      $(".chart-note", fig).textContent = "The page behind this card is missing on the server (its record exists, the file does not). Ask for it to be built again.";
      fig.classList.add("file-missing");
      const box = $(".visual-box", fig); if (box) box.remove();
      $(".fig-actions", fig).remove();
      $(".charts", node).appendChild(fig); return;
    }
    if (kind === "dashboard") {
      fig.classList.add("dashboard");
      $(".chart-title", fig).textContent = `${v.title || "Dashboard"} · v${v.version || 1}`;
      $(".chart-note", fig).textContent = `Dashboard #${v.dashboard_id} · ${v.kpis || 0} KPIs · ${v.panels || 0} panels · ${v.mode === "static" ? "static snapshot" : "interactive: filters, click a bar to cross-filter, click a point to drill"} · ask for changes in the chat ("make it dark", "add a filter for region").`;
    } else $(".chart-title", fig).textContent = v.title || v.file_name || "Visual";
    const fr = $(".visual-frame", fig);
    fr.style.height = `${Math.max(200, Math.min(Number(v.height) || 480, 2000))}px`;
    fr.title = v.title || "Custom visual";
    api(`/api/files/${v.file_id}/preview-url`).then(p => { fr.src = p.url; }).catch(err => { fr.replaceWith(el("p", "muted", `Visual not available: ${err.message}`)); });
    $(".newtab", fig).href = inlineUrl({ file_id: v.file_id });
    $(".dl", fig).href = `/api/files/${v.file_id}`; $(".dl", fig).download = v.file_name || "visual.html";
    $(".expand", fig).addEventListener("click", () => openViewer({ kind: "file", title: v.title || v.file_name || "Visual", file: { file_id: v.file_id, file_name: v.file_name || "visual.html", kind: "html" } }));
    $(".charts", node).appendChild(fig);
  }
  function addFileCard(node, f) { $(".files", node).appendChild(fileCard(f)); }

  function addReportCard(node, r) {
    if (!r) return;
    const card = $("#tpl-report").content.firstElementChild.cloneNode(true);
    $(".file-name", card).textContent = r.title || `Report ${r.report_id}`;
    const n = (r.files || []).length;
    $(".file-meta", card).textContent = `Report #${r.report_id} · ${n} file${n === 1 ? "" : "s"}: ${(r.files || []).map(f => (f.kind || "").toUpperCase()).join(", ")}`;
    const ul = $(".report-warnings", card);
    for (const w of (r.warnings || []).slice(0, 6)) ul.appendChild(el("li", null, w));
    for (const e of (r.errors || []).slice(0, 3)) ul.appendChild(el("li", null, `Could not build: ${e}`));
    $(".files", node).appendChild(card);
  }

  // -------------------------------------------------------- query cards --
  function addQueryCard(node, q) {
    const card = $("#tpl-query").content.firstElementChild.cloneNode(true);
    $(".q-sql", card).textContent = q.sql || ""; $(".q-purpose", card).textContent = q.purpose || "Query";
    $(".copy", card).addEventListener("click", (e) => { const btn = e.currentTarget; navigator.clipboard.writeText($(".q-sql", card).textContent || "").then(() => { UI.setLabel(btn, "Copied"); setTimeout(() => UI.setLabel(btn, "Copy SQL"), 1500); }); });
    $(".queries", node).appendChild(card); fillQueryCard(card, q); return card;
  }

  function fillQueryCard(card, q) {
    const st = $(".q-status", card), meta = $(".q-meta", card), err = $(".q-error", card), tableWrap = $(".q-table-wrap", card), csv = $(".csv", card);
    if (q.sql) $(".q-sql", card).textContent = q.sql;
    if (q.purpose) $(".q-purpose", card).textContent = q.purpose;
    err.textContent = ""; tableWrap.innerHTML = ""; csv.classList.add("hidden");
    if (q.status === "RUNNING") { st.textContent = "Running"; st.className = "q-status run"; meta.textContent = ""; return; }
    if (q.status === "OK") {
      st.textContent = "OK"; st.className = "q-status ok";
      meta.textContent = `${fmt(q.row_count || 0)} row${q.row_count === 1 ? "" : "s"}${q.truncated ? " (capped)" : ""}, ${fmt(q.elapsed_ms || 0)} ms`;
      if (q.columns && q.rows) {
        tableWrap.appendChild(resultTable(q.columns, q.rows));
        if (q.rows.length) { csv.classList.remove("hidden"); csv.onclick = () => downloadCsv(q.columns, q.rows, ($(".q-purpose", card).textContent || "query").replace(/[^\w-]+/g, "_").slice(0, 40)); }
      } else meta.textContent += " (rows aren't kept for past conversations)";
    } else {
      st.textContent = q.status === "GUARD_BLOCKED" ? "Blocked" : q.status === "TIMEOUT" ? "Timed out" : "Error";
      st.className = "q-status " + (q.status === "GUARD_BLOCKED" ? "warn" : "bad");
      meta.textContent = q.elapsed_ms ? `${fmt(q.elapsed_ms)} ms` : ""; err.textContent = q.error || ""; card.open = true;
    }
  }

  function resultTable(columns, rows) {
    const t = el("table", "q-table");
    t.innerHTML = `<thead><tr>${columns.map(c => `<th>${esc(c)}</th>`).join("")}</tr></thead>`;
    const tb = el("tbody");
    for (const r of rows) { const tr = el("tr"); tr.innerHTML = r.map(v => v === null || v === undefined ? `<td class="null">null</td>` : typeof v === "number" ? `<td class="num">${fmt(v)}</td>` : `<td title="${esc(String(v))}">${esc(String(v))}</td>`).join(""); tb.appendChild(tr); }
    t.appendChild(tb); return t;
  }

  function downloadCsv(columns, rows, name) {
    const cell = (v) => { if (v === null || v === undefined) return ""; const s = String(v); return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s; };
    const lines = [columns.map(cell).join(",")].concat(rows.map(r => r.map(cell).join(",")));
    const blob = new Blob([lines.join("\n")], { type: "text/csv;charset=utf-8" });
    const a = el("a"); a.href = URL.createObjectURL(blob); a.download = `${name || "query"}.csv`; a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  }

  // ------------------------------------------------------------- reports --
  let reportsCache = [];
  async function loadReports() {
    const list = $("#reports-list"), empty = $("#reports-empty");
    try { reportsCache = (await api("/api/reports")).reports || []; } catch (err) { list.innerHTML = `<p class="muted">${esc(err.message)}</p>`; return; }
    renderReports();
    void empty;
  }
  function renderReports() {
    const list = $("#reports-list"), q = ($("#reports-filter").value || "").toLowerCase();
    const rows = reportsCache.filter(r => !q || (r.title || "").toLowerCase().includes(q) || (r.conversation_title || "").toLowerCase().includes(q));
    list.innerHTML = ""; $("#reports-empty").classList.toggle("hidden", reportsCache.length > 0);
    for (const r of rows) {
      const row = el("div", "report-row");
      const head = el("div"); head.appendChild(el("h4", null, r.title || `Report ${r.report_id}`));
      head.appendChild(el("div", "meta", `${r.env_code || ""} · ${r.db_code || ""} · ${r.status === "BUILT" ? "built " + String(r.built_at || r.updated_at).slice(0, 16) : "draft, not built"} · from “${r.conversation_title || "conversation " + r.conversation_id}”`));
      row.appendChild(head);
      const open = el("button", "btn ghost small open-conv", "Open conversation"); open.type = "button";
      open.addEventListener("click", async () => { location.hash = ""; await openConversation(r.conversation_id); });
      row.appendChild(open);
      const files = el("div", "files");
      for (const f of r.files || []) files.appendChild(fileCard(f, `${fmtBytes(f.size_bytes || 0)}${f.created_at ? " · " + String(f.created_at).slice(0, 16) : ""}`));
      if (!(r.files || []).length) files.appendChild(el("span", "muted", "No files yet"));
      row.appendChild(files); list.appendChild(row);
    }
  }
  $("#reports-filter").addEventListener("input", renderReports);

  // --------------------------------------------------------------- admin --
  let activityChart = null;
  async function loadAdmin() {
    let data, act;
    try { data = await api("/api/admin/users"); act = await api("/api/admin/activity"); }
    catch (err) { $("#pending-note").textContent = err.message; return; }
    state.admin.users = data.users || [];
    renderPending(); renderUsers();
    loadScorecard(); loadRegression(); loadDisk();
    const tb = $("#activity-table tbody"); tb.innerHTML = "";
    for (const r of act.by_target_30d || []) {
      const tr = el("tr"); tr.innerHTML = `<td>${esc(r.env_code)}</td><td>${esc(r.db_code)}</td><td class="num">${fmt(r.questions || 0)}</td><td class="num">${fmt(r.queries || 0)}</td><td class="num">${fmt(r.blocked || 0)}</td><td class="num">$${Number(r.est_cost_usd || 0).toFixed(2)}</td>`; tb.appendChild(tr);
    }
    const rb = $("#recent-table tbody"); rb.innerHTML = "";
    for (const r of act.recent || []) {
      const tr = el("tr"); tr.innerHTML = `<td>${esc(String(r.asked_at).slice(0, 16))}</td><td>${esc(r.email)}</td><td>${esc(r.env_code)} · ${esc(r.db_code)}</td><td>${esc(String(r.question || "").slice(0, 120))}</td><td class="num">${fmt(r.queries_run || 0)}${r.queries_blocked ? ` (${r.queries_blocked} blocked)` : ""}</td>`; rb.appendChild(tr);
    }
    if (typeof echarts !== "undefined") {
      const rows = act.by_target_30d || [];
      const box = $("#activity-chart");
      if (activityChart) { liveCharts.delete(activityChart); activityChart.dispose(); }
      activityChart = mountChart(box, { type: "bar", labels: rows.map(r => `${r.env_code} · ${r.db_code}`),
        series: [{ name: "Questions", values: rows.map(r => Number(r.questions || 0)) }, { name: "Queries", values: rows.map(r => Number(r.queries || 0)) }] });
    }
  }

  // ---- v7.2: engine scorecard and manual regression --------------------------
  const pct = (v) => (v === null || v === undefined) ? "–" : `${Math.round(Number(v) * 100)}%`;
  const num = (v, d = 2) => (v === null || v === undefined) ? "–" : Number(v).toFixed(d);
  async function loadScorecard() {
    const days = Number(($("#score-days") || {}).value || 30);
    const tsel = $("#score-target");
    if (tsel && tsel.options.length <= 1) state.targets.forEach(t => (t.databases || []).forEach(dbx => { const o = el("option", null, `${t.env} · ${dbx.db}`); o.value = `${t.env}/${dbx.db}`; tsel.appendChild(o); }));
    const tv = tsel && tsel.value ? tsel.value.split("/") : null;                 // v7.5: one target, or all
    let sc;
    try { sc = await api(`/api/admin/scorecard?days=${days}` + (tv ? `&env=${encodeURIComponent(tv[0])}&db=${encodeURIComponent(tv[1])}` : "")); } catch (err) { $("#score-note").textContent = err.message; return; }
    if (sc.error) { $("#score-note").textContent = sc.error; return; }
    const e = sc.engines || {};
    $("#score-note").textContent = sc.answers ? `${sc.answers} answers in ${sc.days} days · grades ${["A", "B", "C", "D"].map(g => `${g} ${sc.grades[g] || 0}`).join(" · ")}${sc.grades["not checked"] ? ` · not checked ${sc.grades["not checked"]}` : ""}` : "No evaluated answers yet.";
    const rows = [
      ["Discovery engine", "hit@5 (tables finally used were in discover()'s top 5)", pct(e.discover_hit_rate), `called on ${pct(e.discover_called_rate)} of answers`],
      ["Knowledge / memory", "memory reuse per answer (reused results, answered-before, decisions)", num(e.memory_reused_per_answer), `${e.memory_resumed || 0} resumed runs`],
      ["Intent / inference / planning", "coverage of asks (curation)", pct(e.mean_coverage), `grade A rate ${pct(e.grade_a_rate)}`],
      ["Clarify", "questions per answer / answered", `${num(e.questions_per_answer)} / ${pct(e.questions_answered_rate)}`, ""],
      ["Orchestrator", "budget fit (tool calls ÷ cap), overruns", `${num(e.budget_fit_mean)} · ${pct(e.overrun_rate)}`, `${num(e.tool_calls_mean, 0)} calls, ${num(e.elapsed_mean, 0)} s, $${num(e.cost_mean, 3)} mean`],
      ["SQL guard", "statements blocked per 100 answers", num(e.guard_blocked_per_100, 1), ""],
      ["SQL critic", "issues per answer", num(e.sql_issues_per_answer), ""],
      ["Number critic", "unsupported figures per answer", num(e.number_issues_per_answer), `blocking on ${pct(e.blocking_rate)} · repaired ${pct(e.repaired_rate)}`],
      ["Contract / presentation", "contract · visual issues per answer", `${num(e.contract_issues_per_answer)} · ${num(e.visual_issues_per_answer)}`, ""],
      ["Model critic", "mean score", e.critic_mean === null || e.critic_mean === undefined ? "off" : pct(e.critic_mean), ""],
      ["People", "thumbs up / down · corrected · re-asked · stopped", `${e.feedback_up || 0} / ${e.feedback_down || 0} · ${pct(e.corrected_rate)} · ${pct(e.reasked_rate)} · ${pct(e.stopped_rate)}`, ""],
    ];
    const tb = $("#score-table tbody"); tb.innerHTML = "";
    rows.forEach(r => { const tr = el("tr"); tr.innerHTML = `<td>${esc(r[0])}</td><td class="muted">${esc(r[1])}</td><td class="num"><b>${esc(String(r[2]))}</b></td><td class="muted">${esc(r[3])}</td>`; tb.appendChild(tr); });
    const bl = $("#blame-list"); bl.innerHTML = "";
    const blame = Object.entries(sc.blame || {}).sort((a, b) => b[1] - a[1]);
    bl.textContent = blame.length ? "Findings by engine: " + blame.map(([k, v]) => `${k} ${v}`).join(" · ") : "";
    const mt = $("#mode-table tbody"); if (mt) { mt.innerHTML = ""; (sc.by_mode || []).forEach(r => { const tr = el("tr"); tr.innerHTML = `<td>${esc({ off: "Off", check: "Check", deep: "Thinking" }[r.thinking] || r.thinking)}</td><td>${esc({ off: "Off", use: "Use", learn: "Learn" }[r.memory] || r.memory)}</td><td class="num">${fmt(r.answers)}</td><td class="num">${fmt(r.graded)}</td><td class="num">${r.grade_a_rate === null || r.grade_a_rate === undefined ? "–" : pct(r.grade_a_rate)}</td><td class="num">${pct(r.repaired_rate)}</td><td class="num">${r.critic_mean === null || r.critic_mean === undefined ? "–" : pct(r.critic_mean)}</td><td class="num">${num(r.elapsed_mean, 0)} s</td><td class="num">$${num(r.cost_mean, 3)}</td>`; mt.appendChild(tr); }); }
    const tt = $("#target-table tbody"); if (tt) { tt.innerHTML = ""; (sc.by_target || []).forEach(r => { const tr = el("tr"); tr.innerHTML = `<td>${esc(r.target)}</td><td class="num">${fmt(r.answers)}</td><td class="num">${fmt(r.checked)}</td><td class="num">${r.grade_a_rate === null || r.grade_a_rate === undefined ? "–" : pct(r.grade_a_rate)}</td><td class="num">${pct(r.mean_coverage)}</td><td class="num">${pct(r.blocking_rate)}</td><td class="num">${num(r.guard_blocked_per_100, 1)}</td><td class="num">$${num(r.cost_mean, 3)}</td>`; tt.appendChild(tr); }); }
    const ct = $("#code-table tbody"); if (ct) { ct.innerHTML = ""; (sc.codes || []).forEach(r => { const tr = el("tr"); tr.innerHTML = `<td><code>${esc(r.code)}</code></td><td class="num">${fmt(r.count)}</td><td class="num${r.disputed ? " warn-text" : ""}">${fmt(r.disputed || 0)}</td>`; ct.appendChild(tr); }); if (!(sc.codes || []).length) { const tr = el("tr"); tr.innerHTML = `<td colspan="3" class="muted">No findings in the window.</td>`; ct.appendChild(tr); } }
    const pv = $("#pv-table tbody"); pv.innerHTML = "";
    (sc.by_prompt_version || []).forEach(r => { const tr = el("tr"); tr.innerHTML = `<td><code>${esc(r.prompt_version)}</code></td><td class="num">${fmt(r.answers)}</td><td class="num">${pct(r.grade_a_rate)}</td><td class="num">${pct(r.mean_coverage)}</td><td class="num">${num(r.sql_issues_per_answer)}</td><td class="num">${num(r.number_issues_per_answer)}</td><td class="num">${pct(r.corrected_rate)}</td><td class="num">$${num(r.cost_mean, 3)}</td>`; pv.appendChild(tr); });
    const rt = $("#runs-table tbody"); rt.innerHTML = "";
    (sc.runs || []).forEach(r => { const tr = el("tr"); tr.innerHTML = `<td>${esc(String(r.started_at))}</td><td>${esc(r.kind)}</td><td>${esc(r.env_code || "")} ${esc(r.db_code || "")}</td><td>${esc(r.status)}</td><td class="num">${fmt(r.passed)}/${fmt(r.cases)}${r.failed ? ` (${r.failed} failed)` : ""}</td><td class="num">$${num(r.cost_usd, 2)}</td><td><code>${esc(r.prompt_version || "")}</code></td>`; rt.appendChild(tr); });
  }
  async function loadRegression() {
    let d;
    try { d = await api("/api/admin/eval/cases"); } catch (err) { $("#cases-note").textContent = err.message; return; }
    const cases = d.cases || [], run = d.run || {};
    $("#cases-note").textContent = cases.length ? `${cases.filter(c => c.status === "active").length} active cases · ${cases.filter(c => c.origin === "auto").length} built from thumbs-up answers` : "No cases yet: a thumbs-up on a clean grade-A answer, or the star on any answer, creates one.";
    const tb = $("#cases-table tbody"); tb.innerHTML = "";
    cases.slice(0, 100).forEach(c => {
      const tr = el("tr"); tr.innerHTML = `<td>${esc(String(c.case_id))}</td><td>${esc(c.env_code)} · ${esc(c.db_code)}</td><td title="${esc(String(c.question || ""))}">${esc(String(c.question || "").slice(0, 72))}${String(c.question || "").length > 72 ? "…" : ""}</td><td>${esc(c.origin)}</td><td${c.retired_why ? ` title="${esc(c.retired_why)}"` : ""}>${esc(c.status)}${c.retired_why ? ` <span class="muted">(${esc(c.retired_why.slice(0, 28))}${c.retired_why.length > 28 ? "…" : ""})</span>` : ""}</td><td>${esc(c.last_result || "–")}</td><td class="actions"></td>`;
      if (c.status === "active") { const b = el("button", "btn tiny", "Retire"); b.addEventListener("click", async () => { try { await api(`/api/admin/eval/cases/${c.case_id}/retire`, { method: "POST" }); loadRegression(); } catch (err) { UI.error(err); } }); tr.lastElementChild.appendChild(b); }
      tb.appendChild(tr);
    });
    const sel = $("#reg-target"); if (sel && !sel.options.length) state.targets.forEach(t => (t.databases || []).forEach(dbx => { const o = el("option", null, `${t.env} · ${dbx.db}`); o.value = `${t.env}/${dbx.db}`; sel.appendChild(o); }));
    const st = $("#reg-status");
    if (run.running) { const p = run.progress || {}; st.textContent = `Running: ${p.done || 0}/${p.total || 0} · ${p.passed || 0} passed, ${p.failed || 0} failed · $${num(p.cost_usd, 2)}`; $("#btn-reg-run").disabled = true; $("#btn-reg-stop").disabled = false; setTimeout(loadRegression, 4000); }
    else { st.textContent = ""; $("#btn-reg-run").disabled = false; $("#btn-reg-stop").disabled = true; }
  }
  $("#score-days").addEventListener("change", loadScorecard);
  if ($("#score-target")) $("#score-target").addEventListener("change", loadScorecard);
  // v7.5: files on the server
  const fmtDisk = (b) => b >= 1 << 30 ? `${(b / (1 << 30)).toFixed(2)} GB` : fmtBytes(b);
  async function loadDisk() {
    const tb = $("#disk-table tbody"); if (!tb) return;
    let d;
    try { d = await api("/api/admin/disk"); } catch (err) { $("#disk-note").textContent = err.message; return; }
    const ret = d.retention || {}, u = d.usage || {};
    const rows = [["Query results (rows behind the query cards)", u.query_results, `${ret.query_result_keep_days} days`], ["Working datasets (Parquet extracts)", u.datasets, `${ret.dataset_ttl_hours} h idle · pinned ${ret.pin_days} days`],
                  ["Uploads and generated files", u.uploads, "with the conversation"], ["Agent transcripts (Claude Code sessions)", u.transcripts, ret.transcripts || ""]];
    tb.innerHTML = ""; let total = 0;
    rows.forEach(r => { const x = r[1] || { files: 0, bytes: 0 }; total += x.bytes || 0; const tr = el("tr"); tr.innerHTML = `<td>${esc(r[0])}</td><td class="num">${fmt(x.files || 0)}</td><td class="num">${esc(fmtDisk(x.bytes || 0))}</td><td class="muted">${esc(String(r[2]))}</td>`; tb.appendChild(tr); });
    $("#disk-note").textContent = `${fmtDisk(total)} in all`;
  }
  if ($("#btn-disk-purge")) $("#btn-disk-purge").addEventListener("click", async () => { const b = $("#btn-disk-purge"); b.disabled = true; try { const r = await api("/api/admin/disk/purge", { method: "POST" }); UI.toast(`Removed ${r.removed.query_results} result files, ${r.removed.transcripts} transcripts, ${r.removed.datasets} dataset files`); loadDisk(); } catch (err) { UI.error(err, "Couldn't Clean Up"); } finally { b.disabled = false; } });
  $("#btn-reg-run").addEventListener("click", async () => {
    const [env, dbx] = ($("#reg-target").value || "/").split("/"); if (!env) return;
    if (!await UI.confirm({ title: "Run the Regression Now?", message: `Every active case for ${env} · ${dbx} is asked again through the full agent on your own seat (cost ceiling from settings). Nothing runs on a schedule; this is the only time it runs.`, ok: "Run" })) return;
    try { const r = await api("/api/admin/eval/run", { method: "POST", body: { env, db: dbx } }); UI.toast(`Regression started: ${r.cases} cases`); loadRegression(); } catch (err) { UI.error(err, "Couldn't Start"); }
  });
  $("#btn-reg-stop").addEventListener("click", async () => { try { await api("/api/admin/eval/run/stop", { method: "POST" }); UI.toast("Stopping after the current case"); } catch (err) { UI.error(err); } });
  $("#btn-replay").addEventListener("click", async () => {
    const [env, dbx] = ($("#reg-target").value || "/").split("/"); if (!env) return;
    const out = $("#replay-out"); out.textContent = "Replaying the deterministic engines over the stored questions…";
    try { const r = await api("/api/admin/replay", { method: "POST", body: { env, db: dbx, days: 30, limit: 200 } }); out.textContent = renderReplay(r); loadScorecard(); } catch (err) { out.textContent = err.message; }
  });
  function renderReplay(r) {
    const lines = [`Replay on ${r.target}: ${r.questions} stored questions (run #${r.run_id || "?"})`];
    for (const [name, m] of Object.entries(r.engines || {})) { lines.push(`• ${name}: ` + Object.entries(m).filter(([k]) => k !== "changed").map(([k, v]) => `${k} = ${v === null ? "–" : v}`).join(", ") + ((m.changed || []).length ? ` — ${m.changed.length} changed` : "")); (m.changed || []).slice(0, 6).forEach(c => lines.push(`    ${c.question} → recorded ${JSON.stringify(c.recorded)}, now ${JSON.stringify(c.now)}`)); }
    return lines.join("\n");
  }

  function renderPending() {
    const list = $("#pending-list"), pending = state.admin.users.filter(u => u.status === "PENDING"); list.innerHTML = "";
    $("#pending-note").textContent = pending.length ? `${pending.length} waiting` : "No requests waiting";
    $("#admin-badge").textContent = pending.length ? String(pending.length) : "";
    for (const u of pending) {
      const card = el("div", "pending");
      card.appendChild(el("b", null, u.display_name)); card.appendChild(el("span", "muted", `${u.email} · requested ${String(u.created_at).slice(0, 16)}`));
      const row = el("div", "row");
      const ok = el("button", "btn ok small", "Approve"); ok.addEventListener("click", () => setStatus(u, "APPROVED"));
      const no = el("button", "btn danger small", "Reject"); no.addEventListener("click", () => setStatus(u, "REJECTED"));
      row.appendChild(ok); row.appendChild(no); card.appendChild(row); list.appendChild(card);
    }
  }

  async function setStatus(u, status) {
    try { await api(`/api/admin/users/${u.user_id}/status`, { method: "POST", body: { status } }); await loadAdmin(); }
    catch (err) { UI.error(err); }
  }

  $("#user-filter").addEventListener("input", renderUsers);
  function renderUsers() {
    const q = $("#user-filter").value.trim().toLowerCase(), tb = $("#user-table tbody"); tb.innerHTML = "";
    for (const u of state.admin.users) {
      if (q && !(`${u.display_name} ${u.email}`.toLowerCase().includes(q))) continue;
      const tr = el("tr");
      tr.innerHTML = `<td>${esc(u.display_name)}</td><td>${esc(u.email)}</td><td></td><td><span class="tag ${esc(u.status)}">${esc(u.status)}</span></td>` +
        `<td>${u.has_claude_token === "Y" ? "connected" : "—"}</td><td class="num">${fmt(u.conversations || 0)}</td><td class="num">${fmt(u.questions || 0)}</td>` +
        `<td>${u.last_login_at ? esc(String(u.last_login_at).slice(0, 16)) : "never"}</td><td></td>`;
      const roleCell = tr.children[2];
      const sel = el("select"); ["ANALYST", "ADMIN"].forEach(r => { const o = el("option", null, r === "ADMIN" ? "Admin" : "Analyst"); o.value = r; o.selected = u.role === r; sel.appendChild(o); });
      sel.disabled = u.user_id === state.user.user_id;
      sel.addEventListener("change", async () => { try { await api(`/api/admin/users/${u.user_id}/role`, { method: "POST", body: { role: sel.value } }); await loadAdmin(); } catch (err) { UI.error(err, "Couldn't Change the Role"); await loadAdmin(); } });
      roleCell.appendChild(sel);
      const actions = el("span", "row-actions");
      if (u.status !== "APPROVED") { const b = el("button", "btn ok tiny", "Approve"); b.addEventListener("click", () => setStatus(u, "APPROVED")); actions.appendChild(b); }
      if (u.status === "APPROVED" && u.user_id !== state.user.user_id) { const b = el("button", "btn danger tiny", "Deactivate"); b.addEventListener("click", async () => { if (await UI.confirm({ title: `Deactivate ${u.email}?`, message: "They are signed out and cannot sign in until an administrator approves them again.", ok: "Deactivate", destructive: true })) setStatus(u, "REJECTED"); }); actions.appendChild(b); }
      tr.children[8].appendChild(actions);
      tb.appendChild(tr);
    }
  }

  // -------------------------------------------------------------- utils --
  function esc(s) { return String(s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])); }
  function fmt(n) { if (n === null || n === undefined) return ""; return Number.isInteger(n) ? n.toLocaleString() : Number(n).toLocaleString(undefined, { maximumFractionDigits: 4 }); }
  function fmtBytes(b) { return b < 1024 ? `${b} B` : b < 1048576 ? `${(b / 1024).toFixed(0)} KB` : `${(b / 1048576).toFixed(1)} MB`; }

  /* Minimal markdown: headings, bold, italics, inline code, code blocks, lists, tables, paragraphs. Input is escaped first. */
  function renderMarkdown(md) {
    const lines = esc(md).split("\n"), out = [];
    let i = 0;
    while (i < lines.length) {
      let line = lines[i];
      if (line.startsWith("```")) { const buf = []; i++; while (i < lines.length && !lines[i].startsWith("```")) buf.push(lines[i++]); i++; out.push(`<pre><code>${buf.join("\n")}</code></pre>`); continue; }
      if (/^\|.*\|\s*$/.test(line) && i + 1 < lines.length && /^\|[\s:|-]+\|\s*$/.test(lines[i + 1])) {
        const header = cells(line); i += 2; const body = [];
        while (i < lines.length && /^\|.*\|\s*$/.test(lines[i])) body.push(cells(lines[i++]));
        out.push(`<div class="md-table${header.length > 6 ? " wide" : ""}"><table><thead><tr>${header.map(h => `<th>${inline(h)}</th>`).join("")}</tr></thead><tbody>` + body.map(r => `<tr>${r.map(c => `<td${/^[-+]?[\d.,]+%?$/.test(c.trim()) ? ' class="num"' : ""}>${inline(c)}</td>`).join("")}</tr>`).join("") + `</tbody></table></div>`);
        continue;
      }
      if (/^(\s*[-*]\s+)/.test(line)) { const items = []; while (i < lines.length && /^(\s*[-*]\s+)/.test(lines[i])) items.push(lines[i++].replace(/^\s*[-*]\s+/, "")); out.push(`<ul>${items.map(x => `<li>${inline(x)}</li>`).join("")}</ul>`); continue; }
      if (/^\s*\d+\.\s+/.test(line)) { const items = []; while (i < lines.length && /^\s*\d+\.\s+/.test(lines[i])) items.push(lines[i++].replace(/^\s*\d+\.\s+/, "")); out.push(`<ol>${items.map(x => `<li>${inline(x)}</li>`).join("")}</ol>`); continue; }
      const h = line.match(/^(#{1,4})\s+(.*)$/);
      if (h) { const lvl = Math.min(h[1].length + 2, 6); out.push(`<h${lvl}>${inline(h[2])}</h${lvl}>`); i++; continue; }
      if (line.trim() === "") { i++; continue; }
      out.push(`<p>${inline(line)}</p>`); i++;
    }
    return out.join("");
    function cells(l) { return l.trim().replace(/^\||\|$/g, "").split("|").map(c => c.trim()); }
    function inline(s) { return s.replace(/`([^`]+)`/g, "<code>$1</code>").replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>").replace(/(^|[^*])\*([^*]+)\*/g, "$1<em>$2</em>"); }
  }

  boot();
})();
