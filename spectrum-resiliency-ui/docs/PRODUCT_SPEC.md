# Product spec — Spectrum Resiliency One

One URL, one sign-in, one environment selector, one assistant. For BI production support (on-call engineers, data product owners), configuration builders, approvers and leadership.

## Roles and capabilities

Roles come from the Studio's identity model and are **per environment** (e.g. `DEV:EDITOR, QA:VIEWER`). Capabilities are checked on the server for every request in the request's environment.

| Capability | VIEWER | EDITOR | ADMIN |
|---|:-:|:-:|:-:|
| `data.view` – Horizon, products, incidents, lineage, reports | ✓ | ✓ | ✓ |
| `analysis.run` – Analyst, guarded SQL analysis | ✓ | ✓ | ✓ |
| `incident.triage` – acknowledge, investigate, notes, verify, close; unified audit | | ✓ | ✓ |
| `action.propose` / `config.edit` – remediation proposals, start approved recovery, EH/S3 config edits | | ✓ | ✓ |
| `action.approve` – approve/reject (never one's own proposal) | | | ✓ |
| `users.admin`, `credentials.manage` | | | ✓ |

## Navigation and routes

| Group | Page | Route | Origin |
|---|---|---|---|
| Overview | Horizon | `/horizon` (landing; `/` and `/dashboard-old`, `/overview`… redirect) | new |
| | My workspace | `/workspace` | new |
| Monitor | Data products | `/products`, `/products/:id` | new |
| | Incidents | `/incidents`, `/incidents/:id` (workspace) | new |
| | DQ trending | `/dq/trending` | Studio |
| | Volumes (load trending, daily/hourly/monthly windows, per-column) | `/dq/load` | Studio |
| | Run history and audit insights | `/dq/insights` | Studio |
| | Configuration overview | `/dashboard` | Studio |
| Investigate | Lineage and impact | `/lineage?focus=` | new |
| | Data comparison | `/dq/compare` | Studio |
| | SQL analysis (guarded) | `/investigate/sql` | new (guard from DAA + Studio) |
| | Config comparison | `/studio/compare` | Studio |
| Build | EH configurations / S3 export (list, create, edit, lint, preview, test run) | `/configs/eh`, `/configs/s3`, `…/new`, `…/edit` | Studio |
| | Pipeline builder, Multi-create, Bulk update, Config SQL studio | `/studio/*` | Studio |
| | Test and validate (AI reliability / Verity) | `/ai/reliability` | Studio |
| | S2TM testing | `/ai/s2tm` | Studio |
| Intelligence | Analyst (also a drawer on every page, Ctrl+J) | `/intelligence/analyst` | new UI on DAA engines |
| | Executive reports | `/intelligence/reports` | new (Studio report kit) |
| Govern | Releases and approvals | `/govern/approvals` | new |
| | Audit trail (unified) + query log | `/govern/audit` | new |
| | Studio audit log, Users and roles, Field registry, Connections | `/admin/*` | Studio |
| | System health | `/govern/health` | new |

Every previous Studio URL keeps working through redirects (`/eh/configs`, `/dq-trending`, `/ai-reliability`, `/access`, …). Filters on Horizon, Products and Incidents live in the URL, so links preserve them.

## Global UX

Sticky header: palette search (Ctrl+K: products, incidents, configs, pages, favorites, recents), DEMO/Live freshness chip with the evaluation clock, session timer, environment switcher (role per env), notifications (unacknowledged incidents + approvals), density (comfortable/compact), light/dark theme, account. Analyst drawer on every page receives page context (product, incident, business date). Loading skeletons, explicit error states with retry, empty states with a next action, permission messages naming the role needed.

## First-class journey (implemented, automated in `frontend/e2e-so/journey.mjs`)

1. Horizon shows Contact Dictionary **ZERO VOLUME** (completed on time with 0 rows on a scheduled, non-expected-zero day) and its SEV1 incident; the partner feed downstream also shipped empty.
2. Incident workspace: evidence (0 rows vs band, today's run, header-only upstream file of 118 bytes, target rows), 30-day chart with band, downstream impact, runbook.
3. Acknowledge → Investigating.
4. "Ask why": plan, live tool steps with query ids, streamed narrative; inferred cause (*header-only source file*, high confidence, rule shown), recommendations, "How was this determined?" with provenance and assumptions. Follow-ups: *show source SQL*, *compare with last week*, *same for QA/PROD* (RBAC enforced), *explain anomalies*, *chart this*, *create report*, *continue*; Stop cancels.
5. Propose recommended actions → dry-runs (idempotency check: 0 rows already loaded → APPEND re-run cannot duplicate); Tier 1 re-run needs approval.
6. An approver (different person) approves from the inbox.
7. Start recovery (DEMO simulation: source re-send, re-run, downstream re-delivery appear on the timeline).
8. Verify values: status engine + band + **target table rows = audit TGT_ROW_CNT** via a cited guarded query + downstream checks → VERIFIED; linked partner-feed incident resolved by the parent.
9. Close; Horizon shows RECOVERED; executive PDF/Excel report generated from the live evaluation.

## Demo scenarios (synthetic, labelled)

Healthy portfolio (Labor Snapshot, Service Bulk Dashboard, Video Viewership — recovered from yesterday's late load); missing daily load / SLO miss (Work Order Fact, blocked by failed Work Order Staging with ORA-01652); zero volume with calendar/grace semantics (Contact Dictionary; Sundays are expected-zero and shown as gaps, not failures); DQ rejection spike with sample rows (Customer Accounts, `NN_BILLING_SYSTEM_CD` concentrated in source CSG-EAST-2); Oracle→S3 export issue (Labor Extract: 7 of 8 parts, no `_DONE`, header-excluded counts vs source); running inside the window (Billing Revenue — IN PROGRESS); window not open (Mobile Activations, Pacific — NOT STARTED); planned maintenance (Network Usage — SUPPRESSED); month-end calendar (Subscriber Monthly — NO DATA).

## Feature inventory carried over (verified reachable)

Studio: EH & S3 config CRUD with lint/preview/test-run, explorer, compare, bulk update, multi-create, pipeline builder, config SQL studio, DQ trending (methods, error codes, rejected rows, rules), load trending (bands, windows, per-column, Excel export), data compare, audit insights, AI reliability/Verity (generation, guards, critique, reporting), S2TM v1/v2, users/RBAC/env roles, field registry, connections, Studio audit, usage analytics, report kit. DAA (library, all tests green): SQL guard, intent/intake/clarify, orchestrator, runs/journal/SSE replay, memory, skills store, catalog/discovery/knowledge, datasets (Parquet/DuckDB), profiler, anomaly, critique/evaluation, renderers (PDF/DOCX/XLSX/HTML/MD/diagrams/dashboards), Claude Code runner + MCP server + vault.
