"""A run that ends in an error still records what it used, closes its open steps and says what happened in plain words; create_file tells the truth about the file."""
import json
import pathlib
import stat

import pytest

from daa import claude_runner, filegen, vault
from daa.usage_meter import UsageMeter
from conftest import make_config

FAKE = r'''#!/usr/bin/env python3
import json, os, sys
mode = open(os.path.join(os.path.dirname(os.path.abspath(sys.argv[0])), "fake_mode")).read().strip()
def out(d): print(json.dumps(d), flush=True)
out({"type": "system", "subtype": "init", "session_id": "sess-1", "mcp_servers": [{"name": "oracle", "status": "connected"}]})
out({"type": "assistant", "message": {"id": "m1", "usage": {"input_tokens": 4000, "output_tokens": 120, "cache_read_input_tokens": 9000},
                                       "content": [{"type": "text", "text": "Found so far: 3 checks failed."}]}})
out({"type": "assistant", "message": {"id": "m2", "usage": {"input_tokens": 5000, "output_tokens": 300},
                                       "content": [{"type": "tool_use", "id": "t9", "name": "mcp__oracle__run_query", "input": {"sql": "SELECT 2", "purpose": "p"}}]}})
if mode == "die":
    sys.exit(7)                                            # the CLI dies: no tool result, no `result` event, no usage summary
out({"type": "result", "subtype": "success", "is_error": False, "session_id": "sess-1", "usage": {"input_tokens": 9000, "output_tokens": 500}, "total_cost_usd": 0.05, "result": "done"})
'''


@pytest.fixture
def rig(tmp_path, monkeypatch):
    cfg = make_config(tmp_path, keepalive_sec=1, idle_timeout_sec=5, question_timeout_sec=60, critique_enabled=False)
    fake = tmp_path / "claude"
    fake.write_text(FAKE)
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    cfg.settings.claude_bin = str(fake)
    saved = []
    monkeypatch.setattr(vault, "load_token", lambda uid: "sk-ant-oat01-" + "x" * 40)
    monkeypatch.setattr(vault, "mark_token_ok", lambda uid: None)
    monkeypatch.setattr(claude_runner, "check_daily_budget", lambda uid: None)
    monkeypatch.setattr(claude_runner, "build_append_prompt", lambda t, sw="": "PROMPT")
    monkeypatch.setattr(claude_runner, "_save_message", lambda *a, **k: saved.append((a, k)) or len(saved))
    monkeypatch.setattr(claude_runner, "_maybe_title", lambda c, q, **kw: None)
    monkeypatch.setattr(claude_runner, "_compose_prompt", lambda *a, **k: "Q")

    class FakeCtx:
        def __enter__(self): return object()
        def __exit__(self, *a): return False
    from daa import db
    monkeypatch.setattr(db, "app_conn", lambda: FakeCtx())
    monkeypatch.setattr(db, "execute", lambda c, s, p=None: 1)
    return cfg, saved


def run(mode):
    cfg = claude_runner.get_config()
    (pathlib.Path(cfg.settings.claude_bin).parent / "fake_mode").write_text(mode)
    return list(claude_runner.run_question(1, 5, cfg.target("UAT", "EDW"), "q", None))


def test_the_meter_keeps_a_running_total_and_the_result_replaces_it():
    m = UsageMeter()
    m.feed({"type": "stream_event", "event": {"type": "message_start", "message": {"id": "a", "usage": {"input_tokens": 100, "output_tokens": 1}}}})
    m.feed({"type": "stream_event", "event": {"type": "message_delta", "usage": {"output_tokens": 40}}})
    m.feed({"type": "assistant", "message": {"id": "a", "usage": {"input_tokens": 100, "output_tokens": 40}}})          # the same message again: not counted twice
    m.feed({"type": "assistant", "message": {"id": "b", "usage": {"input_tokens": 200, "output_tokens": 10, "cache_read_input_tokens": 50}}})
    assert m.totals() == {"input_tokens": 300, "output_tokens": 50, "cache_read_input_tokens": 50} and m.any()
    m.feed({"type": "result", "usage": {"input_tokens": 310, "output_tokens": 55}, "total_cost_usd": 0.02})
    m.feed({"type": "assistant", "message": {"id": "c", "usage": {"input_tokens": 7, "output_tokens": 3}}})            # a second process that dies before its result
    assert m.totals() == {"input_tokens": 317, "output_tokens": 58} and m.cost_usd == 0.02


def test_a_cli_that_dies_after_reporting_usage_is_recorded_with_those_tokens(rig):
    cfg, saved = rig
    events = run("die")
    done = [e for e in events if e["type"] == "done"][-1]
    assert done["usage"]["input_tokens"] == 9000 and done["usage"]["output_tokens"] == 420 and done["usage"]["cache_read_input_tokens"] == 9000
    assert done["usage_from_stream"] is True and done["ended"] == "error" and done["partial"] is True
    closed = [e for e in events if e["type"] == "tool_result" and e.get("interrupted")]
    assert closed and closed[0]["id"] == "t9" and closed[0]["ok"] is False                      # the step that never returned is closed, not left running
    assert saved and saved[-1][1]["input_tokens"] == 9000                                       # the answer so far is stored with its tokens
    assert any(e["type"] == "usage" and e["reason"] == "live" and e["usage"]["input_tokens"] == 9000 for e in events)    # the running total travels while the run goes on


