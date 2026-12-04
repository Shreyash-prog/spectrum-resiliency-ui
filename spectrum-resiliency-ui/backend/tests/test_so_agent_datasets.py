"""Datasets, charts from datasets, critique and Jira on the same architecture: the DAA's extract / analyze / chart-by-name,
reproduced over Spectrum's guarded SQL (warehouse) and the person's read-only Jira."""
import os

import pytest

os.environ["SO_DEMO"] = "1"
os.environ["COX_EH_DEMO"] = "1"
os.environ["SO_HOUSEKEEPING"] = "0"
ACTOR = "editor@cox.com"


@pytest.fixture(scope="module")
def ready(tmp_path_factory):
    d = tmp_path_factory.mktemp("sodata-ds")
    os.environ["SO_DATA_DIR"] = str(d)
    from app.platform import store
    store._PATH = None
    store.init()
    from app.resiliency import warehouse as wh
    wh.build_demo()
    return d


def test_extract_profiles_and_analyze_derives(ready):
    from app.copilot import datasets
    info = datasets.extract(ACTOR, "DEV", None, "contacts", "SELECT CONTACT_ID, CONTACT_TYPE_CD AS SOURCE_SYSTEM, INSERT_DT FROM CHARTER.CONTACT_DICTIONARY", "contacts by source")
    assert info["name"] == "contacts" and info["row_count"] > 100 and info["columns"] == ["CONTACT_ID", "SOURCE_SYSTEM", "INSERT_DT"] and info["query_id"].startswith("Q-")
    assert {s["name"] for s in info["stats"]} == {"CONTACT_ID", "SOURCE_SYSTEM", "INSERT_DT"} and info["sample"]
    out = datasets.analyze(ACTOR, "SELECT SOURCE_SYSTEM, COUNT(*) AS n FROM contacts GROUP BY 1 ORDER BY n DESC", save_as="by_source", purpose="share")
    assert out["row_count"] >= 2 and out["columns"] == ["SOURCE_SYSTEM", "n"] and out["saved_as"] == "by_source"
    assert sum(r[1] for r in out["rows"]) == info["row_count"]                       # derived locally, same total as the extract
    names = [d["name"] for d in datasets.list_all(ACTOR)]
    assert "contacts" in names and "by_source" in names
    cols, rows = datasets.rows_of(ACTOR, "by_source", ["SOURCE_SYSTEM", "n"], 3)
    assert len(rows) <= 3 and cols == ["SOURCE_SYSTEM", "n"]


def test_analyze_is_select_only_over_datasets(ready):
    from app.copilot import datasets
    for bad in ("DROP TABLE contacts", "SELECT * FROM read_csv('/etc/passwd')", "SELECT 1; SELECT 2", "COPY contacts TO '/tmp/x.csv'", "SELECT * FROM read_parquet('/etc/x')",
                "INSERT INTO contacts VALUES (1)", "ATTACH '/tmp/x.db'", "SELECT getenv('HOME')", "PRAGMA database_list"):
        with pytest.raises(datasets.DatasetError):
            datasets.analyze(ACTOR, bad)
    with pytest.raises(datasets.DatasetError):
        datasets.valid_name("Bad Name; DROP")
    with pytest.raises(datasets.DatasetError, match="does not exist"):
        datasets.meta(ACTOR, "nope")
    # another person cannot see these datasets
    assert [d["name"] for d in datasets.list_all("viewer@cox.com")] == []


def test_extract_goes_through_the_sql_guard(ready):
    from app.copilot import datasets
    from app.resiliency import guarded_sql
    with pytest.raises(guarded_sql.QueryDenied):
        datasets.extract(ACTOR, "DEV", None, "x", "DELETE FROM CHARTER.CONTACT_DICTIONARY")
    with pytest.raises(guarded_sql.QueryDenied):
        datasets.extract(ACTOR, "DEV", None, "x", "SELECT * FROM SYS.USER$")
    assert guarded_sql.extract_cap("PROD") <= 5000 and guarded_sql.extract_cap("DEV") >= 500


