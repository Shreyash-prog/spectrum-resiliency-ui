"""
Playbooks: method text the intake stage attaches to a question when the task calls for it. They encode HOW to
do a class of work (impact analysis, SQL review, QA SQL, choosing visuals, shaping output, reading documents),
never business vocabulary: everything about the business must come from the attached documents, the data
dictionary and the data itself. Keep each one short; two or three are attached per question.
"""
from __future__ import annotations

from typing import Dict, List

PLAYBOOKS: Dict[str, str] = {}

PLAYBOOKS["documents"] = """## Working with the attached documents
1. Start with document_outline(doc_id) for each document: it lists parts (sheets, sections, tables, SQL scripts,
   images) with sizes, the tables each SQL touches, change/CR ids and versions found. Decide what to read from that.
2. Read selectively: read_part for a section or a SQL sheet (page with offset), load_table_part to turn a sheet or
   Word table into a dataset you can query with analyze (filter rows, join sheets, count), view_image for diagrams.
   Do not read a 50,000-character SQL script top to bottom unless the question is about its logic; document_sql
   lists its statements and the tables they read/write first.
3. Treat documents as evidence: cite them as (file, part/sheet, row or section) in the answer. When a document
   and the database disagree, say so and show both.
4. Several documents usually describe one thing (DDL, data dictionary, mapping workbook, blueprint, diagram of the
   same table). Identify the subject object(s) first, then use each document for what it is best at: DDL for
   structure and keys, dictionary for definitions, mapping for sources and rules, blueprint for scope and
   requirements, version-control sheets for what changed and when.
5. Images (diagrams, screenshots) are viewed with view_image; describe what you read from them and mark it as read
   from a picture.
"""

PLAYBOOKS["change_impact"] = """## Change (CR) impact analysis
Goal: say precisely what a change does to the data, to upstream dependencies and to downstream consumers, with
evidence, so a reviewer can decide and a tester can test.
1. Identify the change set: version-control / revision-history parts, change ids (CR, CHGID, defect), dates,
   the columns and logic they touch. Build a table: change id | what changed (structure / logic / filter /
   source) | columns affected | stage affected (which SQL script) | reload needed? | evidence (doc, part).
2. Upstream: from document_sql + sql_lineage on the staging/insert scripts, list the source objects per stage and
   the join keys; check_objects tells you which of them exist in THIS database and whether you may query them.
   Mark objects that are not visible here (other database, other environment) instead of guessing.
3. Downstream: who reads the target? Use the documents (file names, S3 exports, consumers, "load to s3" rules),
   search_schema / related_tables for tables sharing the target's key columns, and search_past_queries for how
   people query it. State consumers you can prove and the ones that are only likely.
4. Classify each impact: Structural (new/removed columns, PK or grain change) -> contracts, file layouts, loads
   that select *, history reloads; Semantic (same column, different values) -> trends break at the change date,
   KPIs shift; Volume (new filters/inclusions) -> row counts; Performance (new joins/sources); Operational
   (job control, partitions, SLA).
5. Where the data is reachable, measure instead of asserting: counts by snapshot/time_key around the change date,
   distribution of the changed columns, nulls, out-of-domain values (read-only SELECTs).
6. Deliver: a short verdict, the impact matrix, a Mermaid flow (sources -> stages -> target -> consumers) via
   render_diagram, risks and open questions, and the exact evidence. If asked for a document, use the report tools.
"""

PLAYBOOKS["sql_review"] = """## Reviewing mapping / ETL SQL for business sense
1. For each target column in question: put side by side the business definition (dictionary / DDL comment), the
   mapping rule text, and the SQL that implements it (find it in the script with read_part + offset or search).
2. Check: does the SQL do what the definition says (grain, filters, defaults, NULL handling, date semantics,
   inclusive/exclusive boundaries, case-sensitivity of codes, units)? Are defaults (-1, 0, 1900-01-01, 'UNKNOWN')
   consistent across stages? Can joins multiply rows (missing rank/priority filter, missing effective-date
   bounds)? Are codes hard-coded where a flag table exists? Does the composite key really make a row unique?
3. Use sql_lineage for joins and filters and validate_sql for whether referenced objects/columns exist here;
   where the objects are queryable, run small read-only probes (distinct values of a code column, count of rows
   failing a rule) to confirm or refute a concern. Never run the script itself (it writes); only SELECTs.
4. Report findings as a table: severity (blocker / major / minor / note) | column or rule | what the SQL does |
   what the definition says | evidence | recommendation. Say explicitly what you could not verify and why.
"""

