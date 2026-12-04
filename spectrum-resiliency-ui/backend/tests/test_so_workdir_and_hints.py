"""Real server, 2026-11-22: housekeeping removed the empty per-person work folder during a 30-minute run. DuckDB then failed every dataset step with
'Could not get working directory' and the run ended with FileNotFoundError. Also: the agent retried ORA-00937 blind."""
import os

os.environ.setdefault("COX_EH_DEMO", "1")


def test_empty_work_and_home_folders_survive_the_empty_folder_cleanup(tmp_path):
    from app.platform import retention
    for d in ("daa/users/u2/work", "kiro/users/abc/home/tmp", "kiro/users/abc/work/c7", "copilot/old/empty", "daa/users/u2/projects/x"):
        (tmp_path / d).mkdir(parents=True)
    retention._rm_empty_dirs(tmp_path)
    assert (tmp_path / "daa/users/u2/work").is_dir()
    assert (tmp_path / "kiro/users/abc/home/tmp").is_dir() and (tmp_path / "kiro/users/abc/work/c7").is_dir()
    assert not (tmp_path / "copilot/old/empty").exists() and not (tmp_path / "daa/users/u2/projects/x").exists()     # ordinary empty folders still go


def test_dataset_tools_work_after_the_current_folder_was_deleted(tmp_path):
    import duckdb
    from daa import datasets
    here = os.getcwd()
    gone = tmp_path / "gone"
    gone.mkdir()
    os.chdir(gone)
    try:
        gone.rmdir()
        datasets._ensure_cwd()
        assert os.path.isdir(os.getcwd())
        assert duckdb.connect(database=":memory:").execute("select 41 + 1").fetchone()[0] == 42
    finally:
        os.chdir(here)


def test_the_work_folder_is_never_empty(tmp_path, monkeypatch):
    from daa import claude_runner

    class Cfg:
        users_dir = tmp_path
    monkeypatch.setattr(claude_runner, "get_config", lambda: Cfg())
    d = claude_runner.user_config_dir(7)
    assert os.path.isfile(os.path.join(d, "work", ".keep"))


def test_oracle_errors_come_with_a_fix():
    from daa import tools
    h = tools.ora_fix_hint("ORA-00937: not a single-group group function")
    assert "WITH" in h and "MAX((SELECT" in h and "alias" in h
    assert "describe_table" in tools.ora_fix_hint("ORA-00904: \"X\": invalid identifier")
    assert "NULLIF" in tools.ora_fix_hint("ORA-01476: divisor is equal to zero")
    assert tools.ora_fix_hint("ORA-99999: something else") == "" and tools.ora_fix_hint("") == ""


def test_workbook_content_in_the_shapes_a_model_writes_is_accepted_and_a_bad_one_says_why():
    """Real server: create_file refused a workbook with only 'xlsx content must be JSON with "columns" and "rows"...', so the agent probed with a test file."""
    import json
    from daa import filegen
    assert filegen._table_from([{"name": "S", "columns": ["a"], "rows": [[1]]}])["sheets"][0]["name"] == "S"            # a bare list of sheets
    t = filegen._table_from({"sheets": [{"title": "S", "headers": ["a", "b"], "data": [[1, 2]]}]})
    assert t["sheets"][0]["columns"] == ["a", "b"] and t["sheets"][0]["rows"] == [[1, 2]] and t["sheets"][0]["name"] == "S"
    t = filegen._table_from({"rows": [{"a": 1, "b": 2}, {"a": 3, "c": 4}]})
    assert t["columns"] == ["a", "b", "c"] and t["rows"] == [[1, 2, None], [3, None, 4]]
    bad = '{"sheets": [{"name": "S", "columns": ["a"], "rows": [[1]]}'                                                # cut off
    assert "not valid JSON" in filegen.table_problem(bad) and "character" in filegen.table_problem(bad)
    assert "sheets[0]" in filegen.table_problem({"sheets": [{"name": "S", "cells": []}]}) and "keys" in filegen.table_problem({"sheets": [{"name": "S", "cells": []}]})
    assert filegen.table_problem(json.dumps({"sheets": [{"title": "S", "headers": ["a", "b"], "data": [[1, "=A2*2"]]}]})) == ""


def test_plain_calculations_become_live_formulas_and_everything_else_stays_text():
    """The first real workbook showed '=ROUND(H5/G5*100,2)' as text: every '=' cell was written as a string. A calculation over the workbook's own cells is
    now a formula; anything that could reach outside (links, external references, DDE) is still text."""
    from daa.render.xlsx_native import safe_formula as f
    for ok in ('=ROUND(H5/G5*100,2)', '=IFERROR(G2/E2,"")', '=SUM(B2:B40)', '=IF(ABS(E5)>2,"Yes","No")', '=ROUND((D5-AVERAGE(D3:D4))/STDEV(D3:D4),2)', "=Summary!B2*2"):
        assert f(ok), ok
    for bad in ('=HYPERLINK("http://x","y")', "=cmd|' /C calc'!A0", '=WEBSERVICE("http://x")', '=[1]Sheet1!A1', '=DDE("a","b","c")', '=1+IMPORTXML(A1)', 'hello', '=EXEC("x")', "=" + "A1+" * 200 + "1"):
        assert not f(bad), bad
