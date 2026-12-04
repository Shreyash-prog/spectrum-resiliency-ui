# Spectrum EDIE Column-Level Volume Trending Report — v6

V6 adds an interactive, animated trend graph to each successful object in the attached HTML report while preserving the Outlook-safe email body.

## V6 changes

- Subject remains: `BI Reporting - Column-Level Volume Trending Report - YYYY-MM-DD`.
- Detailed HTML object cards remain **expanded by default**.
- Each successful object now includes an **interactive column trend graph above the matrices**.
- Graph provides metric tabs for `Null %`, `Negative %`, and `Zero %`.
- The initial graph automatically selects the metric with the strongest observed signal for that object.
- To avoid unreadable 30/40-line charts, the graph plots the **top 6 columns by peak percentage** for the selected metric. This is configurable using `VT_CHART_MAX_SERIES`.
- All columns remain available in the Null / Negative / Zero matrices below the graph.
- Hover the graph to see the reporting date, latest day row count for that point, column names, and exact percentages. Tap/click also pins a tooltip; double-click the chart to clear it.
- Animated line draw, glowing strokes, a moving data pulse, and subtle background motion give the graph a live feel. `prefers-reduced-motion` is respected for the moving pulse.
- Graph uses self-contained SVG + vanilla JavaScript; no CDN or external JavaScript library is required.
- HTML legend explains `—`, color thresholds, `FAILED`, `ROW COUNT`, and the trend graph.

## Why the graph is only in the HTML attachment

Outlook email bodies do not reliably execute JavaScript, so interactive hover/tooltips and animated SVG behavior belong in the attached HTML report. The email body remains Outlook-safe and leadership-friendly.

## Run

```bash
./run.sh
```

Generate without sending:

```bash
./run.sh --file-only
```

## Output

- `/tmp/spectrum_edie_vt_email_YYYYMMDD.html`
- `/tmp/Spectrum_EDIE_Volume_Trending_Detail_YYYYMMDD.html`

## Inline email assets

- `assets/spectrum_pulse.gif`
- `assets/data_wave.gif`
- `assets/failed_pulse.gif`

The email sender uses `multipart/related` CID images for Outlook. The attached HTML is self-contained.


V7 updates: branding cleanup, CHARTER tagline below SPECTRUM, improved matrix text contrast, and stronger interactive trend graph styling.


V8 chart overlap fix:
- All selected top-series remain plotted.
- Identical series naturally occupy exactly the same coordinates. V8 keeps the exact values but makes overlap visible using distinct colors, dash patterns, and concentric point rings.
- Chart status now reports selected columns vs unique trend paths and explicitly flags overlaps.
- Tooltips continue to list every plotted column and exact value.

V9 update: VT_DAYS changed from 30 to 7. All email/HTML window labels are generated dynamically from VT_DAYS.


V10 fixes:
- Outlook-safe table legend (prevents raw <div> markup appearing in the email).
- Detailed HTML graph is now pre-rendered as SVG, so it is visible even if JavaScript is blocked/sanitized.
- JavaScript only enhances the graph with hover, animation and metric switching.
- Missing days create gaps; they are not connected or plotted as 0%.
- Row Count uses the latest available positive-data bucket instead of a trailing empty calendar day.
- 7-day reporting window retained.
\n\nV11 update: the detailed HTML trend graph now matches the DQ Trending UI curve behavior. For chart continuity, a reporting date with zero denominator/rows is plotted at the 0% baseline, so a column at 100% or 20% on the first day curves down to 0% on following empty days instead of appearing as one isolated point. Hover still shows the day-level row count.\n
V12 update
----------
- Detailed HTML no longer shows a numeric "5 rows" chip on each object card.
- Replaced it with a clickable ROWS tab.
- Clicking ROWS opens a per-column / per-day matrix of non-null counts.
- Each cell is `<column>_notnull` for that reporting day, with 0 shown for zero-count days.
- The normal Null %, Negative %, Zero % graph and matrices remain unchanged.
- Object index now shows ROWS rather than a row-count number; object metadata directs users to the ROWS tab.

V13 update: removed the grey explanatory subtitle below 'Column Volume Trending Report' in the email body. The intensity legend remains directly below the report heading.

V14 update: restored the Outlook email structure with a stricter 8-column table. Removed numeric ROWS from the email KPI strip and removed ROW COUNT from the email object table. Row/non-null detail remains available only through the clickable ROWS tab in the detailed HTML. All email table cells now carry explicit width attributes to prevent Outlook column shifting.
\nV15 update: redesigned the email's detailed HTML attachment callout. The oversized/clumsy 'HTML ATTACHMENT' button was replaced with a compact, aligned HTML REPORT badge, a small attachment indicator, and cleaner one-line capability text.\n
V17 updates: moved the ROWS action into the trend panel button group, removed the grey metric pills from the object header, changed the object report ROWS column to show total row count across the selected range, and added a TOTAL_ROWS row plus selected-range total to the ROWS detail matrix.

