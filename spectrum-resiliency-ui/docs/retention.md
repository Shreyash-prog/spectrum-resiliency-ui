# Document retention: 2 days

Any document the app holds is kept for at most 48 hours. The rule protects people's documents and saves disk space.

## What is purged after 48 hours

| Location (under the data and state folders) | How it is purged |
|---|---|
| Uploaded documents, their extracted text and part files, and files the agent generated (`daa/uploads/**`, `copilot/uploads/**`) | file age; the row in the document store stays, marked `expired` |
| Generated reports (`reports/**`) | file age; the report row stays with `expired: true` |
| Dataset files and recipes (`copilot/datasets/**`) | file age (regenerable) |
| Document search indexes (`state/docindex/**`) | file age |
| S2TM drafts (`state/s2tm_drafts/**`) | file age |
| Per-person Claude session transcripts (`**/projects/**/*.jsonl` under `claude_home`, `daa/users`, `copilot/users`) | file age. They hold what the agent read, so a chat older than 2 days starts a fresh session when continued |
| Claude answer cache (`so_llm_cache`) | rows deleted |
| Chat attachment cards in `so_messages` | the card keeps its name and size, loses any embedded excerpt, and is marked `expired` |

## Purged sooner (6 hours, `SO_RETENTION_TEMP_HOURS`)

Agent MCP config files, run journals, `scratch`/`tmp` folders, and orphaned temporary files (`*.tmp`, `*.part`, `tmp*`).

## Kept longer, and why

Audit trail, query log, usage and budget records, approval metadata (who, when, hash), document names/sizes/dates, and chat text typed by people. They are records, not document content, and follow the housekeeping settings (`SO_RETAIN_*`). Original archives and application code are never touched: only paths inside the runtime data and state folders are considered, and symlinks are never followed.

## Settings

* `SO_RETENTION_HOURS` default 48, never above 48 (a larger value is clamped).
* `SO_RETENTION_TEMP_HOURS` default 6.
* `SO_RETENTION_MAX_GB` optional soft cap, off by default. When the document files together are larger, the oldest go first, even if younger than the limit. The cap can shorten retention, never lengthen it.
* `SO_RETENTION=0` turns the background pass off (not recommended).

## When it runs

A background thread sweeps every 15 minutes and returns space to the SQLite files with `VACUUM` (off the request path). Reading an expired file is treated as gone: downloads answer **410** "This file expired after 2 days and was removed.", and attachment cards in older chats show as expired.

## Verify

* Admins: `GET /api/v1/admin/retention` shows the policy, bytes and files held per location, and the last sweep (files and rows purged, bytes freed). `POST /api/v1/admin/retention/sweep` runs a pass now.
* `data/retention.json` holds the last result (counts only, no file names).
* Tests: `backend/tests/test_retention.py`.
