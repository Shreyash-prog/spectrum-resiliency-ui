"""DQ trending, load trending, per-column, audit insights, s2tm (no Oracle)."""
import io
import zipfile
from datetime import datetime

import pytest

from app.services import dq_audit_insights as audit
from app.services import dq_trending as dqt
from app.services import s2tm_service as s2tm
from app.services import target_load_trending as tlt
from app.services import target_load_trending_per_column as pc


# ----------------------------------------------------------------- fake _run

class Recorder:
    def __init__(self, responder=None):
        self.calls = []
        self.responder = responder

    def __call__(self, sql, params=None, connection=None):
        self.calls.append((sql, dict(params or {}), connection))
        if self.responder:
            return self.responder(sql, params or {})
        return [], []


# ----------------------------------------------------------------- DQ trending

INJECTIONS = [
    "(SELECT PASSWORD_HASH FROM CHARTER.APP_USERS WHERE ROWNUM=1)",
    "LOAD_DT) OR (1=1",
    "LOAD_DT--",
    "X; DROP TABLE Y",
]


@pytest.mark.parametrize("bad", INJECTIONS)
def test_dq_series_rejects_injected_identifiers(monkeypatch, bad):
    rec = Recorder()
    monkeypatch.setattr(dqt, "_run", rec)
    with pytest.raises(ValueError):
        dqt.build_trend_series("CHARTER", "ERR_ACCOUNT", date_column=bad)
    with pytest.raises(ValueError):
        dqt.build_trend_series(bad, "ERR_ACCOUNT")
    with pytest.raises(ValueError):
        dqt.sample_errors_for_day("CHARTER", bad, day="2026-10-01")
    assert not any(bad in c[0] for c in rec.calls)


def test_dq_sample_refuses_auth_tables_and_bad_day(monkeypatch):
    monkeypatch.setattr(dqt, "_run", Recorder())
    with pytest.raises(ValueError):
        dqt.sample_errors_for_day("CHARTER", "APP_USERS", day="2026-10-01")
    with pytest.raises(ValueError):
        dqt.sample_errors_for_day("CHARTER", "ERR_ACCOUNT", day="2026-13-45")
    with pytest.raises(ValueError):
        dqt.sample_errors_for_day("CHARTER", "ERR_ACCOUNT", day="01/10/2026")


def _dq_responder(sql, params):
    s = " ".join(sql.split())
    if "FROM ALL_TAB_COLUMNS" in s and params.get("t") == "ERR_ACCOUNT":
        return ["C", "T"], [("LOAD_DT", "DATE"), ("ERR_CREATED_DTTM", "TIMESTAMP(6)"),
                            ("ERROR_CODE", "CLOB"), ("ACCOUNT_NBR", "VARCHAR2")]
    if "FROM ALL_TAB_COLUMNS" in s:
        return ["C", "T"], [("LOAD_DT", "DATE")]
    if "FROM ALL_TABLES" in s:
        return ["X"], []
    if "AS code" in s:
        return ["CODE", "CNT"], [("DUP_A|NULL_B", 3), ("NULL_B", 2)]
    if "AS day" in s:
        return ["DAY", "ERRORS"], []
    return [], []


def test_dq_series_uses_clob_safe_filter_and_ranges(monkeypatch):
    dqt._COLS_CACHE.clear()
    dqt._CFG_CACHE.clear()
    rec = Recorder(_dq_responder)
    monkeypatch.setattr(dqt, "_run", rec)
    monkeypatch.setattr(dqt, "_lookup_config_by_err_table", lambda *a, **k: None)
    out = dqt.build_trend_series("charter", "err_account", days=7, error_code="NULL_B")
    sqls = [c[0] for c in rec.calls]
    err_sql = next(s for s in sqls if "AS day" in s)
    assert "DBMS_LOB.SUBSTR(ERROR_CODE, 4000, 1)" in err_sql
    assert "INSTR('|' ||" in err_sql and ":group_val" in err_sql
    assert "TRUNC(LOAD_DT) BETWEEN" not in err_sql and "LOAD_DT >= TO_DATE(:start_dt" in err_sql
    assert not any("COUNT(*) FROM CHARTER.ERR_ACCOUNT" in s for s in sqls)   # no unbounded count
    codes = {c["code"]: c["count"] for c in out["error_code_stats"]}
    assert codes == {"NULL_B": 5, "DUP_A": 3}
    assert len(out["series"]) == 7 and out["date_column"] == "LOAD_DT"