PLAYBOOKS["qa_sql"] = """## Writing QA / validation SQL for a change
Every check is a SELECT that returns exceptions (0 rows or 0 count = pass), parameterised by a date window, with
a one-line purpose comment. Families to cover, each tied to a requirement, rule or CR you can cite:
  a. Structure: expected columns, data types and nullability vs the DDL (ALL_TAB_COLUMNS), PK/unique columns.
  b. Keys: duplicates on the declared key; NOT NULL on mandatory columns; referential checks against the
     dimension/lookup tables named in the mapping (keys exist, effective-date validity, rank/priority = 1).
  c. Domain and range: indicators in (0,1); counts >= 0; codes within the documented set; default dates
     (1900-01-01) only where the rule allows; no 1901-01-01 or NULL where the CR says so.
  d. Business rules per change: one check per CR line (e.g. a count column excludes a device class, a filter
     removes a product type, a sub-type has no spaces, a new column is populated for the rows that should have it).
  e. Reconciliation: target counts vs source counts for the same window and filters; stage-to-final (final =
     stages minus already-loaded); before/after comparison across a reload (same keys, changed columns).
  f. Operational: partition/time_key coverage per snapshot, rolling window honoured, no gaps in snapshots,
     load timings if a log exists.
Reuse audit SQL found in the documents (version notes often contain it) and extend it. Run validate_sql on each
check: if it executes here, say "validated in <ENV>" with the result; if objects are not visible, say so.
Deliver as a documented .sql file (create_file kind sql with {"queries": [...]}) plus a summary table of checks
(id, family, what it proves, expected result, status). No DML, no DDL, ever.
"""

PLAYBOOKS["etl_build"] = """## Building the load (SQL + Informatica) from the mapping documents
The documents are the specification; the engine has already assembled the plan. Work in this order:
  1. etl_plan: read the steps (dependency order), the final table(s), the external sources, the rules that name each
     object. Do not re-derive this by reading sheets one by one.
  2. etl_step(n) for every step, in order: it returns the full SQL as written in the documents plus a read-only
     validation of each SELECT body in this database (which referenced objects exist here, whether the SELECT runs).
     Report what validated and what could not be seen from this account; never "fix" SQL silently -- propose the
     change and say why.
  3. Deliverables (no intermediate files):
     - the ordered SQL package: create_file(kind="sql", content={"queries": [{"title": "step n - object - action",
       "sql": ...}, ...]}) with the DDL first, then stage loads, then the final load; job-control markers kept as
       comments with the parameter they map to;
     - the Informatica design: informatica_spec(step=0, save_as="<project>_informatica_design") and, when asked for
       detail or when the request is about one object, informatica_spec(step=n, save_as=...) per load step;
     - the lineage diagram in the chat: render_diagram with the plan's mermaid (trim the external list if huge).
  4. In the answer: the load order as a short numbered list (object, what creates/loads it, depends on), the final
     table and its key, what was validated here, the open points (partitioning, schema differences, SELECT *,
     missing objects), and the file names. Informatica only (PowerCenter terms with the IDMC equivalent); no other
     ETL tools.
Guardrail: everything is text for the developer to deploy. This tool never creates, loads, alters or drops anything.
"""

