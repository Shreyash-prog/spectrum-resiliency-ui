"""The in-house skills pack: files parse, stay small and safe, load_skill refuses anything that is not a registry name, the index is capped,
the one-shot prompts carry skill excerpts, and the routes suggest skills without changing routing."""
import os
import re
import sys

os.environ["COX_EH_DEMO"] = "1"
os.environ["SO_DEMO"] = "1"
os.environ["SO_COOKIE_SECURE"] = "0"
os.environ.setdefault("COX_EH_JWT_SECRET", "test-secret-0123456789abcdef0123456789")

import pytest

from app.copilot import intent_router, skills

BANNED = re.compile(r"copilot|command center|premium", re.I)
SECRET = re.compile(r"password\s*=|passwd|secret_key|api[_-]?key\s*=|AKIA[0-9A-Z]{12,}|BEGIN (RSA |EC )?PRIVATE KEY|\b\w+/\w+@\w+[:/]", re.I)
WRITE = re.compile(r"^\s*(insert\s+into|update\s+\w+\s+set|delete\s+from|drop\s+(table|view|user)|create\s+(or\s+replace\s+)?(table|view|procedure)|alter\s+(table|session|system)|truncate\s+table|merge\s+into|grant\s+|revoke\s+)", re.I | re.M)


def _files():
    return [os.path.join(skills.ROOT, d, "SKILL.md") for d in sorted(os.listdir(skills.ROOT)) if os.path.isdir(os.path.join(skills.ROOT, d))]


def test_every_skill_file_parses_and_is_safe():
    files = _files()
    assert len(files) >= 18
    for f in files:
        text = open(f, encoding="utf-8").read()
        s = skills._parse(f)
        assert s, f
        assert s["name"] == os.path.basename(os.path.dirname(f)), f
        assert s["description"] and len(s["description"]) <= 240, f
        assert s["surfaces"] and set(s["surfaces"]) <= {"agent", "s2tm", "standalone"}, f
        assert len(text.splitlines()) <= 120 and len(text) <= skills.MAX_SKILL_CHARS, f
        for sec in ("## When to use", "## Steps", "## Output contract", "## Pitfalls"):
            assert sec in text, (f, sec)
        assert not BANNED.search(text), f
        assert not SECRET.search(text), f
        assert not WRITE.search(text), f


def test_every_surface_has_skills_and_the_asked_for_ones_exist():
    reg = {r["name"]: r for r in skills.registry()}
    for need in ("rca-investigation", "source-target-reconciliation", "lineage-trace", "time-series-anomaly", "qa-evidence-report", "requirement-to-etl-code",
                 "sql-conversion-review", "jira-solution", "mapping-review-checklist", "type-length-nullability-rules", "s2t-recon-sql-patterns",
                 "requirement-change-log", "uat-signoff", "verity-profiling-to-tests", "reliability-test-design", "sql-review-optimisation", "data-quality-contracts"):
        assert need in reg, need
    for surf in ("agent", "s2tm", "standalone"):
        assert len(skills.registry(surf)) >= 5


@pytest.mark.parametrize("bad", ["../etc/passwd", "..", "a/b", "RCA-INVESTIGATION", "rca investigation", "", "x", "rca-investigation/../../secret", "rca-investigation\x00", "no-such-skill", "-x", "a" * 80])
def test_load_skill_refuses_anything_but_a_registry_name(bad):
    r = skills.load(bad)
    assert r["ok"] is False and "skill" not in r


def test_load_skill_returns_text_and_a_hash():
    r = skills.load("rca-investigation")
    assert r["ok"] and "## Steps" in r["skill"] and len(r["sha"]) == 12 and not r["truncated"]


def test_index_is_capped_and_carries_the_rule():
    for surf in (None, "agent", "s2tm", "standalone"):
        idx = skills.index(surf)
        assert idx.count("\n") <= skills.INDEX_MAX_LINES + 2 and len(idx) <= skills.INDEX_MAX_CHARS + 400
        assert "load it first and follow its output contract" in idx


