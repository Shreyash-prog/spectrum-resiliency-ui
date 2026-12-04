# QA report - Spectrum Resiliency UI 1.31.10 (demo mode)

Black-box run in Chromium (Playwright) and over HTTP against a private copy of the demo data on port 8150 (stopped at the end). Environment: SO_MIGRATE_FROM_DOMAINS=cox.com. Date 2026-11-10. Screenshots: `docs/screenshots-final/qa/` (about 190). Scripts: `/tmp/claude-0/qa_scratch`.

**Totals: 108 matrix items - PASS 75, FAIL 13, PARTIAL 12, BLOCKED 8.**

## Verdict: ready to ship? NO (conditional)

No data-loss, security-bypass or crash defect was found, and the 1.31.x headline fixes verify (Cox move, access requests, single-click cards, exports, persistence). Blockers before release:

1. D-01 agent file requests and the answer-level PDF/Excel buttons produce no file in demo mode, and the demo engine misroutes simple lookups and lineage (1.31.10 claims 3 and 4 cannot be confirmed here; must be proven against live Claude).
2. D-02 a 403 on `/so/ux-event` for every page navigation (usage analytics lost, console error on every page).
3. D-03 Data compare silently does nothing when the default reference environment (PROD) is not accessible.
4. D-05 / D-06 account enumeration through the signup message and the moved-Cox-ID message.

## Defects, ranked

| ID | Sev | Page | Steps | Expected | Actual | Evidence |
|---|---|---|---|---|---|---|
| D-01 | High | Insight Agent | Ask "give me a document I can download", "send me an Excel of the late products", "make a PDF report of this analysis", or click PDF report / Excel under an answer; also "How many data products are late right now?", "Show the lineage of Customer Accounts" | a file chip, or a correct lookup / lineage answer | no file; replies "I couldn't find a table named like ... SCHEMA.TABLE_NAME"; lineage answered with product status; plan.primary is correct (file / report) but the demo investigator has no file tool path | c-pdfbtn.png, ask_out.json; SSE has no `file` event |
| D-02 | Medium | every page | sign in, open any route | page_view analytics accepted | `POST /api/v1/so/ux-event` -> 403 (request has no CSRF token / X-SO-Client), one console error per navigation | f_sweep.json (all 70 loads) |
| D-03 | Medium | /dq/compare | as a user without PROD access, enter ACCOUNT on both sides (Side B defaults to PROD), Compare | message "no access to PROD" or a safe default | nothing happens; `403 POST /compare/run` and `403 GET /load-trending/describe` only in network | d-cmp-noaccess.png |
| D-04 | Medium | /dq/compare | Side A date range 2000-01-01..2000-01-05 | 0 rows + "not meaningful" warning with Change dates | Side A total rows -103,313,842, "Row count differs by -1223.7%", negative chart axis; warning never shown (demo data) | d-cmp-zero.png |
| D-05 | Medium | /signup | request access with an existing email vs a new email | identical message | different texts: "If your email is not already registered..." vs "Registration submitted..." | a-signup-dup.png |
| D-06 | Medium | /login | Cox ID that has moved + wrong password | generic "Invalid email or password" | "This Cox ID has moved to your Spectrum account (e******@spectrum.com)" with HTTP 403, without valid credentials | a-wrongpw.png |
| D-07 | Low | POST /auth/logout | anonymous call | 200 or 401 | 500 with a reference | curl |
| D-08 | Low | /login | 5 wrong passwords then the right one | a lock notice with minutes remaining (or at least a documented generic text) | same "Invalid email or password" for 15 min, no hint (enforced correctly otherwise) | a-lockout.png |
| D-09 | Low | several | axe | no serious | color-contrast 4.41:1 (emerald status pill on /admin/users light, needs 4.5); heading-order on /, analyst, pipeline, dq pages, ai pages, login; aria-allowed-role listitem on card articles; empty table header on Horizon Feed | f_axe.json |
| D-10 | Low | /investigate/sql | read editor | no purple | token colour rgb(119,0,136) light, rgb(215,166,255) dark | f_sweep.json |
| D-11 | Low | /govern/audit, /govern/health | read the table | no "copilot" in visible text | category column shows "copilot" about 90 times (API path is allowed, this is the category label) | f_sweep.json |
| D-12 | Low | API | open /docs, /redoc, /openapi.json anonymously; GET /glean-bridge/key as an editor | docs behind login; key for admins | open; key returned to VIEWER and up (by design "min_role VIEWER") | curl |
| D-13 | Low | /ai/reliability light | look at Pulse Board | labels clear of lines | connector lines cross the Fact-check, SQL check, Forecaster, Runner labels (not cropped) | e-verity-loop.png |
| D-14 | Low | misc | Word export of a chart; Volume page while loading; Configurator tab strip at 1440 | clean text | docx subtitle "DEV / ·" (empty schema); "Band and anomalies: () over ... points." while loading; last tab pill clipped "Co" | dl/, d-vol-loading2.png, f-light_configs_s3.png |
| D-15 | Info | process | `bin/so demo` from this run rewrote `run/so.pid` to my PID 7218 (stopped now; stale file left, `bin/so` ignores dead PIDs) | | | |