PLAYBOOKS["visual_choice"] = """## Choosing and styling visuals
When the user says what they want (type, colours, order, count, style), do exactly that: chart type as named; colours via
"colors" (hex list) or "palette" ("shades of purple" -> palette "purple" gives light-to-dark shades; "blue",
"green", "orange", "teal", "grey", "spectrum"); top-N as asked; the requested file formats and nothing else.
Style words map to the chart spec's "style" list and are applied by the renderer: dark, minimal, pastel, vivid,
monochrome, no_gridlines, no_legend, labels (data labels on), smooth (curved lines), gradient, percent (values shown
as % of total), large_fonts (slide-ready), sorted, horizontal, thin_lines, thick_lines, no_markers, corporate
(brand blue first), colorblind (CVD-safe palette), transparent, square, wide. Restate the style you applied in one line.
When the user is open ("visualize this", "show me"), decide from the data shape and say in one line why:
  time series -> line (area for volume), several series -> multi-line or stacked bar when parts matter;
  categories: <= 12 -> bar (horizontal when labels are long), parts of a whole -> stacked bar / treemap,
  few shares -> doughnut; two numeric measures -> scatter; distribution -> histogram / boxplot;
  two dimensions x measure -> heatmap; flows between states -> sankey; one KPI vs target -> gauge;
  hierarchy -> treemap / sunburst; stages with drop-off -> funnel.
Use visual_plan(request, dataset) for the route (native / D3 template / custom script) and the encoding, then
build_visual; recommend_visuals(dataset) for a purely data-driven proposal. Prefer 1-3 charts that each answer one
question over a dashboard of six. Title = the question answered; caption = what to notice. One series needs no
legend; never a dual axis (split into two charts). Datasets of more than 2,000 rows are aggregated first.
"""

PLAYBOOKS["output_shaping"] = """## Shaping the output to the request
- A direct question -> a direct answer first (number, name, yes/no), then the method; no file unless asked.
- "Show / visualize" -> charts in the chat; add a short reading of what they show.
- "Export / file / spreadsheet / PDF / markdown" -> exactly those files, via create_file; data from datasets, never
  retyped. Excel for data people will filter; PDF/HTML for reading; Markdown for wikis; SQL for scripts.
- "Report / document / write-up / assessment / review / memo / runbook / spec" -> the Document Studio
  (document_questions -> propose_document -> plan_document -> write every section -> build_document) in the
  formats asked (default from the kind of document when none is named); create_file stays for a single quick
  file without sections.
- Specific constraints in the request (sort order, top-N, units, colours, date window, excluded items) are
  requirements: honour them and restate them briefly so the user can see they were applied.
- Open requests: choose, do it, and say what you chose and why in one sentence; offer the main alternative.
- Never produce intermediate files; never paste large tables into the answer (the UI shows query rows).
"""

PLAYBOOKS["profiling"] = """## Metadata exploration, trends and anomalies (data quality)
1. profile_table(table) does the exploration in one call: structure/partitioning, rows per period, per-column
   null/zero/sentinel/distinct/mean per period, category mix, then statistics on every series with the method tier
   chosen from the amount of data (ratio rules for a handful of points; robust z + IQR; seasonal-naive residuals,
   EWMA, CUSUM, change points, Theil-Sen/Mann-Kendall; PSI for categories; Wilson intervals for rates; Isolation
   Forest as an extra voter). Pass time_column/window/grain when the user names them; group_column for a
   cross-section (e.g. by region or a list-partition key); columns to focus.
2. A finding is a statistical lead, not a verdict. For each one that matters (critical/high, and anything in the
   latest period), decide between: expected business event (weekend/holiday/month-end/known release; the calendar
   notes and the documents help), load/pipeline problem (partial or late load, failed lookup -> nulls or -1 keys,
   default substitution -> zeros, duplicate run -> spikes), source change (new codes, scale change), or noise.
   Run the drilldown_sql (and your own SELECTs) to confirm: which rows, which source, since when. Use
   detect_anomalies on any series you derive yourself; compare_distributions for before/after mixes.
3. If the explanation depends on something only the user knows (was there a release on that date? is this feed
   expected to stop on weekends?), ask with ask_user -- a few questions at once, each with the likely answer marked.
4. Deliver: the volume chart (expected band + marks), the null-% heatmap, the category chart when relevant, and a
   findings table: id, severity, where (column/period), what (numbers), evidence (methods), likely cause, status
   (confirmed defect / expected / needs owner input), next check. State the assumptions the statistics made (tier,
   seasonality, window) in one line. Offer the health dataset as Excel only if the user wants the detail.
Guardrail: all of this is SELECT-only; profile_table runs its queries through the same guard.
"""

