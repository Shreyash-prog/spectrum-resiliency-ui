"""One simple test report for both Verity (Test and validate) and S2TM.

  from_verity(run) / from_s2tm(run)  ->  report   (the same plain structure for both)
  render(report, fmt, palette, theme) -> (bytes, media_type, filename)      fmt: html | pdf | xlsx | pptx | docx

A "test" is one scenario with a status: passed, failed, error (could not run) or sent_back (the SQL checker never let it run).
The page has a headline (counts, pass rate, plain verdict), a few charts that filter the lists when clicked, then passed, failed and
error scenarios as cards (meaning, expected vs actual, result rows, SQL). Everything else sits under "More detail".

The report never runs SQL; it only lays out what a finished run already holds. Nothing is written to disk: the bytes are streamed.
HTML is one file: inline script/style under a nonce-only CSP, no external requests. Office formats go through the shared export code
(daa.render.export_model / export) so they follow the same palettes as the chat exports.
"""
from __future__ import annotations

import html
import re
import secrets
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from daa.render import export, export_model, html_export, html_report, palettes

SEV_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}
STATUSES = ("passed", "failed", "error", "sent_back")
STATUS_WORD = {"passed": "Passed", "failed": "Failed", "error": "Could not run", "sent_back": "Sent back"}
_MAP = {"pass": "passed", "fail": "failed", "error": "error"}
MAX_SQL, MAX_TEXT, MAX_ROWS, MAX_COLS, MAX_CELL = 20_000, 2_000, 5, 12, 160

_ORA = [
    (r"ORA-00942", "The table or view was not found, or the test user may not read it.", "Check the name and the schema chosen for the run, and that read access is granted."),
    (r"ORA-00904", "A column named in the SQL does not exist in that table.", "Check the column name against the table, then run the test again."),
    (r"ORA-01031", "The test user does not have the privilege this SQL needs.", "Ask for read access to the table, or pick a user that has it."),
    (r"ORA-01722|ORA-01858|ORA-01843|ORA-01861|ORA-01830", "A value could not be read as a number or date in the format the SQL expects.", "Check the data type and date format of the columns compared."),
    (r"ORA-0(1013|3114|3113)|timed? ?out|cancel", "The database took too long and the test was stopped.", "Narrow the date window or the table, then run it again."),
    (r"ORA-00933|ORA-00923|ORA-00936|ORA-00907|ORA-00905", "The SQL is not written correctly (a missing or misplaced word).", "Open the SQL below, fix the wording, then run again."),
    (r"ORA-02019|ORA-02024|ORA-12154|ORA-12170|ORA-12541", "The connection or database link could not be reached.", "Check the connection and link name, then run again."),
    (r"ORA-\d{5}", "The database refused the statement.", "Read the error text above and the SQL below, fix the cause, then run again."),
]
_NEXT = [
    ("null", "Find the rows with missing values, fill them at the source or set a default, then run again."),
    ("dup", "Find the repeated keys, remove or merge them at the source, then run again."),
    ("unique", "Find the repeated keys, remove or merge them at the source, then run again."),
    ("referen", "Find the rows that point to a parent that does not exist, add the parent or clean the rows, then run again."),
    ("orphan", "Find the rows that point to a parent that does not exist, add the parent or clean the rows, then run again."),
    ("recon", "Compare the two sides for the listed keys, find where the totals part ways, then run again."),
    ("count", "Compare the row counts for the listed keys, find the missing or extra rows, then run again."),
    ("format", "Look at the evidence values, correct the format at the source, then run again."),
    ("range", "Look at the evidence values, correct them at the source, then run again."),
]


# ------------------------------------------------------------------ small helpers
def _t(v: Any, n: int = MAX_TEXT) -> str:
    s = "" if v is None else str(v)
    s = s.replace("\x00", "")
    return s if len(s) <= n else s[: n - 1] + "…"


def _label(cat: Any) -> str:
    s = _t(cat or "other", 80).replace("_", " ").strip()
    return (s[:1].upper() + s[1:]) if s else "Other"


def _num(v: Any) -> Optional[float]:
    try:
        return float(v) if v is not None and not isinstance(v, bool) else None
    except (TypeError, ValueError):
        return None


def _fmt_n(v: Any) -> str:
    n = _num(v)
    if n is None:
        return _t(v, 40)
    return f"{int(n):,}" if n == int(n) else f"{n:,.2f}"


def _when(ms: Any = None) -> str:
    n = _num(ms)
    try:
        return datetime.fromtimestamp(n / 1000.0).strftime("%Y-%m-%d %H:%M") if n else datetime.now().strftime("%Y-%m-%d %H:%M")
    except (OverflowError, OSError, ValueError):
        return datetime.now().strftime("%Y-%m-%d %H:%M")


def _dur(seconds: Any) -> str:
    n = _num(seconds)
    if n is None or n <= 0:
        return "not recorded"
    n = int(n)
    return f"{n // 60} min {n % 60} s" if n >= 60 else f"{n} s"


def _sample(raw: Any) -> Dict[str, Any]:
    smp = raw if isinstance(raw, dict) else {}
    cols = [_t(c, 60) for c in (smp.get("columns") or [])][:MAX_COLS]
    rows_raw = list(smp.get("rows") or [])[:MAX_ROWS]
    if not cols and rows_raw and isinstance(rows_raw[0], dict):
        cols = [_t(k, 60) for k in list(rows_raw[0])[:MAX_COLS]]
    rows = []
    for r in rows_raw:
        if isinstance(r, dict):
            rows.append([_t(r.get(c) if c in r else r.get(next((k for k in r if str(k) == c), c)), MAX_CELL) for c in cols])
        elif isinstance(r, (list, tuple)):
            rows.append([_t(x, MAX_CELL) for x in list(r)[:len(cols) or MAX_COLS]])
    return {"columns": cols, "rows": rows}


def _error_hint(text: str) -> Tuple[str, str]:
    for pat, meaning, fix in _ORA:
        if re.search(pat, text or "", re.I):
            return meaning, fix
    return "The test did not finish, so there is no result for it.", "Read the message above, fix the cause, then run it again."


