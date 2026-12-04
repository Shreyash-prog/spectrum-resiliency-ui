from app.copilot import agent_space as sp
from daa import report_diff as rd


def test_followups_state_their_cost():
    f = sp.followups("why", 3)
    assert 1 <= len(f) <= 4 and all("est_queries" in x and "est_seconds" in x and x["note"] for x in f)
    assert sp.followups("lineage", 0)[0]["note"].startswith("no new queries")
    assert any("PDF" in x["label"] for x in sp.followups("lookup", 1)) and not any("PDF" in x["label"] for x in sp.followups("report", 1))


def test_depth_notes_differ():
    assert "SUMMARY" in sp.depth_note(None) and "DETAILED" in sp.depth_note("detailed")


def _rep(text, rows):
    return {"title": "T", "sections": [{"id": 1, "title": "Findings", "blocks": [{"id": 1, "type": "markdown", "text": text}, {"id": 2, "type": "table", "rows": rows}]}]}


def test_report_diff_lists_what_changed():
    a = rd.snapshot(_rep("August is $618K over.", [1, 2]))
    b = rd.snapshot(_rep("August is $702K over.", [1, 2, 3]))
    ch = rd.diff(a, b)
    assert any("new figures: $702K" in c or "702" in c for c in ch) and any("2 → 3 rows" in c for c in ch)
    assert rd.diff(a, a) == []
    assert "Nothing changed" in rd.what_changed_block([])["text"]


def test_settings_roundtrip_and_validation(tmp_path, monkeypatch):
    from app.platform import store
    monkeypatch.setattr(store, "data_dir", lambda: tmp_path)
    assert sp.settings() == {"model_picker": False, "default_depth": "summary"}
    assert sp.set_settings(model_picker=True, default_depth="detailed")["model_picker"] is True
    import pytest
    with pytest.raises(ValueError):
        sp.set_settings(default_depth="huge")
