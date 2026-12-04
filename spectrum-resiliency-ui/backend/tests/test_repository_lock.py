"""Oracle update path: the optimistic-lock check and NULL-safe keys, against a recording fake connection.

The real bug: binding a Python datetime makes python-oracledb send a DATE (no fractional
seconds); LAST_UPD_DTTM = SYSTIMESTAMP has them, so "LAST_UPD_DTTM = :exp" never matched and
every individual and bulk update reported "row not found or changed by someone else".
"""
import contextlib
from datetime import datetime

from app.services import repository as repo


class FakeCursor:
    def __init__(self, db):
        self.db, self.rowcount, self._rows = db, 0, []

    def setinputsizes(self, **kw):
        pass

    def execute(self, sql, binds=None):
        self.db.log.append((sql, dict(binds or {})))
        self._rows, self.rowcount = self.db.answer(sql, binds or {})

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeDB:
    """One row: TIMESTAMP with microseconds, MAPPING_NM NULL."""
    def __init__(self):
        self.log, self.stamp = [], datetime(2026, 10, 28, 9, 15, 42, 123456)
        self.key = ("WF_A", None, "JOB_1")

    def _match(self, b):
        return (b.get("w"), b.get("m"), b.get("j")) == self.key

    def answer(self, sql, b):
        token = self.stamp.isoformat(timespec="microseconds")       # what TO_CHAR(CAST(.. AS TIMESTAMP), ..FF6) gives
        if sql.startswith("UPDATE"):
            assert "TO_CHAR(CAST(LAST_UPD_DTTM AS TIMESTAMP)" in sql if "exp" in b else True
            assert "MAPPING_NM IS NULL AND :m IS NULL" in sql
            ok = self._match(b) and ("exp" not in b or (isinstance(b["exp"], str) and b["exp"] == token))
            return [], 1 if ok else 0
        if sql.startswith("SELECT"):
            return ([(token,)] if self._match(b) else []), 0
        return [], 0

    def cursor(self):
        return FakeCursor(self)

    def commit(self):
        pass

    def rollback(self):
        pass


def _run(monkeypatch, ops):
    db = FakeDB()
    monkeypatch.setattr(repo, "get_connection", lambda connection=None: contextlib.nullcontext(db))
    monkeypatch.setattr(repo, "_full_table", lambda connection=None: "CHARTER.INFA_PROCESS_METADATA_CFG")
    return db, repo._oracle_bulk_write(ops, atomic=False)


def _op(exp, mapping=None):
    return {"op": "update", "key": {"workflow_nm": "WF_A", "mapping_nm": mapping, "job_nm": "JOB_1"},
            "row": {"subject_area": "X", "is_active": "Y"}, "config": {"a": 1}, "expected_last_upd": exp}


def test_update_with_the_token_the_page_loaded_succeeds(monkeypatch):
    token = repo._ts_str(datetime(2026, 10, 28, 9, 15, 42, 123456))       # what the list/edit page received
    db, res = _run(monkeypatch, [_op(token)])
    assert res == [{"ok": True, "affected": 1}]
    sql, binds = next(x for x in db.log if x[0].startswith("UPDATE"))
    assert binds["exp"] == "2026-10-28T09:15:42.123456"                   # text, compared inside Oracle


def test_space_separated_or_second_precision_tokens_are_normalised():
    assert repo._lock_token("2026-10-28 09:15:42") == "2026-10-28T09:15:42.000000"
    assert repo._lock_token("2026-10-28T09:15:42.5") == "2026-10-28T09:15:42.500000"


def test_a_real_change_says_when_and_a_missing_row_says_so(monkeypatch):
    _, res = _run(monkeypatch, [_op("2026-10-28T09:00:00.000000")])
    assert not res[0]["ok"] and "changed by someone else" in res[0]["error"] and "2026-10-28T09:15:42.123456" in res[0]["error"]
    _, res = _run(monkeypatch, [_op(None, mapping="OTHER")])
    assert not res[0]["ok"] and res[0]["error"].startswith("row not found")


def test_null_mapping_key_is_found(monkeypatch):
    _, res = _run(monkeypatch, [_op(None)])
    assert res[0]["ok"]