def _fail_hint(cat: str) -> str:
    c = (cat or "").lower()
    return next((v for k, v in _NEXT if k in c), "Open the evidence rows below, find where the mismatch starts, fix the data or the rule, then run again.")


# ------------------------------------------------------------------ one scenario
def _scenario(e: Dict[str, Any], note: str = "", covers: Optional[List[str]] = None) -> Dict[str, Any]:
    status = _MAP.get(str(e.get("status")), "error")
    about = e.get("about") if isinstance(e.get("about"), dict) else {}
    cat = e.get("category") or "business_rule"
    sev = str(e.get("severity") or "medium").lower()
    err = _t(e.get("error"), 1200)
    observed = _t(e.get("observed"), 600)
    fail_n = _num(e.get("observed_value"))
    if fail_n is None and status == "failed":
        fail_n = _num(e.get("rows_returned"))
    intent = _t(about.get("checks") or e.get("rationale") or e.get("title") or "", 800)
    s: Dict[str, Any] = {
        "id": _t(e.get("id") or "T", 60), "title": _t(e.get("title") or e.get("id") or "Untitled test", 200), "category": str(cat), "category_label": _label(cat),
        "severity": sev if sev in SEV_ORDER else "medium", "status": status, "intent": intent, "why": _t(about.get("matters"), 600), "how_to_read": _t(about.get("read"), 600),
        "kind": _t(about.get("kind"), 80), "expected": _t(e.get("expected") or "0 rows", 400), "actual": err if status == "error" and err else (observed or err or "-"),
        "mismatch": (None if fail_n is None else int(fail_n)), "rows_returned": e.get("rows_returned") if isinstance(e.get("rows_returned"), int) else None,
        "duration_ms": int(_num(e.get("runtime_ms")) or 0), "sql": _t(e.get("sql"), MAX_SQL), "sample": _sample(e.get("sample")),
        "table": _t(e.get("target") or e.get("table") or "", 120), "covers": [_t(x, 120) for x in (covers or [])][:6], "critic": _t(note, 500), "cause": "", "next": "",
    }
    if status == "error":
        s["cause"], s["next"] = _error_hint(err or observed)
    elif status == "failed":
        s["cause"] = _t(e.get("reasoning"), 600)
        s["next"] = _fail_hint(str(cat))
    return s


def _order(scs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return sorted(scs, key=lambda s: (SEV_ORDER.get(s["severity"], 9), s["category_label"], s["id"]))


def _groups(scs: List[Dict[str, Any]], by_severity: bool) -> List[Dict[str, Any]]:
    """Scenarios grouped by category. Failed/error groups: worst severity first; passed: biggest group first."""
    g: Dict[str, List[Dict[str, Any]]] = {}
    for s in scs:
        g.setdefault(s["category"], []).append(s)
    out = [{"category": k, "label": _label(k), "items": _order(v)} for k, v in g.items()]
    if by_severity:
        out.sort(key=lambda x: (min(SEV_ORDER.get(i["severity"], 9) for i in x["items"]), -len(x["items"]), x["label"]))
    else:
        out.sort(key=lambda x: (-len(x["items"]), x["label"]))
    return out


# ------------------------------------------------------------------ normalise: counts, verdict, findings
def _finish(r: Dict[str, Any]) -> Dict[str, Any]:
    sc = r["scenarios"]
    c = {k: sum(1 for s in sc if s["status"] == k) for k in STATUSES}
    ran = c["passed"] + c["failed"] + c["error"]
    total = len(sc)
    c.update(total=total, ran=ran, rate=(round(100.0 * c["passed"] / ran, 1) if ran else 0.0), attention=total - c["passed"], ms=sum(s["duration_ms"] for s in sc))
    r["counts"] = c
    if not total:
        r["verdict"], r["tone"] = "No tests were run.", "warn"
    elif c["attention"] == 0:
        r["verdict"], r["tone"] = f"All {total} tests passed.", "good"
    else:
        r["verdict"] = f"{c['passed']} of {total} tests passed; {c['attention']} {'needs' if c['attention'] == 1 else 'need'} attention."
        r["tone"] = "bad" if c["failed"] else "warn"
    cats: Dict[str, Dict[str, Any]] = {}
    tabs: Dict[str, Dict[str, Any]] = {}
    for s in sc:
        for bucket, key in ((cats, s["category"]), (tabs, s["table"])):
            if not key:
                continue
            b = bucket.setdefault(key, {"name": key, "label": _label(key) if bucket is cats else key, **{k: 0 for k in STATUSES}})
            b[s["status"]] += 1
    r["by_category"] = sorted(cats.values(), key=lambda b: (-(b["failed"] + b["error"] + b["sent_back"]), b["label"]))
    r["by_table"] = sorted(tabs.values(), key=lambda b: (-(b["failed"] + b["error"] + b["sent_back"]), b["label"]))[:40]
    r["groups"] = {"passed": _groups([s for s in sc if s["status"] == "passed"], False), "failed": _groups([s for s in sc if s["status"] == "failed"], True),
                   "errors": _groups([s for s in sc if s["status"] in ("error", "sent_back")], True)}
    r["findings"] = _key_findings(r)
    return r


def _key_findings(r: Dict[str, Any]) -> List[Dict[str, str]]:
    out: List[Dict[str, str]] = []
    failed = _order([s for s in r["scenarios"] if s["status"] == "failed"])
    if failed:
        top = failed[0]
        more = f" and {len(failed) - 1} more" if len(failed) > 1 else ""
        out.append({"text": f"{top['title']} failed ({top['severity']} severity){more}.", "href": f"#t-{_slug(top['id'])}"})
    bad = [s for s in r["scenarios"] if s["status"] in ("error", "sent_back")]
    if bad:
        out.append({"text": f"{len(bad)} {'test' if len(bad) == 1 else 'tests'} did not run: {bad[0]['title']}{' and others' if len(bad) > 1 else ''}.", "href": f"#t-{_slug(bad[0]['id'])}"})
    cov = r.get("coverage") or {}
    if cov.get("required_missing"):
        out.append({"text": f"{cov['required_missing']} required {'area has' if cov['required_missing'] == 1 else 'areas have'} no test that ran.", "href": "#coverage"})
    for d in (r.get("drift") or []):
        if d.get("risk") == "high" and len(out) < 3:
            out.append({"text": f"Column {d['column']} is drifting toward its limit ({d['current']}% now, limit {d['threshold']}%).", "href": "#details"})
            break
    if not out and r["counts"]["total"]:
        out.append({"text": f"Pass rate {r['counts']['rate']}% across {r['counts']['ran']} tests that ran.", "href": "#passed"})
    return out[:3]


def _slug(s: Any) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "-", str(s)).strip("-") or "x"


