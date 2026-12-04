# Test report (Verity and S2TM)

One simple report for both "Test and validate" (Verity) and the S2TM reconciliation tests. A *test* is one scenario with a result: **passed**, **failed**, **error** (could not run, for example an ORA- error or a timeout) or **sent back** (the SQL checker or guard never let it run). For S2TM a test is one reconciliation statement for a target/source pair.

## What the page shows
1. **Header**: `Test report: <table or workbook>`, environment, connection, run date and time, who ran it, data as-of, duration, method. A field the run did not record says "not recorded".
2. **Summary**: a plain verdict ("23 of 32 tests passed; 9 need attention"), tiles (Tests run, Passed, Failed, Errors, Sent back, Pass rate; S2TM adds "N of M tables reachable"), two or three key findings with jump links. A warning box shows only if a step did not finish.
3. **Charts** (ECharts, inline): outcome doughnut, results by category, coverage, pass rate by table (more than one table), column drift (Verity, if computed). Hover, tooltips, legend toggle, palette picker, light/dark. Clicking a slice or bar filters the cards below.
4. **Navigation**: sticky bar (Summary, Passed, Failed, Errors, Coverage, Details; S2TM adds Review findings), search, chips for category, severity and table, Expand all / Collapse all, Back to top, an anchor on every card (`#t-<id>`).
5. **Scenario cards** grouped by category. Passed: closed; failed and errors: open, worst severity first. Each card: id and title, what it checks, why it matters, expected vs actual, mismatch size, evidence rows, likely cause and next step (failed), plain-words meaning of the error and a fix hint (errors), exact SQL with Copy.
6. **More detail** (collapsed): coverage table, left-out items, forecast, drift table, SQL checker results, still missing, unchecked claims, how the run went.
7. **S2TM only**: "Requirement review findings" (counts by severity; resolved, dismissed, open with reasons; fixes applied) and a notes box (unverified statements, tables left out or removed, database links, schema choices, date filters).

## Formats
`POST /api/v1/verity/report?fmt=html|pdf|xlsx|pptx|docx` and `POST /api/v1/s2tm/report?fmt=...` (body: the finished run, as before). Extra query options: `palette` (id from the chat export palettes, default `spectrum`), `theme` (`light`|`dark`, default light), `layout` (`simple` default, `classic` for the earlier long report; Word is always the new layout).

* HTML: one file, nonce-only CSP (`default-src 'none'`), no external requests, everything user-supplied escaped, JSON in scripts escaped. About 1.1 MB (most of it the chart library). Print opens every card and forces a light page.
* Excel: Summary KPIs, **Passed / Failed / Errors** sheets (ID, Category, Intent, SQL, Expected, Actual, Status, Duration), native charts.
* PowerPoint: title, KPI summary, charts, tables. Word and PDF: summary, charts, failed and error detail; passed in an appendix table.
Office and PDF files use the shared export code (`daa/render/export*.py`), so palettes match the chat exports.

Nothing is written to disk: the bytes are streamed. (Saving a copy through the retention store is not wired for this report.) The report never runs SQL; it only lays out what the run already holds.

## Where it lives
* `backend/app/services/test_report.py`: `from_verity(run)`, `from_s2tm(run)`, `render(report, fmt, palette, theme)`, `build(run, kind, fmt, ...)`.
* `backend/daa/render/assets/test_report.css` and `.js`.
* Routers: only the `/report` handlers of `verity.py` and `s2tm_v2.py` changed.
* Tests: `backend/tests/test_test_report.py` (counts, grouping and ordering, escaping and CSP, size, every format opens, routes, and a Chromium check: no console errors, no external requests, chart present, KPI filter and search work, theme and palette switch).
* Samples and screenshots: `docs/sample-reports/` (`verity-sample.*`, `s2tm-sample.html`, `screenshots/`).

## Not yet checked
The fixtures follow the shape of a real Verity report (23 passed, 8 failed, 1 statement sent back). Field names for who ran it, data as-of, S2TM finding states (`state`/`status`) and applied fixes were read defensively; with live runs, some header fields may show "not recorded" until the run payload carries them.
