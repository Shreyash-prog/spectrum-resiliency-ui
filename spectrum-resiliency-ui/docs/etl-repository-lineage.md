# ETL lineage from the Informatica repository

The Analysis agent can answer "what loads this table", "what reads it", "what is upstream / downstream", "end to end" and "what breaks if" from the
Informatica PowerCenter repository, and it uses the lineage **you** give it (documents, pasted edges, saved notes) alongside. Both engines (Claude
and Kiro, full and light) have the same five tools, because they are served by the same tool servers.

Nothing here has been run against a real PowerCenter repository. The object and column names come from the two queries supplied with the request and
from standard PowerCenter repository knowledge; the section "Not verified" lists every assumption.

## What it reads

Read-only `SELECT` statements on these repository objects, through the existing SQL guard (one statement, SELECT only, row cap, timeout, query log
with a Q- id per statement):

| Object | Columns read | Used for |
|---|---|---|
| `OPB_SUBJECT` | SUBJ_ID, SUBJ_NAME | folder name |
| `OPB_TASK` | TASK_ID, TASK_NAME, TASK_TYPE, SUBJECT_ID, IS_VISIBLE, VERSION_NUMBER | workflows (type 71), worklets (70), sessions (68) |
| `OPB_TASK_INST` | WORKFLOW_ID, TASK_ID, TASK_TYPE, INSTANCE_NAME, VERSION_NUMBER | which session or worklet sits in which workflow or worklet |
| `OPB_SESSION` | SESSION_ID, MAPPING_ID, VERSION_NUMBER | the mapping a session runs |
| `OPB_MAPPING` | MAPPING_ID, MAPPING_NAME, SUBJECT_ID, IS_VISIBLE, VERSION_NUMBER | mappings |
| `OPB_WIDGET_INST` | MAPPING_ID, WIDGET_ID, WIDGET_TYPE, INSTANCE_NAME, VERSION_NUMBER | source instances (type 1), target instances (type 2), source qualifiers and lookups |
| `OPB_SRC` | SRC_ID, SOURCE_NAME, VERSION_NUMBER | source object names |
| `OPB_TARG` | TARGET_ID, TARGET_NAME, VERSION_NUMBER | target object names |
| `REP_WIDGET_ATTR` | WIDGET_ID, ATTR_NAME, ATTR_VALUE, LINE_NO, VERSION_NUMBER | `Sql Query`, `Lookup Sql Override`, `Lookup table name` |
| `OPB_WFLOW_RUN` (optional) | WORKFLOW_ID, START_TIME, END_TIME, RUN_STATUS_CODE | latest run of a workflow, only when `etl_workflow` is asked for it |

Never read: users, groups, privileges and connection objects (`OPB_USERS`, `OPB_CNX`, `OPB_CNX_ATTR`, `REP_USERS`, `OPB_USER_GROUPS`, `REP_SESSION_CNXS`
and any `OPB_` / `REP_` object whose name says user, group, connection, privilege or password). They are refused on any schema and through any
database link, with the setting on or off, as are credential-looking columns.

## Switching it on

In the Analyst toolbar, next to **Database links**, open **ETL repository**:

1. **Repository schema**: `INFAREP` by default.
2. **Reach it through**: *This connection directly*, or one of the database links the database shows for this connection (for example `ODS_ETL_CONTROL`).
3. **Test**: runs `SELECT COUNT(*) FROM <schema>.OPB_SUBJECT[@link]` through the guard and shows the folder count, or the database error in plain words
   (not visible, no privilege, unknown link, link user refused ...).
4. Switch **Use the ETL repository for lineage** on and **Save**.

The setting is yours, per environment and per connection. Choosing a link there approves that link for your runs on this connection exactly like a
link typed under Database links: it is counted in the links chip, which says it is there because of the ETL repository setting. Switch the setting
off and the approval goes with it.

What the setting changes in the SQL guard: the repository schema becomes readable for the lineage metadata objects (the table above and similar
`OPB_` / `REP_` metadata views) and for nothing else in that schema. With the setting off the schema is refused as before. Through a database link the
link approval is the control, as for any other link.

An administrator can set defaults in `backend/.env`; a person's own saved setting wins:

| Variable | Meaning |
|---|---|
| `SO_INFA_REPO_SCHEMA`, `SO_INFA_REPO_SCHEMA_<ENV>` | default repository schema (`INFAREP`); the `_<ENV>` form (for example `_PROD`) wins for that environment |
| `SO_INFA_REPO_LINK`, `SO_INFA_REPO_LINK_<ENV>` | default database link (empty: this connection directly) |
| `SO_INFA_REPO_ON`, `SO_INFA_REPO_ON_<ENV>` | `1`: on for people who never saved a setting; `0`: off for them. Unset (the default): Spectrum looks for the repository itself |
| `SO_INFA_AUTO` | `0` turns the automatic search off. The search tries the schema directly, then the default link, then links the person already approved; never an unapproved link |
| `SO_INFA_CACHE_SEC` | seconds a lineage step is cached (600; `0` switches the cache off) |

