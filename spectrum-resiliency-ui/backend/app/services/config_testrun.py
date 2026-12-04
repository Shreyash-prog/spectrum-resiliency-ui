"""Config test run: pre-flight checks plus a simulated run of the framework.

Two modes, chosen by the user:

  * ``mock``  - no database access at all. Lints the config and walks through
    every step the framework would take, with deterministic made-up volumes,
    so people can see what a run would look like (file names, S3 keys, error
    table rows, alert email) before anything exists.
  * ``live``  - adds read-only checks against the selected connection:
    tables and columns exist, the partition key is real, DQ SQL columns resolve.

Nothing here writes to Oracle, the file system or S3.
"""
from __future__ import annotations

import hashlib
import re
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional

from . import config_lint
from .config_lint import get_path

PASS, WARN, FAIL, SKIP = "pass", "warn", "fail", "skip"

_SECTION_GROUP = {
    "load": "Load window", "source": "Source", "target": "Target", "error": "Error table",
    "dq_sql": "DQ SQL", "email": "Alerts", "dq_alert": "Alerts", "abort_on_error": "Alerts",
    "logging": "Runtime", "lock": "Runtime", "runtime": "Runtime", "retry": "Runtime",
    "file": "Files", "compression": "Files", "encryption": "Security", "done_file": "Files",
    "purge": "Housekeeping", "source_s3": "Source", "file_routing": "Files",
}


def _group(path: str) -> str:
    parts = [p for p in path.split(".") if p not in ("table_to_s3_config", "s3_to_s3_config")]
    return _SECTION_GROUP.get(parts[0].split("[")[0] if parts else "", "Config")


def _seed(*parts: Any) -> int:
    return int(hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()[:8], 16)


def _parse_day(v: Any) -> Optional[date]:
    if not v:
        return None
    s = str(v).strip()
    if s.lower() in ("$today", "today"):
        return date.today()
    try:
        return datetime.fromisoformat(s[:19].replace("T", " ")).date()
    except ValueError:
        return None


def _window(load: Dict[str, Any], row: Dict[str, Any]) -> Dict[str, Any]:
    typ = str(load.get("type") or "A").upper()
    start = _parse_day(load.get("start")) or _parse_day(row.get("start_time"))
    end = _parse_day(load.get("end")) or _parse_day(row.get("end_time"))
    today = date.today()
    if typ == "A":
        # incremental: the framework runs the open day unless pinned
        start = start if start and start <= today else today - timedelta(days=1)
        end = end if end and end >= start else start
        how = "Incremental (A): runs one day at a time from the last successful window"
    else:
        start = start or today - timedelta(days=7)
        end = end or today - timedelta(days=1)
        how = "History (M): replays every day between start and end"
    days = max(1, (end - start).days + 1)
    return {"type": typ, "start": start.isoformat(), "end": end.isoformat(), "days": days, "how": how,
            "granularity": load.get("granularity") or "daily"}


def _render(tpl: str, day: str, extra: Optional[Dict[str, str]] = None) -> str:
    d = day.replace("-", "")
    vals = {"yyyymmdd": d, "YYYYMMDD": d, "yyyy": d[:4], "mm": d[4:6], "dd": d[6:], "target_yyyymmdd": d}
    vals.update(extra or {})
    return re.sub(r"\{(\w+)\}", lambda m: vals.get(m.group(1), m.group(0)), tpl or "")


def _emails(v: Any) -> List[str]:
    return [e.strip() for e in re.split(r"[,;]", str(v or "")) if e.strip()]


