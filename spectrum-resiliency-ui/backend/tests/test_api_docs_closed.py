"""The interactive API docs (/docs, /redoc, /openapi.json) list every route and schema: closed on a live server, open in demo or with SO_API_DOCS=1 (QA D-12)."""
import os

os.environ["COX_EH_DEMO"] = "1"
os.environ.setdefault("COX_EH_JWT_SECRET", "test-secret-0123456789abcdef0123456789")


def test_docs_are_closed_on_a_live_server_and_open_when_asked(monkeypatch):
    from app import main
    for v in ("COX_EH_DEMO", "SO_DEMO", "SO_API_DOCS"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setattr(main, "is_demo", lambda: False)
    assert main._docs_open() is False
    monkeypatch.setenv("SO_API_DOCS", "1")
    assert main._docs_open() is True
    monkeypatch.delenv("SO_API_DOCS")
    monkeypatch.setattr(main, "is_demo", lambda: True)
    assert main._docs_open() is True


def test_anonymous_cannot_read_the_schema_when_docs_are_closed():
    import subprocess, sys
    code = ("import os; os.environ.pop('COX_EH_DEMO', None); os.environ.pop('SO_DEMO', None); os.environ['COX_EH_CONFIG_DIR']='../config'; "
            "os.environ['COX_EH_JWT_SECRET']='test-secret-0123456789abcdef0123456789'; from app import main; "
            "print(main.app.openapi_url, main.app.docs_url, main.app.redoc_url)")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=os.path.dirname(os.path.dirname(__file__)), timeout=120).stdout.strip().splitlines()[-1]
    assert out == "None None None"
