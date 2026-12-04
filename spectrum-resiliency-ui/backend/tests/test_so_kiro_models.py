"""The optional Kiro model picker and Auto router. Offline: no Kiro binary is needed for the table tests; the command-line tests use a
fake `kiro-cli` that only records its arguments. NOTHING here proves a real Kiro accepts `--model <id>` or these ids (they are unverified)."""
import json
import os
import stat

import pytest

LIVE = [{"id": i, "label": i, "credit_multiplier": None, "context": None, "verified": True}
        for i in ("auto", "claude-haiku-4.5", "claude-sonnet-4.5", "claude-opus-4.6", "claude-opus-4.6-1m")]


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    monkeypatch.setenv("SO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("SO_KIRO_ROOT", str(tmp_path / "kiro"))
    monkeypatch.delenv("SO_KIRO_MODEL", raising=False)
    monkeypatch.delenv("SO_KIRO_MODEL_PICK", raising=False)
    from app.platform import store
    store._PATH = None
    from app.copilot import kiro_models
    kiro_models.reset_tables_cache()


@pytest.fixture()
def km():
    from app.copilot import kiro_models
    kiro_models.forget_live("t@x.com")
    kiro_models.remember_live("t@x.com", LIVE)
    yield kiro_models
    kiro_models.forget_live("t@x.com")


def test_parse_models_tolerates_shapes(km):
    assert [m["id"] for m in km.parse_models('["auto", "claude-sonnet-4.5"]')] == ["auto", "claude-sonnet-4.5"]
    got = km.parse_models('banner\n{"models": [{"modelId": "m-1", "credit_multiplier": 0.4, "contextWindow": 200000}, {"name": "bad id!"}, {"id": "m-1"}]}')
    assert got == [{"id": "m-1", "label": "m-1", "credit_multiplier": 0.4, "context": 200000, "verified": True}]
    assert km.parse_models("not json") == [] and km.parse_models("") == []


def test_routing_table_cheapest_adequate_model(km):
    r = lambda **k: km.route(owner="t@x.com", **k)          # noqa: E731
    assert r(intent="lookup")["model"] == "claude-haiku-4.5" and r(intent="followup")["tier"] == "small"
    assert r(intent="changed")["model"] == "claude-sonnet-4.5"
    assert r(intent="why")["model"] == "claude-opus-4.6" and r(intent="report")["tier"] == "strong"
    assert r(intent="")["model"] == "claude-sonnet-4.5"
    assert r(intent="why", mode="fast")["tier"] == "standard" and r(intent="lookup", mode="fast")["tier"] == "small"
    assert r(intent="lookup", mode="deep")["tier"] == "standard" and r(intent="why", mode="deep")["tier"] == "strong"
    long = r(intent="lookup", prompt_chars=90000)
    assert long["tier"] == "long" and long["model"] == "claude-opus-4.6-1m"
    assert r(intent="why")["model"] != "claude-opus-4.6-1m"


def test_routing_respects_choice_and_falls_back(km):
    pick = km.route(intent="lookup", selected="claude-opus-4.6", owner="t@x.com")
    assert pick == {"model": "claude-opus-4.6", "tier": "chosen", "auto": False, "reason": "You chose this model"}
    gone = km.route(intent="lookup", selected="claude-retired-1", owner="t@x.com")
    assert gone["auto"] and gone["model"] == "claude-haiku-4.5" and "not in Kiro's list" in gone["reason"]
    km.forget_live("t@x.com")                                    # no live list: the configured list applies (this is the normal case on the server)
    assert km.route(intent="lookup", owner="t@x.com")["model"] == "claude-haiku-4.5"
    km.remember_live("t@x.com", [LIVE[0]])                       # only Auto listed: no model flag at all
    nothing = km.route(intent="why", owner="t@x.com")
    assert nothing["model"] == "" and "Kiro's own Auto" in nothing["reason"]


def test_routing_table_is_editable_in_config(tmp_path, monkeypatch, km):
    (tmp_path / "kiro_models.yaml").write_text("routing:\n  intent_tier:\n    lookup: strong\n  long_input_chars: 10\ntiers:\n  strong: {label: S, match: [sonnet], id: ''}\n")
    monkeypatch.setenv("COX_EH_CONFIG_DIR", str(tmp_path))
    km._CFG, km._CFG_MTIME = {}, 0.0
    try:
        assert km.route(intent="lookup", owner="t@x.com")["model"] == "claude-sonnet-4.5"
        assert km.route(intent="lookup", prompt_chars=11, owner="t@x.com")["tier"] == "long"
    finally:
        monkeypatch.undo()
        km._CFG, km._CFG_MTIME = {}, 0.0


def test_picker_is_off_by_default_and_marks_the_list_unverified(km):
    assert km.pick_enabled() is False
    assert km.pick_for_run("t@x.com", intent="why")["model"] == ""                  # off: nothing is picked, whatever the choice
    v = km.view("nobody@x.com")
    assert v["enabled"] is False and v["verified"] is False and "not verified" in v["note"] and v["selected"] == "auto"


def test_choice_is_stored_per_person_on_the_server(km, monkeypatch):
    monkeypatch.setenv("SO_KIRO_MODEL_PICK", "1")
    assert km.selected("a@x.com") == "auto"
    assert km.set_selected("a@x.com", "claude-opus-4.6") == "claude-opus-4.6"
    assert km.selected("a@x.com") == "claude-opus-4.6" and km.selected("b@x.com") == "auto"
    with pytest.raises(ValueError):
        km.set_selected("a@x.com", "not-a-listed-model")
    with pytest.raises(ValueError):
        km.set_selected("a@x.com", "../etc; rm")
    assert km.pick_for_run("a@x.com", intent="lookup")["model"] == "claude-opus-4.6"        # explicit choice wins over the table
    km.set_selected("a@x.com", "auto")
    assert km.pick_for_run("a@x.com", intent="lookup")["model"] == "claude-haiku-4.5"       # Auto: cheapest adequate


# ---------------------------------------------------------------- the command line (fake kiro-cli that records its arguments)
FAKE = '''#!/usr/bin/env python3
import json, sys
open("__LOG__", "a").write(json.dumps(sys.argv[1:]) + "\\n")
print("ok")
'''


@pytest.fixture()
def fake_cli(tmp_path, monkeypatch):
    f = tmp_path / "kiro-cli"
    f.write_text(FAKE.replace("__LOG__", str(tmp_path / "args.log")))
    f.chmod(f.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("SO_KIRO_BIN", str(f))
    return lambda: [json.loads(x) for x in (tmp_path / "args.log").read_text().splitlines()]


def _run(**kw):
    from app.copilot import kiro_cli
    evs = list(kiro_cli.stream_chat("ann@example.com", 7, "hello", lambda: False, **kw))
    assert evs[-1]["type"] == "done", evs
    return evs


def test_command_line_is_unchanged_when_the_picker_is_off(fake_cli):
    _run()
    assert fake_cli() == [["chat", "--no-interactive", "--trust-tools=", "hello"]]            # exactly today's command, no --model


def test_env_model_still_works_without_the_picker(fake_cli, monkeypatch):
    monkeypatch.setenv("SO_KIRO_MODEL", "claude-sonnet-4.5")
    _run()
    assert fake_cli() == [["chat", "--no-interactive", "--trust-tools=", "--model", "claude-sonnet-4.5", "hello"]]


def test_per_run_model_is_passed_and_replaces_the_env_model(fake_cli, monkeypatch):
    monkeypatch.setenv("SO_KIRO_MODEL", "claude-sonnet-4.5")
    _run(model="claude-opus-4.6")
    args = fake_cli()[0]
    assert args.count("--model") == 1 and args[args.index("--model") + 1] == "claude-opus-4.6" and args[-1] == "hello"
    _run(model="bad id; x")                                                                     # an unsafe id is never passed: the env value stays
    assert fake_cli()[1][fake_cli()[1].index("--model") + 1] == "claude-sonnet-4.5"
