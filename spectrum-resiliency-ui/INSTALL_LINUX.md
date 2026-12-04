# Spectrum Resiliency UI — install and run on Linux

Two files:

| File | What it is |
|---|---|
| `spectrum-resiliency-ui-1.31.19.tar.gz` | The whole application: backend (FastAPI), frontend source (React), the **prebuilt UI** (`frontend_dist/`), config, docs and tests. |
| `spectrum-resiliency-ui-1.31.19-wheels-py311-linux-x86_64.tar.gz` | Optional. Every Python package the app needs, for servers **without internet**. |

**Needs:** Linux x86_64 and Python 3.11 (RHEL 8/9: `sudo dnf install -y python3.11`). Node is **not** needed to run: the UI is already built. No root and no Docker for the app itself.

## 1. Unpack

```bash
mkdir -p ~/apps && cd ~/apps
```

```bash
tar -xzf /path/to/spectrum-resiliency-ui-1.31.19.tar.gz
```

Only for a server without internet, unpack the Python packages into the same folder (this creates `wheels/`):

```bash
tar -xzf /path/to/spectrum-resiliency-ui-1.31.19-wheels-py311-linux-x86_64.tar.gz -C spectrum-resiliency-ui
```

```bash
cd spectrum-resiliency-ui
```

## 2. Install the Python environment (once)

```bash
SO_PYTHON=python3.11 bin/so setup
```

It creates `.venv/`. If `wheels/` is present it installs offline from there; otherwise it downloads from PyPI (or your pip mirror).

## 3. Run the demo (synthetic data, nothing touches Oracle)

```bash
bin/so demo
```

Open http://127.0.0.1:8100/ and sign in with `admin@cox.com`, `editor@cox.com` or `viewer@cox.com`, password `Spectrum!Demo2026`.

To reach it from other machines, listen on all interfaces:

```bash
bin/so stop && SO_HOST=0.0.0.0 SO_PORT=8100 bin/so demo
```

Then browse to `http://<server>:8100/`. Open the port if a firewall is on (`sudo firewall-cmd --add-port=8100/tcp --permanent && sudo firewall-cmd --reload`).

## 4. Everyday commands

| Command | Does |
|---|---|
| `bin/so status` | Is it up? |
| `bin/so logs` | Follow the log (`logs/so.out`) |
| `bin/so stop` | Stop |
| `bin/so restart demo` | Restart in demo mode |
| `bin/so test` | Backend test suite (about 5 minutes) |

Demo state lives in `data/`. Stop the app and delete that folder to reset the demo scenario.

## 5. Live mode (real Oracle, Jira and Claude)

Live mode needs secrets that are not in this bundle. See `docs/DEPLOYMENT_RHEL.md`, then:

```bash
cp deploy/rhel/so.env.example backend/.env && chmod 600 backend/.env
```

```bash
vi backend/.env
```

```bash
bin/so start
```