def _fmt_bytes(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def _size_to_bytes(s: Any) -> Optional[int]:
    m = re.match(r"\s*([\d.]+)\s*(B|KB|MB|GB|TB)?\s*$", str(s or ""), re.I)
    if not m:
        return None
    mult = {"B": 1, "KB": 1024, "MB": 1024 ** 2, "GB": 1024 ** 3, "TB": 1024 ** 4}[(m.group(2) or "B").upper()]
    return int(float(m.group(1)) * mult)


# ===================================================================== checks

def _lint_checks(cfg: Dict[str, Any], row: Dict[str, Any], fw: str) -> List[Dict[str, Any]]:
    res = config_lint.lint(cfg, row, framework=fw)
    checks = []
    for i in res["issues"]:
        if i["severity"] == "info":
            continue
        checks.append({"id": f"lint:{i['path']}", "group": _group(i["path"]), "path": i["path"],
                       "title": i["message"], "status": FAIL if i["severity"] == "error" else WARN,
                       "reason": ("This blocks saving and INSERT scripts until it is fixed."
                                  if i["severity"] == "error" else
                                  "Allowed, but worth a look before the job runs.")})
    if not any(c["status"] == FAIL for c in checks):
        checks.insert(0, {"id": "lint:ok", "group": "Config", "title": "Config passes every rule in the field registry",
                          "status": PASS, "reason": f"{res['counts']['warning']} warning(s), "
                                                    f"{res['size']:,} characters of CONFIG_JSON."})
    return checks


def _table_check(cid: str, group: str, label: str, schema: str, table: str, md, conn) -> Dict[str, Any]:
    if not (schema and table):
        return {"id": cid, "group": group, "title": f"{label} table is not set", "status": FAIL,
                "reason": "Fill the schema and table first."}
    try:
        cols = md.get_columns(schema, table, connection=conn)
    except Exception as exc:                                    # noqa: BLE001
        return {"id": cid, "group": group, "title": f"Could not look up {schema}.{table}", "status": WARN,
                "reason": f"The metadata query failed: {str(exc)[:200]}"}
    if not cols:
        return {"id": cid, "group": group, "title": f"{label} table {schema}.{table} was not found",
                "status": FAIL, "reason": f"No columns visible in ALL_TAB_COLUMNS on {conn or 'the default connection'}. "
                                          "Check the name, or that the table is created before the first run.",
                "_cols": []}
    return {"id": cid, "group": group, "title": f"{label} table {schema}.{table} exists", "status": PASS,
            "reason": f"{len(cols)} columns found.", "_cols": [c["column_name"].upper() for c in cols]}


def _live_checks_eh(cfg, md, conn) -> List[Dict[str, Any]]:
    out = []
    src = _table_check("db:source", "Database", "Source", get_path(cfg, "source.schema"),
                       get_path(cfg, "source.table"), md, conn)
    tgt = _table_check("db:target", "Database", "Target", get_path(cfg, "target.schema"),
                       get_path(cfg, "target.table"), md, conn)
    err = _table_check("db:error", "Database", "Error", get_path(cfg, "error.schema"),
                       get_path(cfg, "error.table"), md, conn)
    out += [src, tgt, err]
    pk = str(get_path(cfg, "target.partition_key") or "").upper()
    if pk and tgt.get("_cols"):
        ok = pk in tgt["_cols"]
        out.append({"id": "db:partition_key", "group": "Database", "status": PASS if ok else FAIL,
                    "title": f"Partition key {pk} {'is' if ok else 'is not'} a target column",
                    "reason": "The load partitions the target on this column." if ok else
                              f"Target columns: {', '.join(tgt['_cols'][:12])}…"})
    if src.get("_cols") and tgt.get("_cols"):
        missing = [c for c in tgt["_cols"] if c not in src["_cols"] and c not in ("CREATE_DTTM", "LAST_UPD_DTTM",
                                                                                  "DQ_STATUS", "ERROR_CODE", "ERROR_MSG")]
        out.append({"id": "db:mapping", "group": "Database", "status": WARN if missing else PASS,
                    "title": "Every target column has a source column" if not missing else
                             f"{len(missing)} target column(s) have no same-named source column",
                    "reason": ", ".join(missing[:10]) if missing else "Column names line up one to one."})
    dq = cfg.get("dq_sql")
    if dq and src.get("_cols"):
        from .dq_sql_structural import parse_dq_sql
        p = parse_dq_sql(dq, check_roundtrip=False)
        used = set()
        for r in p["rules"]:
            for k in ("column", "column_b"):
                if r.get(k):
                    used.add(str(r[k]).upper())
            for c in r.get("columns") or []:
                used.add(str(c).upper())
        wc = p["structure"].get("window_column")
        if wc:
            used.add(wc.upper())
        bad = sorted(c for c in used if c not in src["_cols"])
        out.append({"id": "db:dq_columns", "group": "DQ SQL", "status": FAIL if bad else PASS,
                    "title": f"All {len(used)} columns used by DQ checks exist in the source" if not bad else
                             f"DQ checks use {len(bad)} column(s) the source doesn't have",
                    "reason": ", ".join(bad) if bad else "The DQ SQL will compile against the source table."})
    return out


def _live_checks_s3(cfg, block, md, conn) -> List[Dict[str, Any]]:
    b = cfg.get(block) or {}
    out = []
    if block == "table_to_s3_config":
        t = str(get_path(b, "source.table") or "")
        sch, _, tab = t.partition(".")
        src = _table_check("db:source", "Database", "Source", sch, tab, md, conn)
        out.append(src)
        if src.get("_cols"):
            idents = set()
            for c in get_path(b, "source.select_list") or []:
                for tok in re.findall(r"\b[A-Za-z_][\w$#]*\b", str((c or {}).get("expr") or "")):
                    if tok.upper() == tok and not re.match(r"^(TO_CHAR|TO_DATE|NVL|TRIM|CASE|WHEN|THEN|ELSE|END|"
                                                           r"NULL|AND|OR|CAST|AS|SUBSTR|DECODE|COALESCE|REPLACE|"
                                                           r"VARCHAR2|NUMBER|DATE|YYYY|MM|DD|HH24|MI|SS)$", tok):
                        idents.add(tok)
            wm = str(get_path(b, "source.watermark_column") or "").upper()
            if wm:
                idents.add(wm)
            bad = sorted(i for i in idents if i not in src["_cols"])
            out.append({"id": "db:select_list", "group": "Database", "status": FAIL if bad else PASS,
                        "title": "Every exported column exists" if not bad else
                                 f"{len(bad)} exported column(s) are not in {t}",
                        "reason": ", ".join(bad) if bad else f"{len(idents)} column references resolved."})
    return out


# ===================================================================== simulated runs

def _step(sid, title, detail, status=PASS, ms=0, outputs=None, reason=None):
    return {"id": sid, "title": title, "detail": detail, "status": status, "duration_ms": ms,
            "outputs": outputs or {}, "reason": reason}


def _simulate_eh(cfg, row, win, key) -> Dict[str, Any]:
    from .dq_sql_structural import parse_dq_sql
    rnd = _seed(key, win["start"])
    src = f"{get_path(cfg, 'source.schema')}.{get_path(cfg, 'source.table')}"
    tgt = f"{get_path(cfg, 'target.schema')}.{get_path(cfg, 'target.table')}"
    err = f"{get_path(cfg, 'error.schema')}.{get_path(cfg, 'error.table')}"
    pk = get_path(cfg, "target.partition_key") or "SNAPSHOT_DT"
    rows = (40_000 + rnd % 260_000) * win["days"]
    parse = parse_dq_sql(cfg.get("dq_sql") or "", check_roundtrip=False) if cfg.get("dq_sql") else None
    rules = (parse or {}).get("rules") or []
    failures = []
    for i, r in enumerate(rules):
        n = (_seed(key, r.get("error_code"), i) % 900) if (_seed(key, i) % 4 == 0) else 0
        if n:
            failures.append({"error_code": r.get("error_code") or f"CHECK_{i + 1}",
                             "error_msg": r.get("error_msg") or "", "rows": n})
    bad_rows = sum(f["rows"] for f in failures)
    pct = round(bad_rows * 100.0 / rows, 3) if rows else 0
    abort = cfg.get("abort_on_error") or {}
    thr = float(abort.get("threshold") or 0)
    aborts = bool(abort.get("enabled")) and str(abort.get("mode") or "PERCENT").upper() == "PERCENT" and pct > thr > 0
    log_dir = get_path(cfg, "logging.log_dir") or "(log_dir not set)"
    steps = [
        _step("window", "Resolve the load window", win["how"], ms=40,
              outputs={"start": win["start"], "end": win["end"], "days": win["days"]}),
        _step("lock", "Take the job lock", f"Creates a lock file in {get_path(cfg, 'lock.lock_dir') or log_dir} so two "
              "runs of this job can't overlap.", ms=15),
        _step("read", f"Read {src}", f"Filters {pk} between :window_start and :window_end.", ms=1800 + rnd % 4000,
              outputs={"rows_read": rows}),
        _step("dq", f"Run {len(rules)} DQ check(s)",
              "Each row gets ERROR_CODE / ERROR_MSG; rows with any code are rejected." if rules else
              "No DQ SQL - every row is loaded as is.", status=WARN if failures else (PASS if rules else WARN),
              ms=2500 + rnd % 3000, outputs={"checks": len(rules), "rows_failed": bad_rows, "fail_pct": pct,
                                             "by_code": failures},
              reason=(f"{bad_rows:,} of {rows:,} rows ({pct}%) fail at least one check in this simulation."
                      if failures else None)),
        _step("errors", f"Write rejects to {err}", "Failed rows with their codes and messages.",
              ms=300 + bad_rows // 5, outputs={"rows_written": bad_rows}),
        _step("abort", "Check the abort threshold",
              f"Aborts when more than {thr:g}% of rows fail." if abort.get("enabled") else "Abort on error is off.",
              status=FAIL if aborts else PASS, ms=5,
              reason=(f"{pct}% failed, above the {thr:g}% threshold: the run stops and the target is not loaded."
                      if aborts else None)),
    ]
    if not aborts:
        steps.append(_step("load", f"Load {tgt}",
                           f"{(get_path(cfg, 'sp_load.mode') or 'BULK')} load into partition "
                           f"{_render(get_path(cfg, 'target.partition_name_template') or 'P_{YYYYMMDD}', win['end'])}.",
                           ms=3000 + rnd % 5000, outputs={"rows_loaded": rows - bad_rows}))
        if str(get_path(cfg, "analyze.enabled") or "").upper() in ("Y", "TRUE"):
            steps.append(_step("analyze", "Gather table statistics",
                               f"DBMS_STATS on {tgt} ({get_path(cfg, 'analyze.estimate_percent') or 'auto'} sample).",
                               ms=900))
    to = _emails(get_path(cfg, "email.to"))
    if failures and (cfg.get("dq_alert") or {}).get("enabled"):
        steps.append(_step("alert", "Send the DQ alert email",
                           f"To {len(to)} recipient(s) from {get_path(cfg, 'email.from') or '(no sender)'}.",
                           status=PASS if to else FAIL, ms=200,
                           outputs={"subject": f"{get_path(cfg, 'dq_alert.subject_prefix') or 'EH Alert'} - "
                                               f"{get_path(cfg, 'target.table')} - {len(failures)} code(s)",
                                    "to": to[:5], "more": max(0, len(to) - 5)},
                           reason=None if to else "email.to is empty, so nobody hears about failures."))
    steps.append(_step("finish", "Release the lock and write the run log",
                       f"{log_dir}/{row.get('workflow_nm', 'wf')}__{row.get('job_nm', 'job')}__<run_id>.log", ms=10))
    preview = {
        "error_rows": [{"ERROR_CODE": f["error_code"], "ERROR_MSG": f["error_msg"], "ROWS": f["rows"]}
                       for f in failures][:10],
        "summary": {"rows_read": rows, "rows_failed": bad_rows, "rows_loaded": 0 if aborts else rows - bad_rows,
                    "outcome": "aborted" if aborts else ("loaded with rejects" if failures else "loaded clean")},
    }
    return {"steps": steps, "preview": preview}


def _simulate_t2s3(cfg, row, win, key) -> Dict[str, Any]:
    b = cfg.get("table_to_s3_config") or {}
    rnd = _seed(key, win["start"])
    day = win["end"]
    rows = (20_000 + rnd % 900_000) * win["days"]
    cols = len(get_path(b, "source.select_list") or []) or 10
    raw = rows * cols * 14
    name = _render(get_path(b, "file.name_template") or "extract_{yyyymmdd}.txt", day)
    out_dir = (get_path(b, "file.output_dir") or "").rstrip("/")
    split_b = _size_to_bytes(get_path(b, "file.split.size")) if get_path(b, "file.split.enabled") else None
    parts = max(1, -(-raw // split_b)) if split_b else 1
    gz = bool(get_path(b, "compression.enabled"))
    enc = bool(get_path(b, "encryption.enabled"))
    comp = raw * 0.18 if gz else raw
    sel = ", ".join(f"{c.get('expr')} AS {c.get('alias')}" for c in (get_path(b, "source.select_list") or [])[:4])
    sql = (f"SELECT {sel}{', …' if cols > 4 else ''} FROM {get_path(b, 'source.table')} "
           f"WHERE {get_path(b, 'source.watermark_column') or 'SNAPSHOT_DT'} >= :window_start "
           f"AND {get_path(b, 'source.watermark_column') or 'SNAPSHOT_DT'} < :window_end"
           + (f" AND ({get_path(b, 'source.extra_where')})" if get_path(b, "source.extra_where") else ""))
    files = [name if parts == 1 else f"{name.rsplit('.', 1)[0]}_part{i + 1:03d}.{name.rsplit('.', 1)[-1]}"
             for i in range(min(parts, 4))]
    steps = [
        _step("window", "Resolve the export window", win["how"], ms=40,
              outputs={"start": win["start"], "end": win["end"], "days": win["days"]}),
        _step("extract", "Run the extract query", sql, ms=4000 + rnd % 9000, outputs={"rows": rows, "columns": cols}),
        _step("write", "Write the delimited file",
              f"{out_dir}/{name} · delimiter '{get_path(b, 'file.format.delimiter') or ','}'"
              f"{' · header row' if get_path(b, 'file.format.header') else ''}", ms=2500,
              outputs={"size": _fmt_bytes(raw), "parts": parts, "files": files}),
    ]
    if gz:
        steps.append(_step("compress", "Compress with gzip", f"{_fmt_bytes(raw)} → about {_fmt_bytes(comp)}.", ms=1800,
                           outputs={"files": [f + ".gz" for f in files]}))
    if enc:
        rc = get_path(b, "encryption.recipient")
        steps.append(_step("encrypt", "Encrypt with GPG", f"Keyring {get_path(b, 'encryption.gpg_home') or '(not set)'}",
                           status=PASS if rc else FAIL, ms=1200,
                           outputs={"files": [f + (".gz" if gz else "") + ".gpg" for f in files]},
                           reason=None if rc else "No recipient fingerprint - gpg would fail."))
    if get_path(b, "done_file.enabled"):
        steps.append(_step("done", "Write the done marker",
                           f"{(get_path(b, 'done_file.output_dir') or out_dir).rstrip('/')}/"
                           f"{_render(get_path(b, 'done_file.name_template') or name + '.done', day)}", ms=10))
    for i, d in enumerate(get_path(b, "target.destinations") or []):
        variant = str(d.get("upload_variant") or ("COMPRESSED_ENCRYPTED" if enc else "COMPRESSED" if gz else "RAW"))
        ext = {"COMPRESSED": ".gz", "COMPRESSED_ENCRYPTED": ".gz.gpg", "ENCRYPTED": ".gpg"}.get(variant, "")
        keys = [f"{str(d.get('s3_path') or '').rstrip('/')}/{_render(d.get('key_template') or '{filename}', day, {'filename': f + ext})}"
                for f in files[:2]]
        ok = str(d.get("s3_path") or "").startswith("s3://")
        steps.append(_step(f"upload{i}", f"Upload to {d.get('name') or f'destination {i + 1}'}",
                           f"Profile {d.get('aws_profile') or '(none)'} · {variant.lower().replace('_', ' + ')} · "
                           f"if the object exists: {d.get('exists_behavior') or 'skip'}",
                           status=PASS if ok else FAIL, ms=2000 + _seed(key, i) % 3000, outputs={"keys": keys},
                           reason=None if ok else "s3_path must start with s3://"))
    if not get_path(b, "target.destinations"):
        steps.append(_step("upload", "Upload", "No destinations configured.", status=FAIL,
                           reason="The file would be written locally and never delivered."))
    steps += _purge_steps(cfg)
    return {"steps": steps, "preview": {"summary": {"rows": rows, "size": _fmt_bytes(raw), "parts": parts,
                                                    "outcome": "delivered"}, "sql": sql}}


def _simulate_s2s(cfg, row, win, key) -> Dict[str, Any]:
    b = cfg.get("s3_to_s3_config") or {}
    src = get_path(b, "source_s3.s3_path") or ""
    globs = get_path(b, "source_s3.include_globs") or ["*"]
    n = win["days"] * max(1, len(globs))
    steps = [
        _step("window", "Resolve the copy window", win["how"], ms=40,
              outputs={"start": win["start"], "end": win["end"], "days": win["days"]}),
        _step("list", "List source objects", f"{src} matching {', '.join(globs)}", ms=900,
              status=PASS if src.startswith("s3://") else FAIL, outputs={"objects": n},
              reason=None if src.startswith("s3://") else "source_s3.s3_path must start with s3://"),
        _step("route", "Route files by name", f"{len(get_path(b, 'file_routing.rules') or [])} routing rule(s); "
              f"unmatched files: {get_path(b, 'file_routing.unmatched_files') or 'SKIP'}", ms=50),
    ]
    if get_path(b, "encryption.enabled"):
        steps.append(_step("encrypt", "Encrypt with GPG", f"Keyring {get_path(b, 'encryption.gpg_home')}", ms=900))
    for i, d in enumerate(get_path(b, "target.destinations") or []):
        steps.append(_step(f"copy{i}", f"Copy to {d.get('name') or f'destination {i + 1}'}",
                           f"{d.get('s3_path')}/{_render(d.get('key_template') or '{filename}', win['end'], {'filename': '<file>'})}",
                           ms=1500, outputs={"objects": n}))
    steps += _purge_steps(cfg)
    return {"steps": steps, "preview": {"summary": {"objects": n, "outcome": "copied"}}}


def _purge_steps(cfg) -> List[Dict[str, Any]]:
    p = cfg.get("purge") or {}
    if not p.get("enabled"):
        return []
    rules = p.get("rules") or []
    return [_step("purge", "Purge old local files",
                  f"{len(rules)} folder(s), {p.get('when') or 'on_success'}: " +
                  "; ".join(f"{r.get('path')} ({', '.join(r.get('include_globs') or [])}) older than "
                            f"{r.get('older_than_days')}d" for r in rules[:3]) + ("…" if len(rules) > 3 else ""),
                  ms=120)]


# ===================================================================== entry point

def run(cfg: Dict[str, Any], row: Optional[Dict[str, Any]] = None, framework: Optional[str] = None,
        mode: str = "mock", connection: Optional[str] = None) -> Dict[str, Any]:
    row = row or {}
    fw = framework or config_lint.framework_of(cfg, row.get("mapping_nm", ""), row.get("job_nm", ""))
    key = f"{row.get('workflow_nm')}|{row.get('mapping_nm')}|{row.get('job_nm')}"
    checks = _lint_checks(cfg, row, fw)
    block = None
    if fw == "s3":
        block = "s3_to_s3_config" if str(cfg.get("mode") or "").upper() == "S3_TO_S3" else "table_to_s3_config"
    if mode == "live":
        from . import oracle_metadata as md
        checks += _live_checks_eh(cfg, md, connection) if fw == "eh" else _live_checks_s3(cfg, block, md, connection)
    else:
        checks.append({"id": "db:skipped", "group": "Database", "status": SKIP,
                       "title": "Database checks were not run",
                       "reason": "This was a mock run. Choose “Run live checks” to verify tables and columns "
                                 "against the connection (read-only)."})
    for c in checks:
        c.pop("_cols", None)

    load = (cfg.get(block) or {}).get("load", {}) if block else cfg.get("load") or {}
    win = _window(load, row)
    sim = (_simulate_eh if fw == "eh" else _simulate_s2s if block == "s3_to_s3_config" else _simulate_t2s3)(
        cfg, row, win, key)

    fails = [c for c in checks if c["status"] == FAIL]
    warns = [c for c in checks if c["status"] == WARN]
    step_fail = [s for s in sim["steps"] if s["status"] == FAIL]
    total = len([c for c in checks if c["status"] != SKIP]) or 1
    score = round(100 * (total - len(fails) - 0.5 * len(warns)) / total)
    verdict = "blocked" if fails else ("at_risk" if step_fail or warns else "ready")
    headline = {
        "blocked": f"Blocked: {len(fails)} problem(s) must be fixed before this can be inserted",
        "at_risk": ("The run would stop at “" + step_fail[0]["title"] + "”") if step_fail else
                   f"Ready, with {len(warns)} warning(s) to review",
        "ready": "Ready to insert - every check passed",
    }[verdict]
    return {"framework": fw, "mode": block or "EH", "run_mode": mode, "verdict": verdict, "headline": headline,
            "score": max(0, score), "insertable": not fails, "window": win, "checks": checks,
            "steps": sim["steps"], "preview": sim["preview"],
            "counts": {s: sum(1 for c in checks if c["status"] == s) for s in (PASS, WARN, FAIL, SKIP)},
            "simulated_ms": sum(s["duration_ms"] for s in sim["steps"]),
            "generated_at": datetime.now().isoformat(timespec="seconds")}