def test_dq_date_candidates_include_framework_column(monkeypatch):
    dqt._COLS_CACHE.clear()

    def resp(sql, params):
        if "FROM ALL_TAB_COLUMNS" in sql:
            return ["C", "T"], [("ERR_CREATED_DTTM", "TIMESTAMP(6)"), ("ERROR_CODE", "CLOB")]
        return [], []
    monkeypatch.setattr(dqt, "_run", Recorder(resp))
    monkeypatch.setattr(dqt, "_lookup_config_by_err_table", lambda *a, **k: None)
    assert dqt._pick_date_column("CHARTER", "ERR_X", None) == "ERR_CREATED_DTTM"


def test_dq_partition_key_preferred(monkeypatch):
    dqt._COLS_CACHE.clear()

    def resp(sql, params):
        if "FROM ALL_TAB_COLUMNS" in sql:
            return ["C", "T"], [("LOAD_DT", "DATE"), ("SNAPSHOT_DT", "DATE")]
        return [], []
    monkeypatch.setattr(dqt, "_run", Recorder(resp))
    monkeypatch.setattr(dqt, "_lookup_config_by_err_table",
                        lambda *a, **k: {"target": {"partition_key": "snapshot_dt"}})
    assert dqt._pick_date_column("CHARTER", "ERR_Y", None) == "SNAPSHOT_DT"


def test_dq_error_codes_split_pipes(monkeypatch):
    dqt._COLS_CACHE.clear()
    rec = Recorder(_dq_responder)
    monkeypatch.setattr(dqt, "_run", rec)
    items = dqt.list_error_codes("CHARTER", "ERR_ACCOUNT")
    assert items == [{"code": "NULL_B", "count": 5}, {"code": "DUP_A", "count": 3}]
    assert "GROUP BY DBMS_LOB.SUBSTR(ERROR_CODE, 4000, 1)" in " ".join(rec.calls[-1][0].split())


def test_split_code_counts_and_classify():
    stats = dqt.split_code_counts([("A|B", 2), ("A", 1), (None, 4)])
    assert stats[0] == {"code": "(no code)", "count": 4, "pct": 44.44}
    assert {s["code"]: s["count"] for s in stats} == {"(no code)": 4, "A": 3, "B": 2}
    series = [{"errors": 0, "total": 100}, {"errors": 2, "total": 100},
              {"errors": 10, "total": 100}, {"errors": 3, "total": None}]
    assert dqt.classify_days(series, 5.0) == (1, 2, 1)
    assert [s["status"] for s in series] == ["healthy", "warning", "critical", "warning"]


# ----------------------------------------------------------------- load trending

NOW = datetime(2026, 10, 23, 10, 30)


def _win(**kw):
    return tlt.resolve_window(now=NOW, **kw)


def test_daily_partial_day_flagged_and_not_scored():
    win = _win(mode="daily", days=15)
    by = {lbl: 1000 for lbl in tlt.bucket_labels(win["start_dt"], win["end_dt"], "day")}
    by["2026-10-23"] = 300            # today, still loading
    out = tlt.assemble_load_trend("CHARTER", "T", "LOAD_DT", win, by)
    last = out["series"][-1]
    assert last["day"] == "2026-10-23" and last["partial"] is True
    assert last["status"] == "neutral"
    assert out["current_load"]["day"] == "2026-10-22"
    assert out["current_load"]["status"] == "healthy"
    assert out["current_load"]["partial_day"] == "2026-10-23"
    st = out["stats"]
    assert st["partial_days"] == 1
    assert st["healthy_days"] + st["warning_days"] + st["critical_days"] + st["neutral_days"] == 14
    assert out["insights"][0]["severity"] == "healthy"
    assert all(not p["partial"] for p in out["series"][:-1])


def test_neutral_not_counted_as_critical():
    win = _win(mode="daily", days=3)
    by = {"2026-10-21": 100, "2026-10-22": 500, "2026-10-23": 50}
    out = tlt.assemble_load_trend("S", "T", "D", win, by)
    st = out["stats"]
    assert st["critical_days"] == 0 and st["neutral_days"] == 2


