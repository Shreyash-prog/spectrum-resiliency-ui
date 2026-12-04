# Merge audit — Resiliency Studio 2.5.7 + Data Analysis Agent 7.9.0

Inputs (preserved untouched in `/home/user/sources/` with the original zips):

| Archive | Integrity | Contents |
|---|---|---|
| `cox-eh-studio-2.5.7-source.zip` | SHA-256 `8de7ce2d…2dce` **matches** the supplied `.sha256`; `unzip -t` clean | FastAPI backend (~33k lines Python, 23 routers, 46 services), React 18 + TS + Vite UI (~14.5k lines), YAML config, RHEL bundle/deploy scripts, pytest + Vitest + Playwright suites |
| `data_analysis_agent_v7.9.0.zip` | No checksum supplied; `unzip -t` clean | FastAPI backend (~46k lines Python incl. tests), plain HTML/JS UI with vendored ECharts/Mermaid/D3, 13 Oracle DDL scripts, systemd/nginx deploy, pytest suite |

## Baseline tests (before any change, Python 3.11, no database)

| Suite | Result | Notes |
|---|---|---|
| Studio backend pytest | **436 passed, 3 skipped** | demo-mode in-memory stores |
| DAA pytest | **434 passed, 3 failed** | the 3 failures were in a *test-only* Oracle→DuckDB shim (`test_profiler.py`) that newer sqlglot output broke; fixed in the integration (1 line, test file only) |
| Studio Vitest | 38 passed | |

Environment findings: the Studio pins `scipy==1.13.1` (no Python 3.13 wheels → use the RHEL-matching 3.11); DAA's `mcp>=2` needs newer FastAPI/Starlette/PyJWT than the Studio pins; DuckDB 2.0 and pyarrow ≥18 are incompatible with the pinned numpy 1.26 — both pinned to compatible lines.

## What each product really is (verified in code)

**Resiliency Studio** — EH/S3 configuration manager for `CHARTER.INFA_PROCESS_METADATA_CFG` with real controller-table writes; per-request environment (`X-EH-Env`), per-env RBAC re-read on every request, bcrypt users in `APP_USERS`, JWT bearer stored in `localStorage`; a complete demo mode with in-memory fakes; DQ/load trending with baselines (pure functions); Verity AI reliability loop driven through **Glean via a browser-extension DOM bridge**; S2TM; audit insights; usage analytics; report kit (PDF/XLSX/HTML/PPTX). A scheduled **config scanner** exists (learned config patterns), not an alerting system — there was no incident or SLO capability.

**Data Analysis Agent** — conversational analysis where each user's own Claude Enterprise seat runs Claude Code CLI with a DB-scoped MCP server; real guarded SELECT execution (`sql_guard`), detached resumable runs with journals and SSE replay, intent/intake/clarification engines, memory, skills, catalog/discovery, DuckDB datasets, critique/evaluation, rich renderers. **Requires Oracle for its own app schema (DAA_* tables)** — there is no demo/no-DB mode; its web app cannot start without the app pool.

## Decision matrix

| Component | Source | Decision | Reason / evidence |
|---|---|---|---|
| React + TS + Vite shell, UI kit, routes | Studio | **KEEP** as the unified frontend | Mature, typed, tested, branded; DAA UI is untyped plain JS |
| Studio routers (configs, studio, DQ, load, compare, AI reliability, Verity, S2TM, users, registry, connections, audit, usage) | Studio | **KEEP unchanged**, mounted in the unified app | 436 tests pass in the unified process |
| JWT in `localStorage` | Studio | **REPLACE** for browsers with HttpOnly SameSite=Strict cookie + CSRF double-submit; bearer kept for scripts/extension | XSS-exfiltratable token; `app/platform/security.py` |
| CORS `allow_origins=*` + credentials | Studio | **REPLACE** with same-origin (optional allowlist) | Unsafe once sessions are cookies |
| Unhandled-error handler echoing exception text (`ORA-…`, DSN hints) | Studio | **REPLACE** with reference-id message; DSN/user/password redaction | `app/unified.py` |
| `sql_safety` guard + sensitive-table list | Studio | **MERGE** with DAA `sql_guard` into one chain | `app/resiliency/guarded_sql.py` |
| `sql_guard` (SELECT-only, schema allowlist, banned packages, DB links, row cap) | DAA | **KEEP / MERGE** (first stage of the chain) | |
| Detached runs + journal + SSE replay (`runs.py`) | DAA | **KEEP, reused directly** for Analyst runs | `app/copilot/runs.py` |
| Intent / intake / clarification engines | DAA | **KEEP, reused** by the Analyst planner | |
| Anomaly engine (robust stats, change points, CUSUM) | DAA | **KEEP, reused** as a Analyst tool | `detect_anomalies` |
| Claude Code runner + MCP server + vault (per-user seats) | DAA | **KEEP** behind a provider adapter (`claude_cli`) | Needs DAA app schema, `claude` binary, identity link — LIVE only |
| DAA app/auth (cookie sessions in `DAA_SESSIONS`) | DAA | **DEPRECATE for the UI path**; identity linking via `so_identity_links` (explicit verification, never email matching) | One login is the Studio identity |
| DAA plain-JS UI | DAA | **KEEP in tree** (`backend/daa_home/static`) for its original deployment during transition; not served by the unified app | Replaced by the Analyst UI |
| DAA renderers (docx/typst/html/xlsx), dashboards, skills store, memory, evaluation | DAA | **KEEP** as library (all 437 DAA tests pass in the unified tree); used through the `claude_cli` provider in LIVE | Need DAA_* tables |
| Load-trending baseline cleaning/band | Studio | **REUSE** in the status engine | `_clean_baseline`, `_compute_baseline_stats` |
| Report kit | Studio | **REUSE** for executive reports | PDF/XLSX/HTML/PPTX |
| Floating Glean chat (localStorage conversations, DOM bridge) | Studio | **DEPRECATE behind flag** `VITE_SO_GLEAN_CHAT=1` (code kept) | Duplicate assistant + independent state; DOM automation is fragile. Verity still uses the bridge where configured |
| Sidebar Verity Pulse widget | Studio | **MOVE** — remains on the Test & validate page | Calmer shell |
| Data products, SLO status engine, incidents, approvals, lineage, Analyst, executive report, unified audit | — | **NEW** bounded contexts | No equivalent existed in either product |

## Overlaps and conflicts found

* Two assistants (Glean chat in Studio, Claude in DAA) with separate conversation stores → one Analyst, server-side, owner-isolated.
* Two identity stores (Studio `APP_USERS`, DAA `DAA_USERS`), both email-keyed → Studio identity is canonical; DAA accounts link only through an explicit, verified link record.
* Two SQL guards with different rule sets → chained; the stricter of both applies.
* Both packages are named `app` → DAA imported as package `daa` (only `-m app.mcp_server` and test imports needed changes; DAA assets moved under `backend/daa_home`).
* Python dependency conflict (FastAPI 0.115 vs `mcp>=2`) → one resolved, frozen environment (`backend/requirements-unified.txt`), all three test suites green on it.

## Security risks identified before connecting systems

See `SECURITY_REVIEW.md`: localStorage JWT, wildcard CORS with credentials, raw exception text to users, placeholder JWT secret accepted outside demo (warning only), no server-side revocation on logout, inline script blocking a strict CSP, open redirect through `?next=`, browser-reachable router advisory, DAA engines that depend on a non-read-only Oracle user (`CHARTER` with `SET TRANSACTION READ ONLY`).
