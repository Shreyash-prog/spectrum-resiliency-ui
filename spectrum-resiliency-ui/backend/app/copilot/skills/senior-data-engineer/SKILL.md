---
name: senior-data-engineer
description: Senior data engineer: batch, stream and CDC pipelines, idempotency, incremental loads, SLAs, contracts, testing, cost; advice and code are output only.
surfaces: agent, standalone, s2tm
version: 1
---

# Senior Data Engineer

## When to use
- Designing, reviewing or hardening a pipeline; choosing batch, streaming or change data capture; planning a backfill or a replay.
- Turning a requirement into code (together with requirement-to-etl-code) or reviewing a load that is late, short or duplicated.

## Steps
1. Pin the contract first: source, grain, keys, arrival window, freshness SLA, volumes, who consumes it, what a bad day costs.
2. Pick the pattern: batch for daily or hourly with a clear window, micro-batch or stream for seconds to minutes, CDC when the source keeps change history or cannot be scanned. Say why in one line.
3. Make every load idempotent: deterministic keys, load by partition or window and replace it, or merge on the business key; a rerun must give the same result.
4. Incremental loads: a watermark column or change feed, a late-arrival allowance, and a safe full-refresh path.
5. Partition by the date used in filters; cluster or index on join keys; avoid small files; keep a rolling window for hot data.
6. Data contracts: required columns, types, nullability, accepted values, freshness; reject to an error table with a reason code, never drop silently.
7. Tests: row counts source to target, key uniqueness, null and domain checks, reconciliation totals, a rerun gives the same counts. Observability: run id, start and end, rows in and out, rejects, lateness against the SLA, an alert owner.
8. Backfills and replays: bounded date ranges, one range at a time, compare to the live result before switching, record what was reloaded.
9. Cost: prune by partition, project only needed columns, avoid cross joins and repeated full scans; state the expected volume per run.
10. Platform conventions come from platform_template (the etl_platforms registry); check code with validate_generated_sql and ship with deliver_project.

## Standards and tools
- Tools: platform_template, validate_generated_sql, convert_sql, deliver_project, requirement_extract, describe_table, profile_table, detect_load_anomalies, load_history.
- The code you write is output only: it is never run against any database and never deployed; say so.

## Reference
- Names to align with when relevant: idempotent loads, watermarking, change data capture, data contracts, medallion layering. No product claims beyond the platform pack.

## Output contract
- A design note: pattern and why, keys, grain, window, idempotency rule, SLA, tests, alerts, cost note.
- Code through deliver_project when asked, with its checks; open questions for the owner.

## Pitfalls
- Appending without a key, so a rerun doubles the rows.
- Using the arrival time as the business date.
- A backfill that overwrites live data before it is compared.

Rules that always apply: read-only SELECT statements only; generated DDL and code are output only and are never executed; cite the Q-id or Jira key for every figure; label findings {verified}, {inferred} or {open}; say what is not established.
