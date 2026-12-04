"""Which workbook tables the connection can actually read, and through what.

  1. ALL_TABLES / ALL_VIEWS on the connection (direct).
  2. For the rest, ALL_DB_LINKS: probe `SELECT 1 FROM schema.table@link WHERE 1 = 0` (read-only, returns no rows).
  3. A saved choice (per connection + schema, with a per-table override) wins over a guess; saved choices are checked the same way.

Names are validated against the Oracle identifier rule before they are put in any statement.
"""
from __future__ import annotations

import re
from typing import Any, Callable, Dict, Iterable, List, Optional

_ID = re.compile(r"^[A-Z][A-Z0-9_$#]*$")
_LINK = re.compile(r"^[A-Z][A-Z0-9_$#.]*$")


_PLACEHOLDER = {"NA", "N/A", "NONE", "NULL", "TBD", "TBC"}


def _ok(s: str) -> bool:
    return bool(_ID.match(s or "")) and s not in _PLACEHOLDER


class ProbeAborted(Exception):
    """The statement was cancelled (ORA-01013): stop probing."""


SAFE_MSG = {"missing_table": "not found on this connection, or this account has no access to it",
            "missing_link": "that database link was not found",
            "link_failed": "the database link could not connect to the remote database",
            "not_permitted": "this account is not allowed to read it",
            "timeout": "the check timed out",
            "network": "the database could not be reached",
            "cancelled": "cancelled",
            "no_links": "no database link is visible to this connection to try",
            "other": "the database refused the check"}

# what the person can do next for each reason (the screen turns these into buttons)
NEXT = {"missing_table": ["type_link", "schema", "remove"], "missing_link": ["type_link", "retry", "remove"], "link_failed": ["type_link", "retry", "remove"],
        "not_permitted": ["type_link", "remove"], "timeout": ["retry", "remove"], "network": ["retry", "remove"], "no_links": ["type_link", "schema", "remove"],
        "other": ["retry", "type_link", "remove"], "cancelled": ["retry"]}
# when several links failed in different ways, the most useful reason to show
_PRIORITY = ["not_permitted", "link_failed", "missing_link", "timeout", "network", "other", "no_links", "missing_table"]

_CODE = re.compile(r"\b(ORA-\d{4,5}|DPY-\d{4}|DPI-\d{4})\b")
_LINK_NAME = re.compile(r"^[A-Z][A-Z0-9_$#]{0,127}(\.[A-Z][A-Z0-9_$#]{0,127}){0,3}$")


def error_code(exc: Any) -> str:
    """Only the error's code (ORA-12154 and the like): safe to show, never its text, which can carry host names."""
    m = _CODE.search(str(exc).upper())
    return m.group(1) if m else ""


def normalize_link(value: Any) -> str:
    """What a person typed -> a link name: upper case, spaces and a leading @ removed. Returns '' when it is not an Oracle link name."""
    v = str(value or "").strip().lstrip("@").strip().upper()          # spaces INSIDE a name are not allowed
    return v if _LINK_NAME.match(v) else ""


def classify_error(exc: Any) -> str:
    """Oracle/driver error -> a short reason. Only this reason is ever shown, never the database's own text."""
    m = str(exc).upper()
    if "ORA-01013" in m:
        return "cancelled"
    if "ORA-02063" in m or ("ORA-12541" in m and "@" in m):
        return "link_failed"
    if any(c in m for c in ("ORA-01031", "ORA-01017", "ORA-28000", "ORA-01045")):
        return "not_permitted"
    if any(c in m for c in ("ORA-00942", "ORA-04043", "ORA-00980")):
        return "missing_table"
    if any(c in m for c in ("ORA-02019", "ORA-02024", "ORA-02085", "ORA-12154", "ORA-02068")):
        return "missing_link"
    if any(c in m for c in ("DPI-1067", "DPY-4024", "ORA-03156", "ORA-12170", "TIMED OUT", "TIMEOUT")):
        return "timeout"
    if any(c in m for c in ("ORA-03113", "ORA-03114", "ORA-12541", "ORA-12537", "ORA-12514", "DPY-4011", "DPY-6005", "CONNECTION")):
        return "network"
    return "other"


def link_visible(link: str, listed: Iterable[str]) -> bool:
    """A link is usable only if the connection lists it (ALL_DB_LINKS), exactly or by its name before the domain."""
    lk = (link or "").upper()
    if not _LINK.match(lk):
        return False
    return any(x.upper() == lk or x.upper().startswith(lk + ".") for x in listed)


def _call(probe, s: str, name: str, link: str):
    r = probe(s, name, link)
    if isinstance(r, tuple):
        return bool(r[0]), (r[1] if len(r) > 1 else "other"), (r[2] if len(r) > 2 else "")
    return bool(r), ("ok" if r else "missing_table"), ""