Key settings in `backend/.env`:
* **Oracle:** connections come from `config/databases.yaml`; the passwords come from the environment variables it names.
* **Jira (per-user tokens):** `SO_JIRA_URL` (https), `SO_JIRA_AUTH` (`cloud` or `server`), `SO_SECRET_KEY` (a Fernet key that encrypts users' tokens).
* **Claude:** `SO_COPILOT_PROVIDER=hybrid`, `SO_CLAUDE_MONTHLY_BUDGET_USD`, `SO_CLAUDE_MAX_BUDGET_USD` and the rest of `docs/CLAUDE_COST_CONTROL.md`.

For production, run it as a service behind nginx with HTTPS; `deploy/rhel/` has a systemd unit (`spectrum-one.service`) and an nginx config, and `docs/DEPLOYMENT_RHEL.md` walks through both.

## HTTPS with a self-signed certificate (like the old UI)

Two commands. The certificate covers this server's name, its short name, localhost and every IP of the machine (add more with `SO_CERT_SANS="DNS:a.corp.cox.com,IP:10.1.2.3"`).

```bash
bin/so cert                      # writes data/tls/so.crt + so.key (openssl); the key is readable by this user only
bin/so restart                   # https is switched on automatically when data/tls/so.crt exists
```

Open `https://<server name>:8100/`. Browsers warn once about a self-signed certificate; import `data/tls/so.crt` as a trusted certificate to remove the warning (Windows: `certmgr.msc` > Trusted Root Certification Authorities). With https on, the session cookie is Secure (an old `SO_COOKIE_SECURE=0` on the command line no longer matters), TLS 1.2/1.3 only, no HSTS is sent (so the browser lets you click through the one-time warning). `bin/so status` and `bin/so doctor <email>` show whether https is on, the certificate's names and its expiry. `SO_HTTPS=0` turns it off; `SO_SSL_CERT` / `SO_SSL_KEY` (in `backend/.env`) point at a company-issued certificate instead. The certificate and key live in `data/`, which a patch never replaces.

**If the browser offers no way past the warning** (managed Chrome: "Your connection is not private", `NET::ERR_CERT_INVALID`, no Proceed link) use a certificate signed by the company CA, which browsers already trust, so there is no warning at all:

```bash
bin/so csr dukebidc96.corp.cox.com         # writes data/tls/so.csr (send this file to the PKI / security team)
bin/so install-cert /path/to/signed.pem    # checks it matches the key, installs it
bin/so stop; SO_HOST=0.0.0.0 SO_PORT=8100 bin/so start
```

Plain `http://...:8100` stops answering once https is on (one port serves one protocol): update bookmarks to https.

## If sign-in fails in live mode

Run the doctor on the server, for one person:

```bash
bin/so doctor first.last@cox.com --password
```

It checks each step a sign-in goes through and prints a verdict. Typical fixes:

* **Cannot connect:** use the same database settings as the old UI. Either set `COX_EH_CONFIG_DIR` in `backend/.env` to the old UI's config folder (the one holding its `databases.yaml`), or set `COX_EH_AUTH_HOST`, `_PORT`, `_SERVICE`, `_USER` and `_PASSWORD`.
* **No account / pending / locked:** the doctor says which. Approve or unlock the account in Control Room → Users and roles.
* **Signs in, then drops back to sign-in:** set `SO_COOKIE_SECURE=0` on plain http.

## Real mode: your pipelines, no DBA step (1.31.19)

In live mode Spectrum now runs on the EH framework's own tables, as long as `config/data_products.yaml` is still the shipped sample (or `SO_REAL_MODE=1`):

* **Data products** = the active rows of `CHARTER.INFA_PROCESS_METADATA_CFG` (one product per `JOB_NM`; `CONFIG_JSON` gives the target table, partition key, source and error table; `START_TIME`/`END_TIME` give the window; `SUBJECT_AREA` is the domain; `_S3` mappings become exports).
* **Runs, counts, lateness, failures** = `CHARTER.INFA_PROCESS_EXEC_AUDIT` (latest stage row per run, ANALYZE/VOLUME_CHECK stages ignored).
* **Rejects** = each pipeline's `ERR_<TABLE>` (date and error-code columns are discovered from `ALL_TAB_COLUMNS`).

Nothing is created in Oracle: the engine's evidence queries are rewritten on the fly to inline views over those tables. The schema comes from the metadata connection's `metadata_table.schema` in `config/databases.yaml` (`SO_EH_SCHEMA` overrides it). The connection's user needs SELECT on the two EH tables and the ERR_ tables. Data products shows a "Real pipelines" note with the source table; if the tables cannot be read it says so. The five `ETL_AUDIT` views (`deploy/oracle/evidence_views.sql`) are only needed with `SO_REAL_MODE=0` and your own catalog file.

## The Data Analysis Agent inside Spectrum (1.31.19)

With a Claude token connected, the Analyst runs the DAA 7.9.0 engine itself (the code in `backend/daa`), as the person, on Spectrum's own store and connections:

* its application tables are in `data/daa/app.db` (SQLite, created automatically): **no Oracle DDL and no DBA step**; back this file up with the rest of `data/`;
* its databases are your Spectrum connections (`config/databases.yaml`), opened read-only; the tool server is started per question from a private config file, and only the one password variable that connection needs is in it;
* reports use the Python packages already in the bundle (Typst, Word, Excel). For pixel-exact charts in PDFs and a render check of dashboards, install Chromium for the service user (`sudo dnf install chromium`, or set `SO_DAA_CHROMIUM_PATH`); without it the DAA falls back to matplotlib;
* Settings: `SO_DAA_BRIDGE=0` turns it off; `SO_ANALYST_ENGINE=spectrum` keeps the lighter Spectrum agent; `SO_DAA_MODEL=opus` for the strongest analysis (slower, dearer; the monthly cap per person still applies); the DAA's own turn and time budgets apply per task type.

## Claude for the Analyst (Spectrum's own tool agent, `SO_ANALYST_ENGINE=spectrum`)

With a token connected, Claude is the Analyst's agent, as in the old Data Analysis Agent: Spectrum runs the Claude Code CLI on the server as the signed-in person and gives it ONE tool server, Spectrum's own MCP server (`backend/app/copilot/mcp_server.py`). The agent plans first (the plan is shown, steps tick as tools complete), then calls tools: the deterministic playbooks (`portfolio_status`, `product_status`, `load_history`, `detect_anomalies`, `load_chart`, `upstream_feed`, `source_system_split`, `target_rows`, `export_delivery`, `dq_breakdown`, `reject_samples`, `downstream_impact`, `open_incidents`, `executive_report`), the table tools (find, describe, sample, profile, rate and mix anomalies), guarded `run_query`, Jira (`jira_projects`, `jira_search`, `jira_issue`) and `write_report` / `render_chart` for downloads and charts. Every call runs inside Spectrum's code path (SELECT-only guard, read-only transaction, row cap, timeout, query log and audit as the person); Claude never sees a database credential. The agent can also pull a full result into a named dataset (`extract`, or `jira_extract` for Jira), derive from it with DuckDB (`analyze`), draw eight more chart kinds, and write reports with those charts and tables; `critique` checks its figures against its own tool results before it answers. With Claude connected the agent owns every question, chips included; only a pasted SELECT and the exact "executive report" request stay fixed. People without a token keep the deterministic engine. `SO_CLAUDE_TOOLS=0` returns to the no-tools engine; `SO_CLAUDE_LEAD=0` makes Claude opt-in ("go deeper") only; `SO_CLAUDE_EFFORT`, `SO_CLAUDE_MAX_TURNS`, `SO_CLAUDE_TIME_SEC` tune depth and cost. Each person's claude.ai seat pays, within the monthly cap.

1. Install the CLI as the service user: `curl -fsSL https://claude.ai/install.sh | bash -s stable`, then `~/.local/bin/claude --version`.
2. Put `SO_CLAUDE_BIN=/export/home/infa/.local/bin/claude` in `backend/.env` and restart. The server needs outbound HTTPS to `api.anthropic.com` (set `HTTPS_PROXY` in `backend/.env` if a proxy is required).
3. Each person: on their own machine run `claude setup-token`, then in Insight Agent → Claude press **Connect Claude** and paste the token.

## Moving old-UI users to their Spectrum email

People who used the old UI sign in once with their Cox ID and current password. They are then asked for their Spectrum email and a new password. Their role and history move with them, and from then on they sign in with the Spectrum email.

| What | Default | Setting |
|---|---|---|
| Accounts that must move | every `@cox.com` account (live); none in the demo | `SO_MIGRATE_FROM_DOMAINS` |
| Addresses accepted as the new email | `spectrum.com`, `charter.com` | `SO_SPECTRUM_DOMAINS` |

The move updates that person's row in `CHARTER.APP_USERS`. Try it in the demo by signing in as `jordan.smith` with the demo password.

## Storage and retention (nothing grows without limit)

A built-in clean-up runs about two minutes after start and then daily. Administrators see sizes, settings and the last run under **Control Room → System health → Storage and retention**, and can run it on demand there. Every run is recorded in the audit trail.

| What | Kept for (default) | Setting |
|---|---|---|
| Audit trail | 365 days | `SO_RETAIN_AUDIT_DAYS` |
| Query log (SQL text, Jira reads) | 90 days | `SO_RETAIN_QUERY_LOG_DAYS` |
| Insight Agent chats not used | 180 days (a deleted chat: 1 day) | `SO_RETAIN_CONVERSATION_DAYS` |
| Generated reports (rows and files) | 30 days | `SO_RETAIN_REPORT_DAYS` |
| Closed incidents, their timeline and actions | 365 days (open incidents are never removed) | `SO_RETAIN_INCIDENT_DAYS` |
| Claude usage rows | 400 days | `SO_RETAIN_LLM_USAGE_DAYS` |
| Run journals | 24 hours | `SO_RETAIN_JOURNAL_HOURS` |
| `logs/so.out` | rotated past 50 MB, 3 copies kept | `SO_LOG_MAX_MB`, `SO_LOG_KEEP` |
| Studio `app.log` / `audit.log` | rotate by size, 10 copies | `config/settings.yaml` |
| Studio activity log | 90 days | `COX_EH_ACTIVITY_RETENTION_DAYS` |

After deleting, the database file is compacted when more than 20% of it is free, so disk use actually goes down. Set the values in `backend/.env` and restart. If your organisation requires longer audit retention, raise `SO_RETAIN_AUDIT_DAYS` (or archive the audit table before it is trimmed).

## 6. Rebuild the UI (only if you change `frontend/src`)

On any machine with Node 18 or newer:

```bash
cd frontend && npm ci && npx vite build --outDir ../frontend_dist --emptyOutDir
```

## What is inside

```
bin/so                  one launcher: setup | demo | start | stop | status | logs | build | test
backend/app/            FastAPI app (app.unified): auth, resiliency engine, guarded SQL, Insight Agent, Jira, Claude budget
backend/daa/            Data Analysis Agent 7.9.0 engines (used as a library)
backend/tests/          pytest suite
frontend/src/           React 18 + TypeScript + Vite + Tailwind source
frontend_dist/          the built UI that the server serves
frontend/e2e-so/        Playwright journey, UI audit and tour scripts
config/                 environments and database connections (no passwords)
deploy/                 systemd unit, nginx config, env template
docs/                   changelog, test report, demo guide, deployment, security review, Claude cost control
```


## Capacity (200 people)

Load-tested with `python backend/tools/loadtest.py --users 200 --live 150 --seconds 60` (200 people signing in and browsing with think time, 150 holding the live stream), on a 4-core machine with the load generator on the same machine, demo data, status cache 30 s:

| | steady (arrive over 15 s) | burst (all 200 within 3 s) |
|---|---|---|
| errors | 0 of 4,386 requests | 0 of 2,155 |
| status / products / incidents, p50 / p95 | about 10 / 120 ms | 12 / 850 ms |
| product detail p95 | 92 ms | 32 ms |
| sign-in p95 | 0.4 s | 7.8 s (password hashing is CPU work) |
| live streams | 150 of 150 | 200 of 200 |
| server | one process, about 300 MB, peak about 60 % of one core | |

What carries it: answers shared through a 30 s cache that is rebuilt in the background while anyone uses a page (one build for a crowd, not one per person); live streams that hold no thread; a 200-thread pool (the default is 40); a fair queue for analysis runs (`SO_CLAUDE_MAX_RUNS`, one per person, in order, the chat shows the place in line); descriptor limits raised. Pages keep the last answer in the browser and paint it at once while refreshing.

Not measured here, so check on your server: real Oracle latency (the first build of a page after a restart runs the real queries once, with millions of audit rows that is the slow part, and everyone arriving at that moment waits for that one build), and Claude run times (twelve at once by default, sized by server memory at about 300 MB per run because each person uses their own Claude seat; raise `SO_CLAUDE_MAX_RUNS` if the machine has the memory). Run the load test against your server with `--base`; it only reads, and writes one audit row per simulated page view.
