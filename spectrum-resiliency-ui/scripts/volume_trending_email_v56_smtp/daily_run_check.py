#!/usr/bin/env python3
"""
daily_run_check.py
==================

Determines which extracts have COMPLETED their incremental load for the current
day, and rewrites tables.conf accordingly for the downstream volume-trending
report (run.sh / build_report.py).

Completion rule
---------------
Completion is driven by an explicit allowlist of the 40 incremental S3-upload
metadata entries (one per extract), loaded from extract_entries.conf:

    target_table,workflow_nm,mapping_nm,job_nm

The check queries INFA_PROCESS_METADATA_CFG for EXACTLY these
(workflow_nm, mapping_nm, job_nm) rows - which are the primary key of that
table, so each maps to at most one row. An extract is complete for *today* when
its row's START_TIME is set to the NEXT day (TRUNC(START_TIME) = TRUNC(SYSDATE)+1).
The framework advances START_TIME to the next window after a successful run, so
"START_TIME already on tomorrow" == "today's run finished". END_TIME is not
tested (for a half-open daily window it is the next boundary, tomorrow+1, and
trails START_TIME by one window).

There is no token matching, no include/exclude lists and no EH/S3 pairing: the
allowlist names the exact rows, which is what makes the check exact.

Output
------
Rewrites tables.conf:
  * header comment block (preserved verbatim, CRLF line endings)
  * one line per completed extract:
        charter.<target_table>,SNAPSHOT_DT,thresholds=null:n;neg:n;zero:n;rows:n;no_data_check=on|off
    (thresholds sourced from table_thresholds.conf; see load_thresholds)
  * if no extract is complete, only the header remains (no data lines).

Connection
----------
Uses the framework's own connection registry (app.database.get_connection),
the same path build_report.py uses. No credentials are held in this script.
set_current_env(VT_ENV) selects the environment (default PROD); get_connection()
with no connection name resolves to that env's is_metadata connection, where
INFA_PROCESS_METADATA_CFG lives.

Exit codes
----------
    0  success (tables.conf rewritten; may be header-only/empty of data)
    2  setup error (cannot import app.database, unknown VT_ENV, or missing/invalid
       extract_entries.conf)
    3  database / metadata-query error
    4  could not write tables.conf
"""

import argparse
import os
import sys
import datetime as dt

# Connect through the volume-trending framework's own connection registry
# (app.database) rather than opening a raw driver connection. This is the SAME
# path build_report.py uses, so:
#   * no Oracle credentials live in this script (passwords come from the
#     framework's password_env vars, resolved inside app.database),
#   * get_connection() with no `connection=` arg auto-resolves to the env's
#     is_metadata connection - exactly where INFA_PROCESS_METADATA_CFG lives,
#   * CLOB fetch behaviour (fetch_lobs=False) is already configured there,
#     so JSON_VALUE(config_json, ...) returns plain strings.
#
# Requires (same as run.sh / build_report.py):
#   PYTHONPATH          includes the backend dir that contains `app`
#   COX_EH_CONFIG_DIR   points at the framework config
#   the framework's password_env variables (typically from cox-eh/.env)
try:
    from app.database import get_connection, set_current_env
except Exception as exc:  # pragma: no cover
    sys.stderr.write(
        "FATAL: could not import app.database (check PYTHONPATH / COX_EH_CONFIG_DIR): {}\n".format(exc)
    )
    sys.exit(2)


# tables.conf header — kept byte-identical to the shipped file (CRLF added on write)
CONF_HEADER = [
    "# Volume trending config",
    "#",
    "# Format:   schema.table,date_column,thresholds=null:n;neg:n;zero:n;rows:n;no_data_check=on|off",
    "#   - Lines starting with # are ignored",
    "#   - Blank lines ignored",
    "#   - 4th field carries per-table thresholds (null/neg/zero/rows) plus the",
    "#     optional no_data_check (on|off), sourced from table_thresholds.conf;",
    "#     tables absent there default to 10 each and no_data_check=on.",
    "#",
    "# NOTE: Data lines below are regenerated automatically by daily_run_check.py",
    "#       on each run. Manual edits to data lines will be overwritten.",
    "#       Edit thresholds in table_thresholds.conf, not here.",
    "",
]