## Matrix

| ID | Area | Item | Result | Evidence |
|---|---|---|---|---|
| A1 | Auth | Wrong password shows refusal | PASS | "Invalid email or password"; a-wrongpw.png |
| A2 | Auth | Lockout messaging | FAIL | Lockout IS enforced (5 failures, correct password then refused, 401) but the message is identical to a wrong password, no hint at all (D-08); a-lockout.png |
| A3 | Auth | Spectrum user signs in; sign out returns to /login | PASS | qa.editor@spectrum.com; a-home.png |
| A4 | Auth | Cox user lands on "Move to your Spectrum account" | PASS | editor@cox.com; a-move-initial.png |
| A5 | Auth | Move email empty and focused on open | PASS | value="" activeElement=mv-email |
| A6 | Auth | Move email typeable with real keyboard (page.keyboard.type, no click) | PASS | typed text kept, no focus loss |
| A7 | Auth | Domain validation (gmail rejected, charter.com accepted) | PASS | submit disabled for gmail.com, enabled for charter.com; a-move-baddomain.png |
| A8 | Auth | Password strength meter / weak password blocked | PASS | "Must be at least 12 characters / uppercase / digit"; a-move-weak.png |
| A9 | Auth | Mismatch error blocks submit | PASS | a-move-mismatch.png |
| A10 | Auth | Strong password reads "Strong" | PASS | a-move-ok.png |
| A11 | Auth | Move success: signed in as Spectrum email, role kept | PASS | /auth/me = edith.editor@spectrum.com EDITOR; also admin->ADMIN, viewer->VIEWER via API |
| A12 | Auth | Sign-out clears stored page state | PASS | all so_ps:* keys removed (e_persist); re-login shows no S2TM scan |
| A13 | Auth | Old Cox ID says it moved | PASS | "This Cox ID has moved to your Spectrum account (e******@spectrum.com)" |
| A13b | Auth | Old Cox ID with WRONG password must not reveal the move | FAIL | moved message + masked new address returned to a wrong-password caller (D-06) |
| A14 | Auth | Weak password at /signup | PASS | server: "Password too weak - Must be at least 12 characters..."; a-signup-weak.png |
| A15 | Auth | New person requests access at /signup | PASS | "Request sent"; a-signup-sent.png |
| A16 | Auth | Existing-email signup returns the generic message | FAIL | existing: "If your email is not already registered, your request has been submitted..." vs new: "Registration submitted. An administrator will review..." - distinguishable (D-05); a-signup-dup.png |
| A17 | Auth | Pre-approval sign-in says awaiting approval | PASS | "Your account is awaiting admin approval." |
| A18 | Auth | Admin sees the request under Admin -> Users -> Pending | PASS | a-admin-pending.png |
| A19 | Auth | Approve dialog with role / env roles | PASS | a-approve-dialog.png; user active as Editor |
| A20 | Auth | Reject with a reason | PASS | a-reject-dialog.png; rejected person gets "Your account has been disabled." |
| A21 | Auth | Approved person appears with the chosen role | PASS | role=editor status=active via /admin/users |
| A22 | Auth | Approved person can sign in | PASS | a-newperson-home.png |
| A23 | Auth | Rejected person cannot sign in | PASS | /login stays, message shown |
| A24 | Auth | Already-signed-in session of an account that must move is sent to the move screen (428 MIGRATE_REQUIRED) | BLOCKED | Needs a session that pre-dates the setting; demo sessions do not survive a restart (401 "Your password was changed") so it cannot be staged black-box |
| A25 | Auth | Anonymous POST /auth/logout | FAIL | 500 "Something went wrong... Reference c-f41eace9a4704898" (D-07) |
| B1 | Cards | Prev/next buttons move the centred card | PASS | 8 combinations: light/dark x 1440/390 x Motion On/Off, all pass; b-cards-*.png, b-open-*.png |
| B2 | Cards | Pager dots jump to a card | PASS | 8 combinations: light/dark x 1440/390 x Motion On/Off, all pass; b-cards-*.png, b-open-*.png |
| B3 | Cards | Arrow keys move the carousel | PASS | 8 combinations: light/dark x 1440/390 x Motion On/Off, all pass; b-cards-*.png, b-open-*.png |
| B4 | Cards | One click on the centred card opens its workspace | PASS | 8 combinations: light/dark x 1440/390 x Motion On/Off, all pass; b-cards-*.png, b-open-*.png |
| B5 | Cards | No stuck cover after 8 s | PASS | 8 combinations: light/dark x 1440/390 x Motion On/Off, all pass; b-cards-*.png, b-open-*.png |
| B6 | Cards | Double-click opens once | PASS | <=1 cover, one history entry |
| B7 | Cards | Motion On/Off switch itself | PARTIAL | both states exercised through the stored preference (rs_motion), switch control not clicked |
| C1 | Agent | Q1 health summary | PASS | route lookup/portfolio_status, engine = Deterministic evidence investigator, 0 tokens; correct 3 critical/3 warning |
| C2 | Agent | Q2 lookup "How many data products are late right now?" | FAIL | answered "couldn't find a table named like products late right now" (D-01) |
| C3 | Agent | Q3 why (Work Order Staging failed) | PASS | analysis route; product_status, load_history, downstream_impact; chart returned |
| C4 | Agent | Q4 compare (Customer Accounts vs last month) | PASS | compare route; table + chart |
| C5 | Agent | Q5 lineage of Customer Accounts | FAIL | routed lookup, answered with product status; no lineage tool used (D-01) |
| C6 | Agent | Q6 "create an executive report" | PASS | primary=report, file event RPT-... PDF 61,684 B, downloads (6 pages) |
| C7 | Agent | Q7 question + "give me a document I can download" | PARTIAL | router: primary=file (claim 1.31.10 routing OK) but demo engine only printed the health summary: no file (D-01); real Claude path BLOCKED |
| C8 | Agent | Q8 "I want the html" (cold chat and after an analysis) | PARTIAL | router: primary=report; demo engine: "couldn't match that to a data product or a table"; no HTML produced |
| C9 | Agent | Q9 long RCA brief (Executive Summary + "Expected Deliverable: A detailed HTML report", customer/product keys) | PARTIAL | NOT answered with the executive PDF (no file event; plan primary=compare) - the 1.31.10 misroute is fixed; demo engine returned the portfolio summary; real RCA needs Claude (BLOCKED) |
| C10 | Agent | Q10 "What does ORA-01652 mean?" | BLOCKED | needs Claude; demo: "couldn't match that to a data product or a table" |
| C11 | Agent | Q11 write SQL for ETL_AUDIT | BLOCKED | needs Claude; demo: find_table message only |
| C12 | Agent | Q12 logical data model for telco billing | BLOCKED | needs Claude; demo: find_table message only |
| C13 | Agent | Q13 "send me an Excel of the late products" | PARTIAL | primary=file, no file produced in demo (D-01) |
| C14 | Agent | Q14 "make a PDF report of this analysis" (cold / in-chat) | PARTIAL | in-chat with a named product: primary=report but no file; cold: "couldn't find a table named like make pdf this" |
| C15 | Agent | Q15 "hi, what can you do?" | FAIL | "I couldn't match that to a data product or a table" - no capability answer |
| C16 | Agent | Answer-level "PDF report" and "Excel" buttons | FAIL | click sends a new ask that answers "I couldn't find a table... SCHEMA.TABLE_NAME"; no file (D-01); c-pdfbtn.png |
| C17-PNG | Agent | Chart download PNG | PASS | 56954 bytes; valid file signature; xlsx sheets Overview/Charts/Data/Palette + native chart; pptx 45 parts, slide 1 titled; docx text present; HTML 0 remote refs |
| C17-CSV | Agent | Chart download CSV | PASS | 479 bytes; valid file signature; xlsx sheets Overview/Charts/Data/Palette + native chart; pptx 45 parts, slide 1 titled; docx text present; HTML 0 remote refs |
| C17-HTML | Agent | Chart download HTML | PASS | 1132808 bytes; valid file signature; xlsx sheets Overview/Charts/Data/Palette + native chart; pptx 45 parts, slide 1 titled; docx text present; HTML 0 remote refs |
| C17-PowerPoint | Agent | Chart download PowerPoint | PASS | 38964 bytes; valid file signature; xlsx sheets Overview/Charts/Data/Palette + native chart; pptx 45 parts, slide 1 titled; docx text present; HTML 0 remote refs |
| C17-Excel | Agent | Chart download Excel | PASS | 12142 bytes; valid file signature; xlsx sheets Overview/Charts/Data/Palette + native chart; pptx 45 parts, slide 1 titled; docx text present; HTML 0 remote refs |
| C17-PDF | Agent | Chart download PDF | PASS | 82061 bytes; valid file signature; xlsx sheets Overview/Charts/Data/Palette + native chart; pptx 45 parts, slide 1 titled; docx text present; HTML 0 remote refs |
| C17-Word | Agent | Chart download Word | PASS | 67011 bytes; valid file signature; xlsx sheets Overview/Charts/Data/Palette + native chart; pptx 45 parts, slide 1 titled; docx text present; HTML 0 remote refs |
| C18 | Agent | Executive report file download (owner) | PASS | PDF v1.4, 6 pages, text extracts |
| C19 | Agent | Copy answer (clipboard) | PASS | text on clipboard; Markdown and plain-text variants pass |
| C20 | Agent | Copy tables TSV/CSV | BLOCKED | menu items disabled: "This answer has no table" |
| C21 | Agent | Copy SQL / Save query / Saved queries tab | PASS | saved query listed with Run; c-savedq.png |
| C22 | Agent | Focus mode: button, Ctrl+Shift+F, Escape | PASS | ?focus=1 toggles; c-focus.png |
| C23 | Agent | Chat rename (menu+Enter, dblclick+Escape cancels) | PASS |  |
| C24 | Agent | Pin to top | PASS | c-pinned.png |
| C25 | Agent | Projects: create, move chat in | PASS | count 1; c-projmoved.png |
| C26 | Agent | Search by message text; no-match hides | PASS | 7 hits for "Customer Accounts" |
| C27 | Agent | Ctrl+K switcher | PASS | c-ctrlk.png |
| C28 | Agent | Delete chat | PARTIAL | inline Delete/Keep confirm shown (c-delete-confirm.png); audit log records CONVERSATION_DELETED; my UI check was ambiguous because identical-titled chats exist |
| C29 | Agent | Draft kept per chat across switching + Draft marker | PASS |  |
| C30 | Agent | Composer auto-grow and cap | PASS | 60 -> 192 -> 450 px cap |
| C31 | Agent | Usage toggle | PASS | c-usage.png |
| C32 | Agent | Library collapse / Show | PASS | c-lib-collapsed.png |
| D1 | Pages | DQ trending run, chart, flagged days | PASS | d-dq-run.png, layout and contrast good |
| D2 | Pages | Volume trending loading overlay | PASS | with a 2.5 s delay: "Running query... 0.7 s" panel; d-vol-loading2.png (at demo speed it is instant) |
| D3 | Pages | Chart Download menu (6 formats) and Expand | PASS | d-vol-dlmenu.png, d-vol-expand.png |
| D4 | Pages | Load trending run | PARTIAL | page renders and runs, only visual check (d-load-run.png) |
| D5 | Pages | Data compare env dropdown lists all envs, "(no access)" disabled | PASS | DEV,QA,PROD (no access)[disabled] for the scoped editor |
| D6 | Pages | Data compare column-profile bar chart, hatch, pills | PASS | d-cmp-ok.png |
| D7 | Pages | Data compare zero-row warning + Change dates | BLOCKED | demo data returns a NEGATIVE row count for an empty date range (D-04) so the 0-row state is never reached |
| D8 | Pages | Compare against an env the user has no access to | FAIL | default Side B = PROD (no access): Compare does nothing, only 403 in network (D-03) |
| D9 | Pages | Pipeline Health (Horizon) status page | PASS | f-light_horizon.png |
| D10 | Pages | Configurator EH list; S3 export "New config" contrast | PASS | f-light_configs_s3.png: dark text on white, clear |
| D11 | Pages | Pipeline builder: Draft pipeline, remove x on a draft, button not squeezed | PASS | button 325x40 px; 4 -> 3 removes; d-pipe-draft.png |
| D12 | Pages | Verity Profile table progress panel | PASS | "Profiling CHARTER.ACCOUNT", clock, "Profiling: working, 0 percent"; e-verity-profiling.png |
| D13 | Pages | Verity Start the loop panel | PASS | Stop button, "1 running 0:01" marker, step 8 of 10; e-verity-loop.png |
| D14 | Pages | Pulse Board labels not cropped in light mode | PARTIAL | nothing cropped; connector lines still run through the Fact-check / SQL check / Forecaster labels (D-13); e-verity-loop.png |
| D15 | Pages | S2TM upload of generated xlsx, scan, inventory with per-table DB link box | PASS | 4 tables, 4 link inputs; e-s2tm-scan.png |
| D16 | Pages | S2TM review and builder steps | BLOCKED | Continue stays gated by unreachable demo tables; the Claude builder needs Claude |
| D17 | Pages | SQL analysis run, Download menu (6 formats), CSV/xlsx files | PASS | csv 1,862 B, xlsx 10,988 B |
| D18 | Pages | SQL result persists after navigation; Clear result; blocked statement refused | PASS | 400 on DELETE statement |
| D19 | Pages | Admin pages (Users, audit, connections, registry) | PASS | load without errors; f-light_admin_users.png |
| E1 | Persistence | S2TM scan survives navigation + reload (banner) | PASS |  |
| E2 | Persistence | Running-job marker shows on another page | PASS | e-marker.png; "Finished while you were away" toast |
| E3 | Persistence | Cancel from the marker (UI) | BLOCKED | demo profile job finishes in ~2 s; race lost. API cancel verified: state=cancelled |
| E4 | Persistence | Sign-out removes kept state and stops jobs | PASS |  |
| F1 | Cross-cutting | Console and network errors on 35 routes x light/dark | FAIL | every page load: 403 POST /api/v1/so/ux-event (D-02); 401 /auth/me on /login (expected); no page exceptions, no 5xx |
| F2 | Cross-cutting | axe-core 4.x, 12 key pages + login, light and dark | FAIL | 0 critical; 1 serious (color-contrast 4.41:1, /admin/users light); moderate heading-order on 9 pages; minor aria-allowed-role, empty-table-header |
| F3 | Cross-cutting | No horizontal scroll at 1440/1024/768/390 (35 routes) | PASS | scrollWidth - innerWidth = 0 everywhere |
| F4 | Cross-cutting | Forbidden words premium / command center / copilot | FAIL | "copilot" appears as the category column on /govern/audit (about 90 rows) and once on /govern/health; premium / command center none (D-11) |
| F5 | Cross-cutting | No black backgrounds | PASS | none >20,000 px2 found on 70 page loads |
| F6 | Cross-cutting | No purple / violet | FAIL | SQL editor syntax colours rgb(119,0,136) light and rgb(215,166,255) dark (D-10); nothing else |
| G1 | API | Anonymous /api/v1 endpoints refused (253 checked) | PASS | 401/403 everywhere except public auth endpoints (422 validation) and logout 500 (D-07) |
| G2 | API | CSRF on state-changing calls | PASS | missing / wrong token -> 403 on POST |
| G3 | API | File download refuses another user and anonymous | PASS | owner 200; other user 404; anon 401; traversal 404; daa ids 404 |
| G4 | API | Security headers | PARTIAL | nosniff, X-Frame DENY, Referrer, Permissions, CSP on the page, no-store; no HSTS (plain http here); CORS preflight 405 |
| G5 | API | No secrets in responses (77 GET endpoints scanned) | PARTIAL | no password/hash/token fields; but GET /glean-bridge/key returns the bridge key to any role from VIEWER (D-12) |
| G6 | API | Role enforcement (editor on admin endpoints) | PASS | 403 on /admin/users, approve, role patch, usage, retention |
| G7 | API | Session revoked at logout; replay refused | PASS | 401 after logout |
| G8 | API | Interactive docs exposure | PARTIAL | /docs, /redoc, /openapi.json open to anonymous (D-12) |