V18 update: detailed HTML now has a floating pagination dock with First / Previous / Next / Last and live Page X of Y status. Added a floating glowing ? helper that opens an on-page usage guide for the object report, trend graph, ROWS, matrices, colors, filters, and pagination.

V19 updates: added configurable column-level trend fluctuation alerts. Set VT_FLUCTUATION_THRESHOLD_PCT (default 10) to flag an absolute percentage-point change between consecutive valid observations for Null %, Negative %, or Zero %. No-row dates are excluded from alert detection to avoid false alerts from the graph's display-only 0% baseline. Alerts are surfaced in the leadership email, the HTML quick summary, object index, and object metadata.

V20 hotfix: escaped the CSS braces inside the Python f-string used by render_detail_report. V19 could raise NameError: name 'display' is not defined after data gathering completed. No report logic or fluctuation logic changed.

V21 updates: detailed HTML pagination is now exactly one object per page. The Object Report row is paginated together with that object's detailed section, so First/Prev/Next/Last navigate object-by-object. Email percentage pills now use an explicit Segoe UI/Arial font stack with tabular numerals so all 100.0% values render consistently in Outlook.

V22 stability update: rebuilt the Outlook email renderer around a fixed 1180px canvas and independent sibling table sections. Object count and fluctuation count can now grow/shrink without changing the width or nesting of later sections. The email fluctuation section is capped to a compact top-5 quick view; complete alerts remain in the HTML report. The attachment banner was simplified to a single table row to prevent raw HTML text or Outlook column collapse.

V23 update: the floating object navigator is now a compact right-side vertical rail on desktop, so it no longer covers charts or matrices while scrolling. Mobile keeps the horizontal bottom dock. The status shows Page X/Y and Object X/N, and navigation labels now refer to objects.

V24 color-semantics update: trend-change/fluctuation alerts now use a dedicated purple palette, while green/amber/red are reserved exclusively for absolute value levels. Email and HTML legends explicitly label LOW <2%, MODERATE 2–<10%, HIGH >=10%, and PURPLE Δ CHANGE for the configured percentage-point movement threshold.

V26 simplification and alignment:
- Keeps the simple ±10 percentage-point alert rule; no Z-score logic.
- Alert formula: Change = Current % - Previous valid %; alert when abs(Change) >= threshold.
- Missing/no-data dates are skipped for alerting.
- HTML alert summary is now per object/page, so Account never shows Chat alerts.
- The threshold-breaching destination cell gets a purple outline while its green/amber/red fill still means value level.
- Added an always-visible plain-English calculation panel under the legend.
- VT_BASELINE_DAYS removed because it is not used by simple threshold alerting.

V27 fix: removed the stale VT_BASELINE_DAYS reference from run.sh. The startup log now records VT_FLUCTUATION_THRESHOLD_PCT instead. No runtime file references VT_BASELINE_DAYS anymore.

V28 visual consistency update:
- Fixed inconsistent 0.0% colors in HTML: classification now uses the displayed 1-decimal value; every valid 0.0% is LOW/green. Grey is reserved only for no-data (—).
- HTML heatmap LOW/MODERATE/HIGH fills now use the exact same green/amber/red colors as the email.
- Increased HTML matrix font/padding for readability.
- Standardized email Trend Change and Object Report tables: same dark navy header, same header font size, body sizing, border darkness, and row density.
- Increased email legend/table typography and percentage-pill size/weight for easier Outlook reading.

V32 transport-only fix (V28/V30 design retained):
- No build_report.py/UI/table/CSS changes.
- Email HTML body changed from raw 8bit transfer encoding to MIME base64.
- This prevents SMTP long-line corruption that can expose literal closing tags or cause an individual percentage pill to lose styling in Outlook.
- Detailed HTML attachment and inline GIF handling are unchanged.

V33 typography-only update on top of V32:
- Trend Change Alerts table header/body text increased to 11px Segoe UI to match the main Object Report table.
- DATE COLUMN values in the Object Report changed from light 10px Consolas to darker 11px Segoe UI, font-weight 700.
- No layout widths, colors, alert logic, HTML report behavior, pagination, charts, settings, or MIME transport were changed.