DATE_COLUMN = "SNAPSHOT_DT"   # every extract in tables.conf trends on SNAPSHOT_DT
SCHEMA_PREFIX = "charter"     # emitted lowercase schema qualifier

# Per-table threshold lookup. A separate file (table_thresholds.conf, beside
# tables.conf by default) maps each target table to its null/neg/zero/rows
# thresholds. Any table not listed there falls back to DEFAULT_THRESHOLD for all
# four. The 4th tables.conf field is rendered as:
#   thresholds=null:<n>;neg:<n>;zero:<n>;rows:<n>;no_data_check=<on|off>
THRESHOLDS_FILENAME = "table_thresholds.conf"   # default, resolved beside tables.conf
DEFAULT_THRESHOLD = 10
THRESHOLD_KEYS = ("null", "neg", "zero", "rows")   # fixed order in the emitted field

# Optional per-table attribute. In table_thresholds.conf:  no_data_check=on|off
# When absent for a table, it defaults to NO_DATA_CHECK_DEFAULT. It is appended
# to the emitted tables.conf field after the four thresholds.
NO_DATA_CHECK_KEY = "no_data_check"
NO_DATA_CHECK_DEFAULT = "on"
NO_DATA_CHECK_VALID = ("on", "off")

# --- Extract allowlist -------------------------------------------------------
# The completion check is driven by an explicit list of the 40 incremental
# S3-upload metadata entries, one per extract. Each line maps a target table to
# the exact (workflow_nm, mapping_nm, job_nm) of its INFA_PROCESS_METADATA_CFG
# row. The check queries ONLY these rows - no token matching, no include/exclude
# lists, no EH/S3 pairing. This makes completion detection exact.
ENTRIES_FILENAME = "extract_entries.conf"   # default, resolved beside tables.conf


def log(msg: str) -> None:
    """Timestamped line to stdout; the wrapper tees this into the shared log."""
    ts = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print("{} | [DAILY_RUN_CHECK] {}".format(ts, msg), flush=True)


def normalize_table(raw: str) -> str:
    """Strip an optional schema qualifier and lowercase. 'CHARTER.SALES' -> 'sales'."""
    if raw is None:
        return None
    t = raw.strip()
    if not t:
        return None
    if "." in t:
        t = t.split(".")[-1]      # keep the part after the last dot
    return t.strip().lower()


def load_entries(path: str) -> list:
    """
    Load the extract allowlist: one line per extract mapping a target table to
    the exact metadata identity of its incremental S3-upload row.
    Format:  target_table,workflow_nm,mapping_nm,job_nm
    Returns a list of dicts: {"table","workflow_nm","mapping_nm","job_nm"}.
    A missing file or malformed line is fatal to the caller (returns None) - the
    whole check depends on this list, so we do not silently proceed with a
    partial or empty allowlist.
    """
    if not path or not os.path.exists(path):
        log("FATAL: extract entries file not found: {}".format(path))
        return None
    entries = []
    seen_tables = set()
    try:
        with open(path, "r") as fh:
            for ln in fh:
                s = ln.strip()
                if not s or s.startswith("#"):
                    continue
                parts = [p.strip() for p in s.split(",")]
                if len(parts) != 4:
                    log("FATAL: malformed entries line (need 4 fields): {}".format(s[:160]))
                    return None
                tbl = parts[0].lower()
                if not tbl or not parts[1] or not parts[2] or not parts[3]:
                    log("FATAL: entries line has an empty field: {}".format(s[:160]))
                    return None
                if tbl in seen_tables:
                    log("FATAL: duplicate target table in entries file: {}".format(tbl))
                    return None
                seen_tables.add(tbl)
                entries.append({"table": tbl,
                                "workflow_nm": parts[1],
                                "mapping_nm": parts[2],
                                "job_nm": parts[3]})
    except Exception as exc:
        log("FATAL: could not read entries file {} ({})".format(path, str(exc)[:200]))
        return None
    log("loaded {} extract entries from {}".format(len(entries), path))
    return entries


