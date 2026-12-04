import time

from app.services import jobs, workbook_lineage as wl

ROWS = [
    {"id": "M001", "where": "Sheet1 row 3", "target_schema": "EDW", "target_table": "CUSTOMER", "target_column": "CUST_ID", "source_schema": "STG", "source_table": "SRC_CUST", "source_column": "ID", "logic_sql": "NVL(ID, 0)"},
    {"id": "M002", "where": "Sheet1 row 4", "target_schema": "EDW", "target_table": "CUSTOMER", "target_column": "NAME", "source_schema": "STG", "source_table": "SRC_CUST", "source_column": "NM"},
    {"id": "M003", "where": "Sheet2 row 2", "target_schema": "NA", "target_table": "PARTY_ROLE/PARTY_SITE", "target_column": "X", "source_schema": "STG", "source_table": "SRC_P", "source_column": "Y"},
    {"id": "M004", "where": "Sheet2 row 3", "target_schema": "EDW", "target_table": "ORPHAN", "target_column": "", "source_schema": "", "source_table": "", "source_column": ""},
]


def test_inventory_roles_counts_and_columns():
    inv = {e["name"]: e for e in wl.inventory(ROWS)}
    c = inv["EDW.CUSTOMER"]
    assert c["roles"] == ["target"] and c["rows"] == 2 and c["mapped_columns"] == 2
    assert inv["STG.SRC_CUST"]["roles"] == ["source"]
    assert "Sheet1 row 3" in c["where"]


def test_defects_found_with_fixes():
    kinds = {(d["table"], d["kind"]) for d in wl.defects(wl.inventory(ROWS))}
    assert ("NA.PARTY_ROLE/PARTY_SITE", "schema_missing") in kinds
    assert ("NA.PARTY_ROLE/PARTY_SITE", "concatenated") in kinds
    assert ("EDW.ORPHAN", "no_columns") in kinds
    split = [d for d in wl.defects(wl.inventory(ROWS)) if d["kind"] == "concatenated"][0]
    assert split["fix"]["options"] == ["PARTY_ROLE", "PARTY_SITE"]


def test_schema_options_come_from_known_tables():
    d = [x for x in wl.defects(wl.inventory(ROWS), known=["PEDW.PARTY_ROLE/PARTY_SITE"]) if x["kind"] == "schema_missing"][0]
    assert d["fix"]["options"] == ["PEDW"]


def test_sql_cells_carry_sheet_and_row():
    cells = wl.sql_cells(ROWS)
    assert cells[0]["sheet"] == "Sheet1" and cells[0]["row"] == 3 and "ID" in cells[0]["columns"] and cells[0]["parsed"]


def test_upstream_follows_the_graph():
    rows = ROWS + [{"id": "M9", "where": "Sheet3 row 5", "target_schema": "STG", "target_table": "SRC_CUST", "target_column": "ID", "source_schema": "RAW", "source_table": "R", "source_column": "CID"}]
    ups = wl.upstream(rows, "EDW.CUSTOMER.CUST_ID")
    assert [e["from"] for e in ups] == ["STG.SRC_CUST.ID", "RAW.R.CID"] and ups[0]["sheet"] == "Sheet1" and ups[1]["row"] == 5


def test_stall_thresholds():
    assert jobs.stall_state(5) == "ok" and jobs.stall_state(20) == "slow" and jobs.stall_state(119) == "slow"
    assert jobs.stall_state(120) == "stalled" and jobs.stall_state(60, red_s=45) == "stalled"
    assert jobs.expected_duration([5, 6]) is None and jobs.expected_duration([5, 9, 6]) == 6


def test_job_phases_cancel_and_partial():
    def work(j):
        j.phase("Reading", 0, 3)
        for i in range(3):
            j.check()
            j.keep(i)
            j.phase("Reading", i + 1, 3)
            time.sleep(0.05)
        return "ok"
    j = jobs.start("t", "u", ["Reading"], work)
    for _ in range(60):
        if j.state != "running":
            break
        time.sleep(0.05)
    assert j.state == "done" and j.snapshot()["phases"][0]["state"] == "done" and len(j.partial) == 3

    hit = []
    def slow(j):
        j.on_cancel(lambda: hit.append(1))
        for _ in range(100):
            j.check()
            time.sleep(0.02)
    k = jobs.start("t", "u", ["x"], slow)
    k.cancel()
    for _ in range(60):
        if k.state != "running":
            break
        time.sleep(0.05)
    assert k.state == "cancelled" and hit == [1]