PLAYBOOKS["restyle"] = """## Changing the look of something already produced
1. Identify the target: list_charts (specs of every chart drawn, newest first, plus report charts), list_files
   (generated files and uploaded images), get_report (sections and block ids). If two things could be meant,
   pick the most recent of the right kind and say which one you changed; ask only when the choice changes the result.
2. Specific request ("legend bold", "landscape", "our blue", "title 16pt", "dashed target line", "logo top-left"):
   change exactly that. Charts: copy the spec, add legend / title_style / x_axis / y_axis / font / series_style /
   image / options / style words / colors, render_chart again (or create_image for a file). Documents: create_file
   again with the same content and a theme carrying the change; reports: set_report_theme / restyle_block then
   build_report in the same formats as before; documents planned with plan_document: update_document(ops:
   set_theme / brand {sources, use} / rename_section / move_section / write_section / apply_structure ...) then
   build_document. Dashboards: dashboard_feedback(id, the user's words) first (it maps and applies what it can),
   update_dashboard(ops) for the rest, then build_dashboard -- a new version, never a new plan. Visuals from build_visual: update_visual(ops: restyle /
   set_theme / brand / set_options / set_type) -- it re-renders. Images: image_transform
   (recolor / tint / remove_background / trim / resize), then place the new file:<id>.
3. Generic request ("more professional", "cleaner", "match the report", "presentation ready"): choose 2-4 concrete
   changes that serve it (one palette across visuals, bold legend and axis titles, no gridlines, larger fonts,
   consistent number formats, logo + brand line, captions), apply them, and list them in the answer so the user
   can accept or adjust.
4. Keep everything else identical: same data, same title, same type unless asked. Do not re-query unless the data
   itself must change. One re-render; then a one-line "what changed" note.
5. When a spec key cannot express the request, use "options" (raw ECharts overlay) or type "custom"; when even
   that cannot, render_html_visual with your own D3/ECharts script -- and keep the same data.
"""

PLAYBOOKS["intent_translation"] = """## Translating a generic request into deliverables
The user did not use the tool's keywords; the brief's "Request understanding" is the intake's reading of what they
intend. Work from it like this:
1. First line of the answer: "Reading this as <intent>: delivering <the action items in one phrase>." Then do it.
   The user corrects a wrong reading in one message; an answer to the wrong question costs them a whole run.
2. Deliver the action items in order; each has a check -- do the check before you report the item. Keep the
   output in proportion to the ask: a generic "have a look" gets the findings and one or two visuals, not a
   30-page report; "something for my manager" gets a document, not a chat dump.
3. Objects described in business words: search_schema / related_tables / search_past_queries with the terms the
   brief lists; prefer tables with the words in their name or comments, then the ones with the most rows; name
   the choice and the runners-up in one line. Ask once (ask_user) only when two candidates fit equally and the
   answer would differ.
4. Missing specifics (window, grain, format, audience) are assumptions, not questions: take the brief's default,
   state it under 'Assumptions', and make the output easy to re-run with a different choice.
5. Ambiguous intent (the brief lists a question): ask once with the recommended option marked; if NO QUESTIONS or
   no answer, take the recommended reading and say so.
6. Finish with 'What else I can do from here': at most three one-line next steps that follow from the deliverables
   (e.g. "QA SQL for this change", "the same for PROD", "a PDF of this").
"""

PLAYBOOKS["lineage"] = """## Lineage (where data comes from, what depends on it)
1. Start from the object: describe_table, then sql_lineage on views and on any SQL in attached documents; related_tables
   for keys; search_schema for names that look like staging / source copies (STG_, SRC_, _RAW, _HIST).
2. Walk upstream one level at a time; stop at objects not visible from this database and say so (they live in
   another database/environment; name the likely one from the naming convention without asserting it).
3. Deliver a render_diagram (flowchart LR) with sources -> transformations -> target -> consumers, and a table with
   one row per edge (from, to, how: join/aggregate/filter/copy, evidence: view text / document part / FK).
4. Every edge has evidence; name-based guesses are labelled "by name only".
5. When etl_lineage is available (ETL repository lineage): call it for the table (upstream, downstream or both), pass the hops you traced yourself in extra_edges with origin 'SQL/catalog lineage', use the person's own mappings and saved notes it merges in, say for every edge where it came from, list its discrepancies, and draw the one diagram from its `mermaid`.
"""

