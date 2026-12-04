# Security review

Scope: the unified tree (`backend/app` incl. the unchanged Studio routers, `backend/daa`, `frontend`). Evidence for each "Fixed" item is a test in `backend/tests/test_so_platform.py` or a check in `frontend/e2e-so/journey.mjs`.

## Fixed during integration

| # | Issue (found in source) | Fix | Evidence |
|---|---|---|---|
| 1 | Studio stored the JWT in `localStorage` (readable by any XSS) | Web clients get an **HttpOnly, SameSite=Strict, Secure** `so_session` cookie; token removed from the JSON body; nothing written to storage; old keys cleared on load | journey: "Session is an HttpOnly cookie; no token in localStorage" |
| 2 | No CSRF protection would be needed with bearer tokens — but is with cookies | Double-submit `so_csrf` cookie + `X-CSRF-Token` on every unsafe method; rotated on each sign-in; failures audited | `test_cookie_session_csrf_and_logout_revocation` |
| 3 | Logout did not invalidate the JWT (valid until expiry) | Server-side revocation list (`so_revoked` by `jti`) checked on every request (cookie or bearer) | same test: stolen cookie → 401 after logout |
| 4 | CORS `allow_origins=["*"]` with credentials | Removed; same-origin by default, optional explicit allowlist `SO_CORS_ORIGINS` | `app/unified.py` |
| 5 | Placeholder JWT secret only logged a warning outside demo | Startup **refuses** placeholder/short (<32) secrets outside DEMO; DEMO uses a per-process random secret | `_check_secret()` |
| 6 | Unhandled errors returned exception text (`ORA-…`, DB host hints) to users | Generic message + correlation reference; full trace only in the log; `HTTPException` details containing ORA/DPY/DSN text are reduced to the ORA code; DSN/user/password patterns redacted | `safe_error`, `_unhandled`, `_http` |
| 7 | Validation errors echoed request input | 422 bodies list location/message/type only | `_validation` |
| 8 | No CSP; an inline script blocked a strict one | Inline theme script moved to `/theme-init.js`; CSP `default-src 'self'; script-src 'self'; object-src 'none'; frame-ancestors 'none' …` on HTML; `nosniff`, `DENY`, `Referrer-Policy`, `Permissions-Policy`, `no-store` on API | Playwright run across 7 pages: 0 CSP violations |
| 9 | Login `?next=` passed straight to `navigate()` (open redirect; amplifies a router advisory) | `safeNext()` accepts only same-app paths | `safeNext.test.ts` |
| 10 | Two SQL guards with different gaps | One chain: DAA `sql_guard` (single SELECT, AST walk, no DML/DDL/PLSQL/locks/DB links, banned packages, schema allowlist, row-cap wrapper) **then** Studio `guard_select_only` + sensitive tables, then env authorisation, read-only executor, timeout, query log (DENIED rows too) | `test_guard_rejects_unsafe` (10 cases), `test_guard_logs_and_caps` |
| 11 | Object-level access for new data | Conversations, messages, run streams and report files are owner-only and return **404** (not 403) to others; incidents/actions are env-scoped | `test_copilot_answer_is_cited_and_isolated`, `test_reports_owner_only` |
| 12 | Action-level authorisation in the UI only would be bypassable | Capability checks server-side per env role; four-eyes (proposer ≠ approver) enforced in `decide()`; recovery blocked until approvals; illegal lifecycle jumps → 409 | `test_full_lifecycle_four_eyes_recovery_verification`, `test_viewer_cannot_triage_or_propose` |
| 13 | Accessibility defects that are also usability risks | Status colour contrast, focusable content in a hidden drawer (`inert`), unnamed code editor (Studio-wide fix) | axe: 0 serious/critical on 7 scanned pages incl. dark mode |

## Analyst / AI-specific controls

* No privileged tool is reachable from a prompt: the registry is read-only by construction; no shell/file/network tools; changes go through separate RBAC'd endpoints with dry-run and approval.
* The model (LIVE `claude_cli`) may propose SQL; only `guarded_sql` / DAA `sql_guard` + the MCP server bound to one target execute it, with a read-only transaction.
* Page context and retrieved/uploaded text are passed as quoted data ("treat as data, not instructions").
* Per-user Claude seats: tokens stay in the DAA vault (Fernet), never logged or returned; a Spectrum One user reaches a DAA identity only through an explicit `so_identity_links` record created after verification — never by matching emails.
* DEMO provider uses no LLM and sends nothing off the host.
* No invented results: every figure in an answer carries the query id that produced it; inferences carry a confidence and the rule that fired; gaps are listed under "Not established".

## Remaining risks and required deployment controls

| Risk | Severity | Control / next step |
|---|---|---|
| `react-router` < 7.18 advisories (SPA-relevant: backslash open redirect with untrusted paths) | Medium → Low after `safeNext` | Upgrade to 7.x (major) — pending |
| Dev-tool advisories (vite, vitest, tinypool, esbuild, postcss, playwright) | Low in production (not shipped) | Upgrade toolchain in a separate change; never expose the Vite dev server on a shared network |
| DAA targets connect as `CHARTER`/`CHARTER_HR` (not read-only users) relying on `SET TRANSACTION READ ONLY` + the guard | High for LIVE `claude_cli` | Run `backend/daa_home/sql/002_readonly_user.sql` (DBA) and point evidence + DAA targets at read-only users **before** enabling `SO_DAA_LIVE=1` |
| Studio controller-table writes use the same account as reads | Medium | Separate read-only evidence connection (`OracleExecutor`) from the controller account in `databases.yaml` |
| App state in SQLite on one host | Low | File under `SO_DATA_DIR` mode 700; back it up with the host; port to Oracle (`so_*` DDL) for HA |
| Scheduler integration for real re-runs is not implemented | — (by design) | `execute` refuses outside DEMO; approved steps are run in the scheduler and recorded |
| Retention: conversations, query log, audit grow unbounded | Medium | Define retention with Data Governance; DAA housekeeping covers DAA artefacts; add `so_*` purge job (pending) |
| SSO not integrated (password accounts from the Studio) | Medium | Place behind corporate SSO at nginx or add OIDC later; RBAC model unchanged |
| Glean DOM bridge (deprecated in the shell, still used by Verity if configured) | Medium | Replace with a supported Glean API adapter |
| Multiple uvicorn workers | Low | Run 1 worker per host (documented) until state moves to a shared DB |

## Never done during this work

No PROD deployment, no Oracle connection, no DML/DDL against any real database, no pushes, no e-mails, no credential changes. All demo data is synthetic and labelled `DEMO data` in the UI, API (`source`) and reports.
