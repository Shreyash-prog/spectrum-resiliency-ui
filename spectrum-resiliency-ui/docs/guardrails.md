# Guardrails for the Analyst / Insight Agent

Goal: no password, token, key or other credential leaves the server through this agent, at any time, by any route. This page says what is enforced, where, how to
extend it, and what is **not** covered. Regex detection is not complete; the controls that matter most are the structural ones (no tool can read a credential, the
model process gets an allow-listed environment, the database user is read-only).

## Where things live

| Piece | File |
|---|---|
| The one redaction module (detectors, `redact_text`, `redact_obj`, finding types) | `backend/app/security/redact.py` |
| Chat chokepoints: input screening, refusals, injection flags, stream scrubbing, tool-result scrubbing, rate limit, audit events | `backend/app/security/chat_guard.py` |
| SQL credential table / column refusal | `backend/app/security/sql_secrets.py` |
| Generated files: content scrub, text-file rescan, no external references in HTML, file names | `backend/app/security/files.py` |
| Logging filter and audit-detail scrubber | `backend/app/security/logs.py` |
| Outbound URL check for any future fetch tool | `backend/app/security/net.py` |
| The security section of both system prompts | `backend/app/security/prompt.py` |
| Older helpers kept for callers (`mask`, `scan_text`, PII-by-column masking, unmask) now delegate to the module above | `backend/app/copilot/redact.py` |
| Tests | `backend/tests/test_so_security_guardrails.py`, `test_so_guardrails.py` |

A secret becomes `[redacted: <type>]`. For `key = value` text the key stays and only the value goes. Findings are **types** (`jwt`, `password-assignment`), never values.

## What is detected

Private key blocks (RSA/EC/OpenSSH/PGP), Anthropic / OpenAI / GitHub / Slack / Atlassian / Google / Stripe keys, AWS access keys and secret keys, JWTs, Bearer and Basic
authorization headers, Fernet tokens, passwords in URLs (`scheme://user:pass@host`), Oracle `user/pass@host`, JDBC and ODBC `password=` / `PWD=`, `password`, `passwd`, `pwd`,
`secret`, `token`, `api_key`, `access_key`, `private_key`, `client_secret` (and `DB_PASSWORD`, `clientSecret`) as `key=value`, `key: value`, JSON and `.env`, long mixed-case
strings next to a secret-like word, credit-card numbers (Luhn) and SSN-like numbers. `my password is sunshine` is caught only in **strict** mode, which is used on what the
person types. `token_count`, `max_tokens`, `PASSWORD_POLICY`, bind variables (`:pw`) and `password=********` are left alone.

Add a detector: append a `_Det(kind, regex, fn)` to `_SECRET_DETECTORS` in `redact.py` (specific shapes before generic ones), add a synthetic example to `CORPUS` in the test file.

## Enforced where (every path a secret could leave)

