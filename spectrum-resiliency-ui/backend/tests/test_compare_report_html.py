"""The Data compare HTML report is a live, self-contained page: data embedded as JSON, no network, hostile names inert, edge cases handled."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from app.services import compare_report, compare_service


def _side(label, env, names, total=1000, zero=False, seed=1):
    cols = []
    for i, n in enumerate(names):
        cols.append({"name": n, "kind": "numeric", "total_rows": total, "null_pct": None if zero else (i * 7 + seed) % 31 / 1.0, "neg_pct": None if zero else (i * 3) % 5 / 1.0,
                     "zero_pct": None if zero else (i * 11 + seed) % 60 / 1.0, "nulls": 0, "negs": 0, "zeros": 0, "data_type": "NUMBER"})
    return {"label": label, "env": env, "schema": "CHARTER", "table": "T", "filters": [{"column": "SNAPSHOT_DT", "from": "2026-10-01", "to": "2026-10-14"}], "total_rows": total,
            "columns": cols, "volume": [{"day": f"2026-10-{d:02d}", "rows": 0 if zero else total // 7 + d} for d in range(1, 15)], "extracted_at": "11/11/2026 10:00", "connection": "c"}


def _res(a, b=None, thr=5):
    cmp_ = compare_service.compare(a, b, thr) if b is not None else None
    return {"sides": [a, b] if b is not None else [a], "compare": cmp_, "notes": cmp_["notes"] if cmp_ else compare_service.profile_notes(a, a["label"])}


def _payload(html: str):
    m = re.search(r'<script type="application/json" id="payload">(.*?)</script>', html, re.S)
    assert m, "payload script missing"
    return json.loads(m.group(1))


NAMES = [f"COL_{i:03d}" for i in range(52)]


def test_payload_round_trips_and_page_is_self_contained_and_small():
    a, b = _side("PROD", "PROD", NAMES, 230661), _side("DEV", "DEV", NAMES[:49], 190000, seed=5)
    html = compare_report.build_html(_res(a, b)).decode()
    p = _payload(html)
    assert p["mode"] == "compare" and [s["label"] for s in p["sides"]] == ["PROD", "DEV"] and len(p["rows"]) == 52
    row = next(r for r in p["rows"] if r["n"] == "COL_000")
    assert row["c"][0]["t"] == 230661 and row["c"][0]["null_pct"] == a["columns"][0]["null_pct"]
    assert any(r["st"] == "only_a" and r["c"][1] is None for r in p["rows"])           # a column missing on the other side
    assert len(html.encode()) < 300_000
    urls = set(re.findall(r"https?://[^\s\"'<>)]+", html))
    assert urls <= {"http://www.w3.org/2000/svg"}, urls                                 # no CDN, no fonts, no tracking: the SVG namespace is the only URL
    for needle in ("googleapis", "gstatic", "cdn.", "<link ", "@import", "src=\"http"):
        assert needle not in html
    for must in ("Side-by-side comparison", "Only differences", "Reference", "Row volume by day", "requestAnimationFrame", "pointermove", "prefers-reduced-motion", "aria-live", "beforeprint"):
        assert must in html


def test_hostile_names_and_labels_cannot_run_script_or_break_out_of_the_json():
    host = ["</script><img src=x onerror=window.__xss=1>", "<!--", "a b", "\"quoted'", "&amp;<b>x</b>"]
    a, b = _side("A<script>alert(1)</script>", "DEV", host), _side("B", "QA", host)
    html = compare_report.build_html(_res(a, b)).decode()
    assert "<img src=x" not in html and "<script>alert(1)" not in html
    assert html.count("</script>") == 3                                                 # theme script, payload, report script: nothing else closes a script
    assert "<!--" not in html.split('id="payload">')[1].split("</script>")[0]
    p = _payload(html)
    assert [r["n"] for r in p["rows"]] == host                                          # the names survive exactly (they are rendered with textContent)
    assert " " not in html and " " not in html


def test_nan_inf_and_missing_numbers_become_null_not_invalid_json():
    a, b = _side("A", "DEV", NAMES[:6]), _side("B", "QA", NAMES[:6])
    a["columns"][0]["null_pct"] = float("nan")
    b["columns"][1]["zero_pct"] = float("inf")
    a["columns"][2]["neg_pct"] = None
    p = _payload(compare_report.build_html(_res(a, b)).decode())
    assert p["rows"][0]["c"][0]["null_pct"] is None and p["rows"][1]["c"][1]["zero_pct"] is None and p["rows"][2]["c"][0]["neg_pct"] is None


def test_zero_row_side_gets_the_warning_tile_and_one_column_and_three_sides_work():
    a, b = _side("PROD", "PROD", NAMES[:10], 500), _side("DEV", "DEV", NAMES[:10], 0, zero=True)
    html = compare_report.build_html(_res(a, b)).decode()
    assert 'class="warn" role="alert"' in html and "has no rows for the selected dates" in html and "not meaningful" in html
    one = compare_report.build_html(_res(_side("A", "DEV", ["ONLY"]), _side("B", "QA", ["ONLY"]))).decode()
    assert len(_payload(one)["rows"]) == 1
    s1, s2, s3 = _side("S1", "DEV", NAMES[:8]), _side("S2", "QA", NAMES[:8], seed=3), _side("S3", "UAT", NAMES[:8], seed=9)
    three = {"sides": [s1, s2, s3], "compare": None, "notes": compare_service.profile_notes(s1, "S1")}
    p = _payload(compare_report.build_html(three).decode())
    assert p["mode"] == "profile" and len(p["sides"]) == 3 and all(len(r["c"]) == 3 for r in p["rows"])


def test_500_columns_stay_small_and_the_table_is_windowed_not_pre_rendered():
    names = [f"C{i:04d}" for i in range(500)]
    html = compare_report.build_html(_res(_side("PROD", "PROD", names), _side("DEV", "DEV", names, seed=4))).decode()
    assert len(html.encode()) < 400_000
    assert html.count("<tr") < 20                                                      # rows are drawn by the script as you scroll, not written 500 times


def test_the_script_is_valid_javascript():
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    js = Path(compare_report.__file__).with_name("compare_report.js")
    r = subprocess.run([node, "--check", str(js)], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr


def test_other_formats_are_untouched():
    a, b = _side("PROD", "PROD", NAMES[:12]), _side("DEV", "DEV", NAMES[:12], seed=2)
    res = _res(a, b)
    for fmt in ("pdf", "xlsx", "pptx"):
        assert len(compare_report.build(res, fmt)) > 1000