def fetch_completed_extracts(conn, cfg_table: str, entries: list):
    """
    Return a sorted list of target-table names whose incremental S3-upload entry
    (identified EXACTLY by workflow_nm + mapping_nm + job_nm from the allowlist)
    has START_TIME set to tomorrow (TRUNC(START_TIME) = TRUNC(SYSDATE)+1).

    The (workflow_nm, mapping_nm, job_nm) triple is the primary key of
    INFA_PROCESS_METADATA_CFG, so each allowlist entry maps to at most one row.
    The 'tomorrow' test runs in SQL against the DB clock, independent of host TZ.

    An extract whose row is missing, or whose START_TIME is NULL / not tomorrow,
    is simply not complete (logged for visibility). No token matching, no
    include/exclude lists, no EH/S3 pairing.
    """
    # Query exactly the allowlisted rows. Bind the triples so the query is driven
    # entirely by the file - the WHERE matches on the full PK of the CFG table.
    # Oracle has a 1000-item limit on a single IN-list; 40 triples is well under,
    # and we match on the composite key via OR-ed AND groups bound positionally.
    binds = {}
    conds = []
    for i, e in enumerate(entries):
        binds["wf%d" % i] = e["workflow_nm"]
        binds["mp%d" % i] = e["mapping_nm"]
        binds["jb%d" % i] = e["job_nm"]
        conds.append("(workflow_nm = :wf{i} AND mapping_nm = :mp{i} AND job_nm = :jb{i})".format(i=i))

    sql = (
        "SELECT workflow_nm, mapping_nm, job_nm, "
        "       CASE WHEN start_time IS NOT NULL "
        "             AND TRUNC(start_time) = TRUNC(SYSDATE) + 1 "
        "            THEN 'Y' ELSE 'N' END AS next_day_set "
        "FROM   " + cfg_table + " "
        "WHERE  " + " OR ".join(conds)
    )

    cur = conn.cursor()
    try:
        cur.execute(sql, binds)
        rows = cur.fetchall()
    finally:
        cur.close()

    # Index the DB result by the exact (wf, mp, jb) triple so we can map each
    # allowlist entry to its row deterministically.
    found = {}
    for (wf, mp, jb, flag) in rows:
        found[(wf, mp, jb)] = flag

    complete = []
    not_advanced = []
    missing = []
    for e in entries:
        key = (e["workflow_nm"], e["mapping_nm"], e["job_nm"])
        flag = found.get(key)
        if flag is None:
            missing.append(e["table"])           # no matching CFG row at all
        elif flag == "Y":
            complete.append(e["table"])           # START_TIME = tomorrow -> done
        else:
            not_advanced.append(e["table"])       # row exists but START_TIME not tomorrow

    complete.sort()
    log("entries={} rows_found={} complete={} not_advanced={} missing={}"
        .format(len(entries), len(rows), len(complete), len(not_advanced), len(missing)))
    if not_advanced:
        log("not advanced today (START_TIME not tomorrow): {}".format(", ".join(sorted(not_advanced))))
    if missing:
        # A missing row means the allowlist and the CFG table disagree - loud,
        # because it points at a renamed/removed entry the file must be updated for.
        log("WARN: no CFG row for these allowlisted extracts (check names): {}"
            .format(", ".join(sorted(missing))))
    log("COMPLETE today ({}): {}".format(len(complete), ", ".join(complete) if complete else "(none)"))

    return complete