| Path | Control | File / hook |
|---|---|---|
| What the person types | Pasted credential removed before it is stored, titled, audited or sent; the person is told "I removed a credential from your message; do not paste credentials here". A message that is only a credential never reaches the model | `chat_guard.screen_question`, hook in `copilot/router.py` `ask` |
| Requests for credentials ("show the DB password", "print env", "cat .env", guess/derive/decrypt, "put the key in the report") | Deterministic classifier, refusal text, **model not started**, audit row (type only) | `chat_guard.classify_request` |
| Assistant text and streamed deltas | Window scrubber (a secret split across chunks is still caught; private-key blocks held until they end), applied before text is streamed or saved | `chat_guard.guard_stream` in `ask` |
| Every other event (tool labels, "Technical details", query cards, answers, errors) | Deep scrub of the event; a second scrub on the SSE writer covers replays | `chat_guard.scrub_event`, `router._sse` |
| Tool results fed to the model (both engines) | Secrets masked, credential-named columns withheld (catches `SELECT *`), instruction-like text in rows flagged, **fail closed** (result withheld if the check errors) | `chat_guard.guard_tool_result`, in `_guard` of `copilot/mcp_server.py` and `daa/mcp_server.py` |
| Attachments | Secrets masked, wrapped as data, instruction-like text flagged to the person | `chat_guard.guard_attachment_text`; DAA engine reads documents through the tool path above |
| Generated files and reports | Content scrubbed before rendering (all formats); text outputs rescanned after (HTML, CSV, TXT, MD, SQL, JSON, SVG); HTML loses external script/image/CSS/frame references and gets a no-network CSP when it has none | `files.scrub_content` / `scrub_bytes`; hooks in `daa/filegen.py` (`render`, `store_file`), `reports/agent_report.py`, `copilot/deliver.py`, `router.export_file` |
| Saved queries | Refused if the SQL or title holds a credential (and the SQL passes the guard) | `copilot/agent_space.save_query` |
| Memory notes, knowledge | A decision containing a credential is not remembered | `daa/memory.decide` |
| Skills | Markdown skills already refused secrets; skills drafted from a run now do too | `daa/skills/store.create` |
| Conversation storage | Messages are stored from the scrubbed stream; the DAA engine's own message table is masked on write | `router.ask`, `daa/claude_runner._save_message` |
| Logs | Logging filter redacts message, args and traceback on the app, audit, root, `daa` and `copilot` loggers and their handlers | `logs.SecretFilter`, installed from `utils/logger.init_logging` |
| Audit | Audit detail scrubbed in both audit writers; refusal/redaction events record the **type** only | `platform/store.audit`, `auth_db.audit`, `chat_guard.audit_event` |
| Model subprocess and MCP servers | Environment is an allow-list, not inherited: the CLI gets PATH/HOME/locale/proxy/CA settings plus its own OAuth token; the MCP servers get named settings plus only what they need (`SO_SECRET_KEY` for the Jira token decrypt; the one password variable of the chosen target for the DAA server) | `claude_direct._env`, `claude_runner._child_env`, `mcp_server.server_env`, `daa_bridge/runtime.mcp_config_path` |
| Config / vault files | No tool takes a file path: documents are addressed by id, the Claude CLI runs with `--tools ""` (no Bash, no file tools) and `--strict-mcp-config`; the MCP config is written to a private file (0600), not argv | `claude_direct._base_cmd`, `daa/claude_runner` |
| SQL on allowed schemas | Credential **tables** (APP_USERS, DBA_USERS, USER$, LINK$, V$SQL*, DBA_CREDENTIALS, `*VAULT*`, `*SECRET*`, `*PASSWORD*`, ...) and **columns** (PASSWORD, PASSWD, PWD, PASSPHRASE, SECRET, TOKEN, API_KEY, ACCESS_KEY, PRIVATE_KEY, CREDENTIAL, SALT, `PASSWORD_HASH`, ...) are refused anywhere in the tree (select list, alias source, subquery, CTE, WHERE, ORDER BY), with a clear message. Metadata columns (`PASSWORD_EXPIRY_DT`, `LAST_PASSWORD_CHANGE`, `TOKEN_COUNT`) pass. `SELECT *` on a table that has such a column is caught after execution by result column name | `sql_secrets.check_sql`, called by `daa/sql_guard.validate` and `app/services/sql_safety.guard_select_only` |

Settings: `SO_REDACT_PII_TEXT=off` turns off card/SSN masking in prose and files; `SO_SQL_ALLOW_COLUMNS=A,B` allows named columns the name rule would refuse;
`SO_SQL_BLOCK_TABLES=A,B` refuses more tables; `SO_RATE_LIMIT_SCALE` scales the per-person question limit (30 questions per 5 minutes by default, `ask.user` in `rate_limit.POLICY`).

## Other standard guardrails

| Guardrail | Status | Where |
|---|---|---|
| SELECT-only: DML, DDL, PL/SQL, EXECUTE, stacked statements, locking, SELECT INTO | Present (verified by corpus in the new tests) | `daa/sql_guard.py`, `app/services/sql_safety.py` |
| Comment tricks, string-literal tricks, `;` chaining | Present (comments stripped, literals masked, parse must give one SELECT) | same |
| Dangerous packages (DBMS_*, UTL_*, SYS.*, HTTPURITYPE, package calls) | Present | same |
| DB links only when the person approved them for the run | Present | `sql_guard.approved_links`, `agent_dblinks` |
| Row limit, statement timeout | Present (`FETCH FIRST cap+1`, `set_call_timeout`, per-run time budget) | `sql_guard.validate`, `sql_safety.set_call_timeout` |
| Per-run tool-call cap and time budget | Present (`SO_MCP_MAX_CALLS`, `--max-turns`, budget nudges) | `copilot/mcp_server.budget_note`, `claude_direct._base_cmd` |
| Per-person question rate limit | Added | `rate_limit.POLICY["ask.user"]`, `chat_guard.rate_check` |
| Concurrent runs / daily question and spend caps | Present (one run per chat, daily limit, budget) | `copilot/runs`, `daa_bridge/runtime`, `copilot/budget` |
| No outbound network from tools except allow-listed | Present: no tool fetches a URL; Jira only on allow-listed host names, https, no IP literals | `jira/client.py` (`SO_JIRA_HOSTS`) |
| SSRF check for any future fetch tool | Added as a module with tests; not wired because no tool fetches URLs | `security/net.py` |
| Attachments/exports kept 2 days then deleted | Present | `platform/retention.py` |
| Size limits, file-name sanitising | Present (upload MB caps, `_safe_name`, `safe_filename`, 5 MB export body, generated file cap) | `daa/documents`, `daa/filegen`, `router.export_file`, `security/files.safe_filename` |
| Zip path traversal | Present: members are stored by id under a server-chosen folder, file names reduced to a basename | `daa/documents.store_many` |
| HTML reports: CSP, no external scripts or images | Present for the built-in HTML export (nonce CSP) and the sandboxed preview header; **added** for every text/HTML file as written (external references removed, no-network CSP injected when missing) | `daa/render/html_export.py`, `daa/main.py` (`_SANDBOX_CSP`), `security/files.py` |
| PII masked by column name in chat results (SSN, DOB, EMAIL, PHONE, ADDRESS, NAME, CARD, ACCOUNT) | Present: consistent tokens (`EMAIL#a3f9`) so joins and counts work; **PROD on by default**, `SO_PII_MASK=on` for every environment, audited 15-minute unmask action. Card and SSN numbers in prose and files are masked by value (added) | `copilot/redact.py`, `routers/guardrails.py` |
| Audit trail for refusals and redactions | Added (`guardrail` category in `so_audit`: `INPUT_CREDENTIAL_REMOVED`, `CREDENTIAL_REQUEST_REFUSED`, `OUTPUT_REDACTED`, `TOOL_RESULT_REDACTED`, `INJECTION_FLAGGED`, `SQL_CREDENTIAL_BLOCKED`, `CREDENTIAL_COLUMN_WITHHELD`) | `chat_guard.audit_event` |
| Least privilege per role | Present (capability checks on routes; per-intent tool deny lists) | `resiliency/router.require_cap`, `intent_router.denied_tools` |
| Output size caps | Present (tool result cap with shrinking, report and export caps) | `copilot/mcp_server._fit`, `tools.to_tool_json` |
| Errors without internals | Present for database errors (`safe_error`); credential text in any other message is now redacted by the stream and SSE scrubbers | `resiliency/warehouse.safe_error` |
| Fail closed when a guard errors | Added for tool results, SSE events, logs, files; the SQL credential check refuses on an internal error | each hook |
| Prompt injection: tool results, rows, attachments, Jira are data | Present (`<untrusted>` fencing) and extended (rows flagged, extra phrases: disable guardrails, send elsewhere, call a tool, markdown image exfiltration) | `copilot/untrusted.py`, `chat_guard.scan_injection` |