PLAYBOOKS["sql_write"] = """## Writing SQL for the user
1. Exact names first: describe_table for every table involved (never guess columns), related_tables for join keys,
   sample_values for codes used in filters.
2. Write the query the way the user will run it (Oracle syntax, schema-qualified, FETCH FIRST for samples), then
   validate_sql and run_query it with a small limit to prove it runs; show a sample and the row count.
3. State the grain of the result and any join that could fan out; offer the obvious variants in one line
   (by month, with the extra column) rather than producing them unasked.
4. The SQL goes in a code block in the answer; a .sql file only when asked. The guard allows SELECT only, so DML the
   user asks for is written but not executed, and the answer says so.
"""

PLAYBOOKS["dashboard"] = """## Building a dashboard (autonomous dashboard generator, v5.9)
Two engines talk through one contract: the vision/planning engine (what the data offers, what the user wants, the
design questions) and the frontend engine (the page). You drive them in this order, every time:
1. DATA FIRST. Find the tables, extract one dataset per subject at the grain the panels need (daily/weekly/monthly
   plus 1-3 low-cardinality dimensions, 1-4 numeric measures, a time column). Keep datasets under ~50k rows
   (aggregate with analyze). No dataset -> no dashboard.
2. QUESTIONS, ALWAYS. dashboard_questions(request) returns the vision (gaps included) and the MCQs; call ask_user
   ONCE with them (max_questions=5). If the user answers, use the answers; if the wait elapses, finish the turn with
   the questions pending (the answers come next message); if NO QUESTIONS, take the recommended options and list them.
   When the request only implies a dashboard (no keyword), the brief carries a one-question confirmation: ask it
   first; on "charts" or "report" follow that path instead.
3. PLAN. propose_dashboard(request, answers) -> read the draft critically: every panel answers a question the user
   cares about, titles say what to notice, the first panel is the most important, filters are the dimensions people
   slice by, KPIs are the 2-4 numbers that matter with a sensible comparison. Adjust, then plan_dashboard(spec).
4. HANDOFF. plan_dashboard/update_dashboard return the communicator's check: errors (missing dataset/column, nothing
   resolvable) must be fixed with update_dashboard before building; warnings (capped rows, counted instead of summed)
   are reported to the user as notes.
5. BUILD ONCE. build_dashboard(dashboard_id). The page is shown in the answer; describe in 2-4 lines what it shows
   and what to click, list assumptions, invite changes.
6. FEEDBACK ROUNDS TO PERFECTION. Every later message about the dashboard is a new version, never a new plan and
   never the design questions again. FIRST pass the user's words to dashboard_feedback(dashboard_id, text): the
   planner maps them to ops ("make it dark", "drop the pie", "swap the second chart for a heatmap by month", "add a
   target line at 500 on the activations chart", "show the previous period", "drill from region into channel",
   "two per row", "bigger numbers", "top 10", "format as currency", "add a filter for channel", "default region to
   SOUTH", "last 90 days weekly", "presentation ready", "tidy it up", "add highlights", "rename chart 2 to ...",
   "undo", "go back to version 2") and applies them; what it reports as NOT mapped you compose with
   update_dashboard ops (the description lists them all) or ask ONE question when the target is ambiguous. Then
   build_dashboard; say what changed (the diff is returned) and the version number.
7. RENDERERS, EXTENDED. The page can carry: reference lines / bands / point marks on any chart (annotate), a dashed
   previous-period overlay on time panels (set_compare; the previous window of the same length when a window is
   set), click-through hierarchies with a breadcrumb (set_drill), per-panel number formats and decimals
   (set_format), KPI thresholds with alert / watch / on-track flags (set_kpi_thresholds) and targets
   (set_kpi_target), prefix/suffix on KPIs, a computed Highlights panel (add_highlights: findings quoted from the
   numbers on the page), section dividers (add_text divider), tables with heat-shaded columns, totals row and red
   negatives (update_panel heat/totals/color_by_sign), panel numbers, KPI columns, a time window that really
   filters the data (set_window: last N days/weeks/months, year to date, current/previous month) with partial-bucket
   notes, themes beyond presets (background, panel colour, text/heading colours, font scale, heading font, KPI
   style cards|plain|accent|bars, title mark, favicon, faded background image, header/footer text, custom CSS --
   sanitised), polish presets (apply_preset executive|presentation|print|ops|minimal|mobile), tidy, and an Excel
   export of the data behind every panel (build_dashboard formats="html,xlsx"). The filter / cross-filter / drill
   state lives in the page URL, so a filtered view can be shared by its link.
8. BRAND FROM IMAGES. "use the colours of this image/logo" -> dashboard_brand(id, sources="doc:N[,doc:M]", use="palette")
   (accent + chart palette are derived from the image colours; greys/white are ignored; say which colours were taken);
   "put this logo in the header and footer" -> use="header,footer" with positions; a watermark is use="watermark".
   At planning time the same goes into propose_dashboard(overrides={"brand": {"palette_from": [...], "header_image": {...}}}).
9. STATIC <-> INTERACTIVE. The user can decide at the questions step and change their mind any time:
   update_dashboard([{"op": "set_mode", "mode": "static"}]) (filters are kept and come back when switched to interactive);
   a static build also ships a PNG snapshot when the server has Chromium.
10. PAGES. "split into pages / tabs" -> update_dashboard([{"op": "split_pages", "by": "dataset"|"type"|"count:4"}]) or
   explicit pages [{"title", "panels": [...]}]; "one page" / "compress" -> {"op": "merge_pages"}; move_to_page / add_page /
   rename_page / remove_page for fine control. Pages are tabs in the same HTML file; filters stay global; printing
   prints every page. Name the pages after their subject, keep KPIs on the first page unless kpis_per_page.
11. QA AND HONESTY. build_dashboard returns QA (every panel drew, no script errors -- when Chromium exists; static
   checks otherwise: empty panels, null KPIs, duplicate panels, crowded series, low-contrast accent), notes, and
   what_changed. Describe the dashboard from those, relay the notes, never claim a feature the QA did not confirm.
Design rules the frontend engine expects you to respect: 2-6 KPIs; 3-8 panels; one hero (w=12 or 8) first; related
panels share a dimension so cross-filter works; time panels use the time column with grain auto; pie/doughnut only
for <= 6 categories; tables last; consistent palette (theme) rather than per-panel colours.
"""