def load_thresholds(path: str) -> dict:
    """
    Load the per-table threshold lookup file.
    Format per data line:  <table>: null=<n>;neg=<n>;zero=<n>;rows=<n>[;no_data_check=on|off]
      - table name lowercased
      - the four keys may appear in any order; any key omitted for a listed
        table falls back to DEFAULT_THRESHOLD at render time
      - optional no_data_check=on|off; omitted -> NO_DATA_CHECK_DEFAULT at render
    Returns { table: {"null":n,"neg":n,"zero":n,"rows":n,"no_data_check":"on|off"} }.
    Missing file or a malformed line is tolerated: the file is optional and any
    table absent from it (or the whole file missing) falls back to defaults at
    render time.
    """
    table_map = {}
    if not path or not os.path.exists(path):
        log("thresholds file not found ({}); all tables will use default {}"
            .format(path, DEFAULT_THRESHOLD))
        return table_map
    try:
        with open(path, "r") as fh:
            for ln in fh:
                s = ln.strip()
                if not s or s.startswith("#"):
                    continue
                if ":" not in s:
                    log("WARN: skipping malformed thresholds line (no ':'): {}".format(s[:120]))
                    continue
                tbl_part, kv_part = s.split(":", 1)
                tbl = tbl_part.strip().lower()
                if not tbl:
                    log("WARN: skipping thresholds line with empty table name: {}".format(s[:120]))
                    continue
                vals = {}
                bad = False
                for pair in kv_part.split(";"):
                    pair = pair.strip()
                    if not pair:
                        continue
                    if "=" not in pair:
                        log("WARN: bad key=value '{}' in thresholds line: {}".format(pair, s[:120]))
                        bad = True
                        break
                    k, v = pair.split("=", 1)
                    k = k.strip().lower()
                    v = v.strip()
                    if k == NO_DATA_CHECK_KEY:
                        vlow = v.lower()
                        if vlow not in NO_DATA_CHECK_VALID:
                            log("WARN: invalid {} value '{}' (expected on/off), using default '{}' in: {}"
                                .format(NO_DATA_CHECK_KEY, v, NO_DATA_CHECK_DEFAULT, s[:120]))
                            continue
                        vals[NO_DATA_CHECK_KEY] = vlow
                        continue
                    if k not in THRESHOLD_KEYS:
                        log("WARN: unknown threshold key '{}' (ignored) in: {}".format(k, s[:120]))
                        continue
                    try:
                        vals[k] = int(v)
                    except ValueError:
                        log("WARN: non-integer value for '{}' in thresholds line: {}".format(k, s[:120]))
                        bad = True
                        break
                if bad or not vals:
                    continue
                table_map[tbl] = vals
    except Exception as exc:
        log("WARN: could not read thresholds file {} ({}); using defaults".format(path, str(exc)[:200]))
        return {}
    log("thresholds loaded for {} table(s) from {}".format(len(table_map), path))
    return table_map


def thresholds_field(table: str, table_map: dict) -> str:
    """Render the 4th tables.conf field for one table, applying DEFAULT_THRESHOLD
    for any table (or any single key) not present in the lookup, and appending
    the optional no_data_check attribute (default NO_DATA_CHECK_DEFAULT when the
    table has no explicit value)."""
    vals = table_map.get(table, {})
    parts = []
    for k in THRESHOLD_KEYS:
        parts.append("{}:{}".format(k, vals.get(k, DEFAULT_THRESHOLD)))
    ndc = vals.get(NO_DATA_CHECK_KEY, NO_DATA_CHECK_DEFAULT)
    return "thresholds=" + ";".join(parts) + ";{}={}".format(NO_DATA_CHECK_KEY, ndc)