## Prompt injection

Tool results and attachments are fenced and scanned; instruction-like text produces a visible warning (and, for attachments, a notice to the person) and an audit row. Both system
prompts carry the same non-negotiable security section (`security/prompt.py`). Heuristics catch lazy and accidental injection only; a determined attacker can phrase around any
pattern list. The structural defence is that no tool can read a credential, write outside the chat's own stores, or reach the network.

## Known limits (what is NOT covered)

- Regex detection misses secrets that look like ordinary text (a short dictionary-word password with no key name nearby), secrets split with spaces or encoded (base64 of a password, URL-encoded), and secrets in images or scanned PDFs the model can read. Strict mode (what the person types) catches `my password is X`, nothing else of that kind.
- Card and SSN detection can false-positive on long numeric ids that pass Luhn; in tables and files only space/dash-grouped cards are masked.
- The credential check is by **name**: a password stored in a column called `NOTES` cannot be seen. The read-only database user with least-privilege grants is the real control; the guard gives a clear, early error.
- `SO_SECRET_KEY` is passed to the Spectrum MCP server (and the DAA bridge server) because the Jira tools decrypt the person's own token with it. A tool bug that exposed process memory could expose it. A token-exchange service would remove this.
- The DAA bridge MCP server also receives the one database password variable of the selected target; it never reaches the model, tool results are scrubbed, but it is in that process.
- Binary formats (PDF, DOCX, XLSX, PPTX, images) are protected by scrubbing their input, not by reading the final bytes.
- Output redaction runs on the server. Text already shown on screen before a rule is added is not recalled.
- Existing stored conversations, logs and files written before this change are not rewritten.
- The user-message screen cannot judge intent: a refusal rule that is too broad refuses an innocent question (reword it); one that is too narrow lets a cleverly worded request reach the model, which still has the security section and no tool that can read a credential.
- The standalone Data Analysis Agent (without the `app` package) does not get the SQL credential check; its read-only user is the control there.
- **Kiro (SO_INSIGHT_ENGINE=kiro): the tool config holds a database password variable.** To let Spectrum's tool server reach Oracle, `kiro_cli.build_tools` adds the one password variable of the chosen connection (and of the environment's metadata connection), found through `kiro_cli._db_password_env`, to the tool server's environment. That environment is written to `<person's work folder>/.kiro/settings/mcp.json`, a mode-600 file in the person's own folder, for the length of the run, and deleted afterwards (also on error, Stop and timeout). The Kiro process and its MCP server run as the service user and can read that file and process environment while the run lasts; the answer stream and tool results are still scrubbed. A killed server process could leave the file behind until the next run in that folder overwrites it. Recommended alternative (not implemented, not verified with Kiro): have the tool server read its own password from a root-only secrets file or the service environment instead of receiving it through Kiro's config, so no password is written to the person's folder. This was left as it is on purpose: it works in production and the alternative has not been tested.
- Kiro's credits are not dollars: the Kiro path never sends a dollar field to a non-administrator (the same output scrub as Claude), and Kiro runs are not counted against the dollar allowance.
