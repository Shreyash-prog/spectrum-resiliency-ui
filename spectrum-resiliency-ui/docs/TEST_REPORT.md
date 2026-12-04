# Test report — 2026-11-05

Reference environment: cloud Linux container, 4 vCPU Intel Xeon @ 2.10 GHz, 15 GB RAM, Python 3.11.x, Node 22, Chromium (host-provided) driven by Playwright 1.49.1. Application in DEMO mode (synthetic data). Raw logs: `docs/pytest-final.log`, `docs/journey-run.log`, `docs/screenshots/journey-results.json`, `docs/screenshots/axe-*.json`, `docs/perf.json`.

## v1.5 Claude cost control (2026-11-05)

| Check | Result |
|---|---|
| New backend tests (`tests/test_so_claude_budget.py`, with a stand-in Claude that reports cost) | **PASS: 13 / 13.** Five covered questions never call Claude. An open-ended question goes to Claude on the lean profile (sonnet, 12 rounds or fewer, single pass) with the gathered evidence, and cost and tokens are recorded. A deep dive on request works, and repeating it is reused for free and per person. The budget blocks Claude below the reserve and falls back to a full evidence answer with the reason. Per-user and team-pool scopes. A person raises their own cap and Claude is unblocked; caps above the ceiling, negative caps and missing CSRF are refused; changes are audited. The team pool is admin-only. Administrators see usage by user. DEMO never calls Claude. DAA limits only tighten. |
| Backend (`bin/so test`) | **PASS: 930 passed, 3 skipped** |
| Journey | **PASS: 51 / 51**, including the engine/cost badge ("Evidence engine · $0.00", 100% without Claude) and changing the cap to $40 |
| Live Claude cost | NOT RUN: DEMO has no Claude, so real per-question spend is not measured yet |

## v1.4 Insight Agent: Jira and database switch, read-only (2026-11-05)

| Check | Result |
|---|---|
| New backend tests (`tests/test_so_jira_connections.py`) | **PASS: 15 / 15.** Token encrypted at rest, absent from every response and the audit trail, per user, CSRF required; Jira client GET-only with an endpoint allowlist, https-only address with no credentials in it; cited `J-…` answers, open-only filter, single-issue summary; only onboarded connections listed (no credentials), unknown connection refused on `/so/sql` and in the agent; DELETE/UPDATE/INSERT/MERGE/DROP/TRUNCATE/`FOR UPDATE`/PLSQL refused on a switched connection; schema narrowing; connection recorded in the query log. |
| Backend (`bin/so test`) | **PASS: 917 passed, 3 skipped** |
| Journey | **PASS: 49 / 49**, four new checks: onboarded connections with a Read-only badge, Jira token shown back only as `…last4`, Jira answer with `J-…` citation, switched connection refused `CHARTER` with the guard's schema message. |
| Vitest and `tsc -b` | PASS: 40 passed, 0 type errors |
| Live Jira, live Oracle | NOT RUN (DEMO synthetic Jira and warehouse; no production systems touched) |

Defect found and fixed: the database picker and the chat panel held separate copies of the choice, so the agent kept using the default database. The first versions of one backend test and one journey check accepted any error as a refusal, so they passed anyway. Both are now strict: they require the guard's schema message and the logged connection.

## v1.3 Resiliency UI: sign-in, workspace cards and glass areas (2026-11-05)

