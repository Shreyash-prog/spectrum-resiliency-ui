import pytest
from daa import sql_guard as g
from app.services import agent_dblinks as dl

OK = "SELECT a.x, b.y FROM EDW.A a JOIN PEDW.B@PEDW_READ_ONLY.WORLD b ON a.k = b.k"


def _v(sql):
    return g.validate(sql, ["EDW"], "EDW", 100)


def test_guard_rejects_any_link_by_default():
    with pytest.raises(g.GuardError):
        _v(OK)


def test_guard_allows_approved_link_and_reports_it():
    t = g.set_approved_links(["PEDW_READ_ONLY.WORLD"])
    try:
        r = _v(OK)
        assert "PEDW.B@PEDW_READ_ONLY.WORLD" in r.tables and "@PEDW_READ_ONLY.WORLD" in r.original_sql      # the executed text keeps the link
        assert "EDW.A" in r.tables
        r2 = _v("SELECT 1 FROM PEDW.B@PEDW_READ_ONLY b")                                                      # base name of an approved name.WORLD link
        assert r2.tables == ["PEDW.B@PEDW_READ_ONLY"]
    finally:
        g.reset_approved_links(t)


def test_guard_rejects_unknown_link_and_other_schemas_without_link():
    t = g.set_approved_links(["PEDW_READ_ONLY.WORLD"])
    try:
        with pytest.raises(g.GuardError, match="not approved"):
            _v("SELECT 1 FROM PEDW.B@EVIL_LINK")
        with pytest.raises(g.GuardError, match="not allowed in this environment"):
            _v("SELECT 1 FROM PEDW.B")                                                                         # no link: the schema rule still applies
        with pytest.raises(g.GuardError):
            _v("DELETE FROM PEDW.B@PEDW_READ_ONLY.WORLD")                                                       # SELECT-only
        assert _v("SELECT 'a@b.com' AS e FROM EDW.A").tables == ["EDW.A"]                                      # '@' in a string literal is data
    finally:
        g.reset_approved_links(t)


def test_find_link_tries_in_order_and_prefers_session_memory():
    seen = []
    def probe(s, t, lk):
        seen.append(lk); return lk == "L2"
    r = dl.find_link("PEDW.B", ["L1", "L2", "L3"], probe)
    assert r == {"table": "PEDW.B", "link": "L2", "tried": ["L1", "L2"]}
    seen.clear()
    assert dl.find_link("PEDW.B", ["L1", "L2"], probe, known={"PEDW.B": "L2"})["tried"] == ["L2"]
    assert dl.find_link("PEDW.C", ["L1"], lambda *a: False)["link"] is None


def test_persistence_validation_and_notes(tmp_path, monkeypatch):
    from app.platform import store
    monkeypatch.setattr(store, "data_dir", lambda: tmp_path)
    assert dl.get("a@x", "DEV", "C1")["links"] == []
    dl.put("a@x", "DEV", "C1", ["pedw_read_only.world", "pedw_read_only.world", "Other"], {"pedw": "pedw_read_only.world"})
    assert dl.get("a@x", "DEV", "C1")["links"] == ["PEDW_READ_ONLY.WORLD", "OTHER"]
    assert dl.get("b@x", "DEV", "C1")["links"] == [] and dl.get("a@x", "DEV", "C2")["links"] == []            # per person and per connection
    with pytest.raises(ValueError):
        dl.put("a@x", "DEV", "C1", ["bad name; drop"])
    vis = ["PEDW_READ_ONLY.WORLD"]
    assert dl.approved("a@x", "DEV", "C1", vis) == ["PEDW_READ_ONLY.WORLD"]                                     # OTHER is not in ALL_DB_LINKS: dropped
    assert dl.rejected("a@x", "DEV", "C1", vis) == ["OTHER"]
    n = dl.notes("a@x", "DEV", "C1", ["PEDW_READ_ONLY.WORLD"])
    assert "PEDW_READ_ONLY.WORLD" in n and "SCHEMA.TABLE@LINK" in n and "PEDW tables via @PEDW_READ_ONLY.WORLD" in n
    assert dl.notes("a@x", "DEV", "C1", []) == ""