def resolve(tables: List[Dict[str, Any]], *, direct: Iterable[str], links: List[str], probe: Callable[..., Any],
            access: Optional[Dict[str, str]] = None, schema_default: Optional[Dict[str, str]] = None,
            tick: Optional[Callable[[int, int], None]] = None, allowed_schemas: Optional[Iterable[str]] = None,
            sensitive: Optional[Callable[[str, str], bool]] = None, max_tables: int = 60,
            forced: Optional[Iterable[str]] = None, removed: Optional[Iterable[str]] = None) -> List[Dict[str, Any]]:
    """Returns one record per table: {name, status: direct|link|unresolved|skipped|removed|invalid|blocked|error, via, tried, attempts, reason?, reason_code?, code?, next?}.
    `access` maps SCHEMA.TABLE (override) and SCHEMA (default) to a link name; '' means direct; 'SKIP' skips.
    `probe(schema, table, link)` returns bool or (bool, reason[, code]).
    A per-table link the person TYPED may be one the connection does not list: it is still only tried with the read-only probe, after the name
    passes the Oracle identifier rule. A schema-level default must be a listed link. `forced` = tables where the person chose 'use anyway' after a failed
    check: the link is used but the table stays marked unverified. `removed` = tables the person took out of the test.
    `allowed_schemas` (the connection's exposed schemas) and `sensitive` (the app's own tables) turn a table into 'blocked'."""
    have = {d.upper() for d in direct}
    access, schema_default = access or {}, schema_default or {}
    force = {f.upper() for f in (forced or [])}
    gone = {r.upper() for r in (removed or [])}
    allow = {a.upper() for a in allowed_schemas} if allowed_schemas else None
    out, n = [], min(len(tables), max_tables)
    for i, t in enumerate(tables[:max_tables]):
        if tick:
            tick(i, n)
        s, name = t.get("schema", ""), t.get("table", "")
        fq = f"{s}.{name}"
        rec: Dict[str, Any] = {"name": fq, "schema": s, "table": name, "status": "unresolved", "via": None, "tried": [], "attempts": []}
        if fq.upper() in gone:
            rec["status"] = "removed"
            out.append(rec)
            continue
        if not (_ok(s) and _ok(name)):
            rec["status"] = "invalid"
            out.append(rec)
            continue
        if (allow is not None and s not in allow) or (sensitive and sensitive(s, name)):
            rec.update(status="blocked", reason="this schema or table is not available through this connection", reason_code="blocked", next=["remove"])
            out.append(rec)
            continue
        own = access.get(fq)
        choice = own if own is not None else access.get(s, schema_default.get(s))
        if choice == "SKIP":
            rec["status"] = "skipped"
        elif fq in have and choice in (None, ""):
            rec["status"] = "direct"
        else:
            typed = bool(own) and own != "SKIP"
            cands = [choice.upper()] if choice else list(links)
            fails: List[str] = []
            for lk in cands:
                listed = link_visible(lk, links)
                rec["tried"].append(lk)
                if not listed and not (typed and _LINK_NAME.match(lk)):
                    rec["attempts"].append({"link": lk, "ok": False, "why": "missing_link", "code": ""})
                    fails.append("missing_link")
                    continue
                ok, why, code = _call(probe, s, name, lk)
                rec["attempts"].append({"link": lk, "ok": ok, "why": "ok" if ok else why, "code": code})
                if ok:
                    rec.update(status="link", via=lk, proposed=not choice, typed=typed and not listed)
                    for k in ("reason", "reason_code", "code", "next"):
                        rec.pop(k, None)
                    fails = []
                    break
                if why == "cancelled":
                    raise ProbeAborted()
                fails.append(why)
            if rec["status"] != "link":
                if not cands:
                    fails = ["no_links"]
                why = next((p for p in _PRIORITY if p in fails), "missing_table")
                got = next((a["code"] for a in rec["attempts"] if a["why"] == why and a.get("code")), "")
                if got:
                    rec["code"] = got
                else:
                    rec.pop("code", None)
                forced_here = fq.upper() in force and bool(choice) and bool(_LINK_NAME.match(choice.upper()))
                if forced_here:
                    rec.update(status="link", via=choice.upper(), forced=True, typed=True, reason=f"used anyway: {SAFE_MSG[why]}", reason_code=why, next=["type_link", "remove"])
                else:
                    rec.update(status="unresolved" if why in ("missing_table", "no_links") else "error", reason=SAFE_MSG[why], reason_code=why, next=NEXT.get(why, ["retry", "remove"]))
        out.append(rec)
    if tick:
        tick(n, n)
    return out


def headline(res: List[Dict[str, Any]]) -> Dict[str, Any]:
    out_of_test = [r for r in res if r["status"] in ("skipped", "removed")]
    live = [r for r in res if r["status"] not in ("skipped", "removed")]
    ok = [r for r in live if r["status"] in ("direct", "link")]
    errs = [r for r in live if r["status"] == "error"]
    need = len(live) - len(ok) - len(errs)
    text = f"{len(ok)} of {len(live)} tables reachable."
    if need:
        text += f" {need} need a schema or database link."
    if errs:
        text += f" {len(errs)} could not be checked (try again)."
    n_removed = sum(1 for r in res if r["status"] == "removed")
    if n_removed:
        text += f" {n_removed} removed from the test."
    return {"total": len(live), "reachable": len(ok), "need_link": need, "errors": len(errs), "skipped": len(res) - len(live), "removed": n_removed, "text": text,
            "blocked": need > 0 or bool(errs)}


def oracle_probe(cur) -> Callable[[str, str, str], Any]:
    """Probe through a link with a statement that returns no rows. Identifiers are validated by the caller; they are quoted here too."""
    def probe(schema: str, table: str, link: str):
        try:
            cur.execute(f'SELECT 1 FROM "{schema}"."{table}"@{link} WHERE 1 = 0')
            return True, "ok", ""
        except Exception as exc:                                       # noqa: BLE001
            return False, classify_error(exc), error_code(exc)
    return probe