# ------------------------------------------------------------------ Verity
def from_verity(run: Dict[str, Any]) -> Dict[str, Any]:
    from .glean_prompt import explain_test
    o = run.get("opts") or {}
    areas = run.get("areas") or []
    verdicts = run.get("verdicts") or {}
    covers = {}
    for a in areas:
        for tid in a.get("covered_by") or []:
            covers.setdefault(tid, []).append(a.get("title") or a.get("id") or "")
    scs: List[Dict[str, Any]] = []
    seen = set()
    for e in run.get("entries") or []:
        e = {**e, "about": e.get("about") or explain_test(e)}
        if not e.get("target") and not e.get("table"):
            e["target"] = f"{o.get('schema', '')}.{o.get('table', '')}".strip(".")
        v = verdicts.get(e.get("id")) or {}
        scs.append(_scenario(e, f"Critic: {v.get('verdict', '')} - {v.get('reason', '')}" if v else "", covers.get(e.get("id"))))
        seen.add(e.get("id"))
    for v in run.get("validation") or []:                              # statements the SQL checker never let run
        if v.get("id") in seen or v.get("status") not in ("repair", "blocked"):
            continue
        scs.append({**_scenario({"id": v.get("id"), "title": f"Statement {v.get('id')} was sent back", "status": "error", "category": "sent_back_by_checker", "severity": "medium",
                                 "target": f"{o.get('schema', '')}.{o.get('table', '')}".strip("."), "sql": v.get("sql") or v.get("original") or ""}),
                    "status": "sent_back", "category": "sent_back", "category_label": "Sent back by the SQL checker",
                    "intent": "A SQL statement the model wrote. The checker looked for problems and the statement never ran.",
                    "actual": "Not run: " + _t("; ".join(v.get("issues") or []) or "still invalid after repairs", 600),
                    "cause": "The SQL checker found problems it could not repair, so the statement was reported instead of run.",
                    "next": "Fix the table or column named in the problem list, or reword the test, then run again."})
    secs = max(0, ((_num(run.get("finishedAt")) or 0) - (_num(run.get("startedAt")) or 0)) / 1000)
    w = run.get("window") or None
    fc = run.get("forecast") or {}
    drift = [{"column": _t(d.get("column"), 80), "metric": _t(d.get("metric"), 60), "current": d.get("current_pct"), "threshold": d.get("threshold_pct"), "risk": d.get("risk"),
              "days": d.get("days_to_threshold"), "slope": d.get("slope_pct_per_day")} for d in (fc.get("drift") or [])[:20]]
    status_of = {s["id"]: s["status"] for s in scs}
    buckets = {"ok": 0, "bad": 0, "none": 0}
    miss = 0
    for a in areas:
        ran = [status_of.get(i) for i in a.get("covered_by") or [] if status_of.get(i) in ("passed", "failed", "error")]
        if not ran:
            buckets["none"] += 1
            miss += 1 if a.get("required") else 0
        elif all(x == "passed" for x in ran):
            buckets["ok"] += 1
        else:
            buckets["bad"] += 1
    cov = ({"total": len(areas), "covered": buckets["ok"] + buckets["bad"], "required_missing": miss,
            "buckets": [{"name": "Tested, all passed", "value": buckets["ok"], "kind": "passed"}, {"name": "Tested, some failed", "value": buckets["bad"], "kind": "failed"},
                        {"name": "No test ran", "value": buckets["none"], "kind": "sent_back"}]} if areas else None)
    issues = list(run.get("issues") or [])
    if not issues:
        issues = [str(e.get("text")) for e in run.get("events") or [] if e.get("kind") == "error" and str(e.get("text")) != "Stopped."]
    rounds = run.get("rounds") or 1
    table = f"{o.get('schema', '')}.{o.get('table', '')}".strip(".")
    r = {"kind": "verity", "title": f"Test report: {table or 'table'}", "subtitle": "Test and validate",
         "facts": [("Environment", o.get("env") or "not recorded"), ("Connection", o.get("connection") or o.get("db") or o.get("database") or "not recorded"),
                   ("Run on", _when(run.get("finishedAt"))), ("Run by", run.get("ranBy") or run.get("user") or o.get("user") or "not recorded"),
                   ("Data as of", (w or {}).get("to") or run.get("asOf") or (fc.get("volume") or {}).get("last_date") or "not recorded"),
                   ("Duration", _dur(secs)), ("Method", run.get("promptVersion") or f"Verity loop, {rounds} round(s)")]
                  + ([("Date window", f"{w['from']} to {w['to']} on {w['column']}")] if w and w.get("from") else [(("Scope"), "Whole table")]),
         "scenarios": scs, "coverage": cov, "drift": drift, "issues": issues[:12], "review": None, "stem": table or "verity"}
    r["more"] = _verity_more(run, areas, status_of, fc, drift)
    return _finish(r)


