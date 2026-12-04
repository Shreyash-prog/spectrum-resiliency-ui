# Data Analysis Agent (v5.0)

A web UI where people ask plain-English questions about Oracle data across environments
(DEV / UAT / PROD) and databases (EDW / ODS / ...), and Claude explores the schema, writes
SQL, runs it read-only, and explains the answer.

**No API key, no shared Claude account.** Each user connects their own Claude Enterprise seat
once (a `claude setup-token` token). For every question the server runs Claude Code *as that
user* with an MCP server that can reach exactly one database.

```
browser ─▶ nginx ─▶ FastAPI (this app) ─▶ claude -p  (user's token, user's config dir)
                                              │ stdio
                                              ▼
                                       app/mcp_server.py  (ONE env/db per process)
                                              │ Oracle Net, read-only user
                                              ▼
                                       DEV/UAT/PROD × EDW/ODS/...   +  app schema (users, chats, query log)
```

## Layout on the server

```
/opt/app/Informatica/sql1/data_analysis_agent.cfg        token key + targets (no DB passwords)      (640)
/opt/app/Informatica/sql1/daa_db_DEV.cfg                 DB credentials only: [EDW] + [ODS]          (600/640)
/opt/app/Informatica/sql1/daa_db_UAT.cfg
/opt/app/Informatica/sql1/daa_db_PROD.cfg
/opt/app/Informatica/scripts/data_analysis_agent/        this directory
    app/            backend: main (routes), auth, vault, claude_runner, mcp_server, tools, sql_guard, context, db, config
    static/         front end (plain HTML/JS, no build step); static/brand/logo.png is the Spectrum logo
    sql/            app-schema DDL, read-only user script, admin queries
    scripts/        check_setup, activate_user, reset_password, purge_sessions, ask_cli, gen_token_key
    deploy/         install.sh, systemd unit, nginx conf, cfg template
    tests/          pytest (no database needed)
    users/          per-user Claude Code config dirs, created on demand (700)
    settings.yaml   non-secret tunables
/var/log/data_analysis_agent/app.log
```

## Install (once)