| Check | Result |
|---|---|
| End-to-end journey (`frontend/e2e-so/journey.mjs`, rewritten for the new flow, fresh demo data) | **PASS: 49 / 49.** Covers sign-in (guide, 20 choices, real refusal and success), the HttpOnly session, cards per role (editor 5, admin 6) and card counts that match the API. Also covers the area rail limited to its area, every page inside its own workspace, Enter on a card, back to the cards, Control Room refused to an editor, the incident (evidence, acknowledge, investigate, the Analyst's cited answer and follow-ups) and that the incident page has no remediation, approval or recovery controls. Plus reports, the SQL guard, loading state, light/dark, tablet and phone without horizontal scroll, reduced motion, sound persistence, the four modules and viewer 403. |
| axe (sign-in, workspaces, Horizon, incident, reliability map, exception flow, light lineage) | PASS: 0 serious or critical |
| Backend (`bin/so test`) | **PASS: 902 passed, 3 skipped** (unchanged) |
| Frontend unit (Vitest) and `tsc -b` | **PASS: 40 passed**, 0 type errors |
| CSP (`script-src 'self'`, no bypass) across sign-in, cards and five area pages | PASS: 0 violations; the film plays under the policy |
| Sound audibility | NOT RUN (headless browsers have no audio); toggle state and persistence verified |
| Live Oracle, SSO, real Claude seats | NOT RUN (no production systems touched) |

Evidence: `docs/screenshots-v13/` (screenshots, `journey-results.json`, axe reports) and `docs/spectrum-resiliency-ui-v1.3.mp4`.

## v1.2 cinematic experience (2026-11-05)

| Check | Result |
|---|---|
| End-to-end journey (`frontend/e2e-so/journey.mjs`) | **PASS: 43 / 43**. Adds the intro sequence; the persistent canvas across 6 sections with the right presets; sound off by default, opt-in and persisted; exception flow with investigation; file exports; volume trending with anomalies and drill-down; reliability map; a no-WebGL fallback; reduced motion. |
| axe on Horizon, exception flow, file exports, volume trending and reliability map (dark) | PASS: 0 serious or critical, after fixes (link contrast, dimmed-node contrast, nested-interactive SVG role, a role-less `aria-label`, recharts scatter `role=img`) |
| Responsive: 834 px and 390 px, no horizontal scroll | PASS (after collapsing header controls below laptop width) |
| Frame rate, software rendering (SwiftShader, 4 vCPU) | 2 fps → **17 fps** after the software-mode changes; 22 fps with 3D off (the container's ceiling). Not measured on a GPU here. |
| Sound audibility | NOT RUN (headless recording has no audio); behavior verified via state and persistence checks |

## Summary

| Suite | Result |
|---|---|
| Backend: Studio tests + DAA tests + Spectrum One tests (one process, unified environment) | **PASS — 902 passed, 3 skipped, 0 failed** (219 s) |
| Frontend unit (Vitest): Studio tests + `safeNext` | **PASS — 40 passed** |
| TypeScript `tsc -b` | **PASS** — 0 errors |
| Production build (`vite build`) | **PASS** |
| End-to-end journey + visual evidence (`frontend/e2e-so/journey.mjs`) | **PASS — 30 / 30 checks**, 52 screenshots |
| Accessibility (axe-core, WCAG 2.0/2.1/2.2 A+AA tags) on login, Horizon, incident, dark lineage + manual probes of 12 more pages | **PASS for all new pages** (0 serious/critical); 2 pre-existing findings on the Studio config editor — see below |
| CSP compliance (7 pages browsed under `script-src 'self'`) | **PASS** — 0 violations |
| Studio's own Playwright suite (`frontend/e2e`, 14 specs) | **NOT RUN** — it expects the Studio's separate backend/SPA server pair; its routes are covered by the journey's page sweep |
| LIVE Oracle, LIVE `claude_cli` provider, scheduler re-runs, SSO | **NOT RUN** — no Oracle, Claude seat tokens or scheduler in this environment (by design: no production systems touched) |

## Requirement checks (evidence)

| Check | Result | Evidence |
|---|---|---|
| Login / logout / wrong password | PASS | journey steps 3–4; `test_cookie_session_csrf_and_logout_revocation` |
| Session is HttpOnly cookie, no token in storage | PASS | journey: `httpOnly=true sameSite=Strict storageKeys=[]` |
| CSRF required on unsafe calls; rotated per sign-in | PASS | pytest (stale token → 403, missing → 403) |
| Logout revokes the session server-side | PASS | pytest (copied cookie → 401) |
| Expiry | PASS (existing) | Studio `test_studio_auth.py` (expired tokens), UI session timer |
| Role restrictions (viewer cannot triage/propose; editor cannot approve; proposer cannot approve) | PASS | `test_viewer_cannot_triage_or_propose`, lifecycle test, journey "Viewer … 403" |
| Environment isolation (no role in PROD → 403; QA role = VIEWER) | PASS | `test_environment_isolation`; Analyst "same for PROD" refused |
| Horizon wiring and status distinctions | PASS | journey: 9 statuses rendered; `test_engine_distinguishes_operational_statuses` |
| Zero-volume vs no-data vs not-started vs late (grace) | PASS | `test_expected_zero_day…`, `test_late_vs_not_started_depends_on_grace`, `test_month_end_calendar` |
| DST-correct deadlines | PASS | `test_deadline_is_dst_aware` (CDT→CST, 1 Nov 2026) |
| Export completeness (parts, done file, header-excluded rows) | PASS | `test_export_completeness_reasons` |
| Config CRUD / dry-run / test-run / compare | PASS (Studio suites, demo stores — writes only to in-memory fakes) | Studio `test_compare.py`, `test_config_testrun.py`, `test_bulk_script.py`, … |
| DQ and load trending with known datasets | PASS | Studio `test_analytics_trending.py`, `test_dq_methods.py`, `test_load_trending_ranges.py` |
| Incident create → ack → investigate → propose → approve → recover → verify → close | PASS | pytest lifecycle test + journey steps 12–21 |
| Illegal transitions refused; closing early needs a reason | PASS | pytest (VERIFIED from DETECTED → 409); API smoke |
| Analyst streaming, follow-ups, cancel, re-attach machinery | PASS | journey (plan/tools/text stream, *show source SQL*, *compare with last week*, Stop); DAA `test_runner_long.py` / runs tests |
| Analyst evidence: cited query ids, cause + rule, provenance | PASS | journey + `test_copilot_answer_is_cited_and_isolated` |
| Exports (PDF / XLSX) | PASS | journey download 11 KB XLSX; pytest `%PDF` / `PK` signatures |
| SQL guard rejects DML/DDL, DB links, SYS, packages, other schemas, FOR UPDATE, chaining | PASS | `test_guard_rejects_unsafe` (10 cases) + DAA `test_sql_guard.py`, `test_guard_fuzz_v72.py` |
| No cross-user conversation / run / report access | PASS | pytest (404 for another user) |
| Responsive (tablet 834, phone 390), no horizontal scroll | PASS | journey: overflow 0 px both |
| Keyboard: Ctrl+K palette navigation, Ctrl+J Analyst, focus visible | PASS | journey palette step |
| Reduced motion | PASS | journey: ambient animation duration 1e-05 s |
| Light / dark theme | PASS | screenshots 28-*; axe clean in dark |
| Loading / error / empty / permission states | PASS | screenshots 01b (error), 23b (guard refusal), 26 (loading); empty states in Incidents/Approvals |

## Accessibility detail

Fixed during testing: status chip contrast (3.4–4.5:1 → ≥ 5:1), closed Analyst drawer focusable while `aria-hidden` (now `inert`), white text on light violet/red in dark mode, unnamed CodeMirror editors (fixed for the whole Studio), small link targets, React Flow attribution contrast. Remaining (pre-existing Studio config editor): `scrollable-region-focusable` on a read-only CodeMirror scroller and one partially obscured button (`target-size`) — listed in CHANGELOG pending.

## Performance (reference environment above, DEMO data, 12 requests each)

| Endpoint | p50 | p95 | Budget |
|---|---|---|---|
| Horizon (evaluates 13 products, ~10 queries) | 324 ms | 342 ms | < 1 s ✓ |
| Products | 324 ms | 348 ms | < 1 s ✓ |
| Product detail | 113 ms | 125 ms | < 500 ms ✓ |
| Incidents | 7 ms | 8 ms | < 200 ms ✓ |
| Lineage | 326 ms | 365 ms | < 1 s ✓ |
| Studio config list | 38 ms | 55 ms | (existing) |
| Analyst: first tool event / full answer | 29 ms / 256 ms | | first event < 2 s ✓ |

Bundle: initial JS `index` 364 KB (113 KB gz) + `react` 209 KB (69 KB gz) ≈ **182 KB gz** before route chunks; heaviest lazy chunks: CodeMirror 456 KB, charts 420 KB, Lineage (React Flow) 163 KB — loaded only on the pages that need them. Total `frontend_dist/assets` 2.7 MB uncompressed.

## Defects found and fixed during testing (selection)

1. Analyst "show source SQL" crashed (`KeyError: row_count`) — provenance field name; fixed.
2. Oracle date arithmetic (`SYSDATE - 3`, `TRUNC(x,'DD')`) failed in the DuckDB demo executor — AST rewrite added.
3. Audit timestamps used wall clock while the demo clock showed 10:45 — one clock for audit rows.
4. Today's DQ rows missing for products without a spike ("0 vs 241") — generator fixed.
5. Login decorative lanes overlapped the headline — masked away from the text column.
6. Lineage unreadable with 18 consumer nodes — consumers toggle, auto-on when tracing.
7. Expected-zero Sundays drew as dips identical to the incident — rendered as gaps with an explanation.
8. Event times in the browser's zone vs Eastern demo clock — standardised on the ops time zone.
9. Middleware composition failed when the Studio app had already started in-process — stack reset before composing.
10. DAA profiler test shim incompatible with sqlglot 25.24 output — one-line test fix (baseline failures now pass).
11. Inline script blocked strict CSP — externalised.
12. Phone layout: Analyst button covered content — icon-only below `sm`.