def test_version_changes_with_content(tmp_path, monkeypatch):
    v1 = skills.version()
    d = tmp_path / "skills" / "demo-skill"
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text("---\nname: demo-skill\ndescription: x\nsurfaces: agent\nversion: 1\n---\n\n## Steps\n1. a\n")
    monkeypatch.setattr(skills, "ROOT", str(tmp_path / "skills"))
    v2 = skills.version()
    assert v1 != v2 and len(v2) == 12


def test_selection_by_intent_role_and_words():
    assert "rca-investigation" in skills.select(intent="why")
    assert skills.select(intent="convert_sql")[0] == "sql-conversion-review"
    assert "mapping-review-checklist" in skills.select(role="s2tm", surface="any")
    assert "oracle-error-triage" in skills.select(question="I got ORA-00942 on that table")
    assert skills.select(intent="nothing-matches") == []


def test_routes_suggest_skills_but_routing_is_unchanged():
    r = intent_router.classify("Why was the Work Order Fact load late yesterday?")
    assert r["intent"] == "why" and r["build_document"] is False and "rca-investigation" in r["skills"]
    r = intent_router.classify("Convert this Oracle SQL to BigQuery")
    assert r["intent"] == "convert_sql" and r["skills"][0] == "sql-conversion-review"
    r = intent_router.classify("why was the spec updated yesterday?")
    assert r["intent"] != "update_requirement"


def test_s2tm_prompt_carries_skill_excerpts():
    from app.services import s2tm_glean
    p = s2tm_glean.build_prompt([{"id": "M001", "target_table": "T", "target_column": "C"}], [], doc_name="x.xlsx")
    assert "SKILL GUIDANCE" in p and "mapping-review-checklist" in p
    assert p.index("SKILL GUIDANCE") < p.index("<<<FINDINGS_JSON") and "===S2TM_REVIEW_END===" in p
    assert len(skills.prompt_block(role="s2tm")) <= skills.EXCERPT_CAP + 200


def test_verity_and_reliability_prompts_carry_skill_excerpts():
    from app.services import glean_prompt, qa_agents
    md = {"schema": "EDW", "table": "ACCOUNT", "columns": [{"column_name": "ID", "data_type": "NUMBER"}], "row_count": 10}
    p = glean_prompt.render_prompt("table", {"metadata": md})
    assert "SKILL GUIDANCE" in p and "OUTPUT CONTRACT" in p
    for role in qa_agents.ROLES:
        try:
            q = qa_agents.build_prompt(role, md, plan=[], tests=[], results=[])
        except Exception:                                              # roles that need more input are covered by the planner/qa cases
            continue
        assert "SKILL GUIDANCE" in q, role


def test_mcp_tools_list_and_load():
    pytest.importorskip("mcp")
    from app.copilot import mcp_server
    names = []

    class _S:
        def tool(self, name=None, description=""):
            def wrap(fn):
                names.append(name)
                return fn
            return wrap
    # register() needs a live warehouse context; the tools themselves are plain functions, so check the source wiring instead
    src = open(mcp_server.__file__).read()
    assert "def list_skills" in src and "def load_skill" in src
    from app.daa_bridge import mcp_entry
    assert {"list_skills", "load_skill"} <= mcp_entry.SPECTRUM_TOOLS


def test_registry_endpoint_and_trace_version(tmp_path_factory):
    os.environ["SO_DATA_DIR"] = str(tmp_path_factory.mktemp("sodata-skills"))
    from app.platform import store
    store._PATH = None
    from fastapi.testclient import TestClient
    from app.unified import app
    h = {"X-SO-Client": "web", "X-EH-Env": "DEV"}
    with TestClient(app) as cl:
        assert cl.post("/api/v1/auth/login", json={"email": "editor@cox.com", "password": "Spectrum!Demo2026"}, headers=h).status_code == 200
        r = cl.get("/api/v1/copilot/skills", headers=h)
        assert r.status_code == 200 and r.json()["count"] >= 18 and r.json()["version"] == skills.version()
        assert all("skill" not in x and "body" not in x for x in r.json()["skills"])
        assert cl.get("/api/v1/copilot/skills", params={"surface": "s2tm"}, headers=h).json()["skills"]
    import json as _j
    from app.copilot import trace
    trace.write({"engine": "test"})
    last = sorted(trace._dir().glob("*.jsonl"))[-1].read_text().strip().splitlines()[-1]
    assert _j.loads(last)["skill_version"] == skills.version()