Needs Python 3.10+ (RHEL 8's default `python3` is 3.6): `sudo dnf install -y python3.11` first.
`install.sh` picks the newest `python3.12` / `python3.11` / `python3.10` it finds, or use `PYTHON=... sudo -E bash deploy/install.sh`.

```bash
sudo dnf install -y python3.11                       # once, RHEL 8 AppStream
sudo bash deploy/install.sh infa                       # venv, cfg template + token key, log dir, systemd unit
sudo vi /opt/app/Informatica/sql1/data_analysis_agent.cfg
```

Database credentials live in three dedicated files, one per environment, containing nothing but
`[EDW]` / `[ODS]` sections with `user`, `password`, `dsn`. Create them once:

```bash
# copies the values out of the Horizon variable files (which the app never reads again):
sudo -u infa .venv/bin/python scripts/make_db_cfg.py --from-horizon
# or write empty templates and fill them by hand:
sudo -u infa .venv/bin/python scripts/make_db_cfg.py --template
```

The shipped `data_analysis_agent.cfg` already points its six targets at them:

```ini
[target:UAT/EDW]
source = /opt/app/Informatica/sql1/daa_db_UAT.cfg
user_key = EDW.user
password_key = EDW.password
dsn_key = EDW.dsn
allowed_schemas = CHARTER
```

Adding a database = a new section in the env file + a target section; adding a schema = `allowed_schemas`.
Rotating a password = edit the env file, restart. All these files must be mode 640 or stricter.

**App tables:** run `sql/001_app_schema.sql` once as `CHARTER` on DEV EDW (`dedw`). The tables are
prefixed `DAA_` and every activity row is stamped with `ENV_CODE` / `DB_CODE`; `DAA_V_ACTIVITY` and
`DAA_V_QUERY_LOG` are the admin views (`sql/003_admin_queries.sql`).

**Accounts:** the targets connect as `CHARTER` / `CHARTER_HR`, which are not read-only users. Every
connection therefore starts with `SET TRANSACTION READ ONLY` (DML fails with ORA-01456 even if the
guard were bypassed; DDL is blocked by the guard only). `sql/002_readonly_user.sql` is the DBA script
for proper read-only users; swapping them in is a cfg change.

Claude Code for the service user (no root):

```bash
sudo -u infa bash -c 'curl -fsSL https://claude.ai/install.sh | bash -s stable'
sudo -u infa /export/home/infa/.local/bin/claude --version
```

The service user does **not** log in to Claude; users bring their own tokens.

Verify (`check_setup.py` probes each target with a `DELETE … WHERE 1=0` and expects ORA-01456), then start:

```bash
sudo -u infa /opt/app/Informatica/scripts/data_analysis_agent/.venv/bin/python \
     /opt/app/Informatica/scripts/data_analysis_agent/scripts/check_setup.py          # add --claude to test a token
sudo systemctl start data_analysis_agent
curl -s http://127.0.0.1:8000/api/health
```

Put nginx in front for TLS (`deploy/nginx-data_analysis_agent.conf`), or run uvicorn with
`--ssl-keyfile/--ssl-certfile` if nginx isn't available.

## v3: roles, documents, charts, files

* **Roles and approval.** New sign-ups are `PENDING`; an `ADMIN` approves or rejects them in the Admin console
  (`#/admin`) or with `scripts/activate_user.py email [--admin|--reject]`. Only `allowed_email_domains`
  (default `spectrum.com`) can register or sign in. First admin: `scripts/activate_user.py you@spectrum.com --admin`.
* **Switching mid-conversation.** The environment/database pickers decide where the *next* question runs; each
  message and query is stamped with its own env/db and the thread shows a "Switched to …" marker.
* **Documents.** Paperclip or drag-and-drop; up to `max_docs_per_message` per message, `max_docs_per_conversation`
  per conversation, `upload_max_mb` each. Text is extracted server-side (pdf/docx/xlsx/csv/txt/…) and Claude reads it
  through `list_documents` / `read_document` / `search_documents`. Stored under `uploads_dir` (700).
* **Charts.** Claude calls `render_chart` with a spec; the browser draws it with the vendored Chart.js
  (`static/vendor`) and exports PNG. Specs are stored with the answer, so history re-renders them.
* **Files.** `create_file` renders pdf/xlsx/csv/txt/md/sql/json into `uploads_dir/.../out` and the answer shows a
  download card (`GET /api/files/{id}`, owner only).
* **Context between chats.** The composer's context button attaches up to `max_context_conversations` earlier
  conversations (their last exchanges) to one question. Help page (`#/help/context`) explains it to users.
* **Limits.** `max_conversations_per_user` (500) with a meter and *Clear all*.
* Upgrade from v2: `pip install -r requirements.txt`, run `sql/004_roles_documents_files.sql` as CHARTER on DEV EDW,
  copy the code, restart, then bootstrap the first admin.

## v3.2: the extraction engine

* **Datasets.** `extract(name, sql, purpose)` stores the full Oracle result (up to `extract_max_rows`) as Parquet
  under `uploads_dir/u<id>/c<id>/ds/` and returns a profile; `analyze(name, duckdb_sql)` derives new datasets
  locally (DuckDB in memory, file/network access disabled, SELECT only); `dataset_rows` pages rows;
  charts and files accept `{"dataset": name}`. Datasets are working data only: no downloads, purged after
  `dataset_ttl_hours` of inactivity.
* **Auto catalog.** `app/catalog.py` builds a per-target index from `ALL_TABLES/ALL_TAB_COLUMNS/ALL_COL_COMMENTS/
  ALL_CONSTRAINTS` (3 bulk queries per schema), cached in `uploads_dir/catalog/`, refreshed every
  `catalog_ttl_hours`; `search_schema` and `related_tables` query it.
* **Query memory.** `search_past_queries` ranks successful SQL from `DAA_QUERY_LOG` (now with `purpose`, `kind`,
  `dataset_name`: run `sql/005_query_memory.sql`) by word overlap, across users of the same target.
* Limits for long sessions: 60-minute question cap, 10-minute idle cap, 200 tool calls, same row cap and
  query timeout in every environment (`row_cap = 500`, `timeout_sec = 60` in the cfg).

## v4: reports, rich documents, interactive charts, diagrams

* **Charts** (`static/echarts-spec.js`, Apache ECharts vendored): 19 types incl. heatmap, treemap, sunburst, sankey,
  funnel, gauge, histogram, boxplot, candlestick; zoom/brush, tooltips, PNG download, *Expand* to a side viewer.
  The same spec drives every renderer, so a chart looks the same in the chat, the PDF, Excel and HTML.
* **Diagrams**: `render_diagram` (Mermaid, rendered client-side in strict mode) and `erd_diagram` (ERD from the
  catalog's keys). SVG/PNG download.
* **Report model** (`app/report.py`, `sql/006_reports.sql`): `plan_report` -> `write_section` / `add_kpis` /
  `add_table` / `add_chart` / `add_diagram` / `add_code` / `cite` -> `build_report(formats)`. Tables and charts from
  datasets cite their SQL automatically (lineage through `analyze` inputs); every build ends with an appendix
  of the queries. Quality gates (empty sections, missing captions, no citations) are returned as warnings.
* **Renderers** (`app/render/`): Typst PDF (cover, contents, page numbers, highlighted SQL, figures, tables);
  XlsxWriter Excel (styled Excel tables, data bars, **native** Excel charts fed from a hidden ChartData sheet,
  heatmap as a colour scale, Queries sheet); self-contained interactive HTML (live ECharts, sortable/filterable
  tables, Mermaid, print CSS, nothing loaded from the network); Markdown; documented SQL scripts (sqlparse);
  text files; standalone PNG/JPEG/SVG images (`create_image`).
* **Headless Chromium** (`app/browser.py`, optional): when `chromium_path` (or `/usr/bin/chromium-browser`)
  exists, chart images in PDF/Excel are ECharts screenshots and Mermaid diagrams become pictures; otherwise
  matplotlib draws the charts and diagrams fall back to their source. `sudo dnf install chromium` (EPEL).
* **Security**: generated HTML is served with `Content-Security-Policy: sandbox allow-scripts` and previewed in
  `<iframe sandbox="allow-scripts">` (opaque origin, no cookies, no network); Typst input is string literals
  only; HTML reports are Jinja2 with autoescape; Claude still has no shell or file tools.
* **UI**: side viewer pane (charts, diagrams, HTML/PDF/image previews), *Reports* page (`/api/reports`), report
  cards in answers with build warnings, help pages for charts/files/reports.

## v5: the request engine (documents, intent, method)

One reasoning agent (the user's own Claude seat) fed by a deterministic engine, not a swarm of LLM agents:

* **Intake** (`app/intake.py`, no model calls): task types from the wording (lookup, analysis, visualize /
  visualize_open, file, report, change_impact, sql_review, qa_sql, compare, explain), explicit constraints
  (chart types, colours and "shades of", formats, top-N, sort, windows, columns/tables named), specificity
  (precise vs open), a manifest of the attached documents and the subject objects cross-checked against the
  selected database (exists under another schema? not visible here?). Rendered as a **Brief** in front of the
  question and stored with the message (`daa_messages.brief`, `sql/007_engine.sql`).
* **Document model** (`app/docmodel.py`): ZIP expansion with limits (no executables, no path escapes, one level of
  nesting), spreadsheet sheets as tables with header detection or as *code* when a sheet holds SQL, Word sections
  and tables, PDF pages, DDL statements with `parse_ddl`, CSV, images; entities (tables in FROM/JOIN position,
  change/CR ids, versions, dates). Tools: `document_outline`, `read_part`, `load_table_part` (a sheet becomes a
  dataset for DuckDB), `document_sql`, `view_image` (the model sees the picture).
* **SQL intelligence** (`app/sqlintel.py`): `sql_lineage` (sqlglot, Oracle dialect: sources, target, joins with
  ON, filters, risk flags), `check_objects` (catalog + ALL_TABLES/ALL_VIEWS), `validate_sql` (static checks +
  guarded 1-row dry run for SELECTs; other statements are never executed).
* **Visual choice** (`app/viz.py`): `recommend_visuals(dataset)` proposes charts from column roles; chart specs
  accept `colors` / `palette` ("shades of purple") everywhere (chat, PDF, Excel, HTML, images).
* **Playbooks** (`app/playbooks.py`): method text attached per task (documents, change_impact, sql_review,
  qa_sql, visual_choice, output_shaping, data_analysis). No business glossary: everything about the business
  must come from the documents, the dictionary and the data.
* Guardrail unchanged: every statement that reaches Oracle passes the SELECT-only guard; SQL found in documents
  is traced and validated, never run as written.

## v5.1: building the load, visual style, the orchestrator, detached runs

* **ETL load plan** (`app/etlplan.py`): from the attached mapping workbook (SQL sheets), DDL and blueprint the engine
  assembles, deterministically, every object the scripts create or load (views, stage tables, the final table) in
  dependency order -- a final table that is both created (DDL) and loaded (insert) becomes two steps so that a
  differential final-stage view can sit between them -- with per step the statements and where they are, the load
  type, the table-level rules / data-quality rules / SQL-logic notes that name the object (sheets are recognised by
  their column names, not by a glossary), the external sources (schema kept on database links), job-control
  markers, risk flags, validation hints and a Mermaid lineage. `split_statements` is comment- and string-aware, so a
  `;` inside a comment no longer cuts a view in two. Tools: `etl_plan`, `etl_step(n)` (full SQL + read-only
  validation of each SELECT body), `informatica_spec(step, platform, save_as)`.
* **Informatica design** (`app/informatica.py`, Informatica only): project specification (approach -- SQL stays in
  the database, Informatica orchestrates and loads, pushdown where possible; DDL to deploy; lineage and load order;
  workflow `wf_<PROJECT>` with parallel groups, job-control start/end and failure mail, IDMC taskflow equivalent;
  parameters and a parameter file; mapping/session summaries; read-only validation checkpoints; reuse candidates
  from the documents; open points such as a missing `PARTITION BY` or a sandbox-vs-target schema) and a per-step
  specification (mapping objects, SQL override with `USE_JOB_CONTROL_DATE_PARAMETER` bound to `$$JOB_CONTROL_DT`,
  session properties, IDMC mapping task, rules, DQ checks, column mapping, validation SQL). Saved as Markdown files
  the user previews and downloads.
* **Visual style requests**: "dark", "minimal", "pastel", "vivid", "monochrome", "colour-blind safe", "no gridlines",
  "no legend", "data labels", "smooth", "gradient", "as percentages", "slide-ready / large fonts", "sorted",
  "horizontal", "stacked", "thin/thick lines", "no markers", "transparent" are detected by the intake, carried as
  `style` in the chart spec and applied identically by `static/echarts-spec.js` (chat, HTML, Chromium renders) and
  the matplotlib fallback (PDF/Excel without Chromium).
* **Orchestrator** (`app/orchestrator.py`): a profile per task (lookup 60 turns / 15 min ... etl_build 300 / 150)
  gives each run its effort, `--max-turns`, time budget and per-phase tool budgets; the plan is written into the
  brief, the budget is handed to the MCP server (`DAA_BUDGET`) which appends short notes to tool results when a
  phase or the time budget is overrun ("move on with what you have"). Settings: `max_turns_cap`,
  `question_timeout_sec` (3 h), `idle_timeout_sec` (15 min).
* **Detached runs** (`app/runs.py`): a question runs in a server thread; the browser only attaches
  (`POST /api/ask` streams the run, `GET /api/conversations/{id}/run` tells whether one is running,
  `GET .../run/stream?from_seq=N` replays and follows it, `GET /api/runs` lists the user's live runs). Events are
  numbered and journaled under `users/u<id>/runs/`, so a reload, a network drop or another device re-attaches and
  replays the live turn; the conversation list marks running conversations. The SELECT-only guard is untouched.

## v5.2: clarification questions, discrepancy checks, run/UI consistency

* **Questions to the user** (`app/clarify.py`, MCP tool `ask_user`): Claude batches the open questions whose answers
  change the result (at most `clarify_max_questions`, multiple choice with a recommended option, free "other");
  the runner shows them above the composer the moment the call is made, the tool waits `clarify_wait_sec` for the
  answers (the run continues in place if they arrive), otherwise the turn ends with interim findings and the
  questions stay pending in the saved message; the user's choices are then sent as the next message
  (`answers_for`) and the Claude session is resumed with an "Answers" block in the brief. Questions without
  options go into the answer text as *Open questions*. "Don't ask questions / use your judgement" sets
  `constraints.no_questions` and makes `ask_user` a no-op. Routes: `GET /api/conversations/{id}/questions/pending`,
  `POST /api/conversations/{id}/questions/{set_id}/answers`.
* **Discrepancies** (`clarify.discrepancies`, in the brief): attachment mentioned but nothing attached (stop with
  attach / continue without / cancel; note when earlier documents exist), attachment type or count mismatch,
  unreadable documents, environment named vs selected (stop with a switch option), references to earlier work
  without context, conflicting constraints, tables that exist only in another target's cached catalog. `note`
  findings go to Claude to state under *Discrepancies*; `stop` findings end the turn before Claude starts, at zero
  cost, with the choice in the panel (no panel in no-questions mode).
* **Run/UI consistency**: tool calls that never return (MCP tool timeout, run stopped mid-call, process exit) get
  synthetic results, so no query card stays "Running" after the run ends; the child process gets an explicit
  `MCP_TOOL_TIMEOUT` sized for extracts, report builds and the clarification wait; an early exit with no answer is
  reported as an error instead of silence.

## v5.3: metadata exploration, trending and anomaly detection

* **Statistics** (`app/anomaly.py`, numpy; scipy and scikit-learn as optional voters): `detect_series` picks the
  methods from the amount of data -- none (<3), scarce (3-7: ratio-to-median, zero rule, Poisson noise), small
  (8-29: robust z on median/MAD, IQR fences), adequate (30-89: + seasonality by autocorrelation, seasonal-naive
  residuals with multiplicative level drift, EWMA shifts, CUSUM, binary-segmentation change points, Theil-Sen slope
  with Mann-Kendall test), rich (>=90: + Isolation Forest on value/residual/step/weekday). An anomaly needs two
  agreeing methods or one very large score; each carries expected value, band, deviation, severity, calendar notes
  (weekend, US federal holidays, month start/end) and business leads. `detect_rate` adds Wilson intervals so a
  null-% move must be outside binomial noise; `compare_distributions` / `detect_categorical` use PSI, Jensen-Shannon
  distance, chi-square and two-proportion z for new/vanished categories and movers; `detect_cross_section` finds
  outliers among groups (partitions, regions).
* **Exploration** (`app/profiler.py`): structure and partitioning (ALL_PART_* with optimiser row counts), time axis
  (partition key, yyyymmdd keys accepted, or a load/snapshot date by name), window ending at the newest data with
  grain from the span, rows per period, column health in batches of 12 columns per query (nulls, zeros, negatives,
  sentinels such as -1/-2 keys and 1900 dates and UNKNOWN codes, approximate distinct, mean/min/max/stddev for
  measures), category mix for low-cardinality text columns, then statistics on every series; findings are
  consolidated (points right after a level shift, column metrics on a partial-load day, one angle per column and
  period) and ranked; datasets `<table>_volume`, `_health` (long format), `_categories`; chart specs with the new
  `band` (expected range) and `marks` (anomaly / change-point pins) annotations, rendered by ECharts and matplotlib.
* **Tools**: `profile_table`, `detect_anomalies` (any dataset series, per group, rate mode), `compare_distributions`;
  task type `profile`, orchestrator profile `profile`, playbook `profiling` (statistics first, then business
  judgement with drill-downs and `ask_user`), `profile_time_budget_sec`.

## v5.4: robust front-end generation (charts, documents, images, custom visuals)

* **Chart specs that forgive** (`filegen._normalise_aliases`): series as `data`/`y`/`points`, names as `label`/`title`,
  heatmaps from `x`/`y`/`z`, `columns`/`rows`/`matrix`, inline `[y, x, value]` triples or one series per row,
  datasets pivoted server side. Presentation keys `legend`, `title_style`, `x_axis`, `y_axis`, `font`, `background`,
  `series_style`, `image` (logo overlay from `doc:N` / `file:N`, resolved to a data URL for every renderer), `options`
  (raw ECharts overlay) and `type: custom` (a full ECharts option). Date labels are compacted and rotated with the
  grid recomputed, so x-axis labels no longer collide with the axis title.
* **Themes** (`app/render/theme.py`): one normalised theme (paper, orientation, margins, fonts, colours with a
  brand-derived palette, logo + position, cover, TOC, numbered headings, header/footer text, wide-table policy,
  chart style words) applied by the Typst PDF, the Word renderer, the HTML page (CSS variables, logo, brand line)
  and Excel header colours. `create_file(theme=...)`, `plan_report(theme=...)`, `set_report_theme` (merges with the
  current theme, so "now landscape" keeps the colours), `restyle_block` (caption / chart presentation patch).
* **Word documents** (`app/render/docx_out.py`, python-docx): cover, TOC field (updated on open), theme-coloured
  headings (optionally numbered), tables with header shading, zebra rows, repeat-header rows, right-aligned numbers
  and landscape sections for wide ones, charts and images as PNG with numbered captions, KPI cards, code, quotes,
  restarting numbered lists, running header (title | logo or brand) and footer (meta | Page X of Y). `create_file
  kind=docx`, `build_report formats=docx`; the side viewer shows a structure-preserving preview.
* **Images** (`app/images.py`): `image_info` (size, DPI, alpha, dominant colours, one-colour mark, background, kind)
  and `image_transform` (recolor keeping shading, tint, remove_background, trim, resize, crop, grayscale, invert,
  opacity, pad, rotate, flip, convert; SVG recolour and rasterise via Chromium). `[[image:doc:3 | width=40% |
  align=left | caption]]` placeholders in pdf/docx/html markdown, `add_image` report blocks from uploads or
  generated files, chart `image` overlays, theme logos. 120-megapixel images are accepted and downscaled for
  embedding.
* **Custom visuals**: `render_html_visual` writes a D3/ECharts/plain-JS page, inlines the vendored libraries
  (`libs`), resolves image placeholders, stores it as an html file and shows it in the answer as a sandboxed frame
  with Open in new tab / Download / Expand; `list_charts` / `list_files` give the model what was already produced so
  a design change edits the right thing. `create_file kind=html` takes `libs` too. Every html, PDF, SVG and image
  file card and the viewer have **Open in new tab**.
* **Intake**: task type `restyle` (design-change wording that refers back to earlier output, specific vs generic),
  orchestrator profile `restyle` (deliver-heavy, no re-querying), playbook `restyle`, prompt notes 10d/10e.

## v5.5: the intent engine (generic requests) and the resizable viewer

* **Intent engine** (`app/intent.py`): every request is scored against fourteen intents (profile / data quality,
  change impact, SQL review, QA SQL, ETL build, report, visualize, file, compare, explain, lineage, SQL writing,
  analysis, lookup) from three kinds of evidence: explicit keywords (`intake.TASK_WORDS`, with weak words such as
  "the CR" or "the attached spreadsheet" counted as context), ~200 paraphrase patterns for the generic ways people
  ask ("anything off?", "can we trust", "something for my manager", "turn this into something the developers can
  build", "prove afterwards that nothing regressed", "what would break if", "where does this number come from",
  "write me a query"), and context (attachments and their kinds, audience and sharing words, formats named, time
  words, named tables). The reading is `explicit` (keywords), `inferred`, `ambiguous` (two materially different
  readings -> one multiple-choice question with a recommended option), `unclear` (best guess, cheapest deliverable)
  or `follow_up` ("same for ODS", "and by month", "what about X?" keep the previous question's intent and subjects,
  loaded from `daa_messages.brief`). It translates the winner into numbered action items (what / how with tools /
  output / check), the assumptions a generic ask forces (window from "lately" etc., grain, PDF for a document,
  Excel for data, audience register, brevity), catalog search terms from the business words ("billing
  transactions", "south region"), and a "done when" list. Rendered into the brief as "Request understanding";
  shown in the chat as "Read as: …"; playbooks `intent_translation`, `lineage`, `sql_write`; orchestrator profiles
  `lineage`, `sql_write`; prompt note 8b. 50-case corpus in `tests/test_intent.py`.
* **Viewer**: drag the left edge (left = wider, all the way = full screen; right = narrower), ‹ › step buttons,
  Full screen / Restore, Alt+←/→ and Alt+Enter, remembered per browser.

## v5.6: the autonomous dashboard generator

* **Three engines, one contract** (`app/dashboard/`): `planner.py` (vision: what the datasets offer -- measures,
  dimensions, time axes -- purpose/audience/theme/mode read from the request, suggested KPIs/panels/filters, gaps
  such as "no dataset yet" or "no time column"; the design MCQs: purpose, data scope / measures / window, content &
  layout, look & feel, interactive vs static, skipping what the wording settles; answers -> plan with balanced rows);
  `spec.py` (the dashboard model with normalisation and aliases, patch ops for the feedback loop -- add/remove/
  replace/update/move/resize panels, KPIs, filters, theme, layout, interactivity, time -- versions kept on disk);
  `handoff.py` (the communicator: resolves every panel/KPI/filter against the parquet datasets with DuckDB, builds
  per-panel data cubes at the finest grain the page needs so the browser can re-aggregate on filter and
  cross-filter, computes KPI values / previous period / deltas / sparklines and filter option lists, validates
  chart look keys with the chat's validator, and returns a manifest with errors (block the build) and warnings);
  `frontend.py` + `static/dashboard-runtime.js` (one self-contained HTML: five themes, densities, 12-column grid,
  KPI tiles, filter bar, cross-filter chip, drill modal, sortable tables, maximise, per-panel PNG/CSV, print CSS,
  light/dark; PNG/PDF via Chromium when available).
* **Tools**: `dashboard_questions` -> `ask_user(max_questions=5)` -> `propose_dashboard` -> `plan_dashboard` ->
  `build_dashboard`; `update_dashboard(ops)` / `replace_dashboard` / `get_dashboard(version)` / `list_dashboards`.
* **Intent**: explicit "dashboard" (a reference like "the number on the dashboard" is not a request) runs the
  mandatory question step; dashboard-like wording without the word gets a one-question confirmation; later
  feedback ("make it dark", "add a filter", "swap the second panel") is routed to `update_dashboard` by the restyle
  detector. Orchestrator profile `dashboard`, playbook `dashboard`, prompt note 10f, chat card with Expand / Open
  in new tab / Download, help page.

## v5.7: dashboards -- brand from images, mode switching, pages

* `images.palette` / `merge_palettes`: a usable scheme from one or several images (bucketed mean colours, neutrals
  dropped, distinct hues, light picks darkened for readability; accent, heading, surface tint, text-on-accent).
  Theme keys `palette_from`, `header_image`, `footer_image`, `watermark` (resolved by the handoff into the manifest
  as data URLs; an explicit accent wins over the derived one); `dashboard_brand` tool and `brand` op; planning-time
  `overrides={"brand": {...}}`.
* `set_mode` op (static <-> interactive at any version; filters, cross-filter and drill intents are kept while static
  and restored after); static builds add a PNG snapshot when Chromium exists.
* Pages: `pages: [{title, panels, kpis}]` in the spec (one page by default), ops `split_pages` (by dataset / type /
  count:N / explicit), `merge_pages`, `add_page`, `remove_page`, `rename_page`, `move_to_page`; tabs in the runtime
  with lazy chart drawing, hash routing, global filters, per-page KPIs, print-all; planner offers "multiple pages"
  for multi-dataset dashboards and the restyle detector routes split/merge/static/interactive/brand wording to
  `update_dashboard`.

## v5.8: Document Studio and Visual Studio (planning engine -> communicator -> frontend engine for documents and charts)

* **Brand assets in every renderer** (`render/theme.py`): theme keys `palette_from` (colours derived from images unless
  an accent is explicit; chart colours follow), `watermark` (`{"text": "DRAFT"}` or `{"source": "doc:N"}`, opacity,
  angle, width), `cover_image` (top / center / bottom / full-bleed), `header_image` and `footer_image` (left / right /
  center, height), `heading_image` (a mark before level-1 headings), `callout_color`. `theme.resolve_assets()` loads
  and prepares them once (text watermark -> faded rotated PNG via `images.text_watermark_png`; image watermark ->
  `images.with_opacity`; marks bounded with `images.bounded`); `theme.capabilities(fmt)` says what a format cannot
  show. Typst PDF: page background (watermark + full-bleed cover), header/footer grids with the pictures, heading
  show-rule with the mark, cover pictures. Word: anchored picture behind the text in every header (the watermark),
  header/footer pictures by position, cover picture, heading marks. HTML: fixed watermark layer, header/footer/cover
  images, heading mark via CSS; theme CSS now emitted unescaped with sanitised font names. `create_file` and
  `build_report` go through the same resolution; Excel takes the derived palette.
* **Document Studio** (`app/docs/`): the report model is the document contract, now versioned (`report.save(change)`
  keeps `<id>_versions/vN.json`; `report.load(version=N)`). `planner`: kinds (report, brief, memo, runbook, spec,
  data dictionary, release notes, test plan, README, proposal, post-mortem, minutes, FAQ) with default outlines,
  tones and formats; vision from the request (kind, audience, tone, depth, formats, explicit sections), the
  attachments (`structure_from(doc)` reads headings of md/txt/docx/pdf templates; brand asks for uploaded images)
  and the datasets; MCQs (kind, structure, depth, look & brand, formats) skipping what is settled; `plan_from`
  answers -> spec with a brief per section. `spec.apply_ops`: set, set_theme, brand (palette / watermark / header /
  footer / heading / cover / logo from sources), apply_structure (re-shape to a template keeping content by title),
  add/remove/rename/move_section, set_brief, write_section, add/update/remove/move_block, set_outputs, revert.
  `handoff.prepare`: empty sections, briefs without narrative, missing datasets, invalid charts, unresolved images,
  brand-asset issues, structure drift, quality gates, and the capability matrix per format. `frontend.build`:
  handoff -> `render/build` -> QA of every file (PDF pages and section titles via pypdf; Word headings, tables,
  pictures, header/footer pictures, anchored watermark; HTML sections, charts, embedded images, external refs;
  Markdown headings; Excel sheets). MCP tools `document_questions`, `document_structure_from`, `propose_document`,
  `plan_document`, `update_document`, `get_document`, `build_document` (the existing write_section / add_* tools
  fill the sections).
* **Visual Studio** (`app/visuals/`): `planner` decides the route -- native (`render_chart` types), scripted (D3
  templates), custom (free HTML/JS against `window.__DAA_DATA__`) -- plus the encoding (x / y / series_by, or
  source / target / value, start / end, target_value) from the wording and the dataset profile; questions only when
  a choice is open (measure, reading of "distribution", picture vs interactive for a document). `spec`: versioned
  visual with ops (set, set_type, set_spec, set_template, set_data, set_options, set_theme, brand, restyle, set_size,
  set_route, set_html, replace, revert). `handoff`: theme (palette from images), native via `datasets.chart_data`
  + `validate_chart`, scripted data shapes (category_value, time_value, ranges, pairs, distribution, multi, bullet)
  with aggregation, caps and column checks, custom data contract, and `qa_render` (Chromium: load-time errors
  captured by a probe script, console errors, something drawn). `frontend`: self-contained scripted page (d3 +
  `static/visual-templates.js` + data + theme CSS, redraw on resize, PNG button) or wrapped custom page; PNG
  snapshots. `static/visual-templates.js`: waterfall, bullet, calendar_heatmap, bump, slope, dumbbell, lollipop,
  small_multiples, network, chord, arc, gantt, radial_bar, beeswarm, streamgraph, violin, ridgeline, marimekko.
  MCP tools `visual_plan`, `build_visual`, `update_visual`, `get_visual`, `list_visuals`; native results arrive as
  chart events, scripted/custom ones as visual cards (same UI as render_html_visual).
* Wiring: playbooks `document` and `visual`, orchestrator phases and profile guidance, intent action items for
  report / visualize / file, context notes 10g/10h, runner events and statuses, `check_setup` section 4h, help
  sections "Reports and documents" and "Charts beyond the basics".

## v5.8.1: Chromium launch profiles

`app/browser.py` no longer gives up when the first launch profile cannot take a screenshot (new-headless Chromium
on a server without a GPU hangs in `Page.screenshot` after "fonts loaded"): it tries `default`, `swiftshader`
(software GL), `single-process` and `old-headless` in turn at start-up and keeps the first that renders; a writable
HOME / font cache is given to the browser; `settings.chromium_args` pins flags explicitly. `scripts/check_browser.py`
prints the binary, version, each profile's outcome and (with `--raw`) what Chromium does without Playwright.

## v5.9: the dashboard engine, 10x -- feedback loop to perfection and renderers extended

* **Feedback interpreter** (`dashboard/planner.interpret_feedback`): the user's words -> ops. Clause splitting,
  target resolution (ordinal "second chart", title words, type "the pie", KPI labels, "all charts"), column
  resolution against the datasets, time words ("by month" -> time x + grain), images for brand asks; returns ops +
  understood + unclear. MCP tool `dashboard_feedback(dashboard_id, text, apply)` applies them, re-runs the handoff
  and returns the diff and what was not mapped (Claude composes those with `update_dashboard` or asks once).
* **Ops** (`dashboard/spec.py`): set_panel_look, set_panel_type (smart remap incl. heatmap y_dim), set_panel_measure
  / set_panel_dimension (titles follow), annotate / remove_annotations, set_compare, set_drill, set_format,
  duplicate_panel, swap_panels, set_panel_note, hero, auto_layout (per_row), set_grid, add_text (divider),
  add_table, add_highlights, set_kpi_target, set_kpi_thresholds, reorder_kpis, set_window, set_default_filter,
  apply_preset (executive | presentation | print | ops | minimal | mobile), tidy, rename_all, revert, undo. Every
  version records its diff (`spec.diff`); `get_dashboard(compare_to=N)`; ids accept `all` / `type:bar`.
* **Spec keys**: panels -- annotations (line | band | point; value or stat avg/median/max/min), compare, drill_path,
  format, decimals, totals, heat, color_by_sign, divider, highlights, target; KPIs -- thresholds (bad_below /
  warn_below / warn_above / bad_above), prefix, suffix; theme -- background, panel_bg, text_color, heading_color,
  font_scale, heading_font, kpi_style, number_format, title_mark, favicon, background_image, header_text,
  footer_text, custom_css (sanitised: no urls / imports / expressions / markup); layout -- kpi_columns, sources,
  panel_numbers. Limits raised to 24 panels, 10 KPIs, 8 filters.
* **Handoff** (`dashboard/handoff.py`): the time window now filters the data (last N days/weeks/months, year to
  date, current / previous month, current quarter) relative to the newest date, with the previous window included
  for period comparison and `partial_last` detection; KPIs compare window over window; drill levels validated and
  added to the cube; heat columns resolved to numeric ones; `highlights()` computes findings (KPI deltas, target
  gaps, leading / lowest categories, latest complete period vs the one before); `static_qa()` (empty panels, null
  KPIs, duplicate panels, crowded series, pie with too many slices, accent contrast); title mark / favicon /
  background image resolved to data URLs.
* **Frontend** (`dashboard/frontend.py` + `static/dashboard-runtime.js`): theme overrides (colours, type scale,
  heading font, custom CSS), KPI styles and columns, flags for thresholds, prefix/suffix, panel numbers, standalone
  dividers / highlights blocks between grids, markLine / markArea / markPoint annotations (stat lines computed from
  the drawn series), previous-period dashed overlay (series_style list), drill-through with breadcrumb, per-panel
  number formats on axes / labels / tooltips, sign colours, heat-shaded and totals rows in tables, filter /
  cross-filter / drill state in the URL hash (shareable), `render_xlsx(manifest)` (one sheet per panel / KPI +
  Sources), `qa_render(html)` (Chromium: panels drawn, blank KPIs, script errors). `build_dashboard` returns qa,
  notes, what_changed since the previous build, the highlights, and accepts formats html,xlsx,png,pdf.
* Playbook step 6-11 rewritten (feedback first through `dashboard_feedback`, renderers list, QA honesty), intent
  action items, context note 10f, help section, `tests/test_dashboard_v59.py` (spec, ops, interpreter, handoff,
  frontend + runtime in Chromium, MCP flow).

## v6.0: the request engines -- inference, planning, communication, curation (`app/request/`)

One message can carry several asks for several engines ("QA check SQLs, load logic SQLs for the SALES_A extract and a
dashboard for the other extract; also make the title of the PDF from earlier bold"), and may refer to earlier output
without naming it. Every message now goes through four deterministic stages before Claude starts and one after it ends:

* **Ledger** (`request/ledger.py`): everything the conversation produced or received, as one list of references --
  documents (report ids, formats, versions), dashboards, visuals, charts (from the saved answers), files, datasets,
  uploads (with the tables they name), previous questions. References are resolved against it.
* **Inference** (`request/inference.py`): `segment()` splits the message into clauses (sentences, list items,
  coordinations between two ask-bearing fragments; never "bar and line chart" or "with nulls and a heatmap");
  `classify()` scores each clause (intake keywords + intent paraphrases + ask patterns such as "QA check SQLs",
  "load logic SQLs"); subjects per clause (schema.table, identifiers, uploads matched by name, business words), with
  forward fill inside a sentence ("QA SQLs, load SQLs for extract A") and "another / the other / each extract"
  resolved to the attachments; references -- named ("the PDF", "that dashboard", "the pie chart", "the second chart")
  or unnamed ("add a section on returns" -> the document; "make the KPIs bigger" -> the dashboard) -- resolved by
  format / type / title words / ordinal / recency, with explicit confidence; several candidates and no distinguishing
  word -> one multiple-choice question (newest taken by default); a reference to something that does not exist ->
  build new and say so; consecutive edits of one artifact merge into one feedback round; dependencies ("then put the
  differences in excel") recorded; shared subjects grouped so data is read once. A single clause follows the intent
  engine's reading.
* **Planning** (`request/planning.py`): work packages -- edits of existing artifacts first (fast), one data package per
  subject group, ONE question round (engine design questions + open references), builds back to back, dependent asks
  after their inputs, `curate` last -- with "verify first" lines; `widen()` merges the phase budgets of every ask's
  profile and widens turns / time per extra build or edit (cost third, within the settings caps); `compact()` is the
  copy that travels to the MCP server in `DAA_BUDGET`.
* **Communication** (`request/communication.py`): one brief per package in the engine's words -- the standalone request
  text (subject, window and constraints said once for the whole message filled in), the exact tool sequence with the
  known inputs (doc ids, dataset names, report / dashboard / visual ids, formats) and what to hand back; edit briefs
  route to `document_feedback` / `dashboard_feedback` / `update_visual` / `render_chart` on the resolved target.
* **Curation** (`request/curation.py`): the answer contract (what each ask must leave behind, one heading per ask,
  no ask dropped silently); `audit()` compares produced artifacts (charts, visuals, dashboards, document builds,
  files incl. `.sql`, SQL code blocks, diagrams, edits) with the asks -> covered / partial / missing. It runs inside
  the run through the new `curate(answer_draft)` MCP tool (the brief tells Claude to call it before the answer) and
  in the runner after the run: when an ask is missing, nothing is waiting on the user and the run ended normally, the
  runner resumes the session ONCE with a bounded continuation prompt (`settings.auto_continue`, default true) and
  appends what it produces to the same answer; a `coverage` event / `done.coverage` report the result.
* **Document feedback interpreter** (`docs/planner.interpret_feedback`, MCP `document_feedback(report_id, text,
  apply)`): the user's words -> `update_document` ops (rename / move / add / remove sections, rewrite briefs with
  `needs_writing`, title / subtitle / kind / audience, formats incl. "drop the pdf, markdown only", landscape /
  paper / numbered headings / TOC / cover / dark / colours / font / header-footer text / watermark, brand from the
  uploaded images, revert / undo), applied as a new version with the handoff check.
* Wiring: `intake.analyze_request` adds `brief["request"]` (every ask's task types count for playbooks and budgets; a
  design change next to new work is folded into the plan instead of a restyle run), `render_brief` emits the work
  plan, the engine briefs, the open references and the answer contract (single plain asks get a one-line contract),
  `orchestrator.plan` widens the budget and carries `plan["work"]`, the MCP server tracks produced artifacts in
  `out()`, the UI status line shows the asks, the order of work and the coverage; playbook `multi_ask`, context note
  10i, `scripts/check_setup.py` 4j, `tests/test_request_v60.py`.

## A user's first day

1. Open `https://<host>/`, **Request access**, register with a spectrum.com email. An admin approves it in the
   Admin console (or `python scripts/activate_user.py name@spectrum.com`).
2. Sign in. The Settings panel opens: on their laptop they run `claude setup-token` (Claude Code
   signed in with their Cox account), approve in the browser, paste the `sk-ant-…` token. The server
   verifies it with a one-turn Haiku call and stores it encrypted. Valid one year; reminded 30 days before.
3. Pick an environment and database, **New conversation**, ask.

## How environment switching is kept safe

- A conversation is pinned to one `ENV/DB` at creation. Follow-ups resume the same Claude Code session
  with the same target; there is no "switch" inside a conversation.
- Each question spawns a fresh MCP server process whose environment names exactly one target; it loads
  only that target's credentials from the cfg. Credentials never appear in the MCP config or on the
  command line.
- Claude Code runs with `--strict-mcp-config` (only our server), `--tools ""` (no shell or file tools),
  `--permission-mode dontAsk --permission-prompts none`.
- The read-only DB user and the SQL guard (single SELECT, schema allow-list, row cap, timeout) are
  unchanged from the design doc. Every query is logged with user, env, db, SQL, outcome.

## How tokens are kept private

- Stored only as Fernet ciphertext in `DAA_USERS.CLAUDE_TOKEN_ENC`; the key lives in the 640 cfg.
- Never returned by any API route (the UI only sees connected / added / expires), never logged.
- Decrypted only inside the request that spawns `claude`, passed via the `CLAUDE_CODE_OAUTH_TOKEN`
  environment variable of that child process (not argv, so `ps` never shows it). Process environments
  are readable only by the service user and root.
- Users can replace or remove their token any time from Settings. Changing the cfg key invalidates all
  stored tokens (everyone re-pastes).

## Day-to-day

| Task | How |
| --- | --- |
| Activate / list accounts | `scripts/activate_user.py --list`, `scripts/activate_user.py email` |
| Reset a password | `scripts/reset_password.py email` |
| Ask from the terminal as a user | `scripts/ask_cli.py --user email --env UAT --db EDW "question"` |
| Who asked what / what was blocked | `sql/003_admin_queries.sql` |
| Add a database or environment | add `[target:ENV/DB]` to the cfg, restart |
| Rotate a DB password | update the source cfg or the section, restart |
| Change model / limits | `settings.yaml`, restart |
| Update Claude Code | `sudo -u infa claude update` (auto-update is off in the service) |

Deploy a code change (v6.0.1+): `sudo bash $APP/scripts/deploy.sh /export/home/infa/data_analysis_agent_v<version>.zip`.
It measures the data folders, backs up the code only, overlays the zip (never deletes; never writes `.venv`,
`settings.yaml`, `uploads/`, `users/`), installs requirements, verifies the data folders are byte-for-byte unchanged,
restarts and checks `/api/health` reports the new version. `--dry-run` lists what would change. Never replace the
application folder by hand (`rm -rf` / `mv` + unzip): that is how data was lost once.

## v6.0.1: data outside the code tree, safe deploys, missing-file handling

* **Why**: `deploy/install.sh` used `rsync --delete` excluding `users` but not `uploads`; re-running it for an upgrade
  (and any manual folder swap) wiped every uploaded and generated file. Fixed: install.sh no longer deletes, excludes
  both data folders and refuses to run over an existing installation (upgrades go through `scripts/deploy.sh`).
* **Data root** `/opt/app/Informatica/scripts/daa_data/{uploads,users}` (`DEFAULT_DATA_DIR`, overridable with
  `DAA_DATA_DIR` or `settings.yaml`); `settings.yaml` ships with it; `Config.data_inside_code_tree()` is reported by
  `check_setup.py` (FAIL) and logged at startup (WARNING). `scripts/migrate_data.sh` moves an existing installation's
  folders, rewrites settings.yaml and prints the SQL for the stored absolute paths (`DAA_FILES`, `DAA_DOCUMENTS`,
  `DAA_REPORTS`).
* **Missing files are said so**: a row whose file is gone returns a readable sandboxed notice in preview frames, a
  clear `detail` on downloads / preview-url, `available: false` on the conversation's file list; the UI greys the card
  ("no longer on the server — ask for it to be generated again") instead of showing raw JSON. Tests in
  `tests/test_api_smoke.py` and `tests/test_config_targets.py`.

## v6.1: the interface, after Apple's Human Interface Guidelines

The whole front end was rebuilt on a design system derived from Apple's HIG (research notes: project doc
`claude/apple-design-philosophy.md`). Nothing changed in the API, the engines or the data; every id the app relies on
is unchanged, so a 6.0.x installation upgrades with `scripts/deploy.sh` alone.

* **Two layers.** Content (the thread, charts, tables, files) sits on plain fills; controls (sidebar, toolbar,
  composer, sheets) are a translucent material the content scrolls under, with a scroll-edge effect on the toolbar.
  Shapes are concentric (window 14 / card 12 / control 8 / inner 6), spacing on an 8-pt grid.
* **Colour is semantic** (`static/styles.css` tokens: label / secondary / tertiary, fills, separators, base vs
  elevated backgrounds, system red / orange / green). One tinted action per view (Send in the chat; Sign In, Save and
  Verify, Use as Context in their sheets); everything else is monochrome. The app follows the OS appearance (dark
  mode, increased contrast, reduced transparency, reduced motion) -- there is no in-app switch to remember.
* **Type** is the macOS scale (Large Title 26 ... Caption 10), SF on Apple devices and Inter elsewhere (bundled,
  OFL), JetBrains Mono for SQL and tables, tabular figures everywhere numbers line up. Buttons are verbs in title
  case; icons are a bundled Lucide sprite (`static/vendor/icons.svg`, ISC) -- SF Symbols cannot leave Apple platforms.
* **Behaviour** (`static/ui.js`): HIG alerts (a specific title, one short message, verbs on the buttons, Cancel
  leading, destructive in red, Esc / Enter, focus trapped and restored) replace every browser `alert/confirm/prompt`;
  a run shows one activity line ("what the agent is doing now · n") that becomes a disclosure of all steps when the
  answer is in, plus a hairline under the toolbar that fills over the plan's time budget; every table sorts on a
  heading click; shortcuts Alt+N (new chat), Alt+S (sidebar), `/` (composer), Esc.
* **Login** is one centred card (brand, one line of purpose, the form, "every query is read-only and logged").
* **Charts follow the same guidelines** (`static/echarts-spec.js`, used by the chat, HTML reports, dashboards and
  the server's headless renderer): the data is the content (flat fills, no gradients), one palette for the whole
  product (Spectrum blue, then Apple's system hues; brighter variants in dark; mirrored in `filegen.PALETTE` for
  PDF/Excel images and `xlsx_native.COLORS` for native Excel charts), a headline and optional `subtitle`, value
  axis on the trailing edge with four hairline gridlines and no axis lines, bars from zero, markers only on short
  series, the last point of a single line labelled, a glass tooltip, charts and diagrams redrawn when the appearance
  changes. **The person's request wins**: `spec.colors`, style words (`dark`, `light`, `gradient`, `no_gridlines`...),
  `legend`, `title_style`, `x_axis`/`y_axis`, `series_style`, `font`, `options` are applied after the defaults.
  Dashboards (`app/dashboard/frontend.py`), scripted visuals (`app/visuals/frontend.py`, `visual-templates.js`),
  HTML reports and Mermaid diagrams carry the same tokens; dashboard presets chosen by the person are untouched.
* Tests: `tests/test_ui_v61.py` (sprite ids, shell, dialogs, shared palette, chart theme precedence);
  `tests/test_engine_v51.py::test_echarts_style_application` updated for the new dark surface and tooltip.

## v6.2 / v6.3: "How it works" -- the live architecture graph

A floating panel at the top-right of every chat (`static/flow.js`, the activity icon, Alt+W; hidden by default,
remembered per browser, no layout space: 404 px over the thread, scrolls inside) that draws the route of the current
question through the real components, as a graph that forms up live:

* **Nodes** (a component pops in the first time it is used): question -> request engines (document engine, catalog,
  intent engine, inference engine, planning engine, communication engine, clarify, orchestrator) -> agent (Claude Code
  on the person's seat) <-> Oracle MCP server -> the tools behind MCP (catalog tools, document tools, SQL guard ->
  Oracle, analysis engine [datasets/DuckDB/profiler/anomaly], chart engine, diagram engine, Visual Studio, dashboard
  vision engine, Document Studio, file & image engines, ETL/Informatica engine, renderers, headless Chromium check)
  -> you (ask_user) -> curation engine -> answer. Every node carries a hover description naming the module.
* **Motion**: edges draw themselves (stroke-dash) when a route is first taken; SMIL packets travel agent -> MCP ->
  bus -> column -> tool and back on every call/result (guard -> Oracle and back for a query); the working node pulses
  blue, done = green tick, waiting = orange pulse, **rejected = red** (GUARD_BLOCKED turns the SQL guard node and the
  guard -> Oracle edge red-dashed; tool errors, timeouts, hard stops and policy denials likewise); call counts as
  badges; plan / communicator / build dots on the three studio engines. Reduced motion: no packets, no pulses.
* **Text is one caption line** in the tool's own vocabulary ("Calling inference engine: 2 asks", "Assigning engine:
  analysis, ~12 min, <=120 calls", "Running MCP: run_query -> SQL guard -> parse, SELECT-only check, row cap",
  "Calling dashboard vision engine: plan_dashboard -> vision/planning engine", "Document Studio -> renderers: PDF,
  DOCX") plus tiny node labels (toggle) and a legend.
* **Current question only**: `FLOW.start` on send / re-attach, `FLOW.event` for every server event the thread already
  receives (no extra API calls), `FLOW.end` on done (settles a call that never returned as amber); opening another
  conversation or a new chat clears it to the faint spine. The intake engines are replayed in order with a short
  stagger when the brief arrives; a run that moves on faster than the replay keeps the newer caption.
* Tests: `tests/test_ui_v61.py::test_flow_panel_mirrors_the_orchestrator_tool_families` keeps the tool -> node map
  identical to `orchestrator.PHASE_OF` and every node icon in the sprite. Help: "Watching the agent work".

## v6.3.1: uploads -- Office packages under a .zip name, many document ids per message

* A `.docx` / `.xlsx` is itself a zip. When one arrives under a `.zip` name the archive used to be expanded into its
  internals (`[Content_Types].xml`, `word/document.xml`, `word/media/*.png` ...) -- forty useless "documents".
  `docmodel.ooxml_kind()` recognises the package and `documents.store_many()` stores it as the document itself
  (PowerPoint packages are refused with a clear message).
* `/api/ask` rejected a message whose zip had more than 10 members with a Pydantic 422 (`document_ids` max 10),
  which the thread showed as `[object Object]`. The per-message cap counts uploads, not members: `AskRequest`
  now accepts up to 500 ids, the endpoint bounds them by `max_docs_per_conversation`, and the thread renders
  structured error details as a sentence (`detailText()` in app.js).

## v6.3.2: streamed / truncated zip downloads

* SharePoint and OneDrive stream a folder download as a zip: every member carries a data descriptor and the central
  directory is written last. When the download is cut off, the central directory never arrives; what the file ends
  with is the central directory of the last complete Office member (a .docx is a stored zip), and `zipfile` opens
  the archive as that document's internals -- the "forty XML files" symptom. `docmodel.scan_zip_stream()` walks the
  LOCAL headers from byte 0 (stored and deflated members, data descriptors, nested packages intact) and
  `expand_zip()` uses it whenever the central directory does not describe the first local member
  (`_central_matches_locals`). Every complete member is recovered, a member the cut-off landed in is skipped by
  name, and the archive's state is reported.
* The upload response carries `warnings`; the UI shows them in an alert ("The Archive Is Incomplete: ... Recovered
  3 complete member(s). Re-download or re-create the zip, or attach the files directly."). Tests:
  `test_streamed_and_truncated_zip_downloads_are_recovered`.

## v6.4: a roomier graph; the context picker retired

* The "How it works" graph gets a 560 px panel and a 520 x 622 canvas: intake engines 56 px apart with staggered
  labels, tool columns 108 px apart and rows 72 px apart, the agent -> curation arc routed in a corridor left of the
  tools group, 9.5 px labels, 16 px glyphs -- no label or icon overlaps at 1440 x 900, and the whole graph is visible
  without scrolling at that size (smaller windows scroll inside the panel).
* The "Use context from another conversation" button, its picker and its help section are gone from the UI (the
  feature is not needed). The API still accepts `context_conversation_ids` (always empty from the UI) so nothing
  else changes; carrying a finding across conversations is done by quoting it in the question.

## v7.0: the discovery engine, the knowledge engine, the query advisor, the presentation engine

Four backend engines (and one client half) that make the agent find its way around a database in one or two calls
instead of ten, learn from every run, avoid the queries that time out, and present everything whole.

### Discovery engine (`app/discovery.py`, catalog v2)
* **Catalog v2** (`catalog.py`, `CATALOG_VERSION = 2`): to tables/columns/keys it adds, from the dictionary alone,
  per-column distinct and null counts (ALL_TAB_COL_STATISTICS), partitioning type / key columns / partition count
  (ALL_PART_TABLES, ALL_PART_KEY_COLUMNS), leading index columns (ALL_IND_COLUMNS), unique keys and LAST_ANALYZED.
  Older cached catalogs are rebuilt once on first use.
* **Lexicon**: identifiers split (snake/camel/digits), a seed list of warehouse abbreviations (ACCT, NBR, DT, AMT,
  CHNL, RGN ...) plus abbreviations **mined from the dictionary's own column comments** (`mine_abbreviations`: ACCT_NBR
  commented "Account number" teaches both), plurals folded, synonyms (customer ~ subscriber ~ account, region ~
  market ~ territory ...). No human-maintained vocabulary anywhere.
* **Ranked search**: BM25-style scoring over table name / comment / column names / column comments with IDF, trigram
  credit for typos, a boost for tables the knowledge engine saw answer the same words, a fact-table boost for
  count/amount questions; every hit says *why*.
* **Column roles**: time, load date, partition key, key, measure, dimension, flag, text -- from types, names and the
  optimizer's cardinalities. Used by discover, by the advisor and by the skeleton.
* **Join graph**: declared foreign keys + inferred joins (a column that is another table's single-column primary /
  unique key; FACT.X_KEY -> DIM_X naming) with a confidence; `join_path` = BFS with ON clauses.
* **Tools**: `discover(question)` (ranked tables with roles, keys, partitioning, indexed columns, join paths, proven
  joins / date axes / filters, past queries, a SQL skeleton; optional freshness), `join_path`, `table_freshness`
  (MAX of the date columns through the guard, cached), `find_values` (which low-cardinality columns hold a literal,
  guarded COUNTs), `recall`. `search_schema` now uses the same ranking. The system prompt says "discover first".

### Knowledge engine (`app/knowledge.py`, table `DAA_KNOWLEDGE`, `sql/008_knowledge.sql`)
* After every successful `run_query` / `extract` the SQL is traced and five kinds of fact are counted per target:
  term -> tables, join (A|B with its ON clause), date axis per table, filter columns per table, aggregated columns per
  table. The question reaches the MCP server as `DAA_QUESTION` for the term facts. Payloads are JSON counters
  (<= 4000 chars); counts grow with use. **Nobody edits it; no data rows are stored**; `knowledge_learning: false`
  switches it off. `recall()` feeds the discovery ranking and the skeleton; the `recall` tool answers the agent.

### Query advisor and result reuse
* `sqlintel.advise()` reads the catalog, never the plan table: partitioned table without a predicate on its partition
  key, a function wrapped around the partition or an indexed column (pruning / index lost), a whole-table scan of a
  >5M-row table without WHERE / GROUP BY, SELECT * on a wide table, cartesian joins, raw rows without a limit. The
  advice travels in the `run_query` / `extract` result (`advice`), non-blocking; the prompt tells the agent to act on it.
* `queries.find_recent()`: an identical statement (whitespace/case-insensitive fingerprint) that succeeded in the same
  conversation within `query_reuse_sec` (600) is answered from the saved result (`reused: true`), Oracle untouched.
  The SQL guard still sees every statement that does run.

### Presentation engine (`app/presentation.py` + `static/present.js`)
* Server: `chart_layout()` attaches a layout contract to every validated chart -- the height it needs from its own
  data (categories as rows for horizontal bars, rotated labels, zoom slider, heatmap rows, legend rows, pie legends),
  the person's own `height` / style words winning; a `suggest.horizontal` hint for 24+ categories (never applied
  silently). `table_layout()` for tables.
* Client: every chart canvas takes its contract height and is resized by a ResizeObserver on the thread, the viewer
  and each canvas (sidebar / viewer / panel changes, not only the window); markdown tables scroll inside their card
  with numeric columns right-aligned; images, code blocks and iframes stay inside the card; and the clarification
  panel shows **one question at a time** -- Previous / Next, dots that turn green when answered, "2 of 4",
  arrow keys, a single-choice answer advancing automatically -- while Send Answers still sends them all.

Settings: `query_reuse_sec`, `knowledge_learning`. Tests: `tests/test_discovery_v70.py` (lexicon, mined
abbreviations, roles, ranking with boosts and typos, join graph incl. inferred and 3-hop paths, the discover pipeline
and skeleton, knowledge facts/learn/recall against a fake table, advisor, result reuse, layouts).

## v7.1: the memory engine (`app/memory.py`, `sql/009_memory.sql`)

Seven kinds of memory, all written by the tool from what happens -- nobody types knowledge in, no data rows are ever
stored, nothing lands on the server as a file (the only file change is that the agent's own transcript is *deleted*
on rollover and when a conversation is deleted). Every Oracle access is still a guarded SELECT. Sized for hundreds of
conversations per person: every read is one or two indexed statements; the term index is bounded (<= 40 terms per
conversation per answer).

| memory | where | what it does |
|---|---|---|
| checkpoint | `DAA_MESSAGES.checkpoint` | the state a stopped run leaves (Stop, timeout, idle, crash, curation miss): per ask done / partial / not started, datasets, decisions, last tool. The next message is classified: "continue" / "go on" resume; "continue but use UAT" resume with a change; "also add ..." after a stopped run adds to the remaining work. The plan's work list becomes the asks left, so the curation audit and the next checkpoint measure the right thing. A finished run writes a non-resumable checkpoint, which hides the old one. |
| decisions | `DAA_DECISIONS` | what a conversation settled: every clarification answer, rules in plain text ("use X as the load date", "exclude ...", "from now on give me ...", "don't ask"), explicit `remember`, corrections. Scope conversation > user > target; latest active wins per key; the replaced one is kept inactive and linked. A decision naming a column not in the catalog is flagged stale and not applied. `ask_user` drops a question a decision already covers (word overlap >= 0.5) and tells the agent the answer. |
| rolling summary + rollover | `DAA_CONVERSATIONS.summary`, `session_rollovers` | a deterministic structured summary (tables and date columns from the query log, kinds of work, decisions, artifacts from the ledger, open items incl. the checkpoint, last Q/A) saved after every answer. After `session_rollover_messages` (40) messages, a transcript over `session_rollover_mb` (6 MB), or a transcript that is gone, the next question starts a **fresh Claude session seeded with the summary**; once it has answered, the rollover is counted, the session id swapped and the old transcript file deleted. |
| recipes | `DAA_QUERY_LOG.pinned` + the stored SQL | a dataset is remembered as the SELECT that made it. When its parquet has expired and a tool asks for it (`datasets.get_meta`), the MCP server re-runs the recipe (same guard, same cap, same target only -- never another database) and says so. `pin_dataset` keeps the rows `pin_days` (7) instead of `dataset_ttl_hours`; the purger keeps pinned files per file, not per conversation. |
| your usual | `DAA_USER_MEMORY` | formats, styles, "no questions", sort, windows counted from the person's own requests; a default after 3 uses in 2 conversations; rendered as "Your usual" only for what the request does not already state; muted with one click. |
| recall | `DAA_MEMORY_TERMS` | an inverted term index over the person's own questions, artifact titles and answer starts (discovery lexicon tokens). "Like we did last month", "same as before", "the dashboard we built" trigger an IDF-weighted lookup (own conversations only, current one excluded) and the brief carries the matching conversations with their summaries. |
| answer / avoid | `DAA_KNOWLEDGE` kinds `answer`, `avoid` | a complete run that queried Oracle remembers its question fingerprint (order-free content words, numbers kept), the SELECTs and the first line of the answer per target; `discover()` returns `answered_before` (Jaccard >= 0.6). `correct(table, reason)` ranks a table down (x0.4) in `search_schema` / `discover` with "corrected before: <reason>". |

Runner: `memory_block()` before the brief (checkpoint + continuation, decisions, defaults, recall when cued), rendered
after the brief and before the plan; `_remember_run()` after every answer (checkpoint, decisions from answers and text,
preferences, summary + index, answer memory, rollover note), each step best effort. MCP tools: `remember`, `forget`,
`pin_dataset`, `recall_conversations`, `correct` (graph node "memory engine"). API: `GET /api/conversations/{id}/memory`,
`DELETE .../memory` (decisions, checkpoint, summary), `DELETE .../memory/decisions/{id}`, `POST .../memory/datasets/{name}/pin`,
`DELETE .../memory/avoid/{table}`, `GET /api/me/memory`, `DELETE /api/me/memory/{kind}/{key}[?restore=true]`. UI: the
brain icon (Alt+M) opens the Memory panel -- where it stopped, decisions (with scope chips and ✕), your usual (✕ mutes),
datasets with pins, corrected tables, the summary, "forget this conversation's memory"; the activity line reports
"Memory: resuming ...", "Memory: n decisions in force", "Memory: matched earlier conversations", "Memory: fresh agent
session ...". Deleting a conversation removes its decisions, term index, pins and transcript.

Settings: `memory_enabled`, `session_rollover_messages`, `session_rollover_mb`, `pin_days`. Tests:
`tests/test_memory_v71.py` -- the app schema is a SQLite sandbox (`tests/sqlite_sandbox.py`) running the real SQL:
checkpoints and continuation forms, decision precedence / replacement / forgetting / answers / text rules / catalog
validation, summary and rollover with transcript files, the defaults gate and muting, recall across 120 conversations
and two users, re-hydration and pins against the purger, answer and negative memory inside the discovery engine, the
runner glue, the MCP tools (incl. `ask_user` skipping settled questions), the API and the UI wiring.

## v7.2: the critique layer, the evaluation layer and the harness (`app/critique.py`, `app/evaluation.py`, `app/harness.py`, `sql/010_evaluation.sql`)

Nothing in v7.2 runs on a schedule: every critic runs inside the live request, every regression or replay starts
from a button or a script you run. No new files on the server -- the opposite: run journals are now deleted once a
run is no longer attachable, because the compact trace of every run lives in `DAA_MESSAGES.TRACE`.

### Critique layer (per answer, before it is shown)
| critic | model call | what it checks |
|---|---|---|
| SQL | no | every OK SELECT against the brief and the decisions: time window asked but no date predicate; the decided date column not the one used; a decided exclusion not applied; a truncated raw result the figures come from; the grain asked ("by region") missing from GROUP BY; the query advisor's notes; statements the guard rejected (counted) |
| numbers | no | every figure in the answer (`48,210`, `30.1%`, `41.8K`, `$4.2M`) must be traceable to a query result or a dataset of the run: a cell, a column total / average / min / max, a row count, a share of a total (percent), K/M/B rounding within 2 %. Untraceable figures are warnings; when most figures are untraceable the finding is blocking. Years, small counts, ids, dates, clock times and code blocks are not figures. Skipped when nothing ran against the data |
| contract | no | a section per ask (multi-ask), "Reading this as" on generic requests, assumptions when NO QUESTIONS, a row cap mentioned when one was hit, files named in the text exist, no empty file (blocking), no document built with errors (blocking), asks the curation audit found missing |
| visual | no | a pie over time periods, > 12 slices, empty series, label/value mismatch (blocking), > 8 lines, dashboard build warnings, document QA issues |
| model | one, no tools | `critic_model: haiku|sonnet` (off by default): a second `claude -p` with no MCP server and no tools reads the question, asks, constraints, decisions, the SQL with result samples and the answer, and returns `{score, findings}` as strict JSON; only for answers with >= `critic_min_tool_calls` calls or several asks; on the asker's seat |

A **blocking** finding triggers one bounded **repair run** (`auto_repair`, `repair_max_turns`): the same session is
resumed with the findings as the prompt; the repaired answer replaces the draft (`replace_answer` event; the stored
message is the repaired one), the critics run again and the findings they no longer raise are marked fixed. No repair
when the run was stopped, the time budget is gone or the server is full. The MCP tool **`critique(answer_draft)`**
runs the deterministic critics on the agent's draft before it answers (the instructions ask for it after `curate()`).
The UI shows a grade chip and "Critique: n warnings, m notes · repaired" that unfolds the findings, each with the
critic that raised it.

### Evaluation layer (across answers)
* `DAA_EVALS`: one row per answer -- critic counts, blocking, model score, repaired, coverage, tool calls, elapsed, cost,
  guard blocks, budget fit (calls / cap), discover hit@5 (were the tables finally queried among `discover()`'s top 5),
  questions asked / answered, memory resumed / reused, stopped, feedback, corrected, re-asked, grade, findings JSON.
* **Grade** (`evaluation.grade_of`, documented): 100 − 25·blocking − 8·sql (≤24) − 10·numbers (≤30) − 5·contract (≤15)
  − 5·visual (≤15) − 30·(1−coverage) − 5·guard (≤15) − 20 stopped − 30·(1−model score) ± feedback (+10 / −30) − 30 corrected
  − 15 re-asked + 10 repaired → A ≥ 85, B ≥ 70, C ≥ 50, D.
* **Implicit signals**: the next message grades the previous answer -- starts like a correction ("no, that's wrong",
  "actually", "I meant", "you used the wrong …") → corrected; the same question fingerprint again → re-asked; a Stop →
  stopped. The thumbs land on the eval row too; a thumbs-up on a clean grade-A answer promotes it to a golden case.
* **Scorecard** (`GET /api/admin/scorecard`, Admin Console): per engine one number computed on request from `DAA_EVALS`
  (+ links): discovery hit@5 and how often it was called, memory reuse, coverage and grade-A rate, questions per answer
  and answered rate, budget fit and overruns, guard blocks per 100 answers, issues per critic, blocking / repaired rate,
  model critic mean, thumbs, corrected / re-asked / stopped rates, cost / time / calls -- overall, per target and per
  **prompt version** (`context.prompt_version()`: a hash of the instructions, playbooks and app version kept with every
  eval), plus "findings by engine" (`evaluation.blame`).
* **Trust-weighted knowledge**: `DAA_KNOWLEDGE` kind `trust` counts good / bad outcomes per table (grade A/B without
  blocking → good; grade D or a thumbs-down → bad); discovery boosts are multiplied by `(good+2)/(good+bad+4)·2`
  (0.5 … 1.5). Answer memory carries the grade of the answer it came from and is not offered again for C / D.
* **Links** (`DAA_LINKS`): message → query (`ran`, `extracted`), decision → message (`applied`), message → message
  (`corrects`), message → case (`promoted`); the replay and the regression read the queries of an answer through them.

### Harness
* **Trace**: every tool call with timing, args hash and brief, outcome, query / dataset ids, reuse, shadow results and
  marks (brief, critique, repair), capped at 200 KB and saved with the answer (`GET /api/messages/{id}/trace`).
  `harness.purge_journals()` deletes `users/u<id>/runs/c*.jsonl|meta.json` of runs finished more than
  `journal_keep_sec` ago (and dead or orphan journals) whenever a run starts.
* **Shadow engines**: `shadow_engines: ["discovery:no_knowledge", "discovery:no_lexicon"]` runs the variant beside the
  live ranking inside `discover()`; agreement@5, same first table and timing are logged into the trace, never used.
* **Tool contracts**: `harness.TOOL_CONTRACTS` names the keys a successful result of each tool must carry; `out()`
  checks every result, logs a violation, and raises under `DAA_STRICT_CONTRACTS=1` (tests).
* **Golden cases** (`DAA_EVAL_CASES`): built by the tool (thumbs-up + grade A + no warnings + a query ran) or promoted
  by an admin with the star under any answer; expected = tables, SQL fingerprints, artifact kinds, key figures,
  decisions; retired automatically when their tables leave the catalog; unique per target + question fingerprint.
* **Manual regression** (Admin Console → Run regression, or `scripts/eval_run.py`): every active case asked again
  through the full agent on the admin's own seat, one at a time, in `[eval]` conversations deleted afterwards, under
  `eval_max_cost_usd` / `eval_max_cases`; `compare()` judges shape (tables Jaccard ≥ 0.5, artifact kinds present, no
  blocking finding, coverage), figures only informationally; `DAA_EVAL_RUNS` keeps the run and per-case results; Stop
  ends it after the current case. One run at a time.
* **Replay** (Admin Console → Replay engines, or `scripts/replay.py --target UAT/EDW`): the deterministic engines
  re-run over the stored questions of the last N days -- discovery hit@5 now vs recorded, intent task types vs the
  recorded brief, the deterministic critics vs the recorded findings -- with the questions that changed; no model, no
  Oracle target access; recorded as a `replay` run.
* **Guard fuzzing** (`tests/test_guard_fuzz_v72.py`): 57 adversarial statements (chaining, comments, hints, PL/SQL,
  DML in CTEs and subqueries, packages, links, homoglyphs, NUL bytes, DDL, session commands) must be rejected, and
  `db.target_conn` is instrumented to prove none of them opens a connection.

Settings: `critique_enabled`, `critic_model`, `critic_min_tool_calls`, `auto_repair`, `repair_max_turns`,
`shadow_engines`, `eval_max_cost_usd`, `eval_max_cases`, `journal_keep_sec`. Tests: `tests/test_critique_v72.py`,
`tests/test_evaluation_v72.py` (SQLite sandbox: grades, eval rows, implicit signals, promotion, compare, a 120-answer
scorecard, trust, the trace and journal purge, shadow and contracts in the MCP server, the runner's critique phase with
a fake repair process, the manual regression driver with a fake runner, replay, the API and the UI wiring),
`tests/test_guard_fuzz_v72.py`.

## v7.3: skills (`app/skills/`, `sql/011_skills.sql`)

A **skill** is a saved way of answering a kind of question -- the tool's own playbook, written from a conversation
that worked (or from a few sentences, after a dry run), edited in plain English, run by name, stacked in sequence.
It is JSON in `DAA_SKILLS.definition`: name, triggers, typed inputs with defaults, ordered steps each with the SQL
recipe that worked, decisions baked in, the output contract, the quality bar. Nothing is a file; nobody types a row;
nothing runs on its own; every recipe is a SELECT that still goes through the guard with typed, bound inputs.

| engine | file | role |
|---|---|---|
| model | `skills/model.py` | the definition, validation (limits: 8 steps, 6 skills per stack, 8 inputs, 3 recipes per step, SELECT-only recipes, placeholders must name inputs), step kinds → engines / expects / produces / needs, `diff_versions` |
| parameters | `skills/params.py` | types date / month / number / text / choice / table / window; `detect()` the inputs a question implies (with that run's values as defaults); `extract()` values from an invocation sentence (`name=value`, months in words, windows, top-N, quoted names); `coerce()`; `literal()` as safe SQL (dates typed, quotes doubled, no `;` `--` `/*`, tables as checked identifiers); derived forms `{{month.start}}` `{{month.end}}` `{{month.last_day}}` `{{window.days}}` `{{window.start}}` `{{date.plus_30}}`; `templatize_sql()` turns the source run's literals into placeholders |
| authoring | `skills/author.py` | `draft_from_run(message_id)` (the wand under an answer: question + brief asks + linked SQL + decisions + artifacts → steps with recipes, inputs, triggers, format), `draft_from_description(text)` (steps split on "then / next / finally / numbered / sentences", kinds guessed), `draft_from_live()` (the `save_skill` tool), `apply_edit()` plain-English edits: change / add / remove / move step N, step N only if the previous produced something, rename, describe, use COL as the date column, exclude …, set default of X to …, ask for X, remove the input X, make X optional, trigger on …, output as …, require grade X |
| library | `skills/store.py` | `DAA_SKILLS` / `DAA_SKILL_VERSIONS` / `DAA_SKILL_RUNS` / `DAA_SKILL_PROPOSALS`: create (unique slug per owner + target), get (visibility: own / team / standard), list, update (new version; identical save = no version), restore, scope, archive, fork, `find_by_slug`, `candidates`, run records with grade points / cost / last grade, estimate, proposals (deduplicated per message and step), recurrence of a question shape |
| invocation | `skills/invoke.py` | `detect()`: `/slug k=v`, "run my dq pack for August 2026" (longest leading phrase that names a skill), a trigger phrase at the start, or the UI's explicit `{skill_id, params}`; `compile()`: the work plan (one ask per step with skill / step markers), recipes with the inputs substituted, decisions, contract, budget (half a profile per distinct step kind + history), stale checks against the catalog, missing inputs (asked once / defaulted under NO QUESTIONS); `render()` the "## Skill" block of the brief |
| stacks | `skills/stacks.py` | a skill of kind `stack` with `items` (skill, pinned version, condition, wiring, params); `wire()` matches what each skill needs to what an earlier one produces; `compile()` renumbers the steps in sequence, propagates inputs by name, composes decisions (later skill wins for its own steps), sums budgets; no stack inside a stack |
| learning | `skills/learn.py` | after a run: the run record per skill and per stack (steps done from the curation audit), patch proposals from critique findings (decided column unused, truncated sample, date filter missing, cap unmentioned, grain, pie over time, untraceable figures, empty file), a "save as skill" proposal when the same question shape was asked `skill_recurrence` times or a multi-step answer got a thumbs-up; `accept()` applies a proposal |

Runner: `_apply_skill()` between intake and the orchestrator -- the skill's step kinds choose the task types and
playbooks, the request map is cleared (the skill is the plan), `plan.work` / budget / profile come from the compiled
skill, the brief carries the rendered block before the memory block; the brief event carries `skill` (name, steps,
values, missing, stale); after the answer `learn.after_run()` records the runs and yields a `skills` event with the
proposals. MCP tools `save_skill(name, description, steps)` and `list_skills(text)` (graph node "skill engine").
`AskRequest.skill = {skill_id, params}` for the UI's run dialog. API: `GET/POST /api/skills`, `POST /api/skills/draft`
(from a message or a description), `GET/PUT /api/skills/{id}`, `POST .../edit` (plain English), `.../restore/{v}`,
`.../fork`, `.../scope`, `.../archive`, `POST /api/skills/stack/wire` (preview), `POST /api/skills/stack`,
`GET /api/skills/proposals`, `POST .../proposals/{id}/accept|dismiss`. UI (`static/skills.js`): the Skills page
(cards own · team · standard, search, New skill with a dry run, New stack with ordering and wiring, the detail view
with inputs, steps, recipes, "tell me what to change", decisions, versions with restore, runs, share / fork /
archive), the run dialog (typed input form + estimate), `/` in the composer, the wand under every answer ("Save as
skill" → editor), proposals under the answer, a "Skill: …" chip on the question.

Tests: `tests/test_skills_v73.py` (model and limits; the parameter engine incl. injection attempts through the
guard; authoring from a run / a description / the live run and the edit grammar; the library with 100 skills for one
person, versions, scope, fork, visibility across users; invocation modes and compilation with missing / wrong /
stale inputs; stacks with wiring, conditions, propagation, composed decisions, pinned versions and the rules; run
records, patch and save proposals, acceptance; the runner glue and the brief; the MCP tools; the API and the UI).

### v7.3.1: scope and refinement of a draft; the Save as Skill sheet

No schema change. What a skill is learned from, and how far it is generalised, are now the person's choice:

- **Scope.** `author.turns_of(message_id)` lists the answers of the conversation up to the one under the wand (the
  question, how many SELECTs ran, what was produced, the decisions that turn made; last 12). `draft_from_run(...,
  include=[earlier message ids])` learns from several answers of the same conversation: one group of steps per turn
  in conversation order, each turn's SQL assigned to its own steps, inputs detected across all the questions, the
  format from any turn; when the asks overflow the eight-step limit each turn collapses to one step and the draft
  says how many were dropped. The draft carries `meta` (turns, which turn each step and decision came from, the
  literals, the target) for the UI; `model.validate()` drops it, so the store never sees it. Answers of other
  conversations or other people in `include` are ignored; the anchor bounds the scope.
- **Literals → inputs.** `params.find_literals(sql)` lists the values still hard-coded in a recipe (dates, quoted
  text, months, top-N, day windows, tables; format masks, one-letter flags and `DUAL` skipped), `templatize_literal()`
  replaces one everywhere; `author.literals_of(definition)` (deduplicated across recipes, named uniquely against the
  inputs) and `author.make_input(definition, literal, name, type)` (the typed input with that value as default and
  example, the placeholder in every recipe and in the step text). `drop_recipe()`, `drop_decision()`.
- **Edits.** "forget the date column decision" / "remove the decision on TEST" (by key or value), "drop the SQL from
  step 2".
- **API.** `GET /api/skills/turns?message_id=`, `POST /api/skills/draft` takes `include` and returns `meta`,
  `POST /api/skills/draft/refine` (`literals` / `make_input` / `drop_recipe` / `drop_decision` / `validate`; pure,
  nothing stored), `SkillCreateRequest` unchanged.
- **UI.** The wand opens a sheet (`static/skills.js` `editDraft`, `.sheet-*` styles) laid out like a settings pane
  and read top to bottom: name with its `/slug`, what it does, trigger phrases as chips; *Learned from* with the turn
  list (tick turns, *Everything Up to Here*, *This Answer Only*; re-drafts keep what you typed); *Inputs* as rows
  (name, type, default, optional); *Steps, in order* with kind, move up / down, remove, "From turn n", a disclosure
  per step with its SQL recipes (*Remove*) and *Make an input from* chips (name + type, Enter adds); *Takes as
  settled* with the turn each decision came from and a remove control; *Quality bar* (grade A / B / C, output
  format); a footer line that counts steps · inputs · recipes · decisions as you edit, Cancel and the one tinted
  action, *Save Skill*. Errors arrive as a sentence under the title and flag the step, input or name they name.
  Esc cancels, ⌘/Ctrl+Enter saves, Tab stays inside, focus returns to the wand; light / dark / increased contrast /
  reduced motion follow the system; at phone width it fills the screen. The same sheet checks a *New skill* draft
  (with *Run It Once First*).

Tests: `tests/test_skills_v731.py`.

## v7.4: the Thinking and Memory switches (`app/modes.py`, `sql/012_modes.sql`)

Two things happen around every answer that cost time or shape what the agent knows, and v7.4 puts both in the
person's hands: **Thinking** (what the critique layer does after an answer) and **Memory** (whether the memory engine
reads and writes). The sliders button in the chat bar opens the run options; a pick holds for the open chat; *Make
These My Defaults* keeps it; a question can carry them in its first words (`thinking: on`, `memory: off`); an admin
sets the office defaults and a ceiling per target in `settings.yaml`. Nothing runs on its own: a mode only changes
what happens inside a run the person started.

| Thinking | after the answer | cost |
|---|---|---|
| `off` (office default) | nothing: no critics, no grade; the eval row is written as *not checked* so the scorecard counts the answer and knows why it has no grade; the in-run `critique()` tool answers "disabled" | none |
| `check` | the deterministic critics (SQL, numbers, contract, visuals) and the grade; findings shown under the answer; nothing re-run ("not repaired: turn Thinking on to repair") | milliseconds |
| `deep` ("Thinking") | check, plus the model critic (one no-tools `claude -p` on the asker's seat; `critic_model` or the seat's default) and one bounded repair run on a blocking finding | the critic's 1–2 min; a second run when repaired |

| Memory | reads | writes |
|---|---|---|
| `off` (office default) | no memory block in the prompt (no checkpoint / continuation, decisions, defaults, recall, summary); `discover()` shows no answered-before; `ask_user` does not skip decided questions; `remember` / `forget` / `recall_conversations` / `correct` answer "disabled" | nothing; a rollover still starts a fresh session but seeds nothing and only notes the old transcript |
| `use` | everything | this chat's own state only: its checkpoint (so "continue" works), its conversation-scope decisions (from answers, from the text, from `remember` with scope=conversation), its rolling summary, the rollover note. No preferences, no recall index, no answer memory, no user / target scope `remember`, no `correct`, no mode learning |
| `learn` | everything | everything |

**Resolution** (`modes.resolve`): question (`AskRequest.thinking` / `.memory`, or the leading words) > the chat
(two conversation-scope rows in `DAA_DECISIONS`, `k = 'thinking mode'` / `'memory mode'`, hidden from the agent by
`memory.active_decisions`) > the person's chosen default (`DAA_USER_MEMORY` kind `mode`) > the learned default (kind
`mode_seen`: three explicit picks in two chats, muted like any other, hidden from "your usual") > `thinking_default`
/ `memory_default`. Then the master switches (`critique_enabled` / `memory_enabled` force `off`), the admin ceiling
(`thinking_max: {"PROD": "check", "PROD/EDW": "off"}`; the more specific key wins; the chat bar dims the capped
choices and says why), and the floor a skill's quality bar needs (a skill that must reach A or B runs at least `check`
unless the ceiling forbids it -- then it runs ungraded and the brief says so). Every run records the modes in the
brief of the question, in `plan.modes` (so the MCP server's tools see them through `DAA_BUDGET`), in the `brief` /
`critique` events (`modes`: values, sources, ceiling, notes, chips) and in two columns of `DAA_EVALS`.

**Schema**: `sql/012_modes.sql` adds `daa_evals.thinking` / `.memory` and an index -- the one place the modes need a
home of their own, because the scorecard is read per mode (`by_mode`, and `grades["not checked"]`; `grade_a_rate` is
over graded rows) and a thumbs-up on an unchecked answer must not grade it (`_recompute` keeps `grade` NULL when
`thinking = 'off'`). The chat's choice, the person's default and the question's choice live in tables that exist.

**API**: `GET /api/me/modes?env&db|conversation_id` (families with labels, hints, allowed / why, current and source;
the person's defaults; the chat's choice; ceiling; notes; the estimate of what Thinking has added on this target in
30 days), `PUT /api/me/modes` (`thinking` / `memory` / `clear`), `GET|PUT /api/conversations/{id}/modes`;
`AskRequest.thinking` / `.memory`; the memory panel payload carries `modes`; `_eval_out` carries `modes` for the chips
on reload. **Runner**: `run_question(..., modes=)`, `_compose_prompt(..., modes=)` (memory block gated; `## Run modes`
block rendered for the agent; `plan.modes`), `_critique_phase(..., deep=)` (model critic and repair only under deep;
`run_critic` without `--model` when `critic_model` is empty), `_evaluate_run(..., modes=)`, `_remember_run(...,
learn=)`, `modes.learn()` after a learn run. **Agent instructions**: item 10m. **UI**: `#btn-modes` + `.modes-pop`
(two `.mode-seg` controls, hint of the chosen value, ceiling note, cost line, defaults line, *Make These My Defaults* /
*Use Office Defaults* / *Done*; Esc closes; the button is tinted only while something differs from the office
default), `.pill.mode` chips on the question ("Thinking", "Not checked", "Memory off", "Memory: use only") live and
on reload, the critique badge reads *Not checked* under Thinking off, the activity line says "Modes -- Thinking: …
· Memory: …" and any note, the Memory panel has the same Memory control at its top, the admin scorecard has a *By
Mode* table, Help has "Thinking and Memory: the two switches".

Settings: `thinking_default: off`, `memory_default: off` (v7.8; `check` / `learn` before), `thinking_max: {}`, `mode_learning: true`;
`critic_model` is now the model the Thinking critic uses ("" = the seat's default).

### v7.4.1: the "How it works" graph brought level

`static/flow.js` had stopped at v7.1. It now draws the critique layer and the evaluation layer as nodes of the bottom
row (curation → critique → evaluation → answer): the deterministic critics, the model critic and the repair run under
Thinking (a packet back to the agent, the `replace_answer` event), the grade or *not checked*; the memory block, a
compiled skill and the run modes of the brief light the memory engine, the skill engine and a modes chip in the panel
header; the `skills` event after the answer marks the run record and proposals; the in-run `critique` tool is the
critique node's own call; tooltips and the legend ("off / not used") describe v7.4. Test: `tests/test_flow_v741.py`.

Also in v7.4.1: `db.execute` / `db.insert_returning_id` bind any text parameter past 4 KB as a CLOB explicitly
(`setinputsizes(DB_TYPE_CLOB)`). python-oracledb otherwise binds long strings as LONG, which Oracle refuses in a
statement with a RETURNING clause -- the "Request failed (500)" on *Save Skill* for an answer with several SQL
recipes (the definition JSON is the first INSERT ... RETURNING in the product that routinely exceeds that size).
`POST /api/skills` now reports the database's message instead of a bare 500. Test: `tests/test_db_lob_binds_v741.py`.

Tests: `tests/test_modes_v74.py` (resolution with every precedence level, synonyms, ceiling, master switches, floor;
options / estimate / render / leading words; the runner under Memory off / use / learn and Thinking off / check /
deep with a fake agent process -- what the prompt carried, what was written, the eval rows, feedback on an unchecked
answer, learned defaults from picks, the scorecard by mode, the skill floor, rollover without summary; every MCP tool
under each mode; the API and the UI wiring).

### v7.4.2: bind hygiene -- what the SQLite sandbox cannot see (`app/db.py`, `sql/013_char_semantics.sql`)

*Save Skill* failed on the server with `ORA-01745: invalid host/bind variable name`. The INSERT into `daa_skills` (and
the UPDATE behind a new version) bound the description as `:desc` -- `DESC` is an Oracle reserved word, and a bind
named after one is refused before the statement is parsed. SQLite accepts it, so 395 tests passed over a statement
Oracle never would. The bind is `:dsc` now, and the same class of defect is closed three ways:

- `db.check_binds(sql, params)` runs before every statement the helpers execute. It raises, with a readable message,
  on a bind named after any of Oracle's reserved words (`db.RESERVED_BIND_NAMES`, ORA-01745) and on a Python `bool`
  bound into SQL (ORA-03115 before 23ai). A params/placeholder mismatch (ORA-01036 / ORA-01008) is raised in the
  sandbox (`strict=True`) and logged in production, because the placeholder scan is textual.
- The SQLite sandbox (`tests/sqlite_sandbox.py`) calls `check_binds(strict=True)` on every statement, so the whole
  suite is a bind linter; `tests/test_oracle_binds_v742.py` adds a static scan of every SQL literal in `app/` (379
  statements) and of every helper call whose params are a literal dict (197) for the same three faults.
- `ORA-12899: value too large for column`: the VARCHAR2 columns were created with BYTE semantics while the app clips
  in characters, so a 120-character skill name with curly quotes is 130 bytes. `db.execute` / `insert_returning_id`
  read the column and the two sizes out of the error, clip the offending bind to the bytes allowed (never splitting a
  character), log it and retry (`db.clip_bytes`, `_fit_too_large`). `sql/013_char_semantics.sql` switches every
  `DAA_*` VARCHAR2 column to CHAR semantics so the clip is not needed in the first place.

Also: the *forget* edit of the skill sheet lists the skill's decisions in a stable order in its message.

## v7.5: trust and hygiene -- the memory / harness / critique review (`app/housekeeping.py`, `tests/test_v75_trust_and_hygiene.py`)

An architect's review of the three subsystems produced ~45 findings; v7.5 closes the ones that change what a person
sees, with no new table, no new column, no new per-user file, no scheduler, and the SELECT-only guard untouched.

**Hygiene (things that were broken)**
- Deleting a conversation with a graded answer failed on Oracle (`daa_evals.message_id` is a foreign key without
  cascade; `_delete_conversation` never removed the eval rows). The evals and links go first now; the SQLite sandbox
  enforces foreign keys so the suite would have caught it. The regression harness's `[eval ...]` conversations no
  longer count in the scorecard.
- Session rollover re-fired on every turn past 40 messages (the total was compared to the threshold). It now counts the
  messages the live session has seen, from `summary_upto_message_id`, which `note_rollover` moves to the latest message.
- A session that could not be resumed (transcript gone) failed the conversation for ever. It is retried once in a fresh
  session seeded with the conversation summary.
- An intake failure sent the bare question with no plan (200 calls, three hours, no memory, nothing on screen). The run
  now keeps the analysis budget and says so.
- Answers given while `ask_user` waited never became decisions; they do. `forget` reaches standing rules (scope=user /
  target) and "forget this conversation's memory" spares the chat's Thinking / Memory picks. The summary's "last answer"
  was a raw JSON prefix for any answer over 1.5 KB. "Last month" no longer pulls three unrelated chats into the prompt.
  "And the total?" after a stopped run no longer re-plans the stopped work.
- Memory modes are honest: under **Use** a "from now on" stays in the chat; under **Off** nothing is learned -- not the
  knowledge engine's table facts, not trust, not the answer grade -- and the hint text says exactly that. Answer memory
  no longer stores the first line of an answer (it surfaced one person's figures in a colleague's `discover()`).
- Pings carry no sequence number (two uvicorn workers could skip or replay events on re-attach). The idle limit grows
  while `ask_user` or `profile_table` is pending. A Stop pressed during intake or during the model critic is honoured.
  A failed continuation no longer marks a complete first answer "incomplete". The max-turns message quotes the plan's
  limit. Coverage counts a text ask delivered only when the answer carries a section for it.
- The prompt reaches `claude -p` on **stdin** (`prompt_via_stdin`, default true): an argument is capped at 128 KB on
  Linux and readable via `ps`. The critic process keeps no transcript (`--no-session-persistence`).
- **Files on the server now have a lifecycle.** `housekeeping.on_run_start` runs when a person asks a question (once an
  hour per person per worker): query result files older than `query_result_keep_days` (14) go, transcripts no
  conversation references go (after a day), stale datasets go. The hourly purger thread is gone -- nothing runs when
  nobody is asking. The Admin console shows *Files on the Server* by kind with a *Clean up now* button.

**Critique rework**
- Number critic: the loose 2 % match applies only to totals and averages, and only to figures that look rounded
  ("about 48,000", "$1.2M") -- never to raw cells, which made any figure pass against a wide result. Percentages derived
  from two columns of a row or two consecutive rows (year-over-year, month-over-month, actual vs target) and signed
  figures ("-12 %") are supported. Figures inside a pasted markdown table never block. The pool keeps the newest
  sources when full, and records which queries fed the answer.
- SQL critic: the window / sample findings apply only to the queries that fed the answer (an exploratory
  `SELECT DISTINCT` never needed a date window); predicates in `JOIN ... ON` and `HAVING` count.
- Grade: an info note costs nothing (advisor notes and `grain_mismatch` used to cost 8 points each); a model-critic
  block weighs through its score, not as a hard block; a D earned by the critics alone no longer demotes the tables for
  everyone (the thumbs-down does).
- Repair: taken only when it is not shorter than 60 % of the draft and has no more blocking findings -- "Repaired:
  nothing to change" used to become the stored answer. The event and the badge say what was fixed.
- Model critic: `critic_min_tool_calls` is honoured as configured; results of 50 rows or fewer are shown whole (it used
  to see six rows and call row seven unsupported); its cost is merged into the answer's cost.
- Implicit signals: a message answering the agent's questions is not a correction; "re-asked" means within the hour.
  Regression runs are pinned to Check / Use.
- The in-run `critique()` tool no longer crashes the contract critic after a document or dashboard was built.

**What the person sees**
- Click the grade letter: every term of the score and why. "wrong?" next to a finding: it stops counting for that
  answer (marked on the eval row) and the admin's *Findings by Code* table shows which critics are disputed most.
  Thumbs refresh the grade. The clock line shows the live budget (calls of the cap, minutes of the budget) and the MCP
  server's budget notes. Forgetting a decision offers *Undo*. The scorecard has a target filter, a *By Target* table,
  and issue rates over the answers that were checked.

Tests: `tests/test_v75_trust_and_hygiene.py` (17) plus updated expectations in the v7.1 / v7.2 / v7.4 tests.

## v7.6: skills that stay true -- the skills / stacks review (`app/skills/`, `tests/test_v76_skills.py`)

The architect review of Skills and Stacks found that a skill could drift from what the person saved -- a trigger
running someone else's skill from an ordinary sentence, a month baked in as a default so the skill kept reporting
September, a recipe borrowed from another turn of the conversation, a run recorded as "done" when the agent never
touched the saved SQL, a stack running an archived skill, a shared skill carrying its author's drafting notes. v7.6
closes those gaps. No new table, column or file; nothing runs when the product is not in use; the SQL guard is
untouched and now also reads every recipe before it is saved.

**Assumed answers to the open questions.** (1) Triggers are the owner's: another person reaches a shared skill by
`/slug`, by its name or from the library, never by a phrase. (2) A skill carries a quality bar only when its author
sets one; a saved skill no longer raises Thinking on its own. (3) Drafting is robust whether or not the critique layer
is on: a recipe comes only from the answer it is learned from (the links), never from the conversation at large.
(4) Admins may share, un-share and archive anyone's skill; the action lands on the skill's record as a version note
the owner sees ("scope team -> standard by admin (user 3)").

**Matching safety** (`skills/invoke.py`, `claude_runner._apply_skill`)
- A slash runs a skill at once only when it matches the slug exactly; a unique prefix of 3+ characters, a phrase, or
  one of the owner's triggers is a *guess* -- the run stops before spending anything and asks: *run skill X (A) or run
  it as a plain question (B)*. The answer runs the skill with the detected inputs, or the question with no skill.
- `/dq-pak` (no such slug) is said on the status line ("No skill /dq-pak on this database; it runs as a plain
  question") instead of silently becoming a question. Archived skills and private skills of another database never
  run, explicitly or by match. Candidates come own -> standard -> team, so a slug the person owns wins over a
  teammate's. `SkillInvocation.none` runs a message with no skill at all.

**Templatization fidelity** (`skills/params.py`, `skills/author.py`, `skills/model.py`)
- Months, dates, tables and names keep the run's value as an *example*; only numbers and windows keep it as the
  default. A skill learned from "September 2026" asks for the month (or resolves a default like "last month" at run
  time) instead of reporting September forever. Relative defaults stay symbolic.
- Inputs are detected per turn and templatized with the values *that* turn used; a value set in an earlier turn
  carries forward ("and the same for October" templatizes October, not September). Qualified table names are
  templatized whole (`EDW_DW.FACT_SALES` -> `{{table}}`, never `EDW_DW.{{table}}`), string literals untouched.
- `model.lint` gives plain warnings a save does not need: an input no step uses, a required input with no default
  or example, a recipe still holding a date literal, a data step with no recipe. `model.guard_recipes` substitutes
  the examples into every recipe and runs the target's SQL guard over it; a recipe the guard would refuse cannot be
  saved (POST/PUT `/api/skills`), and the sheet shows both lists after any refinement (`/api/skills/draft/refine`
  with env/db). An input a step still references cannot be removed ("month is still used by step 1").
- Drafting hygiene: no conversation-wide SQL fallback (a turn with no linked SQL carries no recipe and the draft says
  so); user-scope decisions ("always xlsx") stay out of drafts (the scope picker still lists them); an answer that
  was itself a skill run never seeds a "save as skill" proposal; recurrence is period-blind (September and October
  of the same question count together) and does not repeat a proposal already pending; the "run it once first" of a
  described skill runs the steps as a plain numbered question.

**The recipe fidelity loop** (`skills/learn.py`)
- After a skill run the saved recipes are compared with the SELECTs that ran, by *shape* (literals and numbers
  replaced, whitespace and case normalised): *ran as saved*, *rewritten* (a query on the same tables ran instead) or
  *not run*. The status line says it ("ran 1 of 3 saved recipes as saved, 1 rewritten, 1 not run"), the answer
  carries it, and the run row keeps it in its params JSON (`_recipes`). While the run goes, "Skill step n of m:
  title (saved recipe)" appears when a recipe's shape runs.
- A rewritten recipe on an A/B-graded run becomes a proposal: replace the saved SQL with what actually ran,
  templatized back with the run's inputs -- refused when the replacement would drop an input the saved recipe used.
  Accepting it writes a new version ("step 2: recipe 1 replaced by the query a graded run used").
- Honest run records: inside a stack an item's row carries NULL cost and time (the stack's row has them) instead of
  claiming the whole run for each skill; the estimate uses standalone runs only; an interrupted run is recorded with
  `_stopped`. The compiled inputs become the critique's constraints (month -> dates mentioned, top_n, table), so the
  SQL critic checks the period the skill ran *for*.

**Sharing, stacks, history** (`skills/store.py`, `skills/stacks.py`)
- Another person sees the *shared view* of a skill: drafting notes and the raw question in the description are
  stripped; steps, recipes, inputs and decisions are the skill. `GET /api/skills/{id}/share-preview` shows the owner
  what others will see, what stays theirs, and what is worth a look (a decision that reads like a personal habit, an
  input with no example) before *Share with team* / *Make standard*. A shared skill's run history shows the viewer
  their own runs.
- Stacks: an archived item is refused with a sentence; a private item of another database is refused; what the
  person typed for this run wins over an item's saved values (those are its defaults); a pruned pin falls back to
  the current version and says so; input problems are surfaced on the status line, not dropped.
- Bounded history: a skill keeps its newest 30 versions plus version 1 and every restore / fork point; a proposal
  nobody answered in 60 days is dismissed when the person's proposals are listed. Both run when the product is used.
- `GET /api/skills/{id}/versions/{v}`: a past version with its differences to the current one; the Versions list
  opens it (restore from there). `POST /api/skills/{id}/preview`: the compiled plan for given inputs -- steps as the
  agent will read them, each recipe filled in, what is missing, stale tables, budget and estimate -- *Preview* in the
  run dialog; nothing runs.

**What the person sees.** The run dialog's *Preview*; the sheet's quality bar with *None* as the default and its
notes / guard problems box; the input row's placeholder showing the example; the share preview; the version viewer;
the fidelity line under a skill answer; the "replace the saved recipe?" proposal; the status lines for a mistyped
slash, a guessed skill, step progress and recipe fidelity.

Tests: `tests/test_v76_skills.py` (14) plus updated expectations in the v7.3 / v7.3.1 tests (examples, not
defaults; a referenced input cannot be removed; an admin's scope change is a version row).

### v7.6.1: the New skill / New stack dialogs (`static/skills.js`, `static/styles.css`)

- **New stack did nothing.** The button passed its click event to `newStack(existing)`, which read it as an existing
  stack and crashed on `event.definition.items` before the dialog opened. The handlers now call `newSkill()` /
  `newStack(null)` explicitly, and `newStack` ignores anything that is not a stack.
- **Both dialogs now speak the sheet's language**: grouped sections (NAME with the live /slug, WHAT IT DOES, THEN; for
  a stack NAME, SKILLS IN THE ORDER THEY RUN with a count, HOW OUTPUTS FEED INPUTS), the same name / description
  controls as the Save as Skill sheet, a styled select for picking skills and conditions, numbered rows with each
  skill's steps and inputs, move / remove controls, and inline validation (the field is flagged and the error sits
  under the title instead of a toast; it clears as you type). The modal gained a subtitle, a busy state while a
  request runs, Cmd/Ctrl+Enter for the primary action and Escape to close, and focus returns to where it was.
- Plain inputs, textareas and selects inside any skills modal (the Run dialog included) now use the app's control
  styling instead of browser defaults.

## v7.7: Stacks page, runs in their own chat, questions you can reuse (`static/`, `app/skills/store.py`, `app/claude_runner.py`)

**A run starts a new chat, on the selected database.** *Run* from a skill or stack page, a card, or the `/` picker
always opens a new chat on the environment and database selected in the sidebar (no more appending a run to
whatever chat was open), titled after the skill and its inputs ("DQ pack · month 2026-08"). Edge cases covered: a
private skill of another database is not silently run elsewhere -- the run dialog says so and offers *Switch to
UAT · EDW and Run* or *Copy to DEV · EDW* (a fork onto the selected database); a shared skill run on another
database says it was saved elsewhere and that its tables are checked against this catalog; an archived skill does
not run; a missing required input is flagged in the dialog; pending Thinking/Memory choices carry into the new chat;
an upload in progress blocks the run; a question still streaming in the current chat asks first ("Start a New
Chat?") and is then *detached* -- the stream stops in the browser, the run goes on on the server and reopening that
chat picks it up again. Switching chats while one streams now detaches the same way instead of leaving the composer
locked on a run you can no longer see. Typing a `/` line inside an existing chat still keeps that chat.

**Stacks have their own page.** Sidebar: Skills · Stacks. Each page lists only its kind, grouped *Mine / Shared with
the team / Standard*, with a filter and one primary action (*New Skill* / *New Stack*); a stack's card names the
skills it runs in order (the list API now carries their names, slugs and status). Detail pages are hash routes
(`#/skills/12`, `#/stacks/5`), so Back, reload and links work; a stack opened under `#/skills` is sent to its page.
Empty states say what to do next, with a button (*New Stack*, or *Go to Skills* when there is nothing to stack yet).

**The pages follow the app's design standard** (project note *apple-design-philosophy*): title-case verbs on
buttons (*New Skill*, *Share with Team*, *Make Private*, *Make a Copy*, *Edit Stack*, *Draft It*, *Create Stack*);
one prominent action per view (card *Run* buttons are quiet; *Run* is primary on a detail page); section headings
in the same style as the Admin console; the Inputs table shows Name / Type / Default / Example / Required; the Runs
table moved to the main column (it was clipped in the side column) and shows recipe fidelity, "in stack" for item
rows and an *Open Chat* button; decisions and About are definition lists; the "where it runs" line under the title;
archive asks first and says what it affects; focus-visible rings on cards; the sprite gained the four icons the
v7.6 sheet referenced but did not have (alert-triangle, shield-alert, corner-down-left, pencil). The run dialog is
grouped like the sheet (*Where it runs / Inputs / Before you run*) and month inputs accept "last month".

**Questions can be reused.** Hover a question of yours in any chat: *Copy* (clipboard, with a fallback when the
Clipboard API is unavailable) and *Ask again* (puts it back in the composer to edit; the `/` picker sees it). In an
empty composer `↑` recalls the chat's previous questions one by one and `↓` goes forward to the draft you were
typing; typing anything leaves the history. The help page documents both.

Tests: `tests/test_v76_skills.py` (+1: stack item names in lists; skill-run chat titles), stubs updated in the
clarify / request / runner tests; Playwright smokes for the pages, the run dialog, the new-chat flow and the
question actions.

## v7.8: continuity across pages, and quiet defaults (`static/app.js`, `app/modes.py`, `settings.yaml`)

**A running question survives every page switch.** The run always lived on the server (v7.0's detached runs); what
broke was the browser's bookkeeping around it. Fixed, each one reproduced first with a slow live stream and a
Playwright walk through the pages:
- *Scroll position.* A hidden page's scroll container forgets where it was; coming back from Admin / Help / Reports /
  Skills landed at the top of the chat. The chat now remembers its position and comes back to it -- or to the end
  when it was at the end or an answer is streaming.
- *Charts drawn while the chat was hidden* had no size (a chart library cannot measure a hidden box) and came back
  blank or tiny; they are resized the moment the chat shows again.
- *The sidebar picker.* Browsing another database's skills changed the open chat's target on the way back (the next
  question would have run there). The chat keeps its own picker value; Skills / Stacks follow the picker while you
  are on them, and changing it there reloads the list (it did not before).
- *Re-opening the streaming chat* (its sidebar row, a run row on a skill page, the boot auto-open) tore down the live
  answer and left the composer locked until the run ended -- the answer only appeared after a reload. It now just
  shows the chat.
- *Switching to another chat and back*: the stream detaches (that chat's composer is free at once) and re-attaches
  on return with the run's real elapsed time, replaying what it missed; its question is shown even when the history
  does not hold it yet (another tab or device started it). A run that finished between the status check and the
  attach is no longer shown as a 404 error; a run that died (server restart) leaves one plain note under the question.
- *The sidebar dot* for a running chat appears the moment a run starts and goes when it ends -- also for a run you
  walked away from (a light poll, only while such a run exists).

**Thinking and Memory are off by default.** The office defaults are `thinking_default: "off"` and
`memory_default: "off"` (quoted: a bare `off` is YAML for false, which the loader now also reads as off). A chat
starts unchecked and unremembered unless the person raises a mode for the question, the chat, or as their own
default (three picks in two chats still learn a default; *Use Office Defaults* clears it). A skill's quality bar
still raises Thinking to Check for its run; the admin ceiling still applies. Help and the run-options panel say
*Off (the office default)*.

Tests: `tests/test_modes_v74.py` (+1: the off defaults, YAML false; the engine tests pin the old defaults
explicitly), a Playwright walk (pages, chats, swept and died runs, the dot).

## v7.9: clarifying questions that always reach the agent (`app/clarify.py`, `app/mcp_server.py`, `app/claude_runner.py`, `app/main.py`, `static/app.js`, `static/present.js`)

The agent asks (ask_user), the panel shows the choices, the person picks and presses Send. Three ways that could
fail, each reproduced and fixed:

- **The panel named a set that did not exist.** The runner computed the set id from the raw ask_user call; the MCP
  server computed it from the questions it actually posted -- after the memory engine dropped a question already
  decided, and after the cap. Different id -> *Send* answered `404 Those questions are no longer open`. Now the set
  file the MCP server writes is the single source: the runner polls for it (0.4 s) after it sees the call and emits
  the panel from it (its id, its questions, its deadline); the provisional id is only a fallback when no file appears.
- **Answers sent after the tool stopped waiting were lost.** The tool waits `clarify_wait_sec` (120 s) and then
  wraps up the turn; the browser decided by its own clock whether the run was "still waiting", and when it guessed
  wrong the answers went into a file nobody read. Now the set file carries `wait_until` and `deferred` (written by
  the tool), the answers endpoint says what will happen (`picked_up` / `run_running`), and the browser acts on that:
  picked up -> "answers received -- continuing"; the run has moved on -> the answers are *saved* and sent as the next
  message the moment the run ends (or at once when it is over). The server has the last word: an answered set that
  no message carried yet (`delivered`) rides along with the next message of that chat, so nothing is asked twice
  even if the browser was closed.
- **A replayed or re-opened chat showed a wrong countdown and dropped what was picked.** The countdown now uses the
  server's deadline; picks and notes survive the set being shown again (a chat re-opened while the tool waits, a
  replayed stream).

Also: the carousel no longer piles listeners up set after set (one fresh body per set), arrow keys on a radio move
between options as they should, a single-choice pick advances on a click only; typing a note keeps the picked
option (the agent reads "B. time_key -- other: …"); Send shows "Sending…" and cannot be pressed twice; a 404 gets a
plain sentence and the buttons back.

Tests: `tests/test_clarify.py` (+3: wait flags and pick-up rules; the runner uses the posted set file; the answers
endpoint's verdicts), a Playwright walk through the five flows (waiting tool, moved-on run, finished run, missing
set, replay).

## Tests

```bash
.venv/bin/python -m pytest -q tests/        # guard, config, vault, runner parser, API smoke; no DB needed
```
