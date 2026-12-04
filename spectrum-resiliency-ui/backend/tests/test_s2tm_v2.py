"""S2TM requirement review: any document in, discrepancies, Claude's checked review,
reconciliation SQL, schema overrides and DB links, approval-gated read-only run, reports."""
import io
import os
import sys

import pytest

os.environ["COX_EH_DEMO"] = "1"
os.environ.setdefault("COX_EH_JWT_SECRET", "test-secret-0123456789abcdef0123456789")
sys.path.insert(0, os.path.dirname(__file__))
import s2tm_docs as D  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

PW = "Spectrum!Demo2026"


@pytest.fixture(scope="module")
def c(tmp_path_factory):
    os.environ["COX_EH_STATE_DIR"] = str(tmp_path_factory.mktemp("state"))
    from app.main import app
    with TestClient(app) as cl:
        tok = cl.post("/api/v1/auth/login", json={"email": "admin@cox.com", "password": PW}).json()["token"]
        cl.headers.update({"Authorization": f"Bearer {tok}", "X-EH-Env": "DEV"})
        yield cl


def _resolved(tests):
    from app.services import s2tm_verify as _v
    out = {}
    for t in tests:
        for r in _v.table_refs(t.get("sql") or ""):
            out[f"{r['schema']}.{r['table']}"] = {"status": "link" if r["link"] else "direct", "via": r["link"]}
    return out


def _analyze(c, name, data):
    r = c.post("/api/v1/s2tm/analyze", files={"file": (name, io.BytesIO(data))}, data={"env": "DEV"})
    assert r.status_code == 200, r.text
    return r.json()


@pytest.mark.parametrize("name,data", [("map.xlsx", D.xlsx()), ("req.docx", D.docx()), ("spec.pdf", D.pdf())])
def test_any_document_finds_the_same_problems(c, name, data):
    a = _analyze(c, name, data)
    assert len(a["rows"]) == 6 and a["tests"]
    types = {f["type"] for f in a["findings"]}
    assert {"length_truncation", "type_mismatch", "duplicate", "transformation_logic"} <= types
    trunc = next(f for f in a["findings"] if f["type"] == "length_truncation")
    assert "CUST_NM" in trunc["message"] and trunc["where"] and trunc["recommendation"]


def test_unsupported_and_empty_documents(c):
    assert c.post("/api/v1/s2tm/analyze", files={"file": ("old.doc", io.BytesIO(b"x"))}).status_code == 400
    a = _analyze(c, "notes.txt", b"Just some notes about the project. Region rule TBD.")
    assert any(f["type"] == "no_mapping" for f in a["findings"])


def test_glean_review_is_checked_against_the_document(c):
    a = _analyze(c, "map.xlsx", D.xlsx())
    p = c.post("/api/v1/s2tm/glean-prompt", json={"rows": a["rows"], "findings": a["findings"], "logic_for": "missing", "doc_name": "map.xlsx"}).json()
    assert "<<<MAPPING_JSON" in p["prompt"] and p["end_marker"] in p["prompt"]
    text = c.post("/api/v1/verity/demo-reply", json={"prompt": p["prompt"], "role": "s2tm"}).json()["text"]
    g = c.post("/api/v1/s2tm/glean-parse", json={"text": text, "rows": a["rows"]}).json()
    status = next(x for x in g["logic"] if x["target_column"] == "STATUS_CD")
    assert status["valid"] and "CASE" in status["logic_sql"]
    bad = [d for d in g["discrepancies"] if not d["verified"]]
    assert bad and "M999" in bad[0]["why_unverified"]
    assert g["improvements"]


def test_recon_sql_with_schema_override_and_db_link_then_approval_gated_run(c):
    a = _analyze(c, "map.xlsx", D.xlsx())
    t = c.post("/api/v1/s2tm/recon", json={"rows": a["rows"], "schemas": {"STG": "STG_QA"}, "links": {"STG": "SRC_LNK"}}).json()["tests"]
    assert any("STG_QA.CUST_SRC@SRC_LNK" in x["sql"] for x in t) and any("MINUS" in x["sql"] for x in t)
    # someone edits a statement, then changes the schema again: rewrite keeps the edit
    t[0]["sql"] = t[0]["sql"].replace("ABS(", "ABS( ")
    rw = c.post("/api/v1/s2tm/rewrite", json={"tests": t[:1], "schemas": {"STG_QA": "STG_UAT"}, "links": {"STG_QA": "SRC_LNK"}}).json()["tests"][0]
    assert "STG_UAT.CUST_SRC@SRC_LNK" in rw["sql"] and "ABS( " in rw["sql"]
    links = {"STG": "SRC_LNK"}
    v = c.post("/api/v1/s2tm/validate", json={"env": "DEV", "tests": t, "links": links}).json()
    assert all(r["status"] in ("ok", "corrected") for r in v["results"]), v["results"][:2]
    # without approval the link is refused by the guard, and the run is refused
    from app.services.sql_safety import SqlSafetyError, guard_select_only
    with pytest.raises(SqlSafetyError):
        guard_select_only(t[0]["sql"])
    with pytest.raises(SqlSafetyError):
        guard_select_only(t[0]["sql"].replace("SRC_LNK", "OTHER_LNK"), ["SRC_LNK"])
    assert c.post("/api/v1/s2tm/run", json={"approval_id": "nope", "env": "DEV", "tests": t, "links": links}).status_code == 403
    ap = c.post("/api/v1/s2tm/approve", json={"env": "DEV", "tests": t, "links": links, "schemas": {"STG": "STG_QA"}, "note": "reviewed", "doc_name": "map.xlsx", "resolved": _resolved(t)}).json()
    assert ap["by"] == "admin@cox.com" and ap["count"] == len(t)
    tampered = [dict(x) for x in t]
    tampered[0]["sql"] += " + 0"
    assert c.post("/api/v1/s2tm/run", json={"approval_id": ap["id"], "env": "DEV", "tests": tampered, "links": links, "schemas": {"STG": "STG_QA"}}).status_code == 409
    r = c.post("/api/v1/s2tm/run", json={"approval_id": ap["id"], "env": "DEV", "tests": t, "links": links, "schemas": {"STG": "STG_QA"}})
    assert r.status_code == 200, r.text
    ents = r.json()["entries"]
    assert len(ents) == len(t) and {e["status"] for e in ents} <= {"pass", "fail", "error"}
    run = {"doc": a["doc"], "rows": a["rows"], "findings": a["findings"], "entries": ents, "approval": ap,
           "glean": {"discrepancies": [], "improvements": ["x"], "logic": []}}
    for fmt in ("html", "pdf", "xlsx", "pptx"):
        rr = c.post(f"/api/v1/s2tm/report?fmt={fmt}&layout=classic", json=run)
        assert rr.status_code == 200 and len(rr.content) > 2000, (fmt, rr.text[:200])
    html = c.post("/api/v1/s2tm/report?fmt=html&layout=classic", json=run).text
    assert "Reconciliation tests: SQL that ran and its result" in html and "approved by admin@cox.com" in html and "STG_QA.CUST_SRC@SRC_LNK" in html