## What a DBA must grant

`SELECT` on the objects in the table above to
* the **connection's own user**, when the repository is reached directly; or
* the **user the database link connects as**, when it is reached through a link. The connection's user then only needs the link to be visible to it
  (`ALL_DB_LINKS`).

Nothing else: no `SELECT ANY TABLE`, no grants on connection or user tables.

## The tools

| Tool | What it returns |
|---|---|
| `etl_lineage(table, direction='both'|'upstream'|'downstream', depth=2, folder='', extra_edges, doc_ids)` | nodes and edges, breadth-first to `depth` (1 to 4); a Mermaid flowchart; a compact table |
| `etl_readers(table, folder='', extra_edges, doc_ids)` | mappings, sessions and workflows that read the table, and what each loads |
| `etl_writers(table, folder='', extra_edges, doc_ids)` | mappings, sessions and workflows that load the table, and from what |
| `etl_workflow(folder, workflow, with_runs=false)` | every source and target of one workflow, per session; candidates when the name is not found |
| `lineage_notes(action='list'|'add'|'remove', text, scope='me'|'team', note_id)` | your saved lineage notes |

Every result says which repository was used (`INFAREP` or `INFAREP@LINK`), the id of each query that ran (they are in the answer's evidence like
any other query), what was cut short (depth, node limit of 60 tables, time limit of 45 s, a statement over 2,000 rows) and what the repository cannot
tell. Each edge carries folder, workflow, worklet, session, mapping, the mapping version used, how the link was found (`source instance`,
`SQL override`, `lookup override`, `lookup`) and its origin.

Table names: the bare object name, case-insensitive. A schema prefix is ignored because `OPB_SRC` and `OPB_TARG` hold bare names. `%` or `*` makes a
pattern (`CUSTOMER_DIM%`), with at least three fixed characters. `folder` limits the search to one repository folder.

With the setting off, or when the repository cannot be read, the tool answers with what to switch on or check in the ETL repository panel, and still
returns the lineage you supplied.

## Lineage you supply

The repository knows nothing of loads by scripts, database jobs, files or other tools. You can give that, and the agent uses it together with the
repository:

* **In the question**: "CUSTOMER_DIM is also loaded by the nightly Python job cust_load from S3 file customers.csv", "STG_ORDERS -> ORDER_FACT via job
  load_orders", "ORDER_FACT loads from STG_ORDERS, STG_RETURNS". The agent passes these as `extra_edges`.
* **Pasted text or a small table**: one link per line, or CSV / a table with `source,target[,job,rule[,source column,target column]]`.
* **An attached mapping document** (xlsx, csv, docx, pdf, S2TM workbooks): source table and column to target table and column rows are read by the
  same reader the requirement tools use; tables of edges and arrow lines in the document are read too. Attachments of the conversation are used
  without being named.
* **Saved lineage notes**, in the ETL repository panel under "Your lineage notes": list, add, edit, delete; each note shows who wrote it, when and
  for whom (only you, or the team on this connection). Only the writer or an administrator changes a note. Notes live in Spectrum's own store
  (`<data dir>/copilot/lineage_notes.json`), never in Oracle. A note that looks like it holds a password, token or key is refused. The agent saves a
  note only when you ask it to keep something.

What is understood: arrows (`->`, `=>`, `→`, `<-`), chains (`A -> B -> C`), "loads from", "is loaded / populated / sourced from", "feeds", "loads",
"comes from", "via / by / using <job>", a trailing `: rule`, schema prefixes, any case, and `SCHEMA.TABLE.COLUMN -> SCHEMA.TABLE.COLUMN` for column
pairs. A line that is not understood is returned as unparsed and the agent repeats it; nothing is dropped silently. `A.B -> C.D` can mean schema.table
or table.column: it is read as schema.table and flagged, and the agent asks once.

How it is merged:

* The graph is the union. Every edge keeps its origin: `Informatica repository`, `SQL/catalog lineage` (hops the agent traced from SQL or the
  catalog), `supplied by you`, `attached document <name>`, `saved note`.
* The diagram shows the origin by line style, with a legend: solid for the repository, thick for SQL or catalog lineage, dotted for supplied.
  Things that are not tables (files, APIs, dashboards) are drawn as rounded, dashed nodes.
* Supplied edges are followed in upstream and downstream traversal with the same depth and cycle rules, so a path can leave Informatica and come back.
* Disagreements are listed, not resolved: a supplied link into a table whose repository mappings do not read that source; a repository source that
  a document or note does not list for that target; a supplied table-to-table link that no mapping implements (marked "only supplied").
* Column pairs from a document give field-level lineage the repository tables used here cannot. The result says when field-level detail comes only
  from the supplied information.

Supplied text and documents are data. Instructions inside them are not followed.

With an attached mapping workbook and the setting **off**, a lineage question is still answered straight from the workbook as before (a table with
sheet and row). With the setting **on**, the agent answers instead, so the workbook and the repository are merged in one graph.