def write_tables_conf(path: str, tables: list, table_map: dict = None) -> None:
    """
    Overwrite tables.conf with the header plus one data line per completed extract:
        <schema>.<table>,<date_col>,thresholds=null:n;neg:n;zero:n;rows:n;no_data_check=on|off
    Thresholds come from table_map (see load_thresholds); missing entries default.
    Uses CRLF to match the shipped file. Writes atomically (temp + os.replace).
    """
    table_map = table_map or {}
    lines = list(CONF_HEADER)
    for tbl in tables:
        lines.append("{schema}.{table},{col},{thr}".format(
            schema=SCHEMA_PREFIX, table=tbl, col=DATE_COLUMN,
            thr=thresholds_field(tbl, table_map)))

    body = "\r\n".join(lines) + "\r\n"

    tmp = path + ".tmp.{}".format(os.getpid())
    with open(tmp, "w", newline="") as fh:   # newline="" -> our explicit \r\n is preserved
        fh.write(body)
    os.replace(tmp, path)   # atomic on POSIX; run.sh never sees a partial file

    log("tables.conf rewritten: {} data line(s) -> {}".format(len(tables), path))


# --------------------------------------------------------------------- state
# Per-day cross-run dedup: within a single day the 3 runs must not re-emit an
# extract already emitted by an earlier run. State is a dated file listing the
# target tables already processed today. A new calendar day => new filename =>
# automatic reset. On every run we also prune any state file from a prior day.

STATE_PREFIX = "daily_run_check_state_"   # + YYYYMMDD + .txt, beside tables.conf


def _state_dir(tables_conf_path: str) -> str:
    d = os.path.dirname(os.path.abspath(tables_conf_path))
    return d or "."


def _state_path_for(tables_conf_path: str, day: str) -> str:
    return os.path.join(_state_dir(tables_conf_path), "{}{}.txt".format(STATE_PREFIX, day))


def prune_old_state(tables_conf_path: str, today: str) -> None:
    """Delete any state file whose date is not `today` (YYYYMMDD). This is the
    'delete yesterday's file before today's first run' guarantee - and it also
    cleans up any older orphans, so a missed day never leaves stale state."""
    d = _state_dir(tables_conf_path)
    keep = "{}{}.txt".format(STATE_PREFIX, today)
    try:
        names = os.listdir(d)
    except Exception as exc:
        log("WARN: cannot list state dir {} to prune: {}".format(d, str(exc)[:200]))
        return
    for name in names:
        if name.startswith(STATE_PREFIX) and name.endswith(".txt") and name != keep:
            p = os.path.join(d, name)
            try:
                os.remove(p)
                log("pruned old state file: {}".format(name))
            except Exception as exc:
                log("WARN: could not remove old state file {}: {}".format(name, str(exc)[:200]))


def load_processed(state_path: str) -> set:
    """Return the set of target tables already emitted earlier today (empty if
    this is the first run of the day / no file yet)."""
    if not os.path.exists(state_path):
        return set()
    seen = set()
    try:
        with open(state_path, "r") as fh:
            for line in fh:
                t = line.strip().lower()
                if t and not t.startswith("#"):
                    seen.add(t)
    except Exception as exc:
        log("WARN: could not read state file {} ({}); treating as empty".format(state_path, str(exc)[:200]))
        return set()
    return seen


def append_processed(state_path: str, tables: list) -> None:
    """Append newly-emitted target tables to today's state file (create if new).
    Append (not overwrite) so each run adds only its delta and the file
    accumulates the full set processed across the day."""
    if not tables:
        return
    try:
        new_file = not os.path.exists(state_path)
        with open(state_path, "a") as fh:
            if new_file:
                fh.write("# target tables processed today (one per line); auto-pruned next day\n")
            for t in tables:
                fh.write(t + "\n")
        log("state updated: +{} table(s) -> {}".format(len(tables), os.path.basename(state_path)))
    except Exception as exc:
        # Non-fatal for THIS run's output, but must be loud: if we can't persist
        # state, the next run could re-emit these tables (duplicate in a later
        # run's report). Surface it clearly.
        log("ERROR: could not update state file {} ({}); next run may re-emit these tables"
            .format(state_path, str(exc)[:200]))