def _verity_more(run: Dict[str, Any], areas: List[Dict[str, Any]], status_of: Dict[str, str], fc: Dict[str, Any], drift: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    more: List[Dict[str, Any]] = []
    if areas:
        more.append({"title": "Coverage: what was checked", "intro": "A test counts only if it ran.",
                     "table": {"columns": ["Area", "Required", "Columns", "Tests"],
                               "rows": [[_t(a.get("title") or a.get("id"), 120), "yes" if a.get("required") else "optional", _t(", ".join((a.get("columns") or [])[:10]), 200),
                                         ", ".join(f"{i} ({STATUS_WORD.get(status_of.get(i), 'not run')})" for i in a.get("covered_by") or []) or "no test"] for a in areas[:80]]}})
    if run.get("skipped"):
        more.append({"title": "Left out on purpose", "bullets": [_t(f"{x.get('item', '')} {('(' + x['why'] + ')') if x.get('why') else ''}", 300) for x in run["skipped"][:30] if isinstance(x, dict)]})
    out = fc.get("outlook") or {}
    if out or fc.get("volume"):
        bits = []
        if out.get("score") is not None:
            bits.append(f"Health outlook {out['score']}/100.")
        vol = fc.get("volume") or {}
        for k in ("summary", "note", "trend"):
            if isinstance(vol.get(k), str):
                bits.append(_t(vol[k], 300))
        more.append({"title": "Forecast", "bullets": bits or ["A forecast was computed; see the drift table."]})
    if drift:
        more.append({"title": "Column drift", "intro": "Share of unusual values now, against the limit.",
                     "table": {"columns": ["Column", "Measure", "Now %", "Limit %", "Days to limit", "Risk"],
                               "rows": [[d["column"], d["metric"], _fmt_n(d["current"]), _fmt_n(d["threshold"]), "-" if d["days"] is None else _fmt_n(d["days"]), _t(d["risk"], 20)] for d in drift]}})
    val = run.get("validation") or []
    if val:
        more.append({"title": "SQL checker", "intro": "Each statement was checked before it ran.",
                     "table": {"columns": ["Statement", "Result", "Fixes", "Problems"],
                               "rows": [[_t(v.get("id"), 40), _t(v.get("status"), 20), _t("; ".join(v.get("fixes") or []), 300), _t("; ".join(v.get("issues") or []), 300)] for v in val[:100]]}})
    if run.get("missing"):
        more.append({"title": "Still missing", "bullets": [_t(x if isinstance(x, str) else x.get("title") or x.get("item") or x, 300) for x in run["missing"][:30]]})
    if run.get("unverified"):
        more.append({"title": "Claims that could not be checked", "bullets": [_t(x if isinstance(x, str) else x.get("message") or x, 300) for x in run["unverified"][:30]]})
    ev = run.get("events") or []
    if ev:
        more.append({"title": "How the stations worked", "bullets": [_t(f"{e.get('from', '')}{(' → ' + str(e['to'])) if e.get('to') else ''}: {e.get('text', '')}", 300) for e in ev[:60]]})
    for key, title in (("summary", "Plan summary"), ("overall", "Reviewer's overall view")):
        if run.get(key):
            more.append({"title": title, "bullets": [_t(run[key], 1200)]})
    return more


# ------------------------------------------------------------------ S2TM
def from_s2tm(run: Dict[str, Any]) -> Dict[str, Any]:
    doc = run.get("doc") or {}
    ap = run.get("approval") or {}
    gl = run.get("glean") or {}
    rows = run.get("rows") or []
    findings = [f for f in run.get("findings") or [] if isinstance(f, dict)]
    scs = [_scenario({**e, "about": e.get("about") or {"checks": e.get("rationale") or e.get("title") or "", "matters": "", "read": ""}}) for e in run.get("entries") or []]
    for s, e in zip(scs, run.get("entries") or []):
        if e.get("source"):
            s["covers"] = [_t(f"Source: {e['source']}", 120)]
    seen = {s["id"] for s in scs}
    for q in run.get("skipped_statements") or run.get("sent_back") or []:       # statements the guard or validator turned away
        if isinstance(q, dict) and _t(q.get("id"), 60) not in seen:
            scs.append({**_scenario({"id": q.get("id"), "title": q.get("title") or f"Statement {q.get('id')} was sent back", "status": "error", "category": "sent_back", "sql": q.get("sql"),
                                     "target": q.get("target")}),
                        "status": "sent_back", "category_label": "Sent back", "actual": "Not run: " + _t(q.get("reason") or q.get("message") or "turned away before running", 400),
                        "cause": "The guard or the SQL checker turned this statement away before it ran.", "next": "Fix what the message names, then approve and run it again."})
    sev = {k: sum(1 for f in findings if str(f.get("severity")).lower() == k) for k in ("critical", "high", "medium", "low")}

    def state(f: Dict[str, Any]) -> str:
        v = str(f.get("state") or f.get("status") or f.get("resolution") or "open").lower()
        return "dismissed" if v.startswith(("dismiss", "ignor", "wont", "reject")) else "resolved" if v.startswith(("resolv", "fixed", "applied", "done", "accept")) else "open"
    st = {k: sum(1 for f in findings if state(f) == k) for k in ("open", "resolved", "dismissed")}
    applied = [x for x in (run.get("applied") or run.get("applied_fixes") or ap.get("fixes") or []) if x]
    removed = [x.get("table") or x.get("name") or x if isinstance(x, dict) else x for x in (run.get("removed") or [])]
    unver = [d for d in gl.get("discrepancies") or [] if isinstance(d, dict) and not d.get("verified")]
    tabs = {f"{m.get('target_schema', '')}.{m.get('target_table', '')}".strip(".") for m in rows if m.get("target_table")}
    gone = {str(x).upper() for x in removed}
    reach = [t for t in sorted(tabs) if t.upper() not in gone and t.split(".")[-1].upper() not in gone]
    links = {k: v for k, v in (ap.get("links") or {}).items() if v}
    schemas = {k: v for k, v in (ap.get("schemas") or {}).items() if v}
    filters = run.get("date_filters") or ap.get("date_filters") or ap.get("filters") or {}
    notes = ([f"{len(unver)} statement(s) from the model could not be verified and were left out of the findings."] if unver else []) \
        + ([f"Tables left out or removed: {', '.join(str(x) for x in removed[:20])}."] if removed else []) \
        + ([f"Database links used: {', '.join(f'{k} via {v}' for k, v in links.items())}."] if links else []) \
        + ([f"Schema choices: {', '.join(f'{k} as {v}' for k, v in schemas.items())}."] if schemas else []) \
        + ([f"Date filters: {', '.join(f'{k}: {v}' for k, v in filters.items())}."] if isinstance(filters, dict) and filters else [])
    review = {"counts": sev, "states": st, "applied": [_t(x if isinstance(x, str) else x.get("message") or x.get("fix") or x, 300) for x in applied[:30]],
              "items": [{"id": _t(f.get("id"), 40), "severity": str(f.get("severity") or "medium").lower(), "type": _t(f.get("type"), 60), "where": _t(f.get("where"), 80),
                         "text": _t(f.get("message"), 400), "advice": _t(f.get("recommendation"), 400), "state": state(f),
                         "reason": _t(f.get("reason") or f.get("note") or f.get("dismissed_reason") or "", 300)} for f in findings[:200]]}
    r = {"kind": "s2tm", "title": f"Test report: {doc.get('name') or 'S2TM workbook'}", "subtitle": "S2TM source-to-target reconciliation",
         "facts": [("Environment", ap.get("env") or (run.get("opts") or {}).get("env") or "not recorded"), ("Connection", ap.get("connection") or (run.get("opts") or {}).get("connection") or "not recorded"),
                   ("Run on", _when(run.get("finishedAt") or ap.get("at"))), ("Run by", ap.get("by") or run.get("user") or "not recorded"), ("Data as of", run.get("asOf") or "not recorded"),
                   ("Duration", _dur((_num(run.get("finishedAt")) or 0) / 1000 - (_num(run.get("startedAt")) or 0) / 1000 if run.get("finishedAt") and run.get("startedAt") else 0)),
                   ("Method", run.get("promptVersion") or f"Approved statements: {ap.get('count', len(scs))}"), ("Mapping rows", str(len(rows)))],
         "scenarios": scs, "coverage": None, "drift": [], "issues": [], "review": review, "notes": notes,
         "tables_tile": {"reachable": len(reach), "total": len(tabs)} if tabs else None, "stem": doc.get("name") or "s2tm"}
    more: List[Dict[str, Any]] = []
    if tabs:
        more.append({"title": "Tables in the workbook", "intro": f"{len(reach)} of {len(tabs)} tables are included in these tests.",
                     "table": {"columns": ["Table", "Included"], "rows": [[t, "yes" if t in reach else "left out"] for t in sorted(tabs)[:200]]}})
    if unver:
        more.append({"title": "Model claims that could not be checked", "bullets": [_t(f"{d.get('message', '')} ({d.get('why_unverified', '')})", 300) for d in unver[:30]]})
    if ap:
        more.append({"title": "Approval", "bullets": [_t(f"{ap.get('count')} statements approved by {ap.get('by')} on {ap.get('at')} in {ap.get('env')}. {ap.get('note') or ''}", 400)]})
    r["more"] = more
    out = _finish(r)
    if review["items"] and out["counts"]["total"] == 0:
        out["verdict"] = f"{len(review['items'])} requirement review findings; reconciliation tests have not been run yet."
    elif review["items"]:
        out["findings"] = out["findings"][:2] + [{"text": f"{sev['critical'] + sev['high']} critical or high requirement findings ({st['open']} still open).", "href": "#review"}]
    return out


# ------------------------------------------------------------------ HTML
def _e(x: Any) -> str:
    return html.escape("" if x is None else str(x), quote=True)


def _card(s: Dict[str, Any], is_open: bool) -> str:
    sid = _slug(s["id"])
    blob = " ".join([s["id"], s["title"], s["intent"], s["category_label"], s["table"], s["sql"][:400], s["actual"]]).lower()
    meta = " · ".join(x for x in (s["category_label"], f"{_fmt_n(s['rows_returned'])} rows" if s["rows_returned"] is not None else "", f"{s['duration_ms']} ms" if s["duration_ms"] else "") if x)
    p = [f'<details class="sc" id="t-{_e(sid)}" data-status="{s["status"]}" data-cat="{_e(s["category"])}" data-sev="{_e(s["severity"])}" data-table="{_e(s["table"])}" data-q="{_e(blob)}"{" open" if is_open else ""}>',
         f'<summary><span class="pill {s["status"]}">{STATUS_WORD[s["status"]]}</span><span class="id">{_e(s["id"])}</span><span class="ttl">{_e(s["title"])}</span>'
         f'<span class="sev {_e(s["severity"])}">{_e(s["severity"])}</span><span class="meta">{_e(meta)}</span></summary><div class="sb">']
    if s["intent"]:
        p.append(f'<h4>What it checks</h4><p>{_e(s["intent"])}</p>')
    if s["why"]:
        p.append(f'<h4>Why it matters</h4><p>{_e(s["why"])}</p>')
    mism = f'<div><h4>Mismatch</h4><p><b>{_fmt_n(s["mismatch"])}</b> {"row" if s["mismatch"] == 1 else "rows"} differ</p></div>' if s["mismatch"] is not None and s["status"] == "failed" else ""
    p.append(f'<div class="cmp"><div><h4>Expected</h4><p>{_e(s["expected"])}</p></div><div><h4>{"Result" if s["status"] == "passed" else "Actual"}</h4><p>{_e(s["actual"])}</p></div>{mism}</div>')
    if s["status"] in ("failed", "error", "sent_back"):
        if s["cause"]:
            p.append(f'<div class="note {"bad" if s["status"] == "failed" else "warn"}"><b>{"Likely cause" if s["status"] == "failed" else "What this means"}:</b> {_e(s["cause"])}</div>')
        if s["next"]:
            p.append(f'<div class="note"><b>Next step:</b> {_e(s["next"])}</div>')
    if s["critic"]:
        p.append(f'<p class="meta" style="margin-top:8px">{_e(s["critic"])}</p>')
    if s["covers"]:
        p.append(f'<p class="meta" style="margin-top:6px">Covers: {_e("; ".join(s["covers"]))}</p>')
    smp = s["sample"]
    if smp["columns"] and smp["rows"]:
        p.append(f'<h4>{"Result rows" if s["status"] == "passed" else "Evidence rows"} (first {len(smp["rows"])})</h4><div class="tw"><table class="out"><tr>'
                 + "".join(f"<th>{_e(c)}</th>" for c in smp["columns"]) + "</tr>" + "".join("<tr>" + "".join(f"<td>{_e(x)}</td>" for x in row) + "</tr>" for row in smp["rows"]) + "</table></div>")
    if s["sql"]:
        p.append(f'<details class="sql"{"" if s["status"] == "passed" else " open"}><summary>SQL that {"ran" if s["status"] != "sent_back" else "was sent back"}</summary>'
                 f'<div class="sqlh"><button type="button" data-copy>Copy SQL</button></div><pre class="code">{html_report.sql_html(s["sql"])}</pre></details>')
    p.append("</div></details>")
    return "".join(p)


def _section(sid: str, title: str, lead: str, groups: List[Dict[str, Any]], open_cards: bool, empty: str) -> str:
    n = sum(len(g["items"]) for g in groups)
    body = "".join(f'<div class="grp-wrap" data-grp="{_e(g["category"])}"><h3 class="grp">{_e(g["label"])} <span class="n">(<span class="gn">{len(g["items"])}</span>)</span></h3>'
                   + "".join(_card(s, open_cards) for s in g["items"]) + "</div>" for g in groups)
    return (f'<section class="blk" id="{sid}"><h2>{_e(title)} <span class="n" style="color:var(--muted);font-weight:500">({n})</span></h2><p class="lead">{_e(lead)}</p>'
            f'{body or f"<p class=empty>{_e(empty)}</p>"}<p class="empty hide" data-none>No scenarios here match the current filters.</p></section>')


def _table(t: Dict[str, Any]) -> str:
    return ('<div class="tw"><table class="det"><tr>' + "".join(f"<th>{_e(c)}</th>" for c in t["columns"]) + "</tr>"
            + "".join("<tr>" + "".join(f"<td>{_e(x)}</td>" for x in row) + "</tr>" for row in t["rows"]) + "</table></div>")


def _review_html(rv: Dict[str, Any]) -> str:
    c, st = rv["counts"], rv["states"]
    head = (f'<p class="lead">{sum(c.values())} findings: {c["critical"]} critical, {c["high"]} high, {c["medium"]} medium, {c["low"]} low. '
            f'{st["resolved"]} resolved, {st["dismissed"]} dismissed, {st["open"]} still open.</p>')
    rows = "".join(f'<tr><td>{_e(i["id"])}</td><td><span class="sev {_e(i["severity"])}">{_e(i["severity"])}</span></td><td>{_e(i["where"])}</td><td>{_e(i["text"])}'
                   f'{("<div class=meta>Advice: " + _e(i["advice"]) + "</div>") if i["advice"] else ""}</td><td>{_e(i["state"])}{("<div class=meta>" + _e(i["reason"]) + "</div>") if i["reason"] else ""}</td></tr>'
                   for i in rv["items"])
    table = (f'<div class="tw"><table class="det"><tr><th>ID</th><th>Severity</th><th>Where</th><th>Finding</th><th>Status</th></tr>{rows}</table></div>' if rv["items"]
             else '<p class="empty">No requirement findings were recorded.</p>')
    fixes = ("<h3 class=\"grp\">Fixes applied</h3><ul class=\"find\">" + "".join(f"<li>{_e(x)}</li>" for x in rv["applied"]) + "</ul>") if rv["applied"] else ""
    return f'<section class="blk" id="review"><h2>Requirement review findings</h2>{head}{table}{fixes}</section>'


def _more_html(more: List[Dict[str, Any]]) -> str:
    if not more:
        return ""
    parts = []
    for m in more:
        inner = (f'<p class="lead">{_e(m["intro"])}</p>' if m.get("intro") else "") + (_table(m["table"]) if m.get("table") else "") \
            + ("<ul class=\"find\">" + "".join(f"<li>{_e(b)}</li>" for b in m.get("bullets") or []) + "</ul>" if m.get("bullets") else "")
        parts.append(f'<details class="more"><summary>{_e(m["title"])}</summary><div style="padding:0 6px">{inner}</div></details>')
    return '<section class="blk" id="details"><h2>More detail</h2><p class="lead">Coverage, forecasts and how the run went. Open what you need.</p>' + "".join(parts) + "</section>"


def _data(r: Dict[str, Any]) -> Dict[str, Any]:
    return {"counts": r["counts"], "kind": r["kind"],
            "scenarios": [{"id": s["id"], "status": s["status"], "cat": s["category"], "catLabel": s["category_label"], "sev": s["severity"], "table": s["table"]} for s in r["scenarios"]],
            "cats": r["by_category"][:40], "tables": r["by_table"], "coverage": r.get("coverage"), "drift": [d for d in r["drift"] if _num(d["current"]) is not None][:10]}


def build_html(r: Dict[str, Any], palette: str = palettes.DEFAULT, theme: Optional[str] = None) -> bytes:
    c = r["counts"]
    nonce = secrets.token_urlsafe(18)
    asset = html_export._asset
    facts = "".join(f"<li><b>{_e(k)}</b>{_e(v)}</li>" for k, v in r["facts"])
    kp = [("total", "Tests run" if False else "Tests", c["total"]), ("ran", "Tests run", c["ran"]), ("passed", "Passed", c["passed"]), ("failed", "Failed", c["failed"]),
          ("error", "Errors", c["error"]), ("sent_back", "Sent back", c["sent_back"]), ("rate", "Pass rate", f"{c['rate']:g}%")]
    kpis = "".join(f'<button type="button" class="kpi" data-k="{k}" aria-pressed="false"{"" if k in STATUSES else " tabindex=-1"}><div class="v">{_e(v)}</div><div class="l">{_e(l)}</div></button>'
                   for k, l, v in kp if k != "total")
    if r.get("tables_tile"):
        t = r["tables_tile"]
        kpis += f'<div class="kpi" style="cursor:default" data-k="tables"><div class="v">{t["reachable"]} of {t["total"]}</div><div class="l">Tables reachable</div></div>'
    find = ("<h3 class=\"grp\">Key findings</h3><ul class=\"find\">" + "".join(f'<li><a href="{_e(f["href"])}">{_e(f["text"])}</a></li>' for f in r["findings"]) + "</ul>") if r["findings"] else ""
    warn = ""
    if r["issues"]:
        warn = ('<div class="card warnbox" role="alert"><b>Some steps did not finish</b><p class="meta" style="margin:2px 0 6px">Every test that ran is reported below. These steps added nothing:</p><ul class="find">'
                + "".join(f"<li>{_e(x)}</li>" for x in r["issues"]) + "</ul></div>")
    notes = ("<div class=\"card warnbox\"><b>Notes on this run</b><ul class=\"find\">" + "".join(f"<li>{_e(x)}</li>" for x in r.get("notes") or []) + "</ul></div>") if r.get("notes") else ""
    charts = ['<div class="chart card" id="c-out"><h3>Outcome</h3><p class="hint">Click a slice to show only those scenarios.</p><div class="cv" id="cv-out" role="img" aria-label="Outcome of tests"></div></div>',
              '<div class="chart card" id="c-cat"><h3>Results by category</h3><p class="hint">Click a bar to filter by category and result.</p><div class="cv" id="cv-cat" role="img" aria-label="Results by category"></div></div>']
    if r.get("coverage"):
        charts.append('<div class="chart card" id="c-cov"><h3>Coverage</h3><p class="hint">Areas of the table, by what the tests found.</p><div class="cv" id="cv-cov" role="img" aria-label="Coverage"></div></div>')
    if len(r["by_table"]) > 1:
        charts.append('<div class="chart card" id="c-tab"><h3>Pass rate by table</h3><p class="hint">Click a bar to filter by table.</p><div class="cv" id="cv-tab" role="img" aria-label="Pass rate by table"></div></div>')
    if any(_num(d["current"]) is not None for d in r["drift"]):
        charts.append('<div class="chart card" id="c-drift"><h3>Column drift</h3><p class="hint">Now against the limit.</p><div class="cv" id="cv-drift" role="img" aria-label="Column drift"></div></div>')
    nav = [("summary", "Summary", None), ("review", "Review findings", None) if r["review"] else None, ("passed", "Passed", c["passed"]), ("failed", "Failed", c["failed"]),
           ("errors", "Errors", c["error"] + c["sent_back"]), ("coverage", "Coverage", None) if r.get("coverage") or r.get("tables_tile") else None, ("details", "Details", None) if r["more"] else None]
    navh = "".join(f'<a href="#{i[0]}">{_e(i[1])}{f" <span class=n>{i[2]}</span>" if i[2] is not None else ""}</a>' for i in nav if i)
    cov_html = ""
    if r.get("coverage"):
        cv = r["coverage"]
        cov_html = (f'<section class="blk" id="coverage"><h2>Coverage</h2><p class="lead">{cv["covered"]} of {cv["total"]} areas have at least one test that ran'
                    f'{"; " + str(cv["required_missing"]) + " required without a test" if cv["required_missing"] else ""}.</p></section>')
    elif r.get("tables_tile"):
        t = r["tables_tile"]
        cov_html = f'<section class="blk" id="coverage"><h2>Coverage</h2><p class="lead">{t["reachable"]} of {t["total"]} tables in the workbook are included in these tests.</p></section>'
    body = [f'<header class="top"><div class="wrap"><h1>{_e(r["title"])}</h1><p class="sub">{_e(r["subtitle"])}</p><ul class="facts">{facts}</ul></div></header>',
            f'<nav class="bar" aria-label="Report sections"><div class="wrap"><div class="links">{navh}</div><div class="tools">'
            '<input type="search" id="q" placeholder="Search tests" aria-label="Search tests"><button type="button" id="expand">Expand all</button><button type="button" id="collapse">Collapse all</button>'
            '<button type="button" id="theme" aria-pressed="false">Dark mode</button><select id="pal" aria-label="Chart colours"></select></div></div></nav>',
            f'<main class="wrap" id="top"><section class="blk" id="summary"><div class="card verdict {r["tone"]}" role="status">{_e(r["verdict"])}</div><div class="kpis">{kpis}</div>{find}{warn}{notes}'
            f'<div class="charts">{"".join(charts)}</div><div class="chips" id="chips" aria-label="Filters"></div><p class="meta" id="showing" aria-live="polite"></p></section>',
            _review_html(r["review"]) if r["review"] else "",
            _section("passed", "Passed scenarios", "Each card shows what the test checks, the result and the SQL that ran.", r["groups"]["passed"], False, "No scenario passed."),
            _section("failed", "Failed scenarios", "Worst first. Each card says what was expected, what was found, a likely cause and the next step.", r["groups"]["failed"], True, "No scenario failed."),
            _section("errors", "Errors and tests that did not run", "Database errors, timeouts, and statements the checks sent back.", r["groups"]["errors"], True, "Every test ran."),
            cov_html, _more_html(r["more"]),
            '<footer>Built from the finished run. No SQL was run to make this page, and nothing in it is sent anywhere.</footer></main><button id="toTop" type="button">Back to top</button>']
    pal = palettes.by_id(palette)["id"]
    early = html_export._EARLY
    dflt = f"window.__DAA_DEFAULT_THEME__={html_export.safe_json(theme)};" if theme in ("light", "dark") else ""
    head = (f'<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta http-equiv="Content-Security-Policy" content="{html_export.csp(nonce)}">'
            f'<title>{_e(r["title"])}</title><script nonce="{nonce}">{dflt}{early}</script><style>{asset("test_report.css")}</style>')
    boot = (f'<script nonce="{nonce}">window.__TR_DATA__={html_export.safe_json(_data(r))};window.__TR_PALETTES__={html_export.safe_json(html_export.palette_payload())};'
            f'window.__TR_PALETTE__={html_export.safe_json(pal)};</script>')
    lib = f'<script nonce="{nonce}">{html_report._vendor("echarts.min.js")}</script>'
    app = f'<script nonce="{nonce}">{asset("test_report.js")}</script>'
    doc = f'<!doctype html><html lang="en"><head>{head}</head><body>{"".join(body)}{boot}{lib}{app}</body></html>'
    return doc.encode("utf-8")


# ------------------------------------------------------------------ Office formats (shared export code)
def _office_model(r: Dict[str, Any], palette: str, theme: str) -> export_model.Model:
    c = r["counts"]
    sc = r["scenarios"]
    row = lambda s: [s["id"], s["category_label"], _t(s["intent"] or s["title"], 400), _t(s["sql"], 1500), _t(s["expected"], 300), _t(s["actual"], 400), STATUS_WORD[s["status"]], s["duration_ms"]]   # noqa: E731
    cols = ["ID", "Category", "Intent", "SQL", "Expected", "Actual", "Status", "Duration (ms)"]
    tables = [{"name": n, "columns": cols, "rows": [row(s) for s in sc if s["status"] in sts]}
              for n, sts in (("Passed", ("passed",)), ("Failed", ("failed",)), ("Errors", ("error", "sent_back"))) if any(s["status"] in sts for s in sc)]
    charts = [{"type": "doughnut", "title": "Outcome", "labels": [STATUS_WORD[k] for k in STATUSES], "series": [{"name": "Tests", "values": [c[k] for k in STATUSES]}]}]
    cats = r["by_category"][:12]
    if cats:
        charts.append({"type": "stacked_bar", "title": "Results by category", "labels": [b["label"] for b in cats],
                       "series": [{"name": STATUS_WORD[k], "values": [b[k] for b in cats]} for k in STATUSES]})
    if r.get("coverage"):
        charts.append({"type": "bar", "title": "Coverage by area", "labels": [b["name"] for b in r["coverage"]["buckets"]], "series": [{"name": "Areas", "values": [b["value"] for b in r["coverage"]["buckets"]]}]})
    md = [r["verdict"], "", "[[chart:0]]"]
    if r["findings"]:
        md += ["", "## Key findings"] + [f"- {f['text']}" for f in r["findings"]]
    if len(charts) > 1:
        md += ["", "[[chart:1]]"]
    if len(charts) > 2:
        md += ["", "[[chart:2]]"]
    if r["issues"]:
        md += ["", "## Steps that did not finish"] + [f"- {x}" for x in r["issues"]]
    for title, sts in (("Failed scenarios", ("failed",)), ("Errors and tests that did not run", ("error", "sent_back"))):
        items = _order([s for s in sc if s["status"] in sts])
        if items:
            md += ["", f"## {title}"]
            for s in items[:60]:
                md += [f"### {s['id']} {s['title']}", f"- Expected: {s['expected']}", f"- Actual: {s['actual']}"] + ([f"- Likely cause: {s['cause']}"] if s["cause"] else []) + ([f"- Next step: {s['next']}"] if s["next"] else [])
            if len(items) > 60:
                md.append(f"- {len(items) - 60} more are listed in the table.")
    if r["review"] and r["review"]["items"]:
        rv = r["review"]
        md += ["", "## Requirement review findings", f"- {rv['counts']['critical']} critical, {rv['counts']['high']} high, {rv['counts']['medium']} medium, {rv['counts']['low']} low; "
               f"{rv['states']['resolved']} resolved, {rv['states']['dismissed']} dismissed, {rv['states']['open']} open."]
    md += ["", "## About this run"] + [f"- {k}: {v}" for k, v in r["facts"]]
    tone = {"passed": "good", "failed": "bad", "error": "bad"}
    kpis = [{"label": "Tests run", "value": str(c["ran"])}, {"label": "Passed", "value": str(c["passed"]), "tone": "good"}, {"label": "Failed", "value": str(c["failed"]), "tone": "bad" if c["failed"] else "neutral"},
            {"label": "Errors", "value": str(c["error"]), "tone": "bad" if c["error"] else "neutral"}, {"label": "Sent back / skipped", "value": str(c["sent_back"])}, {"label": "Pass rate", "value": f"{c['rate']:g}%"}]
    del tone
    return export_model.build({"title": r["title"], "subtitle": " · ".join(f"{k}: {v}" for k, v in r["facts"][:3]), "kpis": kpis, "charts": charts, "tables": tables,
                               "markdown": "\n".join(md), "palette": palette, "theme": theme})


def render(report: Dict[str, Any], fmt: str, palette: str = palettes.DEFAULT, theme: Optional[str] = None) -> Tuple[bytes, str, str]:
    fmt = (fmt or "html").lower()
    if fmt not in export_model.FORMATS:
        raise export_model.ExportError(f"Unknown format {fmt!r}. Use one of {', '.join(export_model.FORMATS)}.")
    stem = re.sub(r"[^a-z0-9]+", "_", str(report.get("stem") or "report").lower()).strip("_")[:60] or "report"
    pid = palettes.by_id(palette)["id"]
    body = build_html(report, pid, theme) if fmt == "html" else export.render(fmt, _office_model(report, pid, "dark" if theme == "dark" and fmt == "pptx" else "light"))
    return body, export_model.MEDIA[fmt], f"test_report_{stem}.{fmt}"


def build(run: Dict[str, Any], kind: str, fmt: str = "html", palette: str = palettes.DEFAULT, theme: Optional[str] = None) -> Tuple[bytes, str, str]:
    return render(from_verity(run) if kind == "verity" else from_s2tm(run), fmt, palette, theme)
