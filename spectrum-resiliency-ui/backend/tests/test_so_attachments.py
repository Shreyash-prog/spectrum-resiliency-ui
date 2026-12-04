"""Attachments of any kind, pasted screenshots, zips; reading them; ownership; edit-and-resend (rewind)."""
import io
import os
import zipfile

import pytest

os.environ["SO_DEMO"] = "1"
os.environ["COX_EH_DEMO"] = "1"
os.environ["SO_COOKIE_SECURE"] = "0"
PW = "Spectrum!Demo2026"


@pytest.fixture(scope="module", autouse=True)
def _restore_daa_modules():
    """The bridge patches the DAA's modules process-wide; put them back so the DAA's own tests see the originals."""
    import importlib
    mods = [importlib.import_module(n) for n in ["daa.db", "daa.config", "daa.vault", "daa.sql_guard", "daa.claude_runner", "daa.documents", "daa.docmodel"]]
    saved = [(m, dict(vars(m))) for m in mods]
    yield
    for m, d in saved:
        for k in [k for k in vars(m) if k not in d]:
            delattr(m, k)
        vars(m).update(d)
    from app.daa_bridge import runtime, uploads
    runtime._DONE["installed"] = False
    uploads._PATCHED["done"] = False


@pytest.fixture(scope="module")
def web(tmp_path_factory):
    os.environ["SO_DATA_DIR"] = str(tmp_path_factory.mktemp("sodata-att"))
    os.environ["SO_LOGS_DIR"] = str(tmp_path_factory.mktemp("logs-att"))
    from fastapi.testclient import TestClient
    from app.platform import store
    store._PATH = None
    from app.unified import app
    from app.daa_bridge import runtime, store as dstore
    dstore._READY.clear()
    with TestClient(app) as c:
        runtime.install(force=True)

        def login(email):
            cl = TestClient(app)
            h = {"X-SO-Client": "web", "X-EH-Env": "DEV"}
            assert cl.post("/api/v1/auth/login", json={"email": email, "password": PW}, headers=h).status_code == 200
            h["X-CSRF-Token"] = cl.cookies.get("so_csrf")
            return cl, h
        yield login


def png() -> bytes:
    from PIL import Image
    b = io.BytesIO()
    Image.new("RGB", (40, 30), (120, 140, 250)).save(b, "PNG")
    return b.getvalue()


def up(web_login, email, files, cid=None):
    c, h = web_login(email)
    data = {"conversation_id": str(cid)} if cid else {}
    return c, h, c.post("/api/v1/copilot/attachments", files=[("files", f) for f in files], data=data, headers=h)


def test_many_kinds_are_read_or_honestly_flagged(web):
    from docx import Document
    from openpyxl import Workbook
    from pptx import Presentation
    d = io.BytesIO(); doc = Document(); doc.add_paragraph("Quarterly churn rose in the west region"); doc.save(d)
    x = io.BytesIO(); wb = Workbook(); wb.active.append(["region", "churn"]); wb.active.append(["west", 7]); wb.save(x)
    p = io.BytesIO(); pr = Presentation(); s = pr.slides.add_slide(pr.slide_layouts[5]); s.shapes.title.text = "Roadmap Q3"; pr.save(p)
    files = [("notes.txt", b"hello analyst", "text/plain"), ("report.docx", d.getvalue(), "application/octet-stream"), ("data.xlsx", x.getvalue(), "application/octet-stream"),
             ("deck.pptx", p.getvalue(), "application/octet-stream"), ("app.conf", b"[db]\nhost=example\nport=1521\n", "application/octet-stream"),
             ("mail.eml", b"From: a@x.com\nTo: b@x.com\nSubject: Outage\n\nThe load failed at 03:10.", "message/rfc822"),
             ("shot.png", png(), "image/png"), ("blob.bin", bytes(range(256)) * 8, "application/octet-stream")]
    c, h, r = up(web, "editor@cox.com", files)
    assert r.status_code == 200, r.text
    got = {d["name"]: d for d in r.json()["documents"]}
    assert r.json()["conversation_id"] > 0
    for name in ("notes.txt", "report.docx", "data.xlsx", "deck.pptx", "app.conf", "mail.eml"):
        assert got[name]["readable"] and got[name]["status"] == "READY", (name, got[name])
    assert got["shot.png"]["image"] and got["shot.png"]["readable"]
    assert not got["blob.bin"]["readable"] and "can't be read" in got["blob.bin"]["status_text"], (got["blob.bin"]["status"], got["blob.bin"]["chars"])
    assert got["deck.pptx"]["kind"] == "PowerPoint" and got["data.xlsx"]["kind"] == "Excel"