V34 readability-only update based on the supplied Workflow Execution Summary reference:
- Email table headers increased to 12px.
- Email table body values increased to 12px with 17px line height.
- DATE COLUMN remains dark Segoe UI and is now 12px.
- Object secondary alert/error line is 11px.
- Percentage pill text increased to 12px where applicable.
- No widths, colors, logic, HTML report, charts, pagination, settings, or base64 transport were changed.

V35 recipient guidance update:
- Added an Outlook-safe HOW TO READ THIS EMAIL REPORT panel directly below the main object table.
- Explains DATE COLUMN, PEAK NULL, PEAK NEG, and PEAK ZERO in business-friendly language.
- Clarifies that PEAK metrics are the maximum observed across all eligible columns and all days in the reporting window, not just the latest day.
- Includes a simple A/B/C example and directs users to the detailed HTML for exact column/day detail.
- No alert logic, thresholds, table widths, colors, HTML attachment behavior, charts, pagination, settings, or MIME transport were changed.

V36 reader-guide readability update:
- Increased guide typography and line spacing.
- Changed PEAK NULL / PEAK NEG / PEAK ZERO guide headings from red to informational Spectrum blue/cyan.
- Darkened guide body text and increased definition/example font size.
- Slightly increased panel padding and contrast.
- No report logic, table widths, thresholds, HTML attachment behavior, pagination, charts, settings, or email transport changed.

V37 leadership-summary update:
- Added a dynamic LEADERSHIP HIGHLIGHTS section to the email body using all configured objects.
- Plain-language signals: FAILED, NO DATA, CHANGE (>= configured pp threshold), plus a small informational WATCH list for very high stable peak concentrations.
- Summary prioritizes failures/no-data first, then largest trend movements, and caps email rows for 39+ object scalability.
- Removed DATE COLUMN/SNAPSHOT_DT from the email object table only; the date-field meaning remains in the reader guide and detailed HTML.
- Rebalanced email object-table widths to 100% without changing the detailed HTML report.
- V37 leadership section shows every object with FAILED / NO DATA / CHANGE; only optional stable peak WATCH context is capped.

V38 Leadership Highlights simplification:
- Removed the SIGNAL column and all signal badges from the Leadership Highlights table.
- Leadership Highlights now contains only OBJECT (30%) and EXECUTIVE INTERPRETATION (70%).
- Signal classification is still used internally to build/prioritize the executive summary, but is no longer shown as a separate column.
- No alert logic, thresholds, object table, detailed HTML, charts, pagination, settings, or email transport changed.

V39 detailed-HTML alert refinement:
- Null %, Negative %, and Zero % highlight only threshold-breaching RISES; falls are intentionally ignored in the detailed HTML.
- ROWS table is expanded by default.
- ROWS anomaly detection is two-sided and uses percent change versus the previous day for TOTAL_ROWS and each per-column non-null count.
- ROWS rises are highlighted violet with an up arrow; falls are highlighted blue with a down arrow.
- Per-object HTML review summary includes percentage rises plus TOTAL row-count rises/falls.
- Email body and Leadership Highlights logic are unchanged; this refinement is limited to the detailed HTML report.

V40 ROWS visualization update:
- ROWS is now a true fourth graph metric beside Null %, Negative %, and Zero %.
- ROWS graph plots TOTAL_ROWS plus the highest-volume per-column non-null count series, with count-aware axis labels and tooltips.
- ROWS counts are displayed as an always-visible column/day matrix styled like the Null/Negative/Zero matrices.
- The ROWS matrix retains two-sided anomaly highlighting from V39: violet/up for rises and blue/down for falls at the configured percent-change threshold.
- Null/Negative/Zero detailed-HTML anomaly highlighting remains rise-only.
- Email body/Leadership Highlights and runtime/config are unchanged.

V41 Leadership Highlights correction:
- Leadership Highlights now includes only upward threshold breaches for Null %, Negative %, and Zero %.
- Falls in these percentage metrics are excluded from the executive change summary.
- Executive wording uses 'increased from X to Y' and spells out 'percentage-point increase' instead of pp.
- Failure, no-data, and high-stable WATCH logic remain unchanged.
- Detailed HTML V40 ROWS graph/matrix and all runtime/config files remain unchanged.

V42 anomaly/config refinement:
- Email UPWARD TREND ALERTS now includes only upward Null/Negative/Zero changes; percentage falls are excluded.
- Email object-level alert counts are also rise-only.
- ROWS matrix is hidden initially and becomes visible when the ROWS graph tab is selected; switching to another metric hides it again.
- Added per-object/per-metric thresholds in tables.conf using thresholds=null:N;neg:N;zero:N;rows:N.
- Null/Negative/Zero thresholds are upward percentage-point thresholds; Rows is a two-sided percent-change threshold.
- Missing threshold overrides fall back to VT_FLUCTUATION_THRESHOLD_PCT (default 10).
- Leadership Highlights remains rise-only for Null/Negative/Zero as corrected in V41.