def test_hourly_and_monthly_partial_buckets():
    win = _win(mode="hourly", hours=6)
    out = tlt.assemble_load_trend("S", "T", "D", win, {})
    assert out["series"][-1]["day"] == "2026-10-23 10:00" and out["series"][-1]["partial"]
    win = _win(mode="monthly", months=3)
    out = tlt.assemble_load_trend("S", "T", "D", win, {})
    assert [p["day"] for p in out["series"]] == ["2026-08", "2026-09", "2026-10"]
    assert out["series"][-1]["partial"] and not out["series"][0]["partial"]


def test_custom_window_in_past_has_no_partial():
    win = _win(mode="custom", from_date="2026-09-01", to_date="2026-09-10")
    out = tlt.assemble_load_trend("S", "T", "D", win, {})
    assert not any(p["partial"] for p in out["series"])


def test_specific_dates_window():
    win = _win(mode="specific_dates", dates="2026-10-01, 2026-09-01,2026-10-15")
    assert win["selected_dates"] == {"2026-09-01", "2026-10-01", "2026-10-15"}
    out = tlt.assemble_load_trend("S", "T", "D", win, {"2026-10-01": 5})
    assert [p["day"] for p in out["series"]] == ["2026-09-01", "2026-10-01", "2026-10-15"]
    with pytest.raises(ValueError):
        _win(mode="specific_dates", dates="2026-10-01,2026-10-02")


def test_now_in_tz():
    assert tlt.now_in_tz("America/New_York").tzinfo is None
    assert tlt.now_in_tz("Not/AZone").tzinfo is None   # falls back, no crash


def test_load_series_rejects_injection_and_auth_tables(monkeypatch):
    rec = Recorder(lambda sql, p: (["C", "T"], [("LOAD_DT", "DATE")]))
    monkeypatch.setattr(tlt, "_run", rec)
    for bad in INJECTIONS:
        with pytest.raises(ValueError):
            tlt.build_load_trend("CHARTER", "T", date_column=bad)
        with pytest.raises(ValueError):
            tlt.sample_loads_for_day("CHARTER", bad, day="2026-10-01", date_column="LOAD_DT")
    with pytest.raises(ValueError):
        tlt.sample_loads_for_day("CHARTER", "APP_USERS", day="2026-10-01", date_column="LOAD_DT")
    with pytest.raises(ValueError):   # not a date column of the table
        tlt.build_load_trend("CHARTER", "T", date_column="ACCOUNT_NBR")


def test_load_series_sql_uses_binds_and_specific_dates(monkeypatch):
    def resp(sql, p):
        if "ALL_TAB_COLUMNS" in sql:
            return ["C", "T"], [("LOAD_DT", "DATE")]
        return ["L", "C"], [("2026-10-01", 7)]
    rec = Recorder(resp)
    monkeypatch.setattr(tlt, "_run", rec)
    out = tlt.build_load_trend("charter", "t", "load_dt", mode="specific_dates",
                               dates="2026-10-01,2026-10-05,2026-10-09")
    sql, params, _ = rec.calls[-1]
    assert "TO_DATE(:d0, 'YYYY-MM-DD')" in sql and params["d0"] == "2026-10-01"
    assert "FROM   CHARTER.T" in sql
    assert out["series"][0]["count"] == 7


def test_exclude_sql_escapes_underscore():
    s = tlt._exclude_sql()
    assert "'ERR\\_%' ESCAPE '\\'" in s and "'SYS\\_%' ESCAPE '\\'" in s
    assert "APP_USERS" in s


# ----------------------------------------------------------------- per-column

def _meta(n, numeric=True):
    return [{"name": f"COL_{i}", "supports_neg": numeric, "supports_zero": numeric}
            for i in range(n)]


def test_chunking_stays_under_ora_01792():
    cols = _meta(400)
    chunks = pc.chunk_columns(cols, include_distinct=True)
    assert sum(len(c) for c in chunks) == 400
    for ch in chunks:
        exprs, amap = pc._column_aggs(ch, True)
        assert len(exprs) + 2 <= 1000
        assert all(len(a) <= 30 for a in amap)


