# Spectrum Resiliency Framework Studio 2.0 – upgrade guide

> **2.2.0:** Load trending shows every column again, over a recent window, a custom
> From–To range or specific dates you pick. Use **View → Per column**, then
> **Select all**, and switch between Null %, Nulls, Present, Negatives, Zeros and
> Distinct. The release can also be installed next to the running app for testing:
> see `DEPLOY.md`, section 3 (`deploy/deploy-side-by-side.sh`).

This release replaces the UI, tightens access control and adds the Config Studio
(multi-create, SQL studio, bulk update/delete, field registry and scanner).
The Oracle tables are unchanged: there are no DDL migrations. Existing users,
roles, environment roles and connections (`config/databases.yaml`) are kept.

## 1. Before you deploy

Set these in `${COX_EH_HOME}/.env` (read by `bin/start_backend.sh`):

| Variable | Default | What it does |
|---|---|---|
| `COX_EH_JWT_SECRET` | none (a warning is logged) | **Required.** A long random string. Changing it signs everyone out. |
| `COX_EH_SESSION_MINUTES` | `360` | Session length. After 6 hours the user is signed out and sent to the sign-in page. A warning appears 10 minutes before. |
| `COX_EH_LEGACY_LOGIN` | `0` | `1` re-enables email-only sign-in for people with no password account. Use it only during a short migration window. |
| `COX_EH_LEGACY_MAX_ROLE` | `VIEWER` | Highest role an email-only sign-in can get. |
| `COX_EH_SELF_RESET` | `0` | `1` re-enables "reset my password by email alone". It is off because it allowed account takeover. Admin-issued reset links still work. |
| `COX_EH_STATE_DIR` | `<home>/state` | Where the field-registry overlay and scan history are kept. Must be writable and shared by all workers. |
| `COX_EH_DEMO` | unset | `1` runs with in-memory sample data and no Oracle. **Never set it on a real server.** |

To let the scanner read the framework code, add the source paths to
`config/app_config.yaml`:

```yaml
studio:
  scanner:
    framework_sources:
      eh: [/path/to/eh_framework.py]     # your EH framework source
      s3: [/path/to/ora2s3.py]           # your Ora2S3 framework source
```

Without these paths the scanner still learns from the stored configs. An admin
can also upload a `.py` file from **Field registry → Scan now**.

## 2. Deploy

```bash
cd frontend && npm ci && npm run build:deploy   # writes ../frontend_dist
cd .. && bin/stop_all.sh && bin/start_all.sh
```

`frontend_dist/` already contains a current build if you don't want to build
on the server.

## 3. Bring existing users over

1. Sign in as an ADMIN. Global ADMINs keep access to every environment.
2. Open **Users & access → Onboard legacy users**. It lists the people in
   `config/access_control.yaml` who have no Studio account yet, so they could
   only use email-only sign-in.
3. Select them and choose **Onboard**. Each person gets an active account with
   the role from `access_control.yaml`, plus a 72-hour activation link for
   setting a password. The links appear once, on screen. Copy them and send
   one to each person.
4. Check **Users & access → Users**. Each environment role (for example
   `DEV:EDITOR, QA:VIEWER`) is enforced on every request, including API calls.
5. Once everyone has activated, leave `COX_EH_LEGACY_LOGIN=0`.

The Studio refuses to demote or disable the last active admin.

## 4. What changed for users

- Old bookmarks (`/eh/configs`, `/s3/update?...`, `/dq-trending`, …) redirect to
  the new pages.
- Switching environment now affects only your own browser tab. Before, it
  switched the environment for every signed-in user.
- Disabling a user, changing their role or resetting their password takes
  effect within 20 seconds, without waiting for their session to end.
- **Configs with errors can't be inserted.** This applies to saving, multi-create, the
  pipeline builder, and the INSERT, UPDATE and MERGE scripts from the SQL
  studio, the editor and the compare room. The page names each error and offers
  Fix or Remove. DELETE scripts are still allowed.
- **Test run** (editor, multi-create, compare, pipeline):
  - A mock run walks through every step the framework would take, with
    simulated volumes, file names, S3 keys and error codes.
  - "Live checks" adds read-only checks on the database: tables, columns, the
    partition key, and the columns the DQ checks use.
  - It only runs when the user chooses to, and nothing is executed or written.