V43 readability refinement:
- Leadership Highlights font size increased and darkened for better readability.
- Header, subtext, object names, and executive interpretation text now use darker colors and slightly larger type.
- Row padding increased for easier scanning without changing dynamic behavior.

V44 HTML legend clarification:
- Added explicit ROWS rise and ROWS fall legend chips to the top HTML legend.
- ROWS rise legend matches the matrix rise styling: light violet / purple border.
- ROWS fall legend matches the matrix fall styling: light blue / blue border.
- Null/Negative/Zero rise alert remains purple and is labeled separately.
- Added note that thresholds come from object/metric settings in tables.conf.
- No alert logic, thresholds, email logic, charts, matrices, or runtime/config changed.

V45 email table/timing refinement:
- Removed PEAK NULL, PEAK NEG, and PEAK ZERO from the email Column Volume Trending Report table.
- Renamed OBJECT to TABLE NAME, COLS to TOTAL COLUMNS, and TIME / RESULT to VALIDATION EXEC TIME.
- Updated HOW TO READ THIS EMAIL REPORT so it documents only the columns now visible in the email table.
- TOTAL VALIDATION TIME now uses the sum of every object validation elapsed time rather than parallel wall-clock/last-finishing behavior.
- Email and detailed HTML header display total validation time in minutes.
- Script completion log prints both aggregate validation time and wall-clock duration for clarity.
- Existing anomaly, thresholds, ROWS, graphs, matrices, and email transport logic are unchanged.

V46 clickable detailed-report button:
- Replaced the footer HTML REPORT label with a glowy OPEN HTML REPORT button.
- If VT_DETAIL_REPORT_URL is configured, the button opens the hosted report in a browser/new tab.
- If VT_DETAIL_REPORT_URL is blank, the button uses cid:vt-detail-report as a best-effort link to the attached HTML.
- The HTML report remains attached normally in all cases.
- Added Content-ID, X-Attachment-Id and Content-Location headers to the HTML attachment.
- Outlook clients that ignore glow/rounded-corner CSS still render a normal blue bordered button.

V47 audit-aware 30-day anomaly baseline:
- Queries CHARTER.INFA_PROCESS_EXEC_AUDIT using the same CHARTER_PEDW framework connection.
- Matches configured schema.table targets against audit TARGETNAME values and captures associated workflow names.
- Successful workflows containing HIST/HISTORY provide history snapshot dates from START_DTTM.
- Audit lookback uses CREATED_DTTM for the last 30 days so old-date backfills executed recently are still detected.
- History/backfill snapshot dates are excluded from the 30-day anomaly baseline.
- If history ran for today's snapshot date, only today's target-table statistics are displayed for that table.
- Normal visible trend remains 7 days; anomaly comparison now uses the eligible 30-day average instead of prior-day comparison.
- Null/Negative/Zero remain rise-only; ROWS remains two-sided; all existing per-object/per-metric thresholds remain config-driven.
- Detailed HTML includes audit workflow/history context and excluded snapshot dates.

V48 executive prioritization / expected-no-data controls:
- Leadership Highlights now prioritizes overall TOTAL_ROWS rise/fall anomalies before column-level Null/Negative/Zero anomalies.
- If an object has both row-volume and column anomalies, it appears once; the row-volume interpretation is stated first, followed by the column-level interpretation.
- Added per-object no_data_check=off in tables.conf for tables that are expected to be empty at times.
- An object with no_data_check=off remains in the report but is omitted from Leadership Highlights and executive no-data counts when it has no usable data.
- Default no_data_check behavior remains ON for all existing configurations.

V49 PEDW audit connection fix:
- Fixed CHARTER.INFA_PROCESS_EXEC_AUDIT query when app.database.get_connection is implemented with @contextmanager.
- V48 treated the returned _GeneratorContextManager as a raw Oracle connection and called cursor() on it.
- V49 detects context-manager resources, enters them with `with`, executes the audit SELECT on the underlying Oracle connection, and exits cleanly.
- Raw DB-API connection factories remain supported.
- No report logic, anomaly logic, thresholds, executive-priority logic, email styling, MIME transport, or tables.conf behavior changed.