def test_reachability_direct_link_unresolved_and_override():
    from app.services import s2tm_reach as rc
    tabs = [{"schema": "EDW", "table": "A"}, {"schema": "PEDW", "table": "B"}, {"schema": "PEDW", "table": "C"}, {"schema": "NA", "table": "D X"}, {"schema": "EDW", "table": "S"}]
    probe = lambda s, t, lk: (s, t, lk) == ("PEDW", "B", "PEDW_READ_ONLY.WORLD")
    res = {r["name"]: r for r in rc.resolve(tabs, direct=["EDW.A"], links=["OTHER", "PEDW_READ_ONLY.WORLD"], probe=probe, access={"EDW.S": "SKIP"})}
    assert res["EDW.A"]["status"] == "direct"
    assert res["PEDW.B"]["status"] == "link" and res["PEDW.B"]["via"] == "PEDW_READ_ONLY.WORLD"
    assert res["PEDW.C"]["status"] == "unresolved" and res["PEDW.C"]["tried"] == ["OTHER", "PEDW_READ_ONLY.WORLD"]
    assert res["NA.D X"]["status"] == "invalid" and res["EDW.S"]["status"] == "skipped"
    h = rc.headline(list(res.values()))
    assert (h["total"], h["reachable"], h["need_link"], h["blocked"]) == (4, 2, 2, True)
    assert h["text"] == "2 of 4 tables reachable. 2 need a schema or database link."


def test_saved_schema_default_applies_to_every_table_of_that_schema():
    from app.services import s2tm_reach as rc
    seen = []
    def probe(s, t, lk):
        seen.append((t, lk)); return True
    res = rc.resolve([{"schema": "PEDW", "table": "X"}, {"schema": "PEDW", "table": "Y"}], direct=[], links=["WORLD"], probe=probe, schema_default={"PEDW": "WORLD"}, access={"PEDW": "WORLD"})
    assert [r["via"] for r in res] == ["WORLD", "WORLD"] and seen == [("X", "WORLD"), ("Y", "WORLD")]


import os as _os, sys as _sys, time as _time
import pytest as _pytest

_os.environ["COX_EH_DEMO"] = "1"
_os.environ.setdefault("COX_EH_JWT_SECRET", "test-secret-0123456789abcdef0123456789")


@_pytest.fixture(scope="module")
def c(tmp_path_factory):
    from fastapi.testclient import TestClient
    _os.environ["COX_EH_STATE_DIR"] = str(tmp_path_factory.mktemp("state"))
    from app.main import app
    with TestClient(app) as cl:
        tok = cl.post("/api/v1/auth/login", json={"email": "admin@cox.com", "password": "Spectrum!Demo2026"}).json()["token"]
        cl.headers.update({"Authorization": f"Bearer {tok}", "X-EH-Env": "DEV"})
        yield cl


def test_inventory_endpoint(c):
    r = c.post("/api/v1/s2tm/inventory", json={"rows": ROWS})
    assert r.status_code == 200
    b = r.json()
    assert len(b["inventory"]) == 5 and any(d["kind"] == "concatenated" for d in b["defects"]) and b["edges"][0]["sheet"] == "Sheet1"


def test_reach_job_and_access_persist(c):
    put = c.put("/api/v1/s2tm/access", json={"env": "DEV", "schema_default": {"pedw": "pedw_read_only.world"}, "tables": {}})
    assert put.json()["schema_default"] == {"PEDW": "PEDW_READ_ONLY.WORLD"}
    assert c.get("/api/v1/s2tm/access", params={"env": "DEV"}).json()["schema_default"]["PEDW"] == "PEDW_READ_ONLY.WORLD"
    j = c.post("/api/v1/s2tm/reach", json={"env": "DEV", "tables": [{"schema": "EDW", "table": "A"}, {"schema": "NA", "table": "B"}]}).json()
    for _ in range(60):
        st = c.get(f"/api/v1/s2tm/job/{j['id']}").json()
        if st["state"] != "running":
            break
        _time.sleep(0.05)
    assert st["state"] == "done" and st["result"]["headline"]["total"] == 2
    assert {t["status"] for t in st["result"]["tables"]} >= {"invalid"}
    assert c.post(f"/api/v1/s2tm/job/{j['id']}/cancel").status_code == 200
    assert c.get("/api/v1/s2tm/job/nope").status_code == 404
