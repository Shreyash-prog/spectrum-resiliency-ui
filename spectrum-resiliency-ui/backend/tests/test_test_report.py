"""Test report (Verity + S2TM): counting, grouping, ordering, HTML safety, size, every format, and a browser check."""
from __future__ import annotations

import io
import os
import re
import zipfile

import pytest

os.environ["COX_EH_DEMO"] = "1"
os.environ.setdefault("COX_EH_JWT_SECRET", "test-secret-0123456789abcdef0123456789")
from fastapi.testclient import TestClient  # noqa: E402

from app.services import test_report as tr

@pytest.fixture(scope="module")
def c(tmp_path_factory):
    os.environ["SO_DATA_DIR"] = str(tmp_path_factory.mktemp("sodata-testreport"))
    os.environ["SO_COOKIE_SECURE"] = "0"
    from app.platform import store
    store._PATH = None
    from app.unified import app
    with TestClient(app) as cl:
        h = {"X-SO-Client": "web", "X-EH-Env": "DEV"}
        r = cl.post("/api/v1/auth/login", json={"email": "admin@cox.com", "password": "Spectrum!Demo2026"}, headers=h)
        assert r.status_code == 200, r.text
        cl.headers.update({**h, "X-CSRF-Token": cl.cookies.get("so_csrf")})
        yield cl


CATS = ["null_check", "uniqueness", "referential", "format", "range", "business_rule"]


def _entry(i: int, status: str, cat: str, sev: str = "medium", **kw):
    e = {"id": f"T{i:03d}", "title": f"Check {cat} on column C{i}", "category": cat, "severity": sev, "status": status, "expected": "0 rows",
         "observed": "0 rows" if status == "pass" else f"{i + 2} rows violate the rule", "observed_value": 0 if status == "pass" else i + 2,
         "rows_returned": 0 if status == "pass" else i + 2, "runtime_ms": 40 + i, "sql": f"SELECT C{i} FROM SALES.ACCOUNTS WHERE C{i} IS NULL -- {cat}",
         "sample": {"columns": ["ACCOUNT_ID", f"C{i}"], "rows": [{"ACCOUNT_ID": 100 + i, f"C{i}": None}]} if status != "pass" else {"columns": [], "rows": []},
         "about": {"kind": cat.replace("_", " "), "checks": f"Looks for {cat} problems in C{i}.", "matters": "Bad values break reports.", "read": "0 rows means clean."}, "error": None}
    e.update(kw)
    return e


def verity_run(passed=23, failed=8):
    entries = [_entry(i, "pass", CATS[i % 6]) for i in range(passed)]
    sev = ["critical", "high", "medium", "low"]
    entries += [_entry(100 + i, "fail", CATS[i % 6], sev[i % 4]) for i in range(failed)]
    return {"opts": {"env": "DEV", "schema": "SALES", "table": "ACCOUNTS", "connection": "dev-readonly"}, "rounds": 2, "startedAt": 1_700_000_000_000, "finishedAt": 1_700_000_300_000,
            "entries": entries, "areas": [{"id": "A1", "title": "Missing values", "category": "null_check", "required": True, "columns": ["C1"], "covered_by": ["T000", "T100"]},
                                          {"id": "A2", "title": "Keys", "category": "uniqueness", "required": True, "columns": ["ID"], "covered_by": []}],
            "validation": [{"id": "T999", "status": "repair", "issues": ["table X does not exist"], "sql": "SELECT * FROM X"}],
            "verdicts": {"T100": {"verdict": "keep", "reason": "Real defect."}}, "issues": [],
            "forecast": {"drift": [{"column": "STATUS", "metric": "nulls", "current_pct": 4.5, "threshold_pct": 5, "risk": "high", "days_to_threshold": 6, "slope_pct_per_day": 0.1, "median_pct": 4.0, "projected_pct": 5.1, "series": [{"day": "2026-01-01", "pct": 4.0}, {"day": "2026-01-02", "pct": 4.5}]}]},
            "events": [{"from": "planner", "to": "tester", "text": "Planned"}]}


