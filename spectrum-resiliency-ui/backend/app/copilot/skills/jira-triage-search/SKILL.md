---
name: jira-triage-search
description: Find the Jira issues about an incident without drowning in matches: narrow, page, and report what was read. Jira is read-only.
surfaces: agent
version: 1
---

# Jira Triage Search

## When to use
- "Is there already a ticket for this?", "list the issues about <error / workflow / table>", a repeat-incident check.

## Steps
1. jira_projects once to learn the project keys; write JQL with a project when you can.
2. Start NARROW, with exact strings joined by AND, never a single common word:
   - the error code AND the component: text ~ "HIVE_CANNOT_OPEN_SPLIT" AND text ~ "docsis_topology"
   - the workflow or job name on its own when it is distinctive: text ~ "wf_charter_cdm_premises_inc_load"
   - a symptom only together with a date window: text ~ "HUB_NM" AND text ~ "blank" AND updated >= -30d
3. Always end with a window and an order: AND updated >= -30d ORDER BY updated DESC.
4. Read the envelope: `total`, `shown`, `next_start_at`, `hint`. If the total is over about 50, narrow again (add project, status, another exact string) before paging. Page with start_at only when the narrowed query is still large and the older rows matter.
5. Open the few issues that look like the incident with jira_issue (status, owner, comments, history). Use jira_extract only for a long list or a count by status or owner.
6. Report: the query you ran, total vs shown, the matching issues (key, summary, status, owner, updated), which one already covers the date or partition in question, and which look like repeats.

## Output contract
- A table of matching issues with Jira keys as links, the JQL used, "showing N of M", and one sentence per likely duplicate. Each claim {verified} (cited J- id) or {inferred}. If nothing matches, say which queries returned zero.

## Pitfalls
- Never run text ~ on a common column or table name alone: it matches every issue that mentions the premises load at all.
- Do not stop at "too many results". Narrow and search again; the result is always compact (one short row per issue).
- Never create, edit, comment on or transition an issue.