PLAYBOOKS["document"] = """## Producing documents (Document Studio: planning engine -> communicator -> frontend engine)
Every document the user asks for -- report, brief, memo, runbook, specification, data dictionary, release notes,
test plan, README, proposal, post-mortem -- goes through the same three engines, in this order:
1. DATA FIRST. Extract / analyze what the document reports on (tables and charts come from datasets; numbers are
   never retyped). Read the attachments that matter (a sample document to follow, images for the brand).
2. QUESTIONS, ONCE. document_questions(request[, sample_doc]) returns the vision (kind, audience, tone, depth,
   formats, the structure to follow, brand asks, gaps) and the MCQs (kind, structure, depth, look & brand, formats;
   what the request settles is skipped). ask_user ONCE with them (max_questions=5); NO QUESTIONS -> recommended
   options, listed under Assumptions. "Follow the structure of the attached ..." -> document_structure_from(doc_id)
   gives the headings; they become the sections (same order, same wording) and the plan says structure.source=doc:N.
3. PLAN. propose_document(request, answers) -> a draft with a BRIEF per section (what it must say). Read it
   critically, adjust, plan_document(spec). The theme carries the brand: palette_from (colours taken from the
   image), logo, watermark ({"text": "DRAFT"} or {"source": "doc:N"}), cover_image, header_image / footer_image
   (position left|right|center), heading_image (a mark before each level-1 heading), number_headings, paper, fonts.
4. WRITE EVERY SECTION against its brief, IN ONE write_section CALL (first section in `markdown`, every other
   section, table, chart and diagram in `more`): each extra call re-reads the whole conversation. write_section
   (finding, number, comparison, meaning -- like an analyst, not a list of facts), add_kpis for headline numbers, add_table / add_chart for the evidence (always captioned),
   add_diagram / add_code / add_image where they help. Depth: short = essentials only; standard = every section
   written out with a chart or table where it helps; long = everything found, detail tables, appendix.
5. HANDOFF + BUILD ONCE. build_document(report_id[, formats]) runs the communicator: empty sections, briefs without
   text, missing datasets, invalid charts, unresolved images, brand assets that failed, structure drift from the
   template, and the capability matrix (what each format cannot show: Markdown has no watermark / page furniture,
   Excel carries tables and charts only). Errors -> fix (write_section / update_document) and build again; warnings
   and the capability notes -> tell the user. The result lists what is inside each file (pages, headings, tables,
   pictures, header/footer/watermark present): describe the document from that, not from the plan.
6. FEEDBACK ROUNDS to perfection. Every later request about the document is update_document(ops) + build_document,
   a new version (old ones kept; revert {version} goes back): rename / move / add / remove sections, rewrite a
   section (write_section replace), move or update blocks, apply_structure to a template, brand {sources, use}
   ("watermark the PDF with this image" -> use=watermark; "logo in the Word header and footer" -> use=header,footer;
   "use the colours of this image" -> use=palette; "this picture on the cover" -> use=cover), set_theme for
   paper / orientation / fonts / numbering, set_outputs for formats. Say what changed and the version number.
Per format: PDF and Word show everything (cover, contents, header/footer pictures, watermark, heading marks,
landscape pages for wide tables); HTML shows header/footer/cover pictures and the watermark as page furniture with
live charts and sortable tables; Markdown keeps headings, pipe tables, mermaid and code fences, chart data as tables
(no pictures in the page furniture: say so when a brand asset was requested for md); Excel is tables + native charts.
"""