## Agent routing table (15 questions, API)

All 15 were answered by "Deterministic evidence investigator (no LLM; DAA intent engine + approved tools)", 0 tokens: Claude is not connected in demo. Per question: intent / route / tools: health lookup portfolio_status; lookup lookup find_table; why analysis product_status+load_history+downstream_impact; compare compare 5 tools; lineage lookup product_status..; exec report (file); doc file find_table+portfolio_status; html report find_table; long RCA compare portfolio_status; ORA explain find_table; sql sql_write find_table; model analysis find_table; excel file find_table+portfolio_status; pdf report find_table; hello lookup none. Raw data: `/tmp/claude-0/qa_scratch/ask_out.json`.

## What I could not test, and why

- Anything that depends on Claude, Jira or Oracle (none exists here): real RCA from the long brief, "I want the html", "document I can download" file creation, ORA/SQL/model answers, Claude test builder, the Deep warning, MCP tool servers, wildcard schemas, the real Oracle move transaction (ORA-02292 / ORA-02290 paths), queued-locally requests (the demo accepted requests directly).
- A session that is already open when the move becomes mandatory (428 MIGRATE_REQUIRED + redirect): demo sessions do not survive a server restart, so the state cannot be staged (A24).
- Cancel from the running-job marker in the UI: demo jobs complete in about 2 s (API cancel verified).
- Data compare zero-row warning, TSV/CSV copy (no table in the answer), S2TM review/builder steps beyond the table list, `jordan.smith@cox.com` itself (the same move was run with editor@cox.com, admin@cox.com, viewer@cox.com; jordan was not used).
- Real-browser stuck-cover on throttled CPUs, Safari/Firefox, and screen-reader behaviour.

Note: the three Cox demo users were moved to qa.*@spectrum.com in my private data copy only; the real `data/` directory was not touched.