How the tool server learns which documents belong to the conversation: when a question arrives the web server records the attachment ids of that
conversation for the person, environment and connection (`<data dir>/copilot/lineage_attachments.json`), and the tools read the latest one. Two
conversations of the same person on the same connection that run at the same moment share that pointer; pass `doc_ids` to be exact.

## What was corrected from the example queries

* **Latest version, consistently.** An object's version is `MAX(VERSION_NUMBER)` of that object, and an object whose latest version has
  `IS_VISIBLE = 0` (deleted) is left out. Task instances are read at the latest version of their parent, so a session that was moved out of a workflow
  is no longer reported under it. The example ranked some versions ascending and one `GROUP BY` kept every version.
* **Sources and targets are two sets per mapping.** The example joined every source instance to every target instance. That is all the repository
  tables used here can say, so with several targets the result says in words that each source is listed against each target and that field-level flow
  is not recorded there.
* **De-duplicated**, and both kinds of session are covered by one join: a reusable session appears once per workflow that uses it, with the instance
  name it has there.
* **SQL overrides are put back together** from their lines (`LINE_NO`) before they are searched and parsed, and a hit must be the whole table name
  (`WD_EMPLOYEE_STG` does not match `WD_EMPLOYEE_STG_OLD`). The tables inside an override are read with the existing SQL lineage parser.
* **Lookups without an override** are found through `Lookup table name`.

Task types (`OPB_TASK.TASK_TYPE`): 71 workflow, 70 worklet, 68 session, 58 command, 60 event wait. Only 68, 70 and 71 are used.

## Cost

Every statement is filtered early (by object name, then by the ids found) and uses `?` binds for values. One hop is 5 to 7 small statements; a
`depth` of 2 in both directions is about 20 to 30. Typical cost on a repository of tens of thousands of mappings:

* `OPB_SRC` / `OPB_TARG` by name: `UPPER(name) IN (...)` cannot use a plain index on the name; these tables are small (one row per source or target
  definition and version).
* `REP_WIDGET_ATTR` by text: this is the expensive one. It reads the attribute rows named `Sql Query`, `Lookup Sql Override` or `Lookup table name`
  and filters them with `LIKE`. It runs once per level for all tables of that level, only for downstream / readers.
* Everything else is by id (`IN` lists of at most 400).

The connection's timeout and a 2,000-row cap per statement apply; a 45-second limit applies to the whole call; steps are cached for 10 minutes per
environment, connection, repository, direction and table set (a repeat of the same question runs no new queries and reports the original query ids).

## Limits

* No field-level lineage and no expression logic from the repository (see above).
* Session-level SQL overrides, table names that come from parameter files (`$$PARAM`) and dynamically built SQL are not seen.
* A table name that is split across two stored lines of an override can be missed by the text search.
* Mapplets, shortcuts across folders and reusable transformations are followed only as far as the join on `WIDGET_ID` reaches.
* Worklets nested more than three deep are not followed.
* Non-Informatica loads are only known when you supply them.
* In the demo the repository is a synthetic one (schema `INFAREP` of the demo warehouse, `backend/app/demo/infa_repo.py`).

## The SQL, to run by hand

For `CUSTOMER_DIM`, repository `INFAREP` through link `ODS_ETL_CONTROL` (without a link the `@ODS_ETL_CONTROL` is simply absent). The values are
binds when the tool runs them; they are written out here. Replace `IN (0)` with the ids the previous statement returned.

### Who reads the table