def test_zip_becomes_one_document_per_member_and_limits_hold(web):
    z = io.BytesIO()
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("a.txt", "alpha"); zf.writestr("sub/b.csv", "k,v\n1,2\n")
    c, h, r = up(web, "editor@cox.com", [("bundle.zip", z.getvalue(), "application/zip")])
    names = sorted(d["name"] for d in r.json()["documents"])
    assert len(names) == 2 and any(n.endswith("a.txt") for n in names) and any(n.endswith("b.csv") for n in names)
    c, h, r = up(web, "editor@cox.com", [("empty.txt", b"", "text/plain")])
    assert r.status_code == 400 and "empty" in r.json()["detail"].lower()
    many = [(f"f{i}.txt", b"x", "text/plain") for i in range(12)]
    c, h, r = up(web, "editor@cox.com", many)
    assert r.status_code == 400 and "At most" in r.json()["detail"]


def test_only_the_owner_can_read_or_delete(web):
    c, h, r = up(web, "editor@cox.com", [("mine.txt", b"private contents", "text/plain")])
    doc = r.json()["documents"][0]["doc_id"]
    assert c.get(f"/api/v1/copilot/attachments/{doc}", headers=h).status_code == 200
    other, oh = web("viewer@cox.com")
    assert other.get(f"/api/v1/copilot/attachments/{doc}", headers=oh).status_code == 404
    assert other.delete(f"/api/v1/copilot/attachments/{doc}", headers=oh).status_code == 404
    assert c.delete(f"/api/v1/copilot/attachments/{doc}", headers=h).json() == {"ok": True}
    assert c.get(f"/api/v1/copilot/attachments/{doc}", headers=h).status_code == 404


def test_ask_carries_attachments_and_rejects_foreign_ones(web):
    c, h, r = up(web, "editor@cox.com", [("facts.txt", b"The contact dictionary loads at 03:00.", "text/plain")])
    cid, doc = r.json()["conversation_id"], r.json()["documents"][0]["doc_id"]
    resp = c.post("/api/v1/copilot/ask", json={"question": "what does the file say?", "conversation_id": cid, "context": {"attachments": [doc]}}, headers=h)
    assert resp.status_code == 200
    first = [l for l in resp.text.splitlines() if l.startswith("data: ")][:3]
    assert any('"attachments"' in l and "facts.txt" in l and '"user_message_id"' in l for l in first)
    conv = c.get(f"/api/v1/copilot/conversations/{cid}", headers=h).json()
    assert conv["title"].startswith("what does the file say")                       # a chat started by attaching takes its title from the question
    um = next(m for m in conv["messages"] if m["role"] == "user")
    assert um["payload"]["attachments"][0]["name"] == "facts.txt"
    other, oh = web("viewer@cox.com")
    bad = other.post("/api/v1/copilot/ask", json={"question": "x", "context": {"attachments": [doc]}}, headers=oh)
    assert bad.status_code in (400, 404)


def test_rewind_drops_the_question_and_everything_after(web):
    import time
    c, h = web("editor@cox.com")
    r1 = c.post("/api/v1/copilot/ask", json={"question": "how many products are late?"}, headers=h)
    cid = [l for l in r1.text.splitlines() if '"conversation_id"' in l][0]
    import json
    cid = json.loads(cid[6:])["conversation_id"]
    time.sleep(0.5)
    c.post("/api/v1/copilot/ask", json={"question": "and failed?", "conversation_id": cid}, headers=h)
    time.sleep(0.5)
    msgs = c.get(f"/api/v1/copilot/conversations/{cid}", headers=h).json()["messages"]
    users = [m for m in msgs if m["role"] == "user"]
    assert len(users) == 2
    second = users[1]["message_id"]
    assert c.post(f"/api/v1/copilot/conversations/{cid}/rewind", json={"message_id": second}, headers=h).json()["ok"]
    after = c.get(f"/api/v1/copilot/conversations/{cid}", headers=h).json()["messages"]
    assert [m["content"] for m in after if m["role"] == "user"] == ["how many products are late?"] and all(m["message_id"] < second for m in after)
    other, oh = web("viewer@cox.com")
    assert other.post(f"/api/v1/copilot/conversations/{cid}/rewind", json={"message_id": second}, headers=oh).status_code == 404
    bad = c.post(f"/api/v1/copilot/conversations/{cid}/rewind", json={"message_id": after[-1]["message_id"] if after[-1]["role"] == "assistant" else 999999}, headers=h)
    assert bad.status_code == 404


def test_total_size_of_one_upload_is_bounded(web, monkeypatch):
    monkeypatch.setenv("SO_UPLOAD_MAX_TOTAL_MB", "1")
    blob = b"a" * 700_000
    c, h, r = up(web, "editor@cox.com", [("one.txt", blob, "text/plain"), ("two.txt", blob, "text/plain")])
    assert r.status_code == 400 and "add up to more than 1 MB" in r.json()["detail"]
