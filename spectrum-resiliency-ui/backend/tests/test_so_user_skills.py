"""Your own skills as markdown files: the format parses into a real skill, size and secret checks, per-person ownership, team sharing, edit and delete,
and the Spectrum agent sees them (index line, /slug expansion)."""
import os

import pytest

os.environ["SO_DEMO"] = "1"
os.environ["COX_EH_DEMO"] = "1"
os.environ["SO_COOKIE_SECURE"] = "0"
os.environ.setdefault("COX_EH_JWT_SECRET", "test-secret-0123456789abcdef0123456789")
from fastapi.testclient import TestClient  # noqa: E402

PW = "Spectrum!Demo2026"
BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GOOD = """---
name: Weekly load check
description: Check last week's loads for a table and list anything late.
inputs: table:table, days:number=7
---
## Rules
- Only read; never suggest a write.
- Say which date column you used.
## Steps
1. Find the load timestamps of {{table}} over the last {{days}} days.
2. List days with no load.
"""


class _C:
    def __init__(self, cl, h):
        self.cl, self.h = cl, h

    def __getattr__(self, m):
        return lambda url, **kw: getattr(self.cl, m)(url, headers=self.h, **kw)


@pytest.fixture(scope="module")
def two(tmp_path_factory):
    import importlib
    names = ["daa.db", "daa.config", "daa.vault", "daa.sql_guard", "daa.claude_runner", "daa.documents", "daa.docmodel"]
    mods = [importlib.import_module(n) for n in names]
    saved = [(m, dict(vars(m))) for m in mods]
    os.environ["SO_DATA_DIR"] = str(tmp_path_factory.mktemp("sodata-skills"))
    os.environ["SO_LOGS_DIR"] = str(tmp_path_factory.mktemp("logs-skills"))
    os.environ["COX_EH_CONFIG_DIR"] = os.path.join(os.path.dirname(BACKEND), "config")
    from app.platform import store
    store._PATH = None
    from app.daa_bridge import store as daa_store, runtime
    daa_store._READY.clear()
    runtime._DONE["installed"] = False
    from app.unified import app
    with TestClient(app):
        def login(email):
            cl = TestClient(app)
            h = {"X-SO-Client": "web", "X-EH-Env": "DEV"}
            assert cl.post("/api/v1/auth/login", json={"email": email, "password": PW}, headers=h).status_code == 200
            h["X-CSRF-Token"] = cl.cookies.get("so_csrf")
            return _C(cl, h)
        yield login("editor@cox.com"), login("admin@cox.com")
    for m, d in saved:
        for k in [k for k in vars(m) if k not in d]:
            delattr(m, k)
        vars(m).update(d)
    from app.daa_bridge import uploads
    runtime._DONE["installed"] = False
    uploads._PATCHED["done"] = False


def test_parse_builds_inputs_rules_and_steps():
    from daa.skills import markdown
    d = markdown.parse(GOOD)
    assert d["slug"] == "weekly-load-check"
    assert [p["name"] for p in d["params"]] == ["table", "days"] and d["params"][1]["default"] == 7 and d["params"][1]["required"] is False
    assert len(d["steps"]) == 2 and "{{table}}" in d["steps"][0]["text"]
    assert [x["v"] for x in d["decisions"]][0].startswith("Only read")
    assert markdown.parse(markdown.render(d))["name"] == d["name"]            # round trip keeps the file


@pytest.mark.parametrize("text,frag", [
    ("", "empty"),
    ("no front matter\n1. a step", "front matter"),
    ("---\nname: x\n---\n1. step", "name"),
    ("---\nname: Ok name\n---\n1. step here", "description"),
    ("---\nname: Ok name\ndescription: d\n---\n", "Steps"),
    ("---\nname: Ok name\ndescription: d\n---\n1. use {{nope}} here", "nope"),
    ("---\nname: Ok name\ndescription: d\n---\n" + "\n".join(f"{i}. step number {i}" for i in range(1, 12)), "at most"),
    ("---\nname: Ok name\ndescription: d\n---\n1. connect with password=hunter2abc to db", "password"),
    ("---\nname: Ok name\ndescription: d\n---\n1. use api_key: abcd1234efgh5678", "key"),
    ("---\nname: Ok name\ndescription: d\n---\n1. key AKIAABCDEFGHIJKLMNOP", "AWS"),
    ("---\nname: Ok name\ndescription: d\n---\n1. scott/tiger123@proddb", "connection"),
    ("---\nname: Ok name\ndescription: d\n---\n1. " + "x" * 21000, "20 KB"),
])
def test_bad_files_are_refused_with_a_plain_sentence(text, frag):
    from daa.skills import markdown, model
    with pytest.raises(model.SkillError) as e:
        markdown.parse(text)
    assert frag.lower() in str(e.value).lower()