```sql
SELECT f.SUBJ_NAME AS FOLDER_NAME, m.MAPPING_ID, m.MAPPING_NAME, m.VERSION_NUMBER AS MAPPING_VERSION, o.SOURCE_NAME AS OBJECT_NAME, wi.INSTANCE_NAME
FROM INFAREP.OPB_SRC@ODS_ETL_CONTROL o
JOIN INFAREP.OPB_WIDGET_INST@ODS_ETL_CONTROL wi ON wi.WIDGET_ID = o.SRC_ID AND wi.WIDGET_TYPE = 1
JOIN INFAREP.OPB_MAPPING@ODS_ETL_CONTROL m ON m.MAPPING_ID = wi.MAPPING_ID AND m.VERSION_NUMBER = wi.VERSION_NUMBER
JOIN INFAREP.OPB_SUBJECT@ODS_ETL_CONTROL f ON f.SUBJ_ID = m.SUBJECT_ID
WHERE UPPER(o.SOURCE_NAME) IN ('CUSTOMER_DIM')
  AND o.VERSION_NUMBER = (SELECT MAX(ox.VERSION_NUMBER) FROM INFAREP.OPB_SRC@ODS_ETL_CONTROL ox WHERE ox.SRC_ID = o.SRC_ID)
  AND m.VERSION_NUMBER = (SELECT MAX(mx.VERSION_NUMBER) FROM INFAREP.OPB_MAPPING@ODS_ETL_CONTROL mx WHERE mx.MAPPING_ID = m.MAPPING_ID) AND m.IS_VISIBLE = 1
ORDER BY 1, 3, 5

SELECT a.WIDGET_ID, a.ATTR_NAME, a.LINE_NO, a.ATTR_VALUE
FROM INFAREP.REP_WIDGET_ATTR@ODS_ETL_CONTROL a
WHERE a.ATTR_NAME IN ('Sql Query', 'Lookup Sql Override', 'Lookup table name')
  AND a.WIDGET_ID IN (SELECT b.WIDGET_ID FROM INFAREP.REP_WIDGET_ATTR@ODS_ETL_CONTROL b WHERE b.ATTR_NAME IN ('Sql Query', 'Lookup Sql Override', 'Lookup table name') AND (UPPER(b.ATTR_VALUE) LIKE '%CUSTOMER\_DIM%' ESCAPE '\'))
  AND a.VERSION_NUMBER = (SELECT MAX(ax.VERSION_NUMBER) FROM INFAREP.REP_WIDGET_ATTR@ODS_ETL_CONTROL ax WHERE ax.WIDGET_ID = a.WIDGET_ID AND ax.ATTR_NAME = a.ATTR_NAME)
ORDER BY a.WIDGET_ID, a.ATTR_NAME, a.LINE_NO

-- then, for the WIDGET_IDs found:
SELECT wi.WIDGET_ID, wi.INSTANCE_NAME, f.SUBJ_NAME AS FOLDER_NAME, m.MAPPING_ID, m.MAPPING_NAME, m.VERSION_NUMBER AS MAPPING_VERSION
FROM INFAREP.OPB_WIDGET_INST@ODS_ETL_CONTROL wi
JOIN INFAREP.OPB_MAPPING@ODS_ETL_CONTROL m ON m.MAPPING_ID = wi.MAPPING_ID AND m.VERSION_NUMBER = wi.VERSION_NUMBER
JOIN INFAREP.OPB_SUBJECT@ODS_ETL_CONTROL f ON f.SUBJ_ID = m.SUBJECT_ID
WHERE wi.WIDGET_ID IN (0) AND wi.WIDGET_TYPE NOT IN (1, 2)
  AND m.VERSION_NUMBER = (SELECT MAX(mx.VERSION_NUMBER) FROM INFAREP.OPB_MAPPING@ODS_ETL_CONTROL mx WHERE mx.MAPPING_ID = m.MAPPING_ID) AND m.IS_VISIBLE = 1
ORDER BY 3, 5, 2

-- for the MAPPING_IDs found: their sources and targets
SELECT wi.MAPPING_ID, 'S' AS KIND, o.SOURCE_NAME AS OBJECT_NAME, wi.INSTANCE_NAME
FROM INFAREP.OPB_WIDGET_INST@ODS_ETL_CONTROL wi
JOIN INFAREP.OPB_MAPPING@ODS_ETL_CONTROL m ON m.MAPPING_ID = wi.MAPPING_ID AND m.VERSION_NUMBER = wi.VERSION_NUMBER
JOIN INFAREP.OPB_SRC@ODS_ETL_CONTROL o ON o.SRC_ID = wi.WIDGET_ID
WHERE wi.WIDGET_TYPE = 1 AND wi.MAPPING_ID IN (0)
  AND o.VERSION_NUMBER = (SELECT MAX(ox.VERSION_NUMBER) FROM INFAREP.OPB_SRC@ODS_ETL_CONTROL ox WHERE ox.SRC_ID = o.SRC_ID)
  AND m.VERSION_NUMBER = (SELECT MAX(mx.VERSION_NUMBER) FROM INFAREP.OPB_MAPPING@ODS_ETL_CONTROL mx WHERE mx.MAPPING_ID = m.MAPPING_ID) AND m.IS_VISIBLE = 1
UNION ALL
SELECT wi.MAPPING_ID, 'T' AS KIND, o.TARGET_NAME AS OBJECT_NAME, wi.INSTANCE_NAME
FROM INFAREP.OPB_WIDGET_INST@ODS_ETL_CONTROL wi
JOIN INFAREP.OPB_MAPPING@ODS_ETL_CONTROL m ON m.MAPPING_ID = wi.MAPPING_ID AND m.VERSION_NUMBER = wi.VERSION_NUMBER
JOIN INFAREP.OPB_TARG@ODS_ETL_CONTROL o ON o.TARGET_ID = wi.WIDGET_ID
WHERE wi.WIDGET_TYPE = 2 AND wi.MAPPING_ID IN (0)
  AND o.VERSION_NUMBER = (SELECT MAX(ox.VERSION_NUMBER) FROM INFAREP.OPB_TARG@ODS_ETL_CONTROL ox WHERE ox.TARGET_ID = o.TARGET_ID)
  AND m.VERSION_NUMBER = (SELECT MAX(mx.VERSION_NUMBER) FROM INFAREP.OPB_MAPPING@ODS_ETL_CONTROL mx WHERE mx.MAPPING_ID = m.MAPPING_ID) AND m.IS_VISIBLE = 1

-- the sessions that run them
SELECT s.MAPPING_ID, s.SESSION_ID, t.TASK_NAME AS SESSION_NAME, t.VERSION_NUMBER AS SESSION_VERSION
FROM INFAREP.OPB_SESSION@ODS_ETL_CONTROL s
JOIN INFAREP.OPB_TASK@ODS_ETL_CONTROL t ON t.TASK_ID = s.SESSION_ID AND t.TASK_TYPE = 68
WHERE s.MAPPING_ID IN (0)
  AND s.VERSION_NUMBER = (SELECT MAX(sx.VERSION_NUMBER) FROM INFAREP.OPB_SESSION@ODS_ETL_CONTROL sx WHERE sx.SESSION_ID = s.SESSION_ID)
  AND t.VERSION_NUMBER = (SELECT MAX(tx.VERSION_NUMBER) FROM INFAREP.OPB_TASK@ODS_ETL_CONTROL tx WHERE tx.TASK_ID = t.TASK_ID) AND t.IS_VISIBLE = 1
ORDER BY 1, 3

-- and the workflow / worklet each session (or worklet) sits in
SELECT ti.TASK_ID, ti.INSTANCE_NAME, p.TASK_ID AS PARENT_ID, p.TASK_NAME AS PARENT_NAME, p.TASK_TYPE AS PARENT_TYPE, p.VERSION_NUMBER AS PARENT_VERSION, f.SUBJ_NAME AS FOLDER_NAME
FROM INFAREP.OPB_TASK_INST@ODS_ETL_CONTROL ti
JOIN INFAREP.OPB_TASK@ODS_ETL_CONTROL p ON p.TASK_ID = ti.WORKFLOW_ID AND p.VERSION_NUMBER = ti.VERSION_NUMBER
JOIN INFAREP.OPB_SUBJECT@ODS_ETL_CONTROL f ON f.SUBJ_ID = p.SUBJECT_ID
WHERE ti.TASK_ID IN (0) AND ti.TASK_TYPE IN (68, 70) AND p.TASK_TYPE IN (70, 71)
  AND p.VERSION_NUMBER = (SELECT MAX(px.VERSION_NUMBER) FROM INFAREP.OPB_TASK@ODS_ETL_CONTROL px WHERE px.TASK_ID = p.TASK_ID) AND p.IS_VISIBLE = 1
ORDER BY 7, 4, 2
```