- **Pipeline builder** (`/studio/pipeline`):
  - Draft EH loads, Ora2S3 exports and S3 copies together.
  - See them as a live flow diagram.
  - Insert all of them across both frameworks in one transaction.
- **Compare** (`/studio/compare`):
  - Two or three configs side by side, with differences highlighted.
  - Edit any cell, copy values across, then save (optimistic locking) or
    download UPDATE SQL.
- **DQ trending:**
  - Seven detection methods: robust z-score, rolling mean ± kσ, IQR, EWMA,
    day-of-week baseline, percent change and SPC rules.
  - Rises are red ▲, falls are green ▼, and the page has a colour legend.
  - Each flagged day comes with its reasoning.
- **Audit log:**
  - Usage is measured from activity (who is active now and today, active hours,
    sessions and features), not from sign-ins.
  - There is a filterable audit trail with diffs and CSV export.
  - Activity is stored under `$COX_EH_STATE_DIR/activity/`, one file per day,
    and kept for `COX_EH_ACTIVITY_RETENTION_DAYS` (default 90).
  - `COX_EH_ACTIVITY=0` turns recording off.
- **AI data reliability and S2TM:**
  - One versioned Glean prompt (`glean-uniform-v2`), shown in the UI.
  - Structured tests and discrepancies come back as a report with the
    reasoning for each result.
- **Downloadable reports.** Each is a branded HTML file that opens in any browser
  and prints cleanly to PDF; a CSV export comes with it.

  | Report | Where | Contents |
  |---|---|---|
  | Test run | Editor | Steps, checks with reasons, sample output |
  | Batch test run | Selected configs, multi-create, pipeline | One report for many configs |
  | DQ trend | DQ trending | Chart with band and legend, findings, flagged days, top error codes |
  | Load trend | Load trending | Also still available as Excel |
  | Framework runs | Audit insights | Scorecard plus every tab |
  | Usage | Audit log | Usage for the selected window |
  | Person activity and requests | Audit log → People | One person's sessions and requests |
  | Audit trail | Audit log → Audit trail | Respects the current filters |

  AI reliability keeps its own HTML/CSV/JSON report export.
- **Help** button in the sidebar (or the `?` key) explains each page and its colours.
- **Demo tour:** `docs/resiliency-studio-tour.html` is a self-contained guided
  tour. To rebuild it, run `node scripts/demo/capture_tour.mjs` against a demo
  instance, then `python scripts/demo/build_tour.py`.

## 5. Field registry and the daily scan

`config/field_registry.yaml` describes every CONFIG_JSON key: its label,
whether it shows up front or under Advanced, its default, and how it fills
itself in. A scan runs every day at `studio.scanner.daily_at` and can also be
started from **Field registry → Scan now**. Each scan:

- adds keys that are new in the framework code or the stored configs;
- retires keys the code no longer reads, and revives them if they come back;
- learns one-to-one lookups from stored configs, such as the encryption
  recipient for each GPG keyring.

The scanner writes its results to `$COX_EH_STATE_DIR/field_registry_overlay.json`,
not to the YAML, so nobody has to change or redeploy code. Admin edits to a
field are stored in the same overlay and always win over what the scanner
learns.

## 6. Rolling back

The previous UI is kept in `frontend_dist.legacy-ui/`:

```bash
mv frontend_dist frontend_dist.v2 && mv frontend_dist.legacy-ui frontend_dist
bin/stop_all.sh && bin/start_all.sh
```

The 2.0 backend keeps the old API routes, so the old UI keeps working against
it. The access-control fixes stay in force. One limitation: the old UI does not
send the per-tab environment header, so its environment switcher stays on the
default database.

## 7. Running the tests

```bash
cd backend  && python -m pytest -q                       # API, auth, DQ parser, scanner
cd frontend && npx vitest run                            # derivation and SQL-generation engine
cd frontend && PY=/path/to/venv/bin/python npx playwright test   # end-to-end, starts a demo backend
```

The end-to-end suite starts its own demo backend on port 8100 and a preview UI
on port 4273. It never connects to Oracle.