def s2tm_run():
    ents = [_entry(i, "pass" if i % 3 else "fail", "reconciliation", "high", target="DW.ACCOUNT", source="STG.ACCOUNT") for i in range(6)]
    ents.append(_entry(9, "error", "reconciliation", error="ORA-00942: table or view does not exist", target="DW.PARTY"))
    return {"doc": {"name": "Mapping v3.xlsx"}, "rows": [{"target_schema": "DW", "target_table": "ACCOUNT"}, {"target_schema": "DW", "target_table": "PARTY"}],
            "findings": [{"id": "F1", "severity": "high", "type": "type", "where": "Sheet1 row 4", "target": "DW.ACCOUNT", "message": "Length differs", "recommendation": "Widen", "state": "resolved"},
                         {"id": "F2", "severity": "low", "type": "name", "where": "Sheet1 row 9", "target": "DW.PARTY", "message": "Odd name", "recommendation": "Rename", "status": "dismissed", "reason": "By design"}],
            "entries": ents, "approval": {"count": 7, "by": "a@b.c", "at": "2026-01-01", "env": "DEV", "links": {"PARTY": "PARTY_LNK"}}, "removed": ["DW.OLD"],
            "glean": {"discrepancies": [{"message": "Maybe", "verified": False, "why_unverified": "no row cited"}]}}


# ---------------------------------------------------------------- counting and structure
def test_kpi_counts_match_the_uploaded_shape():
    r = tr.from_verity(verity_run())
    c = r["counts"]
    assert (c["passed"], c["failed"], c["error"], c["sent_back"]) == (23, 8, 0, 1)
    assert c["total"] == 32 and c["ran"] == 31 and c["rate"] == round(100 * 23 / 31, 1)
    assert r["verdict"] == "23 of 32 tests passed; 9 need attention."


def test_all_passed_verdict():
    r = tr.from_verity(verity_run(5, 0) | {"validation": []})
    assert r["verdict"] == "All 5 tests passed." and r["tone"] == "good"


def test_failed_groups_are_ordered_by_severity_and_errors_get_hints():
    r = tr.from_verity(verity_run())
    first = r["groups"]["failed"][0]["items"][0]
    assert first["severity"] == "critical"
    sevs = [min(tr.SEV_ORDER[i["severity"]] for i in g["items"]) for g in r["groups"]["failed"]]
    assert sevs == sorted(sevs)
    sent = r["groups"]["errors"][0]["items"][0]
    assert sent["status"] == "sent_back" and "table X" in sent["actual"]
    s = tr.from_s2tm(s2tm_run())
    err = next(x for x in s["scenarios"] if x["status"] == "error")
    assert "not found" in err["cause"] and err["next"]


def test_s2tm_review_and_tiles():
    r = tr.from_s2tm(s2tm_run())
    assert r["review"]["states"] == {"open": 0, "resolved": 1, "dismissed": 1}
    assert r["tables_tile"] == {"reachable": 2, "total": 2}
    assert any("DW.OLD" in n for n in r["notes"]) and any("could not be verified" in n for n in r["notes"])
    page = tr.render(r, "html")[0].decode()
    assert "Requirement review findings" in page and "By design" in page and "2 of 2" in page


def test_issues_show_only_when_something_did_not_finish():
    assert "Some steps did not finish" not in tr.render(tr.from_verity(verity_run()), "html")[0].decode()
    run = verity_run() | {"issues": ["Forecaster stopped: timeout"]}
    assert "Some steps did not finish" in tr.render(tr.from_verity(run), "html")[0].decode()


# ---------------------------------------------------------------- HTML safety and size
def test_html_is_safe_self_contained_and_escaped():
    run = verity_run()
    run["entries"][0]["title"] = "</script><img src=x onerror=alert(1)>"
    run["entries"][0]["sql"] = "SELECT '</script><script>alert(2)</script>' FROM DUAL"
    body, media, name = tr.render(tr.from_verity(run), "html")
    page = body.decode()
    assert media.startswith("text/html") and name.endswith(".html")
    assert "<img src=x" not in page and "alert(2)</script>" not in page
    m = re.search(r'Content-Security-Policy" content="([^"]+)"', page)
    assert m and "default-src 'none'" in m.group(1) and "unsafe-inline'; font-src" in m.group(1)
    nonce = re.search(r"nonce-([\w-]+)", m.group(1)).group(1)
    assert all(f'nonce="{nonce}"' in t for t in re.findall(r"<script[^>]*>", page))
    assert not re.search(r'(?:src|href)=["\']https?://', page)
    for pal in __import__("daa.render.palettes", fromlist=["x"]).PALETTES:
        assert pal["id"] != "violet"


def test_anchors_and_filters_exist():
    page = tr.render(tr.from_verity(verity_run()), "html")[0].decode()
    for a in ("summary", "passed", "failed", "errors", "coverage", "details"):
        assert f'id="{a}"' in page and f'href="#{a}"' in page
    assert page.count('<details class="sc"') == 32
    assert re.search(r'id="t-T100"[^>]* open', page)                  # failed cards open by default
    assert not re.search(r'id="t-T000"[^>]* open', page)              # passed cards closed