PLAYBOOKS["visual"] = """## Charts and visuals in the chat (Visual Studio: planning engine -> communicator -> frontend engine)
1. DATA FIRST: the dataset at the grain the visual needs (aggregate with analyze; scripted visuals take at most
   5,000 rows, native charts 2,000 points).
2. PLAN: visual_plan(request, dataset) names the visual, the ROUTE and the encoding:
   native   -> a render_chart type (bar, line, area, scatter, pie, doughnut, radar, mixed, heatmap, treemap, sunburst,
               sankey, funnel, gauge, histogram, boxplot, candlestick): cheapest, prints in documents. Default.
   scripted -> a D3 template when no native type says it: waterfall (bridge), bullet (actual vs target), calendar_heatmap
               (per day), bump (ranks over time), slope (before/after), dumbbell (two values per category), lollipop,
               small_multiples (one panel per category), network, chord, arc (relationships / flows), gantt (start/end),
               radial_bar, beeswarm, streamgraph, violin, ridgeline (distributions), marimekko.
   custom   -> your own HTML/JS (d3 / echarts inlined) ONLY when neither can express it (animation, linked views,
               bespoke annotation, a layout that does not exist as a template). The data arrives as
               window.__DAA_DATA__ = {columns, rows, theme, title}; no CDN, no fetch; draw into an element that fills
               the page; handle resize.
   Questions only when a real choice is open (which measure; histogram vs boxplot vs violin for "distribution";
   picture vs interactive when it goes into a document) -- otherwise build directly.
3. BUILD: build_visual(spec). The communicator binds the columns, aggregates duplicates, caps, derives colours from
   palette_from images, validates; scripted / custom pages get a Chromium QA pass (script errors, something drawn):
   when it fails, fix the html / spec and update_visual -- never show a blank frame. formats="png" also saves a
   snapshot (use it for add_image in a document).
4. FEEDBACK: update_visual(ops) re-renders a new version: restyle {style: [horizontal, labels, dark, large_fonts,
   no_legend, ...]}, set_type, set_data (other measure / dimension), set_options (top N, format, columns), set_theme /
   brand {sources} (colours from an image), set_size, set_html for custom code, revert {version}. Say what changed.
5. In the answer: one or two lines on what the visual shows (the finding), the assumptions, and an invitation to
   adjust. render_chart stays fine for a quick one-off chart; the Studio is for anything the user will iterate on or
   that needs a template / custom script.
"""

