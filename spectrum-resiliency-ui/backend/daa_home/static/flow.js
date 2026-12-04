/* Spectrum Data Analysis Agent — "How it works": the live architecture graph (v6.3, brought level with v7.4 in v7.4.1).
   A floating panel at the top-right of a chat that draws, as it happens, the route a question takes through the
   tool's real components — as a graph that forms up node by node:

     user question
       └─ intake (request engines): document engine · catalog · intent engine · inference engine · planning engine ·
          communication engine · clarify (discrepancy check) · orchestrator (assigns the profile and the budgets)
            └─ agent (Claude Code, `claude -p` on the person's own seat)  ⇄  Oracle MCP server (stdio, one per target)
                 └─ tools behind MCP: catalog tools · document tools · SQL guard → Oracle (read-only) · analysis engine
                    (datasets, DuckDB, profiler, anomaly) · chart engine · diagram engine · Visual Studio · dashboard
                    vision engine · Document Studio · file & image engines · ETL / Informatica engine · renderers
                    (PDF, Word, HTML, Excel) · headless Chromium check
            └─ a question for you (ask_user)  ·  curation engine (coverage audit, one bounded continuation)
            └─ critique layer (four rule-based critics; under Thinking the model critic and one repair run back to the
               agent)  ·  evaluation layer (the eval row and the grade; "not checked" when Thinking is off)  ·  answer
       plus, around the agent: the memory engine lit at intake when the brief carried decisions / defaults / a resume,
       the skill engine lit when a skill was compiled into the brief and again when its run is recorded, and the run's
       Thinking / Memory modes shown in the header.

   Visual language: a node pops in the first time its component is used, an edge draws itself when the route is
   first taken, packets travel along the edges on every call and every result, the active node pulses, a finished
   node gets a tick, a rejected route turns red (SQL guard block, tool error, timeout, hard stop, policy denial),
   a waiting route pulses orange. Text is kept to one caption line and tiny node labels; hovering a node shows its
   technical description. Fed by app.js with the same server events the thread receives: start / event / end / reset.
   Nothing here talks to the server. Depends on window.DAA_UI for icons (falls back to bare SVG). */
