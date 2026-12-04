"""Data compare: an empty date range is 0 rows, never a negative count, and no percentage is shown against a zero base (QA D-04)."""
import os

os.environ.setdefault("COX_EH_DEMO", "1")


def test_demo_profile_of_a_range_before_the_history_is_zero_rows_not_negative():
    from app.services import compare_service as c
    r = c.profile_demo("DEV", "CHARTER", "ACCOUNT", [{"column": "SNAPSHOT_DT", "from": "2000-01-01", "to": "2000-01-05"}], None, False)
    assert r["total_rows"] == 0
    assert all(col["total_rows"] == 0 and (col["nulls"] or 0) >= 0 for col in r["columns"])
    assert all(col["null_pct"] is None for col in r["columns"])


def test_finish_never_returns_negative_counts():
    from app.services import compare_service as c
    out = c._finish({"X": {"name": "X", "data_type": "NUMBER", "kind": "numeric", "nulls": -5, "negs": -1, "zeros": -2}}, -100, [])
    assert out["total_rows"] == 0 and out["columns"][0]["nulls"] == 0 and out["columns"][0]["negs"] == 0


def test_no_percentage_against_a_zero_base_and_the_volume_note_is_absent():
    from app.services import compare_service as c
    a = c.profile_demo("DEV", "CHARTER", "ACCOUNT", [], None, False)
    b = c.profile_demo("PROD", "CHARTER", "ACCOUNT", [{"column": "SNAPSHOT_DT", "from": "2000-01-01", "to": "2000-01-05"}], None, False)
    a["label"], b["label"] = "A", "B"
    res = c.compare(a, b)
    assert not [n for n in res["notes"] if n.get("tag") == "Volume"]
    assert "%" not in str(res.get("rows_diff") or "")


def test_report_meta_line_has_no_dangling_separator_when_the_database_is_not_named():
    from daa.render import docx_out, typst_pdf
    for mod in (docx_out, typst_pdf):
        assert mod._meta_line("DEV", "").startswith("DEV  ·") and "DEV /" not in mod._meta_line("DEV", "")
        assert mod._meta_line("DEV", "CHARTER").startswith("DEV / CHARTER")
        assert not mod._meta_line("", "").startswith("·")