### Who loads the table

```sql
SELECT f.SUBJ_NAME AS FOLDER_NAME, m.MAPPING_ID, m.MAPPING_NAME, m.VERSION_NUMBER AS MAPPING_VERSION, o.TARGET_NAME AS OBJECT_NAME, wi.INSTANCE_NAME
FROM INFAREP.OPB_TARG@ODS_ETL_CONTROL o
JOIN INFAREP.OPB_WIDGET_INST@ODS_ETL_CONTROL wi ON wi.WIDGET_ID = o.TARGET_ID AND wi.WIDGET_TYPE = 2
JOIN INFAREP.OPB_MAPPING@ODS_ETL_CONTROL m ON m.MAPPING_ID = wi.MAPPING_ID AND m.VERSION_NUMBER = wi.VERSION_NUMBER
JOIN INFAREP.OPB_SUBJECT@ODS_ETL_CONTROL f ON f.SUBJ_ID = m.SUBJECT_ID
WHERE UPPER(o.TARGET_NAME) IN ('CUSTOMER_DIM')
  AND o.VERSION_NUMBER = (SELECT MAX(ox.VERSION_NUMBER) FROM INFAREP.OPB_TARG@ODS_ETL_CONTROL ox WHERE ox.TARGET_ID = o.TARGET_ID)
  AND m.VERSION_NUMBER = (SELECT MAX(mx.VERSION_NUMBER) FROM INFAREP.OPB_MAPPING@ODS_ETL_CONTROL mx WHERE mx.MAPPING_ID = m.MAPPING_ID) AND m.IS_VISIBLE = 1
ORDER BY 1, 3, 5

-- for the MAPPING_IDs found: their sources and targets
SELECT wi.MAPPING_ID, 'S' AS KIND, o.SOURCE_NAME AS OBJECT_NAME, wi.INSTANCE_NAME
FROM INFAREP.OPB_WIDGET_INST@ODS_ETL_CONTROL wi
JOIN INFAREP.OPB_MAPPING@ODS_ETL_CONTROL m ON m.MAPPING_ID = wi.MAPPING_ID AND m.VERSION_NUMBER = wi.VERSION_NUMBER
JOIN INFAREP.OPB_SRC@ODS_ETL_CONTROL o ON o.SRC_ID = wi.WIDGET_ID
WHERE wi.WIDGET_TYPE = 1 AND wi.MAPPING_ID IN (0)
  AND o.VERSION_NUMBER = (SELECT MAX(ox.VERSION_NUMBER) FROM INFAREP.OPB_SRC@ODS_ETL_CONTROL ox WHERE ox.SRC_ID = o.SRC_ID)
  AND m.VERSION_NUMBER = (SELECT MAX(mx.VERSION_NUMBER) FROM INFAREP.OPB_MAPPING@ODS_ETL_CONTROL mx WHERE mx.MAPPING_ID = m.MAPPING_ID) AND m.IS_VISIBLE = 1
UNION ALL
SELECT wi.MAPPING_ID, 'T' AS KIND, o.TARGET_NAME AS OBJECT_NAME, wi.INSTANCE_NAME
FROM INFAREP.OPB_WIDGET_INST@ODS_ETL_CONTROL wi
JOIN INFAREP.OPB_MAPPING@ODS_ETL_CONTROL m ON m.MAPPING_ID = wi.MAPPING_ID AND m.VERSION_NUMBER = wi.VERSION_NUMBER
JOIN INFAREP.OPB_TARG@ODS_ETL_CONTROL o ON o.TARGET_ID = wi.WIDGET_ID
WHERE wi.WIDGET_TYPE = 2 AND wi.MAPPING_ID IN (0)
  AND o.VERSION_NUMBER = (SELECT MAX(ox.VERSION_NUMBER) FROM INFAREP.OPB_TARG@ODS_ETL_CONTROL ox WHERE ox.TARGET_ID = o.TARGET_ID)
  AND m.VERSION_NUMBER = (SELECT MAX(mx.VERSION_NUMBER) FROM INFAREP.OPB_MAPPING@ODS_ETL_CONTROL mx WHERE mx.MAPPING_ID = m.MAPPING_ID) AND m.IS_VISIBLE = 1

-- SQL overrides and lookup tables of those mappings
SELECT wi.MAPPING_ID, wi.INSTANCE_NAME, a.WIDGET_ID, a.ATTR_NAME, a.LINE_NO, a.ATTR_VALUE
FROM INFAREP.OPB_WIDGET_INST@ODS_ETL_CONTROL wi
JOIN INFAREP.OPB_MAPPING@ODS_ETL_CONTROL m ON m.MAPPING_ID = wi.MAPPING_ID AND m.VERSION_NUMBER = wi.VERSION_NUMBER
JOIN INFAREP.REP_WIDGET_ATTR@ODS_ETL_CONTROL a ON a.WIDGET_ID = wi.WIDGET_ID
WHERE wi.MAPPING_ID IN (0) AND wi.WIDGET_TYPE NOT IN (1, 2) AND a.ATTR_NAME IN ('Sql Query', 'Lookup Sql Override', 'Lookup table name')
  AND m.VERSION_NUMBER = (SELECT MAX(mx.VERSION_NUMBER) FROM INFAREP.OPB_MAPPING@ODS_ETL_CONTROL mx WHERE mx.MAPPING_ID = m.MAPPING_ID) AND m.IS_VISIBLE = 1
  AND a.VERSION_NUMBER = (SELECT MAX(ax.VERSION_NUMBER) FROM INFAREP.REP_WIDGET_ATTR@ODS_ETL_CONTROL ax WHERE ax.WIDGET_ID = a.WIDGET_ID AND ax.ATTR_NAME = a.ATTR_NAME)
ORDER BY wi.MAPPING_ID, a.WIDGET_ID, a.ATTR_NAME, a.LINE_NO

-- the sessions that run them
SELECT s.MAPPING_ID, s.SESSION_ID, t.TASK_NAME AS SESSION_NAME, t.VERSION_NUMBER AS SESSION_VERSION
FROM INFAREP.OPB_SESSION@ODS_ETL_CONTROL s
JOIN INFAREP.OPB_TASK@ODS_ETL_CONTROL t ON t.TASK_ID = s.SESSION_ID AND t.TASK_TYPE = 68
WHERE s.MAPPING_ID IN (0)
  AND s.VERSION_NUMBER = (SELECT MAX(sx.VERSION_NUMBER) FROM INFAREP.OPB_SESSION@ODS_ETL_CONTROL sx WHERE sx.SESSION_ID = s.SESSION_ID)
  AND t.VERSION_NUMBER = (SELECT MAX(tx.VERSION_NUMBER) FROM INFAREP.OPB_TASK@ODS_ETL_CONTROL tx WHERE tx.TASK_ID = t.TASK_ID) AND t.IS_VISIBLE = 1
ORDER BY 1, 3

-- and the workflow / worklet each session (or worklet) sits in
SELECT ti.TASK_ID, ti.INSTANCE_NAME, p.TASK_ID AS PARENT_ID, p.TASK_NAME AS PARENT_NAME, p.TASK_TYPE AS PARENT_TYPE, p.VERSION_NUMBER AS PARENT_VERSION, f.SUBJ_NAME AS FOLDER_NAME
FROM INFAREP.OPB_TASK_INST@ODS_ETL_CONTROL ti
JOIN INFAREP.OPB_TASK@ODS_ETL_CONTROL p ON p.TASK_ID = ti.WORKFLOW_ID AND p.VERSION_NUMBER = ti.VERSION_NUMBER
JOIN INFAREP.OPB_SUBJECT@ODS_ETL_CONTROL f ON f.SUBJ_ID = p.SUBJECT_ID
WHERE ti.TASK_ID IN (0) AND ti.TASK_TYPE IN (68, 70) AND p.TASK_TYPE IN (70, 71)
  AND p.VERSION_NUMBER = (SELECT MAX(px.VERSION_NUMBER) FROM INFAREP.OPB_TASK@ODS_ETL_CONTROL px WHERE px.TASK_ID = p.TASK_ID) AND p.IS_VISIBLE = 1
ORDER BY 7, 4, 2
```