def test_200_scenarios_stay_small_and_fast():
    run = verity_run(150, 50)
    import time
    t0 = time.time()
    body = tr.render(tr.from_verity(run), "html")[0]
    assert time.time() - t0 < 5
    assert len(body) < 4_500_000, len(body)


# ---------------------------------------------------------------- every format opens
@pytest.mark.parametrize("fmt", ["xlsx", "pptx", "docx", "pdf"])
def test_office_formats_open(c, fmt):
    body, media, name = tr.render(tr.from_verity(verity_run()), fmt)
    assert name.endswith(fmt) and len(body) < 2_500_000
    if fmt == "pdf":
        assert body[:5] == b"%PDF-"
        return
    z = zipfile.ZipFile(io.BytesIO(body))
    assert z.testzip() is None
    if fmt == "xlsx":
        import openpyxl
        wb = openpyxl.load_workbook(io.BytesIO(body))
        assert {"Passed", "Failed", "Errors"} <= set(wb.sheetnames)
        ws = wb["Failed"]
        assert [c.value for c in ws[1]][:8] == ["ID", "Category", "Intent", "SQL", "Expected", "Actual", "Status", "Duration (ms)"]
        assert ws.max_row == 9
        assert any(n.startswith("xl/charts/") for n in z.namelist())
    if fmt == "pptx":
        from pptx import Presentation
        p = Presentation(io.BytesIO(body))
        assert len(p.slides) >= 3
    if fmt == "docx":
        import docx
        d = docx.Document(io.BytesIO(body))
        assert "Failed scenarios" in "\n".join(x.text for x in d.paragraphs)


def test_unknown_format_is_refused():
    from daa.render import export_model
    with pytest.raises(export_model.ExportError):
        tr.render(tr.from_verity(verity_run()), "exe")


# ---------------------------------------------------------------- the routes
def test_routes_default_to_new_layout_and_keep_classic(c):
    r = c.post("/api/v1/verity/report?fmt=html", json=verity_run())
    assert r.status_code == 200, r.text
    assert b"Failed scenarios" in r.content
    old = c.post("/api/v1/verity/report?fmt=html&layout=classic", json=verity_run())
    assert old.status_code == 200 and b"Failed scenarios" not in old.content
    assert c.post("/api/v1/verity/report?fmt=docx", json=verity_run()).status_code == 200
    s = c.post("/api/v1/s2tm/report?fmt=html", json=s2tm_run())
    assert s.status_code == 200 and b"Requirement review findings" in s.content
    assert c.post("/api/v1/s2tm/report?fmt=xlsx&layout=classic", json=s2tm_run()).status_code == 200


# ---------------------------------------------------------------- real browser
def test_browser_interactions(tmp_path):
    pw = pytest.importorskip("playwright.sync_api")
    f = tmp_path / "r.html"
    f.write_bytes(tr.render(tr.from_verity(verity_run()), "html")[0])
    with pw.sync_playwright() as p:
        try:
            exe = "/opt/pw-browsers/chromium"
            b = p.chromium.launch(executable_path=exe, args=["--no-sandbox"]) if os.path.exists(exe) else p.chromium.launch()
        except Exception:                                                                  # noqa: BLE001
            pytest.skip("no chromium")
        pg = b.new_page(viewport={"width": 1280, "height": 900})
        errs, reqs = [], []
        pg.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.on("request", lambda q: reqs.append(q.url) if not q.url.startswith(("file:", "data:")) else None)
        pg.goto(f.as_uri())
        pg.wait_for_selector("html[data-ready]")
        assert pg.locator("#cv-out canvas").count() == 1
        pg.fill("#q", "C101")
        assert pg.locator("details.sc:not(.hide)").count() == 1
        pg.fill("#q", "")
        pg.click('.kpi[data-k="failed"]')
        assert pg.locator("details.sc:not(.hide)").count() == 8
        pg.click("#showing .clr")
        assert pg.locator("details.sc:not(.hide)").count() == 32
        box = pg.locator("#cv-out").bounding_box()
        pg.mouse.click(box["x"] + box["width"] * 0.5 + box["width"] * 0.2, box["y"] + box["height"] * 0.45)   # a ring slice
        pg.wait_for_timeout(400)
        pg.click("#theme")
        assert pg.evaluate("document.documentElement.getAttribute('data-theme')") == "dark"
        pg.select_option("#pal", index=1)
        assert pg.locator("details.sc:not(.hide)").count() in (8, 23, 32, 1)
        assert not errs, errs
        assert not reqs, reqs
        b.close()