def test_plain_words_about_tokens_are_not_secrets():
    from daa.skills import markdown
    markdown.parse("---\nname: Ok name\ndescription: d\n---\n1. Explain the token: pagination rule and the password policy.")


def test_api_add_list_edit_share_delete_with_ownership(two):
    ed, ad = two
    r = ed.post("/api/v1/copilot/skills/mine", json={"markdown": GOOD})
    assert r.status_code == 200, r.text
    sk = r.json()
    assert sk["slug"] == "weekly-load-check" and sk["scope"] == "private" and sk["mine"] and "## Steps" in sk["markdown"]
    sid = sk["skill_id"]
    assert [s["slug"] for s in ed.get("/api/v1/copilot/skills/mine").json()["items"]] == ["weekly-load-check"]
    assert ad.get("/api/v1/copilot/skills/mine").json()["items"] == []                    # private: nobody else sees it
    assert ad.get(f"/api/v1/copilot/skills/mine/{sid}").status_code == 404
    assert ad.put(f"/api/v1/copilot/skills/mine/{sid}", json={"scope": "team"}).status_code == 404
    assert ad.delete(f"/api/v1/copilot/skills/mine/{sid}").status_code == 404
    assert ed.post("/api/v1/copilot/skills/mine", json={"markdown": GOOD.replace("password", "x") + "\npassword=abcdefgh"}).status_code == 422
    r = ed.put(f"/api/v1/copilot/skills/mine/{sid}", json={"markdown": GOOD.replace("days:number=7", "days:number=14"), "scope": "team"})
    assert r.status_code == 200 and r.json()["scope"] == "team" and "days:number=14" in r.json()["markdown"]
    seen = ad.get("/api/v1/copilot/skills/mine").json()["items"]
    assert [s["slug"] for s in seen] == ["weekly-load-check"] and seen[0]["mine"] is False
    assert ad.put(f"/api/v1/copilot/skills/mine/{sid}", json={"markdown": GOOD}).status_code == 404       # a teammate cannot edit it
    assert ed.put(f"/api/v1/copilot/skills/mine/{sid}", json={"scope": "standard"}).status_code == 422
    # the agent sees it
    from app.copilot import user_skills
    assert "weekly-load-check" in user_skills.index_lines("editor@cox.com", "DEV")
    q = user_skills.expand_slash("/weekly-load-check table=CHARTER.ACCOUNT", "editor@cox.com", "DEV")
    assert "Only read" in q and "table=CHARTER.ACCOUNT" in q
    assert user_skills.expand_slash("/nothing-here x", "editor@cox.com", "DEV") == "/nothing-here x"
    assert user_skills.expand_slash("what is up", "editor@cox.com", "DEV") == "what is up"
    # the DAA /slug finds it too
    from daa.skills import invoke
    from app.daa_bridge import runtime
    uid = runtime.provision_user("editor@cox.com")
    hit = invoke.detect("/weekly-load-check table=CHARTER.ACCOUNT", uid, runtime.target_for("DEV", None))
    assert hit and hit["skill"]["slug"] == "weekly-load-check"
    assert ed.delete(f"/api/v1/copilot/skills/mine/{sid}").json() == {"ok": True}
    assert ed.get("/api/v1/copilot/skills/mine").json()["items"] == [] and ad.get("/api/v1/copilot/skills/mine").json()["items"] == []
    assert user_skills.index_lines("editor@cox.com", "DEV") == ""


def test_agent_tools_and_prompt_see_user_skills(two):
    ed, _ad = two
    sid = ed.post("/api/v1/copilot/skills/mine", json={"markdown": GOOD}).json()["skill_id"]
    from app.copilot import claude_direct
    note = claude_direct._skills_note({"actor": "editor@cox.com", "env": "DEV"})
    assert "weekly-load-check" in note
    p = claude_direct.build_prompt("/weekly-load-check table=A.B", {"actor": "editor@cox.com", "env": "DEV"}, facts=[], page={})
    assert "Only read" in p and "Question:" in p
    assert "/weekly-load-check" not in claude_direct.build_prompt("hello", {"actor": "editor@cox.com", "env": "DEV"}, facts=[], page={})
    assert ed.delete(f"/api/v1/copilot/skills/mine/{sid}").status_code == 200
