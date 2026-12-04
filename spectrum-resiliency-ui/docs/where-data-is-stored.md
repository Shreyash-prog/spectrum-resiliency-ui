# Where data is stored

**Learned data is stored on this server only. PROD and QA databases are read-only.** Nothing Spectrum learns, records or generates is written to a PROD or QA database.
The only Oracle database Spectrum writes for its own state is the DEV accounts database.

| What | Where | Who can read it |
|---|---|---|
| Sign-in accounts: `APP_USERS`, `APP_PASSWORD_RESETS` (password hashes, never plain passwords) | Oracle DEV (DEDW), schema CHARTER (`app/auth_db.py`) | the application; administrators through the Admin screens |
| Account audit log: `APP_AUDIT_LOG` (sign-ins, account changes) | Oracle DEV (DEDW), schema CHARTER | administrators (Usage and audit screens) |
| Learned knowledge: joins, date columns, term to table facts, remembered answers, trust weights (`daa_knowledge`) | this server, `data/daa/app.db` (SQLite) | everyone with access to that database target (shared per target) |
| Target-level decisions (`daa_decisions`, scope target) | this server, `data/daa/app.db` | everyone with access to that target |
| Personal preferences and modes (`daa_user_memory`), personal decisions, recall index (`daa_memory_terms`) | this server, `data/daa/app.db` | that person only |
| Chats, messages, summaries, query log, evaluations, skills, regression cases, reports and files the agent makes | this server, `data/daa/` | the person who made them; administrators see the query log and evaluation scorecards |
| Spectrum chats, evidence trail, saved queries, approvals, incidents, usage (tokens, cost, Memory mode, route), audit trail (`so_audit`) | this server, `data/spectrum_one.db` (SQLite) | the person for their own; administrators for usage and audit |
| Claude and Jira tokens | this server, encrypted with the server's key file (`data/secret.key`) | nobody can read them back; used server side only |
| Query results and generated files | this server, `data/daa/uploads/`, removed after the retention period | the person who asked |
| Data compare and data-quality background jobs | this server, `/tmp/cox-eh-dq-jobs.sqlite` (temporary; cleared on restart of the host) | the person who started them |
| Application log, audit log file | this server, `logs/` | server administrators |

## How it is enforced

1. **Startup assertion** (`app/storage_policy.py`): the server refuses to start in live mode if the accounts database is a known QA or PROD host
   (`COX_EH_AUTH_HOST` pointing at one). `SO_STORAGE_STRICT=0` turns that into a warning for a deliberate exception.
2. **Runtime guard**: every connection the Data Analysis Agent opens to a database target goes through `guard_connection`. On QA and PROD, any statement that is not a
   `SELECT` / `WITH ... SELECT` (or the read-only transaction setup) is refused before it reaches Oracle, in addition to the SQL guard and `SET TRANSACTION READ ONLY`.
3. **Code scan** (`tests/test_so_storage_policy.py`): the build fails if code outside the accounts module writes SQL next to an Oracle connection, if the engines (`daa/`, `app/copilot/`) hold
   any Oracle write path, or if audit-log rows are written anywhere except the DEV accounts database.
4. `bin/so doctor` prints the storage rule and the memory and thinking defaults; the Admin Connections page states it in one line.

## Known exceptions (older administrator features, listed so none is hidden)

These three write to the Oracle environment the administrator selects, not to the local store. They are not part of learned data and are not used by the Data Analysis Agent.
Each is on an allow-list in the scan test, so a new one cannot be added unseen. **Decision needed:** keep them, or refuse them on QA and PROD with the same guard.

| Feature | Table it writes | File |
|---|---|---|
| Configuration editor (create, edit and delete ETL config rows) | `INFA_PROCESS_METADATA_CFG` on the selected connection | `app/services/repository.py` |
| AI reliability scenarios | `INFA_AI_RELIABILITY_SCENARIOS` in the configured save target | `app/services/ai_reliability_service.py` |
| AI reliability runs and results | `INFA_AI_RELIABILITY_RUNS`, `INFA_AI_RELIABILITY_RUN_RESULTS` | `app/services/ai_reliability_exec_service.py` |

## Importing the old agent's memory

`bin/so import-daa-memory` reads a fixed list of the old agent's tables from the DEV database (SELECT only, read-only transaction) and writes only to the local store. It never writes to Oracle,
never reads chats, messages, query logs, files, documents, reports, users, sessions or feedback, and starts as a dry run. See the tool's `--help`.
