# Architecture — Spectrum Resiliency One

## Decision: modular monolith (one FastAPI process, one origin)

The two products were both FastAPI. Composing them as two services behind an API gateway would have meant two identity systems, two session cookies, cross-service auth and a network hop on every Analyst tool call. The DAA engines are pure Python libraries once separated from DAA's web layer, so the unified backend **imports** them. Trade-off accepted: one deployable and shared dependency set (resolved and frozen in `backend/requirements-unified.txt`); in exchange there is one login, one audit trail and in-process guarded execution. The DAA's own web app (Oracle-backed) can still run as its original service during transition; nothing in Spectrum One requires it.

```
 Browser (React SPA, same origin)
   │  HttpOnly so_session cookie + X-CSRF-Token + X-EH-Env + X-Request-ID
   ▼
 nginx (TLS, internal IP allowlist, SSE pass-through)            ── deploy/rhel/nginx-spectrum-one.conf
   ▼
 uvicorn  app.unified:app  ───────────────────────────────────────────────────────────────────────────
   SecurityMiddleware  (correlation id · cookie→bearer · CSRF · revocation · CSP/security headers)
   ActivityMiddleware / RequestEnvMiddleware (Studio: usage + per-request environment)
   │
   ├─ Studio routers  /api/v1/{auth,configs,studio,dq-trending,target-load-trending,ai-reliability,verity,s2tm,…}
   │      └─ app.database (Oracle pools per env)  ── controller tables (EH writes, RBAC-gated)
   │
   ├─ app.resiliency  /api/v1/so/*
   │      engine.py      status semantics (calendar · tz/DST · window · grace · load type · exports)
   │      incidents.py   lifecycle state machine · impact · actions · dry-run · four-eyes · recovery · verify
   │      guarded_sql.py DAA sql_guard ➜ Studio sql_safety ➜ env authz ➜ executor ➜ so_query_log
   │      warehouse.py   DemoExecutor (DuckDB, read_only) | OracleExecutor (read-only txn, call timeout)
   │
   ├─ app.copilot     /api/v1/copilot/*
   │      router.py     owner-isolated conversations · SSE · re-attach · cancel · feedback
   │      runs.py       = daa.runs.RunManager (journal + replay)
   │      providers.py  investigator (default) | claude_cli ➜ daa.claude_runner ➜ daa.mcp_server (one target)
   │      investigator.py  daa.intent/intake ➜ plan ➜ tools.py (approved, read-only) ➜ rules ➜ answer
   │
   ├─ app.reports     executive model ➜ Studio report_kit (PDF/XLSX/HTML/PPTX)
   └─ app.platform    store.py (so_* tables, SQLite WAL) · audit · context (correlation id)
```

## Bounded contexts and data ownership

| Context | Owns | Never writes |
|---|---|---|
| Studio (EH/S3 config) | `CHARTER.INFA_PROCESS_METADATA_CFG`, `APP_USERS`, Studio audit | so_* tables |
| Resiliency | `so_incidents`, `so_incident_events`, `so_actions` | controller tables, evidence sources |
| Analyst | `so_conversations`, `so_messages`, run journals | anything outside its owner's rows |
| Platform | `so_audit`, `so_query_log`, `so_revoked`, `so_reports`, `so_users`, `so_identity_links` | — |
| DAA engines (LIVE `claude_cli`) | `DAA_*` tables (unchanged) | so_* / EH tables |

DAA tables stay separate from EH controller tables, as required. Spectrum One's own state is in a SQLite file under `SO_DATA_DIR` (outside the code tree, mode 700); the same tables are a straightforward Oracle DDL port when the DBA team wants them in the app schema — `app/platform/store.py` is the only access path.

## Trust boundaries

1. **Browser ↔ app**: cookie session (HttpOnly, SameSite=Strict, Secure), CSRF double-submit on unsafe methods, CSP `script-src 'self'`, same-origin only.
2. **Request ↔ environment**: every request carries `X-EH-Env`; the Studio's `current_user` asserts a role in that env; Spectrum One capabilities are evaluated against the role *in that env* (`data.view`, `analysis.run`, `incident.triage`, `action.propose`, `config.edit`, `action.approve`, `users.admin`, `credentials.manage`).
3. **Model/user ↔ data**: SQL from anyone (user, Analyst, LLM) is only *proposed*; the guard chain authorises; execution uses a read-only connection with row cap + timeout; every attempt (allowed or denied) is logged with a query id.
4. **Analyst ↔ tools**: the registry is read-only by construction (`tool(writes=True)` asserts); no shell, file or network tools; actions that change things are separate endpoints with RBAC, dry-run and approval.
5. **LLM provider (LIVE)**: Claude Code CLI runs with the *user's own* seat token (DAA vault, Fernet-encrypted), against an MCP server bound to one target; page context is passed as quoted data, not instructions.

## Status engine semantics

Precedence: SUPPRESSED → RECOVERING → NO DATA (calendar) → FAILED → IN PROGRESS / LATE (running) → ZERO VOLUME / NO DATA (expected-zero day) / COMPLETED (+`slo_met`) → NOT STARTED / LATE (no run) ; RECOVERED = completed after a verified recovery in 24 h. Deadlines are computed with `zoneinfo` in each product's zone (DST-correct; covered by a test across the 1 Nov 2026 change). Baselines: same weekday, last 8 occurrences, expected-zero days excluded, Studio cleaning (zeros, backfills, partials, 3σ) and mean ± 2σ band. Exports: parts vs expected, done file, header-excluded row counts vs the source product. Monthly view flags the current (partial) month instead of comparing it.

## Incident lifecycle

`DETECTED → TRIAGED → ACKNOWLEDGED → INVESTIGATING → REMEDIATION_PROPOSED → APPROVAL → RECOVERING → VERIFIED → CLOSED`; closing early requires a reason. Detection is idempotent per `env|product|kind|business date`. Severity from tier × kind. Downstream incidents of the same date are resolved — and recorded as such — when the parent's verification proves them healthy.

## Lineage

Products declare `upstream` and `consumers` in `config/data_products.yaml`. The graph API returns nodes/edges whose shape maps onto OpenLineage `Dataset`/`Job` facets, so ingestion from Informatica or scheduler events can replace the YAML later without UI change.

## Observability

Correlation id per request (`X-Request-ID`) stamped on audit rows, query log and incident events; Studio access log retained; `/api/live`, `/api/ready`, `/api/v1/so/system/health` (store, warehouse, guard self-test, DAA engines, provider, runs, CLI, disk). OpenTelemetry API is present transitively (via `mcp`); exporters are not configured (pending).

## Optional cloud evolution (not required, not implemented)

Move so_* tables to Oracle or Postgres; run uvicorn with >1 worker (requires the shared store — SQLite WAL is fine for one host — and DuckDB demo to stay single-writer); ship OTel traces to the corporate collector; ingest OpenLineage events.