(function () {
  "use strict";
  const $ = (s, r) => (r || document).querySelector(s), $$ = (s, r) => Array.from((r || document).querySelectorAll(s));
  const UI = window.DAA_UI;
  const REDUCED = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const NS = "http://www.w3.org/2000/svg";
  const W = 520, H = 622;

  // ---------------------------------------------------------- the graph --
  // id, x, y, icon, label, kind (spine | engine | tool), description (hover)
  const NODES = [
    ["user", 260, 26, "message-square-plus", "question", "spine", "Your question, with the attachments and the environment/database selected on the left."],
    ["docs", 64, 86, "file-text", "document engine", "engine", "Document engine (documents.py, docmodel.py, images.py): extracts every attachment into parts — sheets, SQL statements, sections, images — before anything else runs."],
    ["catalog", 120, 86, "database", "catalog", "engine", "Catalog (catalog.py, context.py): the target's data dictionary — tables, columns, keys — loaded into the agent's system prompt."],
    ["intent", 176, 86, "sparkles", "intent engine", "engine", "Intent engine (intent.py): what is being asked and what should be delivered, even when the words are generic."],
    ["inference", 232, 86, "braces", "inference engine", "engine", "Inference engine (request/inference.py): splits the message into asks, finds the subject of each, resolves references (\"that chart\", \"the PDF\") against the conversation ledger."],
    ["planning", 288, 86, "list", "planning engine", "engine", "Planning engine (request/planning.py): work packages, their order (edits first, data once per subject, one round of questions, builds back to back)."],
    ["communication", 344, 86, "mail", "communication engine", "engine", "Communication engine (request/communication.py): one brief per downstream engine, in its own words."],
    ["clarify", 400, 86, "circle-help", "clarify", "engine", "Clarify (clarify.py): discrepancy checks — attachments named but missing, tables that live elsewhere, contradictions. A hard stop asks you before anything runs."],
    ["orchestrator", 456, 86, "gauge", "orchestrator", "engine", "Orchestrator (orchestrator.py) and modes (modes.py): assigns the run profile (lookup, analysis, report, ETL build …), the effort, the tool-call cap, the time budget and the per-phase budgets; resolves the Thinking and Memory switches (question > chat > your default > office default, the admin ceiling, a skill's quality floor)."],
    ["you", 72, 182, "user", "you", "spine", "ask_user: a multiple-choice question for you, with a recommended option; the run waits for your answer."],
    ["agent", 180, 182, "zap", "agent", "spine", "Agent (claude_runner.py → Claude Code `claude -p`, on your own seat, with the brief, the playbooks, the budgets and the run modes): decides the next step and calls one tool at a time. The only part of the product that reasons; under Thinking it is resumed once to repair a blocking finding."],
    ["mcp", 340, 182, "braces", "Oracle MCP", "spine", "Oracle MCP server (mcp_server.py, stdio): one process per environment/database; every tool the agent can use lives here and is read-only."],
    ["catalogt", 104, 272, "database", "discovery engine", "tool", "Discovery engine (discovery.py + knowledge.py + catalog.py): discover, join_path, table_freshness, find_values, recall, search_schema, related_tables, search_past_queries, list_tables, describe_table, sample_values, check_objects — ranked tables, column roles, join paths and what earlier queries taught, from the data dictionary."],
    ["doct", 212, 272, "file-text", "document tools", "tool", "Document tools: list_documents, document_outline, read_part, search_documents, document_sql (SQL intelligence), view_image, load_table_part."],
    ["guard", 320, 272, "shield-check", "SQL guard", "tool", "SQL guard (sql_guard.py): every statement is parsed and must be a single SELECT on allowed schemas; row cap, timeout, log. Nothing can change data from here."],
    ["oracle", 428, 272, "database", "Oracle", "tool", "Oracle (db.py): the read-only account on the selected target runs the guarded SELECT; rows come back capped and logged."],
    ["analysis", 104, 344, "chart-line", "analysis engine", "tool", "Analysis engine: datasets (datasets.py, parquet + DuckDB: extract, analyze, dataset_rows), profiler (profiler.py) and anomaly detection (anomaly.py: robust z-scores, IQR, seasonality, change points, PSI)."],
    ["charts", 212, 344, "chart-bar", "chart engine", "tool", "Chart engine (filegen.validate_chart + echarts-spec.js): render_chart, recommend_visuals (viz.py), list_charts — nineteen native chart types."],
    ["diagrams", 320, 344, "chart-no-axes-column", "diagram engine", "tool", "Diagram engine: render_diagram, erd_diagram — Mermaid diagrams and ERDs drawn from the data dictionary."],
    ["visuals", 428, 344, "image", "Visual Studio", "tool", "Visual Studio (visuals/planner → handoff → frontend): visual_plan, build_visual, update_visual — scripted D3/ECharts templates and custom visuals, checked in headless Chromium."],
    ["dashboard", 104, 416, "layout-dashboard", "dashboard engine", "tool", "Dashboard engine: the vision/planning engine (dashboard/planner.py), the communicator (dashboard/handoff.py, DuckDB over the datasets) and the frontend engine (dashboard/frontend.py): propose → plan → build → update/feedback."],
    ["docstudio", 212, 416, "scroll-text", "Document Studio", "tool", "Document Studio: the planning engine (docs/planner.py), the communicator (docs/handoff.py) and the report model (report.py): propose → plan → write sections → build."],
    ["files", 320, 416, "folder", "files & images", "tool", "File engine (filegen.py: create_file — CSV, SQL, text, Markdown, JSON, images) and image engine (images.py: image_info, image_transform, create_image)."],
    ["etl", 428, 416, "file-code", "ETL engine", "tool", "ETL / Informatica engine (etlplan.py, informatica.py): etl_plan, etl_step, informatica_spec — the load plan assembled from the mapping workbook, DDL and blueprint."],
    ["memory", 104, 490, "brain", "memory engine", "tool", "Memory engine (memory.py): before the agent starts it puts the checkpoint of a stopped run, the decisions in force, your usual defaults and matching earlier conversations into the brief; during the run the agent calls remember, forget, recall_conversations, pin_dataset, correct; after it, what was settled is written. All in DAA_* tables; never data rows. The Memory switch (Off / Use / Learn) gates every read and write."],
    ["skills", 320, 490, "wand-sparkles", "skill engine", "tool", "Skill engine (skills/): a saved way of answering -- authored from a run or a description, typed inputs, SELECT-only recipes, stacks in sequence, run by name. Lit at intake when a skill (or stack) was compiled into the brief, during the run for save_skill / list_skills, and after the answer when the run is recorded and patch or save proposals are made."],
    ["render", 212, 490, "file", "renderers", "tool", "Renderers (render/): Typst → PDF, python-docx → Word, self-contained HTML, XlsxWriter → Excel, Markdown — one build, every format."],
    ["chromium", 428, 490, "eye", "headless check", "tool", "Headless Chromium (browser.py): every built dashboard, visual and HTML page is opened and checked — panels drawn, KPIs filled, no script errors — before you see it."],
    ["curation", 110, 582, "circle-check", "curation engine", "spine", "Curation engine (request/curation.py): curate audits the run against the plan — did every ask leave something behind? — and one bounded continuation picks up what was missed."],
    ["critique", 220, 582, "badge-check", "critique layer", "spine", "Critique layer (critique.py): four deterministic critics read the answer against the run's own evidence — SQL against the window and the decisions, every figure against the query results and datasets, the answer contract, the chart specs. Under Thinking a model critic (one no-tools call) reads it too and a blocking finding sends the agent back for one repair run. Off: not checked."],
    ["evaluation", 330, 582, "flask-conical", "evaluation", "spine", "Evaluation layer (evaluation.py, harness.py): one row per answer in DAA_EVALS — the findings, the run's economics, the Thinking and Memory modes and a formula grade A–D (NULL when not checked); the trace of every tool call with the answer; links answer ↔ queries ↔ decisions. Thumbs and corrections update the grade later."],
    ["answer", 440, 582, "check", "answer", "spine", "The answer: the message, the queries, the charts and the files, saved to the conversation (DAA_MESSAGES, DAA_QUERY_LOG, DAA_FILES)."],
  ];
  // edges: [id, from, to, kind (spine | fan | bus | aux)]
  const EDGES = [
    ["e_user_intake", "user", "intake_in", "spine"],
    ["e_row", "docs", "orchestrator", "rail"],
    ["e_orch_agent", "orchestrator", "agent", "spine"],
    ["e_agent_mcp", "agent", "mcp", "spine"],
    ["e_agent_you", "agent", "you", "aux"],
    ["e_mcp_bus", "mcp", "bus", "bus"],
    ["e_bus_catalogt", "bus", "catalogt", "bus"], ["e_bus_doct", "bus", "doct", "bus"], ["e_bus_guard", "bus", "guard", "bus"], ["e_bus_oracle_col", "bus", "oracle", "bus"],
    ["e_guard_oracle", "guard", "oracle", "aux"],
    ["e_catalogt_analysis", "catalogt", "analysis", "col"], ["e_analysis_dashboard", "analysis", "dashboard", "col"], ["e_dashboard_memory", "dashboard", "memory", "col"],
    ["e_doct_charts", "doct", "charts", "col"], ["e_charts_docstudio", "charts", "docstudio", "col"], ["e_docstudio_render", "docstudio", "render", "col"],
    ["e_guard_diagrams", "guard", "diagrams", "col"], ["e_diagrams_files", "diagrams", "files", "col"], ["e_files_skills", "files", "skills", "col"],
    ["e_oracle_visuals", "oracle", "visuals", "col"], ["e_visuals_etl", "visuals", "etl", "col"], ["e_etl_chromium", "etl", "chromium", "col"],
    ["e_agent_curation", "agent", "curation", "spine"],
    ["e_curation_critique", "curation", "critique", "spine"],
    ["e_critique_evaluation", "critique", "evaluation", "spine"],
    ["e_evaluation_answer", "evaluation", "answer", "spine"],
  ];
  const COL_OF = { catalogt: ["catalogt", "analysis", "dashboard", "memory"], doct: ["doct", "charts", "docstudio", "render"], guard: ["guard", "diagrams", "files", "skills"], oracle: ["oracle", "visuals", "etl", "chromium"] };
  const BUS_Y = 228;

  // tool name → node, plus the sub-stage (plan | talk | build) of the three studio engines
  const TOOL_NODE = {}, SUB = {};
  const map = (node, names, sub) => names.forEach(n => { TOOL_NODE[n] = node; if (sub) SUB[n] = sub; });
  map("catalogt", ["list_tables", "describe_table", "sample_values", "search_schema", "related_tables", "search_past_queries", "check_objects", "discover", "join_path", "table_freshness", "find_values", "recall"]);
  map("doct", ["list_documents", "document_outline", "read_document", "read_part", "search_documents", "document_sql", "view_image", "load_table_part", "document_structure_from", "sql_lineage"]);
  map("guard", ["run_query", "validate_sql", "extract", "profile_table"]);
  map("analysis", ["analyze", "dataset_rows", "list_datasets", "delete_dataset", "detect_anomalies", "compare_distributions"]);
  map("charts", ["render_chart", "recommend_visuals", "list_charts"]);
  map("diagrams", ["render_diagram", "erd_diagram"]);
  map("visuals", ["visual_plan"], "plan"); map("visuals", ["update_visual", "get_visual", "list_visuals"], "talk"); map("visuals", ["build_visual", "render_html_visual"], "build");
  map("dashboard", ["dashboard_questions", "propose_dashboard", "plan_dashboard"], "plan"); map("dashboard", ["update_dashboard", "replace_dashboard", "get_dashboard", "list_dashboards", "dashboard_brand", "dashboard_feedback"], "talk"); map("dashboard", ["build_dashboard"], "build");
  map("docstudio", ["document_questions", "propose_document", "plan_document", "plan_report"], "plan");
  map("docstudio", ["update_document", "get_document", "document_feedback", "write_section", "add_section", "add_table", "add_chart", "add_diagram", "add_code", "add_kpis", "cite", "get_report", "remove_block", "set_report_theme", "add_image", "restyle_block"], "talk");
  map("docstudio", ["build_document", "build_report"], "build");
  map("files", ["create_file", "create_image", "list_files", "file_info", "image_info", "image_transform"]);
  map("etl", ["etl_plan", "etl_step", "informatica_spec"]);
  map("you", ["ask_user"]); map("curation", ["curate"]); map("critique", ["critique"]);
  map("memory", ["remember", "forget", "pin_dataset", "recall_conversations", "correct"]);
  map("skills", ["save_skill", "list_skills"]);
  // what the caption says when a tool is called ("calling …", "running MCP …")
  const VERB = { catalogt: "Calling discovery engine", doct: "Running MCP: document tools", guard: "Running MCP: SQL guard", analysis: "Calling analysis engine", charts: "Calling chart engine", diagrams: "Calling diagram engine",
                 visuals: "Calling Visual Studio", dashboard: "Calling dashboard vision engine", docstudio: "Calling document generation engine", files: "Calling file engine", etl: "Calling ETL engine", you: "Asking you", curation: "Calling curation engine", critique: "Calling critique layer", memory: "Calling memory engine", skills: "Calling skill engine" };
  const SUBVERB = { dashboard: { plan: "vision/planning engine", talk: "communicator", build: "frontend engine → headless check" }, docstudio: { plan: "planning engine", talk: "communicator", build: "renderers (PDF · Word · HTML · Excel)" }, visuals: { plan: "planning engine", talk: "communicator", build: "frontend engine → headless check" } };

  const state = { open: false, built: false, run: null, timer: null, labels: true };
  const els = {};
  const nodeEl = {}, edgeEl = {}, pos = {};
  NODES.forEach(n => { pos[n[0]] = { x: n[1], y: n[2] }; });
  pos.intake_in = { x: 260, y: 64 }; pos.bus = { x: 340, y: BUS_Y };

  function svg(tag, attrs, parent) { const e = document.createElementNS(NS, tag); for (const k in attrs) e.setAttribute(k, attrs[k]); if (parent) parent.appendChild(e); return e; }
  function el(tag, cls, text) { const n = document.createElement(tag); if (cls) n.className = cls; if (text !== undefined && text !== null) n.textContent = text; return n; }
  function icon(name, cls) { if (UI && UI.icon) return UI.icon(name, cls); const s = svg("svg", { class: "ic" + (cls ? " " + cls : "") }); svg("use", { href: `#i-${name}` }, s); return s; }
  function fmtDur(sec) { sec = Math.max(0, Math.round(sec)); const m = Math.floor(sec / 60), s2 = sec % 60; return m ? `${m} min ${String(s2).padStart(2, "0")} s` : `${s2} s`; }

  // path for an edge; edges to the bus and the columns are orthogonal, the agent → curation edge is an arc on the left
  function edgePath(from, to, kind) {
    const a = pos[from], b = pos[to];
    if (kind === "rail") return `M${a.x},${a.y} L${b.x},${b.y}`;
    if (from === "user") return `M${a.x},${a.y + 16} L${b.x},${b.y}`;
    if (from === "orchestrator" && to === "agent") return `M${a.x},${a.y + 14} L${a.x},${134} L${b.x},${134} L${b.x},${b.y - 16}`;
    if (from === "agent" && to === "curation") return `M${a.x - 12},${a.y + 11} C${22},${250} ${22},${560} ${b.x - 12},${b.y - 11}`;
    if (from === "mcp" && to === "bus") return `M${a.x},${a.y + 16} L${a.x},${BUS_Y} M${104},${BUS_Y} L${428},${BUS_Y}`;
    if (from === "bus") return `M${b.x},${BUS_Y} L${b.x},${b.y - 16}`;
    if (kind === "col") return `M${a.x},${a.y + 16} L${b.x},${b.y - 16}`;
    if (from === "guard" && to === "oracle") return `M${a.x + 16},${a.y} L${b.x - 16},${b.y}`;
    if (from === "agent" && to === "mcp") return `M${a.x + 16},${a.y} L${b.x - 16},${b.y}`;
    if (from === "agent" && to === "you") return `M${a.x - 16},${a.y} L${b.x + 16},${b.y}`;
    if (a.y === b.y) return `M${a.x + 16},${a.y} L${b.x - 16},${b.y}`;
    return `M${a.x},${a.y} L${b.x},${b.y}`;
  }
  // the packet route from the agent to a tool node (and back): agent → MCP → bus → column → node
  function routeTo(node) {
    const p = pos[node]; const col = Object.keys(COL_OF).find(k => COL_OF[k].includes(node)); const top = pos[col || "guard"];
    const pts = [[pos.agent.x + 16, pos.agent.y], [pos.mcp.x - 16, pos.mcp.y], [pos.mcp.x, pos.mcp.y + 16], [pos.mcp.x, BUS_Y], [top.x, BUS_Y]];
    const chain = COL_OF[col] || []; for (const n of chain) { pts.push([pos[n].x, pos[n].y]); if (n === node) break; }
    return pts;
  }
  function pathOf(pts) { return pts.map((p, i) => (i ? "L" : "M") + p[0] + "," + p[1]).join(" "); }
  const ARC = () => [[pos.agent.x - 12, pos.agent.y + 11], [22, 250], [22, 560], [pos.curation.x - 12, pos.curation.y - 11]];
  const ROW = (from, to) => [[pos[from].x + 16, pos[from].y], [pos[to].x - 16, pos[to].y]];

  // ---------------------------------------------------------------- build --
  function build() {
    if (state.built) return;
    const host = $("#page-chat"); if (!host) return;
    const pop = el("aside", "flow hidden"); pop.id = "flow-pop"; pop.setAttribute("aria-label", "How the agent works"); pop.setAttribute("role", "region");
    const head = el("header", "flow-head");
    head.appendChild(el("h3", null, "How it works"));
    const meta = el("span", "flow-meta"); head.appendChild(meta);
    const modesChip = el("span", "flow-modes hidden"); modesChip.title = "The run's modes: Thinking (what the critique layer does after the answer) and Memory (whether the memory engine reads and writes). The sliders button in the chat bar changes them."; head.appendChild(modesChip);
    const lab = el("button", "icon-btn small"); lab.type = "button"; lab.title = "Show or hide the node names"; lab.setAttribute("aria-label", "Node names"); lab.appendChild(icon("list"));
    lab.addEventListener("click", () => { state.labels = !state.labels; pop.classList.toggle("nolabels", !state.labels); lab.classList.toggle("on", state.labels); try { localStorage.setItem("daa.flow.labels", state.labels ? "1" : "0"); } catch (_) { /* ignore */ } });
    lab.classList.add("on"); head.appendChild(lab);
    const close = el("button", "icon-btn"); close.type = "button"; close.setAttribute("aria-label", "Close"); close.title = "Close (Esc)"; close.appendChild(icon("x")); close.addEventListener("click", () => setOpen(false)); head.appendChild(close);
    pop.appendChild(head);

    const body = el("div", "flow-body");
    const g = svg("svg", { class: "flow-graph", viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": "The route of the current question through the tool" }, body);
    // groups (drawn first, under everything)
    svg("rect", { class: "flow-group", x: 36, y: 64, width: 448, height: 44, rx: 22 }, g);
    svg("text", { class: "flow-grouplabel", x: 38, y: 57 }, g).textContent = "request engines";
    svg("rect", { class: "flow-group", x: 48, y: 246, width: 440, height: 282, rx: 18 }, g);
    svg("text", { class: "flow-grouplabel", x: 52, y: 240 }, g).textContent = "behind the MCP server · all read-only";
    const edgesG = svg("g", { class: "flow-edges" }, g), packetsG = svg("g", { class: "flow-packets" }, g), nodesG = svg("g", { class: "flow-nodes" }, g);
    EDGES.forEach(([id, from, to, kind]) => {
      const p = svg("path", { class: `flow-edge ${kind}`, d: edgePath(from, to, kind), id: `fe-${id}` }, edgesG);
      const len = p.getTotalLength ? Math.max(1, p.getTotalLength()) : 400;
      p.style.strokeDasharray = kind === "rail" ? "" : String(len); p.style.strokeDashoffset = kind === "rail" ? "" : String(len);
      edgeEl[id] = p;
    });
    NODES.forEach(([id, x, y, ic, label, kind, desc]) => {
      const n = svg("g", { class: `flow-node ${kind}`, transform: `translate(${x},${y})`, "data-id": id, "data-state": "hidden", tabindex: "0" }, nodesG);
      svg("title", {}, n).textContent = `${label}: ${desc}`;
      const r = kind === "engine" ? 14 : 16;
      svg("circle", { class: "halo", r: r + 5 }, n);
      svg("circle", { class: "disc", r }, n);
      const gs = kind === "engine" ? 13 : 16;
      const u = svg("use", { href: `#i-${ic}`, class: "glyph", x: -gs / 2, y: -gs / 2, width: gs, height: gs }, n);
      void u;
      svg("use", { href: "#i-check", class: "tick", x: -6, y: -6, width: 12, height: 12 }, n);
      svg("use", { href: "#i-x", class: "cross", x: -6, y: -6, width: 12, height: 12 }, n);
      const badge = svg("g", { class: "badge", transform: `translate(${r - 2},${-r + 2})` }, n); svg("circle", { r: 7 }, badge); svg("text", { "text-anchor": "middle", dy: "3" }, badge);
      if (SUBVERB[id]) { const dots = svg("g", { class: "subs", transform: `translate(0,${r + 6})` }, n); ["plan", "talk", "build"].forEach((k, i) => svg("circle", { class: "sub", "data-sub": k, cx: (i - 1) * 6, cy: 0, r: 2 }, dots)); }
      const ly = kind === "engine" ? r + 12 + (NODES.findIndex(nn => nn[0] === id) % 2 ? 11 : 0) : (SUBVERB[id] ? r + 19 : r + 12);
      svg("text", { class: "lbl", y: ly, "text-anchor": "middle" }, n).textContent = label;
      nodeEl[id] = n;
    });
    pop.appendChild(body);
    const cap = el("p", "flow-cap", ""); pop.appendChild(cap);
    const foot = el("footer", "flow-foot");
    const legend = el("span", "flow-legend"); [["active", "working"], ["done", "done"], ["wait", "waiting"], ["bad", "rejected"], ["idle", "off / not used"]].forEach(([k, t]) => { const s = el("span", `lg ${k}`); s.appendChild(el("i")); s.appendChild(document.createTextNode(t)); legend.appendChild(s); });
    foot.appendChild(legend);
    const note = el("span", "flow-note"); note.appendChild(icon("lock", "sm")); note.appendChild(document.createTextNode("read-only · logged")); foot.appendChild(note);
    pop.appendChild(foot);
    host.appendChild(pop);
    Object.assign(els, { pop, meta, cap, graph: g, packets: packetsG, modes: modesChip });
    try { if (localStorage.getItem("daa.flow.labels") === "0") lab.click(); } catch (_) { /* ignore */ }
    state.built = true;
    idle();
  }

  // ---------------------------------------------------------- primitives --
  function node(id) { return nodeEl[id]; }
  function reveal(id) { const n = node(id); if (!n) return; if (n.dataset.state === "hidden" || n.dataset.state === "ghost") { n.dataset.state = "idle"; n.classList.remove("pop"); void n.getBoundingClientRect(); n.classList.add("pop"); } }
  function setN(id, st, hold) {                                   // hidden | idle | active | done | wait | warn | bad | writing
    const n = node(id); if (!n) return; reveal(id);
    if (hold && n.dataset.state === "bad" && st !== "bad") return;   // a rejected node stays red for the rest of the run
    n.dataset.state = st;
  }
  function badge(id, k) { const n = node(id); if (!n) return; const t = $(".badge text", n); n.classList.add("counted"); t.textContent = String(k); }
  function sub(id, k) { const n = node(id); if (!n) return; const c = $(`.sub[data-sub="${k}"]`, n); if (c) c.classList.add("on"); }
  function edge(id, st) { const e = edgeEl[id]; if (!e) return; if (!e.classList.contains("drawn")) { e.classList.add("drawn"); e.style.strokeDashoffset = "0"; } if (st) { e.classList.remove("ok", "bad", "warn", "live"); if (st !== "live") e.classList.add(st); } }
  function unedge(id) { const e = edgeEl[id]; if (e) e.classList.remove("ok", "bad", "warn", "live"); }
  function packet(pts, dur, cls, reverse) {
    if (REDUCED || !state.open) return;
    const path = pathOf(reverse ? pts.slice().reverse() : pts);
    const c = svg("circle", { class: `flow-packet ${cls || ""}`, r: 3.5 }, els.packets);
    const m = svg("animateMotion", { dur: `${dur || 0.6}s`, path, fill: "freeze", begin: "indefinite", calcMode: "linear" }, c);
    m.addEventListener("endEvent", () => c.remove());
    setTimeout(() => c.remove(), (dur || 0.6) * 1000 + 150);
    try { m.beginElement(); } catch (_) { c.remove(); }
  }
  const P = (from, to) => [[pos[from].x, pos[from].y], [pos[to].x, pos[to].y]];
  function cap(text, tone) { els.cap.textContent = text || ""; els.cap.dataset.tone = tone || ""; }
  function idle() {
    if (!state.built) return;
    Object.keys(nodeEl).forEach(id => { const n = nodeEl[id]; n.dataset.state = "hidden"; n.classList.remove("counted", "pop"); $(".badge text", n).textContent = ""; $$(".sub", n).forEach(c => c.classList.remove("on")); });
    Object.keys(edgeEl).forEach(id => { const e = edgeEl[id]; e.classList.remove("drawn", "ok", "bad", "warn", "live"); if (e.classList.contains("rail")) return; e.style.strokeDashoffset = e.style.strokeDasharray; });
    $$(".flow-packet", els.packets).forEach(p => p.remove());
    els.meta.textContent = "";
    cap(state.run ? "" : "Ask a question to watch its route form up.");
    setLive(false);
    // the spine is always visible as a faint skeleton so the panel is never empty
    ["user", "agent", "mcp", "curation", "critique", "evaluation", "answer"].forEach(id => { nodeEl[id].dataset.state = "ghost"; });
    if (els.modes) { els.modes.classList.add("hidden"); els.modes.textContent = ""; }
  }
  function setLive(on) { const b = $("#btn-flow"); if (b) b.classList.toggle("live", on); clearInterval(state.timer); state.timer = null; if (on) state.timer = setInterval(tick, 1000); }
  function tick() { const r = state.run; if (!r || !state.built) return; const bits = [fmtDur((Date.now() - r.started) / 1000)]; if (r.planMin) bits.push(`/ ~${r.planMin} min`); if (r.calls) bits.push(`${r.calls} call${r.calls === 1 ? "" : "s"}`); els.meta.textContent = bits.join(" · "); }
  function later(ms, fn) { const r = state.run; if (REDUCED) { fn(); return; } setTimeout(() => { if (state.run === r && !(r && r.ended)) fn(); }, ms); }

  // -------------------------------------------------------------- lifecycle --
  const FLOW = {};
  FLOW.start = (info) => {
    build(); if (!state.built) return;
    state.run = { started: Date.now(), calls: 0, queries: 0, blocked: 0, charts: 0, files: 0, dashboards: 0, reports: 0, text: false, planMin: 0, pending: null, pendingName: null, counts: {}, modes: null, grade: null, repaired: false, critiqued: false };
    idle();
    const i = info || {};
    setN("user", "done"); edge("e_user_intake", "live");
    packet([[pos.user.x, pos.user.y + 16], [pos.intake_in.x, pos.intake_in.y]], 0.35);
    edge("e_row");
    if (i.docs) { later(300, () => { setN("docs", "active"); cap(`Calling document engine: ${i.docs} attachment${i.docs === 1 ? "" : "s"} → parts (sheets, SQL, sections, images)`); }); }
    else reveal("docs");
    cap(i.resumed ? "Re-attaching to the run that is still going" : `Question received${i.target ? " for " + i.target.replace("/", " · ") : ""}${i.context ? " · context from " + i.context + " conversation" + (i.context === 1 ? "" : "s") : ""}`);
    setLive(true); tick();
  };
  // the intake engines run deterministically before the brief event; replay them in order with a short stagger
  function replayIntake(ev) {
    const r = state.run; if (!r) return;
    const u = ev.understanding || {}, rq = ev.request || {};
    const asks = rq.asks && rq.asks.length ? rq.asks.length : (u.deliverables && u.deliverables.length ? u.deliverables.length : 1);
    const steps = [
      ["docs", ev.documents ? "done" : "idle", ev.documents ? `Document engine: ${ev.documents} document${ev.documents === 1 ? "" : "s"} extracted into parts` : null],
      ["catalog", "done", "Catalog: data dictionary of the target loaded into the agent's prompt"],
      ["intent", "done", u.intent ? `Calling intent engine: read as "${u.intent}"` + (u.mode ? ` (${u.mode})` : "") : "Calling intent engine"],
      ["inference", "done", `Calling inference engine: ${asks} ask${asks === 1 ? "" : "s"}` + (rq.questions ? ` · ${rq.questions} reference${rq.questions === 1 ? "" : "s"} to settle with you` : "") + (ev.subjects && ev.subjects.length ? ` · subjects: ${ev.subjects.slice(0, 3).join(", ")}` : "")],
      ["planning", "done", `Calling planning engine: ${rq.order && rq.order.length ? "order " + rq.order.join(" → ") : "one work package"}`],
      ["communication", "done", `Calling communication engine: brief${asks === 1 ? "" : "s"} for ${asks === 1 ? "the" : asks} downstream engine${asks === 1 ? "" : "s"}`],
      ["clarify", ev.discrepancies && ev.discrepancies.some(d => d.severity === "stop") ? "bad" : (ev.discrepancies && ev.discrepancies.length ? "warn" : "done"),
        ev.discrepancies && ev.discrepancies.length ? `Clarify: ${ev.discrepancies.length} discrepanc${ev.discrepancies.length === 1 ? "y" : "ies"}` + (ev.discrepancies.some(d => d.severity === "stop") ? " — hard stop, asking you first" : " noted, continuing") : "Clarify: no discrepancies"],
      ["orchestrator", "done", ev.plan ? `Assigning engine: ${ev.plan}` : "Assigning engine"],
    ];
    // v7.1 / v7.3 / v7.4: what else the brief carried -- the memory block, a compiled skill, the run modes
    const mem = ev.memory || {};
    if (mem.off) steps.push(["memory", "idle", "Memory engine: off for this run — nothing from earlier turns or chats loaded, nothing will be remembered"]);
    else if (mem.resuming || mem.decisions || mem.defaults || (mem.recall && mem.recall.length) || mem.rollover) {
      const bits = []; if (mem.resuming) bits.push(`resuming the stopped run${mem.left ? ` (${mem.left} ask${mem.left === 1 ? "" : "s"} left)` : ""}`);
      if (mem.decisions) bits.push(`${mem.decisions} decision${mem.decisions === 1 ? "" : "s"} in force`); if (mem.defaults) bits.push(`${mem.defaults} of your usual`);
      if (mem.recall && mem.recall.length) bits.push(`${mem.recall.length} earlier conversation${mem.recall.length === 1 ? "" : "s"} matched`); if (mem.rollover) bits.push(`fresh session seeded with the summary (${mem.rollover})`);
      steps.push(["memory", "done", "Memory engine → brief: " + bits.join(" · ")]);
    }
    if (ev.skill && ev.skill.name) steps.push(["skills", "done", `Skill engine → brief: ${ev.skill.kind === "stack" ? "stack" : "skill"} ${ev.skill.name} compiled, ${ev.skill.steps} step${ev.skill.steps === 1 ? "" : "s"}${ev.skill.values && Object.keys(ev.skill.values).length ? " · inputs " + Object.entries(ev.skill.values).map(([k, v]) => `${k} = ${v}`).join(", ") : ""}${ev.skill.stale && ev.skill.stale.length ? ` · ${ev.skill.stale.length} stale recipe(s)` : ""}`]);
    if (ev.modes) setModes(ev.modes);
    r.phase = "intake";
    const apply = (id, st) => { if (nodeEl[id].dataset.state !== "bad") setN(id, st === "idle" ? "idle" : st); };
    if (REDUCED) { steps.forEach(([id, st, text]) => { apply(id, st); if (text) cap(text, st === "bad" ? "bad" : st === "warn" ? "warn" : ""); }); }
    else steps.forEach(([id, st, text], k) => setTimeout(() => {
      if (state.run !== r) return;
      if (r.ended || r.phase !== "intake") { apply(id, st); return; }            // the run moved on: settle the node, keep the newer caption
      if (k && pos[id].y === 86) packet([[pos[steps[k - 1][0]].x, 86], [pos[id].x, 86]], 0.17, "", false);
      else if (k) packet([[pos.orchestrator.x, pos.orchestrator.y + 14], [pos.orchestrator.x, 134], [pos[id].x, 134], [pos[id].x, pos[id].y - 16]], 0.3);
      setN(id, st === "idle" ? "idle" : "active");
      if (text) cap(text, st === "bad" ? "bad" : st === "warn" ? "warn" : "");
      setTimeout(() => { if (state.run === r && nodeEl[id].dataset.state === "active") apply(id, st); }, 140);
    }, k * 170));
    if (ev.plan) { const m = /~\s*(\d+)\s*min/.exec(ev.plan); if (m) r.planMin = Number(m[1]); }
  }
  const MODE_WORD = { thinking: { off: "Thinking off", check: "Check", deep: "Thinking on" }, memory: { off: "Memory off", use: "Memory: use", learn: "Memory: learn" } };
  function setModes(m) {
    const r = state.run; if (!r || !m) return; r.modes = { thinking: m.thinking, memory: m.memory };
    if (els.modes) { els.modes.textContent = `${MODE_WORD.thinking[m.thinking] || m.thinking} · ${MODE_WORD.memory[m.memory] || m.memory}`; els.modes.dataset.thinking = m.thinking || ""; els.modes.dataset.memory = m.memory || ""; els.modes.classList.remove("hidden"); }
    if (m.thinking === "off") { reveal("critique"); nodeEl.critique.dataset.state = "idle"; }
  }
  function critiqueStart(text) {
    const r = state.run; if (!r) return; r.critiqued = true;
    setN("curation", nodeEl.curation.dataset.state === "ghost" || nodeEl.curation.dataset.state === "idle" ? "done" : nodeEl.curation.dataset.state);
    edge("e_agent_curation"); edge("e_curation_critique", "live"); setN("critique", "active"); packet(ROW("curation", "critique"), 0.3); cap(text);
  }
  function callTool(name) {
    const r = state.run; const id = TOOL_NODE[name] || "files"; r.phase = "run";
    r.calls += 1; r.counts[id] = (r.counts[id] || 0) + 1;
    if (id === "you") { setN("you", "wait"); edge("e_agent_you", "warn"); packet(P("agent", "you"), 0.4, "warn"); cap("Asking you: ask_user → a multiple-choice question with a recommended option", "warn"); return; }
    if (id === "curation") { setN("curation", "active"); edge("e_agent_curation", "live"); packet(ARC(), 0.6); cap("Calling curation engine: curate → coverage of every ask"); return; }
    if (id === "critique") { edge("e_agent_curation", "live"); packet(ARC(), 0.6); later(600, () => critiqueStart("Calling critique layer (in-run self-check): critique → SQL, figures, contract, visuals of the draft")); return; }
    r.pending = id; r.pendingName = name;
    setN("agent", "active"); setN("mcp", "active"); edge("e_agent_mcp", "live"); edge("e_mcp_bus");
    const col = Object.keys(COL_OF).find(k => COL_OF[k].includes(id)); edge(`e_bus_${col === "oracle" ? "oracle_col" : col}`);
    const chain = COL_OF[col] || []; for (let k = 1; k < chain.length; k++) { edge(`e_${chain[k - 1]}_${chain[k]}`); if (chain[k] === id) break; }
    setN(id, "active", true); badge(id, r.counts[id]);
    if (SUB[name]) sub(id, SUB[name]);
    packet(routeTo(id), 0.7);
    const sv = SUB[name] && SUBVERB[id] ? ` → ${SUBVERB[id][SUB[name]]}` : "";
    cap(`${VERB[id] || "Running MCP"}: ${name}${sv}${id === "guard" ? " → parse, SELECT-only check, row cap" : ""}`);
  }
  function toolResult(ev) {
    const r = state.run; const name = ev.name || r.pendingName; const id = TOOL_NODE[name] || r.pending || "files";
    if (id === "you") { return; }
    if (id === "curation") { const miss = ev.coverage && (ev.coverage.missing || []).length; setN("curation", miss ? "warn" : "done"); cap(`Curation engine: ${ev.summary || (miss ? "something still missing" : "every ask covered")}`, miss ? "warn" : "ok"); return; }
    if (id === "critique") { const disabled = ev.disabled || (ev.summary && /disabled/i.test(ev.summary)); setN("critique", disabled ? "idle" : "done"); cap(disabled ? "Critique layer: disabled for this run (Thinking off) — the agent checks its own figures" : `Critique layer: ${ev.summary || "draft checked"} → back to the agent`, disabled ? "warn" : "ok"); later(500, () => { if (state.run === r) setN("agent", "active"); }); return; }
    let tone = "ok", text = "";
    if (ev.query) {
      const q = ev.query; r.queries += 1;
      if (q.status === "OK") { edge("e_guard_oracle", "ok"); setN("oracle", "done", true); packet(P("guard", "oracle"), 0.3); later(300, () => packet(P("guard", "oracle"), 0.3, "", true)); text = `SQL guard ✓ read-only → Oracle: ${q.row_count !== undefined && q.row_count !== null ? q.row_count.toLocaleString() + " rows" : "done"}${q.elapsed_ms ? " in " + (q.elapsed_ms / 1000).toFixed(1) + " s" : ""}${q.truncated ? " (capped)" : ""}`; }
      else if (q.status === "GUARD_BLOCKED") { r.blocked += 1; tone = "bad"; edge("e_guard_oracle", "bad"); setN("guard", "bad"); reveal("oracle"); text = "SQL guard REJECTED the statement (not a read-only SELECT) — route to Oracle closed, nothing ran"; }
      else if (q.status === "TIMEOUT") { tone = "warn"; edge("e_guard_oracle", "warn"); setN("oracle", "warn"); text = "Oracle: timed out at the environment's limit — the agent moves on with what it has"; }
      else { tone = "bad"; edge("e_guard_oracle", "bad"); setN("oracle", "bad"); text = `Oracle error: ${String(q.error || q.status || "").slice(0, 90)}`; }
    }
    else if (ev.dataset) { setN("analysis", "done", true); text = `Dataset ${ev.dataset.name || ""} stored (parquet) → DuckDB${ev.dataset.rows !== undefined ? " · " + ev.dataset.rows + " rows" : ""}`; }
    else if (ev.chart) { r.charts += 1; text = `Chart engine: ${ev.chart.type || "chart"} drawn — ${ev.chart.title || ""}`.slice(0, 100); }
    else if (ev.diagram) { r.charts += 1; text = `Diagram engine: ${ev.diagram.title || "diagram"} rendered (Mermaid)`; }
    else if (ev.visual) { r.charts += 1; setN("chromium", "done", true); edge("e_etl_chromium"); packet(P("visuals", "chromium"), 0.3); text = `Visual Studio: ${ev.visual.title || "visual"} built and checked in headless Chromium`; }
    else if (ev.dashboard) { r.dashboards += 1; sub("dashboard", "build"); setN("chromium", "done", true); edge("e_etl_chromium"); text = `Dashboard engine: frontend engine built the page · headless check${ev.warnings && ev.warnings.length ? ": " + ev.warnings.length + " notes" : " passed"}`; if (ev.warnings && ev.warnings.length) tone = "warn"; }
    else if (ev.report) { r.reports += 1; sub("docstudio", "build"); setN("render", "done", true); edge("e_docstudio_render"); packet(P("docstudio", "render"), 0.3); text = `Document Studio → renderers: ${(ev.files || []).map(f => (f.kind || "").toUpperCase()).filter(Boolean).join(", ") || "built"}${ev.report.warnings && ev.report.warnings.length ? " · " + ev.report.warnings.length + " warnings" : ""}`; }
    else if (ev.file) { r.files += 1; text = `File engine: ${ev.file.file_name || "file"} ready`; }
    else if (ev.questions_answered) { setN("you", "done"); edge("e_agent_you", "ok"); packet(P("agent", "you"), 0.4, "", true); setN("agent", "active"); cap("Your answers are in → agent continues", "ok"); return; }
    else if (ev.questions_skipped) { setN("you", "done"); edge("e_agent_you", "ok"); setN("agent", "active"); cap("Skipped → agent continues with the recommended options", "ok"); return; }
    else if (ev.profile) { setN("analysis", "done", true); text = `Analysis engine: ${ev.profile.table || "table"} profiled · anomaly detection run`; }
    else if (ev.ok === false && ev.error) { tone = "warn"; text = `${name}: ${String(ev.error).slice(0, 90)}`; }
    else text = `${name}: done`;
    if (ev.interrupted) { tone = "bad"; text = `${name}: interrupted — ${String(ev.error || "").slice(0, 80)}`; }
    const nodeTone = tone === "ok" ? "done" : tone;
    if (id !== "guard" || tone === "ok") setN(id, nodeTone, true); else if (tone !== "bad") setN(id, nodeTone);
    if (ev.query && tone === "ok") setN("guard", "done", true);
    packet(routeTo(id), 0.7, tone === "ok" ? "" : tone, true);
    r.pending = null; r.pendingName = null;
    later(700, () => { if (state.run === r && !r.pending) { setN("mcp", "idle", true); setN("agent", "active"); } });
    cap(text, tone === "ok" ? "" : tone);
  }
  FLOW.event = (ev) => {
    if (!state.built || !state.run || !ev) return;
    const r = state.run;
    switch (ev.type) {
      case "status": {
        const t = String(ev.text || "");
        if (/^Loading schema/.test(t)) { setN("catalog", "active"); cap("Catalog: loading the data dictionary of " + t.replace(/^Loading schema for\s*/, "")); }
        else if (/^Starting Claude/.test(t)) { r.phase = "run"; setN("agent", "active"); setN("mcp", "idle"); edge("e_orch_agent", "live"); packet([[pos.orchestrator.x, pos.orchestrator.y + 14], [pos.orchestrator.x, 134], [pos.agent.x, 134], [pos.agent.x, pos.agent.y - 16]], 0.5); cap("Calling agent: Claude Code (claude -p) on your seat · starting the Oracle MCP server"); }
        else if (/^Curation:/.test(t)) { setN("curation", "active"); edge("e_agent_curation", "live"); cap("Curation engine: " + t.replace(/^Curation:\s*/, ""), "warn"); }
        else if (/^Modes --/.test(t)) { const m = /Thinking:\s*(\w+).*Memory:\s*(\w+)/.exec(t); if (m) setModes({ thinking: { Off: "off", Check: "check", Thinking: "deep" }[m[1]] || m[1].toLowerCase(), memory: m[2].toLowerCase() }); cap("Modes: " + t.replace(/^Modes --\s*/, "")); }
        else if (/^Modes:/.test(t)) { cap(t, "warn"); }
        else if (/^Memory off/.test(t)) { reveal("memory"); nodeEl.memory.dataset.state = "idle"; cap("Memory engine: " + t, "warn"); }
        else if (/^Memory:/.test(t)) { setN("memory", "done"); cap("Memory engine: " + t.replace(/^Memory:\s*/, "")); }
        else if (/^Skill /.test(t)) { setN("skills", ev.warn ? "warn" : "done"); cap("Skill engine: " + t, ev.warn ? "warn" : ""); }
        else if (/^Thinking: a critic/.test(t)) { critiqueStart("Critique layer → model critic (Thinking): a second, tool-less call reads the answer against the question and the queries"); }
        else if (/repairing once/.test(t)) { setN("critique", "warn"); edge("e_curation_critique", "warn"); setN("agent", "active"); r.repaired = true; packet(ARC(), 0.7, "warn", true); cap("Critique layer: " + t.replace(/^(Thinking|Critique):\s*/, "") + " → the agent is resumed with the findings", "warn"); }
        else if (/^Critique: repaired/.test(t)) { setN("critique", "done"); edge("e_curation_critique", "ok"); cap("Critique layer: " + t.replace(/^Critique:\s*/, ""), "ok"); }
        else if (/^Critique:/.test(t)) { if (!r.critiqued) critiqueStart(""); const bad = /blocking/.test(t); setN("critique", bad ? "warn" : "done"); cap("Critique layer: " + t.replace(/^Critique:\s*/, ""), bad ? "warn" : ""); }
        else if (/^Not checked/.test(t)) { reveal("critique"); nodeEl.critique.dataset.state = "idle"; cap("Critique layer: not checked — Thinking is off for this run", "warn"); }
        else if (/denied by policy/i.test(t)) { setN("mcp", "bad"); cap("Policy denied a tool call — route rejected", "bad"); }
        else if (/^Claude API retry/.test(t)) { setN("agent", "warn"); cap("Agent: retrying the Claude API…", "warn"); }
        else if (/^Stopped|^Stopping/.test(t)) { setN("agent", "warn"); cap(t, "warn"); }
        else if (r.pending) cap(`${VERB[r.pending] || "Running MCP"}: ${t}`);
        break;
      }
      case "brief": replayIntake(ev); break;
      case "tool_call": callTool(ev.name); break;
      case "tool_result": toolResult(ev); break;
      case "text":
        r.phase = "run";
        if (!r.text) { r.text = true; setN("answer", "writing"); edge("e_agent_curation"); packet([[pos.agent.x + 16, pos.agent.y], [pos.mcp.x - 16, pos.mcp.y]], 0.3); }
        if (!r.pending) { setN("agent", "writing"); cap("Agent: writing the answer"); }
        break;
      case "questions": setN("you", "wait"); edge("e_agent_you", "warn"); setN("agent", "wait"); cap(`Waiting for you: ${(ev.questions || []).length} question${(ev.questions || []).length === 1 ? "" : "s"} above the message box`, "warn"); break;
      case "replace_answer": { setN("agent", "writing"); setN("answer", "writing"); packet(ARC(), 0.6); cap("Repair run: the agent's new answer replaces the draft; the critics read it again"); break; }
      case "critique": {
        const m = ev.modes || {}; if (ev.modes) setModes(ev.modes);
        const findings = ev.findings || []; const blocking = findings.filter(f => f.severity === "block").length;
        if (m.thinking === "off") { reveal("critique"); nodeEl.critique.dataset.state = "idle"; edge("e_agent_curation"); edge("e_curation_critique"); }
        else { if (!r.critiqued) critiqueStart(""); setN("critique", blocking ? "warn" : "done"); edge("e_curation_critique", blocking ? "warn" : "ok"); }
        edge("e_critique_evaluation", "live"); setN("evaluation", "active"); packet(ROW("critique", "evaluation"), 0.3); r.grade = ev.grade || null;
        later(350, () => {
          if (state.run !== r) return;
          setN("evaluation", "done"); edge("e_critique_evaluation", ev.grade ? "ok" : "");
          const bits = [];
          if (m.thinking === "off") bits.push("not checked (Thinking off) → counted, no grade");
          else { bits.push(ev.grade ? `grade ${ev.grade}` : "ungraded"); if (findings.length) bits.push(`${findings.length} finding${findings.length === 1 ? "" : "s"}${blocking ? ` (${blocking} blocking)` : ""}`); else bits.push("clean"); if (ev.repaired) bits.push("repaired"); if (ev.critic_score !== null && ev.critic_score !== undefined) bits.push(`model critic ${Math.round(Number(ev.critic_score) * 100)}%`); }
          cap("Evaluation layer: " + bits.join(" · ") + " → DAA_EVALS, trace, links", m.thinking === "off" ? "warn" : blocking ? "warn" : "ok");
        });
        break;
      }
      case "skills": {
        const runs = ev.runs || [], props = ev.proposals || [];
        if (runs.length || props.length) { setN("skills", "done"); badge("skills", (r.counts.skills || 0) + runs.length + props.length); }
        if (runs.length && ev.skill) cap(`Skill engine: ${ev.skill.name} run recorded — ${runs.map(x => `${x.done}/${x.steps} steps`).join(", ")}${props.length ? ` · ${props.length} proposal${props.length === 1 ? "" : "s"}` : ""}`, "ok");
        else if (props.length) cap(`Skill engine: ${props[0].kind === "save" ? "this looks worth saving as a skill" : "a step could be patched"} — proposed under the answer`, "ok");
        break;
      }
      case "coverage": { const miss = (ev.missing || []).concat(ev.partial || []); setN("curation", miss.length ? "warn" : "done"); cap(miss.length ? `Curation engine: ${ev.covered}/${ev.total} asks delivered${ev.continued ? " after one continuation" : ""}` : `Curation engine: every ask delivered (${ev.covered}/${ev.total})${ev.continued ? " after one continuation" : ""}`, miss.length ? "warn" : "ok"); break; }
      case "error": { const where = nodeEl.agent.dataset.state === "ghost" ? "orchestrator" : "agent"; setN(where, "bad"); cap(String(ev.text || "Something went wrong").slice(0, 120), "bad"); break; }
      default: break;
    }
  };
  FLOW.end = (info) => {
    if (!state.built || !state.run) return;
    const r = state.run, d = info || {}; r.ended = true; r.phase = "done";
    if (r.pending) { setN(r.pending, "warn"); r.pending = null; }              // a call that never returned (stopped / disconnected)
    if (nodeEl.curation.dataset.state === "ghost" || nodeEl.curation.dataset.state === "idle") { setN("curation", "done"); }
    if (nodeEl.critique.dataset.state === "ghost") { reveal("critique"); nodeEl.critique.dataset.state = "idle"; }        // never ran: critique off in settings, or Thinking off
    if (nodeEl.evaluation.dataset.state === "ghost") { reveal("evaluation"); nodeEl.evaluation.dataset.state = "idle"; }
    else if (nodeEl.evaluation.dataset.state === "active") setN("evaluation", "done");
    if (nodeEl.critique.dataset.state === "active") setN("critique", "done");
    if (d.pending_questions) { setN("you", "wait"); edge("e_agent_you", "warn"); }
    setN("agent", d.partial ? "warn" : "done", true); setN("mcp", nodeEl.mcp.dataset.state === "bad" ? "bad" : "done");
    edge("e_agent_curation"); edge("e_curation_critique"); edge("e_critique_evaluation", r.grade ? "ok" : ""); edge("e_evaluation_answer", d.partial ? "warn" : "ok"); packet(ROW("evaluation", "answer"), 0.35);
    setN("answer", d.partial ? "warn" : "done");
    const parts = [];
    if (r.queries) parts.push(`${r.queries} quer${r.queries === 1 ? "y" : "ies"}${r.blocked ? ` (${r.blocked} rejected)` : ""}`);
    if (r.charts) parts.push(`${r.charts} visual${r.charts === 1 ? "" : "s"}`);
    if (r.files) parts.push(`${r.files} file${r.files === 1 ? "" : "s"}`);
    if (r.dashboards) parts.push(`${r.dashboards} dashboard${r.dashboards === 1 ? "" : "s"}`);
    if (r.reports) parts.push(`${r.reports} document${r.reports === 1 ? "" : "s"}`);
    const dur = fmtDur((Date.now() - r.started) / 1000);
    const cost = d.cost_usd !== undefined && d.cost_usd !== null && d.cost_usd > 0 ? ` · $${Number(d.cost_usd).toFixed(2)}` : "";
    const gradeBit = r.grade ? ` · grade ${r.grade}${r.repaired ? " (repaired)" : ""}` : (r.modes && r.modes.thinking === "off" ? " · not checked" : "");
    cap((d.partial ? "Stopped early — kept what was found" : "Answer saved") + (parts.length ? ": " + parts.join(", ") : "") + ` · ${r.calls} tool call${r.calls === 1 ? "" : "s"} · ${dur}${cost}${gradeBit}` + (d.pending_questions ? " · questions still open" : ""), d.partial ? "warn" : "ok");
    els.meta.textContent = `${dur}${r.calls ? " · " + r.calls + " call" + (r.calls === 1 ? "" : "s") : ""}`;
    setLive(false);
  };
  FLOW.reset = () => { state.run = null; if (state.built) idle(); };

  // ----------------------------------------------------------------- open --
  function setOpen(on) {
    build(); if (!state.built) return;
    state.open = on;
    els.pop.classList.toggle("hidden", !on);
    const b = $("#btn-flow"); if (b) { b.classList.toggle("on", on); b.setAttribute("aria-expanded", String(on)); }
    try { localStorage.setItem("daa.flow", on ? "open" : "closed"); } catch (_) { /* ignore */ }
    if (on && !REDUCED) { els.pop.classList.remove("in"); void els.pop.offsetWidth; els.pop.classList.add("in"); }
  }
  FLOW.toggle = () => setOpen(!state.open);
  FLOW.isOpen = () => state.open;
  FLOW._nodes = NODES; FLOW._tools = TOOL_NODE;

  function init() {
    const b = $("#btn-flow"); if (!b) return;
    b.addEventListener("click", FLOW.toggle);
    document.addEventListener("keydown", (e) => {
      if (e.altKey && !e.ctrlKey && !e.metaKey && (e.key === "w" || e.key === "W")) { const app = $("#view-app"); if (app && !app.classList.contains("hidden")) { e.preventDefault(); FLOW.toggle(); } }
      else if (e.key === "Escape" && state.open && !$(".alert-scrim")) setOpen(false);
    });
    try { if (localStorage.getItem("daa.flow") === "open") setOpen(true); } catch (_) { /* ignore */ }
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init); else init();
  window.DAA_FLOW = FLOW;
})();