def test_a_crash_inside_the_runner_reports_usage_closes_steps_and_speaks_plainly(rig, monkeypatch):
    cfg, saved = rig

    def boom(cmd, env, workdir, s, flag, time_cap, started, tr, final_text_parts, stderr_lines, st):
        for line in ('{"type": "assistant", "message": {"id": "m1", "usage": {"input_tokens": 700, "output_tokens": 30}, "content": [{"type": "tool_use", "id": "t1", "name": "mcp__oracle__extract", "input": {}}]}}',):
            yield from tr.feed(line)
        raise FileNotFoundError(2, "No such file or directory", "/data/users/u2/work")
    monkeypatch.setattr(claude_runner, "_run_process", boom)
    events = run("ok")
    kinds = [e["type"] for e in events]
    assert "done" not in kinds
    use = [e for e in events if e["type"] == "usage"][-1]
    assert use["usage"] == {"input_tokens": 700, "output_tokens": 30} and use["reason"] == "error" and events.index(use) < kinds.index("error")
    err = [e for e in events if e["type"] == "error"][-1]["text"]
    assert "working folder" in err and "FileNotFoundError" not in err and "Unexpected error" not in err and "/data/users" not in err
    assert any(e["type"] == "tool_result" and e.get("interrupted") and e["id"] == "t1" for e in events)


def test_plain_error_never_shows_an_exception_name():
    from daa.runs import plain_error
    for exc in (FileNotFoundError("x"), PermissionError("x"), MemoryError(), TimeoutError(), OSError("x"), KeyError("k"), RuntimeError("boom")):
        t = plain_error(exc)
        assert type(exc).__name__ not in t and t.startswith("The run stopped because") and "ask again" in t


def test_create_file_returns_what_was_really_written(cfg, tmp_path, monkeypatch):
    from daa import db
    ids = iter(range(1, 50))

    class Ctx:
        def __enter__(self): return object()
        def __exit__(self, *a): return False
    monkeypatch.setattr(db, "app_conn", lambda: Ctx())
    monkeypatch.setattr(db, "insert_returning_id", lambda *a, **k: next(ids))
    monkeypatch.setattr(db, "execute", lambda *a, **k: 1)
    monkeypatch.setattr(filegen, "conversation_dir", lambda u, c, sub="": tmp_path)
    content = {"sheets": [{"name": "Summary", "columns": ["Check", "Count"], "rows": [["F1a", 12], ["F1b", 30]]},
                          {"name": "Charts", "columns": ["note"], "rows": [["trend"]], "charts": [{"type": "line"}]}]}
    info = filegen.create_file(1, 5, "UAT", "EDW", "xlsx", "Billing_GP.xlsx", json.dumps(content))
    m = info["manifest"]
    assert m["read_back"] and [s["name"] for s in m["sheets"]] == ["Summary", "Charts"] and m["charts_requested"] == 0 and m["charts_written"] == 0
    assert any("IGNORED" in w for w in m["warnings"]) and any("holds NO chart" in w for w in m["warnings"])
    spec = {"type": "bar", "title": "Failures by check", "labels": ["F1a", "F1b"], "series": [{"name": "n", "values": [12, 30]}]}
    good = filegen.create_file(1, 5, "UAT", "EDW", "xlsx", "Billing_GP.xlsx", json.dumps({"columns": ["a"], "rows": [[1]]}), charts=json.dumps([spec]),
                               chart_problems=["Chart 2 (Trend) was NOT written: Dataset f1b does not exist"], charts_requested=2)
    g = good["manifest"]
    assert g["charts_requested"] == 2 and g["charts_written"] == 1 and g["native_charts"] == 1
    assert any("2 charts requested but 1 written" in w for w in g["warnings"]) and any("f1b does not exist" in w for w in g["warnings"])
    names = [s["name"] for s in g["sheets"] if not s.get("hidden")]
    assert "Charts" in names and next(s for s in g["sheets"] if s["name"] == "Charts")["chart_list"][0]["title"] == "Failures by check"
    # the critic reads the same manifest: a truthful answer passes, a false one is blocking
    from daa import critique
    assert not [f for f in critique.file_claim_critic({"answer": "Billing_GP.xlsx has one chart on the Charts sheet.", "files": [good]}) if f["severity"] == "block"]
    bad = critique.file_claim_critic({"answer": "The charts were written to a Charts sheet of the workbook.", "files": [info]})
    assert any(f["severity"] == "block" and f["code"] == "file_chart_missing" for f in bad)


def test_a_chart_whose_dataset_does_not_exist_is_named_not_dropped_silently(cfg, monkeypatch):
    from daa import datasets, mcp_server

    def missing(u, c, spec):
        raise datasets.DatasetError(f"Dataset {spec['dataset']} does not exist")
    monkeypatch.setattr(datasets, "chart_data", missing)
    problems = []
    specs = mcp_server._chart_list({"user_id": 1, "conversation_id": 5}, json.dumps([{"type": "bar", "title": "ok", "labels": ["a"], "series": [{"name": "s", "values": [1]}]},
                                                                                     {"dataset": "f1b_trend", "title": "F1b month-end trend", "x": "m", "y": ["n"]}]), problems)
    assert len(specs) == 1 and len(problems) == 1 and "F1b month-end trend" in problems[0] and "f1b_trend does not exist" in problems[0]
    with pytest.raises(datasets.DatasetError):
        mcp_server._chart_list({"user_id": 1, "conversation_id": 5}, json.dumps([{"dataset": "nope"}]))


def test_a_workbook_gets_live_formulas_for_plain_calculations_only(cfg):
    from daa import manifest
    from daa.render import xlsx_native
    data = xlsx_native.render_sheets({"sheets": [{"name": "Summary", "columns": ["Pop", "Fail", "Pct"],
                                                  "rows": [[100, 5, "=ROUND(B2/A2*100,2)"], [50, 1, '=HYPERLINK("http://x","y")']]}]}, None, None)
    m = manifest.manifest("xlsx", data)
    assert m["formulas"] == 1                       # the calculation is live; the link formula stayed text
