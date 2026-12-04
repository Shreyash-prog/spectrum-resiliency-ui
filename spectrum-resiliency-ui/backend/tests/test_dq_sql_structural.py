"""Regression: every production dq_sql must parse losslessly."""
import json
from pathlib import Path

import pytest

from app.services.dq_sql_structural import normalize, parse_dq_sql, regenerate

SAMPLES = json.loads((Path(__file__).parent / "fixtures" / "dq_sql_samples.json").read_text())


@pytest.mark.parametrize("sample", SAMPLES, ids=[s["mapping_nm"] for s in SAMPLES])
def test_every_check_is_extracted(sample):
    p = parse_dq_sql(sample["dq_sql"])
    assert p["ok"], p["warnings"]
    assert p["stats"]["checks"] > 0
    for r in p["rules"]:
        assert r["error_code"], r
        assert r["rule_id"]


@pytest.mark.parametrize("sample", SAMPLES, ids=[s["mapping_nm"] for s in SAMPLES])
def test_canonical_sql_round_trips(sample):
    p = parse_dq_sql(sample["dq_sql"])
    if p["structure"].get("has_cte"):
        pytest.skip("CTE-shaped SQL is read-only by design")
    assert p["canonical"], p["structure"]
    assert p["roundtrip"] == "semantic"


def test_overall_typed_ratio():
    checks = typed = 0
    for s in SAMPLES:
        p = parse_dq_sql(s["dq_sql"])
        checks += p["stats"]["checks"]
        typed += p["stats"]["typed"]
    assert checks >= 450
    assert typed / checks > 0.97


def test_custom_predicate_preserved_verbatim():
    sql = ("SELECT X.*, CASE WHEN X.ERROR_CODE IS NOT NULL THEN 'F' ELSE 'S' END AS DQ_STATUS FROM ("
           "SELECT A.*, NULLIF(TRIM(BOTH '|' FROM ((CASE WHEN A.FLAG <> 'Y' THEN 'INV_FLAG|' END))), '') AS ERROR_CODE, "
           "NULLIF(TRIM(BOTH '|' FROM ((CASE WHEN A.FLAG <> 'Y' THEN 'FLAG must be Y|' END))), '') AS ERROR_MSG "
           "FROM S.T A WHERE A.SNAPSHOT_DT >= :window_start AND A.SNAPSHOT_DT < :window_end AND A.SRC = 'X') X")
    p = parse_dq_sql(sql)
    assert p["structure"]["extra_where"] == "A.SRC = 'X'"
    r = p["rules"][0]
    assert r["rule_id"] == "CUSTOM_EXPRESSION"
    assert r["error_msg"] == "FLAG must be Y"
    again = regenerate(p)
    assert "A.SRC = 'X'" in again
    assert normalize("A.FLAG<>'Y'") in normalize(again)


def test_messages_with_pipes_and_quotes_do_not_confuse_scanner():
    sql = ("SELECT O.*, CASE WHEN O.ERROR_CODE IS NOT NULL THEN 'F' ELSE 'S' END AS DQ_STATUS FROM ("
           "SELECT B.*, NULLIF(TRIM(BOTH '|' FROM ((CASE WHEN B.C IS NULL THEN 'NN_C|' END))), '') AS ERROR_CODE, "
           "NULLIF(TRIM(BOTH '|' FROM ((CASE WHEN B.C IS NULL THEN 'C isn''t set (CASE END)|' END))), '') AS ERROR_MSG "
           "FROM S.T B WHERE B.SNAPSHOT_DT >= :window_start AND B.SNAPSHOT_DT < :window_end) O")
    p = parse_dq_sql(sql)
    assert p["rules"][0]["rule_id"] == "NOT_NULL"
    assert p["rules"][0]["error_msg"] == "C isn't set (CASE END)"
    assert p["roundtrip"] == "semantic"


def test_empty_and_garbage_never_raise():
    assert parse_dq_sql("")["ok"] is False
    assert parse_dq_sql("SELECT 1 FROM DUAL")["ok"] is False
    assert parse_dq_sql("CASE WHEN (((")["ok"] is False