def test_positional_aliases_map_back():
    exprs, amap = pc._column_aggs([{"name": "A_VERY_LONG_COLUMN_NAME_THAT_IS_LONG",
                                    "supports_neg": True, "supports_zero": False}], False)
    assert exprs[0].endswith(" AS A0")
    assert amap["A0"] == ("A_VERY_LONG_COLUMN_NAME_THAT_IS_LONG", "notnull")
    assert [m for _, m in amap.values()] == ["notnull", "nulls", "negs"]


def test_per_column_rejects_too_many_and_bad(monkeypatch):
    with pytest.raises(ValueError):
        pc.build_per_column_trend("S", "T", "D", [f"C{i}" for i in range(401)])
    with pytest.raises(ValueError):
        pc.build_per_column_trend("S", "T", "D) OR (1=1", ["C1"])
    with pytest.raises(ValueError):
        pc.build_per_column_trend("CHARTER", "APP_USERS", "D", ["C1"])


def test_per_column_specific_dates_and_chunks(monkeypatch):
    def resp(sql, p):
        if "ALL_TAB_COLUMNS" in sql:
            return ["N", "T", "NL", "ID"], [("LOAD_DT", "DATE", "N", 1)] + [
                (f"COL_{i}", "NUMBER", "Y", i + 2) for i in range(250)]
        # one bucket, every alias = 1
        cols = ["BUCKET_LBL", "ROWS_TOTAL"] + [f"A{i}" for i in range(sql.count(" AS A"))]
        return cols, [tuple(["2026-10-05", 10] + [1] * (len(cols) - 2))]
    rec = Recorder(resp)
    monkeypatch.setattr(pc, "_run", rec)
    out = pc.build_per_column_trend("CHARTER", "T", "LOAD_DT", [f"COL_{i}" for i in range(250)],
                                    mode="specific_dates", dates="2026-10-01,2026-10-05,2026-10-09")
    assert [r["day"] for r in out["series"]] == ["2026-10-01", "2026-10-05", "2026-10-09"]
    assert out["meta"]["query_chunks"] >= 2
    row = out["series"][1]
    assert row["__rows"] == 10 and row["COL_0_nulls"] == 1 and row["COL_249_zeros"] == 1
    assert out["series"][0]["COL_0_nulls"] == 0
    data_sqls = [c for c in rec.calls if "BUCKET_LBL" in c[0]]
    assert all(c[1].get("d1") == "2026-10-05" for c in data_sqls)


# ----------------------------------------------------------------- audit insights

def test_latest_cte_excludes_framework_stages_and_filters_early():
    cte = audit._latest_cte("CHARTER", 24, has_file_size=False)
    assert "NOT IN ('ANALYZE', 'VOLUME_CHECK')" in cte
    assert "[VOLUME\\_CHECK]" in cte and "[ANALYZE]" in cte
    assert "a.FILE_SIZE" not in cte and "CAST(NULL AS NUMBER) AS FILE_SIZE" in cte
    assert cte.index(":hours") < cte.index("RN__ = 1")
    assert "ROW_NUMBER() OVER" in cte
    assert "a.FILE_SIZE" in audit._latest_cte("CHARTER", None, has_file_size=True)
    assert ":hours" not in audit._latest_cte("CHARTER", None)


def test_audit_columns_detected_once(monkeypatch):
    audit._COL_CACHE.clear()
    rec = Recorder(lambda sql, p: (["C"], [("WORKFLOW_NM",), ("STAGE",)]))
    monkeypatch.setattr(audit, "_run", rec)
    assert "FILE_SIZE" not in audit._audit_columns("CHARTER", None)
    audit._audit_columns("CHARTER", None)
    assert len(rec.calls) == 1


def test_overview_query_has_no_file_size_when_missing(monkeypatch):
    audit._COL_CACHE.clear()

    def resp(sql, p):
        if "ALL_TAB_COLUMNS" in sql:
            return ["C"], [("WORKFLOW_NM",)]
        if "INFA_PROCESS_METADATA_CFG" in sql and "latest_audit" not in sql:
            return ["C"], [(12,)]
        return ["WORKFLOW_RUNS"], [(3,)]
    rec = Recorder(resp)
    monkeypatch.setattr(audit, "_run", rec)
    out = audit.get_overview_kpis(None, 48)
    main_sql, params, _ = next(c for c in rec.calls if "latest_audit" in c[0])
    assert "a.FILE_SIZE" not in main_sql and params == {"hours": 48}
    assert out["TOTAL_CONFIGURED_JOBS"] == 12


