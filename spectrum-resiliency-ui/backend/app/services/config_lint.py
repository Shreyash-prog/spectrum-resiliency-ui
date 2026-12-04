"""
Config linter - checks a CONFIG_JSON (plus its row columns) against the
field registry and the frameworks' runtime quirks.

Severity:
  error    the framework will fail or misbehave -> bulk writes refuse it
  warning  probably wrong / will break on some Oracle versions
  info     worth knowing (size, conventions, unused keys)
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from . import field_registry
from .config_normalize import normalize_config

EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+'\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")
IDENT_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_$#]*$")
_CTRL_IN_STRING = re.compile(r'"(?:[^"\\]|\\.)*[\x00-\x1f](?:[^"\\]|\\.)*"')


def framework_of(cfg: Dict[str, Any], mapping_nm: str = "", job_nm: str = "") -> str:
    if isinstance(cfg, dict) and cfg.get("mode"):
        return "s3"
    if isinstance(cfg, dict) and ("dq_sql" in cfg or "DQ_SQL" in cfg or "source" in cfg):
        return "eh"
    return "s3" if "_s3" in f"{mapping_nm} {job_nm}".lower() else "eh"


def get_path(cfg: Any, path: str):
    cur = cfg
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


def _resolve(cfg: Dict[str, Any], path: str, block: Optional[str]):
    v = get_path(cfg, path)
    if v is None and block:
        v = get_path(cfg, f"{block}.{path}")
    return v


def visible(cfg: Dict[str, Any], expr: Optional[str], block: Optional[str]) -> bool:
    """Tiny evaluator for registry `visible_when`: "a.b == 'X'", "a.b != 'X'", "a.b"."""
    if not expr:
        return True
    m = re.match(r"^\s*([\w.]+)\s*(==|!=)\s*'([^']*)'\s*$", expr)
    if m:
        v = _resolve(cfg, m.group(1), block)
        sv = str(v).lower() if isinstance(v, bool) else ("" if v is None else str(v))
        return (sv == m.group(3)) if m.group(2) == "==" else (sv != m.group(3))
    v = _resolve(cfg, expr.strip(), block)
    return v not in (None, "", False, "N", "n", 0)


def mode_block(fw_reg: Dict[str, Any], cfg: Dict[str, Any]) -> Optional[str]:
    blocks = fw_reg.get("mode_blocks") or {}
    return blocks.get(str(cfg.get("mode") or "").upper())


def field_applies(field: Dict[str, Any], fw_reg: Dict[str, Any], cfg: Dict[str, Any]) -> bool:
    """For mode-based frameworks only fields of the active mode block apply."""
    blocks = fw_reg.get("mode_blocks") or {}
    if not blocks:
        return True
    active = mode_block(fw_reg, cfg)
    for b in blocks.values():
        if field["path"].startswith(b + "."):
            return b == active
    return True


def _typecheck(field: Dict[str, Any], v: Any) -> Optional[str]:
    t = field.get("type")
    if v is None:
        return None
    if t == "boolean" and not isinstance(v, bool):
        if field.get("bool_style") == "json" or field["path"].startswith("abort_on_error"):
            return (f"must be a JSON boolean (true/false), found {v!r}. The framework compares the "
                    f"text with 'true', so {v!r} is read as {'enabled' if str(v).lower() in 'true' else 'disabled'}.")
        if str(v).strip().lower() not in ("y", "n", "yes", "no", "true", "false", "1", "0"):
            return f"expected true/false, found {v!r}"
    if t in ("integer",) and not (isinstance(v, int) and not isinstance(v, bool)):
        if not re.match(r"^-?\d+$", str(v)):
            return f"expected a whole number, found {v!r}"
    if t == "number" and not isinstance(v, (int, float)):
        try:
            float(v)
        except (TypeError, ValueError):
            return f"expected a number, found {v!r}"
    if t == "date" and v and not re.match(r"^\d{4}-\d{2}-\d{2}$", str(v)):
        return f"expected YYYY-MM-DD, found {v!r}"
    if t in ("string_list", "int_list", "object_list") and not isinstance(v, list):
        return f"expected a list, found {type(v).__name__}"
    if t == "enum" and field.get("enum"):
        allowed = [e["value"] if isinstance(e, dict) else e for e in field["enum"]]
        if v not in allowed and str(v) not in [str(a) for a in allowed]:
            return f"{v!r} is not one of {allowed}"
    if t in ("email", "email_csv") and isinstance(v, str) and v.strip():
        bad = [e.strip() for e in v.split(",") if e.strip() and not EMAIL_RE.match(e.strip())]
        if bad:
            return f"invalid email address(es): {', '.join(bad[:5])}"
    return None


def _walk_keys(cfg: Any, prefix: str = "") -> List[str]:
    out = []
    if isinstance(cfg, dict):
        for k, v in cfg.items():
            p = f"{prefix}.{k}" if prefix else k
            if isinstance(v, dict) and v:
                out.extend(_walk_keys(v, p))
            else:
                out.append(p)
    return out


def lint(cfg: Dict[str, Any], row: Optional[Dict[str, Any]] = None,
         raw_text: Optional[str] = None, framework: Optional[str] = None) -> Dict[str, Any]:
    row = row or {}
    issues: List[Dict[str, str]] = []

    def add(sev, path, msg):
        issues.append({"severity": sev, "path": path, "message": msg})

    if not isinstance(cfg, dict) or not cfg:
        add("error", "", "CONFIG_JSON is empty or not a JSON object")
        return {"framework": framework or "eh", "issues": issues, "ok": False,
                "counts": {"error": 1, "warning": 0, "info": 0}}

    fw = framework or framework_of(cfg, row.get("mapping_nm", ""), row.get("job_nm", ""))
    # One key per meaning: DQ_SQL / select_columns / *_sql aliases are migrated before checking,
    # so "dq_sql is required" can never fire because the value sits under the other spelling.
    cfg = normalize_config(cfg, fw)
    reg = field_registry.load()["frameworks"].get(fw, {})
    block = mode_block(reg, cfg) if fw == "s3" else None

    # ---- identity columns
    for col in ("workflow_nm", "mapping_nm", "job_nm"):
        v = (row.get(col) or "").strip()
        if row and not v:
            add("error", col, f"{col.upper()} is required")
        elif len(v) > 200:
            add("error", col, f"{col.upper()} is longer than 200 characters")
    if row.get("is_active") not in (None, "Y", "N"):
        add("error", "is_active", "IS_ACTIVE must be Y or N")

    # ---- registry-driven checks
    known = set()
    for f in reg.get("fields", []):
        known.add(f["path"])
        if not field_applies(f, reg, cfg):
            continue
        v = get_path(cfg, f["path"])
        parent = get_path(cfg, f["path"].rsplit(".", 1)[0]) if "." in f["path"] else None
        if f.get("required_with_parent") and v in (None, "") and isinstance(parent, dict) \
                and parent.get("enabled") is not False \
                and f.get("status") != "deprecated":
            add("error", f["path"], f"{f.get('label') or f['path']} is required when "
                                    f"'{f['path'].rsplit('.', 1)[0]}' is configured")
            continue
        empty_ok = f.get("default") == ""               # e.g. null_value, bcc
        missing = v is None or v == [] or v == {} or (v == "" and not empty_ok)
        if f.get("required") and missing and f.get("status") != "deprecated" \
                and visible(cfg, f.get("visible_when"), block):
            add("error", f["path"], f"{f.get('label') or f['path']} is required")
            continue
        if v is None:
            continue
        msg = _typecheck(f, v)
        if msg:
            sev = "error" if f.get("type") in ("boolean", "date", "integer") and f.get("required") \
                or f["path"].startswith("abort_on_error") else "warning"
            add(sev, f["path"], msg)
        if f.get("status") == "deprecated":
            add("info", f["path"], f"'{f['path']}' is not read by the framework (deprecated)"
                + (f" - {f['help']}" if f.get("help") else ""))
        if f.get("type") == "object_list" and isinstance(v, list):
            for i, item in enumerate(v):
                for it in f.get("item_fields") or []:
                    if it.get("required") and (not isinstance(item, dict) or item.get(it["key"]) in (None, "")):
                        add("error", f"{f['path']}[{i}].{it['key']}", f"{it['label']} is required")

    for p in _walk_keys(cfg):
        if p not in known and not any(k.startswith(p + ".") for k in known):
            add("info", p, "key is not in the field registry (run a scan to learn it)")

    # ---- framework specifics
    if fw == "eh":
        _lint_eh(cfg, add)
    else:
        if str(cfg.get("mode") or "").upper() not in ("TABLE_TO_S3", "S3_TO_S3"):
            add("error", "mode", "mode must be TABLE_TO_S3 or S3_TO_S3")
        elif block and not isinstance(cfg.get(block), dict):
            add("error", block, f"{block} block is required for mode {cfg['mode']}")
        _lint_s3(cfg, block, add)

    # ---- serialization
    text = raw_text if raw_text is not None else None
    if text is not None and _CTRL_IN_STRING.search(text):
        add("warning", "", "Contains raw line breaks/tabs inside a string. The framework parses CONFIG_JSON "
                           "strictly and will fail - re-save from the Studio to normalise it.")
    from .repository import config_text
    size = len(text) if text is not None else len(config_text(cfg))
    if size > 4000:
        add("info", "", f"CONFIG_JSON is {size:,} characters - INSERT scripts split it into "
                        f"{(size + 3998) // 3999} CLOB chunks of 3,999.")

    counts = {s: sum(1 for i in issues if i["severity"] == s) for s in ("error", "warning", "info")}
    return {"framework": fw, "issues": issues, "ok": counts["error"] == 0, "counts": counts,
            "size": size}


def _ident(add, path, v):
    if v and isinstance(v, str):
        if not IDENT_RE.match(v):
            add("error", path, f"'{v}' is not a valid Oracle identifier")
        elif len(v) > 30:
            add("info", path, f"'{v}' is {len(v)} characters - fine on Oracle 12.2+, too long for 11g/12.1")


def _lint_eh(cfg, add):
    for p in ("source.schema", "source.table", "target.schema", "target.table", "error.schema",
              "error.table", "target.partition_key"):
        _ident(add, p, get_path(cfg, p))
    if (get_path(cfg, "load.type") or "").upper() == "M":
        for p in ("load.start", "load.end"):
            if not get_path(cfg, p):
                add("error", p, "History (M) loads need load.start and load.end")
    s, e = get_path(cfg, "load.start"), get_path(cfg, "load.end")
    if s and e and str(s) > str(e):
        add("error", "load.end", "Window end is before window start")
    dq = cfg.get("dq_sql") or cfg.get("DQ_SQL")
    if dq:
        from .dq_sql_structural import parse_dq_sql
        p = parse_dq_sql(dq, check_roundtrip=False)
        st = p["structure"]
        if not p["ok"]:
            add("warning", "dq_sql", "No ERROR_CODE CASE checks found in the DQ SQL")
        if ":window_start" not in dq.lower() or ":window_end" not in dq.lower():
            add("warning", "dq_sql", "DQ SQL does not use :window_start / :window_end binds")
        src_t = (get_path(cfg, "source.table") or "").upper()
        if st.get("source_table") and src_t and st["source_table"] != src_t:
            add("warning", "dq_sql", f"DQ SQL reads {st['source_table']} but source.table is {src_t}")
        pk = (get_path(cfg, "target.partition_key") or "").upper()
        if st.get("window_column") and pk and st["window_column"] != pk:
            add("info", "dq_sql", f"DQ SQL windows on {st['window_column']}; partition key is {pk}")
    if get_path(cfg, "dq_alert.top_n") is not None:
        add("info", "dq_alert.top_n", "dq_alert.top_n is ignored - the framework reads dq_alert.send_records.top_n")


def _lint_s3(cfg, block, add):
    if not block:
        return
    b = cfg.get(block) or {}
    if block == "table_to_s3_config":
        t = get_path(b, "source.table") or ""
        if t and not re.match(r"^[A-Za-z][\w$#]*\.[A-Za-z][\w$#]*$", t):
            add("error", f"{block}.source.table", "Use SCHEMA.TABLE")
        sl = get_path(b, "source.select_list") or []
        aliases = [str(c.get("alias", "")).upper() for c in sl if isinstance(c, dict)]
        dup = sorted({a for a in aliases if aliases.count(a) > 1})
        if dup:
            add("error", f"{block}.source.select_list", f"Duplicate aliases: {', '.join(dup)}")
        if (get_path(b, "load.type") or "").upper() == "M" and not get_path(b, "source.extra_where"):
            add("info", f"{block}.source.extra_where", "History exports usually pin a snapshot with extra_where")
        enc = get_path(b, "encryption.enabled")
        for i, d in enumerate(get_path(b, "target.destinations") or []):
            v = str((d or {}).get("upload_variant") or "")
            if "ENCRYPTED" in v and enc is False:
                add("error", f"{block}.target.destinations[{i}].upload_variant",
                    "Destination expects an encrypted file but encryption is disabled")
            if not str((d or {}).get("s3_path") or "").startswith("s3://"):
                add("error", f"{block}.target.destinations[{i}].s3_path", "S3 path must start with s3://")
    rt = b.get("runtime") or {}
    if not rt.get("log_dir"):
        add("error", f"{block}.runtime.log_dir", "runtime.log_dir is required")
