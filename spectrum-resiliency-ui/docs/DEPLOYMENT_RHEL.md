# Deployment on RHEL (internal QA, Cox network only)

No Docker, no root for the app itself, no internet at runtime. Python 3.11 (RHEL 8: `dnf install python3.11` by an admin, or the Studio's bundled 3.11), Node 18+ only on the build machine.

## 1. Local / demo (one command)

```bash
bin/so demo
```

Creates `.venv` from `backend/requirements-unified.txt` on first run, builds the UI if `frontend_dist/` is missing, starts `uvicorn app.unified:app` on `127.0.0.1:8100` in DEMO mode (synthetic data, nothing touches Oracle), waits for `/api/ready`. Open `http://127.0.0.1:8100/` — sign in as `admin@cox.com`, `editor@cox.com` or `viewer@cox.com` with `Spectrum!Demo2026` (or use the DEMO persona buttons). Other commands: `bin/so stop | restart demo | status | logs | test | build | setup`. Demo state lives in `data/` (delete it to reset the scenario).

For a shared QA box: `SO_HOST=0.0.0.0 SO_PORT=8100 bin/so demo` and browse `http://<host>:8100/` (cookies are not marked Secure in demo unless `SO_COOKIE_SECURE=1`).

## 2. Build the release on a machine with Node

```bash
cd frontend && npm ci && npx vite build --outDir ../frontend_dist --emptyOutDir
```

Copy the tree (without `frontend/node_modules`) to the server, e.g. `/export/home/infa/spectrum-one`. The server needs no Node.

## 3. Install on the server (as the service user)

```bash
cd /export/home/infa/spectrum-one
```

```bash
SO_PYTHON=python3.11 bin/so setup
```

For an offline server, build a wheelhouse on a connected RHEL box with the same Python (`pip download -r backend/requirements-unified.txt -d wheels`) and install with `pip install --no-index --find-links wheels -r backend/requirements-unified.txt`.

## 4. Configure LIVE mode

```bash
cp deploy/rhel/so.env.example backend/.env && chmod 600 backend/.env
```

Fill `COX_EH_JWT_SECRET` (≥32 random characters — startup refuses placeholders), Oracle password variables used by `config/databases.yaml`, and `SO_DATA_DIR` (outside the code tree). Carry over the Studio's existing `config/*.yaml` (connections, users, access control) exactly as the Studio deploy script does. Map the evidence queries to your audit tables: the status engine reads `ETL_AUDIT.LOAD_RUN_AUDIT`, `FEED_ARRIVAL`, `S3_DELIVERY`, `DQ_ERROR_DAILY`, `DQ_REJECT_SAMPLE` — create read-only views with these names over the real CHARTER audit/DQ tables (DBA task) or adjust the SQL in `app/resiliency/engine.py`. Describe your products in `config/data_products.yaml`.

Use a **read-only Oracle user** for evidence/analysis connections (`backend/daa_home/sql/002_readonly_user.sql` is the DBA template).

## 5. Run under systemd

```bash
sudo cp deploy/rhel/spectrum-one.service /etc/systemd/system/ && sudo systemctl daemon-reload
```

```bash
sudo systemctl enable --now spectrum-one
```

Without root: `~/.config/systemd/user/spectrum-one.service` (remove `User=`), `systemctl --user enable --now spectrum-one`, and `loginctl enable-linger infa` (admin, once). Or simply `bin/so start` (nohup, pid in `run/so.pid`).

Run **one worker per host** (app state is SQLite WAL; Analyst runs are owned by the process that started them).

## 6. nginx (TLS + network restriction)

```bash
sudo cp deploy/rhel/nginx-spectrum-one.conf /etc/nginx/conf.d/ && sudo nginx -t && sudo systemctl reload nginx
```

Set the internal DNS name, certificate paths and the `allow` ranges. `/api/v1/copilot/` has buffering off for Server-Sent Events. SELinux: `sudo setsebool -P httpd_can_network_connect 1` so nginx may proxy to 127.0.0.1:8100.

## 7. Optional: Claude-based Analyst (per-user seats)

Only after DBA + security sign-off: install the DAA app schema (`backend/daa_home/sql/001…013`) in the app schema, configure `data_analysis_agent.cfg` (targets → read-only users), install Claude Code for the service user (`backend/daa_home/README.md`), then set `SO_DAA_LIVE=1`, `SO_COPILOT_PROVIDER=claude_cli`, `DAA_CFG_FILE=…`, `SO_CLAUDE_BIN=…`. Users link their DAA account and store their own Claude token; until then the Analyst falls back to the deterministic investigator automatically.

## 8. Health, logs, operations

| What | Where |
|---|---|
| Liveness | `curl -fsS http://127.0.0.1:8100/api/live` |
| Readiness (store + evidence source) | `curl -fsS http://127.0.0.1:8100/api/ready` (503 when not ready) |
| Component health (signed in) | UI → Govern → System health, or `GET /api/v1/so/system/health` |
| Logs | `logs/so.out` (access + app; correlation id in `X-Request-ID`) |
| App state backup | copy `$SO_DATA_DIR/spectrum_one.db*` (WAL) with the service stopped, or `sqlite3 … ".backup"` |

Start: `systemctl start spectrum-one` (or `bin/so start`). Stop: `systemctl stop spectrum-one` — running Analyst investigations end; their journals remain for 30 min. 

## 9. Upgrade and rollback

Deploy each release to a new directory (`spectrum-one-<version>`) and switch a symlink `spectrum-one → spectrum-one-<version>`; `SO_DATA_DIR` lives outside it. Rollback = point the symlink back and restart. No Oracle migrations are required by Spectrum One itself; the existing Studio side-by-side deploy/rollback scripts in `deploy/` remain valid for the Studio-only package.

## 10. Side by side with the current Studio

Spectrum One defaults to port 8100, the Studio uses 8000/8080 (and 8100/8180 for its side-by-side test install — pick `SO_PORT=8200` there). Both read the same Studio tables and users: anything saved in BUILD pages changes real configuration — use DEV while testing.