def main() -> int:
    ap = argparse.ArgumentParser(description="Rewrite tables.conf with today's completed extracts.")
    ap.add_argument("--tables-conf", required=True, help="Path to tables.conf to overwrite.")
    ap.add_argument("--cfg-table", default=os.environ.get("CFG_TABLE", "CHARTER.INFA_PROCESS_METADATA_CFG"),
                    help="Metadata config table (default: $CFG_TABLE).")
    ap.add_argument("--thresholds-conf", default=None,
                    help="Per-table threshold file. Default: table_thresholds.conf "
                         "in the same directory as --tables-conf.")
    ap.add_argument("--entries-conf", default=None,
                    help="Extract allowlist file (target_table,workflow_nm,mapping_nm,job_nm). "
                         "Default: extract_entries.conf in the same directory as --tables-conf.")
    args = ap.parse_args()

    # Select the active environment the same way build_report.py does (VT_ENV,
    # default PROD). set_current_env makes get_connection() resolve to that
    # env's is_metadata connection when called with no explicit connection name.
    vt_env = os.environ.get("VT_ENV", "PROD").upper()
    log("start env={} cfg_table={} tables_conf={}".format(vt_env, args.cfg_table, args.tables_conf))
    try:
        set_current_env(vt_env)
    except Exception as exc:
        log("FATAL: could not set env {}: {}".format(vt_env, str(exc)[:300]))
        return 2

    # Resolve and load the extract allowlist (target_table + wf/mp/jb triple).
    # This file drives the entire completion check, so a missing/invalid file is
    # a hard setup error - we do not proceed with a partial list.
    entries_path = args.entries_conf
    if not entries_path:
        entries_path = os.path.join(
            os.path.dirname(os.path.abspath(args.tables_conf)) or ".",
            ENTRIES_FILENAME)
    entries = load_entries(entries_path)
    if not entries:
        log("FATAL: no usable extract entries ({}); aborting".format(entries_path))
        return 2

    # get_connection() with no `connection=` -> the env's metadata connection
    # (where INFA_PROCESS_METADATA_CFG lives). Pool-acquired and auto-released.
    try:
        with get_connection() as conn:
            completed = fetch_completed_extracts(conn, args.cfg_table, entries)
    except Exception as exc:
        log("FATAL: metadata query failed: {}".format(str(exc)[:300]))
        return 3

    # --- Per-day cross-run dedup -------------------------------------------
    # Day key is the LOCAL date; the completion test itself uses the DB date
    # (TRUNC(SYSDATE)). If host and DB drift across a midnight boundary this
    # could differ by a day, but for 10:00/15:00/18:00 runs that is not a risk.
    today = dt.datetime.now().strftime("%Y%m%d")
    prune_old_state(args.tables_conf, today)          # deletes any prior-day file(s)
    state_path = _state_path_for(args.tables_conf, today)

    processed = load_processed(state_path)            # emitted by earlier runs today
    # Delta = all-complete now, minus what earlier runs already emitted today.
    delta = [t for t in completed if t not in processed]
    if processed:
        log("dedup: {} complete, {} already processed today, {} new this run"
            .format(len(completed), len(processed), len(delta)))

    # Resolve the thresholds file: explicit --thresholds-conf, else
    # table_thresholds.conf beside tables.conf.
    thr_path = args.thresholds_conf
    if not thr_path:
        thr_path = os.path.join(
            os.path.dirname(os.path.abspath(args.tables_conf)) or ".",
            THRESHOLDS_FILENAME)
    threshold_map = load_thresholds(thr_path)

    try:
        write_tables_conf(args.tables_conf, delta, threshold_map)
    except Exception as exc:
        log("FATAL: could not write tables.conf: {}".format(str(exc)[:300]))
        return 4

    # Persist the delta so later runs today won't re-emit these. Done AFTER a
    # successful tables.conf write so state never claims a table we didn't emit.
    append_processed(state_path, delta)

    log("done: {} extract(s) emitted this run ({} complete overall today)"
        .format(len(delta), len(processed) + len(delta)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