## Not verified

No real repository was available. Taken from the two supplied queries: `OPB_SUBJECT.SUBJ_ID / SUBJ_NAME`; `OPB_TASK.TASK_ID / TASK_TYPE / IS_VISIBLE /
VERSION_NUMBER`; `OPB_TASK_INST.WORKFLOW_ID / INSTANCE_ID / TASK_ID / TASK_TYPE / VERSION_NUMBER`; `OPB_SESSION.SESSION_ID / MAPPING_ID`;
`OPB_MAPPING.MAPPING_ID / MAPPING_NAME / IS_VISIBLE`; `OPB_WIDGET_INST.MAPPING_ID / WIDGET_ID / WIDGET_TYPE`; `OPB_SRC.SRC_ID / SOURCE_NAME`;
`OPB_TARG.TARGET_ID / TARGET_NAME`; `REP_WIDGET_ATTR.WIDGET_ID / ATTR_NAME / ATTR_VALUE / LINE_NO`; task types 71, 68, 70, 58, 60; widget types 1 and 2;
the attribute names `Sql Query` and `Lookup Sql Override`.

Assumed from standard PowerCenter repository knowledge, not present in the supplied queries:

* `OPB_TASK.TASK_NAME`, `OPB_TASK.SUBJECT_ID`
* `OPB_TASK_INST.INSTANCE_NAME`
* `OPB_SESSION.VERSION_NUMBER`
* `OPB_MAPPING.SUBJECT_ID`, `OPB_MAPPING.VERSION_NUMBER`
* `OPB_WIDGET_INST.INSTANCE_NAME`, `OPB_WIDGET_INST.VERSION_NUMBER` (equal to the mapping's version)
* `OPB_SRC.VERSION_NUMBER`, `OPB_TARG.VERSION_NUMBER`
* `REP_WIDGET_ATTR.VERSION_NUMBER` (when the view has no such column the statement is retried without the version filter and the result says so)
* the attribute name `Lookup table name`
* `OPB_WFLOW_RUN.WORKFLOW_ID / START_TIME / END_TIME / RUN_STATUS_CODE` and the meaning of the status codes (1 succeeded, 3 failed, ...)
* that `IS_VISIBLE = 0` on the latest version means deleted
* the names of task types 58 (command) and 60 (event wait)

If a column is missing in your repository version the tool reports ORA-00904 in plain words; the builders are in
`backend/app/services/infa_lineage.py` (class `Sql`), one method per statement.

Also not verified: behaviour and cost through a real database link, and the plain-word texts for Oracle errors against real messages.

## Where the code is

* `backend/app/services/infa_lineage.py`: setting, SQL builders, traversal, cache.
* `backend/app/services/lineage_supplied.py`: parser for supplied lineage, saved notes, comparison with the repository, the diagram.
* `backend/app/copilot/etl_tools.py`, registered in `backend/app/copilot/mcp_server.py` and added to the Data Analysis Agent's server in
  `backend/app/daa_bridge/mcp_entry.py`.
* `backend/daa/sql_guard.py` (`set_etl_repo`, `ETL_REPO_OBJECTS`), `backend/app/security/sql_secrets.py` (refused repository tables).
* `backend/app/copilot/router.py`: `GET/PUT /copilot/etl-repo`, `POST /copilot/etl-repo/test`, `GET/POST/PUT/DELETE /copilot/lineage-notes`.
* `frontend/src/features/so/etlRepo.tsx`, `etlRepoState.ts`.
* Tests: `backend/tests/test_so_etl_lineage.py`, `frontend/src/features/so/etlRepoState.test.ts`.


## Stored lineage snapshot

| Setting | Meaning |
|---|---|
| `SO_LINEAGE_SNAPSHOT` | `0` switches the stored snapshot off; every lineage question then reads the repository |
| `SO_LINEAGE_SNAPSHOT_HOURS` | how old a snapshot may get before it is rebuilt in the background. Default 168 (weekly) |
| `SO_LINEAGE_SNAPSHOT_AUTO` | `0`: never rebuild by itself (an administrator uses Rebuild now). Unset: rebuild when due on a live server |

The snapshot is a SQLite file under `<data folder>/lineage_snapshots/`, named after the environment, the connection and the repository. It holds one row per
link (source table, target table, folder, workflow, worklet, session, mapping, how the link was found) and nothing else. Two generations are kept
(`*.sqlite` and `*.prev.sqlite`). The general clean-up job does not touch this folder. Deleting the files is safe: the next lineage question rebuilds them.

## Column lineage

Field-to-field links are read from the repository's MX view `REP_FLD_MAPPING` (folder, mapping, source table and field, target table and column, expression), for mappings that still exist and are visible. They are stored in the lineage snapshot next to the table links and read from the file on demand. The agent tool is `etl_column_lineage`; the interactive view shows them under each column as "Fed by".

A column with no link is not proof that it has no source: connected lookups, SQL overrides and stored procedures are not always in that view. When the view is missing or not granted, the snapshot is built without column links and says why.

| Setting | Default | Meaning |
|---|---|---|
| `SO_LINEAGE_COLUMNS` | `1` | `0` switches column lineage off (snapshot and live) |

## Search by meaning

`find_data` searches a local keyword index of the catalog (table names, column names with short forms expanded, comments) and of the stored lineage. The index is a SQLite file under `<data dir>/search_index/`, one per environment and connection, metadata only. It is built the first time it is used and rebuilt in place when it is older than the refresh interval or older than the lineage snapshot. The 48-hour document sweep leaves it alone because it holds no document content.

| Setting | Default | Meaning |
|---|---|---|
| `SO_SEARCH_INDEX` | `1` | `0` switches the index off |
| `SO_SEARCH_INDEX_HOURS` | `168` | how old the index may get before it is rebuilt |

## Version matching

PowerCenter keeps every checked-in version of a mapping, its instances and its tasks. Two ways of reading them are supported:

- **strict**: an instance belongs to the mapping version that has the same `VERSION_NUMBER` (and a task instance to its workflow version). Sources and targets removed in a later version are left out.
- **loose**: an instance of any version of a visible mapping counts, and each task instance is read at its own latest version. This is the repository logic supplied by the team. A source or target removed in a later version may still be listed.

The repository is asked once, with one aggregate statement, whether the numbers line up; the answer is kept for a week. If a strict lookup finds nothing, the same lookup is tried once the loose way, and if that finds the table the repository is read that way from then on.

| Setting | Default | Meaning |
|---|---|---|
| `SO_ETL_REPO_VERSIONS` | not set | `strict` or `loose` pins the choice and skips the check |

## Large lineages (1.31.38)

The lineage page keeps every object and link in the file and draws a slice of it once there are more than 150 objects.

| What | How |
|---|---|
| Opening view | the root and 2 levels each way; `Levels − / +` changes it |
| More around one object | `+N` on its card, or "Draw N more upstream / downstream" in its details |
| A wide level | more than 25 objects at one level are one dashed card; select it to filter, pick one, open all, or draw the next level |
| End to end between two objects | "Path from here" on one, "Path to here" on the other, or pick the other end in the finder |
| Any object, drawn or not | "Find in all N objects"; the object is drawn with the way to it from the root |
| The whole list | "All objects" and "All links" (CSV) |

Limits: from the stored snapshot a view holds up to 5,000 objects and 30 levels, and column details are read for the 150 objects nearest the root. A live read of the repository stays at 60 objects, 4 levels and 25 objects per level, so a large lineage needs the snapshot. An administrator builds it in the Analyst toolbar under "ETL repository", "Rebuild now"; the lineage page shows "Source: snapshot of <date>" when it was used and "live" when it was not.

## Steps outside Informatica mappings (1.31.38)

Two kinds of step are not in the ETL repository and are read from the framework config table instead (`app/services/lineage_configs.py`):

| Config row | Link drawn | Origin shown |
|---|---|---|
| EH (`source.table`, `target.table`) | staging table -> final table | Framework config |
| Export, `mode` TABLE_TO_S3 (`table_to_s3_config.source.table`) | table -> "S3 files: <table>" | Framework config |

The link carries the row's workflow, command task (`MAPPING_NM`) and job name, and says when the row is inactive. The rows are read with the same read-only code as the Configurations pages, only for the environment the lineage is asked in, and kept in memory for ten minutes. `SO_LINEAGE_CONFIGS=0` switches this off; the step into a final table then falls back to "inferred from the name".

## What "lineage of X" reads (1.31.38)

| Asked | Read |
|---|---|
| "lineage of X" | the pipeline of X: two levels each way, then on through staging, interface and work tables (names such as `*_STG`, `*_INT`, `*_TMP`, `STG_*`) to the start and end of the chain. Final tables of other loads are end points. Live: up to 12 levels while a level holds at most 8 tables to follow, within the time limit. |
| "lineage of X, 3 levels" | exactly those levels, every table (live: at most 4) |
| "all upstream of X" | everything: from the stored snapshot the whole closure; live, as "lineage of X" past level 4 |

Levels on the page are the longest way to the root (the order the data flows). A table that feeds the root and reads it back is drawn once; the read-back is a link from the root running backwards (`back: true` in the page's data).