def test_chart_from_dataset_series_by_and_plain(ready):
    from app.copilot import datasets
    datasets.save(ACTOR, "wk", ["WEEK", "KIND", "N"], [["w1", "Bug", 3], ["w1", "Story", 5], ["w2", "Bug", 4], ["w2", "Story", 1]], {})
    a = datasets.chart_from(ACTOR, {"dataset": "wk", "x": "WEEK", "y": "N", "series_by": "KIND"})
    assert a["x"] == ["w1", "w2"] and {s["name"]: s["data"] for s in a["series"]} == {"Bug": [3.0, 4.0], "Story": [5.0, 1.0]}
    b = datasets.chart_from(ACTOR, {"dataset": "wk", "x": "WEEK", "y": ["N"]})
    assert len(b["x"]) == 4 and b["series"][0]["name"] == "N"


def test_critique_flags_untraced_figures_only():
    from app.copilot import datasets
    known = [96.0, 539.0, 247262.0, 236989.0, 279424.0, 15.0, 17.0]
    ok = "HRZBIDAY1 had 96 Bugs and 539 issues [J-261106-B2F38B] between 2026-09-06 and 2026-11-06; today is 247,262 rows (about 247k), up 4.3% on 236,989 [Q-261106-2D854F]. Peaks of 15 and 17."
    assert datasets.untraced(ok, known) == []
    bad = datasets.untraced("There were 96 Bugs and 1,234 stories, a 38% rise, and 5,500,000 rows.", known)
    assert "1,234" in bad and "5,500,000" in bad and "96" not in bad and "38%" in bad


def test_jira_extract_into_a_dataset_and_analysis_in_demo(ready):
    """Jira follows the same path: JQL -> dataset (all fields, paged) -> analyze -> chart / report."""
    from app.copilot import datasets, mcp_server
    from app.jira import service
    from app.platform import secrets
    secrets.reset_cache()
    secrets.put(ACTOR, "jira", "demo-token-0123456789abcdef", account=ACTOR, meta={"site": "https://jira.example.com", "auth": "cloud", "email": ACTOR})
    r = service.extract(ACTOR, "DEV", "project = DATA ORDER BY updated DESC", max_issues=100)
    assert r["query_id"].startswith("J-") and r["total"] >= 3 and r["issues"] and {"reporter", "resolved", "project", "components"} <= set(r["issues"][0])
    cols = ["key", "status", "type", "created"]
    rows = [[i["key"], i["status"], i["type"], mcp_server._jira_ts(i["created"])] for i in r["issues"]]
    datasets.save(ACTOR, "tickets", cols, rows, {"query_id": r["query_id"]})
    out = datasets.analyze(ACTOR, "SELECT type, COUNT(*) AS n FROM tickets GROUP BY 1 ORDER BY n DESC")
    assert sum(x[1] for x in out["rows"]) == len(rows)
    assert mcp_server._jira_ts("2026-11-06T10:10:00.000-0500") == "2026-11-06 10:10:00"


def test_analyze_cannot_read_files_or_run_away(ready):
    from app.copilot import datasets
    import os, tempfile
    d = tempfile.mkdtemp()
    secret = os.path.join(d, "secret.csv")
    open(secret, "w").write("a,b\n1,2\n")
    for bad in (f"SELECT * FROM '{secret}'", f'SELECT * FROM "{secret}"', f"SELECT * FROM '{d}/*.csv'", "SELECT * FROM main.contacts",
                "SELECT * FROM range(100000000000) a CROSS JOIN range(100000000000) b"):
        with pytest.raises(datasets.DatasetError):
            datasets.analyze(ACTOR, bad)


def test_connection_is_locked_after_views_load(ready):
    from app.copilot import datasets
    con = datasets._connect(ACTOR)
    try:
        for stmt in ("SET enable_external_access = true", "SELECT * FROM read_csv('/etc/hostname')", "SET memory_limit = '99GB'"):
            with pytest.raises(Exception):
                con.execute(stmt)
    finally:
        con.close()


def test_runaway_statement_is_interrupted(ready, monkeypatch):
    from app.copilot import datasets
    con = datasets._connect(ACTOR)
    try:
        with pytest.raises(Exception, match="(?i)interrupt|out of memory"):
            datasets._run_limited(con, "SELECT count(*) FROM range(1000000000) a, range(1000000000) b", seconds=0.5)
    finally:
        con.close()