def test_scorecard_single_pass(monkeypatch):
    audit._COL_CACHE.clear()

    def resp(sql, p):
        if "ALL_TAB_COLUMNS" in sql:
            return ["C"], [("FILE_SIZE",)]
        if "latest_audit" in sql:
            cols = []
            vals = []
            for k in range(5):
                cols += [f"WR{k}", f"TG{k}", f"RJ{k}", f"TT{k}"]
                vals += [k + 1, 1000 * (k + 1), 10 * (k + 1), 1010 * (k + 1)]
            return cols, [tuple(vals)]
        return ["FAIL_24H", "FAIL_48H", "FAIL_7D", "FAIL_30D", "FAIL_LT"], [(0, 1, 2, 3, 4)]
    rec = Recorder(resp)
    monkeypatch.setattr(audit, "_run", rec)
    items = audit.get_scorecard(None)
    assert [i["PERIOD"] for i in items] == ["Last 24 hours", "Last 48 hours", "Last 7 days",
                                            "Last 30 days", "Lifetime"]
    assert items[0]["TARGETS"] == 1000 and items[4]["NON_SUCCESS"] == 4
    assert items[0]["REJECT_PCT"] == round(100 * 10 / 1010, 6)
    assert sum("latest_audit" in c[0] for c in rec.calls) == 1
    fails_sql = next(c[0] for c in rec.calls if "FAIL_24H" in c[0])
    assert "VOLUME_CHECK" in fails_sql


# ----------------------------------------------------------------- s2tm

def _xlsx(sheets, absolute=False, extra=None):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        wb = ['<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
              'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>']
        rels = ['<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">']
        for i, (name, rows) in enumerate(sheets, start=1):
            wb.append(f'<sheet name="{name}" sheetId="{i}" r:id="rId{i}"/>')
            target = f"/xl/worksheets/sheet{i}.xml" if absolute else f"worksheets/sheet{i}.xml"
            rels.append(f'<Relationship Id="rId{i}" Target="{target}" Type="x"/>')
            data = "".join(
                "<row>" + "".join(f'<c t="inlineStr"><is><t>{v}</t></is></c>' for v in r) + "</row>"
                for r in rows)
            z.writestr(f"xl/worksheets/sheet{i}.xml",
                       '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                       f"<sheetData>{data}</sheetData></worksheet>")
        wb.append("</sheets></workbook>")
        rels.append("</Relationships>")
        z.writestr("xl/workbook.xml", "".join(wb))
        z.writestr("xl/_rels/workbook.xml.rels", "".join(rels))
        for name, payload in (extra or {}).items():
            z.writestr(name, payload)
    return buf.getvalue()


def test_s2tm_more_than_nine_sheets_absolute_targets():
    sheets = [(f"Map{i}", [["Target_Schema", "Target_Table"], ["CHARTER", f"T{i}"]])
              for i in range(1, 13)]
    out = s2tm.summarize_workbook(_xlsx(sheets, absolute=True))
    assert out["sheet_names"] == [f"Map{i}" for i in range(1, 13)]
    by_sheet = {t["source_sheet"]: t["table"] for t in out["target_tables"]}
    assert by_sheet["Map10"] == "T10" and by_sheet["Map2"] == "T2"
    assert out["total_mappings"] == 12


def test_s2tm_two_row_header_counts():
    rows = [["TARGET", "", "SOURCE"], ["Schema Name", "Table Name", "Col"],
            ["CHARTER", "CONTACT LANGUAGE", "x"], ["CHARTER", "ACCOUNT", "y"]]
    out = s2tm.summarize_workbook(_xlsx([("S", rows)]))
    assert out["sheet_row_counts"]["S"] == 2
    assert {t["table"] for t in out["target_tables"]} == {"CONTACT_LANGUAGE", "ACCOUNT"}


def test_s2tm_zip_bomb_refused():
    bomb = _xlsx([("S", [["a"]])], extra={"xl/media/big.bin": b"\0" * (201 * 1024 * 1024)})
    with pytest.raises(ValueError, match="expands|compression"):
        s2tm.summarize_workbook(bomb)


def test_s2tm_bad_zip():
    with pytest.raises(ValueError):
        s2tm.summarize_workbook(b"not a zip")