V50 filename / executive wording refinement:
- Detailed HTML attachment filename now includes a run timestamp: YYYYMMDD_HHMMSS.
- Example: Spectrum_EDIE_Volume_Trending_Detail_20260918_130501.html.
- Executive TOTAL_ROWS wording now explicitly says "Overall Data Rows".
- Example: Largest on 09-16: Overall Data Rows (↑ 479.2% rise).
- Fixed row-count pluralization from "anomalyies" to "anomalies".
- No anomaly calculations, audit/history logic, thresholds, no-data exclusions, email transport, or report-button behavior changed.

V51 email cleanup:
- Removed the per-object list of history snapshot dates excluded from anomaly calculations from the EMAIL report.
- History/backfill dates are still used internally to protect the 30-day baseline.
- Detailed HTML Audit Context and server logs still retain the history-exclusion information for technical traceability.
- HISTORY TODAY behavior remains unchanged.
- No anomaly, threshold, executive-summary, audit-query, timing, attachment, or MIME logic changed.

V52 alert-count / baseline alignment:
- Established one canonical object REVIEW count used by detailed HTML and email.
- REVIEW total = TOTAL_ROWS rise/fall alerts + column-level Null/Negative/Zero rise alerts.
- Per-column ROWS matrix alerts remain highlighted in the ROWS matrix but are intentionally not added to the concise object REVIEW count.
- Email object table now shows REVIEW <total> with overall-volume and column-level breakdown, matching the HTML sidebar/card.
- Leadership interpretation now begins with the same total/breakdown before row-volume and column-level details.
- Renamed email UPWARD TREND ALERTS to COLUMN-LEVEL UPWARD ALERTS so its profile-only count is not mistaken for the object REVIEW total.
- Baseline calculation tightened to the exact prior 30 calendar days for each visible report date, excluding audit-identified history/backfill dates and the current date itself.
- Missing/no-data dates are not forced into the average; baseline_observations records the actual eligible observations used.

V53-SMTP (branched from approved V52):
- Replaced local `/usr/sbin/sendmail` transport with Python `smtplib` SMTP relay delivery.
- Default relay: `142.136.234.140:25`, timeout 30 seconds.
- STARTTLS behavior matches the validated relay test: EHLO, use STARTTLS only when advertised, EHLO again.
- Default sender: `C-Akash.Singh@spectrum.com`.
- Default recipient: `DL-BIDay1Rpt-Dev@spectrum.com`.
- The V52 MIME message construction is preserved byte-for-byte in structure: base64 HTML body, CID GIFs, and base64 detailed HTML attachment.
- On SMTP failure, the generated `.eml` file is retained in `/tmp` for troubleshooting; it is removed after a successful send.
- No report, anomaly, baseline, history/backfill, executive-summary, threshold, or HTML logic changed from approved V52.

V54-SMTP config parser fix:
- Fixes `no tables in config` for shorthand threshold lines like `labor_snapshot: null=10;neg=10;zero=10;rows=10`.
- Shorthand defaults to CHARTER schema and SNAPSHOT_DT date column.
- Both shorthand `metric=value` and existing CSV `thresholds=metric:value;...` formats are supported.
- SMTP relay, sender/recipient, Outlook base64 MIME handling, and V52 report calculations are unchanged.

V55-SMTP relay TLS fix:
- Fixed CERTIFICATE_VERIFY_FAILED / IP address mismatch when connecting to 142.136.234.140:25.
- smtp_send.py now matches the user's validated relay test: smtp.starttls() with no explicit ssl.create_default_context().
- STARTTLS is still used automatically when the relay advertises it, followed by EHLO again.
- Sender remains C-Akash.Singh@spectrum.com and recipient remains DL-BIDay1Rpt-Dev@spectrum.com unless overridden in settings.sh.
- V52 report calculations, history logic, 30-day baseline, HTML attachment, and Outlook base64 MIME structure are unchanged.
- V54 shorthand tables.conf compatibility is retained.

V56-SMTP Outlook body/attachment fix:
- Fixed SMTP transport of the shell-built MIME message so Outlook receives the HTML body and attachment correctly.
- Root cause: V55 read the .eml as bytes. Python smtplib does not normalize byte-message line endings, while the shell-built file uses Unix LF. The user's working smtplib test sends a string, which smtplib normalizes to SMTP CRLF.
- V56 reads the .eml as UTF-8 text and passes a string to sendmail(), matching the validated `m.as_string()` transport behavior.
- Added a MIME preflight check that verifies at least one HTML body part and one attachment before SMTP send.
- STARTTLS behavior remains `smtp.starttls()` exactly as in the user's validated relay test.
- V52 report logic, calculations, HTML generation, attachment timestamp, history handling, and base64 encoding are unchanged.