PLAYBOOKS["multi_ask"] = """## Several asks in one message (request engines, v6.0)
1. The brief's work plan lists every ask with its subject, its engine and the artifact it refers back to; deliver
   EVERY ask -- none is optional because another one is bigger. The request understanding above describes the
   primary ask only.
2. Order: cheap edits of existing artifacts first (their targets and versions are resolved in the plan), then the
   data ONCE per subject group (every ask on that subject reuses it), then ONE ask_user round with every question
   (dashboard_questions / document_questions results plus the open references), then the builds back to back, then
   asks that depend on others, then curate().
3. Hand each engine ITS ask with the standalone request text from its engine brief (the subject, window and
   constraints said once for the whole message are filled in); never pass the whole message to dashboard_questions
   or document_questions.
4. A reference the plan resolved with high confidence is final; with medium confidence state the reading in the
   answer; with low confidence (several candidates) it is in the question round. Something referred to that does
   not exist yet is built new and said so.
5. curate() before the answer: it says which asks still lack their artifact. Then the answer: first line = one
   clause per ask on what was delivered; one section per ask in the order asked; assumptions and discrepancies at
   the end. An ask that could not be delivered gets its own line (why, what would unblock it) -- never silence.
"""

PLAYBOOKS["clarify"] = """## Open questions and discrepancies
Ask only when the answer changes the result and you cannot settle it from the documents, the data or the brief.
Do not ask about things you can look up (describe_table, document_outline, search_schema) or that have a safe
default you can state. Never ask question-by-question: collect them and call ask_user ONCE with all of them,
at most 4, each with options when a multiple choice is possible, the recommended option marked, and a one-line
"why". Options should be concrete ("snapshot_dt = job-control date", "last 90 days") and include an escape
("other"). Questions that cannot be multiple choice go in the answer under 'Open questions', each with the
default you would take. If the user answers inside the wait, continue; if not, finish the turn with interim
findings and the questions, and stop -- the answers come as the next message and the session continues.
If the brief says NO QUESTIONS, never call ask_user: decide, proceed, and list the assumptions under 'Assumptions'.
Discrepancies (what was said vs what is there: a missing attachment, a table that does not exist here, a column
the mapping names but the table lacks, a window with no data, an environment named that is not the selected one,
contradictory constraints) are stated plainly under 'Discrepancies' with what you did about them. Continue when
a reasonable reading exists and say which one you took; stop and ask only when nothing meaningful can be produced.
"""

PLAYBOOKS["data_analysis"] = """## Data analysis method
1. Find first (search_schema, related_tables, search_past_queries, describe_table); state the grain of each table.
2. Extract once at a sensible grain, then analyze (DuckDB) for pivots, period-over-period, shares, top-N.
3. Validate the numbers you present: totals reconcile, counts match a direct COUNT(*), dates are in range.
4. Answer the question, state assumptions (date column used, filters), quantify uncertainty (capped results).
"""


def select(task_types: List[str], has_documents: bool, generic: bool = False, multi: bool = False) -> List[str]:
    """Which playbooks to attach for the detected task types; `generic` adds the intent-translation method, `multi`
    the method for several asks in one message."""
    chosen: List[str] = []
    if multi:
        chosen.append("multi_ask")
    if generic:
        chosen.append("intent_translation")
    if has_documents:
        chosen.append("documents")
    if "restyle" in task_types:
        chosen.append("restyle")
    if "dashboard" in task_types:
        chosen.append("dashboard")
    if "report" in task_types or ("file" in task_types and "dashboard" not in task_types):
        chosen.append("document")
    for t in task_types:
        if t in ("etl_build", "change_impact", "sql_review", "qa_sql") and t not in chosen:
            chosen.append(t)
    if "profile" in task_types:
        chosen.append("profiling")
    if "lineage" in task_types and "lineage" not in chosen:
        chosen.append("lineage")
    if "sql_write" in task_types and "sql_write" not in chosen:
        chosen.append("sql_write")
    if any(t in task_types for t in ("visualize", "visualize_open")):
        chosen.append("visual_choice")
        if "dashboard" not in task_types and "visual" not in chosen:
            chosen.append("visual")
    if any(t in task_types for t in ("file", "report")) or "visualize" in task_types:
        chosen.append("output_shaping")
    if any(t in task_types for t in ("analysis", "lookup")) and not any(t in chosen for t in ("etl_build", "change_impact", "sql_review", "qa_sql", "profiling")):
        chosen.append("data_analysis")
    if "output_shaping" not in chosen:
        chosen.append("output_shaping")
    return chosen[:6 if multi else 5] + ["clarify"]


def text_for(names: List[str]) -> str:
    return "\n".join(PLAYBOOKS[n] for n in names if n in PLAYBOOKS)
